from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from services import outbound_probe_service
from services import wan_line_probe_service as line_probe
from services import wan_nqa_service
from services import wan_probe_queue as probe_queue


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _verified_route_evidence(now: datetime, identity: dict[str, object]) -> dict[str, object]:
    return {
        "status": "verified",
        "evidence_source": "trusted_executor",
        "verified_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(minutes=5)).isoformat(),
        "observation_id": "observation-1",
        "observed_at": now.isoformat(),
        "target_ip": "198.51.100.10",
        "route_fingerprint": "route-sha256-1",
        "egress_interface_id": "interface-a",
        "path_direction": "bidirectional",
        **identity,
    }


def _seed_line_probe_rows(*, links: tuple[str, ...] = ("link-a", "link-b")) -> None:
    from database import get_db_connection

    now = (datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=3)).isoformat()
    conn = get_db_connection()
    try:
        for index, link_id in enumerate(links, start=1):
            conn.execute(
                """INSERT INTO devices
                       (id, hostname, ip_address, site, tenant_id, role, device_category)
                   VALUES (?, ?, ?, '', 'tenant-probe', 'edge', 'router')""",
                (f"device-{index}", f"line-edge-{index}", f"192.0.2.{index}"),
            )
            conn.execute(
                """INSERT INTO interfaces (id, device_id, interface_name, if_index, speed, oper_status)
                   VALUES (?, ?, ?, ?, 1000000000, 'up')""",
                (f"interface-{index}", f"device-{index}", f"Gi0/{index}", index),
            )
            conn.execute(
                """
                INSERT INTO wan_links (
                    id, link_name, site_id, site_name, device_id, interface_id,
                    interface_name, if_index, contracted_download_bps,
                    contracted_upload_bps, created_at, updated_at, tenant_id,
                    configuration_version, enabled
                ) VALUES (?, ?, '', '', ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, TRUE)
                """,
                (link_id, f"Line {index}", f"device-{index}", f"interface-{index}", f"Gi0/{index}", index, 100_000_000, 100_000_000, now, now, "tenant-probe"),
            )
            conn.execute(
                """INSERT INTO wan_link_endpoints (
                       id, link_id, side, endpoint_type, tenant_id, site_id, device_id,
                       interface_id, if_index, endpoint_name, counter_orientation,
                       measurement_scope, created_at, updated_at
                   ) VALUES (?, ?, 'A', 'managed', 'tenant-probe', '', ?, ?, ?, ?, 'normal', 'dedicated', ?, ?)""",
                (f"endpoint-{index}", link_id, f"device-{index}", f"interface-{index}", index, f"Gi0/{index}", now, now),
            )
        conn.execute(
            """
            INSERT INTO outbound_probe_targets (
                id, target_name, host, port, probe_type, is_active, enabled,
                created_at, updated_at, group_name, tenant_id
            ) VALUES (?, ?, ?, ?, ?, TRUE, TRUE, ?, ?, ?, ?)
            """,
            ("shared-target", "Shared target", "203.0.113.10", 443, "ICMP_PING", now, now, "business", "tenant-probe"),
        )
        for index, link_id in enumerate(links, start=1):
            conn.execute(
                """
                INSERT INTO wan_probe_bindings (
                    id, link_id, target_id, route_mode, source_ip, priority,
                    enabled, created_by, created_at, updated_at,
                    route_evidence_json, updated_by, probe_scope, endpoint_side,
                    executor_type, executor_id, endpoint_id, endpoint_version,
                    measurement_binding_version, binding_configuration_version
                ) VALUES (?, ?, ?, 'default', '', ?, TRUE, 'test', ?, ?, ?::jsonb, 'test', 'access_segment', 'A', 'platform', 'platform-server', ?, 1, 1, 1)
                """,
                (f"binding-{index}", link_id, "shared-target", index, now, now, json.dumps({"evidence_status": "insufficient_default_route"}), f"endpoint-{index}"),
            )
            conn.execute(
                """
                INSERT INTO wan_link_sla_policies (
                    link_id, tenant_id, policy_version, policy_json,
                    updated_by, updated_at
                ) VALUES (?, ?, 1, ?::jsonb, 'test', ?)
                """,
                (link_id, "tenant-probe", json.dumps({"availability_target_pct": 99.9, "minimum_coverage_pct": 0, "availability_rule": "any_success"}), now),
            )
        conn.commit()
    finally:
        conn.close()


def test_icmp_quality_keeps_measured_packet_counts(monkeypatch):
    output = "5 packets transmitted, 3 received, 40% packet loss\nrtt min/avg/max/mdev = 1/2/3/0.5 ms"
    assert outbound_probe_service._parse_icmp_counts(output) == (5, 3)
    average, loss, jitter = outbound_probe_service._parse_icmp_quality(output)
    assert average == 2
    assert loss == 40
    assert jitter is None


def test_linux_vrf_probe_requires_tenant_assignment_and_kernel_vrf(monkeypatch):
    from services import wan_vrf

    monkeypatch.setenv("WAN_PROBE_VRF_ASSIGNMENTS", "tenant-a:wan-blue,tenant-a:ambiguous,tenant-b:ambiguous")
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda *_args: ["8.8.8.8"])
    checks = []
    def ip_link(argv, timeout):
        checks.append(argv)
        return SimpleNamespace(returncode=0, stdout='[{"ifname":"wan-blue","linkinfo":{"info_kind":"vrf"}}]')
    monkeypatch.setattr(wan_vrf, "run_console_command", ip_link)
    def ping(argv, timeout):
        checks.append(argv)
        return SimpleNamespace(returncode=0, stdout="5 packets transmitted, 5 received, 0% packet loss", stderr="")
    monkeypatch.setattr("core.subprocess_utils.run_console_command", ping)
    target = {"id": "vrf-target", "target_name": "VRF target", "probe_type": "ICMP_PING", "host": "8.8.8.8"}
    sample = outbound_probe_service._probe_target(target, tenant_id="tenant-a", vrf_name="wan-blue")
    assert sample["success"] is True
    assert checks[0] == ["ip", "-j", "-d", "link", "show", "dev", "wan-blue"]
    assert checks[1][-3:] == ["-I", "wan-blue", "8.8.8.8"]
    for tenant, vrf in (("tenant-b", "wan-blue"), ("tenant-a", "ambiguous")):
        denied = outbound_probe_service._probe_target(target, tenant_id=tenant, vrf_name=vrf)
        assert denied["success"] is None and denied["error_type"] == "VRF_UNSUPPORTED"
    assert len(checks) == 2

    monkeypatch.setattr(line_probe, "is_linux_vrf", lambda name: name == "wan-blue")
    def route(argv, timeout):
        checks.append(argv)
        return SimpleNamespace(returncode=0, stdout='[{"dev":"wan0","prefsrc":"192.0.2.20"}]')
    monkeypatch.setattr("core.subprocess_utils.run_console_command", route)
    observation = line_probe._platform_path_observer({"target": target, "tenant_id": "tenant-a", "route_mode": "vrf", "vrf_name": "wan-blue"})
    assert checks[-1] == ["ip", "-j", "-4", "route", "get", "8.8.8.8", "vrf", "wan-blue"]
    assert observation["status"] == "unverified" and observation["diagnostic_only"] is True
    assert observation["local_route_lookup"]["vrf_name"] == "wan-blue"


def test_local_route_lookup_never_certifies_a_wan_path(monkeypatch):
    monkeypatch.setattr("platform.system", lambda: "Linux")
    monkeypatch.setattr(outbound_probe_service, "_resolve_and_validate", lambda *_args: ["198.51.100.10"])

    def route_get(argv, timeout):
        assert argv == ["ip", "-j", "-4", "route", "get", "198.51.100.10", "from", "192.0.2.20"]
        return SimpleNamespace(returncode=0, stdout='[{"dev":"eth0","from":"192.0.2.20"}]')

    monkeypatch.setattr("core.subprocess_utils.run_console_command", route_get)
    context = {"target": {"host": "example.test"}, "route_mode": "source_ip", "source_ip": "192.0.2.20"}
    evidence = line_probe._build_route_evidence(context, line_probe._platform_path_observer(context))
    assert evidence["evidence_status"] == "unverified"
    assert evidence["reason_code"] == "local_route_lookup_only"
    assert evidence["local_route_lookup"]["local_interface"] == "eth0"


def test_queue_claim_fences_dead_worker_and_seals_missing_evidence(isolated_db):
    from database import get_db_connection

    _seed_line_probe_rows(links=("link-a",))
    slot = line_probe._slot_start()
    conn = get_db_connection()
    try:
        conn.execute(
            "INSERT INTO wan_probe_schedule_owners VALUES (?, ?, 'queue')", ("link-a", slot),
        )
        conn.commit()
        assert line_probe._load_contexts(conn, scheduled_at=slot) == []
        assert probe_queue.schedule_slot(slot) == 1
        assert probe_queue.schedule_slot(slot) == 0
        conn.execute(
            """UPDATE wan_probe_queue_tasks
               SET ready_at = clock_timestamp(), deadline_at = clock_timestamp() + INTERVAL '30 seconds'""",
        )
        conn.commit()

        old = probe_queue.claim_task()
        assert old is not None
        assert probe_queue.claim_task() is None
        conn.execute("UPDATE wan_probe_queue_tasks SET lease_until = clock_timestamp() - INTERVAL '1 second'")
        conn.commit()
        current = probe_queue.claim_task()
        assert current["claim_token"] != old["claim_token"]
        assert not probe_queue.commit_result(old, probe_queue._execution_error("late"))
        assert probe_queue.commit_result(current, probe_queue._execution_error("probe_unavailable"))
        assert probe_queue.seal_slots() == 1
        assert probe_queue.seal_slots() == 0
        assert probe_queue.commit_result(current, probe_queue._execution_error("lost_ack"))
        stored = conn.execute("SELECT status FROM wan_line_quality_slots WHERE link_id = 'link-a'").fetchone()
        assert stored["status"] == "unknown"
    finally:
        conn.close()


def test_queue_bulk_schedule_accepts_planned_context_scales(isolated_db, monkeypatch):
    _seed_line_probe_rows(links=("link-a",))
    slot = line_probe._slot_start()
    context = {
        "link_id": "link-a", "tenant_id": "tenant-probe",
        "endpoint_site_id": "lab", "target": {"host": "example.test"},
    }
    for offset, size in enumerate((300, 1_000, 3_000, 6_000)):
        contexts = [
            {**context, "binding_id": f"binding-{index}", "context_id": f"context-{index}"}
            for index in range(size)
        ]
        monkeypatch.setattr(line_probe, "_load_contexts", lambda *_args, **_kwargs: contexts)
        window = slot + timedelta(minutes=offset)
        assert probe_queue.schedule_slot(window) == size
        assert probe_queue.schedule_slot(window) == 0


def test_nqa_instances_record_only_new_measurements_for_current_generation(isolated_db):
    from database import get_db_connection
    from services.wan_circuit_service import get_wan_probe_history

    _seed_line_probe_rows(links=("link-a",))
    binding_id = wan_nqa_service.bind_instance(
        tenant_id="tenant-probe", link_id="link-a", adapter="cisco_echo", instance="12", target="198.51.100.10",
    )
    normalized = wan_nqa_service._normalize("cisco_echo", {
        "kind": "1", "protocol": "2", "sequence": "10000", "target": "0xc633640a", "outcome": "1", "rtt": "5",
    })
    assert normalized["rtt_ms"] == 5
    assert normalized["packet_loss_percent"] is None
    huawei = wan_nqa_service._normalize("huawei_icmp", {
        "kind": "6", "sequence": "9", "target": "0xc633640a", "outcome": "1", "sent": 5, "received": 0,
    })
    assert huawei["packet_loss_percent"] == 100
    conn = get_db_connection()
    try:
        now = datetime.now(timezone.utc) - timedelta(seconds=8)
        for elapsed, uptime, sequence in ((0, 101, 10000), (4, 105, 10400), (6, 107, 10400)):
            binding = dict(conn.execute("SELECT * FROM wan_nqa_bindings WHERE id = ?", (binding_id,)).fetchone())
            wan_nqa_service._record(
                conn, binding, {**normalized, "status": "observed", "uptime": uptime, "sequence": sequence},
                now + timedelta(seconds=elapsed),
            )
        assert conn.execute("SELECT COUNT(*) FROM wan_nqa_samples WHERE binding_id = ?", (binding_id,)).fetchone()[0] == 1
        result = wan_nqa_service.link_results(conn, "tenant-probe", "link-a")[0]
        assert result["fresh"] is True
        assert result["path_verified"] is False
        conn.commit()
        history = get_wan_probe_history("link-a", tenant_id="tenant-probe", source="nqa", series_id=binding_id, history_minutes=15)
        observed = [point for point in history["points"] if point.get("timestamp")]
        assert len(observed) == 1
        assert observed[0]["latency_ms"] == 5
        assert observed[0]["packet_loss_percent"] is None
        assert get_wan_probe_history("link-a", tenant_id="tenant-other", source="nqa", series_id=binding_id, history_minutes=15) is None
        binding = dict(conn.execute("SELECT * FROM wan_nqa_bindings WHERE id = ?", (binding_id,)).fetchone())
        wan_nqa_service._record(
            conn, binding, {**normalized, "status": "observed", "uptime": 10, "sequence": 500}, now + timedelta(seconds=7),
        )
        assert not wan_nqa_service.link_results(conn, "tenant-probe", "link-a")[0]["fresh"]
    finally:
        conn.close()


def test_h3c_nqa_reads_only_completed_statistics_windows(isolated_db, monkeypatch):
    from database import get_db_connection

    _seed_line_probe_rows(links=("link-a",))
    binding_id = wan_nqa_service.bind_instance(
        tenant_id="tenant-probe", link_id="link-a", adapter="h3c_icmp",
        instance="wan/link", target="198.51.100.10",
    )
    index = "3.119.97.110.4.108.105.110.107"
    stats = "1.3.6.1.4.1.25506.8.3.1.11.1"
    now = datetime(2026, 12, 8, 8, 0, tzinfo=timezone.utc)
    monkeypatch.setattr(wan_nqa_service, "_now", lambda: now)
    # Local DateAndTime values can be correlated when both values use the same device clock.
    completed = bytes.fromhex("07ea0c08073b0000")
    active = bytes.fromhex("07ea0c0808000000")

    async def walk(_host, _credential, oid, _port, **_kwargs):
        assert oid == f"{stats}.10"
        return [(f"{index}.40", completed), (f"{index}.41", active)]

    async def batch(_host, _credential, requested, _port, _version, *, binary_oids):
        assert f"{stats}.3.{index}.40" in binary_oids
        values = {
            "1.3.6.1.2.1.1.3.0": "20000",
            "1.3.6.1.2.1.25.1.2.0": "0x" + active.hex(),
            f"1.3.6.1.2.1.80.1.2.1.16.{index}": "1.3.6.1.2.1.80.3.1",
        }
        for suffix, stamp, received in ((40, completed, "0"), (41, active, "3")):
            values.update({
                f"{stats}.3.{index}.{suffix}": "0xc633640a",
                f"{stats}.6.{index}.{suffix}": "10",
                f"{stats}.7.{index}.{suffix}": received,
                f"{stats}.8.{index}.{suffix}": "5",
                f"{stats}.10.{index}.{suffix}": "0x" + stamp.hex(),
                f"{stats}.11.{index}.{suffix}": "60",
            })
        return {oid: values.get(oid) for oid in requested}

    monkeypatch.setattr(wan_nqa_service.snmp_service, "_snmp_bulk_walk_complete", walk)
    monkeypatch.setattr(wan_nqa_service.snmp_service, "_snmp_get_many_versioned", batch)
    monkeypatch.setattr("services.snmp_collection_policy_service.is_snmp_collection_enabled", lambda _: True)
    monkeypatch.setattr("services.vault_service.resolve_collector_credentials", lambda _: {
        "snmp": {"configured": True, "server": "192.0.2.1", "community": "fixture-only"},
    })
    binding = {"id": binding_id, "adapter": "h3c_icmp", "instance_id": "wan/link", "target_ip": "198.51.100.10"}
    device = {"id": "device-1"}
    result = asyncio.run(wan_nqa_service._read_device(device, [binding], asyncio.Semaphore(1)))[0]
    assert result["sequence"] == 40
    assert result["packet_loss_percent"] == 100
    assert result["rtt_ms"] is None
    assert result["sampled_at"] == now
    binding["target_ip"] = "198.51.100.11"
    assert asyncio.run(wan_nqa_service._read_device(device, [binding], asyncio.Semaphore(1)))[0]["status"] == "target_mismatch"

    conn = get_db_connection()
    try:
        for sequence in (39, 40, 40):
            stored = dict(conn.execute("SELECT * FROM wan_nqa_bindings WHERE id = ?", (binding_id,)).fetchone())
            wan_nqa_service._record(conn, stored, {**result, "sequence": sequence}, now)
        result = wan_nqa_service.link_results(conn, "tenant-probe", "link-a")[0]
        assert result["fresh"] is True and result["path_verified"] is False
        assert result["sample_time_source"] == "device_statistics_window_end"
        assert conn.execute("SELECT COUNT(*) FROM wan_nqa_samples WHERE binding_id = ?", (binding_id,)).fetchone()[0] == 1
    finally:
        conn.close()


def test_path_evidence_never_promotes_source_ip_configuration():
    result = line_probe._path_evidence(
        {
            "link_id": "link-a",
            "target_id": "target-a",
            "configuration_version": 1,
            "route_evidence_json": json.dumps({"evidence_status": "source_ip_configured_unverified"}),
        },
        context_version="ctxv-a",
        executor_id="executor-a",
    )
    assert result["status"] == "unverified"
    assert result["reason_code"] == "source_ip_only"


def test_verified_path_requires_every_active_identity_field():
    now = datetime.now(timezone.utc)
    identity = {
        "link_id": "link-a",
        "target_id": "target-a",
        "executor_id": "executor-a",
        "configuration_version": 1,
        "context_version": "ctxv-a",
        "binding_configuration_version": 2,
        "endpoint_id": "endpoint-a",
        "endpoint_version": 3,
        "measurement_binding_version": 2,
        "probe_scope": "access_segment",
        "endpoint_side": "A",
        "executor_type": "platform",
        "executor_registry_version": "1",
        "route_mode": "default",
        "source_interface_id": "interface-a",
        "vrf_name": "",
    }
    for missing in identity:
        evidence = _verified_route_evidence(now, identity)
        evidence.pop(missing)
        result = line_probe._path_evidence(
            {
                **identity,
                "route_evidence_json": json.dumps(evidence),
            },
            context_version="ctxv-a",
            executor_id="executor-a",
            now=now,
        )
        assert result["status"] == "invalid"
        assert result["reason_code"] == f"path_evidence_{missing}_missing"


def test_source_ip_evidence_and_probe_result_must_match_for_sla():
    now = datetime.now(timezone.utc)
    identity = {
        "link_id": "link-a",
        "target_id": "target-a",
        "executor_id": "executor-a",
        "configuration_version": 1,
        "context_version": "ctxv-a",
        "binding_configuration_version": 2,
        "endpoint_id": "endpoint-a",
        "endpoint_version": 3,
        "measurement_binding_version": 2,
        "probe_scope": "access_segment",
        "endpoint_side": "A",
        "executor_type": "platform",
        "executor_registry_version": "1",
        "route_mode": "source_ip",
        "source_interface_id": "interface-a",
        "vrf_name": "",
    }
    evidence = {**_verified_route_evidence(now, identity), "source_ip": "192.0.2.20"}
    binding = {
        **identity,
        "route_evidence_json": json.dumps(evidence),
        "source_ip": "192.0.2.20",
    }
    result = line_probe._path_evidence(
        binding,
        context_version="ctxv-a",
        executor_id="executor-a",
        route_mode="source_ip",
        source_ip="192.0.2.20",
        now=now,
    )
    assert result["status"] == "verified"

    mismatched = dict(evidence, source_ip="192.0.2.21")
    binding["route_evidence_json"] = json.dumps(mismatched)
    result = line_probe._path_evidence(
        binding,
        context_version="ctxv-a",
        executor_id="executor-a",
        route_mode="source_ip",
        source_ip="192.0.2.20",
        now=now,
    )
    assert result["status"] == "invalid"
    assert result["reason_code"] == "path_evidence_source_ip_mismatch"

    missing_source = dict(evidence)
    missing_source.pop("source_ip")
    binding["route_evidence_json"] = json.dumps(missing_source)
    result = line_probe._path_evidence(
        binding,
        context_version="ctxv-a",
        executor_id="executor-a",
        route_mode="source_ip",
        source_ip="192.0.2.20",
        now=now,
    )
    assert result["status"] == "invalid"
    assert result["reason_code"] == "path_evidence_source_ip_missing"

    context = {
        "tenant_mismatch": False,
        "path_status": "verified",
        "path_reason": "path_verified",
        "context_id": "ctx-a",
        "context_version": "ctxv-a",
        "tenant_id": "tenant-a",
        "link_id": "link-a",
        "target_id": "target-a",
        "binding_configuration_version": 2,
        "configuration_version": 1,
        "policy_version": 1,
        "executor_id": "executor-a",
        "executor_type": "platform",
        "executor_registry_version": "1",
        "endpoint_id": "endpoint-a",
        "endpoint_version": 3,
        "measurement_binding_version": 2,
        "endpoint_side": "A",
        "probe_scope": "access_segment",
        "source_interface_id": "interface-a",
        "vrf_name": "",
        "target": {"id": "target-a", "probe_type": "ICMP_PING"},
        "target_name": "target-a",
        "target_host": "198.51.100.10",
        "protocol": "ICMP_PING",
        "route_mode": "source_ip",
        "source_ip": "192.0.2.20",
        "evidence_version": "ev-a",
        "path_evidence": evidence,
    }
    bad_execution = line_probe._execute_context(
        context,
        probe_runner=lambda target, source_ip=None: {
            "success": True,
            "source_ip_used": "192.0.2.21",
            "resolved_ip": "198.51.100.10",
            "sent_count": 1,
            "received_count": 1,
        },
    )
    assert bad_execution["execution_status"] == "unsupported"
    bad_sample = line_probe._sample_record(context, bad_execution, now)
    assert bad_sample["path_status"] == "invalid"
    assert bad_sample["sla_eligible"] is False

    good_execution = line_probe._execute_context(
        context,
        probe_runner=lambda target, source_ip=None: {
            "success": True,
            "source_ip_used": "192.0.2.20",
            "resolved_ip": "198.51.100.10",
            "sent_count": 1,
            "received_count": 1,
        },
    )
    good_sample = line_probe._sample_record(context, good_execution, now)
    assert good_execution["execution_status"] == "completed"
    assert good_sample["path_status"] == "verified"
    assert good_sample["sla_eligible"] is True

    for error in ("ICMP_TOOL_MISSING", "ICMP_PERMISSION_DENIED", "NETWORK_UNREACHABLE", "ICMP_EXECUTION_TIMEOUT"):
        execution = line_probe._execute_context(
            context,
            probe_runner=lambda target, source_ip=None: {"success": None, "error_type": error},
        )
        sample = line_probe._sample_record(context, execution, now)
        assert execution["error_type"] == error
        assert sample["success"] is None
        assert sample["sla_eligible"] is False
        assert line_probe._slot_for_contexts([context], [sample], slot_start=now)["status"] == "unknown"
        assert line_probe._live_probe_status([context], [sample], purpose="availability")[0] == "unknown"

    invalid_count_sample = line_probe._sample_record(
        context,
        {
            "execution_status": "completed",
            "success": True,
            "result": {
                "source_ip_used": "192.0.2.20",
                "resolved_ip": "198.51.100.10",
                "sent_count": 5,
                "received_count": 6,
                "packet_loss_percent": 40,
                "packet_loss_source": "packet_counts",
                "packet_loss_quality": "measured",
            },
        },
        now,
    )
    assert invalid_count_sample["sent_count"] is None
    assert invalid_count_sample["received_count"] is None
    assert invalid_count_sample["packet_loss_percent"] is None
    assert invalid_count_sample["packet_loss_source"] == "invalid_counts"
    assert invalid_count_sample["packet_loss_quality"] == "invalid"


def test_default_route_mode_ignores_conflicting_source_ip():
    calls: list[dict] = []

    def fake_probe(target):
        calls.append(target)
        return {"success": True, "sent_count": 1, "received_count": 1}

    context = {
        "tenant_mismatch": False,
        "path_status": "unverified",
        "path_reason": "source_ip_only",
        "target": {"id": "target-a", "host": "192.0.2.10", "probe_type": "ICMP_PING"},
        "route_mode": "default",
        "source_ip": "192.0.2.20",
    }
    execution = line_probe._execute_context(context, probe_runner=fake_probe)
    assert execution["execution_status"] == "completed"
    assert calls == [context["target"]]


def test_unsupported_probe_path_cannot_be_sla_eligible():
    context = {
        "tenant_mismatch": False,
        "path_status": "verified",
        "path_reason": "path_verified",
        "target": {"id": "target-a", "host": "example.test", "probe_type": "DNS_RESOLVE"},
        "route_mode": "source_ip",
        "source_ip": "192.0.2.20",
    }
    execution = line_probe._execute_context(
        context,
        probe_runner=lambda target, source_ip=None: {
            "unsupported": True,
            "error_type": "SOURCE_BIND_UNSUPPORTED",
            "error_message": "cannot bind DNS resolver",
        },
    )
    assert execution["execution_status"] == "unsupported"
    assert execution["success"] is None


def test_non_availability_samples_are_retained_but_cannot_enter_availability_sla():
    now = datetime.now(timezone.utc)
    context = {
        "purpose": "application",
        "tenant_mismatch": False,
        "path_status": "verified",
        "path_reason": "path_verified",
        "context_id": "ctx-application",
        "context_version": "ctxv-application",
        "tenant_id": "tenant-a",
        "link_id": "link-a",
        "target_id": "target-a",
        "configuration_version": 1,
        "policy_version": 1,
        "executor_id": "executor-a",
        "target": {"id": "target-a", "probe_type": "HTTP_GET"},
        "target_name": "target-a",
        "target_host": "example.test",
        "route_mode": "default",
        "source_ip": "",
        "evidence_version": "ev-a",
        "path_evidence": {"evidence_ref": "route-proof"},
    }
    execution = line_probe._execute_context(
        context,
        probe_runner=lambda target: {"success": True, "sent_count": 1, "received_count": 1},
    )
    sample = line_probe._sample_record(context, execution, now)
    assert sample["purpose"] == "application"
    assert sample["sla_eligible"] is False

    availability_context = {**context, "purpose": "availability", "context_id": "ctx-availability"}
    availability_sample = {
        **sample,
        "purpose": "availability",
        "context_id": "ctx-availability",
        "path_status": "verified",
        "sla_eligible": True,
        "execution_status": "completed",
        "success": True,
    }
    slot = line_probe._slot_for_contexts(
        [availability_context, context],
        [availability_sample, sample],
        slot_start=now,
    )
    assert slot["sample_count"] == 1
    assert slot["status"] == "up"


def test_expired_verified_path_is_invalid():
    now = datetime.now(timezone.utc)
    result = line_probe._path_evidence(
        {
            "link_id": "link-a",
            "target_id": "target-a",
            "configuration_version": 1,
            "route_evidence_json": json.dumps(
                {
                    "status": "verified",
                    "verified_at": (now - timedelta(hours=25)).isoformat(),
                    "expires_at": (now - timedelta(hours=1)).isoformat(),
                    "evidence_ref": "route-proof-1",
                }
            ),
        },
        context_version="ctxv-a",
        executor_id="executor-a",
        now=now,
    )
    assert result["status"] == "invalid"
    assert result["reason_code"] == "path_evidence_expired"


def test_unknown_slot_can_still_prove_availability_breach():
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    activation = now - timedelta(minutes=3)

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def fetchall(self):
            return self.rows

    class FakeConnection:
        def execute(self, sql, params=()):
            normalized = " ".join(sql.split())
            if normalized.startswith("SELECT id, tenant_id, configuration_version, created_at, site_id, device_id FROM wan_links"):
                return Result([{
                    "id": "link-a",
                    "tenant_id": "tenant-a",
                    "configuration_version": 1,
                    "created_at": activation.isoformat(),
                    "site_id": "site-a",
                    "device_id": "device-a",
                }])
            if normalized.startswith("SELECT policy_version, policy_json, updated_at FROM wan_link_sla_policies"):
                return Result([{
                    "policy_version": 1,
                    "policy_json": {"availability_target_pct": 99.9, "minimum_coverage_pct": 0},
                    "updated_at": activation.isoformat(),
                }])
            if "FROM wan_link_sla_policy_history" in normalized:
                return Result([])
            if "FROM wan_line_quality_slots" in normalized:
                return Result([
                    {
                        "slot_start": activation.isoformat(),
                        "slot_end": (activation + timedelta(minutes=1)).isoformat(),
                        "status": "down",
                        "updated_at": activation.isoformat(),
                        "configuration_version": 1,
                        "policy_version": 1,
                        "evidence_refs": [],
                    },
                    {
                        "slot_start": (activation + timedelta(minutes=1)).isoformat(),
                        "slot_end": (activation + timedelta(minutes=2)).isoformat(),
                        "status": "unknown",
                        "updated_at": (activation + timedelta(minutes=1)).isoformat(),
                        "configuration_version": 1,
                        "policy_version": 1,
                        "evidence_refs": [],
                    },
                ])
            if normalized.startswith("SELECT scheduled_at FROM wan_line_probe_samples"):
                return Result([])
            raise AssertionError(normalized)

    result = line_probe._calculate_sla(
        FakeConnection(),
        "link-a",
        tenant_id="tenant-a",
        window="24h",
        now=now,
    )
    assert result["upper"] == round(2 / 3 * 100, 6)
    assert result["slot_stats"]["unknown"] == 2
    assert result["status"] == "breached"
    assert result["reason_code"] == "availability_upper_below_target"


def test_maintenance_exclusion_removes_only_matching_eligible_seconds():
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
    activation = now - timedelta(minutes=3)

    class Result:
        def __init__(self, rows):
            self.rows = rows

        def fetchone(self):
            return self.rows[0] if self.rows else None

        def fetchall(self):
            return self.rows

    class FakeConnection:
        def execute(self, sql, params=()):
            normalized = " ".join(sql.split())
            if normalized.startswith("SELECT id, tenant_id, configuration_version, created_at, site_id, device_id FROM wan_links"):
                return Result([{"id": "link-a", "tenant_id": "tenant-a", "configuration_version": 1, "created_at": activation, "site_id": "site-a", "device_id": "device-a"}])
            if normalized.startswith("SELECT policy_version, policy_json, updated_at FROM wan_link_sla_policies"):
                return Result([{"policy_version": 1, "policy_json": {"availability_target_pct": 99.9, "minimum_coverage_pct": 99, "maintenance_excluded": True}, "updated_at": activation}])
            if "FROM wan_link_sla_policy_history" in normalized:
                return Result([(activation,)])
            if normalized.startswith("SELECT group_id FROM wan_link_group_members"):
                return Result([])
            if normalized.startswith("SELECT * FROM wan_maintenance_windows"):
                return Result([{
                    "link_id": "link-a", "site_id": "", "device_id": "", "link_group_id": "",
                    "starts_at": activation + timedelta(minutes=1),
                    "ends_at": activation + timedelta(minutes=2), "recurrence": "once", "timezone": "UTC",
                }])
            if "FROM wan_line_quality_slots" in normalized:
                return Result([
                    {"slot_start": activation, "slot_end": activation + timedelta(minutes=1), "status": "up", "updated_at": activation, "configuration_version": 1, "policy_version": 1, "evidence_refs": []},
                    {"slot_start": activation + timedelta(minutes=2), "slot_end": activation + timedelta(minutes=3), "status": "up", "updated_at": activation + timedelta(minutes=2), "configuration_version": 1, "policy_version": 1, "evidence_refs": []},
                ])
            if normalized.startswith("SELECT scheduled_at FROM wan_line_probe_samples"):
                return Result([])
            raise AssertionError(normalized)

    result = line_probe._calculate_sla(FakeConnection(), "link-a", tenant_id="tenant-a", window="24h", now=now)
    assert result["status"] == "met"
    assert result["observed"] == 100.0
    assert result["coverage"] == 100.0
    assert result["slots"] == 2
    assert result["slot_stats"]["unknown"] == 0
    assert result["slot_stats"]["maintenance_excluded_seconds"] == 60
    assert result["slot_stats"]["fully_excluded_slots"] == 1


def test_recurring_maintenance_expands_in_its_configured_timezone():
    start = datetime(2026, 10, 24, 20, 0, tzinfo=timezone.utc)
    end = start + timedelta(hours=27)

    class Result:
        def __init__(self, rows=None):
            self.rows = rows or []

        def fetchall(self):
            return self.rows

    window = {
        "link_id": "", "site_id": "site-a", "device_id": "", "link_group_id": "",
        "starts_at": "2026-10-24T23:00:00+02:00", "ends_at": "2026-10-25T00:00:00+02:00",
        "recurrence": "daily", "timezone": "Europe/Paris",
    }

    class FakeConnection:
        def execute(self, sql, params=()):
            normalized = " ".join(sql.split())
            if normalized.startswith("SELECT group_id FROM wan_link_group_members"):
                return Result()
            return Rows([window])

    class Rows(Result):
        def fetchall(self):
            return [window]

    intervals = line_probe._maintenance_intervals(
        FakeConnection(), {"id": "link-a", "site_id": "site-a", "device_id": "device-a"}, start=start, end=end,
    )
    assert len(intervals) == 2
    assert all((right - left) == timedelta(hours=1) for left, right in intervals)
    assert intervals[0][0] == datetime(2026, 10, 24, 21, 0, tzinfo=timezone.utc)
    assert intervals[1][0] == datetime(2026, 10, 25, 22, 0, tzinfo=timezone.utc)


def test_same_target_bound_to_two_links_has_isolated_contexts_and_unknown_sla(isolated_db, monkeypatch):
    from services.wan_circuit_service import get_wan_circuit, get_wan_probe_history

    _seed_line_probe_rows()
    calls: list[str] = []

    def fake_probe(target):
        calls.append(str(target["id"]))
        return {"success": True, "latency_ms": 4.0, "sent_count": 5, "received_count": 5}

    scheduled_at = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=1)
    result = line_probe.run_wan_line_probe_once(scheduled_at=scheduled_at, probe_runner=fake_probe)
    assert result["status"] == "completed"
    assert calls == ["shared-target", "shared-target"]

    from database import get_db_connection

    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT link_id, target_id, context_id, success, sent_count, received_count FROM wan_line_probe_samples ORDER BY link_id"
        ).fetchall()
        assert len(rows) == 2
        assert {row[0] for row in rows} == {"link-a", "link-b"}
        assert len({row[2] for row in rows}) == 2
        assert all(row[3] is True and row[4] == 5 and row[5] == 5 for row in rows)
        slots = conn.execute("SELECT link_id, status, reason_code FROM wan_line_quality_slots ORDER BY link_id").fetchall()
        assert [(row[0], row[1]) for row in slots] == [("link-a", "unknown"), ("link-b", "unknown")]
        assert all(row[2] == "path_evidence_unavailable" for row in slots)
    finally:
        conn.close()

    for link_id in ("link-a", "link-b"):
        evidence = get_wan_circuit(link_id, tenant_id="tenant-probe", include_probe_evidence=True)["probe_samples"]
        assert len(evidence) == 1
        assert evidence[0]["context_id"] == next(row[2] for row in rows if row[0] == link_id)
        assert evidence[0]["sent_count"] == 5
        assert evidence[0]["path_status"] != "verified"
        ctx_id = evidence[0]["context_id"]
        history = get_wan_probe_history(link_id, tenant_id="tenant-probe", source="probe", series_id=ctx_id, history_minutes=15)
        assert len(history["points"]) == 15
        assert [point["latency_ms"] for point in history["points"] if "latency_ms" in point] == [4.0]
        other_link = "link-b" if link_id == "link-a" else "link-a"
        assert get_wan_probe_history(other_link, tenant_id="tenant-probe", source="probe", series_id=ctx_id, history_minutes=15) is None
        sla = line_probe.get_wan_line_sla(link_id, tenant_id="tenant-probe", window="24h")
        assert sla is not None
        assert sla["status"] == "insufficient_data"
        assert sla["observed"] is None
        assert sla["coverage"] == 0.0
        assert sla["slot_stats"]["unknown"] == sla["slots"]
        assert sla["slot_stats"]["missing_slots"] >= 1


def test_slot_bounds_are_reported_from_up_down_unknown_slots(isolated_db):
    from database import get_db_connection

    _seed_line_probe_rows(links=("link-a",))
    now = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=3)
    conn = get_db_connection()
    try:
        for index, status in enumerate(("up", "down", "unknown")):
            start = now + timedelta(minutes=index)
            conn.execute(
                """
                INSERT INTO wan_line_quality_slots (
                    id, tenant_id, link_id, slot_start, slot_end,
                    configuration_version, policy_version, context_ids,
                    context_versions, status, reason_code, reason,
                    evidence_refs, sample_count, eligible_sample_count,
                    sent_count, received_count, coverage_percent,
                    algorithm_version
                ) VALUES (?, ?, ?, ?, ?, 1, 1, ?::jsonb, ?::jsonb, ?, '', '',
                          ?::jsonb, 1, 1, 5, 5, ?, ?)
                """,
                (f"slot-{index}", "tenant-probe", "link-a", start.isoformat(), (start + timedelta(minutes=1)).isoformat(),
                 json.dumps([f"ctx-{index}"]), json.dumps([f"version-{index}"]), status, json.dumps([]), 100.0, line_probe.SLA_ALGORITHM_VERSION),
            )
        conn.commit()
    finally:
        conn.close()

    sla = line_probe.get_wan_line_sla("link-a", tenant_id="tenant-probe", window="24h", persist_snapshot=False)
    assert sla is not None
    assert sla["observed"] == 50.0
    assert sla["lower"] == round(1 / 3 * 100, 6)
    assert sla["upper"] == round(2 / 3 * 100, 6)
    assert sla["coverage"] == round(2 / 3 * 100, 6)
    assert sla["status"] == "breached"


def test_endpoint_snapshot_change_invalidates_existing_probe_context(isolated_db):
    from database import get_db_connection

    _seed_line_probe_rows(links=("link-a",))
    conn = get_db_connection()
    try:
        conn.execute(
            "UPDATE wan_link_endpoints SET binding_version = 2 WHERE id = ?",
            ("endpoint-1",),
        )
        contexts = line_probe._load_contexts(conn, link_id="link-a", tenant_id="tenant-probe")
    finally:
        conn.close()

    assert len(contexts) == 1
    assert contexts[0]["path_status"] == "invalid"
    assert contexts[0]["path_reason_code"] == "endpoint_binding_snapshot_stale"


def test_cmdb_device_site_change_invalidates_verified_route_context(isolated_db):
    from database import get_db_connection

    _seed_line_probe_rows(links=("link-a",))
    now = datetime.now(timezone.utc)
    conn = get_db_connection()
    try:
        node = dict(conn.execute(
            "SELECT id, capabilities_json FROM outbound_probe_nodes WHERE node_name = 'platform-server'"
        ).fetchone())
        capabilities = dict(node["capabilities_json"])
        capabilities["path_verification"] = True
        conn.execute(
            "UPDATE outbound_probe_nodes SET capabilities_json = ?::jsonb WHERE id = ?",
            (json.dumps(capabilities), node["id"]),
        )
        context = line_probe._load_contexts(conn, link_id="link-a", tenant_id="tenant-probe")[0]
        identity = {
            key: context[key]
            for key in (
                "link_id", "target_id", "executor_id", "configuration_version", "context_version",
                "binding_configuration_version", "endpoint_id", "endpoint_version",
                "measurement_binding_version", "probe_scope", "endpoint_side", "executor_type",
                "executor_registry_version", "route_mode", "source_interface_id", "vrf_name",
            )
        }
        evidence = _verified_route_evidence(now, identity)
        evidence["egress_interface_id"] = "interface-1"
        conn.execute(
            "UPDATE wan_probe_bindings SET route_evidence_json = ?::jsonb WHERE id = ?",
            (json.dumps(evidence), "binding-1"),
        )
        before_move = line_probe._load_contexts(conn, link_id="link-a", tenant_id="tenant-probe")[0]
        conn.execute(
            "INSERT INTO tenants (id, name) VALUES (?, ?) ON CONFLICT(id) DO NOTHING",
            ("tenant-probe", "Probe"),
        )
        conn.execute(
            "INSERT INTO sites (id, site_code, site_name, tenant_id) VALUES (?, ?, ?, ?)",
            ("site-line-new", "SITE-LINE-NEW", "Site line new", "tenant-probe"),
        )
        conn.execute("UPDATE devices SET site_id = ? WHERE id = ?", ("site-line-new", "device-1"))
        after_move = line_probe._load_contexts(conn, link_id="link-a", tenant_id="tenant-probe")[0]
    finally:
        conn.close()

    assert before_move["path_status"] == "verified"
    assert after_move["context_version"] != before_move["context_version"]
    assert after_move["path_status"] == "invalid"
    assert after_move["path_reason_code"] == "path_evidence_context_version_mismatch"
