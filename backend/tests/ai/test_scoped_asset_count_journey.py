"""Scope-aware tests for the H3C switch count journey and revoked-session
guardrail called out in the handoff: an administrator and a site-A operator
must see different counts for the same question, and a revoked/stale session
focus must never silently widen into the actor's full authorized scope.
"""

from __future__ import annotations

import asyncio
import uuid

from ai.services import copilot_scope
from ai.services.entity_context import resolve_target_entities
from ai.services.natural_query import natural_query_service
from services.rack_scope_service import RackScope


def _seed_topology(connection, *, site_a, site_b):
    connection.execute(
        "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
        (site_a, "SITE-A", "站点A"),
    )
    connection.execute(
        "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
        (site_b, "SITE-B", "站点B"),
    )
    connection.executemany(
        "INSERT INTO devices (id, hostname, ip_address, vendor, device_category, status, site_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            ("sw-01", "SW-01", "10.0.1.1", "h3c", "switch", "online", site_a),
            ("fw-01", "FW-01", "10.0.1.2", "h3c", "firewall", "online", site_a),
            ("sw-02", "SW-02", "10.0.2.1", "h3c", "switch", "online", site_b),
        ],
    )
    connection.commit()


def test_administrator_sees_all_h3c_switches_across_sites(isolated_db):
    from database import get_db_connection

    site_a, site_b = f"site-a-{uuid.uuid4().hex[:6]}", f"site-b-{uuid.uuid4().hex[:6]}"
    connection = get_db_connection()
    try:
        _seed_topology(connection, site_a=site_a, site_b=site_b)
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope()):  # unrestricted = global administrator
        result = asyncio.run(
            natural_query_service.execute_asset_analysis(
                "我有权查看的华三交换机有多少台？",
                filters={"vendor": "h3c", "device_category": "switch"},
            )
        )

    assert result["matched_count"] == 2
    assert {item["id"] for item in result["data"]} == {"sw-01", "sw-02"}


def test_site_a_operator_sees_only_their_own_site_switch(isolated_db):
    from database import get_db_connection

    site_a, site_b = f"site-a-{uuid.uuid4().hex[:6]}", f"site-b-{uuid.uuid4().hex[:6]}"
    connection = get_db_connection()
    try:
        _seed_topology(connection, site_a=site_a, site_b=site_b)
    finally:
        connection.close()

    with copilot_scope.use_scope(RackScope(site_ids=(site_a,))):
        result = asyncio.run(
            natural_query_service.execute_asset_analysis(
                "我有权查看的华三交换机有多少台？",
                filters={"vendor": "h3c", "device_category": "switch"},
            )
        )

    assert result["matched_count"] == 1
    assert {item["id"] for item in result["data"]} == {"sw-01"}
    # Guardrail: the firewall at the same site must never be counted as a switch.
    assert "fw-01" not in {item["id"] for item in result["data"]}


def test_revoked_scope_does_not_leak_the_old_device_focus(isolated_db):
    """A prior turn focused on SW-01 while the actor had site-A access.

    After that access is revoked (scope narrows to no sites at all), a
    pronoun follow-up ("这台设备...") must NOT silently resolve to the old
    device, and must NOT silently widen into the actor's current full scope
    either -- it must come back as explicitly unavailable.
    """
    from database import get_db_connection

    site_a = f"site-a-{uuid.uuid4().hex[:6]}"
    site_b = f"site-b-{uuid.uuid4().hex[:6]}"
    connection = get_db_connection()
    try:
        _seed_topology(connection, site_a=site_a, site_b=site_b)
    finally:
        connection.close()

    saved_ctx = {
        "active_device": {
            "id": "sw-01",
            "hostname": "SW-01",
            "ip_address": "10.0.1.1",
            "vendor": "h3c",
        }
    }

    # Access to every site (including site_a) has since been revoked.
    with copilot_scope.use_scope(RackScope(site_ids=())):
        entities = resolve_target_entities("这台设备为什么掉线", saved_ctx)

    assert entities["scope_mode"] == "unavailable"
    assert entities["device"] is None
