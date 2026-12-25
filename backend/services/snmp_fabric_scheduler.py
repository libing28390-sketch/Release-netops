"""Native polling schedules. A plan row holds at most one running attempt."""
from __future__ import annotations
import asyncio
import logging
import os
import time
import uuid
from contextlib import asynccontextmanager
from datetime import timedelta
from core.config import settings
from core.scheduler_lock import _finish_lease_operation, check_collection_owner, run_collection_sync
from services.snmp_fabric import AdmissionError, current_plan, digest, transaction
logger = logging.getLogger(__name__)
# Separate lanes reserve capacity even when all discovery workers are slow.
# Values are priority, default period, workers and maximum execution seconds.
_PROTOCOL_PERIOD = max(10, int(os.environ.get("PROTOCOL_POLL_INTERVAL_SECONDS", "30") or 30))
LANES = {
    "reachability": (0, 15, 16, 14),
    "monitoring": (1, 60, 6, 55),
    "protocol": (1, _PROTOCOL_PERIOD, 6, max(5, _PROTOCOL_PERIOD - 5)),
    "nqa": (1, 60, 4, 50),
    "hardware": (2, 60, 6, 55),
    "discovery": (3, 60, 2, 300),
}
REACHABILITY_RETRY_LIMIT = 4
# A fresh sample can get ahead of at most two minutes of older first probes.
# Beyond that, aging wins even under a continuous stream of healthy renewals.
REACHABILITY_REFRESH_LEAD_SECONDS = 120

def lane_capacity(domain):
    limit = LANES[domain][2]
    if domain not in {"reachability", "protocol"}:
        return limit
    return max(1, min(limit, settings.NETWORK_SNMP_SITE_CONCURRENCY,  settings.NETWORK_SNMP_GLOBAL_CONCURRENCY))

def legacy_filter(domain, alias="d"):
    if not settings.NETWORK_SNMP_FABRIC:
        return ""
    if domain not in LANES or alias not in {"d", "devices"}:
        raise ValueError("Unknown collection domain or device alias")
    return f""" AND NOT EXISTS (
        SELECT 1 FROM snmp_fabric_plans fp
         WHERE fp.mode='active' AND fp.domain='{domain}'
           AND fp.tenant_id=COALESCE({alias}.tenant_id,'tenant-default')
           AND fp.asset_id=COALESCE(NULLIF({alias}.asset_id,''),{alias}.id))"""

def _lock_key(conn, key):
    conn.execute("SELECT pg_advisory_xact_lock(hashtext(?))", (digest(key),))

def _reserve_legacy(key, device, token):
    with transaction() as conn:
        check_collection_owner(conn)
        _lock_key(conn, key)
        eligible = conn.execute(
            """SELECT 1 FROM devices d WHERE d.id=? AND COALESCE(d.tenant_id,'tenant-default')=?
               AND COALESCE(NULLIF(d.asset_id,''),d.id)=?
               AND NOT EXISTS (SELECT 1 FROM snmp_fabric_plans p
                   WHERE p.tenant_id=? AND p.asset_id=? AND p.domain=?
                   AND (p.mode='active' OR
                        p.last_finished_at + p.interval_seconds * INTERVAL '1 second' > clock_timestamp()))""",
            (device["id"], *key[:2], *key),
        ).fetchone()
        if not eligible:
            return False
        return bool(conn.execute(
            """INSERT INTO snmp_fabric_handoff(tenant_id,asset_id,domain,token,started_at)
               VALUES (?,?,?,?,clock_timestamp())
               ON CONFLICT (tenant_id,asset_id,domain) DO UPDATE
               SET token=EXCLUDED.token,started_at=EXCLUDED.started_at
               WHERE snmp_fabric_handoff.token IS NULL RETURNING token""", (*key, token),
        ).fetchone())

def _release_legacy(key, token):
    with transaction() as conn:
        conn.execute(
            """UPDATE snmp_fabric_handoff SET token=NULL,finished_at=clock_timestamp()
               WHERE tenant_id=? AND asset_id=? AND domain=? AND token=?""", (*key, token),
        )

def recover_drained(*, endpoint=None, legacy=None, confirmed_drained=False):
    """Offline operator action after process exit and transport drain are verified.

    endpoint is (endpoint_key, permit_token), legacy is (tenant, asset, domain, token).
    Never infer drain from the clock or run this from the scheduler.
    """
    if confirmed_drained is not True or not (endpoint or legacy):
        raise AdmissionError("drain_unconfirmed")
    with transaction() as conn:
        if legacy:
            _lock_key(conn, legacy[:3])
            if not conn.execute(
                """UPDATE snmp_fabric_handoff SET token=NULL,finished_at=clock_timestamp()
                   WHERE tenant_id=? AND asset_id=? AND domain=? AND token=? RETURNING domain""",
                legacy,
            ).fetchone():
                raise AdmissionError("legacy_owner_changed")
        if endpoint and not conn.execute(
            """DELETE FROM snmp_fabric_permits
               WHERE endpoint_key=? AND token=? AND expires_at<=clock_timestamp()
               RETURNING endpoint_key""", endpoint,
        ).fetchone():
            raise AdmissionError("permit_active_or_changed")
    logger.warning("Confirmed collection drain recovered (legacy=%s, endpoint=%s)",  bool(legacy), bool(endpoint))

@asynccontextmanager
async def legacy_slot(device, domain):
    """Fence queued legacy work without holding a connection during device I/O."""
    if not settings.NETWORK_SNMP_FABRIC or current_plan.get() is not None:
        yield True
        return
    device = dict(device)
    key = (device.get("tenant_id") or "tenant-default", device.get("asset_id") or device["id"], domain)
    token = uuid.uuid4().hex
    task = asyncio.create_task(asyncio.to_thread(_reserve_legacy, key, device, token))
    acquired = False
    try:
        try:
            acquired = await asyncio.shield(task)
        except asyncio.CancelledError:
            acquired = await _finish_lease_operation(task)
            raise
        yield acquired
    finally:
        if acquired:
            cleanup = asyncio.create_task(asyncio.to_thread(_release_legacy, key, token))
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                await _finish_lease_operation(cleanup)
                raise

def configure(conn, device, domain, collector_id, mode, owner, interval, route, expected_epoch):
    if domain not in LANES or mode not in {"active", "shadow", "legacy"}:
        raise ValueError("Invalid domain or mode")
    if owner not in {"native", "exporter", "telemetry", "external"}:
        raise ValueError("Invalid collection owner")
    if mode != "active" and owner != "native":
        raise ValueError("Legacy and shadow schedules must retain the native owner")
    if mode == "active" and not settings.NETWORK_SNMP_FABRIC:
        raise ValueError("Shared admission must be enabled before activation")
    priority, default, _, _ = LANES[domain]
    interval = default if interval is None else interval
    if not 5 <= interval <= 86400:
        raise ValueError("Invalid collection interval")
    tenant = device.get("tenant_id") or "tenant-default"
    asset = device.get("asset_id") or device["id"]
    key = (tenant, asset, domain)
    _lock_key(conn, key)
    old = conn.execute(
        """SELECT epoch, attempt_id, plan_version, lease_until > clock_timestamp() AS running FROM snmp_fabric_plans
            WHERE tenant_id=? AND asset_id=? AND domain=? FOR UPDATE""", key,
    ).fetchone()
    if expected_epoch != (old["epoch"] if old else 0):
        raise AdmissionError("epoch_conflict")
    if old and old["attempt_id"] and old["running"]:
        raise AdmissionError("attempt_still_running")
    version = digest(key, device["id"], collector_id, mode, owner, interval, route,  device.get("collection_policy_json"), device.get("snmp_credential_id"))
    if old and old["plan_version"] == version:
        return {"epoch": old["epoch"], "plan_version": version}
    handoff = conn.execute(
        """SELECT token,finished_at FROM snmp_fabric_handoff
           WHERE tenant_id=? AND asset_id=? AND domain=? FOR UPDATE""", key,
    ).fetchone()
    if handoff and handoff["token"]:
        raise AdmissionError("legacy_still_running")
    offset = int(digest(key)[:12], 16) % interval
    row = conn.execute(
        """INSERT INTO snmp_fabric_plans
           (tenant_id,asset_id,domain,device_id,collector_id,mode,owner,interval_seconds,
            routing_domain,priority,plan_version,next_due_at)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,GREATEST(clock_timestamp() + ? * INTERVAL '1 second',
                   ?::timestamptz + ? * INTERVAL '1 second'))
           ON CONFLICT (tenant_id,asset_id,domain) DO UPDATE SET
             device_id=EXCLUDED.device_id, collector_id=EXCLUDED.collector_id, mode=EXCLUDED.mode,
             owner=EXCLUDED.owner, interval_seconds=EXCLUDED.interval_seconds,
             routing_domain=EXCLUDED.routing_domain, priority=EXCLUDED.priority,
             epoch=snmp_fabric_plans.epoch+1, plan_version=EXCLUDED.plan_version,
             next_due_at=EXCLUDED.next_due_at, failures=0, last_status=NULL,attempt_id=NULL,lease_until=NULL
           RETURNING epoch, plan_version""",
        (*key, device["id"], collector_id, mode, owner, interval, route, priority, version, offset,  handoff["finished_at"] if handoff else None, interval),
    ).fetchone()
    return dict(row)

def claim(domain, capacity):
    if capacity <= 0:
        return []
    started = time.monotonic()
    budget = LANES[domain][3]
    limit = lane_capacity(domain)
    retry_limit = min(REACHABILITY_RETRY_LIMIT, max(1, limit // 2))
    with transaction() as conn:
        check_collection_owner(conn)
        rows = conn.execute(
            """WITH eligible AS NOT MATERIALIZED (
                SELECT p.device_id,p.domain,p.failures,p.next_due_at FROM snmp_fabric_plans p
                JOIN devices d ON d.id=p.device_id
                JOIN monitoring_collectors c ON c.id=p.collector_id
                WHERE p.mode='active' AND p.owner='native' AND p.domain=? AND c.enabled=1
                  AND p.tenant_id=COALESCE(d.tenant_id,'tenant-default')
                  AND p.asset_id=COALESCE(NULLIF(d.asset_id,''),d.id)
                  AND p.next_due_at<=clock_timestamp()
                  AND (p.attempt_id IS NULL OR p.lease_until<=clock_timestamp())
                  AND (p.domain='reachability' OR d.status='online')
                  AND (p.domain IN ('reachability','monitoring') OR d.snmp_collection_enabled IS TRUE)
            ), retries AS (
                SELECT device_id FROM eligible WHERE domain='reachability' AND failures>0
                ORDER BY next_due_at,device_id LIMIT GREATEST(0, ? - (
                    SELECT COUNT(*) FROM snmp_fabric_plans
                     WHERE domain='reachability' AND mode='active' AND owner='native'
                       AND failures>0 AND attempt_id IS NOT NULL AND lease_until>clock_timestamp()))
            ), due AS (
                SELECT p.device_id FROM eligible e
                JOIN snmp_fabric_plans p USING(device_id,domain)
                WHERE (e.domain<>'reachability' OR e.failures=0 OR e.device_id IN (SELECT device_id FROM retries))
                  AND (p.attempt_id IS NULL OR p.lease_until<=clock_timestamp())
                  AND p.mode='active' AND p.owner='native' AND p.next_due_at<=clock_timestamp()
                ORDER BY e.next_due_at - CASE
                    WHEN e.domain='reachability' AND e.failures=0 AND p.last_status='success'
                    THEN ? * INTERVAL '1 second' ELSE INTERVAL '0 seconds' END,
                    e.device_id LIMIT ? FOR UPDATE OF p SKIP LOCKED
            ), claimed AS (
                UPDATE snmp_fabric_plans p SET
                    attempt_id=? || ':' || p.device_id,
                    lease_until=clock_timestamp() + ? * INTERVAL '1 second',
                    last_status='running'
                FROM due WHERE p.device_id=due.device_id AND p.domain=?
                RETURNING p.*
            )
            SELECT claimed.*,d.site_id, to_jsonb(d) AS device_data,pa.asset_type,
                   cred.id AS vault_id,cred.xmin::text AS vault_revision,
                   clock_timestamp() AS claimed_at
              FROM claimed JOIN devices d ON d.id=claimed.device_id
              LEFT JOIN physical_assets pa ON pa.id=d.asset_id
              LEFT JOIN credentials cred ON cred.id=COALESCE(NULLIF(d.snmp_credential_id,''),pa.snmp_credential_id)""",
            (domain, retry_limit, REACHABILITY_REFRESH_LEAD_SECONDS, min(capacity, limit),  uuid.uuid4().hex, budget + 5, domain),
        ).fetchall()
    tasks = []
    for row in rows:
        plan = dict(row)
        plan["deadline"] = started + budget
        plan["device_data"]["asset_type"] = plan["asset_type"] or ""
        tasks.append(plan)
    return tasks

PROTOCOL_NAMES = ("bgp", "ospf", "bfd")

def next_protocol_slot(period, failures, now, status, attempt_id):
    """Compute independent next due time and failure count for one routing/BFD protocol."""
    if status == "success":
        return now + timedelta(seconds=period), 0
    if status in {"failed", "expired", "device_timeout", "timeout", "security_error", "access_denied"}:
        failures = min(8, int(failures or 0) + 1)
    delay = period
    if status in {"security_error", "access_denied"}:
        delay = 300
    elif failures >= 2 and status in {"failed", "expired", "device_timeout", "timeout"}:
        jitter = int(digest(f"{attempt_id}:{status}")[:4], 16) % 11
        delay = min(900, period * (2 ** (failures - 1)) + jitter)
    return now + timedelta(seconds=delay), failures

def load_due_protocols(device_id: str, now=None) -> set[str]:
    with transaction() as conn:
        ref_now = now or conn.execute("SELECT clock_timestamp()").fetchone()[0]
        rows = conn.execute(
            "SELECT protocol, next_due_at FROM snmp_fabric_protocol_state WHERE device_id = ?",
            (device_id,),
        ).fetchall()
    by_proto = {str(r[0]): r[1] for r in rows}
    return {p for p in PROTOCOL_NAMES if p not in by_proto or by_proto[p] <= ref_now}

def _save_protocol_outcomes(conn, plan, now, outcomes: dict[str, str] | None) -> None:
    if not outcomes:
        return
    device_id = plan["device_id"]
    period = plan["interval_seconds"]
    existing = {
        str(r[0]): int(r[1] or 0)
        for r in conn.execute(
            "SELECT protocol, failures FROM snmp_fabric_protocol_state WHERE device_id = ?",
            (device_id,),
        ).fetchall()
    }
    for proto, outcome in outcomes.items():
        if proto not in PROTOCOL_NAMES:
            continue
        proto_due, proto_failures = next_protocol_slot(period, existing.get(proto, 0), now, outcome, f"{plan['attempt_id']}:{proto}")
        conn.execute(
            """INSERT INTO snmp_fabric_protocol_state (device_id, protocol, failures, next_due_at, last_status, last_finished_at)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT (device_id, protocol) DO UPDATE SET
                 failures = excluded.failures, next_due_at = excluded.next_due_at,
                 last_status = excluded.last_status, last_finished_at = excluded.last_finished_at""",
            (device_id, proto, proto_failures, proto_due, outcome, now),
        )

def next_slot(plan, now, status):
    period = plan["interval_seconds"]
    due = plan["next_due_at"]
    skipped = max(0, int((now - due).total_seconds() // period))
    failures = plan["failures"]
    if status == "success" or (plan.get("domain") == "protocol" and status == "partial"):
        failures = 0
    elif status in {"failed", "expired", "device_timeout", "timeout", "security_error", "access_denied"}:
        failures = min(8, failures + 1)
    delay = 1
    if status in {"security_error", "access_denied"}:
        delay = 300
    elif status == "queue_timeout":
        # Spread queued retries with small jitter to avoid thundering-herd loops.
        delay = 5 + (int(digest(plan["attempt_id"])[:4], 16) % 11)
    elif failures >= 2 and status in {"failed", "expired", "device_timeout", "timeout"}:
        jitter = int(digest(plan["attempt_id"])[:4], 16) % 11
        delay = min(900, period * (2 ** (failures - 1)) + jitter)
    return max(due + timedelta(seconds=(skipped + 1) * period),  now + timedelta(seconds=delay if delay > 1 else 0)), failures, skipped

def finish(plan, status):
    with transaction() as conn:
        check_collection_owner(conn)
        now = conn.execute("SELECT clock_timestamp()").fetchone()[0]
        due, failures, skipped = next_slot(plan, now, status)
        updated = conn.execute(
            """UPDATE snmp_fabric_plans SET next_due_at=?, failures=?, missed=missed+?,
                      attempt_id=NULL,lease_until=NULL,last_status=?,last_finished_at=?
                 WHERE device_id=? AND domain=? AND attempt_id=? AND epoch=?
                   AND lease_until>clock_timestamp() RETURNING device_id""",
            (due, failures, skipped, status, now, plan["device_id"], plan["domain"],  plan["attempt_id"], plan["epoch"]),
        ).fetchone()
        if not updated:
            raise AdmissionError("attempt_superseded")
        if plan.get("domain") == "protocol":
            _save_protocol_outcomes(conn, plan, now, plan.get("_protocol_outcomes"))

async def execute(plan):
    from services import background_monitor_service as monitor
    from services.snmp_hardware_poller_service import collect_device_hardware
    from services.wan_nqa_service import collect_nqa_once
    device, domain = plan["device_data"], plan["domain"]
    if domain == "reachability":
        value = await monitor.process_device_fast(device)
        return "skipped" if value is None else "success" if value else "failed"
    if domain == "monitoring":
        slot = int(plan["next_due_at"].timestamp()) // plan["interval_seconds"]
        return await monitor.process_device_slow(device, cycle_tick=slot) or "skipped"
    if domain == "protocol":
        due_protocols = await run_collection_sync(load_due_protocols, device["id"])
        if not due_protocols:
            return "skipped"
        plan["_due_protocols"] = due_protocols
        plan["_protocol_outcomes"] = {}
        return await monitor.process_device_protocol(device) or "skipped"
    if domain == "nqa":
        return await run_collection_sync(collect_nqa_once, fabric_device_id=device["id"])
    if domain not in {"hardware", "discovery"}:
        raise ValueError(f"Unknown collection domain: {domain}")
    result = await collect_device_hardware(device, discovery_only=domain == "discovery",  poll_only=domain == "hardware")
    status = result["status"]
    return {"discovered": "success", "discovery_failed": "failed"}.get(status, status)

async def run_attempt(plan):
    token = current_plan.set(plan)
    status = "cancelled"
    try:
        remaining = plan["deadline"] - time.monotonic()
        if remaining <= 0:
            status = "expired"
        else:
            async with asyncio.timeout(remaining):
                status = await execute(plan)
    except TimeoutError:
        status = "expired"
    except AdmissionError as exc:
        status = exc.code
    except Exception as exc:
        logger.warning("Collection %s failed (%s)", plan["domain"], type(exc).__name__)
        status = "failed"
    finally:
        plan["revoked"] = True
        current_plan.reset(token)
        try:
            await run_collection_sync(finish, plan, status)
        except Exception as exc:
            logger.warning("Collection completion rejected (%s)", type(exc).__name__)

async def run_lane(domain):
    """Claim only free slots. PostgreSQL holds the coalesced waiting set."""
    active = set()
    try:
        while True:
            active = {task for task in active if not task.done()}
            space = lane_capacity(domain) - len(active)
            if space:
                try:
                    plans = await run_collection_sync(claim, domain, space)
                    for plan in plans:
                        active.add(asyncio.create_task(run_attempt(plan)))
                except Exception as exc:
                    logger.warning("Collection claim failed for %s (%s)", domain, type(exc).__name__)
                    await asyncio.sleep(2)
                    continue
            if active:
                await asyncio.wait(active, timeout=1, return_when=asyncio.FIRST_COMPLETED)
            else:
                await asyncio.sleep(1)
    finally:
        for task in active:
            task.cancel()
        await asyncio.gather(*active, return_exceptions=True)

async def run_scheduler():
    async with asyncio.TaskGroup() as group:
        for domain in LANES:
            group.create_task(run_lane(domain))
