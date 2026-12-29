"""Real end-to-end integration tests: nexora_sdk <-> real FastAPI + Uvicorn (+ isolated PostgreSQL).

Runs against:
  1. Real ``create_open_api_app()`` mounted at ``/api/v1`` + real ``open_api_admin.router``
     mounted at ``/api/open-api`` inside a real Uvicorn TCP server on ``127.0.0.1:<free_port>``.
  2. Real isolated PostgreSQL test database (``nexora_pytest_sdke2e_*``) via
     ``backend/tests/pg_test_utils.py`` for full write/idempotency/ETag/412/batch-upsert E2E.
     Always drops the temporary database in ``tearDownClass``.

In pure stdlib environments lacking ``fastapi``/``uvicorn`` (or without ``DATABASE_URL``),
tests cleanly ``skipTest``. In the project ``.venv`` with local PostgreSQL, 0 tests skip.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
SDK_ROOT = REPO_ROOT / "sdk" / "python"

for _p in (str(BACKEND_DIR), str(REPO_ROOT), str(SDK_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from nexora_sdk import NexoraAPIError, NexoraClient, NexoraOpenClient

try:
    import uvicorn
    from fastapi import FastAPI

    _HAS_FASTAPI = True
except ImportError:  # pragma: no cover - pure stdlib environment
    _HAS_FASTAPI = False


def _load_database_url_if_needed() -> bool:
    """Populate ``DATABASE_URL`` strictly in-process from main repo ``.env`` if unset (never printed)."""
    existing = os.environ.get("DATABASE_URL", "").strip()
    if existing.lower().startswith(("postgresql://", "postgres://")):
        return True

    candidates: list[Path] = [REPO_ROOT / ".env"]
    try:
        common = subprocess.check_output(
            ["git", "rev-parse", "--git-common-dir"],
            cwd=str(REPO_ROOT),
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if common:
            common_path = Path(common)
            if not common_path.is_absolute():
                common_path = (REPO_ROOT / common_path).resolve()
            if common_path.name == ".git":
                candidates.append(common_path.parent / ".env")
    except Exception:
        pass

    for env_path in candidates:
        if not env_path.is_file():
            continue
        for line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            stripped = line.strip()
            if stripped.startswith("DATABASE_URL="):
                val = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                if val.lower().startswith(("postgresql://", "postgres://")):
                    os.environ["DATABASE_URL"] = val
                    return True
    return False


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


class _EphemeralLicense:
    """Mirrors backend/tests/conftest.py ephemeral Ed25519 license bootstrapper."""

    def __init__(self) -> None:
        self._tmp_dir: str | None = None
        self._saved_env: dict[str, str | None] = {}
        self._saved_pem: str | None = None

    def start(self) -> None:
        os.environ.setdefault("CREDENTIAL_ENCRYPTION_KEY", "test-only-credential-placeholder")
        if os.environ.get("NEXORA_LICENSE_PUBLIC_KEY") or os.environ.get("NEXORA_LICENSE_PUBLIC_KEY_FILE"):
            return
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        import core.license as license_mod

        self._saved_env = {
            "NEXORA_LICENSE_PUBLIC_KEY": os.environ.get("NEXORA_LICENSE_PUBLIC_KEY"),
            "NEXORA_LICENSE_PATH": os.environ.get("NEXORA_LICENSE_PATH"),
        }
        self._saved_pem = license_mod.EMBEDDED_PUBLIC_KEY_PEM

        self._tmp_dir = tempfile.mkdtemp(prefix="nexora_sdk_e2e_lic_")
        priv = Ed25519PrivateKey.generate()
        pub_raw = priv.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        pub_b64 = base64.urlsafe_b64encode(pub_raw).decode("ascii").rstrip("=")
        now = datetime.now(timezone.utc).replace(microsecond=0)
        payload = {
            "license_id": "NX-SDK-E2E-EPHEMERAL",
            "customer": "Nexora SDK E2E Test",
            "edition": "Enterprise",
            "license_type": "dev",
            "issued_at": now.isoformat().replace("+00:00", "Z"),
            "not_before": (now - timedelta(minutes=5)).isoformat().replace("+00:00", "Z"),
            "expire_at": (now + timedelta(days=30)).isoformat().replace("+00:00", "Z"),
            "max_version": "99.99.99",
            "machine_id": "",
            "modules": ["*"],
            "quotas": {},
        }
        payload_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
        sig = priv.sign(b"nexora-license-v1:" + payload_bytes)
        envelope = {
            "format": "nexora-license-v1",
            "alg": "Ed25519",
            "kid": "sdke2e",
            "payload": base64.urlsafe_b64encode(payload_bytes).decode("ascii").rstrip("="),
            "signature": base64.urlsafe_b64encode(sig).decode("ascii").rstrip("="),
        }
        lic_path = Path(self._tmp_dir) / "e2e.lic"
        lic_path.write_text(json.dumps(envelope), encoding="utf-8")
        os.environ["NEXORA_LICENSE_PUBLIC_KEY"] = pub_b64
        os.environ["NEXORA_LICENSE_PATH"] = str(lic_path)
        license_mod.EMBEDDED_PUBLIC_KEY_PEM = ""
        license_mod.invalidate_license_cache()

    def stop(self) -> None:
        if self._saved_env:
            import core.license as license_mod

            for key, value in self._saved_env.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            if self._saved_pem is not None:
                license_mod.EMBEDDED_PUBLIC_KEY_PEM = self._saved_pem
            license_mod.invalidate_license_cache()
        if self._tmp_dir:
            shutil.rmtree(self._tmp_dir, ignore_errors=True)
            self._tmp_dir = None


class _UvicornServerThread:
    """Runs a real Uvicorn HTTP server on an ephemeral loopback port in a daemon thread."""

    def __init__(self, app: Any) -> None:
        self.port = _find_free_port()
        self.base_url = f"http://127.0.0.1:{self.port}"
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=self.port,
            log_level="error",
            access_log=False,
        )
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def start(self) -> None:
        self.thread.start()
        deadline = time.monotonic() + 10.0
        while not self.server.started:
            if not self.thread.is_alive():
                raise RuntimeError("Uvicorn server thread exited prematurely.")
            if time.monotonic() > deadline:
                raise RuntimeError("Timed out waiting for Uvicorn server startup.")
            time.sleep(0.05)

    def stop(self) -> None:
        self.server.should_exit = True
        self.thread.join(timeout=5.0)


def _mount_combined_app(repo: Any, rate_limiter: Any, admin_repo_mod: Any) -> FastAPI:
    from open_api.app import create_open_api_app

    root = FastAPI(title="Nexora SDK E2E Harness")
    open_app = create_open_api_app(repo=repo, rate_limiter=rate_limiter)
    root.mount("/api/v1", open_app)
    root.include_router(admin_repo_mod.router, prefix="/api")

    # Override ONLY the admin RBAC dependency to inject a deterministic test Administrator
    admin_user = {"id": "usr_admin_e2e", "username": "e2e-admin", "role": "Administrator"}
    for dep in admin_repo_mod.router.dependencies:
        root.dependency_overrides[dep.dependency] = lambda: admin_user
    for route in admin_repo_mod.router.routes:
        dependant = getattr(route, "dependant", None)
        if dependant is not None:
            for dep in dependant.dependencies:
                if dep.call is not None:
                    root.dependency_overrides[dep.call] = lambda: admin_user
    return root


_MODULE_STATE: dict[str, Any] = {}


def setUpModule() -> None:
    if not _HAS_FASTAPI:
        raise unittest.SkipTest("fastapi/uvicorn not installed in this Python interpreter")
    if not _load_database_url_if_needed():
        raise unittest.SkipTest("PostgreSQL DATABASE_URL not configured")

    lic = _EphemeralLicense()
    lic.start()
    _MODULE_STATE["license"] = lic

    import database.core as database_core
    import database.schema as database_schema
    from backend.tests.pg_test_utils import (
        capture_database_state,
        close_database_pool,
        create_test_database,
        drop_test_database,
        switch_database,
        validate_test_server_url,
    )

    validate_test_server_url(database_core._DATABASE_URL)
    saved_state = capture_database_state()
    target = create_test_database(database_core._DATABASE_URL, purpose="sdke2e")
    _MODULE_STATE.update(
        {
            "saved_state": saved_state,
            "target": target,
            "close_pool": close_database_pool,
            "drop_db": drop_test_database,
            "switch_db": switch_database,
        }
    )
    try:
        switch_database(target.url, initialized=False)
        database_schema.init_db()
        import core.license as license_mod

        license_mod.invalidate_license_cache()
    except Exception:
        tearDownModule()
        raise


def tearDownModule() -> None:
    close_pool = _MODULE_STATE.pop("close_pool", None)
    switch_db = _MODULE_STATE.pop("switch_db", None)
    drop_db = _MODULE_STATE.pop("drop_db", None)
    saved_state = _MODULE_STATE.pop("saved_state", None)
    target = _MODULE_STATE.pop("target", None)
    lic = _MODULE_STATE.pop("license", None)

    if close_pool is not None:
        close_pool()
    if switch_db is not None and saved_state is not None:
        switch_db(saved_state.url, initialized=saved_state.initialized)
    if drop_db is not None and target is not None:
        drop_db(target)
    if lic is not None:
        lic.stop()


class TestFastAPIInMemoryE2E(unittest.TestCase):
    """Layer A1: real SDK <-> real Uvicorn + FastAPI Open API sub-app + Admin router."""

    @classmethod
    def setUpClass(cls) -> None:
        from api import open_api_admin
        from open_api.auth import ClientRateLimiter
        from backend.tests.open_api.test_open_api_core import InMemoryOpenAPIRepository

        cls.admin_mod = open_api_admin
        cls._prev_admin_repo = open_api_admin.get_admin_open_api_repo()
        cls.repo = InMemoryOpenAPIRepository()
        cls._seed_data()

        open_api_admin.set_admin_open_api_repo(cls.repo)
        cls.rate_limiter = ClientRateLimiter()
        cls.app = _mount_combined_app(cls.repo, cls.rate_limiter, open_api_admin)
        cls.uvicorn = _UvicornServerThread(cls.app)
        cls.uvicorn.start()
        cls.base_url = cls.uvicorn.base_url

    @classmethod
    def _seed_data(cls) -> None:
        cls.repo.sites = [
            {
                "id": "site-bj",
                "public_id": "site-bj",
                "version": 1,
                "site_code": "BJ-01",
                "site_name": "北京一区",
                "updated_at": "2026-12-15T01:00:00Z",
            },
            {
                "id": "site-sh",
                "public_id": "site-sh",
                "version": 1,
                "site_code": "SH-01",
                "site_name": "上海一区",
                "updated_at": "2026-12-15T02:00:00Z",
            },
        ]
        cls.repo.racks = [
            {
                "id": "rack-a01",
                "public_id": "rack-a01",
                "version": 1,
                "site_id": "site-bj",
                "rack_code": "A-01",
                "rack_name": "核心柜A01",
                "total_u": 42,
                "updated_at": "2026-12-15T01:00:00Z",
            }
        ]
        cls.repo.tags = [
            {
                "id": "tag-1",
                "category": "env",
                "code": "prod",
                "label": "Production",
                "label_zh": "生产",
                "updated_at": "2026-12-15T01:00:00Z",
            }
        ]
        cls.repo.platforms = [
            {
                "platform_code": "h3c_comware",
                "name_en": "H3C Comware",
                "name_zh": "华三 Comware",
                "vendor": "h3c",
                "connection_driver": "hp_comware",
                "status": "ACTIVE",
            }
        ]
        cls.repo.credentials = [
            {
                "id": "cred-snmp-1",
                "name": "BJ-SNMPv3",
                "credential_type": "snmp",
                "protocol": "snmp",
                "secret": "NEVER_EXPOSE_SECRET",
                "snmp_community": "NEVER_EXPOSE_COMMUNITY",
                "created_at": "2026-12-15T01:00:00Z",
            }
        ]
        cls.repo.assets = [
            {
                "id": f"ast-{i}",
                "public_id": f"ast-pub-{i:03d}",
                "version": i,
                "asset_type": "network_device",
                "hostname": f"bj-core-sw{i:02d}",
                "management_ip": f"198.51.100.{10 + i}",
                "site_id": "site-bj",
                "site_name": "北京一区",
                "external_id": f"ext-{i:03d}",
                "password": "NEVER_EXPOSE_PASSWORD",
                "snmp_community": "NEVER_EXPOSE_SNMP",
                "updated_at": f"2026-12-15T01:0{i}:00Z",
            }
            for i in range(1, 6)
        ]

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "uvicorn"):
            cls.uvicorn.stop()
        if hasattr(cls, "admin_mod"):
            cls.admin_mod.set_admin_open_api_repo(cls._prev_admin_repo)

    def _create_scoped_client(self, scopes: list[str], rpm: int = 120, allowed_site_ids: list[str] | None = None) -> tuple[str, str]:
        admin = NexoraClient(self.base_url, token="admin-session-placeholder")
        created = admin.open_api_admin.create_client(
            {
                "name": f"sdk-e2e-{uuid.uuid4().hex[:6]}",
                "tenant_id": "tenant-default",
                "source_code": "sdk_e2e",
                "scopes": scopes,
                "allowed_site_ids": allowed_site_ids if allowed_site_ids is not None else ["site-bj"],
                "writable_fields": [],
                "rate_limit_rpm": rpm,
                "max_active_jobs": 2,
                "allowed_cidrs": [],
            }
        )
        self.assertTrue(created["success"])
        api_key = created["data"]["api_key"]
        client_id = created["data"]["client"]["id"]
        self.assertTrue(api_key.startswith("nxk_live_"))
        return client_id, api_key

    def test_full_admin_and_data_plane_lifecycle_over_tcp(self) -> None:
        admin = NexoraClient(self.base_url, token="admin-session-placeholder")
        client_id, api_key = self._create_scoped_client(
            ["assets:read", "master_data:read", "credentials:read"],
            rpm=120,
        )

        # Admin list/get must NEVER leak plaintext api_key or key_hash
        listed = admin.open_api_admin.list_clients(limit=50)
        self.assertTrue(listed["success"])
        self.assertNotIn(api_key, json.dumps(listed))
        self.assertNotIn("key_hash", json.dumps(listed))

        detail = admin.open_api_admin.get_client(client_id)
        self.assertEqual(detail["data"]["id"], client_id)
        self.assertNotIn(api_key, json.dumps(detail))

        # Data plane /api/v1/me
        open_client = NexoraOpenClient(self.base_url, api_key, max_retries=0)
        me = open_client.me()
        self.assertEqual(me["client_id"], client_id)
        self.assertEqual(sorted(me["scopes"]), ["assets:read", "credentials:read", "master_data:read"])

        # Multi-page cursor iteration across 5 assets (page_size=2 -> 3 HTTP calls)
        all_assets = list(open_client.iter_assets(page_size=2))
        self.assertEqual([a["public_id"] for a in all_assets], [f"ast-pub-{i:03d}" for i in range(1, 6)])
        self.assertNotIn("NEVER_EXPOSE_PASSWORD", json.dumps(all_assets))
        self.assertNotIn("NEVER_EXPOSE_SNMP", json.dumps(all_assets))

        # Master data & dictionaries & masked credentials
        self.assertEqual([s["site_code"] for s in open_client.iter_sites(page_size=1)], ["BJ-01"])
        self.assertEqual([r["rack_code"] for r in open_client.iter_racks(page_size=1)], ["A-01"])
        self.assertEqual([t["code"] for t in open_client.iter_tags(page_size=1)], ["prod"])
        self.assertTrue(any(v["code"] == "h3c" for v in open_client.list_vendors()["items"]))
        self.assertEqual(open_client.list_platforms()["items"][0]["platform_code"], "h3c_comware")
        self.assertTrue(any(a["code"] == "network_device" for a in open_client.list_asset_types()["items"]))

        creds = list(open_client.iter_credentials(protocol="snmp"))
        self.assertEqual(len(creds), 1)
        self.assertNotIn("NEVER_EXPOSE_SECRET", json.dumps(creds))
        self.assertNotIn("NEVER_EXPOSE_COMMUNITY", json.dumps(creds))

        # Single asset + strong ETag + 404 ASSET_NOT_FOUND
        asset, etag = open_client.get_asset_with_etag("ast-pub-001")
        self.assertEqual(asset["public_id"], "ast-pub-001")
        self.assertTrue(etag.startswith('"v1-') and etag.endswith('"'), f"Unexpected ETag: {etag!r}")

        with self.assertRaises(NexoraAPIError) as err404:
            open_client.get_asset("ast-does-not-exist")
        self.assertEqual(err404.exception.status_code, 404)
        self.assertEqual(err404.exception.code, "ASSET_NOT_FOUND")
        self.assertTrue(err404.exception.request_id)

        # Rotate key: old key immediately rejected, new key succeeds
        rotated = admin.open_api_admin.rotate_client_key(client_id)
        new_key = rotated["data"]["api_key"]
        self.assertNotEqual(new_key, api_key)

        with self.assertRaises(NexoraAPIError) as err_old:
            open_client.me()
        self.assertEqual(err_old.exception.status_code, 401)
        self.assertEqual(err_old.exception.code, "INVALID_API_KEY")

        rotated_client = NexoraOpenClient(self.base_url, new_key, max_retries=0)
        self.assertEqual(rotated_client.me()["client_id"], client_id)

        # Revoke client: immediately 401 API_KEY_REVOKED
        revoked = admin.open_api_admin.revoke_client(client_id)
        self.assertFalse(revoked["data"]["is_active"])
        with self.assertRaises(NexoraAPIError) as err_rev:
            rotated_client.me()
        self.assertEqual(err_rev.exception.status_code, 401)
        self.assertEqual(err_rev.exception.code, "API_KEY_REVOKED")

        # Audit logs recorded & redacted
        audit = admin.open_api_admin.list_audit_logs(client_id=client_id, limit=50)
        self.assertGreaterEqual(len(audit["data"]), 1)
        audit_dump = json.dumps(audit)
        self.assertNotIn(api_key, audit_dump)
        self.assertNotIn(new_key, audit_dump)

    def test_auth_scope_validation_gzip_and_rate_limit_errors(self) -> None:
        # 1. Forged JWT rejected with 401 INVALID_API_KEY
        fake_jwt_client = NexoraOpenClient(self.base_url, "eyJhbGciOiJIUzI1NiJ9.fake.sig", max_retries=0)
        with self.assertRaises(NexoraAPIError) as err_jwt:
            fake_jwt_client.me()
        self.assertEqual(err_jwt.exception.status_code, 401)
        self.assertEqual(err_jwt.exception.code, "INVALID_API_KEY")

        # 2. Missing scope -> 403 INSUFFICIENT_SCOPE
        _, ro_key = self._create_scoped_client(["master_data:read"], rpm=120)
        ro_client = NexoraOpenClient(self.base_url, ro_key, max_retries=0)
        with self.assertRaises(NexoraAPIError) as err_scope:
            ro_client.list_assets()
        self.assertEqual(err_scope.exception.status_code, 403)
        self.assertEqual(err_scope.exception.code, "INSUFFICIENT_SCOPE")

        # 3. Gzip request through real GzipAndBodyCapMiddleware -> reaches Pydantic validation (422)
        _, w_key = self._create_scoped_client(["assets:write"], rpm=120)
        w_client = NexoraOpenClient(self.base_url, w_key, max_retries=0)
        with self.assertRaises(NexoraAPIError) as err_422:
            w_client.create_asset({"unexpected_bogus_field": "x"}, idempotency_key="gzip-val-01", compress=True)
        self.assertEqual(err_422.exception.status_code, 422)
        self.assertEqual(err_422.exception.code, "VALIDATION_ERROR")
        self.assertGreaterEqual(len(err_422.exception.details), 1)

        # 4. Real ClientRateLimiter -> 429 RATE_LIMIT_EXCEEDED with Retry-After
        _, rl_key = self._create_scoped_client(["assets:read"], rpm=2)
        rl_client = NexoraOpenClient(self.base_url, rl_key, max_retries=0)
        self.assertIn("client_id", rl_client.me())
        self.assertIn("client_id", rl_client.me())
        with self.assertRaises(NexoraAPIError) as err_429:
            rl_client.me()
        self.assertEqual(err_429.exception.status_code, 429)
        self.assertEqual(err_429.exception.code, "RATE_LIMIT_EXCEEDED")
        self.assertIsNotNone(err_429.exception.retry_after)
        self.assertGreaterEqual(err_429.exception.retry_after, 0.0)

    def test_openapi_schema_isolation(self) -> None:
        client = NexoraClient(self.base_url)
        schema = client.get("/api/v1/openapi.json").data
        paths = set(schema["paths"].keys())
        expected_paths = {
            "/me",
            "/sites",
            "/racks",
            "/tags",
            "/vendors",
            "/platforms",
            "/asset-types",
            "/credentials",
            "/assets",
            "/assets/{asset_id}",
            "/assets/upsert",
            "/sites/batch-upsert",
            "/racks/batch-upsert",
            "/tags/batch-upsert",
            "/assets/batch-upsert",
            "/import-jobs/{batch_id}",
            "/import-jobs/{batch_id}/items",
            "/import-jobs/{batch_id}/retry",
        }
        self.assertEqual(paths, expected_paths)
        # Count HTTP operations across all paths (must equal 20)
        op_count = sum(
            len([m for m in ops if m in {"get", "post", "put", "patch", "delete"}])
            for ops in schema["paths"].values()
        )
        self.assertEqual(op_count, 20)
        dump = json.dumps(schema)
        self.assertNotIn("/open-api", dump)
        self.assertNotIn("/api/v1/ai", dump)
        bearer = schema.get("components", {}).get("securitySchemes", {}).get("BearerAuth")
        self.assertIsNotNone(bearer)
        self.assertEqual(bearer.get("type"), "http")
        self.assertEqual(bearer.get("scheme"), "bearer")
        self.assertEqual(schema.get("info", {}).get("title"), "Nexora 开放平台 API v1")
        all_tags = {
            tag
            for path_ops in schema["paths"].values()
            for op in path_ops.values()
            if isinstance(op, dict)
            for tag in (op.get("tags") or [])
        }
        self.assertEqual(all_tags, {"身份与基础主数据", "物理资产读写", "异步批量同步与导入作业"})
        self.assertEqual(schema.get("security"), [{"BearerAuth": []}])


class TestFastAPIPostgresWriteE2E(unittest.TestCase):
    """Layer A2: real SDK <-> real Uvicorn + FastAPI + isolated PostgreSQL test DB."""

    @classmethod
    def setUpClass(cls) -> None:
        import database.core as database_core
        from api import open_api_admin
        from open_api.auth import ClientRateLimiter
        from open_api.repository import DatabaseOpenAPIRepository

        cls._admin_mod = open_api_admin
        cls._prev_admin_repo = open_api_admin.get_admin_open_api_repo()

        # Seed one site & rack directly in the module's isolated nexora_pytest_sdke2e_* DB
        cls.site_id = f"site-sdke2e-{uuid.uuid4().hex[:6]}"
        cls.rack_id = f"rack-sdke2e-{uuid.uuid4().hex[:6]}"
        now = datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
        conn = database_core.get_db_connection()
        try:
            conn.execute(
                "INSERT INTO sites (id, site_code, site_name, tenant_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                (cls.site_id, "E2E-DC1", "SDK E2E DC", "tenant-default", now, now),
            )
            conn.execute(
                "INSERT INTO racks (id, site_id, rack_code, rack_name, name, datacenter, total_u) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (cls.rack_id, cls.site_id, "E2E-A01", "Rack A01", "Rack A01", "SDK E2E DC", 42),
            )
            conn.commit()
        finally:
            conn.close()

        pg_repo = DatabaseOpenAPIRepository()
        open_api_admin.set_admin_open_api_repo(pg_repo)
        cls.app = _mount_combined_app(pg_repo, ClientRateLimiter(), open_api_admin)
        cls.uvicorn = _UvicornServerThread(cls.app)
        cls.uvicorn.start()
        cls.base_url = cls.uvicorn.base_url

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "uvicorn"):
            cls.uvicorn.stop()
        if hasattr(cls, "_admin_mod"):
            cls._admin_mod.set_admin_open_api_repo(cls._prev_admin_repo)

    def test_postgres_write_idempotency_etag_412_and_batch_dry_run(self) -> None:
        admin = NexoraClient(self.base_url, token="admin-session-placeholder")
        created_cli = admin.open_api_admin.create_client(
            {
                "name": "sdk-pg-e2e",
                "tenant_id": "tenant-default",
                "source_code": "sdk_pg_e2e",
                "scopes": [
                    "assets:read",
                    "assets:write",
                    "master_data:read",
                    "import_jobs:read",
                ],
                "allowed_site_ids": [self.site_id],
                "writable_fields": [
                    "asset_type",
                    "hostname",
                    "management_ip",
                    "vendor",
                    "model",
                    "site_id",
                    "rack_id",
                    "rack_position",
                    "u_height",
                    "notes",
                    "lifecycle_status",
                    "department",
                ],
                "rate_limit_rpm": 120,
                "max_active_jobs": 2,
                "allowed_cidrs": [],
            }
        )
        api_key = created_cli["data"]["api_key"]
        client = NexoraOpenClient(self.base_url, api_key, max_retries=0)

        # 1. POST /api/v1/assets (201 + Location + strong ETag + Idempotency-Key replay)
        idem_key = f"pg-create-{uuid.uuid4().hex[:8]}"
        create_payload = {
            "external_id": "ext-pg-001",
            "asset_type": "network_device",
            "hostname": "e2e-sw01",
            "management_ip": "198.51.100.51",
            "vendor": "h3c",
            "model": "S6850",
            "site_id": self.site_id,
            "rack_id": self.rack_id,
            "rack_position": "U10",
            "u_height": 1,
            "notes": "created via sdk e2e",
        }
        create_resp = client.request(
            "POST",
            "/api/v1/assets",
            json_body=create_payload,
            headers={"Idempotency-Key": idem_key},
        )
        self.assertEqual(create_resp.status_code, 201)
        self.assertEqual(create_resp.data["action"], "create")
        pub_id = create_resp.data["asset"]["public_id"]
        self.assertEqual(create_resp.get_header("Location"), f"/api/v1/assets/{pub_id}")
        self.assertTrue((create_resp.etag or "").startswith('"v1-'))

        # Replay identical key & payload
        replay_resp = client.request(
            "POST",
            "/api/v1/assets",
            json_body=create_payload,
            headers={"Idempotency-Key": idem_key},
        )
        self.assertEqual(replay_resp.status_code, 201)
        self.assertEqual(replay_resp.get_header("X-Idempotency-Replayed"), "true")
        self.assertEqual(replay_resp.data["asset"]["public_id"], pub_id)

        # 2. POST /api/v1/assets/upsert (update existing external_id -> version 2)
        upserted = client.upsert_asset(
            {
                "external_id": "ext-pg-001",
                "on_conflict": "update",
                "department": "CoreNet",
            },
            idempotency_key=f"pg-upsert-{uuid.uuid4().hex[:8]}",
        )
        self.assertEqual(upserted["action"], "update")
        self.assertEqual(upserted["asset"]["version"], 2)

        # 3. GET with ETag -> PATCH with If-Match (version 3) -> stale ETag 412 VERSION_CONFLICT
        detail, fresh_etag = client.get_asset_with_etag(pub_id)
        self.assertEqual(detail["department"], "CoreNet")
        patched = client.patch_asset(
            pub_id,
            {"notes": "patched via sdk e2e"},
            if_match=fresh_etag,
        )
        self.assertEqual(patched["asset"]["version"], 3)

        with self.assertRaises(NexoraAPIError) as err_412:
            client.patch_asset(pub_id, {"notes": "stale overwrite"}, if_match=fresh_etag)
        self.assertEqual(err_412.exception.status_code, 412)
        self.assertEqual(err_412.exception.code, "VERSION_CONFLICT")

        # 4. Gzipped batch_upsert_assets (dry_run=True -> 202) + get_import_job + list_import_job_items
        job = client.batch_upsert_assets(
            [
                {
                    "row": 1,
                    "external_id": "ext-pg-batch-001",
                    "asset_type": "network_device",
                    "hostname": "e2e-sw02",
                    "management_ip": "198.51.100.52",
                    "site_id": self.site_id,
                }
            ],
            dry_run=True,
            idempotency_key=f"pg-batch-{uuid.uuid4().hex[:8]}",
            compress=True,
        )
        batch_id = job["batch_id"]
        self.assertTrue(batch_id)
        status = client.get_import_job(batch_id)
        self.assertEqual(status["batch_id"], batch_id)
        self.assertTrue(status["dry_run"])
        items_page = client.list_import_job_items(batch_id, limit=20)
        self.assertEqual(items_page["batch_id"], batch_id)
        self.assertIsInstance(items_page["items"], list)


if __name__ == "__main__":
    unittest.main()
