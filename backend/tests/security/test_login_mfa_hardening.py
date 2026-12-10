"""PR00: first-factor success must not look like a completed login.

Covers AUTH-01..06 from docs/review/Nexora销售业务开通实施任务书_v1.1.md.
"""
from __future__ import annotations

import asyncio
import logging
import time

import pytest
from fastapi import HTTPException, Request, Response

from api import users
from database import get_db_connection


PASSWORD = "x"  # conftest._insert_user stores this legacy plaintext password


def _request() -> Request:
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/login",
        "scheme": "http",
        "server": ("testserver", 80),
        "client": ("203.0.113.7", 50000),
        "query_string": b"",
        "headers": [],
    })


@pytest.fixture()
def audit_events(monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(users, "log_audit_event", lambda **event: events.append(event) or "evt")
    monkeypatch.setattr(users.limiter, "enabled", False)
    return events


def _user_row(username: str) -> dict:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT last_login, password FROM users WHERE username = ?", (username,)
        ).fetchone()
        return dict(row)


def _failure_count(username: str) -> int:
    with get_db_connection() as conn:
        row = conn.execute(
            "SELECT count FROM login_failures WHERE username = ?", (username,)
        ).fetchone()
        return int(row["count"]) if row else 0


def _seed_failures(username: str, count: int) -> None:
    with get_db_connection() as conn:
        conn.execute(
            "INSERT INTO login_failures (username, count, locked_until) VALUES (?, ?, 0) "
            "ON CONFLICT(username) DO UPDATE SET count = ?, locked_until = 0",
            (username, count, count),
        )
        conn.commit()


def _login(username: str, password: str = PASSWORD) -> dict:
    return asyncio.run(users.login(_request(), Response(), {"username": username, "password": password}))


def _verify(temp_token: str, code: str) -> dict:
    return asyncio.run(users.mfa_verify(_request(), {"temp_token": temp_token, "code": code}, Response()))


def test_auth01_login_logs_do_not_expose_password_length_or_hash(make_user, audit_events, caplog):
    make_user("pr00_plain")
    with caplog.at_level(logging.DEBUG, logger=users.logger.name):
        _login("pr00_plain")
    text = caplog.text
    assert "input_pwd_len" not in text
    assert "hash_prefix" not in text
    assert not [r for r in caplog.records if "[Auth Debug]" in r.getMessage() and r.levelno >= logging.INFO]


def test_auth02_password_without_mfa_is_not_a_login(make_user, audit_events, caplog):
    make_user("pr00_mfa", mfa_enabled=True)
    _seed_failures("pr00_mfa", 2)
    with caplog.at_level(logging.INFO, logger=users.logger.name):
        result = _login("pr00_mfa")
    assert result["mfa_required"] is True
    assert _user_row("pr00_mfa")["last_login"] in (None, "")
    assert _failure_count("pr00_mfa") == 2
    assert "Login successful" not in caplog.text
    types = [e["event_type"] for e in audit_events]
    assert "LOGIN_SUCCESS" not in types and "LOGIN_SUCCESS_MFA" not in types
    assert "LOGIN_MFA_CHALLENGE" in types


def test_auth03_wrong_mfa_codes_count_toward_lockout_and_are_audited(make_user, audit_events, monkeypatch):
    make_user("pr00_guess", mfa_enabled=True)
    monkeypatch.setattr(users, "verify_totp", lambda *a, **kw: False)
    temp_token = _login("pr00_guess")["temp_token"]
    with pytest.raises(HTTPException) as error:
        _verify(temp_token, "000000")
    assert error.value.status_code == 401
    assert _failure_count("pr00_guess") == 1
    assert [e for e in audit_events if e["event_type"] == "LOGIN_MFA_FAILED"]

    # Once the account is locked, MFA verification is refused before checking the code.
    _seed_failures("pr00_guess", users._MAX_LOGIN_ATTEMPTS)
    with get_db_connection() as conn:
        conn.execute(
            "UPDATE login_failures SET locked_until = ? WHERE username = ?",
            (time.time() + 600, "pr00_guess"),
        )
        conn.commit()
    monkeypatch.setattr(users, "verify_totp", lambda *a, **kw: True)
    with pytest.raises(HTTPException) as error:
        _verify(temp_token, "123456")
    assert error.value.status_code == 429
    assert _user_row("pr00_guess")["last_login"] in (None, "")


def test_auth04_mfa_ticket_is_single_use_and_success_clears_failures(make_user, audit_events, monkeypatch):
    make_user("pr00_once", mfa_enabled=True)
    _seed_failures("pr00_once", 2)
    monkeypatch.setattr(users, "verify_totp", lambda *a, **kw: True)
    temp_token = _login("pr00_once")["temp_token"]
    result = _verify(temp_token, "123456")
    assert result["success"] is True and result["token"]
    assert _user_row("pr00_once")["last_login"]
    assert _failure_count("pr00_once") == 0
    assert [e for e in audit_events if e["event_type"] == "LOGIN_SUCCESS_MFA"]
    with pytest.raises(HTTPException) as error:
        _verify(temp_token, "123456")
    assert error.value.status_code == 400


def test_auth05_failed_session_issue_leaves_no_success_trace(make_user, audit_events, monkeypatch):
    make_user("pr00_session")
    _seed_failures("pr00_session", 2)

    def _boom(*_a, **_kw):
        raise RuntimeError("session store unavailable")

    monkeypatch.setattr(users, "_store_session", _boom)
    with pytest.raises(HTTPException) as error:
        _login("pr00_session")
    assert error.value.status_code == 500
    assert _user_row("pr00_session")["last_login"] in (None, "")
    assert _failure_count("pr00_session") == 2
    assert "LOGIN_SUCCESS" not in [e["event_type"] for e in audit_events]


def test_auth06_legacy_password_is_upgraded_before_mfa_without_login_time(make_user, audit_events):
    make_user("pr00_legacy", mfa_enabled=True)
    _login("pr00_legacy")
    row = _user_row("pr00_legacy")
    assert users._is_bcrypt_hash(row["password"])
    assert row["last_login"] in (None, "")


def test_non_mfa_login_still_succeeds_and_clears_failures(make_user, audit_events):
    make_user("pr00_ok")
    _seed_failures("pr00_ok", 2)
    result = _login("pr00_ok")
    assert result["success"] is True and result["token"]
    assert _user_row("pr00_ok")["last_login"]
    assert _failure_count("pr00_ok") == 0
    assert "LOGIN_SUCCESS" in [e["event_type"] for e in audit_events]


def test_aud06_mfa_ticket_is_shared_across_workers(make_user, audit_events, monkeypatch):
    """A ticket issued by one worker is verified by another (separate store object)."""
    from services.auth_ticket_store import AuthTicketStore

    make_user("pr01_workers", mfa_enabled=True)
    temp_token = _login("pr01_workers")["temp_token"]
    other_worker = AuthTicketStore("mfa")
    monkeypatch.setattr(users, "_mfa_store", other_worker)
    monkeypatch.setattr(users, "verify_totp", lambda *a, **kw: True)
    assert _verify(temp_token, "123456")["success"] is True
    assert other_worker.get(temp_token) is None


def test_captcha_is_single_use_and_shared(isolated_db):
    from services.auth_ticket_store import AuthTicketStore

    issued = users._generate_cyber_captcha()
    with get_db_connection() as conn:
        row = conn.execute("SELECT payload FROM auth_login_tickets WHERE kind = 'captcha'").fetchone()
    payload = row["payload"] if isinstance(row["payload"], dict) else __import__("json").loads(row["payload"])
    code = payload["code"]
    # The token itself is never stored, only its hash.
    assert issued["captcha_id"] not in str(dict(row))
    assert AuthTicketStore("captcha").get(issued["captcha_id"])["code"] == code
    assert users._verify_captcha(issued["captcha_id"], code.lower()) is True
    assert users._verify_captcha(issued["captcha_id"], code) is False
