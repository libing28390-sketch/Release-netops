from __future__ import annotations

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from starlette.requests import Request

from services.rack_scope_service import RackScope


def _request() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/", "headers": []})


def _user(role: str = "Viewer") -> dict:
    return {"id": "user-a", "username": "operator-a", "role": role, "tenant_id": "tenant-a"}


def _scope(*, site_ids=("site-a",), device_group_ids=None) -> RackScope:
    return RackScope(
        tenant_id="tenant-a",
        site_ids=site_ids,
        device_group_ids=device_group_ids,
    )


def _unmanaged_endpoints(site_id: str = "site-a") -> list[dict]:
    return [
        {"endpoint_key": "endpoint-a", "endpoint_type": "unmanaged", "site_id": site_id},
        {"endpoint_key": "endpoint-z", "endpoint_type": "unmanaged", "site_id": site_id},
    ]


def _endpoints_for_sites(*site_ids: str) -> list[dict]:
    return [
        {"endpoint_key": f"endpoint-{index}", "endpoint_type": "unmanaged", "site_id": site_id}
        for index, site_id in enumerate(site_ids, start=1)
    ]


def _service(service_id: str, *, endpoints=None, members=None, path_status="unknown", status="active") -> dict:
    return {
        "id": service_id,
        "tenant_id": "tenant-a",
        "name": service_id,
        "service_code": service_id,
        "service_type": "l3vpn",
        "status": status,
        "configuration_version": 2,
        "service_path_status": path_status,
        "service_path_reason": "insufficient_data" if path_status == "unknown" else "",
        "endpoints": endpoints if endpoints is not None else _unmanaged_endpoints(),
        "members": members if members is not None else [],
    }


def _install_scope(monkeypatch, *, scope: RackScope | None = None) -> None:
    from api import monitoring

    effective = scope or _scope()
    monkeypatch.setattr(
        monitoring,
        "_wan_authorized_device_scope_context",
        lambda _user, _action="view": (
            "tenant-a",
            (effective, effective),
            effective,
        ),
    )


def test_wan_service_list_hides_device_group_endpoints_and_recomputes_summary(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_service_service

    group_scope = RackScope(tenant_id="tenant-a", site_ids=None, device_group_ids=("group-a",))
    _install_scope(monkeypatch, scope=group_scope)
    calls = []
    summaries = {
        "service-hidden": {"id": "service-hidden", "tenant_id": "tenant-a", "status": "active", "service_path_status": "healthy"},
        "service-visible": {"id": "service-visible", "tenant_id": "tenant-a", "status": "active", "service_path_status": "unknown"},
    }
    details = {
        "service-hidden": _service("service-hidden", endpoints=[
            {"endpoint_key": "edge-a", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-hidden", "interface_id": "if-hidden", "if_index": 3},
            {"endpoint_key": "edge-z", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-z-visible", "interface_id": "if-z-visible", "if_index": 5},
        ], path_status="healthy"),
        "service-visible": _service("service-visible", endpoints=[
            {"endpoint_key": "edge-a", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-visible", "interface_id": "if-visible", "if_index": 4},
            {"endpoint_key": "edge-z", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-z-visible", "interface_id": "if-z-visible", "if_index": 5},
        ]),
    }

    def list_services(*, page, page_size, **_kwargs):
        calls.append(page)
        item = summaries["service-hidden"] if page == 1 else summaries["service-visible"]
        return {"items": [item], "total": 2, "pages": 2, "page": page, "page_size": page_size, "summary": {"total_services": 2, "path_healthy_services": 1}}

    monkeypatch.setattr(wan_service_service, "list_wan_services", list_services)
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda service_id, **_kwargs: details[service_id])
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_link_options_scoped",
        lambda **kwargs: {
            "devices": [{"id": kwargs["device_id"], "site_id": "site-a"}]
            if kwargs["device_id"] in {"device-visible", "device-z-visible"} else [],
            "interfaces": [],
        },
    )

    result = monitoring.get_monitoring_wan_services(page=1, page_size=20, user=_user())

    assert calls == [1, 2]
    assert [item["id"] for item in result["items"]] == ["service-visible"]
    assert result["total"] == 1
    assert result["pages"] == 1
    assert result["summary"] == {
        "total_services": 1,
        "active_services": 1,
        "inactive_services": 0,
        "retired_services": 0,
        "path_healthy_services": 0,
        "path_degraded_services": 0,
        "path_unhealthy_services": 0,
        "path_unknown_services": 1,
    }


def test_wan_service_overview_does_not_leak_device_group_counts(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_service_service

    group_scope = RackScope(tenant_id="tenant-a", site_ids=None, device_group_ids=("group-a",))
    _install_scope(monkeypatch, scope=group_scope)
    candidates = [
        {"id": "visible", "tenant_id": "tenant-a", "status": "active", "service_path_status": "unknown"},
        {"id": "hidden", "tenant_id": "tenant-a", "status": "retired", "service_path_status": "healthy"},
    ]
    details = {
        "visible": _service("visible", endpoints=[
            {"endpoint_key": "edge-a", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-visible", "interface_id": "if-visible", "if_index": 4},
            {"endpoint_key": "edge-z", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-z-visible", "interface_id": "if-z-visible", "if_index": 5},
        ]),
        "hidden": _service("hidden", endpoints=[
            {"endpoint_key": "edge-a", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-hidden", "interface_id": "if-hidden", "if_index": 5},
            {"endpoint_key": "edge-z", "endpoint_type": "managed", "site_id": "site-a", "device_id": "device-z-visible", "interface_id": "if-z-visible", "if_index": 5},
        ], path_status="healthy", status="retired"),
    }
    monkeypatch.setattr(
        wan_service_service,
        "list_wan_services",
        lambda **kwargs: {"items": candidates, "pages": 1, "total": 2, "summary": {"total_services": 2, "retired_services": 1, "path_healthy_services": 1}},
    )
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda service_id, **_kwargs: details[service_id])
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_link_options_scoped",
        lambda **kwargs: {
            "devices": [{"id": kwargs["device_id"], "site_id": "site-a"}]
            if kwargs["device_id"] in {"device-visible", "device-z-visible"} else [],
            "interfaces": [],
        },
    )

    result = monitoring.get_monitoring_wan_service_overview(user=_user())

    assert result == {
        "total_services": 1,
        "active_services": 1,
        "inactive_services": 0,
        "retired_services": 0,
        "path_healthy_services": 0,
        "path_degraded_services": 0,
        "path_unhealthy_services": 0,
        "path_unknown_services": 1,
    }


def test_wan_service_detail_hides_service_with_an_unreadable_member_circuit(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_service_service

    _install_scope(monkeypatch)
    monkeypatch.setattr(
        wan_service_service,
        "get_wan_service",
        lambda *_args, **_kwargs: _service(
            "service-a",
            members=[{"circuit_id": "line-hidden", "membership_role": "transport"}],
        ),
    )
    monkeypatch.setattr(
        wan_circuit_service,
        "get_wan_circuit",
        lambda *_args, **_kwargs: {"id": "line-hidden", "tenant_id": "tenant-a", "site_id": "site-a"},
    )

    def reject_link(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="hidden")

    monkeypatch.setattr(monitoring, "_enforce_wan_link_scope", reject_link)

    with pytest.raises(HTTPException) as error:
        monitoring.get_monitoring_wan_service("service-a", user=_user())

    assert error.value.status_code == 404
    assert error.value.detail["code"] == "WAN_SERVICE_NOT_FOUND"


def test_wan_service_detail_accepts_three_sites_but_hides_partial_site_scope(monkeypatch) -> None:
    from api import monitoring
    from services import wan_service_service

    all_sites = _scope(site_ids=("site-a", "site-b", "site-c"))
    _install_scope(monkeypatch, scope=all_sites)
    item = _service("multi-site", endpoints=_endpoints_for_sites("site-a", "site-b", "site-c"))
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda *_args, **_kwargs: item)

    result = monitoring.get_monitoring_wan_service("multi-site", user=_user())

    assert len(result["item"]["endpoints"]) == 3
    assert {endpoint["site_id"] for endpoint in result["item"]["endpoints"]} == {"site-a", "site-b", "site-c"}
    assert {endpoint["endpoint_key"] for endpoint in result["item"]["endpoints"]} == {"endpoint-1", "endpoint-2", "endpoint-3"}

    narrower_scope = _scope(site_ids=("site-a", "site-b"))
    _install_scope(monkeypatch, scope=narrower_scope)
    with pytest.raises(HTTPException) as error:
        monitoring.get_monitoring_wan_service("multi-site", user=_user())
    assert error.value.status_code == 404


def test_wan_service_endpoint_keys_must_be_unique_in_payload_and_detail(monkeypatch) -> None:
    from api import monitoring
    from services import wan_service_service

    duplicate = [
        {"endpoint_key": "edge", "endpoint_type": "unmanaged", "site_id": "site-a"},
        {"endpoint_key": " edge ", "endpoint_type": "unmanaged", "site_id": "site-a"},
    ]
    with pytest.raises(ValidationError):
        monitoring.WanServiceCreatePayload(name="duplicate", endpoints=duplicate)
    with pytest.raises(ValidationError):
        monitoring.WanServiceUpdatePayload(expected_version=2, endpoints=duplicate)

    _install_scope(monkeypatch)
    monkeypatch.setattr(
        wan_service_service,
        "get_wan_service",
        lambda *_args, **_kwargs: _service("duplicate", endpoints=duplicate),
    )
    with pytest.raises(HTTPException) as error:
        monitoring.get_monitoring_wan_service("duplicate", user=_user())
    assert error.value.status_code == 404


def test_wan_service_create_rejects_managed_endpoint_outside_device_group_before_save(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_service_service

    group_scope = RackScope(tenant_id="tenant-a", site_ids=None, device_group_ids=("group-a",))
    _install_scope(monkeypatch, scope=group_scope)
    save_calls = []
    monkeypatch.setattr(
        wan_circuit_service,
        "list_wan_link_options_scoped",
        lambda **_kwargs: {"devices": [], "interfaces": []},
    )
    monkeypatch.setattr(
        wan_service_service,
        "upsert_wan_service",
        lambda *args, **kwargs: save_calls.append((args, kwargs)),
    )
    payload = monitoring.WanServiceCreatePayload(
        name="branch-vpn",
        service_type="l3vpn",
        endpoints=[
            {"endpoint_key": "edge-a", "site_id": "site-a", "device_id": "device-hidden", "interface_id": "if-hidden", "if_index": 3},
            {"endpoint_key": "edge-z", "site_id": "site-a", "device_id": "device-hidden-z", "interface_id": "if-hidden-z", "if_index": 4},
        ],
    )

    with pytest.raises(HTTPException) as error:
        monitoring.create_monitoring_wan_service(payload, _request(), user=_user("Operator"))

    assert error.value.status_code == 404
    assert error.value.detail["code"] == "WAN_SERVICE_SCOPE_DENIED"
    assert save_calls == []


def test_wan_service_create_rejects_unreadable_member_circuit_before_save(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_service_service

    _install_scope(monkeypatch)
    save_calls = []
    monkeypatch.setattr(
        wan_circuit_service,
        "get_wan_circuit",
        lambda *_args, **_kwargs: {
            "id": "line-hidden",
            "tenant_id": "tenant-a",
            "site_id": "site-a",
            "endpoints": [{"endpoint_type": "unmanaged", "site_id": "site-a"}],
        },
    )

    def reject_link(*_args, **_kwargs):
        raise HTTPException(status_code=404, detail="hidden")

    monkeypatch.setattr(monitoring, "_enforce_wan_link_scope", reject_link)
    monkeypatch.setattr(
        wan_service_service,
        "upsert_wan_service",
        lambda *args, **kwargs: save_calls.append((args, kwargs)),
    )
    payload = monitoring.WanServiceCreatePayload(
        name="branch-vpn",
        endpoints=_unmanaged_endpoints(),
        members=[{"circuit_id": "line-hidden", "membership_role": "transport"}],
    )

    with pytest.raises(HTTPException) as error:
        monitoring.create_monitoring_wan_service(payload, _request(), user=_user("Operator"))

    assert error.value.status_code == 404
    assert error.value.detail["code"] == "WAN_SERVICE_SCOPE_DENIED"
    assert save_calls == []


def test_wan_service_update_passes_expected_version_and_preserves_unknown_sla(monkeypatch) -> None:
    from api import monitoring
    from services import wan_service_service

    _install_scope(monkeypatch)
    current = _service("service-a")
    saved = {**current, "name": "service-a-updated", "configuration_version": 3}
    calls = []
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda *_args, **_kwargs: current)
    monkeypatch.setattr(
        wan_service_service,
        "upsert_wan_service",
        lambda *args, **kwargs: calls.append((args, kwargs)) or saved,
    )
    monkeypatch.setattr(monitoring, "_outbound_audit", lambda *_args, **_kwargs: None)
    payload = monitoring.WanServiceUpdatePayload(expected_version=2, name="service-a-updated")

    result = monitoring.update_monitoring_wan_service(
        "service-a", payload, _request(), user=_user("Operator")
    )

    assert result["item"]["service_path_status"] == "unknown"
    assert calls[0][1]["expected_version"] == 2
    assert calls[0][1]["tenant_id"] == "tenant-a"
    assert calls[0][1]["site_ids"] == ("site-a",)
    assert calls[0][0][0]["name"] == "service-a-updated"
    assert calls[0][0][0]["endpoints"] == _unmanaged_endpoints()


def test_wan_service_update_maps_optimistic_version_conflict_to_409(monkeypatch) -> None:
    from api import monitoring
    from services import wan_service_service

    _install_scope(monkeypatch)
    current = _service("service-a")
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda *_args, **_kwargs: current)
    monkeypatch.setattr(
        wan_service_service,
        "upsert_wan_service",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            wan_service_service.WanServiceVersionConflictError(1, 2)
        ),
    )
    payload = monitoring.WanServiceUpdatePayload(expected_version=1, name="stale-update")

    with pytest.raises(HTTPException) as error:
        monitoring.update_monitoring_wan_service(
            "service-a", payload, _request(), user=_user("Operator")
        )

    assert error.value.status_code == 409
    assert error.value.detail["code"] == "WAN_SERVICE_VERSION_CONFLICT"


def test_wan_service_sla_uses_logical_service_evidence_route(monkeypatch) -> None:
    from api import monitoring
    from services import wan_service_service

    _install_scope(monkeypatch)
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda *_args, **_kwargs: _service("service-a"))
    calls = []
    sla = {
        "service_id": "service-a",
        "sla_status": "healthy",
        "sla_reason": "sample-only",
        "latest_path_status": "healthy",
        "latest_path_reason": "independent_sample",
        "evidence_count": 1,
        "samples": [{"status": "healthy", "reason": "single_sample", "observed_at": "2026-12-04T00:00:00Z"}],
    }
    monkeypatch.setattr(
        wan_service_service,
        "get_wan_service_sla",
        lambda service_id, **kwargs: calls.append((service_id, kwargs)) or sla,
    )

    result = monitoring.get_monitoring_wan_service_sla(
        "service-a", hours=72, path_scope="ce_ce", user=_user()
    )

    assert result["sla_status"] == "insufficient_data"
    assert result["sla_reason"] == "policy_and_coverage_unavailable"
    assert result["latest_path_status"] == "healthy"
    assert result["latest_path_reason"] == "independent_sample"
    assert "status" not in result
    assert "reason" not in result
    assert result["samples"] == [{"path_status": "healthy", "path_reason": "single_sample", "observed_at": "2026-12-04T00:00:00Z"}]
    assert calls == [("service-a", {"hours": 72, "path_scope": "ce_ce", "tenant_id": "tenant-a", "site_ids": ("site-a",)})]


def test_wan_service_correlations_are_member_labeled_and_not_service_health_evidence(monkeypatch) -> None:
    from api import monitoring
    from services import wan_circuit_service, wan_p2_service, wan_service_service

    _install_scope(monkeypatch)
    item = _service(
        "service-a",
        members=[{"circuit_id": "line-a", "membership_role": "transport"}],
    )
    monkeypatch.setattr(wan_service_service, "get_wan_service", lambda *_args, **_kwargs: item)
    circuit = {
        "id": "line-a",
        "tenant_id": "tenant-a",
        "site_id": "site-a",
        "endpoints": [{"endpoint_key": "line-endpoint", "endpoint_type": "unmanaged", "site_id": "site-a"}],
    }
    monkeypatch.setattr(wan_circuit_service, "get_wan_circuit", lambda *_args, **_kwargs: circuit)
    monkeypatch.setattr(monitoring, "_enforce_wan_link_scope", lambda _user, value, _action="view": value)
    monkeypatch.setattr(
        wan_p2_service,
        "list_wan_correlation_events",
        lambda **_kwargs: {
            "items": [
                {"id": "event-a", "correlation_group": "link:line-a", "title": "线路探测异常"},
                {"id": "event-other", "correlation_group": "link:line-b", "title": "其他线路"},
            ],
            "pages": 1,
        },
    )

    result = monitoring.get_monitoring_wan_service_correlations(
        "service-a", page=1, page_size=20, user=_user()
    )

    assert result["association_label"] == "成员线路关联事件"
    assert result["service_health_evidence"] is False
    assert len(result["items"]) == 1
    assert result["items"][0]["resource_type"] == "wan_link"
    assert result["items"][0]["resource_id"] == "line-a"
    assert result["items"][0]["association_type"] == "service_member"
    assert result["items"][0]["service_health_evidence"] is False
