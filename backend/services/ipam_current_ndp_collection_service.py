"""Collect and persist current IPv6 neighbors without touching discovery history."""
from __future__ import annotations
import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any
from database import get_db_connection
from services import snmp_service, vault_service
from services.ipam_current_endpoint_observation_service import ( begin_current_endpoint_collection,  finish_current_endpoint_collection,)
from services.snmp_collection_policy_service import is_snmp_collection_enabled
logger = logging.getLogger(__name__)
_SOURCE = "ndp"
_INELIGIBLE_DEVICE_STATUSES = frozenset({"offline", "decommissioned", "inactive", "maintenance", "retired", "disabled"})
_UNKNOWN_CONTEXT = { "context_source": "snmp",  "context_type": "unknown",  "local_context_key": "",  "local_context_name": "",}


def _ipam_entitlement_allowed(*, force_refresh: bool = False) -> tuple[bool, int, str]:
    """Check live policy_revision-aware ipam entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    from core.license import get_license_status, get_live_policy_revision

    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, 0, "policy_state_unavailable"
    try:
        status = get_license_status(force_refresh=force_refresh)
        if not force_refresh and int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    except Exception:
        return False, live_rev, "license_status_unavailable"
    if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
        return False, live_rev, "policy_revision_mismatch"
    eff_state = str(getattr(status, "effective_state", "") or "")
    if not eff_state and callable(getattr(status, "_resolved_effective_state", None)):
        eff_state = str(status._resolved_effective_state() or "")
    if not bool(getattr(status, "valid", False)) or eff_state in {"minimal_recovery", "expired_readonly"}:
        return False, live_rev, eff_state or str(getattr(status, "error_code", "") or "license_invalid")
    has_mod = getattr(status, "has_module", None)
    if not callable(has_mod) or not has_mod("ipam"):
        return False, live_rev, "missing_module:ipam"
    if not can_access_device(status, "ipam", protocol="snmp", write=False):
        return False, live_rev, "device_access_denied:snmp"
    return True, live_rev, eff_state or "active"
_DEVICE_SELECT = (
    "SELECT id, hostname, ip_address, status, platform, snmp_collection_enabled, "
    "snmp_port, snmp_credential_id, credential_id, admin_credential_id, asset_id, "
    "credential_source, vault_path, snmp_community, auth_model, username, password, "
    "normal_username, normal_password, admin_username, admin_password, enable_password "
    "FROM devices"
)

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _version_key(profile: dict[str, Any]) -> str:
    v = str(profile.get("version") or "2c").strip().casefold()
    return "3" if v in {"3", "v3", "snmpv3"} else ("1" if v in {"1", "v1", "snmpv1"} else "2c")

def _load_current_collection_inputs( device_ids: set[str] | None,) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    conn = get_db_connection()
    try:
        if device_ids is not None:
            if not device_ids:
                return [], {}
            devices = [dict(r) for r in conn.execute(  f"{_DEVICE_SELECT} WHERE id = ANY(?) ORDER BY hostname, id",  (sorted(device_ids),), ).fetchall()]
        else:
            devices = [dict(r) for r in conn.execute(f"{_DEVICE_SELECT} ORDER BY hostname, id").fetchall()]
        if not devices:
            return [], {}
        selected_ids = [str(r["id"]) for r in devices]
        contexts: dict[str, list[dict[str, Any]]] = {}
        for row in conn.execute(
            """SELECT device_id, context_type, local_context_key, local_context_name
                 FROM ipam_device_routing_contexts
                WHERE context_source = 'snmp' AND status = 'active' AND device_id = ANY(?)
                ORDER BY device_id, context_type, local_context_key""",
            (selected_ids,),
        ).fetchall():
            m = dict(row)
            contexts.setdefault(str(m["device_id"]), []).append(m)
        return devices, contexts
    finally:
        conn.close()

def _context_specs( mappings: list[dict[str, Any]], *, version: str, profile: dict[str, Any],) -> tuple[list[dict[str, Any]], int]:
    """Build one request per context key and retain ambiguous keys as unknown."""
    if version != "3":
        return [{**_UNKNOWN_CONTEXT, "request_context_name": ""}], len(mappings)
    grouped: dict[str, list[dict[str, Any]]] = {}
    for m in mappings:
        grouped.setdefault(str(m.get("local_context_key") or "").strip(), []).append(m)
    specs: list[dict[str, Any]] = []
    uncovered = 0
    for key, candidates in sorted(grouped.items()):
        m = candidates[0] if len(candidates) == 1 else {}
        mtype = str(m.get("context_type") or "").strip().lower()
        is_mapped = len(candidates) == 1 and mtype in {"vrf", "global"} and bool(key)
        if not is_mapped:
            uncovered += len(candidates)
        specs.append({
            "context_source": "snmp",
            "context_type": mtype if is_mapped else "unknown",
            "local_context_key": key,
            "local_context_name": str(m.get("local_context_name") or "").strip() if is_mapped else "",
            "request_context_name": key,
            "mapping_count": len(candidates),
            "mapped_unique": bool(is_mapped),
        })
    cfg_ctx = str(profile.get("context_name") or "").strip()
    if cfg_ctx and cfg_ctx not in grouped:
        specs.append({
            "context_source": "snmp", "context_type": "unknown",
            "local_context_key": cfg_ctx, "local_context_name": "",
            "request_context_name": cfg_ctx, "mapping_count": 0, "mapped_unique": False,
        })
    if not specs:
        specs.append({**_UNKNOWN_CONTEXT, "request_context_name": cfg_ctx, "mapping_count": 0, "mapped_unique": False})
    return specs, uncovered

def _reserve_generations( *, device_id: str, context_specs: list[dict[str, Any]], attempted_at: str, run_id: str,) -> dict[tuple[str, str, str], int]:
    conn = get_db_connection()
    try:
        gens = {
            (str(s["context_source"]), str(s["context_type"]), str(s["local_context_key"])): begin_current_endpoint_collection(
                conn, device_id=device_id, observation_source=_SOURCE,
                context_source=str(s["context_source"]), context_type=str(s["context_type"]),
                local_context_key=str(s["local_context_key"]), attempted_at=attempted_at, run_id=run_id,
            )
            for s in context_specs
        }
        conn.commit()
        return gens
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _finish_context(
    *, device_id: str, spec: dict[str, Any], generation: int, status: str,
    attempted_at: str, completed_at: str, observations: list[dict[str, Any]] | None,
    run_id: str, error_code: str = "",
) -> int:
    conn = get_db_connection()
    try:
        cnt = finish_current_endpoint_collection(
            conn, device_id=device_id, observation_source=_SOURCE,
            context_source=str(spec["context_source"]), context_type=str(spec["context_type"]),
            local_context_key=str(spec["local_context_key"]), generation=generation, status=status,
            attempted_at=attempted_at, completed_at=completed_at, observations=observations,
            run_id=run_id, error_code=error_code,
        )
        conn.commit()
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()
        return cnt
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _failure_status(error: Exception) -> tuple[str, str]:
    kind = type(error).__name__.casefold()
    msg = str(error).casefold()
    reason = str(getattr(error, "reason_code", "") or "").strip().casefold()
    if reason in {"invalid_response", "invalidsnmpwalkresponse", "malformed_response"}:
        return "partial", "snmp_table_partial"
    if reason in {"unsupported", "unsupported_oid", "unsupported_operation"}:
        return "unsupported", "snmp_table_unsupported"
    if any(m in f"{kind} {msg}" for m in (  "nosuchname", "nosuchobject", "nosuchinstance", "unknownobjectidentifier",  "notimplemented", "unsupported", )):
        return "unsupported", "snmp_table_unsupported"
    if any(m in msg for m in (  "incomplete", "do not cover the same row", "malformed", "invalid",  "did not map", "duplicate row keys", )):
        return "partial", "snmp_table_partial"
    return "failed", "snmp_collection_failed"

def _normalized_observations(records: list[dict[str, Any]], *, spec: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "ip_address": r["ip_address"],
            "mac_address": r["mac_address"],
            "interface_name": r["interface"],
            "context_source": spec["context_source"],
            "context_type": spec["context_type"],
            "local_context_key": spec["local_context_key"],
            "local_context_name": spec["local_context_name"],
            "vlan_id": None,
            "metadata": {
                "collector": "ip-mib.ipNetToPhysicalTable",
                "if_index": r["if_index"],
                "inet_address_type": r["inet_address_type"],
                "zone_index": r["zone_index"],
                "neighbor_type": r["type"],
                "neighbor_state": r["state"],
            },
        }
        for r in records
    ]

def _collect_context(
    *, device: dict[str, Any], spec: dict[str, Any], generation: int, profile: dict[str, Any],
    configured: bool, version: str, attempted_at: str, run_id: str,
) -> dict[str, Any]:
    device_id = str(device["id"])
    context_type = str(spec["context_type"])
    result: dict[str, Any] = { "device_id": device_id, "context_type": context_type,  "local_context_key": str(spec["local_context_key"]), "status": "failed", "entry_count": 0,}
    target_ip = str(profile.get("server") or device.get("ip_address") or "").strip()
    if not configured or not target_ip:
        err = "snmp_not_configured" if not configured else "snmp_target_missing"
        _finish_context(
            device_id=device_id, spec=spec, generation=generation, status="failed",
            attempted_at=attempted_at, completed_at=_utc_now(), observations=None,
            run_id=run_id, error_code=err,
        )
        return {**result, "error_code": err}
    allowed, _rev, reason = _ipam_entitlement_allowed()
    if not allowed:
        try:
            _finish_context(
                device_id=device_id, spec=spec, generation=generation, status="failed",
                attempted_at=attempted_at, completed_at=_utc_now(), observations=None,
                run_id=run_id, error_code="entitlement_revoked",
            )
        except Exception:  # noqa: BLE001
            logger.warning("Failed to mark revoked NDP context failed for device %s", device_id, exc_info=True)
        return {**result, "status": "skipped", "error_code": "entitlement_revoked", "skip_reason": reason}
    comm = {**profile, "context_name": str(spec.get("request_context_name") or "")} if version == "3" else str(profile.get("community") or "")
    try:
        records = asyncio.run(snmp_service.collect_ipv6_neighbor_table(  target_ip, comm, port=int(profile.get("port") or device.get("snmp_port") or 161), version=version, ))
        status = "complete" if context_type != "unknown" else "scope_unknown"
        row_count = _finish_context(
            device_id=device_id, spec=spec, generation=generation, status=status,
            attempted_at=attempted_at, completed_at=_utc_now(),
            observations=_normalized_observations(records, spec=spec), run_id=run_id,
        )
        return {**result, "status": status, "entry_count": row_count}
    except ValueError as exc:
        if str(exc) == "collection_generation_superseded":
            return {**result, "status": "superseded", "error_code": "generation_superseded"}
        err_status, err_code = _failure_status(exc)
    except Exception as exc:  # noqa: BLE001
        err_status, err_code = _failure_status(exc)
        logger.info("Current IPv6 neighbor collection failed for device %s (%s)", device_id, type(exc).__name__)
    result.update({"status": err_status, "error_code": err_code})
    try:
        _finish_context(
            device_id=device_id, spec=spec, generation=generation, status=err_status,
            attempted_at=attempted_at, completed_at=_utc_now(), observations=None,
            run_id=run_id, error_code=err_code,
        )
    except ValueError as exc:
        if str(exc) == "collection_generation_superseded":
            return {**result, "status": "superseded", "error_code": "generation_superseded"}
        raise
    return result

def run_current_ndp_collection( *, device_ids: set[str] | list[str] | tuple[str, ...] | None = None, collection_run_id: str = "",) -> dict[str, Any]:
    """Refresh the replaceable current IPv6 neighbor projection only."""
    run_id = str(collection_run_id or uuid.uuid4())
    allowed, policy_rev, reason = _ipam_entitlement_allowed(force_refresh=True)
    if not allowed:
        return {
            "collection_run_id": run_id, "status": "skipped", "coverage_status": "not_collected",
            "skip_reason": reason, "policy_revision": policy_rev,
            "devices_seen": 0, "eligible_devices": 0, "devices_skipped": 0,
            "contexts_attempted": 0, "contexts_uncovered": 0,
            "collected_entries": 0, "device_results": [],
        }
    norm_ids = None if device_ids is None else {str(d).strip() for d in device_ids if str(d).strip()}
    devices, mappings_by_device = _load_current_collection_inputs(norm_ids)
    results: list[dict[str, Any]] = []
    total_contexts = total_entries = uncovered_contexts = skipped_contexts = skipped_devices = eligible_devices = 0
    revoked_reason = ""
    for device in devices:
        dev_allowed, policy_rev, dev_reason = _ipam_entitlement_allowed()
        if not dev_allowed:
            revoked_reason = dev_reason
            break
        dev_id = str(device.get("id") or "").strip()
        mappings = mappings_by_device.get(dev_id, [])
        if str(device.get("status") or "").strip().casefold() in _INELIGIBLE_DEVICE_STATUSES:
            skipped_contexts += len(mappings)
            skipped_devices += 1
            results.append({"device_id": dev_id, "status": "skipped", "context_count": 0, "uncovered_contexts": len(mappings), "entry_count": 0, "error_code": "device_inactive"})
            continue
        if not is_snmp_collection_enabled(device):
            skipped_contexts += len(mappings)
            skipped_devices += 1
            results.append({"device_id": dev_id, "status": "skipped", "context_count": 0, "uncovered_contexts": len(mappings), "entry_count": 0, "error_code": "snmp_collection_disabled"})
            continue
        try:
            profile = dict((vault_service.resolve_collector_credentials(device).get("snmp") or {}))
            cred_err = ""
        except Exception as exc:  # noqa: BLE001
            profile, cred_err = {}, type(exc).__name__
        if cred_err or not profile.get("configured"):
            uncovered = len(mappings)
            uncovered_contexts += uncovered
            skipped_devices += 1
            results.append({
                "device_id": dev_id, "status": "partial" if uncovered else "skipped",
                "context_count": 0, "uncovered_contexts": uncovered, "entry_count": 0,
                "error_code": "credential_resolution_failed" if cred_err else "snmp_not_configured",
            })
            continue
        eligible_devices += 1
        version = _version_key(profile)
        specs, uncovered = _context_specs(mappings, version=version, profile=profile)
        attempted_at = _utc_now()
        try:
            generations = _reserve_generations(device_id=dev_id, context_specs=specs, attempted_at=attempted_at, run_id=run_id)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Unable to reserve current IPv6 neighbor generations for device %s (%s)", dev_id, type(exc).__name__)
            skipped_contexts += len(mappings)
            results.append({"device_id": dev_id, "status": "failed", "context_count": 0, "uncovered_contexts": len(mappings), "entry_count": 0, "error_code": "generation_reservation_failed"})
            continue
        ctx_results = []
        for idx, spec in enumerate(specs):
            ident = (str(spec["context_source"]), str(spec["context_type"]), str(spec["local_context_key"]))
            cr = _collect_context(
                device=device, spec=spec, generation=generations[ident], profile=profile,
                configured=True, version=version, attempted_at=attempted_at, run_id=run_id,
            )
            if cr.get("error_code") == "entitlement_revoked":
                revoked_reason = str(cr.get("skip_reason") or "entitlement_revoked")
                for rem_spec in specs[idx + 1:]:
                    rem_ident = (str(rem_spec["context_source"]), str(rem_spec["context_type"]), str(rem_spec["local_context_key"]))
                    try:
                        _finish_context(
                            device_id=dev_id, spec=rem_spec, generation=generations[rem_ident], status="failed",
                            attempted_at=attempted_at, completed_at=_utc_now(), observations=None,
                            run_id=run_id, error_code="entitlement_revoked",
                        )
                    except Exception:  # noqa: BLE001
                        logger.warning("Failed to mark unfinished NDP context failed for device %s", dev_id, exc_info=True)
                break
            ctx_results.append(cr)
            total_contexts += 1
            total_entries += int(cr.get("entry_count") or 0)
        if revoked_reason:
            break
        uncovered_contexts += uncovered
        ctx_failed = any(i.get("status") not in {"complete", "scope_unknown"} for i in ctx_results)
        res_status = ( "partial" if ctx_failed or uncovered  else ("scope_unknown" if any(i.get("status") == "scope_unknown" for i in ctx_results) else "complete"))
        results.append({
            "device_id": dev_id, "status": res_status, "context_count": len(ctx_results),
            "uncovered_contexts": uncovered,
            "entry_count": sum(int(i.get("entry_count") or 0) for i in ctx_results),
            "context_results": ctx_results,
        })
    overall_partial = (
        uncovered_contexts > 0 or skipped_contexts > 0 or skipped_devices > 0
        or any(i.get("status") not in {"complete", "scope_unknown", "skipped"} for i in results)
    )
    not_collected = ( total_contexts == 0 and uncovered_contexts == 0 and skipped_contexts == 0  and all(i.get("status") == "skipped" for i in results))
    if revoked_reason and total_contexts == 0:
        status, coverage = "skipped", "not_collected"
    elif revoked_reason:
        status, coverage = "partial", "partial"
    elif not devices or not_collected:
        status, coverage = "skipped", "not_collected"
    elif overall_partial:
        status, coverage = "partial", "partial"
    elif any(i.get("status") == "scope_unknown" for i in results):
        status, coverage = "success", "scope_unknown"
    else:
        status, coverage = "success", "complete"
    payload = {
        "collection_run_id": run_id, "status": status, "coverage_status": coverage,
        "policy_revision": policy_rev,
        "devices_seen": len(devices), "eligible_devices": eligible_devices, "devices_skipped": skipped_devices,
        "contexts_attempted": total_contexts, "contexts_uncovered": uncovered_contexts + skipped_contexts,
        "collected_entries": total_entries, "device_results": results,
    }
    if revoked_reason:
        payload["skip_reason"] = revoked_reason
    return payload
