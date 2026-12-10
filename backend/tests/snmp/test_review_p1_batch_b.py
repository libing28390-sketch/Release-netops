"""Regression tests for review P1 batch B (#7 #8 #30 #31)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import database
from services import snmp_hardware_inventory_service as inventory
from services.snmp_hardware_inventory_service import (
    collection_version_predicate,
    device_has_current_discovery,
    list_hardware_capabilities,
    list_hardware_sensors,
    record_sensor_samples_batch,
    upsert_discovery_run,
)

DEVICE = "p1b-hardware-device"


def _seed_device(conn, device_id: str = DEVICE) -> None:
    conn.execute(
        "INSERT INTO devices (id, hostname, tenant_id, asset_id) VALUES (?, ?, ?, ?) ON CONFLICT (id) DO NOTHING",
        (device_id, "p1b-edge", "tenant-default", "asset-p1b"),
    )
    conn.commit()


def _category(source_type="entity_sensor", component_class="temperature", *, status="success", complete=True):
    return {
        "source_type": source_type, "component_class": component_class, "status": status,
        "coverage_complete": complete, "reason_code": "", "reason": "",
    }


def _sensor(sensor_index: int = 2, **overrides):
    data = {
        "source_type": "entity_sensor", "source_id": "ENTITY-SENSOR-MIB",
        "component_class": "temperature", "measurement_type": "temperature_celsius",
        "index": {"entPhysicalIndex": 9, "sensorIndex": sensor_index},
        "index_labels": {"entPhysicalIndex": "9", "sensorIndex": str(sensor_index)},
        "oid": f"1.3.6.1.4.1.999.1.4.1.1.{sensor_index}", "unit": "celsius", "scale": 0.1, "offset": 0,
        "states": {}, "thresholds": {"high": 80}, "metadata": {"source": "fixture"},
        "sensor_name": f"Board inlet {sensor_index}", "entity_name": "Line card 1", "group_name": "chassis",
    }
    data.update(overrides)
    return data


# ── #8 first complete miss keeps sampling ─────────────────────────────────

def test_p1b_8_first_miss_keeps_sampling_and_good_sample_restores_active(isolated_db) -> None:
    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        t0 = datetime(2026, 12, 9, 6, 0, tzinfo=timezone.utc)
        upsert_discovery_run(conn, DEVICE, "run-1", "rules", [_sensor()], [_category()], t0)
        conn.commit()
        upsert_discovery_run(conn, DEVICE, "run-2", "rules", [], [_category()], t0 + timedelta(minutes=5))
        conn.commit()
        row = list_hardware_sensors(conn, DEVICE)[0]
        assert row["lifecycle_status"] == "pending_retirement"
        assert row["enabled"] is True  # still sampled
        assert row["missing_success_count"] == 1

        updated = record_sensor_samples_batch(conn, [{
            "device_id": DEVICE, "sensor_key": row["sensor_key"], "value": 41.0, "raw_value": "410",
            "quality": "good", "observed_at": t0 + timedelta(minutes=6),
        }])
        conn.commit()
        assert updated == 1
        row = list_hardware_sensors(conn, DEVICE)[0]
        assert row["lifecycle_status"] == "active"
        assert row["missing_success_count"] == 0

        upsert_discovery_run(conn, DEVICE, "run-3", "rules", [], [_category()], t0 + timedelta(minutes=10))
        upsert_discovery_run(conn, DEVICE, "run-4", "rules", [], [_category()], t0 + timedelta(minutes=15))
        conn.commit()
        row = list_hardware_sensors(conn, DEVICE)[0]
        assert row["lifecycle_status"] == "retired"
        assert row["enabled"] is False
    finally:
        conn.close()


# ── #30 per-scope validation ──────────────────────────────────────────────

def test_p1b_30_invalid_entries_are_dropped_not_rolled_back(isolated_db) -> None:
    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        t0 = datetime(2026, 12, 9, 7, 0, tzinfo=timezone.utc)
        good = _sensor(2)
        duplicate = _sensor(2, sensor_name="duplicate alias")
        orphan = _sensor(3, component_class="fan", measurement_type="component_state")
        in_failed_scope = _sensor(4, source_type="vendor_adapter")
        outcome = upsert_discovery_run(
            conn, DEVICE, "run-30", "rules",
            [good, duplicate, orphan, in_failed_scope],
            [
                _category(),
                _category(),  # duplicate scope
                _category("vendor_adapter", "temperature", status="failed", complete=False),
                {"source_type": "entity_sensor", "component_class": "psu", "status": "bogus"},
            ],
            t0,
        )
        conn.commit()

        rows = list_hardware_sensors(conn, DEVICE)
        assert len(rows) == 1 and rows[0]["sensor_name"] == "Board inlet 2"
        reasons = [item["reason"] for item in outcome["rejected"]]
        assert any("duplicate source/category" in r for r in reasons)
        assert any("duplicate sensor identity" in r for r in reasons)
        assert any("no matching category_results" in r for r in reasons)
        assert any("cannot contain sensors" in r for r in reasons)
        assert any("unsupported discovery status" in r for r in reasons)
        assert {r["source_type"] for r in outcome["accepted_scopes"]} == {"entity_sensor", "vendor_adapter"}
    finally:
        conn.close()


def test_p1b_30_unparseable_sensor_downgrades_scope_and_skips_retirement(isolated_db) -> None:
    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        t0 = datetime(2026, 12, 9, 8, 0, tzinfo=timezone.utc)
        upsert_discovery_run(conn, DEVICE, "run-a", "rules", [_sensor(2), _sensor(5)], [_category()], t0)
        conn.commit()
        broken = _sensor(5, measurement_type="")  # missing required field
        outcome = upsert_discovery_run(
            conn, DEVICE, "run-b", "rules", [_sensor(2), broken], [_category()], t0 + timedelta(minutes=5),
        )
        conn.commit()

        assert outcome["results"][0]["status"] == "partial"
        assert outcome["results"][0]["coverage_complete"] is False
        assert len(outcome["rejected"]) == 1
        by_name = {row["sensor_name"]: row for row in list_hardware_sensors(conn, DEVICE)}
        assert by_name["Board inlet 5"]["lifecycle_status"] == "active"
        assert by_name["Board inlet 5"]["missing_success_count"] == 0
        capability = list_hardware_capabilities(conn, DEVICE)[0]
        assert capability["last_status"] == "partial"
    finally:
        conn.close()


# ── #31 lock order and timeouts ───────────────────────────────────────────

class _Recorder:
    def __init__(self, connection) -> None:
        self.connection = connection
        self.statements: list[str] = []

    def execute(self, statement, params=None):
        self.statements.append(" ".join(str(statement).split()))
        return self.connection.execute(statement, params)

    def __getattr__(self, name):
        return getattr(self.connection, name)


def test_p1b_31_discovery_does_not_lock_device_row_exclusively(isolated_db) -> None:
    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        recorder = _Recorder(conn)
        upsert_discovery_run(recorder, DEVICE, "run-31", "rules", [_sensor(2)], [_category()],
                             datetime(2026, 12, 9, 9, 0, tzinfo=timezone.utc))
        conn.commit()
        sql = recorder.statements
        assert any("lock_timeout" in s for s in sql) and any("statement_timeout" in s for s in sql)
        assert any("pg_advisory_xact_lock" in s for s in sql)
        device_lock = next(s for s in sql if "FROM devices WHERE id = ?" in s)
        assert "FOR KEY SHARE" in device_lock and "FOR UPDATE" not in device_lock
        prelock = next(s for s in sql if "SELECT sensor_key FROM snmp_hardware_sensors WHERE device_id = ?" in s)
        assert "ORDER BY sensor_key FOR UPDATE" in prelock
        assert sql.index(prelock) < next(i for i, s in enumerate(sql) if "INSERT INTO snmp_hardware_sensors" in s)
    finally:
        conn.close()


def test_p1b_31_device_status_update_is_not_blocked_by_discovery(isolated_db) -> None:
    holder = database.get_db_connection()
    other = database.get_db_connection()
    try:
        _seed_device(holder)
        upsert_discovery_run(holder, DEVICE, "run-hold", "rules", [_sensor(2)], [_category()],
                             datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc))
        # Discovery transaction still open: a status write must not wait on it.
        other.execute("SET LOCAL lock_timeout = '1s'")
        other.execute("UPDATE devices SET status = 'online' WHERE id = ?", (DEVICE,))
        other.commit()
        holder.commit()
    finally:
        holder.close()
        other.close()


def test_p1b_31_sample_batch_prelocks_rows_in_key_order(isolated_db) -> None:
    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        t0 = datetime(2026, 12, 9, 11, 0, tzinfo=timezone.utc)
        upsert_discovery_run(conn, DEVICE, "run-s", "rules", [_sensor(i) for i in (2, 3, 4)], [_category()], t0)
        conn.commit()
        keys = sorted(row["sensor_key"] for row in list_hardware_sensors(conn, DEVICE))
        recorder = _Recorder(conn)
        updated = record_sensor_samples_batch(recorder, [
            {"device_id": DEVICE, "sensor_key": key, "value": 1.0, "raw_value": "10",
             "quality": "good", "observed_at": t0 + timedelta(minutes=1)}
            for key in reversed(keys)
        ])
        conn.commit()
        assert updated == 3
        sql = recorder.statements
        lock_i = next(i for i, s in enumerate(sql) if "ORDER BY device_id, sensor_key FOR UPDATE" in s)
        update_i = next(i for i, s in enumerate(sql) if "UPDATE snmp_hardware_sensors AS sensor" in s)
        assert lock_i < update_i
        assert any("lock_timeout" in s for s in sql[:lock_i])
    finally:
        conn.close()


# ── #7 previous version stays usable until rediscovered ──────────────────

def test_p1b_7_predicate_requires_alias() -> None:
    import pytest

    with pytest.raises(ValueError):
        collection_version_predicate("")
    assert "s.metadata_json" in collection_version_predicate("s")


def test_p1b_7_previous_version_sensors_kept_until_current_discovery(isolated_db) -> None:
    from services.snmp_hardware_inventory_service import list_hardware_metric_rows

    conn = database.get_db_connection()
    try:
        _seed_device(conn)
        t0 = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
        old = _sensor(2, metadata={"collection_version": "hw-v1"})
        upsert_discovery_run(conn, DEVICE, "run-v1", "rules", [old], [_category()], t0, discovery_version="hw-v1")
        conn.execute("UPDATE snmp_hardware_sensors SET data_origin = 'legacy_snmp' WHERE device_id = ?", (DEVICE,))
        conn.commit()

        assert not device_has_current_discovery(conn, DEVICE, "hw-v2")
        rows = [r for r in list_hardware_metric_rows(conn, collection_version="hw-v2") if r["device_id"] == DEVICE]
        assert len(rows) == 1  # still exported during the upgrade window

        upsert_discovery_run(conn, DEVICE, "run-v2", "rules", [], [_category("entity_sensor", "fan")],
                             t0 + timedelta(minutes=1), discovery_version="hw-v2")
        conn.commit()
        assert device_has_current_discovery(conn, DEVICE, "hw-v2")
        rows = [r for r in list_hardware_metric_rows(conn, collection_version="hw-v2") if r["device_id"] == DEVICE]
        assert rows == []
    finally:
        conn.close()


def test_p1b_7_status_summary_accepts_previous_version_only_when_asked() -> None:
    from services.snmp_hardware_poller_service import DISCOVERY_VERSION
    from services import snmp_hardware_status_service as status

    now = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
    sensor = {
        "component_class": "processor", "measurement_type": "cpu_usage_percent",
        "enabled": True, "lifecycle_status": "active", "discovery_status": "present",
        "last_quality": "good", "last_value": 91.0, "last_success": now,
        "metadata": {"collection_version": "previous-" + DISCOVERY_VERSION},
        "source_type": "standard_mib_fallback",
    }
    import services.librenms_source_policy as policy

    original = policy.is_trusted_hardware_sensor
    policy.is_trusted_hardware_sensor = lambda _sensor: True
    try:
        strict = status.summarize_hardware_component_statuses([sensor], now=now, include_metrics=True)
        lenient = status.summarize_hardware_component_statuses(
            [sensor], now=now, include_metrics=True, accept_previous_versions=True,
        )
    finally:
        policy.is_trusted_hardware_sensor = original
    assert strict.get("cpu_usage_max") is None
    assert lenient.get("cpu_usage_max") == 91.0
