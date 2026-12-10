"""Regression tests for review P1 batch E (#51 #52 #53 #54 #55 #56 #57)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import monitoring.grafana.generate_dashboards as gd

ROOT = Path(__file__).resolve().parents[3]
DASHBOARDS = ROOT / "monitoring" / "grafana" / "dashboards"


def _dashboard(name: str) -> dict:
    return json.loads((DASHBOARDS / name).read_text(encoding="utf-8"))


def _panels(dashboard: dict) -> dict:
    return {panel["id"]: panel for panel in gd.iter_panels(dashboard["panels"])}


def _exprs(panel: dict) -> list[str]:
    return [target.get("expr", "") for target in panel.get("targets", [])]


# ── #57 rate windows ───────────────────────────────────────────────────────

@pytest.mark.parametrize("expr, expected", [
    ('rate(ifHCInOctets{job="x"}[5m]) * 8', 'rate(ifHCInOctets{job="x"}[$__rate_interval]) * 8'),
    ('sum(rate(a[2m])) / sum(increase(b[1m]))', 'sum(rate(a[$__rate_interval])) / sum(increase(b[$__rate_interval]))'),
    ('max_over_time(rate(a[5m])[24h:5m])', 'max_over_time(rate(a[$__rate_interval])[24h:5m])'),
    ('last_over_time(up[5m])', 'last_over_time(up[5m])'),
    ('rate(x{ifName=~"vlan[0-9]+"}[10m])', 'rate(x{ifName=~"vlan[0-9]+"}[10m])'),
    ('irate(x[5m]) or ratex(y[5m])', 'irate(x[$__rate_interval]) or ratex(y[5m])'),
])
def test_p1e_57_rate_window_rewrite(expr, expected):
    assert gd.rate_window_to_rate_interval(expr) == expected


def test_p1e_57_only_trend_panels_use_rate_interval():
    for path in DASHBOARDS.glob("*.json"):
        for panel in gd.iter_panels(json.loads(path.read_text(encoding="utf-8"))["panels"]):
            uses = any("$__rate_interval" in e for e in _exprs(panel))
            if panel.get("type") != "timeseries":
                assert not uses, f"{path.name}:{panel.get('title')}"
    trend = _panels(_dashboard("nexora-network-interface.json"))
    assert any("$__rate_interval" in e for p in trend.values() if p.get("type") == "timeseries" for e in _exprs(p))


# ── #51 optical power from native hardware inventory ──────────────────────

def test_p1e_51_interface_detail_optical_uses_hardware_metric():
    text = (DASHBOARDS / "nexora-interface-detail.json").read_text(encoding="utf-8")
    for vendor_metric in ("hh3cTransceiver", "ruijieFiber", "jnxDom", "zteAnOptical"):
        assert vendor_metric not in text
    panels = _panels(_dashboard("nexora-interface-detail.json"))
    for panel_id in (18, 19):
        expr = _exprs(panels[panel_id])[0]
        assert "nexora_hw_optical_power_dbm" in expr
        # Review #66: the single-select device variable is regex-escaped.
        assert 'hostname=~"${device:regex}"' in expr


# ── #52 #53 #54 Telemetry dashboard ───────────────────────────────────────

def test_p1e_52_53_54_telemetry_queries():
    panels = _panels(_dashboard("nexora-telemetry-realtime.json"))
    for panel in panels.values():
        for expr in _exprs(panel):
            if 'quality="good"' in expr:
                assert 'simulated!="true"' in expr, panel["title"]
    for panel_id in (11, 16):
        assert panels[panel_id]["fieldConfig"]["defaults"]["unit"] == "pps"
        assert all(e.startswith("rate(") and "[$__rate_interval]" in e for e in _exprs(panels[panel_id]))
    for panel_id in (3, 4):
        expr = _exprs(panels[panel_id])[0]
        assert "$__range" not in expr and "[5m]" in expr
    assert "huawei_memory_usage_percent" not in json.dumps(panels[4])


# ── #55 outbound utilization ──────────────────────────────────────────────

def test_p1e_55_outbound_uses_interface_capacity_and_contract_first():
    panels = _panels(_dashboard("nexora-network-outbound.json"))
    stat = next(p for p in panels.values() if p.get("title") == "出口最高入向利用率")
    expr = _exprs(stat)[0]
    assert "nexora_svi_carrier_capacity_bps" in expr
    assert 'nexora_wan_endpoint_contract_utilization_percent{direction="download"}' in expr
    out = next(p for p in panels.values() if p.get("title") == "出口最高出向利用率")
    assert 'nexora_wan_endpoint_contract_utilization_percent{direction="upload"}' in _exprs(out)[0]


# ── #56 wireless BSS panel ────────────────────────────────────────────────

def test_p1e_56_wireless_client_panel_uses_radio_rows():
    panels = _panels(_dashboard("nexora-network-wireless.json"))
    radio = next(p for p in panels.values() if p.get("title") == "AP 射频（Radio）客户端 Top 20")
    expr = _exprs(radio)[0]
    assert 'component_class="wireless_radio"' in expr and 'sensor_class="clients"' in expr
    assert not any("AP 无线单元（BSS）" in (p.get("title") or "") for p in panels.values())
