"""Extend PAM asset profiles to represent multiple managed access endpoints."""

from __future__ import annotations


VERSION = 358
NAME = "pam_access_endpoints"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("PAM access endpoint migration requires PostgreSQL")

    # Existing profile rows remain in place. Empty target_host preserves the
    # legacy behavior where the endpoint inherits physical_assets.management_ip.
    cursor.execute(
        "ALTER TABLE asset_web_access_profiles "
        "ADD COLUMN IF NOT EXISTS target_host TEXT NOT NULL DEFAULT ''"
    )
    cursor.execute(
        "ALTER TABLE asset_web_access_profiles "
        "DROP CONSTRAINT IF EXISTS asset_web_access_profiles_asset_id_scheme_port_path_key"
    )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_asset_web_access_endpoint "
        "ON asset_web_access_profiles(asset_id, scheme, lower(rtrim(target_host, '.')), port, path)"
    )
    cursor.execute(
        "ALTER TABLE asset_remote_desktop_profiles "
        "ADD COLUMN IF NOT EXISTS target_host TEXT NOT NULL DEFAULT ''"
    )

    # The previous one-row-per-protocol rule blocked additional RDP/VNC
    # endpoints. Profile IDs remain the stable update/session identity.
    cursor.execute(
        "ALTER TABLE asset_remote_desktop_profiles "
        "DROP CONSTRAINT IF EXISTS asset_remote_desktop_profiles_asset_protocol_key"
    )

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS asset_ssh_access_profiles (
            id TEXT PRIMARY KEY,
            asset_id TEXT NOT NULL,
            profile_name TEXT NOT NULL DEFAULT '',
            target_host TEXT NOT NULL DEFAULT '',
            enabled BOOLEAN NOT NULL DEFAULT TRUE,
            port INTEGER NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
            CONSTRAINT asset_ssh_access_profiles_port_check
                CHECK (port BETWEEN 1 AND 65535),
            CONSTRAINT asset_ssh_access_profiles_asset_fkey
                FOREIGN KEY (asset_id) REFERENCES physical_assets(id) ON DELETE CASCADE
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS idx_asset_ssh_profiles_asset_enabled "
        "ON asset_ssh_access_profiles(asset_id, enabled, port)"
    )

    # Idempotency keys are scoped by requester and session kind. The response
    # token is encrypted because RDP/VNC tickets are intentionally stored only
    # as a digest in their existing session fields.
    for column, definition in (
        ("ssh_profile_id", "TEXT NOT NULL DEFAULT ''"),
        ("client_request_id", "TEXT NOT NULL DEFAULT ''"),
        ("client_request_fingerprint", "TEXT NOT NULL DEFAULT ''"),
        ("client_request_token", "TEXT NOT NULL DEFAULT ''"),
    ):
        cursor.execute(
            f"ALTER TABLE pam_sessions ADD COLUMN IF NOT EXISTS {column} {definition}"
        )
    cursor.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_pam_sessions_client_request "
        "ON pam_sessions(requester_username, session_kind, client_request_id) "
        "WHERE client_request_id <> ''"
    )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Preserve endpoint and idempotency records during rollback.
    return None


__all__ = ["VERSION", "NAME", "upgrade", "downgrade"]
