"""Request-local NPA inventory. Resolve only the addresses actually visited."""
from collections.abc import Callable
from contextlib import closing

from database import get_db_connection


class DiagnosisScopeError(PermissionError):
    """Never disclose whether an inaccessible device exists."""


_FIELDS = "d.id, d.hostname, d.ip_address, d.tenant_id, d.site_id, d.site, d.device_group_id"


class DiagnosisScope:
    def __init__(self, allowed: Callable[[dict], bool], tenant: str | None = None):
        self.allowed = allowed
        self.tenant = tenant
        self._addresses = {}
        self._authorized = set()
        self.remaining = 48

    def check(self, device_id):
        if str(device_id) not in self._authorized:
            raise DiagnosisScopeError()

    def _one(self, rows):
        candidates = {str(r['id']): dict(r) for r in rows}
        if not candidates:
            return None
        scoped = [r for r in candidates.values() if not self.tenant or r['tenant_id'] == self.tenant]
        if len(scoped) != 1 or not self.allowed(scoped[0]):
            raise DiagnosisScopeError()
        device = scoped[0]
        self._authorized.add(str(device['id']))
        return device

    def address(self, ip, vrf):
        key = (ip, vrf or 'default')
        if key in self._addresses:
            return self._addresses[key]
        with closing(get_db_connection()) as conn:
            rows = conn.execute(f"""
                SELECT {_FIELDS} FROM devices d JOIN (
                    SELECT id AS device_id FROM devices WHERE ip_address = ? AND ? = 'default'
                    UNION SELECT a.device_id FROM cmdb_device_interface_address_observations a
                        JOIN cmdb_collection_snapshots s ON s.device_id = a.device_id
                          AND s.domain = 'interface_inventory' AND s.successful_generation = a.generation
                        WHERE a.ip_address = CAST(? AS inet)
                          AND ((a.context_type = 'global' AND ? = 'default')
                            OR (a.context_type = 'vrf' AND a.local_context_name = ?))
                    UNION SELECT device_id FROM ip_inventory WHERE ip = ? AND COALESCE(NULLIF(vrf_name,''),'default') = ?
                    UNION SELECT ip.device_id FROM ip_addresses ip LEFT JOIN vrfs v ON v.id = ip.vrf_id
                        WHERE ip.address = ? AND COALESCE(ip.status,'active') NOT IN ('released','available')
                        AND COALESCE(NULLIF(v.vrf_name,''),'default') = ?
                ) matched ON matched.device_id = d.id
            """, (ip, key[1], ip, key[1], key[1], ip, key[1], ip, key[1])).fetchall()
        device = self._one(rows)
        self._addresses[key] = device
        return device

    def neighbor(self, ip, host, vrf):
        # LLDP identifies an L2 neighbor, not ownership of an L3 next hop.
        return self.address(ip, vrf) if ip else None

    def attachment(self, ip, vrf):
        with closing(get_db_connection()) as conn:
            rows = conn.execute(f"""
                SELECT {_FIELDS}, e.switch_port FROM network_endpoints e
                JOIN devices d ON d.id = e.switch_id
                WHERE e.ip = ? AND e.is_active = 1 AND COALESCE(NULLIF(e.vrf,''),'default') = ?
            """, (ip, vrf or 'default')).fetchall()
        return self._one(rows)

    def resolve(self, source, target, vrf):
        owner = self.address(source, vrf)
        destination = self.address(target, vrf)
        endpoint = self.attachment(target, vrf)
        origin = owner or self.attachment(source, vrf)
        if not origin:
            with closing(get_db_connection()) as conn:
                rows = conn.execute(f"""
                    SELECT DISTINCT {_FIELDS} FROM ipam_current_endpoint_observations e
                    JOIN devices d ON d.id = e.source_device_id
                    WHERE e.ip_address = CAST(? AS inet)
                      AND ((e.context_type = 'global' AND ? = 'default')
                        OR (e.context_type = 'vrf' AND e.local_context_name = ?))
                """, (source, vrf or 'default', vrf or 'default')).fetchall()
            origin = self._one(rows)
        if not origin and (not vrf or vrf == 'default'):
            with closing(get_db_connection()) as conn:
                rows = conn.execute(f"""
                    SELECT DISTINCT {_FIELDS} FROM arp_table a JOIN devices d ON d.id = a.device_id
                    WHERE a.ip_address = ?
                """, (source,)).fetchall()
            origin = self._one(rows)
        if not origin:
            raise DiagnosisScopeError()
        return origin, owner, destination, endpoint
