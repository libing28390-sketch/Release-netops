from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from services import snmp_counter_service


class _ConnectionProxy:
    def __init__(self, connection):
        self._connection = connection

    def execute(self, statement, params=()):
        return self._connection.execute(statement, params)

    def commit(self):
        return self._connection.commit()

    def rollback(self):
        return self._connection.rollback()

    def close(self):
        return None


class _SignalingConnectionProxy(_ConnectionProxy):
    def __init__(self, connection, statement_started: Event, execution_errors: list[Exception]):
        super().__init__(connection)
        self._statement_started = statement_started
        self._execution_errors = execution_errors

    def execute(self, statement, params=()):
        normalized = " ".join(str(statement).lower().split())
        if normalized.startswith("insert into snmp_") and "counter_samples" in normalized:
            self._statement_started.set()
        try:
            return super().execute(statement, params)
        except Exception as exc:
            self._execution_errors.append(exc)
            raise

    def close(self):
        self._connection.close()


def test_model_counter_postgres_baseline_only_advances_for_newer_sample(isolated_db, monkeypatch) -> None:
    connection = isolated_db["module"].get_db_connection()
    try:
        connection.execute(
            """
            CREATE TEMP TABLE snmp_metric_counter_samples (
                device_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                metric_name TEXT NOT NULL,
                oid TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                counter_bits INTEGER NOT NULL,
                values_json TEXT NOT NULL,
                sampled_at TEXT NOT NULL,
                device_uptime_cs BIGINT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (device_id, profile_id, metric_name)
            )
            """
        )
        monkeypatch.setattr(
            snmp_counter_service,
            "get_db_connection",
            lambda: _ConnectionProxy(connection),
        )
        older = "2026-01-01T00:00:00+00:00"
        newer = "2026-01-01T00:01:00+00:00"
        exact_value = (1 << 53) + 1

        snmp_counter_service.save_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            metric_name="ifHCInOctets",
            oid="1.3.6.1.2.1.31.1.1.1.6",
            config_hash="config-1",
            counter_bits=64,
            values={"1": exact_value},
            sampled_at=newer,
        )
        snmp_counter_service.save_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            metric_name="ifHCInOctets",
            oid="1.3.6.1.2.1.31.1.1.1.6",
            config_hash="config-old",
            counter_bits=64,
            values={"1": 100},
            sampled_at=older,
        )
        snmp_counter_service.save_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            metric_name="ifHCInOctets",
            oid="1.3.6.1.2.1.31.1.1.1.6",
            config_hash="duplicate-run",
            counter_bits=64,
            values={"1": 200},
            sampled_at=newer,
        )

        row = connection.execute(
            "SELECT values_json, sampled_at FROM snmp_metric_counter_samples"
        ).fetchone()
        assert json.loads(row["values_json"]) == {"1": exact_value}
        assert row["sampled_at"] == newer
    finally:
        connection.close()


def test_interface_counter_postgres_baseline_only_advances_for_newer_sample(isolated_db) -> None:
    connection = isolated_db["module"].get_db_connection()
    try:
        connection.execute(
            """
            CREATE TEMP TABLE snmp_interface_counter_samples (
                device_id TEXT NOT NULL,
                profile_id TEXT NOT NULL,
                config_hash TEXT NOT NULL,
                values_json TEXT NOT NULL,
                sampled_at TEXT NOT NULL,
                device_uptime_cs BIGINT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (device_id, profile_id)
            )
            """
        )
        newer = "2026-01-01T00:01:00+00:00"
        snmp_counter_service.save_interface_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            config_hash="config-1",
            values={"1": {"in_octets": (1 << 64) - 1}},
            sampled_at=newer,
            connection=connection,
        )
        snmp_counter_service.save_interface_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            config_hash="config-old",
            values={"1": {"in_octets": 50}},
            sampled_at="2026-01-01T00:00:00+00:00",
            connection=connection,
        )
        snmp_counter_service.save_interface_counter_sample(
            device_id="device-1",
            profile_id="profile-1",
            config_hash="duplicate-run",
            values={"1": {"in_octets": 100}},
            sampled_at=newer,
            connection=connection,
        )

        row = connection.execute(
            "SELECT values_json, sampled_at FROM snmp_interface_counter_samples"
        ).fetchone()
        assert json.loads(row["values_json"]) == {"1": {"in_octets": (1 << 64) - 1}}
        assert row["sampled_at"] == newer
    finally:
        connection.close()


@pytest.mark.parametrize("baseline_kind", ["model", "interface"])
def test_concurrent_stale_writer_cannot_replace_newer_postgres_baseline(
    isolated_db, monkeypatch, baseline_kind: str
) -> None:
    """A stale worker finishing after a newer transaction must not roll back its baseline."""
    database = isolated_db["module"]
    device_id = f"f11-concurrent-{baseline_kind}"
    profile_id = f"profile-{baseline_kind}"
    older = "2026-01-01T00:02:00+00:00"
    newer = "2026-01-01T00:03:00+00:00"
    connection = database.get_db_connection()
    try:
        connection.execute(
            "INSERT INTO devices (id, hostname, ip_address) VALUES (?, ?, ?)",
            (device_id, device_id, "192.0.2.1"),
        )
        connection.commit()
    finally:
        connection.close()

    if baseline_kind == "model":
        key_values = (device_id, profile_id, "ifHCInOctets")
        statement = """
            UPDATE snmp_metric_counter_samples
            SET values_json = ?, sampled_at = ?
            WHERE device_id = ? AND profile_id = ? AND metric_name = ?
        """
        newer_values = {"1": (1 << 53) + 21}
        older_values = {"1": 100}
        snmp_counter_service.save_counter_sample(
            device_id=device_id,
            profile_id=profile_id,
            metric_name="ifHCInOctets",
            oid="1.3.6.1.2.1.31.1.1.1.6",
            config_hash="newer-config",
            counter_bits=64,
            values={"1": 1},
            sampled_at="2026-01-01T00:01:00+00:00",
        )
    else:
        key_values = (device_id, profile_id)
        statement = """
            UPDATE snmp_interface_counter_samples
            SET values_json = ?, sampled_at = ?
            WHERE device_id = ? AND profile_id = ?
        """
        newer_values = {"1": {"in_octets": (1 << 64) - 7}}
        older_values = {"1": {"in_octets": 100}}
        seed = database.get_db_connection()
        try:
            snmp_counter_service.save_interface_counter_sample(
                device_id=device_id,
                profile_id=profile_id,
                config_hash="seed-config",
                values={"1": {"in_octets": 1}},
                sampled_at="2026-01-01T00:01:00+00:00",
                connection=seed,
            )
            seed.commit()
        finally:
            seed.close()

    # Hold an uncommitted newer observation so the older worker's upsert is
    # forced to resolve against the row after that newer observation commits.
    newer_connection = database.get_db_connection()
    newer_connection.execute(
        statement,
        (
            json.dumps(newer_values, separators=(",", ":")),
            newer,
            *key_values,
        ),
    )
    statement_started = Event()
    execution_errors: list[Exception] = []
    original_get_connection = snmp_counter_service.get_db_connection
    monkeypatch.setattr(
        snmp_counter_service,
        "get_db_connection",
        lambda: _SignalingConnectionProxy(
            original_get_connection(), statement_started, execution_errors
        ),
    )

    def write_older_sample() -> None:
        if baseline_kind == "model":
            snmp_counter_service.save_counter_sample(
                device_id=device_id,
                profile_id=profile_id,
                metric_name="ifHCInOctets",
                oid="1.3.6.1.2.1.31.1.1.1.6",
                config_hash="older-config",
                counter_bits=64,
                values=older_values,
                sampled_at=older,
            )
        else:
            snmp_counter_service.save_interface_counter_sample(
                device_id=device_id,
                profile_id=profile_id,
                config_hash="older-config",
                values=older_values,
                sampled_at=older,
            )

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            older_write = executor.submit(write_older_sample)
            assert statement_started.wait(timeout=5), "stale worker never attempted its PostgreSQL upsert"
            newer_connection.commit()
            older_write.result(timeout=10)
            assert execution_errors == []
    finally:
        newer_connection.close()

    verify = database.get_db_connection()
    try:
        if baseline_kind == "model":
            row = verify.execute(
                "SELECT values_json, sampled_at FROM snmp_metric_counter_samples "
                "WHERE device_id = ? AND profile_id = ? AND metric_name = ?",
                key_values,
            ).fetchone()
        else:
            row = verify.execute(
                "SELECT values_json, sampled_at FROM snmp_interface_counter_samples "
                "WHERE device_id = ? AND profile_id = ?",
                key_values,
            ).fetchone()
        assert row["sampled_at"] == newer
        assert json.loads(row["values_json"]) == newer_values
    finally:
        verify.close()
