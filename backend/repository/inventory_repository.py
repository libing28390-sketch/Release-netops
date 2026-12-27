from typing import Optional, List
from database.core import execute_values_batch, get_db_connection
from domain.models import Interface
from core.interface_utils import normalize_interface_name
import logging
_logger = logging.getLogger(__name__)

def _row_to_interface(row) -> Interface:
    r = dict(row)
    allowed_vlans = []
    if r.get("allowed_vlans"):
        try:
            allowed_vlans = [int(v.strip()) for v in r["allowed_vlans"].split(",") if v.strip().isdigit()]
        except Exception:
            pass
    return Interface(
        device_id=r["device_id"],
        name_raw=r["name_raw"],
        name_display=r["name_display"],
        interface_type=r["interface_type"],
        description=r.get("description", ""),
        speed=r.get("speed"),
        bandwidth=r.get("bandwidth"),
        mtu=r.get("mtu", 1500),
        mac=r.get("mac_address"),
        admin_status=r.get("admin_status", "down"),
        oper_status=r.get("oper_status", "down"),
        last_change=r.get("last_change"),
        is_l3=bool(r.get("is_l3", False)),
        vrf_id=r.get("vrf_id"),
        primary_ip=r.get("primary_ip"),
        parent_interface_id=r.get("parent_interface_id"),
        lag_id=r.get("lag_id"),
        vlan_mode=r.get("vlan_mode", "access"),
        access_vlan=r.get("access_vlan"),
        native_vlan=r.get("native_vlan"),
        allowed_vlans=allowed_vlans,
    )

def _interface_upsert_row(interface_id: str, interface: Interface) -> tuple:
    allowed_vlans_str = ",".join(str(v) for v in interface.allowed_vlans) if interface.allowed_vlans else ""
    return (
        interface_id, interface.device_id, interface.name_raw, interface.name_raw, interface.name_display,
        interface.interface_type, interface.description, interface.speed, interface.bandwidth,
        interface.mtu, interface.mac, interface.admin_status, interface.oper_status,
        bool(interface.is_l3), interface.vrf_id, interface.primary_ip,
        interface.parent_interface_id, interface.lag_id, interface.vlan_mode,
        interface.access_vlan, interface.native_vlan, allowed_vlans_str,
    )

_INTERFACE_UPSERT_SQL = """
    INSERT INTO interfaces (
        id, device_id, interface_name, name_raw, name_display, interface_type, description,
        speed, bandwidth, mtu, mac_address, admin_status, oper_status, is_l3,
        vrf_id, primary_ip, parent_interface_id, lag_id, vlan_mode,
        access_vlan, native_vlan, allowed_vlans
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT (id) DO UPDATE SET
        name_raw = EXCLUDED.name_raw,
        name_display = EXCLUDED.name_display,
        description = EXCLUDED.description,
        speed = EXCLUDED.speed,
        bandwidth = EXCLUDED.bandwidth,
        mtu = EXCLUDED.mtu,
        mac_address = EXCLUDED.mac_address,
        admin_status = EXCLUDED.admin_status,
        oper_status = EXCLUDED.oper_status,
        is_l3 = EXCLUDED.is_l3,
        vrf_id = EXCLUDED.vrf_id,
        primary_ip = EXCLUDED.primary_ip,
        parent_interface_id = EXCLUDED.parent_interface_id,
        lag_id = EXCLUDED.lag_id,
        vlan_mode = EXCLUDED.vlan_mode,
        access_vlan = EXCLUDED.access_vlan,
        native_vlan = EXCLUDED.native_vlan,
        allowed_vlans = EXCLUDED.allowed_vlans
"""

class InventoryRepository:
    def __init__(self, conn=None):
        self._conn = conn
        self._owns_conn = conn is None
    def _get_conn(self):
        if self._conn:
            return self._conn
        return get_db_connection()
    def _close_conn(self, conn):
        if self._owns_conn and conn:
            conn.close()
    def get_interface(self, interface_id: str) -> Optional[Interface]:
        """Fetch a single interface by its primary key id."""
        conn = self._get_conn()
        try:
            row = conn.execute("SELECT * FROM interfaces WHERE id = ?", (interface_id,)).fetchone()
            return _row_to_interface(row) if row else None
        except Exception as exc:
            _logger.error(f"Error fetching interface {interface_id}: {exc}", exc_info=True)
            return None
        finally:
            self._close_conn(conn)
    def count_interfaces(self, device_id: Optional[str] = None, *, scope_sql: str = "", scope_params: tuple = ()) -> int:
        conn = self._get_conn()
        try:
            clauses, params = [], []
            join_sql = " JOIN devices d ON d.id = i.device_id" if scope_sql else ""
            if device_id:
                clauses.append("i.device_id = ?"); params.append(device_id)
            if scope_sql:
                clauses.append(scope_sql); params.extend(scope_params)
            where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            row = conn.execute(f"SELECT COUNT(*) FROM interfaces i{join_sql}{where_sql}", tuple(params)).fetchone()
            return int(row[0] or 0) if row else 0
        finally:
            self._close_conn(conn)
    def list_interfaces(
        self,
        device_id: Optional[str] = None,
        *,
        scope_sql: str = "",
        scope_params: tuple = (),
        limit: Optional[int] = None,
        offset: Optional[int] = None,
    ) -> List[Interface]:
        """Fetch interfaces, optionally filtered by device_id, caller scope, and pagination."""
        conn = self._get_conn()
        try:
            clauses, params = [], []
            join_sql = " JOIN devices d ON d.id = i.device_id" if scope_sql else ""
            if device_id:
                clauses.append("i.device_id = ?"); params.append(device_id)
            if scope_sql:
                clauses.append(scope_sql); params.extend(scope_params)
            where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            order_sql = " ORDER BY i.name_display" if device_id else " ORDER BY i.device_id, i.name_display"
            page_sql = ""
            if limit is not None:
                page_sql += " LIMIT ?"; params.append(int(limit))
            if offset is not None:
                page_sql += " OFFSET ?"; params.append(int(offset))
            rows = conn.execute(f"SELECT i.* FROM interfaces i{join_sql}{where_sql}{order_sql}{page_sql}", tuple(params)).fetchall()
            return [_row_to_interface(row) for row in rows]
        except Exception as exc:
            _logger.error(f"Error listing interfaces: {exc}", exc_info=True)
            return []
        finally:
            self._close_conn(conn)
    def list_interfaces_with_ids(self, device_id: str) -> dict[str, tuple[str, Interface]]:
        """Fetch all interfaces for one device keyed by normalized interface name."""
        conn = self._get_conn()
        try:
            rows = conn.execute("SELECT * FROM interfaces WHERE device_id = ? ORDER BY id", (device_id,)).fetchall()
            result: dict[str, tuple[str, Interface]] = {}
            for row in rows:
                r = dict(row)
                raw_name = r.get("name_display") or r.get("name_raw") or r.get("interface_name") or ""
                key = normalize_interface_name(raw_name) or str(r.get("interface_name") or raw_name).strip().lower()
                if key and key not in result:
                    result[key] = (str(r["id"]), _row_to_interface(r))
            return result
        finally:
            self._close_conn(conn)
    def batch_upsert_interfaces_and_history(
        self,
        device_id: str,
        upserts: List[tuple[str, Interface]],
        history_rows: List[tuple[str, str, str, str]],
    ) -> None:
        """Persist interface upserts and status history transitions in one transaction."""
        if not upserts and not history_rows:
            return
        conn = self._get_conn()
        try:
            if upserts:
                execute_values_batch(
                    conn,
                    _INTERFACE_UPSERT_SQL,
                    [_interface_upsert_row(iid, iface) for iid, iface in upserts],
                )
            if history_rows:
                execute_values_batch(
                    conn,
                    "INSERT INTO interface_status_history (interface_id, old_status, new_status, reason) VALUES (?, ?, ?, ?)",
                    history_rows,
                )
            if self._owns_conn:
                conn.commit()
        except Exception as exc:
            _logger.error(f"Error batch synchronizing interfaces for {device_id}: {exc}", exc_info=True)
            if self._owns_conn:
                conn.rollback()
            raise
        finally:
            self._close_conn(conn)
    def save_interface(self, interface: Interface, *, existing_id: Optional[str] = None) -> None:
        """Upsert interface details into the database."""
        conn = self._get_conn()
        try:
            normalized_name = normalize_interface_name(interface.name_display or interface.name_raw)
            resolved_id = existing_id
            if not resolved_id:
                existing = conn.execute("SELECT id, interface_name FROM interfaces WHERE device_id = ? ORDER BY id", (interface.device_id,)).fetchall()
                resolved_id = next((row["id"] for row in existing if normalize_interface_name(row["interface_name"]) == normalized_name), None) if normalized_name else None
            interface_id = resolved_id or f"{interface.device_id}:{normalized_name or interface.name_display}"
            conn.execute(_INTERFACE_UPSERT_SQL, _interface_upsert_row(interface_id, interface))
            if self._owns_conn:
                conn.commit()
        except Exception as exc:
            _logger.error(f"Error saving interface {interface.device_id}:{interface.name_display}: {exc}", exc_info=True)
            if self._owns_conn:
                conn.rollback()
            raise exc
        finally:
            self._close_conn(conn)
    def save_status_history(self, interface_id: str, old_status: str, new_status: str, reason: str = "") -> None:
        """Record status transitions timeline."""
        conn = self._get_conn()
        try:
            conn.execute(
                """
                INSERT INTO interface_status_history (interface_id, old_status, new_status, reason)
                VALUES (?, ?, ?, ?)
                """,
                (interface_id, old_status, new_status, reason)
            )
            if self._owns_conn:
                conn.commit()
        except Exception as exc:
            _logger.error(f"Error saving status history for {interface_id}: {exc}", exc_info=True)
            if self._owns_conn:
                conn.rollback()
        finally:
            self._close_conn(conn)
    def save_statistics_history(self, interface_id: str, rx_bps: int, tx_bps: int,
                                 rx_util: float, tx_util: float, in_errors: int,
                                 out_errors: int, crc_errors: int, drops: int) -> None:
        """Record statistics time-series counters timeline."""
        conn = self._get_conn()
        try:
            conn.execute(
                """
                INSERT INTO interface_statistics_history (
                    interface_id, rx_bps, tx_bps, rx_utilization, tx_utilization, 
                    input_errors, output_errors, crc_errors, drops
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (interface_id, rx_bps, tx_bps, rx_util, tx_util, in_errors, out_errors, crc_errors, drops)
            )
            if self._owns_conn:
                conn.commit()
        except Exception as exc:
            _logger.error(f"Error saving statistics history for {interface_id}: {exc}", exc_info=True)
            if self._owns_conn:
                conn.rollback()
        finally:
            self._close_conn(conn)
    def save_optical_history(self, interface_id: str, rx_dbm: float, tx_dbm: float,   temperature: float, voltage: float, bias_current: float) -> None:
        """Record transceiver physical diagnostics timeline."""
        conn = self._get_conn()
        try:
            conn.execute(
                """
                INSERT INTO interface_optical_history (
                    interface_id, rx_dbm, tx_dbm, temperature, voltage, bias_current
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (interface_id, rx_dbm, tx_dbm, temperature, voltage, bias_current)
            )
            if self._owns_conn:
                conn.commit()
        except Exception as exc:
            _logger.error(f"Error saving optical history for {interface_id}: {exc}", exc_info=True)
            if self._owns_conn:
                conn.rollback()
        finally:
            self._close_conn(conn)
    def get_status_timeline(self, interface_id: str, limit: int = 50) -> List[dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute( "SELECT * FROM interface_status_history WHERE interface_id = ? ORDER BY ts DESC LIMIT ?",  (interface_id, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close_conn(conn)
    def get_statistics_timeline(self, interface_id: str, limit: int = 50) -> List[dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute( "SELECT * FROM interface_statistics_history WHERE interface_id = ? ORDER BY ts DESC LIMIT ?",  (interface_id, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close_conn(conn)
    def get_optical_timeline(self, interface_id: str, limit: int = 50) -> List[dict]:
        conn = self._get_conn()
        try:
            rows = conn.execute( "SELECT * FROM interface_optical_history WHERE interface_id = ? ORDER BY ts DESC LIMIT ?",  (interface_id, limit)).fetchall()
            return [dict(r) for r in rows]
        finally:
            self._close_conn(conn)
    def get_inventory_summary(self, *, scope_sql: str = "", scope_params: tuple = ()) -> dict:
        """Get summary stats for dashboard counters."""
        conn = self._get_conn()
        try:
            where_sql = f" WHERE {scope_sql}" if scope_sql else ""
            dev_cnt = int(conn.execute(f"SELECT COUNT(*) FROM devices d{where_sql}", scope_params).fetchone()[0] or 0)
            join_sql = " JOIN devices d ON d.id = i.device_id" if scope_sql else ""
            has_crc = conn.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'interfaces' AND column_name = 'crc_errors' LIMIT 1"
            ).fetchone() is not None
            crc_expr = "COALESCE(SUM(i.crc_errors), 0)" if has_crc else "0"
            row = conn.execute(
                f"""SELECT COUNT(*) AS intf_cnt,
                           COALESCE(SUM(CASE WHEN i.oper_status = 'up' THEN 1 ELSE 0 END), 0) AS up_cnt,
                           {crc_expr} AS err_cnt
                    FROM interfaces i{join_sql}{where_sql}""",
                scope_params,
            ).fetchone()
            intf_cnt = int((row["intf_cnt"] if hasattr(row, "keys") else row[0]) or 0)
            up_cnt = int((row["up_cnt"] if hasattr(row, "keys") else row[1]) or 0)
            err_cnt = (row["err_cnt"] if hasattr(row, "keys") else row[2]) or 0
            return {
                "devices_count": dev_cnt,
                "interfaces_count": intf_cnt,
                "interfaces_up_count": up_cnt,
                "interfaces_down_count": intf_cnt - up_cnt,
                "total_crc_errors": err_cnt,
            }
        finally:
            self._close_conn(conn)
