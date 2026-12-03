"""Tests for Native LLM Agentic Chat + 12-Module & Local KB Read-Only Tool Calling."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest

from ai.gateway.exceptions import AIInvalidRequestException
from ai.security.gateway import _has_credential_field, _tool_is_unsafe
from ai.services import copilot_scope, copilot_tools
from ai.services.assistant import AIAssistantService
from ai.services.local_router import resolve_local_intent
from core.config import settings


def test_all_copilot_tools_pass_security_gateway_read_only_and_dlp_checks():
    """Every tool schema must pass _tool_is_unsafe and contain zero credential field markers."""
    local_tools = copilot_tools.get_copilot_tools(allow_web_search=False)
    assert len(local_tools) == 9
    assert all(t["function"]["name"] != "search_public_web" for t in local_tools)

    all_tools = copilot_tools.get_copilot_tools(allow_web_search=True)
    assert len(all_tools) == 10
    for tool in all_tools:
        assert not _tool_is_unsafe(tool), f"Tool flagged unsafe: {tool['function']['name']}"
        assert not _has_credential_field(tool), f"Tool contains credential marker: {tool['function']['name']}"


@pytest.mark.asyncio
async def test_viewer_copilot_cannot_discover_or_execute_shared_ops_memory():
    viewer_tools = copilot_tools.get_copilot_tools(roles=["Viewer"])
    operator_tools = copilot_tools.get_copilot_tools(roles=["Operator"])
    assert "ops_memory_graph" not in {tool["function"]["name"] for tool in viewer_tools}
    assert "ops_memory_graph" in {tool["function"]["name"] for tool in operator_tools}

    result = await copilot_tools.execute_copilot_tool(
        "ops_memory_graph",
        {"action": "recall", "query": "共享故障案例"},
        roles=["Viewer"],
    )
    assert result["status"] == "forbidden"
    assert result["citations"] == []
    assert "无权" in result["content"]


@pytest.mark.asyncio
async def test_viewer_sync_and_stream_agentic_paths_skip_long_term_memory(monkeypatch):
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    monkeypatch.setattr(settings, "AI_NEURAL_MEMORY_ENABLED", True)
    svc = AIAssistantService()
    tool_schemas = []

    async def fake_prefetch(*_args, **_kwargs):
        return {"facts_block": "", "citations": [], "tools_used": [], "direct_synthesis_ready": False}

    async def fake_chat(*_args, **kwargs):
        tool_schemas.append(kwargs.get("tools") or [])
        return {
            "content": "基于当前范围的测试回答。",
            "tool_calls": None,
            "provider_id": "test-provider",
            "model_id": "test-model",
            "input_tokens": 12,
            "output_tokens": 5,
        }

    with (
        patch.object(copilot_scope, "is_restricted", return_value=False),
        patch.object(copilot_tools, "prefetch_local_facts", new=AsyncMock(side_effect=fake_prefetch)),
        patch("ai.services.memory_graph.activate_memories", return_value={"prompt_block": "tenant shared memory"}) as activate,
        patch("ai.services.assistant.llm_gateway.chat", new=AsyncMock(side_effect=fake_chat)),
    ):
        await svc.chat("请综合分析目前的网络故障原因", roles=["Viewer"])
        async for _event in svc.chat_stream("请综合分析目前的网络故障原因", roles=["Viewer"]):
            pass

    assert len(tool_schemas) == 2
    assert all(
        "ops_memory_graph" not in {tool["function"]["name"] for tool in schemas}
        for schemas in tool_schemas
    )
    activate.assert_not_called()


def test_agentic_mode_keeps_slash_shortcuts_zero_token_and_passes_natural_language_to_llm(monkeypatch):
    """Hybrid Dual-Track: short single-fact queries take 0-token Track A; reasoning/multi-intent go to Track B LLM."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    # Track A: explicit /slash shortcuts & concise single-fact queries (0 Token)
    assert resolve_local_intent("/alarms") is not None
    assert resolve_local_intent("/racks") is not None
    assert resolve_local_intent("/pam") is not None

    cnt = resolve_local_intent("查一下我们有多少台设备")
    assert cnt is not None and cnt["intent"] == "module_bus" and cnt["filters"]["module"] == "device_count_summary"

    h3c_alarm = resolve_local_intent("华三的设备有告警没有")
    assert h3c_alarm is not None and h3c_alarm["intent"] == "alarm_search"

    # Track B: reasoning, cutover advice, multi-intent, CLI commands, memory writes MUST go to LLM (None)
    assert resolve_local_intent("结合上面的信息分析下为什么告警") is None
    assert resolve_local_intent("S6850_1 最近要安排一次端口割接，有什么双机架构和变更窗口需要注意的？顺便看看 S6850-2 告警") is None
    assert resolve_local_intent("记住一条长期运维常识：S6850_1 和 S6850-2 是双核心互备") is None
    assert resolve_local_intent("针对 S6850_1 给我列出检查光功率的命令") is None


def test_outage_reasoning_does_not_use_local_fact_shortcut(monkeypatch):
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    assert resolve_local_intent("SW-01 昨晚为什么掉线？") is None

    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", False)
    result = resolve_local_intent("SW-01 昨晚为什么掉线？")
    assert result is not None
    assert result["intent"] == "troubleshooting"
    assert result["intent"] != "module_bus"


def test_unknown_or_stale_tool_results_are_not_normalized_to_success():
    unknown = copilot_tools._module_tool_result({
        "status": "unknown",
        "summary": "数据库记录存在，但采集时效未知。",
        "citations": [{"document": "Nexora interfaces", "trust": "system"}],
    })
    stale = copilot_tools._module_tool_result({
        "status": "stale",
        "summary": "仅有过期状态。",
        "citations": [{"document": "Nexora interfaces", "trust": "system"}],
    })

    assert unknown["status"] == "unknown"
    assert stale["status"] == "stale"
    assert unknown["citations"] == []
    assert stale["citations"] == []
    assert "状态未知" in copilot_tools._label_tool_evidence(unknown["status"], unknown["content"])
    assert "历史数据" in copilot_tools._label_tool_evidence(stale["status"], stale["content"])


@pytest.mark.asyncio
async def test_module_bus_tool_calls_forward_authenticated_actor(monkeypatch):
    seen = {}

    def fake_module_bus(module, query, entities, **kwargs):
        seen["module"] = module
        seen["actor"] = kwargs.get("actor")
        return {"module": module, "status": "empty", "matched_count": 0, "summary": "empty", "citations": []}

    monkeypatch.setattr(copilot_tools, "execute_module_bus_query", fake_module_bus)
    result = await copilot_tools.execute_copilot_tool(
        "get_network_overview", {}, tenant_id="tenant-a", user_id="user-a", roles=["viewer"]
    )

    assert seen["module"] == "overview"
    assert seen["actor"]["id"] == "user-a"
    assert seen["actor"]["tenant_id"] == "tenant-a"
    assert seen["actor"]["role"] == "Viewer"
    assert result["status"] == "empty"


def test_build_copilot_actor_context_requires_stable_identity_and_normalizes_roles():
    actor = copilot_tools.build_copilot_actor_context(
        "user-a", "tenant-a", ["operator"], user_context={"role_profile": "Automation Operator"}
    )

    assert actor == {
        "role_profile": "Automation Operator",
        "id": "user-a",
        "user_id": "user-a",
        "role": "Operator",
        "tenant_id": "tenant-a",
    }
    assert copilot_tools.build_copilot_actor_context(None, "tenant-a", ["viewer"]) is None


def test_deterministic_local_module_path_forwards_actor_to_module_bus(monkeypatch):
    captured = {}

    def fake_module_bus(module, message, entities, **kwargs):
        captured["actor"] = kwargs.get("actor")
        return {
            "module": module, "status": "empty", "matched_count": 0,
            "summary": "没有匹配记录", "citations": [], "entity_updates": {},
        }

    monkeypatch.setattr("ai.services.module_bus.execute_module_bus_query", fake_module_bus)
    service = AIAssistantService()
    result = service._local_module_result(
        "站点概况", {"module": "overview", "entities": {}},
        {"user": {"role": "Viewer", "role_profile": "Platform Viewer"}}, {},
        roles=["viewer"], user_id="user-123", tenant_id="tenant-a", site_ids=None,
        request_id="actor-forwarding-test",
    )

    assert result["evidence_status"] == "empty"
    assert captured["actor"]["id"] == "user-123"
    assert captured["actor"]["role"] == "Viewer"
    assert captured["actor"]["tenant_id"] == "tenant-a"


@pytest.mark.asyncio
async def test_unknown_local_evidence_cannot_complete_prefetch(monkeypatch):
    async def fake_execute(*_args, **_kwargs):
        return {
            "status": "unknown",
            "content": "接口记录存在，但采集时效未知。",
            "citations": [{"document": "Nexora interfaces", "trust": "system"}],
        }

    monkeypatch.setattr(
        copilot_tools, "lookup_device_in_db",
        lambda **_kwargs: {"id": "device-1", "hostname": "SW-01"},
    )
    monkeypatch.setattr(copilot_tools, "execute_copilot_tool", fake_execute)

    result = await copilot_tools.prefetch_local_facts("SW-01 接口状态")

    assert result["direct_synthesis_ready"] is False
    assert result["tools_used"] == []
    assert all(item["status"] == "unknown" for item in result["tool_statuses"])
    assert result["citations"] == []
    assert "状态未知" in result["facts_block"]


@pytest.mark.asyncio
async def test_outage_chat_uses_investigation_track_even_when_agentic_flag_is_off(monkeypatch):
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", False)
    service = AIAssistantService()
    sync_calls = []
    stream_calls = []

    async def fake_sync(message, **kwargs):
        sync_calls.append(message)
        return {"answer": "同步调查", "intent": "troubleshooting"}

    async def fake_stream(message, **kwargs):
        stream_calls.append(message)
        yield {"event": "meta", "data": {"intent": "troubleshooting"}}

    monkeypatch.setattr(service, "_run_agentic_chat", fake_sync)
    monkeypatch.setattr(service, "_run_agentic_chat_stream", fake_stream)

    sync_result = await service.chat("SW-01 昨晚为什么掉线？")
    stream_events = [event async for event in service.chat_stream("SW-01 昨晚为什么掉线？")]

    assert sync_result["answer"] == "同步调查"
    assert stream_events[0]["event"] == "meta"
    assert sync_calls == ["SW-01 昨晚为什么掉线？"]
    assert stream_calls == ["SW-01 昨晚为什么掉线？"]


@pytest.mark.asyncio
async def test_outage_module_prefetch_cannot_mark_empty_cause_data_directly_complete(monkeypatch):
    import ai.services.outage_investigation as outage_module

    monkeypatch.setattr(
        outage_module,
        "investigate_outage",
        lambda *_args, **_kwargs: {
            "module": "outage_investigation",
            "status": "empty",
            "matched_count": 0,
            "summary": "查询来源成功，但没有时间窗内事件。",
            "citations": [],
            "tool_results": [{"status": "empty", "source": "alert_events"}],
            "coverage": {"expected_sources": 3, "successful_sources": 3},
        },
    )

    result = await copilot_tools.prefetch_local_facts("SW-01 昨晚为什么掉线？")

    assert result["direct_synthesis_ready"] is False
    assert result["tool_statuses"] == [{"name": "outage_investigation", "status": "empty"}]
    assert "仅表示该来源" in result["facts_block"]


@pytest.mark.asyncio
async def test_agentic_chat_parallel_tool_loop_and_multi_hypothesis_synthesis(monkeypatch):
    """LLM calls multiple local read-only tools in parallel, detokenizes args, and synthesizes."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    svc = AIAssistantService()

    call_count = 0

    async def _fake_llm_chat(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            assert kwargs.get("tools"), "Expected read-only tools passed on round 1"
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "call_1",
                        "type": "function",
                        "function": {"name": "query_alarms", "arguments": json.dumps({"target": "10.254.0.1"})},
                    },
                    {
                        "id": "call_2",
                        "type": "function",
                        "function": {"name": "query_pam_sessions", "arguments": json.dumps({"target": "10.254.0.1", "days": 7})},
                    },
                ],
                "provider_id": "prov-1",
                "model_id": "model-1",
                "input_tokens": 400,
                "output_tokens": 55,
                "cached_tokens": 200,
            }
        # Round 2 sees both role='tool' results in messages and synthesizes hypotheses
        msgs = kwargs.get("messages") or []
        tool_roles = [m for m in msgs if m.get("role") == "tool"]
        assert len(tool_roles) == 2
        return {
            "content": "已排除近期人为登录改配（近7天 PAM 登录 0 次）；结合 S6850_1 的 1 条未恢复告警，高概率原因为物理链路闪断或光模块衰减。",
            "tool_calls": None,
            "provider_id": "prov-1",
            "model_id": "model-1",
            "input_tokens": 520,
            "output_tokens": 80,
            "cached_tokens": 350,
        }

    async def _fake_exec_tool(name, args, **kwargs):
        if name == "query_alarms":
            return {"content": "S6850_1 未恢复告警 1 条：GE1/0/24 link down", "citations": [{"document": "Nexora alarms", "trust": "system"}]}
        if name == "query_pam_sessions":
            return {"content": "S6850_1 近 7 天 PAM 登录 0 次", "citations": [{"document": "Nexora PAM", "trust": "system"}]}
        return {"content": "ok", "citations": []}

    with (
        patch.object(copilot_tools, "lookup_device_in_db", return_value=None),
        patch("ai.services.assistant.llm_gateway.chat", new=AsyncMock(side_effect=_fake_llm_chat)),
        patch.object(copilot_tools, "execute_copilot_tool", new=AsyncMock(side_effect=_fake_exec_tool)),
    ):
        res = await svc.chat(
            "核心网最近有点抖动，帮我核查一下有没有异常告警或人为登录改配？",
            roles=["operator"],
            context={"conversation_id": "conv-agentic-1"},
        )

    assert res["intent"] == "agentic_chat"
    assert res["facts_retrieved"] is True
    assert set(res["tools_used"]) == {"query_alarms", "query_pam_sessions"}
    assert res["input_tokens"] == 920
    assert res["output_tokens"] == 135
    assert res["cached_tokens"] == 550
    assert "排除近期人为登录" in res["answer"]
    assert len(res["citations"]) == 2


@pytest.mark.asyncio
async def test_agentic_chat_graceful_fallback_when_model_rejects_tools(monkeypatch):
    """If a custom model rejects tools with 400, gracefully retry without tools."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    svc = AIAssistantService()

    attempts = 0

    async def _fake_llm_chat(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1 and kwargs.get("tools"):
            raise AIInvalidRequestException("tools not supported")
        return {
            "content": "已降级为标准对话模式回答。",
            "tool_calls": None,
            "provider_id": "prov-local",
            "model_id": "model-small",
            "input_tokens": 100,
            "output_tokens": 20,
        }

    with patch("ai.services.assistant.llm_gateway.chat", new=AsyncMock(side_effect=_fake_llm_chat)):
        res = await svc.chat("你好，介绍一下自己", roles=["operator"])

    assert attempts == 2
    assert res["answer"] == "已降级为标准对话模式回答。"


@pytest.mark.asyncio
async def test_agentic_chat_still_blocks_destructive_cli_at_zero_tokens(monkeypatch):
    """Destructive device execution requests are still blocked locally at 0 tokens."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    svc = AIAssistantService()
    res = await svc.chat("帮我在这台设备上执行 undo ospf 1 并保存", roles=["operator"])
    assert res["execution_mode"] == "local_security_block"
    assert res["input_tokens"] == 0
    assert "Copilot 不会在设备上执行命令" in res["answer"]


def test_fix_read_only_snmp_display_cli_not_over_redacted():
    """Bug 3 regression: `display snmp-agent community` must NOT be mangled into <REDACTED_CREDENTIAL>."""
    from ai.security.output import sanitize_output
    from ai.security.tokenization import ScopedTokenVault

    vault = ScopedTokenVault()
    text = "可在设备上运行 `display snmp-agent community` 查看只读配置，切勿泄露真实值。"
    cleaned = sanitize_output(text, tenant_id="t1", task_id="k1", vault=vault)
    assert "display snmp-agent community" in cleaned
    assert "<REDACTED_CREDENTIAL>" not in cleaned

    # Real secret assignment MUST still be redacted!
    leaked = "snmp-agent community read PublicSecret123!"
    redacted = sanitize_output(leaked, tenant_id="t1", task_id="k1", vault=vault)
    assert "PublicSecret123!" not in redacted
    assert "<REDACTED_CREDENTIAL>" in redacted


def test_fix_agentic_history_caps_long_sessions_and_strips_stale_placeholders():
    """Bug 2 & 4 regression: sliding window caps turns and strips any leaked [[NXA_...]] tokens."""
    long_history = []
    for i in range(40):
        long_history.append({"role": "user", "content": f"问题 {i}"})
        long_history.append({
            "role": "assistant",
            "content": f"设备 [[NXA_DEVICE_AbCdEfGhIjKlMnOpQr]] 回复 {i} " + ("详细数据" * 250),
        })
    selected = AIAssistantService._select_agentic_history(long_history)
    # 12 turns (24 messages) + at most 1 prepended short-term rolling summary
    assert len(selected) <= 25
    for msg in selected:
        assert "[[NXA_" not in msg["content"]
    # Static prompt includes today's date (YYYY-MM-DD)
    prompt = copilot_tools.build_agentic_system_prompt(allow_web_search=False)
    assert "Current Date: 202" in prompt


@pytest.mark.asyncio
async def test_fix_stream_synthesis_avoids_raw_tool_messages_and_handles_empty_stream(monkeypatch):
    """Bug 1 regression: after 2 tool rounds, final chat_stream receives clean user synthesis message (no role='tool')."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    monkeypatch.setattr(settings, "AI_COPILOT_MAX_TOOL_ROUNDS", 2)
    svc = AIAssistantService()

    stream_received_messages = []

    async def _fake_chat(*args, **kwargs):
        if kwargs.get("tools"):
            return {
                "content": "",
                "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "query_alarms", "arguments": "{}"}}
                ],
                "provider_id": "p1",
                "model_id": "m1",
                "input_tokens": 100,
                "output_tokens": 20,
            }
        return {"content": "降级非流式兜底成功：共 1 条未恢复告警。", "provider_id": "p1", "model_id": "m1", "input_tokens": 90, "output_tokens": 15}

    async def _empty_stream(*args, **kwargs):
        stream_received_messages.extend(kwargs.get("messages") or [])
        if False:
            yield ""

    with (
        patch("ai.services.assistant.llm_gateway.chat", new=AsyncMock(side_effect=_fake_chat)),
        patch("ai.services.assistant.llm_gateway.chat_stream", side_effect=_empty_stream),
        patch.object(copilot_tools, "execute_copilot_tool", new=AsyncMock(return_value={"content": "S6850_1 告警 1 条", "citations": []})),
    ):
        events = []
        async for evt in svc.chat_stream("10.254.0.1 告警分析", roles=["operator"]):
            events.append(evt)

    # Final stream MUST NOT contain role='tool' or tool_calls when tools=None
    assert stream_received_messages
    assert all(m.get("role") in {"system", "user", "assistant"} and not m.get("tool_calls") for m in stream_received_messages)
    # Empty stream triggered non-stream fallback cleanly
    joined = "".join(events)
    assert "降级非流式兜底成功" in joined


def test_fix_sanitizer_preserves_multiline_display_snmp_community():
    """Sanitizer must NOT eat the next line after `include snmp-agent community`."""
    from ai.security.sanitizer import sanitize_text

    sample = (
        "display current-configuration | include snmp-agent community\n"
        "display snmp-agent community\n"
    )
    out = sanitize_text(sample)
    assert "display snmp-agent community" in out
    assert "<REDACTED>" not in out

    # Real secret on same line MUST still be redacted
    secret_cfg = "snmp-agent community read MyRealSecret99\n"
    redacted = sanitize_text(secret_cfg)
    assert "MyRealSecret99" not in redacted
    assert "<REDACTED>" in redacted


@pytest.mark.asyncio
async def test_zero_token_prefetch_collapses_explicit_device_alarm_query_to_single_llm_call(monkeypatch):
    """Explicit device + alarm query prefetches locally (0 tok) and uses 1 single LLM call (no 2-round tool planning)."""
    monkeypatch.setattr(settings, "AI_COPILOT_AGENTIC_CHAT_ENABLED", True)
    svc = AIAssistantService()

    dev1 = {"id": "d1", "hostname": "S6850_1", "ip_address": "10.254.0.1", "vendor": "H3C"}
    dev2 = {"id": "d2", "hostname": "S6850-2", "ip_address": "10.254.0.2", "vendor": "H3C"}

    def _fake_lookup(*, ip=None, hostname=None):
        if hostname == "S6850_1" or ip == "10.254.0.1":
            return dev1
        if hostname == "S6850-2" or ip == "10.254.0.2":
            return dev2
        return None

    llm_calls = []

    async def _fake_chat(*args, **kwargs):
        llm_calls.append(kwargs)
        return {
            "content": "S6850-2 当前存在 1 条未恢复告警，建议暂缓割接。",
            "provider_id": "p1",
            "model_id": "m1",
            "input_tokens": 1200,
            "output_tokens": 80,
        }

    with (
        patch.object(copilot_tools, "lookup_device_in_db", side_effect=_fake_lookup),
        patch.object(
            copilot_tools,
            "execute_copilot_tool",
            new=AsyncMock(return_value={"content": "S6850-2 未恢复告警 1 条：SNMP Unreachable", "citations": [{"document": "alarms"}]}),
        ),
        patch("ai.services.assistant.llm_gateway.chat", new=AsyncMock(side_effect=_fake_chat)),
    ):
        res = await svc.chat("S6850_1 要割接，顺便看看对端 S6850-2 有没有未恢复告警", roles=["operator"])

    # Exactly 1 LLM call with tools=None (skipped 2-round tool planning!)
    assert len(llm_calls) == 1
    assert llm_calls[0].get("tools") is None
    assert "本地预取结果" in llm_calls[0]["messages"][-1]["content"]
    assert "S6850-2" in res["answer"]


def test_synthesis_messages_keep_kb_cli_examples_out_of_user_role_so_security_gateway_allows():
    """Turn 4 regression: KB docs with `system-view` must not trip AI_SECURITY_UNSAFE_TOOL in user_only_messages."""
    from ai.security.gateway import AISecurityGateway, SecurityPolicy

    base = [{"role": "system", "content": "You are Nexora AI Copilot."}]
    user_q = "结合刚才查到的华三设备与告警情况，帮我分析下可能的原因并给出下一步只读排查建议"
    kb_evidence = [
        "[search_local_knowledge]\n[1] SNMPv3 基础配置（H3C Comware 7）\nsystem-view\nsnmp-agent sys-info version v3\nacl basic 2000\nrule permit source 10.0.0.1 0"
    ]
    synth = AIAssistantService._build_synthesis_messages(base, user_q, kb_evidence)
    # User messages must NOT contain the KB `system-view` config block
    user_texts = [m["content"] for m in synth if m.get("role") == "user"]
    assert all("system-view" not in t for t in user_texts)

    gw = AISecurityGateway(
        policy=SecurityPolicy(external_ai_enabled=True, allowed_classifications=("PUBLIC", "INTERNAL", "CONFIDENTIAL"))
    )
    payload = gw.protect(
        synth,
        tenant_id="tenant-default",
        task_id="test-t4",
        user_id="admin",
        provider_type="openai_compatible",
        data_classification="INTERNAL",
        scene="chat",
        provider_no_training_confirmed=True,
        provider_retention_days=30,
        provider_data_processing_agreement_ref="dpa-test-001",
        provider_agreement_reviewed_at="2025-01-01",
    )
    assert payload is not None

