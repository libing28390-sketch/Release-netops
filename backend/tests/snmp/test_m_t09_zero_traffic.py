from __future__ import annotations

from datetime import datetime, timedelta, timezone

from services.wan_link_service import _calculate_rates


def test_unchanged_counter64_samples_produce_zero_rate_without_speed() -> None:
    sampled_at = datetime(2026, 1, 1, 0, 1, 0, tzinfo=timezone.utc)
    link = {
        "measurement_scope": "dedicated",
        "collection_interval_sec": 60,
    }
    current = {
        "in_octets": "123456",
        "out_octets": "654321",
        "counter_width": 64,
        "counter_discontinuity_time": 100,
        "speed_mbps": 0,
    }
    previous = {
        "in_octets": "123456",
        "out_octets": "654321",
        "counter_width": 64,
        "counter_discontinuity_time": 100,
        "sampled_at": (sampled_at - timedelta(seconds=60)).isoformat(),
        "collection_status": "success",
        "quality_flags": '{"measurement_scope":"dedicated","counter_discontinuity_time":100}',
    }

    rates, quality_flags = _calculate_rates(link, current, previous, sampled_at)

    assert rates["download_bps"] == 0
    assert rates["upload_bps"] == 0
    assert quality_flags == {}
