"""MCP SOP retrieval must use the authenticated actor and RAG document ACL."""

from __future__ import annotations

from ai.mcp.registry import _call_knowledge_search
from ai.services import copilot_scope
from ai.services.rag_policy import document_is_visible
from services.rack_scope_service import RackScope


def test_sop_mcp_search_passes_actor_scope_and_returns_only_acl_visible_results(monkeypatch):
    from ai.services.assistant import ai_assistant_service

    actor = {"id": "user-site-a", "role": "Viewer", "tenant_id": "tenant-a"}
    calls = []
    acl_documents = [
        {
            "document_id": "sop-a", "document_name": "Site A SOP", "content": "A scoped procedure",
            "acl_json": {"sites": ["site-a"]}, "source_trust_level": "internal_sop",
        },
        {
            "document_id": "sop-b", "document_name": "Site B SOP", "content": "B restricted procedure",
            "acl_json": {"sites": ["site-b"]}, "source_trust_level": "internal_sop",
        },
    ]

    def fake_retrieve(message, intent_info, **kwargs):
        calls.append((message, intent_info, kwargs))
        visible = [
            document for document in acl_documents
            if document_is_visible(
                document,
                tenant_id=kwargs["tenant_id"],
                user_id=kwargs["user_id"],
                roles=kwargs["roles"],
                site_ids=kwargs["site_ids"],
            )
        ]
        return {"results": visible, "debug": {"candidate_count": len(visible)}}

    monkeypatch.setattr(ai_assistant_service, "retrieve_knowledge", fake_retrieve)
    with copilot_scope.use_scope(RackScope(tenant_id="tenant-a", site_ids=("site-a",))):
        result = _call_knowledge_search({"query": "变更 SOP", "top_k": 5}, "tenant-a", actor)

    assert result["status"] == "success"
    assert [item["document_id"] for item in result["results"]] == ["sop-a"]
    assert [item["document_id"] for item in result["citations"]] == ["sop-a"]
    message, intent_info, kwargs = calls[0]
    assert message == "变更 SOP"
    assert intent_info["knowledge_scope"] == "enterprise"
    assert kwargs["tenant_id"] == "tenant-a"
    assert kwargs["user_id"] == "user-site-a"
    assert kwargs["roles"] == ["Viewer"]
    assert kwargs["site_ids"] == ["site-a"]


def test_sop_mcp_search_requires_actor_and_reports_empty_or_error(monkeypatch):
    from ai.services.assistant import ai_assistant_service

    missing_actor = _call_knowledge_search({"query": "配置 SOP"}, "tenant-a")
    assert missing_actor["status"] == "denied"
    assert missing_actor["error_code"] == "ACTOR_UNAVAILABLE"
    assert missing_actor["results"] == []

    actor = {"id": "user-a", "role": "Viewer", "tenant_id": "tenant-a"}
    with copilot_scope.use_scope(RackScope(tenant_id="tenant-a", site_ids=("site-a",))):
        with monkeypatch.context() as patcher:
            patcher.setattr(ai_assistant_service, "retrieve_knowledge", lambda *_args, **_kwargs: {"results": []})
            empty = _call_knowledge_search({"query": "无匹配 SOP"}, "tenant-a", actor)
        assert empty["status"] == "empty"
        assert empty["results"] == []
        assert empty["citations"] == []

        def fail_retrieval(*_args, **_kwargs):
            raise RuntimeError("retrieval unavailable")

        monkeypatch.setattr(ai_assistant_service, "retrieve_knowledge", fail_retrieval)
        failed = _call_knowledge_search({"query": "SOP"}, "tenant-a", actor)
        assert failed["status"] == "error"
        assert failed["error_code"] == "KNOWLEDGE_RETRIEVAL_FAILED"
        assert failed["results"] == []
        assert failed["citations"] == []


def test_sop_mcp_search_fails_closed_when_scope_is_unbound(monkeypatch):
    from ai.services.assistant import ai_assistant_service

    actor = {"id": "user-a", "role": "Viewer", "tenant_id": "tenant-a"}
    called = []
    monkeypatch.setattr(ai_assistant_service, "retrieve_knowledge", lambda *_args, **_kwargs: called.append(True) or {"results": []})

    result = _call_knowledge_search({"query": "SOP"}, "tenant-a", actor)

    assert result["status"] == "denied"
    assert result["error_code"] == "KNOWLEDGE_SCOPE_UNBOUND"
    assert result["results"] == []
    assert called == []
