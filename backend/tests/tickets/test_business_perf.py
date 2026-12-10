"""PR10 performance baseline (task book 15.1).  Opt-in: NEXORA_PERF=1.

Synthetic data: 3000 services, 100 sales accounts, 100k audit events.
Reports p50/p95 and asserts the suggested gates (sales list 20 rows ≤ 500 ms,
audit list ≤ 500 ms).  These are local-machine numbers, not a production promise.
"""
from __future__ import annotations

import os
import statistics
import time
import uuid

import pytest

from database import get_db_connection
from services import audit_service
from services import sales_assignment_service as sales

pytestmark = pytest.mark.skipif(os.environ.get("NEXORA_PERF") != "1", reason="set NEXORA_PERF=1 to run")

ADMIN = {"id": "perf-admin", "username": "perf", "role": "Administrator", "tenant_id": ""}


def _timed(fn, runs: int = 30) -> dict:
    samples = []
    for _ in range(runs):
        start = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {"p50": round(statistics.median(samples), 1), "p95": round(samples[int(len(samples) * 0.95) - 1], 1),
            "max": round(samples[-1], 1)}


def _seed(conn) -> list[str]:
    sales_ids = [f"perf-sales-{i:03d}" for i in range(100)]
    conn.execute(
        "INSERT INTO users (id, username, password, role, role_profile, status, created_at, tenant_id, scope_mode) "
        "SELECT 'perf-sales-' || lpad(i::text, 3, '0'), 'perf_sales_' || i, 'x', 'Viewer', 'Sales', 'active', now()::text, "
        "'tenant-default', 'restricted' FROM generate_series(0, 99) AS i")
    conn.execute(
        "INSERT INTO wan_services (id, tenant_id, service_code, name, service_type, delivery_status, contracted_down_bps) "
        "SELECT 'perf-svc-' || i, 'tenant-default', 'PERF-' || i, '性能测试专线 ' || i, 'l3vpn', 'delivered', 1000000000 "
        "FROM generate_series(1, 3000) AS i")
    conn.execute(
        "INSERT INTO wan_service_sales_assignments (id, tenant_id, service_id, sales_user_id, assigned_by) "
        "SELECT 'perf-wsa-' || i, 'tenant-default', 'perf-svc-' || i, 'perf-sales-' || lpad((i % 100)::text, 3, '0'), 'perf' "
        "FROM generate_series(1, 3000) AS i")
    conn.execute(
        "INSERT INTO audit_events (id, event_type, category, severity, status, actor_username, actor_role, source_ip, "
        "summary, created_at, occurred_at, tenant_id) "
        "SELECT 'perf-evt-' || i, CASE WHEN i % 10 = 0 THEN 'LOGIN_FAILED' ELSE 'USER_UPDATE' END, 'identity', 'low', "
        "CASE WHEN i % 10 = 0 THEN 'failed' ELSE 'success' END, 'user_' || (i % 500), 'Viewer', "
        "'198.51.' || (i % 250) || '.' || (i % 200), 'perf event ' || i, "
        "to_char(now() - (i || ' seconds')::interval, 'YYYY-MM-DD\"T\"HH24:MI:SS\"Z\"'), now() - (i || ' seconds')::interval, "
        "'tenant-default' FROM generate_series(1, 100000) AS i")
    conn.execute("ANALYZE wan_services; ANALYZE wan_service_sales_assignments; ANALYZE audit_events; ANALYZE users")
    conn.commit()
    return sales_ids


def test_perf_baseline(isolated_db, capsys):
    with get_db_connection() as conn:
        sales_ids = _seed(conn)
    owner = {"id": sales_ids[7]}
    results = {
        "sales_my_services_20": _timed(lambda: sales.list_my_services(owner, page_size=20)),
        "sales_my_services_search": _timed(lambda: sales.list_my_services(owner, search="专线 1", page_size=20)),
        "admin_services_with_owner_20": _timed(lambda: sales.list_services_with_owner(ADMIN, page_size=20)),
        "admin_unassigned_filter": _timed(lambda: sales.list_services_with_owner(ADMIN, owner="unassigned")),
        "audit_list_20": _timed(lambda: audit_service.list_audit_events(page_size=20)),
        "audit_by_ip": _timed(lambda: audit_service.list_audit_events(source_ip="198.51.7.7")),
        "audit_search": _timed(lambda: audit_service.list_audit_events(search="user_42", page_size=20)),
        "audit_failed_24h": _timed(lambda: audit_service.list_audit_events(status="failed", time_range="24h")),
    }
    assert sales.list_my_services(owner)["total"] == 30
    with capsys.disabled():
        print("\nPERF_RESULTS (ms):")
        for name, value in results.items():
            print(f"  {name}: p50={value['p50']} p95={value['p95']} max={value['max']}")
    assert results["sales_my_services_20"]["p95"] <= 500
    assert results["audit_list_20"]["p95"] <= 500
