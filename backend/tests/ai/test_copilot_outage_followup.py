from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from ai.services import copilot_scope
from ai.services.assistant import AIAssistantService
from ai.services.conversation_service import create_conversation
from ai.services.entity_context import load_entity_context
from ai.services.outage_investigation import _resolve_time_window
from core.config import settings
from services.rack_scope_service import RackScope


def _parse_sse(events: list[str]) -> list[dict]:
    parsed = []
    for event in events:
        for block in str(event or "").split("\n\n"):
            if not block.strip():
                continue
            event_type = next((line[7:].strip() for line in block.splitlines() if line.startswith("event: ")), "")
            data_line = next((line[6:] for line in block.splitlines() if line.startswith("data: ")), "")
            if event_type and data_line:
                parsed.append({"event": event_type, "data": json.loads(data_line)})
    return parsed


def _event_text(events: list[dict]) -> str:
    return "".join(
        str((item.get("data") or {}).get("content") or "")
        for item in events
        if item.get("event") == "token"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("streaming", [False, True])
async def test_scoped_outage_journey_reuses_device_and_window_for_actual_change_followup(
    isolated_db, monkeypatch, streaming: bool,
):
    from database import get_db_connection
    import ai.services.assistant as assistant_module
    import ai.services.entity_context as entity_context_module

    # The entity-column readiness flag is process-global, while this fixture
    # switches to a fresh database for each parametrized case.
    monkeypatch.setattr(entity_context_module, "_ENTITY_COL_READY", False)

    site_a = f"journey-site-a-{uuid.uuid4().hex[:6]}"
    site_b = f"journey-site-b-{uuid.uuid4().hex[:6]}"
    device_id = f"journey-sw-a-{uuid.uuid4().hex[:8]}"
    user_id = f"journey-user-{uuid.uuid4().hex[:8]}"
    connection = get_db_connection()
    try:
        connection.execute(
            "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
            (site_a, "JOURNEY-A", "旅程站点A"),
        )
        connection.execute(
            "INSERT INTO sites (id, site_code, site_name) VALUES (?, ?, ?)",
            (site_b, "JOURNEY-B", "旅程站点B"),
        )
        connection.executemany(
            "INSERT INTO devices (id, hostname, ip_address, vendor, device_category, status, site_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (device_id, "SW-01", "10.70.1.1", "h3c", "switch", "online", site_a),
                (f"journey-fw-{uuid.uuid4().hex[:6]}", "FW-A", "10.70.1.2", "h3c", "firewall", "online", site_a),
                (f"journey-sw-b-{uuid.uuid4().hex[:6]}", "SW-02", "10.70.2.1", "h3c", "switch", "online", site_b),
            ],
        )
        start, end, _ = _resolve_time_window("SW-01 昨晚为什么掉线？")
        actual_start = (start + timedelta(hours=2)).astimezone(timezone.utc).isoformat()
        actual_end = (start + timedelta(hours=2, minutes=20)).astimezone(timezone.utc).isoformat()
        scheduled_start = (start + timedelta(hours=3)).astimezone(timezone.utc).isoformat()
        scheduled_end = (start + timedelta(hours=3, minutes=20)).astimezone(timezone.utc).isoformat()
        now = datetime.now(timezone.utc).isoformat()
        targets = json.dumps([{"id": device_id, "hostname": "SW-01", "ip_address": "10.70.1.1"}])
        connection.execute(
            """INSERT INTO change_orders
               (id, order_number, title, order_type, priority, status, tenant_id,
                target_devices_json, actual_start, actual_end, created_at, updated_at)
               VALUES (?, ?, ?, 'config_change', 'medium', 'completed', 'tenant-default', ?, ?, ?, ?, ?)""",
            (f"journey-actual-{uuid.uuid4().hex[:8]}", "CO-JOURNEY-ACTUAL", "窗口内真实变更", targets, actual_start, actual_end, now, now),
        )
        connection.execute(
            """INSERT INTO change_orders
               (id, order_number, title, order_type, priority, status, tenant_id,
                target_devices_json, scheduled_start, scheduled_end, actual_start, actual_end,
                created_at, updated_at)
               VALUES (?, ?, ?, 'config_change', 'medium', 'approved', 'tenant-default', ?, ?, ?, '', '', ?, ?)""",
            (f"journey-plan-{uuid.uuid4().hex[:8]}", "CO-JOURNEY-PLAN", "只有计划的变更", targets, scheduled_start, scheduled_end, now, now),
        )
        connection.commit()
    finally:
        connection.close()

    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", False)
    monkeypatch.setattr(settings, "AI_MODULE_BUS_ENABLED", True)
    provider_calls: list[str] = []

    async def fake_chat(*_args, **kwargs):
        provider_calls.append("chat")
        route_meta = kwargs.get("route_meta")
        if isinstance(route_meta, dict):
            route_meta.update({"provider_id": "mock-provider", "model_id": "mock-model"})
        return {"content": "模拟的掉线原因综合", "tool_calls": [], "provider_id": "mock-provider", "model_id": "mock-model", "input_tokens": 12, "output_tokens": 6}

    async def fake_chat_stream(*_args, **kwargs):
        provider_calls.append("chat_stream")
        route_meta = kwargs.get("route_meta")
        if isinstance(route_meta, dict):
            route_meta.update({"provider_id": "mock-provider", "model_id": "mock-model"})
        yield "模拟的掉线原因综合"

    monkeypatch.setattr(assistant_module.llm_gateway, "chat", fake_chat)
    monkeypatch.setattr(assistant_module.llm_gateway, "chat_stream", fake_chat_stream)

    conversation = create_conversation(tenant_id="tenant-default", user_id=user_id, title="掉线与变更旅程")
    context = {"conversation_id": conversation["id"]}
    service = AIAssistantService()
    scope = RackScope(tenant_id="tenant-default", site_ids=(site_a,), device_group_ids=())
    common = {
        "user_id": user_id,
        "tenant_id": "tenant-default",
        "roles": ["Administrator"],
        "site_ids": [site_a],
        "context": context,
    }

    with copilot_scope.use_scope(scope):
        first = await service.chat("我有权查看的华三交换机有多少台？", **common)
        assert first["execution_mode"] == "local_operation"
        assert first["external_egress"] is False
        assert "1 台" in first["answer"]
        assert provider_calls == []

        second_question = "SW-01 昨晚为什么掉线？"
        if streaming:
            second_events = _parse_sse([event async for event in service.chat_stream(second_question, **common)])
            assert _event_text(second_events) == "模拟的掉线原因综合"
        else:
            second = await service.chat(second_question, **common)
            assert second["answer"] == "模拟的掉线原因综合"
        assert provider_calls

        saved = load_entity_context(conversation["id"])
        outage_context = saved["last_outage_investigation"]
        assert outage_context["device_id"] == device_id
        assert outage_context["window_start"]
        assert outage_context["window_end"]
        assert outage_context["scope_fingerprint"] == copilot_scope.scope_fingerprint(scope)

        calls_after_outage = list(provider_calls)
        followup = "同期有实际变更吗？"
        if streaming:
            third_events = _parse_sse([event async for event in service.chat_stream(followup, **common)])
            third_text = _event_text(third_events)
            meta = next(item["data"] for item in third_events if item["event"] == "meta")
            done = next(item["data"] for item in third_events if item["event"] == "done")
            assert meta["execution_mode"] == "local_operation"
            assert meta["external_egress"] is False
            assert done["token_source"] == "local_zero"
        else:
            third = await service.chat(followup, **common)
            third_text = third["answer"]
            assert third["execution_mode"] == "local_operation"
            assert third["external_egress"] is False
            assert third["token_source"] == "local_zero"

        assert provider_calls == calls_after_outage
        assert "CO-JOURNEY-ACTUAL" in third_text
        assert "窗口内真实变更" in third_text
        assert "CO-JOURNEY-PLAN" not in third_text
        assert "只有计划的变更" not in third_text
        assert "不代表已执行" in third_text

        narrowed_common = {**common, "site_ids": [site_b]}
        with copilot_scope.use_scope(RackScope(tenant_id="tenant-default", site_ids=(site_b,), device_group_ids=())):
            if streaming:
                narrowed_events = _parse_sse([event async for event in service.chat_stream(followup, **narrowed_common)])
                narrowed_text = _event_text(narrowed_events)
                narrowed_meta = next(item["data"] for item in narrowed_events if item["event"] == "meta")
                assert narrowed_meta["external_egress"] is False
            else:
                narrowed = await service.chat(followup, **narrowed_common)
                narrowed_text = narrowed["answer"]
                assert narrowed["external_egress"] is False
        assert "没有仍然有效且授权范围一致" in narrowed_text
        assert "CO-JOURNEY-ACTUAL" not in narrowed_text
        assert "SW-01" not in narrowed_text
        assert provider_calls == calls_after_outage


@pytest.mark.asyncio
async def test_change_followup_without_valid_session_context_fails_closed(monkeypatch):
    from ai.services import copilot_tools

    result = await copilot_tools.prefetch_local_facts("同期有实际变更吗？", entity_context={})

    assert result["direct_local"] is True
    assert result["direct_synthesis_ready"] is True
    assert result["tools_used"] == []
    assert result["citations"] == []
    assert result["tool_statuses"] == [{"name": "change_orders", "status": "unknown"}]
    assert "请重新提供设备名称和时间范围" in result["direct_answer"]
