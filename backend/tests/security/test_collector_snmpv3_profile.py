from __future__ import annotations

import database.core as database_core
import pytest
from services import vault_service


def test_collector_credentials_resolve_bound_snmpv3_profile(monkeypatch) -> None:
    credential_row = {
        "id": "credential-v3",
        "credential_type": "snmpv3",
        "username": "poller-user",
        "snmp_server": "192.0.2.30",
        "snmp_community": "",
        "snmp_security_level": "authPriv",
        "snmp_auth_protocol": "SHA-256",
        "snmp_auth_password": "encrypted-auth",
        "snmp_priv_protocol": "AES",
        "snmp_priv_password": "encrypted-privacy",
        "snmp_context_name": "tenant-a",
    }

    class Result:
        def fetchone(self):
            return credential_row

    class Connection:
        def execute(self, sql, _params=()):
            if "SELECT * FROM credentials" in sql:
                return Result()
            raise AssertionError(f"Unexpected query: {sql}")

        def close(self):
            pass

    monkeypatch.setattr(database_core, "get_db_connection", lambda: Connection())
    monkeypatch.setattr(
        "core.crypto.decrypt_credential",
        lambda value: {
            "encrypted-auth": "synthetic-auth-key",
            "encrypted-privacy": "synthetic-privacy-key",
        }.get(value, ""),
    )

    resolved = vault_service.resolve_collector_credentials({
        "id": "device-v3",
        "ip_address": "192.0.2.30",
        "snmp_credential_id": "credential-v3",
    })

    assert resolved["snmp"] == {
        "version": "3",
        "server": "192.0.2.30",
        "community": "",
        "port": 161,
        "credential_type": "snmpv3",
        "username": "poller-user",
        "security_level": "authPriv",
        "auth_protocol": "SHA-256",
        "auth_password": "synthetic-auth-key",
        "priv_protocol": "AES",
        "priv_password": "synthetic-privacy-key",
        "context_name": "tenant-a",
        "configured": True,
        "configuration_error": "",
    }


@pytest.mark.parametrize(
    ("overrides", "expected_error"),
    [
        ({"username": ""}, "username_missing"),
        ({"security_level": "authNoPrivOrSomething"}, "security_level_invalid"),
        ({"auth_password": ""}, "auth_password_missing"),
        ({"auth_protocol": "unsupported"}, "auth_protocol_unsupported"),
        ({"priv_password": ""}, "priv_password_missing"),
        ({"priv_protocol": "unsupported"}, "priv_protocol_unsupported"),
        ({"security_level": "noAuthNoPriv", "username": "poller-user"}, ""),
    ],
)
def test_snmpv3_profile_validation_requires_fields_for_selected_security_level(overrides, expected_error) -> None:
    profile = {
        "version": "3",
        "username": "poller-user",
        "security_level": "authPriv",
        "auth_protocol": "SHA-256",
        "auth_password": "synthetic-auth-key",
        "priv_protocol": "AES",
        "priv_password": "synthetic-privacy-key",
    }
    profile.update(overrides)

    assert vault_service.snmpv3_profile_configuration_error(profile) == expected_error
