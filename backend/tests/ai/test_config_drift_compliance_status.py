"""Regression tests for scoped drift and compliance conclusions."""

from __future__ import annotations

import json
import uuid

import pytest

from ai.services import copilot_scope
from ai.services.module_bus import _query_config_drift_or_compliance, execute_module_bus_query
from services.rack_scope_service import RackScope


def _insert_device(connection, device_id: str, hostname: str, site_id: str = "") -> None:
    connection.execute(
        "INSERT INTO devices (id, hostname, site, site_id) VALUES (?, ?, ?, ?)",
        (device_id, hostname, site_id, site_id),
    )


def _insert_drift(connection, device_id: str, hostname: str, status: str, checked_at: str) -> None:
    connection.execute(
        "INSERT INTO config_drift_results "
        "(id, hostname, device_id, drift_status, checked_at) VALUES (?, ?, ?, ?, ?)",
        (f"drift-{uuid.uuid4().hex[:8]}", hostname, device_id, status, checked_at),
    )


@pytest.fixture(autouse=True)
def _bind_global_scope_for_legacy_unit_calls():
    with copilot_scope.use_scope(RackScope()):
        yield


def test_never_scanned_device_is_unknown_not_compliant(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-UNKNOWN")
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "config_drift", {"device": {"id": device_id}, "scope_label": "SW-UNKNOWN"}
    )
    assert report["drift_status"] == "unknown"
    assert report["status"] == "empty"
    assert "扫描覆盖不完整" in report["summary"]
    assert "配置一致" not in report["summary"]


def test_latest_clean_scan_is_not_current_compliance_without_freshness_policy(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-CLEAN")
        _insert_drift(connection, device_id, "SW-CLEAN", "drifted", "2026-11-26T10:00:00+00:00")
        _insert_drift(connection, device_id, "SW-CLEAN", "compliant", "2026-11-27T10:00:00+00:00")
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "config_drift", {"device": {"id": device_id}, "scope_label": "SW-CLEAN"}
    )
    assert report["drift_status"] == "unknown"
    assert report["status"] == "unknown"
    assert report["freshness"] == "unknown"
    assert report["observed_at"] == "2026-11-27T10:00:00+00:00"
    assert report["coverage"] == {"expected": 1, "checked": 1}
    assert "未发现漂移" in report["summary"]
    assert "当前状态未知" in report["summary"]
    assert "freshness" not in report["summary"].lower()


def test_unbound_scope_denies_drift_query(isolated_db):
    token = copilot_scope._CURRENT_SCOPE.set(None)
    try:
        report = _query_config_drift_or_compliance("config_drift", {"device": None})
    finally:
        copilot_scope._CURRENT_SCOPE.reset(token)
    assert report["status"] == "denied"
    assert report["denied"] is True
    assert report["scope_status"] == "unknown"
    assert report["error_code"] == "scope_unbound"
    assert report["citations"] == []


def test_latest_error_scan_is_unknown_and_not_reported_as_drift(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-ERROR")
        _insert_drift(connection, device_id, "SW-ERROR", "error", "2026-11-27T10:00:00+00:00")
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "config_drift", {"device": {"id": device_id}, "scope_label": "SW-ERROR"}
    )
    assert report["drift_status"] == "unknown"
    assert "error" in report["summary"]
    assert "**发现漂移**" not in report["summary"]


def test_site_scope_filters_drift_results_and_coverage(isolated_db):
    from database import get_db_connection

    site_a, site_b = f"site-a-{uuid.uuid4().hex[:6]}", f"site-b-{uuid.uuid4().hex[:6]}"
    device_a, device_b = f"dev-a-{uuid.uuid4().hex[:6]}", f"dev-b-{uuid.uuid4().hex[:6]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_a, "SW-A", site_a)
        _insert_device(connection, device_b, "SW-B", site_b)
        _insert_drift(connection, device_a, "SW-A", "compliant", "2026-11-27T10:00:00+00:00")
        _insert_drift(connection, device_b, "SW-B", "drifted", "2026-11-27T10:00:00+00:00")
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_a,))):
        report = _query_config_drift_or_compliance("config_drift", {"device": None})
        assert report["drift_status"] == "unknown"
    assert report["status"] == "unknown"
    assert report["coverage"] == {"expected": 1, "checked": 1}
    assert "SW-B" not in report["summary"]


def test_successful_empty_compliance_run_is_evaluation_history(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-ASSESSED")
        connection.execute(
            "INSERT INTO compliance_runs "
            "(id, scope_json, status, started_at, completed_at, summary_json) "
            "VALUES (?, ?, 'completed', ?, ?, ?)",
            (f"run-{uuid.uuid4().hex[:8]}", "[]", "2026-11-27T09:00:00+00:00",
             "2026-11-27T09:01:00+00:00", json.dumps({"total_devices": 1, "total_checks": 1, "failed_checks": 0})),
        )
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "compliance", {"device": {"id": device_id}, "scope_label": "SW-ASSESSED"}
    )
    assert report["drift_status"] == "unknown"
    assert report["status"] == "unknown"
    assert report["freshness"] == "unknown"
    assert report["observed_at"] == "2026-11-27T09:01:00+00:00"
    assert "完成评估时间" in report["summary"]
    assert any(item["evidence_id"].startswith("run-") for item in report["evidence"])
    assert "当前合规状态未知" in report["summary"]
    assert "不能据此宣称当前合规通过" in report["summary"]


def test_compliance_without_completed_evaluation_is_unknown(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-NOT-ASSESSED")
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "compliance", {"device": {"id": device_id}, "scope_label": "SW-NOT-ASSESSED"}
    )
    assert report["drift_status"] == "unknown"
    assert "无法确认合规状态" in report["summary"]
    assert "**合规通过**" not in report["summary"]


def test_completed_run_with_failed_checks_is_not_compliant(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-FAILED-CHECK")
        connection.execute(
            "INSERT INTO compliance_runs "
            "(id, scope_json, status, started_at, completed_at, summary_json) "
            "VALUES (?, ?, 'completed', ?, ?, ?)",
            (f"run-{uuid.uuid4().hex[:8]}", "[]", "2026-11-27T09:00:00+00:00",
             "2026-11-27T09:01:00+00:00", json.dumps({"total_devices": 1, "total_checks": 3, "failed_checks": 1})),
        )
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "compliance", {"device": {"id": device_id}, "scope_label": "SW-FAILED-CHECK"}
    )
    assert report["drift_status"] == "unknown"
    assert "1/3 项检查未通过" in report["summary"]
    assert "**合规通过**" not in report["summary"]


def test_accepted_compliance_finding_remains_unresolved(isolated_db):
    from database import get_db_connection

    device_id = f"dev-{uuid.uuid4().hex[:8]}"
    rule_id = f"rule-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-ACCEPTED")
        connection.execute(
            "INSERT INTO compliance_rules (id, name, description, category, severity) "
            "VALUES (?, ?, ?, ?, ?)",
            (rule_id, "Test rule", "Test description", "security", "high"),
        )
        connection.execute(
            "INSERT INTO compliance_findings "
            "(id, fingerprint, rule_id, device_id, severity, category, title, description, "
            "status, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (f"finding-{uuid.uuid4().hex[:8]}", f"fp-{uuid.uuid4().hex[:8]}", rule_id,
             device_id, "high", "security", "Accepted issue", "Still unresolved", "accepted",
             "2026-11-27T09:00:00+00:00", "2026-11-27T09:00:00+00:00"),
        )
        connection.commit()
    finally:
        connection.close()

    report = _query_config_drift_or_compliance(
        "compliance", {"device": {"id": device_id}, "scope_label": "SW-ACCEPTED"}
    )
    assert report["drift_status"] == "drifted"
    assert "accepted" in report["summary"]
    assert "合规通过" not in report["summary"]


def test_site_scope_filters_unresolved_compliance_findings(isolated_db):
    from database import get_db_connection

    site_a, site_b = f"site-a-{uuid.uuid4().hex[:6]}", f"site-b-{uuid.uuid4().hex[:6]}"
    device_a, device_b = f"dev-a-{uuid.uuid4().hex[:6]}", f"dev-b-{uuid.uuid4().hex[:6]}"
    rule_id = f"rule-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_a, "SW-A", site_a)
        _insert_device(connection, device_b, "SW-B", site_b)
        connection.execute(
            "INSERT INTO compliance_rules (id, name, description, category, severity) "
            "VALUES (?, ?, ?, ?, ?)",
            (rule_id, "Test rule", "Test description", "security", "high"),
        )
        for device_id, title in ((device_a, "Site A issue"), (device_b, "Site B issue")):
            connection.execute(
                "INSERT INTO compliance_findings "
                "(id, fingerprint, rule_id, device_id, severity, category, title, description, "
                "status, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"finding-{uuid.uuid4().hex[:8]}", f"fp-{uuid.uuid4().hex[:8]}", rule_id,
                 device_id, "high", "security", title, "Still unresolved", "accepted",
                 "2026-11-27T09:00:00+00:00", "2026-11-27T09:00:00+00:00"),
            )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_a,))):
        report = _query_config_drift_or_compliance("compliance", {"device": None})
    assert report["drift_status"] == "drifted"
    assert "Site A issue" in report["summary"]
    assert "Site B issue" not in report["summary"]


def test_read_failure_has_no_success_citation_or_compliant_claim(isolated_db, monkeypatch):
    import ai.services.module_bus as module_bus_mod

    monkeypatch.setattr(module_bus_mod, "get_db_connection", lambda: (_ for _ in ()).throw(RuntimeError("database unavailable")))
    report = _query_config_drift_or_compliance("compliance", {"device": None})
    assert report["status"] == "error"
    assert report["citations"] == []
    assert "无法核实" in report["summary"]
    assert "合规通过" not in report["summary"]


def test_restricted_scope_does_not_use_superset_compliance_run(isolated_db):
    from database import get_db_connection

    site_a, site_b = f"site-a-{uuid.uuid4().hex[:6]}", f"site-b-{uuid.uuid4().hex[:6]}"
    device_a, device_b = f"dev-a-{uuid.uuid4().hex[:6]}", f"dev-b-{uuid.uuid4().hex[:6]}"
    run_id = f"run-b-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_a, "SW-A", site_a)
        _insert_device(connection, device_b, "SW-B", site_b)
        connection.execute(
            "INSERT INTO compliance_runs "
            "(id, scope_json, status, started_at, completed_at, summary_json) "
            "VALUES (?, ?, 'completed', ?, ?, ?)",
            (run_id, json.dumps([device_a, device_b]), "2026-11-27T09:00:00+00:00",
             "2026-11-27T09:01:00+00:00", json.dumps({"total_devices": 2, "total_checks": 2, "failed_checks": 0})),
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_a,))):
        report = _query_config_drift_or_compliance("compliance", {"device": None})
    assert report["drift_status"] == "unknown"
    assert report["status"] == "empty"
    assert report["coverage"] == {"expected": 1, "checked": 0}
    assert all(item["evidence_id"] != run_id for item in report["evidence"])


def test_restricted_scope_accepts_exactly_scoped_compliance_run(isolated_db):
    from database import get_db_connection

    site_id, device_id = f"site-{uuid.uuid4().hex[:6]}", f"dev-{uuid.uuid4().hex[:8]}"
    run_id = f"site-run-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-SITE", site_id)
        connection.execute(
            "INSERT INTO compliance_runs "
            "(id, scope_json, status, started_at, completed_at, summary_json) "
            "VALUES (?, ?, 'completed', ?, ?, ?)",
            (run_id, json.dumps([device_id]), "2026-11-27T09:00:00+00:00",
             "2026-11-27T09:01:00+00:00", json.dumps({"total_devices": 1, "total_checks": 1, "failed_checks": 0})),
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_id,))):
        report = _query_config_drift_or_compliance("compliance", {"device": None})
    assert report["drift_status"] == "unknown"
    assert report["status"] == "unknown"
    assert report["coverage"] == {"expected": 1, "checked": 1}
    assert any(item["evidence_id"] == run_id for item in report["evidence"])


def test_restricted_scope_does_not_treat_global_run_as_device_level_proof(isolated_db):
    from database import get_db_connection

    site_id, device_id = f"site-{uuid.uuid4().hex[:6]}", f"dev-{uuid.uuid4().hex[:8]}"
    run_id = f"global-run-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _insert_device(connection, device_id, "SW-LOCAL", site_id)
        connection.execute(
            "INSERT INTO compliance_runs "
            "(id, scope_json, status, started_at, completed_at, summary_json) "
            "VALUES (?, '[]', 'completed', ?, ?, ?)",
            (run_id, "2026-11-27T09:00:00+00:00", "2026-11-27T09:01:00+00:00",
             json.dumps({"total_devices": 10, "total_checks": 10, "failed_checks": 0})),
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_id,))):
        report = _query_config_drift_or_compliance("compliance", {"device": None})
    assert report["drift_status"] == "unknown"
    assert report["coverage"] == {"expected": 1, "checked": 0}
    assert all(item["evidence_id"] != run_id for item in report["evidence"])


@pytest.mark.parametrize(
    ("module", "query_function", "source", "payload", "expected_status", "expected_denied"),
    [
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 0, "status": "denied", "denied": True,
             "scope_status": "unknown", "error_code": "target_unavailable",
             "summary": "scope denied", "citations": [{"document_id": "interfaces"}]},
            "denied", True,
        ),
        (
            "topology_neighbors", "query_topology_neighbors", "topology_links",
            {"matched_count": 0, "status": "error", "denied": False,
             "error_code": "query_failed", "summary": "read failed",
             "citations": [{"document_id": "topology_links"}]},
            "error", False,
        ),
        (
            "config_changes", "query_recent_config_changes", "config_backups",
            {"matched_count": 1, "status": "partial", "denied": False,
             "summary": "partial result", "citations": [{"document_id": "config_backups"}],
             "scope": "site-a", "observed_at": "2026-11-27T09:01:00+00:00",
             "freshness": "fresh", "coverage": {"expected": 2, "checked": 1},
             "truncated": True, "error_code": None,
             "evidence": [{"evidence_id": "backup-1", "source": "config_backups"}]},
            "partial", False,
        ),
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 1, "status": "success", "denied": False,
             "freshness": "stale", "summary": "stale sample",
             "citations": [{"document_id": "interfaces"}]},
            "stale", False,
        ),
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 1, "status": "success", "denied": False,
             "freshness": "unknown", "summary": "age unverified",
             "citations": [{"document_id": "interfaces"}]},
            "unknown", False,
        ),
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 0, "summary": "legacy empty", "citations": [{"document_id": "interfaces"}]},
            "unknown", False,
        ),
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 0, "status": "empty", "freshness": {"status": "unknown"},
             "summary": "confirmed empty query", "citations": []},
            "empty", False,
        ),
        (
            "interface_anomalies", "query_interface_anomalies", "interfaces",
            {"matched_count": 1, "summary": "legacy data without freshness", "citations": [{"document_id": "interfaces"}]},
            "unknown", False,
        ),
    ],
)
def test_local_query_wrappers_preserve_status_and_fail_closed_on_legacy_empty(
    isolated_db, monkeypatch, module, query_function, source, payload, expected_status, expected_denied
):
    import ai.services.module_bus as module_bus_mod

    monkeypatch.setattr(module_bus_mod, query_function, lambda _query, **_kwargs: payload)
    report = execute_module_bus_query(module, "query", {}, roles=["viewer"])
    assert report["status"] == expected_status
    assert report["denied"] is expected_denied
    assert report["source"] == source
    if expected_status in {"denied", "error", "empty", "unknown", "stale"}:
        assert report["citations"] == []
    if expected_status == "denied":
        assert report["scope_status"] == "unknown"
    if expected_status == "partial":
        assert report["coverage"] == {"expected": 2, "checked": 1}
        assert report["truncated"] is True
        assert report["evidence"][0]["evidence_id"] == "backup-1"
