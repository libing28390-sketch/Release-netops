from __future__ import annotations


class _Cursor:
    def __init__(self, row=None):
        self._row = row

    def fetchone(self):
        return self._row

    def fetchall(self):
        return []


class _Connection:
    def __init__(self, select_row=None):
        self.select_row = select_row
        self.committed = False
        self.closed = False

    def execute(self, statement, _params=()):
        if "SELECT d.hostname" in statement:
            return _Cursor(self.select_row)
        return _Cursor()

    def commit(self):
        self.committed = True

    def rollback(self):
        return None

    def close(self):
        self.closed = True


def test_device_endpoint_invalidates_snmp_scope_only_after_commit(monkeypatch):
    from api import assets, devices
    from services import collector_sync_service, vlan_discovery_service

    connection = _Connection({
        "hostname": "edge-a",
        "asset_id": "",
        "vlan_site_scope": "site-a",
    })
    invalidations = []
    monkeypatch.setattr(devices, "get_db_connection", lambda: connection)
    monkeypatch.setattr(assets, "cleanup_device_fk_references", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        assets,
        "_invalidate_deleted_device_snmp_result_cache",
        lambda ids: invalidations.append((list(ids), connection.committed)),
    )
    monkeypatch.setattr(vlan_discovery_service, "sync_observed_vlans", lambda **_kwargs: None)
    monkeypatch.setattr(collector_sync_service, "trigger_async_monitoring_sync", lambda: None)
    monkeypatch.setattr(devices, "log_audit_event", lambda **_kwargs: None)

    result = devices.delete_device("device-a")

    assert result == {"status": "success"}
    assert invalidations == [(["device-a"], True)]
    assert connection.closed is True


def test_asset_delete_endpoint_invalidates_linked_device_after_commit(monkeypatch):
    from api import assets

    connection = _Connection()
    invalidations = []
    monkeypatch.setattr(assets, "get_db_connection", lambda: connection)
    monkeypatch.setattr(
        assets,
        "_delete_asset_in_connection",
        lambda _conn, _asset_id, _user: "device-from-asset",
    )
    monkeypatch.setattr(
        assets,
        "_invalidate_deleted_device_snmp_result_cache",
        lambda ids: invalidations.append((list(ids), connection.committed)),
    )
    monkeypatch.setattr(assets, "_trigger_asset_monitoring_sync", lambda: None)

    result = assets.delete_asset("asset-a", _user={})

    assert result == {"ok": True}
    assert invalidations == [(["device-from-asset"], True)]
    assert connection.closed is True


def test_batch_asset_delete_invalidates_only_committed_device_ids(monkeypatch):
    from api import assets

    connection = _Connection()
    invalidations = []
    monkeypatch.setattr(assets, "get_db_connection", lambda: connection)
    monkeypatch.setattr(
        assets,
        "_delete_asset_in_connection",
        lambda _conn, asset_id, _user: "device-a" if asset_id == "asset-a" else None,
    )
    monkeypatch.setattr(
        assets,
        "_invalidate_deleted_device_snmp_result_cache",
        lambda ids: invalidations.append((list(ids), connection.committed)),
    )
    monkeypatch.setattr(assets, "_trigger_asset_monitoring_sync", lambda: None)

    result = assets.batch_delete_assets(
        assets.BatchAssetDeleteRequest(asset_ids=["asset-a", "asset-without-device"]),
        _user={},
    )

    assert result["deleted"] == 2
    assert invalidations == [(["device-a"], True)]
    assert connection.closed is True


def test_asset_delete_helper_deletes_asset_row_before_returning_device_scope(monkeypatch):
    from api import assets

    class RecordingConnection:
        def __init__(self):
            self.statements = []

        def execute(self, statement, _params=()):
            self.statements.append(statement)
            if "SELECT pa.id, pa.site_id" in statement:
                return _Cursor({"id": "asset-a", "site_id": "site-a", "site_tenant_id": "tenant-a"})
            return _Cursor()

    connection = RecordingConnection()
    audited = []
    monkeypatch.setattr(assets, "_enforce_asset_row_scope", lambda *_args: None)
    monkeypatch.setattr(assets, "_delete_linked_device", lambda *_args: "device-a")
    monkeypatch.setattr(assets, "_cleanup_telemetry_fk_references", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(assets, "_audit_asset_event", lambda *_args, **kwargs: audited.append(kwargs))

    deleted_device_id = assets._delete_asset_in_connection(connection, "asset-a", user={})

    assert deleted_device_id == "device-a"
    assert any("DELETE FROM physical_assets WHERE id = ?" in sql for sql in connection.statements)
    assert audited and audited[0]["event_type"] == "asset.delete"
