#!/usr/bin/env python3
"""Run isolated, staged workloads with the deployment's local Docker images."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import uuid

from lab import CapacityLab, DockerError, SERVICES, metadata

TOOL_VERSION = "1.1.4"
ALERT_PRETEST_HOST_CPU_LIMIT_PERCENT = 30.0
_LIMITS = {
    "stage_seconds": (5, 3600), "warmup_seconds": (0, 300), "baseline_seconds": (1, 300),
    "cooldown_seconds": (0, 300), "concurrency": (1, 32), "sample_interval": (0.5, 10),
    "timeout_seconds": (0.5, 60), "rows": (100, 1000000), "redis_keys": (100, 1000000),
    "objects": (1, 10000), "object_bytes": (1024, 16777216), "series": (100, 1000000),
    "history_points": (2, 1000), "interfaces": (1, 1000), "snmp_targets": (1, 128),
    "max_p95_ms": (1, 60000), "max_error_percent": (0, 100), "min_rate_percent": (1, 100),
    "min_host_available_percent": (1, 50), "max_container_memory_percent": (50, 99),
    "generator_cpus": (0.1, 16), "generator_memory_mib": (256, 8192),
    "alert_stage_seconds": (5, 3600), "alert_rps": (0.1, 5), "alert_concurrency": (1, 2),
    "alert_generator_cpus": (0.1, 0.2), "max_host_cpu_percent": (1, 100),
    "host_cpu_stop_samples": (1, 30),
}


def _parse_increasing_ints(value: str, maximum: int, noun: str, desc: str) -> list[int]:
    try:
        result = [int(item) for item in value.split(",")]
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"Use comma-separated {noun}") from exc
    if not result or any(n < 1 or n > maximum for n in result) or result != sorted(set(result)):
        raise argparse.ArgumentTypeError(desc)
    return result


def parse_csv_ints(value: str) -> list[int]:
    return _parse_increasing_ints(value, 1000, "integers", "Stages must strictly increase, each from 1 to 1000 RPS")


def parse_alert_counts(value: str) -> list[int]:
    return _parse_increasing_ints(value, 5000, "alert counts", "Alert counts must strictly increase, each from 1 to 5000")


def parse_services(value: str) -> list[str]:
    services = value.split(",")
    if not services or any(s not in SERVICES for s in services) or len(set(services)) != len(services):
        raise argparse.ArgumentTypeError("Select unique services from: " + ",".join(SERVICES))
    return services


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Defaults create no Docker resources (dry run).\n"
            "--run creates temporary isolated containers and volumes, inheriting source limits.\n"
            "Requires Linux, host Python 3.10+, local Docker CLI/socket, and existing Nexora images."
        ),
    )
    parser.add_argument("--version", action="version", version="Nexora Docker capacity test " + TOOL_VERSION)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="Create isolated lab and execute the capacity test")
    mode.add_argument("--dry-run", action="store_true", help="Only show the plan (default, no Docker access)")
    parser.add_argument("--services", type=parse_services, default=list(SERVICES))
    parser.add_argument("--alert-storm", action="store_true", help="Run only an isolated synthetic alert/outbox/Celery test")
    parser.add_argument("--alert-counts", type=parse_alert_counts, default=[500, 1000, 5000])
    parser.add_argument("--alert-stage-seconds", type=int, default=300)
    parser.add_argument("--alert-rps", type=float, default=2.0)
    parser.add_argument("--alert-concurrency", type=int, default=2)
    parser.add_argument("--alert-generator-cpus", type=float, default=0.20)
    parser.add_argument("--alert-generator-memory-mib", type=int, default=256)
    rate = parser.add_mutually_exclusive_group()
    rate.add_argument("--stages", type=parse_csv_ints, default=[5, 20, 50])
    rate.add_argument("--rps", type=int)
    for name, typ, default in (
        ("--stage-seconds", int, 120), ("--warmup-seconds", int, 15), ("--baseline-seconds", int, 10),
        ("--cooldown-seconds", int, 10), ("--concurrency", int, 8), ("--sample-interval", float, 2.0),
        ("--timeout-seconds", float, 5.0), ("--rows", int, 10000), ("--redis-keys", int, 10000),
        ("--objects", int, 32), ("--object-bytes", int, 262144), ("--series", int, 10000),
        ("--history-points", int, 30), ("--interfaces", int, 48), ("--snmp-targets", int, 16),
        ("--max-p95-ms", float, 1000), ("--max-error-percent", float, 1), ("--min-rate-percent", float, 90),
        ("--min-host-available-percent", float, 10), ("--max-container-memory-percent", float, 95),
        ("--max-host-cpu-percent", float, 80), ("--host-cpu-stop-samples", int, 5),
        ("--generator-cpus", float, 2.0), ("--generator-memory-mib", int, 1024),
    ):
        flags = (name, "--duration") if name == "--stage-seconds" else (name,)
        parser.add_argument(*flags, type=typ, default=default)
    parser.add_argument("--output-dir", type=Path)
    args = parser.parse_args(argv)
    for key, (low, high) in _LIMITS.items():
        if not low <= getattr(args, key) <= high:
            parser.error(f"--{key.replace('_', '-')} must be from {low} to {high}")
    if args.rps is not None:
        if not 1 <= args.rps <= 1000:
            parser.error("--rps must be from 1 to 1000")
        args.stages = [args.rps]
    if args.alert_generator_memory_mib != 256:
        parser.error("--alert-generator-memory-mib is fixed at 256 for alert-storm mode")
    if args.alert_storm:
        if args.services not in (list(SERVICES), ["netops"]):
            parser.error("--alert-storm is a focused NetOps-only lab; omit --services or select netops")
        args.services = ["netops"]
        if args.baseline_seconds < 10:
            parser.error("--baseline-seconds must be at least 10 with --alert-storm to collect host CPU samples")
        if args.sample_interval > 2.0:
            parser.error("--sample-interval must be at most 2 seconds with --alert-storm")
        if args.max_host_cpu_percent > 80 or args.host_cpu_stop_samples > 5:
            parser.error("--alert-storm safety stop cannot be weaker than 80% host CPU for 5 samples")
        if args.min_host_available_percent < 10 or args.max_container_memory_percent > 95:
            parser.error("--alert-storm memory stops require host free memory >=10% and container memory <=95%")
    return args


def evaluate_stage(summary: dict, args: argparse.Namespace, rate: int) -> dict:
    failures: list[str] = []
    evaluated: dict[str, dict] = {}
    for service in args.services:
        sample = summary.get("scenarios", {}).get(service)
        if not sample:
            failures.append(service + ":MISSING_WORKLOAD_RESULT")
            continue
        completed, successes, errors, dropped = sample.get("completed", 0), sample.get("successful", 0), sample.get("errors", 0), sample.get("dropped", 0)
        actual_rate = sample.get("success_rps", successes / max(args.stage_seconds, 0.001))
        err_pct = errors * 100 / completed if completed else 100
        p95 = sample.get("latency_ms", {}).get("p95")
        conds = [c for ok, c in (
            (not successes, "NO_SUCCESSFUL_REQUESTS"), (err_pct > args.max_error_percent, "ERROR_THRESHOLD"),
            (p95 is None or p95 > args.max_p95_ms, "LATENCY_THRESHOLD"),
            (actual_rate < rate * args.min_rate_percent / 100, "REQUESTED_RATE_NOT_REACHED"),
            (bool(dropped), "GENERATOR_DROPPED_REQUESTS"),
        ) if ok]
        evaluated[service] = {"passed": not conds, "reasons": conds, "success_rps": actual_rate, "error_percent": round(err_pct, 3), "p95_ms": p95}
        failures.extend(service + ":" + c for c in conds)
    return {"passed": not failures, "failures": failures, "scenarios": evaluated}


def evaluate_alert_stage(summary: dict, args: argparse.Namespace, alert_count: int) -> dict:
    api, outbox = summary.get("api", {}), summary.get("outbox", {})
    completed, successful, errors = int(api.get("completed", 0) or 0), int(api.get("successful", 0) or 0), int(api.get("errors", 0) or 0)
    err_pct = errors * 100 / completed if completed else 100.0
    success_rps, p95_ms, drained_s = float(api.get("success_rps", 0) or 0), api.get("latency_ms", {}).get("p95"), outbox.get("drained_seconds")
    failures = [c for bad, c in (
        (summary.get("status") != "passed" or api.get("status") != "passed", "ALERT_API_WORKLOAD_FAILED"),
        (err_pct > args.max_error_percent, "ALERT_API_ERROR_THRESHOLD"),
        (p95_ms is None or p95_ms > args.max_p95_ms, "ALERT_API_LATENCY_THRESHOLD"),
        (successful == 0 or success_rps < args.alert_rps * args.min_rate_percent / 100, "ALERT_API_RATE_NOT_REACHED"),
        (bool(int(api.get("dropped", 0) or 0)), "ALERT_API_GENERATOR_DROPPED_REQUESTS"),
        (int(outbox.get("total", -1)) != alert_count, "ALERT_OUTBOX_TOTAL_MISMATCH"),
        (int(outbox.get("succeeded", 0) or 0) != alert_count, "ALERT_OUTBOX_NOT_DRAINED"),
        (any(int(outbox.get(k, 0) or 0) for k in ("pending", "processing", "failed")), "ALERT_OUTBOX_HAS_UNFINISHED_OR_FAILED_ROWS"),
        (drained_s is None or drained_s > args.alert_stage_seconds + 60, "ALERT_OUTBOX_DRAIN_TIMEOUT"),
        (bool(outbox.get("monitor_error")), "ALERT_OUTBOX_MONITOR_FAILED"),
    ) if bad]
    return {
        "passed": not failures, "failures": failures, "alert_count": alert_count,
        "api_success_rps": success_rps, "api_error_percent": round(err_pct, 3), "api_p95_ms": p95_ms,
        "outbox_drained_seconds": drained_s, "outbox_tasks_completed": int(outbox.get("succeeded", 0) or 0),
    }


def pause(seconds: float, stopped: threading.Event) -> None:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and not stopped.wait(min(0.5, max(0, deadline - time.monotonic()))):
        pass


def host_cpu_samples_for_phase(output: Path, phase: str) -> list[float]:
    path = output / "host-stats.csv"
    if not path.exists():
        return []
    values: list[float] = []
    with path.open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            if row.get("phase") == phase and row.get("cpu_busy_percent"):
                try:
                    values.append(float(row["cpu_busy_percent"]))
                except (TypeError, ValueError):
                    continue
    return values


def run_job(lab: CapacityLab, job: str, config: dict, stopped: threading.Event, output: Path, timeout: float) -> dict:
    from lab import docker
    container_id = lab.create_runner(job)
    process = subprocess.Popen(["docker", "start", "--attach", "--interactive", container_id], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    deadline, first_input = time.monotonic() + timeout, json.dumps(config)
    while True:
        try:
            stdout, _stderr = process.communicate(input=first_input, timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            first_input = None
            if stopped.is_set() or time.monotonic() >= deadline:
                try:
                    docker("stop", "--time", "2", container_id, timeout=8)
                except DockerError:
                    pass
                process.kill()
                process.communicate(timeout=5)
                raise DockerError("WORKLOAD_STOPPED:" + job)
    lines = stdout.strip().splitlines()
    if process.returncode != 0:
        try:
            failed = json.loads(lines[-1])
        except (ValueError, IndexError):
            failed = {"status": "failed", "error": "WORKLOAD_PROCESS_FAILED"}
        if isinstance(failed, dict):
            (output / (job + ".json")).write_text(json.dumps(failed, ensure_ascii=False, indent=2), encoding="utf-8")
            if isinstance(failed.get("error"), str):
                code = failed["error"].split(":", 1)[0]
                if code.replace("_", "").isalnum():
                    raise DockerError(f"WORKLOAD_FAILED:{job}:{code}")
        raise DockerError("WORKLOAD_FAILED:" + job)
    try:
        summary = json.loads(lines[-1])
    except (ValueError, IndexError) as exc:
        raise DockerError("INVALID_WORKLOAD_SUMMARY:" + job) from exc
    if not isinstance(summary, dict):
        raise DockerError("INVALID_WORKLOAD_SUMMARY:" + job)
    (output / (job + ".json")).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def write_report(output: Path, report: dict) -> None:
    (output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    alert_mode = report.get("mode") == "alert_storm"
    if alert_mode:
        lines = ["# Nexora 告警风暴隔离压测", "", "状态：" + report.get("status", "unknown"), "",
                 "范围：只在内部隔离网络和独立测试数据库中处理 run ID 标记的合成告警。", "",
                 "| 合成告警数 | API p95（ms） | API 成功 RPS | 队列排空（秒） | 结果 | 原因 |", "| ---: | ---: | ---: | ---: | --- | --- |"]
        for st in report.get("stages", []):
            ev = st.get("evaluation", {})
            lines.append(f"| {st['alert_count']} | {ev.get('api_p95_ms') or '不可用'} | {ev.get('api_success_rps', 0):.2f} | {ev.get('outbox_drained_seconds') or '未排空'} | {'通过' if ev.get('passed') else '失败'} | {'; '.join(ev.get('failures', []))} |")
        lines += ["", f"最高通过告警数：{report.get('highest_passing_alert_count')}", "", "workspace 发送分支在测试容器中通过显式环境开关禁用；不调用真实通知渠道。"]
    else:
        lines = ["# Nexora Docker 容量测试", "", "状态：" + report.get("status", "unknown"), "",
                 "范围：独立测试实例、指定合成数据和混合负载；结论仅适用于本次条件。", "",
                 "| 档位（每场景 RPS） | 阈值结果 | 原因 |", "| --- | --- | --- |"]
        for st in report.get("stages", []):
            ev = st.get("evaluation", {})
            lines.append(f"| {st['rps_per_scenario']} | {'通过' if ev.get('passed') else '失败'} | {'; '.join(ev.get('failures', []))} |")
        if report.get("warmups"):
            lines += ["", "## 预热结果", "", "| 档位（每场景 RPS） | 预热秒数 | 状态 |", "| --- | ---: | --- |"]
            lines += [f"| {w['rps_per_scenario']} | {w['duration_seconds']} | {w.get('workloads', {}).get('status', 'unknown')} |" for w in report["warmups"]]
        lines += ["", f"最高通过档位（RPS/场景）：{report.get('highest_passing_rps_per_scenario')}", "", "该档位不是生产最大容量，也不代表长期保留全部业务数据的内存需求。"]
    lines += ["", "## 运行时限额", "", "| 来源容器 | CPU 核数上限 | 内存硬限制（字节） |", "| --- | --- | --- |"]
    lines += [f"| {i['name']} | {i.get('cpu_limit_cores') or '无显式配额'} | {i.get('memory_limit_bytes') or '无显式硬限制'} |" for i in report.get("source_inventory", {}).values()]
    lines += ["", "## 诊断", "", *("- " + r for r in report.get("diagnostics", []))]
    cd = report.get("container_diagnostics", {})
    if cd:
        lines += ["", "## 测试容器退出信息", "", "| 服务 | 状态 | 退出码 | OOM |", "| --- | --- | --- | --- |"]
        lines += [f"| {svc} | {s.get('status')} | {s.get('exit_code')} | {s.get('oom_killed')} |" for svc, s in cd.items() if isinstance(s, dict)]
        lines += ["", "清理前捕获的脱敏日志尾部见 report.json 的 container_diagnostics 字段。"]
    resources = report.get("resources", {})
    lines += ["", "## 资源峰值", "", "| 容器 | CPU 峰值（%） | 内存峰值（字节） | CPU 限流（秒） | OOM | 重启 |", "| --- | --- | --- | --- | --- | --- |"]
    for name, s in resources.get("containers", {}).items():
        if s.get("role") == "source":
            continue
        phases = list(s.get("phases", {}).values())
        cpus = [p["cpu_max_percent"] for p in phases if p.get("cpu_max_percent") is not None]
        mems = [p["memory_max_bytes"] for p in phases if p.get("memory_max_bytes") is not None]
        thrs = [p["cpu_throttled_seconds"] for p in phases if p.get("cpu_throttled_seconds") is not None]
        lines.append(f"| {name} | {f'{max(cpus):.2f}' if cpus else '不可用'} | {str(max(mems)) if mems else '不可用'} | {f'{sum(thrs):.3f}' if thrs else '不可用'} | {s.get('oom_events', '?')} | {s.get('restart_delta', '?')} |")
    lines += [
        "", "关键指标缺失：" + json.dumps(resources.get("critical_missing_metrics", []), ensure_ascii=False),
        "", "其他未提供指标：" + json.dumps(resources.get("optional_missing_metrics", []), ensure_ascii=False),
        "", "清理：" + ("完成" if report.get("cleanup", {}).get("complete") else "有残留，请检查 report.json 的 cleanup 字段"),
        "", "## 口径与限制", "", *("- " + item for item in report.get("limitations", [])),
    ]
    (output / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


_CAPACITY_LIMITATIONS = [
    "使用与源容器相同的镜像及 CPU/内存/PID 限额；独立数据和网络，未复制生产持久化数据。",
    "API 查询、SQL、缓存、对象、时序及模拟 SNMP 是明确的数据集；未覆盖所有后台作业、AI、PAM 和真实设备延迟。",
    "测试实例与源实例共享宿主机；原业务、生成器、cAdvisor 和 Docker API 开销可能影响结果。",
    "Grafana 用测试管理员鉴权调用数据源查询，未覆盖浏览器渲染和生产认证代理链。",
    "NetOps 保留数据库连接池/worker 参数，测试 API 使用本地存储模式；S3 对象路径单独施压。",
    "SNMP 模拟设备固定响应规模，未覆盖真实网络丢包、不同厂商或 SNMPv3 加密开销。",
    "时序历史和对象规模是合成数据；长期保留、压缩、持久化维护和内存增长需增加数据量与持续时间。",
    "只读 socket proxy 的允许 API 用于 cAdvisor；未开放 Docker 写权限，未将 socket 挂载到负载生成器。",
    "阶段通过仅说明本次数据/档位/SLO通过；工具不修改限额，也不自动断言生产容量足够。",
]
_ALERT_LIMITATIONS = [
    "所有告警、事件和 workspace outbox 行只写入 run ID 专属的临时 PostgreSQL 数据库；真实告警库与数据卷不连接。",
    "测试网络使用 Docker internal 且清空代理环境，无法访问外网；workspace 通知消费由环境开关短路，不调用 webhook、邮件或聊天平台。",
    "隔离克隆及负载生成器均施加 CPU/内存上限；宿主机 CPU、可用内存、OOM、退出和人工信号会触发停止及仅清理本次标签资源。",
    "合成事件直接写入隔离数据库；测试覆盖告警列表/摘要读取和 PostgreSQL outbox→独立 Redis→Celery Worker→状态落库，不执行告警规则求值、事件归并或真实通知供应商网络 I/O。",
    "隔离实例与现有容器共享宿主机，宿主机剩余资源、磁盘 I/O 和 PostgreSQL 行为仍可能影响现有服务；结果只适用于本次 VM 和运行条件。",
]


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    print("Nexora isolated Docker capacity test " + TOOL_VERSION, flush=True)
    if args.alert_storm:
        print(f"Scenario: isolated alert API + outbox/Celery drain\nAlert batches: {args.alert_counts}; {args.alert_rps:g} API RPS, {args.alert_concurrency} clients, {args.alert_stage_seconds}s per batch\nSafety stop: host CPU >= {args.max_host_cpu_percent:g}% for {args.host_cpu_stop_samples} samples; sample interval {args.sample_interval:g}s\nPreflight: host CPU maximum < {ALERT_PRETEST_HOST_CPU_LIMIT_PERCENT:g}% across at least 3 samples; test clone quota <= 0.77 CPU plus runner <= 0.20 CPU", flush=True)
    else:
        print(f"Scenarios: {', '.join(args.services)}\nStages: {args.stages} RPS PER scenario; {args.stage_seconds}s each; warmup {args.warmup_seconds}s\nDataset: {args.rows} DB rows, {args.redis_keys} keys, {args.series} series x {args.history_points} points, {args.snmp_targets} SNMP devices x {args.interfaces} interfaces, {args.objects} objects x {args.object_bytes} bytes", flush=True)
    if not args.run:
        print("DRY RUN: no Docker access or resources created. Pass --run to execute.")
        return 0
    if sys.platform != "linux":
        print("[ERROR] Execute --run on the Linux Docker deployment host.", file=sys.stderr)
        return 2
    from metrics import MetricsCollector

    run_id = uuid.uuid4().hex
    output = (args.output_dir or Path("/tmp") / f"nexora-capacity-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{run_id[:8]}").resolve()
    if output.exists() and any(output.iterdir()):
        print("[ERROR] Output directory must be empty to preserve existing reports.", file=sys.stderr)
        return 2
    output.mkdir(parents=True, exist_ok=True)
    stopped, reasons = threading.Event(), []

    def request_stop(reason: str) -> None:
        if reason not in reasons:
            reasons.append(reason)
            print("[STOP] " + reason, flush=True)
        stopped.set()

    prior_handlers = {n: signal.signal(n, lambda num, _f: request_stop("SIGNAL_" + str(num))) for n in (signal.SIGINT, signal.SIGTERM)}
    dataset = (
        {"rows": 100, "redis_keys": 100, "objects": 1, "object_bytes": 1024, "series": 100, "history_points": 2, "interfaces": 1}
        if args.alert_storm else
        {"rows": args.rows, "redis_keys": args.redis_keys, "objects": args.objects, "object_bytes": args.object_bytes, "series": args.series, "history_points": args.history_points, "interfaces": args.interfaces}
    )
    lab = CapacityLab(
        run_id, output, args.services, dataset, args.snmp_targets,
        args.alert_generator_cpus if args.alert_storm else args.generator_cpus,
        (args.alert_generator_memory_mib if args.alert_storm else args.generator_memory_mib) * 1024**2,
        stopped.is_set, alert_storm=args.alert_storm,
    )
    collector = None
    report: dict = {
        "tool_version": TOOL_VERSION, "run_id": run_id, "status": "incomplete",
        "mode": "alert_storm" if args.alert_storm else "capacity", "scope": "isolated_synthetic_capacity_test",
        "requested_services": ["netops", "alert-storm"] if args.alert_storm else args.services,
        "dataset": dataset, "snmp_targets": args.snmp_targets,
        "thresholds": {
            "p95_ms": args.max_p95_ms, "error_percent": args.max_error_percent,
            "minimum_success_rate_percent": args.min_rate_percent,
            "host_cpu_percent": args.max_host_cpu_percent, "host_cpu_consecutive_samples": args.host_cpu_stop_samples,
            "pretest_host_cpu_max_percent": ALERT_PRETEST_HOST_CPU_LIMIT_PERCENT,
            "host_available_memory_percent": args.min_host_available_percent,
            "container_memory_percent": args.max_container_memory_percent,
        },
        "warmups": [], "stages": [], "diagnostics": [],
        "limitations": list(_ALERT_LIMITATIONS if args.alert_storm else _CAPACITY_LIMITATIONS),
    }
    if args.alert_storm:
        report["alert_storm_config"] = {
            "alert_counts": args.alert_counts, "stage_seconds": args.alert_stage_seconds,
            "api_rps": args.alert_rps, "api_concurrency": args.alert_concurrency,
            "generator_cpu_cores": args.alert_generator_cpus,
            "generator_memory_bytes": args.alert_generator_memory_mib * 1024**2,
        }
    try:
        print("[SETUP] Inspecting source images and effective limits...", flush=True)
        host = lab.discover()
        report["host_configuration"] = {k: v for k, v in host.items() if k != "socket_path"}
        report["source_inventory"] = lab.inventory()
        collector = MetricsCollector(
            {i["Id"]: metadata(i, s, "source") for s, i in lab.sources.items()}, output,
            interval=args.sample_interval, socket_path=host["socket_path"], stop_callback=request_stop,
            min_host_available_percent=args.min_host_available_percent,
            max_container_memory_percent=args.max_container_memory_percent,
            max_host_cpu_percent=args.max_host_cpu_percent, host_cpu_stop_samples=args.host_cpu_stop_samples,
        )
        lab.on_container = collector.add_container
        collector.set_phase("setup")
        collector.start()
        if args.alert_storm:
            collector.set_phase("pretest-host-baseline")
            print("[BASELINE] Checking host CPU headroom before creating isolated clones...", flush=True)
            pause(args.baseline_seconds, stopped)
            b_cpu = host_cpu_samples_for_phase(output, "pretest-host-baseline")
            report["pretest_host_cpu_baseline"] = {"samples": len(b_cpu), "maximum_percent": max(b_cpu) if b_cpu else None, "limit_percent": ALERT_PRETEST_HOST_CPU_LIMIT_PERCENT}
            if stopped.is_set():
                raise DockerError("HOST_CPU_BASELINE_STOPPED")
            if len(b_cpu) < 3:
                raise DockerError("HOST_CPU_BASELINE_METRICS_UNAVAILABLE")
            if max(b_cpu) >= ALERT_PRETEST_HOST_CPU_LIMIT_PERCENT:
                request_stop("host_cpu_baseline_above_pretest_threshold")
                raise DockerError("HOST_CPU_BASELINE_TOO_HIGH")
        print("[SETUP] Creating owned internal network and isolated test volumes...", flush=True)
        lab.build(host)
        config = {**lab.runner_config(), "concurrency": args.concurrency, "timeout_seconds": args.timeout_seconds}
        collector.set_phase("prepare")
        print("[PREPARE] Seeding synthetic data and test account...", flush=True)
        report["prepare"] = run_job(lab, "prepare", config, stopped, output, 900)
        collector.set_phase("preflight")
        report["preflight"] = run_job(lab, "check-preflight", config, stopped, output, 120)
        collector.set_phase("baseline")
        print("[BASELINE] Sampling all source and lab containers...", flush=True)
        pause(args.baseline_seconds, stopped)
        if args.alert_storm:
            stage_cfg = {**config, "services": ["netops", "alert-storm"], "alert_count": 0, "duration_seconds": args.alert_stage_seconds, "rps": args.alert_rps, "concurrency": args.alert_concurrency}
            workers_started, report["seeds"] = False, []
            for idx, alert_count in enumerate(args.alert_counts):
                if stopped.is_set():
                    break
                measured = {**stage_cfg, "alert_count": alert_count}
                collector.set_phase(f"seed-alerts-{alert_count}")
                print(f"[SEED] Creating {alert_count} run-scoped alerts and workspace outbox rows", flush=True)
                report["seeds"].append({"alert_count": alert_count, "result": run_job(lab, f"seed-alertstorm-{idx}", measured, stopped, output, 120)})
                if not workers_started:
                    collector.set_phase("start-alert-workers")
                    print("[WORKERS] Starting isolated Redis relay and bounded Celery consumers", flush=True)
                    lab.start_alert_workers()
                    workers_started = True
                collector.set_phase(f"alert-stage-{alert_count}")
                print(f"[STAGE] {alert_count} alerts; {args.alert_rps:g} API RPS for {args.alert_stage_seconds}s", flush=True)
                summary = run_job(lab, f"alertstorm-{idx}", measured, stopped, output, args.alert_stage_seconds + args.timeout_seconds * 2 + 90)
                evaluation = evaluate_alert_stage(summary, args, alert_count)
                report["stages"].append({"alert_count": alert_count, "duration_seconds": args.alert_stage_seconds, "workloads": summary, "evaluation": evaluation})
                print("[STAGE RESULT] " + ("PASS" if evaluation["passed"] else "FAIL"), flush=True)
                collector.set_phase(f"cooldown-alerts-{alert_count}")
                pause(args.cooldown_seconds, stopped)
                if not evaluation["passed"]:
                    report["diagnostics"] += evaluation["failures"]
                    print("[STOP RAMP] A queue, API, or resource threshold failed; higher alert counts will not run.", flush=True)
                    break
        else:
            for idx, rate in enumerate(args.stages):
                if stopped.is_set():
                    break
                if args.warmup_seconds:
                    collector.set_phase(f"warmup-{rate}")
                    print(f"[WARMUP] {rate} RPS per scenario", flush=True)
                    warmup = run_job(lab, f"run-warmup-{idx}", {**config, "duration_seconds": args.warmup_seconds, "rps": rate}, stopped, output, args.warmup_seconds + args.timeout_seconds * 2 + 30)
                    report["warmups"].append({"rps_per_scenario": rate, "duration_seconds": args.warmup_seconds, "workloads": warmup})
                    if warmup.get("status") != "passed":
                        err = warmup.get("error")
                        code = err if isinstance(err, str) and err.replace("_", "").isalnum() and len(err) <= 80 else "WARMUP_NOT_PASSED"
                        raise DockerError(f"WORKLOAD_FAILED:run-warmup-{idx}:{code}")
                collector.set_phase(f"stage-{rate}")
                print(f"[STAGE] {rate} RPS per scenario for {args.stage_seconds}s", flush=True)
                summary = run_job(lab, f"run-stage-{idx}", {**config, "duration_seconds": args.stage_seconds, "rps": rate}, stopped, output, args.stage_seconds + args.timeout_seconds * 2 + 30)
                evaluation = evaluate_stage(summary, args, rate)
                report["stages"].append({"rps_per_scenario": rate, "duration_seconds": args.stage_seconds, "workloads": summary, "evaluation": evaluation})
                print("[STAGE RESULT] " + ("PASS" if evaluation["passed"] else "FAIL"), flush=True)
                collector.set_phase(f"cooldown-{rate}")
                pause(args.cooldown_seconds, stopped)
                if not evaluation["passed"]:
                    report["diagnostics"] += evaluation["failures"]
                    print("[STOP RAMP] A threshold failed; higher stages will not run.", flush=True)
                    break
        if not stopped.is_set():
            collector.set_phase("verification")
            report["verification"] = run_job(lab, "check-final", config, stopped, output, 120)
        report["status"] = "aborted" if stopped.is_set() else ("passed" if report["stages"] and all(s["evaluation"]["passed"] for s in report["stages"]) else "failed")
    except (DockerError, OSError, RuntimeError, ValueError) as exc:
        report["status"] = "aborted" if stopped.is_set() else "incomplete"
        report["diagnostics"].append(str(exc) if isinstance(exc, DockerError) else type(exc).__name__)
        print("[ERROR] " + report["diagnostics"][-1], file=sys.stderr, flush=True)
    finally:
        if collector:
            try:
                collector.set_phase("cleanup")
                collector.stop()
                report["resources"] = collector.summary()
            except Exception:
                report["status"] = "incomplete"
                report["diagnostics"].append("METRIC_COLLECTION_FINALIZATION_FAILED")
        report["diagnostics"] += reasons
        if report["status"] != "passed":
            try:
                report["container_diagnostics"] = lab.failure_diagnostics()
            except Exception:
                report["diagnostics"].append("CONTAINER_DIAGNOSTIC_COLLECTION_FAILED")
        print("[CLEANUP] Removing only resources labelled with this run ID...", flush=True)
        try:
            report["cleanup"] = lab.cleanup()
        except Exception:
            report["cleanup"] = {"complete": False, "errors": ["CLEANUP_FINALIZATION_FAILED"], "resource_prefix": lab.prefix}
        if not report["cleanup"]["complete"]:
            report["status"] = "incomplete"
        pass_key = "alert_count" if args.alert_storm else "rps_per_scenario"
        high_key = "highest_passing_alert_count" if args.alert_storm else "highest_passing_rps_per_scenario"
        passing = [s[pass_key] for s in report["stages"] if s["evaluation"]["passed"]]
        report[high_key] = max(passing) if passing else None
        for sample in report.get("resources", {}).get("containers", {}).values():
            if sample.get("role") == "lab" and (sample.get("oom_events", 0) or sample.get("restart_delta", 0)):
                report["status"] = "failed"
                report["diagnostics"].append("TEST_CONTAINER_OOM_OR_RESTART:" + sample.get("service", "unknown"))
            if sample.get("role") == "generator":
                for phase, data in sample.get("phases", {}).items():
                    if phase.startswith("stage-") and (data.get("cpu_max_percent") or 0) >= args.generator_cpus * 85:
                        report["diagnostics"].append("GENERATOR_CPU_MAY_LIMIT_RATE:" + phase)
        if report.get("resources", {}).get("critical_missing_metrics") and report["status"] == "passed":
            report["status"] = "incomplete"
            report["diagnostics"].append("MISSING_CRITICAL_RESOURCE_METRICS")
        if report["status"] in ("aborted", "incomplete"):
            report[high_key] = None
        write_report(output, report)
        for num, handler in prior_handlers.items():
            signal.signal(num, handler)
        print(f"[RESULT] {report['status'].upper()}\nReport: {output / 'report.md'}\nJSON: {output / 'report.json'}", flush=True)
    return 0 if report["status"] == "passed" else 1 if report["status"] == "failed" else 2


if __name__ == "__main__":
    raise SystemExit(main())
