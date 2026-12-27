import logging, uuid
from datetime import datetime, timezone
from database import get_db_connection
from database.core import execute_values_batch
from services.oui_lookup import lookup_vendor
logger = logging.getLogger(__name__)
_TRUNK_KEYWORDS = ('po', 'port-channel', 'lag', 'eth-trunk', 'bridge-aggregation', 'bagg')

def _beijing_now_iso() -> str:
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')

def _normalize_mac(mac: str) -> str:
    return mac.replace(':', '').replace('-', '').replace('.', '').lower() if mac else ''

def _timestamp_key(value: str | None) -> float:
    raw = str(value or '').strip()
    if not raw:
        return 0.0
    try:
        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    except ValueError:
        return 0.0

def _prefer_arp_observation(current: dict | None, candidate: dict) -> bool:
    if current is None:
        return True
    return (_timestamp_key(candidate.get('last_updated')), bool(candidate.get('vlan_id'))) > ( _timestamp_key(current.get('last_updated')), bool(current.get('vlan_id')))

def _build_link_map(topology_links: list[dict], normalize_port) -> dict[tuple[str, str], tuple[str, str]]:
    link_map: dict[tuple[str, str], tuple[str, str]] = {}
    for link in topology_links:
        sd, td = link.get('source_device_id'), link.get('target_device_id')
        sp = normalize_port(link.get('source_port_normalized') or link.get('source_port') or '').lower()
        tp = normalize_port(link.get('target_port_normalized') or link.get('target_port') or '').lower()
        if sd and sp:
            link_map[(sd, sp)] = (td, tp)
        if td and tp:
            link_map[(td, tp)] = (sd, sp)
    return link_map

def _locate_from_entries(locs: list[dict], link_map: dict[tuple[str, str], tuple[str, str]], normalize_port) -> dict | None:
    if not locs:
        return None
    sw_to_loc = {e['device_id']: e for e in locs}
    access = [e for e in locs if (e['device_id'], normalize_port(e.get('interface_name') or '').lower()) not in link_map
              and not any(kw in str(e.get('interface_name') or '').lower() for kw in _TRUNK_KEYWORDS)]
    if access:
        best = max(access, key=lambda x: _timestamp_key(x.get('last_updated')))
        return {'switch_id': best['device_id'], 'port': best['interface_name'], 'vlan': str(best.get('vlan_id') or ''), 'confidence': '98% (Access Port)'}
    curr = next(iter(sw_to_loc))
    visited = {curr}
    while True:
        target = link_map.get((curr, normalize_port(sw_to_loc[curr]['interface_name']).lower()))
        if target and target[0] in sw_to_loc and target[0] not in visited:
            curr = target[0]
            visited.add(curr)
            continue
        break
    fin = sw_to_loc[curr]
    return {'switch_id': fin['device_id'], 'port': fin['interface_name'], 'vlan': str(fin.get('vlan_id') or ''), 'confidence': '70% (Trunk Port)'}

def locate_mac_address(mac: str, mac_entries: list[dict], topology_links: list[dict]) -> dict | None:
    """Recursive leaf-node localization algorithm for a MAC address."""
    from services.topology_service import normalize_interface_name
    mac_norm = _normalize_mac(mac)
    if not mac_norm:
        return None
    locs = [e for e in mac_entries if _normalize_mac(e.get('mac_address', '')) == mac_norm]
    return _locate_from_entries(locs, _build_link_map(topology_links, normalize_interface_name), normalize_interface_name)

def track_and_locate_endpoints():
    """Compute leaf locations from ARP/MAC/topology tables and batch-persist endpoints & drift history."""
    from services.topology_service import normalize_interface_name
    logger.info("[Endpoint Tracker] Starting track_and_locate_endpoints execution...")
    conn = get_db_connection()
    try:
        arp_by_ip: dict[str, dict] = {}
        for row in conn.execute("SELECT device_id, ip_address, mac_address, interface_name, vlan_id, last_updated FROM arp_table").fetchall():
            obs = dict(row)
            ip = str(obs.get('ip_address') or '').strip()
            if ip and _prefer_arp_observation(arp_by_ip.get(ip), obs):
                arp_by_ip[ip] = obs
        if not arp_by_ip:
            logger.info("[Endpoint Tracker] No ARP entries found in arp_table. Skipping execution.")
            return
        mac_by_norm: dict[str, list[dict]] = {}
        for row in conn.execute("SELECT device_id, mac_address, interface_name, vlan_id, entry_type, last_updated FROM mac_table").fetchall():
            entry = dict(row)
            mn = _normalize_mac(entry.get('mac_address', ''))
            if mn:
                mac_by_norm.setdefault(mn, []).append(entry)
        links = [dict(r) for r in conn.execute(
            "SELECT source_device_id, source_port, source_port_normalized, target_device_id, target_port, target_port_normalized FROM topology_links"
        ).fetchall()]
        link_map = _build_link_map(links, normalize_interface_name)
        device_map = {r['id']: dict(r) for r in conn.execute(
            "SELECT d.id, d.hostname, d.site, d.site_id, COALESCE(s.site_name, s.site_code) AS site_name "
            "FROM devices d LEFT JOIN sites s ON s.id = COALESCE(NULLIF(d.site_id, ''), NULLIF(d.site, ''))"
        ).fetchall()}
        existing_by_ip = {r['ip']: dict(r) for r in conn.execute(  "SELECT ip, first_seen, switch_id, switch_port, vlan FROM network_endpoints" ).fetchall()}
        last_seen, drift_rows, endpoint_rows = _beijing_now_iso(), [], []
        for arp in arp_by_ip.values():
            ip, mac_norm = arp['ip_address'], _normalize_mac(arp['mac_address'])
            if not mac_norm or ip in ('0.0.0.0', '255.255.255.255'):
                continue
            loc = _locate_from_entries(mac_by_norm.get(mac_norm, []), link_map, normalize_interface_name)
            sw_id = loc['switch_id'] if loc else arp['device_id']
            port = loc['port'] if loc else (arp['interface_name'] or 'unknown')
            vlan = loc['vlan'] if loc else str(arp.get('vlan_id') or '')
            conf = loc['confidence'] if loc else '80% (based on ARP learning source)'
            dev = device_map.get(sw_id, {})
            site = dev.get('site_name') or dev.get('site') or dev.get('hostname') or '未分配站点'
            ex = existing_by_ip.get(ip)
            first_seen = (ex.get('first_seen') or last_seen) if ex else last_seen
            if ex and (str(ex['switch_id'] or '') != str(sw_id or '') or str(ex['switch_port'] or '') != str(port or '') or str(ex['vlan'] or '') != vlan):
                drift_rows.append((str(uuid.uuid4()), ip, mac_norm, ex['switch_id'], ex['switch_port'], ex['vlan'], sw_id, port, vlan, 'drift', last_seen))
            endpoint_rows.append((
                f"{ip}_{mac_norm}", ip, mac_norm, dev.get('hostname') or '', lookup_vendor(mac_norm), '', 'host',
                sw_id, port, vlan, '', site, 'arp', conf, first_seen, last_seen, 1,
            ))
        if endpoint_rows:
            conn.execute("UPDATE network_endpoints SET is_active = 0")
            if drift_rows:
                execute_values_batch(
                    conn,
                    "INSERT INTO endpoint_history (id, ip, mac, old_switch_id, old_switch_port, old_vlan, "
                    "new_switch_id, new_switch_port, new_vlan, drift_type, detected_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    drift_rows,
                )
            execute_values_batch(
                conn,
                "INSERT INTO network_endpoints (id, ip, mac, hostname, vendor, os_type, asset_type, switch_id, switch_port, "
                "vlan, vrf, site, source_type, confidence, first_seen, last_seen, is_active) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(ip) DO UPDATE SET mac = excluded.mac, hostname = excluded.hostname, vendor = excluded.vendor, "
                "switch_id = excluded.switch_id, switch_port = excluded.switch_port, vlan = excluded.vlan, "
                "site = excluded.site, confidence = excluded.confidence, last_seen = excluded.last_seen, is_active = 1",
                endpoint_rows,
            )
            conn.commit()
            logger.info("[Endpoint Tracker] Successfully localized %d endpoints.", len(endpoint_rows))
    except Exception as exc:
        try:
            conn.rollback()
        except Exception:
            pass
        logger.exception("[Endpoint Tracker] Error in track_and_locate_endpoints: %s", exc)
    finally:
        conn.close()
