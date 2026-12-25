"""Durable, PostgreSQL-backed delivery queue for monitoring notifications."""
from __future__ import annotations
import json
import logging
import re
import threading
import uuid
from typing import Any
from database import get_db_connection
logger = logging.getLogger(__name__)
_ALLOWED_CHANNELS = frozenset({  "workspace", "feishu", "dingtalk", "wechat", "email", "global_webhook", "grafana_feishu", })
_MAX_CLAIM_LIMIT = 100
_MAX_ENQUEUE_BATCH_SIZE = 500
_LEASE_SECONDS = 90
_EMAIL_STORM_LOCK = threading.Lock()
_EMAIL_STORM_TIMESTAMPS: dict[str, list[float]] = {}
_EMAIL_STORM_COOLDOWN_UNTIL: dict[str, float] = {}


def _check_email_storm_gate(tenant_id: str) -> str:
    """Sliding-window circuit breaker for email deliveries: returns 'allow', 'notice', or 'block'."""
    import os
    import time as _time
    window_sec = max(30, int(os.environ.get("EMAIL_STORM_WINDOW_SECONDS", "300") or "300"))
    max_per_win = max(1, int(os.environ.get("EMAIL_STORM_MAX_PER_WINDOW", "10") or "10"))
    cooldown_sec = max(60, int(os.environ.get("EMAIL_STORM_COOLDOWN_SECONDS", "600") or "600"))
    now = _time.monotonic()
    key = str(tenant_id or "tenant-default").strip() or "tenant-default"
    with _EMAIL_STORM_LOCK:
        until = _EMAIL_STORM_COOLDOWN_UNTIL.get(key, 0.0)
        if now < until:
            return "block"
        cutoff = now - window_sec
        recent = [ts for ts in _EMAIL_STORM_TIMESTAMPS.get(key, []) if ts >= cutoff]
        if len(recent) >= max_per_win:
            _EMAIL_STORM_TIMESTAMPS[key] = []
            _EMAIL_STORM_COOLDOWN_UNTIL[key] = now + cooldown_sec
            return "notice"
        recent.append(now)
        _EMAIL_STORM_TIMESTAMPS[key] = recent
        return "allow"
_SENSITIVE_KEY = re.compile(
    r"(?:password|passwd|secret|token|credential|authorization|signature|private.?key|"
    r"community|webhook.?url|api.?key|access.?key|email|recipient(?:_address|_list|_emails))",
    re.IGNORECASE,
)
_SENSITIVE_ASSIGNMENT = re.compile( r"(?i)(\b(?:password|passwd|secret|token|credential|authorization|signature|"  r"api[_-]?key|access[_-]?key|community)\b\s*[:=]\s*)[^\s,;]+")
_AUTHORIZATION_ASSIGNMENT = re.compile( r"(?i)(\bauthorization\b\s*[:=]\s*)(?:bearer\s+)?[^\r\n,;]+")
_SENSITIVE_QUERY = re.compile( r"(?i)([?&](?:key|token|secret|password|sign|signature|access_key|api_key)=)[^&#\s]+")
_URL_USERINFO = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)[^/\s@]+@")
_BEARER_VALUE = re.compile(r"(?i)(\bbearer\s+)[A-Za-z0-9._~+/=-]+")

class _DeliveryAttemptError(RuntimeError):
    """An expected outbound failure with a fixed, non-sensitive summary."""
    def __init__(self, code: str, *, retryable: bool = True) -> None:
        super().__init__(code)
        self.code = code
        self.retryable = retryable

def _record_alert_activity(connection, alert_id: str | None, event_type: str, metadata: dict[str, Any]) -> None:
    if not alert_id:
        return
    connection.execute(
        """
        INSERT INTO alert_activity
            (id, alert_id, event_type, from_state, to_state, metadata_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, clock_timestamp())
        """,
        ( f"aact_{uuid.uuid4().hex[:16]}",  str(alert_id),  event_type,  None,  None,  json.dumps(metadata, ensure_ascii=False, allow_nan=False),),
    )

def _record_delivery_attempt(
    connection,
    *,
    delivery_id: str,
    alert_id: str | None,
    tenant_id: str,
    channel: str,
    event_kind: str,
    attempt_no: int,
    status: str,
    error_code: str = '',
    error_summary: str = '',
    recipient_count: int = 0,
) -> None:
    connection.execute(
        """
        INSERT INTO alert_delivery_attempts (
            id, delivery_id, alert_id, tenant_id, channel, event_kind,
            attempt_no, status, error_code, error_summary, provider_class,
            recipient_count, started_at, finished_at, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, clock_timestamp(),
                  CASE WHEN ? IN ('queued', 'sending', 'retrying') THEN NULL ELSE clock_timestamp() END,
                  clock_timestamp())
        """,
        (
            f"adat_{uuid.uuid4().hex[:16]}",
            delivery_id,
            alert_id,
            tenant_id or 'tenant-default',
            'smtp' if channel == 'email' else 'webhook' if channel == 'global_webhook' else channel,
            event_kind or 'active',
            max(1, int(attempt_no or 1)),
            status,
            error_code[:120],
            error_summary[:500],
            channel,
            max(0, int(recipient_count or 0)),
            status,
        ),
    )

def _sanitize_text(value: str) -> str:
    value = _URL_USERINFO.sub(r"\1[REDACTED]@", value)
    value = _AUTHORIZATION_ASSIGNMENT.sub(r"\1[REDACTED]", value)
    value = _SENSITIVE_ASSIGNMENT.sub(r"\1[REDACTED]", value)
    value = _SENSITIVE_QUERY.sub(r"\1[REDACTED]", value)
    return _BEARER_VALUE.sub(r"\1[REDACTED]", value)

def _sanitize_payload_value(value: Any, *, field_name: str = "") -> Any:
    """Remove credential-shaped fields before a payload is persisted."""
    if _SENSITIVE_KEY.search(field_name):
        return "[REDACTED]"
    if isinstance(value, dict):
        return { str(key): _sanitize_payload_value(item, field_name=str(key))  for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_payload_value(item) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    raise TypeError(f"Unsupported outbox payload value: {type(value).__name__}")

def _delivery_priority(payload: dict) -> str:
    severity = str(payload.get('severity') or '').strip().lower()
    return 'critical' if severity in {'critical', 'major', 'high', 'p1', 'emergency'} else 'normal'

def enqueue_alert_delivery( *,  delivery_key: str,  channel: str,  payload: dict,  connection=None,) -> None:
    """Persist one idempotent alert delivery request.

    Repeated calls with a delivery key already in the outbox are no-ops. The
    caller should provide a stable key for one alert transition and channel.
    Credential-like payload fields are redacted before JSONB persistence.

    Pass an existing connection to include the notification intent in the
    caller's transaction. In that mode this function never commits, rolls
    back, or closes the borrowed connection.
    """
    normalized_key = str(delivery_key or "").strip()
    normalized_channel = str(channel or "").strip()
    if not normalized_key or len(normalized_key) > 512:
        raise ValueError("delivery_key must contain between 1 and 512 characters")
    if normalized_channel not in _ALLOWED_CHANNELS:
        raise ValueError(f"channel must be one of {sorted(_ALLOWED_CHANNELS)}")
    if not isinstance(payload, dict):
        raise TypeError("payload must be a dictionary")
    owns_connection = connection is None
    db_connection = connection or get_db_connection()
    try:
        if normalized_channel == 'email':
            # A pre-m0256 worker may already have persisted the unsuffixed
            # delivery. Keep that durable row authoritative during rollout so
            # profile fan-out cannot duplicate the same alert transition.
            legacy_base = db_connection.execute( "SELECT 1 FROM alert_delivery_outbox WHERE delivery_key = ? LIMIT 1",  (normalized_key,),).fetchone()
            if legacy_base:
                if owns_connection:
                    db_connection.commit()
                return
        destinations = [(normalized_key, str(payload.get('destination_key') or normalized_channel), payload)]
        if normalized_channel == 'email':
            tenant_id = str(payload.get('tenant_id') or 'tenant-default').strip() or 'tenant-default'
            try:
                from services.notification_service import get_email_profiles_for_dispatch
                profiles = get_email_profiles_for_dispatch( db_connection,  tenant_id,  enabled_only=True,)
            except Exception:
                # Keep the visible smtp_config_missing outcome on installations
                # that have not applied the SMTP profile migration yet.
                profiles = []
            if profiles:
                destinations = []
                for profile in profiles:
                    profile_id = str(profile.get('id') or '').strip()
                    if not profile_id:
                        continue
                    profile_payload = dict(payload)
                    profile_payload['destination_key'] = profile_id
                    profile_key = f"{normalized_key}:email:{profile_id}"
                    if len(profile_key) > 512:
                        profile_key = f"{normalized_key[:470]}:email:{profile_id}"
                    destinations.append((profile_key, profile_id, profile_payload))
                if not destinations:
                    destinations = [(normalized_key, 'email', payload)]
        for destination_delivery_key, destination_key, destination_payload in destinations:
            safe_payload = _sanitize_payload_value(destination_payload)
            payload_json = json.dumps(safe_payload, ensure_ascii=False, allow_nan=False)
            inserted = db_connection.execute(
                """
                INSERT INTO alert_delivery_outbox (
                    id, delivery_key, channel, payload, alert_id, tenant_id,
                    event_kind, destination_key, priority
                ) VALUES (?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?)
                ON CONFLICT (delivery_key) DO NOTHING
                RETURNING id
                """,
                (
                    str(uuid.uuid4()),
                    destination_delivery_key,
                    normalized_channel,
                    payload_json,
                    str(destination_payload.get('alert_id') or '') or None,
                    str(destination_payload.get('tenant_id') or 'tenant-default'),
                    str(destination_payload.get('event_kind') or 'active'),
                    destination_key,
                    _delivery_priority(destination_payload),
                ),
            ).fetchone()
            if inserted:
                alert_id = str(destination_payload.get('alert_id') or '') or None
                _record_alert_activity(
                    db_connection,
                    alert_id,
                    'NOTIFICATION_QUEUED',
                    {
                        'channel': normalized_channel,
                        'event_kind': str(destination_payload.get('event_kind') or 'active'),
                        'destination_key': destination_key,
                        'status': 'queued',
                    },
                )
        if owns_connection:
            db_connection.commit()
    except Exception:
        if owns_connection:
            db_connection.rollback()
        raise
    finally:
        if owns_connection:
            db_connection.close()

def enqueue_alert_deliveries( deliveries: list[tuple[str, str, dict]],  *,  connection,) -> None:
    """Persist a bounded batch of non-email alert delivery requests.

    The caller owns the connection and its transaction. Duplicate delivery
    keys are ignored (the first occurrence wins), and queued activities are
    written only for outbox rows inserted by this call.
    """
    if connection is None:
        raise TypeError("connection is required and must be owned by the caller")
    if not isinstance(deliveries, list):
        raise TypeError("deliveries must be a list of (delivery_key, channel, payload) tuples")
    prepared: list[dict[str, Any]] = []
    seen_delivery_keys: set[str] = set()
    for delivery in deliveries:
        if not isinstance(delivery, tuple) or len(delivery) != 3:
            raise TypeError("each delivery must be a (delivery_key, channel, payload) tuple")
        delivery_key, channel, payload = delivery
        normalized_key = str(delivery_key or "").strip()
        normalized_channel = str(channel or "").strip()
        if not normalized_key or len(normalized_key) > 512:
            raise ValueError("delivery_key must contain between 1 and 512 characters")
        if normalized_channel not in _ALLOWED_CHANNELS:
            raise ValueError(f"channel must be one of {sorted(_ALLOWED_CHANNELS)}")
        if normalized_channel == "email":
            raise ValueError( "email deliveries must use enqueue_alert_delivery for profile fan-out")
        if not isinstance(payload, dict):
            raise TypeError("payload must be a dictionary")
        # Validate and serialize every item before touching the borrowed
        # transaction, so a malformed later item cannot leave partial writes.
        safe_payload = _sanitize_payload_value(payload)
        payload_json = json.dumps(safe_payload, ensure_ascii=False, allow_nan=False)
        if normalized_key in seen_delivery_keys:
            continue
        seen_delivery_keys.add(normalized_key)
        prepared.append({
            "id": str(uuid.uuid4()),
            "delivery_key": normalized_key,
            "channel": normalized_channel,
            "payload_json": payload_json,
            "alert_id": str(payload.get("alert_id") or "") or None,
            "tenant_id": str(payload.get("tenant_id") or "tenant-default"),
            "event_kind": str(payload.get("event_kind") or "active"),
            "destination_key": str(payload.get("destination_key") or normalized_channel),
            "priority": _delivery_priority(payload),
        })
    for offset in range(0, len(prepared), _MAX_ENQUEUE_BATCH_SIZE):
        batch = prepared[offset:offset + _MAX_ENQUEUE_BATCH_SIZE]
        values_sql = ", ".join( "(?, ?, ?, ?::jsonb, ?, ?, ?, ?, ?)" for _ in batch)
        parameters = [
            value
            for delivery in batch
            for value in (
                delivery["id"],
                delivery["delivery_key"],
                delivery["channel"],
                delivery["payload_json"],
                delivery["alert_id"],
                delivery["tenant_id"],
                delivery["event_kind"],
                delivery["destination_key"],
                delivery["priority"],
            )
        ]
        inserted_rows = connection.execute(
            f"""
            INSERT INTO alert_delivery_outbox (
                id, delivery_key, channel, payload, alert_id, tenant_id,
                event_kind, destination_key, priority
            ) VALUES {values_sql}
            ON CONFLICT (delivery_key) DO NOTHING
            RETURNING alert_id, channel, event_kind, destination_key
            """,
            parameters,
        ).fetchall()
        activities = []
        for inserted_row in inserted_rows:
            inserted = dict(inserted_row)
            alert_id = str(inserted.get("alert_id") or "")
            if not alert_id:
                continue
            metadata_json = json.dumps(
                { "channel": inserted["channel"],  "event_kind": str(inserted["event_kind"] or "active"),  "destination_key": inserted["destination_key"],  "status": "queued",},
                ensure_ascii=False,
                allow_nan=False,
            )
            activities.append((  f"aact_{uuid.uuid4().hex[:16]}",  alert_id,  metadata_json, ))
        for activity_offset in range(0, len(activities), _MAX_ENQUEUE_BATCH_SIZE):
            activity_batch = activities[ activity_offset:activity_offset + _MAX_ENQUEUE_BATCH_SIZE]
            activity_values_sql = ", ".join( "(?, ?, 'NOTIFICATION_QUEUED', NULL, NULL, ?, clock_timestamp())"  for _ in activity_batch)
            activity_parameters = [ value  for activity in activity_batch  for value in activity]
            connection.execute(
                f"""
                INSERT INTO alert_activity (
                    id, alert_id, event_type, from_state, to_state,
                    metadata_json, created_at
                ) VALUES {activity_values_sql}
                """,
                activity_parameters,
            )

def _claim_deliveries(*, limit: int, worker_id: str) -> list[dict[str, Any]]:
    connection = get_db_connection()
    try:
        # Any expired lease at the retry ceiling is terminal. This also covers
        # a worker that died during its final permitted delivery attempt.
        connection.execute(
            """
            UPDATE alert_delivery_outbox
               SET status = 'failed', lease_owner = '', lease_until = NULL,
                   last_error = 'delivery retry limit exhausted after lease expiry',
                   completed_at = clock_timestamp(), updated_at = clock_timestamp()
             WHERE attempts >= max_attempts
               AND (status = 'pending' OR
                    (status = 'processing' AND lease_until <= clock_timestamp()))
            """
        )
        claimed = connection.execute(
            """
            WITH ready AS (
                SELECT id
                  FROM alert_delivery_outbox
                 WHERE attempts < max_attempts
                   AND ((status = 'pending' AND available_at <= clock_timestamp())
                     OR (status = 'processing' AND lease_until <= clock_timestamp()))
                 ORDER BY available_at, created_at, id
                 LIMIT ?
                 FOR UPDATE SKIP LOCKED
            )
            UPDATE alert_delivery_outbox AS delivery
               SET status = 'processing',
                   attempts = delivery.attempts + 1,
                   lease_owner = ?,
                   lease_until = clock_timestamp() + (? * INTERVAL '1 second'),
                   updated_at = clock_timestamp()
              FROM ready
             WHERE delivery.id = ready.id
            RETURNING delivery.id, delivery.delivery_key, delivery.channel,
                      delivery.payload, delivery.attempts, delivery.max_attempts,
                      delivery.alert_id, delivery.tenant_id, delivery.event_kind,
                      delivery.destination_key, delivery.dispatch_generation,
                      delivery.priority
            """,
            (limit, worker_id, _LEASE_SECONDS),
        ).fetchall()
        items = [dict(row) for row in claimed]
        for item in items:
            _record_delivery_attempt(
                connection,
                delivery_id=str(item['id']),
                alert_id=str(item.get('alert_id') or '') or None,
                tenant_id=str(item.get('tenant_id') or 'tenant-default'),
                channel=str(item.get('channel') or ''),
                event_kind=str(item.get('event_kind') or 'active'),
                attempt_no=int(item.get('attempts') or 1),
                status='sending',
            )
        connection.commit()
        return items
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def _claim_delivery_by_generation( *,  delivery_id: str,  dispatch_generation: int,  worker_id: str,) -> dict[str, Any] | None:
    """Atomically claim one exact broker message and record its attempt."""
    connection = get_db_connection()
    try:
        claimed = connection.execute(
            """
            UPDATE alert_delivery_outbox
               SET status = 'processing',
                   attempts = attempts + 1,
                   lease_owner = ?,
                   lease_until = clock_timestamp() + (? * INTERVAL '1 second'),
                   updated_at = clock_timestamp()
             WHERE id = ?
               AND dispatch_generation = ?
               AND status = 'pending'
               AND available_at <= clock_timestamp()
               AND attempts < max_attempts
            RETURNING id, delivery_key, channel, payload, attempts, max_attempts,
                      alert_id, tenant_id, event_kind, destination_key,
                      dispatch_generation, priority
            """,
            (worker_id, _LEASE_SECONDS, delivery_id, dispatch_generation),
        ).fetchone()
        if not claimed:
            connection.commit()
            return None
        delivery = dict(claimed)
        _record_delivery_attempt(
            connection,
            delivery_id=str(delivery['id']),
            alert_id=str(delivery.get('alert_id') or '') or None,
            tenant_id=str(delivery.get('tenant_id') or 'tenant-default'),
            channel=str(delivery.get('channel') or ''),
            event_kind=str(delivery.get('event_kind') or 'active'),
            attempt_no=int(delivery.get('attempts') or 1),
            status='sending',
        )
        connection.commit()
        return delivery
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def recover_expired_alert_delivery_leases(*, limit: int = 100) -> dict[str, int]:
    """Fence executions whose PostgreSQL lease expired and schedule a new generation."""
    try:
        claim_limit = max(0, min(500, int(limit)))
    except (TypeError, ValueError) as exc:
        raise ValueError("limit must be an integer") from exc
    counts = {"recovered": 0, "failed": 0}
    if claim_limit == 0:
        return counts
    connection = get_db_connection()
    try:
        rows = connection.execute(
            """
            SELECT id, alert_id, tenant_id, channel, event_kind, attempts,
                   max_attempts, dispatch_generation, status
              FROM alert_delivery_outbox
             WHERE (status = 'processing' AND lease_until <= clock_timestamp())
                OR (status = 'pending' AND attempts >= max_attempts
                    AND available_at <= clock_timestamp())
             ORDER BY COALESCE(lease_until, available_at), created_at, id
             LIMIT ?
             FOR UPDATE SKIP LOCKED
            """,
            (claim_limit,),
        ).fetchall()
        for raw_row in rows:
            row = dict(raw_row)
            delivery_id = str(row['id'])
            attempt = int(row.get('attempts') or 0)
            max_attempts = int(row.get('max_attempts') or 1)
            generation = int(row.get('dispatch_generation') or 1)
            expired_execution = str(row.get('status') or '') == 'processing'
            terminal = not expired_execution or attempt >= max_attempts
            error_code = ( 'worker_lease_expired_retry_limit'  if terminal and expired_execution  else 'delivery_retry_limit_exhausted'  if terminal  else 'worker_lease_expired')
            common = ( delivery_id,  attempt,)
            if terminal:
                connection.execute(
                    """
                    UPDATE alert_delivery_outbox
                       SET status = 'failed', lease_owner = '', lease_until = NULL,
                           dispatch_generation = dispatch_generation + 1,
                           publish_lease_owner = '', publish_lease_until = NULL,
                           published_at = NULL, last_error = ?,
                           completed_at = clock_timestamp(), updated_at = clock_timestamp()
                     WHERE id = ?
                    """,
                    (error_code, delivery_id),
                )
                if expired_execution:
                    connection.execute(
                        """
                        UPDATE alert_delivery_attempts
                           SET status = 'failed', error_code = ?, error_summary = ?,
                               finished_at = clock_timestamp()
                         WHERE delivery_id = ? AND attempt_no = ? AND status = 'sending'
                        """,
                        (error_code, error_code, *common),
                    )
                _record_alert_activity(
                    connection,
                    str(row.get('alert_id') or '') or None,
                    'NOTIFICATION_FAILED',
                    {
                        'channel': str(row.get('channel') or ''),
                        'event_kind': str(row.get('event_kind') or 'active'),
                        'attempt': attempt,
                        'status': 'failed',
                        'error_code': error_code,
                        'retryable': expired_execution,
                        'will_retry': False,
                    },
                )
                counts['failed'] += 1
                continue
            backoff_seconds = min(3600, 5 * (2 ** max(0, attempt - 1)))
            connection.execute(
                """
                UPDATE alert_delivery_outbox
                   SET status = 'pending', lease_owner = '', lease_until = NULL,
                       dispatch_generation = dispatch_generation + 1,
                       publish_redrive_count = 0,
                       available_at = clock_timestamp() + (? * INTERVAL '1 second'),
                       publish_available_at = clock_timestamp() + (? * INTERVAL '1 second'),
                       publish_lease_owner = '', publish_lease_until = NULL,
                       published_at = NULL, last_error = ?, updated_at = clock_timestamp()
                 WHERE id = ? AND dispatch_generation = ?
                """,
                (backoff_seconds, backoff_seconds, error_code, delivery_id, generation),
            )
            connection.execute(
                """
                UPDATE alert_delivery_attempts
                   SET status = 'retrying', error_code = ?, error_summary = ?,
                       finished_at = clock_timestamp()
                 WHERE delivery_id = ? AND attempt_no = ? AND status = 'sending'
                """,
                (error_code, error_code, *common),
            )
            _record_alert_activity(
                connection,
                str(row.get('alert_id') or '') or None,
                'NOTIFICATION_RETRYING',
                {
                    'channel': str(row.get('channel') or ''),
                    'event_kind': str(row.get('event_kind') or 'active'),
                    'attempt': attempt,
                    'status': 'retrying',
                    'error_code': error_code,
                    'retryable': True,
                    'will_retry': True,
                },
            )
            counts['recovered'] += 1
        connection.commit()
        return counts
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def _deliver(row: dict[str, Any]) -> None:
    payload = row["payload"]
    if isinstance(payload, str):
        payload = json.loads(payload)
    if row["channel"] == "global_webhook":
        from core.config import settings
        from services.notification_service import _post_json
        webhook_url = (settings.ALERT_NOTIFY_WEBHOOK_URL or "").strip()
        if not webhook_url:
            raise _DeliveryAttemptError("global_webhook_unconfigured")
        outbound_payload = {
            key: value
            for key, value in payload.items()
            if key not in {
                'alert_id', 'tenant_id', 'event_kind', 'rule_id',
                'destination_key', 'first_occurrence', 'last_occurrence',
                'duration_seconds', 'impact_window', 'alert_count', 'lang',
            }
        }
        ok, _response_body = _post_json(webhook_url, outbound_payload)
        if not ok:
            raise _DeliveryAttemptError("global_webhook_delivery_failed")
        return
    if row["channel"] == "grafana_feishu":
        import os
        from services.notification_service import send_feishu
        webhook_url = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
        if not webhook_url:
            raise _DeliveryAttemptError("feishu_webhook_unconfigured", retryable=False)
        ok, _response_body = send_feishu(webhook_url, payload)
        if not ok:
            raise _DeliveryAttemptError("feishu_webhook_delivery_failed")
        return
    if row["channel"] == "workspace":
        from services import notification_service
        if not notification_service.automatic_notifications_enabled():
            return
        tenant_id = str(payload.get("tenant_id") or "").strip()
        if not tenant_id:
            raise _DeliveryAttemptError("workspace_tenant_missing")
        results = notification_service.dispatch_to_tenant_users( payload,  tenant_id,  raise_on_error=True,)
        row['_recipient_count'] = sum(int(result.get('recipient_count') or 0) for result in results)
        if any(not result.get("success", False) for result in results):
            first_error = next( (str(result.get('error') or '').strip() for result in results if not result.get('success', False)),  '',)
            error_code = first_error or "workspace_delivery_failed"
            raise _DeliveryAttemptError(
                error_code,
                retryable=error_code not in {
                    'feishu_unconfigured', 'dingtalk_unconfigured', 'wechat_unconfigured',
                    'email_no_recipients', 'smtp_config_missing', 'smtp_auth_failed',
                    'smtp_tls_failed', 'smtp_invalid_recipient', 'smtp_recipient_rejected',
                    'notification_group_invalid', 'notification_group_tenant_missing',
                    'notification_group_no_recipients',
                },
            )
        return
    if row["channel"] in {"feishu", "dingtalk", "wechat", "email"}:
        from services import notification_service
        if not notification_service.automatic_notifications_enabled():
            return
        tenant_id = str(payload.get("tenant_id") or row.get("tenant_id") or "tenant-default").strip()
        if not tenant_id:
            raise _DeliveryAttemptError("notification_tenant_missing", retryable=False)
        dispatch_payload = payload
        if row["channel"] == "email":
            gate = _check_email_storm_gate(tenant_id)
            if gate == "block":
                raise _DeliveryAttemptError("email_storm_rate_limited", retryable=False)
            if gate == "notice":
                dispatch_payload = {
                    **payload,
                    "title": "告警邮件风暴限流提示",
                    "severity": "warning",
                    "message": "5 分钟内告警邮件已达到发送上限，为避免邮箱轰炸已自动暂停邮件推送 10 分钟；所有告警仍实时记录在平台告警中心，请登录平台集中处理。",
                }
        results = notification_service.dispatch_to_tenant_users(
            dispatch_payload,
            tenant_id,
            channels={str(row["channel"]).strip().lower()},
            profile_id=(str(row.get('destination_key') or '').strip() or None)
            if row["channel"] == "email" and str(row.get('destination_key') or '').strip() not in {'', 'email'} else None,
            legacy_primary=(row["channel"] == "email" and str(row.get('destination_key') or '').strip() in {'', 'email'}),
            raise_on_error=True,
        )
        row['_recipient_count'] = sum(int(result.get('recipient_count') or 0) for result in results)
        if not results:
            unconfigured_code = 'email_no_recipients' if row['channel'] == 'email' else f"{row['channel']}_unconfigured"
            raise _DeliveryAttemptError(unconfigured_code, retryable=False)
        failures = [result for result in results if not result.get("success", False)]
        if failures:
            first_error = str(failures[0].get('error') or '').strip() or f"{row['channel']}_delivery_failed"
            non_retryable = first_error in {
                'smtp_config_missing', 'email_no_recipients', 'smtp_invalid_recipient',
                'smtp_auth_failed', 'smtp_tls_failed', 'smtp_recipient_rejected',
                'feishu_unconfigured', 'dingtalk_unconfigured', 'wechat_unconfigured',
                'notification_group_invalid', 'notification_group_tenant_missing',
                'notification_group_no_recipients',
            }
            raise _DeliveryAttemptError(first_error, retryable=not non_retryable)
        return
    # The database check constraint protects persisted rows; keep a fail-closed
    # branch here in case data was modified outside the application.
    raise _DeliveryAttemptError("unsupported_delivery_channel", retryable=False)

def process_alert_delivery_by_generation( *,  delivery_id: str,  dispatch_generation: int,  worker_id: str,) -> str:
    """Execute exactly one broker message after a fenced PostgreSQL claim.

    Duplicate or stale-generation messages are harmless and do not increment
    business attempts. Business backoff and final state remain PostgreSQL-only.
    """
    normalized_delivery_id = str(delivery_id or '').strip()
    normalized_worker_id = str(worker_id or '').strip()
    generation = int(dispatch_generation)
    if not normalized_delivery_id:
        raise ValueError('delivery_id is required')
    if not normalized_worker_id:
        raise ValueError('worker_id is required')
    if generation < 1:
        raise ValueError('dispatch_generation must be positive')
    delivery = _claim_delivery_by_generation( delivery_id=normalized_delivery_id,  dispatch_generation=generation,  worker_id=normalized_worker_id,)
    if delivery is None:
        return 'ignored'
    payload = delivery.get('payload')
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except (TypeError, ValueError):
            payload = {}
    if not isinstance(payload, dict):
        payload = {}
    recipient_count = int(payload.get('recipient_count') or 0)
    try:
        _deliver(delivery)
    except Exception as exc:
        error_summary = _safe_failure_summary(exc)
        logger.warning( "Monitoring alert delivery %s failed (%s)",  normalized_delivery_id,  error_summary,)
        outcome = _finish_delivery(
            delivery_id=normalized_delivery_id,
            worker_id=normalized_worker_id,
            dispatch_generation=generation,
            success=False,
            attempt=int(delivery['attempts']),
            max_attempts=int(delivery['max_attempts']),
            alert_id=str(delivery.get('alert_id') or '') or None,
            tenant_id=str(delivery.get('tenant_id') or 'tenant-default'),
            channel=str(delivery.get('channel') or ''),
            event_kind=str(delivery.get('event_kind') or 'active'),
            recipient_count=int(delivery.get('_recipient_count') or recipient_count),
            retryable=bool(getattr(exc, 'retryable', True)),
            error_summary=error_summary,
        )
    else:
        outcome = _finish_delivery(
            delivery_id=normalized_delivery_id,
            worker_id=normalized_worker_id,
            dispatch_generation=generation,
            success=True,
            attempt=int(delivery['attempts']),
            max_attempts=int(delivery['max_attempts']),
            alert_id=str(delivery.get('alert_id') or '') or None,
            tenant_id=str(delivery.get('tenant_id') or 'tenant-default'),
            channel=str(delivery.get('channel') or ''),
            event_kind=str(delivery.get('event_kind') or 'active'),
            recipient_count=int(delivery.get('_recipient_count') or recipient_count),
        )
    return outcome or 'lease_lost'

def _safe_failure_summary(exc: Exception) -> str:
    if isinstance(exc, _DeliveryAttemptError):
        return exc.code
    return f"delivery_attempt_failed:{type(exc).__name__}"

def _finish_delivery(
    *,
    delivery_id: str,
    worker_id: str,
    dispatch_generation: int | None = None,
    success: bool,
    attempt: int,
    max_attempts: int,
    alert_id: str | None = None,
    tenant_id: str = 'tenant-default',
    channel: str = '',
    event_kind: str = 'active',
    recipient_count: int = 0,
    retryable: bool = True,
    error_summary: str = "",
) -> str | None:
    """Release a delivery only while its lease and dispatch generation match."""
    connection = get_db_connection()
    generation_clause = " AND dispatch_generation = ?" if dispatch_generation is not None else ""
    try:
        if success:
            result = connection.execute(
                f"""
                UPDATE alert_delivery_outbox
                   SET status = 'succeeded', lease_owner = '', lease_until = NULL,
                       last_error = '', completed_at = clock_timestamp(),
                       updated_at = clock_timestamp()
                 WHERE id = ? AND status = 'processing' AND lease_owner = ?
                       {generation_clause}
                """,
                (delivery_id, worker_id, *((dispatch_generation,) if dispatch_generation is not None else ())),
            )
            if int(result.rowcount or 0) != 1:
                connection.rollback()
                return None
            _record_delivery_attempt(
                connection,
                delivery_id=delivery_id,
                alert_id=alert_id,
                tenant_id=tenant_id,
                channel=channel,
                event_kind=event_kind,
                attempt_no=attempt,
                status='succeeded',
                recipient_count=recipient_count,
            )
            _record_alert_activity(
                connection,
                alert_id,
                'NOTIFICATION_SENT',
                { 'channel': channel,  'event_kind': event_kind,  'attempt': attempt,  'status': 'succeeded',  'recipient_count': max(0, int(recipient_count or 0)),},
            )
            connection.commit()
            return "succeeded"
        import os
        retry_cap = max(1, int(os.environ.get("ALERT_DELIVERY_MAX_ATTEMPTS", "3") or "3"))
        effective_max = min(max_attempts, retry_cap)
        terminal = (not retryable) or attempt >= effective_max
        backoff_seconds = min(300, 30 * (4 ** max(0, attempt - 1)))
        if terminal:
            result = connection.execute(
                f"""
                UPDATE alert_delivery_outbox
                   SET status = 'failed', lease_owner = '', lease_until = NULL,
                       last_error = ?, completed_at = clock_timestamp(),
                       updated_at = clock_timestamp(),
                       dispatch_generation = dispatch_generation + 1,
                       publish_lease_owner = '', publish_lease_until = NULL,
                       published_at = NULL
                 WHERE id = ? AND status = 'processing' AND lease_owner = ?
                       {generation_clause}
                """,
                (error_summary, delivery_id, worker_id, *((dispatch_generation,) if dispatch_generation is not None else ())),
            )
        else:
            result = connection.execute(
                f"""
                UPDATE alert_delivery_outbox
                   SET status = 'pending', lease_owner = '', lease_until = NULL,
                       available_at = clock_timestamp() + (? * INTERVAL '1 second'),
                       publish_available_at = clock_timestamp() + (? * INTERVAL '1 second'),
                       last_error = ?, updated_at = clock_timestamp(),
                       dispatch_generation = dispatch_generation + 1,
                       publish_redrive_count = 0,
                       publish_lease_owner = '', publish_lease_until = NULL,
                       published_at = NULL
                 WHERE id = ? AND status = 'processing' AND lease_owner = ?
                       {generation_clause}
                """,
                (backoff_seconds, backoff_seconds, error_summary, delivery_id, worker_id,  *((dispatch_generation,) if dispatch_generation is not None else ())),
            )
        if int(result.rowcount or 0) != 1:
            connection.rollback()
            return None
        skipped = error_summary in {
            'smtp_config_missing', 'email_no_recipients', 'smtp_invalid_recipient',
            'email_storm_rate_limited',
            'feishu_unconfigured', 'feishu_webhook_unconfigured',
            'dingtalk_unconfigured', 'wechat_unconfigured',
            'notification_group_no_recipients',
        }
        status = 'skipped' if terminal and skipped else 'failed' if terminal else 'retrying'
        _record_delivery_attempt(
            connection,
            delivery_id=delivery_id,
            alert_id=alert_id,
            tenant_id=tenant_id,
            channel=channel,
            event_kind=event_kind,
            attempt_no=attempt,
            status=status,
            error_code=error_summary,
            error_summary=error_summary,
            recipient_count=recipient_count,
        )
        _record_alert_activity(
            connection,
            alert_id,
            'NOTIFICATION_SKIPPED' if status == 'skipped' else 'NOTIFICATION_FAILED' if terminal else 'NOTIFICATION_RETRYING',
            {
                'channel': channel,
                'event_kind': event_kind,
                'attempt': attempt,
                'status': status,
                'error_code': error_summary,
                'retryable': bool(retryable),
                'will_retry': not terminal,
                'recipient_count': max(0, int(recipient_count or 0)),
            },
        )
        connection.commit()
        return "failed" if terminal else "retried"
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

def process_alert_delivery_outbox(*, limit: int = 20) -> dict[str, int]:
    """Claim and dispatch a bounded batch, persisting retry and terminal state.

    PostgreSQL row locks with ``SKIP LOCKED`` prevent concurrent workers from
    claiming the same live row. Processing rows with expired leases are
    reclaimable after a worker restart. Retry delays grow exponentially from
    five seconds and cap at one hour; after eight attempts, failures remain
    queryable with status ``failed``.
    """
    try:
        claim_limit = max(0, min(_MAX_CLAIM_LIMIT, int(limit)))
    except (TypeError, ValueError) as exc:
        raise ValueError("limit must be an integer") from exc
    counts = {"claimed": 0, "succeeded": 0, "retried": 0, "failed": 0}
    if claim_limit == 0:
        return counts
    worker_id = str(uuid.uuid4())
    deliveries = _claim_deliveries(limit=claim_limit, worker_id=worker_id)
    counts["claimed"] = len(deliveries)
    for delivery in deliveries:
        delivery_payload = delivery.get('payload')
        if isinstance(delivery_payload, str):
            try:
                delivery_payload = json.loads(delivery_payload)
            except (TypeError, ValueError):
                delivery_payload = {}
        if not isinstance(delivery_payload, dict):
            delivery_payload = {}
        recipient_count = int(delivery_payload.get('recipient_count') or delivery.get('_recipient_count') or 0)
        try:
            try:
                _deliver(delivery)
            except Exception as exc:
                error_summary = _safe_failure_summary(exc)
                logger.warning( "Monitoring alert delivery %s failed (%s)",  delivery["id"],  error_summary,)
                outcome = _finish_delivery(
                    delivery_id=str(delivery["id"]),
                    worker_id=worker_id,
                    success=False,
                    attempt=int(delivery["attempts"]),
                    max_attempts=int(delivery["max_attempts"]),
                    alert_id=str(delivery.get('alert_id') or '') or None,
                    tenant_id=str(delivery.get('tenant_id') or 'tenant-default'),
                    channel=str(delivery.get('channel') or ''),
                    event_kind=str(delivery.get('event_kind') or 'active'),
                    recipient_count=recipient_count,
                    retryable=bool(getattr(exc, 'retryable', True)),
                    error_summary=error_summary,
                )
            else:
                outcome = _finish_delivery(
                    delivery_id=str(delivery["id"]),
                    worker_id=worker_id,
                    success=True,
                    attempt=int(delivery["attempts"]),
                    max_attempts=int(delivery["max_attempts"]),
                    alert_id=str(delivery.get('alert_id') or '') or None,
                    tenant_id=str(delivery.get('tenant_id') or 'tenant-default'),
                    channel=str(delivery.get('channel') or ''),
                    event_kind=str(delivery.get('event_kind') or 'active'),
                    recipient_count=recipient_count,
                )
        except Exception as exc:
            # A delivery whose state update could not be persisted remains
            # leased; the next worker can safely recover it after expiry.
            logger.warning( "Could not persist the outcome for monitoring delivery %s (%s)",  delivery["id"],  type(exc).__name__,)
            outcome = None
        if outcome in counts:
            counts[outcome] += 1
    return counts
