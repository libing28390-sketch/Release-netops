from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from services.snmp_observability import SNMP_OBSERVABILITY, render_snmp_observability_metrics
from services.snmp_result_types import SnmpWalkResult


def test_snmp_metrics_export_bounded_quality_queue_and_active_fields() -> None:
    SNMP_OBSERVABILITY.reset()
    try:
        walk = SnmpWalkResult(
            [("1", "ifName"), ("2", "eth0")],
            status="success",
            complete=True,
            oid="1.3.6.1.2.1.31.1.1.1.1",
            duration_ms=12.5,
        )
        walk.mark_completed()
        SNMP_OBSERVABILITY.record_walk(
            status="truncated",
            duration_ms=25.0,
            rows=2,
            decoded_bytes=18,
            truncated=True,
        )
        SNMP_OBSERVABILITY.record_pdu_retry()
        SNMP_OBSERVABILITY.record_walk_fallback()
        SNMP_OBSERVABILITY.record_cache_lookup(hit=True)
        SNMP_OBSERVABILITY.record_cache_lookup(hit=False)
        SNMP_OBSERVABILITY.record_queue_wait(0.012, "acquired")
        SNMP_OBSERVABILITY.record_queue_wait(1.5, "timeout")

        output = "\n".join(render_snmp_observability_metrics({
            "active_snmp": 2,
            "active_probes": 1,
            "snmp_global_limit": 30,
            "snmp_per_device_limit": 4,
            "probe_global_limit": 50,
            "probe_per_device_limit": 4,
        }))

        assert 'nexora_snmp_walk_results_total{status="success"} 1' in output
        assert 'nexora_snmp_walk_results_total{status="truncated"} 1' in output
        assert "nexora_snmp_walk_rows_total 4" in output
        assert "nexora_snmp_walk_decoded_bytes_total" in output
        assert "nexora_snmp_pdu_retries_total 1" in output
        assert "nexora_snmp_walk_fallbacks_total 1" in output
        assert "nexora_snmp_result_cache_hits_total 1" in output
        assert "nexora_snmp_result_cache_misses_total 1" in output
        assert 'nexora_network_access_active{operation="snmp"} 2' in output
        assert 'nexora_network_access_queue_timeouts_total 1' in output
        assert "1.3.6.1.2.1.31.1.1.1.1" not in output
        assert "eth0" not in output
        assert "192.0.2." not in output
    finally:
        SNMP_OBSERVABILITY.reset()


def test_snmp_walk_completion_emits_low_cardinality_structured_log(caplog) -> None:
    SNMP_OBSERVABILITY.reset()
    try:
        with caplog.at_level(logging.DEBUG, logger="services.snmp_result_types"):
            walk = SnmpWalkResult(
                [("1.3.6.1.2.1.1.3.0", "123")],
                status="partial",
                complete=False,
                reason_code="timeout",
                oid="1.3.6.1.2.1.1.3",
                duration_ms=12.5,
            )
            walk.mark_failed("timeout", timed_out=True)

        record = next(
            record for record in caplog.records
            if getattr(record, "event_name", None) == "snmp_walk_result"
        )
        assert record.snmp_status == "partial"
        assert record.duration_ms == 12.5
        assert record.row_count == 1
        assert record.truncated is False
        assert not hasattr(record, "oid")
        assert "1.3.6.1.2.1.1.3" not in record.getMessage()
    finally:
        SNMP_OBSERVABILITY.reset()


def test_result_cache_records_lookup_without_device_labels() -> None:
    SNMP_OBSERVABILITY.reset()
    try:
        from services import snmp_service

        with snmp_service._SNMP_RESULT_CACHE_LOCK:
            snmp_service._snmp_result_cache.clear()
        assert snmp_service._get_result_cache("f16:cache-contract") is None
        snmp_service._set_result_cache(
            "f16:cache-contract",
            snmp_service.SnmpInterfaceResult(
                [{"name": "eth0", "if_index": 1}],
                collection_status="success",
            ),
        )
        assert snmp_service._get_result_cache("f16:cache-contract")[0]["if_index"] == 1
        snapshot = SNMP_OBSERVABILITY.snapshot()
        assert snapshot["cache_hits"] == 1
        assert snapshot["cache_misses"] == 1
    finally:
        with snmp_service._SNMP_RESULT_CACHE_LOCK:
            snmp_service._snmp_result_cache.clear()
        SNMP_OBSERVABILITY.reset()


def test_udp_retransmission_increments_bounded_retry_metric(monkeypatch) -> None:
    from puresnmp.exc import Timeout
    from services import snmp_service

    class FakeTransport:
        def __init__(self) -> None:
            self.close_calls = 0

        def sendto(self, _packet: bytes) -> None:
            return None

        def close(self) -> None:
            self.close_calls += 1

    calls = []
    transports = []

    class FakeLoop:
        async def create_datagram_endpoint(self, factory, remote_addr):
            protocol = factory()
            transport = FakeTransport()
            protocol.connection_made(transport)
            calls.append(remote_addr)
            transports.append(transport)
            return transport, protocol

    async def fake_get_data(_protocol, _timeout):
        if len(calls) == 1:
            raise Timeout("one dropped packet")
        return b"response"

    SNMP_OBSERVABILITY.reset()
    monkeypatch.setattr(snmp_service._SafeSNMPClientProtocol, "get_data", fake_get_data)
    try:
        response = asyncio.run(snmp_service._safe_send_udp(
            SimpleNamespace(ip="192.0.2.99", port=161),
            b"request",
            timeout=1,
            loop=FakeLoop(),
            retries=1,
        ))
        assert response == b"response"
        assert len(calls) == 2
        assert [transport.close_calls for transport in transports] == [1, 1]
        assert SNMP_OBSERVABILITY.snapshot()["pdu_retries"] == 1
    finally:
        SNMP_OBSERVABILITY.reset()


def test_probe_permit_waits_are_included_in_bounded_queue_metrics() -> None:
    from services.network_access_limiter import (
        NetworkAccessLimitError,
        NetworkAccessLimiter,
    )

    limiter = NetworkAccessLimiter(
        probe_global_limit=1,
        probe_per_device_limit=1,
        acquire_timeout=0,
        ssh_lease_factory=None,
    )
    SNMP_OBSERVABILITY.reset()
    try:
        with limiter.probe(device="192.0.2.1"):
            pass

        async def acquire_probe():
            async with limiter.async_probe(device="192.0.2.2"):
                pass

        asyncio.run(acquire_probe())

        with limiter.probe(device="192.0.2.3"):
            with pytest.raises(NetworkAccessLimitError):
                with limiter.probe(device="192.0.2.4"):
                    pass

        async def timeout_probe():
            async with limiter.async_probe(device="192.0.2.5"):
                with pytest.raises(NetworkAccessLimitError):
                    async with limiter.async_probe(device="192.0.2.6"):
                        pass

        asyncio.run(timeout_probe())

        snapshot = SNMP_OBSERVABILITY.snapshot()
        assert snapshot["queue_wait_count"]["acquired"] == 4
        assert snapshot["queue_wait_count"]["timeout"] == 2
        assert snapshot["queue_timeouts"] == 2
    finally:
        SNMP_OBSERVABILITY.reset()


def test_internal_metrics_endpoint_exposes_snmp_aggregates_without_identity_labels(monkeypatch) -> None:
    from api import grafana_metrics
    from services import network_access_limiter

    class Result:
        def fetchone(self):
            return (1,)

    class Connection:
        def execute(self, sql, _params=()):
            if sql.strip() == "SELECT 1":
                return Result()
            raise RuntimeError("optional test source unavailable")

        def close(self):
            return None

    SNMP_OBSERVABILITY.reset()
    monkeypatch.setattr(grafana_metrics, "get_db_connection", lambda: Connection())
    monkeypatch.setattr(
        network_access_limiter,
        "get_network_access_limiter",
        lambda: SimpleNamespace(snapshot=lambda: {
            "active_snmp": 2,
            "active_probes": 1,
            "snmp_global_limit": 30,
            "snmp_per_device_limit": 4,
            "probe_global_limit": 50,
            "probe_per_device_limit": 4,
        }),
    )

    try:
        SNMP_OBSERVABILITY.record_pdu_retry()
        SNMP_OBSERVABILITY.record_queue_wait(0.25, "acquired")
        body = grafana_metrics.grafana_metrics().body.decode("utf-8")

        assert "nexora_snmp_pdu_retries_total 1" in body
        assert 'nexora_network_access_queue_wait_seconds_sum{outcome="acquired"} 0.25' in body
        assert 'nexora_network_access_active{operation="snmp"} 2' in body
        assert 'nexora_network_access_active{operation="probe"} 1' in body
        assert "192.0.2." not in body
        assert "1.3.6." not in body
    finally:
        SNMP_OBSERVABILITY.reset()


@pytest.mark.parametrize(
    ("error", "expected_status"),
    [
        (asyncio.TimeoutError("outer inventory deadline"), "timeout"),
        (RuntimeError("synthetic transport failure"), "transport_error"),
    ],
)
def test_interface_inventory_outer_failures_are_counted_once(monkeypatch, error, expected_status) -> None:
    from services import snmp_service

    async def fail_walk(*_args, **_kwargs):
        raise error

    async def no_if_number(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", fail_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", no_if_number)
    SNMP_OBSERVABILITY.reset()
    try:
        result = asyncio.run(snmp_service.collect_interface_inventory(
            "192.0.2.80",
            interface_config={
                "enabled": True,
                "if_name_oid": "1.3.6.1.2.1.31.1.1.1.1",
                "if_descr_oid": "",
            },
        ))

        assert result.collection_status == expected_status
        assert SNMP_OBSERVABILITY.snapshot()["walk_results"].get(expected_status, 0) == 1
    finally:
        SNMP_OBSERVABILITY.reset()


@pytest.mark.parametrize(
    ("max_rows", "expected_status", "should_raise"),
    [
        (10, "success", False),
        (1, "truncated", True),
    ],
)
def test_complete_walk_records_rows_quality_and_duration_once(
    monkeypatch, max_rows, expected_status, should_raise,
) -> None:
    from services import snmp_service

    base_oid = "1.3.6.1.2.1.2.2.1.2"

    class Client:
        async def walk(self, _oid):
            for suffix, value in (("1", "eth0"), ("2", "eth1")):
                yield SimpleNamespace(
                    oid=f"{base_oid}.{suffix}",
                    value=SimpleNamespace(value=value),
                )
            yield SimpleNamespace(
                oid="1.3.6.1.2.1.2.2.1.3.1",
                value=SimpleNamespace(value="outside"),
            )

    class Limiter:
        @asynccontextmanager
        async def async_snmp(self, **_kwargs):
            yield

    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args, **_kwargs: Client())
    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: Limiter())
    SNMP_OBSERVABILITY.reset()
    try:
        async def exercise():
            return await snmp_service._snmp_bulk_walk_complete(
                "192.0.2.81", "public", base_oid, version="v1", max_rows=max_rows,
            )

        if should_raise:
            with pytest.raises(RuntimeError, match="row_budget_exceeded"):
                asyncio.run(exercise())
        else:
            result = asyncio.run(exercise())
            assert result == [("1", "eth0"), ("2", "eth1")]

        snapshot = SNMP_OBSERVABILITY.snapshot()
        assert snapshot["walk_results"].get(expected_status, 0) == 1
        assert snapshot["walk_rows"] == (max_rows if should_raise else 2)
        assert snapshot["walk_duration_count"].get(expected_status) == 1
    finally:
        SNMP_OBSERVABILITY.reset()


def test_adapting_already_recorded_walk_does_not_double_count(monkeypatch) -> None:
    from services import snmp_service

    oid = "1.3.6.1.2.1.31.1.1.1.1"
    SNMP_OBSERVABILITY.reset()
    walk = SnmpWalkResult([("1", "eth0")], status="success", complete=True, oid=oid)
    walk.mark_completed(duration_ms=2.0)

    async def completed_walk(*_args, **_kwargs):
        return walk

    async def no_if_number(*_args, **_kwargs):
        return None

    monkeypatch.setattr(snmp_service, "_snmp_bulk_walk", completed_walk)
    monkeypatch.setattr(snmp_service, "_snmp_get_versioned", no_if_number)
    try:
        result = asyncio.run(snmp_service.collect_interface_inventory(
            "192.0.2.82",
            interface_config={"enabled": True, "if_name_oid": oid, "if_descr_oid": ""},
        ))

        assert result.collection_status == "success"
        snapshot = SNMP_OBSERVABILITY.snapshot()
        assert snapshot["walk_results"].get("success") == 1
        assert snapshot["walk_rows"] == 1
    finally:
        SNMP_OBSERVABILITY.reset()


def test_low_level_walk_result_is_recorded_and_adapter_is_idempotent(monkeypatch) -> None:
    import puresnmp
    from services import snmp_service

    base_oid = "1.3.6.1.2.1.31.1.1.1.1"

    class Client:
        async def walk(self, _oid):
            yield SimpleNamespace(oid=f"{base_oid}.1", value="eth0")

    class Wrapper:
        def __init__(self, client):
            self._client = client

        def walk(self, oid):
            return self._client.walk(oid)

    class Limiter:
        @asynccontextmanager
        async def async_snmp(self, **_kwargs):
            yield

    monkeypatch.setattr(puresnmp, "PyWrapper", Wrapper)
    monkeypatch.setattr(snmp_service, "_build_versioned_snmp_client", lambda *_args, **_kwargs: Client())
    monkeypatch.setattr(snmp_service, "get_network_access_limiter", lambda: Limiter())
    SNMP_OBSERVABILITY.reset()
    try:
        result = asyncio.run(snmp_service._snmp_walk(
            "192.0.2.83", "public", base_oid, timeout=1, max_rows=10,
        ))
        assert result == [("1", "eth0")]

        snmp_service._as_snmp_walk_result(result, base_oid)
        snapshot = SNMP_OBSERVABILITY.snapshot()
        assert snapshot["walk_results"].get("success") == 1
        assert snapshot["walk_rows"] == 1
    finally:
        SNMP_OBSERVABILITY.reset()
