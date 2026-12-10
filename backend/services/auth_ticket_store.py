"""Short-lived login tickets shared by every worker (MFA step-up, captcha).

Tickets used to live in per-process dicts, so with ``WORKERS>1`` a request
routed to another worker failed and guess counters could be reset by
hitting a different process.  Rows are keyed by a SHA-256 of the token, so a
database read never exposes a usable ticket.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from database import get_db_connection


def _key(token: str) -> str:
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


class AuthTicketStore:
    def __init__(self, kind: str):
        self.kind = kind

    def put(self, token: str, payload: dict[str, Any], ttl_seconds: int) -> None:
        conn = get_db_connection()
        try:
            conn.execute(
                "INSERT INTO auth_login_tickets (token_hash, kind, payload, attempts, expires_at) "
                "VALUES (?, ?, CAST(? AS jsonb), 0, now() + make_interval(secs => CAST(? AS double precision))) "
                "ON CONFLICT (token_hash) DO UPDATE SET payload = EXCLUDED.payload, attempts = 0, "
                "expires_at = EXCLUDED.expires_at, kind = EXCLUDED.kind",
                (_key(token), self.kind, json.dumps(payload), int(ttl_seconds)),
            )
            conn.commit()
        finally:
            conn.close()

    def get(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        conn = get_db_connection()
        try:
            row = conn.execute(
                "SELECT payload, attempts FROM auth_login_tickets "
                "WHERE token_hash = ? AND kind = ? AND expires_at > now()",
                (_key(token), self.kind),
            ).fetchone()
        finally:
            conn.close()
        return self._decode(row)

    def bump_attempts(self, token: str) -> int | None:
        """Atomically count one guess; ``None`` when the ticket is gone."""
        conn = get_db_connection()
        try:
            row = conn.execute(
                "UPDATE auth_login_tickets SET attempts = attempts + 1 "
                "WHERE token_hash = ? AND kind = ? AND expires_at > now() RETURNING attempts",
                (_key(token), self.kind),
            ).fetchone()
            conn.commit()
        finally:
            conn.close()
        return int(row["attempts"]) if row else None

    def consume(self, token: str) -> dict[str, Any] | None:
        """Single use: delete and return the ticket if it was still valid."""
        if not token:
            return None
        conn = get_db_connection()
        try:
            row = conn.execute(
                "DELETE FROM auth_login_tickets WHERE token_hash = ? AND kind = ? "
                "RETURNING payload, attempts, (expires_at > now()) AS live",
                (_key(token), self.kind),
            ).fetchone()
            conn.commit()
        finally:
            conn.close()
        if not row or not row["live"]:
            return None
        return self._decode(row)

    def discard(self, token: str) -> None:
        conn = get_db_connection()
        try:
            conn.execute(
                "DELETE FROM auth_login_tickets WHERE token_hash = ? AND kind = ?",
                (_key(token), self.kind),
            )
            conn.commit()
        finally:
            conn.close()

    def purge_expired(self) -> None:
        conn = get_db_connection()
        try:
            conn.execute("DELETE FROM auth_login_tickets WHERE expires_at <= now()")
            conn.commit()
        finally:
            conn.close()

    @staticmethod
    def _decode(row) -> dict[str, Any] | None:
        if not row:
            return None
        payload = row["payload"]
        if isinstance(payload, str):
            payload = json.loads(payload or "{}")
        data = dict(payload or {})
        data["attempts"] = int(row["attempts"] or 0)
        return data


mfa_tickets = AuthTicketStore("mfa")
captcha_tickets = AuthTicketStore("captcha")
