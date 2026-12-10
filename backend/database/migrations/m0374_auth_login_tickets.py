"""Shared, expiring storage for MFA step-up tickets and captchas.

Replaces per-process dicts so several Uvicorn workers can serve one login.
"""
from __future__ import annotations

VERSION = 374
NAME = "auth_login_tickets"


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("auth_login_tickets requires PostgreSQL")
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS auth_login_tickets (
            token_hash TEXT PRIMARY KEY,
            kind TEXT NOT NULL CHECK (kind IN ('mfa', 'captcha')),
            payload JSONB NOT NULL DEFAULT '{}'::jsonb,
            attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
            expires_at TIMESTAMPTZ NOT NULL,
            created_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """
    )
    cursor.execute(
        "CREATE INDEX IF NOT EXISTS ix_auth_login_tickets_expires ON auth_login_tickets (expires_at)"
    )
