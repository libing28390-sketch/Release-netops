"""Five-dimension holographic device panorama aggregator for IP Locator & IPAM."""
from __future__ import annotations
import json
import math
import re
from typing import Any, Mapping
from core.interface_utils import normalize_interface_name
import database
from database import get_db_connection

def _format_mac_dash(value: Any) -> str:
    compact = re.sub(r"[^0-9a-fA-F]", "", str(value or "")).lower()
    return f"{compact[0:4]}-{compact[4:8]}-{compact[8:12]}" if len(compact) == 12 else str(value or "").strip()

def _row_dict(row: Any) -> dict[str, Any]:
    return row if isinstance(row, dict) else (dict(row) if isinstance(row, Mapping) or hasattr(row, "keys") else {})

def _safe_query(db: Any, sql: str, params: tuple[Any, ...]) -> list[dict[str, Any]]:
    sp_active = False
    if getattr(database, "_USE_PG", False) and not getattr(db, "autocommit", False):
        try:
            db.execute("SAVEPOINT _nexora_pano_sq")
            sp_active = True
        except Exception:
            sp_active = False
    try:
        rows = db.execute(sql, params).fetchall()
        if sp_active:
            db.execute("RELEASE SAVEPOINT _nexora_pano_sq")
        return [_row_dict(r) for r in rows]
    except Exception:
        if sp_active:
            try:
                db.execute("ROLLBACK TO SAVEPOINT _nexora_pano_sq")
                db.execute("RELEASE SAVEPOINT _nexora_pano_sq")
            except Exception:
                pass
        return []

def resolve_vxlan_vtep_leaf( conn: Any, vtep_ip: str, *, authorized_device_ids: set[str] | None = None,) -> dict[str, Any] | None:
    """Resolve a remote EVPN VXLAN VTEP Loopback IP to its owning Leaf switch."""
    from services.ipam_radix_index_service import get_ipam_radix_index
    hits = get_ipam_radix_index(conn).lookup_exact(vtep_ip, authorized_device_ids=authorized_device_ids)
    if not hits:
        return None
    leaf = hits[0]
    return {
        "device_id": leaf.device_id, "hostname": leaf.hostname,
        "canonical_mgmt_ip": leaf.canonical_mgmt_ip, "vtep_interface": leaf.interface_name,
        "vtep_ip": leaf.ip, "vrf": leaf.vrf_name,
    }

def penetrate_vip_real_servers(conn: Any, vip_ip: str, *, tenant_id: str = "") -> list[dict[str, Any]]:
    """Extract backend Real Server IPs registered behind a DNAT / SLB / F5 VIP."""
    rows = _safe_query( conn,  "SELECT id, address, vip_type, device_id, real_servers, tenant_id FROM ipam_vips WHERE TRIM(address) = ?",  (str(vip_ip or "").strip(),),)
    servers: list[dict[str, Any]] = []
    for item in rows:
        if tenant_id and item.get("tenant_id") and str(item["tenant_id"]) != tenant_id:
            continue
        raw_rs = item.get("real_servers")
        if isinstance(raw_rs, str) and raw_rs.strip():
            try:
                parsed_rs = json.loads(raw_rs)
            except ValueError:
                parsed_rs = [s.strip() for s in raw_rs.split(",") if s.strip()]
        else:
            parsed_rs = raw_rs if isinstance(raw_rs, list) else []
        vip_type = str(item.get("vip_type") or "slb")
        for entry in parsed_rs or []:
            if isinstance(entry, str):
                servers.append({"real_ip": entry.strip(), "vip_type": vip_type})
            elif isinstance(entry, Mapping):
                ip_val = str(entry.get("ip") or entry.get("address") or entry.get("real_ip") or "").strip()
                if ip_val:
                    servers.append({
                        "real_ip": ip_val, "port": entry.get("port"), "weight": entry.get("weight"),
                        "status": str(entry.get("status") or "unknown"), "vip_type": vip_type,
                    })
    return servers

def get_device_holographic_panorama(
    device_id: str,
    *,
    highlight_port: str = "",
    arp_mac_filter: str = "",
    limit: int = 50,
    arp_page: int = 1,
    arp_page_size: int = 10,
    mac_page: int = 1,
    mac_page_size: int = 10,
    conn: Any = None,
) -> dict[str, Any] | None:
    """Build the 5-dimension holographic panorama for one managed network device."""
    owns_conn = conn is None
    db = conn if conn is not None else get_db_connection()
    arp_ps = min(max(1, int(arp_page_size or limit or 10)), 100)
    mac_ps = min(max(1, int(mac_page_size or limit or 10)), 100)
    arp_p, mac_p = max(1, int(arp_page or 1)), max(1, int(mac_page or 1))
    try:
        dev_row = db.execute(
            """SELECT d.id, d.hostname, d.ip_address, d.status, d.role, d.vendor, d.platform,
                      d.model, d.os_version, d.uptime, d.site_id, d.site, d.tenant_id,
                      COALESCE(NULLIF(BTRIM(d.vsys_id), ''), 'default') AS vsys_id,
                      COALESCE(d.ha_cluster_id, '') AS ha_cluster_id,
                      COALESCE(NULLIF(BTRIM(d.ha_role), ''), 'STANDALONE') AS ha_role,
                      COALESCE(d.base_mac, '') AS base_mac,
                      COALESCE(pa.serial_number, '') AS serial_number,
                      COALESCE(NULLIF(BTRIM(s.site_name), ''), NULLIF(BTRIM(s.site_code), ''), NULLIF(BTRIM(d.site), ''), '') AS site_display_name
                 FROM devices d
                 LEFT JOIN physical_assets pa ON pa.id = d.asset_id
                 LEFT JOIN sites s ON s.id = COALESCE(NULLIF(BTRIM(pa.site_id), ''), NULLIF(BTRIM(d.site_id), ''))
                WHERE d.id = ?""",
            (device_id,),
        ).fetchone()
        if not dev_row:
            return None
        dev = _row_dict(dev_row)
        site_display = str(dev.get("site_display_name") or dev.get("site_id") or "")
        asset_identity = {
            "device_id": str(dev["id"]),
            "entity_uid": f"{dev.get('serial_number') or dev['id']}:{dev.get('vsys_id') or 'default'}",
            "hostname": str(dev.get("hostname") or dev["id"]),
            "canonical_mgmt_ip": str(dev.get("ip_address") or ""),
            "status": str(dev.get("status") or "unknown"),
            "role": str(dev.get("role") or ""), "vendor": str(dev.get("vendor") or ""),
            "platform": str(dev.get("platform") or ""), "model": str(dev.get("model") or ""),
            "os_version": str(dev.get("os_version") or ""), "serial_number": str(dev.get("serial_number") or ""),
            "vsys_id": str(dev.get("vsys_id") or "default"), "ha_cluster_id": str(dev.get("ha_cluster_id") or ""),
            "ha_role": str(dev.get("ha_role") or "STANDALONE"),
            "base_mac": _format_mac_dash(dev.get("base_mac") or ""),
            "uptime": re.sub(r"\.\d+$", "", str(dev.get("uptime") or "").strip()),
            "site_id": str(dev.get("site_id") or ""), "site_name": site_display, "physical_location": site_display,
        }
        l3_interfaces: list[dict[str, Any]] = []
        seen_l3: set[tuple[str, str, str]] = set()
        for r in _safe_query(
            db,
            """SELECT a.interface_name, host(a.ip_address) AS ip_address, a.ip_prefix_length,
                      a.context_type, a.local_context_key, o.interface_type, o.admin_status,
                      o.oper_status, o.description, o.encap_vlan_id, o.duplex
                 FROM cmdb_device_interface_address_observations a
                 JOIN cmdb_collection_snapshots s ON s.device_id = a.device_id
                  AND s.domain = 'interface_inventory' AND s.successful_generation = a.generation
                 LEFT JOIN cmdb_device_interface_observations o ON o.device_id = a.device_id
                  AND o.generation = a.generation AND o.normalized_interface_name = a.normalized_interface_name
                WHERE a.device_id = ? ORDER BY a.interface_name, a.ip_address""",
            (device_id,),
        ):
            vrf = str(r.get("local_context_key") or "default") if str(r.get("context_type") or "").lower() == "vrf" else "default"
            key = (normalize_interface_name(str(r.get("interface_name") or "")).lower(), str(r.get("ip_address") or ""), vrf.lower())
            if key not in seen_l3:
                seen_l3.add(key)
                l3_interfaces.append({
                    "interface_name": str(r.get("interface_name") or ""), "ip_address": str(r.get("ip_address") or ""),
                    "prefix_length": r.get("ip_prefix_length"), "vrf": vrf,
                    "interface_type": str(r.get("interface_type") or ""),
                    "admin_status": str(r.get("admin_status") or "unknown"), "oper_status": str(r.get("oper_status") or "unknown"),
                    "encap_vlan_id": r.get("encap_vlan_id"), "duplex": str(r.get("duplex") or ""),
                    "description": str(r.get("description") or ""), "source": "cmdb_snapshot",
                })
        target_port_diagnostics: dict[str, Any] | None = None
        norm_hl = normalize_interface_name(highlight_port).lower() if highlight_port else ""
        for r in _safe_query(
            db,
            """SELECT i.interface_name,
                      COALESCE(NULLIF(BTRIM(i.primary_ip), ''), NULLIF(BTRIM(i.ip_address), '')) AS ip_address,
                      i.ip_prefix_length, i.interface_type, i.speed, i.duplex, i.encap_vlan_id,
                      i.description, i.switchport_mode, i.access_vlan, i.channel_group,
                      COALESCE(i.certified_admin_status, i.admin_status, 'unknown') AS admin_status,
                      COALESCE(i.certified_oper_status, i.oper_status, 'unknown') AS oper_status,
                      COALESCE(v.vrf_name, 'default') AS vrf_name
                 FROM interfaces i LEFT JOIN vrfs v ON v.id = i.vrf_id
                WHERE i.device_id = ? ORDER BY i.interface_name""",
            (device_id,),
        ):
            if_name = str(r.get("interface_name") or "")
            norm_name = normalize_interface_name(if_name).lower()
            if norm_hl and norm_name == norm_hl:
                target_port_diagnostics = {
                    "interface_name": if_name, "interface_type": str(r.get("interface_type") or ""),
                    "admin_status": str(r.get("admin_status") or "unknown"), "oper_status": str(r.get("oper_status") or "unknown"),
                    "speed_bps": r.get("speed"), "duplex": str(r.get("duplex") or ""),
                    "switchport_mode": str(r.get("switchport_mode") or ""), "access_vlan": r.get("access_vlan"),
                    "encap_vlan_id": r.get("encap_vlan_id"), "channel_group": r.get("channel_group"),
                    "description": str(r.get("description") or ""),
                }
            ip_val = str(r.get("ip_address") or "").strip()
            if ip_val:
                vrf = str(r.get("vrf_name") or "default")
                key = (norm_name, ip_val, vrf.lower())
                if key not in seen_l3:
                    seen_l3.add(key)
                    l3_interfaces.append({
                        "interface_name": if_name, "ip_address": ip_val, "prefix_length": r.get("ip_prefix_length"),
                        "vrf": vrf, "interface_type": str(r.get("interface_type") or ""),
                        "admin_status": str(r.get("admin_status") or "unknown"), "oper_status": str(r.get("oper_status") or "unknown"),
                        "encap_vlan_id": r.get("encap_vlan_id"), "duplex": str(r.get("duplex") or ""),
                        "description": str(r.get("description") or ""), "source": "interfaces",
                    })
        q = str(arp_mac_filter or "").strip().lower()
        q_compact = re.sub(r"[^0-9a-f]", "", q)
        def _escape_like(val: str) -> str:
            return val.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        def _search_clause(ip_expr: str, mac_expr: str, iface_expr: str, vlan_expr: str) -> tuple[str, list[Any]]:
            if not q:
                return "", []
            pat = f"%{_escape_like(q)}%"
            clauses = [
                f"LOWER(COALESCE({ip_expr}, '')) LIKE ? ESCAPE '\\'",
                f"LOWER(COALESCE({mac_expr}, '')) LIKE ? ESCAPE '\\'",
                f"LOWER(COALESCE({iface_expr}, '')) LIKE ? ESCAPE '\\'",
                f"LOWER(COALESCE({vlan_expr}, '')) LIKE ? ESCAPE '\\'",
            ]
            params_q: list[Any] = [pat, pat, pat, pat]
            if len(q_compact) >= 4:
                cpat = f"%{q_compact}%"
                clauses.append(f"regexp_replace(LOWER(COALESCE({mac_expr}, '')), '[^0-9a-f]', '', 'g') LIKE ?")
                params_q.append(cpat)
            return f" AND ({' OR '.join(clauses)})", params_q
        mac_q_fdb, mac_p_fdb = _search_clause("''", "o.mac_address", "o.interface_name", "NULLIF(CAST(o.vlan_key AS text), '0')")
        mac_q_tbl, mac_p_tbl = _search_clause("''", "mac_address", "interface_name", "NULLIF(CAST(vlan_id AS text), '0')")
        mac_dedup_cte = f"""WITH combined_mac AS (
                SELECT 0 AS src_prio, o.mac_address, o.interface_name,
                       COALESCE(CAST(o.vlan_key AS text), '') AS vlan_val,
                       COALESCE(o.entry_type, 'dynamic') AS entry_type,
                       CAST(o.observed_at AS text) AS ts_val,
                       regexp_replace(LOWER(COALESCE(o.mac_address, '')), '[^0-9a-f]', '', 'g') AS mac_key,
                       LOWER(BTRIM(COALESCE(NULLIF(o.normalized_interface_name, ''), o.interface_name, ''))) AS if_key
                  FROM ipam_current_fdb_observations o
                  JOIN ipam_endpoint_collection_states s ON s.device_id = o.source_device_id
                   AND s.observation_source = 'fdb' AND s.context_source = o.context_source
                   AND s.context_type = o.context_type AND s.local_context_key = o.local_context_key
                   AND s.last_success_generation = o.generation
                 WHERE o.source_device_id = ?{mac_q_fdb}
                UNION ALL
                SELECT 1 AS src_prio, mac_address, interface_name,
                       COALESCE(CAST(vlan_id AS text), '') AS vlan_val,
                       COALESCE(entry_type, 'dynamic') AS entry_type,
                       CAST(last_updated AS text) AS ts_val,
                       regexp_replace(LOWER(COALESCE(mac_address, '')), '[^0-9a-f]', '', 'g') AS mac_key,
                       LOWER(BTRIM(COALESCE(interface_name, ''))) AS if_key
                  FROM mac_table
                 WHERE device_id = ?{mac_q_tbl}
            ), dedup_mac AS (
                SELECT DISTINCT ON (mac_key, if_key, vlan_val)
                       mac_address, interface_name, vlan_val, entry_type, ts_val
                  FROM combined_mac
                 ORDER BY mac_key, if_key, vlan_val, src_prio ASC, ts_val DESC
            )"""
        mac_base_params = (device_id, *mac_p_fdb, device_id, *mac_p_tbl)
        mac_count_rows = _safe_query(db, f"{mac_dedup_cte} SELECT COUNT(*) AS total FROM dedup_mac", mac_base_params)
        mac_total = int(mac_count_rows[0].get("total") or 0) if mac_count_rows else 0
        mac_pages = max(1, math.ceil(mac_total / mac_ps))
        mac_p = min(mac_p, mac_pages)
        mac_page_rows = _safe_query(
            db,
            f"{mac_dedup_cte} SELECT mac_address, interface_name, vlan_val, entry_type, ts_val "
            f"FROM dedup_mac ORDER BY ts_val DESC, mac_address ASC LIMIT ? OFFSET ?",
            (*mac_base_params, mac_ps, (mac_p - 1) * mac_ps),
        ) if mac_total > 0 else []
        mac_items = [
            {
                "mac": _format_mac_dash(r.get("mac_address") or ""),
                "interface": str(r.get("interface_name") or ""),
                "vlan": "" if str(r.get("vlan_val") or "") == "0" else str(r.get("vlan_val") or ""),
                "type": str(r.get("entry_type") or "dynamic"),
                "last_updated": str(r.get("ts_val") or ""),
            }
            for r in mac_page_rows
        ]
        arp_q_sql, arp_p_sql = _search_clause("host(o.ip_address)", "o.mac_address", "o.interface_name", "NULLIF(CAST(o.vlan_key AS text), '0')")
        arp_dedup_cte = f"""WITH dedup_arp AS (
                SELECT DISTINCT ON (host(o.ip_address), regexp_replace(LOWER(COALESCE(o.mac_address, '')), '[^0-9a-f]', '', 'g'), LOWER(BTRIM(COALESCE(NULLIF(o.normalized_interface_name, ''), o.interface_name, ''))))
                       host(o.ip_address) AS ip_address, o.mac_address, o.interface_name,
                       COALESCE(CAST(o.vlan_key AS text), '') AS vlan_val,
                       CAST(o.observed_at AS text) AS observed_at,
                       o.ip_address AS ip_inet
                  FROM ipam_current_endpoint_observations o
                  JOIN ipam_endpoint_collection_states s ON s.device_id = o.source_device_id
                   AND s.observation_source = o.observation_source AND s.context_source = o.context_source
                   AND s.context_type = o.context_type AND s.local_context_key = o.local_context_key
                   AND s.last_success_generation = o.generation
                 WHERE o.source_device_id = ? AND o.observation_source = 'arp'{arp_q_sql}
                 ORDER BY host(o.ip_address), regexp_replace(LOWER(COALESCE(o.mac_address, '')), '[^0-9a-f]', '', 'g'), LOWER(BTRIM(COALESCE(NULLIF(o.normalized_interface_name, ''), o.interface_name, ''))), o.observed_at DESC
            )"""
        arp_base_params = (device_id, *arp_p_sql)
        arp_count_rows = _safe_query(db, f"{arp_dedup_cte} SELECT COUNT(*) AS total FROM dedup_arp", arp_base_params)
        arp_total = int(arp_count_rows[0].get("total") or 0) if arp_count_rows else 0
        arp_pages = max(1, math.ceil(arp_total / arp_ps))
        arp_p = min(arp_p, arp_pages)
        arp_page_rows = _safe_query(
            db,
            f"{arp_dedup_cte} SELECT ip_address, mac_address, interface_name, vlan_val, observed_at "
            f"FROM dedup_arp ORDER BY observed_at DESC, ip_inet ASC LIMIT ? OFFSET ?",
            (*arp_base_params, arp_ps, (arp_p - 1) * arp_ps),
        ) if arp_total > 0 else []
        arp_items = [
            {
                "ip": str(r.get("ip_address") or ""),
                "mac": _format_mac_dash(r.get("mac_address") or ""),
                "interface": str(r.get("interface_name") or ""),
                "vlan": "" if str(r.get("vlan_val") or "") == "0" else str(r.get("vlan_val") or ""),
                "observed_at": str(r.get("observed_at") or ""),
            }
            for r in arp_page_rows
        ]
        topology_neighbors = []
        for r in _safe_query(
            db,
            """SELECT source_device_id, source_hostname, source_port, target_device_id,
                      target_hostname, target_port, discovery_source, status, last_seen
                 FROM topology_links
                WHERE (source_device_id = ? OR target_device_id = ?)
                  AND COALESCE(status, 'up') NOT IN ('down', 'stale', 'inactive', 'deleted')
                ORDER BY last_seen DESC LIMIT 100""",
            (device_id, device_id),
        ):
            is_src = str(r.get("source_device_id") or "") == device_id
            lp, pd, ph, pp = (
                ("source_port", "target_device_id", "target_hostname", "target_port")
                if is_src else ("target_port", "source_device_id", "source_hostname", "source_port")
            )
            topology_neighbors.append({
                "local_port": str(r.get(lp) or ""), "peer_device_id": str(r.get(pd) or ""),
                "peer_hostname": str(r.get(ph) or r.get(pd) or ""), "peer_port": str(r.get(pp) or ""),
                "protocol": str(r.get("discovery_source") or "lldp"), "last_seen": str(r.get("last_seen") or ""),
            })
        return {
            "asset_identity": asset_identity,
            "l3_interfaces": l3_interfaces,
            "target_port_diagnostics": target_port_diagnostics,
            "arp_mac_preview": {
                "arp": arp_items, "arp_total": arp_total,
                "arp_page": arp_p, "arp_page_size": arp_ps, "arp_total_pages": arp_pages,
                "mac": mac_items, "mac_total": mac_total,
                "mac_page": mac_p, "mac_page_size": mac_ps, "mac_total_pages": mac_pages,
                "limit": arp_ps,
            },
            "topology_neighbors": topology_neighbors,
        }
    finally:
        if owns_conn:
            db.close()
