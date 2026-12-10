"""PR04: probe targets are read purely, customer targets don't drive egress health,
private destinations need an approved policy (PROBE-01..04)."""
from __future__ import annotations

import uuid

import pytest

from database import get_db_connection
from services import outbound_probe_service as probes
from services import probe_policy_service as policies


@pytest.fixture(autouse=True)
def _fresh_policy_cache():
    probes.reset_policy_cache()
    yield
    probes.reset_policy_cache()


def _ids() -> set[str]:
    return {t["id"] for t in probes.list_outbound_targets()}


def test_probe01_defaults_seeded_once_and_deletion_sticks(isolated_db):
    assert {"default-aliyun-ping", "default-tencent-ping", "default-google-ping"} <= _ids()
    with get_db_connection() as conn:
        conn.execute("DELETE FROM outbound_probe_targets WHERE id = 'default-aliyun-ping'")
        conn.execute("UPDATE outbound_probe_targets SET enabled = FALSE, is_active = FALSE WHERE id = 'default-google-ping'")
        conn.commit()
        seeded = conn.execute("SELECT value FROM system_settings WHERE key = 'outbound_default_targets_seeded'").fetchone()
    assert seeded is not None
    # Listing (what every page load and the status endpoint do) must not re-create or re-enable anything.
    for _ in range(2):
        targets = {t["id"]: t for t in probes.list_outbound_targets(tenant_id="tenant-default")}
    assert "default-aliyun-ping" not in targets
    assert targets["default-google-ping"]["enabled"] is False
    assert targets["default-tencent-ping"]["purpose"] == "platform_egress"


def test_probe02_customer_target_purpose_and_bindings(isolated_db):
    item = probes.upsert_outbound_target({
        "target_name": "客户 A 公网", "host": "1.1.1.1", "probe_type": "ICMP_PING", "port": 0,
        "group_name": "business", "service_id": "svc-1", "customer_id": "cust-1",
    }, tenant_id="tenant-default")
    assert item["purpose"] == "customer_reachability"
    assert (item["service_id"], item["customer_id"]) == ("svc-1", "cust-1")
    egress = probes.upsert_outbound_target({
        "target_name": "平台出口", "host": "9.9.9.9", "probe_type": "ICMP_PING", "port": 0, "group_name": "domestic",
    }, tenant_id="tenant-default")
    assert egress["purpose"] == "platform_egress"
    with pytest.raises(ValueError):
        probes.normalize_target_payload({"target_name": "x", "host": "8.8.4.4", "purpose": "anything"})


@pytest.mark.parametrize("address", [
    "127.0.0.1", "::1", "169.254.169.254", "100.100.100.200", "0.0.0.0", "224.0.0.1",
    "255.255.255.255", "fe80::1", "::ffff:127.0.0.1", "::ffff:169.254.169.254",
])
def test_probe03_never_allowed_destinations(monkeypatch, address):
    monkeypatch.setenv("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "true")
    monkeypatch.setenv("OUTBOUND_PROBE_ALLOWED_CIDRS", "0.0.0.0/0,::/0")
    assert probes._is_allowed_ip(address) is False


def test_probe02_private_targets_need_env_and_policy(isolated_db, monkeypatch):
    monkeypatch.delenv("OUTBOUND_PROBE_ALLOWED_CIDRS", raising=False)
    monkeypatch.setenv("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "false")
    assert probes._is_allowed_ip("10.20.0.5") is False
    monkeypatch.setenv("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "true")
    assert probes._is_allowed_ip("10.20.0.5") is False  # no policy yet
    assert probes._is_allowed_ip("100.64.1.1") is False  # CGNAT is not public either

    created = policies.create_policy({"network": "10.20.0.0/24", "purpose": "customer_reachability"}, approved_by="root")
    assert probes._is_allowed_ip("10.20.0.5") is True
    assert probes._is_allowed_ip("::ffff:10.20.0.5") is True  # IPv4-mapped is normalised
    assert probes._is_allowed_ip("10.20.1.5") is False  # outside the approved prefix
    policies.disable_policy(created["id"])
    assert probes._is_allowed_ip("10.20.0.5") is False

    monkeypatch.setenv("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "false")
    policies.create_policy({"network": "10.30.0.0/24", "purpose": "wan_path"}, approved_by="root")
    assert probes._is_allowed_ip("10.30.0.5") is False  # env switch is the outer limit


@pytest.mark.parametrize("network", ["8.8.8.0/24", "10.0.0.0/8", "127.0.0.0/24", "169.254.0.0/16", "nonsense"])
def test_policy_rejects_public_huge_or_special_networks(isolated_db, network):
    with pytest.raises(ValueError):
        policies.create_policy({"network": network, "purpose": "wan_path"}, approved_by="root")


def test_policy_expiry(isolated_db, monkeypatch):
    monkeypatch.setenv("OUTBOUND_PROBE_ALLOW_PRIVATE_NETWORKS", "true")
    monkeypatch.delenv("OUTBOUND_PROBE_ALLOWED_CIDRS", raising=False)
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO probe_destination_policies (id, network, purpose, approved_by, expires_at) "
            "VALUES ('expired', '10.40.0.0/24', 'wan_path', 'root', now() - interval '1 minute')"
        )
        conn.commit()
    assert probes._is_allowed_ip("10.40.0.9") is False


def test_probe04_customer_failures_do_not_degrade_platform_egress(isolated_db, monkeypatch):
    with get_db_connection() as conn:
        conn.execute("DELETE FROM outbound_probe_targets")
        conn.commit()
    probes.upsert_outbound_target({"target_name": "egress", "host": "9.9.9.9", "probe_type": "ICMP_PING",
                                   "port": 0, "group_name": "domestic"}, tenant_id="tenant-default")
    probes.upsert_outbound_target({"target_name": "customer", "host": "1.1.1.1", "probe_type": "ICMP_PING",
                                   "port": 0, "group_name": "business"}, tenant_id="tenant-default")

    def fake_probe(target, **_kw):
        result = probes._base_result(target)
        result["success"] = target["purpose"] == "platform_egress"  # the customer rejects ICMP
        result["latency_ms"] = 10.0 if result["success"] else None
        return result

    monkeypatch.setattr(probes, "_probe_target", fake_probe)
    monkeypatch.setattr(probes, "_record_egress_event", lambda *a, **kw: {
        "public_ip": "1.0.0.1", "public_ip_changed": False, "public_ip_source": "test", "public_ip_verified": True,
    })
    monkeypatch.delenv("OUTBOUND_PROBE_EXPECTED_EGRESS_IP", raising=False)
    monkeypatch.delenv("OUTBOUND_PROBE_STATIC_EGRESS_IP", raising=False)
    probes.run_outbound_probe_once()
    with get_db_connection() as conn:
        run = conn.execute("SELECT raw_status, success_count, total_targets FROM outbound_probe_runs "
                           "ORDER BY finished_at DESC LIMIT 1").fetchone()
        stored = conn.execute("SELECT COUNT(*) AS n FROM outbound_probe_results WHERE run_id = "
                              "(SELECT id FROM outbound_probe_runs ORDER BY finished_at DESC LIMIT 1)").fetchone()
    assert run["raw_status"] == probes.STATUS_HEALTHY
    assert (run["success_count"], run["total_targets"]) == (1, 1)
    assert stored["n"] == 2  # the customer result is still recorded for its own view
