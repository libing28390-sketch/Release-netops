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


def test_interface_error_and_discard_rates_hide_zero_packet_denominator() -> None:
    catalog = _catalog()

    for uid, panel_id in (
        ("nexora-network-interface", 9),
        ("nexora-interface-detail", 11),
    ):
        query = _panels(catalog[uid])[panel_id]["targets"][0]["expr"]
        assert "clamp_min" not in query
        assert "ifHCInBroadcastPkts" in query
        assert "ifHCOutBroadcastPkts" in query
        assert " > 0" in query


def test_status_changes_are_not_mislabeled_as_flaps() -> None:
    catalog = _catalog()

    for uid in ("nexora-network-interface", "nexora-interface-detail"):
        panel = _panels(catalog[uid])[12]
        assert "Flap" not in panel["title"]
        assert "采样观测到的接口状态变化" in panel["title"]
        assert "changes(ifOperStatus" in panel["targets"][0]["expr"]
        assert "未观测" in panel["description"]


def test_postgres_ratios_return_no_data_for_zero_denominators() -> None:
    panels = _panels(_catalog()["nexora-postgres-performance"])

    average_latency = panels[5]["targets"][0]["expr"]
    assert "pg_stat_statements_calls_total" in average_latency
    assert "> 0" in average_latency

    cache_hit_rate = panels[7]["targets"][0]["expr"]
    assert "pg_stat_database_blks_hit" in cache_hit_rate
    assert "pg_stat_database_blks_read" in cache_hit_rate
    assert "> 0" in cache_hit_rate

    top_average_latency = panels[11]["targets"][0]["expr"]
    assert "pg_stat_statements_calls_total" in top_average_latency
    assert "and on(datname, user, queryid)" in top_average_latency
    assert "> 0" in top_average_latency


def test_overview_throughput_label_discloses_observed_interface_scope() -> None:
    panel = _panels(_catalog()["nexora-network-overview"])[7]

    assert "采集接口" in panel["title"]
    assert "可能重复" in panel["description"]
    assert "业务净流量" in panel["description"]
