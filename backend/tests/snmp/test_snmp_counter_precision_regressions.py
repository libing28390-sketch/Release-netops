from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from services.snmp_counter_service import calculate_counter_delta, parse_counter_value, serialize_counter_value
from services.snmp_service import SnmpTypedValue, _typed_value_from_raw, collect_interface_data
from services.wan_link_service import _calculate_rates


def test_counter64_preserves_one_count_above_ieee754_exact_integer_limit() -> None:
    result = calculate_counter_delta(
        current=(1 << 53) + 1,
        previous=1 << 53,
        elapsed_sec=60,
        counter_bits=64,
    )

    assert result["status"] == "ok"
    assert result["delta"] == 1


def test_typed_counter64_value_is_kept_as_a_python_integer() -> None:
    class Counter64:
        def __init__(self, value: int) -> None:
            self.value = value

    value = (1 << 53) + 1
    typed = _typed_value_from_raw(Counter64(value))

    assert typed.snmp_type == "counter"
    assert typed.counter_bits == 64
    assert typed.number == value
    assert isinstance(typed.number, int)


def test_interface_collector_preserves_large_typed_counter64_values(monkeypatch) -> None:
    in_value = (1 << 53) + 1
    out_value = (1 << 53) + 9

    async def fake_bulk(_ip, _community, oid, _port):
        if oid.endswith(".31.1.1.1.1"):
            return [("1", "TenGigabitEthernet1/0/1")]
        if oid.endswith(".2.2.1.8"):
            return [("1", "1")]
        if oid.endswith(".31.1.1.1.15"):
            return [("1", "10000")]
        if oid.endswith(".2.2.1.5"):
            return [("1", "10000000000")]
        return []

    async def fake_typed(_ip, _community, oid, _port):
        if oid.endswith(".31.1.1.1.6"):
            return [("1", SnmpTypedValue(in_value, "counter", 64))]
        if oid.endswith(".31.1.1.1.10"):
            return [("1", SnmpTypedValue(out_value, "counter", 64))]
        return []

    async def fake_get(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr("services.snmp_service._snmp_bulk_walk", fake_bulk)
    monkeypatch.setattr("services.snmp_service._snmp_bulk_walk_typed", fake_typed)
    monkeypatch.setattr("services.snmp_service._snmp_get", fake_get)

    result = asyncio.run(collect_interface_data("192.0.2.199", "public"))

    assert result[0]["in_octets"] == in_value
    assert result[0]["out_octets"] == out_value
    assert result[0]["counter_discontinuity_quality"] == "unknown"


def test_interface_collector_reads_if_counter_discontinuity_time(monkeypatch) -> None:
    discontinuity_oid = "1.3.6.1.2.1.31.1.1.1.19"
    walked_oids: list[str] = []

    async def fake_bulk(_ip, _community, oid, _port):
        walked_oids.append(oid)
        if oid.endswith(".31.1.1.1.1"):
            return [("1", "GigabitEthernet1/0/1")]
        if oid.endswith(".2.2.1.8"):
            return [("1", "1")]
        if oid.endswith(".31.1.1.1.15"):
            return [("1", "1000")]
        if oid == discontinuity_oid:
            return [("1", "43210")]
        return []

    async def fake_typed(_ip, _community, oid, _port):
        if oid.endswith(".31.1.1.1.6"):
            return [("1", SnmpTypedValue(100, "counter", 64))]
        if oid.endswith(".31.1.1.1.10"):
            return [("1", SnmpTypedValue(200, "counter", 64))]
        return []

    async def fake_get(*_args, **_kwargs):
        return "1000"

    monkeypatch.setattr("services.snmp_service._snmp_bulk_walk", fake_bulk)
    monkeypatch.setattr("services.snmp_service._snmp_bulk_walk_typed", fake_typed)
    monkeypatch.setattr("services.snmp_service._snmp_get", fake_get)

    result = asyncio.run(collect_interface_data("192.0.2.198", "public"))

    assert discontinuity_oid in walked_oids
    assert result[0]["counter_discontinuity_time"] == 43210
    assert result[0]["counter_discontinuity_quality"] == "observed"


def test_wan_rate_keeps_small_counter64_delta_above_float_precision_limit() -> None:
    sampled_at = datetime(2026, 1, 1, 0, 0, 10, tzinfo=timezone.utc)
    link = {
        "measurement_scope": "dedicated",
        "collection_interval_sec": 10,
        "contracted_download_bps": 1000,
        "contracted_upload_bps": 1000,
    }
    current = {
        "in_octets": str((1 << 53) + 1),
        "out_octets": str((1 << 53) + 1),
        "counter_width": 64,
        "counter_discontinuity_time": 100,
        "speed_mbps": 1000,
    }
    previous = {
        "in_octets": str(1 << 53),
        "out_octets": str(1 << 53),
        "counter_width": 64,
        "sampled_at": (sampled_at - timedelta(seconds=10)).isoformat(),
        "collection_status": "success",
        "quality_flags": '{"measurement_scope":"dedicated","counter_discontinuity_time":100}',
    }

    rates, flags = _calculate_rates(link, current, previous, sampled_at)

    assert rates["download_bps"] == 1
    assert rates["upload_bps"] == 1
    assert flags == {}


def test_wan_does_not_guess_width_and_rebuilds_baseline_when_width_changes() -> None:
    sampled_at = datetime(2026, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    link = {"measurement_scope": "dedicated", "collection_interval_sec": 60}
    previous = {
        "in_octets": 100,
        "out_octets": 100,
        "counter_width": 64,
        "sampled_at": (sampled_at - timedelta(seconds=60)).isoformat(),
        "collection_status": "success",
        "quality_flags": '{"measurement_scope":"dedicated"}',
    }

    unknown_rates, unknown_flags = _calculate_rates(
        link,
        {"in_octets": 110, "out_octets": 110},
        previous,
        sampled_at,
    )
    changed_rates, changed_flags = _calculate_rates(
        link,
        {"in_octets": 110, "out_octets": 110, "counter_width": 32},
        previous,
        sampled_at,
    )

    assert unknown_rates["download_bps"] is None
    assert unknown_flags["counter_width_unknown"] is True
    assert changed_rates["download_bps"] is None
    assert changed_flags["counter_width_changed"] is True


def test_wan_counter32_rate_fails_closed_when_link_capacity_allows_multiple_wraps() -> None:
    sampled_at = datetime(2026, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    link = {"measurement_scope": "dedicated", "collection_interval_sec": 60}
    current = {"in_octets": 100, "out_octets": 100, "counter_width": 32, "counter_discontinuity_time": 100, "speed_mbps": 1000}
    previous = {
        "in_octets": 90,
        "out_octets": 90,
        "counter_width": 32,
        "sampled_at": (sampled_at - timedelta(seconds=60)).isoformat(),
        "collection_status": "success",
        "quality_flags": '{"measurement_scope":"dedicated","counter_discontinuity_time":100}',
    }

    rates, flags = _calculate_rates(link, current, previous, sampled_at)

    assert rates["download_bps"] is None
    assert flags["download_counter_multiple_wraps_possible"] is True


def test_wan_counter_discontinuity_change_restarts_rate_baseline() -> None:
    sampled_at = datetime(2026, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    link = {"measurement_scope": "dedicated", "collection_interval_sec": 60}
    current = {
        "in_octets": 110,
        "out_octets": 210,
        "counter_width": 64,
        "counter_discontinuity_time": 200,
        "speed_mbps": 1000,
    }
    previous = {
        "in_octets": 100,
        "out_octets": 200,
        "counter_width": 64,
        "sampled_at": (sampled_at - timedelta(seconds=60)).isoformat(),
        "collection_status": "success",
        "quality_flags": '{"measurement_scope":"dedicated","counter_discontinuity_time":100}',
    }

    rates, flags = _calculate_rates(link, current, previous, sampled_at)

    assert rates["download_bps"] is None
    assert rates["upload_bps"] is None
    assert flags["download_counter_discontinuity_changed"] is True
    assert flags["upload_counter_discontinuity_changed"] is True


def test_counter64_preserves_small_delta_near_2_to_58() -> None:
    result = calculate_counter_delta(
        current=(1 << 58) + 107,
        previous=(1 << 58) + 100,
        elapsed_sec=60,
        counter_bits=64,
    )

    assert result["status"] == "ok"
    assert result["delta"] == 7


def test_counter_json_uses_decimal_strings_only_above_javascript_safe_range() -> None:
    assert serialize_counter_value((1 << 53) - 1, 64) == (1 << 53) - 1
    assert serialize_counter_value(1 << 53, 64) == str(1 << 53)
    assert serialize_counter_value((1 << 64) - 1, 64) == str((1 << 64) - 1)
    assert serialize_counter_value(float(1 << 53), 64) is None


def test_counter_parser_preserves_puresnmp_text_wrapper_in_walk_results() -> None:
    from puresnmp.types import Counter64, TimeTicks

    large = (1 << 53) + 1
    assert parse_counter_value(str(Counter64(large)), 64) == large
    assert parse_counter_value(str(TimeTicks(43210)), 32) == 43210


def test_counter64_single_wrap_near_unsigned_boundary_is_exact() -> None:
    result = calculate_counter_delta(
        current=500,
        previous=(1 << 64) - 1000,
        elapsed_sec=60,
        counter_bits=64,
        current_discontinuity_time=12345,
        previous_discontinuity_time=12345,
    )

    assert result["status"] == "wrapped"
    assert result["delta"] == 1500


def test_counter_wrap_without_discontinuity_evidence_is_not_assumed() -> None:
    result = calculate_counter_delta(
        current=500,
        previous=(1 << 64) - 1000,
        elapsed_sec=60,
        counter_bits=64,
        max_rate_per_sec=1_000_000,
    )

    assert result["status"] == "ambiguous_wrap_or_reset"
    assert result["delta"] is None


def test_changed_counter_discontinuity_time_rebuilds_baseline() -> None:
    result = calculate_counter_delta(
        current=110,
        previous=100,
        elapsed_sec=60,
        counter_bits=64,
        current_discontinuity_time=500,
        previous_discontinuity_time=400,
    )

    assert result["status"] == "counter_discontinuity"
    assert result["delta"] is None


@pytest.mark.parametrize(
    "value",
    [True, -1, 1.5, float(1 << 53), 1 << 64, "not-a-counter"],
)
def test_counter64_rejects_invalid_or_inexact_inputs(value: object) -> None:
    result = calculate_counter_delta(
        current=value,
        previous=0,
        elapsed_sec=60,
        counter_bits=64,
    )

    assert result["status"] == "invalid"
    assert result["delta"] is None
    assert result["rate_per_sec"] is None


def test_counter32_positive_difference_is_ambiguous_when_two_wrap_counts_fit_capacity() -> None:
    result = calculate_counter_delta(
        current=100,
        previous=90,
        elapsed_sec=60,
        counter_bits=32,
        max_rate_per_sec=125_000_000,
    )

    assert result["status"] == "multiple_wraps_possible"
    assert result["delta"] is None
    assert result["rate_per_sec"] is None
