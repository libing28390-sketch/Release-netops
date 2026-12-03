from __future__ import annotations

from datetime import datetime, timedelta, timezone
import socket
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api import pam as pam_api
from api import remote_desktop
from database.migrations.m0358_pam_access_endpoints import upgrade
from services import pam_access_endpoints
from services import vault_service


class _Result:
    def __init__(self, rows=(), rowcount=0):
        self.rows = list(rows)
        self.rowcount = rowcount

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def fetchall(self):
        return list(self.rows)


class _Recorder:
    def __init__(self):
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append((statement, params))


def test_m0358_is_postgresql_only_and_adds_endpoint_and_idempotency_schema():
    cursor = _Recorder()

    upgrade(cursor, use_pg=True)
    sql = "\n".join(statement for statement, _params in cursor.statements)

    assert "asset_ssh_access_profiles" in sql
    assert "target_host TEXT NOT NULL DEFAULT ''" in sql
    assert "DROP CONSTRAINT IF EXISTS asset_remote_desktop_profiles_asset_protocol_key" in sql
    assert "client_request_fingerprint" in sql
    assert "uq_pam_sessions_client_request" in sql

    with pytest.raises(RuntimeError, match="PostgreSQL"):
        upgrade(_Recorder(), use_pg=False)


@pytest.mark.parametrize(
    "host",
    ["127.0.0.1", "0.0.0.0", "224.0.0.1", "169.254.10.20", "::ffff:127.0.0.1", "localhost"],
)
def test_target_host_rejects_loopback_special_and_link_local_addresses(host):
    with pytest.raises(HTTPException):
        pam_access_endpoints.normalize_target_host(host)


def test_target_host_allows_private_management_addresses_and_dns_names():
    assert pam_access_endpoints.normalize_target_host("10.10.4.8") == "10.10.4.8"
    assert pam_access_endpoints.normalize_target_host("idrac-01.ops.example") == "idrac-01.ops.example"


def test_target_dns_resolution_pins_allowed_ip_and_rejects_prohibited_answers(monkeypatch):
    def answer(address):
        return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 0))

    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [answer("10.40.0.12")])
    assert pam_access_endpoints.resolve_allowed_target_ip("idrac-01.ops.example") == "10.40.0.12"

    monkeypatch.setattr(socket, "getaddrinfo", lambda *_args, **_kwargs: [answer("10.40.0.12"), answer("169.254.1.1")])
    with pytest.raises(HTTPException, match="prohibited"):
        pam_access_endpoints.resolve_allowed_target_ip("idrac-01.ops.example")


def test_authorize_pam_session_create_reuses_the_callers_connection(monkeypatch):
    calls = []
    conn = object()
    monkeypatch.setattr(
        pam_api,
        "enforce_resource_scope",
        lambda _user, _resource, _action, **kwargs: calls.append(kwargs.get("conn")),
    )

    pam_api._authorize_pam_session_create(
        {"role": "Operator"}, {"site_id": "site-1"}, {"device_group_id": "group-1"}, conn=conn,
    )

    assert calls == [conn, conn]


def test_scope_projection_matches_tenant_site_and_device_group_rules(monkeypatch):
    scope = SimpleNamespace(
        tenant_id="tenant-a",
        site_ids=("site-a",),
        device_group_ids=("group-b",),
    )
    assert pam_access_endpoints._access_scope_allows(
        {"role": "Operator", "tenant_id": "tenant-a"}, scope,
        tenant_id="tenant-a", site_id="site-a", device_group_id="other",
    )
    assert pam_access_endpoints._access_scope_allows(
        {"role": "Operator", "tenant_id": "tenant-a"}, scope,
        tenant_id="tenant-a", site_id="other", device_group_id="group-b",
    )
    assert not pam_access_endpoints._access_scope_allows(
        {"role": "Operator", "tenant_id": "tenant-a"}, scope,
        tenant_id="tenant-a", site_id="other", device_group_id="other",
    )

    monkeypatch.setattr(pam_access_endpoints, "TENANT_ISOLATION_ENABLED", True)
    unrestricted_scope = SimpleNamespace(tenant_id=None, site_ids=None, device_group_ids=None)
    assert not pam_access_endpoints._access_scope_allows(
        {"role": "Operator", "tenant_id": ""}, unrestricted_scope,
        tenant_id="tenant-a", site_id="site-a", device_group_id="group-b",
    )
    assert pam_access_endpoints._access_scope_allows(
        {"role": "Administrator", "tenant_id": ""}, unrestricted_scope,
        tenant_id="tenant-a", site_id="site-a", device_group_id="group-b",
    )
    assert pam_access_endpoints._access_scope_allows(
        {"role": "Operator", "tenant_id": ""},
        SimpleNamespace(tenant_id="tenant-a", site_ids=("site-a",), device_group_ids=()),
        tenant_id="", site_id="site-a", device_group_id="",
    )


class _NoQuery:
    def execute(self, *_args, **_kwargs):
        raise AssertionError("credential resolution unexpectedly queried the database")


def test_device_credential_resolver_uses_preloaded_asset_and_credential_rows(monkeypatch):
    monkeypatch.setattr("core.crypto.decrypt_credential", lambda value: value or "")
    result = vault_service.resolve_device_credentials(
        {
            "id": "device-1", "asset_id": "asset-1", "credential_source": "local",
            "credential_id": "cred-normal", "admin_credential_id": "cred-admin",
            "hostname": "router-1",
        },
        conn=_NoQuery(),
        asset_data={"id": "asset-1", "auth_model": "dual"},
        credential_map={
            "cred-normal": {
                "id": "cred-normal", "account_role": "normal", "credential_name": "shared-normal",
                "username": "operator", "encrypted_password": "normal-password",
            },
            "cred-admin": {
                "id": "cred-admin", "account_role": "admin", "credential_name": "shared-admin",
                "username": "admin", "encrypted_password": "admin-password",
            },
        },
        credential_reference_counts={"cred-normal": 2, "cred-admin": 2},
        vault_credentials={},
    )

    assert result["normal_username"] == "operator"
    assert result["normal_password"] == "normal-password"
    assert result["admin_username"] == "admin"
    assert result["admin_password"] == "admin-password"


class _ProfileLookup:
    def __init__(self, rows):
        self.rows = list(rows)

    def execute(self, _statement, params):
        if len(params) == 3:
            profile_id, asset_id, protocol = params
            rows = [row for row in self.rows if row["id"] == profile_id and row["asset_id"] == asset_id and row["protocol"] == protocol]
            return _Result(rows)
        asset_id, protocol = params
        rows = [row for row in self.rows if row["asset_id"] == asset_id and row["protocol"] == protocol]
        return _Result(rows)


def test_protocol_only_remote_profile_is_compatible_only_when_unambiguous():
    one = {"id": "rdp-one", "asset_id": "asset-1", "protocol": "rdp", "enabled": True}
    assert remote_desktop._profile_for_session(_ProfileLookup([one]), "asset-1", protocol="rdp")["id"] == "rdp-one"

    two = {**one, "id": "rdp-two"}
    with pytest.raises(HTTPException) as ambiguous:
        remote_desktop._profile_for_session(_ProfileLookup([one, two]), "asset-1", protocol="rdp")
    assert ambiguous.value.status_code == 409

    with pytest.raises(HTTPException) as cross_asset:
        remote_desktop._profile_for_session(_ProfileLookup([one]), "asset-elsewhere", profile_id="rdp-one")
    assert cross_asset.value.status_code == 404


class _IdempotencyConnection:
    def __init__(self, row):
        self.row = row
        self.calls = []

    def execute(self, statement, params):
        self.calls.append((statement, params))
        if "pg_advisory_xact_lock" in statement:
            return _Result()
        if "FROM pam_sessions" in statement:
            return _Result([self.row] if params[0] == self.row["requester_username"] else [])
        raise AssertionError(f"Unexpected SQL: {statement}")


def test_request_fingerprint_binds_device_profile_level_and_reason():
    base = pam_access_endpoints.request_fingerprint(
        asset_id="asset-1", device_id="device-1", profile_id="rdp-1",
        protocol="rdp", access_level="normal", reason="maintenance",
    )
    assert base != pam_access_endpoints.request_fingerprint(
        asset_id="asset-1", device_id="device-2", profile_id="rdp-1",
        protocol="rdp", access_level="normal", reason="maintenance",
    )
    assert base != pam_access_endpoints.request_fingerprint(
        asset_id="asset-1", device_id="device-1", profile_id="rdp-2",
        protocol="rdp", access_level="normal", reason="maintenance",
    )
    assert base != pam_access_endpoints.request_fingerprint(
        asset_id="asset-1", device_id="device-1", profile_id="rdp-1",
        protocol="rdp", access_level="admin", reason="maintenance",
    )
    assert base != pam_access_endpoints.request_fingerprint(
        asset_id="asset-1", device_id="device-1", profile_id="rdp-1",
        protocol="rdp", access_level="normal", reason="different reason",
    )


def test_idempotency_replays_only_the_same_requester_and_fingerprint():
    fingerprint = "same-request-fingerprint"
    row = {
        "id": "session-1", "asset_id": "asset-1", "access_level": "normal",
        "session_kind": "remote_desktop", "status": "pending", "request_id": "server-req-1",
        "requester_username": "alice", "session_token": "ticket-token",
        "client_request_token": "", "client_request_fingerprint": fingerprint,
        "token_expires_at": datetime.now(timezone.utc) + timedelta(minutes=1),
        "token_consumed": 0, "target_ip": "192.0.2.10", "target_port": 3389,
        "remote_desktop_protocol": "rdp",
    }
    conn = _IdempotencyConnection(row)

    replay = pam_access_endpoints.find_idempotent_session(
        conn, username="alice", session_kind="remote_desktop",
        request_id="client-req-1", fingerprint=fingerprint,
    )
    assert replay["replay_token"] == "ticket-token"
    assert pam_access_endpoints.find_idempotent_session(
        conn, username="bob", session_kind="remote_desktop",
        request_id="client-req-1", fingerprint=fingerprint,
    ) is None

    with pytest.raises(HTTPException) as conflict:
        pam_access_endpoints.find_idempotent_session(
            conn, username="alice", session_kind="remote_desktop",
            request_id="client-req-1", fingerprint="different-fingerprint",
        )
    assert conflict.value.status_code == 409


class _TicketConnection:
    def __init__(self, session, profile):
        self.session = session
        self.profile = profile
        self.committed = False

    def execute(self, statement, _params):
        if "FROM pam_sessions" in statement:
            return _Result([self.session])
        if "FROM asset_remote_desktop_profiles" in statement:
            return _Result([self.profile])
        if statement.lstrip().startswith("UPDATE pam_sessions"):
            return _Result(rowcount=1)
        raise AssertionError(f"Unexpected SQL: {statement}")

    def commit(self):
        self.committed = True

    def rollback(self):
        return None

    def close(self):
        return None


def test_remote_desktop_ticket_uses_session_target_snapshot(monkeypatch):
    session = {
        "id": "session-rdp-1", "asset_id": "asset-1", "remote_desktop_requester_id": "user-1",
        "remote_desktop_profile_id": "rdp-profile-1", "remote_desktop_protocol": "rdp",
        "access_level": "normal", "token_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat(),
        "token_consumed": 0, "status": "pending", "target_ip": "192.0.2.10", "target_port": 3390,
    }
    # Current profile config has drifted. Only its enabled state and ID remain
    # relevant after issuance; its newer target must not redirect the ticket.
    profile = {
        "id": "rdp-profile-1", "asset_id": "asset-1", "protocol": "rdp",
        "enabled": True, "target_host": "192.0.2.20", "port": 3391,
    }
    conn = _TicketConnection(session, profile)
    monkeypatch.setattr(remote_desktop, "get_db_connection", lambda: conn)
    monkeypatch.setattr(remote_desktop, "_user_for_ticket", lambda *_args: {"username": "alice", "role": "Operator"})
    monkeypatch.setattr(remote_desktop, "load_asset", lambda *_args: {"id": "asset-1", "management_ip": "192.0.2.30"})
    monkeypatch.setattr(remote_desktop, "enforce_asset_scope", lambda *_args: None)
    monkeypatch.setattr(remote_desktop, "resolve_remote_desktop_credentials", lambda *_args: ("operator", "pw"))

    claimed = remote_desktop._claim_ticket("ticket-value", "lease-1")

    assert claimed["target_host"] == "192.0.2.10"
    assert claimed["session"]["target_port"] == 3390
    assert conn.committed


class _EndpointConnection:
    def __init__(self, assets, devices, ssh_profiles, remote_profiles, credentials):
        self.assets = assets
        self.devices = devices
        self.ssh_profiles = ssh_profiles
        self.remote_profiles = remote_profiles
        self.credentials = credentials
        self.credential_queries = 0
        self.reference_count_queries = 0
        self.profile_queries = 0

    def execute(self, statement, _params):
        if "FROM physical_assets pa" in statement:
            return _Result(self.assets)
        if "FROM devices WHERE asset_id = ANY" in statement:
            return _Result(self.devices)
        if "FROM asset_ssh_access_profiles" in statement:
            self.profile_queries += 1
            return _Result(self.ssh_profiles)
        if "FROM asset_web_access_profiles" in statement:
            self.profile_queries += 1
            return _Result([])
        if "FROM asset_remote_desktop_profiles" in statement:
            self.profile_queries += 1
            return _Result(self.remote_profiles)
        if "SELECT * FROM credentials WHERE id = ANY" in statement:
            self.credential_queries += 1
            return _Result(self.credentials)
        if "FROM (" in statement and "device_credential_refs" in statement:
            self.reference_count_queries += 1
            return _Result([])
        raise AssertionError(f"Unexpected SQL: {statement}")


def test_bulk_projection_batches_credentials_and_caches_profile_capabilities(monkeypatch):
    asset = {
        "id": "asset-1", "management_ip": "192.0.2.1", "site_id": "",
        "site_tenant_id": "", "tenant_id": "", "credential_id": "",
        "admin_credential_id": "",
    }
    device = {
        "id": "device-1", "asset_id": "asset-1", "ip_address": "192.0.2.2",
        "connection_method": "ssh", "management_port": 22, "credential_source": "local",
        "device_group_id": "group-allowed",
        "credential_id": "", "admin_credential_id": "", "snmp_credential_id": "",
    }
    ssh_profiles = [
        {"id": f"ssh-{index}", "asset_id": "asset-1", "profile_name": f"SSH {index}",
         "target_host": f"192.0.2.{10 + index}", "enabled": True, "port": 2200 + index}
        for index in range(2)
    ]
    remote_profiles = [
        {"id": f"rdp-{index}", "asset_id": "asset-1", "protocol": "rdp",
         "profile_name": f"RDP {index}", "target_host": "192.0.2.40", "enabled": True,
         "port": 3389 + index, "normal_credential_id": "cred-normal",
         "admin_credential_id": "cred-admin"}
        for index in range(4)
    ]
    credentials = [
        {"id": "cred-normal", "credential_type": "password", "account_role": "normal",
         "username": "operator", "encrypted_password": "cipher-normal"},
        {"id": "cred-admin", "credential_type": "password", "account_role": "admin",
         "username": "admin", "encrypted_password": "cipher-admin"},
    ]
    conn = _EndpointConnection([asset], [device], ssh_profiles, remote_profiles, credentials)
    resolver_calls = []
    remote_probe_calls = []

    monkeypatch.setattr(
        pam_access_endpoints, "allowed_resource_scope",
        lambda *_args: SimpleNamespace(site_ids=None, device_group_ids=None, tenant_id=None),
    )
    monkeypatch.setattr(pam_access_endpoints, "_admin_mfa_ready", lambda *_args: True)
    monkeypatch.setattr(
        pam_api, "_authorize_pam_session_create",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("per-asset authorization query used")),
    )
    monkeypatch.setattr(
        "services.vault_service.resolve_device_credentials",
        lambda device, **_kwargs: resolver_calls.append(device["id"]) or {
            "normal_username": "operator", "normal_password": "normal-pw",
            "admin_username": "admin", "admin_password": "admin-pw",
        },
    )
    monkeypatch.setattr(pam_access_endpoints, "_has_ssh_credentials", lambda *_args: True)
    monkeypatch.setattr(
        pam_access_endpoints, "_has_remote_desktop_credentials",
        lambda *_args, **_kwargs: remote_probe_calls.append((_args[3], _args[4])) or True,
    )

    rows = pam_access_endpoints.list_access_endpoints(
        conn, {"id": "user-1", "username": "alice", "role": "Operator"}, ["asset-1"],
    )

    assert len(rows) == 7  # primary SSH + two SSH + four RDP
    assert {row["port"] for row in rows if row["source_type"] == "ssh_profile"} == {2200, 2201}
    assert conn.credential_queries == 1
    assert conn.reference_count_queries == 1
    assert resolver_calls == ["device-1"]
    assert remote_probe_calls.count(("rdp", "normal")) == 1
    assert remote_probe_calls.count(("rdp", "admin")) == 1

    conn.profile_queries = 0
    monkeypatch.setattr(
        pam_access_endpoints, "allowed_resource_scope",
        lambda _conn, _user, resource, _action: SimpleNamespace(
            site_ids=() if resource == "asset" else None,
            device_group_ids=("group-allowed",) if resource == "asset" else None,
            tenant_id=None,
        ),
    )
    group_rows = pam_access_endpoints.list_access_endpoints(
        conn, {"id": "user-1", "username": "alice", "role": "Operator"}, ["asset-1"],
    )
    assert len(group_rows) == 7
    assert conn.profile_queries == 3

    conn.profile_queries = 0
    monkeypatch.setattr(
        pam_access_endpoints, "allowed_resource_scope",
        lambda _conn, _user, resource, _action: SimpleNamespace(
            site_ids=() if resource == "asset" else None,
            device_group_ids=("group-not-allowed",) if resource == "asset" else None,
            tenant_id=None,
        ),
    )
    assert pam_access_endpoints.list_access_endpoints(
        conn, {"id": "user-1", "username": "alice", "role": "Operator"}, ["asset-1"],
    ) == []
    assert conn.profile_queries == 0
