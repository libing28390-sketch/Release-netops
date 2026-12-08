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
        monitoring_mode="dual_endpoint",
        endpoint_coverage="partial",
        user={"role": "Viewer", "tenant_id": "tenant-a"},
    )

    assert calls[0]["service_type"] == "mpls_l3vpn"
    assert calls[0]["business_purpose"] == "branch_interconnect"
    assert calls[0]["monitoring_mode"] == "dual_endpoint"
    assert calls[0]["endpoint_coverage"] == "partial"


@pytest.mark.asyncio
async def test_grafana_query_uses_live_scope_and_rejects_arbitrary_expressions(monkeypatch):
    import json
    from urllib.parse import urlencode

    from fastapi import HTTPException, Request
    from api import monitoring
    from services import wan_circuit_service
    from services.rack_scope_service import RackScope

    scope = RackScope(tenant_id="tenant-a", site_ids=("site-a",))
    calls = []
    monkeypatch.setattr(monitoring, "_wan_authorized_device_scope_context", lambda *_: ("tenant-a", (scope,), scope))
    monkeypatch.setattr(monitoring, "get_db_connection", lambda: type("Connection", (), {"close": lambda _: None})())
    monkeypatch.setattr(wan_circuit_service, "wan_overview_rows", lambda _conn, **kwargs: calls.append(kwargs) or [{"label": "site-a", "count": 2}])

    def request(expression):
        return Request({"type": "http", "method": "GET", "query_string": urlencode({"query": expression, "tenant_id": "tenant-b", "site_id": "site-b"}).encode()})

    user = {"role": "Viewer", "tenant_id": "tenant-a"}
    result = await monitoring.query_scoped_wan_grafana(request("nexora_wan_circuits_by_site"), user=user)
    assert result.headers["cache-control"] == "private, no-store"
    assert json.loads(result.body)["data"]["result"][0]["metric"]["site"] == "site-a"
    assert calls == [{"dimension": "site", "tenant_id": "tenant-a", "site_ids": ("site-a",), "device_scopes": (scope,)}]
    with pytest.raises(HTTPException) as rejected:
        await monitoring.query_scoped_wan_grafana(request('nexora_wan_circuits_by_site{site="site-b"}'), user=user)
    assert rejected.value.status_code == 422
    assert len(calls) == 1


def test_grafana_probe_range_hides_cross_scope_and_preserves_gaps(monkeypatch):
    import json
    from datetime import datetime, timezone

    from fastapi import HTTPException
    from api import monitoring
    from services import wan_circuit_service

    now = datetime.now(timezone.utc).replace(microsecond=0).timestamp()
    seen = []
    user = {'tenant_id': 'tenant-a', 'role': 'Viewer'}
    monkeypatch.setattr(monitoring, '_wan_tenant_filter', lambda actor: actor['tenant_id'])
    monkeypatch.setattr(wan_circuit_service, 'get_wan_circuit', lambda link_id, tenant_id: (
        {'id': link_id, 'tenant_id': tenant_id} if link_id == 'link-a' and tenant_id == 'tenant-a' else None
    ))
    def enforce(actor, circuit):
        if not circuit or circuit['tenant_id'] != actor['tenant_id']:
            raise HTTPException(status_code=404)
        return circuit
    monkeypatch.setattr(monitoring, '_enforce_wan_link_scope', enforce)
    def samples(link_id, **kwargs):
        seen.append((link_id, kwargs))
        return {'points': [{'bucket_at': datetime.fromtimestamp(now - 120, timezone.utc), 'latency_ms': 5},
                           {'bucket_at': datetime.fromtimestamp(now - 60, timezone.utc)}]}
    monkeypatch.setattr(wan_circuit_service, 'get_wan_probe_history', samples)
    expression = 'nexora_wan_probe_latency_ms{link_id="link-a",source="nqa",series_id="series-a"}'
    response = monitoring.query_scoped_wan_grafana_probe_history(expression, now - 900, now, user)
    result = json.loads(response.body)['data']['result'][0]
    assert result['values'] == [[now - 120, '5'], [now - 60, 'NaN']]
    assert seen[0][1]['tenant_id'] == 'tenant-a' and seen[0][1]['history_minutes'] == 15
    with pytest.raises(HTTPException) as denied:
        monitoring.query_scoped_wan_grafana_probe_history(expression.replace('link-a', 'link-b'), now - 900, now, user)
    assert denied.value.status_code == 404 and len(seen) == 1
