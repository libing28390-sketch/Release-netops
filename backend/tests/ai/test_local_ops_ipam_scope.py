"""PostgreSQL regressions for IPAM authorization in Copilot local queries."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from ai.services import local_ops_queries


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _actor(user: dict, *, scope_mode: str = "restricted") -> dict:
    return {**user, "id": user["user_id"], "scope_mode": scope_mode}


def _insert_site(connection, site_id: str) -> None:
    connection.execute(
        """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
           VALUES (?, ?, ?, 'active', 'tenant-default')""",
        (site_id, site_id, site_id),
    )


def _insert_prefix(connection, prefix_id: str, cidr: str, site_id: str) -> None:
    connection.execute(
        """INSERT INTO prefixes
           (id, prefix, prefix_cidr, name, status, gateway, description, site_id, tenant_id, created_at)
           VALUES (?, ?, ?, ?, 'active', ?, '', ?, 'tenant-default', ?)""",
        (prefix_id, cidr, cidr, f"name-{site_id}", cidr.split("/")[0], site_id, datetime.now(timezone.utc).isoformat()),
    )


def _insert_address(connection, address_id: str, prefix_id: str, address: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    connection.execute(
        """INSERT INTO ip_addresses
           (id, subnet_id, address, address_inet, status, created_at, updated_at)
           VALUES (?, ?, ?, ?::inet, 'active', ?, ?)""",
        (address_id, prefix_id, address, address, now, now),
    )


def _grant(connection, user_id: str, resource: str, scope_type: str, scope_id: str) -> None:
    connection.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, ?, ?, ?, '[\"view\"]', ?)""",
        (_id("scope"), user_id, resource, scope_type, scope_id, datetime.now(timezone.utc).isoformat()),
    )
    connection.execute("UPDATE users SET scope_mode = 'restricted' WHERE id = ?", (user_id,))


def test_ipam_requires_prefix_view_and_filters_site_and_exact_target(isolated_db, make_user):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    prefix_a, prefix_b = _id("prefix-a"), _id("prefix-b")
    viewer = make_user(_id("ipam-viewer"), role="Viewer", tenant_id="tenant-default")
    connection = get_db_connection()
    try:
        _insert_site(connection, site_a)
        _insert_site(connection, site_b)
        _insert_prefix(connection, prefix_a, "10.10.0.0/24", site_a)
        _insert_prefix(connection, prefix_b, "10.20.0.0/24", site_b)
        _insert_address(connection, _id("ip-a"), prefix_a, "10.10.0.10")
        _insert_address(connection, _id("ip-b"), prefix_b, "10.20.0.10")
        # An asset/site grant alone must not become prefix.view permission.
        _grant(connection, viewer["user_id"], "asset", "site", site_a)
        connection.commit()
    finally:
        connection.close()

    actor = _actor(viewer)
    denied = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes", actor=actor)
    assert denied["status"] == "denied"
    assert denied["citations"] == []
    assert denied["error_code"] == "IPAM_PREFIX_SCOPE_DENIED"

    connection = get_db_connection()
    try:
        _grant(connection, viewer["user_id"], "prefix", "site", site_a)
        connection.commit()
    finally:
        connection.close()

    visible = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes", actor=actor)
    assert visible["status"] == "success"
    assert visible["matched_count"] == 1
    assert "10.10.0.0/24" in visible["summary"]
    assert "10.20.0.0/24" not in visible["summary"]
    assert visible["data"][0]["used"] == 1
    assert visible["evidence_ids"] == [prefix_a]

    out_of_scope_target = local_ops_queries.query_ipam_prefix_usage(
        "IPAM 10.20.0.0/24", prefix_hint="10.20.0.0/24", actor=actor
    )
    assert out_of_scope_target["status"] == "denied"
    assert out_of_scope_target["citations"] == []
    assert "10.20.0.0/24" not in out_of_scope_target["summary"]

    missing_target = local_ops_queries.query_ipam_prefix_usage(
        "IPAM 10.99.0.0/24", prefix_hint="10.99.0.0/24", actor=actor
    )
    assert missing_target["status"] == "denied"
    assert missing_target["citations"] == []
    assert missing_target["evidence_ids"] == []
    assert missing_target["error_code"] == "IPAM_PREFIX_UNAVAILABLE"


def test_ipam_device_group_grant_does_not_expand_prefix_scope_and_tenant_grant_matches_api(isolated_db, make_user):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    prefix_a, prefix_b = _id("prefix-a"), _id("prefix-b")
    viewer = make_user(_id("ipam-group-viewer"), role="Viewer", tenant_id="tenant-default")
    connection = get_db_connection()
    try:
        _insert_site(connection, site_a)
        _insert_site(connection, site_b)
        _insert_prefix(connection, prefix_a, "10.30.0.0/24", site_a)
        _insert_prefix(connection, prefix_b, "10.40.0.0/24", site_b)
        _grant(connection, viewer["user_id"], "prefix", "device_group", _id("group"))
        connection.commit()
    finally:
        connection.close()

    actor = _actor(viewer)
    group_only = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes", actor=actor)
    assert group_only["status"] == "denied"
    assert group_only["citations"] == []

    connection = get_db_connection()
    try:
        _grant(connection, viewer["user_id"], "prefix", "tenant", "tenant-default")
        connection.commit()
    finally:
        connection.close()

    tenant_visible = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes", actor=actor)
    assert tenant_visible["status"] == "success"
    assert tenant_visible["matched_count"] == 2
    assert "10.30.0.0/24" in tenant_visible["summary"]
    assert "10.40.0.0/24" in tenant_visible["summary"]


def test_ipam_missing_actor_is_denied_and_database_failure_is_error(isolated_db, make_user, monkeypatch):
    from database import get_db_connection

    site_id, prefix_id = _id("site"), _id("prefix")
    viewer = make_user(_id("ipam-error-viewer"), role="Viewer", tenant_id="tenant-default")
    connection = get_db_connection()
    try:
        _insert_site(connection, site_id)
        _insert_prefix(connection, prefix_id, "10.50.0.0/24", site_id)
        _grant(connection, viewer["user_id"], "prefix", "site", site_id)
        connection.commit()
    finally:
        connection.close()

    missing_actor = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes")
    assert missing_actor["status"] == "denied"
    assert missing_actor["error_code"] == "IPAM_ACTOR_REQUIRED"
    assert missing_actor["citations"] == []

    def fail_db():
        raise RuntimeError("simulated database outage")

    monkeypatch.setattr(local_ops_queries, "get_db_connection", fail_db)
    failed = local_ops_queries.query_ipam_prefix_usage("list IPAM prefixes", actor=_actor(viewer))
    assert failed["status"] == "error"
    assert failed["error_code"] == "IPAM_QUERY_FAILED"
    assert failed["citations"] == []
    assert "不能据此认定没有" in failed["summary"]


def test_ipam_prefix_limit_is_reported_as_partial(isolated_db, make_user):
    from database import get_db_connection

    site_id = _id("site-ipam-limit")
    viewer = make_user(_id("ipam-limit-viewer"), role="Viewer", tenant_id="tenant-default")
    connection = get_db_connection()
    try:
        _insert_site(connection, site_id)
        for index in range(22):
            _insert_prefix(
                connection,
                _id("prefix-ipam-limit"),
                f"10.60.{index}.0/24",
                site_id,
            )
        _grant(connection, viewer["user_id"], "prefix", "site", site_id)
        connection.commit()
    finally:
        connection.close()

    result = local_ops_queries.query_ipam_prefix_usage(
        "list IPAM prefixes", actor=_actor(viewer)
    )
    assert result["status"] == "partial"
    assert result["matched_count"] == 20
    assert result["truncated"] is True
    assert result["coverage"]["complete"] is False
    assert len(result["evidence_ids"]) == 20
    assert result["citations"]
    assert "结果已截断" in result["summary"]
