"""Focused checks for generated Grafana query and presentation contracts."""

from __future__ import annotations

import re
from copy import deepcopy

import pytest

from monitoring.grafana.generate_dashboards import (
    DASHBOARD_VERSION,
    INTERFACE_JOIN_LABELS,
    WIRELESS_DEVICE_LABELS,
    build_dashboard_catalog,
    counter_rate_expr,
    filtered_interface_join,
    interface_speed_bps_expr,
    interface_rate_sum,
    iter_panels,
    validate_dashboard,
    validate_query_delimiters,
)


@pytest.fixture(scope="module")
def catalog():
    return {
        dashboard["uid"]: (filename, dashboard)
        for filename, dashboard in build_dashboard_catalog()
    }


def _panels_by_id(dashboard):
    return {
        panel["id"]: panel
        for panel in iter_panels(dashboard.get("panels", []))
    }


def _prometheus_selectors(expression):
    # ${var:format} (review #66 regex-escaped variables) is a Grafana
    # interpolation, not a PromQL selector.
    expression = re.sub(r"\$\{(\w+)(?::\w+)?\}", r"$\1", expression)
    return [
        (match.group("metric"), match.group("matchers"))
        for match in re.finditer(
            r"(?<![A-Za-z0-9_:])(?P<metric>[A-Za-z_:][A-Za-z0-9_:]*)?"
            r"\{(?P<matchers>[^{}]*)\}",
            expression,
        )
    ]


def _has_label_matcher(matchers, label):
    return bool(re.search(rf"(?:^|,)\s*{re.escape(label)}\s*(?:=~|=|!=|!~)\s*", matchers))


def test_all_generated_dashboards_validate_the_complete_panel_catalog(catalog):
    assert len(catalog) == 15

    panel_count = 0
    for filename, dashboard in catalog.values():
        panels = list(iter_panels(dashboard.get("panels", [])))
        panel_count += len(panels)
        validate_dashboard(filename, dashboard)

    assert panel_count == 281


def test_wan_circuit_panels_select_both_endpoint_interfaces(catalog):
    dashboard = catalog["nexora-wan-circuits"][1]
    panels = _panels_by_id(dashboard)
    targets = {target["refId"]: target["expr"] for target in panels[37]["targets"]}
    for side, status_id in (("A", 38), ("Z", 39)):
        selectors = (
            'nexora_wan_circuit_binding_timestamp_seconds{circuit_id=${circuit:doublequote},side="' + side + '"}',
            "* on (tenant_id,asset_id,interface_id,ifIndex) group_left(device_name,interface_name)",
            "@ ${__to:date:seconds}",
        )
        history_selectors = (
            "((time() - " + selectors[0] + ") < 150)",
            "* on (tenant_id,asset_id,interface_id,ifIndex) group_left(device_name,interface_name)",
        )
        for direction in ("in", "out"):
            expression = targets[side + direction.upper()]
            assert expression.startswith("(nexora_wan_endpoint_port_bps{")
            # Review #67: history joins the binding valid at each point.
            assert all(selector in expression for selector in history_selectors)
            assert "@ " not in expression
            assert f'direction="{direction}"' in expression
        status = panels[status_id]["targets"][0]["expr"]
        assert status.startswith("(nexora_wan_endpoint_port_up ")
        assert all(selector in status for selector in selectors)

    system = catalog["nexora-outbound-probe-quality"][1]
    assert not system["templating"]["list"]
    assert all("nexora_wan_" not in target.get("expr", "")
               for panel in _panels_by_id(system).values() for target in panel.get("targets", []))
    assert set(panels) == {37, 38, 39, 43, 44, 60, 62}
    assert all("nexora_outbound_probe" not in target.get("expr", "")
               for panel in panels.values() for target in panel.get("targets", []))

    variable = {item["name"]: item for item in dashboard["templating"]["list"]}["circuit"]
    assert variable["name"] == "circuit" and variable["type"] == "query" and variable["hide"] == 0
    assert "nexora_wan_circuit_catalog_timestamp_seconds" in variable["definition"]
    assert "(?<text>" in variable["regex"] and "(?<value>" in variable["regex"]
    assert not variable["includeAll"] and not variable["multi"]
    assert variable["current"]["value"] == "__unset__"
    assert {target["refId"] for target in panels[43]["targets"] if target["instant"]} == {"A", "Z"}
    for panel_id, fields in ((60, {"rtt_ms", "latency_ms"}), (62, {"jitter_ms"})):
        assert {target["expr"] for target in panels[panel_id]["targets"]} == {
            f'nexora_wan_circuit_probe_{field}{{circuit_id=${{circuit:doublequote}}}}' for field in fields
        }
        assert panels[panel_id]["fieldConfig"]["defaults"]["custom"]["spanNulls"] is False


def test_scoped_wan_overview_uses_only_its_bound_datasource_and_metrics():
    from monitoring.grafana.generate_dashboards import build_scoped_wan_dashboard
    from services.wan_circuit_service import WAN_OVERVIEW_DIMENSIONS

    dashboard = build_scoped_wan_dashboard()
    targets = [target for panel in dashboard["panels"] for target in panel.get("targets", [])]
    assert {t["expr"] for t in targets if t.get("instant")} == {
        "nexora_wan_circuit_recent_alerts", *(metric for metric, _ in WAN_OVERVIEW_DIMENSIONS.values()),
    }
    assert len([t for t in targets if t.get("range")]) == 3
    assert all(t["datasource"]["uid"] == "${DS_WAN_SCOPED}" for t in targets)


def test_interface_utilization_prefers_high_speed_and_rejects_saturated_legacy_speed():
    expression = interface_speed_bps_expr('job="network_snmp"')

    assert "(ifHighSpeed{job=\"network_snmp\"} > 0) * 1000000" in expression
    assert f"or on({INTERFACE_JOIN_LABELS})" in expression
    assert "ifSpeed{job=\"network_snmp\"} < 4294967295" in expression


def test_interface_24h_p95_uses_pointwise_maximum_of_in_and_out(catalog):
    # 04 lists interfaces network-wide; the per-interface capacity profile lives in 09.
    for uid, panel_id in (
        ("nexora-interface-detail", 8),
    ):
        dashboard = catalog[uid][1]
        panel = _panels_by_id(dashboard)[panel_id]
        expression = panel["targets"][0]["expr"]

        assert "quantile_over_time(0.95, (max by (" in expression
        assert '"direction", "in"' in expression
        assert '"direction", "out"' in expression


def test_capacity_tables_explain_missing_values_and_show_24h_coverage(catalog):
    for uid, stats_id, capacity_id in (
        ("nexora-interface-detail", 8, 17),
    ):
        panels = _panels_by_id(catalog[uid][1])
        stats = panels[stats_id]["targets"][0]["expr"]
        assert "24h 有效样本覆盖率" in stats
        # Review #50: 24h stats use a join-free utilization subquery on a 5m
        # grid (matching the 5m rate window) instead of the full current
        # expression on a 1m grid.
        assert "count_over_time((vector(1))[24h:5m])" in stats
        assert "[24h:1m]" not in stats
        assert "缺少流量样本" in stats
        capacity = panels[capacity_id]
        assert "nexora_svi_carrier_capacity_unavailable" in capacity["targets"][0]["expr"]
        assert "nexora_svi_carrier_member_speed_bps" in capacity["targets"][0]["expr"]
        assert "nexora_svi_carrier_member_speed_unknown" in capacity["targets"][0]["expr"]
        assert "nexora_svi_carrier_member_speed_bps" not in stats
        columns = capacity["transformations"][0]["options"]["renameByName"]
        assert columns["capacity_status"] == "缺失原因"
        assert columns["member_ifName"] == "成员口"
        assert columns["member_state"] == "成员状态"
        assert any(
            prop["id"] == "mappings"
            and {"type": "value", "options": {"-1": {"text": "容量未知"}}} in prop["value"]
            for override in capacity["fieldConfig"]["overrides"]
            for prop in override["properties"]
        )
    for panel_id in (7, 8):
        assert "nexora_svi_carrier_capacity_unavailable" not in _panels_by_id(
            catalog["nexora-network-interface"][1]
        )[panel_id]["targets"][0]["expr"]


def test_dashboard_device_role_tables_map_english_roles_to_chinese(catalog):
    dashboard = catalog["nexora-interface-detail"][1]
    panel = _panels_by_id(dashboard)[8]
    role_override = next(
        override
        for override in panel["fieldConfig"]["overrides"]
        if override["matcher"] == {"id": "byName", "options": "设备角色"}
    )
    mapping = next(
        prop["value"]
        for prop in role_override["properties"]
        if prop["id"] == "mappings"
    )
    role_values = next(item["options"] for item in mapping if item["type"] == "value")

    assert role_values["distribution"]["text"] == "汇聚层"


def test_outbound_dashboard_reports_sample_age_and_capacity_coverage(catalog):
    dashboard = catalog["nexora-network-outbound"][1]
    panels = _panels_by_id(dashboard)

    sample_age = panels[15]
    sample_age_query = sample_age["targets"][0]["expr"]
    assert "max_over_time((timestamp(ifName{" in sample_age_query
    assert ")[6h:1m]" in sample_age_query
    assert "or vector(0)" not in sample_age_query
    assert sample_age["fieldConfig"]["defaults"]["noValue"] == "暂无采集数据"

    capacity_coverage = panels[16]
    capacity_query = capacity_coverage["targets"][0]["expr"]
    assert "ifHighSpeed" in capacity_query
    assert "ifSpeed" in capacity_query
    assert "count(ifName{" in capacity_query
    assert "or on()" in capacity_query

    guidance = panels[17]["options"]["content"]
    assert "0 b/s" in guidance
    assert "暂无采集数据" in guidance
    assert "未分类" in guidance

    device_variable = next(
        item for item in dashboard["templating"]["list"] if item["name"] == "device"
    )
    assert device_variable["current"]["selected"] is False
    assert device_variable["includeAll"] is False


@pytest.mark.parametrize(
    "query",
    [
        r'metric{label="right ) bracket ] brace } and quote: \" text", pattern=~"(?i)(edge|core)[(]"}',
        "sum(rate(metric[5m])) # ) ] } unmatched-looking comment\n + other_metric",
        r"metric{label=`literal ) ] }`}",
    ],
)
def test_delimiter_check_ignores_grouping_characters_inside_strings_regex_and_comments(
    query,
):
    validate_query_delimiters(query, "valid query")


@pytest.mark.parametrize(
    "query",
    [
        "sum(rate(metric[5m]))]",
        "sum(metric])",
        "sum(rate(metric[5m])",
        'metric{label="unterminated}',
    ],
)
def test_delimiter_check_rejects_unmatched_or_unclosed_grouping(query):
    with pytest.raises(ValueError, match="invalid query"):
        validate_query_delimiters(query, "invalid query")


def test_dashboard_validation_reports_the_bad_target_context():
    dashboard = {
        "uid": "invalid-dashboard",
        "title": "Invalid dashboard",
        "version": DASHBOARD_VERSION,
        "panels": [
            {
                "id": 41,
                "gridPos": {"x": 0, "y": 0, "w": 24, "h": 8},
                "targets": [{"expr": "sum(metric))", "refId": "A"}],
            }
        ],
    }

    with pytest.raises(ValueError, match=r"invalid\.json: panel 41/A"):
        validate_dashboard("invalid.json", dashboard)


def test_generator_validates_every_dashboard_before_writing_any_output(
    catalog, monkeypatch, tmp_path
):
    from monitoring.grafana import generate_dashboards

    valid_name, valid_dashboard = catalog["nexora-network-device"]
    invalid_name, invalid_dashboard = catalog["nexora-network-wireless"]
    invalid_dashboard = deepcopy(invalid_dashboard)
    bad_panel = _panels_by_id(invalid_dashboard)[4]
    bad_panel["targets"][0]["expr"] += ")"
    monkeypatch.setattr(generate_dashboards, "DASHBOARDS_DIR", tmp_path)
    monkeypatch.setattr(
        generate_dashboards, "build_dashboard_catalog",
        lambda *_args: [(valid_name, valid_dashboard), (invalid_name, invalid_dashboard)],
    )

    with pytest.raises(ValueError, match=r"nexora-network-wireless\.json: panel 4/A"):
        generate_dashboards.main([])
    assert list(tmp_path.iterdir()) == []


def test_interface_join_scopes_same_endpoint_index_by_asset_identity():
    rows = [
        {
            "tenant_id": "tenant-a",
            "asset_id": "asset-a",
            "instance": "192.0.2.10",
            "ifIndex": "7",
            "ifName": "GigabitEthernet0/1",
            "ifAlias": "WAN-A",
        },
        {
            "tenant_id": "tenant-b",
            "asset_id": "asset-b",
            "instance": "192.0.2.10",
            "ifIndex": "7",
            "ifName": "Ethernet1",
            "ifAlias": "WAN-B",
        },
    ]
    identity_labels = ("tenant_id", "asset_id", "instance", "ifIndex")

    def group_count(labels):
        groups = {}
        for row in rows:
            key = tuple(row[label] for label in labels)
            groups.setdefault(key, set()).add(row["ifAlias"])
        return groups

    legacy_groups = group_count(("instance", "ifIndex"))
    scoped_groups = group_count(identity_labels)
    assert max(map(len, legacy_groups.values())) == 2
    assert max(map(len, scoped_groups.values())) == 1

    query = filtered_interface_join('job="network_snmp"')
    scoped_key = "tenant_id, asset_id, instance, ifIndex"
    profile_labels = (
        "interface_role, utilization_warn_pct, utilization_high_pct, "
        "utilization_critical_pct"
    )
    assert f"on({scoped_key}) group_left(ifAlias)" in query
    assert f"on({scoped_key}) group_left(ifName, ifAlias, {profile_labels})" in query
    assert f"max by ({scoped_key}, ifName, {profile_labels})" in query
    assert f"max by ({scoped_key}, ifAlias)" in query

    rate_query = interface_rate_sum(
        ["ifHCInOctets"], 'job="network_snmp"', query
    )
    assert "sum by (tenant_id, asset_id, instance," in rate_query


def test_interface_profile_filter_is_confined_to_ifname_metadata(catalog):
    profile_labels = (
        "interface_role",
        "utilization_warn_pct",
        "utilization_high_pct",
        "utilization_critical_pct",
    )
    group_left_labels = ", ".join(("ifName", "ifAlias", *profile_labels))
    identity = "tenant_id, asset_id, instance, ifIndex"

    for uid in ("nexora-network-interface", "nexora-interface-detail"):
        dashboard = catalog[uid][1]
        expressions = [
            target.get("expr", "")
            for panel in iter_panels(dashboard.get("panels", []))
            for target in panel.get("targets", [])
        ]
        joined = [
            expression
            for expression in expressions
            if f"group_left({group_left_labels})" in expression
        ]
        assert joined, f"{uid} has no interface profile joins"

        for expression in joined:
            assert f"on({identity}) group_left({group_left_labels})" in expression
            assert f"max by ({identity}, ifName, {', '.join(profile_labels)})" in expression
            selectors = _prometheus_selectors(expression)
            name_metadata = [
                matchers for metric, matchers in selectors if metric == "ifName"
            ]
            assert any(
                _has_label_matcher(matchers, "interface_role")
                for matchers in name_metadata
            ), f"{uid} does not filter ifName metadata by interface_role"

            for metric, matchers in selectors:
                if metric == "ifName":
                    continue
                assert not any(
                    _has_label_matcher(matchers, label)
                    for label in profile_labels
                ), f"{uid} filters raw {metric or 'metric'} samples by profile labels"


def test_counter_rate_family_deduplicates_hc_and_legacy_label_variants():
    selector = 'job="network_snmp"'
    query = counter_rate_expr("ifHCInOctets", "ifInOctets", selector)
    identity_labels = ("tenant_id", "asset_id", "instance", "ifIndex")
    hc_labels = {
        "tenant_id": "tenant-a",
        "asset_id": "asset-a",
        "instance": "192.0.2.10",
        "hostname": "edge-01",
        "site_name": "site-1",
        "vendor": "Example",
        "role": "switch",
        "ifIndex": "7",
        "ifName": "GigabitEthernet0/1",
        "ifAlias": "uplink",
        "interface_role": "wan",
        "utilization_warn_pct": "60",
        "utilization_high_pct": "75",
        "utilization_critical_pct": "90",
    }
    legacy_labels = {
        **hc_labels,
        "hostname": "renamed-edge",
        "site_name": "legacy-site-label",
        "vendor": "legacy-vendor-label",
        "ifName": "Ethernet1",
        "ifAlias": "legacy-uplink",
        "interface_role": "unclassified",
        "utilization_warn_pct": "50",
    }

    # PromQL `or on(identity)` must keep HC's complete presentation labels and
    # suppress the legacy series for the same stable interface key, even when
    # every optional lookup/profile label differs. If HC is absent, the legacy
    # series remains the fallback with its own labels intact.
    assert hc_labels != legacy_labels
    assert tuple(hc_labels[label] for label in identity_labels) == tuple(
        legacy_labels[label] for label in identity_labels
    )

    def or_on_identity(left, right):
        left_keys = {
            tuple(row[label] for label in identity_labels)
            for row in left
        }
        return [*left, *[
            row for row in right
            if tuple(row[label] for label in identity_labels) not in left_keys
        ]]

    assert or_on_identity([hc_labels], [legacy_labels]) == [hc_labels]
    assert or_on_identity([], [legacy_labels]) == [legacy_labels]

    identity_matcher = "tenant_id, asset_id, instance, ifIndex"
    assert (
        f"rate(ifHCInOctets{{{selector}}}[5m]) or on({identity_matcher}) "
        f"rate(ifInOctets{{{selector}}}[5m])"
    ) in query


def test_overview_and_wireless_share_the_client_query_without_zero_fallback(catalog):
    overview = _panels_by_id(catalog["nexora-network-overview"][1])
    wireless = _panels_by_id(catalog["nexora-network-wireless"][1])

    overview_query = overview[4]["targets"][0]["expr"]
    wireless_query = wireless[4]["targets"][0]["expr"]

    assert overview_query == wireless_query
    assert 'source_type=~"librenms_rule|librenms_mib_rule"' in overview_query
    assert 'component_class="wireless_controller",sensor_class="clients"' in overview_query
    assert 'component_class="wireless_ssid",sensor_class="clients"' in overview_query
    assert "or on(site_name,vendor,role,hostname)" in overview_query
    assert "unless on(site_name,vendor,role,hostname)" not in overview_query
    assert "vector(0)" not in overview_query


def test_platform_container_last_seen_uses_epoch_milliseconds_for_grafana(catalog):
    platform = _panels_by_id(catalog["nexora-platform-health"][1])
    panel = platform[20]

    assert panel["targets"][0]["expr"] == (
        'max by (name) (container_last_seen{name!=""}) * 1000'
    )
    timestamp_units = [
        prop["value"]
        for override in panel["fieldConfig"]["overrides"]
        for prop in override["properties"]
        if prop.get("id") == "unit"
    ]
    assert "dateTimeAsIso" in timestamp_units


def test_platform_scrape_failure_stat_shows_zero_without_masking_missing_samples(catalog):
    platform = _panels_by_id(catalog["nexora-platform-health"][1])
    endpoints = platform[1]
    query = next(target["expr"] for target in endpoints["targets"] if target["legendFormat"] == "失败")

    assert query == (
        'sum(up{job=~"platform_api|platform_hardware_inventory|platform_victoriametrics|platform_vmagent|'
        'platform_snmp_exporter|platform_grafana|platform_cadvisor|platform_postgres_exporter"} == bool 0)'
    )
    assert "vector(0)" not in query
    assert "无样本时仍显示暂无数据" in endpoints["description"]
    assert [target["legendFormat"] for target in endpoints["targets"]] == ["在线", "失败", "总数"]


def test_platform_health_failure_selector_includes_hardware_inventory(catalog):
    platform = _panels_by_id(catalog["nexora-platform-health"][1])
    failure_query = next(target["expr"] for target in platform[1]["targets"] if target["legendFormat"] == "失败")

    assert 'platform_hardware_inventory' in failure_query


def test_platform_health_exposes_metric_source_query_status_and_coverage(catalog):
    platform = _panels_by_id(catalog["nexora-platform-health"][1])
    expressions = {
        target.get("expr", "")
        for panel in platform.values()
        for target in panel.get("targets", [])
    }

    expected_metrics = {
        "nexora_metrics_source_up",
        "nexora_metrics_source_last_success_timestamp_seconds",
        "nexora_metrics_source_duration_seconds",
        "nexora_metrics_source_query_coverage_ratio",
        "nexora_metrics_source_error",
    }
    missing = {
        metric
        for metric in expected_metrics
        if not any(metric in expression for expression in expressions)
    }
    assert not missing, f"Platform Health is missing metric source health panels: {missing}"
    last_success_panel = platform[23]
    mapping_values = [
        prop.get("value")
        for override in last_success_panel.get("fieldConfig", {}).get("overrides", [])
        for prop in override.get("properties", [])
        if prop.get("id") == "mappings"
    ]
    assert any("尚未成功" in str(value) for value in mapping_values)


def test_postgres_performance_uses_verified_metrics_and_bounded_queryid_topk(catalog):
    dashboard = catalog["nexora-postgres-performance"][1]
    panels = _panels_by_id(dashboard)

    assert panels[1]["targets"][0]["expr"] == (
        'min(up{job="platform_postgres_exporter"})'
    )
    assert panels[2]["targets"][0]["expr"] == (
        'min(pg_scrape_collector_success{job="platform_postgres_exporter",'
        'collector="stat_statements"})'
    )
    expected_health_thresholds = [
        {"color": "#64748B", "value": None},
        {"color": "#F43F5E", "value": 0},
        {"color": "#22C55E", "value": 1},
    ]
    for panel_id in (1, 2):
        assert panels[panel_id]["fieldConfig"]["defaults"]["thresholds"]["steps"] == (
            expected_health_thresholds
        )
    assert "pg_stat_statements_calls_total" in panels[3]["targets"][0]["expr"]
    assert "pg_stat_statements_seconds_total" in panels[4]["targets"][0]["expr"]
    assert "pg_stat_statements_rows_total" in panels[6]["targets"][0]["expr"]
    cache_query = panels[7]["targets"][0]["expr"]
    assert "pg_stat_database_blks_hit" in cache_query
    assert "pg_stat_database_blks_read" in cache_query
    assert "单条 SQL" in panels[7]["description"]

    top_queries = [
        panels[10]["targets"][0]["expr"],
        panels[11]["targets"][0]["expr"],
    ]
    for query in top_queries:
        assert query.startswith("topk(10,")
        assert "sum by (datname, user, queryid)" in query
        assert "pg_stat_statements_query_id" not in query
        assert not re.search(r"(?<![A-Za-z0-9_])query\s*(?:=|=~|!=|!~)", query)

    reset_note = panels[12]["options"]["content"]
    assert "pg_stat_statements_reset()" in reset_note
    assert "无法显示具体重置时点" in reset_note


@pytest.mark.parametrize(
    ("panel_id", "metric"),
    [
        (9, "nexora_hw_cpu_usage_percent"),
        (10, "nexora_hw_memory_usage_percent"),
        (11, "nexora_hw_temperature_celsius"),
    ],
)
def test_overview_hardware_coverage_counts_native_samples_without_snmp_exporter_gate(
    catalog, panel_id, metric
):
    # Coverage cards moved from the 01 overview to 05 collection health.
    assert panel_id not in _panels_by_id(catalog["nexora-network-overview"][1])
    health = _panels_by_id(catalog["nexora-monitoring-health"][1])
    query = health[panel_id]["targets"][0]["expr"]

    assert query == f'count(count by (asset_id) ({metric}{{asset_id!=""}}))'
    assert 'up{job="network_snmp"' not in query
    assert "vector(0)" not in query


def test_overview_cpu_top10_keeps_cross_source_semantics_separate(catalog):
    overview = _panels_by_id(catalog["nexora-network-overview"][1])
    panel = overview[15]
    query = panel["targets"][0]["expr"]

    source_identity = (
        "tenant_id, asset_id, hostname, site_name, vendor, role, "
        "source_type, data_origin, component_class, window"
    )
    assert f"max by ({source_identity})" in query
    organize = next(
        item["options"]
        for item in panel["transformations"]
        if item.get("id") == "organize"
    )
    rename = organize["renameByName"]
    assert rename["source_type"] == "指标来源"
    assert rename["data_origin"] == "数据来源"
    assert rename["component_class"] == "组件范围"
    assert rename["window"] == "采样窗口"


@pytest.mark.parametrize(
    ("panel_id", "component_class", "expected_vendor_matchers"),
    # Review P1 #56: panel 12 reads radio client rows (wireless_bss is never emitted).
    [(12, "wireless_radio", 1), (13, "wireless_ssid", 2)],
)
def test_wireless_ssid_and_bss_queries_use_only_the_selected_vendor(
    catalog, panel_id, component_class, expected_vendor_matchers
):
    wireless = _panels_by_id(catalog["nexora-network-wireless"][1])
    query = wireless[panel_id]["targets"][0]["expr"]

    assert f'component_class="{component_class}"' in query
    vendor_matchers = re.findall(r'\bvendor\s*=~\s*"([^"]+)"', query)
    assert vendor_matchers == ["$vendor"] * expected_vendor_matchers
    assert not re.search(r"huawei|h3c|comware", query, re.IGNORECASE)

    if panel_id == 13:
        bss_component = 'component_class="wireless_bss"'
        ssid_component = 'component_class="wireless_ssid"'
        identity_labels = f"{WIRELESS_DEVICE_LABELS},ssid"
        assert query.startswith("topk(20, ")
        assert ssid_component in query and bss_component in query
        assert query.index(ssid_component) < query.index(bss_component)
        assert 'ssid!=""' in query
        assert f"or on({identity_labels})" in query
        assert 'hwWlanCurAssocUserNum{' not in query
        assert 'hh3cDot11CurrAssocUserNum{' not in query


def test_device_hardware_trends_use_compact_legends_and_keep_sensor_query_scope(
    catalog,
):
    device = _panels_by_id(catalog["nexora-network-device"][1])
    expected_metrics = {
        8: "nexora_hw_cpu_usage_percent",
        9: "nexora_hw_memory_usage_percent",
        10: "nexora_hw_temperature_celsius",
        12: "nexora_hw_power_watts",
        27: "nexora_hw_optical_power_dbm",
        32: "nexora_hw_fan_speed_percent",
    }
    for removed_id in (11, 13, 14, 15, 16, 17, 18, 26, 30, 31, 33, 902):
        assert removed_id not in device

    for panel_id, metric in expected_metrics.items():
        panel = device[panel_id]
        assert panel["options"]["legend"] == {
            "displayMode": "list",
            "placement": "bottom",
            "showLegend": True,
            "calcs": [],
        }
        assert len(panel["targets"]) == 1
        target = panel["targets"][0]
        query = target["expr"]

        assert target["refId"] == "A"
        assert metric in query
        assert 'asset_id="$asset_id"' in query
        assert 'asset_id!=""' in query
        assert "group_left(sensor_name, group, index, component_class" in query
        assert "{{sensor_name}} · {{group}}" in target["legendFormat"]

        if panel_id == 8:
            assert query.startswith("topk(10, ")
        else:
            assert query.startswith("max by (")

    assert device[32]["fieldConfig"]["defaults"]["unit"] == "percent"
    assert device[27]["fieldConfig"]["defaults"]["custom"]["fillOpacity"] == 0
    assert device[27]["fieldConfig"]["overrides"] == []


def test_uptime_and_if_last_change_queries_cover_the_900_second_system_scrape(catalog):
    device = _panels_by_id(catalog["nexora-network-device"][1])
    uptime_query = device[2]["targets"][0]["expr"]
    assert "last_over_time(sysUpTime{" in uptime_query
    assert "[20m])" in uptime_query
    assert "time() - timestamp(last_over_time(sysUpTime{" in uptime_query
    assert re.search(r"\* 100\) < 4294967296\)+ / 100$", uptime_query)

    for dashboard_name in ("nexora-interface-detail",):
        expressions = [
            target.get("expr", "")
            for panel in _panels_by_id(catalog[dashboard_name][1]).values()
            for target in panel.get("targets", [])
            if "sysUpTime" in target.get("expr", "")
        ]
        assert expressions, dashboard_name
        assert all(
            "last_over_time(sysUpTime{" in expr
            and "[20m])" in expr
            and "time() - timestamp(last_over_time(sysUpTime{" in expr
            and "< 4294967296" in expr
            for expr in expressions
        )


def test_wan_circuit_dashboard_opens_on_filtered_overview(catalog):
    dashboard = catalog["nexora-wan-circuits"][1]
    variables = dashboard["templating"]["list"]
    assert [item["name"] for item in variables] == [
        "site", "provider", "service_type", "link_role", "health", "keyword", "circuit",
    ]
    by_name = {item["name"]: item for item in variables}
    # Each filter only offers values left by the filters before it.
    assert 'site_name=~"$site"' in by_name["provider"]["definition"]
    assert 'link_role=~"$link_role"' in by_name["health"]["definition"]
    assert by_name["keyword"]["type"] == "textbox"
    circuit_query = by_name["circuit"]["definition"]
    assert 'circuit_id="__unset__"' in circuit_query and 'health=~"$health"' in circuit_query
    assert '${keyword:regex}' in circuit_query

    panels = _panels_by_id(dashboard)
    overview = panels[44]
    assert overview["type"] == "table" and overview["gridPos"]["y"] == 0
    assert all(panels[pid]["gridPos"]["y"] >= overview["gridPos"]["h"] for pid in (37, 38, 39, 43, 60, 62))
    exprs = {target["refId"]: target["expr"] for target in overview["targets"]}
    assert all('site_name=~"$site"' in expr for expr in exprs.values())
    assert all("group_right()" in exprs[ref] for ref in "BCDEFH")
    assert overview["transformations"][0] == {"id": "joinByField", "options": {"byField": "circuit_id", "mode": "outer"}}
    links = [prop for override in overview["fieldConfig"]["overrides"] if override["matcher"]["options"] == "线路"
             for prop in override["properties"] if prop["id"] == "links"]
    assert "var-circuit=${__data.fields[\"circuit_id\"]}" in links[0]["value"][0]["url"]
    assert panels[38]["fieldConfig"]["defaults"]["noValue"] == "未选线路或暂无采样"
    null_texts = {mapping["options"]["result"]["text"] for mapping in panels[38]["fieldConfig"]["defaults"]["mappings"]
                  if mapping["type"] == "special"}
    assert null_texts == {"暂无采集数据"}


def test_wan_circuit_dashboard_names_both_endpoints_in_chinese(catalog):
    dashboard = catalog["nexora-wan-circuits"][1]
    panels = _panels_by_id(dashboard)
    renames = panels[44]["transformations"][1]["options"]["renameByName"]
    assert {renames[key] for key in ("a_device", "a_interface", "z_device", "z_interface")} == {
        "A 端设备", "A 端接口", "Z 端设备", "Z 端接口",
    }
    for panel_id in (38, 39):
        assert panels[panel_id]["targets"][0]["legendFormat"] == "{{device_name}} · {{interface_name}}"
        texts = {option["text"] for mapping in panels[panel_id]["fieldConfig"]["defaults"]["mappings"]
                 if mapping["type"] == "value" for option in mapping["options"].values()}
        assert texts == {"UP", "DOWN"}
    assert all("{{device_name}}" in target["legendFormat"] for target in panels[37]["targets"])
    assert panels[60]["title"] == "往返时延与响应时延" and panels[62]["title"] == "往返时延抖动"
    ascii_titles = [panel["title"] for panel in panels.values() if panel["title"].isascii()]
    assert not ascii_titles


def test_dashboard_links_to_nexora_escape_the_grafana_sub_path(catalog):
    nexora_links = [
        (uid, link) for uid, (_, dashboard) in catalog.items() for link in dashboard.get("links") or []
        if "/grafana/" not in link["url"]
    ]
    assert nexora_links
    for uid, link in nexora_links:
        # A leading "/" would be prefixed with /grafana and open Grafana's 404 page.
        assert link["url"].startswith("../../../monitor/"), (uid, link["title"])
        assert link["targetBlank"] is True, (uid, link["title"])
    circuits = {link["title"]: link["url"] for link in catalog["nexora-wan-circuits"][1]["links"]}
    assert circuits["专线告警明细"] == "../../../monitor/outbound?view=alerts"
    assert circuits["返回 Nexora 监控"] == "../../../monitor/dashboards?dashboard=nexora-wan-circuits"
