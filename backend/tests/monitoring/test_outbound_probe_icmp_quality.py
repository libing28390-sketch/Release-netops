from datetime import datetime, timezone
from types import SimpleNamespace

import database
from services import outbound_probe_service


def test_parse_icmp_quality_extracts_linux_echo_rtt_loss_and_variation():
    output = """
64 bytes from 203.0.113.8: icmp_seq=1 ttl=54 time=10.100 ms
64 bytes from 203.0.113.8: icmp_seq=2 ttl=54 time=12.100 ms
64 bytes from 203.0.113.8: icmp_seq=3 ttl=54 time=13.100 ms
5 packets transmitted, 3 received, 40% packet loss, time 401ms
rtt min/avg/max/mdev = 10.100/11.767/13.100/1.238 ms
"""

    average, packet_loss, jitter = outbound_probe_service._parse_icmp_quality(output)

    assert round(average, 3) == 11.767
    assert packet_loss == 40
    assert jitter == 1.5
    assert outbound_probe_service._parse_icmp_counts(output) == (5, 3)


def test_parse_icmp_counts_supports_windows_and_rejects_impossible_pairs():
    assert outbound_probe_service._parse_icmp_counts("Packets: Sent = 4, Received = 3, Lost = 1") == (4, 3)
    assert outbound_probe_service._validated_icmp_count_pair(4, 0) == (4, 0)
    assert outbound_probe_service._validated_icmp_count_pair(0, 0) == (None, None)
    assert outbound_probe_service._validated_icmp_count_pair(4, 5) == (None, None)
    assert outbound_probe_service._validated_icmp_count_pair("4", 3) == (None, None)


def test_icmp_probe_sends_bounded_multi_echo_and_persists_quality_values(monkeypatch):
    captured = {}

    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: "Linux")

    def run_command(command, timeout):
        captured["command"] = command
        captured["timeout"] = timeout
        return SimpleNamespace(
            returncode=0,
            stdout=(
                "64 bytes from 203.0.113.8: time=5.000 ms\n"
                "64 bytes from 203.0.113.8: time=7.000 ms\n"
                "5 packets transmitted, 2 received, 60% packet loss\n"
            ),
            stderr="",
        )

    monkeypatch.setattr("core.subprocess_utils.run_console_command", run_command)

    result = outbound_probe_service._probe_icmp({
        "id": "probe-target",
        "target_name": "example probe",
        "host": "example.com",
        "timeout_ms": 2000,
        "probe_type": "ICMP_PING",
    })

    assert result["success"] is True
    assert result["latency_ms"] == 6.0
    assert result["packet_loss_percent"] == 60
    assert result["rtt_jitter_ms"] == 2.0
    assert result["sent_count"] == 5
    assert result["received_count"] == 2
    assert captured["command"][captured["command"].index("-c") + 1] == "5"
    assert captured["timeout"] == 3.0


def test_icmp_probe_does_not_retain_invalid_or_unexecuted_packet_counts(monkeypatch):
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: [])
    unexecuted = outbound_probe_service._probe_icmp({
        "id": "probe-target",
        "target_name": "blocked target",
        "host": "blocked.example",
        "probe_type": "ICMP_PING",
    })
    assert unexecuted["sent_count"] is None
    assert unexecuted["received_count"] is None

    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "core.subprocess_utils.run_console_command",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="5 packets transmitted, 6 received, 0% packet loss",
            stderr="",
        ),
    )
    invalid = outbound_probe_service._probe_icmp({
        "id": "probe-target",
        "target_name": "invalid counts",
        "host": "example.com",
        "timeout_ms": 2000,
        "probe_type": "ICMP_PING",
    })
    assert invalid["sent_count"] is None
    assert invalid["received_count"] is None
    assert invalid["packet_loss_percent"] is None
    assert invalid["packet_loss_source"] == "invalid_counts"
    assert invalid["packet_loss_quality"] == "invalid"


def test_icmp_summary_percentage_without_counts_is_marked_unweighted(monkeypatch):
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr(
        "core.subprocess_utils.run_console_command",
        lambda *_args, **_kwargs: SimpleNamespace(
            returncode=0,
            stdout="rtt min/avg/max/mdev = 1/2/3/0.5 ms\n0% packet loss",
            stderr="",
        ),
    )

    result = outbound_probe_service._probe_icmp({
        "id": "probe-target",
        "target_name": "summary only",
        "host": "example.com",
        "timeout_ms": 2000,
        "probe_type": "ICMP_PING",
    })

    assert result["sent_count"] is None
    assert result["received_count"] is None
    assert result["packet_loss_percent"] == 0
    assert result["packet_loss_source"] == "summary_percentage"
    assert result["packet_loss_quality"] == "unweighted_legacy"


def test_packet_counts_are_persisted_only_for_icmp_and_returned_in_target_history(isolated_db, monkeypatch):
    conn = database.get_db_connection()
    try:
        conn.execute("UPDATE outbound_probe_targets SET enabled = FALSE, is_active = FALSE")
        now = datetime.now(timezone.utc).isoformat()
        for target_id, target_name, probe_type, port in (
            ("packet-count-icmp", "Packet count ICMP", "ICMP_PING", 80),
            ("packet-count-http", "Packet count HTTP", "HTTP_GET", 443),
        ):
            conn.execute(
                """INSERT INTO outbound_probe_targets (
                       id, target_name, host, port, probe_type, is_active, created_at,
                       group_name, url, expected_status_code, expected_keyword,
                       timeout_ms, enabled, updated_at, tenant_id
                   ) VALUES (?, ?, ?, ?, ?, TRUE, ?, 'business', '', 200, '', 2000, TRUE, ?, 'tenant-a')""",
                (target_id, target_name, "203.0.113.8", port, probe_type, now, now),
            )
        conn.commit()
    finally:
        conn.close()

    monkeypatch.setattr(
        outbound_probe_service,
        "detect_egress_ip",
        lambda: {"public_ip": "", "public_ip_source": "unknown", "public_ip_verified": False},
    )
    monkeypatch.setattr(
        outbound_probe_service,
        "_record_egress_event",
        lambda *_args: {
            "public_ip": "",
            "public_ip_changed": False,
            "public_ip_source": "unknown",
            "public_ip_verified": False,
        },
    )

    def fake_probe(target, *, source_ip=None):
        del source_ip
        is_icmp = target["probe_type"] == "ICMP_PING"
        return {
            "target_id": target["id"],
            "target_name": target["target_name"],
            "group": target["group_name"],
            "probe_type": target["probe_type"],
            "success": True,
            "latency_ms": 10.0,
            "packet_loss_percent": 10.0 if is_icmp else None,
            "packet_loss_source": "packet_counts" if is_icmp else "unknown",
            "packet_loss_quality": "measured" if is_icmp else "unknown",
            "rtt_jitter_ms": 1.0 if is_icmp else None,
            "sent_count": 10,
            "received_count": 9,
            "error_type": None,
            "error_message": None,
            "resolved_ip": "203.0.113.8",
            "http_status": 200 if not is_icmp else None,
            "dns_answers": [],
        }

    monkeypatch.setattr(outbound_probe_service, "_probe_target", fake_probe)
    outbound_probe_service.run_outbound_probe_once()

    icmp_history = outbound_probe_service.get_outbound_target_history(
        target_id="packet-count-icmp",
        tenant_id="tenant-a",
    )
    http_history = outbound_probe_service.get_outbound_target_history(
        target_id="packet-count-http",
        tenant_id="tenant-a",
    )
    assert icmp_history["latest"]["packets_sent"] == 10
    assert icmp_history["latest"]["packets_received"] == 9
    assert icmp_history["latest"]["packet_loss_source"] == "packet_counts"
    assert icmp_history["latest"]["packet_loss_quality"] == "measured"
    assert http_history["latest"]["packets_sent"] is None
    assert http_history["latest"]["packets_received"] is None
