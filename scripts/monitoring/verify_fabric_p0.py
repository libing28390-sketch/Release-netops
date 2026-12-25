"""Run the scoped Fabric suite with a disposable local PostgreSQL source."""
from __future__ import annotations
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from dotenv import dotenv_values
import psycopg2
ROOT = Path(__file__).resolve().parents[2]
# Note: 8 legacy targets (9 entries) were deleted without rename in consolidation
# commit c1c76f75f (test_snmp_transport.py, test_monitoring_v1_compiler.py,
# test_snmp_observability_metrics.py, test_snmp_walk_completeness_contract.py,
# test_snmp_lldp_bulk_transport.py, test_snmp_collection_policy_service.py,
# test_snmp_walk_budget_contract.py, test_snmp_phase2_parity.py).
# Replaced below with surviving suites that cover overlapping contracts.
TARGETS = (
    "backend/tests/snmp/test_review_p0_batch1.py",
    "backend/tests/snmp/test_review_p0_batch2.py",
    "backend/tests/snmp/test_review_p1_batch_a.py",
    "backend/tests/snmp/test_review_p1_batch_d.py",
    "backend/tests/snmp/test_review_p2_batch_f.py",
    "backend/tests/monitoring/test_monitoring_collectors_p0.py",
    "backend/tests/monitoring/test_monitoring_latency_fixes.py",
    "backend/tests/monitoring/test_snmp_hardware_poller_service.py",
    "backend/tests/snmp/test_snmp_hardware_inventory.py",
    "backend/tests/snmp/test_snmp_hardware_sample_batch.py",
    "backend/tests/monitoring/test_background_monitor_snmp_alerts.py",
    "backend/tests/database/test_scheduler_lock_leases.py",
    "backend/tests/snmp/test_monitoring_fabric_p0.py",
    "backend/tests/snmp/test_snmp_large_interface_scale.py",
    "backend/tests/snmp/test_snmp_metric_semantics.py",
    "backend/tests/monitoring/test_telemetry_orchestrator_execution.py",
    "backend/tests/monitoring/test_wan_line_probe_service.py",
)

def validate_targets(targets: list[str]) -> None:
    missing: list[str] = []
    for entry in targets:
        rel_path, _, node_id = entry.partition("::")
        path = ROOT / rel_path
        if not path.is_file():
            missing.append(entry)
            continue
        if node_id:
            func_name = node_id.split("[", 1)[0]
            content = path.read_text(encoding="utf-8", errors="replace")
            if f"def {func_name}" not in content:
                missing.append(entry)
    if missing:
        raise SystemExit("Missing verify_fabric_p0 targets:\n" + "\n".join(f"  - {m}" for m in missing))

def test_databases(admin_url: str) -> set[str]:
    connection = psycopg2.connect(admin_url)
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT datname FROM pg_database WHERE starts_with(datname, 'nexora_pytest_')")
            return {row[0] for row in cursor}
    finally:
        connection.close()

def run_checks(command, env, summary):
    if not summary:
        return subprocess.run(command, cwd=ROOT, env=env, check=False).returncode
    directory = ROOT / ".tmp"
    directory.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, prefix="fabric-", suffix=".log", delete=False) as output:
        log = Path(output.name)
        result = subprocess.run(command, cwd=ROOT, env=env, stdout=output, stderr=subprocess.STDOUT)
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    print(f"Exit {result.returncode} | {log}")
    for line in reversed(lines):
        if line.startswith("=") and " in " in line and line.endswith("="):
            print(line.strip("= "))
            break
    if result.returncode:
        failures = [line for line in lines if line.startswith(("FAILED ", "ERROR "))]
        print("\n".join(failures[:10] or lines[-10:]))
    return result.returncode

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    suite = parser.add_mutually_exclusive_group()
    suite.add_argument("--p1", action="store_true", help="Include native scheduler and handoff tests")
    suite.add_argument("--p15", action="store_true", help="Only run the pinned Windows Exporter loopback PoC")
    parser.add_argument("--summary", action="store_true", help="Keep verbose output in .tmp and print a short report")
    args = parser.parse_args()
    targets = list(TARGETS)
    if args.p1:
        targets.insert(0, "backend/tests/snmp/test_monitoring_fabric_p1.py")
    if args.p15:
        binary = ROOT / ".tmp/p15/snmp_exporter-0.26.0.windows-amd64/snmp_exporter.exe"
        if os.name != "nt" or not binary.is_file():
            parser.error(f"Requires the Windows v0.26.0 fixture at {binary}")
        targets = ["backend/tests/snmp/test_monitoring_fabric_p15.py"]
    validate_targets(targets)
    npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
    if not npm:
        raise RuntimeError("npm is required")
    url = os.getenv("DATABASE_URL") or dotenv_values(ROOT / ".env").get("DATABASE_URL")
    parsed = urlsplit(url or "")
    if parsed.scheme not in {"postgres", "postgresql"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("A local PostgreSQL connection is required")
    admin = parsed._replace(path="/postgres", query="", fragment="").geturl()
    before = test_databases(admin)
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
    from backend.tests.pg_test_utils import create_test_database, drop_test_database
    target = create_test_database(admin, purpose="fabric_p0")
    try:
        env = dict(os.environ, DATABASE_URL=target.url, RUN_SCHEDULER="0",  PYTHONUTF8="1", NEXORA_PYTHON=sys.executable,  PYTEST_ADDOPTS="--tb=short -vv")
        return run_checks([npm, "run", "verify", "--", "--backend", *targets], env, args.summary)
    finally:
        drop_test_database(target)
        added = test_databases(admin) - before
        if added:
            raise RuntimeError(f"New test databases remain; verify ownership before cleanup: {sorted(added)}")
        print("No new test databases remain.")
if __name__ == "__main__":
    raise SystemExit(main())
