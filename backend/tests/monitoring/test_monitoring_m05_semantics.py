from __future__ import annotations

from monitoring.grafana.generate_dashboards import build_dashboard_catalog, iter_panels


def _catalog() -> dict[str, dict]:
    return {
        dashboard["uid"]: dashboard
        for _filename, dashboard in build_dashboard_catalog()
    }


def _panels(dashboard: dict) -> dict[int, dict]:
    return {
        panel["id"]: panel
        for panel in iter_panels(dashboard.get("panels", []))
    }


def test_overview_kpis_describe_scrape_targets_not_cmdb_or_device_online() -> None:
    panels = _panels(_catalog()["nexora-network-overview"])

    configured = panels[1]
    sites = panels[2]
    successful = panels[3]

    assert configured["title"] == "SNMP 抓取目标数"
    assert "纳管" not in configured["title"]
    assert 'count by (instance)' in configured["targets"][0]["expr"]
    assert sites["title"] == "配置 SNMP 目标的站点数"
    assert "SNMP抓取成功目标数" == successful["title"]
    assert 'up{job="network_snmp"' in successful["targets"][0]["expr"]
    assert "== 1" in successful["targets"][0]["expr"]
    assert "CMDB" in configured["description"]
    assert "真实可达" in successful["description"]


def test_device_detail_asset_selector_includes_normalized_hardware_inventory() -> None:
    dashboard = _catalog()["nexora-network-device"]
    variables = {
        item["name"]: item
        for item in dashboard["templating"]["list"]
    }

    for name in ("site", "vendor", "role", "asset_id"):
        query = variables[name]["query"]["query"]
        assert "nexora_hw_sensor_info" in query
        assert 'job="platform_hardware_inventory"' in query
        assert 'asset_id!=""' in query

    asset_query = variables["asset_id"]["query"]["query"]
    assert 'up{job="network_snmp",asset_id!=""' in asset_query
    assert "== 1" not in asset_query
    assert "max by (tenant_id,asset_id,hostname,site_name,vendor,role)" in asset_query
    identity_panel = _panels(dashboard)[1]
    assert "SNMP 抓取状态" in identity_panel["title"]
    assert "SNMP 抓取" in identity_panel["transformations"][0]["options"]["renameByName"]["Value"]
    assert "抓取成功" in str(identity_panel["fieldConfig"])
    assert "在线" not in str(identity_panel["fieldConfig"])
