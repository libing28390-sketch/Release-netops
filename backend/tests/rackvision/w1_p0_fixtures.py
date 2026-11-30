"""Shared W0/W1 PostgreSQL fixtures for P0 authorization and placement concurrency tests.

Provides:
1. A two-tenant, four-site RBAC topology matching V2.1 Section 3 (SEC-01) with
   multi-token HTTP dispatch so multiple personas can be exercised in one test.
2. Pre/post database state snapshotting to prove rejected requests produce zero
   persistent mutations (racks, ODF frames/trays/ports, placements, assets).
3. Real multi-connection PostgreSQL barrier runner and placement invariant
   checker for DATA-01 concurrency verification.
"""

from __future__ import annotations

import asyncio
import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any, Callable

import httpx

import database
from api import users
from main import app
from services import odf_service


def unique_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def api_request(method: str, path: str, **kwargs) -> httpx.Response:
    """Execute an in-process ASGI HTTP request against the FastAPI app."""

    async def _run() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, path, **kwargs)

    return asyncio.run(_run())


@dataclass
class MultiTenantAuthEnv:
    """Two-tenant, four-site RBAC fixture for SEC-01 negative authorization tests."""

    tenant_a: str
    tenant_b: str
    site_a1: str
    site_a2: str
    site_b1: str
    site_b2: str
    admin_a: dict[str, Any]
    operator_a1: dict[str, Any]
    viewer_a1: dict[str, Any]
    no_rack_operator_a: dict[str, Any]
    operator_b1: dict[str, Any]
    _tokens: dict[str, dict[str, Any]]

    def headers(self, user: dict[str, Any]) -> dict[str, str]:
        for token, payload in self._tokens.items():
            if payload["user_id"] == user["user_id"]:
                return {"Authorization": f"Bearer {token}"}
        raise KeyError(f"No test session token registered for user {user['username']}")


def _grant_site_scope(
    conn,
    *,
    user_id: str,
    resource_type: str,
    site_id: str,
    actions: list[str],
) -> None:
    conn.execute(
        """INSERT INTO user_resource_scopes (
               id, user_id, resource_type, scope_type, scope_id,
               actions_json, created_at
           ) VALUES (?, ?, ?, 'site', ?, ?, CURRENT_TIMESTAMP)""",
        (
            unique_id("scope"),
            user_id,
            resource_type,
            site_id,
            json.dumps(actions),
        ),
    )


def seed_two_tenant_topology(
    isolated_db,
    make_user,
    monkeypatch,
    *,
    deactivate_default_sites: bool = False,
) -> MultiTenantAuthEnv:
    """Seed two tenants, two sites per tenant, and five RBAC personas.

    Personas:
      - admin_a: Administrator in tenant_a
      - operator_a1: Operator in tenant_a scoped ONLY to site_a1 (rack + asset)
      - viewer_a1: Viewer in tenant_a scoped ONLY to site_a1 (rack + asset view)
      - no_rack_operator_a: Operator in tenant_a with NO rack scope (asset-only on site_a1)
      - operator_b1: Operator in tenant_b scoped ONLY to site_b1 (rack + asset)
    """
    tenant_a = unique_id("tenant-a")
    tenant_b = unique_id("tenant-b")
    site_a1 = unique_id("site-a1")
    site_a2 = unique_id("site-a2")
    site_b1 = unique_id("site-b1")
    site_b2 = unique_id("site-b2")

    conn = isolated_db["module"].get_db_connection()
    try:
        odf_service.ensure_odf_tables(conn, force=True)
        if deactivate_default_sites:
            conn.execute("UPDATE sites SET status = 'inactive'")
        for tenant_id, label in ((tenant_a, "Tenant A"), (tenant_b, "Tenant B")):
            conn.execute(
                "INSERT INTO tenants (id, name, description) VALUES (?, ?, ?)",
                (tenant_id, label, f"W0 P0 fixture {label}"),
            )
        for site_id, tenant_id, code, name in (
            (site_a1, tenant_a, f"SA1-{site_a1[-4:].upper()}", f"Site A1 {site_a1[-4:]}"),
            (site_a2, tenant_a, f"SA2-{site_a2[-4:].upper()}", f"Site A2 {site_a2[-4:]}"),
            (site_b1, tenant_b, f"SB1-{site_b1[-4:].upper()}", f"Site B1 {site_b1[-4:]}"),
            (site_b2, tenant_b, f"SB2-{site_b2[-4:].upper()}", f"Site B2 {site_b2[-4:]}"),
        ):
            conn.execute(
                """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
                   VALUES (?, ?, ?, 'active', ?)""",
                (site_id, code, name, tenant_id),
            )
        conn.commit()
    finally:
        conn.close()

    admin_a = make_user(unique_id("admin-a"), role="Administrator", tenant_id=tenant_a)
    operator_a1 = make_user(unique_id("op-a1"), role="Operator", tenant_id=tenant_a)
    viewer_a1 = make_user(unique_id("view-a1"), role="Viewer", tenant_id=tenant_a)
    no_rack_operator_a = make_user(unique_id("norack-a"), role="Operator", tenant_id=tenant_a)
    operator_b1 = make_user(unique_id("op-b1"), role="Operator", tenant_id=tenant_b)

    conn = isolated_db["module"].get_db_connection()
    try:
        full_actions = ["view", "create", "update", "delete", "verify"]
        _grant_site_scope(conn, user_id=operator_a1["user_id"], resource_type="rack", site_id=site_a1, actions=full_actions)
        _grant_site_scope(conn, user_id=operator_a1["user_id"], resource_type="asset", site_id=site_a1, actions=full_actions)
        _grant_site_scope(conn, user_id=viewer_a1["user_id"], resource_type="rack", site_id=site_a1, actions=["view"])
        _grant_site_scope(conn, user_id=viewer_a1["user_id"], resource_type="asset", site_id=site_a1, actions=["view"])
        # Grant asset scope only; explicitly NO rack scope (and restrict rack to a non-existent site so
        # legacy empty-scope fallback cannot mask missing rack permission if tested separately).
        _grant_site_scope(conn, user_id=no_rack_operator_a["user_id"], resource_type="asset", site_id=site_a1, actions=full_actions)
        _grant_site_scope(conn, user_id=no_rack_operator_a["user_id"], resource_type="rack", site_id=unique_id("no-access-site"), actions=["view"])
        _grant_site_scope(conn, user_id=operator_b1["user_id"], resource_type="rack", site_id=site_b1, actions=full_actions)
        _grant_site_scope(conn, user_id=operator_b1["user_id"], resource_type="asset", site_id=site_b1, actions=full_actions)
        conn.commit()
    finally:
        conn.close()

    tokens: dict[str, dict[str, Any]] = {}
    for user in (admin_a, operator_a1, viewer_a1, no_rack_operator_a, operator_b1):
        token = f"tok-{user['username']}"
        payload = {
            "user_id": user["user_id"],
            "id": user["user_id"],
            "username": user["username"],
            "role": user["role"],
            "tenant_id": user["tenant_id"],
        }
        tokens[token] = payload

    monkeypatch.setattr(users, "validate_session_token", lambda token: tokens.get(token))

    return MultiTenantAuthEnv(
        tenant_a=tenant_a,
        tenant_b=tenant_b,
        site_a1=site_a1,
        site_a2=site_a2,
        site_b1=site_b1,
        site_b2=site_b2,
        admin_a=admin_a,
        operator_a1=operator_a1,
        viewer_a1=viewer_a1,
        no_rack_operator_a=no_rack_operator_a,
        operator_b1=operator_b1,
        _tokens=tokens,
    )


def snapshot_db_state(conn) -> dict[str, Any]:
    """Capture row counts and key mutable projections for zero-mutation assertions."""

    def _rows(query: str) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in conn.execute(query).fetchall()]

    return {
        "racks": _rows(
            "SELECT id, site_id, name, rack_code, layout_revision FROM racks ORDER BY id"
        ),
        "odf_frames": _rows(
            "SELECT id, site_id, rack_id, frame_code, name FROM odf_frames ORDER BY id"
        ),
        "odf_trays_count": int(conn.execute("SELECT COUNT(*) FROM odf_trays").fetchone()[0]),
        "odf_ports_count": int(conn.execute("SELECT COUNT(*) FROM odf_ports").fetchone()[0]),
        "rack_devices": _rows(
            "SELECT id, rack_id, asset_id, start_u, height_u, position, mount_kind FROM rack_devices ORDER BY id"
        ),
        "asset_projections": _rows(
            """SELECT id, site_id, rack_id, rack_position, rack_mount_kind,
                      rack_location_status, rack_unit, planned_start_u
               FROM physical_assets ORDER BY id"""
        ),
    }


def assert_no_db_mutation(before: dict[str, Any], after: dict[str, Any], context: str = "") -> None:
    """Assert that a rejected request caused zero persistent database mutations."""
    prefix = f"[{context}] " if context else ""
    assert after == before, f"{prefix}Rejected request mutated database state:\nbefore={before}\nafter={after}"


def run_concurrent_pg_ops(
    operations: list[Callable[[Any], Any]],
    *,
    timeout: float = 15.0,
) -> list[tuple[bool, Any]]:
    """Run callables concurrently on independent PostgreSQL connections using a barrier.

    Each callable receives its own fresh ``database.get_db_connection()`` handle.
    Returns ``[(ok, result_or_exception), ...]`` in the same order as ``operations``.
    """
    barrier = threading.Barrier(len(operations), timeout=timeout)

    def _worker(fn: Callable[[Any], Any]) -> tuple[bool, Any]:
        conn = database.get_db_connection()
        try:
            barrier.wait()
            return True, fn(conn)
        except Exception as exc:
            try:
                conn.rollback()
            except Exception:
                pass
            return False, exc
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=len(operations)) as pool:
        futures = [pool.submit(_worker, op) for op in operations]
        return [fut.result(timeout=timeout) for fut in futures]


def assert_placement_invariants(conn) -> None:
    """Verify canonical rack_devices & physical_assets projection invariants in PostgreSQL."""
    # 1. No asset_id appears in more than one rack_devices row.
    dup_assets = conn.execute(
        """SELECT asset_id, COUNT(*) AS cnt
           FROM rack_devices
           WHERE asset_id IS NOT NULL AND TRIM(asset_id) <> ''
           GROUP BY asset_id
           HAVING COUNT(*) > 1"""
    ).fetchall()
    assert not dup_assets, f"Duplicate canonical asset placements found: {[tuple(r) for r in dup_assets]}"

    # 2. No overlapping U-slots on the same rack + same side (full-depth occupies front & rear).
    placements = conn.execute(
        """SELECT id, rack_id, start_u, height_u, position, mount_kind
           FROM rack_devices
           WHERE COALESCE(mount_kind, 'u_mount') = 'u_mount'
             AND start_u IS NOT NULL AND start_u > 0"""
    ).fetchall()
    occupied: dict[tuple[str, int, str], str] = {}
    for row in placements:
        pid = str(row["id"])
        rack_id = str(row["rack_id"])
        start_u = int(row["start_u"])
        height_u = max(1, int(row["height_u"] or 1))
        pos = str(row["position"] or "front").strip().lower()
        sides = ("front", "rear") if pos in ("both", "full", "full_depth", "front_rear") else (pos,)
        for u in range(start_u, start_u + height_u):
            for side in sides:
                key = (rack_id, u, side)
                assert key not in occupied, (
                    f"Overlapping U-slot {key}: existing={occupied[key]}, conflicting={pid}"
                )
                occupied[key] = pid

    # 3. Every rack_devices row with non-empty asset_id matches physical_assets projection.
    canonical_by_asset: dict[str, dict[str, Any]] = {}
    for row in conn.execute(
        """SELECT id, rack_id, asset_id, start_u, mount_kind
           FROM rack_devices
           WHERE asset_id IS NOT NULL AND TRIM(asset_id) <> ''"""
    ).fetchall():
        canonical_by_asset[str(row["asset_id"])] = {
            "placement_id": str(row["id"]),
            "rack_id": str(row["rack_id"]),
            "start_u": row["start_u"],
            "mount_kind": str(row["mount_kind"] or "u_mount"),
        }

    assets_rows = conn.execute(
        "SELECT id, rack_id, planned_start_u, rack_location_status FROM physical_assets"
    ).fetchall()
    for row in assets_rows:
        aid = str(row["id"])
        proj_rack = str(row["rack_id"] or "").strip()
        proj_u = row["planned_start_u"]
        canonical = canonical_by_asset.get(aid)
        if canonical is None:
            assert proj_rack == "", (
                f"Stale rack projection on uninstalled/rebound asset {aid}: "
                f"rack_id={proj_rack!r}, planned_start_u={proj_u!r}, status={row['rack_location_status']!r}"
            )
        else:
            assert proj_rack == canonical["rack_id"], (
                f"Asset {aid} rack_id projection mismatch: asset={proj_rack!r}, canonical={canonical['rack_id']!r}"
            )
            if canonical["mount_kind"] == "u_mount":
                assert proj_u == canonical["start_u"], (
                    f"Asset {aid} planned_start_u mismatch: asset={proj_u!r}, canonical={canonical['start_u']!r}"
                )
