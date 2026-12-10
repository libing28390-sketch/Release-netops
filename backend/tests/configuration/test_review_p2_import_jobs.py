"""Review #28: persisted asset-import background job status and progress API."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import BackgroundTasks, HTTPException

from api import assets
from database import get_db_connection
from services import asset_import_job_service as jobs
from services import rack_scope_service


def _network_asset(tag: str, ip: str) -> assets.AssetImportCreate:
    return assets.AssetImportCreate(
        asset_type="network_device",
        hostname=tag.lower(),
        asset_tag=tag,
        management_ip=ip,
        vendor="Huawei",
        model="S6730",
        platform="huawei_vrp",
    )


def _job_row(batch_id: str) -> dict | None:
    return jobs.get_job(batch_id)


def _is_iso(value) -> bool:
    assert isinstance(value, str)
    datetime.fromisoformat(value)
    return True


@pytest.fixture()
def mocked_enrichment(monkeypatch):
    """Replace every network-facing enrichment step with deterministic fakes."""
    from services import collector_sync_service, librenms_enrollment_service
    from services import snmp_import_identification_service as identity_service

    calls: dict[str, list] = {"enroll": [], "identify": []}

    async def fake_enroll(device_id, actor=None):
        calls["enroll"].append(device_id)
        return {"status": "local_snmp", "message": "fixture", "profile_applied": False}

    async def fake_identify(item, *_args, **_kwargs):
        calls["identify"].append(item.get("device_id"))
        return {
            **{key: item.get(key) for key in ("device_id", "row", "asset_tag", "hostname", "ip")},
            "status": "identified",
            "message": "fixture identity",
            "detected_vendor": "Huawei",
            "detected_platform": "huawei_vrp",
            "detected_model": "S6730",
            "hostname_sync": {"status": "synced", "hostname": "edge-renamed", "error": ""},
        }

    monkeypatch.setattr(librenms_enrollment_service, "enroll_imported_network_device", fake_enroll)
    monkeypatch.setattr(identity_service, "identify_imported_device", fake_identify)
    monkeypatch.setattr(assets, "_sync_enriched_asset_rack_device", lambda *_a, **_k: {"status": "skipped"})
    monkeypatch.setattr(assets, "_trigger_asset_monitoring_sync", lambda *_a, **_k: None)
    monkeypatch.setattr(collector_sync_service, "trigger_async_monitoring_sync", lambda *_a, **_k: None)
    return calls


def _run_background(background_tasks: BackgroundTasks) -> None:
    for task in background_tasks.tasks:
        task.func(*task.args, **task.kwargs)


def test_import_job_route_is_registered_before_asset_detail_route():
    paths = [getattr(route, "path", "") for route in assets.router.routes]
    assert "/assets/import-jobs/{batch_id}" in paths
    assert paths.index("/assets/import-jobs/{batch_id}") < paths.index("/assets/{asset_id}")


def test_create_job_and_get_endpoint_returns_pending_contract(isolated_db, make_user):
    actor = make_user("import-job-viewer", role="Administrator", tenant_id="tenant-default")
    assert jobs.create_job("job-contract-1", tenant_id="tenant-default", created_by="someone")

    payload = assets.get_asset_import_job("job-contract-1", _user=actor)

    assert set(payload) == {
        "batch_id", "status", "total", "processed", "succeeded", "failed",
        "summary", "error", "created_at", "updated_at", "finished_at",
    }
    assert payload["batch_id"] == "job-contract-1"
    assert payload["status"] == "pending"
    assert (payload["total"], payload["processed"], payload["succeeded"], payload["failed"]) == (0, 0, 0, 0)
    assert payload["summary"] == {}
    assert payload["error"] is None
    assert _is_iso(payload["created_at"]) and _is_iso(payload["updated_at"])
    assert payload["finished_at"] is None


def test_get_endpoint_returns_404_for_unknown_and_out_of_scope_jobs(isolated_db, make_user, monkeypatch):
    actor = make_user("import-job-scoped", role="Operator", tenant_id="tenant-default")
    with pytest.raises(HTTPException) as missing:
        assets.get_asset_import_job("job-does-not-exist", _user=actor)
    assert missing.value.status_code == 404

    assert jobs.create_job("job-other-tenant", tenant_id="tenant-other", created_by="other")
    monkeypatch.setattr(
        rack_scope_service,
        "allowed_resource_scope",
        lambda *_a, **_k: rack_scope_service.RackScope(tenant_id="tenant-default"),
    )
    with pytest.raises(HTTPException) as foreign:
        assets.get_asset_import_job("job-other-tenant", _user=actor)
    assert foreign.value.status_code == 404

    # Site-restricted callers only see the jobs they started themselves.
    assert jobs.create_job("job-own", tenant_id="tenant-default", created_by=actor["username"])
    assert jobs.create_job("job-foreign-owner", tenant_id="tenant-default", created_by="someone-else")
    monkeypatch.setattr(
        rack_scope_service,
        "allowed_resource_scope",
        lambda *_a, **_k: rack_scope_service.RackScope(tenant_id="tenant-default", site_ids=("site-x",)),
    )
    assert assets.get_asset_import_job("job-own", _user=actor)["batch_id"] == "job-own"
    with pytest.raises(HTTPException) as not_owner:
        assets.get_asset_import_job("job-foreign-owner", _user=actor)
    assert not_owner.value.status_code == 404


def test_progress_tracker_moves_job_from_pending_to_running_to_completed(isolated_db):
    assert jobs.create_job("job-flow", tenant_id="tenant-default")
    progress = jobs.ImportJobProgress("job-flow", flush_interval=0)
    progress.expect("dev-a", "enrollment")
    progress.expect("dev-a", "identification")
    progress.expect("dev-b", "identification")
    progress.start()

    row = _job_row("job-flow")
    assert row["status"] == "running"
    assert row["total"] == 2
    assert row["processed"] == 0

    progress.record("dev-b", "identification", False)
    progress.record("dev-a", "enrollment", True)
    row = _job_row("job-flow")
    assert (row["processed"], row["succeeded"], row["failed"]) == (1, 0, 1)
    assert row["status"] == "running"

    progress.record("dev-a", "identification", True)
    progress.finish({"hostname_backfilled": 1})
    payload = jobs.serialize_job(_job_row("job-flow"))
    assert payload["status"] == "completed"
    assert (payload["total"], payload["processed"], payload["succeeded"], payload["failed"]) == (2, 2, 1, 1)
    assert payload["summary"] == {"hostname_backfilled": 1}
    assert payload["error"] is None
    assert _is_iso(payload["finished_at"])


def test_progress_tracker_writes_after_every_finished_device(isolated_db):
    assert jobs.create_job("job-per-device", tenant_id="tenant-default", total=4)
    assert _job_row("job-per-device")["total"] == 4
    progress = jobs.ImportJobProgress("job-per-device")  # default flush interval
    for index in range(4):
        progress.expect(f"dev-{index}", "identification")
    progress.start()

    observed = []
    for index in range(4):
        progress.record(f"dev-{index}", "identification", index != 2)
        row = _job_row("job-per-device")
        observed.append((row["processed"], row["succeeded"], row["failed"]))
    assert observed == [(1, 1, 0), (2, 2, 0), (3, 2, 1), (4, 3, 1)]
    progress.finish({})
    row = _job_row("job-per-device")
    assert row["status"] == "completed"
    assert row["processed"] == row["total"] == 4


def test_progress_tracker_coalesces_writes_for_large_batches(monkeypatch):
    writes: list[int] = []
    monkeypatch.setattr(jobs, "mark_running", lambda *_a, **_k: True)
    monkeypatch.setattr(jobs, "update_progress", lambda _b, **kw: writes.append(kw["processed"]) or True)
    progress = jobs.ImportJobProgress("job-large", flush_interval=3600)
    for index in range(120):
        progress.expect(f"dev-{index}", "identification")
    progress.start()
    for index in range(120):
        progress.record(f"dev-{index}", "identification", True)
    # 120 devices -> one write every 2 finished devices; strictly increasing.
    assert writes == list(range(2, 121, 2))


def test_progress_tracker_failure_writes_failed_status_and_error(isolated_db):
    assert jobs.create_job("job-fail", tenant_id="tenant-default")
    progress = jobs.ImportJobProgress("job-fail")
    progress.expect("dev-a", "identification")
    progress.start()
    progress.fail(RuntimeError("enrichment exploded"))

    payload = jobs.serialize_job(_job_row("job-fail"))
    assert payload["status"] == "failed"
    assert payload["error"] == "RuntimeError: enrichment exploded"
    assert _is_iso(payload["finished_at"])


def test_job_write_failures_are_swallowed(monkeypatch):
    def broken(*_a, **_k):
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(jobs, "_execute", broken)
    assert jobs.create_job("job-broken", tenant_id="tenant-default") is False
    assert jobs.mark_running("job-broken", total=1) is False
    assert jobs.update_progress("job-broken", processed=1, succeeded=1, failed=0) is False
    assert jobs.complete_job("job-broken", processed=1, succeeded=1, failed=0, summary={}) is False
    assert jobs.fail_job("job-broken", RuntimeError("x")) is False
    assert jobs.mark_interrupted_jobs() == 0
    progress = jobs.ImportJobProgress("job-broken", flush_interval=0)
    progress.expect("dev", "identification")
    progress.start()
    progress.record("dev", "identification", True)
    progress.finish({})


def test_batch_import_creates_pending_job_and_background_task_completes_it(
    isolated_db, make_user, mocked_enrichment, monkeypatch,
):
    actor = make_user("import-job-operator", role="Administrator", tenant_id="tenant-default")
    progress_writes: list[dict] = []
    original_update_progress = jobs.update_progress

    def spy_update_progress(batch_id, **kwargs):
        written = original_update_progress(batch_id, **kwargs)
        row = jobs.get_job(batch_id)
        progress_writes.append({key: row[key] for key in ("status", "total", "processed", "succeeded", "failed")})
        return written

    monkeypatch.setattr(jobs, "update_progress", spy_update_progress)
    background_tasks = BackgroundTasks()
    result = assets.import_assets(
        [
            _network_asset("JOB-IMPORT-1", "192.0.2.150"),
            _network_asset("JOB-IMPORT-2", "192.0.2.151"),
            _network_asset("JOB-IMPORT-3", "192.0.2.158"),
        ],
        background_tasks=background_tasks,
        _user=actor,
    )

    assert result["created"] == 3
    assert result["enrichment_pending"] is True
    assert isinstance(result["batch_id"], str) and result["batch_id"]
    assert result["import_job"] == {"batch_id": result["batch_id"], "status": "pending"}
    # Existing response fields are unchanged.
    assert result["snmp_identification"]["pending"] == 3
    assert len(background_tasks.tasks) == 1

    row = _job_row(result["batch_id"])
    assert row["status"] == "pending"
    # total is the number of devices awaiting identification right at import time.
    assert row["total"] == 3
    assert row["processed"] == 0
    assert row["tenant_id"] == "tenant-default"
    assert row["created_by"] == actor["username"]

    _run_background(background_tasks)

    # Progress was persisted while running (once per finished device), not only at the end.
    assert [write["processed"] for write in progress_writes] == [1, 2, 3]
    assert all(write["status"] == "running" and write["total"] == 3 for write in progress_writes)
    assert [write["succeeded"] for write in progress_writes] == [1, 2, 3]

    payload = assets.get_asset_import_job(result["batch_id"], _user=actor)
    assert payload["status"] == "completed"
    assert payload["total"] == 3
    assert payload["processed"] == payload["total"]
    assert payload["succeeded"] == 3
    assert payload["failed"] == 0
    summary = payload["summary"]
    assert summary["snmp_identification"]["identified"] == 3
    assert summary["hostname_backfilled"] == 3
    assert summary["devices"] == {"total": 3, "processed": 3, "succeeded": 3, "failed": 0}
    assert {item["detected_vendor"] for item in summary["identified_devices"]} == {"Huawei"}
    assert payload["error"] is None
    assert _is_iso(payload["finished_at"])


def test_detailed_import_keeps_batch_id_equal_to_job_id(isolated_db, make_user, mocked_enrichment):
    actor = make_user("import-job-detailed", role="Administrator", tenant_id="tenant-default")
    background_tasks = BackgroundTasks()
    result = assets.import_assets(
        [_network_asset("JOB-DETAILED-1", "192.0.2.152")],
        detailed=True,
        background_tasks=background_tasks,
        _user=actor,
    )
    assert result["import_job"]["batch_id"] == result["batch_id"]
    assert _job_row(result["batch_id"])["status"] == "pending"


def test_background_exception_marks_job_failed_without_affecting_import(
    isolated_db, make_user, mocked_enrichment, monkeypatch,
):
    actor = make_user("import-job-crash", role="Administrator", tenant_id="tenant-default")

    def crash(*_a, **_k):
        raise RuntimeError("rack sync crashed")

    monkeypatch.setattr(assets, "_sync_enriched_asset_rack_device", crash)
    background_tasks = BackgroundTasks()
    result = assets.import_assets(
        [_network_asset("JOB-CRASH-1", "192.0.2.153")],
        background_tasks=background_tasks,
        _user=actor,
    )
    assert result["created"] == 1
    _run_background(background_tasks)  # must not raise

    payload = assets.get_asset_import_job(result["batch_id"], _user=actor)
    assert payload["status"] == "failed"
    assert "rack sync crashed" in payload["error"]
    with get_db_connection() as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM physical_assets WHERE asset_tag = ?", ("JOB-CRASH-1",)
        ).fetchone()[0] == 1


def test_import_still_succeeds_when_job_cannot_be_created(isolated_db, make_user, mocked_enrichment, monkeypatch):
    actor = make_user("import-job-nodb", role="Administrator", tenant_id="tenant-default")
    monkeypatch.setattr(jobs, "create_job", lambda *_a, **_k: False)
    background_tasks = BackgroundTasks()
    result = assets.import_assets(
        [_network_asset("JOB-NODB-1", "192.0.2.154")],
        background_tasks=background_tasks,
        _user=actor,
    )
    assert result["created"] == 1
    assert result["enrichment_pending"] is True
    assert result["batch_id"] is None
    assert result["import_job"] is None
    _run_background(background_tasks)
    assert mocked_enrichment["identify"]


def test_import_without_background_work_returns_null_job_fields(isolated_db):
    result = assets.import_assets([
        assets.AssetImportCreate(
            asset_type="server",
            hostname="job-server-sync",
            asset_tag="JOB-SERVER-SYNC",
            management_ip="192.0.2.155",
        )
    ])
    assert result["created"] == 1
    assert result["batch_id"] is None
    assert result["import_job"] is None
    assert "enrichment_pending" not in result


def test_create_asset_queues_tracked_job(isolated_db, make_user, mocked_enrichment):
    actor = make_user("create-job-operator", role="Administrator", tenant_id="tenant-default")
    background_tasks = BackgroundTasks()
    result = assets.create_asset(
        assets.AssetCreate(
            asset_type="network_device",
            asset_tag="JOB-CREATE-1",
            hostname="job-create-1",
            management_ip="192.0.2.156",
            vendor="Huawei",
            platform="huawei_vrp",
        ),
        background_tasks=background_tasks,
        _user=actor,
    )
    assert result["enrichment_pending"] is True
    assert result["import_job"] == {"batch_id": result["batch_id"], "status": "pending"}
    assert _job_row(result["batch_id"])["status"] == "pending"
    assert _job_row(result["batch_id"])["total"] == 1

    _run_background(background_tasks)
    payload = assets.get_asset_import_job(result["batch_id"], _user=actor)
    assert payload["status"] == "completed"
    assert (payload["total"], payload["processed"], payload["succeeded"], payload["failed"]) == (1, 1, 1, 0)
    assert payload["summary"]["librenms_enrollment"]["local_snmp"] == 1
    assert payload["summary"]["hostname_backfilled"] == 1


def test_create_asset_without_background_tasks_returns_null_job_fields(isolated_db):
    result = assets.create_asset(
        assets.AssetCreate(
            asset_type="server",
            asset_tag="JOB-CREATE-SERVER",
            hostname="job-create-server",
            management_ip="192.0.2.157",
        ),
    )
    assert result["enrichment_pending"] is False
    assert result["batch_id"] is None
    assert result["import_job"] is None


def test_startup_marks_stale_pending_and_running_jobs_interrupted(isolated_db):
    for batch_id in ("job-stale-pending", "job-stale-running", "job-done"):
        assert jobs.create_job(batch_id, tenant_id="tenant-default")
    assert jobs.mark_running("job-stale-running", total=3)
    assert jobs.complete_job("job-done", processed=0, succeeded=0, failed=0, summary={})

    # Jobs touched after the cutoff (e.g. by a sibling worker) are kept.
    assert jobs.mark_interrupted_jobs(before=datetime.now(timezone.utc) - timedelta(hours=1)) == 0
    assert jobs.mark_interrupted_jobs(before=datetime.now(timezone.utc) + timedelta(seconds=5)) == 2

    assert _job_row("job-stale-pending")["status"] == "interrupted"
    assert _job_row("job-stale-running")["status"] == "interrupted"
    assert _job_row("job-stale-running")["finished_at"] is not None
    assert _job_row("job-stale-running")["error"]
    assert _job_row("job-done")["status"] == "completed"


def test_application_lifespan_runs_interrupted_job_recovery():
    source = (Path(__file__).resolve().parents[2] / "main.py").read_text(encoding="utf-8")
    lifespan = source[source.index("async def lifespan"):]
    lifespan = lifespan[: lifespan.index("yield")]
    assert "mark_interrupted_jobs()" in lifespan
    # Recovery must not sit behind the pytest/test-environment guard.
    guard = 'if os.environ.get("ENVIRONMENT") != "test"'
    recovery_at = lifespan.index("mark_interrupted_jobs()")
    assert guard not in lifespan[max(0, recovery_at - 400):recovery_at]
