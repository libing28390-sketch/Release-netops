"""PR05: business-service path evidence projected from registered sources (PROBE-05, SLA-01)."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from database import get_db_connection
from services import sales_assignment_service as sales
from services import wan_service_path_projection as projection

TENANT = "tenant-default"
ADMIN = {"id": "admin-1", "username": "root", "role": "Administrator", "tenant_id": ""}


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def _link(conn) -> str:
    site, device, iface, link = _uid("site"), _uid("dev"), _uid("if"), _uid("link")
    now = datetime.now(timezone.utc).isoformat()
    conn.execute("INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)", (site, site, site, TENANT))
    conn.execute("INSERT INTO devices (id, hostname, site, site_id, tenant_id, role, device_category) "
                 "VALUES (?, ?, ?, ?, ?, 'edge', 'router')", (device, device, site, site, TENANT))
    conn.execute("INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status) "
                 "VALUES (?, ?, 'Gi0/1', 1, 1000000000, 'up')", (iface, device))
    conn.execute(
        "INSERT INTO wan_links (id, link_name, site_id, site_name, device_id, interface_id, interface_name, if_index, "
        "contracted_download_bps, contracted_upload_bps, created_at, updated_at, tenant_id) "
        "VALUES (?, ?, ?, ?, ?, ?, 'Gi0/1', 1, 100000000, 100000000, ?, ?, ?)",
        (link, link, site, site, device, iface, now, now, TENANT))
    return link


def _service(conn, link: str | None) -> str:
    service = _uid("svc")
    conn.execute("INSERT INTO wan_services (id, tenant_id, service_code, name, service_type) VALUES (?, ?, ?, ?, 'l3vpn')",
                 (service, TENANT, service.upper(), service))
    if link:
        conn.execute("INSERT INTO wan_service_circuit_members (tenant_id, service_id, circuit_id) VALUES (?, ?, ?)",
                     (TENANT, service, link))
    return service


def _sample(conn, link: str, context: str, *, minutes_ago: float, success, loss=None, latency=12.5,
            path_status="verified", execution_status="completed") -> str:
    sample_id = _uid("smp")
    at = datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
    conn.execute(
        "INSERT INTO wan_line_probe_samples (id, tenant_id, link_id, target_id, context_id, context_version, protocol, "
        "path_status, scheduled_at, finished_at, execution_status, success, latency_ms, packet_loss_percent) "
        "VALUES (?, ?, ?, 'tgt', ?, 'v1', 'icmp', ?, ?, ?, ?, ?, ?, ?)",
        (sample_id, TENANT, link, context, path_status, at, at, execution_status, success, latency, loss))
    return sample_id


@pytest.fixture()
def world(isolated_db):
    with get_db_connection() as conn:
        link = _link(conn)
        other_link = _link(conn)
        service = _service(conn, link)
        context = _uid("ctx")
        other_context = _uid("ctx")
        _sample(conn, link, context, minutes_ago=3, success=True, loss=0.0)
        _sample(conn, link, context, minutes_ago=2, success=True, loss=5.0)
        _sample(conn, link, context, minutes_ago=1, success=None, latency=None, execution_status="failed")
        _sample(conn, other_link, other_context, minutes_ago=1, success=True)
        conn.commit()
    return {"link": link, "service": service, "context": context, "other_context": other_context}


def _evidence(service: str) -> list[dict]:
    with get_db_connection() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT status, sample_quality, latency_ms, packet_loss_percent, path_scope, source_sample_key "
            "FROM wan_service_path_evidence WHERE service_id = ? ORDER BY observed_at", (service,)).fetchall()]


def test_unregistered_service_is_not_configured_and_never_green(world):
    assert projection.project_once()["projected"] == 0
    assert projection.monitoring_status_for([world["service"]])[world["service"]]["monitoring_status"] == "not_configured"


def test_probe05_only_member_links_can_be_registered(world):
    with pytest.raises(HTTPException) as error:
        projection.register_source(ADMIN, tenant_id=TENANT, service_id=world["service"], source_kind="line_probe",
                                   source_ref=world["other_context"], path_scope="ce_pe")
    assert error.value.status_code == 422
    assert error.value.detail["code"] == "LINK_NOT_SERVICE_MEMBER"


def test_projection_classifies_samples_and_is_idempotent(world):
    projection.register_source(ADMIN, tenant_id=TENANT, service_id=world["service"], source_kind="line_probe",
                               source_ref=world["context"], path_scope="ce_pe")
    first = projection.project_once()
    assert first["projected"] == 3
    rows = _evidence(world["service"])
    assert [r["status"] for r in rows] == ["healthy", "degraded", "unknown"]
    # A failed probe run is "unknown" with no numbers, never 100 % loss.
    assert rows[2]["sample_quality"] == "invalid"
    assert rows[2]["latency_ms"] is None and rows[2]["packet_loss_percent"] is None
    assert float(rows[0]["latency_ms"]) == 12.5  # RTT stays round-trip
    assert {r["path_scope"] for r in rows} == {"ce_pe"}
    # Re-running projects nothing twice.
    projection.project_once()
    assert len(_evidence(world["service"])) == 3

    status = projection.monitoring_status_for([world["service"]])[world["service"]]
    assert status["monitoring_status"] == "unknown"  # the latest sample had no measurement


def test_probe05_config_change_stops_old_source(world):
    projection.register_source(ADMIN, tenant_id=TENANT, service_id=world["service"], source_kind="line_probe",
                               source_ref=world["context"], path_scope="ce_ce")
    with get_db_connection() as conn:
        conn.execute("UPDATE wan_services SET configuration_version = configuration_version + 1 WHERE id = ?",
                     (world["service"],))
        conn.commit()
    stats = projection.project_once()
    assert stats["skipped_stale_config"] == 1 and stats["projected"] == 0
    # Evidence from an older configuration is not the current status either.
    assert projection.monitoring_status_for([world["service"]])[world["service"]]["monitoring_status"] == "not_configured"


def test_stale_and_fresh_status(world):
    projection.register_source(ADMIN, tenant_id=TENANT, service_id=world["service"], source_kind="line_probe",
                               source_ref=world["context"], path_scope="end_to_end", freshness_window_sec=30)
    projection.project_once()
    assert projection.monitoring_status_for([world["service"]])[world["service"]]["monitoring_status"] == "stale"
    with get_db_connection() as conn:
        _sample(conn, world["link"], world["context"], minutes_ago=0, success=True, loss=0.0)
        conn.commit()
    projection.project_once()
    status = projection.monitoring_status_for([world["service"]])[world["service"]]
    assert status["monitoring_status"] == "normal"
    assert status["latest_rtt_ms"] == 12.5


@pytest.mark.parametrize(("measured", "success", "loss", "expected"), [
    (False, True, 0.0, ("unknown", "invalid")),
    (True, None, None, ("unknown", "invalid")),
    (True, True, 0.0, ("healthy", "valid")),
    (True, True, 2.0, ("degraded", "valid")),
    (True, False, 20.0, ("degraded", "valid")),
    (True, False, None, ("unhealthy", "valid")),
])
def test_classification(measured, success, loss, expected):
    assert projection._classify(measured=measured, success=success, loss=loss)[:2] == expected


def test_sales_quality_endpoint_respects_ownership(world, make_user, monkeypatch):
    monkeypatch.setattr(sales, "log_audit_event", lambda **_e: "evt")
    owner = make_user("q_owner", role="Viewer")
    other = make_user("q_other", role="Viewer")
    with get_db_connection() as conn:
        conn.execute("UPDATE users SET role_profile = 'Sales' WHERE id IN (?, ?)", (owner["user_id"], other["user_id"]))
        conn.commit()
    sales.assign_sales_owner(ADMIN, world["service"], sales_user_id=owner["user_id"], expected_assignment_id=None, reason="x")
    projection.register_source(ADMIN, tenant_id=TENANT, service_id=world["service"], source_kind="line_probe",
                               source_ref=world["context"], path_scope="ce_pe")
    projection.project_once()
    quality = sales.get_my_service_quality({"id": owner["user_id"]}, world["service"], hours=24)
    assert len(quality["points"]) == 3
    assert [p["valid"] for p in quality["points"]] == [True, True, False]
    with pytest.raises(HTTPException) as error:
        sales.get_my_service_quality({"id": other["user_id"]}, world["service"], hours=24)
    assert error.value.status_code == 404
    listed = sales.list_my_services({"id": owner["user_id"]})["items"][0]
    assert listed["monitoring_status"] in {"unknown", "stale"}
