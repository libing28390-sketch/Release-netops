"""Project observed VLAN facts into the CMDB VLAN inventory."""
from __future__ import annotations
import ipaddress
import re
import uuid
from datetime import datetime, timezone
from typing import Any
from core.interface_utils import normalize_interface_name
from database import get_db_connection
from database.core import execute_values_batch
_VLAN_INTERFACE_RE = re.compile( r"(?:^|[-_. ])(?:vlan(?:if|[-_ ]?interface)?|svi|bvi|bdi|irb|ve|bridge)[-_. ]*(\d+)(?:\.\d+)?$",  re.IGNORECASE,)
_VLAN_VALUE_RE = re.compile(r"(?<!\d)(\d{1,4})(?!\d)")
_CISCO_LEGACY_DEFAULT_VLANS = frozenset({1002, 1003, 1004, 1005})
_DEFAULT_VLAN_NAME_MARKERS = frozenset({"default", "fddi-default", "token-ring-default", "fddinet-default", "trnet-default"})

def is_system_default_vlan(vlan_id: Any, name: Any = "", *, platform: Any = "", discovery_source: Any = "") -> bool:
    """Return whether a VLAN is vendor/system default rather than business data."""
    try:
        number = int(str(vlan_id or "").strip())
    except (TypeError, ValueError):
        return False
    if number == 1 or re.sub(r"\s+", "-", str(name or "").strip().lower()) in _DEFAULT_VLAN_NAME_MARKERS:
        return True
    is_cisco = any(t in str(platform or "").strip().lower() for t in ("cisco", "ios", "nxos"))
    return number in _CISCO_LEGACY_DEFAULT_VLANS and is_cisco and str(discovery_source or "").strip().lower() != "manual"

def parse_vlan_id_from_interface(value: Any) -> int | None:
    m = _VLAN_INTERFACE_RE.search(str(value or "").strip())
    if not m:
        return None
    vid = int(m.group(1))
    return vid if 1 <= vid <= 4094 else None

def is_svi_interface(value: Any) -> bool:
    return bool(_VLAN_INTERFACE_RE.search(str(value or "").strip()))

def parse_vlan_values(value: Any) -> set[int]:
    raw = str(value or "").strip()
    if not raw:
        return set()
    result: set[int] = set()
    for tok in re.split(r"[,;\s]+", raw):
        if not tok:
            continue
        if rm := re.fullmatch(r"(\d{1,4})-(\d{1,4})", tok):
            s, e = sorted((int(rm.group(1)), int(rm.group(2))))
            if e - s <= 4094:
                result.update(v for v in range(s, e + 1) if 1 <= v <= 4094)
        elif m := _VLAN_VALUE_RE.fullmatch(tok):
            vid = int(m.group(1))
            if 1 <= vid <= 4094:
                result.add(vid)
    return result

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _load_device_site_platform(conn) -> tuple[dict[str, str], dict[str, str]]:
    sites, platforms = {}, {}
    for row in conn.execute(
        """SELECT d.id,
                  COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '') AS site_id,
                  d.platform, d.vendor
             FROM devices d LEFT JOIN physical_assets pa ON pa.id = d.asset_id"""
    ).fetchall():
        did = str(row["id"])
        sites[did] = str(row["site_id"] or "")
        platforms[did] = str(row["platform"] or row["vendor"] or "")
    return sites, platforms

def _link_prefixes_to_svis(conn, device_sites: dict[str, str], *, site_scope: str | None = None) -> int:
    vlan_by_scope = {
        (str(r["site_id"] or ""), int(r["vlan_id"])): str(r["id"])
        for r in conn.execute("SELECT id, vlan_id, site_id FROM vlans").fetchall()
        if r["vlan_id"] is not None
    }
    inv_masks: dict[tuple[str, str], str] = {}
    for r in conn.execute("SELECT device_id, interface, mask FROM ip_inventory WHERE COALESCE(ip, '') <> ''").fetchall():
        k = (str(r["device_id"] or ""), normalize_interface_name(r["interface"]))
        if k[1] and str(r["mask"] or "").strip():
            inv_masks.setdefault(k, str(r["mask"]).strip())
    by_net: dict[tuple[str, Any], dict[str, Any]] = {}
    by_ip: dict[tuple[str, str], dict[str, Any]] = {}
    for r in conn.execute(
        "SELECT id, device_id, interface_name, primary_ip, ip_address, ip_prefix_length FROM interfaces WHERE COALESCE(primary_ip, '') <> '' OR COALESCE(ip_address, '') <> ''"
    ).fetchall():
        row_site = device_sites.get(str(r["device_id"]), "")
        if site_scope is not None and row_site != site_scope:
            continue
        vid = parse_vlan_id_from_interface(r["interface_name"])
        raw_ip = str(r["primary_ip"] or r["ip_address"] or "").strip()
        if vid is None or not raw_ip:
            continue
        plen = str(r["ip_prefix_length"] or "").strip()
        if not plen:
            if "/" in raw_ip:
                raw_ip, plen = raw_ip.split("/", 1)
            else:
                plen = inv_masks.get((str(r["device_id"] or ""), normalize_interface_name(r["interface_name"])), "")
        if plen and "." in plen and "/" not in plen:
            try:
                plen = str(ipaddress.IPv4Network(f"0.0.0.0/{plen}").prefixlen)
            except ValueError:
                plen = ""
        host_ip = raw_ip.split("/", 1)[0].strip()
        if not host_ip:
            continue
        try:
            addr = ipaddress.ip_interface(f"{host_ip}/{plen or 32}")
        except ValueError:
            continue
        cand = {"interface_id": str(r["id"]), "device_id": str(r["device_id"]), "ip": str(addr.ip), "vlan_id": vid}
        by_net.setdefault((row_site, addr.network), cand)
        by_ip.setdefault((row_site, str(addr.ip)), cand)
    prefix_sql = "SELECT id, prefix, gateway, site_id FROM prefixes WHERE COALESCE(manual_override, 0) = 0"
    params: tuple = (site_scope,) if site_scope is not None else ()
    if site_scope is not None:
        prefix_sql += " AND COALESCE(site_id, '') = ?"
    updates: list[tuple[str, str, str, str, str]] = []
    for p in conn.execute(prefix_sql, params).fetchall():
        try:
            pnet = ipaddress.ip_network(str(p["prefix"]), strict=False)
        except ValueError:
            continue
        sc = str(p["site_id"] or "")
        cand = by_net.get((sc, pnet)) or by_ip.get((sc, str(p["gateway"] or "").strip()))
        if not cand or not (vpk := vlan_by_scope.get((sc, cand["vlan_id"]))):
            continue
        updates.append((vpk, cand["ip"], cand["device_id"], cand["interface_id"], str(p["id"])))
    if updates:
        execute_values_batch(
            conn,
            """UPDATE prefixes AS p
                  SET vlan_id = v.vpk,
                      gateway = CASE WHEN COALESCE(p.gateway, '') = '' THEN v.gw ELSE p.gateway END,
                      gateway_device_id = CASE WHEN COALESCE(p.gateway_device_id, '') = '' THEN v.dev ELSE p.gateway_device_id END,
                      gateway_interface_id = CASE WHEN COALESCE(p.gateway_interface_id, '') = '' THEN v.ifid ELSE p.gateway_interface_id END
                 FROM (VALUES %s) AS v(vpk, gw, dev, ifid, id)
                WHERE p.id = v.id""",
            updates,
        )
    return len(updates)

def _record_value(record: dict[str, Any], *keys: str) -> Any:
    norm = {str(k).strip().replace('-', '_').lower(): v for k, v in record.items()}
    for k in keys:
        v = norm.get(k.lower())
        if v is not None and str(v).strip():
            return v
    return None

def _record_interfaces(record: dict[str, Any]) -> list[str]:
    raw = _record_value(record, "interfaces", "interface", "ports", "port")
    result: list[str] = []
    for val in (raw if isinstance(raw, list) else [raw]):
        for tok in re.split(r"[,;\s]+", str(val or "").strip()):
            tok = re.sub(r"\([UD]\)$", "", re.sub(r"^(?:UT|TG):", "", tok, flags=re.IGNORECASE), flags=re.IGNORECASE)
            if tok and normalize_interface_name(tok):
                result.append(tok)
    return list(dict.fromkeys(result))

def project_vlan_records(
    device_id: str, records: list[dict[str, Any]], *, observed_at: str | None = None,
    snapshot_attempt: dict[str, Any] | None = None, snapshot_metadata: dict[str, Any] | None = None,
) -> dict[str, int]:
    """Project TextFSM ``show/display vlan`` records into VLAN and ports."""
    if not records:
        if snapshot_attempt is not None:
            raise ValueError("VLAN CLI snapshot has no rows and cannot replace the last-good snapshot")
        return {"vlans": 0, "interfaces": 0}
    conn = get_db_connection()
    try:
        device = conn.execute("SELECT site_id, site, tenant_id, platform, vendor FROM devices WHERE id = ?", (device_id,)).fetchone()
        if not device:
            return {"vlans": 0, "interfaces": 0}
        site_id = str(device["site_id"] or device["site"] or "")
        site_scope, tenant_id = site_id or None, str(device["tenant_id"] or "tenant-default")
        collected_at = str(observed_at or _now())
        vlan_count = interface_count = 0
        observed_vlans: list[dict[str, Any]] = []
        if_by_key: dict[str, list[dict[str, Any]]] = {}
        for ir in conn.execute("SELECT id, interface_name, allowed_vlans FROM interfaces WHERE device_id = ?", (device_id,)).fetchall():
            if key := normalize_interface_name(ir["interface_name"]):
                if_by_key.setdefault(key, []).append({"id": ir["id"], "interface_name": ir["interface_name"], "allowed_vlans": ir["allowed_vlans"]})
        existing_vlans = {
            int(r["vlan_id"]): {"id": r["id"], "name": r["name"]}
            for r in conn.execute("SELECT id, vlan_id, name FROM vlans WHERE COALESCE(site_id, '') = ?", (site_id,)).fetchall()
            if r["vlan_id"] is not None
        }
        for rec in records:
            if not isinstance(rec, dict):
                if snapshot_attempt is not None:
                    raise ValueError("VLAN CLI snapshot contains a malformed record")
                continue
            m = re.search(r"\d+", str(_record_value(rec, "vlan_id", "vlan", "vid") or ""))
            if not m:
                if snapshot_attempt is not None:
                    raise ValueError("VLAN CLI snapshot contains a record without a VLAN ID")
                continue
            vid = int(m.group(0))
            if not 1 <= vid <= 4094:
                if snapshot_attempt is not None:
                    raise ValueError("VLAN CLI snapshot contains an ID outside 1..4094")
                continue
            raw_name = _record_value(rec, "vlan_name", "name", "description")
            if snapshot_attempt is not None and not raw_name:
                raise ValueError("VLAN CLI snapshot contains a VLAN without a name")
            vname = str(raw_name or f"VLAN {vid}").strip()
            if is_system_default_vlan(vid, vname, platform=device["platform"] or device["vendor"], discovery_source="vlan_command"):
                continue
            observed_vlans.append({ "vlan_id": vid, "site_id": site_id, "vlan_name": vname,  "vlan_status": str(_record_value(rec, "status", "vlan_status") or "active").strip(),})
            vlan = existing_vlans.get(vid)
            if vlan:
                if not str(vlan["name"] or "").strip() or str(vlan["name"]).strip().lower() == f"vlan {vid}":
                    conn.execute("UPDATE vlans SET name = ?, last_discovered_at = ? WHERE id = ?", (vname, collected_at, vlan["id"]))
                    vlan["name"] = vname
                else:
                    conn.execute("UPDATE vlans SET last_discovered_at = ? WHERE id = ?", (collected_at, vlan["id"]))
            else:
                vpk = f"vlan-{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """INSERT INTO vlans (id, vlan_id, name, site_id, status, tenant_id, discovery_source,
                                          first_discovered_at, last_discovered_at, discovery_run_id)
                       VALUES (?, ?, ?, ?, 'active', ?, 'vlan_command', ?, ?, '')""",
                    (vpk, vid, vname, site_scope, tenant_id, collected_at, collected_at),
                )
                existing_vlans[vid] = {"id": vpk, "name": vname}
            vlan_count += 1
            mode = str(_record_value(rec, "mode", "port_mode") or "").upper()
            if not mode and (mm := re.search(r"\b(UT|TG):", str(_record_value(rec, "ports") or ""), re.IGNORECASE)):
                mode = mm.group(1).upper()
            for if_name in _record_interfaces(rec):
                if_key = normalize_interface_name(if_name)
                matching = if_by_key.get(if_key, [])
                if parse_vlan_id_from_interface(if_name) == vid:
                    if matching:
                        conn.execute("UPDATE interfaces SET interface_type = 'svi', switchport_mode = 'l3', is_l3 = ? WHERE id = ANY(?)", (True, [e["id"] for e in matching]))
                    else:
                        iid = f"intf-{uuid.uuid4().hex[:12]}"
                        conn.execute(
                            "INSERT INTO interfaces (id, device_id, interface_name, description, admin_status, oper_status, interface_type, switchport_mode, is_l3, ip_enabled, last_seen) VALUES (?, ?, ?, '', 'unknown', 'unknown', 'svi', 'l3', ?, 0, ?)",
                            (iid, device_id, if_name, True, collected_at),
                        )
                        if_by_key.setdefault(if_key, []).append({"id": iid, "interface_name": if_name, "allowed_vlans": ""})
                elif mode == "TG":
                    cur = {v for e in matching for v in parse_vlan_values(e.get("allowed_vlans"))} | {vid}
                    allowed = ",".join(str(v) for v in sorted(cur))
                    if matching:
                        conn.execute("UPDATE interfaces SET switchport_mode = 'trunk', allowed_vlans = ?, last_seen = ? WHERE id = ANY(?)", (allowed, collected_at, [e["id"] for e in matching]))
                        for e in matching:
                            e["allowed_vlans"] = allowed
                    else:
                        iid = f"intf-{uuid.uuid4().hex[:12]}"
                        conn.execute(
                            "INSERT INTO interfaces (id, device_id, interface_name, description, admin_status, oper_status, interface_type, switchport_mode, allowed_vlans, is_l3, ip_enabled, last_seen) VALUES (?, ?, ?, '', 'unknown', 'unknown', 'physical', 'trunk', ?, ?, 0, ?)",
                            (iid, device_id, if_name, allowed, False, collected_at),
                        )
                        if_by_key.setdefault(if_key, []).append({"id": iid, "interface_name": if_name, "allowed_vlans": allowed})
                else:
                    if matching:
                        conn.execute(
                            "UPDATE interfaces SET switchport_mode = 'access', access_vlan = ?, interface_type = CASE WHEN interface_type = 'svi' THEN 'svi' ELSE 'physical' END, last_seen = ? WHERE id = ANY(?)",
                            (vid, collected_at, [e["id"] for e in matching]),
                        )
                    else:
                        iid = f"intf-{uuid.uuid4().hex[:12]}"
                        conn.execute(
                            "INSERT INTO interfaces (id, device_id, interface_name, description, admin_status, oper_status, interface_type, switchport_mode, access_vlan, is_l3, ip_enabled, last_seen) VALUES (?, ?, ?, '', 'unknown', 'unknown', 'physical', 'access', ?, ?, 0, ?)",
                            (iid, device_id, if_name, vid, False, collected_at),
                        )
                        if_by_key.setdefault(if_key, []).append({"id": iid, "interface_name": if_name, "allowed_vlans": ""})
                interface_count += 1
        if snapshot_attempt is not None:
            from services.cmdb_snapshot_service import complete_snapshot, replace_device_vlan_observations
            attempt = {**snapshot_attempt, "observed_at": collected_at}
            obs_cnt = replace_device_vlan_observations(conn, attempt, observed_vlans)
            if not complete_snapshot(
                conn, attempt, observed_at=collected_at, transport="ssh", record_count=obs_cnt,
                metadata={"parser": "textfsm", "raw_vlan_records": len(records), **(snapshot_metadata or {})},
            ):
                raise RuntimeError("CMDB VLAN snapshot was superseded")
        conn.commit()
        return {"vlans": vlan_count, "interfaces": interface_count}
    finally:
        conn.close()

def _prune_unobserved_auto_vlans(conn, observed: set[tuple[str, int]], *, site_scope: str | None = None) -> int:
    sql = "SELECT id, vlan_id, site_id FROM vlans WHERE COALESCE(NULLIF(discovery_source, ''), 'manual') <> 'manual'"
    params: tuple = (site_scope,) if site_scope is not None else ()
    if site_scope is not None:
        sql += " AND COALESCE(site_id, '') = ?"
    candidates = [
        (str(r["id"]), str(r["site_id"] or ""), int(r["vlan_id"]))
        for r in conn.execute(sql, params).fetchall()
        if (str(r["site_id"] or ""), int(r["vlan_id"])) not in observed
    ]
    if not candidates:
        return 0
    cand_pks = [c[0] for c in candidates]
    bound_keys = { (str(r["site_id"] or ""), int(r["vlan_id"]))  for r in conn.execute("SELECT COALESCE(site_id, '') AS site_id, vlan_id FROM vlan_business_bindings").fetchall()}
    manual_pks = {
        str(r["vlan_id"])
        for r in conn.execute( "SELECT DISTINCT vlan_id FROM prefixes WHERE vlan_id = ANY(?) AND COALESCE(manual_override, 0) <> 0",  (cand_pks,),).fetchall()
    }
    delete_pks = [pk for pk, sc, vid in candidates if (sc, vid) not in bound_keys and pk not in manual_pks]
    if not delete_pks:
        return 0
    conn.execute("UPDATE prefixes SET vlan_id = NULL WHERE vlan_id = ANY(?) AND COALESCE(manual_override, 0) = 0", (delete_pks,))
    conn.execute("DELETE FROM vlans WHERE id = ANY(?)", (delete_pks,))
    return len(delete_pks)

def has_live_vlan_observations(conn, *, site_id: str | None, vlan_id: int) -> bool:
    """Return whether any current source still reports this site/VLAN key."""
    target_site, target_vlan = str(site_id or ""), int(vlan_id)
    dev_sites, dev_plats = _load_device_site_platform(conn)
    for r in conn.execute("SELECT device_id, interface_name, access_vlan, native_vlan, allowed_vlans FROM interfaces").fetchall():
        did = str(r["device_id"] or "")
        if dev_sites.get(did, "") != target_site:
            continue
        vals = parse_vlan_values(r["access_vlan"]) | parse_vlan_values(r["native_vlan"]) | parse_vlan_values(r["allowed_vlans"])
        vals.add(parse_vlan_id_from_interface(r["interface_name"]) or -1)
        if target_vlan in vals and not is_system_default_vlan(target_vlan, platform=dev_plats.get(did, "")):
            return True
    for table in ("arp_table", "mac_table"):
        for r in conn.execute(f"SELECT device_id FROM {table} WHERE vlan_id = ?", (target_vlan,)).fetchall():
            did = str(r["device_id"] or "")
            if dev_sites.get(did, "") == target_site and not is_system_default_vlan(target_vlan, platform=dev_plats.get(did, ""), discovery_source=table):
                return True
    return conn.execute(
        """SELECT 1 FROM cmdb_device_vlan_observations o
             JOIN cmdb_collection_snapshots s ON s.device_id = o.device_id
              AND s.domain = 'vlan_inventory' AND s.successful_generation > 0 AND s.successful_generation = o.generation
             JOIN devices d ON d.id = o.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id
            WHERE o.vlan_id = ? AND COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '') = ? LIMIT 1""",
        (target_vlan, target_site),
    ).fetchone() is not None

def sync_observed_vlans(*, conn=None, site_scope: str | None = None) -> dict[str, int]:
    """Reconcile the VLAN directory from current interface, endpoint and CLI facts."""
    owns = conn is None
    if owns:
        conn = get_db_connection()
    try:
        observed: dict[tuple[str, int], set[str]] = {}
        observed_times: dict[tuple[str, int], tuple[datetime, str]] = {}
        dev_sites, dev_plats = _load_device_site_platform(conn)
        def record_obs(key: tuple[str, int], source: str, ts: Any) -> None:
            observed.setdefault(key, set()).add(source)
            raw = str(ts or '').strip()
            if not raw:
                return
            try:
                parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                parsed = (parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed).astimezone(timezone.utc)
            except (TypeError, ValueError, OverflowError):
                return
            cur = observed_times.get(key)
            if cur is None or parsed > cur[0]:
                observed_times[key] = (parsed, raw)
        svi_fix_ids: list[str] = []
        for r in conn.execute("SELECT id, device_id, interface_name, access_vlan, native_vlan, allowed_vlans, last_seen FROM interfaces").fetchall():
            did = str(r["device_id"] or "")
            sc = dev_sites.get(did, "")
            if site_scope is not None and sc != site_scope:
                continue
            vals = parse_vlan_values(r["access_vlan"]) | parse_vlan_values(r["native_vlan"]) | parse_vlan_values(r["allowed_vlans"])
            svi = parse_vlan_id_from_interface(r["interface_name"])
            if svi:
                svi_fix_ids.append(str(r["id"]))
                vals.add(svi)
            src = "interface_svi" if svi else "interface_vlan"
            for vid in vals:
                if not is_system_default_vlan(vid, platform=dev_plats.get(did, ""), discovery_source=src):
                    record_obs((sc, vid), src, r['last_seen'])
        if svi_fix_ids:
            conn.execute("UPDATE interfaces SET interface_type = 'svi', switchport_mode = 'l3', is_l3 = ? WHERE id = ANY(?)", (True, svi_fix_ids))
        for tbl in ("arp_table", "mac_table"):
            for r in conn.execute(f"SELECT device_id, vlan_id, last_updated FROM {tbl} WHERE vlan_id IS NOT NULL").fetchall():
                vid, did = int(r["vlan_id"]), str(r["device_id"] or "")
                sc = dev_sites.get(did, "")
                if (site_scope is None or sc == site_scope) and 1 <= vid <= 4094:
                    if not is_system_default_vlan(vid, platform=dev_plats.get(did, ""), discovery_source=tbl):
                        record_obs((sc, vid), tbl, r['last_updated'])
        cli_names: dict[tuple[str, int], str] = {}
        for r in conn.execute(
            """SELECT o.vlan_id, o.vlan_name, o.observed_at, d.platform, d.vendor,
                      COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, ''), NULLIF(d.site, ''), '') AS site_id
                 FROM cmdb_device_vlan_observations o
                 JOIN cmdb_collection_snapshots s ON s.device_id = o.device_id
                  AND s.domain = 'vlan_inventory' AND s.successful_generation > 0 AND s.successful_generation = o.generation
                 JOIN devices d ON d.id = o.device_id LEFT JOIN physical_assets pa ON pa.id = d.asset_id"""
        ).fetchall():
            vid, sc = int(r["vlan_id"]), str(r["site_id"] or "")
            if site_scope is not None and sc != site_scope:
                continue
            if is_system_default_vlan(vid, r["vlan_name"], platform=str(r["platform"] or r["vendor"] or ""), discovery_source="cli_vlan"):
                continue
            key = (sc, vid)
            record_obs(key, "cli_vlan", r["observed_at"])
            if cname := str(r["vlan_name"] or "").strip():
                cli_names.setdefault(key, cname)
        existing_map = {
            (str(r["site_id"] or ""), int(r["vlan_id"])): str(r["id"])
            for r in conn.execute("SELECT id, vlan_id, site_id FROM vlans").fetchall()
            if r["vlan_id"] is not None
        }
        to_insert: list[tuple] = []
        to_update: list[tuple] = []
        for (sc, vid), sources in observed.items():
            if site_scope is not None and sc != site_scope:
                continue
            db_site = sc or None
            src = "interface_svi" if "interface_svi" in sources else sorted(sources)[0]
            obs_at = observed_times.get((sc, vid), (None, None))[1]
            dname = cli_names.get((sc, vid)) or f"VLAN {vid}"
            if ex_id := existing_map.get((sc, vid)):
                to_update.append((db_site, dname, src, obs_at, ex_id))
            else:
                to_insert.append((f"vlan-{uuid.uuid4().hex[:12]}", vid, dname, db_site, src, obs_at, obs_at))
        if to_update:
            execute_values_batch(
                conn,
                """UPDATE vlans AS v
                      SET site_id = COALESCE(NULLIF(v.site_id, ''), u.site_id),
                          name = CASE WHEN COALESCE(v.name, '') = '' THEN u.name ELSE v.name END,
                          status = COALESCE(NULLIF(v.status, ''), 'active'),
                          discovery_source = CASE WHEN v.discovery_source = 'manual' THEN v.discovery_source ELSE u.src END,
                          first_discovered_at = COALESCE(v.first_discovered_at, u.obs_at),
                          last_discovered_at = COALESCE(u.obs_at, v.last_discovered_at),
                          discovery_run_id = ''
                     FROM (VALUES %s) AS u(site_id, name, src, obs_at, id)
                    WHERE v.id = u.id""",
                to_update,
            )
        if to_insert:
            execute_values_batch(
                conn,
                """INSERT INTO vlans (id, vlan_id, name, site_id, status, tenant_id, discovery_source,
                                      first_discovered_at, last_discovered_at, discovery_run_id)
                   VALUES %s""",
                to_insert,
                template="(%s,%s,%s,%s,'active','tenant-default',%s,%s,%s,'')",
            )
        created, updated = len(to_insert), len(to_update)
        deleted = _prune_unobserved_auto_vlans(conn, set(observed), site_scope=site_scope)
        linked = _link_prefixes_to_svis(conn, dev_sites, site_scope=site_scope)
        if created or updated or deleted or linked:
            from services.cmdb_version_service import bump_read_versions
            bump_read_versions(conn, ("vlans", "bindings", "interfaces"))
        if owns:
            conn.commit()
        return {"observed": len(observed), "created": created, "updated": updated, "deleted": deleted, "linked_prefixes": linked}
    finally:
        if owns:
            conn.close()
