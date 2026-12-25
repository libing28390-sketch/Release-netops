"""SNMP execution identity and PostgreSQL admission for native and manual reads."""
from __future__ import annotations
import asyncio
import hashlib
import ipaddress
import json
import logging
import random
import time
import uuid
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from core.config import settings
from core.scheduler_lock import ( _finish_lease_operation, check_collection_owner, collection_attempt as current_plan, run_collection_sync,)
from database import get_db_connection
logger = logging.getLogger(__name__)
CAPACITY_LOCK = 3810161
LEASE_SECONDS = 30

class AdmissionError(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)

def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()

def canonical_host(host):
    host = str(host or "").strip().strip("[]").lower()
    if not host:
        raise AdmissionError("invalid_endpoint")
    try:
        addr = ipaddress.ip_address(host)
        return str(getattr(addr, "ipv4_mapped", None) or addr)
    except ValueError:
        return host.rstrip(".")

def endpoint_key(host, port, routing_domain="", agent_id=None, *, transport="udp"):
    norm_transport = str(transport or "udp").strip().lower() or "udp"
    if agent_id:
        return digest(norm_transport, "agent", agent_id)
    return digest(norm_transport, routing_domain, canonical_host(host), int(port))

def view_key(device, credentials, host, port, version):
    """Data views never share tenant data, even with the same physical agent."""
    plan = current_plan.get()
    return digest(
        device.get("tenant_id") or "tenant-default", device.get("asset_id") or device.get("id"),
        device.get("id"), device.get("site_id"), device.get("collector_id"),
        device.get("snmp_credential_id"), device.get("collection_policy_json"),
        endpoint_key(host, port, device.get("vrf") or ""), version, credentials,
        (plan["routing_domain"], plan["collector_id"], plan.get("epoch"), plan.get("plan_version"), plan.get("vault_revision")) if plan else (None, None, None, None, device.get("vault_revision")),
    )
current_permit = ContextVar("snmp_execution_permit", default=None)

@contextmanager
def transaction():
    conn = get_db_connection()
    try:
        conn.execute("SET LOCAL lock_timeout = '2s'")
        conn.execute("SET LOCAL statement_timeout = '4s'")
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()

def require_attempt(conn):
    plan = current_plan.get()
    if not plan:
        return
    row = conn.execute(
        """SELECT d.ip_address,d.snmp_port,d.snmp_credential_id,d.collection_policy_json,
                  d.snmp_collection_enabled,d.site_id,d.snmp_community,
                  cred.id AS vault_id,cred.xmin::text AS vault_revision
             FROM snmp_fabric_plans p JOIN devices d ON d.id = p.device_id
             JOIN monitoring_collectors c ON c.id=p.collector_id AND c.enabled=1
             LEFT JOIN physical_assets pa ON pa.id=d.asset_id
             LEFT JOIN credentials cred ON cred.id=COALESCE(NULLIF(d.snmp_credential_id,''),pa.snmp_credential_id)
             WHERE p.device_id = ? AND p.domain = ? AND p.attempt_id = ? AND p.epoch = ?
               AND p.plan_version = ? AND p.mode = 'active' AND p.owner = 'native'
               AND p.lease_until > clock_timestamp()
               AND p.tenant_id = COALESCE(d.tenant_id, 'tenant-default')
               AND p.asset_id = COALESCE(NULLIF(d.asset_id, ''), d.id)
               AND (p.domain IN ('reachability','monitoring') OR d.snmp_collection_enabled IS TRUE)
             FOR SHARE OF p""",
        (plan["device_id"], plan["domain"], plan["attempt_id"], plan["epoch"], plan["plan_version"]),
    ).fetchone()
    # xmin only fences this short-lived attempt, never a durable plan identity.
    if not row or (row["vault_id"], row["vault_revision"]) != (plan["vault_id"], plan["vault_revision"]):
        raise AdmissionError("plan_stale")
    if any(row[field] != plan["device_data"].get(field) for field in (
        "ip_address", "snmp_port", "snmp_credential_id", "collection_policy_json",
        "snmp_collection_enabled", "site_id", "snmp_community",
    )):
        raise AdmissionError("plan_stale")

@dataclass
class Permit:
    key: str
    token: str
    expires: float
    lost: bool = False
    def check(self):
        check_collection_owner()
        if self.lost or time.monotonic() >= self.expires:
            raise AdmissionError("owner_lost")
    def renew(self):
        start = time.monotonic()
        with transaction() as conn:
            check_collection_owner(conn)
            row = conn.execute(
                """UPDATE snmp_fabric_permits SET expires_at = clock_timestamp() + ? * INTERVAL '1 second'
                     WHERE endpoint_key = ? AND token = ? AND expires_at > clock_timestamp()
                     RETURNING token""", (LEASE_SECONDS, self.key, self.token),
            ).fetchone()
            if not row:
                raise AdmissionError("owner_lost")
        self.expires = start + LEASE_SECONDS - 2
    def release(self):
        with transaction() as conn:
            conn.execute("DELETE FROM snmp_fabric_permits WHERE endpoint_key = ? AND token = ?",  (self.key, self.token))

def _claim(host, port):
    plan = current_plan.get() or {}
    if plan and plan["device_data"].get("snmp_collection_enabled") is False:
        raise AdmissionError("snmp_disabled")
    route = plan.get("routing_domain") or ""
    collector = str(plan.get("collector_id") or "collector-local").strip() or "collector-local"
    site = str(plan.get("site_id") or "unassigned")
    start = time.monotonic()
    with transaction() as conn:
        check_collection_owner(conn)
        # Serialize only the capacity decision. Never hold a DB connection
        # across network I/O or while waiting for another execution slot.
        conn.execute("SELECT pg_advisory_xact_lock(?)", (CAPACITY_LOCK,))
        if not plan:
            # Unscoped diagnostics may join one known route but must not
            # silently choose between different VRFs with identical addresses.
            routes = conn.execute(
                """SELECT DISTINCT p.routing_domain,d.site_id,p.collector_id
                     FROM snmp_fabric_plans p JOIN devices d ON d.id=p.device_id
                    WHERE p.mode='active' AND d.ip_address=? AND COALESCE(d.snmp_port,161)=?
                    LIMIT 2""", (canonical_host(host), port),
            ).fetchall()
            if len(routes) > 1:
                raise AdmissionError("ambiguous_endpoint")
            if routes:
                route = routes[0]["routing_domain"]
                site = routes[0]["site_id"] or "unassigned"
                collector = str(routes[0]["collector_id"] or "collector-local").strip() or "collector-local"
        collector_prefix = f"{collector}::"
        bucketed_site = f"{collector_prefix}{site}"
        alias = conn.execute( "SELECT agent_id FROM snmp_fabric_aliases WHERE routing_domain=? AND host=? AND port=?",  (route, canonical_host(host), port),).fetchone()
        key = endpoint_key(host, port, route, alias[0] if alias else None)
        # Bucket global and site concurrency per collector so adding remote
        # collectors scales linearly while endpoint exclusion stays cluster-wide.
        counts = conn.execute(
            """SELECT COUNT(*) FILTER (WHERE site_key LIKE ? AND expires_at > clock_timestamp()),
                      COUNT(*) FILTER (WHERE site_key = ? AND expires_at > clock_timestamp()),
                      BOOL_OR(endpoint_key = ? AND expires_at <= clock_timestamp()),
                      BOOL_OR(endpoint_key = ?)
                 FROM snmp_fabric_permits""", (f"{collector_prefix}%", bucketed_site, key, key),
        ).fetchone()
        if counts[2]:
            logger.error("SNMP endpoint quarantined after unconfirmed release (%s)", key[:12])
            raise AdmissionError("endpoint_quarantined")
        if counts[3] or counts[0] >= settings.NETWORK_SNMP_GLOBAL_CONCURRENCY or counts[1] >= settings.NETWORK_SNMP_SITE_CONCURRENCY:
            return None
        token = uuid.uuid4().hex
        conn.execute(
            """INSERT INTO snmp_fabric_permits(endpoint_key,site_key,token,expires_at)
               VALUES (?,?,?,clock_timestamp() + ? * INTERVAL '1 second')""",
            (key, bucketed_site, token, LEASE_SECONDS),
        )
    return Permit(key, token, start + LEASE_SECONDS - 2)

async def _renew(permit):
    try:
        while True:
            await asyncio.sleep(LEASE_SECONDS / 3)
            await run_collection_sync(permit.renew)
    except Exception as exc:
        permit.lost = True
        logger.error("SNMP permit renewal failed (%s)", type(exc).__name__)

@asynccontextmanager
async def shared_permit(host, port, timeout):
    if current_permit.get() is not None:
        raise AdmissionError("nested_permit")
    until = time.monotonic() + max(0, timeout)
    permit = None
    marker = heartbeat = None
    poll_sleep = 0.1
    try:
        while permit is None:
            task = asyncio.create_task(asyncio.to_thread(_claim, host, port))
            try:
                permit = await asyncio.shield(task)
            except asyncio.CancelledError:
                permit = await _finish_lease_operation(task)
                raise
            except AdmissionError:
                raise
            except Exception as exc:
                raise AdmissionError("admission_unavailable") from exc
            if permit is None:
                remaining = until - time.monotonic()
                if remaining <= 0:
                    raise AdmissionError("queue_timeout")
                jittered = poll_sleep * (0.85 + 0.3 * random.random())
                await asyncio.sleep(min(jittered, remaining))
                poll_sleep = min(1.0, poll_sleep * 1.8)
        if timeout > 0 and time.monotonic() >= until:
            raise AdmissionError("queue_timeout")
        permit.check()
        marker = current_permit.set(permit)
        heartbeat = asyncio.create_task(_renew(permit))
        yield permit
        permit.check()
    finally:
        if marker is not None:
            current_permit.reset(marker)
        if permit:
            permit.lost = True
            async def cleanup():
                if heartbeat:
                    heartbeat.cancel()
                    await asyncio.gather(heartbeat, return_exceptions=True)
                try:
                    await asyncio.to_thread(permit.release)
                except Exception as exc:
                    logger.error("SNMP execution permit release failed (%s)", type(exc).__name__)
            task = asyncio.create_task(cleanup())
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await _finish_lease_operation(task)
                raise
