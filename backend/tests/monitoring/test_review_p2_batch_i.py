"""Regression tests for code review P2 batch I (Grafana dashboards #58–#63 #65–#67)."""

from __future__ import annotations

import pytest

from monitoring.grafana import generate_dashboards as gd


@pytest.fixture(scope="module")
def catalog():
    return {data["uid"]: data for _, data in gd.build_dashboard_catalog()}


def _exprs(dashboard):
    for panel in gd.iter_panels(dashboard.get("panels")):
        for target in panel.get("targets") or []:
            yield panel, str(target.get("expr") or ""), target


def test_hardware_info_joins_keep_one_series_per_sensor_key(catalog) -> None:  # #59
    for uid in ("nexora-network-overview", "nexora-network-device"):
        joins = [expr for _p, expr, _t in _exprs(catalog[uid]) if "group_left(" in expr and "nexora_hw_sensor_info" in expr]
        assert joins, uid
        assert all("topk by (tenant_id, asset_id, sensor_key) (1, " in expr for expr in joins), uid


@pytest.mark.parametrize("uid", ["nexora-linux-metrics", "nexora-windows-metrics"])
def test_server_legends_only_use_labels_kept_by_aggregation(catalog, uid) -> None:  # #60
    for panel, expr, target in _exprs(catalog[uid]):
        legend = str(target.get("legendFormat") or "")
        if "{{site_name}}" in legend and " by (" in expr:
            assert "by (hostname)" not in expr and "by (hostname, " not in expr, (panel["title"], expr)


def test_platform_health_covers_postgres_exporter_and_scopes_vm_storage(catalog) -> None:  # #61
    exprs = [expr for _p, expr, _t in _exprs(catalog["nexora-platform-health"])]
    assert any("platform_postgres_exporter" in expr for expr in exprs)
    for metric in ("vm_free_disk_space_bytes", "vm_data_size_bytes"):
        uses = [expr for expr in exprs if metric in expr]
        assert uses and all(f'{metric}{{job="platform_victoriametrics"}}' in expr for expr in uses)


def test_windows_services_use_key_service_list_and_new_memory_metrics(catalog) -> None:  # #63
    dashboard = catalog["nexora-windows-metrics"]
    names = {variable["name"] for variable in dashboard["templating"]["list"]}
    assert "key_services" in names
    service_exprs = [expr for _p, expr, _t in _exprs(dashboard) if "windows_service_state" in expr]
    assert service_exprs and all('name=~"$key_services"' in expr for expr in service_exprs)
    memory = [expr for _p, expr, _t in _exprs(dashboard) if "physical_memory" in expr or "memory_physical" in expr]
    assert memory and all("windows_memory_physical_total_bytes" in expr or "windows_memory_physical_free_bytes" in expr for expr in memory)


def test_single_value_panels_use_instant_queries(catalog) -> None:  # #65
    checked = 0
    for uid in gd.INSTANT_QUERY_DASHBOARD_UIDS:
        for panel, expr, target in _exprs(catalog[uid]):
            if panel.get("type") in {"gauge", "piechart"} and "$__range" not in expr and "$__rate_interval" not in expr:
                assert target.get("instant") is True, (uid, panel["title"])
                checked += 1
    assert checked > 0


def test_interface_detail_escapes_single_select_variables(catalog) -> None:  # #66
    exprs = [expr for _p, expr, _t in _exprs(catalog["nexora-interface-detail"])]
    assert any('hostname=~"${device:regex}"' in expr for expr in exprs)
    assert not any('hostname=~"$device"' in expr for expr in exprs)


def test_outbound_dashboard_opens_on_wan_ports(catalog) -> None:  # #66
    variables = {v["name"]: v for v in catalog["nexora-network-outbound"]["templating"]["list"]}
    assert variables["interface_role"]["current"]["value"] == ["wan", "internet"]
    assert variables["interface"]["includeAll"] is True


def test_wan_history_uses_point_in_time_binding(catalog) -> None:  # #67
    dashboard = catalog["nexora-wan-circuits"]
    for panel in gd.iter_panels(dashboard.get("panels")):
        if panel.get("title") == "专线双向接口流量":
            exprs = [str(t.get("expr") or "") for t in panel.get("targets") or []]
            assert exprs and all("@ " not in expr and "(time() - nexora_wan_circuit_binding_timestamp_seconds" in expr for expr in exprs)
            break
    else:
        pytest.fail("WAN traffic panel not found")


def test_telemetry_series_count_ignores_descriptive_labels(catalog) -> None:  # #58
    exprs = [expr for _p, expr, _t in _exprs(catalog["nexora-telemetry-realtime"]) if "count(last_over_time(" in expr or "count without" in expr]
    assert any("count without (quality, unit, value_type, source_path)" in expr for expr in exprs)
