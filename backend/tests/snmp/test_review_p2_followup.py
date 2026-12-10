"""Follow-up for review #36: truncated walks no longer retry hourly."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from services import snmp_hardware_poller_service as poller
from services import snmp_hardware_probe_service as probe


def test_p2x_36_truncated_walk_is_recorded_in_tracking_context(monkeypatch):
    async def scenario():
        record = probe.start_walk_truncation_tracking()

        async def walk(*_args, **_kwargs):
            return [(str(i), "1") for i in range(2000)]

        result = await probe._walk("192.0.2.1", "c", "1.3.6.1.2.1.99", 161, "2c", walk_func=walk)
        return result, record

    result, record = asyncio.run(scenario())
    assert result.truncated is True and result.complete is False
    assert record == ["1.3.6.1.2.1.99"]


def test_p2x_36_only_partial_categories_are_tagged():
    results = [
        {"status": "partial", "reason": "table cut"},
        {"status": "success", "reason": ""},
        {"status": "failed", "reason": ""},
    ]
    assert poller._tag_truncated_partials(results, ["1.2.3", "1.2.3"]) == 1
    assert results[0]["reason_code"] == poller.WALK_TRUNCATED_REASON_CODE
    assert "SNMP_HARDWARE_WALK_MAX_ROWS" in results[0]["reason"]
    assert "reason_code" not in results[1] and "reason_code" not in results[2]
    assert poller._tag_truncated_partials(results, []) == 0


def test_p2x_36_truncated_partial_waits_for_normal_cycle(monkeypatch):
    now = datetime(2026, 12, 9, 22, 0, tzinfo=timezone.utc)
    two_hours_ago = (now - timedelta(hours=2)).isoformat()

    def latest(reason_code):
        return lambda _device_id: {
            "last_status": "partial", "last_attempt_at": two_hours_ago,
            "discovery_version": poller.DISCOVERY_VERSION, "reason_code": reason_code,
        }

    monkeypatch.setattr(poller, "_latest_discovery", latest(poller.WALK_TRUNCATED_REASON_CODE))
    assert poller._discovery_due("dev", now) is False
    monkeypatch.setattr(poller, "_latest_discovery", latest("librenms_hardware_rows"))
    assert poller._discovery_due("dev", now) is True


def test_p2x_16_dashboards_read_state_text_from_info_series():
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3] / "monitoring" / "grafana"
    exprs = []
    for path in root.rglob("*.json"):
        if "provisioning" in path.parts:
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue

        def walk(node):
            if isinstance(node, dict):
                expr = node.get("expr")
                if isinstance(expr, str):
                    exprs.append((path.name, expr))
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)

        walk(data)
    import re

    bad = [
        (name, expr) for name, expr in exprs
        if re.search(r"nexora_hw_component_(state|present)\{[^}]*(state_description|raw_state)", expr)
    ]
    assert not bad, bad[:3]
    assert any("nexora_hw_component_state_info" in expr for _name, expr in exprs)


def test_p2x_17_production_code_does_not_detect_test_patches():
    from pathlib import Path

    services = Path(__file__).resolve().parents[2] / "services"
    for name in ("snmp_hardware_poller_service.py", "snmp_import_identification_service.py"):
        source = (services / name).read_text(encoding="utf-8")
        for marker in ("_patched", "_mocked", '"__module__"'):
            assert marker not in source, f"{name} still contains {marker}"
