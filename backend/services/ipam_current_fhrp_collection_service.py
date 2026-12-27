"""Collect current Cisco IOS/NXOS, Huawei VRP, and H3C Comware FHRP snapshots."""
from __future__ import annotations
import logging
import uuid
from datetime import datetime, timezone
from typing import Any
from core.platform_utils import normalize_device_platform
from database import get_db_connection
from services import ip_locator_service, vault_service
from services.ipam_current_fhrp_observation_service import ( begin_current_fhrp_collection,  finish_current_fhrp_collection,)
from services.ipam_fhrp_parser import parse_fhrp_output
from services.network_access_limiter import limited_connect_handler
logger = logging.getLogger(__name__)
_CISCO_IOS_CMDS = {"hsrp": ("show standby brief",), "vrrp": ("show vrrp brief",)}
_CISCO_NXOS_CMDS = {"hsrp": ("show hsrp brief",), "vrrp": ("show vrrp brief",)}
_HUAWEI_CMDS = {"vrrp": ("display vrrp brief",)}
_H3C_CMDS = {"vrrp": ("display vrrp verbose", "display vrrp ipv6 verbose")}
_PLATFORM_PROTOCOL_COMMANDS = {
    **{p: _CISCO_IOS_CMDS for p in ("cisco_ios", "cisco_iosxe", "cisco_xe", "ios", "iosxe")},
    "cisco_nxos": _CISCO_NXOS_CMDS,
    "nxos": _CISCO_NXOS_CMDS,
    "huawei_vrp": _HUAWEI_CMDS,
    "huawei": _HUAWEI_CMDS,
    "h3c_comware": _H3C_CMDS,
}
_DEVICE_SELECT = (
    "SELECT id, hostname, ip_address, status, vendor, platform, management_port, "
    "username, password, normal_username, normal_password, admin_username, admin_password, "
    "enable_password, credential_source, credential_id, admin_credential_id, vault_path, "
    "ssh_algorithm_profile, asset_id FROM devices"
)

def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _device_platform(device: dict[str, Any]) -> str:
    raw = str(device.get("platform") or "").strip().casefold().replace("-", "_").replace(" ", "_")
    return normalize_device_platform(str(device.get("vendor") or ""), raw)

def _load_devices(device_ids: set[str] | None) -> list[dict[str, Any]]:
    conn = get_db_connection()
    try:
        if device_ids is not None:
            if not device_ids:
                return []
            rows = conn.execute( f"{_DEVICE_SELECT} WHERE id = ANY(?) ORDER BY hostname, id", (sorted(device_ids),),).fetchall()
        else:
            rows = conn.execute(f"{_DEVICE_SELECT} ORDER BY hostname, id").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()

def _reserve_generations( *, device_id: str, protocols: tuple[str, ...], attempted_at: str, run_id: str,) -> dict[str, int]:
    conn = get_db_connection()
    try:
        gens = { p: begin_current_fhrp_collection(  conn, device_id=device_id, protocol=p, attempted_at=attempted_at, run_id=run_id, )  for p in protocols}
        conn.commit()
        return gens
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def _finish(
    *, device_id: str, protocol: str, generation: int, status: str,
    attempted_at: str, completed_at: str, run_id: str,
    observations: list[dict[str, Any]] | None = None, error_code: str = "",
) -> int:
    conn = get_db_connection()
    try:
        cnt = finish_current_fhrp_collection(
            conn, device_id=device_id, protocol=protocol, generation=generation, status=status,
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

def _finish_all( device_id: str, protocols: tuple[str, ...], generations: dict[str, int],  *, status: str, attempted_at: str, run_id: str, error_code: str,) -> dict[str, Any]:
    counts = [
        _finish(
            device_id=device_id, protocol=p, generation=generations[p], status=status,
            attempted_at=attempted_at, completed_at=_utc_now(), run_id=run_id, error_code=error_code,
        )
        for p in protocols
    ]
    res: dict[str, Any] = { "device_id": device_id, "status": status,  "protocols_attempted": len(protocols), "observations": sum(counts),}
    if error_code and status != "unsupported":
        res["error_code"] = error_code
    return res

def _classify_collection_error(exc: Exception) -> tuple[str, str]:
    msg = str(exc).casefold()
    details = f"{type(exc).__name__.casefold()} {msg}"
    if any(m in details for m in ("nosuchcommand", "invalid input", "unknown command", "unsupported command", "not supported", "unrecognized command")):
        return "unsupported", "cli_command_unsupported"
    if any(m in details for m in ("error reading ssh protocol banner", "ssh protocol banner", "connection reset by peer")):
        return "failed", "ssh_banner_unavailable"
    if any(m in details for m in ("no matching key exchange", "no matching cipher", "no matching host key", "algorithm negotiation failed")):
        return "failed", "ssh_algorithm_mismatch"
    if any(m in msg for m in ("timeout", "incomplete", "truncated", "malformed")):
        return "partial", "cli_output_incomplete"
    return "failed", "cli_collection_failed"

def _supported_protocols(platform: str) -> tuple[str, ...]:
    cmap = _PLATFORM_PROTOCOL_COMMANDS.get(platform, {})
    return tuple( p for p, cmds in cmap.items()  if cmds and all(parse_fhrp_output(c, "", platform=platform)["status"] != "unsupported" for c in cmds))

def _prepare_ssh_device(device: dict[str, Any], ssh_creds: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    target = {
        **device,
        "_ssh_username": str(ssh_creds.get("username") or ""),
        "_ssh_password": str(ssh_creds.get("password") or ""),
        "_ssh_enable": str(ssh_creds.get("enable_password") or ""),
        "management_port": int(ssh_creds.get("port") or device.get("management_port") or 22),
    }
    return target, ip_locator_service._build_ssh_params(target)

def _collect_protocol_outputs( device: dict[str, Any], ssh_credentials: dict[str, Any], protocols: tuple[str, ...],) -> dict[str, tuple[str | list[tuple[str, str]], str]]:
    from netmiko import ConnectHandler
    cmap = _PLATFORM_PROTOCOL_COMMANDS.get(_device_platform(device), {})
    if not cmap:
        return {p: ("", "platform_unsupported") for p in protocols}
    target, params = _prepare_ssh_device(device, ssh_credentials)
    output: dict[str, tuple[str | list[tuple[str, str]], str]] = {}
    with limited_connect_handler(target, ConnectHandler, **params) as client:
        if params.get("secret"):
            try:
                client.enable()
            except Exception:
                pass
        for protocol in protocols:
            cmd_outs: list[tuple[str, str]] = []
            err = ""
            for cmd in cmap.get(protocol, ()):
                try:
                    text = client.send_command(cmd, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=30)
                    cmd_outs.append((cmd, str(text or "")))
                except Exception as exc:  # noqa: BLE001
                    _, err = _classify_collection_error(exc)
                    break
            if err:
                output[protocol] = ("", err)
            elif len(cmd_outs) == 1:
                output[protocol] = (cmd_outs[0][1], "")
            else:
                output[protocol] = (cmd_outs, "")
    return output

def _collect_device(device: dict[str, Any], *, run_id: str) -> dict[str, Any]:
    dev_id = str(device.get("id") or "").strip()
    platform = _device_platform(device)
    if platform not in _PLATFORM_PROTOCOL_COMMANDS:
        platform = ""
    protocols = _supported_protocols(platform)
    attempted_at = _utc_now()
    if not protocols:
        protocols = tuple(_CISCO_IOS_CMDS)
        gens = _reserve_generations(device_id=dev_id, protocols=protocols, attempted_at=attempted_at, run_id=run_id)
        return _finish_all(dev_id, protocols, gens, status="unsupported", attempted_at=attempted_at, run_id=run_id, error_code="platform_unsupported")
    gens = _reserve_generations(device_id=dev_id, protocols=protocols, attempted_at=attempted_at, run_id=run_id)
    try:
        creds = vault_service.resolve_collector_credentials(device).get("ssh") or {}
        cred_err = ""
    except Exception as exc:  # noqa: BLE001
        creds, cred_err = {}, type(exc).__name__
    if cred_err or not creds.get("username") or not creds.get("password"):
        err = "credential_resolution_failed" if cred_err else "ssh_not_configured"
        return _finish_all(dev_id, protocols, gens, status="failed", attempted_at=attempted_at, run_id=run_id, error_code=err)
    try:
        outputs = _collect_protocol_outputs(device, creds, protocols)
    except Exception as exc:  # noqa: BLE001
        status, err = _classify_collection_error(exc)
        logger.info("Current FHRP collection failed for device %s (%s)", dev_id, type(exc).__name__)
        return _finish_all(dev_id, protocols, gens, status=status, attempted_at=attempted_at, run_id=run_id, error_code=err)
    protocol_results: list[dict[str, Any]] = []
    cmap = _PLATFORM_PROTOCOL_COMMANDS[platform]
    for p in protocols:
        payload, err = outputs.get(p, ("", "cli_collection_failed"))
        if err:
            st = "unsupported" if err in {"cli_command_unsupported", "platform_unsupported"} else ("partial" if err == "cli_output_incomplete" else "failed")
            cnt = _finish(device_id=dev_id, protocol=p, generation=gens[p], status=st, attempted_at=attempted_at, completed_at=_utc_now(), run_id=run_id, error_code=err)
            protocol_results.append({"protocol": p, "status": st, "count": cnt})
            continue
        cmd_outs = [(cmap[p][0], payload)] if isinstance(payload, str) else list(payload)
        obs: list[dict[str, Any]] = []
        p_status, p_err = "complete", ""
        if len(cmd_outs) != len(cmap[p]):
            p_status, p_err = "partial", "cli_output_incomplete"
        else:
            for cmd, text in cmd_outs:
                parsed = parse_fhrp_output(cmd, text, platform=platform)
                if parsed["status"] != "complete":
                    p_status = parsed["status"]
                    p_err = "cli_command_unsupported" if p_status == "unsupported" else "cli_output_incomplete"
                    break
                obs.extend(parsed["observations"])
        if p_status == "complete":
            try:
                cnt = _finish(device_id=dev_id, protocol=p, generation=gens[p], status="complete", attempted_at=attempted_at, completed_at=_utc_now(), run_id=run_id, observations=obs)
                protocol_results.append({"protocol": p, "status": "complete", "count": cnt})
            except ValueError as exc:
                if str(exc) == "collection_generation_superseded":
                    protocol_results.append({"protocol": p, "status": "superseded", "count": 0, "error_code": "generation_superseded"})
                else:
                    err_code = str(exc) or "invalid_fhrp_observations"
                    logger.warning("Invalid FHRP observations for device %s protocol %s: %s", dev_id, p, err_code)
                    cnt = _finish(device_id=dev_id, protocol=p, generation=gens[p], status="failed", attempted_at=attempted_at, completed_at=_utc_now(), run_id=run_id, error_code=err_code)
                    protocol_results.append({"protocol": p, "status": "failed", "count": cnt, "error_code": err_code})
        else:
            st = "partial" if p_status == "partial" else "unsupported"
            cnt = _finish(device_id=dev_id, protocol=p, generation=gens[p], status=st, attempted_at=attempted_at, completed_at=_utc_now(), run_id=run_id, error_code=p_err)
            protocol_results.append({"protocol": p, "status": st, "count": cnt})
    return {
        "device_id": dev_id,
        "status": "partial" if any(i["status"] != "complete" for i in protocol_results) else "complete",
        "protocol_results": protocol_results,
        "protocols_attempted": len(protocols),
        "observations": sum(int(i["count"] or 0) for i in protocol_results),
    }

def run_current_fhrp_collection( *, device_ids: set[str] | list[str] | tuple[str, ...] | None = None, collection_run_id: str = "",) -> dict[str, Any]:
    """Refresh current FHRP snapshots for explicitly supported device platforms."""
    norm_ids = None if device_ids is None else {str(d).strip() for d in device_ids if str(d).strip()}
    devices = _load_devices(norm_ids)
    run_id = str(collection_run_id or uuid.uuid4())
    results: list[dict[str, Any]] = []
    for d in devices:
        dev_id = str(d.get("id") or "")
        if str(d.get("status") or "").strip().casefold() != "online":
            results.append({"device_id": dev_id, "status": "skipped", "error_code": "device_offline"})
            continue
        try:
            results.append(_collect_device(d, run_id=run_id))
        except Exception as exc:  # noqa: BLE001
            logger.warning("Current FHRP collection aborted for device %s (%s)", dev_id, type(exc).__name__)
            results.append({"device_id": dev_id, "status": "failed", "error_code": type(exc).__name__})
    if not devices or all(i.get("status") in {"unsupported", "skipped"} for i in results):
        status, coverage = "skipped", "not_collected"
    elif any(i.get("status") != "complete" for i in results):
        status, coverage = "partial", "partial"
    else:
        status, coverage = "success", "complete"
    return {
        "collection_run_id": run_id, "status": status, "coverage_status": coverage,
        "devices_seen": len(devices),
        "devices_collected": sum(1 for i in results if i.get("status") == "complete"),
        "devices_skipped": sum(1 for i in results if i.get("status") == "skipped"),
        "device_results": results,
    }
