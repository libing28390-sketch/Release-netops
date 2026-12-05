from __future__ import annotations

import re

from services.monitoring_compiler import render_vmagent_config


def _thresholds_for_profile(profile: dict[str, object]) -> dict[str, str]:
    config = render_vmagent_config(interface_profiles=[profile])
    network_job = next(
        job for job in config["scrape_configs"] if job["job_name"] == "network_snmp"
    )
    identity = (
        f"ifName;{profile['tenant_id']};{profile['asset_id']};"
        f"{profile['if_index']}"
    )
    source_labels = ["__name__", "tenant_id", "asset_id", "ifIndex"]
    labels = {
        "utilization_warn_pct",
        "utilization_high_pct",
        "utilization_critical_pct",
    }
    return {
        rule["target_label"]: rule["replacement"]
        for rule in network_job["metric_relabel_configs"]
        if rule.get("target_label") in labels
        and rule.get("source_labels") == source_labels
        and re.fullmatch(rule["regex"], identity)
    }


def test_cmdb_interface_threshold_update_changes_vmagent_profile_projection() -> None:
    base_profile = {
        "tenant_id": "tenant-1",
        "asset_id": "asset-1",
        "if_index": 7,
        "interface_name": "GigabitEthernet0/0/1",
        "interface_role": "wan",
        "utilization_warn_pct": 65,
        "utilization_high_pct": 80,
        "utilization_critical_pct": 92,
    }
    updated_profile = {
        **base_profile,
        "utilization_warn_pct": 70,
        "utilization_high_pct": 85,
        "utilization_critical_pct": 95,
    }

    assert _thresholds_for_profile(base_profile) == {
        "utilization_warn_pct": "65",
        "utilization_high_pct": "80",
        "utilization_critical_pct": "92",
    }
    assert _thresholds_for_profile(updated_profile) == {
        "utilization_warn_pct": "70",
        "utilization_high_pct": "85",
        "utilization_critical_pct": "95",
    }
