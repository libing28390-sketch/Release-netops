"""PR-04 tests for atomic site import (C-02), Redis cooldown recovery (C-04), and PG reference safety (C-07)."""

from __future__ import annotations

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import psycopg2
import pytest

import database
from api import cmdb as cmdb_api
from schemas.schemas import SiteCreate, SiteImportRequest
from services import cmdb_cache_service, cmdb_service
from services.cmdb_cache_service import CmdbQueryCache, REDIS_FAILURE_COOLDOWN_SECONDS


def _uid(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


def test_pr04_c02_site_import_rolls_back_entire_batch_on_real_pg_insert_constraint_failure(isolated_db, monkeypatch):
    """C-02: Real PostgreSQL CheckViolation on row 5 rolls back rows 1..4 with zero persisted sites."""
    audit_calls: list[tuple] = []
    cache_invalidations: list[str] = []
    monkeypatch.setattr(cmdb_api, "_audit", lambda *args, **kwargs: audit_calls.append(args))
    monkeypatch.setattr(cmdb_api, "invalidate_read_cache", lambda domain: cache_invalidations.append(domain))

    prefix = _uid("pg-chk")
    conn = isolated_db["module"].get_db_connection()
    try:
        conn.execute(
            f"ALTER TABLE sites ADD CONSTRAINT chk_pr04_fail_row5 CHECK (site_name <> '{prefix}-5')"
        )
        conn.commit()
    finally:
        conn.close()

    rows = [
        SiteCreate(
            site_name=f"{prefix}-{i}",
            contact_name="NetOps",
            contact_phone="13800138000",
            contact_email="netops@example.com",
            status="active",
        )
        for i in range(1, 6)
    ]
    with pytest.raises(psycopg2.errors.CheckViolation):
        cmdb_api.api_import_sites(
            SiteImportRequest(rows=rows),
            user={"username": "importer", "role": "Operator"},
        )

    assert audit_calls == []
    assert cache_invalidations == []

    # Verify rows 1..4 were rolled back in PostgreSQL and a pooled connection works cleanly.
    conn = database.get_db_connection()
    try:
        persisted = conn.execute(
            "SELECT COUNT(*) FROM sites WHERE site_name LIKE ?",
            (f"{prefix}-%",),
        ).fetchone()[0]
        assert int(persisted) == 0, f"Expected 0 persisted sites after PG CheckViolation, found {persisted}"
    finally:
        conn.close()


def test_pr04_c02_site_import_rolls_back_entire_batch_on_row5_insert_failure(isolated_db, monkeypatch):
    """C-02: If row 5 fails during the INSERT phase, rows 1..4 must be rolled back with zero audit/cache side effects."""
    audit_calls: list[tuple] = []
    cache_invalidations: list[str] = []
    monkeypatch.setattr(cmdb_api, "_audit", lambda *args, **kwargs: audit_calls.append(args))
    monkeypatch.setattr(cmdb_api, "invalidate_read_cache", lambda domain: cache_invalidations.append(domain))

    real_create_site = cmdb_service.create_site
    call_count = {"n": 0}

    def _fail_on_fifth(conn, **kwargs):
        call_count["n"] += 1
        if call_count["n"] == 5:
            raise ValueError("Simulated INSERT failure at row 5")
        return real_create_site(conn, **kwargs)

    monkeypatch.setattr(cmdb_service, "create_site", _fail_on_fifth)

    prefix = _uid("atomic-site")
    rows = [
        SiteCreate(
            site_name=f"{prefix}-{i}",
            contact_name="NetOps",
            contact_phone="13800138000",
            contact_email="netops@example.com",
            status="active",
        )
        for i in range(1, 6)
    ]
    result = cmdb_api.api_import_sites(
        SiteImportRequest(rows=rows),
        user={"username": "importer", "role": "Operator"},
    )
    assert result["data"]["imported"] == 0
    assert result["data"]["failed"] == 1
    assert result["data"]["errors"][0]["row"] == 6  # row 5 in 1-based data (header=1, data starts at 2)
    assert audit_calls == [], "Failed batch must not emit audit events"
    assert cache_invalidations == [], "Failed batch must not invalidate caches"

    conn = isolated_db["module"].get_db_connection()
    try:
        persisted = conn.execute(
            "SELECT COUNT(*) FROM sites WHERE site_name LIKE ?",
            (f"{prefix}-%",),
        ).fetchone()[0]
        assert int(persisted) == 0, f"Expected 0 persisted sites after rollback, found {persisted}"
    finally:
        conn.close()


def test_pr04_c02_concurrent_site_imports_serialize_without_duplicates(isolated_db, monkeypatch):
    """C-02: Two concurrent imports of the same site name produce exactly 1 persisted site."""
    monkeypatch.setattr(cmdb_api, "_audit", lambda *args, **kwargs: None)
    shared_name = _uid("concurrent-site")
    barrier = threading.Barrier(2, timeout=15.0)

    def _worker():
        barrier.wait()
        return cmdb_api.api_import_sites(
            SiteImportRequest(
                rows=[
                    SiteCreate(
                        site_name=shared_name,
                        contact_name="NetOps",
                        contact_phone="13800138000",
                        contact_email="netops@example.com",
                        status="active",
                    )
                ]
            ),
            user={"username": "importer", "role": "Operator"},
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futs = [pool.submit(_worker), pool.submit(_worker)]
        results = [f.result(timeout=20.0) for f in futs]

    imported_counts = sorted(r["data"]["imported"] for r in results)
    assert imported_counts == [0, 1], f"Expected exactly one winner and one duplicate rejection: {results}"

    conn = isolated_db["module"].get_db_connection()
    try:
        cnt = conn.execute(
            "SELECT COUNT(*) FROM sites WHERE LOWER(TRIM(site_name)) = ?",
            (shared_name.lower(),),
        ).fetchone()[0]
        assert int(cnt) == 1
    finally:
        conn.close()


def test_pr04_c04_redis_cooldown_recovery_resumes_caching_after_outage(monkeypatch):
    """C-04: After a Redis failure and cooldown expiry, _cached_cmdb_projection probes Redis and resumes caching."""

    class FlakyRedis:
        def __init__(self) -> None:
            self.down = True
            self.store: dict[str, str] = {}

        def get(self, key: str):
            if self.down:
                raise ConnectionError("redis down")
            return self.store.get(key)

        def set(self, key: str, value: str, *, ex: int, nx: bool = False):
            if self.down:
                raise ConnectionError("redis down")
            if nx and key in self.store:
                return None
            self.store[key] = value
            return True

        def eval(self, script: str, numkeys: int, *args):
            if self.down:
                raise ConnectionError("redis down")
            key, token = args
            if self.store.get(key) == token:
                self.store.pop(key, None)
                return 1
            return 0

    clock = {"now": 1000.0}
    monkeypatch.setattr(cmdb_cache_service, "_monotonic", lambda: clock["now"])

    flaky = FlakyRedis()
    cache = CmdbQueryCache("nexora:test:pr04:v1", flaky, ttl_seconds=60)
    monkeypatch.setattr(cmdb_api, "get_cmdb_query_cache", lambda: cache)

    builds = {"count": 0}

    def _build():
        builds["count"] += 1
        return {"items": [{"id": "if-1"}], "build": builds["count"]}

    gen = {"cmdb": {"bindings": 1}}
    scope = {"role": "Viewer", "tenant_id": "tenant-a", "site_ids": ["site-a1"]}
    query = {"page": 1}

    # 1. Redis is down -> fails open, records failure, enters cooldown.
    val1, state1 = cmdb_api._cached_cmdb_projection("bindings", gen, scope, query, _build)
    assert state1 == "bypass"
    assert val1["build"] == 1
    assert cache.last_failure_kind == "ConnectionError"
    assert cache.is_cooling_down is True

    # 2. During cooldown (even if Redis recovers early), fast bypass without hitting Redis.
    flaky.down = False
    clock["now"] += 1.0
    val2, state2 = cmdb_api._cached_cmdb_projection("bindings", gen, scope, query, _build)
    assert state2 == "bypass"
    assert val2["build"] == 2

    # 3. After cooldown expires, _cached_cmdb_projection must NOT be blocked by stale last_failure_kind!
    clock["now"] += REDIS_FAILURE_COOLDOWN_SECONDS + 1.0
    assert cache.is_cooling_down is False
    val3, state3 = cmdb_api._cached_cmdb_projection("bindings", gen, scope, query, _build)
    assert state3 == "miss", f"Expected cache recovery miss after cooldown, got {state3}"
    assert cache.last_failure_kind is None
    assert val3["build"] == 3

    # 4. Subsequent read hits Redis cache without rebuilding!
    val4, state4 = cmdb_api._cached_cmdb_projection("bindings", gen, scope, query, _build)
    assert state4 == "hit"
    assert val4["build"] == 3
    assert builds["count"] == 3

    # 5. Generation advance (C-06) isolates new revision from old cached snapshot.
    gen_next = {"cmdb": {"bindings": 2}}
    val5, state5 = cmdb_api._cached_cmdb_projection("bindings", gen_next, scope, query, _build)
    assert state5 == "miss"
    assert val5["build"] == 4


def test_pr04_c07_reference_check_db_error_blocks_delete_and_missing_schema_is_clean(isolated_db, monkeypatch):
    """C-07 (PG-01): Reference check errors must never be swallowed as 0 references; missing legacy tables stay clean."""
    conn = isolated_db["module"].get_db_connection()
    try:
        site = cmdb_service.create_site(conn, site_name=_uid("pg01-site"))

        # 1. Missing legacy table/column returns 0 via metadata probe without aborting PG transaction.
        assert cmdb_service._safe_count_reference(conn, "nonexistent_legacy_table", "site_id", site["id"]) == 0
        # Outer PG transaction must still be completely usable!
        assert conn.execute("SELECT 1").fetchone()[0] == 1

        # 2. A real DB error during reference checking must propagate and NOT delete the site.
        def _boom(*args, **kwargs):
            raise RuntimeError("Simulated PostgreSQL lock timeout during reference check")

        monkeypatch.setattr(cmdb_service, "_count_reference", _boom)
        with pytest.raises(RuntimeError, match="Simulated PostgreSQL lock timeout"):
            cmdb_service.delete_site(conn, site["id"])

        # Site must still exist in PostgreSQL!
        still_there = cmdb_service.get_site(conn, site["id"])
        assert still_there["id"] == site["id"]
        monkeypatch.undo()

        # 3. Real PostgreSQL SQL statement failure (DivisionByZero on a real schema view)
        # must propagate, leave the site intact, rollback cleanly, and allow pool reuse.
        conn.execute("CREATE OR REPLACE VIEW v_broken_ref_check AS SELECT id, (1 / 0)::text AS site_id FROM sites")
        conn.commit()
        broken_conn = database.get_db_connection()
        try:
            with pytest.raises(psycopg2.errors.DivisionByZero):
                cmdb_service._safe_count_reference(broken_conn, "v_broken_ref_check", "site_id", site["id"])
        finally:
            broken_conn.close()

        # Next pooled connection must be healthy and NOT stuck in InFailedSqlTransaction.
        reused_conn = database.get_db_connection()
        try:
            assert reused_conn.execute("SELECT 1").fetchone()[0] == 1
            assert cmdb_service.get_site(reused_conn, site["id"])["id"] == site["id"]
        finally:
            reused_conn.close()
    finally:
        conn.close()
