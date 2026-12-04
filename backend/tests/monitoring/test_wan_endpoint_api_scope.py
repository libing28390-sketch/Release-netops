from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from services.rack_scope_service import RackScope


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def test_wan_refresh_rejects_device_outside_intersected_scope_before_snmp(monkeypatch):
    from api import monitoring
    from services import interface_collection_service, wan_circuit_service

    wan_scope = RackScope(tenant_id="tenant-a", site_ids=("site-a",), device_group_ids=())
    asset_scope = RackScope(tenant_id="tenant-a", site_ids=(), device_group_ids=("group-a",))
    monkeypatch.setattr(
        monitoring,
        "_wan_authorized_device_scope_context",
        lambda _user, _action="view": ("tenant-a", (wan_scope, asset_scope), wan_scope),
    )
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_link_options_scoped",
        lambda **_kwargs: {"devices": [], "interfaces": []},
    )
    refresh_calls = []
    monkeypatch.setattr(
        interface_collection_service,
        "refresh_snmp_interface_inventory",
        lambda device_id: refresh_calls.append(device_id),
    )

    with pytest.raises(HTTPException) as error:
        monitoring.refresh_monitoring_wan_device_interfaces(
            "device-hidden", _request(), action="create", user={"role": "Operator", "tenant_id": "tenant-a"}
        )

    assert error.value.status_code == 404
    assert refresh_calls == []


def test_wan_circuit_read_hides_a_link_when_z_endpoint_device_is_not_visible(monkeypatch):
    from api import monitoring
    from services import wan_circuit_service

    scope = RackScope(tenant_id="tenant-a", site_ids=("site-a",), device_group_ids=())
    user = {"role": "Viewer", "tenant_id": "tenant-a"}
    monkeypatch.setattr(monitoring, "_wan_effective_scope", lambda *_args: scope)
    monkeypatch.setattr(
        monitoring,
        "_wan_authorized_device_scope_context",
        lambda *_args: ("tenant-a", (scope,), scope),
    )
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_link_options_scoped",
        lambda **kwargs: {
            "devices": [{"id": kwargs["device_id"]}]
            if kwargs["device_id"] == "device-a" else [],
            "interfaces": [],
        },
    )
    link = {
        "id": "link-a",
        "tenant_id": "tenant-a",
        "site_id": "site-a",
        "endpoints": [
            {"side": "A", "endpoint_type": "managed", "device_id": "device-a"},
            {"side": "Z", "endpoint_type": "managed", "device_id": "device-z"},
        ],
    }

    with pytest.raises(HTTPException) as error:
        monitoring._enforce_wan_link_scope(user, link)

    assert error.value.status_code == 404
    assert error.value.detail["code"] == "WAN_LINK_NOT_FOUND"
