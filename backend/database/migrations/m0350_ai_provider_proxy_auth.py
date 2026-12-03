"""Encrypt stored provider proxy URLs and retain only safe URL summaries."""

from __future__ import annotations

from ai.security.provider_proxy import (
    resolve_provider_proxy_url,
    safe_provider_proxy_summary,
    store_provider_proxy_url,
)


VERSION = 350
NAME = "ai_provider_proxy_auth"


def _column_exists(cursor, *, use_pg: bool) -> bool:
    if use_pg:
        row = cursor.execute(
            "SELECT 1 FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
            ("ai_provider", "proxy_url_encrypted"),
        ).fetchone()
        return row is not None
    cursor.execute("PRAGMA table_info(ai_provider)")
    return any(str(row[1]) == "proxy_url_encrypted" for row in cursor.fetchall())


def upgrade(cursor, use_pg: bool) -> None:
    """Move every configured URL into provider-bound ciphertext.

    The migration is intentionally safe to retry.  If a deployment has
    existing proxy settings but cannot encrypt them with its provider master
    key, the exception is allowed to abort and roll back the migration.
    """
    if not _column_exists(cursor, use_pg=use_pg):
        if use_pg:
            cursor.execute("ALTER TABLE ai_provider ADD COLUMN IF NOT EXISTS proxy_url_encrypted TEXT")
        else:
            cursor.execute("ALTER TABLE ai_provider ADD COLUMN proxy_url_encrypted TEXT")

    rows = cursor.execute(
        "SELECT id, proxy_url, proxy_url_encrypted FROM ai_provider WHERE proxy_url IS NOT NULL OR proxy_url_encrypted IS NOT NULL"
    ).fetchall()
    for provider_id, stored_value, encrypted_value in rows:
        provider_id = str(provider_id)
        stored_value = str(stored_value) if stored_value is not None else None
        encrypted_value = str(encrypted_value) if encrypted_value is not None else None

        if encrypted_value:
            # On a retry (or a partially repaired deployment), trust only the
            # provider-bound ciphertext and derive the safe summary from its
            # decrypted value.  Never preserve an unsafe old cleartext column.
            raw_url = resolve_provider_proxy_url(stored_value, encrypted_value, provider_id)
            if raw_url is None:
                safe_url = None
            else:
                safe_url = safe_provider_proxy_summary(raw_url)
            if stored_value != safe_url:
                cursor.execute(
                    "UPDATE ai_provider SET proxy_url = ? WHERE id = ?",
                    (safe_url, provider_id),
                )
            continue

        if stored_value is None or not stored_value.strip():
            if stored_value is not None:
                cursor.execute(
                    "UPDATE ai_provider SET proxy_url = NULL WHERE id = ?",
                    (provider_id,),
                )
            continue

        safe_url, encrypted_url = store_provider_proxy_url(stored_value, provider_id)
        cursor.execute(
            "UPDATE ai_provider SET proxy_url = ?, proxy_url_encrypted = ? WHERE id = ?",
            (safe_url, encrypted_url, provider_id),
        )


def downgrade(cursor, use_pg: bool) -> None:
    """Keep migrated values; the discarded cleartext URL cannot be restored safely."""
    del cursor, use_pg


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
