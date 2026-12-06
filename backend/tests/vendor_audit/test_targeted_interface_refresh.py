"""Targeted online interface refresh must not load unrelated devices."""
from database import get_db_connection
from services import interface_collection_service as service
from services import vlan_discovery_service


def test_targeted_interface_refresh_filters_in_database(isolated_db, monkeypatch):
    with get_db_connection() as conn:
        for device_id, status in (("target-a", "online"), ("target-b", "online"), ("target-offline", "offline")):
            conn.execute("INSERT INTO devices (id, hostname, status) VALUES (?, ?, ?)",
                         (device_id, device_id, status))
        conn.commit()
    examined = []
    collected = []

    def select(rows):
        examined.append([r["id"] for r in rows])
        return [r["id"] for r in rows]

    def collect(device_id):
        collected.append(device_id)
        return {"device_id": device_id, "success": True}

    monkeypatch.setattr(service, "_select_interface_collection_devices", select)
    monkeypatch.setattr(service, "collect_interface_status_target", collect)
    monkeypatch.setattr(vlan_discovery_service, "sync_observed_vlans", lambda: {})
    result = service.collect_interface_status_for_online_devices({"target-a", "target-offline", "missing"})
    assert examined == [["target-a"]]
    assert collected == ["target-a"]
    assert result["devices"] == result["succeeded"] == 1
    assert result["skipped_by_policy"] == 0

    result = service.collect_interface_status_for_online_devices(set())
    assert examined[-1] == []
    assert result["devices"] == result["succeeded"] == 0
    assert collected == ["target-a"]
