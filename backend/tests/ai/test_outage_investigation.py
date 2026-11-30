"""Deterministic tests for the time-bounded outage-investigation module.

Covers the missing-module regression (import must succeed), the three
evidence tiers the handoff requires (complete / telemetry-timeout /
CMDB-only), and that a read failure is reported as "unverified" rather than
silently turning into an optimistic conclusion.
"""

from __future__ import annotations

import uuid
import json
from datetime import datetime, timedelta, timezone

import pytest

from ai.services import copilot_scope
from ai.services.outage_investigation import (
    _SHANGHAI_TZ,
    _resolve_time_window,
    investigate_outage,
    is_outage_question,
)
from services.rack_scope_service import RackScope


def test_module_imports_cleanly_and_restores_the_chat_entrypoint():
    # Regression guard for the exact handoff blocker: local_router.py and
    # assistant.py import these two symbols at call time, and their absence
    # previously raised ImportError on every normal chat turn.
    assert callable(is_outage_question)
    assert callable(investigate_outage)


@pytest.mark.parametrize(
    "message,now,start_text,end_text",
    [
        ("今天凌晨为什么掉线", datetime(2026, 11, 30, 15, 0, tzinfo=_SHANGHAI_TZ), "2026-11-30 00:00", "2026-11-30 06:00"),
        ("今天凌晨为什么掉线", datetime(2026, 11, 30, 4, 0, tzinfo=_SHANGHAI_TZ), "2026-11-30 00:00", "2026-11-30 04:00"),
        ("今早为什么掉线", datetime(2026, 11, 30, 15, 0, tzinfo=_SHANGHAI_TZ), "2026-11-30 06:00", "2026-11-30 12:00"),
        ("今早为什么掉线", datetime(2026, 11, 30, 8, 0, tzinfo=_SHANGHAI_TZ), "2026-11-30 06:00", "2026-11-30 08:00"),
        ("今早为什么掉线", datetime(2026, 11, 30, 4, 0, tzinfo=_SHANGHAI_TZ), "2026-11-30 00:00", "2026-11-30 04:00"),
    ],
)
def test_morning_windows_do_not_extend_past_the_named_daypart(message, now, start_text, end_text):
    start, end, _label = _resolve_time_window(message, now)

    assert start.strftime("%Y-%m-%d %H:%M") == start_text
    assert end.strftime("%Y-%m-%d %H:%M") == end_text


@pytest.mark.parametrize(
    "message, expected",
    [
        ("SW-01 昨晚为什么掉线？", True),
        ("核心交换机凌晨为什么离线了", True),
        ("这台设备刚刚掉线了吗", False),  # outage marker alone, no why/time -> not hijacked
        ("有没有离线设备", False),  # plain status check must not be hijacked
        ("配置一下 VLAN", False),
    ],
)
def test_is_outage_question_detection(message, expected):
    assert is_outage_question(message) is expected


def _seed_device(connection, *, device_id, hostname, site_id):
    connection.execute(
        "INSERT INTO devices (id, hostname, ip_address, vendor, device_category, status, site_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (device_id, hostname, "10.0.0.1", "h3c", "switch", "online", site_id),
    )
    connection.commit()


def _window_timestamp(hours_after_start: float = 2.0) -> str:
    """A timestamp safely inside the agreed 昨晚18:00-今06:00 (Shanghai) window."""
    now = datetime.now(_SHANGHAI_TZ)
    anchor_day = now.date()
    start = datetime.combine(anchor_day - timedelta(days=1), datetime.min.time(), tzinfo=_SHANGHAI_TZ) + timedelta(hours=18)
    ts = start + timedelta(hours=hours_after_start)
    return ts.astimezone(timezone.utc).isoformat()


def _actor_context():
    return {
        "user_id": f"outage-user-{uuid.uuid4().hex[:8]}",
        "tenant_id": "tenant-default",
        "roles": ["Administrator"],
    }


def test_complete_evidence_tier_separates_facts_from_sources(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        connection.execute(
            "INSERT INTO alert_events (id, dedupe_key, source, severity, title, message, device_id, "
            "interface_name, created_at, resolved_at, workflow_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"alert-{uuid.uuid4().hex[:8]}", f"dedupe-{uuid.uuid4().hex[:8]}", "test", "critical",
                "接口 down", "x", device_id, "GigabitEthernet1/0/1", _window_timestamp(2.0), None, "open",
            ),
        )
        connection.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, admin_status, oper_status, last_flapped) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"if-{uuid.uuid4().hex[:8]}", device_id, "GigabitEthernet1/0/1", "up", "down", _window_timestamp(2.0)),
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert report["module"] == "outage_investigation"
    assert report["status"] == "success"
    assert "掉线调查" in report["summary"]
    assert "告警记录" in report["summary"]
    assert "接口状态" in report["summary"]
    assert "已找到窗口内证据" in report["summary"]
    assert "drifted" not in report["summary"]  # sanity: no leaked internal token
    assert "证据档位=complete" in report["fact_note"]


def test_alert_active_across_window_start_is_included(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    now = datetime.now(_SHANGHAI_TZ)
    window_start = datetime.combine(
        now.date() - timedelta(days=1), datetime.min.time(), tzinfo=_SHANGHAI_TZ
    ) + timedelta(hours=18)
    active_id = f"alert-active-{uuid.uuid4().hex[:8]}"
    resolved_before_id = f"alert-before-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        connection.executemany(
            """INSERT INTO alert_events
               (id, dedupe_key, source, severity, title, message, device_id,
                created_at, resolved_at, workflow_status)
               VALUES (?, ?, 'test', 'major', ?, 'x', ?, ?, ?, ?)""",
            [
                (
                    active_id, f"dedupe-{uuid.uuid4().hex[:8]}", "跨窗口仍活动告警", device_id,
                    (window_start - timedelta(hours=2)).astimezone(timezone.utc).isoformat(),
                    (window_start + timedelta(hours=1)).astimezone(timezone.utc).isoformat(), "resolved",
                ),
                (
                    resolved_before_id, f"dedupe-{uuid.uuid4().hex[:8]}", "窗口前已恢复告警", device_id,
                    (window_start - timedelta(hours=2)).astimezone(timezone.utc).isoformat(),
                    (window_start - timedelta(hours=1)).astimezone(timezone.utc).isoformat(), "resolved",
                ),
            ],
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    alert_evidence = report["source_evidence"]["alert_events"]
    assert active_id in alert_evidence["evidence_ids"]
    assert resolved_before_id not in alert_evidence["evidence_ids"]
    assert "跨窗口仍活动告警" in report["summary"]


def test_telemetry_timeout_keeps_alerts_but_flags_the_gap(isolated_db, monkeypatch):
    from database import get_db_connection
    import ai.services.outage_investigation as outage_mod

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        connection.execute(
            "INSERT INTO alert_events (id, dedupe_key, source, severity, title, message, device_id, "
            "created_at, resolved_at, workflow_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                f"alert-{uuid.uuid4().hex[:8]}", f"dedupe-{uuid.uuid4().hex[:8]}", "test", "major",
                "链路异常", "x", device_id, _window_timestamp(3.0), None, "open",
            ),
        )
        connection.commit()
    finally:
        connection.close()

    real_get_db_connection = outage_mod.get_db_connection
    call_count = {"n": 0}

    def flaky_get_db_connection():
        call_count["n"] += 1
        if call_count["n"] == 2:  # 1st = alerts (ok), 2nd = interfaces (fails)
            raise RuntimeError("simulated interface telemetry timeout")
        return real_get_db_connection()

    monkeypatch.setattr(outage_mod, "get_db_connection", flaky_get_db_connection)

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert report["status"] == "partial"
    assert "接口状态表读取失败" in report["summary"]
    assert "未能验证的部分" in report["summary"]
    assert "链路异常" in report["summary"]
    assert "证据档位=partial_telemetry_timeout" in report["fact_note"]
    assert report["source_evidence"]["interfaces"]["status"] == "error"
    assert any(item["document_id"] == "alert_events" for item in report["citations"])
    assert not any(item["document_id"] == "interfaces" for item in report["citations"])


def test_cmdb_only_tier_never_implies_recovered_or_not_down(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        # Deliberately no alert_events / interfaces rows for this device at all.
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert report["status"] == "success"  # reads succeeded, they were just empty
    assert "仅有 CMDB 档案" in report["summary"]
    assert "不能据此得出" in report["summary"]
    assert "证据档位=cmdb_only" in report["fact_note"]
    assert report["source_evidence"]["alert_events"]["status"] == "empty"
    assert report["source_evidence"]["alert_events"]["evidence_ids"] == []
    assert not any(item["document_id"] == "alert_events" for item in report["citations"])


def test_no_resolvable_device_is_explicit_not_silent(isolated_db):
    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("昨晚为什么掉线？", {}, {})

    assert report["status"] == "partial"
    assert "未能从本次提问中确定具体目标设备" in report["summary"]


def test_investigation_requires_explicit_time_window(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 为什么掉线？", {}, {})
    assert report["status"] == "partial"
    assert report["citations"] == []
    assert "请补充故障发生时间" in report["summary"]


def test_alert_failure_is_not_reported_as_complete_empty_evidence(isolated_db, monkeypatch):
    import ai.services.outage_investigation as outage_mod
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
    finally:
        connection.close()

    real_get_db_connection = outage_mod.get_db_connection
    calls = {"count": 0}

    def fail_alert_query():
        calls["count"] += 1
        if calls["count"] == 1:
            raise RuntimeError("simulated alert database failure")
        return real_get_db_connection()

    monkeypatch.setattr(outage_mod, "get_db_connection", fail_alert_query)
    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert report["status"] == "partial"
    assert "证据完整" not in report["summary"]
    assert "告警数据读取失败" in report["summary"]
    assert report["source_evidence"]["alert_events"]["status"] == "error"
    assert report["source_evidence"]["alert_events"]["error_code"] == "ALERT_QUERY_FAILED"
    assert report["source_evidence"]["interfaces"]["status"] == "empty"
    assert not any(item["document_id"] == "interfaces" for item in report["citations"])
    assert not any(item["document_id"] == "alert_events" for item in report["citations"])


def test_all_source_failures_have_no_citations_or_grounding(isolated_db, monkeypatch):
    import ai.services.outage_investigation as outage_mod
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
    finally:
        connection.close()

    monkeypatch.setattr(
        outage_mod, "get_db_connection",
        lambda: (_ for _ in ()).throw(RuntimeError("simulated database failure")),
    )
    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert report["status"] == "error"
    assert report["citations"] == []
    assert "本次调查无法核实" in report["summary"]
    assert "证据完整" not in report["summary"]


def test_current_down_snapshot_does_not_claim_in_window_outage(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        old_flap = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
        connection.execute(
            "INSERT INTO interfaces (id, device_id, interface_name, admin_status, oper_status, last_flapped) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (f"if-{uuid.uuid4().hex[:8]}", device_id, "GigabitEthernet1/0/1", "up", "down", old_flap),
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert "接口状态表快照" in report["summary"]
    assert "不能证明调查时间范围内发生掉线" in report["summary"]
    assert "已找到窗口内证据" not in report["summary"]


def _insert_telemetry(connection, *, device_id, sampled_at, interface_name="GigabitEthernet1/0/1",
                      status="down", in_bps=1000, out_bps=2000, in_pkts=10, out_pkts=20,
                      in_errors=3, out_errors=4, in_discards=5, out_discards=6, fcs_errors=7):
    connection.execute(
        """
        INSERT INTO interface_telemetry_raw (
            ts, device_id, interface_name, status, in_bps, out_bps,
            in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards, fcs_errors
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sampled_at, device_id, interface_name, status, in_bps, out_bps,
            in_pkts, out_pkts, in_errors, out_errors, in_discards, out_discards, fcs_errors,
        ),
    )


def _insert_change_order(connection, *, order_id, order_number, title, status,
                          target_devices, scheduled_start="", scheduled_end="",
                          actual_start="", actual_end=""):
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """
        INSERT INTO change_orders (
            id, order_number, title, order_type, priority, status, tenant_id,
            target_devices_json, scheduled_start, scheduled_end, actual_start, actual_end,
            created_at, updated_at
        ) VALUES (?, ?, ?, 'config_change', 'medium', ?, 'tenant-default',
                  ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            order_id, order_number, title, status, json.dumps(target_devices),
            scheduled_start, scheduled_end, actual_start, actual_end, now, now,
        ),
    )

def test_windowed_raw_telemetry_signals_and_dated_latest_status(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    in_window = _window_timestamp(2.5)
    latest = datetime.now(timezone.utc).isoformat()
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        _insert_telemetry(connection, device_id=device_id, sampled_at=in_window, status="down")
        _insert_telemetry(
            connection, device_id=device_id, sampled_at=latest, status="up",
            in_bps=3000, out_bps=4000, in_pkts=30, out_pkts=40,
            in_errors=0, out_errors=1, in_discards=2, out_discards=3, fcs_errors=0,
        )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    telemetry = report["source_evidence"]["interface_telemetry_raw"]
    assert telemetry["status"] == "success"
    assert telemetry["coverage"]["window_sample_count"] >= 1
    assert telemetry["coverage"]["latest_sample_per_interface_count"] == 1
    assert telemetry["coverage"]["complete"] is True
    assert telemetry["scope"]["device_id"] == device_id
    assert telemetry["observed_at"]
    assert telemetry["freshness"]["latest_data_at"]
    assert telemetry["evidence_ids"]
    assert "窗口内接口遥测样本" in report["summary"]
    assert "1000.0/2000.0" in report["summary"]
    assert "10/20" in report["summary"]
    assert "3/4" in report["summary"]
    assert "最近采集样本" in report["summary"]
    expected_latest = datetime.fromisoformat(latest).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    assert expected_latest in report["summary"]
    assert report["evidence"] and len(report["evidence"]) <= 8
    assert all(
        {"status", "evidence_ids", "scope", "source", "observed_at", "freshness",
         "coverage", "truncated", "error_code"} <= set(item)
        for item in report["evidence"]
    )


def test_actual_and_scheduled_change_orders_are_exact_target_and_scoped(isolated_db, monkeypatch):
    import ai.services.outage_investigation as outage_mod
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    actual_start = _window_timestamp(3.0)
    actual_end = _window_timestamp(3.5)
    scheduled_start = _window_timestamp(4.0)
    scheduled_end = _window_timestamp(4.5)
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        _insert_change_order(
            connection, order_id="actual-order-id", order_number="CO-ACTUAL",
            title="Actual maintenance", status="completed",
            target_devices=[{"id": device_id, "ip_address": "10.0.0.1"}],
            actual_start=actual_start, actual_end=actual_end,
        )
        _insert_change_order(
            connection, order_id="scheduled-order-id", order_number="CO-PLANNED",
            title="Planned maintenance", status="approved",
            target_devices=[{"id": "different-device", "ip_address": "10.0.0.1"}],
            scheduled_start=scheduled_start, scheduled_end=scheduled_end,
        )
        _insert_change_order(
            connection, order_id="wrong-target-id", order_number="CO-WRONG",
            title="Different IP", status="completed",
            target_devices=[{"id": "different-device", "ip_address": "10.0.0.11"}],
            actual_start=actual_start, actual_end=actual_end,
        )
        connection.commit()
    finally:
        connection.close()

    auth_calls = []

    def scoped_authorize(user, resource_type, action, **scope):
        auth_calls.append((user, resource_type, action, scope))
        return (
            resource_type == "change_order"
            and action == "view"
            and scope.get("tenant_id") == "tenant-default"
            and scope.get("site_id") == "site-a"
            and scope.get("device_group_id") is None
        )

    monkeypatch.setattr(outage_mod, "authorize_resource", scoped_authorize)
    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    assert len(auth_calls) == 1
    assert auth_calls[0][1] == "change_order"
    assert auth_calls[0][2] == "view"
    source = report["source_evidence"]["change_orders"]
    assert source["status"] == "success"
    assert source["scope"]["tenant_id"] == "tenant-default"
    assert source["scope"]["site_id"] == "site-a"
    assert source["scope"]["device_group_id"] is None
    assert set(source["evidence_ids"]) == {"actual-order-id", "scheduled-order-id"}
    assert source["coverage"]["classification_counts"] == {
        "actual_in_window": 1,
        "scheduled_window": 1,
    }
    assert "窗口内实际变更工单" in report["summary"]
    assert "CO-ACTUAL" in report["summary"]
    assert "CO-PLANNED" in report["summary"]
    assert "CO-WRONG" not in report["summary"]
    assert "不能单独证明工单在窗口内实际执行" in report["summary"]
    assert any(item["document_id"] == "change_orders" for item in report["citations"])


def test_change_order_scope_denial_is_unverified_and_does_not_query_orders(isolated_db, monkeypatch):
    import ai.services.outage_investigation as outage_mod
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    actual_start, actual_end = _window_timestamp(2.0), _window_timestamp(2.5)
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        _insert_change_order(
            connection, order_id="secret-order-id", order_number="CO-SECRET",
            title="Restricted maintenance", status="completed",
            target_devices=[{"id": device_id}], actual_start=actual_start, actual_end=actual_end,
        )
        connection.commit()
    finally:
        connection.close()

    calls = []

    def deny(user, resource_type, action, **scope):
        calls.append((user, resource_type, action, scope))
        return False

    monkeypatch.setattr(outage_mod, "authorize_resource", deny)
    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    source = report["source_evidence"]["change_orders"]
    assert report["status"] == "partial"
    assert source["status"] == "denied"
    assert source["error_code"] == "CHANGE_ORDER_SCOPE_DENIED"
    assert source["coverage"]["query_performed"] is False
    assert source["evidence_ids"] == []
    assert "未通过 change_order.view 资源范围授权" in report["summary"]
    assert "不能确认是否存在相关变更" in report["summary"]
    assert "CO-SECRET" not in report["summary"]
    assert not any(item["document_id"] == "change_orders" for item in report["citations"])
    assert len(calls) == 1
    assert calls[0][3] == {
        "tenant_id": "tenant-default",
        "site_id": "site-a",
        "device_group_id": None,
    }

def test_telemetry_truncation_is_exposed_in_source_coverage(isolated_db):
    from database import get_db_connection

    device_id = f"outage-dev-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        _seed_device(connection, device_id=device_id, hostname="SW-01", site_id="site-a")
        for index in range(31):
            _insert_telemetry(
                connection,
                device_id=device_id,
                sampled_at=_window_timestamp(1.0 + index / 60.0),
                in_pkts=index + 1,
            )
        connection.commit()
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):
        report = investigate_outage("SW-01 昨晚为什么掉线？", _actor_context(), {})

    telemetry = report["source_evidence"]["interface_telemetry_raw"]
    assert report["status"] == "partial"
    assert telemetry["status"] == "partial"
    assert telemetry["truncated"] is True
    assert telemetry["coverage"]["complete"] is False
    assert telemetry["coverage"]["window_sample_count"] == 30
    assert len(telemetry["evidence_ids"]) <= 40
