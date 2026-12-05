from __future__ import annotations

from datetime import datetime, timezone
from ipaddress import IPv4Address

import pytest

from core.interface_utils import normalize_interface_name
from database import get_db_connection
from services.ipam_current_endpoint_observation_service import (
    begin_current_endpoint_collection,
    finish_current_endpoint_collection,
    get_current_endpoint_collection_states,
    list_current_endpoint_observations,
)
from services.ipam_current_fdb_observation_service import (
    begin_current_fdb_collection,
    finish_current_fdb_collection,
    get_current_fdb_collection_states,
    list_current_fdb_observations,
)


_ROW_COUNT = 1000
_CONTEXT = {
    "context_source": "cli",
    "context_type": "global",
    "local_context_key": "default",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _insert_device(device_id: str) -> None:
    with get_db_connection() as conn:
        conn.execute(
            """INSERT INTO devices
                   (id, hostname, ip_address, platform, status, site_id, tenant_id)
               VALUES (?, ?, '192.0.2.44', 'cisco_ios', 'online', 'site-f12-dynamic', 'tenant-default')""",
            (device_id, device_id),
        )
        conn.commit()


def _arp_observation(index: int) -> dict[str, object]:
    address = IPv4Address(int(IPv4Address("198.18.0.0")) + index)
    return {
        "ip_address": str(address),
        "mac_address": f"02aabb{index + 1:06x}",
        "interface_name": f"Ethernet1/0/{index + 1}",
        "vlan_key": index % 4094 + 1,
        **_CONTEXT,
    }


def _fdb_observation(index: int) -> dict[str, object]:
    return {
        "mac_address": f"02aabb{index + 1:06x}",
        "interface_name": f"Ethernet1/0/{index + 1}",
        "vlan_key": index % 4094 + 1,
        "entry_type": "dynamic",
    }


def _identity(source: str, row: dict[str, object]) -> tuple[object, ...]:
    mac = str(row.get("mac_address") or row.get("mac") or "").replace(":", "").lower()
    interface = normalize_interface_name(
        str(row.get("interface_name") or row.get("interface") or "")
    )
    vlan = row.get("vlan_id", row.get("vlan_key"))
    if source == "arp":
        return (str(row.get("ip_address") or ""), mac, interface, vlan)
    return (mac, interface, vlan)


@pytest.mark.parametrize("observation_source", ["arp", "fdb"])
def test_f12_dynamic_snapshot_diff_updates_one_sided_1000_row_sets_and_keeps_last_success(
    isolated_db, observation_source: str,
) -> None:
    device_id = f"f12-dynamic-{observation_source}-device"
    _insert_device(device_id)

    if observation_source == "arp":
        begin_collection = begin_current_endpoint_collection
        finish_collection = finish_current_endpoint_collection
        list_observations = list_current_endpoint_observations
        get_states = lambda conn: get_current_endpoint_collection_states(
            conn, device_id=device_id, observation_source="arp",
        )
        scope = {"observation_source": "arp", **_CONTEXT}
        observations_for = _arp_observation
    else:
        begin_collection = begin_current_fdb_collection
        finish_collection = finish_current_fdb_collection
        list_observations = list_current_fdb_observations
        get_states = lambda conn: get_current_fdb_collection_states(conn, device_id=device_id)
        scope = dict(_CONTEXT)
        observations_for = _fdb_observation

    first_snapshot = [observations_for(index) for index in range(_ROW_COUNT)]
    removed_fact = first_snapshot[-1]
    added_fact = observations_for(_ROW_COUNT)
    second_snapshot = [*first_snapshot[:-1], added_fact]
    expected_first_identities = {
        _identity(observation_source, fact) for fact in first_snapshot
    }
    expected_second_identities = {
        _identity(observation_source, fact) for fact in second_snapshot
    }

    with get_db_connection() as conn:
        attempted_at = _now()
        generation_1 = begin_collection(
            conn,
            device_id=device_id,
            **scope,
            attempted_at=attempted_at,
            run_id=f"{observation_source}-dynamic-1",
        )
        conn.commit()
        assert generation_1 == 1

        assert finish_collection(
            conn,
            device_id=device_id,
            **scope,
            generation=generation_1,
            status="complete",
            attempted_at=attempted_at,
            completed_at=_now(),
            observations=first_snapshot,
            run_id=f"{observation_source}-dynamic-1",
        ) == _ROW_COUNT
        conn.commit()

        rows_after_first_snapshot = list_observations(conn, device_id=device_id)
        assert len(rows_after_first_snapshot) == _ROW_COUNT
        assert {
            _identity(observation_source, row) for row in rows_after_first_snapshot
        } == expected_first_identities
        assert {row["generation"] for row in rows_after_first_snapshot} == {generation_1}
        state = get_states(conn)[0]
        assert state["last_success_generation"] == generation_1
        assert state["current_row_count"] == _ROW_COUNT
        if observation_source == "fdb":
            assert {row["entry_type"] for row in rows_after_first_snapshot} == {"dynamic"}

        attempted_at = _now()
        generation_2 = begin_collection(
            conn,
            device_id=device_id,
            **scope,
            attempted_at=attempted_at,
            run_id=f"{observation_source}-dynamic-2",
        )
        conn.commit()
        assert generation_2 == 2

        assert finish_collection(
            conn,
            device_id=device_id,
            **scope,
            generation=generation_2,
            status="complete",
            attempted_at=attempted_at,
            completed_at=_now(),
            observations=second_snapshot,
            run_id=f"{observation_source}-dynamic-2",
        ) == _ROW_COUNT
        conn.commit()

        rows_after_diff = list_observations(conn, device_id=device_id)
        assert len(rows_after_diff) == _ROW_COUNT
        assert {
            _identity(observation_source, row) for row in rows_after_diff
        } == expected_second_identities
        assert _identity(observation_source, removed_fact) not in {
            _identity(observation_source, row) for row in rows_after_diff
        }
        assert _identity(observation_source, added_fact) in {
            _identity(observation_source, row) for row in rows_after_diff
        }
        assert {row["generation"] for row in rows_after_diff} == {generation_2}
        state = get_states(conn)[0]
        assert state["latest_attempt_generation"] == generation_2
        assert state["last_success_generation"] == generation_2
        assert state["current_row_count"] == _ROW_COUNT
        if observation_source == "fdb":
            assert {row["entry_type"] for row in rows_after_diff} == {"dynamic"}

        for attempt_number, status in enumerate(("partial", "failed"), start=3):
            run_id = f"{observation_source}-dynamic-{attempt_number}"
            attempted_at = _now()
            generation = begin_collection(
                conn,
                device_id=device_id,
                **scope,
                attempted_at=attempted_at,
                run_id=run_id,
            )
            conn.commit()
            assert generation == attempt_number

            assert finish_collection(
                conn,
                device_id=device_id,
                **scope,
                generation=generation,
                status=status,
                attempted_at=attempted_at,
                completed_at=_now(),
                observations=[],
                run_id=run_id,
                error_code="truncated_snapshot" if status == "partial" else "collection_failed",
            ) == _ROW_COUNT
            conn.commit()

            preserved_rows = list_observations(conn, device_id=device_id)
            assert len(preserved_rows) == _ROW_COUNT
            assert {
                _identity(observation_source, row) for row in preserved_rows
            } == expected_second_identities
            assert {row["generation"] for row in preserved_rows} == {generation_2}
            assert {row["latest_attempt_generation"] for row in preserved_rows} == {generation}
            assert {row["last_success_generation"] for row in preserved_rows} == {generation_2}
            assert {row["latest_status"] for row in preserved_rows} == {status}

            state = get_states(conn)[0]
            assert state["latest_status"] == status
            assert state["latest_attempt_generation"] == generation
            assert state["last_success_generation"] == generation_2
            assert state["current_row_count"] == _ROW_COUNT
