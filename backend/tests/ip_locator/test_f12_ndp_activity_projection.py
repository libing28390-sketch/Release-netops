from __future__ import annotations

import json

import pytest

from services.ipam_discovery_service import (
    _current_neighbor_projection_activity,
    _endpoint_source_identity,
)


def _observation(
    neighbor_state: str,
    *,
    latest_status: str = "complete",
    latest_attempt_generation: int = 4,
    last_success_generation: int = 4,
    metadata_as_json: bool = False,
) -> dict:
    metadata = {
        "neighbor_state": neighbor_state,
        "if_index": 7,
        "zone_index": 7,
    }
    return {
        "observation_source": "ndp",
        "latest_status": latest_status,
        "latest_attempt_generation": latest_attempt_generation,
        "last_success_generation": last_success_generation,
        "metadata_json": json.dumps(metadata) if metadata_as_json else metadata,
    }


@pytest.mark.parametrize("neighbor_state", ["stale", "incomplete", "delay", "probe", "unknown", ""])
def test_recent_ndp_location_evidence_is_not_counted_as_active(neighbor_state: str) -> None:
    projection = _current_neighbor_projection_activity(
        _observation(neighbor_state), recent=True,
    )

    assert projection["evidence_status"] == "recent"
    assert projection["is_active"] is False


@pytest.mark.parametrize("neighbor_state", ["reachable", "active"])
def test_explicitly_reachable_ndp_is_active_when_latest_attempt_succeeded(neighbor_state: str) -> None:
    projection = _current_neighbor_projection_activity(
        _observation(neighbor_state), recent=True,
    )

    assert projection["evidence_status"] == "recent"
    assert projection["is_active"] is True


@pytest.mark.parametrize(
    ("latest_status", "latest_attempt_generation", "last_success_generation"),
    [("partial", 5, 4), ("failed", 5, 4), ("complete", 5, 4)],
)
def test_last_success_is_not_fresh_or_active_after_incomplete_latest_ndp_attempt(
    latest_status: str,
    latest_attempt_generation: int,
    last_success_generation: int,
) -> None:
    projection = _current_neighbor_projection_activity(
        _observation(
            "reachable",
            latest_status=latest_status,
            latest_attempt_generation=latest_attempt_generation,
            last_success_generation=last_success_generation,
        ),
        recent=True,
    )

    assert projection["evidence_status"] == "latest_attempt_incomplete"
    assert projection["is_active"] is False


@pytest.mark.parametrize(("field", "value"), [("if_index", 8), ("zone_index", 8)])
def test_ndp_location_identity_preserves_ipv6_ifindex_and_zone(field: str, value: int) -> None:
    base = {
        "tenant_id": "tenant-a",
        "site_id": "site-a",
        "address_space_id": "space-a",
        "ip": "fe80::1",
        "mac": "00:11:22:33:44:55",
        "vlan": "",
        "source_device_id": "router-a",
        "interface_name": "",
        "local_context_key": "Global",
        "if_index": 7,
        "zone_index": 7,
    }
    same_position = {**base}
    different_position = {**base, field: value}

    assert _endpoint_source_identity(base) == _endpoint_source_identity(same_position)
    assert _endpoint_source_identity(base) != _endpoint_source_identity(different_position)


def test_ndp_projection_decodes_persisted_json_metadata_for_location_identity() -> None:
    projection = _current_neighbor_projection_activity(
        _observation("reachable", metadata_as_json=True), recent=True,
    )

    assert projection["neighbor_state"] == "reachable"
    assert projection["if_index"] == 7
    assert projection["zone_index"] == 7
