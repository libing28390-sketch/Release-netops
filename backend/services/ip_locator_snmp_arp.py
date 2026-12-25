"""Scheduled SNMP ARP collection and routing-context publication."""
from database import get_db_connection
from services.snmp_collection_policy_service import is_snmp_collection_enabled
from typing import Any
import asyncio
import logging
import uuid
from services.ip_locator_parsers import ( _beijing_now_iso,  _normalize_arp_record,  _raw_arp_local_context,)
logger = logging.getLogger(__name__)

def _classify_arp_failure(error: Any) -> str:
    text = str(error or '').lower()
    if 'table returned no rows' in text:
        return 'no_data'
    if any(token in text for token in ('not configured', 'not enabled', 'not supported', 'unsupported', 'no usable')):
        return 'unsupported'
    if 'authentication' in text or 'auth' in text or 'permission' in text:
        return 'auth_failed'
    if 'no command' in text or 'not supported' in text or 'unsupported' in text:
        return 'unsupported'
    if 'limit' in text or 'concurrency' in text or 'rate' in text:
        return 'rate_limited'
    if any(token in text for token in ('timeout', 'timed out', 'unreachable', 'refused', 'closed', 'network')):
        return 'unreachable'
    return 'collection_failed'

def _load_scheduled_snmp_arp_contexts( device_id: str,  *,  is_v3: bool | None,  profile_context_name: str = "",) -> list[dict[str, Any]]:
    """Return one polling spec per exact active SNMP routing-context key."""
    if is_v3 is False:
        conn = get_db_connection()
        try:
            contexts = [dict(row) for row in conn.execute(
                """SELECT context_source, context_type, local_context_key, local_context_name
                     FROM ipam_device_routing_contexts
                    WHERE device_id = ? AND status = 'active'
                    ORDER BY context_source, local_context_key, context_type""",
                (device_id,),
            ).fetchall()]
        finally:
            conn.close()
        # SNMPv2c has no contextName selector. When no VRF or unresolved
        # context is configured, its ordinary ARP table is Global. Resolve it
        # automatically only if the tenant has one active Global address space
        # (the projection below enforces that uniqueness); configured VRFs
        # remain unresolved instead of being mistaken for Global.
        if any(str(row.get("context_type") or "").strip().lower() in {"vrf", "unknown"} for row in contexts):
            return [{  "context_source": "snmp", "context_type": "unknown",  "local_context_key": "", "local_context_name": "",  "request_context_name": "", }]
        if len(contexts) == 1 and str(contexts[0].get("context_type") or "").strip().lower() == "global":
            mapping = contexts[0]
            return [{
                "context_source": "snmp", "context_type": "global",
                "local_context_key": str(mapping.get("local_context_key") or "global"),
                "local_context_name": str(mapping.get("local_context_name") or "Global / default"),
                "request_context_name": "",
            }]
        if not contexts:
            return [{  "context_source": "snmp", "context_type": "global",  "local_context_key": "global", "local_context_name": "Global / default",  "request_context_name": "", }]
        return [{  "context_source": "snmp", "context_type": "unknown",  "local_context_key": "", "local_context_name": "",  "request_context_name": "", }]
    conn = get_db_connection()
    try:
        rows = conn.execute(
            """SELECT context_type, local_context_key, local_context_name
                 FROM ipam_device_routing_contexts
                WHERE device_id = ? AND context_source = 'snmp'
                  AND status = 'active'
                ORDER BY local_context_key, context_type""",
            (device_id,),
        ).fetchall()
    finally:
        conn.close()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        key = str(row["local_context_key"] or "").strip()
        grouped.setdefault(key, []).append(dict(row))
    contexts: list[dict[str, Any]] = []
    for key, candidates in sorted(grouped.items()):
        if len(candidates) == 1:
            mapping = candidates[0]
            context_type = str(mapping.get("context_type") or "unknown").strip().lower()
            local_context_name = str(mapping.get("local_context_name") or "").strip()
        else:
            # One SNMP contextName cannot safely feed multiple address spaces.
            # Collect it once and retain the raw key as unresolved evidence.
            context_type = "unknown"
            local_context_name = ""
        contexts.append({
            "context_source": "snmp",
            "context_type": context_type,
            "local_context_key": key,
            "local_context_name": local_context_name,
            "request_context_name": key,
        })
    configured_context = str(profile_context_name or "").strip()
    if configured_context and configured_context not in grouped:
        contexts.append({
            "context_source": "snmp",
            "context_type": "unknown",
            "local_context_key": configured_context,
            "local_context_name": "",
            "request_context_name": configured_context,
        })
    if not contexts:
        contexts.append({
            "context_source": "snmp",
            "context_type": "unknown",
            "local_context_key": configured_context,
            "local_context_name": "",
            "request_context_name": configured_context,
        })
    return contexts

def _begin_scheduled_snmp_arp_context( *,  device_id: str,  context: dict[str, Any],  attempted_at: str,  run_id: str,) -> int:
    from services.ipam_current_endpoint_observation_service import begin_current_endpoint_collection
    conn = get_db_connection()
    try:
        generation = begin_current_endpoint_collection(
            conn,
            device_id=device_id,
            context_source=str(context["context_source"]),
            context_type=str(context["context_type"]),
            local_context_key=str(context["local_context_key"]),
            attempted_at=attempted_at,
            run_id=run_id,
        )
        conn.commit()
        return generation
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _finish_scheduled_snmp_arp_context(
    *,
    device_id: str,
    context: dict[str, Any],
    generation: int,
    status: str,
    attempted_at: str,
    completed_at: str,
    run_id: str,
    observations: list[dict[str, Any]] | None = None,
    error_code: str = "",
) -> int:
    from services.ipam_current_endpoint_observation_service import finish_current_endpoint_collection
    conn = get_db_connection()
    try:
        row_count = finish_current_endpoint_collection(
            conn,
            device_id=device_id,
            context_source=str(context["context_source"]),
            context_type=str(context["context_type"]),
            local_context_key=str(context["local_context_key"]),
            generation=generation,
            status=status,
            attempted_at=attempted_at,
            completed_at=completed_at,
            observations=observations or [],
            run_id=run_id,
            error_code=error_code,
        )
        conn.commit()
        return row_count
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _scheduled_snmp_arp_failure_result(
    device_info: dict,
    *,
    contexts: list[dict[str, Any]],
    failure_class: str,
    error_message: str,
    run_id: str,
    persist_state: bool,
) -> dict[str, Any]:
    device_id = str(device_info.get("id") or "").strip()
    context_results = []
    if device_id and persist_state:
        for context in contexts:
            attempted_at = _beijing_now_iso()
            try:
                generation = _begin_scheduled_snmp_arp_context( device_id=device_id, context=context,  attempted_at=attempted_at, run_id=run_id,)
                _finish_scheduled_snmp_arp_context(
                    device_id=device_id, context=context, generation=generation,
                    status="unsupported" if failure_class == "unsupported" else "failed",
                    attempted_at=attempted_at, completed_at=_beijing_now_iso(),
                    run_id=run_id, error_code=failure_class,
                )
                context_results.append({
                    "context_type": context["context_type"],
                    "local_context_key": context["local_context_key"],
                    "status": "unsupported" if failure_class == "unsupported" else "failed",
                })
            except Exception as exc:
                logger.warning( "[ARP Sweep] Could not record SNMP context failure for %s (%s)",  device_info.get("hostname") or device_id,  type(exc).__name__,)
    return {
        "entries": [], "status": "failed", "failure_class": failure_class,
        "error_message": error_message, "transport": "snmp",
        "context_results": context_results, "run_id": run_id,
    }

def _collect_scheduled_snmp_arp_result( device_info: dict,  *,  collection_run_id: str = "",) -> dict[str, Any]:
    """Collect and persist one current ARP snapshot per device-local context."""
    from services.snmp_service import collect_arp_table
    from services.vault_service import resolve_collector_credentials
    device_id = str(device_info.get("id") or "").strip()
    persist_state = bool(collection_run_id)
    run_id = str(collection_run_id or uuid.uuid4())
    fallback_context = [{  "context_source": "snmp", "context_type": "unknown",  "local_context_key": "", "local_context_name": "",  "request_context_name": "", }]
    if not device_id:
        return {
            "entries": [], "status": "failed", "failure_class": "unsupported",
            "error_message": "Scheduled SNMP ARP collection requires a device id",
            "transport": "snmp", "context_results": [], "run_id": run_id,
        }
    try:
        resolved = resolve_collector_credentials(device_info)
    except Exception as exc:
        try:
            contexts = ( _load_scheduled_snmp_arp_contexts(device_id, is_v3=None)  if device_id else fallback_context)
        except Exception:
            contexts = fallback_context
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class=_classify_arp_failure(exc),
            error_message=f"SNMP credential resolution failed ({type(exc).__name__})",
            run_id=run_id, persist_state=persist_state,
        )
    snmp_profile = ( (resolved.get("snmp") or {})  if is_snmp_collection_enabled(device_info)  else {})
    version = str(snmp_profile.get("version") or "2c").strip().casefold()
    is_v3 = version in {"3", "v3", "snmpv3"}
    profile_context_name = str(snmp_profile.get("context_name") or "").strip() if is_v3 else ""
    try:
        contexts = _load_scheduled_snmp_arp_contexts( device_id, is_v3=is_v3, profile_context_name=profile_context_name,)
    except Exception as exc:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=fallback_context,
            failure_class="collection_failed",
            error_message=f"SNMP routing-context lookup failed ({type(exc).__name__})",
            run_id=run_id, persist_state=persist_state,
        )
    if device_info.get("_snmp_not_configured") or not snmp_profile.get("configured"):
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP credentials are not configured or collection is disabled",
            run_id=run_id, persist_state=persist_state,
        )
    target_ip = str(snmp_profile.get("server") or device_info.get("ip_address") or "").strip()
    if not target_ip:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP target address is unavailable",
            run_id=run_id, persist_state=persist_state,
        )
    port = int(snmp_profile.get("port") or 161)
    base_community = dict(snmp_profile) if is_v3 else str(snmp_profile.get("community") or "")
    if not is_v3 and not base_community:
        return _scheduled_snmp_arp_failure_result(
            device_info, contexts=contexts,
            failure_class="unsupported",
            error_message="SNMP community is unavailable",
            run_id=run_id, persist_state=persist_state,
        )
    collected_contexts: list[dict[str, Any]] = []
    failed_contexts: list[dict[str, Any]] = []
    successful_entries: list[dict[str, Any]] = []
    for context in contexts:
        attempted_at = _beijing_now_iso()
        generation: int | None = None
        if persist_state:
            try:
                # Commit the current generation before issuing this context's SNMP request.
                generation = _begin_scheduled_snmp_arp_context( device_id=device_id, context=context,  attempted_at=attempted_at, run_id=run_id,)
            except Exception as exc:
                failure_class = "collection_failed"
                failed_contexts.append({**context, "failure_class": failure_class})
                logger.warning( "[ARP Sweep] Could not begin SNMP context collection for %s (%s)",  device_info.get("hostname") or device_id, type(exc).__name__,)
                continue
        context_community: str | dict[str, Any]
        if is_v3:
            context_community = dict(base_community)
            context_community["context_name"] = str(context["request_context_name"] or "")
        else:
            context_community = str(base_community)
        try:
            snmp_records = asyncio.run( collect_arp_table(  target_ip,  community=context_community,  port=port,  version=version, ))
            if not isinstance(snmp_records, list):
                raise RuntimeError("SNMP ARP collector returned an invalid snapshot")
            normalized_entries = []
            context_type = str(context["context_type"])
            context_key = str(context["local_context_key"])
            for record in snmp_records:
                normalized = _normalize_arp_record(record, device_info)
                if normalized is None:
                    raise RuntimeError("SNMP ARP table contained rows that could not be normalized")
                if context_type == "global":
                    normalized.update({
                        "context_source": "snmp",
                        "context_type": context_type,
                        "local_context_key": context_key,
                        "local_context_name": str(context.get("local_context_name") or ""),
                    })
                    normalized["vrf"] = "global"
                    normalized["vrf_context_status"] = "explicit_global"
                elif context_type == "vrf":
                    normalized.update({
                        "context_source": "snmp",
                        "context_type": context_type,
                        "local_context_key": context_key,
                        "local_context_name": str(context.get("local_context_name") or ""),
                    })
                    normalized["vrf"] = context_key
                    normalized["vrf_context_status"] = "explicit_vrf"
                else:
                    raw_key, raw_name = _raw_arp_local_context(record, context)
                    normalized.update({  "context_source": "snmp",  "context_type": "unknown",  "local_context_key": raw_key,  "local_context_name": raw_name, })
                    # Keep a raw context key for review, but never feed a generic
                    # alias such as "global" back through the VRF normalizer.
                    normalized["vrf"] = ""
                    normalized["vrf_context_status"] = "unknown"
                normalized["observed_at"] = _beijing_now_iso()
                normalized_entries.append(normalized)
            unique_entries: dict[tuple[str, str, str, str], dict[str, Any]] = {}
            for entry in normalized_entries:
                unique_entries[(  entry["ip"], entry["mac"], entry.get("interface") or "",  str(entry.get("vlan") or ""), )] = entry
            normalized_entries = list(unique_entries.values())
            if context_type == "unknown":
                # The parser may expose a more specific local key than the
                # unknown request context. Close the pre-request reservation
                # first, then persist each raw-key group under its own unknown
                # identity for later manual mapping.
                grouped_by_raw_key: dict[str, list[dict[str, Any]]] = {}
                for entry in normalized_entries:
                    raw_key = str(entry.get("local_context_key") or "").strip()
                    grouped_by_raw_key.setdefault(raw_key, []).append(entry)
                reserved_key = str(context["local_context_key"] or "").strip()
                reserved_entries = grouped_by_raw_key.pop(reserved_key, [])
                if generation is not None:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status="scope_unknown", attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        observations=reserved_entries,
                    )
                successful_entries.extend(reserved_entries)
                collected_contexts.append({  "context_type": "unknown",  "local_context_key": reserved_key,  "status": "scope_unknown",  "entry_count": len(reserved_entries), })
                for raw_key, raw_entries in sorted(grouped_by_raw_key.items()):
                    raw_context = {
                        "context_source": "snmp",
                        "context_type": "unknown",
                        "local_context_key": raw_key,
                        "local_context_name": str(raw_entries[0].get("local_context_name") or ""),
                    }
                    raw_attempted_at = _beijing_now_iso()
                    raw_generation: int | None = None
                    try:
                        if persist_state:
                            # The parser-reported key is only known after the
                            # walk. The pre-request reservation above fences
                            # the request; this child generation stores the
                            # exact raw identity without promoting its type.
                            raw_generation = _begin_scheduled_snmp_arp_context( device_id=device_id, context=raw_context,  attempted_at=raw_attempted_at, run_id=run_id,)
                            _finish_scheduled_snmp_arp_context(
                                device_id=device_id, context=raw_context,
                                generation=raw_generation, status="scope_unknown",
                                attempted_at=raw_attempted_at,
                                completed_at=_beijing_now_iso(), run_id=run_id,
                                observations=raw_entries,
                            )
                    except Exception as raw_exc:
                        failure_class = _classify_arp_failure(raw_exc)
                        if raw_generation is not None:
                            try:
                                _finish_scheduled_snmp_arp_context(
                                    device_id=device_id, context=raw_context,
                                    generation=raw_generation,
                                    status="unsupported" if failure_class == "unsupported" else "failed",
                                    attempted_at=raw_attempted_at,
                                    completed_at=_beijing_now_iso(), run_id=run_id,
                                    error_code=failure_class,
                                )
                            except Exception as persist_exc:
                                logger.warning(
                                    "[ARP Sweep] Could not record raw SNMP context failure for %s (%s)",
                                    device_info.get("hostname") or device_id,
                                    type(persist_exc).__name__,
                                )
                        failed_contexts.append({  **raw_context, "failure_class": failure_class, })
                        continue
                    successful_entries.extend(raw_entries)
                    collected_contexts.append({  "context_type": "unknown",  "local_context_key": raw_key,  "status": "scope_unknown",  "entry_count": len(raw_entries), })
            else:
                if generation is not None:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status="complete", attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        observations=normalized_entries,
                    )
                successful_entries.extend(normalized_entries)
                collected_contexts.append({  "context_type": context_type,  "local_context_key": context_key,  "status": "complete",  "entry_count": len(normalized_entries), })
        except Exception as exc:
            failure_class = _classify_arp_failure(exc)
            status = "unsupported" if failure_class == "unsupported" else "failed"
            if generation is not None:
                try:
                    _finish_scheduled_snmp_arp_context(
                        device_id=device_id, context=context, generation=generation,
                        status=status, attempted_at=attempted_at,
                        completed_at=_beijing_now_iso(), run_id=run_id,
                        error_code=failure_class,
                    )
                except Exception as persist_exc:
                    logger.warning( "[ARP Sweep] Could not record SNMP context failure for %s (%s)",  device_info.get("hostname") or device_id,  type(persist_exc).__name__,)
            failed_contexts.append({**context, "failure_class": failure_class})
            logger.info( "SNMP ARP context collection for %s failed (%s)",  device_info.get("hostname") or device_id,  type(exc).__name__,)
    context_results = collected_contexts + [
        { "context_type": context["context_type"],  "local_context_key": context["local_context_key"],  "status": context["failure_class"],  "entry_count": 0,}
        for context in failed_contexts
    ]
    if failed_contexts:
        failure_class = str(failed_contexts[0]["failure_class"] or "collection_failed")
        error_message = f"SNMP ARP collection failed for {len(failed_contexts)} routing context(s)"
        if collected_contexts:
            # Successful context rows are already in the scoped current-state
            # projection; do not expose partial results to the IP-unique cache.
            return {
                "entries": [], "status": "partial", "failure_class": failure_class,
                "error_message": error_message, "transport": "snmp",
                "context_results": context_results, "run_id": run_id,
            }
        return {
            "entries": [], "status": "failed", "failure_class": failure_class,
            "error_message": error_message, "transport": "snmp",
            "context_results": context_results, "run_id": run_id,
        }
    return {
        "entries": successful_entries,
        "status": "success",
        "failure_class": "",
        "error_message": "",
        "transport": "snmp",
        "context_results": context_results,
        "run_id": run_id,
    }
