"""PostgreSQL regressions for scope-sensitive Copilot module-bus queries."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from ai.services import copilot_scope, module_bus
from services.rack_scope_service import RackScope


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _insert_site(conn, site_id: str) -> None:
    conn.execute(
        """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
           VALUES (?, ?, ?, 'active', 'tenant-default')""",
        (site_id, site_id, site_id),
    )


def _insert_device(conn, device_id: str, hostname: str, site_id: str, ip: str) -> None:
    conn.execute(
        """INSERT INTO devices
           (id, hostname, ip_address, site, site_id, tenant_id, status)
           VALUES (?, ?, ?, ?, ?, 'tenant-default', 'online')""",
        (device_id, hostname, ip, site_id, site_id),
    )


def _grant(conn, user_id: str, resource: str, site_id: str) -> None:
    conn.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, ?, 'site', ?, '[\"view\"]', ?)""",
        (_id("scope"), user_id, resource, site_id, datetime.now(timezone.utc).isoformat()),
    )


def _insert_change_order(conn, order_id: str, title: str, targets: list[dict[str, str]]) -> None:
    now = datetime.now(timezone.utc).isoformat()
    conn.execute(
        """INSERT INTO change_orders
           (id, order_number, title, order_type, priority, status, tenant_id,
            target_devices_json, created_at, updated_at)
           VALUES (?, ?, ?, 'config_change', 'medium', 'pending', 'tenant-default', ?, ?, ?)""",
        (order_id, _id("CO"), title, json.dumps(targets), now, now),
    )


def test_overview_counts_devices_and_alerts_only_in_authorized_site(isolated_db, make_user):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    device_a, device_b = _id("device-a"), _id("device-b")
    viewer = make_user(_id("overview-viewer"), role="Viewer", tenant_id="tenant-default")
    actor = {**viewer, "role": "Viewer"}
    with get_db_connection() as conn:
        _insert_site(conn, site_a)
        _insert_site(conn, site_b)
        _insert_device(conn, device_a, "SITE-A-SW", site_a, "10.0.1.1")
        _insert_device(conn, device_b, "SITE-B-SW", site_b, "10.0.2.1")
        for device_id, title in ((device_a, "site-a-alert"), (device_b, "site-b-alert")):
            conn.execute(
                """INSERT INTO alert_events
                   (id, dedupe_key, source, severity, title, message, device_id, created_at, resolved_at)
                   VALUES (?, ?, 'test', 'major', ?, 'x', ?, ?, NULL)""",
                (_id("alert"), _id("dedupe"), title, device_id, datetime.now(timezone.utc).isoformat()),
            )
        _grant(conn, viewer["user_id"], "asset", site_a)
        conn.commit()

    with copilot_scope.for_actor(actor):
        report = module_bus.execute_module_bus_query(
            "overview", "总览", {"scope_mode": "global"}, roles=["Viewer"], actor=actor
        )

    assert report["status"] == "partial"
    assert report["denied"] is False
    assert "100.0%" in report["summary"]
    assert "1 / 1 台" in report["summary"]
    assert "**未恢复告警**：**1** 条" in report["summary"]
    assert "近 24 小时巡检**：未知" in report["summary"]
    assert "site-b-alert" not in report["summary"]
    assert report["source_evidence"][0]["data"]["total_devices"] == 1
    assert report["source_evidence"][1]["data"]["active_alerts"] == 1
    assert report["source_evidence"][2]["status"] == "unknown"


def test_change_order_query_requires_actor_and_bound_scope(isolated_db):
    actor = {"id": _id("modulebus-user"), "role": "Viewer", "tenant_id": "tenant-default"}
    no_actor = module_bus.execute_module_bus_query("change_orders", "工单", {}, roles=["Viewer"])
    assert no_actor["status"] == "denied"
    assert no_actor["error_code"] == "actor_unavailable"
    assert no_actor["citations"] == []
    overview_no_actor = module_bus.execute_module_bus_query("overview", "总览", {}, roles=["Viewer"])
    assert overview_no_actor["status"] == "denied"
    assert overview_no_actor["error_code"] == "actor_unavailable"

    overview_unbound = module_bus.execute_module_bus_query(
        "overview", "总览", {}, roles=["Viewer"], actor=actor
    )
    assert overview_unbound["status"] == "denied"
    assert overview_unbound["error_code"] == "scope_unbound"

    with copilot_scope.use_scope(RackScope(site_ids=())):
        unbound = module_bus.execute_module_bus_query(
            "change_orders", "工单", {}, roles=["Viewer"], actor=actor
        )
    assert unbound["status"] == "denied"
    assert unbound["error_code"] == "change_order_scope_denied"
    assert unbound["citations"] == []


def test_change_order_resource_scope_without_view_grant_is_denied(isolated_db, make_user):
    from database import get_db_connection

    site_id, device_id = _id("site-no-grant"), _id("device-no-grant")
    viewer = make_user(_id("no-change-order-grant"), role="Viewer", tenant_id="tenant-default")
    actor = {**viewer, "role": "Viewer", "scope_mode": "restricted"}
    with get_db_connection() as conn:
        _insert_site(conn, site_id)
        _insert_device(conn, device_id, "NO-GRANT-SW", site_id, "10.0.4.1")
        _grant(conn, viewer["user_id"], "asset", site_id)
        conn.commit()

    with copilot_scope.for_actor(actor):
        report = module_bus.execute_module_bus_query(
            "change_orders", "工单", {}, roles=["Viewer"], actor=actor
        )

    assert report["status"] == "denied"
    assert report["error_code"] == "change_order_scope_denied"
    assert report["citations"] == []


def test_overview_database_failure_is_not_reported_as_zero(isolated_db, monkeypatch):
    actor = {"id": _id("overview-error"), "role": "Operator", "tenant_id": "tenant-default"}

    with copilot_scope.use_scope(RackScope(tenant_id="tenant-default")):
        monkeypatch.setattr(module_bus, "get_db_connection", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
        report = module_bus.execute_module_bus_query(
            "overview", "总览", {}, roles=["Operator"], actor=actor
        )

    assert report["status"] == "error"
    assert report["error_code"] == "OVERVIEW_QUERY_FAILED"
    assert report["citations"] == []
    assert "读取失败" in report["summary"]


def test_change_orders_require_resource_scope_and_exact_visible_targets(isolated_db, make_user):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    device_a, device_a_collision, device_b = _id("device-a"), _id("device-a2"), _id("device-b")
    viewer = make_user(_id("change-order-viewer"), role="Viewer", tenant_id="tenant-default")
    actor = {**viewer, "role": "Viewer"}
    order_a, order_collision, order_b, order_cross = (
        _id("order-a"), _id("order-collision"), _id("order-b"), _id("order-cross")
    )
    with get_db_connection() as conn:
        _insert_site(conn, site_a)
        _insert_site(conn, site_b)
        _insert_device(conn, device_a, "EDGE-01", site_a, "10.0.1.1")
        _insert_device(conn, device_a_collision, "EDGE-010", site_a, "10.0.1.10")
        _insert_device(conn, device_b, "EDGE-B", site_b, "10.0.2.1")
        _insert_change_order(conn, order_a, "authorized exact order", [{"id": device_a, "hostname": "EDGE-01"}])
        _insert_change_order(conn, order_collision, "authorized collision order", [{"id": device_a_collision, "hostname": "EDGE-010"}])
        _insert_change_order(conn, order_b, "out-of-site order", [{"id": device_b, "hostname": "EDGE-B"}])
        _insert_change_order(conn, order_cross, "mixed-scope order", [
            {"id": device_a, "hostname": "EDGE-01"}, {"id": device_b, "hostname": "EDGE-B"},
        ])
        _grant(conn, viewer["user_id"], "asset", site_a)
        _grant(conn, viewer["user_id"], "change_order", site_a)
        conn.commit()

    with copilot_scope.for_actor(actor):
        broad = module_bus.execute_module_bus_query(
            "change_orders", "变更工单", {"scope_label": "全网"}, roles=["Viewer"], actor=actor
        )
        exact = module_bus.execute_module_bus_query(
            "change_orders", "EDGE-01 的变更工单",
            {"device": {"id": device_a, "hostname": "EDGE-01", "ip_address": "10.0.1.1"},
             "scope_label": "EDGE-01"},
            roles=["Viewer"], actor=actor,
        )

    assert broad["status"] == "success"
    assert "authorized exact order" in broad["summary"]
    assert "authorized collision order" in broad["summary"]
    assert "out-of-site order" not in broad["summary"]
    assert "mixed-scope order" not in broad["summary"]
    assert exact["status"] == "success"
    assert "authorized exact order" in exact["summary"]
    assert "authorized collision order" not in exact["summary"]
    assert exact["source_evidence"][0]["evidence_ids"] == [order_a]


def test_change_order_database_failure_returns_error_not_empty(isolated_db, make_user, monkeypatch):
    from database import get_db_connection

    site_id, device_id = _id("site-failure"), _id("device-failure")
    viewer = make_user(_id("failure-viewer"), role="Viewer", tenant_id="tenant-default")
    actor = {**viewer, "role": "Viewer"}
    with get_db_connection() as conn:
        _insert_site(conn, site_id)
        _insert_device(conn, device_id, "FAIL-SW", site_id, "10.0.3.1")
        _grant(conn, viewer["user_id"], "asset", site_id)
        _grant(conn, viewer["user_id"], "change_order", site_id)
        conn.commit()

    with copilot_scope.for_actor(actor):
        monkeypatch.setattr(module_bus, "get_db_connection", lambda: (_ for _ in ()).throw(RuntimeError("db down")))
        report = module_bus.execute_module_bus_query(
            "change_orders", "工单", {}, roles=["Viewer"], actor=actor
        )

    assert report["status"] == "error"
    assert report["matched_count"] == 0
    assert report["citations"] == []
    assert "不能据此认定没有" in report["summary"]


def test_module_bus_ipam_branch_forwards_actor(monkeypatch):
    captured = {}

    def fake_ipam(_query, *, prefix_hint=None, actor=None):
        captured["actor"] = actor
        return {
            "matched_count": 0, "status": "empty", "summary": "empty", "citations": [],
            "source_evidence": {"prefixes/ip_addresses": {"status": "empty"}},
        }

    monkeypatch.setattr(module_bus, "query_ipam_prefix_usage", fake_ipam)
    actor = {"id": "ipam-user", "role": "Viewer", "tenant_id": "tenant-default"}
    result = module_bus.execute_module_bus_query(
        "ipam_prefix", "IPAM 网段", {"scope_label": "IPAM scope"}, roles=["Viewer"], actor=actor
    )

    assert captured["actor"] == actor
    assert result["status"] == "empty"
    assert result["citations"] == []
