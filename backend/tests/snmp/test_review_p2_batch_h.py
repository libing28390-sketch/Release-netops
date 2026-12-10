"""Regression tests for code review P2 batch H (import and code hygiene: #17 #18 #27 #28 #29 #47 #48)."""

from __future__ import annotations

import inspect

from services import snmp_import_identification_service as importer


# --------------------------------------------------------------------- #27
def test_vault_backed_device_uses_collector_credential_resolver(monkeypatch) -> None:
    from services import vault_service

    calls: list[dict] = []

    def resolve(device):
        calls.append(device)
        return {"snmp": {
            "version": "3", "server": "192.0.2.50", "port": 1161, "username": "probe",
            "security_level": "authPriv", "auth_protocol": "SHA", "auth_password": "a" * 12,
            "priv_protocol": "AES", "priv_password": "p" * 12, "context_name": "ctx",
            "configuration_error": "",
        }}

    monkeypatch.setattr(vault_service, "resolve_collector_credentials", resolve)

    class NoTableConn:
        def execute(self, *_args, **_kwargs):
            raise AssertionError("vault devices must not read the local credentials table")

    settings, error = importer._resolve_probe_settings(
        NoTableConn(), {"id": "dev-v", "credential_source": "vault", "snmp_credential_id": "cred-1"}, False,
    )
    assert error == ""
    assert calls and settings["version"] == "3"
    assert settings["username"] == "probe" and settings["auth_method"] == "sha1" and settings["priv_method"] == "aes"
    assert settings["server"] == "192.0.2.50" and settings["port"] == 1161


def test_vault_v2c_without_community_reports_missing(monkeypatch) -> None:
    from services import vault_service

    monkeypatch.setattr(vault_service, "resolve_collector_credentials", lambda _d: {"snmp": {"version": "2c", "community": ""}})
    settings, error = importer._resolve_probe_settings(None, {"credential_source": "vault"}, True)
    assert settings is None and error == "missing_credentials"


# --------------------------------------------------------------------- #28
def test_import_model_probe_concurrency_is_configurable(monkeypatch) -> None:
    from api import assets

    monkeypatch.delenv("ASSET_IMPORT_MODEL_PROBE_CONCURRENCY", raising=False)
    assert assets._import_model_probe_concurrency() == 4
    monkeypatch.setenv("ASSET_IMPORT_MODEL_PROBE_CONCURRENCY", "99")
    assert assets._import_model_probe_concurrency() == 16
    monkeypatch.setenv("ASSET_IMPORT_MODEL_PROBE_CONCURRENCY", "x")
    assert assets._import_model_probe_concurrency() == 4
    assert "Semaphore(1)" not in inspect.getsource(assets).split("model_semaphore = ", 1)[1][:40]


# --------------------------------------------------------------- #29 / #47
def test_platform_binding_uses_persisted_platform_and_asset_lock_comes_first() -> None:
    source = inspect.getsource(importer._identify_imported_device_core)
    assert "platform=next_platform or detected_platform" in source
    asset_lock = source.index("FROM physical_assets WHERE id = ? FOR UPDATE")
    device_lock = source.index("FROM devices WHERE id = ? FOR UPDATE")
    assert asset_lock < device_lock


# --------------------------------------------------------------------- #48
def test_chassis_model_normalization_accepts_the_real_vendor() -> None:
    from services import snmp_entity_model_service as entity

    assert "vendor" in inspect.signature(entity.read_chassis_model).parameters


# --------------------------------------------------------------------- #18
def test_interface_unsupported_status_is_recorded_once_per_interval(monkeypatch) -> None:
    from services import background_monitor_service as bms

    monkeypatch.setattr(bms, "_INTERFACE_UNSUPPORTED_LAST_RECORDED", {})
    monkeypatch.delenv("INTERFACE_UNSUPPORTED_RECORD_INTERVAL_SECONDS", raising=False)
    assert bms._interface_unsupported_record_due("dev-18") is True
    assert bms._interface_unsupported_record_due("dev-18") is False
    assert bms._interface_unsupported_record_due("dev-other") is True


# --------------------------------------------------------------------- #17
def test_hardware_sampling_has_no_mock_detection_branch() -> None:
    from services import snmp_hardware_poller_service as poller

    source = inspect.getsource(poller.collect_device_hardware)
    assert "active_mocked" not in source and "reprobe_mocked" not in source
