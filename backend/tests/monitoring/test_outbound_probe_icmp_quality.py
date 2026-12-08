from datetime import datetime, timezone
from subprocess import TimeoutExpired
from types import SimpleNamespace

import database
import pytest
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


def test_icmp_reported_source_requires_ping_header():
    assert outbound_probe_service._icmp_reported_source(
        "PING 198.51.100.7 from 192.0.2.8 eth0: 56 data bytes",
    ) == "192.0.2.8"
    assert outbound_probe_service._icmp_reported_source(
        "PING 2001:db8::7 from 2001:db8::8 : 56 data bytes",
    ) == "2001:db8::8"
    assert outbound_probe_service._icmp_reported_source(
        "64 bytes from 198.51.100.7: icmp_seq=1 ttl=62 time=5 ms",
    ) == ""


def test_icmp_probe_sends_bounded_multi_echo_and_persists_quality_values(monkeypatch):
    captured = {}

    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: "Linux")

    def run_command(command, timeout):
        captured["command"] = command
        captured["timeout"] = timeout
        return SimpleNamespace(
            returncode=1,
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


@pytest.mark.parametrize(
    ("error", "expected", "counts"),
    [
        (FileNotFoundError(), "ICMP_TOOL_MISSING", (None, None)),
        (PermissionError(), "ICMP_PERMISSION_DENIED", (None, None)),
        (TimeoutExpired("ping", 3), "ICMP_EXECUTION_TIMEOUT", (None, None)),
        (
            TimeoutExpired("ping", 3, output=b"2 packets transmitted, 1 received"),
            "ICMP_EXECUTION_TIMEOUT",
            (2, 1),
        ),
    ],
)
def test_icmp_launch_or_process_failure_is_unmeasured(monkeypatch, error, expected, counts):
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: "Linux")

    def run_command(*_args, **_kwargs):
        raise error

    monkeypatch.setattr("core.subprocess_utils.run_console_command", run_command)
    target = {"id": "icmp", "target_name": "icmp", "host": "example.test", "probe_type": "ICMP_PING"}
    result = outbound_probe_service._probe_icmp(target)
    assert result["success"] is None
    assert result["error_type"] == expected
    assert (result["sent_count"], result["received_count"]) == counts


@pytest.mark.parametrize(
    ("system", "returncode", "output", "expected", "success", "loss"),
    [
        ("Linux", 2, "ping: socket: Operation not permitted", "ICMP_PERMISSION_DENIED", None, None),
        ("Linux", 2, "ping: connect: Network is unreachable", "NETWORK_UNREACHABLE", None, None),
        ("Linux", 2, "ping: bind: Cannot assign requested address", "SOURCE_BIND_UNSUPPORTED", None, None),
        ("Linux", 1, "5 packets transmitted, 0 received, 100% packet loss", "CONNECT_TIMEOUT", False, 100),
        (
            "Windows", 0, "来自 203.0.113.8 的回复: 字节=32 时间<1ms TTL=64",
            None, True, None,
        ),
        (
            "Windows", 0, "Reply from 192.0.2.1: Destination host unreachable.\nPackets: Sent = 5, Received = 5",
            "PING_FAILED", None, None,
        ),
    ],
)
def test_icmp_command_result_distinguishes_no_reply_from_execution_errors(
    monkeypatch, system, returncode, output, expected, success, loss,
):
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: ["203.0.113.8"])
    monkeypatch.setattr("platform.system", lambda: system)
    monkeypatch.setattr(
        "core.subprocess_utils.run_console_command",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=returncode, stdout=output, stderr=""),
    )
    target = {"id": "icmp", "target_name": "icmp", "host": "example.test", "probe_type": "ICMP_PING"}
    result = outbound_probe_service._probe_icmp(target)
    assert result["success"] is success
    assert result["error_type"] == expected
    assert result["packet_loss_percent"] == loss


def test_outbound_store_distinguishes_measured_icmp_from_execution_errors(isolated_db, monkeypatch):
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

    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda host, port: [host])

    def missing_ping(*_args, **_kwargs):
        raise FileNotFoundError("ping")

    monkeypatch.setattr("core.subprocess_utils.run_console_command", missing_ping)
    monkeypatch.setattr(
        outbound_probe_service, "_probe_target",
        lambda target: outbound_probe_service._probe_icmp(target) if target["probe_type"] == "ICMP_PING" else fake_probe(target),
    )
    partial = outbound_probe_service.run_outbound_probe_once()
    assert partial["raw_status"] == "unknown"
    assert partial["availability_percent"] == 100
    assert partial["groups"]["business"]["status"] == "unknown"
    assert "监控覆盖不足" in partial["status_reason"]

    conn = database.get_db_connection()
    try:
        conn.execute(
            "UPDATE outbound_probe_targets SET enabled = FALSE, is_active = FALSE WHERE id = 'packet-count-http'",
        )
        conn.commit()
    finally:
        conn.close()

    unmeasured = outbound_probe_service.run_outbound_probe_once()
    assert unmeasured["availability_percent"] is None
    for tenant in (None, "tenant-a"):
        status = outbound_probe_service.get_outbound_status(tenant_id=tenant)
        assert status["current"]["raw_status"] == "unknown"
        assert status["current"]["consecutive_failure_count"] == 0
        assert status["current"]["targets"][0]["success"] is None
        assert status["current"]["targets"][0]["error_type"] == "ICMP_TOOL_MISSING"
        assert status["history"][-1]["availability_percent"] is None
    history = outbound_probe_service.get_outbound_target_history(target_id="packet-count-icmp", tenant_id="tenant-a")
    assert history["summary"]["sample_count"] == 3
    assert history["summary"]["failure_count"] == 0
    assert history["summary"]["availability_percent"] == 100
