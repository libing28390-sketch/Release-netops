"""Cross-vendor CLI VRF / VPN-Instance discovery (Name + RD + Export/Import RT Communities)
with deduplicated CMDB persistence and IPAM address-space registration.
"""
from __future__ import annotations

import logging
import re
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Any

from database import get_db_connection

logger = logging.getLogger(__name__)

_RD_RE = re.compile(r"\b(?:\d{1,10}:\d{1,10}|(?:\d{1,3}\.){3}\d{1,3}:\d{1,5})\b")
_IFACE_TOKEN_RE = re.compile(
    r"^(?:gi|ge|te|xe|fa|fo|hu|eth|ethernet|fastethernet|gigabitethernet|tengigabitethernet|"
    r"xge|vlan|vlanif|vlan-interface|lo|loopback|po|port-channel|eth-trunk|bagg|ragg|tu|tunnel|null|bdi|irb)\d",
    re.IGNORECASE,
)
_SKIP_VRF_NAMES = frozenset({
    "default", "global", "master", "__juniper_private1__", "__juniper_private2__",
    "__juniper_private4__", "__master.anon__", "name", "vpn-instance", "total", "configured",
})
_VRP_VERBOSE_NAME_RE = re.compile(r"VPN[- ]Instance\s+Name(?:\s+and\s+ID)?\s*[:=]\s*([^,\s]+)", re.IGNORECASE)
_CISCO_DETAIL_VRF_RE = re.compile(r"^VRF\s+([^\s(;:,]+)", re.IGNORECASE)


def _dedupe_targets(items: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for x in items:
        s = str(x or "").strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


def parse_vrfs_verbose_from_cli(output: str, platform: str) -> list[dict[str, Any]]:
    """Parse detailed VRF/VPN-Instance output (Name + RD + Export/Import RT communities) across Huawei/H3C/Cisco."""
    text = str(output or "")
    if not text.strip():
        return []
    plat = str(platform or "").strip().lower()
    is_vrp_comware = plat.startswith("huawei") or "vrp" in plat or plat.startswith("hp_comware") or "h3c" in plat or "comware" in plat

    blocks: dict[str, dict[str, Any]] = {}
    current_key: str | None = None
    section_mode: str = ""

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()

        if is_vrp_comware:
            if m := _VRP_VERBOSE_NAME_RE.search(line):
                name = m.group(1).strip(",:")
                if name and name.lower() not in _SKIP_VRF_NAMES:
                    current_key = name.lower()
                    blocks.setdefault(current_key, {"vrf_name": name, "rd": "", "export_rt": [], "import_rt": [], "interfaces": []})
                else:
                    current_key = None
                section_mode = ""
                continue
        else:
            if m := _CISCO_DETAIL_VRF_RE.match(line):
                name = m.group(1).strip(",:")
                if name and name.lower() not in _SKIP_VRF_NAMES:
                    current_key = name.lower()
                    blocks.setdefault(current_key, {"vrf_name": name, "rd": "", "export_rt": [], "import_rt": [], "interfaces": []})
                    if rd_m := _RD_RE.search(line):
                        blocks[current_key]["rd"] = rd_m.group(0)
                else:
                    current_key = None
                section_mode = ""
                continue

        if current_key is None:
            continue
        cur = blocks[current_key]

        if low.startswith("interfaces") and ":" in line:
            section_mode = "interfaces"
            after = line.split(":", 1)[1]
            for tok in re.split(r"[,\s]+", after):
                t = tok.strip()
                if t and t.lower() != "none":
                    cur["interfaces"].append(t)
            continue
        if "route distinguisher" in low or "default rd" in low:
            if rd_m := _RD_RE.search(line):
                cur["rd"] = cur["rd"] or rd_m.group(0)
            section_mode = ""
            continue
        if "export vpn" in low or "export route-target" in low:
            section_mode = "export"
            cur["export_rt"].extend(_RD_RE.findall(line))
            continue
        if "import vpn" in low or "import route-target" in low:
            section_mode = "import"
            cur["import_rt"].extend(_RD_RE.findall(line))
            continue
        if section_mode == "interfaces":
            if ":" in line or low.startswith(("address family", "address-family", "create date", "up time", "vrf ", "export ", "import ")):
                section_mode = ""
            else:
                for tok in re.split(r"[,\s]+", line):
                    t = tok.strip()
                    if t and t.lower() != "none":
                        cur["interfaces"].append(t)
            continue
        if section_mode in {"export", "import"}:
            rts = _RD_RE.findall(line)
            if rts:
                cur[f"{section_mode}_rt"].extend(rts)
            elif ":" in line and not line.lower().startswith("rt:"):
                section_mode = ""

    result = []
    for item in blocks.values():
        item["export_rt"] = _dedupe_targets(item["export_rt"])
        item["import_rt"] = _dedupe_targets(item["import_rt"])
        item["interfaces"] = _dedupe_targets(item["interfaces"])
        result.append(item)
    return result


def parse_vrfs_from_cli(output: str, platform: str) -> list[dict[str, Any]]:
    """Parse VRF / VPN-Instance name and optional RD with strict per-vendor structure validation."""
    verbose_rows = parse_vrfs_verbose_from_cli(output, platform)
    if verbose_rows:
        return verbose_rows
    text = str(output or "")
    if not text.strip():
        return []
    plat = str(platform or "").strip().lower()
    is_vrp_comware = plat.startswith("huawei") or "vrp" in plat or plat.startswith("hp_comware") or "h3c" in plat or "comware" in plat
    is_juniper = plat.startswith("juniper") or "junos" in plat
    found: dict[str, dict[str, Any]] = {}

    for raw_line in text.splitlines():
        if not raw_line.strip():
            continue
        indent = len(raw_line) - len(raw_line.lstrip(" \t"))
        line = raw_line.strip()
        low = line.lower()
        if indent >= 8:
            continue
        if any(k in low for k in (
            "total vpn-instance", "vpn-instance name", "address-family", "default rd",
            "vrf-name", "vrf-id", "------", "======", "% invalid", "unrecognized", "info:",
        )):
            continue
        toks = line.split()
        if len(toks) < 2:
            continue
        name = toks[0].strip(",:")
        if not name or name.lower() in _SKIP_VRF_NAMES or _IFACE_TOKEN_RE.match(name):
            continue
        if name.startswith(("<", "[", "-", "=")) or not re.match(r"^[A-Za-z0-9._-]+$", name):
            continue
        rd_match = _RD_RE.search(line)
        rd = rd_match.group(0) if rd_match else ""
        if is_juniper:
            if toks[1].lower() not in {"vrf", "virtual-router", "l2vpn", "evpn", "forwarding"}:
                continue
        elif is_vrp_comware:
            if not rd and not re.search(r"\b(?:ipv4|ipv6|not\s+configured|<not\s+set>)\b", low):
                continue
        else:
            is_nxos_row = len(toks) >= 3 and toks[1].isdigit() and toks[2].lower() in {"up", "down"}
            is_ios_row = bool(rd) or "<not set>" in low or "not set" in low
            if not (is_nxos_row or is_ios_row):
                continue
        key = name.lower()
        if key not in found or (not found[key]["rd"] and rd):
            found[key] = {"vrf_name": name, "rd": rd, "export_rt": [], "import_rt": []}
    return list(found.values())


_CLI_CMD_ERROR_RE = re.compile(
    r"(?:unrecognized command|invalid input|incomplete command|wrong parameter|"
    r"unknown command|syntax error|%\s*invalid|error:\s*(?:unrecognized|incomplete|wrong|ambiguous))",
    re.IGNORECASE,
)
_NO_VRF_RE = re.compile(
    r"(?:no\s+vpn[- ]instance|no\s+vrf|total\s+vpn[- ]instance(?:\s+number)?\s*[:=]?\s*0\b|"
    r"total\s+(?:number\s+of\s+)?vrfs?\s*[:=]?\s*0\b|0\s+vpn[- ]instance|"
    r"nothing\s+to\s+display|does\s+not\s+exist|no\s+routing\s+instance|no\s+entries)",
    re.IGNORECASE,
)


def _is_cli_command_error(output: str) -> bool:
    return bool(_CLI_CMD_ERROR_RE.search(str(output or "")))


def _classify_vrf_error(exc: Exception) -> str:
    msg = f"{type(exc).__name__} {exc}".lower()
    if any(k in msg for k in ("authentication", "auth_failed", "permission denied", "login failed", "bad credentials")):
        return "auth_failed"
    if any(k in msg for k in ("timeout", "timed out", "refused", "reset", "unreachable", "banner", "socket", "eof", "connection")):
        return "unreachable"
    return "error"


def _collect_vrfs_from_device(dev: dict[str, Any]) -> dict[str, Any]:
    from core.platform_utils import normalize_device_platform
    from drivers.ssh_compat import is_ssh_port_open
    from netmiko import ConnectHandler
    from services.network_access_limiter import limited_connect_handler
    from services.operational_data_service import _build_connection_params

    port = int(dev.get("management_port") or dev.get("port") or 22)
    if not is_ssh_port_open(dev.get("ip_address"), port):
        return {"status": "unreachable", "rows": [], "error": "ssh_port_unreachable"}
    plat = normalize_device_platform(str(dev.get("vendor") or ""), str(dev.get("platform") or ""))
    if plat.startswith("huawei") or "vrp" in plat or plat.startswith("hp_comware") or "h3c" in plat or "comware" in plat:
        cmds = ["display ip vpn-instance verbose", "display ip vpn-instance"]
    elif plat.startswith("juniper") or "junos" in plat:
        cmds = ["show route instance"]
    else:
        cmds = ["show ip vrf detail", "show vrf detail", "show ip vrf", "show vrf"]
    try:
        cp = _build_connection_params(dev)
        if not cp.get("username") or not cp.get("password"):
            return {"status": "auth_failed", "rows": [], "error": "missing_ssh_credentials"}
        # VRF query is a short read-only command: avoid _SLOW_CLI_TYPES artificial sleeps and long connect hangs.
        cp.update({
            "fast_cli": True,
            "global_delay_factor": 0.3,
            "timeout": 8,
            "conn_timeout": 8,
            "auth_timeout": 10,
            "banner_timeout": 10,
            "session_timeout": 20,
            "blocking_timeout": 15,
        })
        saw_cmd_error = False
        saw_unparsed = False
        saw_blank = False
        with limited_connect_handler(dev, ConnectHandler, **cp) as cli:
            if cp.get("secret"):
                try:
                    cli.enable()
                except Exception:
                    pass
            for cmd in cmds:
                out = cli.send_command(cmd, cmd_verify=False, strip_prompt=True, strip_command=True, read_timeout=10)
                out_text = str(out or "").strip()
                rows = parse_vrfs_from_cli(out_text, plat)
                if rows:
                    return {"status": "ok", "rows": rows, "error": ""}
                if not out_text:
                    saw_blank = True
                    continue
                if _is_cli_command_error(out_text):
                    saw_cmd_error = True
                    continue
                # Only skip fallback commands when output explicitly indicates zero VRFs.
                if _NO_VRF_RE.search(out_text):
                    return {"status": "ok", "rows": [], "error": ""}
                saw_unparsed = True
        if saw_blank and not saw_cmd_error and not saw_unparsed:
            return {"status": "ok", "rows": [], "error": ""}
        if saw_unparsed:
            return {"status": "error", "rows": [], "error": "cli_output_unparsed"}
        if saw_cmd_error:
            return {"status": "error", "rows": [], "error": "cli_command_error"}
        return {"status": "ok", "rows": [], "error": ""}
    except Exception as exc:
        logger.warning("[CMDB VRF Sync] Failed on %s: %s", dev.get("hostname") or dev.get("id"), exc)
        return {"status": _classify_vrf_error(exc), "rows": [], "error": str(exc) or type(exc).__name__}


def _format_vrf_description(item: dict[str, Any]) -> str:
    parts: list[str] = []
    exp = _dedupe_targets(item.get("export_rt") or [])
    imp = _dedupe_targets(item.get("import_rt") or [])
    if exp:
        parts.append(f"Export RT: {', '.join(exp[:6])}")
    if imp:
        parts.append(f"Import RT: {', '.join(imp[:6])}")
    devs = item.get("devices") or []
    src = f"自动采集自: {', '.join(devs[:3])}" if devs else "自动采集"
    return f"{' | '.join(parts)}（{src}）" if parts else src


def sync_vrfs_from_devices(*, tenant_id: str = "tenant-default", device_ids: set[str] | None = None) -> dict[str, Any]:
    """Scan online network devices via CLI and upsert deduplicated VRFs (with RD & RT communities) into CMDB."""
    from services.cmdb_service import _bump_cmdb_reference_versions
    from services.ipam_address_space_service import ensure_vrf_address_space
    from services.scheduler_service import _fetch_online_devices

    target_tenant = str(tenant_id or "tenant-default").strip() or "tenant-default"
    conn = get_db_connection()
    try:
        devices = _fetch_online_devices(conn, device_ids)
        if devices:
            dev_ids = [str(d["id"]) for d in devices if d.get("id")]
            if dev_ids:
                allowed_rows = conn.execute(
                    "SELECT id FROM devices WHERE id = ANY(?) AND COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') = ?",
                    (dev_ids, target_tenant),
                ).fetchall()
                allowed_ids = {str(r["id"]) for r in allowed_rows}
                devices = [d for d in devices if str(d.get("id") or "") in allowed_ids]
            else:
                devices = []
    finally:
        conn.close()

    if not devices:
        return {
            "target_devices": 0,
            "scanned_devices": 0,
            "discovered_vrfs": 0,
            "created": 0,
            "updated": 0,
            "skipped_existing": 0,
            "failed_devices": [],
            "errors": [],
        }

    discovered: dict[str, dict[str, Any]] = {}
    device_iface_vrf_bindings: list[tuple[str, str, str]] = []
    failed_devices: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    scanned = 0
    with ThreadPoolExecutor(max_workers=min(16, len(devices))) as ex:
        fmap = {ex.submit(_collect_vrfs_from_device, d): d for d in devices}
        for fut in as_completed(fmap):
            dev = fmap[fut]
            did = str(dev.get("id") or "")
            host = dev.get("hostname") or dev.get("ip_address") or ""
            try:
                res = fut.result()
            except Exception as exc:
                res = {"status": "error", "rows": [], "error": str(exc) or type(exc).__name__}
            if isinstance(res, list):
                res = {"status": "ok", "rows": res, "error": ""}
            status = str(res.get("status") or "error")
            if status != "ok":
                err_msg = str(res.get("error") or status)
                failed_devices.append({"device_id": did, "hostname": host, "status": status, "error": err_msg})
                errors.append({"device_id": did, "status": status, "error": err_msg})
                continue
            scanned += 1
            rows = res.get("rows") or []
            for row in rows:
                key = row["vrf_name"].lower()
                for ifname in row.get("interfaces") or []:
                    if did and ifname:
                        device_iface_vrf_bindings.append((did, ifname, key))
                if key not in discovered:
                    discovered[key] = {
                        "vrf_name": row["vrf_name"],
                        "rd": row.get("rd") or "",
                        "export_rt": list(row.get("export_rt") or []),
                        "import_rt": list(row.get("import_rt") or []),
                        "devices": [host] if host else [],
                    }
                else:
                    if not discovered[key]["rd"] and row.get("rd"):
                        discovered[key]["rd"] = row["rd"]
                    discovered[key]["export_rt"] = _dedupe_targets(discovered[key]["export_rt"] + list(row.get("export_rt") or []))
                    discovered[key]["import_rt"] = _dedupe_targets(discovered[key]["import_rt"] + list(row.get("import_rt") or []))
                    if host and host not in discovered[key]["devices"]:
                        discovered[key]["devices"].append(host)

    created = updated = skipped = interfaces_bound = 0
    conn = get_db_connection()
    try:
        from core.interface_utils import normalize_interface_name
        existing_rows = conn.execute(
            "SELECT id, vrf_name, rd, description FROM vrfs WHERE COALESCE(NULLIF(btrim(tenant_id), ''), 'tenant-default') = ?",
            (target_tenant,),
        ).fetchall()
        existing_by_lower = {str(r["vrf_name"] or "").strip().lower(): dict(r) for r in existing_rows}
        vrf_id_by_lower: dict[str, str] = {k: str(v["id"]) for k, v in existing_by_lower.items()}
        for key, item in sorted(discovered.items()):
            ex_row = existing_by_lower.get(key)
            auto_desc = _format_vrf_description(item)
            if ex_row is None:
                vrf_id = str(uuid.uuid4())
                conn.execute(
                    "INSERT INTO vrfs (id, vrf_name, rd, description, tenant_id) VALUES (?, ?, ?, ?, ?)",
                    (vrf_id, item["vrf_name"], item["rd"], auto_desc, target_tenant),
                )
                ensure_vrf_address_space(conn, vrf_id=vrf_id, security_tenant_id=target_tenant, name=item["vrf_name"])
                vrf_id_by_lower[key] = vrf_id
                created += 1
            else:
                new_rd = str(ex_row.get("rd") or "").strip() or item["rd"]
                cur_desc = str(ex_row.get("description") or "").strip()
                can_update_desc = (not cur_desc or cur_desc.startswith(("自动采集", "Export RT:", "Import RT:")))
                new_desc = auto_desc if (can_update_desc and (item["export_rt"] or item["import_rt"] or not cur_desc)) else cur_desc
                if new_rd != str(ex_row.get("rd") or "").strip() or new_desc != cur_desc:
                    conn.execute("UPDATE vrfs SET rd = ?, description = ? WHERE id = ?", (new_rd, new_desc, ex_row["id"]))
                    updated += 1
                else:
                    skipped += 1
        # Bind discovered VRF interfaces to CMDB `interfaces.vrf_id`
        if device_iface_vrf_bindings:
            bound_dids = sorted({did for did, _, _ in device_iface_vrf_bindings})
            ph = ",".join("?" for _ in bound_dids)
            if_rows = conn.execute(f"SELECT id, device_id, interface_name, vrf_id FROM interfaces WHERE device_id IN ({ph})", tuple(bound_dids)).fetchall()
            if_lookup: dict[tuple[str, str], list[dict[str, Any]]] = {}
            for r in if_rows:
                rd = dict(r)
                norm = normalize_interface_name(str(rd.get("interface_name") or "")).lower()
                if norm:
                    if_lookup.setdefault((str(rd["device_id"]), norm), []).append(rd)
            pending_iface_updates: list[tuple[str, str]] = []
            for did, raw_if, vrf_key in device_iface_vrf_bindings:
                vid = vrf_id_by_lower.get(vrf_key)
                if not vid:
                    continue
                norm = normalize_interface_name(raw_if).lower()
                for target_if in if_lookup.get((did, norm), []):
                    if str(target_if.get("vrf_id") or "") != vid:
                        pending_iface_updates.append((vid, target_if["id"]))
                        target_if["vrf_id"] = vid
            if pending_iface_updates:
                conn.executemany("UPDATE interfaces SET vrf_id = ? WHERE id = ?", pending_iface_updates)
                interfaces_bound = len(pending_iface_updates)
        if created or updated or interfaces_bound:
            _bump_cmdb_reference_versions(conn, reference_domain="vrfs")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    if created or updated or interfaces_bound:
        from services.ipam_read_cache import bump_ipam_read_cache
        bump_ipam_read_cache()

    return {
        "target_devices": len(devices),
        "scanned_devices": scanned,
        "discovered_vrfs": len(discovered),
        "created": created,
        "updated": updated,
        "skipped_existing": skipped,
        "interfaces_bound": interfaces_bound,
        "failed_devices": failed_devices,
        "errors": errors,
    }
