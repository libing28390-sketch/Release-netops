"""Comprehensive zero-dependency unittest suite for nexora_sdk using a local mock HTTP server."""
from __future__ import annotations

import gzip
import json
import sys
import threading
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SDK_ROOT = Path(__file__).resolve().parents[1]
if str(SDK_ROOT) not in sys.path:
    sys.path.insert(0, str(SDK_ROOT))

from nexora_sdk import APIResponse, NexoraAPIError, NexoraClient, NexoraOpenClient, __version__


class _MockState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict[str, Any]] = []
        self.counters: dict[str, int] = {}

    def bump(self, key: str) -> int:
        with self.lock:
            val = self.counters.get(key, 0) + 1
            self.counters[key] = val
            return val

    def record(self, item: dict[str, Any]) -> None:
        with self.lock:
            self.requests.append(item)


def _make_handler(state: _MockState):
    class MockHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, status: int, payload: Any, headers: dict[str, str] | None = None) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Request-Id", self.headers.get("X-Request-Id", "req_mock"))
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _send_bytes(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Request-Id", self.headers.get("X-Request-Id", "req_mock"))
            if headers:
                for k, v in headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _read_request(self) -> tuple[str, dict[str, list[str]], bytes, Any]:
            parsed = urllib.parse.urlsplit(self.path)
            qs = urllib.parse.parse_qs(parsed.query)
            length = int(self.headers.get("Content-Length") or "0")
            raw = self.rfile.read(length) if length > 0 else b""
            encoding = (self.headers.get("Content-Encoding") or "identity").lower()
            decoded_raw = gzip.decompress(raw) if encoding == "gzip" and raw else raw
            ct = (self.headers.get("Content-Type") or "").lower()
            parsed_json = None
            if decoded_raw and "application/json" in ct:
                parsed_json = json.loads(decoded_raw.decode("utf-8"))
            state.record(
                {
                    "method": self.command,
                    "path": parsed.path,
                    "query": qs,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "raw_body": raw,
                    "decoded_body": decoded_raw,
                    "json": parsed_json,
                }
            )
            return parsed.path, qs, decoded_raw, parsed_json

        def _dispatch(self) -> None:
            path, qs, decoded_raw, body = self._read_request()
            auth = self.headers.get("Authorization", "")

            # Retry test endpoints
            if path == "/api/v1/retry-429":
                count = state.bump("429")
                if count == 1:
                    self._send_json(
                        429,
                        {"code": "RATE_LIMIT_EXCEEDED", "message": "Slow down", "request_id": "req_429", "details": []},
                        headers={"Retry-After": "0"},
                    )
                    return
                self._send_json(200, {"ok": True, "attempt": count})
                return

            if path == "/api/v1/retry-500":
                count = state.bump("500")
                if count == 1:
                    self._send_json(
                        500,
                        {"code": "INTERNAL_ERROR", "message": "Boom", "request_id": "req_500", "details": []},
                    )
                    return
                self._send_json(200, {"ok": True, "attempt": count})
                return

            if path == "/api/v1/retry-409-idempotency":
                count = state.bump("409")
                if count == 1:
                    self._send_json(
                        409,
                        {
                            "code": "IDEMPOTENCY_IN_FLIGHT",
                            "message": "In flight",
                            "request_id": "req_409",
                            "details": [],
                        },
                    )
                    return
                self._send_json(201, {"action": "create", "attempt": count}, headers={"X-Idempotency-Replayed": "true"})
                return

            if path == "/api/v1/no-retry-post-500":
                count = state.bump("post_500")
                self._send_json(
                    500,
                    {"code": "INTERNAL_ERROR", "message": "Post failed", "request_id": "req_p500", "details": []},
                )
                return

            if path == "/api/v1/error-leak":
                self._send_json(
                    401,
                    {
                        "code": "INVALID_API_KEY",
                        "message": "Bad key nxk_live_SUPERSECRET1234567890",
                        "request_id": "req_leak",
                        "details": [{"field": "Authorization", "code": "BAD", "message": "Bearer secret_jwt_xyz"}],
                    },
                )
                return

            # Data plane /api/v1/*
            if path == "/api/v1/me":
                self._send_json(200, {"client_id": "cli_1", "scopes": ["assets:read"], "auth_seen": auth})
                return

            if path in {"/api/v1/sites", "/api/v1/racks", "/api/v1/tags", "/api/v1/credentials", "/api/v1/assets"} and self.command == "GET":
                cursor = (qs.get("cursor") or [None])[0]
                resource = path.rsplit("/", 1)[-1]
                if not cursor:
                    self._send_json(
                        200,
                        {"items": [{"id": f"{resource}_1"}], "has_more": True, "next_cursor": "cur_page_2"},
                    )
                else:
                    self._send_json(
                        200,
                        {"items": [{"id": f"{resource}_2"}], "has_more": False, "next_cursor": None},
                    )
                return

            if path == "/api/v1/vendors":
                self._send_json(200, {"items": [{"code": "h3c", "name": "H3C"}]})
                return
            if path == "/api/v1/platforms":
                self._send_json(200, {"items": [{"platform_code": "h3c_comware"}]})
                return
            if path == "/api/v1/asset-types":
                self._send_json(200, {"items": [{"code": "network_device"}]})
                return

            if path == "/api/v1/assets/ast_1" and self.command == "GET":
                self._send_json(
                    200,
                    {"id": "ast_1", "public_id": "ast_1", "version": 3},
                    headers={"ETag": '"v3-abcdef012345678901234567"'},
                )
                return

            if path == "/api/v1/assets/ast_1" and self.command == "PATCH":
                if self.headers.get("If-Match") != '"v3-abcdef012345678901234567"':
                    self._send_json(
                        412,
                        {"code": "VERSION_CONFLICT", "message": "ETag mismatch", "request_id": "req_412", "details": []},
                    )
                    return
                self._send_json(
                    200,
                    {"action": "update", "asset": {"id": "ast_1", "version": 4}, "patch": body, "query": qs},
                    headers={"ETag": '"v4-abcdef012345678901234567"'},
                )
                return

            if path == "/api/v1/assets" and self.command == "POST":
                self._send_json(
                    201,
                    {"action": "create", "asset": {"public_id": "ast_new"}, "key": self.headers.get("Idempotency-Key")},
                    headers={"ETag": '"v1-new"', "Location": "/api/v1/assets/ast_new"},
                )
                return

            if path == "/api/v1/assets/upsert" and self.command == "POST":
                self._send_json(
                    200,
                    {"action": "update", "asset": {"public_id": "ast_up"}, "key": self.headers.get("Idempotency-Key")},
                )
                return

            if path in {
                "/api/v1/sites/batch-upsert",
                "/api/v1/racks/batch-upsert",
                "/api/v1/tags/batch-upsert",
                "/api/v1/assets/batch-upsert",
            }:
                self._send_json(
                    202,
                    {
                        "batch_id": "job_1",
                        "attempt": 1,
                        "status": "queued",
                        "dry_run": bool((body or {}).get("dry_run")),
                        "status_url": "/api/v1/import-jobs/job_1",
                        "created_at": "2026-12-29T00:00:00Z",
                    },
                )
                return

            if path == "/api/v1/import-jobs/job_1" and self.command == "GET":
                count = state.bump("job_poll")
                status = "running" if count == 1 else "completed"
                self._send_json(
                    200,
                    {
                        "batch_id": "job_1",
                        "attempt": 1,
                        "resource_type": "asset",
                        "dry_run": False,
                        "status": status,
                        "summary": {"total": 1, "created": 1},
                        "items_url": "/api/v1/import-jobs/job_1/items",
                    },
                )
                return

            if path == "/api/v1/import-jobs/job_1/items" and self.command == "GET":
                cursor = (qs.get("cursor") or [None])[0]
                if not cursor:
                    self._send_json(200, {"batch_id": "job_1", "items": [{"row": 1}], "has_more": True, "next_cursor": "p2"})
                else:
                    self._send_json(200, {"batch_id": "job_1", "items": [{"row": 2}], "has_more": False, "next_cursor": None})
                return

            if path == "/api/v1/import-jobs/job_1/retry" and self.command == "POST":
                self._send_json(202, {"batch_id": "job_1", "attempt": 2, "status": "queued"})
                return

            # Platform & login
            if path == "/api/login" and self.command == "POST":
                if (body or {}).get("username") == "mfa-user":
                    self._send_json(200, {"success": True, "mfa_required": True, "temp_token": "tmp_123"})
                    return
                self._send_json(200, {"success": True, "token": "jwt_mock_token", "user": {"username": "admin"}})
                return

            if path == "/api/health":
                self._send_json(200, {"status": "ok"})
                return

            if path == "/api/upload" and self.command == "POST":
                self._send_json(
                    200,
                    {
                        "content_type": self.headers.get("Content-Type"),
                        "body_preview": decoded_raw.decode("utf-8", errors="replace"),
                    },
                )
                return

            if path == "/api/form" and self.command == "POST":
                self._send_json(
                    200,
                    {
                        "content_type": self.headers.get("Content-Type"),
                        "body": decoded_raw.decode("utf-8", errors="replace"),
                    },
                )
                return

            if path == "/api/binary" and self.command == "GET":
                self._send_bytes(200, b"\x89PNG\r\n\x1a\n", "image/png")
                return

            if path == "/api/fastapi-error":
                self._send_json(422, {"detail": [{"loc": ["body", "name"], "msg": "Field required"}]})
                return

            if path == "/api/v1/ai/chat-stream" and self.command == "POST":
                sse = (
                    "event: delta\n"
                    'data: {"text":"hello"}\n'
                    "id: 1\n\n"
                    "event: done\n"
                    'data: {"ok":true}\n\n'
                ).encode("utf-8")
                self._send_bytes(200, sse, "text/event-stream")
                return

            if path == "/api/v1/ai/chat" and self.command == "POST":
                self._send_json(200, {"reply": "ok"})
                return

            # Admin plane /api/open-api/*
            if path == "/api/open-api/clients" and self.command == "POST":
                self._send_json(201, {"success": True, "data": {"client": {"id": "cli_1"}, "api_key": "nxk_live_once"}})
                return
            if path == "/api/open-api/clients" and self.command == "GET":
                self._send_json(200, {"success": True, "data": [{"id": "cli_1"}]})
                return
            if path == "/api/open-api/clients/cli_1" and self.command == "GET":
                self._send_json(200, {"success": True, "data": {"id": "cli_1"}})
                return
            if path == "/api/open-api/clients/cli_1/rotate" and self.command == "POST":
                self._send_json(200, {"success": True, "data": {"client": {"id": "cli_1"}, "api_key": "nxk_live_two"}})
                return
            if path == "/api/open-api/clients/cli_1/revoke" and self.command == "POST":
                self._send_json(200, {"success": True, "data": {"id": "cli_1", "is_active": False}})
                return
            if path == "/api/open-api/audit-logs":
                self._send_json(200, {"success": True, "data": [{"id": "aud_1"}]})
                return
            if path == "/api/open-api/mappings":
                self._send_json(200, {"success": True, "data": [{"id": "map_1"}]})
                return
            if path == "/api/open-api/import-jobs":
                self._send_json(200, {"success": True, "data": [{"batch_id": "job_1"}]})
                return
            if path == "/api/open-api/import-jobs/job_1/items":
                self._send_json(200, {"success": True, "data": {"job": {"batch_id": "job_1"}, "items": []}})
                return

            # Generic domain checks
            if path in {"/api/users", "/api/assets", "/api/sites", "/api/racks", "/api/devices", "/api/ipam/subnets", "/api/alerts", "/api/alert-rules", "/api/playbooks"}:
                self._send_json(200, {"path": path, "method": self.command})
                return

            self._send_json(404, {"code": "NOT_FOUND", "message": f"Unknown path: {path}", "request_id": "req_404", "details": []})

        do_GET = _dispatch
        do_POST = _dispatch
        do_PUT = _dispatch
        do_PATCH = _dispatch
        do_DELETE = _dispatch
        do_HEAD = _dispatch

    return MockHandler


class TestNexoraSDK(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.state = _MockState()
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), _make_handler(cls.state))
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=5)

    def setUp(self) -> None:
        with self.state.lock:
            self.state.requests.clear()
            self.state.counters.clear()

    def test_version_and_redaction(self) -> None:
        self.assertEqual(__version__, "1.0.0")
        open_client = NexoraOpenClient(self.base_url, "nxk_live_VERYSECRETTOKEN")
        self.assertNotIn("VERYSECRETTOKEN", repr(open_client))
        plat_client = NexoraClient(self.base_url, token="my_secret_jwt_123")
        self.assertNotIn("my_secret_jwt_123", repr(plat_client))

        with self.assertRaises(NexoraAPIError) as ctx:
            open_client.request("GET", "/api/v1/error-leak")
        self.assertEqual(ctx.exception.status_code, 401)
        self.assertEqual(ctx.exception.code, "INVALID_API_KEY")
        self.assertNotIn("SUPERSECRET1234567890", str(ctx.exception))
        self.assertIn("***REDACTED***", str(ctx.exception))

    def test_open_client_identity_and_iterators(self) -> None:
        client = NexoraOpenClient(self.base_url, "nxk_live_test_key")
        me = client.me()
        self.assertEqual(me["auth_seen"], "Bearer nxk_live_test_key")
        self.assertTrue(self.state.requests[-1]["headers"]["x-request-id"].startswith("req_"))

        self.assertEqual([x["id"] for x in client.iter_sites(page_size=1)], ["sites_1", "sites_2"])
        self.assertEqual([x["id"] for x in client.iter_racks(page_size=1)], ["racks_1", "racks_2"])
        self.assertEqual([x["id"] for x in client.iter_tags(page_size=1)], ["tags_1", "tags_2"])
        self.assertEqual([x["id"] for x in client.iter_credentials(protocol="snmp")], ["credentials_1", "credentials_2"])
        self.assertEqual([x["id"] for x in client.iter_assets(updated_after="2026-12-01T00:00:00Z")], ["assets_1", "assets_2"])
        self.assertEqual(client.list_vendors()["items"][0]["code"], "h3c")
        self.assertEqual(client.list_platforms()["items"][0]["platform_code"], "h3c_comware")
        self.assertEqual(client.list_asset_types()["items"][0]["code"], "network_device")

    def test_asset_write_etag_and_412_no_retry(self) -> None:
        client = NexoraOpenClient(self.base_url, "nxk_live_test_key", max_retries=2)
        created = client.create_asset({"hostname": "sw01"}, idempotency_key="idem-001")
        self.assertEqual(created["action"], "create")
        self.assertEqual(created["key"], "idem-001")

        # Auto-generated Idempotency-Key + gzip compression
        upserted = client.upsert_asset({"external_id": "ext-1"}, compress=True)
        self.assertEqual(upserted["action"], "update")
        self.assertTrue(upserted["key"].startswith("nxk-"))
        last_req = self.state.requests[-1]
        self.assertEqual(last_req["headers"]["content-encoding"], "gzip")
        self.assertEqual(json.loads(last_req["decoded_body"].decode("utf-8")), {"external_id": "ext-1"})

        asset, etag = client.get_asset_with_etag("ast_1")
        self.assertEqual(asset["version"], 3)
        self.assertEqual(etag, '"v3-abcdef012345678901234567"')

        patched = client.patch_asset("ast_1", {"notes": None}, if_match=etag, auto_create_tags=True)
        self.assertEqual(patched["asset"]["version"], 4)
        self.assertEqual(patched["query"]["auto_create_tags"], ["true"])

        # 412 must fail immediately without retry
        with self.assertRaises(NexoraAPIError) as ctx:
            client.patch_asset("ast_1", {"notes": "x"}, if_match='"stale"')
        self.assertEqual(ctx.exception.status_code, 412)
        self.assertEqual(ctx.exception.code, "VERSION_CONFLICT")
        self.assertEqual(len([r for r in self.state.requests if r["method"] == "PATCH"]), 2)

    def test_batch_import_wait_and_retry(self) -> None:
        client = NexoraOpenClient(self.base_url, "nxk_live_test_key")
        for fn in (
            client.batch_upsert_sites,
            client.batch_upsert_racks,
            client.batch_upsert_tags,
            client.batch_upsert_assets,
        ):
            res = fn([{"row": 1, "external_id": "e1"}], dry_run=True)
            self.assertEqual(res["batch_id"], "job_1")

        final = client.wait_import_job("job_1", poll_interval=0.05, timeout=5.0)
        self.assertEqual(final["status"], "completed")
        self.assertEqual([x["row"] for x in client.iter_import_job_items("job_1", action="failed")], [1, 2])
        retried = client.retry_import_job("job_1")
        self.assertEqual(retried["attempt"], 2)

    def test_retries_429_500_409_and_non_idempotent_post(self) -> None:
        client = NexoraOpenClient(self.base_url, "nxk_live_test_key", max_retries=2)
        self.assertTrue(client.request("GET", "/api/v1/retry-429").data["ok"])
        self.assertTrue(client.request("GET", "/api/v1/retry-500").data["ok"])

        resp_409 = client.request(
            "POST",
            "/api/v1/retry-409-idempotency",
            json_body={"a": 1},
            headers={"Idempotency-Key": "idem-409"},
        )
        self.assertEqual(resp_409.status_code, 201)
        self.assertEqual(resp_409.get_header("X-Idempotency-Replayed"), "true")

        # POST without Idempotency-Key must NOT auto-retry on 500
        with self.assertRaises(NexoraAPIError) as ctx:
            client.request("POST", "/api/v1/no-retry-post-500", json_body={"a": 1})
        self.assertEqual(ctx.exception.status_code, 500)
        self.assertEqual(self.state.counters["post_500"], 1)

    def test_platform_login_verbs_upload_binary_and_errors(self) -> None:
        client = NexoraClient.login(self.base_url, "admin", "pw")
        self.assertEqual(client.get("/api/health").json()["status"], "ok")
        self.assertEqual(client.head("/api/health").status_code, 200)
        self.assertEqual(client.put("/api/assets", json_body={"a": 1}).status_code, 200)
        self.assertEqual(client.patch("/api/assets", json_body={"a": 2}).status_code, 200)
        self.assertEqual(client.delete("/api/assets", params={"id": 1}).status_code, 200)

        with self.assertRaises(NexoraAPIError) as mfa_ctx:
            NexoraClient.login(self.base_url, "mfa-user", "pw")
        self.assertEqual(mfa_ctx.exception.code, "MFA_REQUIRED")

        # Multipart with form_fields=
        up1 = client.post(
            "/api/upload",
            files={"file": ("switch.svg", b"<svg/>", "image/svg+xml")},
            form_fields={"category": "core"},
        )
        self.assertIn("multipart/form-data", up1.data["content_type"])
        self.assertIn("switch.svg", up1.data["body_preview"])
        self.assertIn("core", up1.data["body_preview"])

        # Multipart with data= mapping alias
        up2 = client.post(
            "/api/upload",
            files={"file": ("plan.png", b"\x89PNG", "image/png")},
            data={"floor": "2F"},
        )
        self.assertIn("plan.png", up2.data["body_preview"])
        self.assertIn("2F", up2.data["body_preview"])

        # Form-urlencoded bytes payload
        form_resp = client.request(
            "POST",
            "/api/form",
            data=b"query=up",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        self.assertEqual(form_resp.data["body"], "query=up")

        # Binary aliases
        bin_resp = client.get("/api/binary")
        self.assertIsInstance(bin_resp, APIResponse)
        self.assertEqual(bin_resp.raw_body, b"\x89PNG\r\n\x1a\n")
        self.assertEqual(bin_resp.content, bin_resp.raw_body)
        self.assertEqual(bin_resp.body, bin_resp.raw_body)

        # FastAPI validation detail error parsing
        with self.assertRaises(NexoraAPIError) as err_ctx:
            client.get("/api/fastapi-error")
        self.assertEqual(err_ctx.exception.status_code, 422)
        self.assertEqual(err_ctx.exception.code, "VALIDATION_ERROR")
        self.assertEqual(len(err_ctx.exception.details), 1)

    def test_admin_namespace_domains_sse_and_ws_url(self) -> None:
        client = NexoraClient(self.base_url, token="admin_jwt")
        adm = client.open_api_admin
        self.assertEqual(adm.create_client({"name": "c"})["data"]["api_key"], "nxk_live_once")
        self.assertEqual(len(adm.list_clients()["data"]), 1)
        self.assertEqual(adm.get_client("cli_1")["data"]["id"], "cli_1")
        self.assertEqual(adm.rotate_client_key("cli_1")["data"]["api_key"], "nxk_live_two")
        self.assertFalse(adm.revoke_client("cli_1")["data"]["is_active"])
        self.assertEqual(len(adm.list_audit_logs(client_id="cli_1")["data"]), 1)
        self.assertEqual(len(adm.list_mappings(resource_type="asset")["data"]), 1)
        self.assertEqual(len(adm.list_import_jobs(resource_type="asset")["data"]), 1)
        self.assertEqual(adm.get_import_job_items("job_1")["data"]["job"]["batch_id"], "job_1")

        # All 6 domain namespaces
        self.assertEqual(client.system.health()["status"], "ok")
        self.assertEqual(client.assets_dcim.list_assets()["path"], "/api/assets")
        self.assertEqual(client.network_ipam.list_devices()["path"], "/api/devices")
        self.assertEqual(client.monitoring_alerts.list_alerts()["path"], "/api/alerts")
        self.assertEqual(client.automation_config.list_playbooks()["path"], "/api/playbooks")
        self.assertEqual(client.ops_ai.chat({"message": "hi"})["reply"], "ok")

        # SSE streaming
        events = list(client.stream_sse("POST", "/api/v1/ai/chat-stream", json_body={"message": "hi"}))
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["event"], "delta")
        self.assertEqual(events[0]["data"], {"text": "hello"})
        self.assertEqual(events[0]["id"], "1")
        self.assertEqual(events[1]["event"], "done")

        # ws_url
        https_client = NexoraClient("https://198.51.100.10:8443", token="t")
        self.assertEqual(
            https_client.ws_url("/api/ws/playbook/exec_1", params={"tail": 50}),
            "wss://198.51.100.10:8443/api/ws/playbook/exec_1?tail=50",
        )
        self.assertEqual(
            client.ws_url("/api/ws/playbook/exec_1"),
            f"ws://127.0.0.1:{self.port}/api/ws/playbook/exec_1",
        )


if __name__ == "__main__":
    unittest.main()
