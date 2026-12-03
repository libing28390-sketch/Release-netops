"""Zero-dependency SNMPv3 AES-192 / AES-256 privacy extensions for puresnmp.

Registers RFC 3826 Blumenthal (`aes192`, `aes256`) and Cisco/Reeder
(`aes192c`, `aes256c`) privacy algorithms into ``puresnmp.plugins.priv``
using the already-installed ``cryptography`` and ``puresnmp`` packages.
"""

from __future__ import annotations

import hashlib
import threading
from random import randint
from types import SimpleNamespace
from typing import Any, Callable, Generator, NamedTuple

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
try:
    from cryptography.hazmat.decrepit.ciphers.modes import CFB as _AES_CFB_MODE
except ImportError:
    from cryptography.hazmat.primitives.ciphers.modes import CFB as _AES_CFB_MODE


class EncryptionResult(NamedTuple):
    ciphertext: bytes
    salt: bytes


_SALT_LOCK = threading.Lock()


def _salt_generator() -> Generator[int, None, None]:
    salt = randint(1, 0xFFFFFFFFFFFFFFFF - 1)
    while True:
        yield salt
        salt = 0 if salt >= 0xFFFFFFFFFFFFFFFF else salt + 1


_SALTPOT = _salt_generator()


def _next_salt() -> bytes:
    with _SALT_LOCK:
        return next(_SALTPOT).to_bytes(8, "big")


def _pad_packet(data: bytes, block_size: int = 16) -> bytes:
    rem = len(data) % block_size
    return data if rem == 0 else data + (block_size - rem) * b"\x00"


def _aes_iv(engine_boots: int, engine_time: int, local_salt: bytes) -> bytes:
    """Build the 128-bit AES-CFB IV per RFC 3826 section 3.1.2.1."""
    boots = int(engine_boots) & 0xFFFFFFFF
    ticks = int(engine_time) & 0xFFFFFFFF
    salt_int = int.from_bytes(local_salt, "big") & 0xFFFFFFFFFFFFFFFF
    value = (boots << 96) | (ticks << 64) | salt_int
    return value.to_bytes(16, "big")


_AUTH_HASH_SPECS: dict[str, tuple[Callable[[], Any], int]] = {
    "md5": (hashlib.md5, 16),
    "sha": (hashlib.sha1, 20),
    "sha1": (hashlib.sha1, 20),
    "sha-1": (hashlib.sha1, 20),
    "sha224": (hashlib.sha224, 28),
    "sha-224": (hashlib.sha224, 28),
    "sha256": (hashlib.sha256, 32),
    "sha-256": (hashlib.sha256, 32),
    "sha384": (hashlib.sha384, 48),
    "sha-384": (hashlib.sha384, 48),
    "sha512": (hashlib.sha512, 64),
    "sha-512": (hashlib.sha512, 64),
}


def _password_to_key_rfc3414(
    password: bytes,
    engine_id: bytes,
    hash_ctor: Callable[[], Any],
) -> bytes:
    """RFC 3414 / RFC 7860 password-to-localized-key derivation."""
    if not password:
        return b""
    hasher = hash_ctor()
    count = 0
    pw_len = len(password)
    buf = bytearray(64)
    pw_idx = 0
    while count < 1048576:
        for i in range(64):
            buf[i] = password[pw_idx]
            pw_idx = (pw_idx + 1) % pw_len
        hasher.update(buf)
        count += 64
    ku = hasher.digest()
    local_hasher = hash_ctor()
    local_hasher.update(ku)
    local_hasher.update(engine_id)
    local_hasher.update(ku)
    return local_hasher.digest()


def extend_localized_key_blumenthal(
    localized_key: bytes,
    target_bytes: int,
    *,
    hash_ctor: Callable[[], Any] = hashlib.sha1,
) -> bytes:
    """Extend a localized key per draft-blumenthal-aes-usm-04 §3.1.2.1."""
    key = bytes(localized_key)
    while len(key) < target_bytes:
        key += hash_ctor(key).digest()
    return key[:target_bytes]


def extend_localized_key_reeder(
    localized_key: bytes,
    engine_id: bytes,
    target_bytes: int,
    *,
    hash_ctor: Callable[[], Any] = hashlib.sha1,
) -> bytes:
    """Extend a localized key per Reeder/Cisco 3DES-style localization (`aes192c`/`aes256c`)."""
    key = bytes(localized_key)
    while len(key) < target_bytes:
        key += _password_to_key_rfc3414(key, engine_id, hash_ctor)
    return key[:target_bytes]


def _derive_aes_key(
    localised_key: bytes,
    engine_id: bytes,
    key_bytes: int,
    *,
    reeder: bool,
) -> bytes:
    if len(localised_key) >= key_bytes:
        return bytes(localised_key[:key_bytes])
    hash_ctor = hashlib.md5 if len(localised_key) == 16 else hashlib.sha1
    if reeder:
        return extend_localized_key_reeder(localised_key, engine_id, key_bytes, hash_ctor=hash_ctor)
    return extend_localized_key_blumenthal(localised_key, key_bytes, hash_ctor=hash_ctor)


def _make_aes_plugin(identifier: str, iana_id: int, key_bytes: int, *, reeder: bool) -> Any:
    def encrypt_data(
        localised_key: bytes,
        engine_id: bytes,
        engine_boots: int,
        engine_time: int,
        data: bytes,
    ) -> EncryptionResult:
        salt = _next_salt()
        iv = _aes_iv(engine_boots, engine_time, salt)
        aes_key = _derive_aes_key(localised_key, engine_id, key_bytes, reeder=reeder)
        cipher = Cipher(algorithms.AES(aes_key), _AES_CFB_MODE(iv))
        encryptor = cipher.encryptor()
        encrypted = encryptor.update(_pad_packet(data, 16)) + encryptor.finalize()
        return EncryptionResult(encrypted, salt)

    def decrypt_data(
        localised_key: bytes,
        engine_id: bytes,
        engine_boots: int,
        engine_time: int,
        salt: bytes,
        data: bytes,
    ) -> bytes:
        iv = _aes_iv(engine_boots, engine_time, salt)
        aes_key = _derive_aes_key(localised_key, engine_id, key_bytes, reeder=reeder)
        cipher = Cipher(algorithms.AES(aes_key), _AES_CFB_MODE(iv))
        decryptor = cipher.decryptor()
        return decryptor.update(_pad_packet(data, 16)) + decryptor.finalize()

    return SimpleNamespace(
        IDENTIFIER=identifier,
        IANA_ID=iana_id,
        KEY_BYTES=key_bytes,
        REEDER=reeder,
        encrypt_data=encrypt_data,
        decrypt_data=decrypt_data,
    )


EXTENDED_PRIV_PLUGINS: dict[str, Any] = {
    "aes192": _make_aes_plugin("aes192", 20, 24, reeder=False),
    "aes256": _make_aes_plugin("aes256", 21, 32, reeder=False),
    "aes192c": _make_aes_plugin("aes192c", 1020, 24, reeder=True),
    "aes256c": _make_aes_plugin("aes256c", 1021, 32, reeder=True),
}

PRIV_METHOD_ALIASES: dict[str, str] = {
    "des": "des",
    "aes": "aes",
    "aes128": "aes",
    "aes-128": "aes",
    "aes192": "aes192",
    "aes-192": "aes192",
    "aes256": "aes256",
    "aes-256": "aes256",
    "aes192c": "aes192c",
    "aes-192c": "aes192c",
    "aes-192-c": "aes192c",
    "aes256c": "aes256c",
    "aes-256c": "aes256c",
    "aes-256-c": "aes256c",
}

_REGISTER_LOCK = threading.Lock()
_REGISTERED = False


def normalize_snmpv3_priv_protocol(value: Any) -> str:
    token = str(value or "aes").strip().casefold()
    return PRIV_METHOD_ALIASES.get(token, "")


def localise_key_extended(credentials: Any, engine_id: bytes) -> bytes:
    """Localize SNMPv3 privacy key with SHA-2 and Blumenthal/Reeder AES-192/256 support."""
    from puresnmp.exc import SnmpError

    if credentials.priv is None:
        raise SnmpError("Attempting to derive a localised key from an empty privacy object!")
    if credentials.auth is None:
        raise SnmpError("Attempting to derive a localised key from an empty auth object!")

    auth_method = str(credentials.auth.method or "").strip().casefold()
    spec = _AUTH_HASH_SPECS.get(auth_method)
    if spec is None:
        raise SnmpError(f"Unknown authentication method: {credentials.auth.method!r}")
    hash_ctor, _digest_len = spec
    localized = _password_to_key_rfc3414(credentials.priv.key, engine_id, hash_ctor)

    priv_method = str(credentials.priv.method or "").strip().casefold()
    plugin = EXTENDED_PRIV_PLUGINS.get(priv_method)
    if plugin is not None:
        target_bytes = int(plugin.KEY_BYTES)
        if len(localized) < target_bytes:
            if plugin.REEDER:
                return extend_localized_key_reeder(localized, engine_id, target_bytes, hash_ctor=hash_ctor)
            return extend_localized_key_blumenthal(localized, target_bytes, hash_ctor=hash_ctor)
        return localized[:target_bytes]
    return localized


def register_snmpv3_aes_extensions() -> None:
    """Idempotently register AES-192/256 (Blumenthal & Cisco/Reeder) into puresnmp."""
    global _REGISTERED
    if _REGISTERED:
        return
    with _REGISTER_LOCK:
        if _REGISTERED:
            return
        import puresnmp.plugins.priv as priv_mod
        import puresnmp.util as puresnmp_util
        import puresnmp_plugins.security.usm as usm_mod

        original_priv_create = priv_mod.create

        def _extended_priv_create(identifier: str):
            token = str(identifier or "").strip().casefold()
            plugin = EXTENDED_PRIV_PLUGINS.get(token)
            if plugin is not None:
                return plugin
            return original_priv_create(identifier)

        priv_mod.create = _extended_priv_create  # type: ignore[assignment]
        puresnmp_util.localise_key = localise_key_extended  # type: ignore[assignment]
        usm_mod.localise_key = localise_key_extended  # type: ignore[assignment]
        _REGISTERED = True


register_snmpv3_aes_extensions()
