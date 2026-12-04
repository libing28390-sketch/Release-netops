from __future__ import annotations

from typing import get_args

import pytest
from pydantic import ValidationError


def _payload(**values):
    from api.monitoring import WanLinkPayload

    base = {
        "link_name": "mpls-west",
        "device_id": "device-a",
        "interface_id": "interface-a",
        "contracted_download_mbps": 200,
        "contracted_upload_mbps": 200,
    }
    base.update(values)
    return WanLinkPayload(**base)


def test_wan_payload_omission_preserves_legacy_and_structured_fields() -> None:
    from api.monitoring import _wan_circuit_payload

    values = _wan_circuit_payload(_payload())

    assert "link_type" not in values
    assert "service_type" not in values
    assert "business_purpose" not in values
    assert "provider" not in values
    assert "link_role" not in values
    assert "enabled" not in values
    assert "endpoints" not in values


def test_wan_payload_rejects_unknown_service_type() -> None:
    with pytest.raises(ValidationError):
        _payload(service_type="mpls")


def test_api_and_service_wan_enums_share_the_same_contract() -> None:
    from api.monitoring import (
        WanAccessMediumValue,
        WanBusinessPurposeValue,
        WanEndpointRoleValue,
        WanManagementDomainValue,
        WanOverlayTypeValue,
        WanServiceTypeValue,
    )
    from services.wan_circuit_service import (
        WAN_ACCESS_MEDIA,
        WAN_BUSINESS_PURPOSES,
        WAN_ENDPOINT_ROLES,
        WAN_MANAGEMENT_DOMAINS,
        WAN_OVERLAY_TYPES,
        WAN_SERVICE_TYPES,
    )

    for api_type, service_values in (
        (WanServiceTypeValue, WAN_SERVICE_TYPES),
        (WanBusinessPurposeValue, WAN_BUSINESS_PURPOSES),
        (WanOverlayTypeValue, WAN_OVERLAY_TYPES),
        (WanAccessMediumValue, WAN_ACCESS_MEDIA),
        (WanEndpointRoleValue, WAN_ENDPOINT_ROLES),
        (WanManagementDomainValue, WAN_MANAGEMENT_DOMAINS),
    ):
        assert set(get_args(api_type)) == set(service_values)


def test_wan_endpoint_payload_preserves_explicit_clear_but_not_omitted_fields() -> None:
    from api.monitoring import _wan_circuit_payload

    values = _wan_circuit_payload(_payload(endpoints=[
        {"side": "A", "device_id": "device-a", "interface_id": "interface-a", "peer_ip": None},
        {"side": "Z", "endpoint_type": "unmanaged", "peer_ip": None},
    ]))

    assert values["endpoints"] == [
        {"side": "A", "device_id": "device-a", "interface_id": "interface-a", "peer_ip": None},
        {"side": "Z", "endpoint_type": "unmanaged", "peer_ip": None},
    ]


@pytest.mark.parametrize("field,value", [
    ("endpoint_role", "provider_router"),
    ("management_domain", "carrier"),
    ("vlan_id", 4095),
])
def test_wan_endpoint_payload_rejects_unknown_enum_and_vlan_values(field: str, value) -> None:
    from api.monitoring import WanCircuitEndpointPayload

    with pytest.raises(ValidationError):
        WanCircuitEndpointPayload(side="Z", **{field: value})


def test_wan_circuit_filters_are_forwarded_to_service(monkeypatch) -> None:
    from api import monitoring
    from services.rack_scope_service import RackScope
    from services import wan_circuit_service

    scope = RackScope(tenant_id="tenant-a")
    calls = []
    monkeypatch.setattr(
        monitoring,
        "_wan_authorized_device_scope_context",
        lambda *_args: ("tenant-a", (scope, scope), scope),
    )
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_circuits",
        lambda **kwargs: calls.append(kwargs) or {"items": [], "summary": {}},
    )

    monitoring.get_monitoring_wan_links(
        service_type="mpls_l3vpn",
        business_purpose="branch_interconnect",
        user={"role": "Viewer", "tenant_id": "tenant-a"},
    )

    assert calls[0]["service_type"] == "mpls_l3vpn"
    assert calls[0]["business_purpose"] == "branch_interconnect"
