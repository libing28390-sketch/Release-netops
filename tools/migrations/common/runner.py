"""Shared checkpoint-aware batch submission and polling runner."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .checkpoint import CheckpointStore
from .client import MAX_BATCH_ITEMS, NexoraOpenAPIClient, chunk_items
from .reporting import MigrationReport


def execute_batches(
    *,
    client: NexoraOpenAPIClient,
    resource_type: str,
    items: Sequence[Mapping[str, Any]],
    dry_run: bool,
    on_conflict: str = "update",
    enrollment_mode: str = "inventory_only",
    auto_create_tags: bool = False,
    batch_size: int = MAX_BATCH_ITEMS,
    poll_interval: float = 1.0,
    poll_timeout: float = 300.0,
    checkpoint: CheckpointStore | None = None,
    report: MigrationReport | None = None,
) -> list[dict[str, Any]]:
    """Submit items in chunks, wait for each batch to finish, update checkpoint & report."""
    pending = (
        checkpoint.filter_pending_items(resource_type, items, dry_run=dry_run)
        if checkpoint is not None
        else [dict(i) for i in items]
    )
    if not pending:
        return []

    chunks = chunk_items(pending, batch_size=batch_size)
    completed_jobs: list[dict[str, Any]] = []

    for batch in chunks:
        ext_ids = [str(item.get("external_id") or "") for item in batch]
        batch_key: str | None = None
        idem_key: str | None = None

        if checkpoint is not None:
            prepared = checkpoint.prepare_batch(
                resource_type=resource_type,
                external_ids=ext_ids,
                dry_run=dry_run,
            )
            batch_key = str(prepared["batch_key"])
            idem_key = str(prepared["idempotency_key"])

        if resource_type == "site":
            accepted = client.batch_upsert_sites(
                batch,
                dry_run=dry_run,
                on_conflict=on_conflict,
                idempotency_key=idem_key,
            )
        elif resource_type == "rack":
            accepted = client.batch_upsert_racks(
                batch,
                dry_run=dry_run,
                on_conflict=on_conflict,
                idempotency_key=idem_key,
            )
        elif resource_type == "tag":
            accepted = client.batch_upsert_tags(
                batch,
                dry_run=dry_run,
                on_conflict=on_conflict,
                idempotency_key=idem_key,
            )
        elif resource_type == "asset":
            accepted = client.batch_upsert_assets(
                batch,
                dry_run=dry_run,
                on_conflict=on_conflict,
                enrollment_mode=enrollment_mode,
                auto_create_tags=auto_create_tags,
                idempotency_key=idem_key,
            )
        else:
            raise ValueError(f"Unsupported resource_type: {resource_type!r}")

        batch_id = str(accepted["batch_id"])
        if checkpoint is not None and batch_key is not None:
            checkpoint.record_batch_submitted(
                batch_key=batch_key,
                batch_id=batch_id,
                attempt=int(accepted.get("attempt") or 1),
                status=str(accepted.get("status") or "queued"),
            )

        job_detail = client.wait_for_import_job(
            batch_id,
            poll_interval=poll_interval,
            timeout=poll_timeout,
            initial_delay=accepted.get("_retry_after"),
        )
        job_items = list(client.iter_import_job_items(batch_id))

        if checkpoint is not None and batch_key is not None:
            checkpoint.record_batch_completed(
                batch_key=batch_key,
                batch_id=batch_id,
                status=str(job_detail.get("status") or ""),
                attempt=int(job_detail.get("attempt") or 1),
                items=job_items,
            )
        if report is not None:
            report.add_batch_result(
                resource_type=resource_type,
                job_detail=job_detail,
                items=job_items,
            )
        completed_jobs.append(job_detail)

    return completed_jobs
