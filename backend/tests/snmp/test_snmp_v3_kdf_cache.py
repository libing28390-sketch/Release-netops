from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from services import snmp_v3_aes_ext as aes_ext


@pytest.mark.parametrize(
    ("hash_name", "expected"),
    [
        ("md5", "526f5eed9fcce26f8964c2930787d82b"),
        ("sha1", "6695febc9288e36282235fc7151f128497b38f3f"),
    ],
)
def test_rfc3414_maplesyrup_localized_key_vectors(hash_name: str, expected: str) -> None:
    engine_id = bytes.fromhex("000000000000000000000002")
    hash_ctor = getattr(hashlib, hash_name)

    assert aes_ext._password_to_key_rfc3414(b"maplesyrup", engine_id, hash_ctor).hex() == expected


@pytest.mark.parametrize(
    "password",
    [
        b"1234567",
        b"1234567890123",
        bytes(range(65)),
        bytes(index % 251 for index in range(65537)),
        "pässwörd-密钥".encode("utf-8"),
    ],
)
@pytest.mark.parametrize("hash_name", ["md5", "sha1", "sha224", "sha256", "sha384", "sha512"])
def test_rfc3414_kdf_matches_one_shot_reference_for_byte_lengths(password: bytes, hash_name: str) -> None:
    engine_id = bytes.fromhex("80001f8880e9630000d61ff449")
    hash_ctor = getattr(hashlib, hash_name)
    payload = (password * ((1_048_576 + len(password) - 1) // len(password)))[:1_048_576]
    ku = hash_ctor(payload).digest()
    expected = hash_ctor(ku + engine_id + ku).digest()

    assert aes_ext._password_to_key_rfc3414(password, engine_id, hash_ctor) == expected


def test_localized_key_derivation_reuses_a_cached_result(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    def fake_password_to_key(password: bytes, engine_id: bytes, hash_ctor) -> bytes:
        nonlocal calls
        calls += 1
        return hashlib.sha256(password + engine_id + hash_ctor().name.encode()).digest()

    monkeypatch.setattr(aes_ext, "_password_to_key_rfc3414", fake_password_to_key)
    clear_cache = getattr(aes_ext, "_clear_localized_key_cache", None)
    if callable(clear_cache):
        clear_cache()

    credentials = SimpleNamespace(
        auth=SimpleNamespace(method="sha256"),
        priv=SimpleNamespace(method="aes", key=b"local-only-test-secret"),
    )
    engine_id = b"\x80\x00\x00\x01"

    first = aes_ext.localise_key_extended(credentials, engine_id)
    second = aes_ext.localise_key_extended(credentials, engine_id)

    assert first == second
    assert calls == 1


def test_localized_key_cache_expires_and_scopes_password_and_engine_id(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0
    now = [100.0]

    def fake_password_to_key(password: bytes, engine_id: bytes, hash_ctor) -> bytes:
        nonlocal calls
        calls += 1
        return hashlib.sha256(password + engine_id + hash_ctor().name.encode()).digest()

    monkeypatch.setattr(aes_ext, "_password_to_key_rfc3414", fake_password_to_key)
    monkeypatch.setattr(aes_ext, "_key_cache_now", lambda: now[0])
    monkeypatch.setattr(aes_ext, "_LOCALIZED_KEY_CACHE_TTL_SECONDS", 10.0)
    aes_ext._clear_localized_key_cache()

    first_credentials = SimpleNamespace(
        auth=SimpleNamespace(method="sha256"),
        priv=SimpleNamespace(method="aes", key=b"rotation-secret-a"),
    )
    rotated_credentials = SimpleNamespace(
        auth=SimpleNamespace(method="sha256"),
        priv=SimpleNamespace(method="aes", key=b"rotation-secret-b"),
    )
    first_engine = b"\x80\x00\x00\x01"
    second_engine = b"\x80\x00\x00\x02"

    aes_ext.localise_key_extended(first_credentials, first_engine)
    aes_ext.localise_key_extended(first_credentials, first_engine)
    assert calls == 1

    aes_ext.localise_key_extended(rotated_credentials, first_engine)
    aes_ext.localise_key_extended(rotated_credentials, second_engine)
    assert calls == 3

    now[0] += 10.1
    aes_ext.localise_key_extended(rotated_credentials, second_engine)
    assert calls == 4


def test_localized_key_cache_is_bounded_and_does_not_store_passwords(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        aes_ext,
        "_password_to_key_rfc3414",
        lambda password, engine_id, hash_ctor: hashlib.sha256(password + engine_id).digest(),
    )
    aes_ext._clear_localized_key_cache()

    for index in range(aes_ext._LOCALIZED_KEY_CACHE_MAX_ENTRIES + 17):
        password = f"plain-password-{index}".encode()
        credentials = SimpleNamespace(
            auth=SimpleNamespace(method="sha256"),
            priv=SimpleNamespace(method="aes", key=password),
        )
        aes_ext.localise_key_extended(credentials, b"engine")

    assert len(aes_ext._LOCALIZED_KEY_CACHE) == aes_ext._LOCALIZED_KEY_CACHE_MAX_ENTRIES
    assert all(len(cache_key) == 32 for cache_key in aes_ext._LOCALIZED_KEY_CACHE)
    assert all(b"plain-password-" not in cache_key for cache_key in aes_ext._LOCALIZED_KEY_CACHE)


def test_empty_password_keeps_existing_empty_key_semantics() -> None:
    credentials = SimpleNamespace(
        auth=SimpleNamespace(method="sha256"),
        priv=SimpleNamespace(method="aes", key=b""),
    )

    assert aes_ext.localise_key_extended(credentials, b"engine") == b""
