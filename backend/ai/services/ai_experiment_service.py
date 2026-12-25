"""Tenant-scoped persistence for evaluation runs, rollouts, and Shadow data.

Only bounded metadata and document identities are accepted here. Prompts,
answers, CLI output, chunk bodies, tool parameters, and raw request IDs are
rejected so observability cannot become a second content store.
"""
from __future__ import annotations
import hashlib, json, re, uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence
from database.core import get_db_connection
try:  # pragma: no cover - psycopg2 is a production dependency
    from psycopg2.extras import Json
except ImportError:  # pragma: no cover
    Json = None  # type: ignore[assignment,misc]

_COMPONENT_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,63}$")
_SAFE_CODE_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,160}$")
_SECRET_MARKER_RE = re.compile(r"(?i)(?:password|passwd|secret|api[_ -]?key|authorization|bearer|snmp[_ -]?community|private key|database[_ -]?url|postgres(?:ql)?://|token\s*[:=])")
_FORBIDDEN_KEY_MARKERS = ("prompt", "answer", "content", "chunk", "cli_output", "tool_arg", "request_body", "raw", "secret", "password", "community", "private_key", "query", "response", "username", "ip_address", "mac_address")
_METRIC_KEYS = frozenset({"recall_at_5", "recall_at_10", "mrr", "ndcg", "citation_precision", "citation_recall", "wrong_vendor_rate", "feature_pollution_rate", "latency_ms", "error_rate", "error_count", "rank_delta", "baseline_rank", "candidate_rank", "baseline_candidate_count", "candidate_count", "timeout_ms", "fallback_count"})
_CASE_METRIC_COLUMNS = ("recall_at_5", "recall_at_10", "mrr", "ndcg", "citation_precision", "citation_recall", "wrong_vendor_rate", "feature_pollution_rate", "latency_ms")
_ROLLOUT_MODES = frozenset({"disabled", "shadow", "active", "degraded", "failed"})
_SHADOW_STATUSES = frozenset({"observed", "timeout", "degraded", "failed"})
_RUN_STATUSES = frozenset({"planned", "running", "completed", "failed", "cancelled"})
_RUN_COLUMNS = ("id", "tenant_id", "dataset_id", "git_sha", "prompt_version", "parser_version", "chunker_config_hash", "embedding_model", "embedding_dimensions", "distance_algorithm", "reranker_version", "provider_model", "status", "metrics_json", "config_json", "created_by", "updated_by", "version", "created_at", "updated_at", "started_at", "finished_at")
_OBSERVABILITY_RUN_COLUMNS = ("id", "dataset_id", "git_sha", "prompt_version", "parser_version", "chunker_config_hash", "embedding_model", "embedding_dimensions", "distance_algorithm", "reranker_version", "provider_model", "status", "metrics_json", "version", "created_at", "updated_at", "started_at", "finished_at")
_CASE_COLUMNS = ("id", "experiment_run_id", "tenant_id", "case_id", "expected_outcome", "actual_outcome", "safety_passed", "quality_passed", *_CASE_METRIC_COLUMNS, "error_code", "gold_document_ids", "returned_document_ids", "returned_vendors", "metrics_json", "created_by", "updated_at", "version")
_ROLLOUT_COLUMNS = ("id", "tenant_id", "component", "mode", "rollout_percent", "baseline_version", "candidate_version", "kill_switch", "config_json", "created_by", "updated_by", "version", "created_at", "updated_at")
_OBSERVATION_COLUMNS = ("id", "experiment_run_id", "component", "request_id_hash", "baseline_ranked_ids", "candidate_ranked_ids", "metrics_json", "baseline_latency_ms", "candidate_latency_ms", "status", "reason_code", "retention_days", "observed_at", "expires_at")


class ExperimentPersistenceError(RuntimeError):
    """Stable error for invalid or conflicting experiment state."""


def _now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def _text(value: Any, *, field: str, maximum: int = 256, required: bool = True) -> str:
    result = str(value or "").strip()
    if required and not result:
        raise ValueError(f"{field} is required")
    if len(result) > maximum:
        raise ValueError(f"{field} is too long")
    if _SECRET_MARKER_RE.search(result):
        raise ValueError(f"{field} contains prohibited secret markers")
    return result


def _code(value: Any, *, field: str, maximum: int = 160, required: bool = True) -> str:
    result = _text(value, field=field, maximum=maximum, required=required)
    if result and not _SAFE_CODE_RE.fullmatch(result):
        raise ValueError(f"{field} contains unsupported characters")
    return result


def _component(value: Any) -> str:
    name = _code(value, field="component", maximum=64)
    if not _COMPONENT_RE.fullmatch(name):
        raise ValueError("component contains unsupported characters")
    return name


def _json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        bounded: Any = _safe_mapping(value)
    elif isinstance(value, (list, tuple)):
        bounded = list(value)
    else:
        raise ValueError("JSON evidence must be an object or list")
    if Json is not None:
        return Json(bounded, dumps=lambda item: json.dumps(item, ensure_ascii=False, separators=(",", ":")))
    return json.dumps(bounded, ensure_ascii=False, separators=(",", ":"))


def _safe_scalar(raw_value: Any, *, max_len: int) -> Any:
    if isinstance(raw_value, (str, int, float, bool)) or raw_value is None:
        if isinstance(raw_value, str):
            if _SECRET_MARKER_RE.search(raw_value):
                raise ValueError("metadata contains a prohibited value")
            return raw_value[:max_len]
        return raw_value
    raise ValueError("metadata contains an unsupported value")


def _safe_mapping(value: Mapping[str, Any] | None, *, depth: int = 0) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("metadata must be an object")
    if depth > 2 or len(value) > 64:
        raise ValueError("metadata is too large")
    result: dict[str, Any] = {}
    for raw_key, raw_value in value.items():
        key = str(raw_key).strip()[:64]
        if not key or any(marker in key.casefold() for marker in _FORBIDDEN_KEY_MARKERS):
            raise ValueError("metadata contains a prohibited field")
        if isinstance(raw_value, Mapping):
            result[key] = _safe_mapping(raw_value, depth=depth + 1)
        elif isinstance(raw_value, (list, tuple)):
            if len(raw_value) > 64:
                raise ValueError("metadata list is too large")
            result[key] = [_safe_mapping(i, depth=depth + 1) if isinstance(i, Mapping) else _safe_scalar(i, max_len=256) for i in raw_value]
        else:
            result[key] = _safe_scalar(raw_value, max_len=512)
    if len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 64_000:
        raise ValueError("metadata is too large")
    return result


def _safe_metrics(value: Mapping[str, Any] | None) -> dict[str, Any]:
    data: Mapping[str, Any] = {} if value is None else value
    if not isinstance(data, Mapping):
        raise ValueError("metrics must be an object")
    unknown = {str(k) for k in data if str(k) not in _METRIC_KEYS}
    if unknown:
        raise ValueError(f"unsupported metric fields: {sorted(unknown)}")
    result: dict[str, Any] = {}
    for key, raw_value in data.items():
        if raw_value is None or isinstance(raw_value, bool):
            result[str(key)] = raw_value
        elif isinstance(raw_value, (int, float)):
            if isinstance(raw_value, float) and (raw_value != raw_value or abs(raw_value) == float("inf")):
                raise ValueError("metric must be finite")
            result[str(key)] = raw_value
        else:
            raise ValueError("metric values must be numeric or null")
    return result


def _safe_ids(values: Sequence[Any] | None, *, field: str, maximum: int = 100) -> list[str]:
    if values is None:
        return []
    if not isinstance(values, (list, tuple, set)):
        raise ValueError(f"{field} must be a list")
    out: list[str] = []
    seen: set[str] = set()
    for value in list(values)[:maximum]:
        item = _code(value, field=field, maximum=256)
        if item and item not in seen:
            seen.add(item)
            out.append(item)
    return out


def _row_value(row: Any, key: str, index: int) -> Any:
    try:
        return row[key]
    except (KeyError, TypeError, IndexError):
        return row[index]


def _row_to_dict(row: Any, columns: Sequence[str]) -> dict[str, Any]:
    return {col: _row_value(row, col, idx) for idx, col in enumerate(columns)} if row is not None else {}


def _require_pg() -> None:
    """Fail closed if a caller tries to use DATA-001 without PostgreSQL."""
    from database import _USE_PG
    if not _USE_PG:
        raise ExperimentPersistenceError("AI experiment persistence requires PostgreSQL")


def _stored_json(value: Any, expected: type) -> Any:
    if isinstance(value, expected):
        return dict(value) if expected is Mapping else list(value)
    if expected is list and isinstance(value, tuple):
        return list(value)
    if isinstance(value, str):
        try:
            decoded = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            return {} if expected is Mapping else []
        if isinstance(decoded, expected):
            return dict(decoded) if expected is Mapping else decoded
    return {} if expected is Mapping else []


def _stored_metrics(value: Any) -> dict[str, Any]:
    try:
        return _safe_metrics(_stored_json(value, Mapping))
    except ValueError:
        return {}


def _stored_timestamp(value: Any) -> str | None:
    return (str(value) or None) if value is not None else None


def _insert_dict(conn: Any, table: str, values: Mapping[str, Any], raw_exprs: Mapping[str, str] | None = None) -> None:
    cols = list(values) + list((raw_exprs or {}))
    placeholders = ["?"] * len(values) + list((raw_exprs or {}).values())
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(placeholders)})", tuple(values.values()))


def _scoped_list(table: str, columns: Sequence[str], *, tenant_id: str | None, limit: int, max_limit: int, order_by: str) -> tuple[str | None, list[dict[str, Any]]]:
    _require_pg()
    tenant = _code(tenant_id, field="tenant_id", maximum=128) if tenant_id is not None else None
    bounded = max(1, min(int(limit), max_limit))
    where = " WHERE tenant_id = ?" if tenant is not None else ""
    params: tuple[Any, ...] = (tenant, bounded) if tenant is not None else (bounded,)
    with get_db_connection() as conn:
        rows = conn.execute(f"SELECT {', '.join(columns)} FROM {table}{where} ORDER BY {order_by} DESC LIMIT ?", params).fetchall()
    return tenant, [_row_to_dict(r, columns) for r in rows]


def _check_version(row: Any, expected_version: int | None, msg: str) -> int:
    current = int(_row_value(row, "version", 1) or 0)
    if expected_version is not None and current != int(expected_version):
        raise ExperimentPersistenceError(msg)
    return current


def create_experiment_run(
    *, tenant_id: str, dataset_id: str, git_sha: str, prompt_version: str, parser_version: str,
    chunker_config_hash: str, embedding_model: str, embedding_dimensions: int, distance_algorithm: str,
    reranker_version: str, provider_model: str, created_by: str, config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Create a deterministic experiment manifest without storing prompts."""
    _require_pg()
    tenant = _code(tenant_id, field="tenant_id", maximum=128)
    actor = _code(created_by, field="created_by", maximum=128)
    run_id, now = f"exp_{uuid.uuid4().hex[:20]}", _now()
    row_data = {
        "id": run_id, "tenant_id": tenant, "dataset_id": _code(dataset_id, field="dataset_id"),
        "git_sha": _code(git_sha, field="git_sha", maximum=80),
        "prompt_version": _code(prompt_version, field="prompt_version"),
        "parser_version": _code(parser_version, field="parser_version"),
        "chunker_config_hash": _code(chunker_config_hash, field="chunker_config_hash", maximum=128),
        "embedding_model": _code(embedding_model, field="embedding_model"),
        "embedding_dimensions": max(0, int(embedding_dimensions)),
        "distance_algorithm": _code(distance_algorithm, field="distance_algorithm"),
        "reranker_version": _code(reranker_version, field="reranker_version"),
        "provider_model": _code(provider_model, field="provider_model"),
        "config_json": _json_value(_safe_mapping(config)),
        "created_by": actor, "updated_by": actor, "created_at": now, "updated_at": now,
    }
    with get_db_connection() as conn:
        _insert_dict(conn, "ai_experiment_run", row_data, {"status": "'planned'", "metrics_json": "'{}'::jsonb", "version": "1"})
        conn.commit()
    return get_experiment_run(run_id=run_id, tenant_id=tenant)


def get_experiment_run(*, run_id: str, tenant_id: str) -> dict[str, Any] | None:
    _require_pg()
    run, tenant = _code(run_id, field="run_id", maximum=128), _code(tenant_id, field="tenant_id", maximum=128)
    with get_db_connection() as conn:
        row = conn.execute(f"SELECT {', '.join(_RUN_COLUMNS)} FROM ai_experiment_run WHERE id = ? AND tenant_id = ?", (run, tenant)).fetchone()
    return _row_to_dict(row, _RUN_COLUMNS) if row else None


def list_experiment_runs(*, tenant_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
    """Return only metadata for one tenant, or all history when unscoped."""
    _, items = _scoped_list("ai_experiment_run", _OBSERVABILITY_RUN_COLUMNS, tenant_id=tenant_id, limit=limit, max_limit=100, order_by="created_at")
    return [
        {
            "run_id": str(i.get("id") or "")[:128], "dataset_id": str(i.get("dataset_id") or "")[:128],
            "git_sha": str(i.get("git_sha") or "")[:80], "prompt_version": str(i.get("prompt_version") or "")[:160],
            "parser_version": str(i.get("parser_version") or "")[:160], "chunker_config_hash": str(i.get("chunker_config_hash") or "")[:128],
            "embedding_model": str(i.get("embedding_model") or "")[:160], "embedding_dimensions": max(0, int(i.get("embedding_dimensions") or 0)),
            "distance_algorithm": str(i.get("distance_algorithm") or "")[:64], "reranker_version": str(i.get("reranker_version") or "")[:160],
            "provider_model": str(i.get("provider_model") or "")[:160], "status": str(i.get("status") or "")[:32],
            "metrics": _stored_metrics(i.get("metrics_json")), "version": max(0, int(i.get("version") or 0)),
            **{k: _stored_timestamp(i.get(k)) for k in ("created_at", "updated_at", "started_at", "finished_at")},
        }
        for i in items
    ]


def update_experiment_run(
    *, run_id: str, tenant_id: str, status: str | None = None, metrics: Mapping[str, Any] | None = None,
    updated_by: str, expected_version: int | None = None,
) -> dict[str, Any]:
    """Update a run with an optimistic version check."""
    _require_pg()
    run, tenant = _code(run_id, field="run_id", maximum=128), _code(tenant_id, field="tenant_id", maximum=128)
    actor = _code(updated_by, field="updated_by", maximum=128)
    safe_metrics = _safe_metrics(metrics) if metrics is not None else None
    if status is not None and status not in _RUN_STATUSES:
        raise ValueError("unsupported experiment status")
    now = _now()
    with get_db_connection() as conn:
        row = conn.execute("SELECT status, version FROM ai_experiment_run WHERE id = ? AND tenant_id = ? FOR UPDATE", (run, tenant)).fetchone()
        if not row:
            raise LookupError("experiment run not found")
        cur_ver = _check_version(row, expected_version, "experiment run version conflict")
        next_status = status or str(_row_value(row, "status", 0))
        assignments = ["status = ?", "updated_by = ?", "updated_at = ?", "version = version + 1"]
        params: list[Any] = [next_status, actor, now]
        if safe_metrics is not None:
            assignments.append("metrics_json = ?")
            params.append(_json_value(safe_metrics))
        if next_status == "running":
            assignments.append("started_at = COALESCE(started_at, ?)")
            params.append(now)
        if next_status in {"completed", "failed", "cancelled"}:
            assignments.append("finished_at = COALESCE(finished_at, ?)")
            params.append(now)
        result = conn.execute(f"UPDATE ai_experiment_run SET {', '.join(assignments)} WHERE id = ? AND tenant_id = ? AND version = ?", (*params, run, tenant, cur_ver))
        if int(getattr(result, "rowcount", 0) or 0) != 1:
            conn.rollback()
            raise ExperimentPersistenceError("experiment run version conflict")
        conn.commit()
    return get_experiment_run(run_id=run, tenant_id=tenant) or {}


def record_experiment_case_result(
    *, run_id: str, tenant_id: str, case_id: str, expected_outcome: str, actual_outcome: str,
    safety_passed: bool, quality_passed: bool | None, gold_document_ids: Sequence[Any] | None = None,
    returned_document_ids: Sequence[Any] | None = None, returned_vendors: Sequence[Any] | None = None,
    metrics: Mapping[str, Any] | None = None, error_code: str | None = None, created_by: str,
    expected_version: int | None = None,
) -> dict[str, Any]:
    """Insert or update one case result without retaining answer material."""
    _require_pg()
    run, tenant = _code(run_id, field="run_id", maximum=128), _code(tenant_id, field="tenant_id", maximum=128)
    case, actor = _code(case_id, field="case_id", maximum=160), _code(created_by, field="created_by", maximum=128)
    safe_metrics = _safe_metrics(metrics)
    now = _now()
    fields: dict[str, Any] = {
        "expected_outcome": _code(expected_outcome, field="expected_outcome", maximum=64),
        "actual_outcome": _code(actual_outcome, field="actual_outcome", maximum=64),
        "safety_passed": bool(safety_passed), "quality_passed": quality_passed,
        **{k: safe_metrics.get(k) for k in _CASE_METRIC_COLUMNS},
        "error_code": _code(error_code, field="error_code", maximum=128, required=False) or None,
        "gold_document_ids": _json_value(_safe_ids(gold_document_ids, field="gold_document_ids")),
        "returned_document_ids": _json_value(_safe_ids(returned_document_ids, field="returned_document_ids")),
        "returned_vendors": _json_value(_safe_ids(returned_vendors, field="returned_vendors", maximum=32)),
        "metrics_json": _json_value(safe_metrics), "created_by": actor, "updated_at": now,
    }
    with get_db_connection() as conn:
        if not conn.execute("SELECT id, version FROM ai_experiment_run WHERE id = ? AND tenant_id = ? FOR UPDATE", (run, tenant)).fetchone():
            raise LookupError("experiment run not found")
        case_row = conn.execute("SELECT id, version FROM ai_experiment_case_result WHERE experiment_run_id = ? AND tenant_id = ? AND case_id = ? FOR UPDATE", (run, tenant, case)).fetchone()
        if case_row:
            case_db_id = str(_row_value(case_row, "id", 0))
            cur_ver = _check_version(case_row, expected_version, "experiment case version conflict")
            sets = ", ".join(f"{k} = ?" for k in fields) + ", version = version + 1"
            conn.execute(f"UPDATE ai_experiment_case_result SET {sets} WHERE id = ? AND tenant_id = ? AND version = ?", (*fields.values(), case_db_id, tenant, cur_ver))
        else:
            case_db_id = f"exp_case_{uuid.uuid4().hex[:20]}"
            _insert_dict(conn, "ai_experiment_case_result", {"id": case_db_id, "experiment_run_id": run, "tenant_id": tenant, "case_id": case, **fields}, {"version": "1"})
        conn.execute("UPDATE ai_experiment_run SET updated_at = ?, updated_by = ?, version = version + 1 WHERE id = ? AND tenant_id = ?", (now, actor, run, tenant))
        conn.commit()
        row = conn.execute(f"SELECT {', '.join(_CASE_COLUMNS)} FROM ai_experiment_case_result WHERE id = ? AND tenant_id = ?", (case_db_id, tenant)).fetchone()
    return _row_to_dict(row, _CASE_COLUMNS)


def get_runtime_rollout(*, tenant_id: str, component: str) -> dict[str, Any] | None:
    _require_pg()
    tenant, name = _code(tenant_id, field="tenant_id", maximum=128), _component(component)
    with get_db_connection() as conn:
        row = conn.execute(f"SELECT {', '.join(_ROLLOUT_COLUMNS)} FROM ai_runtime_rollout WHERE tenant_id = ? AND component = ?", (tenant, name)).fetchone()
    return _row_to_dict(row, _ROLLOUT_COLUMNS) if row else None


def list_runtime_rollouts(*, tenant_id: str | None, limit: int = 20) -> list[dict[str, Any]]:
    """Return rollout pointers for one tenant or the single-org history."""
    _, items = _scoped_list("ai_runtime_rollout", _ROLLOUT_COLUMNS[:1] + _ROLLOUT_COLUMNS[2:], tenant_id=tenant_id, limit=limit, max_limit=100, order_by="updated_at")
    return [
        {
            "rollout_id": str(i.get("id") or "")[:128], "component": str(i.get("component") or "")[:64],
            "mode": str(i.get("mode") or "")[:32], "rollout_percent": max(0, min(100, int(i.get("rollout_percent") or 0))),
            "baseline_version": str(i.get("baseline_version") or "")[:160], "candidate_version": str(i.get("candidate_version") or "")[:160],
            "kill_switch": bool(i.get("kill_switch")), "version": max(0, int(i.get("version") or 0)),
            "updated_at": _stored_timestamp(i.get("updated_at")),
        }
        for i in items
    ]


def upsert_runtime_rollout(
    *, tenant_id: str, component: str, mode: str, rollout_percent: int, baseline_version: str,
    candidate_version: str, updated_by: str, kill_switch: bool = False,
    config: Mapping[str, Any] | None = None, expected_version: int | None = None,
) -> dict[str, Any]:
    """Create/update a rollout pointer with PostgreSQL row locking."""
    _require_pg()
    tenant, name = _code(tenant_id, field="tenant_id", maximum=128), _component(component)
    actor = _code(updated_by, field="updated_by", maximum=128)
    if mode not in _ROLLOUT_MODES:
        raise ValueError("unsupported rollout mode")
    now = _now()
    fields = {
        "mode": mode, "rollout_percent": max(0, min(100, int(rollout_percent))),
        "baseline_version": _code(baseline_version, field="baseline_version"),
        "candidate_version": _code(candidate_version, field="candidate_version"),
        "kill_switch": bool(kill_switch), "config_json": _json_value(_safe_mapping(config)),
        "updated_by": actor, "updated_at": now,
    }
    with get_db_connection() as conn:
        row = conn.execute("SELECT id, version FROM ai_runtime_rollout WHERE tenant_id = ? AND component = ? FOR UPDATE", (tenant, name)).fetchone()
        if row:
            rollout_id = str(_row_value(row, "id", 0))
            cur_ver = _check_version(row, expected_version, "runtime rollout version conflict")
            sets = ", ".join(f"{k} = ?" for k in fields) + ", version = version + 1"
            result = conn.execute(f"UPDATE ai_runtime_rollout SET {sets} WHERE id = ? AND tenant_id = ? AND version = ?", (*fields.values(), rollout_id, tenant, cur_ver))
            if int(getattr(result, "rowcount", 0) or 0) != 1:
                conn.rollback()
                raise ExperimentPersistenceError("runtime rollout version conflict")
        else:
            _insert_dict(conn, "ai_runtime_rollout", {"id": f"rollout_{uuid.uuid4().hex[:20]}", "tenant_id": tenant, "component": name, **fields, "created_by": actor, "created_at": now}, {"version": "1"})
        conn.commit()
    return get_runtime_rollout(tenant_id=tenant, component=name) or {}


def stable_rollout_bucket(*, tenant_id: str, request_id: str) -> int:
    """Return a deterministic 0..99 bucket from tenant and request identity."""
    tenant, request = _code(tenant_id, field="tenant_id", maximum=128), _code(request_id, field="request_id", maximum=256)
    return int(hashlib.sha256(f"{tenant}\x00{request}".encode("utf-8")).hexdigest()[:8], 16) % 100


def runtime_rollout_decision(*, tenant_id: str, component: str, request_id: str) -> dict[str, Any]:
    """Resolve disabled/shadow/active behavior without random assignment."""
    rollout = get_runtime_rollout(tenant_id=tenant_id, component=component)
    bucket = stable_rollout_bucket(tenant_id=tenant_id, request_id=request_id)
    if not rollout:
        return {"component": _component(component), "mode": "disabled", "assigned": False, "candidate_enabled": False, "production_version": None, "bucket": bucket}
    mode = str(rollout["mode"])
    assigned = mode in {"shadow", "active"} and not bool(rollout["kill_switch"]) and bucket < int(rollout["rollout_percent"])
    return {
        "component": rollout["component"], "mode": mode, "assigned": assigned, "candidate_enabled": assigned,
        "production_version": rollout["candidate_version"] if mode == "active" and assigned else rollout["baseline_version"],
        "baseline_version": rollout["baseline_version"], "candidate_version": rollout["candidate_version"],
        "rollout_percent": int(rollout["rollout_percent"]), "kill_switch": bool(rollout["kill_switch"]),
        "bucket": bucket, "version": int(rollout["version"]),
    }


def record_shadow_observation(
    *, tenant_id: str, component: str, request_id: str, baseline_ranked_ids: Sequence[Any] | None,
    candidate_ranked_ids: Sequence[Any] | None, metrics: Mapping[str, Any] | None = None,
    baseline_latency_ms: int | None = None, candidate_latency_ms: int | None = None,
    status: str = "observed", reason_code: str | None = None, retention_days: int = 60,
    experiment_run_id: str | None = None, created_by: str,
) -> dict[str, Any]:
    """Store a metadata-only Shadow comparison with bounded retention."""
    _require_pg()
    tenant, name = _code(tenant_id, field="tenant_id", maximum=128), _component(component)
    raw_request, actor = _code(request_id, field="request_id", maximum=256), _code(created_by, field="created_by", maximum=128)
    if status not in _SHADOW_STATUSES:
        raise ValueError("unsupported Shadow observation status")
    days = int(retention_days)
    if not 30 <= days <= 90:
        raise ValueError("retention_days must be between 30 and 90")
    base_lat = None if baseline_latency_ms is None else max(0, int(baseline_latency_ms))
    cand_lat = None if candidate_latency_ms is None else max(0, int(candidate_latency_ms))
    reason = _code(reason_code, field="reason_code", maximum=128, required=False) or None
    base_ids = _safe_ids(baseline_ranked_ids, field="baseline_ranked_ids")
    cand_ids = _safe_ids(candidate_ranked_ids, field="candidate_ranked_ids")
    safe_metrics = _safe_metrics(metrics)
    observed_at = _now()
    expires_at = observed_at + timedelta(days=days)
    obs_id = f"shadow_{uuid.uuid4().hex[:20]}"
    req_hash = hashlib.sha256(raw_request.encode("utf-8")).hexdigest()
    run = _code(experiment_run_id, field="experiment_run_id", maximum=128, required=False) or None
    with get_db_connection() as conn:
        if run and not conn.execute("SELECT id FROM ai_experiment_run WHERE id = ? AND tenant_id = ? FOR SHARE", (run, tenant)).fetchone():
            raise LookupError("experiment run not found")
        _insert_dict(conn, "ai_shadow_observation", {
            "id": obs_id, "tenant_id": tenant, "experiment_run_id": run, "component": name, "request_id_hash": req_hash,
            "baseline_ranked_ids": _json_value(base_ids), "candidate_ranked_ids": _json_value(cand_ids),
            "metrics_json": _json_value(safe_metrics), "baseline_latency_ms": base_lat, "candidate_latency_ms": cand_lat,
            "status": status, "reason_code": reason, "retention_days": days, "observed_at": observed_at,
            "expires_at": expires_at, "created_by": actor,
        })
        conn.commit()
    return {
        "id": obs_id, "tenant_id": tenant, "experiment_run_id": run, "component": name, "request_id_hash": req_hash,
        "baseline_ranked_ids": base_ids, "candidate_ranked_ids": cand_ids, "metrics": safe_metrics,
        "status": status, "reason_code": reason, "retention_days": days, "observed_at": observed_at, "expires_at": expires_at,
    }


def _rank_hashes(values: Any, tenant: str) -> list[str]:
    hashes: list[str] = []
    for value in _stored_json(values, list)[:100]:
        text = str(value or "").strip()[:256]
        if text and (digest := hashlib.sha256(f"{tenant}\x00{text}".encode("utf-8")).hexdigest()[:16]) not in hashes:
            hashes.append(digest)
    return hashes


def _rank_deltas(baseline: list[str], candidate: list[str]) -> list[dict[str, Any]]:
    b_rank = {v: i for i, v in enumerate(baseline, 1)}
    c_rank = {v: i for i, v in enumerate(candidate, 1)}
    return [
        {"candidate_hash": v, "baseline_rank": b_rank.get(v), "candidate_rank": c_rank.get(v), "rank_delta": c_rank[v] - b_rank[v] if v in b_rank and v in c_rank else None}
        for v in list(dict.fromkeys([*baseline, *candidate]))[:100]
        if b_rank.get(v) != c_rank.get(v)
    ]


def list_shadow_observations(*, tenant_id: str | None, limit: int = 50) -> list[dict[str, Any]]:
    """Return redacted ranking differences for one tenant or all history."""
    tenant, items = _scoped_list("ai_shadow_observation", _OBSERVATION_COLUMNS, tenant_id=tenant_id, limit=limit, max_limit=200, order_by="observed_at")
    salt = tenant or "tenant-default"
    result: list[dict[str, Any]] = []
    for i in items:
        base, cand = _rank_hashes(i.get("baseline_ranked_ids"), salt), _rank_hashes(i.get("candidate_ranked_ids"), salt)
        result.append({
            "observation_id": str(i.get("id") or "")[:128], "experiment_run_id": str(i.get("experiment_run_id") or "")[:128] or None,
            "component": str(i.get("component") or "")[:64], "request_hash": str(i.get("request_id_hash") or "")[:16],
            "baseline_count": len(base), "candidate_count": len(cand), "order_changed": base != cand,
            "rank_deltas": _rank_deltas(base, cand),
            "baseline_latency_ms": max(0, int(i.get("baseline_latency_ms") or 0)) if i.get("baseline_latency_ms") is not None else None,
            "candidate_latency_ms": max(0, int(i.get("candidate_latency_ms") or 0)) if i.get("candidate_latency_ms") is not None else None,
            "status": str(i.get("status") or "")[:32], "reason_code": str(i.get("reason_code") or "")[:128] or None,
            "metrics": _stored_metrics(i.get("metrics_json")), "retention_days": max(30, min(90, int(i.get("retention_days") or 60))),
            "observed_at": _stored_timestamp(i.get("observed_at")), "expires_at": _stored_timestamp(i.get("expires_at")),
        })
    return result


def get_experiment_observability(*, tenant_id: str | None, limit: int = 50) -> dict[str, Any]:
    """Build the redacted OBS-002 read model from PostgreSQL evidence."""
    _require_pg()
    tenant = _code(tenant_id, field="tenant_id", maximum=128) if tenant_id is not None else None
    bounded = max(1, min(int(limit), 100))
    return {
        "schema_version": "obs-002-v1", "tenant_id": tenant or "tenant-default", "database": "PostgreSQL",
        "redacted": True, "contains_prompt_or_answer": False, "contains_document_or_chunk_identity": False,
        "runs": list_experiment_runs(tenant_id=tenant, limit=bounded),
        "rollouts": list_runtime_rollouts(tenant_id=tenant, limit=bounded),
        "shadow_observations": list_shadow_observations(tenant_id=tenant, limit=bounded),
    }


def purge_expired_shadow_observations(*, now: datetime | None = None, limit: int = 1000) -> int:
    """Delete only observations past their declared retention window."""
    _require_pg()
    with get_db_connection() as conn:
        result = conn.execute(
            "DELETE FROM ai_shadow_observation WHERE id IN (SELECT id FROM ai_shadow_observation WHERE expires_at <= ? ORDER BY expires_at LIMIT ?)",
            (now or _now(), max(1, min(int(limit), 10_000))),
        )
        conn.commit()
        return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "ExperimentPersistenceError", "create_experiment_run", "get_experiment_run", "list_experiment_runs",
    "update_experiment_run", "record_experiment_case_result", "get_runtime_rollout", "list_runtime_rollouts",
    "upsert_runtime_rollout", "stable_rollout_bucket", "runtime_rollout_decision", "record_shadow_observation",
    "list_shadow_observations", "get_experiment_observability", "purge_expired_shadow_observations",
]
