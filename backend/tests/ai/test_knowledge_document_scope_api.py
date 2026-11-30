"""PostgreSQL regressions for knowledge document ACLs on list and detail APIs."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient

from ai.api import assistant as assistant_api
from ai.security import permissions
from ai.services.knowledge_service import knowledge_service


def _id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:10]}"


def _grant_asset_site(connection, user_id: str, site_id: str) -> None:
    connection.execute(
        "UPDATE users SET scope_mode = 'restricted' WHERE id = ?",
        (user_id,),
    )
    connection.execute(
        """INSERT INTO user_resource_scopes
           (id, user_id, resource_type, scope_type, scope_id, actions_json, created_at)
           VALUES (?, ?, 'asset', 'site', ?, '[\"view\"]', ?)""",
        (_id("scope"), user_id, site_id, datetime.now(timezone.utc).isoformat()),
    )


def _seed_documents(connection, *, site_a: str, site_b: str, viewer_id: str, kb_id: str) -> dict[str, str]:
    now = datetime.now(timezone.utc).isoformat()
    documents = {
        "site_a": ("Site A SOP", {"sites": [site_a]}, "H3C", "CloudEngine", "S5735"),
        "site_b": ("Site B SOP", {"site_ids": [site_b]}, "Cisco", "Catalyst", "C9300"),
        "user_grant": ("User granted SOP", {"users": [viewer_id]}, "Huawei", "CloudEngine", "CE6865"),
        "role_grant": ("Role granted SOP", {"roles": ["Viewer"]}, "Ruijie", "RG-S", "RG-S5750"),
        "public": ("Empty ACL SOP", {}, "Huawei", "CloudEngine", "CE6885"),
    }
    document_ids: dict[str, str] = {}
    for key, (name, acl, vendor, family, product_series) in documents.items():
        doc_id = _id(f"doc-{key}")
        document_ids[key] = doc_id
        connection.execute(
            """INSERT INTO ai_document
               (id, knowledge_base_id, name, source, vendor, platform, status,
                created_at, updated_at, tenant_id, acl_json, knowledge_source_type,
                source_trust_level, product_family, product_series)
               VALUES (?, ?, ?, 'upload', ?, 'comware', 'active', ?, ?,
                       'tenant-default', ?, 'internal_sop', 'internal', ?, ?)""",
            (doc_id, kb_id, name, vendor, now, now, json.dumps(acl), family, product_series),
        )
        connection.execute(
            """INSERT INTO ai_document_chunk (id, document_id, content, created_at)
               VALUES (?, ?, ?, ?)""",
            (_id("chunk"), doc_id, f"Safe SOP body for {name}", now),
        )
    return document_ids


def _client(actor: dict) -> TestClient:
    app = FastAPI()
    app.include_router(assistant_api.router, prefix="/api/ai")
    app.dependency_overrides[permissions.get_current_user] = lambda: actor
    return TestClient(app)


def _actor(user: dict) -> dict:
    return {
        **user,
        "id": user["user_id"],
    }


def test_document_list_and_detail_apply_asset_scope_and_document_acl(isolated_db, make_user):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    viewer = make_user(_id("knowledge-viewer"), role="Viewer", tenant_id="tenant-default")
    admin = make_user(_id("knowledge-admin"), role="Administrator", tenant_id="tenant-default")
    kb = knowledge_service.create_knowledge_base("ACL API test", tenant_id="tenant-default")

    connection = get_db_connection()
    try:
        connection.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_a, _id("SITE-A"), "Site A"),
        )
        connection.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_b, _id("SITE-B"), "Site B"),
        )
        _grant_asset_site(connection, viewer["user_id"], site_a)
        document_ids = _seed_documents(
            connection, site_a=site_a, site_b=site_b,
            viewer_id=viewer["user_id"], kb_id=kb["id"],
        )
        connection.commit()
    finally:
        connection.close()

    viewer_client = _client(_actor(viewer))
    page_one = viewer_client.get(
        "/api/ai/assistant/documents",
        params={"status": "all", "sort_by": "name", "sort_order": "asc", "page_size": 2, "page": 1},
    )
    page_two = viewer_client.get(
        "/api/ai/assistant/documents",
        params={"status": "all", "sort_by": "name", "sort_order": "asc", "page_size": 2, "page": 2},
    )
    assert page_one.status_code == 200, page_one.text
    assert page_two.status_code == 200, page_two.text
    visible_ids = {item["id"] for response in (page_one, page_two) for item in response.json()["items"]}
    assert visible_ids == {
        document_ids["site_a"],
        document_ids["user_grant"],
        document_ids["role_grant"],
        document_ids["public"],
    }
    assert document_ids["site_b"] not in visible_ids
    pagination = page_one.json()["meta"]["pagination"]
    assert pagination["total"] == 4
    assert pagination["total_pages"] == 2

    hidden_site_b = viewer_client.get(f"/api/ai/assistant/documents/{document_ids['site_b']}")
    assert hidden_site_b.status_code == 404
    assert hidden_site_b.json()["detail"] == "文档不存在或无权查看"

    matching_user_acl = viewer_client.get(f"/api/ai/assistant/documents/{document_ids['user_grant']}")
    matching_role_acl = viewer_client.get(f"/api/ai/assistant/documents/{document_ids['role_grant']}")
    assert matching_user_acl.status_code == 200
    assert matching_role_acl.status_code == 200

    viewer_facets = viewer_client.get(
        "/api/ai/assistant/documents/facets", params={"status": "all"}
    )
    assert viewer_facets.status_code == 200, viewer_facets.text
    viewer_vendor_values = {item["value"] for item in viewer_facets.json()["vendors"]}
    assert "H3C" in viewer_vendor_values
    assert "Cisco" not in viewer_vendor_values

    hidden_impact = viewer_client.get(
        f"/api/ai/assistant/documents/{document_ids['site_b']}/actions/impact"
    )
    assert hidden_impact.status_code == 404
    assert hidden_impact.json()["detail"]["code"] == "KNOWLEDGE_DOCUMENT_NOT_FOUND"

    admin_client = _client(_actor(admin))
    admin_list = admin_client.get("/api/ai/assistant/documents", params={"status": "all"})
    assert admin_list.status_code == 200, admin_list.text
    admin_visible_ids = {item["id"] for item in admin_list.json()["items"]}
    assert document_ids["site_b"] in admin_visible_ids
    admin_site_b_detail = admin_client.get(f"/api/ai/assistant/documents/{document_ids['site_b']}")
    assert admin_site_b_detail.status_code == 200
    assert admin_site_b_detail.json()["id"] == document_ids["site_b"]
    admin_facets = admin_client.get("/api/ai/assistant/documents/facets", params={"status": "all"})
    assert admin_facets.status_code == 200, admin_facets.text
    assert "Cisco" in {item["value"] for item in admin_facets.json()["vendors"]}


def test_document_list_fails_closed_when_asset_scope_resolution_fails(isolated_db, make_user, monkeypatch):
    from database import get_db_connection

    site_a, site_b = _id("site-a"), _id("site-b")
    viewer = make_user(_id("knowledge-scope-error-viewer"), role="Viewer", tenant_id="tenant-default")
    kb = knowledge_service.create_knowledge_base("ACL scope failure test", tenant_id="tenant-default")
    connection = get_db_connection()
    try:
        connection.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_a, _id("SITE-A"), "Site A"),
        )
        connection.execute(
            """INSERT INTO sites (id, site_code, site_name, status, tenant_id)
               VALUES (?, ?, ?, 'active', 'tenant-default')""",
            (site_b, _id("SITE-B"), "Site B"),
        )
        _grant_asset_site(connection, viewer["user_id"], site_a)
        document_ids = _seed_documents(
            connection, site_a=site_a, site_b=site_b,
            viewer_id=viewer["user_id"], kb_id=kb["id"],
        )
        connection.commit()
    finally:
        connection.close()

    def fail_scope(_user):
        raise RuntimeError("simulated asset scope query failure")

    monkeypatch.setattr(assistant_api.copilot_scope, "resolve_scope", fail_scope)
    response = _client(_actor(viewer)).get(
        "/api/ai/assistant/documents", params={"status": "all", "page_size": 100}
    )
    assert response.status_code == 200, response.text
    visible_ids = {item["id"] for item in response.json()["items"]}
    assert document_ids["site_a"] not in visible_ids
    assert visible_ids == {
        document_ids["user_grant"],
        document_ids["role_grant"],
        document_ids["public"],
    }
