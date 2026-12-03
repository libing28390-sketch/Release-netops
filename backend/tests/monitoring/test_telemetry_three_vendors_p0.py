"""Phase 1 P0 verification tests for Huawei (JSON VRP8/V600 + GPB), H3C (v2/v3), and Cisco (MDT kvGPB + JSON)."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import struct
import types
import uuid

import pytest
import yaml

from collectors.telemetry import server as tel_server
from collectors.telemetry.normalizer import normalize_message
from collectors.telemetry.server import GRPC_SERVER_OPTIONS, ReceiverState
from collectors.telemetry.wire import (
    ProtobufWireError,
    decode_cisco_mdt_dialout_args,
    decode_cisco_telemetry_gpbkv,
    decode_h3c_v2_dialout,
    decode_huawei_gpb_payload,
    decode_huawei_service_args,
    decode_huawei_service_args_with_req_id,
    encode_cisco_mdt_response,
    encode_h3c_v2_response,
    encode_huawei_service_args,
    fields as pb_fields,
)
from database import get_db_connection
from schemas.telemetry import TelemetryDeviceConfigUpsert, TelemetrySubscriptionCreate
from services import telemetry_config_service as svc


REPO_ROOT = Path(__file__).resolve().parents[3]


def _pb_varint(v: int) -> bytes:
    return svc._pb_varint(v)


def _pb_uint(field_no: int, value: int) -> bytes:
    return svc._pb_field_varint(field_no, value)


def _pb_bytes(field_no: int, data: bytes) -> bytes:
    return svc._pb_field_bytes(field_no, data)


def _pb_double(field_no: int, value: float) -> bytes:
    return _pb_varint((field_no << 3) | 1) + struct.pack("<d", value)


def _pb_huawei_telemetry_gpb(
    *,
    node_id: str,
    sensor_path: str,
    timestamp_ms: int,
    rows: list[bytes] | None = None,
    data_str: bytes | None = None,
    data_str_field: int = 14,
) -> bytes:
    buf = bytearray()
    buf.extend(_pb_bytes(1, node_id.encode("utf-8")))
    buf.extend(_pb_bytes(3, sensor_path.encode("utf-8")))
    buf.extend(_pb_uint(6, timestamp_ms))
    if rows:
        table = bytearray()
        for content in rows:
            row_msg = _pb_uint(1, timestamp_ms) + _pb_bytes(11, content)
            table.extend(_pb_bytes(1, row_msg))
        buf.extend(_pb_bytes(7, bytes(table)))
    if data_str is not None:
        buf.extend(_pb_bytes(data_str_field, data_str))
    return bytes(buf)


class _FakeContext:
    def __init__(self, peer: str = "ipv4:192.0.2.50:54321") -> None:
        self._peer = peer
        self.aborted: list[tuple[object, str]] = []

    def peer(self) -> str:
        return self._peer

    def auth_context(self) -> dict[str, tuple[bytes, ...]]:
        return {}

    async def abort(self, code: object, details: str) -> None:
        self.aborted.append((code, details))
        raise RuntimeError(f"aborted:{code}:{details}")


async def _aiter(items: list[bytes]):
    for item in items:
        yield item


# ---------------------------------------------------------------------------
# TEL-P0-1: Zero-container infra, TLS gate, hardcoded 192.168.56.1 removal
# ---------------------------------------------------------------------------

def test_tel_p0_1_tls_credentials_gate_and_endpoint_unconfigured(monkeypatch, tmp_path):
    # 1. Default / TLS disabled -> clean no-tls mode even if cert paths are set to missing files.
    monkeypatch.delenv("TELEMETRY_TLS_ENABLED", raising=False)
    monkeypatch.setenv("TELEMETRY_SERVER_CERT_FILE", str(tmp_path / "missing.crt"))
    monkeypatch.setenv("TELEMETRY_SERVER_KEY_FILE", str(tmp_path / "missing.key"))
    monkeypatch.setenv("TELEMETRY_CLIENT_CA_FILE", str(tmp_path / "missing-ca.crt"))
    assert tel_server._load_server_credentials() is None

    monkeypatch.setenv("TELEMETRY_TLS_ENABLED", "0")
    assert tel_server._load_server_credentials() is None

    # 2. Explicitly enabled TLS with missing files -> fail loudly.
    monkeypatch.setenv("TELEMETRY_TLS_ENABLED", "1")
    with pytest.raises(RuntimeError, match="missing"):
        tel_server._load_server_credentials()

    # 3. Explicitly enabled TLS with all 3 files present -> loads mTLS credentials.
    cert_f = tmp_path / "server.crt"
    key_f = tmp_path / "server.key"
    ca_f = tmp_path / "client-ca.crt"
    cert_f.write_bytes(b"CERT")
    key_f.write_bytes(b"KEY")
    ca_f.write_bytes(b"CA")
    monkeypatch.setenv("TELEMETRY_SERVER_CERT_FILE", str(cert_f))
    monkeypatch.setenv("TELEMETRY_SERVER_KEY_FILE", str(key_f))
    monkeypatch.setenv("TELEMETRY_CLIENT_CA_FILE", str(ca_f))

    captured: dict[str, object] = {}
    fake_grpc = types.SimpleNamespace(
        ssl_server_credentials=lambda pairs, root_certificates, require_client_auth: captured.update(
            {"pairs": pairs, "root": root_certificates, "require_client_auth": require_client_auth}
        ) or "FAKE_MTLS_CREDS"
    )
    monkeypatch.setattr(tel_server, "grpc", fake_grpc)
    assert tel_server._load_server_credentials() == "FAKE_MTLS_CREDS"
    assert captured["pairs"] == [(b"KEY", b"CERT")]
    assert captured["root"] == b"CA"
    assert captured["require_client_auth"] is True

    # 4. No hardcoded 192.168.56.1 fallback in _collector_endpoint().
    monkeypatch.delenv("TELEMETRY_DEVICE_TARGET_ADDRESS", raising=False)
    monkeypatch.delenv("TELEMETRY_DEFAULT_TARGET_ADDRESS", raising=False)
    monkeypatch.setenv("TELEMETRY_GRPC_BIND_IP", "0.0.0.0")
    ep = svc._collector_endpoint()
    assert ep["endpoint_configured"] is False
    assert ep["target_address"] == ""
    assert ep["grpc_port"] is None


def test_tel_p0_1_docker_compose_and_startup_script_contracts():
    script_path = REPO_ROOT / "scripts" / "sync-frontend-dist.sh"
    script_raw = script_path.read_bytes()
    assert b"\r\n" not in script_raw, "sync-frontend-dist.sh must use LF line endings for Linux container"
    script_text = script_raw.decode("utf-8")
    assert "TELEMETRY_EMBEDDED_RECEIVER" in script_text
    assert "RUN_SCHEDULER" in script_text
    assert "collectors.telemetry.server" in script_text
    assert "http://vmagent:8429/api/v1/import/prometheus" in script_text
    assert "trap _shutdown_children TERM INT" in script_text

    compose_path = REPO_ROOT / "docker-compose.yml"
    compose = yaml.safe_load(compose_path.read_text(encoding="utf-8"))
    services = compose["services"]

    netops = services["netops"]
    assert "${TELEMETRY_GRPC_BIND_IP:-127.0.0.1}:${TELEMETRY_GRPC_BIND_PORT:-10051}:10051" in netops["ports"]
    netops_env = "\n".join(netops["environment"])
    assert "TELEMETRY_EMBEDDED_RECEIVER=${TELEMETRY_EMBEDDED_RECEIVER:-1}" in netops_env
    assert "TELEMETRY_TLS_ENABLED=${TELEMETRY_TLS_ENABLED:-0}" in netops_env

    vmagent = services["vmagent"]
    assert vmagent["mem_limit"] == "${VMAGENT_MEM_LIMIT:-384m}"
    assert "-remoteWrite.maxDiskUsagePerURL=${VMAGENT_MAX_DISK_USAGE:-4GB}" in vmagent["command"]

    tel_collector = services["telemetry-collector"]
    tel_env = "\n".join(tel_collector["environment"])
    assert "TELEMETRY_TLS_ENABLED=${TELEMETRY_TLS_ENABLED:-0}" in tel_env
    assert "TELEMETRY_SERVER_CERT_FILE=/run/telemetry-certs/server.crt" not in tel_env


# ---------------------------------------------------------------------------
# TEL-P0-2: Normalizer & Server Data-plane Core Fixes
# ---------------------------------------------------------------------------

def test_tel_p0_2_normalizer_rfc7951_labels_case_insensitive_and_label_cap():
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    payload = json.dumps({
        "Notification": {
            "Ifmgr": {
                "Statistics": {
                    "Interface": [
                        {
                            "name": "GE1/0/1",
                            "inoctets": "984521000",
                            "rxPower": "-2.4",
                            "badStr": "NaN",
                            "boolVal": True,
                            "a01": "v1", "a02": "v2", "a03": "v3", "a04": "v4", "a05": "v5",
                            "a06": "v6", "a07": "v7", "a08": "v8", "a09": "v9", "a10": "v10",
                            "a11": "v11", "a12": "v12",
                        }
                    ]
                }
            }
        }
    }).encode("utf-8")

    extra_labels = {f"a{i:02d}": f"a{i:02d}" for i in range(1, 13)}
    sub = {
        "id": "sub-p0-2",
        "metric_mappings": [
            {
                "metric_key": "test_in_octets",
                "source_path": "/ifmgr/statistics",
                "source_field": "notification.ifmgr.statistics[*].InOctets",
                "unit": "bytes",
                "labels": {"interface_name": "Name", **extra_labels},
                # Empty primary_key_mapping MUST NOT wipe labels!
                "primary_key_mapping": {},
            },
            {
                "metric_key": "test_rx_power",
                "source_path": "ifmgr/statistics",
                "source_field": "nonexistent.path|notification.Ifmgr.Statistics[*].rxPower",
                "unit": "dbm",
                "primary_key_mapping": {"interface_name": "name"},
            },
            {
                "metric_key": "test_nan_ignored",
                "source_path": "ifmgr/statistics",
                "source_field": "notification.Ifmgr.Statistics[*].badStr",
            },
            {
                "metric_key": "test_bool_ignored",
                "source_path": "ifmgr/statistics",
                "source_field": "notification.Ifmgr.Statistics[*].boolVal",
            },
        ],
    }
    device = {
        "tenant_id": "tenant-default",
        "asset_id": "asset-1",
        "device_id": "dev-1",
        "hostname": "sw-1",
        "vendor": "H3C",
        "platform": "h3c_comware",
    }

    samples = normalize_message(
        payload=payload,
        source_path="ifmgr/statistics",
        source_timestamp=now_ms,
        device=device,
        subscription=sub,
    )
    assert len(samples) == 2
    octets_line = next(s for s in samples if "nexora_telemetry_test_in_octets" in s)
    power_line = next(s for s in samples if "nexora_telemetry_test_rx_power" in s)

    # RFC 7951 stringified numbers accepted
    assert f" 984521000 {now_ms}" in octets_line
    assert f" -2.4 {now_ms}" in power_line
    # Empty primary_key_mapping preserved labels AND core labels (vendor, unit) survived 20-label cap
    assert 'interface_name="GE1/0/1"' in octets_line
    assert 'vendor="H3C"' in octets_line
    assert 'unit="bytes"' in octets_line
    # Total labels bounded at <= 20
    label_block = octets_line.split("{", 1)[1].split("}", 1)[0]
    assert len(label_block.split(",")) <= 20


def test_tel_p0_2_server_keepalive_equal_timestamp_shared_httpx_and_no_matching_fields(monkeypatch, caplog):
    # 1. Keepalive options
    opts = dict(GRPC_SERVER_OPTIONS)
    assert opts["grpc.http2.min_recv_ping_interval_without_data_ms"] == 5000
    assert opts["grpc.http2.max_pings_without_data"] == 0
    assert opts["grpc.keepalive_permit_without_calls"] == 1

    # 2. Equal timestamp allowed; strictly older dropped
    state = ReceiverState()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    sub = {"id": "sub-ts", "interval_seconds": 5}
    line1 = f'nexora_telemetry_cpu{{device_id="d1"}} 10 {now_ms}'
    line2 = f'nexora_telemetry_cpu{{device_id="d1"}} 12 {now_ms}'
    line_old = f'nexora_telemetry_cpu{{device_id="d1"}} 9 {now_ms - 1000}'

    assert len(state.accept_samples(sub, [line1])) == 1
    assert len(state.accept_samples(sub, [line2])) == 1
    assert len(state.accept_samples(sub, [line_old])) == 0
    assert state.subscription_stats["sub-ts"]["error_code"] == "OUT_OF_ORDER_SAMPLE"

    # 3. Shared httpx client pool reused across _forward() calls
    created_clients: list[object] = []

    class _FakeResponse:
        def raise_for_status(self) -> None:
            return None

    class _FakeAsyncClient:
        def __init__(self, **_kwargs) -> None:
            self.is_closed = False
            self.posts = 0
            created_clients.append(self)

        async def post(self, _url: str, **_kwargs):
            self.posts += 1
            return _FakeResponse()

        async def aclose(self) -> None:
            self.is_closed = True

    monkeypatch.setattr(tel_server, "_HTTP_CLIENT", None)
    monkeypatch.setattr(tel_server.httpx, "AsyncClient", _FakeAsyncClient)

    async def _run_forwards():
        await tel_server._forward([line1])
        await tel_server._forward([line2])
        await tel_server._close_http_client()

    asyncio.run(_run_forwards())
    assert len(created_clients) == 1
    assert created_clients[0].posts == 2

    # 4. Valid frame with 0 matching fields -> NO_MATCHING_FIELDS + safe key-path log (no values!)
    local_state = ReceiverState()
    local_state.config = {
        "accept_insecure": True,
        "sources": [
            {
                "enabled": True,
                "vendor": "H3C",
                "protocol": "h3c_grpc_dialout_json_v2",
                "allowed_source_ips": ["192.0.2.50"],
                "tenant_id": "t1",
                "asset_id": "a1",
                "device_id": "d1",
                "hostname": "sw-1",
                "platform": "h3c_comware",
                "subscriptions": [
                    {
                        "id": "sub-nomatch",
                        "enabled": True,
                        "interval_seconds": 10,
                        "path_filters": ["ifmgr/statistics"],
                        "metric_mappings": [
                            {
                                "metric_key": "h3c_interface_in_octets",
                                "source_path": "ifmgr/statistics",
                                "source_field": "notification.Ifmgr.Statistics[*].InOctets",
                            }
                        ],
                    }
                ],
            }
        ],
    }
    monkeypatch.setattr(local_state, "reload_config", lambda: None)
    monkeypatch.setattr(tel_server, "STATE", local_state)
    ctx = _FakeContext("ipv4:192.0.2.50:12345")
    with caplog.at_level("WARNING", logger="telemetry.receiver"):
        asyncio.run(
            tel_server._accept_message(
                ctx,
                vendor="H3C",
                protocol="h3c_grpc_dialout_json_v2",
                source_path="ifmgr/statistics",
                payload=json.dumps({"notification": {"Unexpected": {"SecretValue": "SUPER_SECRET_42"}}}).encode("utf-8"),
                source_time=now_ms,
            )
        )
    assert local_state.last_error_code == "NO_MATCHING_FIELDS"
    assert local_state.subscription_stats["sub-nomatch"]["error_code"] == "NO_MATCHING_FIELDS"
    assert "notification.Unexpected.SecretValue" in caplog.text
    assert "SUPER_SECRET_42" not in caplog.text


# ---------------------------------------------------------------------------
# TEL-P0-3: Huawei VRP8 JSON + V600 JSON + GPB Binary + ReqId Echo
# ---------------------------------------------------------------------------

def test_tel_p0_3_huawei_req_id_echo_yang_json_v600_and_gpb_binary(monkeypatch):
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # 1. ReqId echo encoding
    ack = encode_huawei_service_args(4242)
    ack_fields = list(pb_fields(ack))
    assert len(ack_fields) == 1 and ack_fields[0].number == 1 and ack_fields[0].value == 4242

    # 2. Huawei VRP8 GPB binary frames (serviceArgs.data field 2 AND packed_data field 5)
    cpu_row = _pb_bytes(4, b"0") + _pb_uint(5, 29)
    mem_row = _pb_bytes(11, b"0") + _pb_uint(8, 53)
    temp_row = _pb_bytes(10, b"Slot1") + _pb_uint(3, 44)
    fan_row = _pb_bytes(2, b"FAN1") + _pb_uint(6, 7200)
    opt_inner = _pb_bytes(1, b"-2.75") + _pb_bytes(2, b"-1.90")
    opt_row = _pb_bytes(2, b"10GE1/0/1") + _pb_bytes(3, opt_inner)
    ifstat_inner = _pb_uint(1, 984521000) + _pb_uint(2, 541209000) + _pb_uint(5, 1) + _pb_uint(6, 3)
    ifstat_row = _pb_bytes(2, b"10GE1/0/1") + _pb_bytes(6, ifstat_inner)
    ifspeed_row = _pb_bytes(2, b"10GE1/0/1") + _pb_uint(5, 10_000_000_000)
    qos_row = _pb_bytes(1, b"10GE1/0/1") + _pb_uint(5, 19)
    dcb_row = _pb_bytes(1, b"10GE1/0/1") + _pb_uint(3, 7)

    gpb_messages = [
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-devm:devm/cpuInfos/cpuInfo", timestamp_ms=now_ms, rows=[cpu_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-devm:devm/memoryInfos/memoryInfo", timestamp_ms=now_ms, rows=[mem_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-devm:devm/temperatureInfos/temperatureInfo", timestamp_ms=now_ms, rows=[temp_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-devm:devm/fans/fan", timestamp_ms=now_ms, rows=[fan_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-devm:devm/ports/port/opticalInfo", timestamp_ms=now_ms, rows=[opt_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-ifm:ifm/interfaces/interface/ifStatistics", timestamp_ms=now_ms, rows=[ifstat_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-ifm:ifm/interfaces/interface", timestamp_ms=now_ms, rows=[ifspeed_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-qos:qos/qosPortQueueStatInfos/qosPortQueueStatInfo", timestamp_ms=now_ms, rows=[qos_row]),
        _pb_huawei_telemetry_gpb(node_id="CE6800-01", sensor_path="huawei-dcb:dcb/pfcPortStatistics/pfcPortStatistic", timestamp_ms=now_ms, rows=[dcb_row]),
    ]

    # Single serviceArgs.data (field 2)
    single_frame = _pb_uint(1, 77) + _pb_bytes(2, gpb_messages[0])
    req_id, encoding, payload = decode_huawei_service_args_with_req_id(single_frame)
    assert req_id == 77 and encoding == "data"
    assert decode_huawei_service_args(single_frame) == ("data", payload)
    single_docs = decode_huawei_gpb_payload(payload, packed=False)
    assert single_docs[0]["cpuInfos"]["cpuInfo"][0]["systemCpuUsage"] == 29

    # Packed serviceArgs.packed_data (field 5)
    packed_blob = b"".join(_pb_bytes(1, m) for m in gpb_messages)
    packed_frame = _pb_uint(1, 88) + _pb_bytes(5, packed_blob)
    req_id2, encoding2, payload2 = decode_huawei_service_args_with_req_id(packed_frame)
    assert req_id2 == 88 and encoding2 == "packed_data"
    packed_docs = decode_huawei_gpb_payload(payload2, packed=True)
    assert len(packed_docs) == len(gpb_messages)

    vrp8_mappings = svc._official_huawei_mappings("huawei_ce6800_v200r005c10_grpc_json")
    dev_ctx = {"tenant_id": "t1", "asset_id": "a1", "device_id": "d1", "hostname": "CE6800-01", "vendor": "Huawei", "platform": "huawei_vrp"}
    sub_ctx = {"id": "sub-hw-gpb", "metric_mappings": vrp8_mappings}
    gpb_samples: list[str] = []
    for doc in packed_docs:
        gpb_samples.extend(
            normalize_message(
                payload=json.dumps(doc).encode("utf-8"),
                source_path=doc["sensor_path"],
                source_timestamp=doc["msg_timestamp"],
                device=dev_ctx,
                subscription=sub_ctx,
            )
        )
    assert any("nexora_telemetry_huawei_cpu_system_usage" in s and " 29 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_memory_os_usage" in s and " 53 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_board_temperature_celsius" in s and " 44 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_fan_speed_rpm" in s and " 7200 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_optical_rx_power_dbm" in s and " -2.75 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_interface_rx_bytes" in s and " 984521000 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_interface_speed_bps" in s and " 10000000000 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_qos_queue_discarded_packets" in s and " 19 " in s for s in gpb_samples)
    assert any("nexora_telemetry_huawei_pfc_rx_pause_frames" in s and " 7 " in s for s in gpb_samples)

    # 3. Hybrid GPB with data_str in field 12 (old VRP8) + YANG namespace wrapper
    hybrid_json = json.dumps({
        "huawei-devm:devm": {"cpuInfos": {"cpuInfo": [{"position": "0", "systemCpuUsage": "31"}]}}
    }).encode("utf-8")
    hybrid_pb = _pb_huawei_telemetry_gpb(
        node_id="CE6800-01",
        sensor_path="huawei-devm:devm/cpuInfos/cpuInfo",
        timestamp_ms=now_ms,
        data_str=hybrid_json,
        data_str_field=12,
    )
    hybrid_docs = decode_huawei_gpb_payload(hybrid_pb, packed=False)
    unwrapped_hybrid = tel_server._unwrap_huawei_json_records(hybrid_docs[0])
    hybrid_samples = normalize_message(
        payload=json.dumps(unwrapped_hybrid[0][2]).encode("utf-8"),
        source_path=unwrapped_hybrid[0][0],
        source_timestamp=unwrapped_hybrid[0][1],
        device=dev_ctx,
        subscription=sub_ctx,
    )
    assert any("nexora_telemetry_huawei_cpu_system_usage" in s and " 31 " in s for s in hybrid_samples)

    # 4. Huawei V600 YANG 2.0 kebab-case paths through _huawei_data_publish (data_json + data_gpb.row.content)
    v600_mappings = svc._official_huawei_mappings("huawei_v600_campus_grpc_json")
    v600_cpu_json = json.dumps({
        "sensor_path": "huawei-cpu-memory:cpu-memory/board-cpu-infos/board-cpu-info",
        "msg_timestamp": now_ms,
        "data_str": json.dumps({
            "huawei-cpu-memory:cpu-memory": {
                "board-cpu-infos": {"board-cpu-info": [{"slot-id": "0", "system-cpu-usage": "24"}]}
            }
        }),
    }).encode("utf-8")
    v600_if_json = json.dumps({
        "sensor_path": "huawei-ifm:ifm/interfaces/interface/common-statistics",
        "msg_timestamp": now_ms,
        "data_gpb": {
            "row": [{
                "timestamp": now_ms,
                "content": json.dumps({
                    "huawei-ifm:ifm": {
                        "interfaces": {
                            "interface": [{
                                "name": "10GE1/0/1",
                                "common-statistics": {"receive-byte": "1234567890", "send-byte": "987654321"},
                            }]
                        }
                    }
                }),
            }]
        },
    }).encode("utf-8")

    forwarded: list[str] = []
    local_state = ReceiverState()
    local_state.config = {
        "accept_insecure": True,
        "sources": [{
            "enabled": True,
            "vendor": "Huawei",
            "protocol": "huawei_grpc_dialout_json",
            "allowed_source_ips": ["192.0.2.50"],
            "tenant_id": "t1", "asset_id": "a-v600", "device_id": "d-v600",
            "hostname": "S6730-V600", "platform": "huawei_yunshan",
            "subscriptions": [{"id": "sub-v600", "enabled": True, "interval_seconds": 10, "metric_mappings": v600_mappings}],
        }],
    }
    monkeypatch.setattr(local_state, "reload_config", lambda: None)
    monkeypatch.setattr(tel_server, "STATE", local_state)

    async def _capture_forward(samples: list[str]) -> None:
        forwarded.extend(samples)

    monkeypatch.setattr(tel_server, "_forward", _capture_forward)

    frames = [
        _pb_uint(1, 501) + _pb_bytes(4, v600_cpu_json),
        _pb_uint(1, 502) + _pb_bytes(4, v600_if_json),
    ]

    async def _run_hw_rpc():
        ctx = _FakeContext("ipv4:192.0.2.50:44444")
        acks = []
        async for resp in tel_server._huawei_data_publish(_aiter(frames), ctx):
            acks.append(resp)
        return acks

    acks = asyncio.run(_run_hw_rpc())
    assert [list(pb_fields(a))[0].value for a in acks] == [501, 502]
    assert any("nexora_telemetry_huawei_cpu_system_usage" in s and 'cpu_position="0"' in s and " 24 " in s for s in forwarded)
    assert any("nexora_telemetry_huawei_interface_rx_bytes" in s and 'interface_name="10GE1/0/1"' in s and " 1234567890 " in s for s in forwarded)
    assert any("nexora_telemetry_huawei_interface_tx_bytes" in s and " 987654321 " in s for s in forwarded)


# ---------------------------------------------------------------------------
# TEL-P0-4: H3C Comware V7 v2/v3 Multi-shape JSON + Varint Response + Typo Fix
# ---------------------------------------------------------------------------

def test_tel_p0_4_h3c_varint_response_multishape_json_and_url_typo(monkeypatch):
    # 1. Varint length encoding for response >= 128 bytes
    long_msg = "accepted-" + ("x" * 200)
    resp_bytes = encode_h3c_v2_response(long_msg)
    parsed = list(pb_fields(resp_bytes))
    assert len(parsed) == 1 and parsed[0].number == 1 and parsed[0].value == long_msg.encode("utf-8")

    # 2. No typo URL wwwsg.h3c.com in telemetry_config_service.py
    svc_text = (REPO_ROOT / "backend" / "services" / "telemetry_config_service.py").read_text(encoding="utf-8")
    assert "wwwsg.h3c.com" not in svc_text

    # 3. Comware V7 multi-shape JSON (nested Interface[*], CPU[*], notification.data.*, inner Timestamp, string counters)
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    h3c_mappings = svc._official_h3c_mappings("h3c_grpc_dialout_json_v2_s6850_r6717")

    nested_if_json = json.dumps({
        "notification": {
            "Timestamp": now_ms,
            "Ifmgr": {
                "Statistics": {
                    "Interface": [
                        {"Name": "FortyGigE1/0/53", "InOctets": "1482910400", "OutOctets": "892341200", "InErrors": "0", "OutDiscards": "4"},
                    ]
                }
            },
        }
    }).encode("utf-8")

    nested_cpu_data_json = json.dumps({
        "notification": {
            "data": {
                "Timestamp": now_ms,
                "Device": {
                    "CPUs": {
                        "CPU": {"Slot": "2", "CPUUsage": "27"}
                    }
                },
            }
        }
    }).encode("utf-8")

    forwarded: list[str] = []
    local_state = ReceiverState()
    local_state.config = {
        "accept_insecure": True,
        "sources": [
            {
                "enabled": True, "vendor": "H3C", "protocol": "h3c_grpc_dialout_json_v2",
                "allowed_source_ips": ["192.0.2.50"],
                "tenant_id": "t1", "asset_id": "a-h3c", "device_id": "d-h3c",
                "hostname": "S6850-REAL", "platform": "h3c_comware",
                "subscriptions": [{"id": "sub-h3c-v2", "enabled": True, "interval_seconds": 10, "metric_mappings": h3c_mappings}],
            },
            {
                "enabled": True, "vendor": "H3C", "protocol": "h3c_grpc_dialout_json_v3",
                "allowed_source_ips": ["192.0.2.50"],
                "tenant_id": "t1", "asset_id": "a-h3c", "device_id": "d-h3c",
                "hostname": "S6850-REAL", "platform": "h3c_comware",
                "subscriptions": [{"id": "sub-h3c-v3", "enabled": True, "interval_seconds": 10, "metric_mappings": h3c_mappings}],
            },
        ],
    }
    monkeypatch.setattr(local_state, "reload_config", lambda: None)
    monkeypatch.setattr(tel_server, "STATE", local_state)

    async def _capture_forward(samples: list[str]) -> None:
        forwarded.extend(samples)

    monkeypatch.setattr(tel_server, "_forward", _capture_forward)

    dev_msg = _pb_bytes(1, b"H3C") + _pb_bytes(2, b"S6850-REAL")
    v2_frames = [
        _pb_bytes(1, dev_msg) + _pb_bytes(2, b"ifmgr/statistics") + _pb_bytes(3, nested_if_json),
        _pb_bytes(1, dev_msg) + _pb_bytes(2, b"device/cpus") + _pb_bytes(3, nested_cpu_data_json),
    ]
    v2_resp = asyncio.run(tel_server._h3c_dialout(_aiter(v2_frames), _FakeContext()))
    assert list(pb_fields(v2_resp))[0].value == b"accepted"
    assert any("nexora_telemetry_h3c_interface_in_octets" in s and " 1482910400 " in s and 'interface_name="FortyGigE1/0/53"' in s for s in forwarded)
    assert any("nexora_telemetry_h3c_interface_out_discards" in s and " 4 " in s for s in forwarded)
    assert any("nexora_telemetry_h3c_cpu_usage_percent" in s and 'cpu_slot="2"' in s and " 27 " in s for s in forwarded)

    # Also verify H3C v3 with inner Timestamp & multi-shape JSON
    forwarded.clear()
    rec_pb = _pb_bytes(16, b"ifmgr/statistics") + _pb_bytes(24, nested_if_json)
    v3_frame = _pb_uint(1, 9001) + _pb_bytes(2, _pb_bytes(1, rec_pb))

    async def _run_v3():
        acks = []
        async for ack in tel_server._h3c_v3_dialout(_aiter([v3_frame]), _FakeContext()):
            acks.append(ack)
        return acks

    v3_acks = asyncio.run(_run_v3())
    assert list(pb_fields(v3_acks[0]))[0].value == 9001
    assert any("nexora_telemetry_h3c_interface_in_octets" in s and " 1482910400 " in s for s in forwarded)


# ---------------------------------------------------------------------------
# TEL-P0-5: Cisco MDT gRPC Dial-out (IOS-XE / NX-OS / IOS-XR kvGPB + JSON)
# ---------------------------------------------------------------------------

def test_tel_p0_5_cisco_proto_and_mdt_kvgpb_and_json_three_platforms(monkeypatch):
    proto_path = REPO_ROOT / "backend" / "collectors" / "telemetry" / "proto" / "cisco_mdt_dialout.proto"
    assert proto_path.is_file()
    proto_text = proto_path.read_text(encoding="utf-8")
    assert "package mdt_grpc_dialout;" in proto_text
    assert "service gRPCMdtDialout" in proto_text
    assert "rpc MdtDialout(stream MdtDialoutArgs) returns (stream MdtDialoutArgs)" in proto_text

    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    # Verify MdtDialoutArgs decode + response ReqId echo
    ack = encode_cisco_mdt_response(777)
    assert list(pb_fields(ack))[0].value == 777

    # Test all 3 Cisco platforms through _cisco_mdt_dialout (kvGPB AND JSON)!
    platform_cases = [
        (
            "cisco_iosxe_mdt_grpc",
            "C9300-CORE-01",
            [
                ("Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization", [{"keys": {"cpu": "system"}, "content": {"five-seconds": 22}}]),
                # Raw used-memory/total-memory without used-percent -> auto-computed!
                ("Cisco-IOS-XE-memory-oper:memory-statistics/memory-statistic", [{"keys": {"name": "Processor"}, "content": {"used-memory": 450, "total-memory": 1000}}]),
                ("Cisco-IOS-XE-interfaces-oper:interfaces/interface/statistics", [{"keys": {"name": "GigabitEthernet1/0/1"}, "content": {"in-octets": 555000, "out-octets": 333000, "in-errors": 1, "out-discards": 2}}]),
                ("Cisco-IOS-XE-environment-oper:environment-sensors/environment-sensor", [{"keys": {"name": "Inlet"}, "content": {"current-reading": 35}}]),
            ],
        ),
        (
            "cisco_nxos_mdt_grpc",
            "N9K-LEAF-01",
            [
                ("sys/procsys", [{"keys": {"dn": "sys/procsys"}, "content": {"cpuPct": 18, "memUsedPct": 41}}]),
                ("sys/intf", [{"keys": {"id": "eth1/1"}, "content": {"in-octets": 999000, "out-octets": 888000, "in-errors": 0, "out-discards": 3}}]),
                ("sys/ch", [{"keys": {"id": "Module-1"}, "content": {"currTemp": 38}}]),
            ],
        ),
        (
            "cisco_iosxr_mdt_grpc",
            "ASR9K-PE-01",
            [
                ("Cisco-IOS-XR-wdsysmon-fd-oper:system-monitoring/cpu-utilization", [{"keys": {"node-name": "0/RP0/CPU0"}, "content": {"total-cpu-one-minute": 15}}]),
                # Raw ram-memory / free-physical-memory -> auto-computed used-percent!
                ("Cisco-IOS-XR-nto-misc-oper:memory-summary/nodes/node/summary", [{"keys": {"node-name": "0/RP0/CPU0"}, "content": {"ram-memory": 1000, "free-physical-memory": 600}}]),
                ("Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters", [{"keys": {"interface-name": "HundredGigE0/0/0/0"}, "content": {"bytes-received": 777000, "bytes-sent": 666000, "input-errors": 2, "output-drops": 5}}]),
                ("Cisco-IOS-XR-envmon-oper:environmental-monitoring/racks/rack/slots/slot/modules/module/sensor-types/sensor-type/sensor-names/sensor-name", [{"keys": {"name": "RP0"}, "content": {"value-brief": 37}}]),
            ],
        ),
    ]

    expected_metrics = {
        "nexora_telemetry_cisco_cpu_usage_percent",
        "nexora_telemetry_cisco_memory_usage_percent",
        "nexora_telemetry_cisco_interface_in_octets",
        "nexora_telemetry_cisco_interface_out_octets",
        "nexora_telemetry_cisco_interface_in_errors",
        "nexora_telemetry_cisco_interface_out_discards",
        "nexora_telemetry_cisco_board_temperature_celsius",
    }

    for profile_key, hostname, path_rows in platform_cases:
        mappings = svc._official_cisco_mappings(profile_key)

        for mode in ("kvgpb", "json"):
            forwarded: list[str] = []
            local_state = ReceiverState()
            local_state.config = {
                "accept_insecure": True,
                "sources": [{
                    "enabled": True,
                    "vendor": "Cisco",
                    "protocol": "cisco_mdt_grpc_dialout",
                    "allowed_source_ips": ["192.0.2.50"],
                    "tenant_id": "t1", "asset_id": f"a-{profile_key}", "device_id": f"d-{profile_key}",
                    "hostname": hostname, "platform": profile_key,
                    "subscriptions": [{"id": f"sub-{profile_key}", "enabled": True, "interval_seconds": 10, "metric_mappings": mappings}],
                }],
            }
            monkeypatch.setattr(local_state, "reload_config", lambda: None)
            monkeypatch.setattr(tel_server, "STATE", local_state)

            async def _capture(samples: list[str]) -> None:
                forwarded.extend(samples)

            monkeypatch.setattr(tel_server, "_forward", _capture)

            frames: list[bytes] = []
            for idx, (enc_path, rows) in enumerate(path_rows, start=1):
                if mode == "kvgpb":
                    inner = svc._pb_cisco_telemetry_gpbkv(enc_path, hostname, now_ms, rows)
                else:
                    inner = json.dumps({
                        "node_id_str": hostname,
                        "encoding_path": enc_path,
                        "msg_timestamp": now_ms,
                        "data_json": [{"timestamp": now_ms, **r} for r in rows],
                    }).encode("utf-8")
                frames.append(_pb_uint(1, 300 + idx) + _pb_bytes(2, inner))

            async def _run_cisco():
                acks = []
                async for resp in tel_server._cisco_mdt_dialout(_aiter(frames), _FakeContext()):
                    acks.append(resp)
                return acks

            acks = asyncio.run(_run_cisco())
            assert [list(pb_fields(a))[0].value for a in acks] == [300 + i for i in range(1, len(path_rows) + 1)]
            emitted_names = {line.split("{", 1)[0] for line in forwarded}
            assert expected_metrics.issubset(emitted_names), f"{profile_key} ({mode}) missing: {expected_metrics - emitted_names}"


# ---------------------------------------------------------------------------
# End-to-End Control Plane DB Tests (Seeding Guard, ON CONFLICT, No DRAFT Promotion, Cisco + V600 Sim)
# ---------------------------------------------------------------------------

def test_control_plane_seeding_guard_on_conflict_draft_preserved_and_cisco_v600_sim(isolated_db, monkeypatch):
    from api import assets
    from fastapi import BackgroundTasks
    from services import collector_sync_service

    monkeypatch.setenv("ENVIRONMENT", "test")
    monkeypatch.setenv("TELEMETRY_GRPC_BIND_IP", "0.0.0.0")
    monkeypatch.setenv("TELEMETRY_DEVICE_TARGET_ADDRESS", "192.0.2.100")
    monkeypatch.setenv("TELEMETRY_GRPC_BIND_PORT", "10051")
    monkeypatch.setattr(collector_sync_service, "trigger_async_monitoring_sync", lambda: None)

    admin_user = {"id": "user-admin", "username": "admin", "role": "Administrator", "tenant_id": "tenant-default"}

    # Simulate stale DB state on H3C profiles (tls_pki + NULL min_interval_seconds) + unverified DRAFT template
    with get_db_connection() as conn:
        conn.execute(
            """UPDATE telemetry_protocol_profiles
                  SET auth_mode = 'tls_pki', min_interval_seconds = NULL
                WHERE id = '70000000-0000-4000-8000-000000000001'"""
        )
        conn.execute(
            """UPDATE telemetry_subscription_templates
                  SET status = 'DRAFT'
                WHERE template_key = 'huawei_ce6800_v200r005c10_basic'"""
        )
        conn.commit()

    svc.reset_official_seed_cache()
    profiles = svc.list_profiles()["items"]
    by_key = {p["profile_key"]: p for p in profiles}

    # Verify exact shared contract profile_keys & IDs
    assert by_key["huawei_ce6800_v200r005c10_grpc_json"]["id"] == "70000000-0000-4000-8000-000000000006"
    assert by_key["huawei_grpc_dialout_json"]["id"] == "70000000-0000-4000-8000-000000000003"
    assert by_key["huawei_v600_campus_grpc_json"]["id"] == "70000000-0000-4000-8000-000000000009"
    assert by_key["cisco_iosxe_mdt_grpc"]["id"] == "70000000-0000-4000-8000-000000000010"
    assert by_key["cisco_nxos_mdt_grpc"]["id"] == "70000000-0000-4000-8000-000000000011"
    assert by_key["cisco_iosxr_mdt_grpc"]["id"] == "70000000-0000-4000-8000-000000000012"
    for cisco_key in ("cisco_iosxe_mdt_grpc", "cisco_nxos_mdt_grpc", "cisco_iosxr_mdt_grpc"):
        assert by_key[cisco_key]["vendor"] == "cisco"
        assert by_key[cisco_key]["adapter_key"] == "cisco_mdt_grpc_dialout"
        assert by_key[cisco_key]["encoding"] == "kvgpb+json"
        assert len(by_key[cisco_key]["paths"]) >= 3

    # Verify ON CONFLICT fixed stale H3C auth_mode & min_interval_seconds
    assert by_key["h3c_grpc_dialout_json_v2"]["auth_mode"] == "device_configured"
    assert by_key["h3c_grpc_dialout_json_v2"]["min_interval_seconds"] == 5

    # Verify unverified DRAFT template was NOT silently promoted to PUBLISHED
    with get_db_connection() as conn:
        draft_row = conn.execute(
            "SELECT status FROM telemetry_subscription_templates WHERE template_key = 'huawei_ce6800_v200r005c10_basic'"
        ).fetchone()
    if draft_row is not None:
        assert draft_row["status"] == "DRAFT"

    # Verify legacy Cisco IOS 15 is rejected by Cisco MDT profile version scope
    assert svc._validate_profile_known_scope(
        by_key["cisco_iosxe_mdt_grpc"],
        {"vendor": "Cisco", "model": "C9300-48P", "version": "15.2(4)E"},
        draft=True,
    ) == "MISMATCH"
    assert svc._validate_profile_known_scope(
        by_key["cisco_iosxe_mdt_grpc"],
        {"vendor": "Cisco", "model": "C9300-48P", "version": "Cisco IOS XE 17.9.4a"},
    ) == "MATCHED"
    assert svc._validate_profile_known_scope(
        by_key["cisco_nxos_mdt_grpc"],
        {"vendor": "Cisco", "model": "N9K-C93180YC-FX3", "version": "NX-OS 10.3(4a)"},
    ) == "MATCHED"
    assert svc._validate_profile_known_scope(
        by_key["cisco_iosxr_mdt_grpc"],
        {"vendor": "Cisco", "model": "ASR9006", "version": "Cisco IOS XR 7.9.2"},
    ) == "MATCHED"

    # Verify seeding guard: second GET /profiles runs zero write commits!
    commit_calls = 0
    real_get_conn = svc.get_db_connection

    class _CountingConnProxy:
        def __init__(self, inner):
            self._inner = inner

        def execute(self, *args, **kwargs):
            return self._inner.execute(*args, **kwargs)

        def commit(self):
            nonlocal commit_calls
            commit_calls += 1
            return self._inner.commit()

        def close(self):
            return self._inner.close()

    monkeypatch.setattr(svc, "get_db_connection", lambda: _CountingConnProxy(real_get_conn()))
    svc.list_profiles()
    svc.list_templates(admin_user)
    monkeypatch.setattr(svc, "get_db_connection", real_get_conn)
    assert commit_calls == 0

    # End-to-end Cisco IOS-XE & Huawei V600 simulation
    import_res = assets.import_assets(
        [
            assets.AssetImportCreate(
                asset_type="network_device", hostname="telemetry-fixture-c9300",
                asset_tag="telemetry-fixture-c9300", management_ip="192.0.2.92",
                vendor="Cisco", model="C9300-48P", platform="cisco_xe",
                snmp_collection_enabled=False,
            ),
            assets.AssetImportCreate(
                asset_type="network_device", hostname="telemetry-fixture-s6730-v600",
                asset_tag="telemetry-fixture-s6730-v600", management_ip="192.0.2.93",
                vendor="Huawei", model="S6730-H", platform="huawei_yunshan",
                snmp_collection_enabled=False,
            ),
        ],
        detailed=True, background_tasks=BackgroundTasks(),
    )
    assert import_res["created"] == 2, import_res

    with get_db_connection() as conn:
        conn.execute("UPDATE devices SET version = ? WHERE hostname = ?", ("Cisco IOS XE 17.9.4a", "telemetry-fixture-c9300"))
        conn.execute("UPDATE devices SET version = ? WHERE hostname = ?", ("V600R024C10SPC500", "telemetry-fixture-s6730-v600"))
        conn.commit()
        c9300_id = str(conn.execute("SELECT id FROM devices WHERE hostname = 'telemetry-fixture-c9300'").fetchone()["id"])
        v600_id = str(conn.execute("SELECT id FROM devices WHERE hostname = 'telemetry-fixture-s6730-v600'").fetchone()["id"])

    templates = svc.list_templates(admin_user)["items"]
    published = [t for t in templates if t["status"] == "PUBLISHED"]

    for dev_id, dev_ip, pkey, expected_metric_substr in (
        (c9300_id, "192.0.2.92", "cisco_iosxe_mdt_grpc", "nexora_telemetry_cisco_cpu_usage_percent"),
        (v600_id, "192.0.2.93", "huawei_v600_campus_grpc_json", "nexora_telemetry_huawei_cpu_system_usage"),
    ):
        prof = by_key[pkey]
        tpl = next(t for t in published if t["profile_id"] == prof["id"])
        svc.upsert_device_config(
            dev_id,
            TelemetryDeviceConfigUpsert(
                profile_id=prof["id"],
                collector_id="telemetry-collector-local",
                device_source_address=dev_ip,
                allowed_sources=[dev_ip],
                tls_profile_id=None,
                enabled=True,
                revision=1,
            ),
            admin_user,
        )
        sub = svc.create_subscription(
            dev_id,
            TelemetrySubscriptionCreate(
                name=f"sim_{pkey}_{uuid.uuid4().hex[:6]}",
                template_id=tpl["id"],
                template_version=int(tpl["version"]),
                interval_seconds=10,
                path_filters=[],
            ),
            admin_user,
        )
        try:
            sim = svc.simulate_subscription_push(sub["id"], admin_user)
            assert sim["active_series"] >= 5
            assert any(expected_metric_substr in line for line in sim["normalized_samples"])
        finally:
            svc.delete_subscription(sub["id"], admin_user)
