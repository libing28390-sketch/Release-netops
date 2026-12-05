import json
from pathlib import Path

from monitoring.grafana.generate_dashboards import build_dashboard_catalog


DASHBOARD_DIR = Path("monitoring/grafana/dashboards")


def test_generated_dashboard_catalog_defaults_to_one_minute_refresh():
    dashboards = build_dashboard_catalog()
    assert len(dashboards) == 14
    assert {dashboard["uid"] for _, dashboard in dashboards} >= {
        "nexora-telemetry-realtime"
    }
    assert {filename for filename, _ in dashboards} == {
        path.name for path in DASHBOARD_DIR.glob("*.json")
    }

    wrong_defaults = {
        filename: dashboard.get("refresh")
        for filename, dashboard in dashboards
        if dashboard.get("refresh") != "1m"
    }
    assert not wrong_defaults, f"Generated dashboard refresh defaults differ: {wrong_defaults}"


def test_all_fourteen_checked_in_dashboards_default_to_one_minute_refresh():
    dashboard_paths = sorted(DASHBOARD_DIR.glob("*.json"))
    assert len(dashboard_paths) == 14

    wrong_defaults = {}
    for path in dashboard_paths:
        dashboard = json.loads(path.read_text(encoding="utf-8"))
        if dashboard.get("refresh") != "1m":
            wrong_defaults[path.name] = dashboard.get("refresh")

    assert not wrong_defaults, f"Checked-in dashboard refresh defaults differ: {wrong_defaults}"
