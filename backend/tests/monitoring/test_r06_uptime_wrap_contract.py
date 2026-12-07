from __future__ import annotations

from monitoring.grafana.generate_dashboards import (
    _current_sys_uptime_ticks,
    build_dashboard_catalog,
    iter_panels,
)
from services.metric_provider import VictoriaMetricsMetricProvider


def test_uptime_queries_fail_closed_if_sample_extrapolation_crosses_timeticks_wrap():
    dashboard_expression = _current_sys_uptime_ticks('asset_id="edge-1"')
    api_expression = VictoriaMetricsMetricProvider._selector(
        "device_uptime_seconds", "edge-1"
    )

    assert "< 4294967296" in dashboard_expression
    assert "< 4294967296" in api_expression
    assert "[20m]" in dashboard_expression
    assert "[20m]" in api_expression


def test_generated_dashboard_uptime_expressions_keep_wrap_guard():
    catalog = {
        dashboard["uid"]: dashboard
        for _filename, dashboard in build_dashboard_catalog()
    }
    expressions = [
        target.get("expr", "")
        for uid, dashboard in catalog.items()
        for panel in iter_panels(dashboard.get("panels", []))
        for target in panel.get("targets", [])
        if "sysUpTime" in target.get("expr", "")
        and "time() - timestamp(" in target.get("expr", "")
    ]

    assert expressions
    assert all("< 4294967296" in expression for expression in expressions)


def test_device_uptime_stat_collapses_target_labels_and_shows_only_the_value():
    catalog = {
        dashboard["uid"]: dashboard
        for _filename, dashboard in build_dashboard_catalog()
    }
    device_dashboard = catalog["nexora-network-device"]
    uptime_panel = next(
        panel for panel in iter_panels(device_dashboard.get("panels", []))
        if panel.get("title") == "系统运行时长"
    )

    expression = uptime_panel["targets"][0]["expr"]
    assert 'asset_id="$asset_id"' in expression
    assert "max by (tenant_id, asset_id)" in expression
    assert uptime_panel["options"]["textMode"] == "value"
