from __future__ import annotations

import asyncio
import json
from pathlib import Path

from collectors.telemetry import server
from monitoring.grafana.generate_dashboards import validate_query_delimiters


_REPO_ROOT = Path(__file__).resolve().parents[3]
_DASHBOARD = _REPO_ROOT / "monitoring/grafana/dashboards/nexora-telemetry-realtime.json"


def test_current_device_count_uses_receiver_freshness_not_dashboard_range() -> None:
    dashboard = json.loads(_DASHBOARD.read_text(encoding="utf-8"))
    panel = next(item for item in dashboard["panels"] if item.get("id") == 1)
    query = panel["targets"][0]["expr"]

    assert "$__range" not in query
    assert "nexora_telemetry_subscription_data_state" in query
    assert 'state=~"FRESH|PARTIAL"' in query
    assert "count by (tenant_id, asset_id)" in query
    assert 'up{job="telemetry_collector"}' in query
    assert "3 * nexora_telemetry_subscription_expected_interval_seconds" in query
    validate_query_delimiters(query, "Telemetry current asset count")


def test_series_count_is_labeled_as_historical_for_selected_range() -> None:
    dashboard = json.loads(_DASHBOARD.read_text(encoding="utf-8"))
    panel = next(item for item in dashboard["panels"] if item.get("id") == 2)

    assert "\u65f6\u95f4\u8303\u56f4" in panel["title"]
    assert "$__range" in panel["targets"][0]["expr"]
    assert "\u5f53\u524d\u6d3b\u8dc3" not in panel["description"]


def test_receiver_metrics_expose_connection_data_state_and_last_valid_time(monkeypatch) -> None:
    state = server.ReceiverState()
    now_mono = server.time.monotonic()
    monkeypatch.setattr(state, "reload_config", lambda: None)
    state.config = {
        "sources": [
            {
                "tenant_id": "tenant-a",
                "asset_id": "asset-a",
                "device_id": "device-a",
                "hostname": 'edge-"a',
                "vendor": "Cisco\nIOS-XE",
                "subscriptions": [
                    {"id": "sub-fresh", "interval_seconds": 10},
                    {"id": "sub-stale", "interval_seconds": 10},
                    {"id": "sub-awaiting", "interval_seconds": 10},
                    {"id": "sub-partial", "interval_seconds": 10},
                ],
            },
            {
                "tenant_id": "tenant-a",
                "asset_id": "asset-b",
                "device_id": "device-b",
                "hostname": 'edge-"a',
                "vendor": "Cisco",
                "subscriptions": [{"id": "sub-other-asset", "interval_seconds": 10}],
            },
        ]
    }
    state.subscription_stats = {
        "sub-fresh": {
            "last_received_mono": now_mono - 5.0,
            "last_valid_mono": now_mono - 6.0,
            "last_received_timestamp_seconds": 1_700_000_006.0,
            "last_valid_timestamp_seconds": 1_700_000_005.5,
            "error_code": "",
        },
        "sub-stale": {
            "last_received_mono": now_mono - 50.0,
            "last_valid_mono": now_mono - 60.0,
            "last_received_timestamp_seconds": 1_699_999_950.0,
            "last_valid_timestamp_seconds": 1_699_999_940.0,
            "error_code": "",
        },
        "sub-awaiting": {
            "last_received_mono": None,
            "last_valid_mono": None,
            "last_received_timestamp_seconds": None,
            "last_valid_timestamp_seconds": None,
            "error_code": "",
        },
        "sub-partial": {
            "last_received_mono": now_mono - 5.0,
            "last_valid_mono": now_mono - 6.0,
            "last_received_timestamp_seconds": 1_700_000_006.0,
            "last_valid_timestamp_seconds": 1_700_000_005.5,
            "error_code": "SAMPLE_RATE_LIMIT_EXCEEDED",
        },
        "sub-other-asset": {
            "last_received_mono": now_mono - 5.0,
            "last_valid_mono": now_mono - 6.0,
            "last_received_timestamp_seconds": 1_700_000_006.0,
            "last_valid_timestamp_seconds": 1_700_000_005.5,
            "error_code": "",
        },
    }

    metrics = "\n".join(state.prometheus_subscription_metrics(now_mono=now_mono))

    assert 'state="CONNECTED"' in metrics
    assert 'state="ERROR"' in metrics
    assert 'state="AWAITING_DEVICE"' in metrics
    assert 'state="FRESH"' in metrics
    assert 'state="STALE"' in metrics
    assert 'state="NO_DATA"' in metrics
    assert 'state="PARTIAL"' in metrics
    assert 'hostname="edge-\\"a"' in metrics
    assert 'vendor="Cisco\\nIOS-XE"' in metrics
    assert "nexora_telemetry_subscription_expected_interval_seconds" in metrics
    assert "nexora_telemetry_subscription_last_received_timestamp_seconds" in metrics
    assert "nexora_telemetry_subscription_last_valid_timestamp_seconds" in metrics
    assert "1700000005.5" in metrics
    snapshots = {row["subscription_id"]: row for row in state.status_snapshot()}
    assert snapshots["sub-fresh"]["data_state"] == "FRESH"
    assert snapshots["sub-stale"]["data_state"] == "STALE"
    assert snapshots["sub-awaiting"]["data_state"] == "NO_DATA"
    assert snapshots["sub-partial"]["data_state"] == "PARTIAL"


def test_http_metrics_endpoint_includes_current_subscription_status(monkeypatch) -> None:
    async def _request_metrics() -> bytes:
        state = server.ReceiverState()
        monkeypatch.setattr(server, "STATE", state)
        monkeypatch.setattr(state, "reload_config", lambda: None)
        state.config = {
            "sources": [{
                "tenant_id": "tenant-a",
                "asset_id": "asset-a",
                "device_id": "device-a",
                "hostname": "edge-01",
                "vendor": "Cisco",
                "subscriptions": [{"id": "sub-1", "interval_seconds": 10}],
            }]
        }
        listener = await asyncio.start_server(server._http_health, "127.0.0.1", 0)
        async with listener:
            host, port = listener.sockets[0].getsockname()[:2]
            reader, writer = await asyncio.open_connection(host, port)
            writer.write(b"GET /metrics HTTP/1.1\r\nHost: localhost\r\n\r\n")
            await writer.drain()
            response = await reader.read()
            writer.close()
            await writer.wait_closed()
        return response

    response = asyncio.run(_request_metrics())
    assert response.startswith(b"HTTP/1.1 200 OK")
    assert b"nexora_telemetry_subscription_data_state" in response
    assert b"nexora_telemetry_subscription_last_valid_timestamp_seconds" in response
    assert b'asset_id="asset-a"' in response
