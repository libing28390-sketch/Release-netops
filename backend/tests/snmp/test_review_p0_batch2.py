"""Regression tests for code review P0 batch 2/3 (#19 #44 #25 #26 #37 #38 #49 #50)."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
import yaml

from collectors.telemetry import wire
from services import monitoring_compiler as compiler
from services import snmp_import_identification_service as importer
from services import telemetry_config_service as telemetry_svc

ROOT = Path(__file__).resolve().parents[3]


# --------------------------------------------------------------- #19 / #44
def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def _pb_bytes(number: int, payload: bytes) -> bytes:
    return _varint((number << 3) | 2) + _varint(len(payload)) + payload


def _pb_uint(number: int, value: int) -> bytes:
    return _varint(number << 3) + _varint(value)


def test_cisco_kvgpb_decoder_uses_official_field_numbers() -> None:
    field = _pb_bytes(15, _pb_bytes(2, b"content") + _pb_bytes(15, _pb_bytes(2, b"in-octets") + _pb_uint(8, 42)))
    message = (
        _pb_bytes(1, b"xr-edge-1")
        + _pb_bytes(3, b"sub-ifstats")
        + _pb_bytes(6, b"Cisco-IOS-XR-infra-statsd-oper:infra-statistics")
        + _pb_uint(8, 7)
        + _pb_uint(10, 1_700_000_000_000)
        + _pb_bytes(11, _pb_uint(1, 1_700_000_000_000) + field)
    )

    decoded = wire.decode_cisco_telemetry_gpbkv(message)

    assert decoded["node_id_str"] == "xr-edge-1"
    assert decoded["subscription_id_str"] == "sub-ifstats"
    assert decoded["encoding_path"] == "Cisco-IOS-XR-infra-statsd-oper:infra-statistics"
    assert decoded["msg_timestamp"] == 1_700_000_000_000
    assert decoded["rows"][0]["content"] == {"in-octets": 42}


def test_cisco_kvgpb_decoder_rejects_legacy_wrong_layout() -> None:
    # Old (wrong) layout: encoding_path on field 3, timestamp on field 6.
    legacy = _pb_bytes(1, b"node") + _pb_bytes(3, b"some/path") + _pb_uint(6, 123)
    with pytest.raises(wire.ProtobufWireError):
        wire.decode_cisco_telemetry_gpbkv(legacy)


def test_cisco_simulator_encoder_round_trips_with_decoder() -> None:
    encoded = telemetry_svc._pb_cisco_telemetry_gpbkv(
        "Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization",
        "xe-core-1",
        1_700_000_000_123,
        [{"keys": {"name": "cpu"}, "content": {"five-seconds": 7}}],
    )
    numbers = {item.number for item in wire.fields(encoded)}
    assert {1, 3, 6, 10, 11} <= numbers
    assert 2 not in numbers

    decoded = wire.decode_cisco_telemetry_gpbkv(encoded)
    assert decoded["encoding_path"] == "Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization"
    assert decoded["subscription_id_str"] == "nexora-sim"
    assert decoded["msg_timestamp"] == 1_700_000_000_123
    assert decoded["rows"][0]["keys"] == {"name": "cpu"}
    assert decoded["rows"][0]["content"] == {"five-seconds": 7}


# --------------------------------------------------------------------- #49
def _relabel_targets(config: dict, snapshot: list[dict]) -> list[dict[str, str]]:
    """Tiny relabel simulator for the replace/labeldrop rules used here."""
    import re

    job = next(item for item in config["scrape_configs"] if item["job_name"] == "network_snmp")
    results = []
    for group in snapshot:
        for target in group["targets"]:
            labels = {"__address__": target, **group["labels"]}
            for rule in job["relabel_configs"]:
                if rule.get("action") == "labeldrop":
                    pattern = re.compile(f"^(?:{rule['regex']})$")
                    labels = {k: v for k, v in labels.items() if not pattern.match(k)}
                    continue
                sources = rule.get("source_labels") or []
                value = ";".join(labels.get(name, "") for name in sources) if sources else rule.get("replacement", "")
                labels[rule["target_label"]] = value
            results.append({k: v for k, v in labels.items() if not k.startswith("__")})
    return results


def test_two_modules_for_one_device_keep_distinct_label_sets() -> None:
    base = {
        "asset_id": "asset-1", "collector_id": "collector-local", "target": "192.0.2.10",
        "hostname": "sw-1", "auth_alias": "auth_abc", "interval_seconds": 60,
        "scrape_timeout_seconds": 30, "enabled": True,
    }
    assignments = [
        {**base, "variant_key": "generic_ifmib_interface_std", "module_variant_id": "v-if"},
        {**base, "variant_key": "generic_system_std", "module_variant_id": "v-sys"},
    ]
    snapshot = compiler.render_target_snapshot(assignments, collector_id="collector-local")
    config = compiler.render_vmagent_config(collector_id="collector-local")

    label_sets = _relabel_targets(config, snapshot)

    assert len(label_sets) == 2
    assert label_sets[0] != label_sets[1]
    assert {item["snmp_module"] for item in label_sets} == {"generic_ifmib_interface_std", "generic_system_std"}
    assert all(not key.startswith("nexora_") for item in label_sets for key in item)


def test_static_scrape_yml_keeps_module_label_before_labeldrop() -> None:
    scrape = yaml.safe_load((ROOT / "monitoring" / "vmagent" / "scrape.yml").read_text(encoding="utf-8"))
    relabel = scrape["scrape_configs"][0]["relabel_configs"]
    module_index = next(
        index for index, item in enumerate(relabel)
        if item.get("source_labels") == ["nexora_module"] and item.get("target_label") == "snmp_module"
    )
    drop_index = next(index for index, item in enumerate(relabel) if item.get("action") == "labeldrop")
    assert module_index < drop_index


# --------------------------------------------------------------------- #37
def test_snmp_exporter_runs_as_artifact_owner_uid() -> None:
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    user = str(compose["services"]["snmp-exporter"].get("user") or "")
    assert user.startswith("${SNMP_EXPORTER_UID:-1000}:")


# --------------------------------------------------------------------- #38
def test_isolated_build_skips_bad_device_and_keeps_others(monkeypatch) -> None:
    good = {"id": "dev-good", "asset_id": "asset-good", "hostname": "good"}
    bad = {"id": "dev-bad", "asset_id": "asset-bad", "hostname": "bad"}

    def fake_build(devices, *_args, **_kwargs):
        out = []
        for device in devices:
            if device["asset_id"] == "asset-bad":
                raise compiler.CompileError("AUTH_NOT_CONFIGURED: asset=asset-bad")
            out.append({
                "asset_id": device["asset_id"], "module_variant_id": "v-if", "auth_alias": "auth_x",
                "interval_seconds": 60, "scrape_timeout_seconds": 30, "collector_id": "collector-local",
            })
        return out

    monkeypatch.setattr(compiler, "build_assignments", fake_build)

    assignments, skipped = compiler.build_assignments_isolated([good, bad], [], [], [], [])

    assert [item["asset_id"] for item in assignments] == ["asset-good"]
    # P1 #38 added device_id for per-device skipped-target alerts.
    assert [{k: v for k, v in item.items() if k != "device_id"} for item in skipped] == [
        {"asset_id": "asset-bad", "hostname": "bad", "error": "AUTH_NOT_CONFIGURED: asset=asset-bad"}
    ]


def test_isolated_build_skips_device_failing_validation(monkeypatch) -> None:
    def fake_build(devices, *_args, **_kwargs):
        return [{
            "asset_id": device["asset_id"], "module_variant_id": "v-if", "auth_alias": "auth_x",
            "interval_seconds": 60,
            "scrape_timeout_seconds": 90 if device["asset_id"] == "asset-slow" else 30,
            "collector_id": "collector-local",
        } for device in devices]

    monkeypatch.setattr(compiler, "build_assignments", fake_build)
    assignments, skipped = compiler.build_assignments_isolated(
        [{"asset_id": "asset-ok"}, {"asset_id": "asset-slow"}], [], [], [], [],
    )
    assert [item["asset_id"] for item in assignments] == ["asset-ok"]
    assert skipped[0]["asset_id"] == "asset-slow"
    assert "TIMEOUT_INVALID" in skipped[0]["error"]


def test_isolated_build_refuses_when_every_device_is_rejected(monkeypatch) -> None:
    def fake_build(devices, *_args, **_kwargs):
        if devices:
            raise compiler.CompileError("AUTH_NOT_CONFIGURED")
        return []

    monkeypatch.setattr(compiler, "build_assignments", fake_build)
    with pytest.raises(compiler.CompileError, match="ALL_DEVICES_REJECTED"):
        compiler.build_assignments_isolated([{"asset_id": "a"}], [], [], [], [])


def test_isolated_build_with_no_devices_returns_empty(monkeypatch) -> None:
    monkeypatch.setattr(compiler, "build_assignments", lambda devices, *_a, **_k: [])
    assert compiler.build_assignments_isolated([], [], [], [], []) == ([], [])


# --------------------------------------------------------------------- #26
@pytest.mark.parametrize(
    "status",
    ["identity_conflict", "rule_ambiguous", "probe_failed", "identification_failed", "unidentified"],
)
def test_chassis_serial_sync_is_skipped_without_confirmed_identity(monkeypatch, status) -> None:
    def must_not_touch_db():
        raise AssertionError("serial sync must not load settings for an unconfirmed identity")

    monkeypatch.setattr(importer, "get_db_connection", must_not_touch_db)
    result = asyncio.run(importer._sync_import_chassis_serials(
        {"device_id": "dev-1"}, {"status": status}, asyncio.Semaphore(1),
    ))
    assert result["serial_sync"]["status"] == "skipped"
    assert result["serial_sync"]["members_count"] == 0
    assert "未读取整机 SN" in result["serial_sync"]["message"]


# --------------------------------------------------------------------- #25
class _Row(dict):
    pass


class _FakeConn:
    def execute(self, *_args, **_kwargs):
        class _Cursor:
            def fetchone(self_inner):
                return _Row(id="dev-1", ip_address="192.0.2.20", vendor="Huawei", platform="huawei_vrp", model="S6730")

            def fetchall(self_inner):
                return []

        return _Cursor()

    def close(self):
        pass

    def rollback(self):
        pass

    def commit(self):
        pass


def _patch_identity_pipeline(monkeypatch, *, rule):
    from services import snmp_collection_policy_service as policy

    writes: list[str] = []
    monkeypatch.setattr(importer, "get_db_connection", lambda: _FakeConn())
    monkeypatch.setattr(policy, "is_snmp_collection_enabled", lambda _row: True)
    monkeypatch.setattr(importer, "_resolve_probe_settings", lambda *_a, **_k: ({"server": "192.0.2.20", "port": 161}, None))

    async def fake_read_identity(_ip, _settings):
        return {"sys_object_id": "1.3.6.1.4.1.9.1.1", "sys_descr": "Cisco IOS", "sys_name": "wrong-box"}

    monkeypatch.setattr(importer, "_read_identity", fake_read_identity)
    monkeypatch.setattr(importer, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(importer, "resolve_rule", lambda _conn, _identity: rule)
    monkeypatch.setattr(importer, "identity_snmp_probe_plan", lambda *_a, **_k: [])
    monkeypatch.setattr(importer, "resolve_snmp_vendor_identity", lambda *_a, **_k: {"status": "unidentified"})

    def record_write(_item, raw_sys_name):
        writes.append(raw_sys_name)
        return {"status": "synced", "hostname": raw_sys_name, "error": ""}

    monkeypatch.setattr(importer, "_sync_hostname_from_sys_name", record_write)
    return writes


def test_hostname_is_not_written_when_vendor_conflicts(monkeypatch) -> None:
    writes = _patch_identity_pipeline(
        monkeypatch, rule={"vendor": "Cisco", "os_key": "ios", "identity_match": {"score": 900}},
    )
    result = asyncio.run(importer._identify_imported_device_core(
        {"device_id": "dev-1", "declared_vendor": "Huawei", "snmp_configured": True},
        asyncio.Semaphore(1),
    ))
    assert result["status"] == "identity_conflict"
    assert writes == []
    assert result["hostname_sync"]["status"] == "skipped"


def test_hostname_is_not_written_when_rules_are_ambiguous(monkeypatch) -> None:
    writes = _patch_identity_pipeline(
        monkeypatch,
        rule={"vendor": "Cisco", "identity_match": {"score": 900, "conflicts": [{"os_key": "ios"}, {"os_key": "iosxe"}]}},
    )
    result = asyncio.run(importer._identify_imported_device_core(
        {"device_id": "dev-1", "declared_vendor": "Cisco", "snmp_configured": True},
        asyncio.Semaphore(1),
    ))
    assert result["status"] == "rule_ambiguous"
    assert writes == []
