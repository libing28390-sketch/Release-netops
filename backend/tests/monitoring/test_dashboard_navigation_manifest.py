from __future__ import annotations

import builtins
import json
from pathlib import Path

import yaml

from monitoring.grafana.generate_dashboards import (
    FRONTEND_DASHBOARD_NAVIGATION_PATH,
    PRESENTATION_CONFIG_PATH,
    build_dashboard_catalog,
    build_frontend_dashboard_navigation,
    main,
    render_frontend_dashboard_navigation,
)


def test_frontend_dashboard_catalog_is_generated_from_the_v2_manifest() -> None:
    navigation = build_frontend_dashboard_navigation()
    presentation = json.loads(PRESENTATION_CONFIG_PATH.read_text(encoding="utf-8"))
    source_uids = set(presentation["dashboards"])
    excluded_uids = set(presentation["frontend_navigation"]["excluded_from_navigation"])
    dashboard_uids = [dashboard["uid"] for dashboard in navigation["dashboards"]]

    assert navigation["defaultRefreshRate"] == "1m"
    assert len(navigation["categories"]) == 5
    assert len(dashboard_uids) == 13
    assert len(dashboard_uids) == len(set(dashboard_uids))
    assert set(dashboard_uids) == source_uids - excluded_uids
    assert excluded_uids == {"nexora-interface-detail"}
    assert FRONTEND_DASHBOARD_NAVIGATION_PATH.read_text(encoding="utf-8") == (
        render_frontend_dashboard_navigation(navigation)
    )


def test_manifest_time_ranges_are_applied_to_generated_dashboard_json() -> None:
    presentation = json.loads(PRESENTATION_CONFIG_PATH.read_text(encoding="utf-8"))
    expected_ranges = {
        dashboard["uid"]: dashboard["default_time_range"]
        for category in presentation["frontend_navigation"]["categories"]
        for dashboard in category["dashboards"]
    }
    generated = {dashboard["uid"]: dashboard for _, dashboard in build_dashboard_catalog()}

    wrong_defaults = {
        uid: (generated[uid].get("time", {}).get("from"), f"now-{time_range}")
        for uid, time_range in expected_ranges.items()
        if generated[uid].get("time", {}).get("from") != f"now-{time_range}"
    }

    assert not wrong_defaults, f"Generated dashboard time ranges differ from the V2 manifest: {wrong_defaults}"


def test_git_managed_provider_is_read_only_and_keeps_deletion_policy() -> None:
    provisioning_path = Path("monitoring/grafana/provisioning/dashboards/nexora.yml")
    provisioning = yaml.safe_load(provisioning_path.read_text(encoding="utf-8"))
    provider = provisioning["providers"][0]

    assert provider["allowUiUpdates"] is False
    assert provider["disableDeletion"] is False


def _snapshot_dashboard_artifacts(dashboard_dir: Path, navigation_path: Path) -> dict[str, bytes]:
    snapshot = {
        path.name: path.read_bytes()
        for path in sorted(dashboard_dir.glob("*.json"))
    }
    snapshot[navigation_path.name] = navigation_path.read_bytes()
    return snapshot


def _forbid_check_mode_writes(monkeypatch) -> None:
    def reject_write(*args, **kwargs):
        raise AssertionError("Dashboard check mode attempted a filesystem write")

    original_open = builtins.open

    def reject_write_open(file, mode="r", *args, **kwargs):
        if any(flag in mode for flag in ("w", "a", "x", "+")):
            raise AssertionError("Dashboard check mode attempted to open a file for writing")
        return original_open(file, mode, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", reject_write)
    monkeypatch.setattr(Path, "mkdir", reject_write)
    monkeypatch.setattr(builtins, "open", reject_write_open)


def test_check_mode_does_not_write_clean_dashboard_artifacts(tmp_path, monkeypatch) -> None:
    dashboard_dir = tmp_path / "dashboards"
    navigation_path = tmp_path / "grafana_dashboard_navigation.ts"
    monkeypatch.setattr("monitoring.grafana.generate_dashboards.DASHBOARDS_DIR", dashboard_dir)
    monkeypatch.setattr(
        "monitoring.grafana.generate_dashboards.FRONTEND_DASHBOARD_NAVIGATION_PATH",
        navigation_path,
    )

    main([])
    before = _snapshot_dashboard_artifacts(dashboard_dir, navigation_path)
    _forbid_check_mode_writes(monkeypatch)

    result = main(["--check"])

    assert result == 0
    assert _snapshot_dashboard_artifacts(dashboard_dir, navigation_path) == before


def test_check_mode_detects_all_json_and_frontend_drift_without_writing(tmp_path, monkeypatch, capsys) -> None:
    dashboard_dir = tmp_path / "dashboards"
    navigation_path = tmp_path / "grafana_dashboard_navigation.ts"
    monkeypatch.setattr("monitoring.grafana.generate_dashboards.DASHBOARDS_DIR", dashboard_dir)
    monkeypatch.setattr(
        "monitoring.grafana.generate_dashboards.FRONTEND_DASHBOARD_NAVIGATION_PATH",
        navigation_path,
    )

    main([])
    for path in dashboard_dir.glob("*.json"):
        path.write_bytes(path.read_bytes() + b" ")
    navigation_path.write_bytes(navigation_path.read_bytes() + b" ")
    before = _snapshot_dashboard_artifacts(dashboard_dir, navigation_path)
    _forbid_check_mode_writes(monkeypatch)

    result = main(["--check"])

    output = capsys.readouterr().out
    assert result == 1
    assert all(name in output for name in before)
    assert len([name for name in before if name.endswith(".json")]) == 14
    assert _snapshot_dashboard_artifacts(dashboard_dir, navigation_path) == before


def test_check_mode_does_not_create_missing_output_paths(tmp_path, monkeypatch) -> None:
    dashboard_dir = tmp_path / "dashboards"
    navigation_path = tmp_path / "generated" / "grafana_dashboard_navigation.ts"
    monkeypatch.setattr("monitoring.grafana.generate_dashboards.DASHBOARDS_DIR", dashboard_dir)
    monkeypatch.setattr(
        "monitoring.grafana.generate_dashboards.FRONTEND_DASHBOARD_NAVIGATION_PATH",
        navigation_path,
    )

    result = main(["--check"])

    assert result == 1
    assert not dashboard_dir.exists()
    assert not navigation_path.parent.exists()
