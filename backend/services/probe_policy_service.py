"""Administrator-approved private destinations for probes (PR04).

Environment variables (``OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS``) stay the
outer switch; a policy row only narrows what is allowed inside it.
"""
from __future__ import annotations

import ipaddress
import uuid
from datetime import datetime, timezone

from database import get_db_connection

PURPOSES = {"platform_egress", "customer_reachability", "wan_path"}

# Never approvable, whatever the administrator types.
_FORBIDDEN = tuple(ipaddress.ip_network(net) for net in (
    "0.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "224.0.0.0/4", "240.0.0.0/4",
    "::/128", "::1/128", "fe80::/10", "ff00::/8",
))


def _validate(network: str) -> ipaddress._BaseNetwork:
    try:
        parsed = ipaddress.ip_network(str(network).strip(), strict=False)
    except ValueError as exc:
        raise ValueError("network must be a CIDR such as 10.20.0.0/24") from exc
    if parsed.is_global:
        raise ValueError("public networks do not need a policy")
    if any(parsed.version == bad.version and parsed.overlaps(bad) for bad in _FORBIDDEN):
        raise ValueError("loopback, link-local, metadata and multicast ranges cannot be approved")
    if (parsed.version == 4 and parsed.prefixlen < 16) or (parsed.version == 6 and parsed.prefixlen < 48):
        raise ValueError("network is too large (minimum /16 for IPv4, /48 for IPv6)")
    return parsed


def list_policies() -> list[dict]:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT id, tenant_id, network::text AS network, purpose, description, approved_by, approved_at, "
            "expires_at, enabled, (enabled AND (expires_at IS NULL OR expires_at > now())) AS active "
            "FROM probe_destination_policies ORDER BY approved_at DESC, id"
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def create_policy(payload: dict, *, approved_by: str) -> dict:
    network = _validate(payload.get("network", ""))
    purpose = str(payload.get("purpose") or "")
    if purpose not in PURPOSES:
        raise ValueError("unsupported purpose")
    expires_at = payload.get("expires_at")
    if expires_at:
        try:
            expires = datetime.fromisoformat(str(expires_at).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError("expires_at must be ISO 8601") from exc
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if expires <= datetime.now(timezone.utc):
            raise ValueError("expires_at must be in the future")
        expires_at = expires.isoformat()
    policy_id = f"pdp-{uuid.uuid4().hex[:16]}"
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO probe_destination_policies (id, network, purpose, description, approved_by, expires_at) "
            "VALUES (?, CAST(? AS cidr), ?, ?, ?, ?)",
            (policy_id, str(network), purpose, str(payload.get("description") or "")[:200], approved_by, expires_at),
        )
        conn.commit()
    finally:
        conn.close()
    from services.outbound_probe_service import reset_policy_cache
    reset_policy_cache()
    return {"id": policy_id, "network": str(network), "purpose": purpose, "expires_at": expires_at, "enabled": True}


def disable_policy(policy_id: str) -> bool:
    conn = get_db_connection()
    try:
        row = conn.execute(
            "UPDATE probe_destination_policies SET enabled = FALSE WHERE id = ? AND enabled RETURNING id", (policy_id,)
        ).fetchone()
        conn.commit()
    finally:
        conn.close()
    from services.outbound_probe_service import reset_policy_cache
    reset_policy_cache()
    return bool(row)
