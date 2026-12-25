"""Plain-language 4-stage SNMP scrape health diagnostic for a managed device."""
from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any, Mapping

from services.metric_provider import MetricQueryError, VictoriaMetricsMetricProvider

_MODULE_DISPLAY_NAMES: dict[str, str] = {
    "generic_ifmib_interface_std": "通用接口 (IF-MIB)",
    "generic_ifmib_interface_core": "通用接口高频核心 (IF-MIB Core)",
    "generic_ifmib_interface_meta": "通用接口低频元数据 (IF-MIB Meta)",
    "generic_ifmib_interface_64": "通用高速接口 (64-bit)",
    "generic_system_std": "系统基础信息",
    "huawei_common_std": "华为通用硬件/接口",
    "h3c_comware_std": "华三 Comware 通用",
    "cisco_ios_std": "思科 IOS 通用",
    "ruijie_common_std": "锐捷通用",
    "wireless_ac_std": "无线 AC 控制器",
}


def _safe_float(value: Any) -> float | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _escape_prom_label(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "")


def _format_bytes(num_bytes: float | None) -> str:
    if num_bytes is None:
        return "—"
    if num_bytes >= 1024 * 1024:
        return f"{num_bytes / (1024 * 1024):.2f} MB"
    if num_bytes >= 1024:
        return f"{num_bytes / 1024:.1f} KB"
    return f"{int(num_bytes)} B"


def _module_label(module_key: str) -> str:
    return _MODULE_DISPLAY_NAMES.get(module_key, module_key or "默认模块")


def _build_diagnosis(
    modules: list[dict[str, Any]],
    engine: dict[str, float | None],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build 4 human-readable stages and a plain-Chinese bottleneck verdict."""
    failed_modules = [m for m in modules if m["up"] == 0]
    timeout_failed = [m for m in failed_modules if (m["timeout_ratio_pct"] or 0.0) >= 90.0]
    fast_failed = [m for m in failed_modules if (m["timeout_ratio_pct"] or 0.0) < 90.0]
    slow_modules = [
        m for m in modules
        if m["up"] == 1 and ((m["timeout_ratio_pct"] or 0.0) >= 70.0 or (m["duration_s"] or 0.0) >= 5.0)
    ]
    flapping_modules = [m for m in modules if m["up"] == 1 and (m["availability_1h_pct"] or 100.0) < 98.0]

    max_duration = max((m["duration_s"] for m in modules if m["duration_s"] is not None), default=None)
    max_ratio = max((m["timeout_ratio_pct"] for m in modules if m["timeout_ratio_pct"] is not None), default=None)
    max_samples = max((m["samples"] for m in modules if m["samples"] is not None), default=None)
    max_bytes = max((m["response_bytes"] for m in modules if m["response_bytes"] is not None), default=None)
    min_avail = min((m["availability_1h_pct"] for m in modules if m["availability_1h_pct"] is not None), default=None)

    pkt_p95_ms = (engine["packet_rtt_p95_s"] * 1000.0) if engine.get("packet_rtt_p95_s") is not None else None
    retry_pct = engine.get("udp_retry_pct")
    in_flight = engine.get("in_flight")
    size_exceeded = engine.get("max_scrape_size_errors_1h") or 0.0
    fallbacks = engine.get("walk_fallbacks_1h") or 0.0
    truncated = engine.get("walk_truncated_1h") or 0.0

    # Stage 1: Connectivity & Auth
    if fast_failed:
        s1_status = "error"
        s1_summary = f"{len(fast_failed)} 个模块快速失败（未到超时即被拒绝），疑似凭据/ACL/UDP 161 异常。"
    elif failed_modules:
        s1_status = "warn"
        s1_summary = f"{len(failed_modules)} 个模块当前采集失败（超时为主），建议同时确认管理网连通性。"
    elif flapping_modules:
        s1_status = "warn"
        s1_summary = f"当前在线，但近 1 小时存在间歇失败（最低可用率 {min_avail:.1f}%）。"
    else:
        s1_status = "ok"
        s1_summary = f"全部 {len(modules)} 个采集模块均正常连通并通过 SNMP 认证。"
    s1_metric = f"在线 {len(modules) - len(failed_modules)} / {len(modules)} 模块"

    # Stage 2: Single-packet RTT & Link quality
    if (retry_pct is not None and retry_pct >= 5.0) or (pkt_p95_ms is not None and pkt_p95_ms >= 200.0):
        s2_status = "error"
        s2_summary = "单包响应偏慢或 UDP 重传率偏高，说明链路丢包或设备控制面 CPU 繁忙。"
    elif (retry_pct is not None and retry_pct >= 1.0) or (pkt_p95_ms is not None and pkt_p95_ms >= 80.0):
        s2_status = "warn"
        s2_summary = "单包延迟或重传率略有升高，高峰期可能拖慢整轮采集。"
    elif pkt_p95_ms is None and retry_pct is None:
        s2_status = "unknown"
        s2_summary = "暂无全局单包 RTT 样本（采集器刚启动或尚无抓取流量）。"
    else:
        s2_status = "ok"
        s2_summary = "单包往返延迟低、UDP 重传极少，管理网链路与设备应答健康。"
    s2_parts: list[str] = []
    if pkt_p95_ms is not None:
        s2_parts.append(f"单包 P95 {pkt_p95_ms:.0f}ms")
    if retry_pct is not None:
        s2_parts.append(f"重传 {retry_pct:.2f}%")
    s2_metric = " · ".join(s2_parts) if s2_parts else "暂无样本"

    # Stage 3: Full Walk & Payload volume
    if timeout_failed or (max_ratio is not None and max_ratio >= 90.0):
        s3_status = "error"
        s3_summary = f"整表采集已撞到超时上限（最高耗时 {max_duration:.1f}s，占比 {max_ratio:.0f}%）。"
    elif slow_modules:
        s3_status = "warn"
        s3_summary = f"{len(slow_modules)} 个模块采集偏慢（最高 {max_duration:.1f}s，占比 {max_ratio or 0:.0f}%）。"
    else:
        s3_status = "ok"
        s3_summary = "整表 Walk 耗时充裕，远低于超时上限，样本量与响应体均在安全区间。"
    s3_metric = (
        f"最慢 {max_duration:.2f}s · 样本 {int(max_samples or 0)} · {_format_bytes(max_bytes)}"
        if max_duration is not None else "暂无样本"
    )

    # Stage 4: Collector engine & protocol quirks
    if size_exceeded > 0:
        s4_status = "error"
        s4_summary = f"近 1 小时触发 {int(size_exceeded)} 次响应体超限错误，单次采集返回数据过大被截断。"
    elif fallbacks > 0 or truncated > 0 or (in_flight is not None and in_flight >= 80):
        s4_status = "warn"
        s4_summary = "采集器存在 GETBULK 回退、行数截断或较高并发，可能拉长老旧设备采集时间。"
    else:
        s4_status = "ok"
        s4_summary = "采集引擎并发平稳，无响应体超限、无截断或异常回退。"
    s4_metric = f"并发 {int(in_flight or 0)} · 回退 {int(fallbacks)} · 截断 {int(truncated)}"

    stages = [
        {"stage_no": 1, "key": "connectivity", "title": "网络与认证连通", "status": s1_status, "summary": s1_summary, "metric_text": s1_metric},
        {"stage_no": 2, "key": "packet_rtt", "title": "单包响应与链路", "status": s2_status, "summary": s2_summary, "metric_text": s2_metric},
        {"stage_no": 3, "key": "walk_volume", "title": "整表采集与数据量", "status": s3_status, "summary": s3_summary, "metric_text": s3_metric},
        {"stage_no": 4, "key": "collector_engine", "title": "采集器引擎压力", "status": s4_status, "summary": s4_summary, "metric_text": s4_metric},
    ]

    # Plain-language verdict (pick highest-severity real bottleneck)
    if fast_failed:
        names = "、".join(_module_label(m["module"]) for m in fast_failed[:3])
        verdict = {
            "level": "error",
            "bottleneck_stage": 1,
            "headline": f"卡在第 ① 阶段（连接 / 认证被拒）：{names} 快速失败",
            "plain_reason": "采集器发包后很快收到失败结果（远未达到超时时间），说明不是设备慢，而是根本没连上或 SNMP 认证没通过。",
            "steps": [
                "核对设备档案中绑定的 SNMP Community（v2c）或 SNMPv3 用户名、认证/加密算法与密码是否和设备配置完全一致。",
                "检查设备 SNMP ACL 与沿途防火墙，确认已放行 Nexora 采集器 IP 访问设备的 UDP 161 端口。",
                "点击左侧「系统与 LLDP」标签做一次实时只读探测，确认设备管理 IP 当前可达。",
            ],
        }
    elif timeout_failed:
        worst = max(timeout_failed, key=lambda m: m["duration_s"] or 0.0)
        is_large_table = (worst["samples"] or 0) >= 3000 or (worst["response_bytes"] or 0) >= 512 * 1024
        verdict = {
            "level": "error",
            "bottleneck_stage": 3,
            "headline": f"卡在第 ③ 阶段（整表采集超时）：{_module_label(worst['module'])} 耗时 {worst['duration_s']:.1f}s 撞到 {worst['timeout_s']:.0f}s 上限",
            "plain_reason": (
                "该设备接口/指标数量较多，一次完整 Walk 还没拉完就撞到了超时上限，导致本次采集被强制中断。"
                if is_large_table
                else "采集一直在等设备回包直到超时；数据量并不算巨大，通常是设备控制面 CPU 繁忙、管理网丢包或老设备不兼容 GETBULK 导致。"
            ),
            "steps": (
                [
                    "在「采集计划」中将该设备的抓取超时适当调大（例如 30s → 45s），并拉大重型模块的采样周期（如 60s → 120s）。",
                    "如该设备端口数量极多（如核心框式交换机），建议拆分接口与硬件模块分别采集，避免单次 Walk 过大。",
                    "观察下方「单包 RTT 与重传率」，若重传率同步升高需一并排查管理网丢包。",
                ]
                if is_large_table
                else [
                    "登录设备查看控制面 CPU 利用率（如 display cpu-usage），确认是否被 SNMP/日志/路由震荡打满。",
                    "排查管理网到设备的 Ping 丢包与延迟（UDP 161 丢包会触发多次重传，直接把耗时拉爆）。",
                    "如为老旧设备（如早期 VRP 5.x / Comware 5），检查是否因不支持大批量 GETBULK 导致逐条慢速扫描。",
                ]
            ),
        }
    elif slow_modules:
        worst = max(slow_modules, key=lambda m: m["duration_s"] or 0.0)
        is_large_table = (worst["samples"] or 0) >= 3000 or (worst["response_bytes"] or 0) >= 512 * 1024
        if is_large_table:
            verdict = {
                "level": "warn",
                "bottleneck_stage": 3,
                "headline": f"第 ③ 阶段偏慢（数据量大）：{_module_label(worst['module'])} 耗时 {worst['duration_s']:.1f}s（{int(worst['samples'] or 0)} 样本 / {_format_bytes(worst['response_bytes'])}）",
                "plain_reason": "采集目前仍能成功，但该设备接口或指标体量较大，单次 Walk 轮次多，已经消耗了较多超时预算。",
                "steps": [
                    "在「采集计划」中为该设备适当放宽采集间隔（如 60s 调为 120s）或调高超时上限，避免高峰期偶发超时。",
                    "优先保留核心业务模块，关闭不需要的高基数扩展表采集。",
                ],
            }
        else:
            verdict = {
                "level": "warn",
                "bottleneck_stage": 2,
                "headline": f"第 ② 阶段偏慢（设备应答慢 / 链路重传）：{_module_label(worst['module'])} 仅 {int(worst['samples'] or 0)} 样本却耗时 {worst['duration_s']:.1f}s",
                "plain_reason": "返回的数据量不大，但耗时长，说明瓶颈不在数据体量，而在「设备回包速度慢」或「管理网链路存在延迟/丢包」。",
                "steps": [
                    "检查该设备管理面 CPU 与 SNMP 进程占用，确认设备未处于高负载状态。",
                    "测试 Nexora 服务器到该设备管理 IP 的 ICMP 延迟与丢包率，排查跨广域网或防火墙限速问题。",
                    "若「采集器引擎压力」显示 GETBULK 回退次数持续上升，说明设备固件对批量抓取支持较差。",
                ],
            }
    elif flapping_modules:
        worst = min(flapping_modules, key=lambda m: m["availability_1h_pct"] or 100.0)
        verdict = {
            "level": "warn",
            "bottleneck_stage": 2,
            "headline": f"存在间歇性抖动：{_module_label(worst['module'])} 近 1 小时可用率 {worst['availability_1h_pct']:.1f}%",
            "plain_reason": "当前这次抓取成功了，但过去 1 小时内出现过失败，通常是周期性链路丢包、设备短暂高负载或并发高峰引起。",
            "steps": [
                "打开「监控大盘 → 05 SNMP 采集健康」，选择当前站点与设备，查看近 1 小时耗时曲线是否出现周期性尖刺。",
                "检查是否有集中巡检/配置备份任务与 SNMP 采集在同一秒并发打到该设备，建议错峰调度。",
            ],
        }
    else:
        verdict = {
            "level": "ok",
            "bottleneck_stage": None,
            "headline": f"全部 4 个阶段均健康，采集速度正常（最慢 {max_duration or 0:.2f}s）",
            "plain_reason": f"该设备下 {len(modules)} 个 SNMP 采集模块全部在线，耗时远低于超时上限，近 1 小时可用率 {min_avail or 100:.1f}%。",
            "steps": [
                "当前无需额外排查；如需查看更长周期趋势，可打开「监控大盘 → 05 SNMP 采集健康」并按站点/设备名筛选。",
            ],
        }

    return stages, verdict


def diagnose_device_scrape_health(
    device: Mapping[str, Any],
    *,
    provider: VictoriaMetricsMetricProvider | None = None,
) -> dict[str, Any]:
    """Query VictoriaMetrics for one managed device and return plain-Chinese 4-stage diagnostics."""
    device_id = str(device.get("id") or "").strip()
    asset_id = str(device.get("asset_id") or "").strip()
    hostname = str(device.get("hostname") or "").strip()
    ip_address = str(device.get("ip_address") or "").strip()
    evaluated_at = datetime.now(timezone.utc)

    vm = provider or VictoriaMetricsMetricProvider()
    selector_parts = ['job="network_snmp"']
    if asset_id:
        selector_parts.append(f'asset_id="{_escape_prom_label(asset_id)}"')
    elif ip_address:
        selector_parts.append(f'instance="{_escape_prom_label(ip_address)}"')
    else:
        return {
            "device_id": device_id,
            "hostname": hostname,
            "ip_address": ip_address,
            "status": "not_scheduled",
            "message": "该设备未配置管理 IP 或资产编号，无法匹配采集健康数据。",
            "stages": [],
            "verdict": None,
            "modules": [],
            "engine": {},
            "evaluated_at": evaluated_at.isoformat(),
        }
    sel = ",".join(selector_parts)

    def _query_vec(expr: str) -> list[Any]:
        return vm.query_instant(expr, evaluated_at=evaluated_at)

    def _query_scalar(expr: str) -> float | None:
        try:
            rows = _query_vec(expr)
        except MetricQueryError:
            return None
        return _safe_float(rows[0].value) if rows else None

    try:
        up_rows = _query_vec(f"up{{{sel}}}")
        # Fallback to instance match if asset_id had no series (e.g. legacy target)
        if not up_rows and asset_id and ip_address:
            sel = f'job="network_snmp",instance="{_escape_prom_label(ip_address)}"'
            up_rows = _query_vec(f"up{{{sel}}}")
    except MetricQueryError as exc:
        return {
            "device_id": device_id,
            "hostname": hostname,
            "ip_address": ip_address,
            "status": "unavailable",
            "message": f"无法连接时序库 VictoriaMetrics 查询采集健康数据（{exc}），请检查监控底座服务状态。",
            "stages": [],
            "verdict": None,
            "modules": [],
            "engine": {},
            "evaluated_at": evaluated_at.isoformat(),
        }

    if not up_rows:
        return {
            "device_id": device_id,
            "hostname": hostname,
            "ip_address": ip_address,
            "status": "not_scheduled",
            "message": "时序库中尚未找到该设备的 SNMP 采集记录。请先到「采集计划」确认该设备已启用并发布，等待 1 个采集周期后再诊断。",
            "stages": [],
            "verdict": None,
            "modules": [],
            "engine": {},
            "evaluated_at": evaluated_at.isoformat(),
        }

    def _by_module(expr: str) -> dict[str, float]:
        try:
            rows = _query_vec(expr)
        except MetricQueryError:
            return {}
        out: dict[str, float] = {}
        for sample in rows:
            mod = str(sample.labels.get("snmp_module") or "")
            val = _safe_float(sample.value)
            if val is not None:
                out[mod] = val
        return out

    duration_map = _by_module(f"scrape_duration_seconds{{{sel}}}")
    timeout_map = _by_module(f"scrape_timeout_seconds{{{sel}}}")
    samples_map = _by_module(f"scrape_samples_scraped{{{sel}}}")
    bytes_map = _by_module(f"scrape_response_size_bytes{{{sel}}}")
    avail_map = _by_module(f"100 * avg_over_time(up{{{sel}}}[1h])")

    modules: list[dict[str, Any]] = []
    seen: set[str] = set()
    for sample in up_rows:
        mod = str(sample.labels.get("snmp_module") or "")
        if mod in seen:
            continue
        seen.add(mod)
        up_val = int(round(sample.value))
        dur = duration_map.get(mod)
        timeout = timeout_map.get(mod)
        ratio = (100.0 * dur / timeout) if (dur is not None and timeout and timeout > 0) else None
        modules.append({
            "module": mod,
            "module_label": _module_label(mod),
            "up": up_val,
            "duration_s": round(dur, 3) if dur is not None else None,
            "timeout_s": round(timeout, 1) if timeout is not None else None,
            "timeout_ratio_pct": round(ratio, 1) if ratio is not None else None,
            "samples": int(round(samples_map[mod])) if mod in samples_map else None,
            "response_bytes": int(round(bytes_map[mod])) if mod in bytes_map else None,
            "availability_1h_pct": round(avail_map[mod], 1) if mod in avail_map else None,
        })
    modules.sort(key=lambda m: (m["up"], -(m["duration_s"] or 0.0)))

    engine: dict[str, float | None] = {
        "packet_rtt_p95_s": _query_scalar("histogram_quantile(0.95, sum by (le) (rate(snmp_packet_duration_seconds_bucket[5m])))"),
        "collection_p95_s": _query_scalar("histogram_quantile(0.95, sum by (le) (rate(snmp_collection_duration_seconds_bucket[5m])))"),
        "udp_retry_pct": _query_scalar("100 * sum(rate(snmp_packet_retries_total[5m])) / clamp_min(sum(rate(snmp_packets_total[5m])), 1e-6)"),
        "in_flight": _query_scalar("sum(snmp_request_in_flight)"),
        "max_scrape_size_errors_1h": _query_scalar("sum(increase(vm_promscrape_max_scrape_size_exceeded_errors_total[1h]))"),
        "walk_fallbacks_1h": _query_scalar("sum(increase(nexora_snmp_walk_fallbacks_total[1h]))"),
        "walk_truncated_1h": _query_scalar("sum(increase(nexora_snmp_walk_truncated_total[1h]))"),
    }

    stages, verdict = _build_diagnosis(modules, engine)
    return {
        "device_id": device_id,
        "hostname": hostname,
        "ip_address": ip_address,
        "status": verdict["level"],
        "message": verdict["headline"],
        "stages": stages,
        "verdict": verdict,
        "modules": modules,
        "engine": engine,
        "evaluated_at": evaluated_at.isoformat(),
    }
