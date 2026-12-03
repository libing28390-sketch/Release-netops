"""Keep monitoring retention and disk safeguards aligned across deploy inputs."""

import re
import subprocess
from pathlib import Path

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[3]
COMPOSE = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
SUPERVISOR = ROOT / "monitoring/victoriametrics/supervisor.sh"


def example_values():
    return {
        key.strip(): value.strip()
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#") and "=" in line
        for key, value in [line.split("=", 1)]
    }


@pytest.mark.parametrize(
    "service,flag,variable,expected",
    [
        ("victoriametrics", "retentionPeriod", "VM_RETENTION_PERIOD", "30d"),
        (
            "victoriametrics",
            "storage.minFreeDiskSpaceBytes",
            "VM_MIN_FREE_DISK_SPACE_BYTES",
            str(10 * 1024**3),
        ),
        ("vmagent", "remoteWrite.maxDiskUsagePerURL", "VMAGENT_MAX_DISK_USAGE", "4GB"),
    ],
)
def test_compose_defaults_match_example_disk_safeguards(service, flag, variable, expected):
    if variable == "VM_MIN_FREE_DISK_SPACE_BYTES":
        environment = COMPOSE["services"][service]["environment"]
        assert f"{variable}=${{{variable}:-{expected}}}" in environment
        supervisor = (ROOT / "monitoring/victoriametrics/supervisor.sh").read_text(encoding="utf-8")
        assert f'"-storage.minFreeDiskSpaceBytes=$launch_threshold"' in supervisor
        assert example_values()[variable] == expected
        return

    commands = COMPOSE["services"][service]["command"]
    entries = [entry for entry in commands if entry.startswith(f"-{flag}=")]
    assert entries == [f"-{flag}=${{{variable}:-{expected}}}"]
    assert example_values()[variable] == expected


def test_storage_safeguards_remain_environment_overridable():
    overrides = {
        "VM_RETENTION_PERIOD": "45d",
        "VM_MIN_FREE_DISK_SPACE_BYTES": str(20 * 1024**3),
        "VMAGENT_MAX_DISK_USAGE": "2GB",
    }
    commands = COMPOSE["services"]["victoriametrics"]["command"] + COMPOSE["services"]["vmagent"]["command"]
    expanded = [
        re.sub(r"\$\{(\w+):-([^}]+)\}", lambda match: overrides.get(match[1], match[2]), entry)
        for entry in commands
    ]
    assert "-retentionPeriod=45d" in expanded
    vm_environment = COMPOSE["services"]["victoriametrics"]["environment"]
    threshold_entry = next(item for item in vm_environment if item.startswith("VM_MIN_FREE_DISK_SPACE_BYTES="))
    expanded_threshold = re.sub(
        r"\$\{(\w+):-([^}]+)\}",
        lambda match: overrides.get(match[1], match[2]),
        threshold_entry,
    )
    assert expanded_threshold == f"VM_MIN_FREE_DISK_SPACE_BYTES={20 * 1024**3}"
    assert "-remoteWrite.maxDiskUsagePerURL=2GB" in expanded


def test_storage_safeguards_preserve_existing_persistent_volumes():
    assert "nexora-vmdata:/storage" in COMPOSE["services"]["victoriametrics"]["volumes"]
    assert "nexora-vmagent-queue:/var/lib/vmagent" in COMPOSE["services"]["vmagent"]["volumes"]
    assert COMPOSE["services"]["victoriametrics"]["image"].endswith(":v1.103.0")
    assert COMPOSE["services"]["vmagent"]["image"].endswith(":v1.103.0")


def run_supervisor_script(script, argument):
    git_shell = Path(r"C:\Program Files\Git\bin\bash.exe")
    shell = str(git_shell) if git_shell.exists() else "sh"
    return subprocess.run(
        [shell, "-c", script, "supervisor-test", str(argument)],
        capture_output=True, text=True, timeout=30,
    )


@pytest.mark.parametrize("ready_at, expected_state", [(14, "RUNNING"), (120, "RUNNING"), (121, "FAILED")])
def test_victoriametrics_supervisor_waits_for_cold_storage(ready_at, expected_state):
    functions, _ = SUPERVISOR.read_text(encoding="utf-8").split("\ntrap shutdown TERM INT", 1)
    functions = functions.replace('/victoria-metrics-prod "$@"', 'fake_vm "$@"')
    assert COMPOSE["services"]["victoriametrics"]["healthcheck"]["start_period"] == "120s"
    script = functions + '''
ready_at=$1
fake_time=0
fake_vm() { :; }
kill() { return 0; }
uptime_seconds() { printf '%s' "$fake_time"; }
sleep() { fake_time=$((fake_time + $1)); }
vm_health_ready() { [ "$fake_time" -ge "$ready_at" ]; }
write_file() { :; }
write_state() { printf '%s\\n' "$*"; }
stop_vm() { printf 'STOPPED\\n'; }
launch_vm "$DEFAULT_VALUE" test-generation
'''
    result = run_supervisor_script(script, ready_at)
    assert result.stdout.splitlines()[0] == "STARTING"
    if expected_state == "RUNNING":
        assert result.returncode == 0 and result.stdout.splitlines()[-1] == "RUNNING"
    else:
        assert result.returncode == 1 and result.stdout.splitlines()[-2:] == ["STOPPED", "FAILED HEALTH_CHECK_TIMEOUT"]
        assert "not ready after 120 seconds" in result.stderr


@pytest.mark.parametrize("failure", ["HEALTH_CHECK_TIMEOUT", "PROCESS_START_FAILED"])
def test_victoriametrics_supervisor_retries_same_generation(failure):
    source = SUPERVISOR.read_text(encoding="utf-8").replace('/victoria-metrics-prod "$@"', 'fake_vm "$@"')
    functions, loop = source.split("\ntrap shutdown TERM INT", 1)
    script = functions + '''
startup_failure=$1
STARTUP_HEALTH_TIMEOUT_SECONDS=2
fake_time=0
attempt=0
fake_vm() { :; }
read_requested_config() {
  REQUESTED_VALUE="$DEFAULT_VALUE"
  REQUESTED_GENERATION=same-generation
}
kill() { [ "$attempt" -ne 1 ] || [ "$startup_failure" != PROCESS_START_FAILED ]; }
uptime_seconds() { printf '%s' "$fake_time"; }
sleep() {
  fake_time=$((fake_time + $1))
  if [ "$1" -gt 1 ]; then printf 'RETRY_DELAY %s\\n' "$1"; fi
}
vm_health_ready() { [ "$attempt" -gt 1 ]; }
write_file() { :; }
stop_vm() { VM_PID=""; }
write_state() {
  if [ "$1" = STARTING ]; then
    attempt=$((attempt + 1))
    printf 'STARTING %s\\n' "$launch_generation"
  else
    printf '%s\\n' "$*"
  fi
  if [ "$1" = RUNNING ]; then exit 0; fi
}
''' + loop
    result = run_supervisor_script(script, failure)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [
        "STARTING same-generation", f"FAILED {failure}", "RETRY_DELAY 15",
        "STARTING same-generation", "RUNNING",
    ]


def test_storage_docs_explain_frontend_runtime_threshold_and_restart():
    guide = (ROOT / "docs/modules/realtime/features/monitoring/存储保留与磁盘保护.md").read_text(encoding="utf-8")
    assert "监控 → 采集器" in guide
    assert "保存并确认后" in guide
    assert "向 VictoriaMetrics 进程发送 SIGTERM" in guide
    assert "nexora-vm-runtime" in guide
    assert "VM_MIN_FREE_DISK_SPACE_BYTES" in guide
    assert "权限为 `0600`" in guide
    assert "install_vm_storage_env_sync.sh" in guide


def test_host_env_sync_does_not_mount_the_full_env_file_into_netops():
    netops_volumes = COMPOSE["services"]["netops"].get("volumes", [])
    assert not any(str(volume).startswith("./.env:") or str(volume).startswith(".env:") for volume in netops_volumes)
    assert (ROOT / "scripts/monitoring/sync_vm_storage_env.py").is_file()
    assert (ROOT / "scripts/monitoring/install_vm_storage_env_sync.sh").is_file()

    helper = (ROOT / "scripts/monitoring/sync_vm_storage_env.py").read_text(encoding="utf-8")
    assert 'ENV_KEY = b"VM_MIN_FREE_DISK_SPACE_BYTES"' in helper
    assert "os.replace(temporary, path)" in helper
