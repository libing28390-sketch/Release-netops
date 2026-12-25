"""Owned Docker resources for an isolated capacity run (stdlib only)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
from typing import Callable

SERVICES = (
    "db", "netops", "redis", "victoriametrics", "snmp-exporter", "vmagent",
    "docker-socket-proxy", "cadvisor", "grafana", "nginx", "seaweedfs",
)
RUNNER_CREDENTIAL_FIELDS = (
    "db_user", "db_password", "db_name", "app_username", "app_password",
    "redis_password", "grafana_user", "grafana_password", "s3_access_key",
    "s3_secret_key", "s3_bucket",
)
ALERT_STORM_SCENARIO = "alert-storm"
ALERT_STORM_SOURCE_CONTAINERS = {
    "alert-redis": "nexora-alert-redis",
    "alert-notify-critical": "nexora-alert-notify-critical",
    "alert-notify-normal": "nexora-alert-notify-normal",
    "alert-notify-relay": "nexora-alert-notify-relay",
}
ALERT_STORM_LIMITS = {
    "db": (0.25, 768 * 1024**2), "netops": (0.20, 768 * 1024**2),
    "redis": (0.05, 192 * 1024**2), "victoriametrics": (0.03, 192 * 1024**2),
    "alert-redis": (0.03, 128 * 1024**2), "alert-notify-critical": (0.08, 320 * 1024**2),
    "alert-notify-normal": (0.08, 320 * 1024**2), "alert-notify-relay": (0.05, 192 * 1024**2),
}
LABEL = "nexora.capacity.run"
DEPENDENCIES = {
    "netops": {"db", "redis", "victoriametrics"},
    "nginx": {"netops", "grafana"},
    "grafana": {"victoriametrics"},
    "vmagent": {"victoriametrics", "snmp-exporter", "cadvisor"},
    "cadvisor": {"docker-socket-proxy"},
    ALERT_STORM_SCENARIO: {"netops", *ALERT_STORM_SOURCE_CONTAINERS},
}


class DockerError(RuntimeError):
    pass


def docker(*args: str, stdin: str | None = None, env: dict | None = None, timeout: float = 60) -> str:
    """Never echo a command's stdin or environment, which can contain secrets."""
    try:
        result = subprocess.run(["docker", *args], input=stdin, text=True, capture_output=True, timeout=timeout, env=env)
    except FileNotFoundError as exc:
        raise DockerError("DOCKER_CLI_NOT_FOUND") from exc
    except subprocess.TimeoutExpired as exc:
        raise DockerError("DOCKER_OPERATION_TIMED_OUT:" + args[0]) from exc
    if result.returncode:
        raise DockerError("DOCKER_OPERATION_FAILED:" + args[0])
    return result.stdout.strip()


def cpu_limit(info: dict) -> float | None:
    host = info.get("HostConfig", {})
    if host.get("NanoCpus", 0) > 0:
        return host["NanoCpus"] / 1_000_000_000
    if host.get("CpuQuota", 0) > 0:
        return host["CpuQuota"] / (host.get("CpuPeriod", 0) or 100_000)
    return None


def inherited_limits(info: dict, *, cpu_cap: float | None = None, memory_cap: int | None = None) -> list[str]:
    host = info.get("HostConfig", {})
    flags: list[str] = []
    source_mem = int(host.get("Memory", 0) or 0)
    eff_mem = (min(source_mem, memory_cap) if source_mem > 0 else memory_cap) if memory_cap is not None else source_mem
    if eff_mem > 0:
        flags += ["--memory", str(eff_mem)]
        res = int(host.get("MemoryReservation", 0) or 0)
        if 0 < res < eff_mem:
            flags += ["--memory-reservation", str(res)]
    if memory_cap is not None:
        flags += ["--memory-swap", str(eff_mem)]
    elif host.get("MemorySwap", 0):
        flags += ["--memory-swap", str(host["MemorySwap"])]
    source_cpu = cpu_limit(info)
    if cpu_cap is not None:
        flags += ["--cpus", str(min(source_cpu, cpu_cap) if source_cpu and source_cpu > 0 else cpu_cap)]
    elif host.get("NanoCpus", 0) > 0:
        flags += ["--cpus", str(host["NanoCpus"] / 1_000_000_000)]
    elif host.get("CpuQuota", 0) > 0:
        flags += ["--cpu-quota", str(host["CpuQuota"]), "--cpu-period", str(host.get("CpuPeriod", 0) or 100_000)]
    if host.get("CpuShares", 0) > 0:
        flags += ["--cpu-shares", str(host["CpuShares"])]
    if host.get("CpusetCpus"):
        flags += ["--cpuset-cpus", host["CpusetCpus"]]
    if host.get("PidsLimit", 0) and host["PidsLimit"] > 0:
        flags += ["--pids-limit", str(host["PidsLimit"])]
    return flags


def metadata(info: dict, service: str, role: str) -> dict:
    return {
        "name": info.get("Name", "").lstrip("/"), "service": service, "role": role,
        "memory_limit_bytes": info.get("HostConfig", {}).get("Memory", 0),
        "cpu_limit_cores": cpu_limit(info),
        "initial_restart_count": info.get("RestartCount", 0),
        "initial_oom_killed": info.get("State", {}).get("OOMKilled", False),
    }


def required_services(selected: list[str]) -> list[str]:
    result = set(selected)
    while True:
        expanded = result | set().union(*(DEPENDENCIES.get(s, set()) for s in result))
        if expanded == result:
            return [*(s for s in SERVICES if s in result), *(s for s in ALERT_STORM_SOURCE_CONTAINERS if s in result)]
        result = expanded


class CapacityLab:
    def __init__(
        self, run_id: str, output: Path, services: list[str], dataset: dict,
        snmp_targets: int, generator_cpus: float, generator_memory: int,
        should_stop: Callable[[], bool] | None = None, *, alert_storm: bool = False,
    ):
        if len(run_id) != 32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("INVALID_RUN_ID")
        self.run_id = run_id
        self.prefix = "nexora-capacity-" + run_id[:12]
        self.output = output.resolve()
        self.files = self.output / "lab-config"
        self.files.mkdir(parents=True, exist_ok=True)
        self.scripts = Path(__file__).resolve().parent
        self.selected = services
        self.alert_storm = bool(alert_storm)
        self.required = required_services([*services, ALERT_STORM_SCENARIO] if self.alert_storm else list(services))
        self.dataset = dataset
        self.ports = list(range(1161, 1161 + snmp_targets))
        self.generator_cpus, self.generator_memory = generator_cpus, generator_memory
        self.should_stop = should_stop or (lambda: False)
        self.sources: dict[str, dict] = {}
        self.created: dict[str, str] = {}
        self.volumes: list[str] = []
        self.diagnostic_services: set[str] = set()
        self.network = ""
        self.credentials = {
            "db_user": "capacity", "db_password": secrets.token_hex(24), "db_name": "nexora_capacity_" + run_id,
            "app_username": "capacity", "app_password": secrets.token_hex(24), "redis_password": secrets.token_hex(24),
            "grafana_user": "admin", "grafana_password": secrets.token_hex(24),
            "s3_access_key": secrets.token_hex(16), "s3_secret_key": secrets.token_hex(24),
            "s3_bucket": "nexora-capacity-" + run_id,
        }
        self._redaction_values = {v for k, v in self.credentials.items() if any(w in k for w in ("password", "secret", "key"))}
        self.on_container: Callable[[str, dict], None] | None = None

    def inspect(self, name: str) -> dict:
        return json.loads(docker("inspect", "--type", "container", name))[0]

    def discover(self) -> dict:
        info = json.loads(docker("info", "--format", "{{json .}}"))
        if info.get("OSType") != "linux":
            raise DockerError("LINUX_DOCKER_HOST_REQUIRED")
        endpoint = os.environ.get("DOCKER_HOST", "") or json.loads(docker("context", "inspect"))[0].get("Endpoints", {}).get("docker", {}).get("Host", "")
        if not endpoint.startswith("unix://"):
            raise DockerError("LOCAL_UNIX_DOCKER_CONTEXT_REQUIRED")
        for service in set(self.required) | {"netops"}:
            source_name = ALERT_STORM_SOURCE_CONTAINERS.get(service, "nexora-" + service)
            try:
                source = self.inspect(source_name)
            except DockerError as exc:
                raise DockerError("SOURCE_CONTAINER_REQUIRED:" + source_name) from exc
            if source.get("State", {}).get("Status") != "running":
                raise DockerError("SOURCE_CONTAINER_NOT_RUNNING:nexora-" + service)
            docker("image", "inspect", source["Image"])
            self.sources[service] = source
        return {
            "socket_path": endpoint[len("unix://"):], "engine_version": info.get("ServerVersion"),
            "host_cpus": info.get("NCPU"), "host_memory_bytes": info.get("MemTotal"),
            "docker_root": info.get("DockerRootDir", "/var/lib/docker"),
        }

    def inventory(self) -> dict:
        return {
            s: {**metadata(i, s, "source"), "image_id": i["Image"], "pids_limit": i.get("HostConfig", {}).get("PidsLimit"), "cpu_cpuset": i.get("HostConfig", {}).get("CpusetCpus", "")}
            for s, i in self.sources.items()
        }

    def _volume(self, suffix: str) -> str:
        name = self.prefix + "-" + suffix
        docker("volume", "create", "--label", LABEL + "=" + self.run_id, name)
        if not self.owns("volume", name):
            raise DockerError("TEST_VOLUME_OWNERSHIP_NOT_CONFIRMED")
        self.volumes.append(name)
        return name

    def _create(
        self, service: str, source: str, env: dict | None = None, extra: list[str] | None = None,
        command: list[str] | None = None, entrypoint: str | None = None,
        aliases: list[str] | None = None, generator: bool = False,
    ) -> str:
        if self.should_stop():
            raise DockerError("RUN_STOP_REQUESTED")
        flags = [
            "create", "--name", self.prefix + "-" + service, "--pull=never",
            "--label", LABEL + "=" + self.run_id, "--label", "nexora.capacity.service=" + service,
            "--network", self.network, "--network-alias", service, "--restart", "no",
        ]
        for alias in aliases or []:
            flags += ["--network-alias", alias]
        flags += ["--log-driver", "local", "--log-opt", "max-size=5m", "--log-opt", "max-file=2"]
        if generator:
            flags += ["--cpus", str(self.generator_cpus), "--memory", str(self.generator_memory), "--pids-limit", "1024"]
        else:
            cpu_cap, mem_cap = ALERT_STORM_LIMITS.get(service, (None, None)) if self.alert_storm else (None, None)
            flags += inherited_limits(self.sources[source], cpu_cap=cpu_cap, memory_cap=mem_cap)
        clean_env = {"HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "", "http_proxy": "", "https_proxy": "", "all_proxy": "", "NO_PROXY": "*", "no_proxy": "*", "NEXORA_CAPACITY_RUN_ID": self.run_id, **(env or {})}
        process_env = dict(os.environ)
        for key, value in clean_env.items():
            if value and any(w in key.upper() for w in ("PASSWORD", "SECRET", "TOKEN", "CREDENTIAL", "ACCESS_KEY", "COMMUNITY")):
                self._redaction_values.add(str(value))
            process_env[key] = str(value)
            flags += ["--env", key]
        if entrypoint:
            flags += ["--entrypoint", entrypoint]
        flags += [*(extra or []), self.sources[source]["Image"], *(command or [])]
        container_id = docker(*flags, env=process_env)
        self.created[service] = container_id
        if self.on_container:
            self.on_container(container_id, metadata(self.inspect(container_id), service, "generator" if generator else "lab"))
        return container_id

    def _start(self, container_id: str) -> None:
        docker("start", container_id)

    def _file_mount(self, path: Path, target: str) -> list[str]:
        return ["--mount", f"type=bind,src={path.resolve()},dst={target},readonly"]

    def _scripts_mount(self) -> list[str]:
        return self._file_mount(self.scripts, "/capacity")

    def _wait_ready(self, container: str, cmd: list[str], *, timeout_s: float, interval_s: float, cmd_timeout: float, error_code: str, diag_service: str | None = None, check_exit: bool = True) -> None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline and not self.should_stop():
            try:
                docker("exec", container, *cmd, timeout=cmd_timeout)
                return
            except DockerError:
                if check_exit and self.inspect(container).get("State", {}).get("Status") == "exited":
                    break
                time.sleep(interval_s)
        if diag_service:
            self.diagnostic_services.add(diag_service)
        raise DockerError(error_code)

    def _write_configs(self) -> None:
        self.snmp_config = self.files / "snmp.yml"
        self.snmp_config.write_text(
            "auths:\n  capacity_v2:\n    version: 2\n    community: capacity_lab_only\n"
            "modules:\n  capacity_ifmib:\n    walk: [1.3.6.1.2.1.2.2.1.1, 1.3.6.1.2.1.2.2.1.10, 1.3.6.1.2.1.2.2.1.16]\n"
            "    metrics:\n"
            "      - {name: ifIndex, oid: 1.3.6.1.2.1.2.2.1.1, type: gauge, help: Synthetic interface index., indexes: [{labelname: ifIndex, type: gauge}]}\n"
            "      - {name: ifInOctets, oid: 1.3.6.1.2.1.2.2.1.10, type: counter, help: Synthetic inbound octets., indexes: [{labelname: ifIndex, type: gauge}]}\n"
            "      - {name: ifOutOctets, oid: 1.3.6.1.2.1.2.2.1.16, type: counter, help: Synthetic outbound octets., indexes: [{labelname: ifIndex, type: gauge}]}\n"
            "    max_repetitions: 25\n    retries: 1\n    timeout: 2s\n",
            encoding="utf-8",
        )
        targets = "\n".join(f"      - targets: ['snmp-simulator:{p}']\n        labels: {{capacity_device: '{p}'}}" for p in self.ports)
        self.scrape_config = self.files / "scrape.yml"
        self.scrape_config.write_text(
            "global:\n  scrape_interval: 15s\n  scrape_timeout: 10s\nscrape_configs:\n"
            "  - job_name: capacity_snmp\n    metrics_path: /snmp\n    params: {auth: [capacity_v2], module: [capacity_ifmib]}\n"
            f"    static_configs:\n{targets}\n    relabel_configs:\n"
            "      - {source_labels: [__address__], target_label: __param_target}\n"
            "      - {source_labels: [__param_target], target_label: instance}\n"
            "      - {target_label: __address__, replacement: 'snmp-exporter:9116'}\n"
            "  - job_name: capacity_cadvisor\n    static_configs: [{targets: ['cadvisor:8080']}]\n",
            encoding="utf-8",
        )
        self.datasource = self.files / "datasource.yml"
        self.datasource.write_text(
            "apiVersion: 1\ndatasources:\n  - name: CapacityVictoriaMetrics\n    uid: victoriametrics\n"
            "    type: prometheus\n    access: proxy\n    url: http://victoriametrics:8428\n"
            "    isDefault: true\n    editable: false\n    jsonData: {httpMethod: POST, timeInterval: 15s}\n",
            encoding="utf-8",
        )

    def build(self, host: dict) -> None:
        self._write_configs()
        self.network = self.prefix + "-internal"
        docker("network", "create", "--internal", "--label", LABEL + "=" + self.run_id, self.network)
        creds, req = self.credentials, self.required
        if "db" in req:
            volume = self._volume("postgres")
            dst = next((m.get("Destination") for m in self.sources["db"].get("Mounts", []) if m.get("Destination", "").startswith("/var/lib/postgresql")), "/var/lib/postgresql")
            cid = self._create("db", "db", {"POSTGRES_USER": creds["db_user"], "POSTGRES_PASSWORD": creds["db_password"], "POSTGRES_DB": creds["db_name"]}, ["--mount", f"type=volume,src={volume},dst={dst}", "--shm-size", "256m"])
            self.diagnostic_services.add("db")
            self._start(cid)
            self._wait_ready(cid, ["pg_isready", "-U", creds["db_user"], "-d", creds["db_name"]], timeout_s=120, interval_s=2, cmd_timeout=5, error_code="TEST_POSTGRES_STARTUP_FAILED", diag_service="db", check_exit=False)
        if "redis" in req:
            self._start(self._create("redis", "redis", {"CAPACITY_REDIS_PASSWORD": creds["redis_password"]}, ["--mount", f"type=volume,src={self._volume('redis')},dst=/data"], entrypoint="/bin/sh",
                command=["-ec", 'umask 077; printf "user default off\\nuser nexora on >%s ~nexora:* +ping +get +set +incr +del +eval +scan\\n" "$CAPACITY_REDIS_PASSWORD" > /data/users.acl; exec redis-server --aclfile /data/users.acl --appendonly yes --maxmemory 512mb --maxmemory-policy allkeys-lru']))
        if "victoriametrics" in req:
            self._start(self._create("victoriametrics", "victoriametrics", extra=["--mount", f"type=volume,src={self._volume('vmdata')},dst=/storage"], command=["-storageDataPath=/storage", "-retentionPeriod=90d", "-httpListenAddr=:8428"]))
        if "snmp-exporter" in req:
            self._start(self._create("snmp-simulator", "netops", generator=True, extra=self._scripts_mount(), entrypoint="python",
                command=["/capacity/snmp_simulator.py", "--interfaces", str(self.dataset["interfaces"]), "--ports", ",".join(map(str, self.ports)), "--community", "capacity_lab_only"]))
            self._start(self._create("snmp-exporter", "snmp-exporter", entrypoint="/bin/snmp_exporter", extra=self._file_mount(self.snmp_config, "/capacity-snmp.yml"), command=["--config.file=/capacity-snmp.yml", "--web.listen-address=:9116"]))
        if "docker-socket-proxy" in req:
            self._start(self._create("docker-socket-proxy", "docker-socket-proxy", {"CONTAINERS": "1", "INFO": "1", "PING": "1", "VERSION": "1", "EVENTS": "1", "POST": "0"}, ["--mount", f"type=bind,src={host['socket_path']},dst=/var/run/docker.sock,readonly"]))
        if "cadvisor" in req:
            src_root = next((m["Source"] for m in self.sources["cadvisor"].get("Mounts", []) if m.get("Destination") == "/var/lib/docker"), host["docker_root"])
            self._start(self._create("cadvisor", "cadvisor", extra=["--mount", "type=bind,src=/sys,dst=/sys,readonly", "--mount", f"type=bind,src={src_root},dst=/var/lib/docker,readonly", "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true", "--read-only"],
                command=["--docker=tcp://docker-socket-proxy:2375", "--docker_only=true", "--housekeeping_interval=30s", "--store_container_labels=false", "--disable_metrics=percpu,sched,process,hugetlb,resctrl,tcp,udp,network"]))
        if "vmagent" in req:
            self._start(self._create("vmagent", "vmagent", extra=self._file_mount(self.scrape_config, "/capacity-scrape.yml") + ["--mount", f"type=volume,src={self._volume('vmagent-queue')},dst=/var/lib/vmagent"],
                command=["-promscrape.config=/capacity-scrape.yml", "-remoteWrite.url=http://victoriametrics:8428/api/v1/write", "-remoteWrite.tmpDataPath=/var/lib/vmagent", "-remoteWrite.maxDiskUsagePerURL=1GB", "-httpListenAddr=:8429"]))
        if "seaweedfs" in req:
            self._start(self._create("seaweedfs", "seaweedfs", {"AWS_ACCESS_KEY_ID": creds["s3_access_key"], "AWS_SECRET_ACCESS_KEY": creds["s3_secret_key"], "S3_BUCKET": creds["s3_bucket"]}, ["--mount", f"type=volume,src={self._volume('seaweedfs')},dst=/data"], command=["mini", "-dir=/data"]))
        if "grafana" in req:
            self._start(self._create("grafana", "grafana", {"GF_SECURITY_ADMIN_USER": creds["grafana_user"], "GF_SECURITY_ADMIN_PASSWORD": creds["grafana_password"], "GF_AUTH_PROXY_ENABLED": "false", "GF_SERVER_ROOT_URL": "http://grafana:3000/", "GF_SERVER_SERVE_FROM_SUB_PATH": "false", "GF_ANALYTICS_REPORTING_ENABLED": "false", "GF_ANALYTICS_CHECK_FOR_UPDATES": "false"},
                self._file_mount(self.datasource, "/etc/grafana/provisioning/datasources/capacity.yml") + ["--mount", f"type=volume,src={self._volume('grafana')},dst=/var/lib/grafana"], aliases=["grafana-auth"]))
        if "alert-redis" in req:
            self._build_alert_broker()
        if "netops" in req:
            self._build_netops()
        if "nginx" in req:
            self.nginx_config = self.files / "nginx.conf"
            docker("cp", "nexora-nginx:/etc/nginx/conf.d/default.conf", str(self.nginx_config))
            self._start(self._create("nginx", "nginx", {"TLS_COMMON_NAME": "nginx"}, self._file_mount(self.nginx_config, "/etc/nginx/conf.d/default.conf") + ["--mount", f"type=volume,src={self.dist_volume},dst=/usr/share/nginx/html,readonly"]))

    def _build_netops(self) -> None:
        data, backup = self._volume("app-data"), self._volume("backup")
        self.dist_volume = self._volume("frontend")
        init_script = "import os,shutil; shutil.copytree('/app/frontend-dist','/seed/dist',dirs_exist_ok=True); [os.chown(p,1000,1000) for p in ['/seed/data','/seed/backup']]; print('test volumes initialized')"
        helper = self._create("volume-init", "netops", entrypoint="python", generator=True, extra=["--user", "0", "--mount", f"type=volume,src={data},dst=/seed/data", "--mount", f"type=volume,src={backup},dst=/seed/backup", "--mount", f"type=volume,src={self.dist_volume},dst=/seed/dist"], command=["-c", init_script])
        self.diagnostic_services.add("volume-init")
        docker("start", "--attach", helper, timeout=90)
        if self.inspect(helper).get("State", {}).get("ExitCode") != 0:
            raise DockerError("TEST_VOLUME_INIT_FAILED")
        self.diagnostic_services.discard("volume-init")
        creds = self.credentials
        env = {
            "ENVIRONMENT": "production", "POSTGRES_USER": creds["db_user"],
            "DATABASE_URL": f"postgresql://{creds['db_user']}:{creds['db_password']}@db:5432/{creds['db_name']}",
            "SECRET_KEY": secrets.token_hex(32), "CREDENTIAL_ENCRYPTION_KEY": secrets.token_hex(32),
            "EXTERNAL_AI_ENABLED": "0", "AI_ENABLED": "0", "CONFIG_MANAGEMENT_URL": "",
            "REDIS_URL": f"redis://nexora:{creds['redis_password']}@redis:6379/0",
            "MONITORING_METRIC_BACKEND": "victoriametrics", "VICTORIAMETRICS_URL": "http://victoriametrics:8428",
            "VICTORIAMETRICS_ALLOWED_HOSTS": "victoriametrics", "WORKERS": "1", "STORAGE_BACKEND": "local",
        }
        if self.alert_storm:
            env.update(ALERT_NOTIFICATION_CELERY_ENABLED="1", NEXORA_AUTOMATIC_NOTIFICATIONS_ENABLED="0", ALERT_NOTIFY_WEBHOOK_URL="", FEISHU_WEBHOOK_URL="")
        original_env = dict(v.split("=", 1) for v in self.sources["netops"].get("Config", {}).get("Env", []) if "=" in v)
        for key in ("DB_POOL_SIZE", "DB_POOL_OVERFLOW_MAX", "DB_POOL_ACQUIRE_TIMEOUT_SECONDS", "WORKERS", "TEMPLATES_CACHE_TTL_SECONDS"):
            if key in original_env:
                env[key] = original_env[key]
        cid = self._create("netops", "netops", env, ["--init", "--mount", f"type=volume,src={data},dst=/app/data", "--mount", f"type=volume,src={backup},dst=/app/backup", "--mount", f"type=volume,src={self.dist_volume},dst=/app/dist"], entrypoint="python", command=["-m", "uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8003", "--workers", env["WORKERS"], "--timeout-graceful-shutdown", "20"])
        self.diagnostic_services.add("netops")
        self._start(cid)
        check = "import urllib.request; urllib.request.build_opener(urllib.request.ProxyHandler({})).open('http://127.0.0.1:8003/api/health/live',timeout=3).read()"
        self._wait_ready(cid, ["python", "-c", check], timeout_s=300, interval_s=3, cmd_timeout=6, error_code="TEST_NETOPS_STARTUP_FAILED")

    def _build_alert_broker(self) -> None:
        password = secrets.token_hex(24)
        self.credentials["alert_broker_password"] = password
        self._redaction_values.add(password)
        acl_script = (
            "set -eu; umask 077; "
            'password_hash="$(printf \'%s\' "$CAPACITY_ALERT_BROKER_PASSWORD" | sha256sum | awk \'{print $1}\')"; '
            "printf 'user default off\\nuser alert-broker on #%s ~nexora_alert_* +@read +@write +@transaction +@scripting -@dangerous +ping +auth +hello +select +quit +client|setinfo\\n' \"$password_hash\" > /data/alert-users.acl; "
            "exec redis-server --appendonly yes --appendfsync everysec --maxmemory 128mb --maxmemory-policy noeviction --protected-mode yes --aclfile /data/alert-users.acl"
        )
        cid = self._create("alert-redis", "alert-redis", {"CAPACITY_ALERT_BROKER_PASSWORD": password}, ["--mount", f"type=volume,src={self._volume('alert-broker-data')},dst=/data"], entrypoint="/bin/sh", command=["-ec", acl_script])
        self._start(cid)
        self._wait_ready(cid, ["sh", "-ec", 'REDISCLI_AUTH="$CAPACITY_ALERT_BROKER_PASSWORD" redis-cli --user alert-broker ping'], timeout_s=60, interval_s=1, cmd_timeout=5, error_code="TEST_ALERT_BROKER_STARTUP_FAILED", diag_service="alert-redis")

    def start_alert_workers(self) -> None:
        if not self.alert_storm:
            raise DockerError("ALERT_STORM_MODE_REQUIRED")
        creds = self.credentials
        common_env = {
            "ENVIRONMENT": "production", "POSTGRES_USER": creds["db_user"],
            "DATABASE_URL": f"postgresql://{creds['db_user']}:{creds['db_password']}@db:5432/{creds['db_name']}",
            "SECRET_KEY": secrets.token_hex(32), "CREDENTIAL_ENCRYPTION_KEY": secrets.token_hex(32),
            "ALERT_NOTIFICATION_CELERY_ENABLED": "1",
            "ALERT_NOTIFICATION_BROKER_URL": f"redis://alert-broker:{creds['alert_broker_password']}@alert-redis:6379/0",
            "NEXORA_AUTOMATIC_NOTIFICATIONS_ENABLED": "0", "ALERT_NOTIFY_WEBHOOK_URL": "", "FEISHU_WEBHOOK_URL": "",
            "DB_POOL_SIZE": "1", "DB_POOL_MIN_SIZE": "1", "DB_POOL_OVERFLOW_MAX": "0",
        }
        self._redaction_values.update((common_env["SECRET_KEY"], common_env["CREDENTIAL_ENCRYPTION_KEY"]))
        for worker_type in ("critical", "normal"):
            service = "alert-notify-" + worker_type
            self._start(self._create(service, service, common_env, entrypoint="celery", command=[
                "-A", "celery_app:app", "worker", f"--queues=alert_notify_{worker_type}",
                "--without-gossip", "--without-mingle", "--without-heartbeat", "--concurrency=1",
                "--prefetch-multiplier=1", "--max-tasks-per-child=200", "--soft-time-limit=50", "--time-limit=60", "--loglevel=WARNING",
            ]))
        self._start(self._create("alert-notify-relay", "alert-notify-relay", common_env, entrypoint="python", command=["-m", "alert_delivery_relay"]))

    def _redact_diagnostic(self, text: str) -> str:
        for value in sorted(self._redaction_values, key=len, reverse=True):
            text = text.replace(value, "<redacted>")
        text = re.sub(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9_+/=.-]+", r"\1 <redacted>", text)
        text = re.sub(r"(?i)([a-z][a-z0-9+.-]*://[^:/\s]+:)[^@\s]+@", r"\1<redacted>@", text)
        text = re.sub(r'''(?i)([\w.-]*(?:password|passwd|secret|token|authorization|community)[\w.-]*["']?\s*[:=]\s*)("[^"]*"|'[^']*'|[^\s,;}\]]+)''', r"\1<redacted>", text)
        return text[-16000:]

    def failure_diagnostics(self) -> dict:
        if not self.created:
            return {}
        try:
            items = json.loads(docker("inspect", "--type", "container", *self.created.values(), timeout=10))
        except (DockerError, ValueError):
            return {"collection_error": "CONTAINER_DIAGNOSTIC_INSPECT_UNAVAILABLE"}
        by_id = {item.get("Id"): item for item in items if isinstance(item, dict)}
        result = {}
        for service, cid in self.created.items():
            item = by_id.get(cid, {})
            if (item.get("Config", {}).get("Labels") or {}).get(LABEL) != self.run_id:
                continue
            state = item.get("State") or {}
            ended = state.get("Status") in ("exited", "dead")
            if service not in self.diagnostic_services and service not in {"netops", "db", "redis"} and not (ended and (state.get("ExitCode") or state.get("OOMKilled"))):
                continue
            sample = {
                "container_id": cid, "status": state.get("Status"), "exit_code": state.get("ExitCode"),
                "oom_killed": state.get("OOMKilled"), "started_at": state.get("StartedAt"),
                "finished_at": state.get("FinishedAt"), "engine_error": self._redact_diagnostic(str(state.get("Error") or "")),
            }
            try:
                logs = subprocess.run(["docker", "logs", "--tail", "100", cid], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", timeout=10)
                if logs.returncode == 0:
                    sample["log_tail"] = self._redact_diagnostic(logs.stdout)
                else:
                    sample["log_error"] = "CONTAINER_LOGS_UNAVAILABLE"
            except (OSError, subprocess.TimeoutExpired):
                sample["log_error"] = "CONTAINER_LOGS_UNAVAILABLE"
            result[service] = sample
        return result

    def runner_config(self) -> dict:
        available = [*self.required, ALERT_STORM_SCENARIO] if self.alert_storm else list(self.required)
        return {
            "run_id": self.run_id, "services": self.selected, "available_services": available, "dataset": self.dataset,
            "credentials": {k: self.credentials[k] for k in RUNNER_CREDENTIAL_FIELDS},
            "targets": {
                "db": "db", "redis": "redis", "netops": "http://netops:8003", "nginx": "https://nginx:443",
                "victoriametrics": "http://victoriametrics:8428", "vmagent": "http://vmagent:8429",
                "snmp-exporter": "http://snmp-exporter:9116", "grafana": "http://grafana:3000",
                "cadvisor": "http://cadvisor:8080", "docker-socket-proxy": "http://docker-socket-proxy:2375",
                "seaweedfs": "http://seaweedfs:8333",
            },
            "insecure_tls": True, "timeout_seconds": 5, "query_window_seconds": 1800,
            "snmp_ports": self.ports, "snmp_auth": "capacity_v2", "snmp_module": "capacity_ifmib",
        }

    def create_runner(self, job: str) -> str:
        command = "alert-storm" if job.startswith("alertstorm-") else ("seed-alert-storm" if job.startswith("seed-alertstorm-") else job.split("-", 1)[0])
        return self._create("runner-" + job, "netops", generator=True,
                            extra=["--interactive", "--read-only", "--tmpfs", "/tmp:rw,nosuid,size=64m", *self._scripts_mount()],
                            env={"PYTHONDONTWRITEBYTECODE": "1"}, entrypoint="python", command=["/capacity/runner.py", command])

    def owns(self, kind: str, name: str) -> bool:
        try:
            args = ("inspect", "--type", "container", name) if kind == "container" else (kind, "inspect", name)
            info = json.loads(docker(*args))[0]
            labels = info.get("Config", {}).get("Labels", {}) if kind == "container" else info.get("Labels", {})
            return (labels or {}).get(LABEL) == self.run_id
        except (DockerError, ValueError, IndexError):
            return False

    def cleanup(self) -> dict:
        failures: list[str] = []

        def _rm(kind: str, label: str, name: str, cmd: tuple[str, ...], err_own: str, err_rm: str) -> None:
            if not self.owns(kind, name):
                failures.append(f"{err_own}:{label}")
                return
            try:
                docker(*cmd)
            except DockerError:
                failures.append(f"{err_rm}:{label}")

        for service, cid in reversed(list(self.created.items())):
            _rm("container", service, cid, ("rm", "--force", "--volumes", cid), "OWNERSHIP_NOT_CONFIRMED", "CONTAINER_CLEANUP_FAILED")
        for volume in reversed(self.volumes):
            _rm("volume", volume, volume, ("volume", "rm", volume), "VOLUME_OWNERSHIP_NOT_CONFIRMED", "VOLUME_CLEANUP_FAILED")
        if self.network:
            _rm("network", self.network, self.network, ("network", "rm", self.network), "NETWORK_OWNERSHIP_NOT_CONFIRMED", "NETWORK_CLEANUP_FAILED")
        return {"complete": not failures, "errors": failures, "resource_prefix": self.prefix}
