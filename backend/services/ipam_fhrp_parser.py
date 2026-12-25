"""Read-only parsers for explicitly supported Cisco IOS/NXOS, Huawei VRP, and H3C Comware FHRP commands."""
from __future__ import annotations
import ipaddress
import re
from typing import Any
_IOS_PLATFORMS = frozenset({"cisco_ios", "cisco_iosxe", "cisco_xe", "cisco_nxos", "nxos", "ios", "iosxe"})
_HUAWEI_PLATFORMS = frozenset({"huawei", "huawei_vrp", "vrp"})
_COMMANDS = {"show standby brief": "hsrp", "show hsrp brief": "hsrp", "show vrrp brief": "vrrp"}
_H3C_VRRP_COMMANDS = {"display vrrp verbose": 4, "display vrrp ipv6 verbose": 6}
_HSRP_STATES = frozenset({"active", "standby", "speak", "listen", "init", "initialize", "learn", "unknown"})
_VRRP_STATES = frozenset({"master", "backup", "init", "initialize", "inactive"})
_IP_UNAVAILABLE = frozenset({"-", "--", "*", "local", "unknown", "unassigned", "none", "n/a"})
_VRRP_FLAGS = frozenset({"y", "n", "yes", "no", "-"})
_CLI_ERROR = re.compile(
    r"(?:invalid input|unknown command|unrecognized command|incomplete command|"
    r"ambiguous command|command not found|unsupported command|not supported)",
    re.IGNORECASE,
)
_HUAWEI_ROW_RE = re.compile( r"^\s*(\S+)\s+(\d+)\s+(Master|Backup|Initialize|Init|Inactive)\s+([0-9a-fA-F:.]+)",  re.IGNORECASE,)

def parse_cisco_fhrp_output(command: str, output: str, *, platform: str) -> dict[str, Any]:
    """Parse a supported Cisco IOS/NXOS HSRP or VRRP brief table."""
    plat = str(platform or "").strip().casefold()
    cmd = str(command or "").strip().casefold()
    protocol = _COMMANDS.get(cmd)
    supported = {"show hsrp brief", "show vrrp brief"} if plat in {"cisco_nxos", "nxos"} else {"show standby brief", "show vrrp brief"}
    if plat not in _IOS_PLATFORMS or protocol is None or cmd not in supported:
        return {"status": "unsupported", "observations": []}
    text = str(output or "")
    if _CLI_ERROR.search(text):
        return {"status": "unsupported", "observations": []}
    lines = text.splitlines()
    hdr = next((i for i, l in enumerate(lines) if _is_header(l, protocol)), None)
    if hdr is None:
        return {"status": "complete" if _is_explicit_empty(text, protocol) else "partial", "observations": []}
    observations: list[dict[str, Any]] = []
    partial = any(l.strip() and not _is_ignorable_line(l.strip(), cmd) for l in lines[:hdr])
    row_parser = _parse_hsrp_row if protocol == "hsrp" else _parse_vrrp_row
    for line in lines[hdr + 1 :]:
        s = line.strip()
        if not s or _is_ignorable_line(s, cmd) or _is_header(s, protocol):
            continue
        if _is_page_marker(s):
            partial = True
            continue
        obs = row_parser(s)
        if obs is None:
            partial = True
        else:
            observations.append(obs)
    return {"status": "partial" if partial else "complete", "observations": observations}

def parse_h3c_vrrp_output(command: str, output: str, *, platform: str) -> dict[str, Any]:
    """Parse strict Comware 7 verbose IPv4/IPv6 VRRP output."""
    plat = str(platform or "").strip().casefold()
    cmd = str(command or "").strip().casefold()
    family = _H3C_VRRP_COMMANDS.get(cmd)
    if plat != "h3c_comware" or family is None:
        return {"status": "unsupported", "observations": []}
    text = str(output or "")
    if _CLI_ERROR.search(text):
        return {"status": "unsupported", "observations": []}
    empty_msg = f"vrrp{family} is not configured."
    meaningful = [l.strip() for l in text.splitlines() if l.strip() and not _is_ignorable_line(l.strip(), cmd)]
    if meaningful and all(l.casefold() == empty_msg for l in meaningful):
        return {"status": "complete", "observations": []}
    title = f"ipv{family} virtual router information"
    lines = text.splitlines()
    title_idx = next((i for i, l in enumerate(lines) if l.strip().rstrip(":").casefold() == title), None)
    if title_idx is None:
        return {"status": "partial", "observations": []}
    total_count: int | None = None
    partial = any(l.strip() and not _is_ignorable_line(l.strip(), cmd) for l in lines[:title_idx]) or any(_is_page_marker(l.strip()) for l in lines)
    groups: list[dict[str, Any]] = []
    cur_iface, iface_pending, cur_group, cont_vip = "", False, None, False
    def finish_group() -> None:
        nonlocal cur_group, cont_vip
        if cur_group is not None:
            groups.append(cur_group)
        cur_group, cont_vip = None, False
    for line in lines[title_idx + 1 :]:
        s = line.strip()
        if not s or _is_page_marker(s) or re.fullmatch(r"[-=+\s]+", s):
            continue
        if m := re.match(r"^Total\s+number\s+of\s+virtual\s+routers\s*:\s*(\d+)\s*$", s, re.IGNORECASE):
            parsed_total = int(m.group(1))
            if total_count is not None and total_count != parsed_total:
                partial = True
            total_count = parsed_total
            continue
        if m := re.match(r"^Interface\s*:?[ \t]+(.+?)\s*$", s, re.IGNORECASE):
            finish_group()
            if iface_pending:
                partial = True
            cur_iface = m.group(1).strip()
            iface_pending = bool(cur_iface)
            if not cur_iface:
                partial = True
            continue
        if m := re.match(r"^VRID\s*:\s*(\d+)\b", s, re.IGNORECASE):
            finish_group()
            cur_group = {
                "group_id": int(m.group(1)), "interface_name": cur_iface,
                "priority": None, "state": "", "master_address": None,
                "virtual_ips": [], "virtual_mac": None,
            }
            iface_pending = False
            if not cur_iface:
                partial = True
            continue
        if cur_group is None:
            continue
        if m := re.search(r"\bVirtual\s+IP\s*:\s*([^ \t]+)?", s, re.IGNORECASE):
            cont_vip = True
            val = str(m.group(1) or "").strip()
            if val:
                ip_val, fam, ok = _parse_cli_ip(val)
                if not ok or (fam is not None and fam != family):
                    partial = True
                elif ip_val is not None:
                    cur_group["virtual_ips"].append(ip_val)
            continue
        if m := re.search(r"\bMaster\s+IP\s*:\s*([^ \t]+)?", s, re.IGNORECASE):
            cont_vip = False
            ip_val, fam, ok = _parse_cli_ip(str(m.group(1) or "").strip())
            if not ok or (fam is not None and fam != family):
                partial = True
            else:
                cur_group["master_address"] = ip_val
            continue
        if m := re.search(r"\bVirtual\s+MAC\s*:\s*([^ \t]+)?", s, re.IGNORECASE):
            cont_vip = False
            cur_group["virtual_mac"] = str(m.group(1) or "").strip() or None
            continue
        run_pri = re.search(r"\bRunning\s+Pri\s*:\s*(\d+)\b", s, re.IGNORECASE)
        pri_m = run_pri or re.search(r"\bConfig\s+Pri\s*:\s*(\d+)\b", s, re.IGNORECASE)
        if pri_m:
            cont_vip = False
            pri = _parse_bounded_int(pri_m.group(1), 0, 255)
            if pri is None:
                partial = True
            elif run_pri or cur_group["priority"] is None:
                cur_group["priority"] = pri
            continue
        if m := re.search(r"\bState\s*:\s*([a-z-]+)\b", s, re.IGNORECASE):
            cont_vip = False
            st = m.group(1).casefold()
            if not cur_group["state"]:
                if st in _VRRP_STATES:
                    cur_group["state"] = st
                else:
                    partial = True
            continue
        if cont_vip and re.fullmatch(r"[0-9A-Fa-f:.%]+", s):
            ip_val, fam, ok = _parse_cli_ip(s)
            if not ok or fam != family:
                partial = True
            elif ip_val is not None:
                cur_group["virtual_ips"].append(ip_val)
            continue
        cont_vip = False
    finish_group()
    if iface_pending or total_count is None or total_count != len(groups):
        partial = True
    observations: list[dict[str, Any]] = []
    for g in groups:
        if not g["interface_name"] or not g["state"]:
            partial = True
            continue
        for vip in list(dict.fromkeys(g["virtual_ips"])) or [None]:
            observations.append({
                "protocol": "vrrp", "group_id": g["group_id"], "address_family": family,
                "interface_name": g["interface_name"], "priority": g["priority"],
                "state": g["state"], "master_address": g["master_address"],
                "virtual_ip": vip, "virtual_mac": g["virtual_mac"],
            })
    return {"status": "partial" if partial else "complete", "observations": observations}

def parse_huawei_vrrp_brief_output(command: str, output: str, *, platform: str) -> dict[str, Any]:
    """Parse Huawei VRP / CloudEngine ``display vrrp brief`` output."""
    if str(platform or "").strip().casefold() not in _HUAWEI_PLATFORMS or str(command or "").strip().casefold() != "display vrrp brief":
        return {"status": "unsupported", "observations": []}
    text = str(output or "")
    if _CLI_ERROR.search(text):
        return {"status": "unsupported", "observations": []}
    if re.search(r"total\s*:\s*0\b|no\s+vrrp", text, re.IGNORECASE):
        return {"status": "complete", "observations": []}
    observations: list[dict[str, Any]] = []
    saw_header = False
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if re.search(r"\bVRID\b.*\bState\b", s, re.IGNORECASE):
            saw_header = True
            continue
        if m := _HUAWEI_ROW_RE.match(s):
            try:
                parsed_ip = ipaddress.ip_address(m.group(4))
            except ValueError:
                continue
            st = m.group(3).lower()
            observations.append({
                "protocol": "vrrp", "group_id": int(m.group(2)), "address_family": parsed_ip.version,
                "interface_name": m.group(1), "priority": None,
                "state": "initialize" if st == "init" else st,
                "master_address": None, "virtual_ip": parsed_ip.compressed, "virtual_mac": None,
            })
    if not saw_header and not observations:
        return {"status": "partial", "observations": []}
    return {"status": "complete", "observations": observations}

def parse_fhrp_output(command: str, output: str, *, platform: str) -> dict[str, Any]:
    """Dispatch only explicitly supported read-only FHRP query commands."""
    plat = str(platform or "").strip().casefold()
    if plat in _IOS_PLATFORMS:
        return parse_cisco_fhrp_output(command, output, platform=plat)
    if plat in _HUAWEI_PLATFORMS:
        return parse_huawei_vrrp_brief_output(command, output, platform=plat)
    return parse_h3c_vrrp_output(command, output, platform=plat)

def _is_header(line: str, protocol: str) -> bool:
    tokens = re.findall(r"[a-z0-9-]+", line.casefold())
    if protocol == "hsrp":
        if len(tokens) in {9, 11} and tokens[3] == "p":
            tokens.pop(3)
        if len(tokens) not in {8, 10}:
            return False
        if tokens[2] in {"pri", "prio", "priority"}:
            tokens[2] = "priority"
        return tokens in (
            ["interface", "grp", "priority", "state", "active", "addr", "standby", "addr", "group", "addr"],
            ["interface", "grp", "priority", "state", "active", "standby", "virtual", "ip"],
        )
    return tokens == ["interface", "grp", "a-f", "pri", "time", "own", "pre", "state", "master", "addr", "group", "addr"]

def _parse_hsrp_row(line: str) -> dict[str, Any] | None:
    fields = line.split()
    if len(fields) == 7 and fields[3].casefold() in _HSRP_STATES:
        si = 3
    elif len(fields) == 8 and fields[3].casefold() in {"p", "-"} and fields[4].casefold() in _HSRP_STATES:
        si = 4
    else:
        return None
    gid, pri = _parse_nonnegative_int(fields[1]), _parse_bounded_int(fields[2], 0, 255)
    if gid is None or pri is None:
        return None
    active, af, av = _parse_cli_ip(fields[si + 1])
    _, sf, sv = _parse_cli_ip(fields[si + 2])
    vip, vf, vv = _parse_cli_ip(fields[si + 3])
    if not (av and sv and vv) or (vf is not None and any(f is not None and f != vf for f in (af, sf))):
        return None
    return {
        "protocol": "hsrp", "group_id": gid, "address_family": vf,
        "interface_name": fields[0], "priority": pri, "state": fields[si].casefold(),
        "master_address": active, "virtual_ip": vip, "virtual_mac": None,
    }

def _parse_vrrp_row(line: str) -> dict[str, Any] | None:
    fields = line.split()
    if len(fields) != 10 or fields[2].casefold() not in {"ipv4", "ipv6"}:
        return None
    family = 4 if fields[2].casefold() == "ipv4" else 6
    gid, pri = _parse_nonnegative_int(fields[1]), _parse_bounded_int(fields[3], 0, 255)
    state = fields[7].casefold()
    if (gid is None or pri is None or not re.fullmatch(r"\d+(?:\.\d+)?", fields[4])
            or fields[5].casefold() not in _VRRP_FLAGS or fields[6].casefold() not in _VRRP_FLAGS
            or state not in _VRRP_STATES):
        return None
    master, mf, mv = _parse_cli_ip(fields[8])
    vip, vf, vv = _parse_cli_ip(fields[9])
    if not (mv and vv) or any(f is not None and f != family for f in (mf, vf)):
        return None
    return {
        "protocol": "vrrp", "group_id": gid, "address_family": family,
        "interface_name": fields[0], "priority": pri, "state": state,
        "master_address": master, "virtual_ip": vip, "virtual_mac": None,
    }

def _parse_cli_ip(value: str) -> tuple[str | None, int | None, bool]:
    if value.casefold() in _IP_UNAVAILABLE:
        return None, None, True
    try:
        parsed = ipaddress.ip_address(value)
    except ValueError:
        return None, None, False
    return parsed.compressed, parsed.version, True

def _parse_nonnegative_int(value: str) -> int | None:
    return int(value) if re.fullmatch(r"\d+", value) else None

def _parse_bounded_int(value: str, lo: int, hi: int) -> int | None:
    parsed = _parse_nonnegative_int(value)
    return parsed if parsed is not None and lo <= parsed <= hi else None

def _is_explicit_empty(output: str, protocol: str) -> bool:
    name = "hsrp" if protocol == "hsrp" else "vrrp"
    return bool(re.search(
        rf"(?:no\s+(?:{name}|standby)\s+groups?(?:\s+configured|\s+found)?|"
        rf"no\s+entries\s+(?:found|displayed)|total\s+groups?\s*[:=]\s*0)",
        output, re.IGNORECASE,
    ))

def _is_page_marker(line: str) -> bool:
    folded = line.casefold()
    return folded.startswith("--more--") or folded.startswith("<--- more")

def _is_ignorable_line(line: str, command: str) -> bool:
    folded = line.casefold()
    return (
        folded == command or folded.endswith(f"#{command}") or folded.endswith(f">{command}")
        or bool(re.fullmatch(rf"[\w./:-]+[>#]\s*(?:{re.escape(command)})?", folded))
        or bool(re.fullmatch(r"[-=+\s]+", line))
        or bool(re.match(r"^(?:total\s+(?:groups?|entries?)|number\s+of\s+groups)\b", folded))
    )
