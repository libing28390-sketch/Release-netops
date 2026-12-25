"""Local JSON checkpoint store for safe resume after interruption."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence
import uuid

_SUCCEEDED_ACTIONS = frozenset({"create", "created", "update", "updated", "unchanged", "skip", "skipped"})


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def make_batch_key(resource_type: str, external_ids: Sequence[str], *, dry_run: bool) -> str:
    """Compute a deterministic key for a batch slice so retries reuse the same Idempotency-Key."""
    material = json.dumps(
        {
            "resource_type": resource_type,
            "dry_run": bool(dry_run),
            "external_ids": [str(eid) for eid in external_ids],
        },
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(material).hexdigest()[:20]
    mode = "dry" if dry_run else "apply"
    return f"{resource_type}:{mode}:{digest}"


class CheckpointStore:
    """Persists (batch_id, external_id, idempotency_key) tuples atomically to local JSON."""

    def __init__(self, path: str | Path, *, source: str = "migration") -> None:
        self.path = Path(path)
        self.source = source
        self.data: dict[str, Any] = {
            "version": 1,
            "source": source,
            "updated_at": _utc_now_iso(),
            "batches": {},
            "items": {},
        }
        if self.path.exists():
            self.load()

    def load(self) -> None:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"Invalid checkpoint file: {self.path}")
        self.data = {
            "version": int(raw.get("version") or 1),
            "source": str(raw.get("source") or self.source),
            "updated_at": str(raw.get("updated_at") or _utc_now_iso()),
            "batches": dict(raw.get("batches") or {}),
            "items": dict(raw.get("items") or {}),
        }

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.data["updated_at"] = _utc_now_iso()
        tmp_path = self.path.with_name(f".{self.path.name}.{uuid.uuid4().hex[:8]}.tmp")
        tmp_path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp_path, self.path)

    def _item_key(self, resource_type: str, external_id: str) -> str:
        return f"{resource_type}:{external_id}"

    def prepare_batch(
        self,
        *,
        resource_type: str,
        external_ids: Sequence[str],
        dry_run: bool,
    ) -> dict[str, Any]:
        """Get or create a batch record with a stable UUIDv4 Idempotency-Key persisted before HTTP submit."""
        batch_key = make_batch_key(resource_type, external_ids, dry_run=dry_run)
        existing = self.data["batches"].get(batch_key)
        if existing is not None:
            return dict(existing)

        record = {
            "batch_key": batch_key,
            "resource_type": resource_type,
            "dry_run": bool(dry_run),
            "idempotency_key": str(uuid.uuid4()),
            "batch_id": None,
            "external_ids": [str(eid) for eid in external_ids],
            "status": "prepared",
            "attempt": 0,
            "created_at": _utc_now_iso(),
            "updated_at": _utc_now_iso(),
        }
        self.data["batches"][batch_key] = record
        self.save()
        return dict(record)

    def record_batch_submitted(
        self,
        *,
        batch_key: str,
        batch_id: str,
        attempt: int = 1,
        status: str = "queued",
    ) -> None:
        record = self.data["batches"].get(batch_key)
        if record is None:
            raise KeyError(f"Unknown checkpoint batch_key: {batch_key}")
        record["batch_id"] = batch_id
        record["attempt"] = int(attempt)
        record["status"] = status
        record["updated_at"] = _utc_now_iso()
        self.save()

    def record_batch_completed(
        self,
        *,
        batch_key: str,
        batch_id: str,
        status: str,
        attempt: int,
        items: Sequence[Mapping[str, Any]] = (),
    ) -> None:
        record = self.data["batches"].get(batch_key)
        if record is None:
            raise KeyError(f"Unknown checkpoint batch_key: {batch_key}")
        record["batch_id"] = batch_id
        record["status"] = status
        record["attempt"] = int(attempt)
        record["updated_at"] = _utc_now_iso()

        resource_type = str(record["resource_type"])
        idempotency_key = str(record["idempotency_key"])
        dry_run = bool(record.get("dry_run", False))

        if not dry_run:
            now_iso = _utc_now_iso()
            for item in items:
                ext_id = str(item.get("external_id") or "")
                if not ext_id:
                    continue
                action = str(item.get("action") or "")
                stage_inv = str(item.get("stage_inventory") or "")
                succeeded = action in _SUCCEEDED_ACTIONS and stage_inv != "failed"
                self.data["items"][self._item_key(resource_type, ext_id)] = {
                    "resource_type": resource_type,
                    "external_id": ext_id,
                    "batch_id": batch_id,
                    "idempotency_key": idempotency_key,
                    "action": action,
                    "succeeded": succeeded,
                    "resource_public_id": item.get("resource_public_id") or item.get("asset_id"),
                    "updated_at": now_iso,
                }
        self.save()

    def is_item_succeeded(self, resource_type: str, external_id: str) -> bool:
        entry = self.data["items"].get(self._item_key(resource_type, external_id))
        return bool(entry and entry.get("succeeded"))

    def filter_pending_items(
        self,
        resource_type: str,
        items: Sequence[Mapping[str, Any]],
        *,
        dry_run: bool,
    ) -> list[dict[str, Any]]:
        """Skip items already succeeded in a prior apply run (dry_run never skips)."""
        if dry_run:
            return [dict(item) for item in items]
        pending: list[dict[str, Any]] = []
        for item in items:
            ext_id = str(item.get("external_id") or "")
            if ext_id and self.is_item_succeeded(resource_type, ext_id):
                continue
            pending.append(dict(item))
        return pending
