from __future__ import annotations

import os
import select
import signal
from concurrent.futures import ThreadPoolExecutor

import pytest

from services import snmp_v3_aes_ext as aes_ext


@pytest.mark.parametrize(
    ("plugin_name", "key_bytes"),
    [("aes192", 24), ("aes192c", 24), ("aes256", 32), ("aes256c", 32)],
)
@pytest.mark.parametrize("length", range(1, 66))
def test_extended_aes_cfb_preserves_all_payload_lengths_and_trailing_zeroes(
    plugin_name: str,
    key_bytes: int,
    length: int,
) -> None:
    plugin = aes_ext.EXTENDED_PRIV_PLUGINS[plugin_name]
    key = bytes(range(key_bytes))
    engine_id = b"\x80\x00\x00\x01\x02"
    plaintext = bytes((index % 255) for index in range(length - 1)) + b"\x00"

    encrypted = plugin.encrypt_data(key, engine_id, 3, 17, plaintext)
    decrypted = plugin.decrypt_data(
        key,
        engine_id,
        3,
        17,
        encrypted.salt,
        encrypted.ciphertext,
    )

    assert len(encrypted.ciphertext) == len(plaintext)
    assert decrypted == plaintext


def test_salt_generation_is_thread_safe_and_unique_within_process() -> None:
    with ThreadPoolExecutor(max_workers=16) as executor:
        salts = list(executor.map(lambda _index: aes_ext._next_salt(), range(4096)))

    assert len(set(salts)) == len(salts)
    assert all(len(salt) == 8 for salt in salts)


@pytest.mark.skipif(not hasattr(os, "fork"), reason="fork is unavailable on this platform")
def test_warmed_salt_generator_and_locked_mutex_are_reset_after_fork() -> None:
    parent_salt = aes_ext._next_salt()
    read_fd, write_fd = os.pipe()
    aes_ext._SALT_LOCK.acquire()
    try:
        child_pid = os.fork()
    except BaseException:
        aes_ext._SALT_LOCK.release()
        os.close(read_fd)
        os.close(write_fd)
        raise

    if child_pid == 0:
        try:
            os.close(read_fd)
            child_salt = aes_ext._next_salt()
            os.write(write_fd, child_salt)
            os.close(write_fd)
            os._exit(0)
        except BaseException:
            os._exit(2)

    os.close(write_fd)
    aes_ext._SALT_LOCK.release()
    try:
        ready, _, _ = select.select([read_fd], [], [], 3.0)
        if not ready:
            os.kill(child_pid, signal.SIGKILL)
            os.waitpid(child_pid, 0)
            pytest.fail("forked child blocked on an inherited salt lock")
        child_salt = os.read(read_fd, 8)
        _, status = os.waitpid(child_pid, 0)
        assert os.waitstatus_to_exitcode(status) == 0
        assert len(child_salt) == 8
        assert child_salt != parent_salt
    finally:
        os.close(read_fd)
        try:
            os.waitpid(child_pid, os.WNOHANG)
        except ChildProcessError:
            pass
