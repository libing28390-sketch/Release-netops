"""Project link-level probe samples into business-service path evidence (PR05).

Reads existing samples only (``wan_line_probe_samples``, ``wan_nqa_samples``);
never schedules or runs a probe.  Each approved source carries a watermark so
a periodic run processes only new samples, and the evidence table's unique
``source_sample_key`` makes a re-run harmless.

Rules (task book 8.3):
* a source whose approved configuration version differs from the service's
  current version is not projected (old samples never describe a new config);
* a sample without a measurement is ``unknown``/``invalid``, never 100 % loss;
* RTT stays round-trip; nothing is halved into one-way delay.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import HTTPException

from database import get_db_connection

LOSS_DEGRADED_PERCENT = 1.0
LOSS_UNHEALTHY_PERCENT = 50.0
_BATCH = 500


def _row(conn, sql: str, params: tuple) -> dict | None:
    row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


# ── registration ─────────────────────────────────────────────────────────────

def register_source(
    actor: dict,
    *,
    tenant_id: str,
    service_id: str,
    source_kind: str,
    source_ref: str,
    path_scope: str,
    direction: str = "round_trip",
    freshness_window_sec: int = 300,
) -> dict:
    if source_kind not in {"line_probe", "nqa"}:
        raise HTTPException(status_code=422, detail={"code": "INVALID_SOURCE_KIND", "message": "source_kind must be line_probe or nqa"})
    if path_scope not in {"ce_pe", "ce_ce", "end_to_end"}:
        raise HTTPException(status_code=422, detail={"code": "INVALID_PATH_SCOPE", "message": "unsupported path scope"})
    conn = get_db_connection()
    try:
        service = _row(conn, "SELECT id, configuration_version FROM wan_services WHERE tenant_id = ? AND id = ? FOR UPDATE",
                       (tenant_id, service_id))
        if not service:
            raise HTTPException(status_code=404, detail="Service not found")
        if source_kind == "line_probe":
            source = _row(conn, "SELECT link_id FROM wan_line_probe_samples WHERE tenant_id = ? AND context_id = ? LIMIT 1",
                          (tenant_id, source_ref))
        else:
            source = _row(conn, "SELECT link_id FROM wan_nqa_bindings WHERE tenant_id = ? AND id = ?", (tenant_id, source_ref))
        if not source:
            raise HTTPException(status_code=422, detail={"code": "SOURCE_NOT_FOUND", "message": "No samples exist for this source"})
        member = _row(conn, "SELECT 1 AS ok FROM wan_service_circuit_members WHERE tenant_id = ? AND service_id = ? AND circuit_id = ?",
                      (tenant_id, service_id, source["link_id"]))
        if not member:
            # A shared or unrelated link's samples must not be attributed to this service.
            raise HTTPException(status_code=422, detail={"code": "LINK_NOT_SERVICE_MEMBER",
                                                         "message": "The source's link is not a member of this service"})
        source_id = f"wes-{uuid.uuid4().hex[:16]}"
        conn.execute(
            "INSERT INTO wan_service_evidence_sources (id, tenant_id, service_id, source_kind, source_ref, link_id, "
            "path_scope, direction, configuration_version, freshness_window_sec, approved_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (tenant_id, service_id, source_kind, source_ref) DO UPDATE SET path_scope = EXCLUDED.path_scope, "
            "direction = EXCLUDED.direction, configuration_version = EXCLUDED.configuration_version, "
            "freshness_window_sec = EXCLUDED.freshness_window_sec, approved_by = EXCLUDED.approved_by, "
            "approved_at = now(), enabled = TRUE, watermark = NULL",
            (source_id, tenant_id, service_id, source_kind, source_ref, source["link_id"], path_scope, direction,
             int(service["configuration_version"]), int(freshness_window_sec), str(actor.get("username") or "")),
        )
        conn.commit()
        stored = _row(conn, "SELECT * FROM wan_service_evidence_sources WHERE tenant_id = ? AND service_id = ? "
                            "AND source_kind = ? AND source_ref = ?", (tenant_id, service_id, source_kind, source_ref))
    finally:
        conn.close()
    return stored or {}


# ── classification ───────────────────────────────────────────────────────────

def _classify(*, measured: bool, success: bool | None, loss: float | None) -> tuple[str, str, str]:
    """(status, sample_quality, reason) for one sample."""
    if not measured or success is None:
        return "unknown", "invalid", "no_measurement"
    if success is False:
        if loss is not None and loss < LOSS_UNHEALTHY_PERCENT:
            return "degraded", "valid", "partial_loss"
        return "unhealthy", "valid", "unreachable"
    if loss is not None and loss >= LOSS_DEGRADED_PERCENT:
        return "degraded", "valid", "packet_loss"
    return "healthy", "valid", ""


def _line_samples(conn, source: dict) -> list[dict]:
    rows = conn.execute(
        "SELECT id, finished_at, scheduled_at, execution_status, success, latency_ms, packet_loss_percent, "
        "rtt_jitter_ms, path_status, executor_id, configuration_version "
        "FROM wan_line_probe_samples WHERE tenant_id = ? AND context_id = ? "
        "AND COALESCE(finished_at, scheduled_at) >= COALESCE(?, '-infinity'::timestamptz) "
        "ORDER BY COALESCE(finished_at, scheduled_at), id LIMIT ?",
        (source["tenant_id"], source["source_ref"], source["watermark"], _BATCH),
    ).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        measured = r["execution_status"] == "completed" and r["path_status"] == "verified"
        loss = float(r["packet_loss_percent"]) if r["packet_loss_percent"] is not None else None
        status, quality, reason = _classify(measured=measured, success=r["success"], loss=loss)
        if r["path_status"] != "verified":
            reason = f"path_{r['path_status']}"
        out.append({
            "key": f"line:{r['id']}",
            "observed_at": r["finished_at"] or r["scheduled_at"],
            "status": status, "quality": quality, "reason": reason,
            "latency_ms": r["latency_ms"] if quality == "valid" else None,
            "loss": loss if quality == "valid" else None,
            "evidence": {"sample_id": r["id"], "executor_id": r["executor_id"], "path_status": r["path_status"],
                         "jitter_ms": float(r["rtt_jitter_ms"]) if r["rtt_jitter_ms"] is not None else None},
        })
    return out


def _nqa_samples(conn, source: dict) -> list[dict]:
    rows = conn.execute(
        "SELECT binding_id, generation, sequence, sampled_at, sample_time_source, outcome, rtt_ms, packet_loss_percent "
        "FROM wan_nqa_samples WHERE binding_id = ? AND sampled_at >= COALESCE(?, '-infinity'::timestamptz) "
        "ORDER BY sampled_at, generation, sequence LIMIT ?",
        (source["source_ref"], source["watermark"], _BATCH),
    ).fetchall()
    out = []
    for r in rows:
        r = dict(r)
        loss = float(r["packet_loss_percent"]) if r["packet_loss_percent"] is not None else None
        success = {"reply": True, "timeout": False}.get(str(r["outcome"]))
        status, quality, reason = _classify(measured=success is not None, success=success, loss=loss)
        out.append({
            "key": f"nqa:{r['binding_id']}:{r['generation']}:{r['sequence']}",
            "observed_at": r["sampled_at"],
            "status": status, "quality": quality, "reason": reason,
            "latency_ms": r["rtt_ms"] if quality == "valid" and success else None,
            "loss": loss if quality == "valid" else None,
            "evidence": {"binding_id": r["binding_id"], "sample_time_source": r["sample_time_source"]},
        })
    return out


# ── projection ───────────────────────────────────────────────────────────────

def project_once() -> dict[str, int]:
    """Project new samples for every enabled, version-current source."""
    stats = {"sources": 0, "skipped_stale_config": 0, "projected": 0}
    conn = get_db_connection()
    try:
        sources = [dict(r) for r in conn.execute(
            "SELECT es.*, s.configuration_version AS service_version FROM wan_service_evidence_sources es "
            "JOIN wan_services s ON s.tenant_id = es.tenant_id AND s.id = es.service_id "
            "WHERE es.enabled ORDER BY es.id"
        ).fetchall()]
    finally:
        conn.close()
    for source in sources:
        stats["sources"] += 1
        if int(source["service_version"]) != int(source["configuration_version"]):
            stats["skipped_stale_config"] += 1
            continue
        stats["projected"] += _project_source(source)
    return stats


def _project_source(source: dict) -> int:
    conn = get_db_connection()
    try:
        locked = _row(conn, "SELECT watermark FROM wan_service_evidence_sources WHERE id = ? AND enabled FOR UPDATE SKIP LOCKED",
                      (source["id"],))
        if locked is None:
            conn.rollback()
            return 0  # another worker owns it, or it was disabled meanwhile
        source = {**source, "watermark": locked["watermark"]}
        samples = _line_samples(conn, source) if source["source_kind"] == "line_probe" else _nqa_samples(conn, source)
        inserted = 0
        for sample in samples:
            cursor = conn.execute(
                "INSERT INTO wan_service_path_evidence (id, tenant_id, service_id, configuration_version, path_scope, "
                "status, reason, sample_quality, freshness_window_sec, source, observed_at, latency_ms, "
                "packet_loss_percent, evidence_json, source_sample_key, evidence_source_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CAST(? AS jsonb), ?, ?) "
                "ON CONFLICT (tenant_id, service_id, source_sample_key) WHERE source_sample_key IS NOT NULL DO NOTHING",
                (f"wse-{uuid.uuid4().hex[:20]}", source["tenant_id"], source["service_id"],
                 int(source["configuration_version"]), source["path_scope"], sample["status"], sample["reason"],
                 sample["quality"], int(source["freshness_window_sec"]), source["source_kind"], sample["observed_at"],
                 sample["latency_ms"], sample["loss"],
                 json.dumps({**sample["evidence"], "direction": source["direction"]}, default=str),
                 sample["key"], source["id"]),
            )
            inserted += int(getattr(cursor, "rowcount", 0) or 0)
        if samples:
            conn.execute("UPDATE wan_service_evidence_sources SET watermark = ? WHERE id = ?",
                         (samples[-1]["observed_at"], source["id"]))
        conn.commit()
        return inserted
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ── read model for the sales page ────────────────────────────────────────────

_STATUS_MAP = {"healthy": "normal", "degraded": "degraded", "unhealthy": "down", "unknown": "unknown"}


def monitoring_status_for(service_ids: list[str]) -> dict[str, dict[str, Any]]:
    """Per service: not_configured / stale / normal / degraded / down / unknown."""
    if not service_ids:
        return {}
    marks = ", ".join("?" for _ in service_ids)
    conn = get_db_connection()
    try:
        configured = {r["service_id"] for r in conn.execute(
            f"SELECT DISTINCT es.service_id FROM wan_service_evidence_sources es "
            f"JOIN wan_services s ON s.tenant_id = es.tenant_id AND s.id = es.service_id "
            f"WHERE es.enabled AND es.configuration_version = s.configuration_version AND es.service_id IN ({marks})",
            tuple(service_ids)).fetchall()}
        latest = {r["service_id"]: dict(r) for r in conn.execute(
            f"SELECT DISTINCT ON (e.service_id) e.service_id, e.status, e.observed_at, e.latency_ms, "
            f"e.packet_loss_percent, e.path_scope, "
            f"(e.observed_at < now() - make_interval(secs => e.freshness_window_sec)) AS stale "
            f"FROM wan_service_path_evidence e JOIN wan_services s ON s.tenant_id = e.tenant_id AND s.id = e.service_id "
            f"WHERE e.configuration_version = s.configuration_version AND e.service_id IN ({marks}) "
            f"ORDER BY e.service_id, e.observed_at DESC", tuple(service_ids)).fetchall()}
    finally:
        conn.close()
    out: dict[str, dict[str, Any]] = {}
    for service_id in service_ids:
        if service_id not in configured:
            out[service_id] = {"monitoring_status": "not_configured"}
            continue
        row = latest.get(service_id)
        if not row:
            out[service_id] = {"monitoring_status": "unknown"}
        elif row["stale"]:
            out[service_id] = {"monitoring_status": "stale", "last_sample_at": row["observed_at"]}
        else:
            out[service_id] = {
                "monitoring_status": _STATUS_MAP.get(row["status"], "unknown"),
                "last_sample_at": row["observed_at"],
                "latest_rtt_ms": float(row["latency_ms"]) if row["latency_ms"] is not None else None,
                "latest_loss_percent": float(row["packet_loss_percent"]) if row["packet_loss_percent"] is not None else None,
                "path_scope": row["path_scope"],
            }
    return out


def quality_history(tenant_id: str, service_id: str, *, hours: int) -> list[dict]:
    conn = get_db_connection()
    try:
        rows = conn.execute(
            "SELECT e.observed_at, e.path_scope, e.status, e.sample_quality, e.latency_ms, e.packet_loss_percent "
            "FROM wan_service_path_evidence e JOIN wan_services s ON s.tenant_id = e.tenant_id AND s.id = e.service_id "
            "WHERE e.tenant_id = ? AND e.service_id = ? AND e.configuration_version = s.configuration_version "
            "AND e.observed_at >= now() - make_interval(hours => ?) ORDER BY e.observed_at LIMIT 2000",
            (tenant_id, service_id, int(hours)),
        ).fetchall()
    finally:
        conn.close()
    return [
        {"observed_at": r["observed_at"], "path_scope": r["path_scope"], "status": r["status"],
         "valid": r["sample_quality"] == "valid",
         "rtt_ms": float(r["latency_ms"]) if r["latency_ms"] is not None else None,
         "loss_percent": float(r["packet_loss_percent"]) if r["packet_loss_percent"] is not None else None}
        for r in rows
    ]
