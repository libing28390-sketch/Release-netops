from __future__ import annotations

import sqlite3
import uuid

import pytest

from ai.security.provider_proxy import ProviderProxyStorageError, resolve_provider_proxy_url
from core.config import settings
from database.core import get_db_connection
from database.migrations import m0350_ai_provider_proxy_auth as migration


_MASTER_KEY = "m0350-provider-proxy-master-secret-123"


def _configure_master_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", _MASTER_KEY, raising=False)
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ENCRYPTION_KEYS", "", raising=False)
    monkeypatch.setenv("AI_PROVIDER_KEY_ENCRYPTION_KEYS", "")


def _clear_master_key(monkeypatch) -> None:
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "change-me-to-a-random-secret", raising=False)
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ENCRYPTION_KEYS", "", raising=False)
    monkeypatch.setenv("AI_PROVIDER_KEY_ENCRYPTION_KEYS", "")


def test_m0350_migrates_and_retries_sqlite_safely(monkeypatch) -> None:
    _configure_master_key(monkeypatch)
    raw_url = "http://old-user:old-secret@proxy.example.test:8080/proxy?token=legacy#fragment"
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE ai_provider (id TEXT PRIMARY KEY, proxy_url TEXT)")
        connection.execute("INSERT INTO ai_provider (id, proxy_url) VALUES (?, ?)", ("provider-sqlite", raw_url))
        connection.commit()

        migration.upgrade(connection.cursor(), use_pg=False)
        connection.commit()
        safe_url, encrypted_url = connection.execute(
            "SELECT proxy_url, proxy_url_encrypted FROM ai_provider WHERE id = ?",
            ("provider-sqlite",),
        ).fetchone()
        assert safe_url == "http://proxy.example.test:8080"
        assert encrypted_url and raw_url not in encrypted_url
        assert resolve_provider_proxy_url(safe_url, encrypted_url, "provider-sqlite") == raw_url

        migration.upgrade(connection.cursor(), use_pg=False)
        connection.commit()
        retry_cipher = connection.execute(
            "SELECT proxy_url_encrypted FROM ai_provider WHERE id = ?",
            ("provider-sqlite",),
        ).fetchone()[0]
        assert retry_cipher == encrypted_url
    finally:
        connection.close()


def test_m0350_rolls_back_when_sqlite_proxy_cannot_be_encrypted(monkeypatch) -> None:
    _clear_master_key(monkeypatch)
    raw_url = "http://old-user:old-secret@proxy.example.test:8080"
    connection = sqlite3.connect(":memory:")
    try:
        connection.execute("CREATE TABLE ai_provider (id TEXT PRIMARY KEY, proxy_url TEXT)")
        connection.execute("INSERT INTO ai_provider (id, proxy_url) VALUES (?, ?)", ("provider-no-key", raw_url))
        connection.commit()

        connection.execute("BEGIN")
        with pytest.raises(ProviderProxyStorageError):
            migration.upgrade(connection.cursor(), use_pg=False)
        connection.rollback()

        columns = {row[1] for row in connection.execute("PRAGMA table_info(ai_provider)").fetchall()}
        stored_url = connection.execute("SELECT proxy_url FROM ai_provider WHERE id = ?", ("provider-no-key",)).fetchone()[0]
        assert "proxy_url_encrypted" not in columns
        assert stored_url == raw_url
    finally:
        connection.close()


def test_m0350_migrates_provider_proxy_on_isolated_postgresql(isolated_db, monkeypatch) -> None:
    _configure_master_key(monkeypatch)
    provider_id = f"provider-m0350-{uuid.uuid4().hex[:12]}"
    raw_url = "http://pg-user:pg-secret@proxy.pg.example.test:3128/proxy?token=pg-query#fragment"
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO ai_provider (id, name, provider_type, proxy_url, enabled, created_at, updated_at) "
            "VALUES (?, ?, 'openai_compatible', ?, 1, ?, ?)",
            (provider_id, provider_id, raw_url, "2026-11-30T00:00:00Z", "2026-11-30T00:00:00Z"),
        )
        conn.commit()

        migration.upgrade(conn.cursor(), use_pg=True)
        conn.commit()
        safe_url, encrypted_url = conn.execute(
            "SELECT proxy_url, proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (provider_id,),
        ).fetchone()
        assert safe_url == "http://proxy.pg.example.test:3128"
        assert encrypted_url and raw_url not in encrypted_url
        assert resolve_provider_proxy_url(safe_url, encrypted_url, provider_id) == raw_url
