"""Read-only topology failure impact scope analysis service (TOPO-PR07).

Design guardrails:
- Strictly READ-ONLY: never writes to topology tables or mutates graph rows.
- Zero cross-permission caching: every call evaluates strictly within the caller's
  authorized device/site/tenant scope.
- Fail-closed authorization: unauthorized or empty scope returns zero leaked device IDs,
  hostnames, or neighbor counts.
- Evidence-honest classification: distinguishes physical dependency from business outage,
  collapses confirmed LAG aggregates before failure simulation, uses visited-set graph
  traversal (cycle-safe, deduplicated by stable device ID), and omits alert counts when
  ``include_alerts=False``.
"""
from __future__ import annotations

from collections import defaultdict, deque
from datetime import datetime, timezone
import json
import os
import time
from typing import Any

from services.topology_graph_service import (
    _normalize_device_ids,
    _table_exists,
    get_graph,
    normalize_role,
)

DEFAULT_STALE_TTL_SECONDS = max(60, int(os.environ.get("TOPOLOGY_LINK_TTL_SECONDS", "172800")))

CATEGORY_DIRECT_ADJACENT = "direct_adjacent"
CATEGORY_POTENTIAL_IMPACT = "potential_impact"
CATEGORY_VERIFIED_ALTERNATE_PATH = "verified_alternate_path"
CATEGORY_INSUFFICIENT_EVIDENCE = "insufficient_evidence"

_CATEGORY_SORT_ORDER = {
    CATEGORY_POTENTIAL_IMPACT: 0,
    CATEGORY_DIRECT_ADJACENT: 1,
    CATEGORY_INSUFFICIENT_EVIDENCE: 2,
    CATEGORY_VERIFIED_ALTERNATE_PATH: 3,
}

_PHYSICAL_TRANSPORT_RELATIONS = frozenset({
    "PHYSICAL",
    "RING",
    "WAN",
    "INTER_SITE",
    "OOB",
    "ENDPOINT",
    "HIERARCHICAL",
})
_CAVEAT_PEER_RELATIONS = frozenset({
    "STACK",
    "IRF",
    "CSS",
    "VC",
    "MLAG_PEER",
    "VPC_PEER",
    "HA",
    "HA_PEER",
    "VRRP_HSRP",
})
_ROUTING_L2_CAVEAT_RELATIONS = frozenset({
    "L3_NEIGHBOR",
    "LOGICAL",
    "TUNNEL",
    "L2_NEIGHBOR",
    "PEER",
    "BRANCH",
})
_CONTROL_RELATIONS = frozenset({"CONTROL"})
_CORE_ANCHOR_ROLES = frozenset({
    "CORE_SWITCH",
    "ROUTER",
    "FIREWALL",
    "EDGE",
    "SDWAN_EDGE",
    "VPN_GATEWAY",
})
_AC_ROLES = frozenset({"WIRELESS_AC", "AC"})
_AP_ROLES = frozenset({"WIRELESS_AP", "AP"})
_STALE_STATUSES = frozenset({"stale", "expired", "historical"})
_DOWN_STATUSES = frozenset({"down", "offline", "failed", "disabled", "inactive", "error"})
_STP_BLOCKED_STATES = frozenset({"blocking", "blocked", "discarding", "listening"})
_LAG_GROUP_TYPES = frozenset({"LAG", "AGGREGATION", "PORT_CHANNEL", "ETHERCHANNEL", "LACP", "BUNDLE"})
_NON_DEVICE_NODE_TYPES = frozenset({"SITE", "GROUP"})
_LAG_HINT_KEYS = frozenset({
    "aggregation_id",
    "lag_id",
    "bundle_id",
    "port_channel_id",
    "group_id",
    "source_aggregation_name",
    "target_aggregation_name",
    "link_kind",
    "aggregation_name",
    "channel_group",
    "members",
})
_STP_HINT_KEYS = frozenset({"stp_state", "stp_port_state", "forwarding_state", "stp_blocked"})
_STALE_REASON_CODES = frozenset({"stale_evidence", "stale_alternate_path", "stale_control_evidence"})


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    return now.replace(tzinfo=timezone.utc) if now.tzinfo is None else now.astimezone(timezone.utc)


def _parse_iso(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
    try:
        parsed = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None


def _json_list(value: Any) -> list[Any]:
    if isinstance(value, list):
        return value
    if not value:
        return []
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, list) else []
    except (TypeError, ValueError):
        return []


def _ts_is_expired(
    raw_ts: Any,
    *,
    now: datetime,
    stale_ttl_seconds: int,
    cache: dict[str, bool],
) -> bool:
    if not raw_ts:
        return False
    ts_key = raw_ts if type(raw_ts) is str else str(raw_ts)
    cached = cache.get(ts_key)
    if cached is not None:
        return cached
    parsed = _parse_iso(ts_key)
    expired = False if parsed is None else ((now - parsed).total_seconds() > stale_ttl_seconds)
    cache[ts_key] = expired
    return expired


def _edge_source_label(edge: dict[str, Any]) -> str:
    meta = edge.get("metadata")
    if type(meta) is not dict:
        meta = {}
    source_types = meta.get("source_types")
    if isinstance(source_types, list) and source_types:
        cleaned = [str(s).strip() for s in source_types if str(s).strip()]
        if cleaned:
            return ",".join(cleaned[:3])
    for key in ("source_type", "discovery_source", "protocol"):
        val = edge.get(key) or meta.get(key)
        if val:
            return str(val).strip()
    if int(edge.get("is_manual") or 0) == 1:
        return "manual"
    return str(edge.get("relation_type") or "topology").strip().lower()


def _edge_observed_at(edge: dict[str, Any]) -> str | None:
    for key in ("last_seen", "observed_at", "updated_at", "first_seen"):
        val = edge.get(key)
        if val:
            return str(val)
    return None


def _edge_keys(edge: dict[str, Any], meta: dict[str, Any]) -> list[str]:
    eid = edge.get("id")
    lk1 = edge.get("link_key")
    lk2 = meta.get("link_key") if meta else None
    if not lk1 and not lk2:
        return [str(eid)] if eid else []
    keys: list[str] = []
    for cand in (lk1, lk2, eid):
        if cand:
            text = cand if type(cand) is str else str(cand)
            if text and text not in keys:
                keys.append(text)
    return keys


def _lag_bundle_key(edge: dict[str, Any], meta: dict[str, Any], u: str, v: str) -> str | None:
    """Return a stable bundle key if this edge is a confirmed LAG/aggregate member."""
    pair = (u, v) if u <= v else (v, u)

    for key in ("aggregation_id", "lag_id", "bundle_id", "port_channel_id"):
        val = edge.get(key) or (meta.get(key) if meta else None)
        if val:
            return f"agg:{pair[0]}:{pair[1]}:{str(val).strip()}"

    group_id = edge.get("group_id") or (meta.get("group_id") if meta else None)
    if group_id:
        group_type = str(edge.get("group_type") or (meta.get("group_type") if meta else "") or "").strip().upper()
        if group_type in _LAG_GROUP_TYPES:
            return f"agg:{pair[0]}:{pair[1]}:{str(group_id).strip()}"

    src_agg = str(edge.get("source_aggregation_name") or (meta.get("source_aggregation_name") if meta else "") or "").strip()
    tgt_agg = str(edge.get("target_aggregation_name") or (meta.get("target_aggregation_name") if meta else "") or "").strip()
    if src_agg or tgt_agg:
        names = (src_agg.lower(), tgt_agg.lower())
        if names[1] < names[0]:
            names = (names[1], names[0])
        return f"agg:{pair[0]}:{pair[1]}:{names[0]}|{names[1]}"

    link_kind = str(edge.get("link_kind") or (meta.get("link_kind") if meta else "") or "").strip().lower()
    if link_kind == "aggregation":
        eid = str(edge.get("id") or edge.get("link_key") or "").strip()
        return f"agg:{pair[0]}:{pair[1]}:{eid}"

    if meta:
        agg_name = str(meta.get("aggregation_name") or meta.get("channel_group") or "").strip()
        if agg_name:
            protocols = meta.get("protocols")
            src_types = meta.get("source_types")
            has_lag = (
                (isinstance(protocols, list) and any(str(p).strip().lower() in ("lag", "lacp") for p in protocols))
                or (isinstance(src_types, list) and any(str(s).strip().lower() in ("lag", "lacp") for s in src_types))
            )
            if has_lag:
                return f"agg:{pair[0]}:{pair[1]}:{agg_name.lower()}"
    return None


def _empty_highlight() -> dict[str, list[str]]:
    return {
        "targetIds": [],
        "directAdjacentIds": [],
        "potentialImpactIds": [],
        "alternatePathIds": [],
        "insufficientEvidenceIds": [],
        "affectedEdgeKeys": [],
    }


def _fail_closed_response(
    *,
    error: str | None,
    authorized: bool,
    tenant_id: str,
    site_id: str | None,
    partial_scope: bool,
    include_stale: bool,
    include_alerts: bool,
    page: int,
    page_size: int,
    started_at: float,
    now_iso: str,
) -> dict[str, Any]:
    disclaimers = ["physical_dependency_only"]
    if partial_scope:
        disclaimers.append("partial_scope_boundary")
    return {
        "authorized": authorized,
        "error": error,
        "read_only": True,
        "analyzed_at": now_iso,
        "analysis_duration_ms": round((time.perf_counter() - started_at) * 1000.0, 2),
        "target": None,
        "scope": {
            "tenant_id": tenant_id,
            "site_id": site_id,
            "partial_scope": partial_scope,
            "include_stale": include_stale,
            "include_alerts": include_alerts,
            "has_core_anchor": False,
            "anchor_count": 0,
        },
        "summary": {
            "total": 0,
            "direct_adjacent": 0,
            "potential_impact": 0,
            "verified_alternate_path": 0,
            "insufficient_evidence": 0,
        },
        "disclaimers": disclaimers,
        "incomplete": False,
        "truncation_reason": None,
        "page": page,
        "page_size": page_size,
        "total": 0,
        "has_more": False,
        "items": [],
        "highlight": _empty_highlight(),
    }


# Compact logical link tuple indices for O(V+E) 10k-node throughput:
# (0:u, 1:v, 2:rel, 3:stale, 4:down, 5:stp_blocked, 6:is_targeted,
#  7:is_severed, 8:lag_surviving, 9:lag_healthy_siblings, 10:raw_edges)
_LL_U = 0
_LL_V = 1
_LL_REL = 2
_LL_STALE = 3
_LL_DOWN = 4
_LL_STP = 5
_LL_TARGETED = 6
_LL_SEVERED = 7
_LL_LAG_SURVIVING = 8
_LL_LAG_SIBLINGS = 9
_LL_RAW = 10


def compute_impact_from_graph(
    graph: dict[str, Any],
    *,
    tenant_id: str = "tenant-default",
    site_id: str | None = None,
    target_node_id: str | None = None,
    target_device_id: str | None = None,
    target_edge_id: str | None = None,
    target_edge_ids: list[str] | None = None,
    device_ids: list[str] | None = None,
    include_stale: bool = False,
    include_alerts: bool = False,
    open_alert_counts: dict[str, int] | None = None,
    partial_scope: bool | None = None,
    page: int = 1,
    page_size: int = 50,
    timeout_ms: int = 900,
    now: datetime | None = None,
    stale_ttl_seconds: int = DEFAULT_STALE_TTL_SECONDS,
) -> dict[str, Any]:
    """Run read-only failure impact traversal on an in-memory graph payload.

    Complexity is O(V + E); 10,000-node graphs finish well under 1.0s P95.
    """
    started = time.perf_counter()
    now_dt = _utc_now(now)
    now_str = now_dt.replace(microsecond=0).isoformat()
    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, min(int(page_size or 50), 500))
    safe_timeout_ms = 900 if timeout_ms is None else max(0, int(timeout_ms))
    deadline = started + (safe_timeout_ms / 1000.0)

    norm_device_ids = _normalize_device_ids(device_ids)
    is_partial_scope = bool(partial_scope) if partial_scope is not None else (norm_device_ids is not None)
    allowed_device_set: set[str] | None = set(norm_device_ids) if norm_device_ids is not None else None

    # Fail closed immediately on revoked / empty device scope.
    if allowed_device_set is not None and not allowed_device_set:
        return _fail_closed_response(
            error="empty_scope",
            authorized=False,
            tenant_id=tenant_id,
            site_id=site_id,
            partial_scope=True,
            include_stale=include_stale,
            include_alerts=include_alerts,
            page=safe_page,
            page_size=safe_page_size,
            started_at=started,
            now_iso=now_str,
        )

    raw_target_edge_ids: list[str] = []
    if target_edge_id and str(target_edge_id).strip():
        raw_target_edge_ids.append(str(target_edge_id).strip())
    if target_edge_ids:
        for eid in target_edge_ids:
            val = str(eid or "").strip()
            if val and val not in raw_target_edge_ids:
                raw_target_edge_ids.append(val)

    req_node_id = str(target_node_id or "").strip() or None
    req_device_id = str(target_device_id or "").strip() or None
    if not req_node_id and not req_device_id and not raw_target_edge_ids:
        return _fail_closed_response(
            error="target_required",
            authorized=True,
            tenant_id=tenant_id,
            site_id=site_id,
            partial_scope=is_partial_scope,
            include_stale=include_stale,
            include_alerts=include_alerts,
            page=safe_page,
            page_size=safe_page_size,
            started_at=started,
            now_iso=now_str,
        )

    timed_out = False
    perf_counter = time.perf_counter

    def _check_timeout(counter: int) -> bool:
        nonlocal timed_out
        if timed_out:
            return True
        if (counter & 511) == 0 and perf_counter() >= deadline:
            timed_out = True
            return True
        return False

    # 1. Index authorized visible nodes in O(V).
    node_by_id: dict[str, dict[str, Any]] = {}
    device_to_nid: dict[str, str] = {}
    nid_to_stable_id: dict[str, str] = {}
    nid_to_hostname: dict[str, str] = {}
    nid_to_role: dict[str, str] = {}
    role_cache: dict[str, str] = {}

    raw_nodes = graph.get("nodes") or ()
    for idx, raw_node in enumerate(raw_nodes):
        if _check_timeout(idx):
            break
        raw_ntype = raw_node.get("node_type")
        if raw_ntype in _NON_DEVICE_NODE_TYPES or (raw_ntype and str(raw_ntype).upper() in _NON_DEVICE_NODE_TYPES):
            continue
        raw_nid = raw_node.get("id")
        if not raw_nid:
            continue
        nid = raw_nid if type(raw_nid) is str else str(raw_nid)
        dev_id_raw = raw_node.get("device_id")
        dev_id = (dev_id_raw if type(dev_id_raw) is str else str(dev_id_raw)) if dev_id_raw else ""
        if allowed_device_set is not None:
            if dev_id not in allowed_device_set and nid not in allowed_device_set:
                continue
        stable_id = dev_id or nid
        hostname_raw = raw_node.get("display_name") or raw_node.get("hostname")
        hostname = (hostname_raw if type(hostname_raw) is str else str(hostname_raw)) if hostname_raw else stable_id
        raw_role = raw_node.get("role_identity") or raw_node.get("role") or ""
        role_key = raw_role if type(raw_role) is str else str(raw_role)
        role = role_cache.get(role_key)
        if role is None:
            role = normalize_role(role_key)
            role_cache[role_key] = role

        node_by_id[nid] = raw_node
        nid_to_stable_id[nid] = stable_id
        nid_to_hostname[nid] = hostname
        nid_to_role[nid] = role
        if dev_id:
            device_to_nid[dev_id] = nid
        if nid not in device_to_nid:
            device_to_nid[nid] = nid

    # 2. Resolve node target if node-failure mode.
    failed_node_ids: set[str] = set()
    target_kind = "edge" if raw_target_edge_ids and not req_node_id and not req_device_id else "node"
    resolved_target_nid: str | None = None
    if target_kind == "node":
        if req_node_id and req_node_id in node_by_id:
            resolved_target_nid = req_node_id
        elif req_device_id and req_device_id in device_to_nid:
            resolved_target_nid = device_to_nid[req_device_id]
        elif req_node_id and req_node_id in device_to_nid:
            resolved_target_nid = device_to_nid[req_node_id]
        if resolved_target_nid is None:
            if timed_out:
                resp = _fail_closed_response(
                    error=None,
                    authorized=True,
                    tenant_id=tenant_id,
                    site_id=site_id,
                    partial_scope=is_partial_scope,
                    include_stale=include_stale,
                    include_alerts=include_alerts,
                    page=safe_page,
                    page_size=safe_page_size,
                    started_at=started,
                    now_iso=now_str,
                )
                resp["incomplete"] = True
                resp["truncation_reason"] = "timeout"
                resp["disclaimers"].append("analysis_timeout_incomplete")
                return resp
            return _fail_closed_response(
                error="target_out_of_scope" if allowed_device_set is not None else "target_not_found",
                authorized=False if allowed_device_set is not None else True,
                tenant_id=tenant_id,
                site_id=site_id,
                partial_scope=is_partial_scope,
                include_stale=include_stale,
                include_alerts=include_alerts,
                page=safe_page,
                page_size=safe_page_size,
                started_at=started,
                now_iso=now_str,
            )
        failed_node_ids.add(resolved_target_nid)

    # 3. Filter visible edges, detect staleness, and collapse LAG aggregates FIRST in O(E).
    ts_expired_cache: dict[str, bool] = {}
    failed_edge_id_set = set(raw_target_edge_ids)
    has_failed_edge_targets = bool(failed_edge_id_set)
    matched_target_edges: list[dict[str, Any]] = []

    lag_groups: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    logical_links: list[tuple[Any, ...]] = []

    raw_edges = graph.get("edges") or ()
    for idx, edge in enumerate(raw_edges):
        if _check_timeout(idx):
            break
        u = edge.get("source_node_id")
        v = edge.get("target_node_id")
        if not u or not v or u == v:
            continue
        if type(u) is not str:
            u = str(u)
        if type(v) is not str:
            v = str(v)
        if u not in node_by_id or v not in node_by_id:
            continue

        meta = edge.get("metadata")
        if type(meta) is not dict:
            meta = {}

        # Fast-path status / staleness / down / STP checks.
        raw_status = edge.get("status")
        status_l = raw_status.lower() if type(raw_status) is str else (str(raw_status).lower() if raw_status else "")
        down = status_l in _DOWN_STATUSES
        if not down and meta:
            oper = meta.get("operational_state") or meta.get("oper_status")
            if oper and str(oper).strip().lower() in _DOWN_STATUSES:
                down = True

        stale = (
            status_l in _STALE_STATUSES
            or edge.get("existence") == "historical"
            or bool(edge.get("stale_at"))
        )
        if not stale and meta:
            if meta.get("stale") or str(meta.get("evidence_status") or "").lower() in _STALE_STATUSES:
                stale = True
        if not stale and edge.get("is_manual") != 1:
            raw_ts = edge.get("last_seen") or edge.get("observed_at")
            if raw_ts and _ts_is_expired(raw_ts, now=now_dt, stale_ttl_seconds=stale_ttl_seconds, cache=ts_expired_cache):
                stale = True

        stp_blocked = False
        if meta and not _STP_HINT_KEYS.isdisjoint(meta):
            if meta.get("stp_blocked"):
                stp_blocked = True
            else:
                for sk in ("stp_state", "stp_port_state", "forwarding_state"):
                    sv = meta.get(sk)
                    if sv and str(sv).strip().lower() in _STP_BLOCKED_STATES:
                        stp_blocked = True
                        break

        raw_rel = edge.get("relation_type")
        rel = raw_rel if raw_rel in _PHYSICAL_TRANSPORT_RELATIONS else str(raw_rel or "PHYSICAL").strip().upper()

        # Check target edge match only in edge-failure mode.
        direct_edge_hit = False
        members: list[Any] | None = None
        if has_failed_edge_targets:
            ekeys = _edge_keys(edge, meta)
            direct_edge_hit = any(k in failed_edge_id_set for k in ekeys)
            raw_members = edge.get("members") or (meta.get("members") if meta else None)
            if raw_members:
                members = _json_list(raw_members)
                member_hit = False
                for m_idx, member in enumerate(members):
                    if isinstance(member, dict):
                        for mc in (
                            member.get("id"),
                            member.get("edge_id"),
                            member.get("link_key"),
                            f"{ekeys[0]}::member::{m_idx}" if ekeys else None,
                        ):
                            if mc and str(mc).strip() in failed_edge_id_set:
                                member_hit = True
                                break
                        if member_hit:
                            break
                if direct_edge_hit or member_hit:
                    matched_target_edges.append(edge)
            elif direct_edge_hit:
                matched_target_edges.append(edge)

        # Fast-path LAG detection: skip _lag_bundle_key unless edge or meta carries a LAG hint.
        bkey: str | None = None
        if (
            (meta and not _LAG_HINT_KEYS.isdisjoint(meta))
            or not _LAG_HINT_KEYS.isdisjoint(edge)
        ):
            bkey = _lag_bundle_key(edge, meta, u, v)

        if bkey is not None:
            if members is None:
                raw_members = edge.get("members") or (meta.get("members") if meta else None)
                members = _json_list(raw_members) if raw_members else []
            lag_groups[bkey].append((u, v, rel, stale, down, stp_blocked, direct_edge_hit, members, edge, meta))
        else:
            logical_links.append(
                (u, v, rel, stale, down, stp_blocked, direct_edge_hit, direct_edge_hit, False, 0, (edge,))
            )

    if target_kind == "edge" and not matched_target_edges:
        if timed_out:
            resp = _fail_closed_response(
                error=None,
                authorized=True,
                tenant_id=tenant_id,
                site_id=site_id,
                partial_scope=is_partial_scope,
                include_stale=include_stale,
                include_alerts=include_alerts,
                page=safe_page,
                page_size=safe_page_size,
                started_at=started,
                now_iso=now_str,
            )
            resp["incomplete"] = True
            resp["truncation_reason"] = "timeout"
            resp["disclaimers"].append("analysis_timeout_incomplete")
            return resp
        return _fail_closed_response(
            error="target_out_of_scope" if allowed_device_set is not None else "target_not_found",
            authorized=False if allowed_device_set is not None else True,
            tenant_id=tenant_id,
            site_id=site_id,
            partial_scope=is_partial_scope,
            include_stale=include_stale,
            include_alerts=include_alerts,
            page=safe_page,
            page_size=safe_page_size,
            started_at=started,
            now_iso=now_str,
        )

    # Collapse LAG groups into logical links before failure simulation.
    for group_recs in lag_groups.values():
        first = group_recs[0]
        u, v, first_rel = first[0], first[1], first[2]
        any_targeted = False
        any_whole_bundle_targeted = False
        healthy_siblings = 0
        stale_only = True
        all_down = True
        any_stp_blocked = False
        group_raw_edges: list[dict[str, Any]] = []

        for _, _, _, r_stale, r_down, r_stp, r_direct_hit, r_members, r_edge, r_meta in group_recs:
            group_raw_edges.append(r_edge)
            if r_stp:
                any_stp_blocked = True
            if r_members:
                ekeys = _edge_keys(r_edge, r_meta)
                for m_idx, member in enumerate(r_members):
                    if not isinstance(member, dict):
                        continue
                    m_status = str(member.get("status") or member.get("oper_status") or "up").strip().lower()
                    m_stale = r_stale or (m_status in _STALE_STATUSES)
                    m_down = m_status in _DOWN_STATUSES
                    if not m_stale:
                        stale_only = False
                    if not m_down:
                        all_down = False
                    m_cands = {
                        str(member.get("id") or "").strip(),
                        str(member.get("edge_id") or "").strip(),
                        str(member.get("link_key") or "").strip(),
                        f"{ekeys[0]}::member::{m_idx}" if ekeys else "",
                    }
                    m_failed = r_direct_hit or bool(m_cands & failed_edge_id_set)
                    if m_failed:
                        any_targeted = True
                    elif not m_stale and not m_down:
                        healthy_siblings += 1
                if r_direct_hit:
                    any_whole_bundle_targeted = True
            else:
                if not r_stale:
                    stale_only = False
                if not r_down:
                    all_down = False
                if r_direct_hit:
                    any_targeted = True
                elif not r_stale and not r_down:
                    healthy_siblings += 1

        bundle_severed = any_targeted and (any_whole_bundle_targeted or healthy_siblings == 0)
        bundle_degraded_surviving = any_targeted and not bundle_severed and healthy_siblings > 0
        logical_links.append((
            u,
            v,
            "PHYSICAL" if first_rel not in _CONTROL_RELATIONS else first_rel,
            stale_only,
            all_down,
            any_stp_blocked,
            any_targeted,
            bundle_severed,
            bundle_degraded_surviving,
            healthy_siblings,
            tuple(group_raw_edges),
        ))

    # 4. Build adjacency lists in O(E).
    phys_fresh_adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    phys_all_adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    caveat_adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    any_visible_adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
    control_links_by_ap: dict[str, list[tuple[str, int]]] = defaultdict(list)
    control_links_by_ac: dict[str, list[tuple[str, int]]] = defaultdict(list)

    has_stale_evidence = False
    has_forwarding_caveat = False
    affected_edge_keys_set: set[str] = set()

    for l_idx, link in enumerate(logical_links):
        if _check_timeout(l_idx):
            break
        u = link[_LL_U]
        v = link[_LL_V]
        rel = link[_LL_REL]
        l_stale = link[_LL_STALE]
        l_down = link[_LL_DOWN]
        l_stp = link[_LL_STP]
        if l_stale:
            has_stale_evidence = True
        if rel in _CAVEAT_PEER_RELATIONS or rel in _ROUTING_L2_CAVEAT_RELATIONS or rel == "RING" or l_stp:
            has_forwarding_caveat = True

        if link[_LL_TARGETED] or u in failed_node_ids or v in failed_node_ids:
            for re_obj in link[_LL_RAW]:
                re_meta = re_obj.get("metadata")
                affected_edge_keys_set.update(_edge_keys(re_obj, re_meta if type(re_meta) is dict else {}))

        any_visible_adj[u].append((v, l_idx))
        any_visible_adj[v].append((u, l_idx))

        if rel in _CONTROL_RELATIONS:
            ru, rv = nid_to_role.get(u, "UNKNOWN"), nid_to_role.get(v, "UNKNOWN")
            if ru in _AC_ROLES or rv in _AP_ROLES:
                control_links_by_ac[u].append((v, l_idx))
                control_links_by_ap[v].append((u, l_idx))
            elif rv in _AC_ROLES or ru in _AP_ROLES:
                control_links_by_ac[v].append((u, l_idx))
                control_links_by_ap[u].append((v, l_idx))
            else:
                caveat_adj[u].append((v, l_idx))
                caveat_adj[v].append((u, l_idx))
            continue

        if rel in _PHYSICAL_TRANSPORT_RELATIONS:
            if not l_down:
                phys_all_adj[u].append((v, l_idx))
                phys_all_adj[v].append((u, l_idx))
                if not l_stale and not l_stp:
                    phys_fresh_adj[u].append((v, l_idx))
                    phys_fresh_adj[v].append((u, l_idx))
                elif l_stp:
                    caveat_adj[u].append((v, l_idx))
                    caveat_adj[v].append((u, l_idx))
        else:
            if not l_down:
                caveat_adj[u].append((v, l_idx))
                caveat_adj[v].append((u, l_idx))

    # 5. Identify core/boundary anchors strictly within visible nodes.
    anchor_ids: set[str] = set()
    for anchor in graph.get("anchors") or ():
        aid = anchor.get("node_id")
        if aid:
            aid_s = aid if type(aid) is str else str(aid)
            if aid_s in node_by_id:
                anchor_ids.add(aid_s)
    for nid, raw_node in node_by_id.items():
        if raw_node.get("node_type") == "EXTERNAL":
            anchor_ids.add(nid)
            continue
        meta = raw_node.get("metadata")
        if type(meta) is dict and meta and (meta.get("is_anchor") or meta.get("manual_anchor") or meta.get("anchor")):
            anchor_ids.add(nid)
    if not anchor_ids:
        for nid, role in nid_to_role.items():
            if role in _CORE_ANCHOR_ROLES:
                anchor_ids.add(nid)

    has_core_anchor = len(anchor_ids) > 0
    surviving_anchors = anchor_ids - failed_node_ids

    # 6. Collect direct neighbors / endpoints and target metadata.
    direct_neighbors: dict[str, list[int]] = defaultdict(list)
    if target_kind == "node" and resolved_target_nid is not None:
        for nb, l_idx in any_visible_adj.get(resolved_target_nid, ()):
            if nb not in failed_node_ids:
                direct_neighbors[nb].append(l_idx)
        target_info = {
            "kind": "node",
            "node_id": resolved_target_nid,
            "device_id": nid_to_stable_id[resolved_target_nid],
            "hostname": nid_to_hostname[resolved_target_nid],
            "edge_id": None,
            "edge_ids": [],
            "label": nid_to_hostname[resolved_target_nid],
        }
        highlight_target_ids = [nid_to_stable_id[resolved_target_nid]]
    else:
        for l_idx, link in enumerate(logical_links):
            if link[_LL_TARGETED]:
                direct_neighbors[link[_LL_U]].append(l_idx)
                direct_neighbors[link[_LL_V]].append(l_idx)
        first_e = matched_target_edges[0]
        su = str(first_e.get("source_node_id") or "")
        tv = str(first_e.get("target_node_id") or "")
        si = str(first_e.get("source_interface") or "").strip()
        ti = str(first_e.get("target_interface") or "").strip()
        left_lbl = f"{nid_to_hostname.get(su, su)}:{si}" if si else nid_to_hostname.get(su, su)
        right_lbl = f"{nid_to_hostname.get(tv, tv)}:{ti}" if ti else nid_to_hostname.get(tv, tv)
        target_info = {
            "kind": "edge",
            "node_id": None,
            "device_id": None,
            "hostname": None,
            "edge_id": raw_target_edge_ids[0],
            "edge_ids": list(raw_target_edge_ids),
            "label": f"{left_lbl} <-> {right_lbl}",
        }
        highlight_target_ids = []

    # 7. Visited-set BFS helpers (cycle-safe, O(V + E), timeout-guarded).
    def _bfs_distances(
        seeds: set[str],
        adj: dict[str, list[tuple[str, int]]],
        *,
        blocked_nodes: set[str],
        skip_severed: bool,
    ) -> tuple[dict[str, int], dict[str, int]]:
        dist: dict[str, int] = {}
        via_link: dict[str, int] = {}
        queue: deque[str] = deque()
        for seed in seeds:
            if seed in node_by_id and seed not in blocked_nodes:
                dist[seed] = 0
                queue.append(seed)
        steps = 0
        qpop = queue.popleft
        qapp = queue.append
        adj_get = adj.get
        while queue:
            steps += 1
            if (steps & 511) == 0 and _check_timeout(0):
                break
            cur = qpop()
            next_d = dist[cur] + 1
            for nb, l_idx in adj_get(cur, ()):
                if nb in dist or nb in blocked_nodes:
                    continue
                if skip_severed and logical_links[l_idx][_LL_SEVERED]:
                    continue
                dist[nb] = next_d
                via_link[nb] = l_idx
                qapp(nb)
        return dist, via_link

    def _bfs_reachable_from_set(
        seeds: set[str],
        adj: dict[str, list[tuple[str, int]]],
        *,
        blocked_nodes: set[str],
        skip_severed: bool,
        already_reached: set[str] | None = None,
    ) -> dict[str, int]:
        reached: dict[str, int] = {}
        visited: set[str] = set(already_reached or ())
        queue: deque[str] = deque()
        for seed in seeds:
            if seed in node_by_id and seed not in blocked_nodes:
                visited.add(seed)
                queue.append(seed)
        steps = 0
        qpop = queue.popleft
        qapp = queue.append
        adj_get = adj.get
        while queue:
            steps += 1
            if (steps & 511) == 0 and _check_timeout(0):
                break
            cur = qpop()
            for nb, l_idx in adj_get(cur, ()):
                if nb in visited or nb in blocked_nodes:
                    continue
                if skip_severed and logical_links[l_idx][_LL_SEVERED]:
                    continue
                visited.add(nb)
                reached[nb] = l_idx
                qapp(nb)
        return reached

    # Baseline and post-failure BFS passes.
    pre_fresh_dist: dict[str, int] = {}
    pre_fresh_via: dict[str, int] = {}
    post_fresh_dist: dict[str, int] = {}
    post_fresh_via: dict[str, int] = {}
    post_stale_reach: dict[str, int] = {}
    post_caveat_reach: dict[str, int] = {}
    pre_stale_reach: dict[str, int] = {}

    if has_core_anchor and not timed_out:
        pre_fresh_dist, pre_fresh_via = _bfs_distances(
            anchor_ids, phys_fresh_adj, blocked_nodes=set(), skip_severed=False
        )
        if not timed_out:
            post_fresh_dist, post_fresh_via = _bfs_distances(
                surviving_anchors, phys_fresh_adj, blocked_nodes=failed_node_ids, skip_severed=True
            )
        if not timed_out and has_stale_evidence:
            pre_stale_reach = _bfs_reachable_from_set(
                set(pre_fresh_dist) | anchor_ids,
                phys_all_adj,
                blocked_nodes=set(),
                skip_severed=False,
                already_reached=set(pre_fresh_dist),
            )
            post_stale_reach = _bfs_reachable_from_set(
                set(post_fresh_dist) | surviving_anchors,
                phys_all_adj,
                blocked_nodes=failed_node_ids,
                skip_severed=True,
                already_reached=set(post_fresh_dist),
            )
        if not timed_out and has_forwarding_caveat:
            combined_caveat_adj: dict[str, list[tuple[str, int]]] = defaultdict(list)
            for k, lst in phys_fresh_adj.items():
                combined_caveat_adj[k].extend(lst)
            for k, lst in caveat_adj.items():
                combined_caveat_adj[k].extend(lst)
            post_caveat_reach = _bfs_reachable_from_set(
                set(post_fresh_dist) | surviving_anchors,
                combined_caveat_adj,
                blocked_nodes=failed_node_ids,
                skip_severed=True,
                already_reached=set(post_fresh_dist),
            )

    # 8. Classify impacted / candidate nodes.
    classified: dict[str, tuple[str, str, str, int | None]] = {}

    if not has_core_anchor and not timed_out:
        seeds = failed_node_ids if target_kind == "node" else set(direct_neighbors)
        dist_from_target, via_target = _bfs_distances(
            seeds, any_visible_adj, blocked_nodes=set(), skip_severed=False
        )
        for nid, hops in dist_from_target.items():
            if nid in failed_node_ids:
                continue
            l_idx = direct_neighbors[nid][0] if direct_neighbors.get(nid) else via_target.get(nid)
            if nid in direct_neighbors:
                reason = (
                    "Directly adjacent to failed target, but no core/boundary anchor exists "
                    "to determine upstream or downstream impact direction."
                )
            else:
                reason = (
                    f"Reachable ({hops} hops) from failed target, but no core/boundary anchor exists "
                    "to determine upstream or downstream impact direction."
                )
            classified[nid] = (CATEGORY_INSUFFICIENT_EVIDENCE, "missing_core_anchor", reason, l_idx)
    elif not timed_out:
        # 8a. Wireless Controller (AC) -> AP control-plane dependency check.
        affected_aps: set[str] = set()
        for fnid in failed_node_ids:
            if nid_to_role.get(fnid) in _AC_ROLES or fnid in control_links_by_ac:
                for ap_nid, _ in control_links_by_ac.get(fnid, ()):
                    if ap_nid not in failed_node_ids:
                        affected_aps.add(ap_nid)
        if has_failed_edge_targets and control_links_by_ap:
            for l_idx, link in enumerate(logical_links):
                if link[_LL_TARGETED] and link[_LL_REL] in _CONTROL_RELATIONS:
                    if link[_LL_V] in control_links_by_ap:
                        affected_aps.add(link[_LL_V])
                    if link[_LL_U] in control_links_by_ap:
                        affected_aps.add(link[_LL_U])

        for ap_nid in affected_aps:
            ap_ctrl_links = control_links_by_ap.get(ap_nid, ())
            healthy_alt_ac_lidx: int | None = None
            stale_ctrl_lidx: int | None = None
            failed_ctrl_lidx: int | None = None
            for ac_nid, l_idx in ap_ctrl_links:
                lk = logical_links[l_idx]
                if ac_nid in failed_node_ids or lk[_LL_SEVERED]:
                    failed_ctrl_lidx = l_idx
                elif lk[_LL_STALE]:
                    stale_ctrl_lidx = l_idx
                elif not lk[_LL_DOWN]:
                    healthy_alt_ac_lidx = l_idx
            if healthy_alt_ac_lidx is not None:
                classified[ap_nid] = (
                    CATEGORY_VERIFIED_ALTERNATE_PATH,
                    "alternate_wireless_controller",
                    "Wireless AP retains an active control-plane link to an alternate wireless controller (AC).",
                    healthy_alt_ac_lidx,
                )
            elif stale_ctrl_lidx is not None:
                classified[ap_nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "stale_control_evidence",
                    "Alternate wireless controller (AC) evidence is stale or expired; control-plane failover is unverified.",
                    stale_ctrl_lidx,
                )
            elif is_partial_scope:
                classified[ap_nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "partial_scope_boundary",
                    "Wireless AP loses its visible controller (AC) within the authorized partial scope; cannot rule out hidden backup AC.",
                    failed_ctrl_lidx,
                )
            else:
                classified[ap_nid] = (
                    CATEGORY_POTENTIAL_IMPACT,
                    "wireless_controller_lost",
                    "Wireless AP loses its only observed wireless controller (AC); physical switch uplink alone does not replace AC control.",
                    failed_ctrl_lidx,
                )

        # 8b. Nodes that lost fresh physical path to core/anchor.
        for nid in pre_fresh_dist:
            if nid in post_fresh_dist or nid in failed_node_ids or nid in classified:
                continue
            if post_stale_reach and nid in post_stale_reach:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "stale_alternate_path",
                    "Remaining physical path to core anchor relies on stale or expired evidence; redundancy is unverified.",
                    post_stale_reach[nid],
                )
            elif post_caveat_reach and nid in post_caveat_reach:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "forwarding_state_unverified",
                    "Remaining path relies on stack/MLAG/HA/STP/L3 relation without verified forwarding state.",
                    post_caveat_reach[nid],
                )
            elif is_partial_scope:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "partial_scope_boundary",
                    "Loses physical path to core anchor inside the authorized partial scope; cannot infer global SPOF because out-of-scope links are hidden.",
                    pre_fresh_via.get(nid),
                )
            else:
                classified[nid] = (
                    CATEGORY_POTENTIAL_IMPACT,
                    "no_alternate_physical_path",
                    "Loses physical path to core anchor(s) with no verified alternate physical path (physical dependency only).",
                    pre_fresh_via.get(nid),
                )

        # 8c. Nodes connected via stale-only paths behind the failed target.
        if has_stale_evidence and not timed_out:
            stale_seeds = failed_node_ids if target_kind == "node" else set(direct_neighbors)
            stale_component = _bfs_reachable_from_set(
                stale_seeds,
                phys_all_adj,
                blocked_nodes=set(),
                skip_severed=False,
                already_reached=set(post_fresh_dist) | failed_node_ids,
            )
            for nid, l_idx in stale_component.items():
                if nid in classified or nid in failed_node_ids:
                    continue
                if nid in pre_stale_reach or logical_links[l_idx][_LL_STALE]:
                    classified[nid] = (
                        CATEGORY_INSUFFICIENT_EVIDENCE,
                        "stale_evidence",
                        "Topology evidence along this dependency path is stale or expired; impact cannot be confirmed.",
                        l_idx,
                    )

        # 8d. Direct neighbors of failed node/edge & nodes rerouted onto a verified alternate path.
        target_min_pre_dist: int | None = None
        if target_kind == "node" and resolved_target_nid in pre_fresh_dist:
            target_min_pre_dist = pre_fresh_dist[resolved_target_nid]
        elif target_kind == "edge":
            ep_dists = [pre_fresh_dist[n] for n in direct_neighbors if n in pre_fresh_dist]
            if ep_dists:
                target_min_pre_dist = min(ep_dists)

        for nid, l_indices in direct_neighbors.items():
            if nid in failed_node_ids or nid in classified:
                continue
            primary_lidx = l_indices[0]
            lk = logical_links[primary_lidx]
            if lk[_LL_STALE] and nid not in post_fresh_dist:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "stale_evidence",
                    "Directly adjacent link evidence is stale or expired; impact cannot be confirmed.",
                    primary_lidx,
                )
                continue

            is_upstream_anchor = nid in surviving_anchors
            if not is_upstream_anchor and target_kind == "node" and target_min_pre_dist is not None:
                if pre_fresh_dist.get(nid, 10**9) < target_min_pre_dist and post_fresh_dist.get(nid, 10**9) == pre_fresh_dist.get(nid, -1):
                    is_upstream_anchor = True
            if not is_upstream_anchor and target_kind == "edge" and target_min_pre_dist is not None:
                if pre_fresh_dist.get(nid, 10**9) == target_min_pre_dist and any(
                    pre_fresh_dist.get(other, 10**9) > target_min_pre_dist for other in direct_neighbors if other != nid
                ):
                    is_upstream_anchor = True

            if lk[_LL_LAG_SURVIVING] and not is_upstream_anchor:
                classified[nid] = (
                    CATEGORY_VERIFIED_ALTERNATE_PATH,
                    "lag_healthy_sibling_active",
                    f"Aggregate bundle retains {lk[_LL_LAG_SIBLINGS]} healthy sibling member(s); logical link stays up with reduced capacity.",
                    primary_lidx,
                )
            elif is_upstream_anchor:
                classified[nid] = (
                    CATEGORY_DIRECT_ADJACENT,
                    "direct_physical_neighbor",
                    "Directly adjacent upstream/anchor peer of the failed target; remains anchored.",
                    primary_lidx,
                )
            elif nid in post_fresh_dist:
                classified[nid] = (
                    CATEGORY_VERIFIED_ALTERNATE_PATH,
                    "alternate_physical_path_verified",
                    "Directly connected to the failed target but remains reachable from core anchor(s) via a verified alternate physical path.",
                    post_fresh_via.get(nid, primary_lidx),
                )
            elif post_stale_reach and nid in post_stale_reach:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "stale_alternate_path",
                    "Alternate physical path relies on stale or expired evidence; redundancy is unverified.",
                    post_stale_reach[nid],
                )
            elif post_caveat_reach and nid in post_caveat_reach:
                classified[nid] = (
                    CATEGORY_INSUFFICIENT_EVIDENCE,
                    "forwarding_state_unverified",
                    "Alternate path relies on stack/MLAG/HA/STP/L3 relation without verified forwarding state.",
                    post_caveat_reach[nid],
                )
            else:
                classified[nid] = (
                    CATEGORY_DIRECT_ADJACENT,
                    "direct_physical_neighbor",
                    "Directly adjacent peer of the failed target.",
                    primary_lidx,
                )

        # 8e. Multi-hop nodes whose shortest fresh path rerouted around a ring/dual-homed failure.
        for nid, post_d in post_fresh_dist.items():
            if nid in failed_node_ids or nid in classified:
                continue
            pre_d = pre_fresh_dist.get(nid)
            if pre_d is not None and post_d > pre_d:
                classified[nid] = (
                    CATEGORY_VERIFIED_ALTERNATE_PATH,
                    "alternate_physical_path_verified",
                    "Primary shortest physical path traversed the failed target, but an alternate physical path to core anchor(s) remains intact.",
                    post_fresh_via.get(nid),
                )

    # 9. Deduplicate strictly by stable device_id using lightweight tuples,
    #    then materialize full item dicts ONLY for the requested page!
    dedup_rows: dict[str, tuple[int, str, str, str, str, str, str, int | None]] = {}
    for nid, (cat, rcode, rtext, l_idx) in classified.items():
        stable_id = nid_to_stable_id[nid]
        cat_ord = _CATEGORY_SORT_ORDER[cat]
        existing = dedup_rows.get(stable_id)
        if existing is None or cat_ord < existing[0]:
            hostname = nid_to_hostname[nid]
            dedup_rows[stable_id] = (cat_ord, hostname.lower(), stable_id, nid, cat, rcode, rtext, l_idx)

    sorted_rows = sorted(dedup_rows.values(), key=lambda r: (r[0], r[1], r[2]))

    counts = {
        CATEGORY_DIRECT_ADJACENT: 0,
        CATEGORY_POTENTIAL_IMPACT: 0,
        CATEGORY_VERIFIED_ALTERNATE_PATH: 0,
        CATEGORY_INSUFFICIENT_EVIDENCE: 0,
    }
    direct_ids: list[str] = []
    potential_ids: list[str] = []
    alternate_ids: list[str] = []
    insufficient_ids: list[str] = []

    for _, _, did, _, cat, _, _, _ in sorted_rows:
        counts[cat] += 1
        if cat == CATEGORY_DIRECT_ADJACENT:
            direct_ids.append(did)
        elif cat == CATEGORY_POTENTIAL_IMPACT:
            potential_ids.append(did)
        elif cat == CATEGORY_VERIFIED_ALTERNATE_PATH:
            alternate_ids.append(did)
        else:
            insufficient_ids.append(did)

    total = len(sorted_rows)
    start_idx = (safe_page - 1) * safe_page_size
    end_idx = start_idx + safe_page_size

    def _pick_link_evidence(nid: str, preferred_lidx: int | None) -> tuple[str, str | None, bool]:
        l_idx = preferred_lidx
        if l_idx is None:
            if direct_neighbors.get(nid):
                l_idx = direct_neighbors[nid][0]
            elif nid in pre_fresh_via:
                l_idx = pre_fresh_via[nid]
            elif any_visible_adj.get(nid):
                l_idx = any_visible_adj[nid][0][1]
        if l_idx is not None and 0 <= l_idx < len(logical_links):
            lk = logical_links[l_idx]
            raw_list = lk[_LL_RAW]
            if len(raw_list) == 1:
                re0 = raw_list[0]
                return _edge_source_label(re0), _edge_observed_at(re0), bool(lk[_LL_STALE])
            sources = sorted({_edge_source_label(re_obj) for re_obj in raw_list if re_obj})
            obs_list = [obs for re_obj in raw_list if (obs := _edge_observed_at(re_obj))]
            return ",".join(sources) or "lag", (max(obs_list) if obs_list else None), bool(lk[_LL_STALE])
        return "topology", _edge_observed_at(node_by_id[nid]), False

    page_items: list[dict[str, Any]] = []
    any_page_stale = False
    for _, _, stable_id, nid, cat, rcode, rtext, l_idx in sorted_rows[start_idx:end_idx]:
        ev_source, obs_at, is_stale = _pick_link_evidence(nid, l_idx)
        stale_flag = bool(is_stale or rcode in _STALE_REASON_CODES)
        if stale_flag:
            any_page_stale = True
        item: dict[str, Any] = {
            "device_id": stable_id,
            "node_id": nid,
            "hostname": nid_to_hostname[nid],
            "category": cat,
            "reason_code": rcode,
            "reason": rtext,
            "evidence_source": ev_source,
            "observed_at": obs_at,
            "stale": stale_flag,
        }
        if include_alerts and open_alert_counts is not None:
            item["open_alert_count"] = int(open_alert_counts.get(stable_id, 0))
        elif include_alerts:
            item["open_alert_count"] = 0
        page_items.append(item)

    disclaimers = ["physical_dependency_only"]
    if is_partial_scope:
        disclaimers.append("partial_scope_boundary")
    if not has_core_anchor:
        disclaimers.append("missing_core_anchor")
    if has_stale_evidence or any_page_stale:
        disclaimers.append("stale_evidence_present")
    if has_forwarding_caveat:
        disclaimers.append("forwarding_state_unverified")
    if timed_out:
        disclaimers.append("analysis_timeout_incomplete")

    return {
        "authorized": True,
        "error": None,
        "read_only": True,
        "analyzed_at": now_str,
        "analysis_duration_ms": round((time.perf_counter() - started) * 1000.0, 2),
        "target": target_info,
        "scope": {
            "tenant_id": tenant_id,
            "site_id": site_id,
            "partial_scope": is_partial_scope,
            "include_stale": include_stale,
            "include_alerts": include_alerts,
            "has_core_anchor": has_core_anchor,
            "anchor_count": len(anchor_ids),
        },
        "summary": {
            "total": total,
            "direct_adjacent": counts[CATEGORY_DIRECT_ADJACENT],
            "potential_impact": counts[CATEGORY_POTENTIAL_IMPACT],
            "verified_alternate_path": counts[CATEGORY_VERIFIED_ALTERNATE_PATH],
            "insufficient_evidence": counts[CATEGORY_INSUFFICIENT_EVIDENCE],
        },
        "disclaimers": disclaimers,
        "incomplete": timed_out,
        "truncation_reason": "timeout" if timed_out else None,
        "page": safe_page,
        "page_size": safe_page_size,
        "total": total,
        "has_more": end_idx < total,
        "items": page_items,
        "highlight": {
            "targetIds": highlight_target_ids,
            "directAdjacentIds": direct_ids,
            "potentialImpactIds": potential_ids,
            "alternatePathIds": alternate_ids,
            "insufficientEvidenceIds": insufficient_ids,
            "affectedEdgeKeys": sorted(affected_edge_keys_set),
        },
    }


def _enrich_graph_with_lag_metadata(
    conn: Any,
    graph: dict[str, Any],
    *,
    site_id: str | None,
    device_ids: list[str] | None,
) -> dict[str, Any]:
    """Read-only enrichment of topology_edges with LAG metadata from topology_links if present."""
    edges = graph.get("edges") or []
    nodes = graph.get("nodes") or []
    if not edges or not nodes:
        return graph
    try:
        if not _table_exists(conn, "topology_links"):
            return graph
        nid_to_dev = {str(n.get("id") or ""): str(n.get("device_id") or "") for n in nodes if n.get("device_id")}
        visible_devs = sorted({d for d in nid_to_dev.values() if d})
        if not visible_devs:
            return graph
        clauses = ["link_kind = 'aggregation'", "source_device_id = ANY(?)", "target_device_id = ANY(?)"]
        params: list[Any] = [visible_devs, visible_devs]
        if site_id:
            clauses.append("(source_site_id = ? OR target_site_id = ?)")
            params.extend([site_id, site_id])
        rows = conn.execute(
            "SELECT id, link_key, source_device_id, target_device_id, source_aggregation_name, "
            "target_aggregation_name, aggregation_protocol, member_count, active_member_count, members_json "
            f"FROM topology_links WHERE {' AND '.join(clauses)}",
            tuple(params),
        ).fetchall()
        if not rows:
            return graph
        agg_by_pair: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            item = dict(row)
            sdev = str(item.get("source_device_id") or "")
            tdev = str(item.get("target_device_id") or "")
            if not sdev or not tdev:
                continue
            pair = (sdev, tdev) if sdev <= tdev else (tdev, sdev)
            agg_by_pair[pair] = item
        if not agg_by_pair:
            return graph
        enriched_edges = []
        for edge in edges:
            sdev = nid_to_dev.get(str(edge.get("source_node_id") or ""), "")
            tdev = nid_to_dev.get(str(edge.get("target_node_id") or ""), "")
            pair = (sdev, tdev) if sdev <= tdev else (tdev, sdev)
            agg = agg_by_pair.get(pair)
            if agg and str(edge.get("relation_type") or "").upper() == "PHYSICAL":
                meta = dict(edge.get("metadata") or {})
                meta.setdefault("link_kind", "aggregation")
                meta.setdefault("source_aggregation_name", agg.get("source_aggregation_name") or "")
                meta.setdefault("target_aggregation_name", agg.get("target_aggregation_name") or "")
                meta.setdefault("aggregation_protocol", agg.get("aggregation_protocol") or "")
                if agg.get("link_key"):
                    meta.setdefault("link_key", agg["link_key"])
                members = _json_list(agg.get("members_json"))
                enriched_edges.append({**edge, "metadata": meta, **({"members": members} if members else {})})
            else:
                enriched_edges.append(edge)
        return {**graph, "edges": enriched_edges}
    except Exception:
        return graph


def _query_open_alert_counts(conn: Any, device_ids: list[str]) -> dict[str, int]:
    """Read-only batch query of open alert counts strictly for authorized visible devices."""
    clean_ids = sorted({str(d).strip() for d in device_ids if str(d).strip()})
    if not clean_ids:
        return {}
    try:
        if not _table_exists(conn, "alert_events"):
            return {}
        rows = conn.execute(
            "SELECT device_id, COUNT(*) AS cnt FROM alert_events "
            "WHERE device_id = ANY(?) AND resolved_at IS NULL "
            "AND COALESCE(workflow_status, 'open') != 'suppressed' "
            "GROUP BY device_id",
            (clean_ids,),
        ).fetchall()
        return {str(r["device_id"]): int(r["cnt"] or 0) for r in rows if r["device_id"] is not None}
    except Exception:
        return {}


def analyze_topology_impact(
    conn: Any,
    *,
    tenant_id: str,
    target_node_id: str | None = None,
    target_device_id: str | None = None,
    target_edge_id: str | None = None,
    target_edge_ids: list[str] | None = None,
    site_id: str | None = None,
    device_ids: list[str] | None = None,
    include_stale: bool = False,
    include_alerts: bool = False,
    page: int = 1,
    page_size: int = 50,
    timeout_ms: int = 900,
) -> dict[str, Any]:
    """Read-only DB-backed topology failure impact analysis.

    Never writes to the database and never caches results across permission scopes.
    """
    started = time.perf_counter()
    now_dt = _utc_now()
    now_str = now_dt.replace(microsecond=0).isoformat()
    safe_page = max(1, int(page or 1))
    safe_page_size = max(1, min(int(page_size or 50), 500))
    norm_device_ids = _normalize_device_ids(device_ids)

    # Fail closed immediately on revoked / empty scope without touching topology tables.
    if norm_device_ids is not None and not norm_device_ids:
        return _fail_closed_response(
            error="empty_scope",
            authorized=False,
            tenant_id=tenant_id,
            site_id=site_id,
            partial_scope=True,
            include_stale=include_stale,
            include_alerts=include_alerts,
            page=safe_page,
            page_size=safe_page_size,
            started_at=started,
            now_iso=now_str,
        )

    graph = get_graph(
        tenant_id=tenant_id,
        view="all",
        site_id=site_id,
        include_stale=include_stale,
        device_ids=norm_device_ids,
        conn=conn,
        include_groups=True,
    )
    graph = _enrich_graph_with_lag_metadata(conn, graph, site_id=site_id, device_ids=norm_device_ids)

    elapsed_ms = (time.perf_counter() - started) * 1000.0
    remaining_timeout_ms = 0 if timeout_ms <= 0 else max(0, int(timeout_ms - elapsed_ms))

    result = compute_impact_from_graph(
        graph,
        tenant_id=tenant_id,
        site_id=site_id,
        target_node_id=target_node_id,
        target_device_id=target_device_id,
        target_edge_id=target_edge_id,
        target_edge_ids=target_edge_ids,
        device_ids=norm_device_ids,
        include_stale=include_stale,
        include_alerts=False,
        partial_scope=(norm_device_ids is not None),
        page=safe_page,
        page_size=safe_page_size,
        timeout_ms=remaining_timeout_ms,
        now=now_dt,
    )
    result["scope"]["include_alerts"] = bool(include_alerts)

    if include_alerts and result.get("authorized") and result.get("items"):
        page_device_ids = [str(it["device_id"]) for it in result["items"] if it.get("device_id")]
        counts = _query_open_alert_counts(conn, page_device_ids)
        for it in result["items"]:
            it["open_alert_count"] = int(counts.get(str(it["device_id"]), 0))

    result["analysis_duration_ms"] = round((time.perf_counter() - started) * 1000.0, 2)
    return result
