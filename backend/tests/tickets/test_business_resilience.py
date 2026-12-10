"""PR10: fault injection during publish (ACT-06) and migration re-runs (MIG-01)."""
from __future__ import annotations

import importlib

import pytest
from fastapi import HTTPException

import database
from database import get_db_connection
from services import activation_service as activations
from backend.tests.tickets.test_activations import (  # noqa: F401  (fixture re-export)
    _act, _approved_check, _start, _through_build, world,
)

NEW_MIGRATIONS = (
    "m0373_audit_event_context", "m0374_auth_login_tickets", "m0375_business_customers_sales_assignments",
    "m0376_probe_target_purpose_and_policies", "m0377_wan_service_evidence_sources",
    "m0378_service_request_workflow", "m0379_resource_check_results", "m0380_service_delivery_links",
)


def _counts(act_id: str, check_id: str) -> dict:
    with get_db_connection() as conn:
        return {
            "services": conn.execute("SELECT COUNT(*) AS n FROM wan_services WHERE service_code = "
                                     "(SELECT request_number FROM service_requests WHERE id = ?)", (act_id,)).fetchone()["n"],
            "links": conn.execute("SELECT COUNT(*) AS n FROM service_delivery_links WHERE activation_request_id = ?",
                                  (act_id,)).fetchone()["n"],
            "owners": conn.execute("SELECT COUNT(*) AS n FROM wan_service_sales_assignments a JOIN wan_services s "
                                   "ON s.id = a.service_id JOIN service_requests r ON r.request_number = s.service_code "
                                   "WHERE r.id = ?", (act_id,)).fetchone()["n"],
            "state": conn.execute("SELECT workflow_state FROM service_requests WHERE id = ?", (act_id,)).fetchone()["workflow_state"],
            "check": conn.execute("SELECT workflow_state FROM service_requests WHERE id = ?", (check_id,)).fetchone()["workflow_state"],
            "holds": [r["state"] for r in conn.execute(
                "SELECT state FROM business_resource_reservations WHERE check_request_id = ?", (check_id,)).fetchall()],
        }


def test_act06_failure_in_the_middle_of_publish_leaves_nothing_behind(world, monkeypatch):
    check_id = _approved_check(world)
    act_id = _start(world, check_id)["id"]
    _through_build(world, act_id)
    _act(world, "ops", act_id, "pass", result={"no_device_change": True, "manual_evidence": "x"})
    _act(world, "acc", act_id, "pass", result={"test_report_ref": "RPT-1"})

    def database_down(**_event):  # fails after the service, owner, holds and link rows were written
        raise RuntimeError("simulated PostgreSQL failure during publish")

    monkeypatch.setattr(activations, "log_audit_event", database_down)
    with pytest.raises(RuntimeError):
        _act(world, "biz", act_id, "pass", result={"archive_no": "GD-1"})
    after_failure = _counts(act_id, check_id)
    assert after_failure == {"services": 0, "links": 0, "owners": 0, "state": "commercial_archive",
                             "check": "completed", "holds": ["pending_confirmation"]}

    # Retry once the database is back: exactly one service, one owner.
    monkeypatch.setattr(activations, "log_audit_event", lambda **_e: "evt")
    _act(world, "biz", act_id, "pass", result={"archive_no": "GD-1"})
    after_retry = _counts(act_id, check_id)
    assert after_retry == {"services": 1, "links": 1, "owners": 1, "state": "completed",
                           "check": "consumed", "holds": ["allocated"]}

    # A second publish attempt (e.g. a replayed worker) is a no-op.
    with get_db_connection() as conn:
        request = dict(conn.execute("SELECT * FROM service_requests WHERE id = ?", (act_id,)).fetchone())
        activations._publish(conn, world["admin"], request, {})
        conn.commit()
    assert _counts(act_id, check_id)["services"] == 1


def test_act06_failure_during_activation_creation_rolls_back(world, monkeypatch):
    check_id = _approved_check(world)
    original = activations.legacy._append_request_event

    def fail_on_check_event(conn, request_id, event_type, *args, **kwargs):
        if event_type == "activation_started":
            raise RuntimeError("simulated failure")
        return original(conn, request_id, event_type, *args, **kwargs)

    monkeypatch.setattr(activations.legacy, "_append_request_event", fail_on_check_event)
    with pytest.raises(RuntimeError):
        _start(world, check_id)
    with get_db_connection() as conn:
        relations = conn.execute("SELECT COUNT(*) AS n FROM service_request_relations WHERE parent_request_id = ?",
                                 (check_id,)).fetchone()["n"]
        bound = conn.execute("SELECT COUNT(*) AS n FROM business_resource_reservations WHERE check_request_id = ? "
                             "AND activation_request_id IS NOT NULL", (check_id,)).fetchone()["n"]
    assert (relations, bound) == (0, 0)
    monkeypatch.setattr(activations.legacy, "_append_request_event", original)
    assert _start(world, check_id)["request_number"].startswith("ACT-")


def test_mig01_new_migrations_rerun_on_populated_database(isolated_db):
    with get_db_connection() as conn:
        conn.execute("INSERT INTO wan_services (id, tenant_id, service_code, name) VALUES ('legacy-svc', 'tenant-default', "
                     "'LEGACY-1', '存量专线')")
        conn.execute("DELETE FROM outbound_probe_targets WHERE id = 'default-aliyun-ping'")
        conn.commit()
    conn = database.get_db_connection()
    try:
        cursor = conn.cursor()
        for name in NEW_MIGRATIONS:
            module = importlib.import_module(f"database.migrations.{name}")
            module.upgrade(cursor, use_pg=True)
            module.upgrade(cursor, use_pg=True)
        conn.commit()
    finally:
        conn.close()
    with get_db_connection() as conn:
        legacy = conn.execute("SELECT delivery_status, customer_id FROM wan_services WHERE id = 'legacy-svc'").fetchone()
        restored = conn.execute("SELECT 1 FROM outbound_probe_targets WHERE id = 'default-aliyun-ping'").fetchone()
        kinds = conn.execute("SELECT DISTINCT business_kind FROM service_requests").fetchall()
    assert (legacy["delivery_status"], legacy["customer_id"]) == ("legacy", None)  # no guessed ownership
    assert restored is None  # a deleted default target stays deleted
    assert {r["business_kind"] for r in kinds} <= {"legacy"}
