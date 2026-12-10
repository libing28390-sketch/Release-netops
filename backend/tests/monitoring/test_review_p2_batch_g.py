"""Regression tests for code review P2 batch G (Telemetry: #21 #22 #24 #45 #46)."""

from __future__ import annotations

import asyncio
import time

import httpx
import pytest

from collectors.telemetry import normalizer
from collectors.telemetry import server as tel_server
from collectors.telemetry.server import ReceiverState


def _subscription():
    return {"id": "sub-g", "interval_seconds": 10, "reserved_series": 0}


# --------------------------------------------------------------------- #21
def test_descriptive_labels_are_not_part_of_receiver_fingerprint() -> None:
    a = 'm{asset_id="a1",ifName="Gi0/1",quality="unknown_mapping",unit="unknown",value_type="unknown",source_path="p"}'
    b = 'm{asset_id="a1",ifName="Gi0/1",quality="good",unit="bytes",value_type="counter",source_path="p2"}'
    assert tel_server._stable_series_identity(a) == tel_server._stable_series_identity(b)
    c = 'm{asset_id="a1",ifName="Gi0/2",quality="good"}'
    assert tel_server._stable_series_identity(a) != tel_server._stable_series_identity(c)


def test_mapping_change_does_not_consume_a_second_series_slot() -> None:
    state = ReceiverState()
    now_ms = int(time.time() * 1000)
    state.accept_samples(_subscription(), [f'm{{asset_id="a1",quality="unknown_mapping"}} 1 {now_ms}'])
    state.accept_samples(_subscription(), [f'm{{asset_id="a1",quality="good"}} 2 {now_ms + 1000}'])
    assert len(state.global_series) == 1


# --------------------------------------------------------------------- #24
def test_large_clock_rewind_resets_baseline_instead_of_dropping(monkeypatch) -> None:
    monkeypatch.delenv("TELEMETRY_CLOCK_REWIND_RESET_SECONDS", raising=False)
    state = ReceiverState()
    now_ms = int(time.time() * 1000)
    line = 'm{asset_id="a1"}'
    assert state.accept_samples(_subscription(), [f"{line} 1 {now_ms}"])
    # Small reorder (2s back) is still dropped.
    assert state.accept_samples(_subscription(), [f"{line} 2 {now_ms - 2000}"]) == []
    # A 4-minute clock correction resets the baseline and is accepted.
    accepted = state.accept_samples(_subscription(), [f"{line} 3 {now_ms - 240_000}"])
    assert accepted == [f"{line} 3 {now_ms - 240_000}"]
    assert state.clock_rewind_resets == 1
    # Following samples continue from the new baseline.
    assert state.accept_samples(_subscription(), [f"{line} 4 {now_ms - 230_000}"])


# --------------------------------------------------------------------- #22
def test_label_is_truncated_before_escaping() -> None:
    value = "a" * 511 + '"tail'
    escaped = normalizer._escape_label(value)
    assert escaped.endswith('\\"')
    # Never ends with a dangling single backslash.
    assert escaped == "a" * 511 + '\\"'


class _FakeResponse:
    def __init__(self, status_code: int):
        self.status_code = status_code
        self.request = httpx.Request("POST", "http://vmagent/api")

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=self.request, response=self)
        return self


class _FakeClient:
    def __init__(self, statuses):
        self.statuses = list(statuses)
        self.calls = 0

    async def post(self, *_args, **_kwargs):
        self.calls += 1
        return _FakeResponse(self.statuses.pop(0))


def test_remote_write_retries_transient_errors(monkeypatch) -> None:
    monkeypatch.setattr(tel_server, "_REMOTE_WRITE_RETRY_DELAYS", (0.0, 0.0, 0.0))
    client = _FakeClient([503, 502, 204])
    asyncio.run(tel_server._post_with_retry(client, "http://vmagent/api", b"m 1\n"))
    assert client.calls == 3


def test_remote_write_does_not_retry_client_errors(monkeypatch) -> None:
    monkeypatch.setattr(tel_server, "_REMOTE_WRITE_RETRY_DELAYS", (0.0, 0.0, 0.0))
    client = _FakeClient([400, 204])
    with pytest.raises(httpx.HTTPStatusError):
        asyncio.run(tel_server._post_with_retry(client, "http://vmagent/api", b"m 1\n"))
    assert client.calls == 1


def test_bad_frame_limit_is_configurable(monkeypatch) -> None:
    monkeypatch.delenv("TELEMETRY_MAX_BAD_FRAMES_PER_STREAM", raising=False)
    assert tel_server._max_bad_frames_per_stream() == 50
    monkeypatch.setenv("TELEMETRY_MAX_BAD_FRAMES_PER_STREAM", "3")
    assert tel_server._max_bad_frames_per_stream() == 3


class _AbortCalled(Exception):
    pass


class _Context:
    def __init__(self):
        self.aborts = 0

    async def abort(self, *_args):
        self.aborts += 1
        raise _AbortCalled()

    def peer(self):
        return "ipv4:192.0.2.9:5000"


def test_one_bad_cisco_frame_does_not_close_the_stream(monkeypatch) -> None:
    monkeypatch.setenv("TELEMETRY_MAX_BAD_FRAMES_PER_STREAM", "5")
    accepted: list[bytes] = []

    async def fake_accept(_context, **kwargs):
        accepted.append(kwargs.get("payload"))

    monkeypatch.setattr(tel_server, "_accept_message", fake_accept)

    def frame(req_id: int, payload: bytes) -> bytes:
        def varint(v):
            out = bytearray()
            while v > 0x7F:
                out.append((v & 0x7F) | 0x80)
                v >>= 7
            out.append(v)
            return bytes(out)
        return b"\x08" + varint(req_id) + b"\x12" + varint(len(payload)) + payload

    good_json = b'{"node_id_str":"r1","encoding_path":"Cisco-IOS-XE-x:y","msg_timestamp":1,"data_json":[]}'
    frames = [b"\xff\xff\xff", frame(2, good_json)]

    async def aiter():
        for item in frames:
            yield item

    async def run():
        context = _Context()
        acks = []
        async for response in tel_server._cisco_mdt_dialout(aiter(), context):
            acks.append(response)
        return context, acks

    context, _acks = asyncio.run(run())
    assert context.aborts == 0
    assert tel_server.STATE.skipped_bad_frames >= 1


def test_stream_is_closed_after_too_many_bad_frames(monkeypatch) -> None:
    monkeypatch.setenv("TELEMETRY_MAX_BAD_FRAMES_PER_STREAM", "1")

    async def aiter():
        for item in (b"\xff\xff\xff", b"\xff\xff\xff"):
            yield item

    async def run():
        context = _Context()
        async for _response in tel_server._cisco_mdt_dialout(aiter(), context):
            pass
        return context

    with pytest.raises(_AbortCalled):
        asyncio.run(run())


# --------------------------------------------------------------- #45 / #46
def test_status_update_does_not_fabricate_last_received() -> None:
    import inspect

    from services import telemetry_config_service as svc

    source = inspect.getsource(svc)
    assert 'item.get("last_received_at") or now' not in source
    assert "COALESCE(?, r.last_received_at)" in source


def test_failed_publish_jobs_are_retried_with_backoff(monkeypatch) -> None:
    from services import telemetry_config_service as svc

    monkeypatch.setattr(svc, "_USE_PG", True)
    old = "2000-01-01T00:00:00+00:00"

    class Cursor:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

    class Conn:
        def execute(self, sql, _params=()):
            if "state = 'FAILED'" in sql:
                return Cursor([
                    {"id": "job-old-failure", "attempt": 1, "updated_at": old},
                    {"id": "job-just-failed", "attempt": 3, "updated_at": svc._now()},
                ])
            return Cursor([])

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    processed: list[str] = []
    monkeypatch.setattr(svc, "get_db_connection", lambda: Conn())
    monkeypatch.setattr(svc, "process_publish_job", lambda job_id: processed.append(job_id))

    result = svc.recover_pending_publish_jobs()
    assert processed == ["job-old-failure"]
    assert result["recovered"] == 1
