from __future__ import annotations

import re

import pytest

from services.monitoring_compiler import render_vmagent_config


PROFILE_LABELS = (
    "interface_role",
    "utilization_warn_pct",
    "utilization_high_pct",
    "utilization_critical_pct",
)


def _apply_metric_relabel_rules(sample: dict[str, str], rules: list[dict]) -> dict[str, str]:
    """Apply the replace rules emitted by the compiler to one sample."""
    labels = dict(sample)
    for rule in rules:
        source_labels = rule.get("source_labels", [])
        joined = rule.get("separator", ";").join(labels.get(name, "") for name in source_labels)
        if not re.fullmatch(rule.get("regex", ".*"), joined):
            continue
        if rule.get("action", "replace") == "replace":
            labels[rule["target_label"]] = rule.get("replacement", "")
    return labels


def _network_rules(profiles: list[dict]) -> list[dict]:
    config = render_vmagent_config(interface_profiles=profiles)
    network_job = next(job for job in config["scrape_configs"] if job["job_name"] == "network_snmp")
    return network_job["metric_relabel_configs"]


def _profile_identity_sample(**overrides: str) -> dict[str, str]:
    return {
        "__name__": "ifName",
        "ifName": "RenamedPort",
        "tenant_id": "tenant-east",
        "asset_id": "asset-17",
        "ifIndex": "7",
        **overrides,
    }


def _profile() -> dict[str, object]:
    return {
        "tenant_id": "tenant-east",
        "asset_id": "asset-17",
        "if_index": 7,
        # The current SNMP ifName value can change; identity is ifIndex-based.
        "interface_name": "OldPortName",
        "interface_role": "wan",
        "utilization_warn_pct": 65,
        "utilization_high_pct": 80,
        "utilization_critical_pct": 95,
    }


def test_profile_labels_match_ifname_by_tenant_asset_and_ifindex() -> None:
    rules = _network_rules([_profile()])

    matched = _apply_metric_relabel_rules(_profile_identity_sample(), rules)
    assert {key: matched[key] for key in PROFILE_LABELS} == {
        "interface_role": "wan",
        "utilization_warn_pct": "65",
        "utilization_high_pct": "80",
        "utilization_critical_pct": "95",
    }

    for changed_identity in (
        {"tenant_id": "tenant-west"},
        {"asset_id": "asset-18"},
        {"ifIndex": "8"},
    ):
        unmatched = _apply_metric_relabel_rules(_profile_identity_sample(**changed_identity), rules)
        assert {key: unmatched[key] for key in PROFILE_LABELS} == {
            "interface_role": "unclassified",
            "utilization_warn_pct": "60",
            "utilization_high_pct": "75",
            "utilization_critical_pct": "90",
        }


def test_counter_metrics_do_not_receive_interface_profile_labels() -> None:
    rules = _network_rules([_profile()])
    counter = _apply_metric_relabel_rules(
        _profile_identity_sample(__name__="ifHCInOctets"),
        rules,
    )

    assert not any(label in counter for label in PROFILE_LABELS)


def test_conflicting_profiles_for_same_identity_keep_default_labels() -> None:
    profile = _profile()
    conflicting_profile = {**profile, "interface_role": "uplink", "utilization_warn_pct": 70}
    labels = _apply_metric_relabel_rules(
        _profile_identity_sample(),
        _network_rules([profile, conflicting_profile]),
    )

    assert {key: labels[key] for key in PROFILE_LABELS} == {
        "interface_role": "unclassified",
        "utilization_warn_pct": "60",
        "utilization_high_pct": "75",
        "utilization_critical_pct": "90",
    }


@pytest.mark.parametrize("if_index", [None, 0, -1, 1.5, "1.5"])
def test_missing_or_invalid_ifindex_keeps_default_labels(if_index: object) -> None:
    profile = _profile()
    if if_index is None:
        profile.pop("if_index")
    else:
        profile["if_index"] = if_index

    labels = _apply_metric_relabel_rules(
        _profile_identity_sample(),
        _network_rules([profile]),
    )

    assert {key: labels[key] for key in PROFILE_LABELS} == {
        "interface_role": "unclassified",
        "utilization_warn_pct": "60",
        "utilization_high_pct": "75",
        "utilization_critical_pct": "90",
    }
