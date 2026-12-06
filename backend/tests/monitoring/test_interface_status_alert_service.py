from __future__ import annotations

from core.interface_utils import normalize_interface_name
from services import background_monitor_service, interface_status_alert_service


def _snapshot(oper: str, previous_oper: str, *, admin: str = "up", interconnect: bool = True) -> dict:
    name = "GigabitEthernet1/0/1"
    key = normalize_interface_name(name)
    return {
        "device_id": "sw-1",
        "device": {"id": "sw-1", "hostname": "switch-1", "ip_address": "192.0.2.1"},
        "previous": {key: {"interface_name": name, "admin_status": "up", "oper_status": previous_oper}},
        "interfaces": [{
            "name": name,
            "status": oper,
            "admin_status": admin,
            "oper_status_quality": "observed",
        }],
        "interconnect_names": {key} if interconnect else set(),
    }


def test_interface_and_interconnect_down_rules_open_and_resolve(monkeypatch) -> None:
    calls: list[tuple[str, bool]] = []
    open_alerts: dict[str, str] = {}

    def resolve(metric_type, **_kwargs):
        if metric_type in {"interface_down", "interconnect_down"}:
            return {"severity": "warning"}
        return None

    def set_state(dedupe_key, is_active, *_args, **_kwargs):
        calls.append((dedupe_key, is_active))
        if is_active:
            open_alerts[dedupe_key] = "opened"
        else:
            open_alerts.pop(dedupe_key, None)

    monkeypatch.setattr(background_monitor_service, "resolve_alert_rule", resolve)
    monkeypatch.setattr(background_monitor_service, "set_alert_state", set_state)
    monkeypatch.setattr(background_monitor_service, "open_alerts", open_alerts)

    interface_status_alert_service._emit_interface_alerts(_snapshot("down", "up"))
    assert calls == [
        ("if_down:sw-1:gi1/0/1", True),
        ("interconnect_down:sw-1:gi1/0/1", True),
    ]

    calls.clear()
    interface_status_alert_service._emit_interface_alerts(_snapshot("up", "down"))
    assert calls == [
        ("if_down:sw-1:gi1/0/1", False),
        ("interconnect_down:sw-1:gi1/0/1", False),
    ]


def test_interface_flap_rule_opens_after_four_observed_transitions(monkeypatch) -> None:
    interface_status_alert_service._flap_transitions.clear()
    calls: list[tuple[str, bool]] = []
    open_alerts: dict[str, str] = {}

    def resolve(metric_type, **_kwargs):
        return {"severity": "major"} if metric_type == "interface_flap" else None

    def set_state(dedupe_key, is_active, *_args, **_kwargs):
        calls.append((dedupe_key, is_active))
        if is_active:
            open_alerts[dedupe_key] = "opened"
        else:
            open_alerts.pop(dedupe_key, None)

    monkeypatch.setattr(background_monitor_service, "resolve_alert_rule", resolve)
    monkeypatch.setattr(background_monitor_service, "set_alert_state", set_state)
    monkeypatch.setattr(background_monitor_service, "open_alerts", open_alerts)

    for previous, current in (("up", "down"), ("down", "up"), ("up", "down"), ("down", "up")):
        interface_status_alert_service._emit_interface_alerts(
            _snapshot(current, previous, interconnect=False)
        )

    assert calls == [("if_flap:sw-1:gi1/0/1", True)]


def test_incomplete_if_mib_snapshot_does_not_replace_status_or_alert(monkeypatch) -> None:
    monkeypatch.setattr(interface_status_alert_service, "_load_previous_statuses", lambda _device_id: {})
    monkeypatch.setattr("services.collection_plan_service.should_collect", lambda _device, _key: True)
    monkeypatch.setattr(
        "services.interface_collection_service.is_online_network_device_for_interface_collection",
        lambda _device: True,
    )
    monkeypatch.setattr(
        "services.interface_collection_service._collect_snmp_interface_domains",
        lambda *_args, **_kwargs: {
            "complete": {"interface_status": False},
            "errors": {"interface_status": "timeout"},
        },
    )
    monkeypatch.setattr(
        "services.interface_collection_service._upsert_snmp_interfaces",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("partial snapshots must not be persisted")),
    )

    result = interface_status_alert_service._collect_device_snapshot(
        {"id": "sw-1", "status": "online", "asset_type": "network_device"}
    )

    assert result == {"device_id": "sw-1", "status": "failed", "reason": "timeout"}
