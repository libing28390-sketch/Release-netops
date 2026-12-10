from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from services import snmp_hardware_poller_service as poller


@pytest.mark.parametrize(
    ("policy", "expected"),
    [("{}", False), ('{"snmp_optical_power": false}', False), ('{"snmp_optical_power": true}', True)],
)
def test_vrp_optical_power_requires_asset_opt_in(policy, expected):
    from services.collection_plan_service import parse_collection_policy
    from services.snmp_collection_policy_service import is_vrp_hardware_sensor_allowed

    assert poller._vrp_optical_power_enabled({"collection_policy_json": policy}) is expected
    configured = parse_collection_policy(policy).get("snmp_optical_power")
    for component, measurement, allowed in (
        ("optical_power", "optical_power_dbm", expected),
        ("current", "current_amperes", False),
        ("voltage", "voltage_volts", False),
        ("processor", "cpu_usage_percent", True),
        ("power_measurement", "power_watts", True),
    ):
        assert is_vrp_hardware_sensor_allowed(
            {"component_class": component, "measurement_type": measurement},
            platform="huawei_vrp", optical_power=configured,
        ) is allowed


@pytest.mark.parametrize(
    ("category", "wireless_expected"),
    [("switch", False), ("wireless_controller", True)],
)
def test_vrp_hardware_diagnostic_uses_asset_category_for_wireless(monkeypatch, category, wireless_expected):
    from services import librenms_rule_service, librenms_source_policy
    from services import librenms_wireless_rule_service, snmp_hardware_probe_service

    calls = []

    async def read_identity(*args):
        return {"sys_object_id": "1.3.6.1.4.1.2011.2.23.276"}

    async def resolve_rule(**kwargs):
        return {"status": "identified"}, {"os_key": "vrp"}

    async def probe_core(*args, **kwargs):
        return {
            "sensors": [{"component_class": "processor", "quality": "good"}],
            "category_results": [{"component_class": "processor"}],
        }

    async def probe_os(*args, **kwargs):
        return {}

    async def probe_wireless(*args, **kwargs):
        calls.append("wireless")
        return {"category_results": [{"component_class": "wireless_access_point"}]}

    monkeypatch.setattr(librenms_rule_service, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(poller, "_read_system_identity", read_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule_live", resolve_rule)
    monkeypatch.setattr(poller, "_vrp_optical_power_enabled", lambda _device: False)
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_hardware", probe_core)
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_os_hardware", probe_os)
    monkeypatch.setattr(librenms_wireless_rule_service, "probe_librenms_wireless_hardware", probe_wireless)
    monkeypatch.setattr(librenms_source_policy, "is_trusted_hardware_sensor", lambda _sensor: True)

    result = asyncio.run(poller._discover_device(
        device={"device_category": category, "platform": "huawei_vrp"},
        ip="192.0.2.15", community="test-community", port=161, version="2c", persist=False,
    ))

    assert calls == (["wireless"] if wireless_expected else [])
    assert result["sensors"][0]["component_class"] == "processor"


def test_older_hardware_discovery_version_is_refreshed(monkeypatch) -> None:
    now = datetime.now(timezone.utc)
    monkeypatch.setattr(poller, "_latest_discovery", lambda _device_id: {
        "last_status": "success",
        "last_attempt_at": now,
        "discovery_version": "nexora-librenms-rules-hardware-v6",
    })

    assert poller._discovery_due("device-old-hardware-plan", now) is True


def test_wireless_discovery_due_refreshes_known_ap_inventory_every_three_minutes(monkeypatch) -> None:
    now = datetime(2026, 10, 16, 0, 0, tzinfo=timezone.utc)
    latest = {
        "last_status": "success",
        "last_attempt_at": now - timedelta(minutes=2, seconds=59),
        "discovery_version": poller.DISCOVERY_VERSION,
    }
    monkeypatch.setattr(poller, "_latest_wireless_discovery", lambda _device_id: latest)

    assert poller._wireless_discovery_due("wireless-controller", now) is False

    latest["last_attempt_at"] = now - timedelta(minutes=3)
    assert poller._wireless_discovery_due("wireless-controller", now) is True


def test_wireless_not_found_inventory_uses_failed_retry_backoff(monkeypatch) -> None:
    now = datetime(2026, 10, 16, 0, 0, tzinfo=timezone.utc)
    latest = {
        "last_status": "not_found",
        "last_attempt_at": now - timedelta(minutes=14),
        "discovery_version": poller.DISCOVERY_VERSION,
    }
    monkeypatch.setattr(poller, "_latest_wireless_discovery", lambda _device_id: latest)

    assert poller._wireless_discovery_due("non-wireless-device", now) is False

    latest["last_attempt_at"] = now - timedelta(minutes=15)
    assert poller._wireless_discovery_due("non-wireless-device", now) is True


def test_full_discovery_clock_ignores_frequent_ap_snapshot_updates(monkeypatch) -> None:
    class Cursor:
        def fetchone(self):
            return {
                "last_status": "success",
                "last_attempt_at": datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc),
                "discovery_version": poller.DISCOVERY_VERSION,
            }

    class Connection:
        query = ""
        def execute(self, query, params):
            self.query = query
            assert params == ("wireless-controller",)
            return Cursor()
        def close(self):
            pass

    conn = Connection()
    monkeypatch.setattr(poller, "get_db_connection", lambda: conn)

    latest = poller._latest_discovery("wireless-controller")

    assert latest["last_attempt_at"] == datetime(2026, 10, 15, 12, 0, tzinfo=timezone.utc)
    assert "component_class <> 'wireless_access_point'" in conn.query


def test_due_wireless_snapshot_uses_targeted_discovery_path(monkeypatch) -> None:
    from services import vault_service

    calls: list[dict] = []
    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.15", "community": "test-community", "port": 161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: False)
    monkeypatch.setattr(poller, "_wireless_discovery_due", lambda *_args: True)

    async def discover(**kwargs):
        calls.append(kwargs)
        return {"status": "success", "sensor_count": 2}

    monkeypatch.setattr(poller, "_discover_device", discover)

    result = asyncio.run(poller.collect_device_hardware(
        {"id": "device-ap", "ip_address": "192.0.2.15", "platform": "h3c_comware"},
        discovery_only=True,
    ))

    assert result["status"] == "discovered"
    assert calls[0]["wireless_only"] is True
    assert calls[0]["device"]["id"] == "device-ap"


def test_wireless_only_discovery_persists_ap_inventory_without_other_wireless_classes(monkeypatch) -> None:
    from services import librenms_rule_service, librenms_source_policy, librenms_wireless_rule_service, snmp_service

    persisted: list[dict] = []
    monkeypatch.setattr(librenms_rule_service, "ensure_rules_available", lambda: None)

    async def get_system_identity(*_args):
        return "test-system"

    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", get_system_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule", lambda **_kwargs: (
        {"status": "identified", "os_key": "comware"},
        {"id": "h3c-comware", "os_key": "comware", "vendor": "H3C", "platform": "h3c_comware"},
    ))

    async def probe_wireless(*_args, **_kwargs):
        return {
            "sensors": [
                {"component_class": "wireless_access_point", "source_id": "ap-1"},
                {"component_class": "wireless_radio", "source_id": "radio-1"},
            ],
            "category_results": [
                {"component_class": "wireless_access_point", "status": "success", "coverage_complete": True},
                {"component_class": "wireless_radio", "status": "success", "coverage_complete": True},
            ],
        }

    monkeypatch.setattr(librenms_wireless_rule_service, "probe_librenms_wireless_hardware", probe_wireless)
    monkeypatch.setattr(librenms_source_policy, "is_trusted_hardware_sensor", lambda _sensor: True)
    monkeypatch.setattr(poller, "_persist_discovery", lambda **kwargs: persisted.append(kwargs) or {"results": kwargs["category_results"]})

    result = asyncio.run(poller._discover_wireless_device(
        device={"id": "device-ap"},
        ip="192.0.2.16",
        community="test-community",
        port=161,
        version="2c",
    ))

    assert result["status"] == "success"
    assert [sensor["source_id"] for sensor in persisted[0]["sensors"]] == ["ap-1"]
    assert [item["component_class"] for item in persisted[0]["category_results"]] == ["wireless_access_point"]


def test_active_sensor_loading_reuses_trust_checks_by_provenance(monkeypatch) -> None:
    from services import librenms_source_policy

    class Connection:
        def close(self) -> None:
            pass

    def sensor(sensor_key: str, rule_key: str, source_type: str = "librenms_mib_rule") -> dict:
        return {
            "sensor_key": sensor_key,
            "enabled": True,
            "metadata": {
                "collection_version": poller.DISCOVERY_VERSION,
                "source_type": source_type,
                "source_commit": "pinned-commit",
                "source_path": "includes/discovery/sensors.inc.php",
                "rule_key": rule_key,
                "mib_source_files": ["mibs/IF-MIB.mib"],
            },
        }

    rows = [
        sensor("sensor-a", "source-a"),
        sensor("sensor-b", "source-a"),
        sensor("sensor-c", "source-b"),
        sensor("sensor-d", "invalid-source", source_type="untrusted"),
        sensor("sensor-e", "invalid-source", source_type="untrusted"),
        sensor("sensor-disabled", "source-a") | {"enabled": False},
        sensor("sensor-old-version", "source-a") | {
            "metadata": {"collection_version": "old-version"},
        },
    ]
    trust_calls: list[str] = []
    monkeypatch.setattr(poller, "get_db_connection", lambda: Connection())
    monkeypatch.setattr(
        poller,
        "list_hardware_sensors",
        lambda *_args, **_kwargs: rows,
    )

    def is_trusted(row: dict) -> bool:
        trust_calls.append(row["sensor_key"])
        return row["metadata"]["source_type"] == "librenms_mib_rule"

    monkeypatch.setattr(librenms_source_policy, "is_trusted_hardware_sensor", is_trusted)

    active = poller._load_active_sensors("device-1")

    assert [row["sensor_key"] for row in active] == ["sensor-a", "sensor-b", "sensor-c"]
    assert trust_calls == ["sensor-a", "sensor-c", "sensor-d"]


def test_device_sensor_poll_state_uses_current_version_and_sample_cutoff(monkeypatch) -> None:
    class Cursor:
        def fetchone(self):
            return {"has_active": True, "has_due": False}

    class Connection:
        def __init__(self) -> None:
            self.query = ""
            self.params = ()
            self.closed = False

        def execute(self, query, params):
            self.query = query
            self.params = params
            return Cursor()

        def close(self) -> None:
            self.closed = True

    now = datetime(2026, 10, 9, 12, 0, tzinfo=timezone.utc)
    connection = Connection()
    monkeypatch.setattr(poller, "get_db_connection", lambda: connection)
    monkeypatch.setattr(poller, "hardware_sample_interval_seconds", lambda: 60)

    assert poller._device_sensor_poll_state("device-1", now) == (True, False)
    assert "metadata_json->>'collection_version' = ?" in connection.query
    assert "BOOL_OR(last_sample_at IS NULL OR last_sample_at <= ?)" in connection.query
    # Review #7: the current version is passed for the version gate and the
    # two "not yet rediscovered" checks.
    assert connection.params == (
        now - timedelta(seconds=60),
        "device-1",
        poller.DISCOVERY_VERSION,
        poller.DISCOVERY_VERSION,
        poller.DISCOVERY_VERSION,
    )
    assert connection.closed is True


def test_collect_device_hardware_runs_due_discovery_and_sample(monkeypatch) -> None:
    from services import snmp_hardware_probe_service, vault_service

    discovery_calls: list[dict] = []
    sample_calls: list[tuple] = []
    sensor = {
        "sensor_key": "cpu-0",
        "last_sample_at": datetime.now(timezone.utc) - timedelta(minutes=10),
        "enabled": True,
    }

    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.10", "community": "test-community", "port": 1161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: True)

    async def discover(**kwargs):
        discovery_calls.append(kwargs)
        return {"status": "success", "sensor_count": 1}

    monkeypatch.setattr(poller, "_discover_device", discover)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [sensor])

    async def sample(*args):
        sample_calls.append(args)
        return {"good": 1, "missing": 0, "invalid": 0, "unsupported_mapping": 0}

    monkeypatch.setattr(snmp_hardware_probe_service, "poll_hardware_inventory", sample)

    result = asyncio.run(poller.collect_device_hardware({
        "id": "device-1", "ip_address": "192.0.2.10", "platform": "h3c_comware",
    }))

    assert result["status"] == "success"
    assert discovery_calls[0]["device"]["id"] == "device-1"
    assert discovery_calls[0]["version"] == "2c"
    assert discovery_calls[0]["port"] == 1161
    assert sample_calls[0] == (
        "192.0.2.10", "test-community", 1161, "2c", [sensor],
    )


def test_server_assets_are_skipped_before_snmp_credentials_are_read(monkeypatch) -> None:
    from services import vault_service

    monkeypatch.setattr(
        vault_service,
        "resolve_collector_credentials",
        lambda _device: (_ for _ in ()).throw(AssertionError("server credentials must not be loaded")),
    )

    result = asyncio.run(poller.collect_device_hardware({
        "id": "server-1", "asset_type": "server", "ip_address": "192.0.2.11",
    }))

    assert result == {"status": "skipped"}


def test_scheduled_discovery_fails_closed_on_tied_librenms_rules(monkeypatch) -> None:
    from services import librenms_rule_service, librenms_source_policy, snmp_discovery_service

    class Connection:
        def close(self) -> None:
            pass

    rule = {
        "id": "comware-a",
        "os_key": "comware-a",
        "identity_match": {"conflicts": [{"os_key": "comware-b", "score": 100}]},
    }
    monkeypatch.setattr(poller, "get_db_connection", lambda: Connection())
    monkeypatch.setattr(
        snmp_discovery_service,
        "resolve_snmp_vendor_identity",
        lambda *_args, **_kwargs: {"status": "identified", "vendor": "H3C"},
    )
    monkeypatch.setattr(librenms_rule_service, "resolve_rule", lambda *_args, **_kwargs: rule)
    monkeypatch.setattr(librenms_source_policy, "verify_bundled_rule", lambda _rule: True)

    identity, selected_rule = poller._resolve_identity_and_rule(
        device={"id": "device-tied", "vendor": "H3C", "platform": "h3c_comware"},
        sys_object_id="1.3.6.1.4.1.25506",
        sys_descr="H3C Comware",
        sys_name="switch-01",
    )

    assert selected_rule is None
    assert identity["status"] == "ambiguous"
    assert identity["reason_code"] == "ambiguous_librenms_rule"


def test_failed_discovery_is_persisted_and_uses_retry_backoff(monkeypatch) -> None:
    from services import vault_service

    observed: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc)
    discovery_due = poller._discovery_due

    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.12", "community": "test-community", "port": 161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: True)

    async def fail_discovery(**_kwargs):
        raise TimeoutError("SNMP timeout")

    monkeypatch.setattr(poller, "_discover_device", fail_discovery)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [])
    monkeypatch.setattr(poller, "_persist_discovery", lambda **kwargs: observed.append(kwargs) or {})

    result = asyncio.run(poller.collect_device_hardware({
        "id": "device-2", "ip_address": "192.0.2.12", "platform": "h3c_comware",
    }))

    assert result["status"] == "failed"
    assert result["discovery"]["failure_persisted"] is True
    assert observed[0]["category_results"][0]["status"] == "failed"
    assert observed[0]["category_results"][0]["reason_code"] == "snmp_discovery_error"

    monkeypatch.setattr(poller, "_latest_discovery", lambda _device_id: {
        "last_status": "failed",
        "last_attempt_at": now - timedelta(minutes=5),
        "discovery_version": poller.DISCOVERY_VERSION,
    })
    assert discovery_due("device-2", now) is False
    monkeypatch.setattr(poller, "_latest_discovery", lambda _device_id: {
        "last_status": "failed",
        "last_attempt_at": now - timedelta(minutes=16),
        "discovery_version": poller.DISCOVERY_VERSION,
    })
    assert discovery_due("device-2", now) is True


def test_rule_probe_exception_is_persisted(monkeypatch) -> None:
    from services import (
        librenms_rule_service,
        librenms_wireless_rule_service,
        snmp_hardware_probe_service,
        snmp_service,
    )

    persisted: list[dict[str, Any]] = []
    identity_values = {
        snmp_service.SYS_NAME: "AC_11",
        snmp_service.SYS_DESCR: "H3C Comware wireless controller",
        snmp_service.SYS_OBJECT_ID: "1.3.6.1.4.1.25506.1.1",
    }

    async def get_identity(_ip, _community, oid, _port, _version):
        return identity_values[oid]

    async def fail_rule_probe(*_args, **_kwargs):
        raise RuntimeError("pinned rule probe failure")

    async def no_os_probe(*_args, **_kwargs):
        return {"sensors": [], "category_results": []}

    async def no_wireless_probe(*_args, **_kwargs):
        return {"sensors": [], "category_results": []}

    monkeypatch.setattr(librenms_rule_service, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", get_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule", lambda **_kwargs: (
        {"vendor": "H3C", "model": "H3C WX5540H", "role": "network_device"},
        {
            "id": "h3c-comware",
            "vendor": "H3C",
            "os_key": "comware",
            "source_path": "resources/definitions/os_discovery/comware.yaml",
        },
    ))
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_hardware", fail_rule_probe)
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_os_hardware", no_os_probe)
    monkeypatch.setattr(librenms_wireless_rule_service, "probe_librenms_wireless_hardware", no_wireless_probe)
    monkeypatch.setattr(poller, "_persist_discovery", lambda **kwargs: (
        persisted.append(kwargs) or {"results": kwargs["category_results"]}
    ))

    result = asyncio.run(poller._discover_device(
        device={"id": "device-3"},
        ip="192.0.2.13",
        community="test-community",
        port=161,
        version="2c",
    ))

    assert result["status"] == "failed"
    assert any(
        item["component_class"] == "rule_hardware"
        and item["status"] == "failed"
        and item["reason_code"] == "rule_hardware_probe_error"
        for item in persisted[0]["category_results"]
    )


@pytest.mark.parametrize("yaml_cpu_good", [False, True])
def test_vrp_discovery_runs_pinned_os_hardware_probe(monkeypatch, yaml_cpu_good) -> None:
    from services import (
        librenms_rule_service,
        librenms_wireless_rule_service,
        snmp_hardware_probe_service,
        snmp_service,
    )

    identity_values = {
        snmp_service.SYS_NAME: "Huawei-CE",
        snmp_service.SYS_DESCR: "Huawei Versatile Routing Platform Software",
        snmp_service.SYS_OBJECT_ID: "1.3.6.1.4.1.2011.2.239",
    }
    os_probe_calls: list[dict[str, Any]] = []

    async def get_identity(_ip, _community, oid, _port, _version):
        return identity_values[oid]

    async def yaml_hardware(*_args, **_kwargs):
        return {
            "sensors": (
                [{"component_class": "processor", "quality": "good", "metadata": {"index_suffix": "16842753"}}]
                if yaml_cpu_good
                else []
            ),
            "category_results": [],
        }

    async def os_hardware(*_args, **kwargs):
        os_probe_calls.append(kwargs)
        return {
            "sensors": [],
            "category_results": [{
                "source_type": "librenms_os_rule",
                "component_class": "memory_pool",
                "status": "success",
                "coverage_complete": True,
            }],
        }

    async def no_wireless(*_args, **_kwargs):
        return {"sensors": [], "category_results": []}

    monkeypatch.setattr(librenms_rule_service, "ensure_rules_available", lambda: None)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", get_identity)
    monkeypatch.setattr(poller, "_resolve_identity_and_rule", lambda **_kwargs: (
        {"vendor": "Huawei", "model": "CE12800", "role": "network_device"},
        {"id": "huawei-vrp", "vendor": "Huawei", "os_key": "vrp"},
    ))
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_hardware", yaml_hardware)
    monkeypatch.setattr(snmp_hardware_probe_service, "probe_librenms_os_hardware", os_hardware)
    monkeypatch.setattr(librenms_wireless_rule_service, "probe_librenms_wireless_hardware", no_wireless)
    persisted: list[dict[str, Any]] = []
    monkeypatch.setattr(poller, "_persist_discovery", lambda **kwargs: (
        persisted.append(kwargs) or {"results": kwargs["category_results"]}
    ))

    result = asyncio.run(poller._discover_device(
        device={"id": "device-huawei-vrp"},
        ip="192.0.2.82",
        community="test-only-community",
        port=161,
        version="2c",
    ))

    assert result["status"] == "no_sensors"
    assert len(os_probe_calls) == 1
    assert os_probe_calls[0]["rule"]["os_key"] == "vrp"
    assert os_probe_calls[0]["vrp_cpu_fallback"] is True
    assert os_probe_calls[0]["existing_processor_suffixes"] == ({"16842753"} if yaml_cpu_good else set())
    assert persisted[0]["category_results"][0]["component_class"] == "memory_pool"


def test_collect_device_hardware_uses_bound_snmpv3_profile_without_community(monkeypatch) -> None:
    from services import snmp_hardware_probe_service, vault_service

    profile = {
        "version": "3",
        "server": "192.0.2.30",
        "port": 1161,
        "community": "",
        "username": "poller-user",
        "security_level": "authPriv",
        "auth_protocol": "SHA",
        "auth_password": "test-auth-key",
        "priv_protocol": "AES",
        "priv_password": "test-privacy-key",
        "context_name": "",
        "configured": True,
        "configuration_error": "",
    }
    discovery_calls: list[dict[str, Any]] = []
    sample_calls: list[tuple] = []
    sensor = {
        "sensor_key": "cpu-0",
        "last_sample_at": datetime.now(timezone.utc) - timedelta(minutes=10),
        "enabled": True,
    }

    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {"snmp": profile})
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: True)

    async def discover(**kwargs):
        discovery_calls.append(kwargs)
        return {"status": "success", "sensor_count": 1}

    monkeypatch.setattr(poller, "_discover_device", discover)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [sensor])

    async def sample(*args):
        sample_calls.append(args)
        return {"good": 1, "missing": 0, "invalid": 0, "unsupported_mapping": 0}

    monkeypatch.setattr(snmp_hardware_probe_service, "poll_hardware_inventory", sample)

    result = asyncio.run(poller.collect_device_hardware({
        "id": "device-v3", "ip_address": "192.0.2.30", "platform": "h3c_comware",
    }))

    assert result["status"] == "success"
    assert discovery_calls[0]["version"] == "3"
    assert discovery_calls[0]["community"] is profile
    assert sample_calls[0] == ("192.0.2.30", profile, 1161, "3", [sensor])
    assert "auth_password" not in result and "priv_password" not in result


def test_discovery_only_run_never_samples_hardware(monkeypatch) -> None:
    from services import snmp_hardware_probe_service, vault_service

    discoveries: list[dict] = []
    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.40", "community": "test-community", "port": 161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: True)

    async def discover(**kwargs):
        discoveries.append(kwargs)
        return {"status": "success", "sensor_count": 1}

    async def unexpected_sample(*_args, **_kwargs):
        raise AssertionError("discovery loop must not sample")

    monkeypatch.setattr(poller, "_discover_device", discover)
    monkeypatch.setattr(snmp_hardware_probe_service, "poll_hardware_inventory", unexpected_sample)

    result = asyncio.run(poller.collect_device_hardware(
        {"id": "device-discovery", "ip_address": "192.0.2.40", "platform": "comware"},
        discovery_only=True,
    ))

    assert result["status"] == "discovered"
    assert discoveries and discoveries[0]["device"]["id"] == "device-discovery"


def test_poll_only_run_skips_discovery_and_samples_due_inventory(monkeypatch) -> None:
    from services import snmp_hardware_probe_service, vault_service

    sensor = {
        "sensor_key": "cpu-0",
        "last_sample_at": datetime.now(timezone.utc) - timedelta(minutes=2),
        "enabled": True,
    }
    sample_calls: list[tuple] = []
    monkeypatch.setattr(poller, "_device_sensor_poll_state", lambda *_args: (True, True))
    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.41", "community": "test-community", "port": 161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discover_device", lambda **_kwargs: (_ for _ in ()).throw(
        AssertionError("poll loop must not discover")
    ))
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [sensor])

    async def sample(*args):
        sample_calls.append(args)
        return {"good": 1, "missing": 0, "invalid": 0, "unsupported_mapping": 0}

    monkeypatch.setattr(snmp_hardware_probe_service, "poll_hardware_inventory", sample)

    result = asyncio.run(poller.collect_device_hardware(
        {"id": "device-sample", "ip_address": "192.0.2.41", "platform": "comware"},
        poll_only=True,
    ))

    assert result["status"] == "success"
    assert len(sample_calls) == 1
    assert sample_calls[0][-1] == [sensor]


def test_poll_only_run_skips_sensor_decode_and_credentials_until_due(monkeypatch) -> None:
    from services import vault_service

    monkeypatch.setattr(poller, "_device_sensor_poll_state", lambda *_args: (True, False))
    monkeypatch.setattr(
        vault_service,
        "resolve_collector_credentials",
        lambda _device: (_ for _ in ()).throw(AssertionError("credentials should not be resolved before poll due")),
    )
    monkeypatch.setattr(
        poller,
        "_load_active_sensors",
        lambda _device_id: (_ for _ in ()).throw(AssertionError("sensor JSON should not be loaded before poll due")),
    )

    result = asyncio.run(poller.collect_device_hardware(
        {"id": "device-not-due", "ip_address": "192.0.2.42", "platform": "comware"},
        poll_only=True,
    ))

    assert result == {
        "status": "idle",
        "discovery": None,
        "sample": {"good": 0, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 0},
    }


def test_staleness_threshold_covers_three_configured_poll_intervals(monkeypatch) -> None:
    monkeypatch.setenv("SNMP_HARDWARE_SAMPLE_INTERVAL_SECONDS", "60")
    monkeypatch.delenv("SNMP_HARDWARE_STALE_SECONDS", raising=False)

    assert poller.hardware_stale_after_seconds({"metadata": {"poll_interval_seconds": 300}}) == 900


def test_snapshot_only_inventory_metrics_stay_fresh_until_next_discovery(monkeypatch) -> None:
    monkeypatch.setenv("SNMP_HARDWARE_SAMPLE_INTERVAL_SECONDS", "60")
    monkeypatch.setenv("SNMP_HARDWARE_STALE_SECONDS", "180")

    threshold = poller.hardware_stale_after_seconds({
        "metadata": {"poll_plan": {"kind": "snapshot_only"}},
    })

    assert threshold == poller.DISCOVERY_INTERVAL_SECONDS + poller.PARTIAL_DISCOVERY_RETRY_SECONDS


@pytest.mark.parametrize(
    ("sample_result", "expected_status"),
    [
        ({"good": 0, "missing": 1, "invalid": 0, "unsupported_mapping": 0}, "no_data"),
        ({"good": 1, "missing": 1, "invalid": 0, "unsupported_mapping": 0}, "partial"),
        ({"good": 0, "missing": 0, "invalid": 0, "unsupported_mapping": 0, "failed": 1}, "failed"),
    ],
)
def test_hardware_collection_status_reflects_sample_quality_counts(monkeypatch, sample_result, expected_status) -> None:
    from services import snmp_hardware_probe_service, vault_service

    sensor = {
        "sensor_key": "cpu-0",
        "last_sample_at": datetime.now(timezone.utc) - timedelta(minutes=10),
        "enabled": True,
        "metadata": {"poll_plan": {"kind": "direct", "oid": "1.3.6.1.4.1.9.1"}},
    }
    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {
        "snmp": {"server": "192.0.2.51", "community": "test-community", "port": 161, "version": "2c"},
    })
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: False)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [sensor])

    async def sample(*_args):
        return sample_result

    monkeypatch.setattr(snmp_hardware_probe_service, "poll_hardware_inventory", sample)

    result = asyncio.run(poller.collect_device_hardware({
        "id": "device-quality", "ip_address": "192.0.2.51", "platform": "comware",
    }))

    assert result["status"] == expected_status
    for key, value in sample_result.items():
        assert result["sample"][key] == value
    assert result["sample"]["failed"] == sample_result.get("failed", 0)


def test_poll_due_ignores_snapshot_only_sensors(monkeypatch) -> None:
    monkeypatch.setenv("SNMP_HARDWARE_SAMPLE_INTERVAL_SECONDS", "60")
    old_sample = datetime.now(timezone.utc) - timedelta(hours=2)

    assert poller._poll_due([{
        "sensor_key": "ap-state-1",
        "enabled": True,
        "last_sample_at": old_sample,
        "metadata": {"poll_plan": {"kind": "snapshot_only"}},
    }], datetime.now(timezone.utc)) is False


def test_device_sensor_poll_state_excludes_snapshot_only_inventory(monkeypatch) -> None:
    class Cursor:
        def __init__(self, query: str) -> None:
            self.query = query

        def fetchone(self):
            if "snapshot_only" in self.query.casefold():
                return {"has_active": False, "has_due": False}
            return {"has_active": True, "has_due": True}

    class Connection:
        query = ""

        def execute(self, query, params):
            self.query = query
            # Review #7: the version gate also accepts a previous version until
            # the device is rediscovered, so the current version is passed 3x.
            assert len(params) == 5
            assert params[1:] == ("device-ap",) + (poller.DISCOVERY_VERSION,) * 3
            return Cursor(query)

        def close(self):
            pass

    connection = Connection()
    monkeypatch.setattr(poller, "get_db_connection", lambda: connection)

    has_active, has_due = poller._device_sensor_poll_state("device-ap", datetime.now(timezone.utc))

    assert (has_active, has_due) == (False, False)


@pytest.mark.parametrize("entrypoint", ["poller", "diagnostic"])
@pytest.mark.parametrize(
    ("username", "expected_reason"),
    [("poller-user", ""), ("", "username_missing")],
)
def test_snmpv3_fallback_uses_shared_credential_validation(monkeypatch, entrypoint, username, expected_reason) -> None:
    from services import vault_service

    profile = {
        "version": "3",
        "server": "192.0.2.52",
        "port": 1161,
        "community": "",
        "username": username,
        "security_level": "authPriv",
        "auth_protocol": "SHA-256",
        "auth_password": "test-auth-secret",
        "priv_protocol": "AES",
        "priv_password": "test-privacy-secret",
        "context_name": "tenant-a",
    }
    discovery_calls: list[dict[str, Any]] = []
    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _device: {"snmp": profile})
    monkeypatch.setattr(poller, "_discovery_due", lambda *_args: True)

    async def discover(**kwargs):
        discovery_calls.append(kwargs)
        return {"status": "success", "sensor_count": 1}

    monkeypatch.setattr(poller, "_discover_device", discover)
    monkeypatch.setattr(poller, "_load_active_sensors", lambda _device_id: [])

    device = {"id": "device-v3-fallback", "ip_address": "192.0.2.52", "platform": "comware"}
    if entrypoint == "poller":
        result = asyncio.run(poller.collect_device_hardware(device))
    else:
        result = asyncio.run(poller.inspect_librenms_hardware_rules(device))

    if expected_reason:
        assert result["status"] == ("failed" if entrypoint == "poller" else "invalid_credentials")
        assert result["reason_code"] == expected_reason
        assert discovery_calls == []
    else:
        assert len(discovery_calls) == 1
        assert discovery_calls[0]["version"] == "3"
        assert discovery_calls[0]["community"] is profile
