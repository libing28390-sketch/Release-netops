from typing import List, Optional
from core.interface_utils import normalize_interface_name
from repository.inventory_repository import InventoryRepository
from domain.models import Interface
import logging
_logger = logging.getLogger(__name__)

class InventorySynchronizer:
    def __init__(self, repo: Optional[InventoryRepository] = None):
        self.repo = repo or InventoryRepository()
    def sync_interfaces(self, device_id: str, parsed_interfaces: List[Interface]) -> dict:
        """
        Synchronize a list of discovered interfaces for a device in one read + batch write.
        Detects deltas, records status changes/flaps in status timeline,
        and updates current interface asset properties.
        """
        added = 0
        updated = 0
        flapped = 0
        existing_map = self.repo.list_interfaces_with_ids(device_id)
        upserts: List[tuple[str, Interface]] = []
        history_rows: List[tuple[str, str, str, str]] = []
        for interface in parsed_interfaces:
            normalized_name = normalize_interface_name(interface.name_display or interface.name_raw)
            lookup_key = normalized_name or str(interface.name_display or interface.name_raw or "").strip().lower()
            existing_entry = existing_map.get(lookup_key)
            if existing_entry is None:
                interface_id = f"{device_id}:{normalized_name or interface.name_display}"
                upserts.append((interface_id, interface))
                history_rows.append((interface_id, "None", interface.oper_status, "Interface discovered"))
                existing_map[lookup_key] = (interface_id, interface)
                added += 1
            else:
                interface_id, old_interface = existing_entry
                has_changes = (
                    old_interface.admin_status != interface.admin_status or
                    old_interface.oper_status != interface.oper_status or
                    old_interface.description != interface.description or
                    old_interface.speed != interface.speed or
                    old_interface.mac != interface.mac or
                    old_interface.primary_ip != interface.primary_ip or
                    old_interface.vlan_mode != interface.vlan_mode or
                    old_interface.access_vlan != interface.access_vlan or
                    old_interface.native_vlan != interface.native_vlan or
                    set(old_interface.allowed_vlans) != set(interface.allowed_vlans)
                )
                if old_interface.oper_status != interface.oper_status:
                    history_rows.append((
                        interface_id,
                        old_interface.oper_status,
                        interface.oper_status,
                        "Operational state transition during synchronization resync",
                    ))
                    flapped += 1
                if has_changes:
                    upserts.append((interface_id, interface))
                    existing_map[lookup_key] = (interface_id, interface)
                    updated += 1
        if upserts or history_rows:
            self.repo.batch_upsert_interfaces_and_history(device_id, upserts, history_rows)
        return {"device_id": device_id, "interfaces_added": added, "interfaces_updated": updated, "interfaces_flapped": flapped}
    def record_interface_telemetry(self, interface_id: str,
                                   rx_bps: int, tx_bps: int,
                                   rx_util: float, tx_util: float,
                                   in_errors: int, out_errors: int,
                                   crc_errors: int, drops: int) -> None:
        """Record a time-series telemetry snapshot into the statistics timeline."""
        try:
            self.repo.save_statistics_history(
                interface_id=interface_id,
                rx_bps=rx_bps,
                tx_bps=tx_bps,
                rx_util=rx_util,
                tx_util=tx_util,
                in_errors=in_errors,
                out_errors=out_errors,
                crc_errors=crc_errors,
                drops=drops
            )
        except Exception as exc:
            _logger.error(f"Failed to record statistics telemetry for {interface_id}: {exc}", exc_info=True)
    def record_optical_diagnostics(self, interface_id: str,   rx_dbm: float, tx_dbm: float,   temperature: float, voltage: float,   bias_current: float) -> None:
        """Record transceiver metrics into the optical timeline."""
        try:
            self.repo.save_optical_history( interface_id=interface_id,  rx_dbm=rx_dbm,  tx_dbm=tx_dbm,  temperature=temperature,  voltage=voltage,  bias_current=bias_current)
        except Exception as exc:
            _logger.error(f"Failed to record optical diagnostics for {interface_id}: {exc}", exc_info=True)
