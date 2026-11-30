"""PostgreSQL regressions for asset-view scoping in local ops queries."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from ai.services import copilot_scope
from ai.services.local_ops_queries import (
    query_interface_anomalies,
    query_recent_config_changes,
    query_topology_neighbors,
)
from services.rack_scope_service import RackScope


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _insert_site(connection, site_id: str) -> None:
    connection.execute(
        """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
           VALUES (?, ?, ?, 'active', 'tenant-default')""",
        (site_id, site_id, site_id),
    )


def _insert_device(connection, device_id: str, hostname: str, site_id: str) -> None:
    connection.execute(
        """INSERT INTO devices (id, hostname, site, site_id, tenant_id, status)
           VALUES (?, ?, ?, ?, 'tenant-default', 'online')""",
        (device_id, hostname, site_id, site_id),
    )


def _insert_interface(connection, device_id: str, interface_id: str, status: str) -> None:
    connection.execute(
        """INSERT INTO interfaces (id, device_id, interface_name, admin_status, oper_status)
           VALUES (?, ?, 'GigabitEthernet0/0/1', 'up', ?)""",
        (interface_id, device_id, status),
    )


def _insert_backup(connection, device_id: str, backup_id: str) -> None:
    connection.execute(
        """INSERT INTO config_backups
           (id, device_id, config_type, backup_time, file_path, config_hash)
           VALUES (?, ?, 'running', ?, '', ?)""",
        (backup_id, device_id, datetime.now(timezone.utc).isoformat(), _id("hash")),
    )


def _insert_link(connection, link_id: str, source_id: str, target_id: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """INSERT INTO topology_links
           (id, source_device_id, source_hostname, source_port, target_device_id,
            target_hostname, target_port, discovery_source, status, updated_at, last_seen)
           VALUES (?, ?, 'cached-source-name', 'Gi0/0/1', ?, 'cached-target-name',
                   'Gi0/0/2', 'lldp', 'up', ?, ?)""",
        (link_id, source_id, target_id, now, now),
    )


def test_restricted_site_viewer_full_scope_queries_only_return_site_data(
    isolated_db, make_user
):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    device_a1, device_a2 = _id("device-a1"), _id("device-a2")
    device_b1, device_b2 = _id("device-b1"), _id("device-b2")
    viewer = make_user(_id("local-ops-viewer"), role="Viewer", tenant_id="tenant-default")

    with get_db_connection() as connection:
        _insert_site(connection, site_a)
        _insert_site(connection, site_b)
        _insert_device(connection, device_a1, "SITE-A-SW-01", site_a)
        _insert_device(connection, device_a2, "SITE-A-SW-02", site_a)
        _insert_device(connection, device_b1, "SITE-B-SW-01", site_b)
        _insert_device(connection, device_b2, "SITE-B-SW-02", site_b)
        _insert_interface(connection, device_a1, _id("interface-a"), "up")
        _insert_interface(connection, device_b1, _id("interface-b"), "down")
        _insert_backup(connection, device_a1, _id("backup-a"))
        _insert_backup(connection, device_b1, _id("backup-b"))
        _insert_link(connection, _id("link-a"), device_a1, device_a2)
        _insert_link(connection, _id("link-b"), device_b1, device_b2)
        connection.execute(
            """INSERT INTO user_resource_scopes
               (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
               VALUES (?, ?, 'asset', 'site', ?, '[\"view\"]', ?)""",
            (_id("scope"), viewer["user_id"], site_a, datetime.now(timezone.utc).isoformat()),
        )
        connection.commit()

    scope = copilot_scope.resolve_scope(viewer)
    assert scope.site_ids == (site_a,)
    with copilot_scope.use_scope(scope):
        interfaces = query_interface_anomalies("list all interfaces")
        changes = query_recent_config_changes("list recent changes")
        topology = query_topology_neighbors("show all neighbors")

    assert interfaces["matched_count"] == 1
    assert "SITE-A-SW-01" in interfaces["summary"]
    assert "SITE-B-SW-01" not in interfaces["summary"]
    assert "接口总数 **1**" in interfaces["summary"]
    assert changes["matched_count"] == 1
    assert "SITE-A-SW-01" in changes["summary"]
    assert "SITE-B-SW-01" not in changes["summary"]
    assert topology["matched_count"] == 1
    assert "SITE-A-SW-01" in topology["summary"]
    assert "SITE-B-SW-01" not in topology["summary"]
    # Cached topology hostnames are not treated as authoritative device facts.
    assert "cached-source-name" not in topology["summary"]


def test_explicit_target_matches_exact_authorized_hostname_not_substrings(isolated_db):
    from database import get_db_connection

    site_id = _id("site-target")
    target_id, collision_id = _id("device-exact"), _id("device-collision")
    neighbor_exact, neighbor_collision = _id("device-neighbor"), _id("device-neighbor")
    with get_db_connection() as connection:
        _insert_site(connection, site_id)
        _insert_device(connection, target_id, "EDGE-01", site_id)
        _insert_device(connection, collision_id, "EDGE-010", site_id)
        _insert_device(connection, neighbor_exact, "EDGE-01-PEER", site_id)
        _insert_device(connection, neighbor_collision, "EDGE-010-PEER", site_id)
        _insert_interface(connection, target_id, _id("interface-exact"), "up")
        _insert_interface(connection, collision_id, _id("interface-collision"), "down")
        _insert_backup(connection, target_id, _id("backup-exact"))
        _insert_backup(connection, collision_id, _id("backup-collision"))
        _insert_link(connection, _id("link-exact"), target_id, neighbor_exact)
        _insert_link(connection, _id("link-collision"), collision_id, neighbor_collision)
        connection.commit()

    with copilot_scope.use_scope(RackScope(site_ids=(site_id,))):
        interfaces = query_interface_anomalies("show interface", device_hint="edge-01")
        changes = query_recent_config_changes("show changes", device_hint="edge-01")
        topology = query_topology_neighbors("show neighbors", device_hint="edge-01")

    assert interfaces["matched_count"] == 1
    assert "EDGE-01" in interfaces["summary"]
    assert "EDGE-010" not in interfaces["summary"]
    assert changes["matched_count"] == 1
    assert "EDGE-01" in changes["summary"]
    assert "EDGE-010" not in changes["summary"]
    assert topology["matched_count"] == 1
    assert "EDGE-01-PEER" in topology["summary"]
    assert "EDGE-010" not in topology["summary"]


def test_empty_or_unbound_device_scope_returns_denied_unknown_not_global(isolated_db):
    denied_scope = RackScope(site_ids=())
    with copilot_scope.use_scope(denied_scope):
        empty_results = (
            query_interface_anomalies("list all interfaces"),
            query_recent_config_changes("list recent changes"),
            query_topology_neighbors("show all neighbors"),
        )

    for result in empty_results:
        assert result["denied"] is True
        assert result["status"] == "denied"
        assert result["scope_status"] == "unknown"
        assert result["matched_count"] == 0
        assert result["citations"] == []
        assert result["source_evidence"]
        assert next(iter(result["source_evidence"].values()))["status"] == "denied"
        assert "未知" in result["summary"]
        assert "全网" not in result["summary"]

    # A caller that forgot to bind the request's asset-view scope also fails closed.
    unbound = query_interface_anomalies("list all interfaces")
    assert unbound["denied"] is True
    assert unbound["scope_status"] == "unknown"


def test_empty_and_truncated_local_ops_results_have_explicit_evidence(isolated_db):
    from database import get_db_connection

    site_id = _id("site-evidence")
    device_id, neighbor_id = _id("device-evidence"), _id("device-neighbor")
    hostname = "EVIDENCE-SW-01"
    with get_db_connection() as connection:
        _insert_site(connection, site_id)
        _insert_device(connection, device_id, hostname, site_id)
        _insert_device(connection, neighbor_id, "EVIDENCE-SW-PEER", site_id)
        connection.commit()

    with copilot_scope.use_scope(RackScope(site_ids=(site_id,))):
        empty_results = (
            query_interface_anomalies("list all interfaces", device_hint=hostname),
            query_recent_config_changes("list recent backups", device_hint=hostname),
            query_topology_neighbors("show neighbors", device_hint=hostname),
        )
    for result in empty_results:
        assert result["status"] == "empty"
        assert result["matched_count"] == 0
        assert result["citations"] == []
        evidence = next(iter(result["source_evidence"].values()))
        assert evidence["status"] == "empty"
        assert evidence["evidence_ids"] == []
        assert evidence["coverage"]["complete"] is True
        assert evidence["freshness"]["status"] == "unknown"

    with get_db_connection() as connection:
        now = datetime.now(timezone.utc).isoformat()
        connection.executemany(
            """INSERT INTO interfaces
               (id, device_id, interface_name, admin_status, oper_status)
               VALUES (?, ?, ?, 'up', 'up')""",
            [(_id("if-evidence"), device_id, f"GigabitEthernet0/0/{index}") for index in range(31)],
        )
        connection.executemany(
            """INSERT INTO config_backups
               (id, device_id, config_type, backup_time, file_path, config_hash)
               VALUES (?, ?, 'running', ?, '', ?)""",
            [(_id("backup-evidence"), device_id, now, _id("hash")) for _ in range(31)],
        )
        connection.executemany(
            """INSERT INTO topology_links
               (id, source_device_id, source_port, target_device_id, target_port,
                discovery_source, status, updated_at, last_seen)
               VALUES (?, ?, 'Gi0/0/1', ?, 'Gi0/0/2', 'lldp', 'up', ?, ?)""",
            [(_id("link-evidence"), device_id, neighbor_id, now, now) for _ in range(51)],
        )
        connection.commit()

    with copilot_scope.use_scope(RackScope(site_ids=(site_id,))):
        truncated_results = (
            query_interface_anomalies("list all interfaces", device_hint=hostname),
            query_recent_config_changes("list recent backups", device_hint=hostname),
            query_topology_neighbors("show neighbors", device_hint=hostname),
        )
    for result, expected_count in zip(truncated_results, (30, 30, 50)):
        assert result["status"] == "partial"
        assert result["truncated"] is True
        assert result["matched_count"] == expected_count
        assert result["citations"]
        evidence = next(iter(result["source_evidence"].values()))
        assert evidence["status"] == "partial"
        assert evidence["coverage"]["returned_count"] == expected_count
        assert len(evidence["evidence_ids"]) <= 40
        assert evidence["coverage"]["complete"] is False
