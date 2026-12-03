#!/usr/bin/env python3
"""Re-encrypt stored AI provider keys in the current format (review item M14).

Upgrades legacy ciphertexts (sha256 key, no AAD) and ciphertexts made with an
older master key id to ``aik:v2:<current kid>`` bound to the provider id.
It also re-encrypts ``ai_provider.proxy_url_encrypted`` values to
``aip:v1:<current kid>`` using the independent provider-proxy key domain.
The gateway also upgrades a key the first time it uses it; this script does
all of them at once, e.g. after adding a new master key to
AI_PROVIDER_KEY_ENCRYPTION_KEYS and setting AI_PROVIDER_KEY_ID.

    python scripts/ai_provider_key_reencrypt.py --dry-run
    python scripts/ai_provider_key_reencrypt.py

Read the summary: ``failed`` > 0 means a stored key cannot be decrypted with
the configured master keys (the old key is missing from the configuration);
those rows are left unchanged.  Never prints key material.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for path in (ROOT / "backend", ROOT):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def run(*, dry_run: bool) -> dict:
    import database.core as database_core
    from ai.security.crypto import (
        ProviderKeyDecryptError,
        ProviderProxyDecryptError,
        current_kid,
        is_current_format,
        is_current_provider_proxy_format,
        reencrypt_if_needed,
        reencrypt_provider_proxy_url_if_needed,
    )

    report = {"current_kid": current_kid(), "dry_run": dry_run, "tables": {}}
    targets = (
        ("ai_provider", "id", "id"),
        ("ai_provider_key_rotation", "id", "provider_id"),
    )
    with database_core.get_db_connection() as conn:
        for table, key_column, provider_column in targets:
            stats = {"rows": 0, "current": 0, "upgraded": 0, "failed": 0, "failed_ids": []}
            rows = conn.execute(
                f"SELECT {key_column}, {provider_column}, api_key_encrypted FROM {table} WHERE api_key_encrypted IS NOT NULL"
            ).fetchall()
            for row_id, provider_id, token in rows:
                stats["rows"] += 1
                if is_current_format(token):
                    stats["current"] += 1
                    continue
                try:
                    upgraded, changed = reencrypt_if_needed(token, provider_id=str(provider_id))
                except ProviderKeyDecryptError:
                    stats["failed"] += 1
                    stats["failed_ids"].append(str(row_id))
                    continue
                if changed:
                    stats["upgraded"] += 1
                    if not dry_run:
                        conn.execute(
                            f"UPDATE {table} SET api_key_encrypted = ? WHERE {key_column} = ? AND api_key_encrypted = ?",
                            (upgraded, row_id, token),
                        )
            stats["failed_ids"] = stats["failed_ids"][:50]
            report["tables"][table] = stats

        proxy_stats = {"rows": 0, "current": 0, "upgraded": 0, "failed": 0, "failed_ids": []}
        if database_core._USE_PG:
            has_proxy_cipher_column = conn.execute(
                "SELECT 1 FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = ? AND column_name = ?",
                ("ai_provider", "proxy_url_encrypted"),
            ).fetchone() is not None
        else:
            has_proxy_cipher_column = any(
                str(row[1]) == "proxy_url_encrypted"
                for row in conn.execute("PRAGMA table_info(ai_provider)").fetchall()
            )
        if has_proxy_cipher_column:
            rows = conn.execute(
                "SELECT id, proxy_url_encrypted FROM ai_provider WHERE proxy_url_encrypted IS NOT NULL"
            ).fetchall()
            for provider_id, token in rows:
                proxy_stats["rows"] += 1
                if is_current_provider_proxy_format(token):
                    proxy_stats["current"] += 1
                    continue
                try:
                    upgraded, changed = reencrypt_provider_proxy_url_if_needed(
                        token,
                        provider_id=str(provider_id),
                    )
                except ProviderProxyDecryptError:
                    proxy_stats["failed"] += 1
                    proxy_stats["failed_ids"].append(str(provider_id))
                    continue
                if changed:
                    proxy_stats["upgraded"] += 1
                    if not dry_run:
                        conn.execute(
                            "UPDATE ai_provider SET proxy_url_encrypted = ? "
                            "WHERE id = ? AND proxy_url_encrypted = ?",
                            (upgraded, provider_id, token),
                        )
        else:
            proxy_stats["failed"] = 1
            proxy_stats["error"] = "proxy_url_encrypted_column_missing"
        proxy_stats["failed_ids"] = proxy_stats["failed_ids"][:50]
        report["proxy_urls"] = {"ai_provider": proxy_stats}
        if not dry_run:
            conn.commit()
    failed = sum(item["failed"] for item in report["tables"].values())
    failed += sum(item["failed"] for item in report["proxy_urls"].values())
    report["status"] = "PASS" if not failed else "REVIEW"
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true", help="count only, write nothing")
    args = parser.parse_args(argv)
    report = run(dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
