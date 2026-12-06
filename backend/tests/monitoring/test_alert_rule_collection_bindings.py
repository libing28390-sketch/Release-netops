from __future__ import annotations


def test_alert_metric_catalog_uses_if_mib_for_interface_state_metrics() -> None:
    from services.snmp_metric_profile_service import list_alert_metric_collections

    catalog = list_alert_metric_collections()

    template_metrics = {
        "cpu",
        "memory",
        "temperature_high",
        "fan_failure",
        "power_supply_failure",
        "interface_util",
        "interface_error_rate_high",
    }
    assert {key for key, value in catalog.items() if value["template_linked"]} == template_metrics
    for metric in ("interface_down", "interconnect_down", "interface_flap"):
        assert catalog[metric]["collection_source"] == "snmp"
        assert catalog[metric]["template_linked"] is False
        assert catalog[metric]["default_oids"]["if_oper_status_oid"] == "1.3.6.1.2.1.2.2.1.8"
    assert catalog["interface_util"]["default_oids"] == {}
    assert "applied template" in catalog["interface_util"]["description_en"]
    assert catalog["interface_error_rate_high"]["default_oids"] == {}
    assert "no built-in OID fallback" in catalog["interface_error_rate_high"]["description_en"]
    assert catalog["temperature_high"]["oid_paths"] == ["metric_definitions.temperature.oid"]


def test_alert_rule_normalization_exposes_collection_without_storing_an_oid() -> None:
    from services.alert_rule_service import _normalize_rule_row

    rule = _normalize_rule_row({"id": "rule-1", "metric_type": "cpu", "enabled": 1})

    assert rule["collection"]["collection_source"] == "snmp_template"
    assert rule["collection"]["template_metric"] == "cpu"
    assert "oid" not in rule


def test_non_snmp_alerts_are_not_mislabeled_as_template_metrics() -> None:
    from services.snmp_metric_profile_service import list_alert_metric_collections

    catalog = list_alert_metric_collections()

    assert catalog["lldp_neighbor_lost"]["collection_source"] == "ssh_cli"
    assert catalog["bgp_neighbor_down"]["collection_source"] == "snmp"
    assert catalog["bgp_neighbor_down"]["template_linked"] is False
    assert catalog["bfd_session_down"]["collection_source"] == "snmp"
    assert catalog["ping_unreachable"]["collection_source"] == "icmp"
    assert catalog["snmp_unreachable"]["collection_source"] == "snmp_probe"
    assert catalog["snmp_unreachable"]["default_oids"]["sys_uptime_oid"] == "1.3.6.1.2.1.1.3.0"
