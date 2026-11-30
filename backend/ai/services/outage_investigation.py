"""Time-bounded, scope-aware outage evidence retrieval for Nexora Copilot.

Restores the two symbols that `local_router.py` and `assistant.py` import at
module load time (`is_outage_question`, `investigate_outage`); their absence
previously made this module fail to import and crashed the normal chat
entrypoint on first use.

Design:
1. ``is_outage_question`` deterministically recognizes "why did <device> go
   down last night / this morning" style questions, without hijacking a
   plain online/offline status check.
2. ``investigate_outage`` resolves the target device through the existing
   RBAC-aware entity-context resolver (so site isolation / revoked-session
   behavior matches every other local module), resolves an explicit
   Shanghai-time investigation window ("昨晚" = yesterday 18:00 to today
   06:00, "凌晨" = 00:00–06:00, "早上" = 06:00–12:00; an in-progress
   interval ends at "now"), and reads
   alerts, raw interface telemetry, actual change orders, and config backups
   for that device and window from PostgreSQL. Every answer explicitly separates confirmed facts
   (with their data source) from parts that could not be verified -- it
   never silently fills a read failure with an optimistic conclusion.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ai.security.sanitizer import sanitize_data
from ai.services import copilot_scope
from ai.services.entity_context import resolve_target_entities
from core.rbac import authorize_resource
from database.core import get_db_connection

logger = logging.getLogger(__name__)

# China Standard Time has no DST, so a fixed +8 offset is sufficient and
# avoids any dependency on the host's tzdata/zoneinfo availability.
_SHANGHAI_TZ = timezone(timedelta(hours=8))

_OUTAGE_MARKERS = (
    "掉线", "离线", "断线", "宕机", "down了", "down 了", "掉网", "断网",
    "失联", "连不上", "连不上了", "无法访问", "offline", "断开了",
)
_WHY_MARKERS = ("为什么", "为何", "怎么回事", "啥原因", "什么原因", "原因是", "排查一下")
_LAST_NIGHT_MARKERS = ("昨晚", "昨天晚上", "昨夜")
# NOTE: deliberately excludes bare recency words like "刚才"/"刚刚" -- those
# appear in plain status questions ("这台设备刚刚掉线了吗") that must NOT be
# hijacked into a full investigation; only a concrete time-window reference
# ("今早"/"今天凌晨"/"凌晨") counts as an explicit investigation time marker.
_EARLY_MORNING_MARKERS = ("今天凌晨", "凌晨")
_MORNING_MARKERS = ("今早", "今天早上")
_OUTAGE_CHANGE_FOLLOWUP_PERIOD_MARKERS = (
    "同期", "同一时间", "同一时段", "那段时间", "这段时间", "调查期间", "期间", "当时",
)
_OUTAGE_CHANGE_FOLLOWUP_CHANGE_MARKERS = ("变更", "工单", "改动", "调整", "修改")
_OUTAGE_CONTEXT_TTL = timedelta(hours=1)
_MAX_SAVED_WINDOW_DURATION = timedelta(hours=24)

_MAX_ALERT_ROWS = 30
_MAX_INTERFACE_ROWS = 30
_MAX_TELEMETRY_ROWS = 30
_MAX_BACKUP_ROWS = 10
_MAX_CHANGE_ORDER_ROWS = 20
_MAX_EVIDENCE_IDS = 40


def _utc_datetime(value: Any) -> Optional[datetime]:
    """Parse a stored timestamp, treating legacy naive values as UTC."""
    if value is None or value == "":
        return None
    try:
        parsed = value if isinstance(value, datetime) else datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _iso_utc(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat()


def _display_timestamp(value: Any, *, explicit_utc: bool = False) -> str:
    parsed = _utc_datetime(value)
    if parsed is None:
        return str(value or "-")
    rendered = parsed.strftime("%Y-%m-%d %H:%M:%S")
    return f"{rendered} UTC" if explicit_utc else rendered


def _source_evidence(
    *,
    source: str,
    status: str,
    evidence_ids: List[Any],
    scope: Dict[str, Any],
    observed_at: datetime,
    latest_data_at: Optional[datetime],
    coverage: Dict[str, Any],
    truncated: bool = False,
    error_code: Optional[str] = None,
) -> Dict[str, Any]:
    latest_iso = _iso_utc(latest_data_at)
    age_seconds = None
    if latest_data_at is not None:
        age_seconds = max(0, int((observed_at.astimezone(timezone.utc) - latest_data_at).total_seconds()))
    bounded_ids = [str(item) for item in evidence_ids if item not in (None, "")][:_MAX_EVIDENCE_IDS]
    return {
        "status": status,
        "evidence_ids": bounded_ids,
        "scope": dict(scope),
        "source": source,
        "observed_at": _iso_utc(observed_at),
        "freshness": {
            "latest_data_at": latest_iso,
            "age_seconds": age_seconds,
            "basis": "newest matching row or sample timestamp" if latest_data_at is not None else "no matching timestamp",
        },
        "coverage": dict(coverage),
        "truncated": bool(truncated),
        "error_code": error_code,
    }


def _read_status(*, failed: bool, row_count: int, truncated: bool = False) -> str:
    if failed:
        return "error"
    if truncated:
        return "partial"
    return "success" if row_count else "empty"


def _value_text(value: Any) -> str:
    return "-" if value is None or value == "" else str(value)


def is_outage_question(message: str) -> bool:
    """Detect a device-outage / why-did-it-go-down investigation question.

    Requires an outage marker PLUS either a reasoning marker ("为什么...")
    or an explicit time reference ("昨晚"/"凌晨"), so a plain status check
    like "有没有离线设备" (routed through module_bus / asset analysis
    elsewhere) is not hijacked into this investigation path.
    """
    msg = " ".join(str(message or "").strip().split())
    if not msg:
        return False
    lower = msg.lower()
    if not any(m in lower for m in _OUTAGE_MARKERS):
        return False
    has_why = any(m in lower for m in _WHY_MARKERS)
    has_time = any(m in lower for m in _LAST_NIGHT_MARKERS + _EARLY_MORNING_MARKERS + _MORNING_MARKERS)
    return has_why or has_time


def is_outage_change_followup(message: str) -> bool:
    """Recognize a same-window change question that continues an outage inquiry."""
    lower = " ".join(str(message or "").strip().split()).lower()
    return bool(
        lower
        and any(marker in lower for marker in _OUTAGE_CHANGE_FOLLOWUP_PERIOD_MARKERS)
        and any(marker in lower for marker in _OUTAGE_CHANGE_FOLLOWUP_CHANGE_MARKERS)
    )


def _saved_outage_window(
    saved_ctx: Dict[str, Any], *, now: Optional[datetime] = None
) -> Optional[Dict[str, Any]]:
    """Return a recent investigation window only while its device scope still matches."""
    record = saved_ctx.get("last_outage_investigation") if isinstance(saved_ctx, dict) else None
    active_device = saved_ctx.get("active_device") if isinstance(saved_ctx, dict) else None
    if not isinstance(record, dict) or not isinstance(active_device, dict):
        return None

    device_id = str(record.get("device_id") or "").strip()
    active_device_id = str(active_device.get("id") or active_device.get("device_id") or "").strip()
    start = _utc_datetime(record.get("window_start"))
    end = _utc_datetime(record.get("window_end"))
    created_at = _utc_datetime(record.get("created_at"))
    expires_at = _utc_datetime(record.get("expires_at"))
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    if (
        not device_id
        or device_id != active_device_id
        or start is None
        or end is None
        or created_at is None
        or expires_at is None
        or end <= start
        or end - start > _MAX_SAVED_WINDOW_DURATION
        or created_at > current + timedelta(minutes=5)
        or expires_at <= current
        or expires_at <= created_at
        or expires_at - created_at > _OUTAGE_CONTEXT_TTL + timedelta(minutes=5)
        or start > current + timedelta(minutes=5)
        or end > current + timedelta(minutes=5)
    ):
        return None

    current_scope = copilot_scope.current_scope()
    current_fingerprint = (
        copilot_scope.scope_fingerprint(current_scope) if current_scope is not None else None
    )
    if record.get("scope_fingerprint") != current_fingerprint:
        return None
    if current_scope is not None and not copilot_scope.visible_device(device_id):
        return None

    start_local = start.astimezone(_SHANGHAI_TZ)
    end_local = end.astimezone(_SHANGHAI_TZ)
    label = str(record.get("window_label") or "").strip() or (
        f"{start_local.strftime('%m-%d %H:%M')} 至 {end_local.strftime('%m-%d %H:%M')}（上海时间）"
    )
    return {"device_id": device_id, "start": start, "end": end, "label": label}


def _resolve_time_window(message: str, now: Optional[datetime] = None) -> tuple[datetime, datetime, str]:
    """Resolve the Shanghai-time investigation window and a human label.

    Convention: "昨晚" = yesterday 18:00 to today 06:00, "凌晨" = 00:00
    to 06:00, and "早上" = 06:00 to 12:00, all in Asia/Shanghai. A query
    made before the selected interval's end truncates at "now"; it never
    extends beyond the named daypart.
    """
    current = now or datetime.now(_SHANGHAI_TZ)
    if current.tzinfo is None:
        current = current.replace(tzinfo=_SHANGHAI_TZ)

    lower = str(message or "").lower()
    anchor_day = current.date()
    if any(marker in lower for marker in _LAST_NIGHT_MARKERS):
        start = datetime.combine(anchor_day - timedelta(days=1), datetime.min.time(), tzinfo=_SHANGHAI_TZ) + timedelta(hours=18)
        end = datetime.combine(anchor_day, datetime.min.time(), tzinfo=_SHANGHAI_TZ) + timedelta(hours=6)
        if current < end:
            end = current
    elif any(marker in lower for marker in _EARLY_MORNING_MARKERS):
        start = datetime.combine(anchor_day, datetime.min.time(), tzinfo=_SHANGHAI_TZ)
        end = start + timedelta(hours=6)
        if current < end:
            end = current
    elif any(marker in lower for marker in _MORNING_MARKERS):
        morning_start = datetime.combine(anchor_day, datetime.min.time(), tzinfo=_SHANGHAI_TZ) + timedelta(hours=6)
        morning_end = morning_start + timedelta(hours=6)
        if current < morning_start:
            # Before 06:00, "this morning" refers to the elapsed portion of
            # the overnight period rather than a future window.
            start = datetime.combine(anchor_day, datetime.min.time(), tzinfo=_SHANGHAI_TZ)
            end = current
        else:
            start = morning_start
            end = min(current, morning_end)
    else:
        raise ValueError("outage investigation requires an explicit time window")
    label = f"{start.strftime('%m-%d %H:%M')} 至 {end.strftime('%m-%d %H:%M')}（上海时间）"
    return start, end, label


def investigate_outage(
    message: str,
    context: Dict[str, Any],
    saved_ctx: Dict[str, Any],
    *,
    reuse_saved_window: bool = False,
) -> Dict[str, Any]:
    """Query bounded local evidence; the caller decides whether synthesis needs a model."""
    context = context if isinstance(context, dict) else {}
    saved_ctx = saved_ctx if isinstance(saved_ctx, dict) else {}
    lower = str(message or "").lower()
    has_explicit_window = any(
        marker in lower
        for marker in _LAST_NIGHT_MARKERS + _EARLY_MORNING_MARKERS + _MORNING_MARKERS
    )
    is_followup = is_outage_change_followup(message)
    saved_window = (
        _saved_outage_window(saved_ctx)
        if reuse_saved_window and is_followup and not has_explicit_window
        else None
    )
    if reuse_saved_window and is_followup and not has_explicit_window and saved_window is None:
        return {
            "module": "outage_investigation", "status": "unknown", "matched_count": 0,
            "denied": False,
            "summary": "## 同期变更核查\n\n当前会话没有仍然有效且授权范围一致的上一条掉线调查，未查询设备或工单。请重新提供设备名称和时间范围。",
            "citations": [], "source_evidence": {}, "evidence": [], "entity_updates": {},
            "fact_note": "同期变更核查缺少有效的授权调查上下文",
        }

    resolution_message = message
    if is_followup and not any(marker in lower for marker in _OUTAGE_MARKERS):
        resolution_message = f"这台设备 {message}"
    entities = resolve_target_entities(resolution_message, saved_ctx)
    scope_mode = entities.get("scope_mode")
    device = entities.get("device")
    scope_label = entities.get("scope_label") or "当前授权范围"

    if scope_mode == "ambiguous":
        candidates = entities.get("ambiguous_candidates") or []
        names = "、".join(str(c.get("hostname") or c) for c in candidates[:8]) if candidates else ""
        return {
            "module": "outage_investigation", "status": "partial", "matched_count": 0,
            "denied": False,
            "summary": f"## 掉线调查\n\n当前有多个候选设备（{names or '未列出'}），无法确定具体指的是哪一台，请先明确设备名称或 IP 后再查询。",
            "citations": [], "source_evidence": {}, "evidence": [], "entity_updates": {},
            "fact_note": "掉线调查：目标设备歧义，待澄清",
        }
    if not device:
        return {
            "module": "outage_investigation", "status": "partial", "matched_count": 0,
            "denied": False,
            "summary": f"## 掉线调查\n\n未能从本次提问中确定具体目标设备（当前授权范围：{scope_label}）。请提供设备名称或 IP，或先查看该设备的资料卡后再追问。",
            "citations": [], "source_evidence": {}, "evidence": [], "entity_updates": {},
            "fact_note": "掉线调查：未解析到目标设备（或超出当前授权范围）",
        }
    try:
        if saved_window is not None:
            start = saved_window["start"].astimezone(_SHANGHAI_TZ)
            end = saved_window["end"].astimezone(_SHANGHAI_TZ)
            window_label = saved_window["label"]
        else:
            start, end, window_label = _resolve_time_window(message)
    except ValueError:
        return {
            "module": "outage_investigation", "status": "partial", "matched_count": 0,
            "denied": False,
            "summary": "## 掉线调查\n\n请补充故障发生时间，例如“昨晚”或“今天凌晨”，以便查询对应时间范围。",
            "citations": [], "source_evidence": {}, "evidence": [], "entity_updates": {},
            "fact_note": "掉线调查缺少明确时间范围，尚未查询数据",
        }

    start_utc, end_utc = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    start_iso, end_iso = start_utc.isoformat(), end_utc.isoformat()
    now = datetime.now(timezone.utc)
    device_id = str(device.get("id") or "")
    host_label = device.get("hostname") or device.get("ip_address") or scope_label
    base_scope = {"device_id": device_id, "window_start": start_iso, "window_end": end_iso}
    source_evidence: Dict[str, Dict[str, Any]] = {}

    alerts: List[Dict[str, Any]] = []
    alert_error = None
    alert_truncated = False
    try:
        with get_db_connection() as conn:
            raw_alerts = conn.execute(
                """
                SELECT id, created_at, resolved_at, severity, title, interface_name
                FROM alert_events
                WHERE device_id = ?
                  AND created_at <= ?
                  AND (resolved_at IS NULL OR resolved_at = '' OR resolved_at >= ?)
                ORDER BY created_at DESC LIMIT ?
                """,
                (device_id, end_iso, start_iso, _MAX_ALERT_ROWS + 1),
            ).fetchall()
        alert_truncated = len(raw_alerts) > _MAX_ALERT_ROWS
        for row in raw_alerts[:_MAX_ALERT_ROWS]:
            alerts.append({
                "id": str(row[0] or ""), "created_at": _display_timestamp(row[1]),
                "resolved_at": _display_timestamp(row[2]) if row[2] else "未恢复",
                "severity": str(row[3] or "-"), "title": str(row[4] or "-")[:80],
                "interface": str(row[5] or "-"), "_timestamp": _utc_datetime(row[1]),
            })
    except Exception as exc:
        logger.warning("Outage investigation alert query failed: %s", type(exc).__name__)
        alert_error = "ALERT_QUERY_FAILED"

    interfaces_rows: List[Dict[str, Any]] = []
    current_down_interfaces: List[Dict[str, Any]] = []
    interface_error = None
    interface_truncated = False
    try:
        with get_db_connection() as conn:
            raw_interfaces = conn.execute(
                """
                SELECT id, interface_name, admin_status, oper_status, last_flapped, description
                FROM interfaces WHERE device_id = ?
                ORDER BY last_flapped DESC LIMIT ?
                """,
                (device_id, _MAX_INTERFACE_ROWS + 1),
            ).fetchall()
        interface_truncated = len(raw_interfaces) > _MAX_INTERFACE_ROWS
        for row in raw_interfaces[:_MAX_INTERFACE_ROWS]:
            oper = str(row[3] or "-")
            flapped = _utc_datetime(row[4])
            in_window = bool(flapped and start_utc <= flapped <= end_utc)
            item = {
                "id": str(row[0] or ""), "interface": str(row[1] or "-"),
                "admin": str(row[2] or "-"), "oper": oper,
                "last_flapped": _display_timestamp(row[4]) if row[4] else "-",
                "desc": str(row[5] or "-"), "_timestamp": flapped,
            }
            if in_window:
                interfaces_rows.append(item)
            elif oper.lower() not in {"up", ""}:
                current_down_interfaces.append(item)
    except Exception as exc:
        logger.warning("Outage investigation interface snapshot query failed: %s", type(exc).__name__)
        interface_error = "INTERFACE_SNAPSHOT_QUERY_FAILED"

    telemetry_window_rows: List[Dict[str, Any]] = []
    telemetry_latest_rows: List[Dict[str, Any]] = []
    telemetry_window_error = None
    telemetry_latest_error = None
    telemetry_window_truncated = False
    telemetry_latest_truncated = False
    telemetry_columns = (
        "id, ts, interface_name, status, speed_mbps, in_bps, out_bps, bw_in_pct, bw_out_pct, "
        "in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards, fcs_errors, "
        "frame_too_long_errors, mac_rx_errors, symbol_errors, packet_counter_source, fcs_source"
    )
    try:
        with get_db_connection() as conn:
            raw_telemetry = conn.execute(
                f"""
                SELECT {telemetry_columns} FROM interface_telemetry_raw
                WHERE device_id = ? AND ts >= ? AND ts <= ?
                ORDER BY ts DESC, interface_name ASC, id DESC LIMIT ?
                """,
                (device_id, start_iso, end_iso, _MAX_TELEMETRY_ROWS + 1),
            ).fetchall()
        telemetry_window_truncated = len(raw_telemetry) > _MAX_TELEMETRY_ROWS
        telemetry_window_rows = [_telemetry_row(row) for row in raw_telemetry[:_MAX_TELEMETRY_ROWS]]
    except Exception as exc:
        logger.warning("Outage investigation interface telemetry query failed: %s", type(exc).__name__)
        telemetry_window_error = "INTERFACE_TELEMETRY_WINDOW_QUERY_FAILED"

    try:
        with get_db_connection() as conn:
            raw_latest = conn.execute(
                f"""
                SELECT DISTINCT ON (interface_name) {telemetry_columns}
                FROM interface_telemetry_raw WHERE device_id = ?
                ORDER BY interface_name, ts DESC, id DESC
                LIMIT ?
                """,
                (device_id, _MAX_TELEMETRY_ROWS + 1),
            ).fetchall()
        telemetry_latest_truncated = len(raw_latest) > _MAX_TELEMETRY_ROWS
        telemetry_latest_rows = [_telemetry_row(row) for row in raw_latest[:_MAX_TELEMETRY_ROWS]]
        telemetry_latest_rows.sort(key=lambda item: item.get("sampled_at_iso") or "", reverse=True)
    except Exception as exc:
        logger.warning("Outage investigation latest telemetry query failed: %s", type(exc).__name__)
        telemetry_latest_error = "INTERFACE_TELEMETRY_LATEST_QUERY_FAILED"

    backups: List[Dict[str, Any]] = []
    backup_error = None
    backup_truncated = False
    try:
        with get_db_connection() as conn:
            raw_backups = conn.execute(
                """
                SELECT id, config_type, backup_time
                FROM config_backups
                WHERE device_id = ? AND backup_time >= ? AND backup_time <= ?
                ORDER BY backup_time DESC LIMIT ?
                """,
                (device_id, start_iso, end_iso, _MAX_BACKUP_ROWS + 1),
            ).fetchall()
        backup_truncated = len(raw_backups) > _MAX_BACKUP_ROWS
        for row in raw_backups[:_MAX_BACKUP_ROWS]:
            backups.append({
                "id": str(row[0] or ""), "type": str(row[1] or "-"),
                "time": _display_timestamp(row[2]), "_timestamp": _utc_datetime(row[2]),
            })
    except Exception as exc:
        logger.warning("Outage investigation config backup query failed: %s", type(exc).__name__)
        backup_error = "CONFIG_BACKUP_QUERY_FAILED"

    # Read the resolved device scope before attempting any change-order query.
    device_scope: Optional[Dict[str, Any]] = None
    device_scope_error = None
    try:
        from ai.services import copilot_scope

        scope_sql, scope_params = copilot_scope.device_predicate("d")
        scope_clause = f" AND ({scope_sql})" if scope_sql else ""
        with get_db_connection() as conn:
            device_scope_row = conn.execute(
                """
                SELECT COALESCE(NULLIF(d.tenant_id, ''), 'tenant-default'),
                       COALESCE(d.site_id, ''), COALESCE(d.device_group_id, '')
                FROM devices d WHERE d.id = ?
                """ + scope_clause + " LIMIT 1",
                (device_id, *scope_params),
            ).fetchone()
        if device_scope_row is None:
            device_scope_error = "DEVICE_SCOPE_RESOLUTION_FAILED"
        else:
            device_scope = {
                "tenant_id": str(device_scope_row[0] or "tenant-default"),
                "site_id": str(device_scope_row[1] or "") or None,
                "device_group_id": str(device_scope_row[2] or "") or None,
            }
    except Exception as exc:
        logger.warning("Outage investigation device scope lookup failed: %s", type(exc).__name__)
        device_scope_error = "DEVICE_SCOPE_RESOLUTION_FAILED"

    resolved_scope = {**base_scope, **(device_scope or {})}
    scoped_change_order_scope = dict(resolved_scope)
    change_orders: List[Dict[str, Any]] = []
    change_order_error = None
    change_order_denied = False
    change_order_truncated = False
    change_order_read = False
    actor_context = context.get("user") if isinstance(context.get("user"), dict) else {}
    actor_id = str(actor_context.get("id") or context.get("user_id") or context.get("id") or "").strip()
    actor_roles = context.get("roles")
    if isinstance(actor_roles, str):
        actor_roles = [actor_roles]
    actor_role = str(actor_context.get("role") or context.get("role") or (
        actor_roles[0] if isinstance(actor_roles, (list, tuple)) and actor_roles else ""
    )).strip()
    actor = {
        **actor_context, "id": actor_id, "role": actor_role,
        "tenant_id": actor_context.get("tenant_id") or context.get("tenant_id"),
    }

    if device_scope_error:
        change_order_error = device_scope_error
    else:
        try:
            authorized = bool(actor_id and actor_role) and authorize_resource(
                actor, "change_order", "view",
                tenant_id=device_scope["tenant_id"],
                site_id=device_scope["site_id"],
                device_group_id=device_scope["device_group_id"],
            )
        except Exception as exc:
            logger.warning("Outage investigation change order authorization failed: %s", type(exc).__name__)
            authorized = False
            change_order_error = "CHANGE_ORDER_AUTHORIZATION_FAILED"

        if not authorized:
            change_order_denied = change_order_error is None
            if change_order_denied:
                change_order_error = "CHANGE_ORDER_SCOPE_DENIED"
        else:
            target_ip = str(device.get("ip_address") or "").strip()
            try:
                with get_db_connection() as conn:
                    raw_orders = conn.execute(
                        """
                        SELECT co.id, co.order_number, co.title, co.status,
                               co.scheduled_start, co.scheduled_end,
                               co.actual_start, co.actual_end, co.updated_at
                        FROM change_orders co
                        WHERE co.tenant_id = ?
                          AND EXISTS (
                              SELECT 1
                              FROM jsonb_array_elements(
                                  CASE
                                      WHEN jsonb_typeof(COALESCE(NULLIF(co.target_devices_json, ''), '[]')::jsonb) = 'array'
                                      THEN COALESCE(NULLIF(co.target_devices_json, ''), '[]')::jsonb
                                      ELSE '[]'::jsonb
                                  END
                              ) AS target_device(value)
                              WHERE target_device.value->>'id' = ?
                                 OR target_device.value->>'device_id' = ?
                                 OR target_device.value->>'ip_address' = ?
                                 OR target_device.value->>'ip' = ?
                          )
                          AND (
                              (
                                  NULLIF(co.actual_start, '') IS NOT NULL
                                  AND NULLIF(co.actual_start, '')::timestamptz <= ?::timestamptz
                                  AND (
                                      (NULLIF(co.actual_end, '') IS NOT NULL
                                       AND NULLIF(co.actual_end, '')::timestamptz >= ?::timestamptz)
                                      OR (
                                          NULLIF(co.actual_end, '') IS NULL
                                          AND co.status IN ('implementing', 'executing', 'rollback_in_progress')
                                      )
                                  )
                              )
                              OR (
                                  NULLIF(co.actual_end, '') IS NOT NULL
                                  AND NULLIF(co.actual_end, '')::timestamptz BETWEEN ?::timestamptz AND ?::timestamptz
                              )
                              OR (
                                  NULLIF(co.scheduled_start, '') IS NOT NULL
                                  AND NULLIF(co.scheduled_start, '')::timestamptz BETWEEN ?::timestamptz AND ?::timestamptz
                              )
                              OR (
                                  NULLIF(co.scheduled_end, '') IS NOT NULL
                                  AND NULLIF(co.scheduled_end, '')::timestamptz BETWEEN ?::timestamptz AND ?::timestamptz
                              )
                              OR (
                                  NULLIF(co.scheduled_start, '') IS NOT NULL
                                  AND NULLIF(co.scheduled_end, '') IS NOT NULL
                                  AND NULLIF(co.scheduled_start, '')::timestamptz <= ?::timestamptz
                                  AND NULLIF(co.scheduled_end, '')::timestamptz >= ?::timestamptz
                              )
                          )
                        ORDER BY COALESCE(NULLIF(co.actual_start, ''), NULLIF(co.actual_end, ''),
                                          NULLIF(co.scheduled_start, ''), NULLIF(co.scheduled_end, ''),
                                          co.updated_at) DESC
                        LIMIT ?
                        """,
                        (
                            device_scope["tenant_id"], device_id, device_id, target_ip, target_ip,
                            end_iso, start_iso, start_iso, end_iso, start_iso, end_iso,
                            start_iso, end_iso, start_iso, end_iso, _MAX_CHANGE_ORDER_ROWS + 1,
                        ),
                    ).fetchall()
                change_order_read = True
                change_order_truncated = len(raw_orders) > _MAX_CHANGE_ORDER_ROWS
                for row in raw_orders[:_MAX_CHANGE_ORDER_ROWS]:
                    status_value = str(row[3] or "")
                    scheduled_start = _utc_datetime(row[4])
                    scheduled_end = _utc_datetime(row[5])
                    actual_start = _utc_datetime(row[6])
                    actual_end = _utc_datetime(row[7])
                    active_open = status_value in {"implementing", "executing", "rollback_in_progress"} and actual_start is not None and actual_end is None
                    actual_in_window = bool(
                        (actual_start and actual_start <= end_utc and
                         (actual_end is not None and actual_end >= start_utc or active_open))
                        or (actual_end and start_utc <= actual_end <= end_utc)
                    )
                    change_orders.append({
                        "id": str(row[0] or ""), "order_number": str(row[1] or "-"),
                        "title": str(row[2] or "-")[:100], "status": status_value or "-",
                        "record_class": "actual_in_window" if actual_in_window else "scheduled_window",
                        "scheduled_start": _display_timestamp(row[4]) if row[4] else "-",
                        "scheduled_end": _display_timestamp(row[5]) if row[5] else "-",
                        "actual_start": _display_timestamp(row[6]) if row[6] else "-",
                        "actual_end": _display_timestamp(row[7]) if row[7] else "-",
                        "_timestamp": actual_end or actual_start or scheduled_end or scheduled_start or _utc_datetime(row[8]),
                    })
            except Exception as exc:
                logger.warning("Outage investigation change order query failed: %s", type(exc).__name__)
                change_order_error = "CHANGE_ORDER_QUERY_FAILED"
                change_order_read = False

    safe_alerts = sanitize_data(alerts)
    safe_interfaces = sanitize_data(interfaces_rows)
    safe_current_down_interfaces = sanitize_data(current_down_interfaces)
    safe_telemetry_window = sanitize_data(telemetry_window_rows)
    safe_telemetry_latest = sanitize_data(telemetry_latest_rows)
    safe_backups = sanitize_data(backups)
    safe_change_orders = sanitize_data(change_orders)
    telemetry_truncated = telemetry_window_truncated or telemetry_latest_truncated
    telemetry_error = telemetry_window_error or telemetry_latest_error
    telemetry_status = (
        "error" if telemetry_window_error and telemetry_latest_error
        else "partial" if telemetry_error or telemetry_truncated
        else "success" if safe_telemetry_window or safe_telemetry_latest
        else "empty"
    )
    alert_latest_at = max((row["_timestamp"] for row in alerts if row.get("_timestamp")), default=None)
    interface_records = interfaces_rows + current_down_interfaces
    interface_latest_at = max((row["_timestamp"] for row in interface_records if row.get("_timestamp")), default=None)
    telemetry_window_dates = [_utc_datetime(row.get("sampled_at_iso")) for row in telemetry_window_rows]
    telemetry_latest_dates = [_utc_datetime(row.get("sampled_at_iso")) for row in telemetry_latest_rows]
    backup_latest_at = max((row["_timestamp"] for row in backups if row.get("_timestamp")), default=None)

    source_evidence["alert_events"] = _source_evidence(
        source="PostgreSQL alert_events",
        status=_read_status(failed=bool(alert_error), row_count=len(safe_alerts), truncated=alert_truncated),
        evidence_ids=[row.get("id") for row in alerts], scope=resolved_scope, observed_at=now,
        latest_data_at=alert_latest_at,
        coverage={
            "window_start": start_iso, "window_end": end_iso, "returned_count": len(safe_alerts),
            "limit": _MAX_ALERT_ROWS, "complete": not alert_truncated and not alert_error,
            "basis": "alert interval overlaps the investigation window, including alerts created before its start",
        },
        truncated=alert_truncated, error_code=alert_error,
    )
    source_evidence["interfaces"] = _source_evidence(
        source="PostgreSQL interfaces",
        status=_read_status(
            failed=bool(interface_error),
            row_count=len(safe_interfaces) + len(safe_current_down_interfaces),
            truncated=interface_truncated,
        ),
        evidence_ids=[row.get("id") for row in interface_records], scope=resolved_scope, observed_at=now,
        latest_data_at=interface_latest_at,
        coverage={
            "window_start": start_iso, "window_end": end_iso,
            "returned_count": len(safe_interfaces) + len(safe_current_down_interfaces),
            "limit": _MAX_INTERFACE_ROWS, "complete": not interface_truncated and not interface_error,
            "basis": "last_flapped timestamp; current-state rows have no independent sample timestamp",
        },
        truncated=interface_truncated, error_code=interface_error,
    )
    source_evidence["interface_telemetry_raw"] = _source_evidence(
        source="PostgreSQL interface_telemetry_raw", status=telemetry_status,
        evidence_ids=(
            [row.get("id") for row in telemetry_window_rows]
            + [row.get("id") for row in telemetry_latest_rows]
        ),
        scope=resolved_scope, observed_at=now,
        latest_data_at=max((item for item in telemetry_latest_dates if item), default=None),
        coverage={
            "window_start": start_iso, "window_end": end_iso,
            "window_sample_count": len(safe_telemetry_window),
            "latest_sample_per_interface_count": len(safe_telemetry_latest),
            "window_sample_first_at": _iso_utc(min((item for item in telemetry_window_dates if item), default=None)),
            "window_sample_last_at": _iso_utc(max((item for item in telemetry_window_dates if item), default=None)),
            "limit_per_query": _MAX_TELEMETRY_ROWS,
            "complete": not telemetry_truncated and not telemetry_error,
            "basis": "ts sampled rows; latest sample query is separate from the investigation window",
        },
        truncated=telemetry_truncated, error_code=telemetry_error,
    )
    source_evidence["config_backups"] = _source_evidence(
        source="PostgreSQL config_backups",
        status=_read_status(failed=bool(backup_error), row_count=len(safe_backups), truncated=backup_truncated),
        evidence_ids=[row.get("id") for row in backups], scope=resolved_scope, observed_at=now,
        latest_data_at=backup_latest_at,
        coverage={
            "window_start": start_iso, "window_end": end_iso, "returned_count": len(safe_backups),
            "limit": _MAX_BACKUP_ROWS, "complete": not backup_truncated and not backup_error,
            "basis": "backup_time; backup records do not establish a configuration change",
        },
        truncated=backup_truncated, error_code=backup_error,
    )

    change_order_ids = [row.get("id") for row in change_orders]
    change_order_status = (
        "denied" if change_order_denied
        else "error" if change_order_error
        else "partial" if change_order_truncated
        else "success" if change_order_read and safe_change_orders
        else "empty" if change_order_read
        else "error"
    )
    source_evidence["change_orders"] = _source_evidence(
        source="PostgreSQL change_orders", status=change_order_status,
        evidence_ids=change_order_ids, scope=scoped_change_order_scope, observed_at=now,
        latest_data_at=max((row["_timestamp"] for row in change_orders if row.get("_timestamp")), default=None),
        coverage={
            "window_start": start_iso, "window_end": end_iso, "returned_count": len(safe_change_orders),
            "limit": _MAX_CHANGE_ORDER_ROWS,
            "complete": change_order_read and not change_order_truncated and not change_order_error and not change_order_denied,
            "basis": "exact target device ID/IP; actual or scheduled interval overlaps the window",
            "query_performed": change_order_read,
            "classification_counts": {
                "actual_in_window": sum(row.get("record_class") == "actual_in_window" for row in change_orders),
                "scheduled_window": sum(row.get("record_class") == "scheduled_window" for row in change_orders),
            },
        },
        truncated=change_order_truncated, error_code=change_order_error,
    )

    source_states = [item["status"] for item in source_evidence.values()]
    all_sources_unavailable = bool(source_states) and all(state in {"error", "denied"} for state in source_states)
    incomplete = any(state in {"partial", "error", "denied"} for state in source_states)
    all_denied = all_sources_unavailable and all(state == "denied" for state in source_states)
    actual_orders = [row for row in safe_change_orders if row.get("record_class") == "actual_in_window"]
    scheduled_orders = [row for row in safe_change_orders if row.get("record_class") == "scheduled_window"]
    window_event_found = bool(safe_alerts or safe_interfaces or safe_telemetry_window or actual_orders)
    if all_sources_unavailable:
        tier = "all_sources_unavailable"
    elif interface_error and not alert_error and not backup_error and not change_order_error and not change_order_denied:
        tier = "partial_telemetry_timeout"
    elif incomplete:
        labels = []
        for source_name, meta in source_evidence.items():
            if meta["status"] in {"partial", "error", "denied"}:
                suffix = "denied" if meta["status"] == "denied" else "truncated" if meta["status"] == "partial" else "read_failed"
                labels.append(f"{source_name}_{suffix}")
        tier = "+".join(labels) or "partial_sources"
    else:
        tier = "complete" if window_event_found else (
            "snapshot_only" if safe_current_down_interfaces or safe_telemetry_latest else "cmdb_only"
        )

    lines = [f"## 掉线调查：{host_label}", "", f"调查时间范围：{window_label}。"]
    sources: List[str] = []
    unverified: List[str] = []
    if safe_alerts:
        sources.append("PostgreSQL alert_events 只读记录")
        lines.extend(["", "### 告警记录", "| 时间 | 级别 | 标题 | 接口 | 恢复时间 |", "|---|---|---|---|---|"])
        for alert in safe_alerts:
            lines.append(
                f"| {alert['created_at']} | {alert['severity']} | {alert['title']} | "
                f"{alert['interface']} | {alert['resolved_at']} |"
            )
    elif alert_error:
        unverified.append("告警数据读取失败，本次无法确认该窗口内是否有告警。")
    else:
        sources.append("PostgreSQL alert_events 只读查询")

    if safe_interfaces:
        sources.append("PostgreSQL interfaces 状态表")
        lines.extend(["", "### 接口状态表记录", "| 接口 | 管理状态 | 运行状态 | 最近翻转时间 | 说明 |", "|---|---|---|---|---|"])
        for interface in safe_interfaces:
            lines.append(
                f"| {interface['interface']} | {interface['admin']} | {interface['oper']} | "
                f"{interface['last_flapped']} | {interface['desc']} |"
            )
    if interface_error:
        unverified.append("接口状态表读取失败，无法验证其中的最近翻转记录。")
    elif not safe_interfaces:
        sources.append("PostgreSQL interfaces 状态表查询")

    if safe_current_down_interfaces:
        lines.extend([
            "", "### 接口状态表快照（该表没有独立采样时间，不能证明窗口内状态）",
            "| 接口 | 管理状态 | 运行状态 | 最近翻转时间 | 说明 |", "|---|---|---|---|---|",
        ])
        for interface in safe_current_down_interfaces:
            lines.append(
                f"| {interface['interface']} | {interface['admin']} | {interface['oper']} | "
                f"{interface['last_flapped']} | {interface['desc']} |"
            )

    if safe_telemetry_window:
        sources.append("PostgreSQL interface_telemetry_raw 窗口样本")
        lines.extend([
            "", "### 窗口内接口遥测样本（时间为 UTC）",
            "| 接口 | 采样时间 | 状态 | 入/出 bps | 入/出包计数 | 入/出错误 | 入/出丢弃 | FCS 错误 |",
            "|---|---|---|---|---|---|---|---|",
        ])
        for sample in safe_telemetry_window:
            lines.append(
                f"| {sample['interface']} | {sample['sampled_at']} | {sample['status']} | "
                f"{sample['in_bps']}/{sample['out_bps']} | {sample['in_pkts']}/{sample['out_pkts']} | "
                f"{sample['in_errors']}/{sample['out_errors']} | {sample['in_discards']}/{sample['out_discards']} | "
                f"{sample['fcs_errors']} |"
            )
    if telemetry_window_error:
        unverified.append("interface_telemetry_raw 窗口样本读取失败，不能据此判断该时间范围内的接口状态或计数器变化。")
    elif not safe_telemetry_window:
        sources.append("PostgreSQL interface_telemetry_raw 窗口样本查询")
    if safe_telemetry_latest:
        lines.extend([
            "", "### 最近采集样本（状态截至所列 UTC 采样时间，不代表实时探测）",
            "| 接口 | 采样时间 | 状态 | 入/出 bps | 入/出错误 | 入/出丢弃 |",
            "|---|---|---|---|---|---|",
        ])
        for sample in safe_telemetry_latest:
            lines.append(
                f"| {sample['interface']} | {sample['sampled_at']} | {sample['status']} | "
                f"{sample['in_bps']}/{sample['out_bps']} | {sample['in_errors']}/{sample['out_errors']} | "
                f"{sample['in_discards']}/{sample['out_discards']} |"
            )
    elif telemetry_latest_error:
        unverified.append("最近接口采样查询失败，无法给出带采样时间的当前状态。")
    else:
        lines.extend(["", "最近接口采样：查询成功，但没有可用样本。"])

    if safe_backups:
        sources.append("PostgreSQL config_backups 只读备份记录")
        lines.extend([
            "", "### 同期配置备份（备份记录本身不能确认配置发生变化）",
            "| 备份类型 | 备份时间 |", "|---|---|",
        ])
        for backup in safe_backups:
            lines.append(f"| {backup['type']} | {backup['time']} |")
    elif backup_error:
        unverified.append("配置备份记录读取失败，本次无法确认该窗口内是否有备份。")
    else:
        sources.append("PostgreSQL config_backups 只读查询")

    if actual_orders:
        sources.append("PostgreSQL change_orders 实际时间记录")
        lines.extend([
            "", "### 窗口内实际变更工单",
            "| 工单 | 标题 | 当前状态 | 实际开始 | 实际结束 |", "|---|---|---|---|---|",
        ])
        for order in actual_orders:
            lines.append(
                f"| {order['order_number']} | {order['title']} | {order['status']} | "
                f"{order['actual_start']} | {order['actual_end']} |"
            )
    if scheduled_orders:
        sources.append("PostgreSQL change_orders 计划时间记录")
        lines.extend([
            "", "### 计划时间与实际状态需区分",
            "| 工单 | 标题 | 工单状态 | 计划开始 | 计划结束 | 实际开始 | 实际结束 |",
            "|---|---|---|---|---|---|---|",
        ])
        for order in scheduled_orders:
            lines.append(
                f"| {order['order_number']} | {order['title']} | {order['status']} | "
                f"{order['scheduled_start']} | {order['scheduled_end']} | "
                f"{order['actual_start']} | {order['actual_end']} |"
            )
        lines.append("计划时段与调查窗口重叠只说明存在排期，不能单独证明工单在窗口内实际执行。")
    if change_order_denied:
        unverified.append("变更工单读取未通过 change_order.view 资源范围授权；未查询工单，不能确认是否存在相关变更。")
    elif change_order_error:
        unverified.append("变更工单数据读取或授权范围解析失败，不能确认该窗口内是否有实际变更工单。")
    elif change_order_read:
        sources.append("PostgreSQL change_orders 授权只读查询")

    lines.extend(["", "### 结论"])
    if all_sources_unavailable:
        lines.append("**本次调查无法核实**：所有相关数据源均读取失败或未获授权，没有可用证据支持故障结论。")
    elif incomplete:
        if window_event_found:
            lines.append(
                f"**部分数据源可用**：已读取的来源在 {host_label} 指定时间范围内返回了告警、接口或遥测样本；"
                "调查未完整，具体原因仍需补充失败、拒绝或被截断的数据源后核实。"
            )
        else:
            lines.append(
                "**调查不完整**：一个或多个数据源读取失败、未获授权或结果被截断，"
                "不能据此确认窗口内是否发生掉线。"
            )
    elif not window_event_found and tier == "cmdb_only":
        lines.append(
            f"**仅有 CMDB 档案，无窗口内事件证据**：{host_label} 的告警、接口、遥测和授权变更工单查询均成功，"
            "但没有返回窗口内的告警、接口翻转、遥测样本或实际变更工单。"
            "**不能据此得出未掉线或已恢复的结论**，采集覆盖和保留期限仍可能不完整。"
        )
    elif not window_event_found and tier == "snapshot_only":
        lines.append(
            f"**未找到窗口内事件记录**：窗口查询成功但没有返回告警、接口翻转、遥测样本或实际变更工单。"
            "最近接口样本或状态表快照仅表示各自记录的采样/翻转时间，不能证明调查时间范围内发生掉线。"
        )
    elif window_event_found:
        lines.append(
            f"**已找到窗口内证据**：{host_label} 的告警、接口翻转、原始遥测或实际变更工单中存在窗口内记录。"
            "遥测样本表明对应采样时点的状态与计数器值；单个样本或变更工单不能单独证明掉线原因。"
        )
    else:
        lines.append(
            f"**数据源读取成功，但未发现窗口内事件记录**：{host_label} 的查询范围已读取，"
            "但采集覆盖或保留期限仍可能不完整，因此不能据此断言没有掉线。"
        )
    if scheduled_orders and not actual_orders:
        lines.append("查询到的计划时段与窗口重叠，但没有相应的窗口内实际时间记录；不能据此声称计划已执行。")
    if safe_current_down_interfaces:
        lines.append("接口状态表还返回了非 up 快照，但该表没有独立采样时间，不能证明异常发生于调查时间范围。")

    if unverified:
        lines.extend(["", "### 未能验证的部分"])
        lines.extend(f"- {item}" for item in unverified)
    lines.extend([
        "",
        f"> 数据来源：{'、'.join(sources) if sources else '无（本次相关查询均失败或未授权）'}（0 Token，只读）。",
    ])

    status = "denied" if all_denied else "error" if all_sources_unavailable else "partial" if incomplete else "success"
    matched_count = (
        len(safe_alerts) + len(safe_interfaces) + len(safe_current_down_interfaces)
        + len(safe_telemetry_window) + len(safe_telemetry_latest) + len(safe_backups)
        + len(safe_change_orders)
    )
    citations = []
    for source_name in ("alert_events", "interfaces", "interface_telemetry_raw", "config_backups", "change_orders"):
        meta = source_evidence[source_name]
        if meta["status"] in {"success", "partial"} and meta["evidence_ids"]:
            citations.append({
                "document": f"Nexora {source_name}",
                "document_id": source_name,
                "trust": "system",
            })

    evidence = [{"name": name, **meta} for name, meta in source_evidence.items()]
    saved_scope = copilot_scope.current_scope()
    saved_scope_fingerprint = (
        copilot_scope.scope_fingerprint(saved_scope) if saved_scope is not None else None
    )
    context_created_at = datetime.now(timezone.utc)
    next_outage_context = {
        "device_id": device_id,
        "window_start": start_iso,
        "window_end": end_iso,
        "window_label": window_label,
        "scope_fingerprint": saved_scope_fingerprint,
        "created_at": context_created_at.isoformat(),
        "expires_at": (context_created_at + _OUTAGE_CONTEXT_TTL).isoformat(),
    }
    return {
        "module": "outage_investigation", "status": status, "matched_count": matched_count,
        "denied": status == "denied", "summary": "\n".join(lines),
        "citations": citations, "source_evidence": source_evidence, "evidence": evidence,
        "window": {"start": start_iso, "end": end_iso, "label": window_label},
        "change_orders": safe_change_orders,
        "actual_change_orders": actual_orders,
        "scheduled_change_orders": scheduled_orders,
        "entity_updates": {
            "last_module": "outage_investigation",
            "active_device": device,
            "last_outage_investigation": next_outage_context,
        },
        "fact_note": (
            f"{host_label} 掉线调查：证据档位={tier}，"
            f"告警{len(safe_alerts)}/接口翻转{len(safe_interfaces)}/遥测样本{len(safe_telemetry_window)}"
            f"/实际工单{len(actual_orders)}/计划工单{len(scheduled_orders)}/备份{len(safe_backups)}"
        ),
    }


def _telemetry_row(row: Any) -> Dict[str, Any]:
    return {
        "id": str(row[0] or ""),
        "sampled_at": _display_timestamp(row[1], explicit_utc=True),
        "sampled_at_iso": _iso_utc(_utc_datetime(row[1])),
        "interface": str(row[2] or "-"),
        "status": str(row[3] or "-"),
        "speed_mbps": _value_text(row[4]),
        "in_bps": _value_text(row[5]),
        "out_bps": _value_text(row[6]),
        "bw_in_pct": _value_text(row[7]),
        "bw_out_pct": _value_text(row[8]),
        "in_pkts": _value_text(row[9]),
        "out_pkts": _value_text(row[10]),
        "in_errors": _value_text(row[11]),
        "out_errors": _value_text(row[12]),
        "in_discards": _value_text(row[13]),
        "out_discards": _value_text(row[14]),
        "fcs_errors": _value_text(row[15]),
        "frame_too_long_errors": _value_text(row[16]),
        "mac_rx_errors": _value_text(row[17]),
        "symbol_errors": _value_text(row[18]),
        "packet_counter_source": str(row[19] or ""),
        "fcs_source": str(row[20] or ""),
    }
