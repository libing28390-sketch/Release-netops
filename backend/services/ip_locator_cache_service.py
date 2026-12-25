"""Shared Redis cache adapter for the IP locator."""
from __future__ import annotations
import asyncio, hashlib, json, logging, re, threading, time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit
from core.config import settings
logger = logging.getLogger(__name__)
try:
    import redis
except Exception:  # pragma: no cover
    redis = None  # type: ignore[assignment]
_SAFE_COMPONENT = re.compile(r"[^A-Za-z0-9_.:@/-]+")
_UTC_FORMATS = ("%Y-%m-%dT%H:%M:%S.%f%z", "%Y-%m-%dT%H:%M:%S%z")
_RELEASE_LOCK_LUA = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) else return 0 end"
_POLICY_FIELDS: dict[str, tuple[str, str]] = {
    "route": ("IP_LOCATOR_ROUTE_FRESH_SECONDS", "IP_LOCATOR_ROUTE_RETAIN_SECONDS"),
    "arp": ("IP_LOCATOR_ARP_FRESH_SECONDS", "IP_LOCATOR_ARP_RETAIN_SECONDS"),
    "mac": ("IP_LOCATOR_MAC_FRESH_SECONDS", "IP_LOCATOR_MAC_RETAIN_SECONDS"),
    "result": ("IP_LOCATOR_RESULT_FRESH_SECONDS", "IP_LOCATOR_RESULT_RETAIN_SECONDS"),
    "subnet": ("IP_LOCATOR_SUBNET_FRESH_SECONDS", "IP_LOCATOR_SUBNET_RETAIN_SECONDS"),
    "topology": ("IP_LOCATOR_TOPOLOGY_FRESH_SECONDS", "IP_LOCATOR_TOPOLOGY_RETAIN_SECONDS"),
    "negative": ("IP_LOCATOR_NEGATIVE_CACHE_SECONDS", "IP_LOCATOR_NEGATIVE_CACHE_SECONDS"),
}

@dataclass(frozen=True)
class CachePolicy:
    fresh_seconds: int
    retain_seconds: int

def _parse_timestamp(value: Any) -> float | None:
    if value is None or isinstance(value, (int, float)):
        return float(value) if value is not None else None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError, OverflowError):
        for fmt in _UTC_FORMATS:
            try:
                return datetime.strptime(raw, fmt).timestamp()
            except (TypeError, ValueError, OverflowError):
                continue
    return None

def _safe_component(value: Any) -> str:
    return _SAFE_COMPONENT.sub("_", str(value or "").strip())[:256] or "unknown"

class IPLocatorCacheService:
    """Fault-isolated, namespaced Redis adapter used by locator workers."""
    def __init__(self, settings_obj: Any = settings, client: Any = None) -> None:
        self.settings = settings_obj
        self.namespace = str(getattr(settings_obj, "IP_LOCATOR_REDIS_NAMESPACE", "") or "").strip().strip(":")
        self.backend = str(getattr(settings_obj, "IP_LOCATOR_CACHE_BACKEND", "redis") or "redis").strip().lower()
        self._client = client
        self._client_factory = self._make_client if (client is None and self.backend == "redis" and redis is not None) else None
        self._state_lock = threading.RLock()
        self._last_failure_at, self._last_error_kind, self._last_checked_at, self._last_latency_ms = 0.0, None, 0.0, None
    def _make_client(self) -> Any:
        url = str(getattr(self.settings, "REDIS_URL", "") or "").strip()
        if not url:
            return None
        try:
            return redis.Redis.from_url(
                url, decode_responses=True, health_check_interval=30,
                socket_connect_timeout=float(getattr(self.settings, "IP_LOCATOR_REDIS_CONNECT_TIMEOUT_SECONDS", 1.0)),
                socket_timeout=float(getattr(self.settings, "IP_LOCATOR_REDIS_SOCKET_TIMEOUT_SECONDS", 1.0)),
            )
        except Exception as exc:
            self._record_failure(exc)
            return None
    def _get_client(self) -> Any:
        if self.backend != "redis" or redis is None:
            return None
        with self._state_lock:
            if self._circuit_open_locked():
                return None
            if self._client is None and self._client_factory is not None:
                self._client = self._client_factory()
            return self._client
    def _circuit_open_locked(self) -> bool:
        cooldown = max(0.1, float(getattr(self.settings, "IP_LOCATOR_REDIS_FAILURE_COOLDOWN_SECONDS", 30.0)))
        return bool(self._last_failure_at and time.monotonic() - self._last_failure_at < cooldown)
    def _record_failure(self, exc: Exception) -> None:
        with self._state_lock:
            self._last_failure_at, self._last_error_kind, self._last_checked_at, self._last_latency_ms = ( time.monotonic(), type(exc).__name__, time.time(), None,)
        logger.debug("IP locator Redis operation failed (%s)", type(exc).__name__)
    def _record_success(self, latency_ms: float | None = None) -> None:
        with self._state_lock:
            self._last_failure_at, self._last_error_kind, self._last_checked_at, self._last_latency_ms = 0.0, None, time.time(), latency_ms
    def _exec(self, fn: Callable[[Any], Any], *, measure_latency: bool = False) -> Any:
        client = self._get_client()
        if client is None:
            return None
        started = time.monotonic() if measure_latency else 0.0
        try:
            result = fn(client)
            self._record_success((time.monotonic() - started) * 1000 if measure_latency else None)
            return result
        except Exception as exc:
            self._record_failure(exc)
            return None
    @staticmethod
    def scope_hash(scope: Mapping[str, Any] | None = None, **kwargs: Any) -> str:
        canonical = json.dumps({**dict(scope or {}), **kwargs}, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:24]
    def build_key(self, kind: str, *parts: Any) -> str:
        return f"{self.namespace}:" + ":".join([_safe_component(kind), *(_safe_component(p) for p in parts)]) if self.namespace else ""
    key = build_key
    def policy(self, kind: str) -> CachePolicy | None:
        fields = _POLICY_FIELDS.get(str(kind or "").strip().lower())
        if fields is None:
            return None
        fresh = max(1, int(getattr(self.settings, fields[0], 1)))
        return CachePolicy(fresh_seconds=fresh, retain_seconds=max(fresh, int(getattr(self.settings, fields[1], fresh))))
    def ttl_for(self, kind: str, *, collected_at: Any = None, retain_seconds: int | None = None, now: float | None = None) -> int:
        policy = self.policy(kind)
        if policy is None and retain_seconds is None:
            return 0
        configured = max(1, int(retain_seconds if retain_seconds is not None else policy.retain_seconds))
        ts = _parse_timestamp(collected_at)
        return configured if ts is None else max(0, int(configured - ((time.time() if now is None else float(now)) - ts)))
    def fresh_until(self, kind: str, collected_at: Any = None) -> float | None:
        ts, pol = _parse_timestamp(collected_at), self.policy(kind)
        return ts + pol.fresh_seconds if (ts is not None and pol is not None) else None
    def is_fresh(self, kind: str, collected_at: Any = None, *, now: float | None = None) -> bool:
        dl = self.fresh_until(kind, collected_at)
        return dl is not None and (time.time() if now is None else float(now)) <= dl
    def get(self, key: str) -> str | None:
        return self._exec(lambda c: c.get(key)) if key else None
    def set(self, key: str, value: str, ttl: int) -> bool | None:
        return self._exec(lambda c: bool(c.set(key, value, ex=max(1, int(ttl))))) if (key and int(ttl) > 0) else None
    def get_json(self, key: str) -> Any | None:
        raw = self.get(key)
        if raw is None or not isinstance(raw, str):
            return raw
        try:
            return json.loads(raw)
        except (TypeError, ValueError, json.JSONDecodeError):
            self.delete(key)
            return None
    def set_json(self, key: str, value: Any, ttl: int | None = None, *, kind: str | None = None,  collected_at: Any = None, retain_seconds: int | None = None) -> bool | None:
        if ttl is None:
            ttl = 0 if kind is None else self.ttl_for(kind, collected_at=collected_at, retain_seconds=retain_seconds)
        try:
            encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
        except (TypeError, ValueError):
            return None
        return self.set(key, encoded, int(ttl))
    def delete(self, key: str) -> bool | None:
        return self._exec(lambda c: bool(c.delete(key))) if key else None
    def delete_prefix(self, prefix: str, *, batch_size: int = 100) -> int | None:
        sel = str(prefix or "")
        if not sel or not self.namespace or not sel.startswith(f"{self.namespace}:"):
            return None
        count = max(1, min(1000, int(batch_size)))
        def _scan(client: Any) -> int | None:
            scanner = getattr(client, "scan_iter", None)
            if not callable(scanner):
                return None
            removed, batch = 0, []
            for key in scanner(match=f"{sel}*", count=count):
                batch.append(key)
                if len(batch) >= count:
                    removed += int(client.delete(*batch) or 0)
                    batch.clear()
            return removed + (int(client.delete(*batch) or 0) if batch else 0)
        return self._exec(_scan)
    def acquire_lock(self, key: str, *, ttl: int = 20, token: str | None = None) -> str | None:
        if not key:
            return None
        val = token or hashlib.sha256(f"{time.time_ns()}:{threading.get_ident()}".encode()).hexdigest()
        return self._exec(lambda c: val if c.set(key, val, nx=True, ex=max(1, int(ttl))) else None)
    def release_lock(self, key: str, token: str) -> bool | None:
        if not key or not token:
            return None
        def _rel(c: Any) -> bool:
            ev = getattr(c, "eval", None)
            return bool(ev(_RELEASE_LOCK_LUA, 1, key, token)) if callable(ev) else (bool(c.delete(key)) if c.get(key) == token else False)
        return self._exec(_rel)
    def ping(self) -> bool | None:
        return self._exec(lambda c: bool(c.ping()), measure_latency=True)
    def _state_metrics(self) -> dict[str, Any]:
        with self._state_lock:
            return {
                "latency_ms": round(self._last_latency_ms, 2) if self._last_latency_ms is not None else None,
                "checked_at": datetime.fromtimestamp(self._last_checked_at, timezone.utc).isoformat() if self._last_checked_at else None,
                "error_kind": self._last_error_kind,
            }
    def health_summary(self, *, probe: bool = True) -> dict[str, Any]:
        url = str(getattr(self.settings, "REDIS_URL", "") or "").strip()
        try:
            parsed = urlsplit(url) if url else None
        except ValueError:
            parsed = None
        configured = self.backend == "redis" and bool(url) and bool(self.namespace)
        with self._state_lock:
            circuit_open = self._circuit_open_locked()
        res: dict[str, Any] = {
            "backend": self.backend, "configured": configured, "namespace": self.namespace,
            "status": "disabled" if self.backend != "redis" else ("configured_unverified" if configured else "not_configured"),
            "available": False, "degraded": self.backend == "redis",
            "host": self._host_from_url(parsed), "port": self._port_from_url(parsed), "db": self._database_from_url(parsed),
            "tls": bool(parsed and parsed.scheme.lower() == "rediss"), **self._state_metrics(),
        }
        if self.backend != "redis":
            res["degraded"] = False
        elif configured and circuit_open:
            res["status"] = "cooldown"
        elif configured and probe:
            ok = self.ping() is True
            res.update({"available": ok, "degraded": not ok, "status": "healthy" if ok else "degraded", **self._state_metrics()})
        return res
    @staticmethod
    def _database_from_url(parsed: Any) -> int | None:
        try:
            return int((parsed.path or "/0").strip("/") or 0) if parsed is not None else None
        except (TypeError, ValueError):
            return None
    @staticmethod
    def _port_from_url(parsed: Any) -> int | None:
        try:
            return parsed.port if parsed is not None else None
        except (TypeError, ValueError):
            return None
    @staticmethod
    def _host_from_url(parsed: Any) -> str | None:
        try:
            return parsed.hostname if parsed is not None else None
        except (TypeError, ValueError):
            return None
    async def aget_json(self, key: str) -> Any | None:
        return await asyncio.to_thread(self.get_json, key)
    async def aset_json(self, key: str, value: Any, ttl: int | None = None, **kwargs: Any) -> bool | None:
        return await asyncio.to_thread(self.set_json, key, value, ttl, **kwargs)
    async def ahealth_summary(self, *, probe: bool = True) -> dict[str, Any]:
        return await asyncio.to_thread(self.health_summary, probe=probe)
    def close(self) -> None:
        client, self._client = self._client, None
        close = getattr(client, "close", None)
        if callable(close):
            try:
                close()
            except Exception as exc:
                logger.debug("IP locator Redis client close failed (%s)", type(exc).__name__)
_SERVICE_LOCK = threading.Lock()
_SERVICE: IPLocatorCacheService | None = None

def get_locator_cache() -> IPLocatorCacheService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = IPLocatorCacheService()
        return _SERVICE

def reset_locator_cache() -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is not None:
            _SERVICE.close()
        _SERVICE = None
__all__ = ["CachePolicy", "IPLocatorCacheService", "get_locator_cache", "reset_locator_cache"]
