#!/usr/bin/env python3
"""In-container workload runner for the Nexora capacity lab.

Host lab passes one JSON document on stdin and invokes ``prepare``, ``check``,
``run``, ``seed-alert-storm``, or ``alert-storm``.  Stdout contains exactly one
redacted JSON object; credentials, tokens, DSNs, and response bodies stay in memory.
"""
from __future__ import annotations

import base64
import contextlib
import dataclasses
import hashlib
import json
import math
import os
import queue
import random
import re
import secrets
import socket
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, MutableMapping, Optional

SUPPORTED_SERVICES = (
    "netops", "nginx", "db", "redis", "victoriametrics", "vmagent",
    "snmp-exporter", "grafana", "cadvisor", "docker-socket-proxy", "seaweedfs",
)
DATASET_FIELDS = ("rows", "redis_keys", "objects", "object_bytes", "series", "history_points", "interfaces")
CREDENTIAL_FIELDS = (
    "db_user", "db_password", "db_name", "app_username", "app_password",
    "redis_password", "grafana_user", "grafana_password", "s3_access_key",
    "s3_secret_key", "s3_bucket",
)
TARGET_FIELDS = tuple(SUPPORTED_SERVICES)
ALERT_STORM_SERVICE = "alert-storm"
VIRTUAL_SERVICES = frozenset({ALERT_STORM_SERVICE})
ALERT_STORM_AUXILIARY_SERVICES = frozenset({
    "alert-redis", "alert-notify-critical", "alert-notify-normal", "alert-notify-relay",
})
RUN_ID_RE = re.compile(r"^[0-9a-f]{32}$")
SAFE_DB_NAME_RE = re.compile(r"^nexora_capacity_[0-9a-f]{32}$")
SAFE_BUCKET_RE = re.compile(r"^nexora-capacity-[0-9a-f]{32}$")
DEFAULT_TIMEOUT = 5.0
MAX_ERROR_SAMPLES = 8
MAX_LATENCY_SAMPLES = 4096
VM_PUSH_METRIC = "nexora_capacity_push"
VM_SEED_METRIC = "nexora_capacity_value"
REDIS_KEY_PREFIX = "nexora:capacity:"
_PROM_CT = "text/plain; version=0.0.4"


class CapacityError(Exception):
    """Stable, redacted runner error carrying only a code and fixed message."""

    def __init__(self, code: str, message: str = "capacity operation failed") -> None:
        self.code = code
        self.message = message
        super().__init__(message)


@dataclasses.dataclass(frozen=True)
class ValidatedConfig:
    raw: Mapping[str, Any]
    run_id: str
    services: tuple[str, ...]
    available_services: tuple[str, ...]
    duration_seconds: float
    rps: float
    concurrency: int
    timeout_seconds: float
    insecure_tls: bool
    dataset: Mapping[str, int]
    credentials: Mapping[str, str]
    targets: Mapping[str, str]
    query_window_seconds: int
    snmp_ports: tuple[int, ...]
    snmp_auth: str
    snmp_module: str
    alert_count: int

    def redacted(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id, "services": list(self.services),
            "available_services": list(self.available_services),
            "duration_seconds": self.duration_seconds, "rps": self.rps,
            "concurrency": self.concurrency, "timeout_seconds": self.timeout_seconds,
            "insecure_tls": self.insecure_tls, "dataset": dict(self.dataset),
            "query_window_seconds": self.query_window_seconds,
            "snmp_ports": list(self.snmp_ports), "snmp_auth": self.snmp_auth,
            "snmp_module": self.snmp_module, "alert_count": self.alert_count,
        }


def _as_int(value: Any, field: str, *, minimum: int = 1, maximum: int = 10_000_000) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CapacityError("invalid_config", f"{field} must be an integer")
    if int(value) != value or not minimum <= int(value) <= maximum:
        raise CapacityError("invalid_config", f"{field} is outside the supported range")
    return int(value)


def _as_float(value: Any, field: str, *, minimum: float = 0.000001, maximum: float = 100_000.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CapacityError("invalid_config", f"{field} must be numeric")
    result = float(value)
    if not math.isfinite(result) or not minimum <= result <= maximum:
        raise CapacityError("invalid_config", f"{field} is outside the supported range")
    return result


def _validate_service_list(raw: Any, field: str, allowed: Iterable[str]) -> list[str]:
    allowed_set = set(allowed)
    if not isinstance(raw, list) or not raw:
        raise CapacityError("invalid_config", f"{field} must be a non-empty list")
    out: list[str] = []
    for svc in raw:
        if not isinstance(svc, str) or svc not in allowed_set:
            raise CapacityError("invalid_config", f"{field} contains an unsupported service")
        if svc in out:
            raise CapacityError("invalid_config", f"{field} must not contain duplicates")
        out.append(svc)
    return out


def _validate_str_map(raw: Any, field: str, keys: Iterable[str], msg: str, *, strip: bool = False) -> dict[str, str]:
    if not isinstance(raw, Mapping):
        raise CapacityError("invalid_config", f"{field} must be an object")
    out: dict[str, str] = {}
    for key in keys:
        val = raw.get(key)
        if not isinstance(val, str) or not (val.strip() if strip else val):
            raise CapacityError("invalid_config", msg)
        out[key] = val.strip() if strip else val
    return out


def validate_config(config: Mapping[str, Any]) -> ValidatedConfig:
    """Validate and normalize the stdin contract before any external writes."""
    if not isinstance(config, Mapping):
        raise CapacityError("invalid_config", "configuration must be a JSON object")
    run_id = config.get("run_id")
    if not isinstance(run_id, str) or not RUN_ID_RE.fullmatch(run_id):
        raise CapacityError("invalid_config", "run_id must be 32 lowercase hexadecimal characters")
    services = _validate_service_list(config.get("services"), "services", (*SUPPORTED_SERVICES, *VIRTUAL_SERVICES))
    available_services = _validate_service_list(
        config.get("available_services", services), "available_services",
        (*SUPPORTED_SERVICES, *VIRTUAL_SERVICES, *ALERT_STORM_AUXILIARY_SERVICES),
    )
    if not set(services).issubset(available_services):
        raise CapacityError("invalid_config", "services must be included in available_services")
    if ALERT_STORM_SERVICE in services and "netops" not in services:
        raise CapacityError("invalid_config", "alert-storm requires the isolated NetOps service")
    duration_seconds = _as_float(config.get("duration_seconds", 120), "duration_seconds", maximum=86_400)
    rps = _as_float(config.get("rps", 20), "rps", maximum=100_000)
    concurrency = _as_int(config.get("concurrency", 16), "concurrency", maximum=2048)
    timeout_seconds = _as_float(config.get("timeout_seconds", DEFAULT_TIMEOUT), "timeout_seconds", maximum=3_600)
    insecure_tls = config.get("insecure_tls", True)
    if not isinstance(insecure_tls, bool):
        raise CapacityError("invalid_config", "insecure_tls must be boolean")
    dataset_value = config.get("dataset")
    if not isinstance(dataset_value, Mapping):
        raise CapacityError("invalid_config", "dataset must be an object")
    dataset = {f: _as_int(dataset_value.get(f), f"dataset.{f}", maximum=10_000_000) for f in DATASET_FIELDS}
    if dataset["object_bytes"] > 16 * 1024 * 1024:
        raise CapacityError("invalid_config", "dataset.object_bytes is too large")
    if dataset["series"] * dataset["history_points"] > 2_000_000:
        raise CapacityError("invalid_config", "dataset time-series seed is too large")
    credentials = _validate_str_map(config.get("credentials"), "credentials", CREDENTIAL_FIELDS, "credentials contains a missing value")
    if credentials["db_name"] != f"nexora_capacity_{run_id}" or not SAFE_DB_NAME_RE.fullmatch(credentials["db_name"]):
        raise CapacityError("unsafe_database_target", "database name is not an isolated capacity database")
    if credentials["s3_bucket"] != f"nexora-capacity-{run_id}" or not SAFE_BUCKET_RE.fullmatch(credentials["s3_bucket"]):
        raise CapacityError("unsafe_storage_target", "bucket name is not an isolated capacity bucket")
    targets = _validate_str_map(config.get("targets"), "targets", TARGET_FIELDS, "targets contains a missing endpoint", strip=True)
    query_window_seconds = _as_int(config.get("query_window_seconds", 1800), "query_window_seconds", maximum=7 * 86_400)
    ports_value = config.get("snmp_ports")
    if not isinstance(ports_value, list) or not ports_value:
        raise CapacityError("invalid_config", "snmp_ports must be a non-empty list")
    ports = tuple(_as_int(port, "snmp_ports", maximum=65_535) for port in ports_value)
    if len(set(ports)) != len(ports):
        raise CapacityError("invalid_config", "snmp_ports must not contain duplicates")
    snmp_auth, snmp_module = config.get("snmp_auth", "capacity_v2"), config.get("snmp_module", "capacity_ifmib")
    if not isinstance(snmp_auth, str) or not snmp_auth or not isinstance(snmp_module, str) or not snmp_module:
        raise CapacityError("invalid_config", "snmp_auth and snmp_module must be non-empty strings")
    alert_count = _as_int(config.get("alert_count", 0), "alert_count", minimum=0, maximum=5000)
    if alert_count and ALERT_STORM_SERVICE not in services:
        raise CapacityError("invalid_config", "alert_count requires alert-storm mode")
    return ValidatedConfig(
        raw=config, run_id=run_id, services=tuple(services), available_services=tuple(available_services),
        duration_seconds=duration_seconds, rps=rps, concurrency=concurrency, timeout_seconds=timeout_seconds,
        insecure_tls=insecure_tls, dataset=dataset, credentials=credentials, targets=targets,
        query_window_seconds=query_window_seconds, snmp_ports=ports, snmp_auth=snmp_auth,
        snmp_module=snmp_module, alert_count=alert_count,
    )


def _redact_exception(exc: BaseException, fallback: str = "dependency_error") -> CapacityError:
    if isinstance(exc, CapacityError):
        return exc
    if "timeout" in type(exc).__name__.lower() or "timeout" in str(exc).lower():
        return CapacityError("timeout", "dependency request timed out")
    if isinstance(exc, (urllib.error.URLError, ConnectionError, socket.timeout, TimeoutError)):
        return CapacityError("connection_error", "dependency connection failed")
    return CapacityError(fallback, "dependency operation failed")


def _join_url(base: str, path: str) -> str:
    return base.rstrip("/") + "/" + path.lstrip("/")


def _target_host_port(target: str, default_port: int) -> tuple[str, int]:
    value = target.strip()
    if "://" in value:
        parsed = urllib.parse.urlsplit(value)
        if not parsed.hostname:
            raise CapacityError("invalid_target", "target host is missing")
        return parsed.hostname, parsed.port or default_port
    if value.startswith("[") and "]" in value:
        host, _, suffix = value[1:].partition("]")
        return host, (int(suffix[1:]) if suffix.startswith(":") else default_port)
    if value.count(":") == 1:
        host, port_value = value.rsplit(":", 1)
        if port_value.isdigit():
            return host, int(port_value)
    return value, default_port


@dataclasses.dataclass
class HttpResponse:
    status_code: int
    headers: Mapping[str, str]
    body: bytes
    elapsed_ms: float

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> Any:
        return None


def _build_urllib_opener(verify_tls: bool, *, allow_https_override: bool = True) -> urllib.request.OpenerDirector:
    handlers: list[Any] = [_NoRedirect(), urllib.request.ProxyHandler({})]
    if allow_https_override and not verify_tls:
        import ssl
        handlers.append(urllib.request.HTTPSHandler(context=ssl._create_unverified_context()))
    return urllib.request.build_opener(*handlers)


def _stdlib_open(opener: urllib.request.OpenerDirector, method: str, url: str, headers: dict[str, str], payload: bytes | None, timeout: float, started: float) -> HttpResponse:
    req = urllib.request.Request(url, data=payload, headers=headers, method=method.upper())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return HttpResponse(int(resp.status), dict(resp.headers), resp.read(), (time.perf_counter() - started) * 1000)
    except urllib.error.HTTPError as resp:
        return HttpResponse(int(resp.code), dict(resp.headers), resp.read(64 * 1024), (time.perf_counter() - started) * 1000)


def _import_httpx() -> Any:
    try:
        import httpx  # type: ignore
        return httpx
    except ImportError:
        return None


def http_request(
    method: str, url: str, *, headers: Optional[Mapping[str, str]] = None,
    body: bytes | str | None = None, timeout: float = DEFAULT_TIMEOUT, verify_tls: bool = True,
) -> HttpResponse:
    """Make a proxy-free request with redirects disabled."""
    req_headers = {str(k): str(v) for k, v in (headers or {}).items()}
    payload = body.encode("utf-8") if isinstance(body, str) else body
    started = time.perf_counter()
    try:
        httpx = _import_httpx()
        if httpx is not None:
            with httpx.Client(verify=verify_tls, timeout=timeout, follow_redirects=False, trust_env=False) as client:
                resp = client.request(method, url, headers=req_headers, content=payload)
                return HttpResponse(int(resp.status_code), dict(resp.headers), bytes(resp.content), (time.perf_counter() - started) * 1000)
        opener = _build_urllib_opener(verify_tls, allow_https_override=url.lower().startswith("https://"))
        return _stdlib_open(opener, method, url, req_headers, payload, timeout, started)
    except Exception as exc:
        raise _redact_exception(exc, "http_error") from None


class HttpClient:
    """One proxy-free keep-alive client owned by one worker thread."""

    def __init__(self, *, timeout: float, verify_tls: bool) -> None:
        self.timeout, self.verify_tls = timeout, verify_tls
        self._client: Any = None
        self._opener: Any = None
        httpx = _import_httpx()
        if httpx is not None:
            self._client = httpx.Client(verify=verify_tls, timeout=timeout, follow_redirects=False, trust_env=False)
        else:
            self._opener = _build_urllib_opener(verify_tls)

    def request(self, method: str, url: str, *, headers: Optional[Mapping[str, str]] = None, body: bytes | str | None = None) -> HttpResponse:
        req_headers = dict(headers or {})
        payload = body.encode("utf-8") if isinstance(body, str) else body
        started = time.perf_counter()
        try:
            if self._client is not None:
                resp = self._client.request(method, url, headers=req_headers, content=payload)
                return HttpResponse(int(resp.status_code), dict(resp.headers), bytes(resp.content), (time.perf_counter() - started) * 1000)
            return _stdlib_open(self._opener, method, url, req_headers, payload, self.timeout, started)
        except Exception as exc:
            raise _redact_exception(exc, "http_error") from None

    def close(self) -> None:
        if self._client is not None:
            with contextlib.suppress(Exception):
                self._client.close()


def _raise_http_error(code: str, message: str, status_code: int) -> None:
    err = CapacityError(code, message)
    err.status_code = status_code  # type: ignore[attr-defined]
    raise err


def _success_status(response: HttpResponse, allowed: Iterable[int] = (200, 204)) -> None:
    if response.status_code in (401, 403):
        _raise_http_error("unauthorized", "dependency rejected credentials", response.status_code)
    if response.status_code not in tuple(allowed):
        _raise_http_error(f"http_{response.status_code}", "dependency returned an unexpected status", response.status_code)


def _json_body(response: HttpResponse, *, require_object: bool = False) -> Any:
    if response.status_code in (401, 403):
        _raise_http_error("unauthorized", "dependency rejected credentials", response.status_code)
    if not 200 <= response.status_code < 300:
        _raise_http_error(f"http_{response.status_code}", "dependency returned an HTTP error", response.status_code)
    try:
        value = json.loads(response.body.decode("utf-8"))
    except Exception:
        raise CapacityError("invalid_json", "dependency returned invalid JSON") from None
    if require_object and not isinstance(value, dict):
        raise CapacityError("invalid_json", "dependency returned an unexpected JSON shape")
    if isinstance(value, dict) and ("error" in value or "errors" in value):
        raise CapacityError("semantic_error", "dependency returned a semantic error")
    return value


def _basic_auth(username: str, password: str) -> str:
    return "Basic " + base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")


def _bearer(token: Optional[str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


class Reservoir:
    """Bounded latency sample using reservoir sampling."""

    def __init__(self, limit: int = MAX_LATENCY_SAMPLES) -> None:
        self.limit = max(32, int(limit))
        self.values: list[float] = []
        self.count = 0
        self.maximum = 0.0
        self._random = random.Random(secrets.randbits(64))

    def add(self, value: float) -> None:
        value = max(0.0, float(value))
        self.count += 1
        self.maximum = max(self.maximum, value)
        if len(self.values) < self.limit:
            self.values.append(value)
        elif (index := self._random.randrange(self.count)) < self.limit:
            self.values[index] = value

    def percentiles(self) -> dict[str, float]:
        if not self.values:
            return {"p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
        values = sorted(self.values)

        def pct(fraction: float) -> float:
            if len(values) == 1:
                return round(values[0], 3)
            pos = fraction * (len(values) - 1)
            lo = int(pos)
            hi = min(lo + 1, len(values) - 1)
            return round(values[lo] + (values[hi] - values[lo]) * (pos - lo), 3)

        return {"p50": pct(0.50), "p95": pct(0.95), "p99": pct(0.99), "max": round(self.maximum, 3)}


@dataclasses.dataclass
class ScenarioOutcome:
    success: bool
    latency_ms: float = 0.0
    error_code: Optional[str] = None
    status_code: Optional[int] = None


class Scenario:
    name = "scenario"

    def __init__(self, cfg: ValidatedConfig, context: "RuntimeContext") -> None:
        self.cfg, self.context = cfg, context

    def prepare_worker(self) -> Any:
        return None

    def close_worker(self, worker: Any) -> None:
        close = getattr(worker, "close", None)
        if callable(close):
            with contextlib.suppress(Exception):
                close()

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        raise NotImplementedError

    def _run_timed(self, fn: Callable[[], None], fallback_error: str) -> ScenarioOutcome:
        started = time.perf_counter()
        try:
            fn()
            return ScenarioOutcome(True, (time.perf_counter() - started) * 1000)
        except Exception as exc:
            return ScenarioOutcome(False, (time.perf_counter() - started) * 1000, _redact_exception(exc, fallback_error).code)


class HttpScenario(Scenario):
    def prepare_worker(self) -> Any:
        return HttpClient(timeout=self.cfg.timeout_seconds, verify_tls=not self.cfg.insecure_tls)

    def _request(
        self, method: str, url: str, *, client: Optional[HttpClient] = None,
        headers: Optional[Mapping[str, str]] = None, body: bytes | str | None = None,
        allowed: Iterable[int] = (200,), semantic: Optional[Callable[[HttpResponse], None]] = None,
    ) -> ScenarioOutcome:
        started = time.perf_counter()
        try:
            resp = (
                http_request(method, url, headers=headers, body=body, timeout=self.cfg.timeout_seconds, verify_tls=not self.cfg.insecure_tls)
                if client is None else client.request(method, url, headers=headers, body=body)
            )
            _success_status(resp, allowed)
            if semantic:
                semantic(resp)
            return ScenarioOutcome(True, (time.perf_counter() - started) * 1000, status_code=resp.status_code)
        except Exception as exc:
            return ScenarioOutcome(False, (time.perf_counter() - started) * 1000, _redact_exception(exc, "request_failed").code, getattr(exc, "status_code", None))


class _TokenHttpScenario(HttpScenario):
    def prepare_worker(self) -> dict[str, Any]:
        return {"token": self.context.token, "client": HttpClient(timeout=self.cfg.timeout_seconds, verify_tls=not self.cfg.insecure_tls)}

    def close_worker(self, worker: Any) -> None:
        if isinstance(worker, Mapping) and worker.get("client") is not None:
            worker["client"].close()


class NetopsScenario(_TokenHttpScenario):
    name = "netops"

    def request(self, worker: Mapping[str, Any], *, check: bool = False) -> ScenarioOutcome:
        choice = 0 if check else random.randrange(3)
        path = (
            f"/api/devices?page={random.randint(1, max(1, self.cfg.dataset['rows'] // 100))}&page_size=100"
            if choice == 0 else ("/api/alerts/summary" if choice == 1 else "/api/topology/links?limit=5000")
        )

        def semantic(response: HttpResponse) -> None:
            value = _json_body(response)
            if isinstance(value, dict) and any(k in value for k in ("error", "errors", "detail")):
                raise CapacityError("semantic_error", "NetOps returned a semantic error")

        return self._request("GET", _join_url(self.cfg.targets["netops"], path), client=worker.get("client"),
                             headers={"Accept": "application/json", **_bearer(worker.get("token"))}, semantic=semantic)


class AlertStormScenario(_TokenHttpScenario):
    """Read the real alerts desk APIs against run-scoped synthetic alert rows."""

    name = ALERT_STORM_SERVICE

    def request(self, worker: Mapping[str, Any], *, check: bool = False) -> ScenarioOutcome:
        use_summary = not check and random.random() < 0.25
        path = "/api/alerts/summary" if use_summary else "/api/alerts?status=all_active&page=1&page_size=100"

        def semantic(response: HttpResponse) -> None:
            value = _json_body(response, require_object=True)
            count = value.get("open_count" if use_summary else "total")
            if isinstance(count, bool) or not isinstance(count, int) or count != self.cfg.alert_count:
                raise CapacityError("alert_dataset_mismatch", "isolated alert count did not match the stage")

        return self._request("GET", _join_url(self.cfg.targets["netops"], path), client=worker.get("client"),
                             headers={"Accept": "application/json", **_bearer(worker.get("token"))}, semantic=semantic)


class NginxScenario(_TokenHttpScenario):
    name = "nginx"
    _asset_re = re.compile(r"(?:src|href)=[\"']([^\"']+\.(?:js|css)(?:\?[^\"']*)?)[\"']", re.I)

    def prepare_worker(self) -> dict[str, Any]:
        return {**super().prepare_worker(), "assets": []}

    def request(self, worker: MutableMapping[str, Any], *, check: bool = False) -> ScenarioOutcome:
        assets = worker.get("assets") or []
        choice = 0.9 if (check or not assets) else random.random()
        if assets and choice < 0.5:
            asset = random.choice(assets)
            url = asset if asset.startswith(("http://", "https://")) else _join_url(self.cfg.targets["nginx"], asset)
            return self._request("GET", url, client=worker.get("client"), headers={"Accept": "*/*"})
        if not check and choice < 0.8:
            return self._request("GET", _join_url(self.cfg.targets["nginx"], "/api/devices?page=1&page_size=100"),
                                 client=worker.get("client"), headers={"Accept": "application/json", **_bearer(worker.get("token"))},
                                 semantic=lambda r: _json_body(r))

        def home_semantic(response: HttpResponse) -> None:
            found = [m.group(1) for m in self._asset_re.finditer(response.text)]
            if not found:
                raise CapacityError("static_asset_missing", "Nginx HTML contains no JavaScript or CSS asset")
            worker["assets"] = found[:16]

        return self._request("GET", _join_url(self.cfg.targets["nginx"], "/"), client=worker.get("client"),
                             headers={"Accept": "text/html,*/*", **_bearer(worker.get("token"))}, semantic=home_semantic)


class DbScenario(Scenario):
    name = "db"

    def prepare_worker(self) -> Any:
        return DatabaseConnection(self.cfg)

    def request(self, worker: "DatabaseConnection", *, check: bool = False) -> ScenarioOutcome:
        return self._run_timed(lambda: worker.request(index_only=check or random.random() < 0.45), "db_query_failed")


class RedisScenario(Scenario):
    name = "redis"

    def prepare_worker(self) -> Any:
        return RedisConnection(self.cfg)

    def request(self, worker: "RedisConnection", *, check: bool = False) -> ScenarioOutcome:
        return self._run_timed(lambda: worker.request(check=check), "redis_command_failed")


class VictoriaMetricsScenario(HttpScenario):
    name = "victoriametrics"

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        end = int(time.time())
        query = urllib.parse.quote(f'{VM_SEED_METRIC}{{run_id="{self.cfg.run_id}"}}', safe="")
        url = _join_url(self.cfg.targets[self.name], f"/api/v1/query_range?query={query}&start={end - self.cfg.query_window_seconds}&end={end}&step=60")

        def semantic(response: HttpResponse) -> None:
            value = _json_body(response, require_object=True)
            data = value.get("data")
            if value.get("status") != "success" or not isinstance(data, dict) or not data.get("result"):
                raise CapacityError("semantic_error", "VictoriaMetrics returned no successful data")

        return self._request("GET", url, client=worker, semantic=semantic)


class VmagentScenario(HttpScenario):
    name = "vmagent"

    def _body(self) -> str:
        now = int(time.time() * 1000)
        return "\n".join(f'{VM_PUSH_METRIC}{{run_id="{self.cfg.run_id}",series_id="{i}"}} {i + 1} {now}' for i in range(min(16, self.cfg.dataset["series"]))) + "\n"

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        return self._request("POST", _join_url(self.cfg.targets[self.name], "/api/v1/import/prometheus"),
                             client=worker, headers={"Content-Type": _PROM_CT}, body=self._body(), allowed=(200, 204))


class SnmpExporterScenario(HttpScenario):
    name = "snmp-exporter"

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        port = self.cfg.snmp_ports[0] if check else random.choice(self.cfg.snmp_ports)
        query = urllib.parse.urlencode({"target": f"snmp-simulator:{port}", "auth": self.cfg.snmp_auth, "module": self.cfg.snmp_module})

        def semantic(response: HttpResponse) -> None:
            text = response.text
            if "ifInOctets" not in text or "ifOutOctets" not in text:
                raise CapacityError("semantic_error", "SNMP exporter response lacks interface counters")
            if "error" in text.lower() and "error 0" not in text.lower():
                raise CapacityError("semantic_error", "SNMP exporter returned an error metric")

        return self._request("GET", _join_url(self.cfg.targets[self.name], f"/snmp?{query}"), client=worker, semantic=semantic)


class GrafanaScenario(HttpScenario):
    name = "grafana"

    def _payload(self) -> str:
        end_ts = datetime.now(timezone.utc).timestamp()
        return json.dumps({
            "from": str(int((end_ts - self.cfg.query_window_seconds) * 1000)),
            "to": str(int(end_ts * 1000)),
            "queries": [{
                "refId": "A", "datasource": {"type": "prometheus", "uid": "victoriametrics"},
                "expr": f'topk(100, {VM_SEED_METRIC}{{run_id="{self.cfg.run_id}"}})',
                "format": "time_series", "intervalMs": 60_000, "maxDataPoints": 1_000,
            }],
        }, separators=(",", ":"))

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        auth = _basic_auth(self.cfg.credentials["grafana_user"], self.cfg.credentials["grafana_password"])

        def has_samples(value: Any) -> bool:
            if isinstance(value, list):
                return bool(value) and any(has_samples(item) for item in value)
            if isinstance(value, dict):
                return any(isinstance(value.get(k), list) and value[k] for k in ("values", "points", "datapoints")) or any(has_samples(v) for v in value.values())
            return False

        def semantic(response: HttpResponse) -> None:
            value = _json_body(response, require_object=True)
            frames = value.get("results") or value.get("data")
            if frames is None:
                raise CapacityError("semantic_error", "Grafana response has no data")
            if not has_samples(frames):
                raise CapacityError("semantic_error", "Grafana returned no time-series samples")
            encoded = json.dumps(frames, separators=(",", ":")).lower()
            if '"error"' in encoded or "frameerror" in encoded:
                raise CapacityError("semantic_error", "Grafana returned a frame error")

        return self._request("POST", _join_url(self.cfg.targets[self.name], "/api/ds/query"), client=worker,
                             headers={"Content-Type": "application/json", "Accept": "application/json", "Authorization": auth},
                             body=self._payload(), semantic=semantic)


class CadvisorScenario(HttpScenario):
    name = "cadvisor"

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        def semantic(response: HttpResponse) -> None:
            if "container_cpu" not in response.text or "container_memory" not in response.text:
                raise CapacityError("semantic_error", "cAdvisor metrics lack CPU or memory samples")

        return self._request("GET", _join_url(self.cfg.targets[self.name], "/metrics"), client=worker, semantic=semantic)


class SocketProxyScenario(HttpScenario):
    name = "docker-socket-proxy"

    def request(self, worker: Any, *, check: bool = False) -> ScenarioOutcome:
        path = "/containers/json" if check or random.random() < 0.6 else "/info"
        return self._request("GET", _join_url(self.cfg.targets[self.name], path), client=worker,
                             headers={"Accept": "application/json"}, semantic=lambda r: _json_body(r))


class SeaweedScenario(Scenario):
    name = "seaweedfs"

    def prepare_worker(self) -> Any:
        return S3Connection(self.cfg)

    def request(self, worker: "S3Connection", *, check: bool = False) -> ScenarioOutcome:
        return self._run_timed(lambda: worker.request(check=check), "s3_operation_failed")


SCENARIO_TYPES: dict[str, type[Scenario]] = {
    "netops": NetopsScenario, ALERT_STORM_SERVICE: AlertStormScenario, "nginx": NginxScenario,
    "db": DbScenario, "redis": RedisScenario, "victoriametrics": VictoriaMetricsScenario,
    "vmagent": VmagentScenario, "snmp-exporter": SnmpExporterScenario, "grafana": GrafanaScenario,
    "cadvisor": CadvisorScenario, "docker-socket-proxy": SocketProxyScenario, "seaweedfs": SeaweedScenario,
}


class RuntimeContext:
    def __init__(self, cfg: ValidatedConfig) -> None:
        self.cfg, self.token = cfg, None

    def login(self) -> None:
        try:
            resp = http_request(
                "POST", _join_url(self.cfg.targets["netops"], "/api/login"),
                headers={"Content-Type": "application/json", "Accept": "application/json"},
                body=json.dumps({"username": self.cfg.credentials["app_username"], "password": self.cfg.credentials["app_password"]}, separators=(",", ":")),
                timeout=self.cfg.timeout_seconds, verify_tls=not self.cfg.insecure_tls,
            )
        except Exception as exc:
            error = _redact_exception(exc, "login_failed")
            if error.code == "timeout":
                raise CapacityError("api_login_timeout", "NetOps API login request timed out") from exc
            raise error from exc
        value = _json_body(resp, require_object=True)
        token = value.get("token")
        if not isinstance(token, str) or not token:
            if value.get("mfa_required"):
                raise CapacityError("mfa_required", "capacity user unexpectedly requires MFA")
            raise CapacityError("login_failed", "login response did not include a session token")
        self.token = token


def _dsn_database_name(dsn: str) -> Optional[str]:
    try:
        parsed = urllib.parse.urlsplit(dsn)
        if parsed.scheme and parsed.path:
            return urllib.parse.unquote(parsed.path.lstrip("/"))
        match = re.search(r"(?:^|\s)dbname=([^\s]+)", dsn)
        return match.group(1).strip("'\"") if match else None
    except Exception:
        return None


class DatabaseConnection:
    def __init__(self, cfg: ValidatedConfig, *, admin: bool = False, database: Optional[str] = None) -> None:
        self.cfg = cfg
        self.connection = _connect_pg(cfg, admin=admin, database=database)

    def close(self) -> None:
        self.connection.close()

    def request(self, *, index_only: bool = False) -> None:
        cur = self.connection.cursor()
        run_id, n_rows = self.cfg.run_id, self.cfg.dataset["rows"]
        try:
            if index_only:
                cur.execute("SELECT id, payload, value FROM nexora_capacity.benchmark_rows WHERE run_id = %s AND id = %s", (run_id, random.randrange(n_rows)))
                if cur.fetchone() is None:
                    raise CapacityError("db_data_missing", "benchmark row is missing")
            elif random.random() < 0.35:
                cur.execute("SELECT COUNT(*), COALESCE(AVG(value), 0) FROM nexora_capacity.benchmark_rows WHERE run_id = %s", (run_id,))
                row = cur.fetchone()
                if not row or int(row[0]) < n_rows:
                    raise CapacityError("db_data_missing", "benchmark aggregate is incomplete")
            elif random.random() < 0.5:
                cur.execute("SELECT id, payload, value FROM nexora_capacity.benchmark_rows WHERE run_id = %s ORDER BY id LIMIT 100 OFFSET %s", (run_id, random.randrange(n_rows)))
                if not cur.fetchall():
                    raise CapacityError("db_data_missing", "benchmark page is empty")
            else:
                row_id = random.randrange(n_rows)
                self.connection.autocommit = False
                cur.execute("SELECT value FROM nexora_capacity.benchmark_rows WHERE run_id = %s AND id = %s FOR UPDATE", (run_id, row_id))
                if cur.fetchone() is None:
                    raise CapacityError("db_data_missing", "benchmark write row is missing")
                cur.execute("UPDATE nexora_capacity.benchmark_rows SET value = value + 1 WHERE run_id = %s AND id = %s", (run_id, row_id))
            self.connection.commit()
        except Exception:
            with contextlib.suppress(Exception):
                self.connection.rollback()
            raise
        finally:
            cur.close()


def _connect_pg(cfg: ValidatedConfig, *, admin: bool = False, database: Optional[str] = None) -> Any:
    try:
        import psycopg2  # type: ignore
    except ImportError:
        raise CapacityError("missing_dependency", "PostgreSQL client is unavailable") from None
    creds, db_name = cfg.credentials, database or cfg.credentials["db_name"]
    env_dsn = os.environ.get("CAPACITY_DATABASE_URL", "").strip()
    if env_dsn and not admin and _dsn_database_name(env_dsn) == db_name:
        try:
            return psycopg2.connect(env_dsn, connect_timeout=max(1, int(cfg.timeout_seconds)))
        except Exception as exc:
            raise _redact_exception(exc, "db_connect_failed") from None
    host, port = _target_host_port(cfg.targets["db"], 5432)
    user = os.environ.get("CAPACITY_DB_ADMIN_USER" if admin else "CAPACITY_DB_USER", "") or creds["db_user"]
    password = os.environ.get("CAPACITY_DB_ADMIN_PASSWORD" if admin else "CAPACITY_DB_PASSWORD", "") or creds["db_password"]
    dbname = os.environ.get("CAPACITY_DB_ADMIN_DB", "postgres") if admin else db_name
    try:
        return psycopg2.connect(host=host, port=port, user=user, password=password, dbname=dbname,
                                connect_timeout=max(1, int(cfg.timeout_seconds)), application_name=f"nexora-capacity-{cfg.run_id[:8]}")
    except Exception as exc:
        raise _redact_exception(exc, "db_connect_failed") from None


def _db_table_columns(connection: Any, table_name: str, schema: str = "public") -> set[str]:
    cur = connection.cursor()
    try:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = %s AND table_name = %s", (schema, table_name))
        return {str(row[0]) for row in cur.fetchall()}
    finally:
        cur.close()


def _exec_batches(cursor: Any, statement: str, rows: list[tuple[Any, ...]], page_size: int = 500) -> None:
    for offset in range(0, len(rows), page_size):
        cursor.executemany(statement, rows[offset : offset + page_size])


def _insert_rows(connection: Any, table: str, columns: list[str], rows: list[tuple[Any, ...]], *, page_size: int = 500) -> None:
    if not rows:
        return
    stmt = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({','.join(['%s'] * len(columns))})"
    cur = connection.cursor()
    try:
        _exec_batches(cur, stmt, rows, page_size)
    finally:
        cur.close()


def _capacity_device_rows(cfg: ValidatedConfig, columns: set[str]) -> tuple[list[str], list[tuple[Any, ...]]]:
    defaults: dict[str, Any] = {
        "id": None, "hostname": None, "ip_address": None, "platform": "linux", "status": "active",
        "compliance": "unknown", "sn": None, "model": "capacity-simulator", "version": "capacity",
        "role": "network_device", "site": "capacity-lab", "uptime": "0", "connection_method": "snmp",
        "username": "capacity", "password": "capacity-lab-placeholder", "cpu_usage": 25,
        "memory_usage": 40, "snmp_community": "capacity_lab_only", "snmp_port": cfg.snmp_ports[0],
        "tenant_id": "tenant-default",
    }
    cols = [name for name in defaults if name in columns]
    rows = [
        tuple(
            f"capacity-{cfg.run_id}-{i}" if c == "id"
            else (f"capacity-{cfg.run_id[:8]}-{i:05d}" if c in ("hostname", "sn") else defaults[c])
            for c in cols
        )
        for i in range(cfg.dataset["rows"])
    ]
    return cols, rows


def _prepare_database(cfg: ValidatedConfig) -> dict[str, Any]:
    connection: Optional[DatabaseConnection] = None
    try:
        try:
            connection = DatabaseConnection(cfg)
        except CapacityError as first_error:
            if first_error.code not in {"db_connect_failed", "connection_error"}:
                raise
            admin_conn = DatabaseConnection(cfg, admin=True, database="postgres")
            try:
                admin_conn.connection.autocommit = True
                cur = admin_conn.connection.cursor()
                try:
                    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (cfg.credentials["db_name"],))
                    if cur.fetchone() is None:
                        cur.execute(f'CREATE DATABASE "{cfg.credentials["db_name"]}"')
                finally:
                    cur.close()
            finally:
                admin_conn.close()
            connection = DatabaseConnection(cfg)

        conn = connection.connection
        cur = conn.cursor()
        try:
            cur.execute("CREATE SCHEMA IF NOT EXISTS nexora_capacity")
            cur.execute(
                "CREATE TABLE IF NOT EXISTS nexora_capacity.benchmark_rows ("
                "id BIGINT NOT NULL, run_id TEXT NOT NULL, payload TEXT NOT NULL, value BIGINT NOT NULL, "
                "created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY (run_id, id))"
            )
            cur.execute("CREATE INDEX IF NOT EXISTS idx_capacity_benchmark_run_value ON nexora_capacity.benchmark_rows (run_id, value)")
            cur.execute("DELETE FROM nexora_capacity.benchmark_rows WHERE run_id = %s", (cfg.run_id,))
            conn.commit()
        finally:
            cur.close()
        _insert_rows(conn, "nexora_capacity.benchmark_rows", ["id", "run_id", "payload", "value"],
                     [(i, cfg.run_id, f"capacity-payload-{i:08d}", i % 100_003) for i in range(cfg.dataset["rows"])])
        conn.commit()
        if "netops" not in cfg.available_services:
            return {"database": True, "devices": 0, "benchmark_rows": cfg.dataset["rows"], "capacity_user": False}

        dev_cols = _db_table_columns(conn, "devices")
        if not {"id", "hostname"}.issubset(dev_cols):
            raise CapacityError("db_schema_missing", "devices table is not ready")
        ins_cols, dev_rows = _capacity_device_rows(cfg, dev_cols)
        cur = conn.cursor()
        try:
            cur.execute("DELETE FROM devices WHERE id LIKE %s", (f"capacity-{cfg.run_id}-%",))
            conn.commit()
        finally:
            cur.close()
        _insert_rows(conn, "devices", ins_cols, dev_rows)
        conn.commit()

        user_cols = _db_table_columns(conn, "users")
        if not {"id", "username", "password"}.issubset(user_cols):
            raise CapacityError("db_schema_missing", "users table is not ready")
        try:
            import bcrypt  # type: ignore
        except ImportError:
            raise CapacityError("missing_dependency", "password hash client is unavailable") from None
        user_values: dict[str, Any] = {
            "id": f"capacity-user-{cfg.run_id}", "username": cfg.credentials["app_username"],
            "password": bcrypt.hashpw(cfg.credentials["app_password"].encode("utf-8"), bcrypt.gensalt()).decode("ascii"),
            "role": "Administrator", "status": "active", "role_profile": "System Administrator",
            "tenant_id": "tenant-default", "role_id": "role-admin", "scope_type": "global",
            "scope_ids_json": "[]", "mfa_enabled": 0, "display_name": "Capacity Lab",
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        sel_cols = [name for name in user_values if name in user_cols]
        cur = conn.cursor()
        try:
            cur.execute("DELETE FROM users WHERE username = %s", (cfg.credentials["app_username"],))
            _insert_rows(conn, "users", sel_cols, [tuple(user_values[n] for n in sel_cols)])
            conn.commit()
        finally:
            cur.close()
        return {"database": True, "devices": cfg.dataset["rows"], "benchmark_rows": cfg.dataset["rows"], "capacity_user": True}
    except CapacityError:
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.connection.rollback()
        raise
    except Exception as exc:
        if connection is not None:
            with contextlib.suppress(Exception):
                connection.connection.rollback()
        raise _redact_exception(exc, "db_prepare_failed") from None
    finally:
        if connection is not None:
            connection.close()


class RedisConnection:
    def __init__(self, cfg: ValidatedConfig) -> None:
        self.cfg = cfg
        try:
            import redis  # type: ignore
        except ImportError:
            raise CapacityError("missing_dependency", "Redis client is unavailable") from None
        target = cfg.targets["redis"]
        kw = {"username": "nexora", "password": cfg.credentials["redis_password"], "decode_responses": False,
              "socket_timeout": cfg.timeout_seconds, "socket_connect_timeout": cfg.timeout_seconds, "health_check_interval": 0}
        if "://" in target:
            self.client = redis.Redis.from_url(target, **kw)
        else:
            host, port = _target_host_port(target, 6379)
            self.client = redis.Redis(host=host, port=port, **kw)

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    def request(self, *, check: bool = False) -> None:
        client = self.client
        key = f"{REDIS_KEY_PREFIX}{self.cfg.run_id}:value:{random.randrange(self.cfg.dataset['redis_keys'])}"
        if check:
            if client.get(key) is None:
                raise CapacityError("redis_data_missing", "seeded Redis key is missing")
            return
        sel = random.random()
        if sel < 0.30:
            if client.get(key) is None:
                raise CapacityError("redis_data_missing", "seeded Redis key is missing")
        elif sel < 0.70:
            client.set(key, f"value-{self.cfg.run_id}".encode("utf-8"), ex=3600)
        elif sel < 0.90:
            client.incr(f"{REDIS_KEY_PREFIX}{self.cfg.run_id}:counter")
        else:
            client.eval(
                "local current = redis.call('GET', KEYS[1]); if not current then current = '0' end; "
                "local next = tonumber(current) + 1; redis.call('SET', KEYS[1], next, 'EX', ARGV[1]); return next",
                1, f"{REDIS_KEY_PREFIX}{self.cfg.run_id}:rate", 3600,
            )


def _redis_prepare(cfg: ValidatedConfig) -> dict[str, Any]:
    conn = RedisConnection(cfg)
    try:
        pipe = conn.client.pipeline(transaction=False)
        prefix, val = f"{REDIS_KEY_PREFIX}{cfg.run_id}:value:", f"value-{cfg.run_id}".encode("utf-8")
        for i in range(cfg.dataset["redis_keys"]):
            pipe.set(f"{prefix}{i}", val, ex=3600)
            if (i + 1) % 500 == 0:
                pipe.execute()
                pipe = conn.client.pipeline(transaction=False)
        pipe.execute()
        conn.client.set(f"{REDIS_KEY_PREFIX}{cfg.run_id}:counter", 0, ex=3600)
        conn.client.set(f"{REDIS_KEY_PREFIX}{cfg.run_id}:rate", 0, ex=3600)
        return {"redis": True, "keys": cfg.dataset["redis_keys"]}
    except CapacityError:
        raise
    except Exception as exc:
        raise _redact_exception(exc, "redis_prepare_failed") from None
    finally:
        conn.close()


class S3Connection:
    def __init__(self, cfg: ValidatedConfig) -> None:
        self.cfg = cfg
        try:
            import boto3  # type: ignore
            from botocore.config import Config  # type: ignore
        except ImportError:
            raise CapacityError("missing_dependency", "S3 client is unavailable") from None
        self.client = boto3.client(
            "s3", endpoint_url=cfg.targets["seaweedfs"],
            aws_access_key_id=cfg.credentials["s3_access_key"],
            aws_secret_access_key=cfg.credentials["s3_secret_key"],
            region_name="us-east-1", verify=not cfg.insecure_tls,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                          retries={"max_attempts": 2, "mode": "standard"},
                          connect_timeout=cfg.timeout_seconds, read_timeout=cfg.timeout_seconds, proxies={}),
        )
        self.bucket = cfg.credentials["s3_bucket"]
        self.sample_key = f"capacity/{cfg.run_id}/object-00000.bin"

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()

    def request(self, *, check: bool = False) -> None:
        key = self.sample_key if check else f"capacity/{self.cfg.run_id}/object-{random.randrange(self.cfg.dataset['objects']):05d}.bin"
        idx = int(key.rsplit("-", 1)[-1].split(".", 1)[0])
        payload = _object_payload(self.cfg.run_id, idx, self.cfg.dataset["object_bytes"])
        self.client.put_object(Bucket=self.bucket, Key=key, Body=payload, ContentType="application/octet-stream")
        if self.client.get_object(Bucket=self.bucket, Key=key)["Body"].read(self.cfg.dataset["object_bytes"] + 1) != payload:
            raise CapacityError("s3_data_mismatch", "object content did not match the seeded payload")


def _object_payload(run_id: str, index: int, length: int) -> bytes:
    seed = hashlib.sha256(f"{run_id}:{index}".encode("ascii")).digest()
    return (seed * ((length + len(seed) - 1) // len(seed)))[:length]


def _s3_prepare(cfg: ValidatedConfig) -> dict[str, Any]:
    conn = S3Connection(cfg)
    try:
        try:
            conn.client.create_bucket(Bucket=conn.bucket)
        except Exception as exc:
            if not any(tok in str(exc).lower() for tok in ("already", "exists", "bucketalreadyowned")):
                raise
        for i in range(cfg.dataset["objects"]):
            conn.client.put_object(Bucket=conn.bucket, Key=f"capacity/{cfg.run_id}/object-{i:05d}.bin",
                                   Body=_object_payload(cfg.run_id, i, cfg.dataset["object_bytes"]),
                                   ContentType="application/octet-stream")
        return {"s3": True, "bucket": True, "objects": cfg.dataset["objects"]}
    except CapacityError:
        raise
    except Exception as exc:
        raise _redact_exception(exc, "s3_prepare_failed") from None
    finally:
        conn.close()


def _vm_request(cfg: ValidatedConfig, method: str, path: str, *, body: bytes | str | None = None) -> HttpResponse:
    return http_request(method, _join_url(cfg.targets["victoriametrics"], path),
                        headers={"Content-Type": _PROM_CT} if body is not None else {},
                        body=body, timeout=cfg.timeout_seconds, verify_tls=not cfg.insecure_tls)


def _seed_victoria_metrics(cfg: ValidatedConfig) -> dict[str, Any]:
    now_ms, chunk, count = int(time.time() * 1000), [], 0
    for series_id in range(cfg.dataset["series"]):
        for point in range(cfg.dataset["history_points"]):
            ts = now_ms - (cfg.dataset["history_points"] - point) * 60_000
            chunk.append(f'{VM_SEED_METRIC}{{run_id="{cfg.run_id}",series_id="{series_id}"}} {(series_id % 1000) + point} {ts}')
            if len(chunk) >= 2_000:
                _success_status(_vm_request(cfg, "POST", "/api/v1/import/prometheus", body="\n".join(chunk) + "\n"), (200, 204))
                count += len(chunk)
                chunk.clear()
    if chunk:
        _success_status(_vm_request(cfg, "POST", "/api/v1/import/prometheus", body="\n".join(chunk) + "\n"), (200, 204))
        count += len(chunk)
    return {"victoriametrics": True, "series": cfg.dataset["series"], "points": count}


def _seed_vmagent_push(cfg: ValidatedConfig) -> None:
    body = VmagentScenario(cfg, RuntimeContext(cfg))._body()
    _success_status(http_request("POST", _join_url(cfg.targets["vmagent"], "/api/v1/import/prometheus"),
                                 headers={"Content-Type": _PROM_CT}, body=body,
                                 timeout=cfg.timeout_seconds, verify_tls=not cfg.insecure_tls), (200, 204))


def prepare(cfg: ValidatedConfig) -> dict[str, Any]:
    prepared: dict[str, Any] = {}
    if any(s in cfg.available_services for s in ("db", "netops", "nginx")):
        prepared["db"] = _prepare_database(cfg)
    for svc, fn in (("redis", _redis_prepare), ("seaweedfs", _s3_prepare), ("victoriametrics", _seed_victoria_metrics)):
        if svc in cfg.available_services:
            prepared[svc] = fn(cfg)
    return {"status": "passed", "command": "prepare", "run_id": cfg.run_id, "dataset": dict(cfg.dataset), "prepared": prepared}


def _make_context(cfg: ValidatedConfig) -> RuntimeContext:
    ctx = RuntimeContext(cfg)
    if "netops" in cfg.services or "nginx" in cfg.services:
        ctx.login()
    return ctx


def _scenario_result(name: str, stats: "ScenarioStats") -> dict[str, Any]:
    elapsed = max(stats.schedule_finished_at - stats.started_at, 0.000001)
    return {
        "schedule_mode": "open_loop", "schedule_seconds": round(elapsed, 3),
        "scheduled": stats.scheduled, "completed": stats.completed, "successful": stats.successful,
        "errors": stats.errors, "achieved_rps": round(stats.completed / elapsed, 3),
        "success_rps": round(stats.successful / elapsed, 3), "dropped": stats.dropped,
        "schedule_missed": stats.schedule_missed, "deadline_missed": stats.deadline_missed,
        "drain_seconds": round(max(stats.drain_finished_at - stats.schedule_finished_at, 0.0), 3),
        "latency_ms": stats.latency.percentiles(), "status_counts": dict(stats.status_counts),
        "error_samples": list(stats.error_samples),
        "status": "passed" if stats.errors == 0 and stats.successful == stats.completed else "failed",
    }


def _single_error_stats(error_code: str) -> "ScenarioStats":
    stats = ScenarioStats()
    stats.scheduled = stats.completed = stats.errors = 1
    stats.status_counts["error"] = 1
    stats.error_samples.append(error_code)
    stats.schedule_finished_at = stats.drain_finished_at = stats.finished_at = time.monotonic()
    return stats


class ScenarioStats:
    def __init__(self) -> None:
        self.scheduled = self.completed = self.successful = self.errors = 0
        self.dropped = self.schedule_missed = self.deadline_missed = 0
        self.status_counts: Counter[str] = Counter()
        self.error_samples: list[str] = []
        self.latency = Reservoir()
        self.started_at = self.schedule_finished_at = self.drain_finished_at = self.finished_at = time.monotonic()
        self.lock = threading.Lock()

    def add_scheduled(self) -> None:
        with self.lock:
            self.scheduled += 1

    def add_dropped(self, *, missed: bool = True) -> None:
        with self.lock:
            self.dropped += 1
            if missed:
                self.schedule_missed += 1

    def add_outcome(self, outcome: ScenarioOutcome, *, deadline_missed: bool) -> None:
        with self.lock:
            self.completed += 1
            self.status_counts[str(outcome.status_code or ("success" if outcome.success else "error"))] += 1
            if deadline_missed:
                self.deadline_missed += 1
            if outcome.success:
                self.successful += 1
                self.latency.add(outcome.latency_ms)
            else:
                self.errors += 1
                if outcome.error_code and len(self.error_samples) < MAX_ERROR_SAMPLES:
                    self.error_samples.append(outcome.error_code)


@dataclasses.dataclass
class ScheduledTask:
    scheduled_at: float


class ScenarioExecutor:
    """Bounded open-loop scheduler for one scenario."""

    def __init__(self, scenario: Scenario, *, duration: float, rps: float, concurrency: int, timeout: float, check: bool = False) -> None:
        self.scenario, self.duration, self.rps, self.concurrency, self.timeout, self.check = scenario, duration, rps, concurrency, timeout, check
        self.stats = ScenarioStats()
        self.tasks: queue.Queue[Optional[ScheduledTask]] = queue.Queue(maxsize=max(1, concurrency * 2))
        self.stop_event = threading.Event()
        self.workers: list[threading.Thread] = []
        self.worker_contexts: dict[int, Any] = {}

    def _worker(self) -> None:
        worker_context, setup_error = None, None
        try:
            worker_context = self.scenario.prepare_worker()
        except Exception as exc:
            setup_error = _redact_exception(exc, "worker_setup_failed")
        self.worker_contexts[threading.get_ident()] = worker_context
        try:
            while not self.stop_event.is_set():
                try:
                    task = self.tasks.get(timeout=0.05)
                except queue.Empty:
                    continue
                if task is None:
                    self.tasks.task_done()
                    return
                try:
                    queue_wait = max(0.0, time.monotonic() - task.scheduled_at)
                    outcome = (ScenarioOutcome(False, error_code=setup_error.code) if setup_error is not None
                               else self.scenario.request(worker_context, check=self.check))
                    if queue_wait > 0:
                        outcome = ScenarioOutcome(outcome.success, latency_ms=outcome.latency_ms + queue_wait * 1000.0,
                                                  error_code=outcome.error_code, status_code=outcome.status_code)
                    self.stats.add_outcome(outcome, deadline_missed=(outcome.latency_ms / 1000.0) > self.timeout)
                except Exception as exc:
                    self.stats.add_outcome(ScenarioOutcome(False, error_code=_redact_exception(exc, "worker_failed").code), deadline_missed=False)
                finally:
                    self.tasks.task_done()
        finally:
            self.scenario.close_worker(worker_context)

    def run(self) -> ScenarioStats:
        self.stats.started_at = time.monotonic()
        self.workers = [threading.Thread(target=self._worker, name=f"capacity-{self.scenario.name}-{i}", daemon=True) for i in range(self.concurrency)]
        for w in self.workers:
            w.start()
        interval, deadline, next_due = 1.0 / self.rps, time.monotonic() + self.duration, time.monotonic()
        try:
            while time.monotonic() < deadline and not self.stop_event.is_set():
                now = time.monotonic()
                if now < next_due:
                    time.sleep(min(next_due - now, 0.01))
                    continue
                self.stats.add_scheduled()
                try:
                    self.tasks.put_nowait(ScheduledTask(next_due))
                except queue.Full:
                    self.stats.add_dropped()
                next_due += interval
                if next_due < now - interval:
                    missed = max(0, int((now - next_due) / interval))
                    if missed:
                        with self.stats.lock:
                            self.stats.schedule_missed += missed
                            self.stats.dropped += missed
                    next_due = now + interval
        finally:
            self.stats.schedule_finished_at = time.monotonic()
            for _ in self.workers:
                with contextlib.suppress(queue.Full):
                    self.tasks.put_nowait(None)
            self.tasks.join()
            self.stop_event.set()
            for w in self.workers:
                w.join(timeout=max(self.timeout + 0.5, 1.0))
            self.stats.drain_finished_at = self.stats.finished_at = time.monotonic()
        return self.stats


def _alert_storm_prefix(cfg: ValidatedConfig) -> str:
    return f"capacity-alert:{cfg.run_id}:"


def _seed_alert_storm(cfg: ValidatedConfig) -> dict[str, Any]:
    if ALERT_STORM_SERVICE not in cfg.services or cfg.alert_count < 1:
        raise CapacityError("invalid_alert_storm_stage", "alert-storm and a positive alert_count are required")
    prefix, event_prefix = _alert_storm_prefix(cfg), f"capacity_alert:{cfg.run_id}:"
    connection = _connect_pg(cfg)
    try:
        cur = connection.cursor()
        try:
            cur.execute("DELETE FROM alert_activity WHERE alert_id IN (SELECT id FROM alert_events WHERE LEFT(dedupe_key, LENGTH(%s::text)) = %s)", (event_prefix, event_prefix))
            cur.execute("DELETE FROM alert_delivery_attempts WHERE delivery_id IN (SELECT id FROM alert_delivery_outbox WHERE delivery_key LIKE %s)", (prefix + "%",))
            cur.execute("DELETE FROM alert_delivery_outbox WHERE delivery_key LIKE %s", (prefix + "%",))
            cur.execute("DELETE FROM alert_events WHERE LEFT(dedupe_key, LENGTH(%s::text)) = %s", (event_prefix, event_prefix))
            created_at = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            events, outbox, activity = [], [], []
            for i in range(cfg.alert_count):
                alert_id = f"capacity-alert-{cfg.run_id[:12]}-{cfg.alert_count}-{i:05d}"
                severity = "critical" if i % 4 == 0 else "warning"
                title, message = f"Synthetic capacity alert {i:05d}", f"Isolated alert stress run {cfg.run_id[:8]}, item {i:05d}"
                payload = json.dumps({"alert_id": alert_id, "tenant_id": "tenant-default", "event_kind": "active",
                                      "severity": severity, "title": title, "message": message, "synthetic_capacity_run": cfg.run_id},
                                     ensure_ascii=False, allow_nan=False)
                events.append((alert_id, f"capacity_alert:{cfg.run_id}:{cfg.alert_count}:{i:05d}", "capacity_stress", severity, title, message, None, None, created_at, None, "open", None, None, None, "", created_at))
                outbox.append((f"capacity-delivery-{cfg.run_id[:12]}-{cfg.alert_count}-{i:05d}", f"{prefix}{cfg.alert_count}:{i:05d}", payload, alert_id, "critical" if severity == "critical" else "normal"))
                meta = json.dumps({"channel": "workspace", "status": "pending", "synthetic_capacity_run": cfg.run_id}, ensure_ascii=False, allow_nan=False)
                activity.append((f"capacity-alert-activity-{cfg.run_id[:8]}-{cfg.alert_count}-{i:05d}", alert_id, "NOTIFICATION_QUEUED", None, "queued", meta, created_at))
            _insert_rows(connection, "alert_events", ["id", "dedupe_key", "source", "severity", "title", "message", "device_id", "interface_name", "created_at", "resolved_at", "workflow_status", "assignee", "ack_by", "ack_at", "note", "updated_at"], events, page_size=250)
            cur.execute("SAVEPOINT capacity_outbox_seed")
            try:
                _exec_batches(cur, "INSERT INTO alert_delivery_outbox (id, delivery_key, channel, payload, alert_id, tenant_id, event_kind, destination_key, priority) VALUES (%s, %s, 'workspace', %s::jsonb, %s, 'tenant-default', 'active', 'workspace', %s)", outbox, 250)
                _exec_batches(cur, "INSERT INTO alert_activity (id, alert_id, event_type, actor_id, note, metadata_json, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s)", activity, 250)
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT capacity_outbox_seed")
                raise
            connection.commit()
        finally:
            cur.close()
        return {"alerts_seeded": cfg.alert_count, "outbox_seeded": cfg.alert_count, "run_prefix": prefix, "channels": ["workspace"], "external_notifications": False}
    except CapacityError:
        with contextlib.suppress(Exception):
            connection.rollback()
        raise
    except Exception as exc:
        with contextlib.suppress(Exception):
            connection.rollback()
        raise _redact_exception(exc, "alert_storm_seed_failed") from None
    finally:
        connection.close()


def _alert_outbox_snapshot(cfg: ValidatedConfig) -> dict[str, Any]:
    connection = _connect_pg(cfg)
    try:
        cur = connection.cursor()
        try:
            cur.execute(
                "SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE status='pending') AS pending, "
                "COUNT(*) FILTER (WHERE status='processing') AS processing, COUNT(*) FILTER (WHERE status='succeeded') AS succeeded, "
                "COUNT(*) FILTER (WHERE status='failed') AS failed, "
                "COALESCE(EXTRACT(EPOCH FROM clock_timestamp()-MIN(created_at)), 0) AS batch_age_seconds, "
                "COALESCE(MAX(EXTRACT(EPOCH FROM clock_timestamp()-created_at)) FILTER (WHERE status IN ('pending','processing')), 0) AS oldest_active_age_seconds "
                "FROM alert_delivery_outbox WHERE delivery_key LIKE %s",
                (_alert_storm_prefix(cfg) + "%",),
            )
            row = cur.fetchone()
            if not row:
                raise CapacityError("alert_queue_snapshot_missing", "outbox snapshot was unavailable")
            values = dict(zip((str(item[0]) for item in cur.description), row))
            return {k: (float(v) if k in {"oldest_active_age_seconds", "batch_age_seconds"} else int(v)) for k, v in values.items()}
        finally:
            cur.close()
    except CapacityError:
        raise
    except Exception as exc:
        raise _redact_exception(exc, "alert_queue_snapshot_failed") from None
    finally:
        connection.close()


def alert_storm(cfg: ValidatedConfig) -> dict[str, Any]:
    started_at = time.monotonic()
    snapshot = _alert_outbox_snapshot(cfg)
    if snapshot["total"] != cfg.alert_count or sum(snapshot[k] for k in ("pending", "processing", "succeeded", "failed")) != cfg.alert_count:
        raise CapacityError("alert_dataset_mismatch", "isolated alert outbox does not match the requested stage")
    queue_state: dict[str, Any] = {"snapshot": snapshot, "drained_seconds": None, "error": None}
    queue_stop = threading.Event()

    def watch_outbox() -> None:
        while not queue_stop.is_set():
            try:
                current = _alert_outbox_snapshot(cfg)
                queue_state["snapshot"] = current
                if current["pending"] + current["processing"] == 0 and queue_state["drained_seconds"] is None:
                    queue_state["drained_seconds"] = round(current["batch_age_seconds"], 3)
            except Exception as exc:
                queue_state["error"] = getattr(exc, "code", "alert_queue_snapshot_failed")
                return
            queue_stop.wait(2.0)

    monitor = threading.Thread(target=watch_outbox, name="alert-storm-outbox-monitor", daemon=True)
    monitor.start()
    scenario = AlertStormScenario(cfg, _make_context(cfg))
    stats = ScenarioExecutor(scenario, duration=cfg.duration_seconds, rps=cfg.rps, concurrency=min(max(1, cfg.concurrency), 4), timeout=cfg.timeout_seconds).run()
    deadline = time.monotonic() + 60.0
    while queue_state["drained_seconds"] is None and queue_state["error"] is None and time.monotonic() < deadline:
        time.sleep(0.25)
    queue_stop.set()
    monitor.join(timeout=3)
    final_snapshot, scenario_result = _alert_outbox_snapshot(cfg), _scenario_result(scenario.name, stats)
    passed = (
        scenario_result["status"] == "passed" and final_snapshot["total"] == cfg.alert_count
        and final_snapshot["succeeded"] == cfg.alert_count
        and not any(final_snapshot[k] for k in ("pending", "processing", "failed"))
        and queue_state["error"] is None and queue_state["drained_seconds"] is not None
    )
    return {
        "status": "passed" if passed else "failed", "command": ALERT_STORM_SERVICE, "run_id": cfg.run_id,
        "dataset": {"alerts": cfg.alert_count, "workspace_outbox_tasks": cfg.alert_count},
        "api": scenario_result, "outbox": {**final_snapshot, "drained_seconds": queue_state["drained_seconds"], "monitor_error": queue_state["error"]},
        "external_notifications": False,
        "delivery_semantics": "workspace notifications are disabled; succeeded means the isolated task completed without provider I/O",
        "elapsed_seconds": round(time.monotonic() - started_at, 3),
    }


def seed_alert_storm(cfg: ValidatedConfig) -> dict[str, Any]:
    return {"status": "passed", "command": "seed-alert-storm", "run_id": cfg.run_id, "seed": _seed_alert_storm(cfg)}


def _single_check(scenario: Scenario, *, retry_deadline: Optional[float] = None) -> tuple[dict[str, Any], ScenarioOutcome]:
    outcome = ScenarioOutcome(False, error_code="check_not_run")
    while True:
        worker = None
        try:
            worker = scenario.prepare_worker()
            outcome = scenario.request(worker, check=True)
        except Exception as exc:
            error = _redact_exception(exc, "check_failed")
            outcome = ScenarioOutcome(False, error_code=error.code, status_code=getattr(error, "status_code", None))
        finally:
            scenario.close_worker(worker)
        if outcome.success or retry_deadline is None or time.monotonic() >= retry_deadline:
            break
        time.sleep(min(0.75, max(0.05, retry_deadline - time.monotonic())))
    stats = ScenarioStats()
    stats.scheduled = stats.completed = 1
    stats.successful, stats.errors = (1, 0) if outcome.success else (0, 1)
    stats.status_counts[str(outcome.status_code or ("success" if outcome.success else "error"))] = 1
    if outcome.success:
        stats.latency.add(outcome.latency_ms)
    elif outcome.error_code:
        stats.error_samples.append(outcome.error_code)
    stats.schedule_finished_at = stats.drain_finished_at = stats.finished_at = time.monotonic()
    return _scenario_result(scenario.name, stats), outcome


def _vm_check(cfg: ValidatedConfig, metric: str = VM_PUSH_METRIC) -> dict[str, Any]:
    expr = f'{metric}{{run_id="{cfg.run_id}",series_id="0"}}'
    path = f"/api/v1/query?query={urllib.parse.quote(expr, safe='')}"
    last_code = ""
    for _ in range(31):
        try:
            value = _json_body(_vm_request(cfg, "GET", path), require_object=True)
            data = value.get("data") if isinstance(value, dict) else None
            if value.get("status") == "success" and isinstance(data, dict) and data.get("result"):
                return {"victoriametrics_push_visible": True}
            last_code = "vm_no_result"
        except CapacityError as exc:
            last_code = exc.code
        time.sleep(1.0)
    return {"victoriametrics_push_visible": False, "error": last_code or "vm_no_result"}


def _seed_vm_verification_sample(cfg: ValidatedConfig) -> None:
    body = f'{VM_SEED_METRIC}{{run_id="{cfg.run_id}",series_id="0"}} 1 {int(time.time() * 1000)}\n'
    _success_status(_vm_request(cfg, "POST", "/api/v1/import/prometheus", body=body), (200, 204))


def check(cfg: ValidatedConfig) -> dict[str, Any]:
    started, context = time.monotonic(), _make_context(cfg)
    scenarios: dict[str, Any] = {}
    checks: dict[str, Any] = {}
    retry_deadline = time.monotonic() + min(45.0, max(5.0, cfg.timeout_seconds * 3.0))
    for name in cfg.services:
        result, outcome = _single_check(SCENARIO_TYPES[name](cfg, context), retry_deadline=retry_deadline)
        scenarios[name] = result
        checks[name] = {"ok": outcome.success, **({"error": outcome.error_code} if not outcome.success else {})}
    if "vmagent" in cfg.available_services:
        try:
            _seed_vmagent_push(cfg)
            checks["vmagent_push"] = {"ok": True}
        except CapacityError as exc:
            checks["vmagent_push"] = {"ok": False, "error": exc.code}
        vm_check = _vm_check(cfg, VM_PUSH_METRIC)
        checks["victoriametrics_query"] = {"ok": vm_check.get("victoriametrics_push_visible") is True, **({"error": vm_check["error"]} if isinstance(vm_check.get("error"), str) else {})}
    elif "victoriametrics" in cfg.available_services:
        try:
            _seed_vm_verification_sample(cfg)
            vm_check = _vm_check(cfg, VM_SEED_METRIC)
        except CapacityError as exc:
            vm_check = {"victoriametrics_push_visible": False, "error": exc.code}
        checks["victoriametrics_query"] = {"ok": vm_check.get("victoriametrics_push_visible") is True, **({"error": vm_check["error"]} if isinstance(vm_check.get("error"), str) else {})}
    for svc, check_key in (("snmp-exporter", "snmp_interface_counters"), ("grafana", "grafana_data"), ("seaweedfs", "s3_readable")):
        if svc in cfg.services:
            checks[check_key] = {"ok": scenarios[svc].get("successful", 0) > 0}
    return {
        "status": "passed" if (all(bool(v.get("ok", v)) for v in checks.values()) if checks else True) else "failed",
        "command": "check", "run_id": cfg.run_id, "elapsed_seconds": round(time.monotonic() - started, 3),
        "scenarios": scenarios, "dataset": dict(cfg.dataset), "checks": checks,
    }


def run(cfg: ValidatedConfig) -> dict[str, Any]:
    started = time.monotonic()
    result: dict[str, Any] = {"status": "passed", "command": "run", "run_id": cfg.run_id, "elapsed_seconds": 0.0, "scenarios": {}, "dataset": dict(cfg.dataset), "checks": {}}
    try:
        context = _make_context(cfg)
    except Exception as exc:
        error = _redact_exception(exc, "session_failed")
        result["status"], result["error"] = "failed", error.code
        result["scenarios"] = {name: _scenario_result(name, _single_error_stats(error.code)) for name in cfg.services}
        result["elapsed_seconds"] = round(time.monotonic() - started, 3)
        return result
    try:
        executors = [ScenarioExecutor(SCENARIO_TYPES[n](cfg, context), duration=cfg.duration_seconds, rps=cfg.rps, concurrency=cfg.concurrency, timeout=cfg.timeout_seconds) for n in cfg.services]
        stats_by_name: dict[str, ScenarioStats] = {}

        def execute(executor: ScenarioExecutor) -> None:
            try:
                stats_by_name[executor.scenario.name] = executor.run()
            except Exception as exc:
                stats_by_name[executor.scenario.name] = _single_error_stats(_redact_exception(exc, "scenario_failed").code)

        threads = [threading.Thread(target=execute, args=(ex,), name=f"capacity-scenario-{ex.scenario.name}") for ex in executors]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        result["scenarios"] = {name: _scenario_result(name, stats_by_name[name]) for name in cfg.services}
        result["status"] = "passed" if all(item["status"] == "passed" for item in result["scenarios"].values()) else "failed"
    except Exception as exc:
        result["status"], result["error"] = "failed", _redact_exception(exc, "run_failed").code
    result["elapsed_seconds"] = round(time.monotonic() - started, 3)
    return result


def _read_stdin_json() -> Mapping[str, Any]:
    try:
        value = json.loads(sys.stdin.read())
    except Exception:
        raise CapacityError("invalid_json", "stdin did not contain valid JSON") from None
    if not isinstance(value, Mapping):
        raise CapacityError("invalid_config", "stdin JSON must be an object")
    return value


def _emit(value: Mapping[str, Any]) -> None:
    sys.stdout.write(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n")
    sys.stdout.flush()


def _safe_failure_location(exc: BaseException) -> dict[str, Any]:
    runner_name = os.path.basename(__file__)
    runner_frames = [f for f in traceback.extract_tb(exc.__traceback__) if os.path.basename(f.filename) == runner_name]
    if not runner_frames:
        return {}
    frame = runner_frames[-1]
    exc_type = type(exc).__name__ if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", type(exc).__name__) else "Exception"
    fn_name = frame.name if re.fullmatch(r"(?:[A-Za-z_][A-Za-z0-9_]{0,119}|<[^<>\r\n]{1,80}>)", frame.name) else "unknown"
    return {"failure_type": exc_type, "failure_site": {"file": runner_name, "function": fn_name, "line": int(frame.lineno)}}


def main(argv: Optional[list[str]] = None) -> int:
    command = argv or sys.argv[1:]
    handlers = {"prepare": prepare, "check": check, "run": run, "seed-alert-storm": seed_alert_storm, "alert-storm": alert_storm}
    if len(command) != 1 or command[0] not in handlers:
        _emit({"status": "failed", "command": command[0] if command else "", "error": "invalid_command"})
        return 2
    cmd = command[0]
    try:
        result = handlers[cmd](validate_config(_read_stdin_json()))
        _emit(result)
        return 0 if cmd == "run" or result.get("status") == "passed" else 1
    except Exception as exc:
        error = _redact_exception(exc, "runner_failed")
        payload = {"status": "failed", "command": cmd, "error": error.code}
        if error.code == "runner_failed":
            payload.update(_safe_failure_location(exc))
        _emit(payload)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
