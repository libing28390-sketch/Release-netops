"""capacity.py — Capacity Planning API."""
from __future__ import annotations
import logging
import math
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, HTTPException, Query
from core.rbac import require_permission
from database import fetch_interface_data, get_db_connection
from services.forecast_engine import ForecastEngine, calculate_capacity_score
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate
logger = logging.getLogger(__name__)
router = APIRouter()
_VIRTUAL_PREFIXES = ('lo', 'loopback', 'vl', 'vlan', 'tu', 'tunnel')
_TABLE_COLUMNS_CACHE: dict[str, set[str]] = {}

def _utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _get_table_columns(conn, table: str) -> set[str]:
    cached = _TABLE_COLUMNS_CACHE.get(table)
    if cached is not None:
        return cached
    try:
        rows = conn.execute("SELECT column_name FROM information_schema.columns WHERE table_name = ?", (table,)).fetchall()
        cols = {r['column_name'] for r in rows} if rows else set()
        if cols:
            _TABLE_COLUMNS_CACHE[table] = cols
        return cols
    except Exception:
        logger.warning("Failed to inspect PostgreSQL columns for table %s", table, exc_info=True)
        return set()

def _device_scope_sql(conn, user: dict, alias: str = 'd') -> tuple[str, list]:
    scope = allowed_resource_scope(conn, user, 'asset', 'view')
    dev_pred, dev_params = device_scope_predicate(scope, device_alias=alias)
    clauses: list[str] = []
    params: list = []
    if dev_pred:
        clauses.append(dev_pred)
        params.extend(dev_params)
    if scope.tenant_id:
        clauses.append(f"{alias}.tenant_id = ?")
        params.append(scope.tenant_id)
    return (" AND ".join(clauses) if clauses else "TRUE"), params

def _rollup_util_cols(conn) -> tuple[str, str]:
    cols = _get_table_columns(conn, 'interface_telemetry_1m')
    in_c = 'max_bw_in_pct' if 'max_bw_in_pct' in cols else ('avg_bw_in_pct' if 'avg_bw_in_pct' in cols else 'avg_in_util')
    out_c = 'max_bw_out_pct' if 'max_bw_out_pct' in cols else ('avg_bw_out_pct' if 'avg_bw_out_pct' in cols else 'avg_out_util')
    return in_c, out_c

def _build_interface_forecast_entry(
    engine: ForecastEngine, name: str, series: list[float], *, cpu: float, mem: float,
    errs: int, discards: int, pkts: int, trends_dates: list[str], forecast_dates: list[str],
) -> dict:
    loss_rate = discards / pkts if pkts > 0 else 0.0
    pred = engine.predict_interface_capacity(series, forecast_days=30)
    cur_p95 = series[-1] if series else 0.0
    score, risk = calculate_capacity_score(cpu_util=cpu, mem_util=mem, intf_p95=cur_p95, err_count=errs, discard_count=discards, packet_loss_rate=loss_rate)
    h_raw, h_smooth = pred["history_raw"], pred["history_smoothed"]
    trends = [
        {"date": d, "avg_in_util": (rv := h_raw[i] if i < len(h_raw) else 0.0), "avg_out_util": (sv := h_smooth[i] if i < len(h_smooth) else 0.0), "peak_in_util": rv, "peak_out_util": sv}
        for i, d in enumerate(trends_dates)
    ]
    return {
        "interface_name": name, "current_p95_util": round(cur_p95, 2), "trends": trends,
        "forecast_30d": [{"date": d, "predicted_util": v} for d, v in zip(forecast_dates, pred["predictions"])],
        "slope": pred["slope"], "r2": pred["r2"], "trend_confidence": pred["trend_confidence"],
        "days_to_80": pred["days_to_80"], "days_to_95": pred["days_to_95"], "risk_level": risk,
        "capacity_score": score, "packet_loss_rate": round(loss_rate * 100, 4),
        "error_count": errs, "discard_count": discards,
    }

@router.get('/capacity/overview')
def capacity_overview(user=require_permission("asset", "view")):
    """Overall capacity dashboard: top utilized interfaces, devices with high CPU/memory."""
    conn = get_db_connection()
    try:
        scope_sql, scope_params = _device_scope_sql(conn, user, alias='d')
        rows = conn.execute(
            f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.status, d.cpu_usage, d.memory_usage, d.uptime, d.model "
            f"FROM devices d WHERE d.status = 'online' AND {scope_sql} ORDER BY d.cpu_usage DESC NULLS LAST",
            tuple(scope_params),
        ).fetchall()
        devices = [dict(r) for r in rows]
        high_cpu = [d for d in devices if (d['cpu_usage'] or 0) >= 80]
        high_mem = [d for d in devices if (d['memory_usage'] or 0) >= 80]
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        rcols = _get_table_columns(conn, 'interface_telemetry_raw')
        ic = 'bw_in_pct' if 'bw_in_pct' in rcols else 'avg_in_util'
        oc = 'bw_out_pct' if 'bw_out_pct' in rcols else 'avg_out_util'
        sc = 'speed_mbps' if 'speed_mbps' in rcols else 'bandwidth_mbps'
        dev_ids = [d['id'] for d in devices]
        hot = []
        if dev_ids:
            hot = conn.execute(
                f"SELECT t.device_id, t.interface_name, AVG(COALESCE(t.{ic}, 0)) AS avg_in_util, AVG(COALESCE(t.{oc}, 0)) AS avg_out_util, "
                f"MAX(COALESCE(t.{ic}, 0)) AS peak_in_util, MAX(COALESCE(t.{oc}, 0)) AS peak_out_util, MAX(COALESCE(t.{sc}, 0)) AS bandwidth_mbps "
                f"FROM interface_telemetry_raw t WHERE t.ts >= ? AND t.device_id = ANY(?) GROUP BY t.device_id, t.interface_name "
                f"HAVING AVG(COALESCE(t.{ic}, 0)) > 50 OR AVG(COALESCE(t.{oc}, 0)) > 50 "
                f"ORDER BY GREATEST(MAX(COALESCE(t.{ic}, 0)), MAX(COALESCE(t.{oc}, 0))) DESC LIMIT 20",
                (cutoff, dev_ids),
            ).fetchall()
        dev_map = {d['id']: d['hostname'] for d in devices}
        total = len(devices)
        return {
            'total_devices': total,
            'avg_cpu': round(sum(d['cpu_usage'] or 0 for d in devices) / max(total, 1), 1),
            'avg_memory': round(sum(d['memory_usage'] or 0 for d in devices) / max(total, 1), 1),
            'high_cpu_count': len(high_cpu), 'high_memory_count': len(high_mem),
            'high_cpu_devices': high_cpu[:10], 'high_memory_devices': high_mem[:10],
            'hot_interfaces': [{**dict(i), 'hostname': dev_map.get(i['device_id'], '')} for i in hot],
            'all_devices': devices,
        }
    finally:
        conn.close()

@router.get('/capacity/device/{device_id}/trend')
def device_capacity_trend(
    device_id: str,
    days: int = Query(default=30, ge=1, le=365),
    top_n: int = Query(default=5, ge=1, le=20),
    user=require_permission("asset", "view"),
):
    """Get daily P95 telemetry trend and forecasting for Top N busy interfaces plus chassis-level metrics."""
    conn = get_db_connection()
    try:
        scope_sql, scope_params = _device_scope_sql(conn, user, alias='d')
        dev_row = conn.execute(
            f"SELECT d.hostname, d.cpu_usage, d.memory_usage, COALESCE(d.ports_count, 0) AS ports_count, "
            f"COALESCE(d.ports_bandwidth_gbps, 0.0) AS ports_bandwidth_gbps, COALESCE(d.switching_capacity_gbps, 0.0) AS switching_capacity_gbps "
            f"FROM devices d WHERE d.id = ? AND {scope_sql}",
            tuple([device_id] + scope_params),
        ).fetchone()
        if not dev_row:
            raise HTTPException(status_code=404, detail='Device not found')
        dev = dict(dev_row)
        dev['interface_data'] = fetch_interface_data(conn, device_id)
        cpu_curr, mem_curr = float(dev['cpu_usage'] or 0), float(dev['memory_usage'] or 0)
        ports_count = int(dev['ports_count'] or 0)
        c_ports, c_switch = float(dev['ports_bandwidth_gbps'] or 0.0), float(dev['switching_capacity_gbps'] or 0.0)
        if dev['interface_data']:
            try:
                phys = [i for i in dev['interface_data'] if not i.get('name', '').lower().startswith(_VIRTUAL_PREFIXES)]
                if phys:
                    if ports_count <= 0:
                        ports_count = len(phys)
                    dyn_ports_gbps = sum(float(i.get('speed_mbps') or 0.0) for i in phys) / 1000.0
                    if dyn_ports_gbps > 0:
                        c_ports = dyn_ports_gbps
                    if c_switch <= 0 and c_ports > 0:
                        c_switch = c_ports * 2.0
            except Exception as exc:
                logger.warning("Failed to parse interface_data for dynamic specs: %s", exc)
        if c_ports > 0 and c_switch > 0:
            max_fwd = min(c_ports, c_switch / 2.0)
            oversub = (2.0 * c_ports) / c_switch
            is_blocking = oversub > 1.0
            bottleneck = "Backplane Capacity" if (c_switch / 2.0) < c_ports else "Ports Speed"
        else:
            max_fwd, oversub, is_blocking, bottleneck = (c_ports if c_ports > 0 else 0.0), 1.0, False, "Ports Speed"
        now_utc = datetime.now(timezone.utc)
        cutoff = (now_utc - timedelta(days=days + 6)).isoformat()
        ic, oc = _rollup_util_cols(conn)
        # Push daily P95 and counters down into PostgreSQL instead of loading millions of 1m rows into Python.
        day_rows = conn.execute(
            f"SELECT substr(ts_minute, 1, 10) AS day, interface_name, "
            f"percentile_cont(0.95) WITHIN GROUP (ORDER BY COALESCE({ic}, 0)::double precision) AS p95_in, "
            f"percentile_cont(0.95) WITHIN GROUP (ORDER BY COALESCE({oc}, 0)::double precision) AS p95_out, "
            f"SUM(COALESCE(err_delta_sum, 0)) AS errs, SUM(COALESCE(discard_delta_sum, 0)) AS discards, "
            f"SUM(COALESCE(in_pkts_sum, 0) + COALESCE(out_pkts_sum, 0)) AS pkts "
            f"FROM interface_telemetry_1m WHERE device_id = ? AND ts_minute >= ? "
            f"GROUP BY 1, 2",
            (device_id, cutoff),
        ).fetchall()
        intf_day_p95: dict[str, dict[str, float]] = defaultdict(dict)
        intf_stats = defaultdict(lambda: {"errs": 0, "discards": 0, "pkts": 0})
        for r in day_rows:
            intf, day = r["interface_name"], r["day"]
            intf_day_p95[intf][day] = max(float(r["p95_in"] or 0.0), float(r["p95_out"] or 0.0))
            st = intf_stats[intf]
            st["errs"] += int(r["errs"] or 0); st["discards"] += int(r["discards"] or 0); st["pkts"] += int(r["pkts"] or 0)
        today = now_utc.date()
        date_list = [(today - timedelta(days=i)).isoformat() for i in range(days + 5, -1, -1)]
        intf_p95: dict[str, list[float]] = {}
        for intf, dmap in intf_day_p95.items():
            ser: list[float] = []
            for d in date_list:
                ser.append(dmap[d] if d in dmap else (ser[-1] if ser else 0.0))
            intf_p95[intf] = ser
        chassis_series: list[float] = []
        if max_fwd > 0 and day_rows:
            ch_rows = conn.execute(
                "WITH per_min AS ("
                "  SELECT ts_minute, SUM(GREATEST(COALESCE(avg_in_bps, 0), COALESCE(avg_out_bps, 0))) AS total_bps "
                "  FROM interface_telemetry_1m WHERE device_id = ? AND ts_minute >= ? GROUP BY ts_minute"
                ") "
                "SELECT substr(ts_minute, 1, 10) AS day, "
                "percentile_cont(0.95) WITHIN GROUP (ORDER BY total_bps::double precision) AS p95_bps "
                "FROM per_min GROUP BY 1",
                (device_id, cutoff),
            ).fetchall()
            ch_by_day = {r["day"]: min(100.0, max(0.0, (float(r["p95_bps"] or 0.0) * 1e-9 / max_fwd) * 100.0)) for r in ch_rows}
            for d in date_list:
                chassis_series.append(ch_by_day[d] if d in ch_by_day else (chassis_series[-1] if chassis_series else 0.0))
        else:
            chassis_series = [0.0] * len(date_list)
        top_intfs = [it[1] for it in sorted(((sum(s) / len(s) if s else 0.0, k) for k, s in intf_p95.items()), reverse=True)[:top_n]]
        engine = ForecastEngine()
        trends_dates = date_list[-30:]
        forecast_dates = [(now_utc + timedelta(days=i)).strftime('%Y-%m-%d') for i in range(1, 31)]
        results = [
            _build_interface_forecast_entry(
                engine, "Chassis-Level Capacity (整机接口容量)", chassis_series, cpu=cpu_curr, mem=mem_curr,
                errs=sum(s["errs"] for s in intf_stats.values()), discards=sum(s["discards"] for s in intf_stats.values()),
                pkts=sum(s["pkts"] for s in intf_stats.values()), trends_dates=trends_dates, forecast_dates=forecast_dates,
            )
        ]
        for intf in top_intfs:
            st = intf_stats[intf]
            results.append(_build_interface_forecast_entry(
                engine, intf, intf_p95[intf], cpu=cpu_curr, mem=mem_curr,
                errs=st["errs"], discards=st["discards"], pkts=st["pkts"], trends_dates=trends_dates, forecast_dates=forecast_dates,
            ))
        return {
            'device_id': device_id, 'hostname': dev['hostname'] or '', 'cpu_usage': cpu_curr, 'memory_usage': mem_curr,
            'chassis_spec': {
                "ports_count": ports_count, "ports_bandwidth_gbps": round(c_ports, 3), "switching_capacity_gbps": round(c_switch, 3),
                "oversubscription_ratio": round(oversub, 2), "max_forwarding_capacity_gbps": round(max_fwd, 3),
                "is_blocking": is_blocking, "bottleneck_type": bottleneck,
            },
            'interfaces': results,
        }
    finally:
        conn.close()

@router.get('/capacity/forecast')
def capacity_forecast_all(user=require_permission("asset", "view")):
    """Get capacity forecast summary for all devices based on P95, CPU, MEM, errors, and discards."""
    conn = get_db_connection()
    try:
        scope_sql, scope_params = _device_scope_sql(conn, user, alias='d')
        devices = conn.execute(
            f"SELECT d.id, d.hostname, d.ip_address, d.platform, d.cpu_usage, d.memory_usage "
            f"FROM devices d WHERE d.status = 'online' AND {scope_sql}",
            tuple(scope_params),
        ).fetchall()
        if not devices:
            return {'total_warnings': 0, 'critical_count': 0, 'warning_count': 0, 'items': []}
        dev_ids = [d['id'] for d in devices]
        now_utc = datetime.now(timezone.utc)
        ic, oc = _rollup_util_cols(conn)
        # Compute 24h per-interface P95 and average directly inside PostgreSQL.
        dev_intf: dict[str, dict[str, tuple[float, float]]] = defaultdict(dict)
        for r in conn.execute(
            f"SELECT device_id, interface_name, "
            f"GREATEST("
            f"  percentile_cont(0.95) WITHIN GROUP (ORDER BY COALESCE({ic}, 0)::double precision),"
            f"  percentile_cont(0.95) WITHIN GROUP (ORDER BY COALESCE({oc}, 0)::double precision)"
            f") AS p95_util, "
            f"AVG((COALESCE({ic}, 0)::double precision + COALESCE({oc}, 0)::double precision) / 2.0) AS avg_util "
            f"FROM interface_telemetry_1m WHERE ts_minute >= ? AND device_id = ANY(?) "
            f"GROUP BY device_id, interface_name",
            ((now_utc - timedelta(days=1)).isoformat(), dev_ids),
        ).fetchall():
            dev_intf[r["device_id"]][r["interface_name"]] = (float(r["p95_util"] or 0.0), float(r["avg_util"] or 0.0))
        dev_stats: dict[str, dict[str, dict[str, int]]] = defaultdict(dict)
        for r in conn.execute(
            "SELECT device_id, interface_name, SUM(COALESCE(err_delta_sum, 0)) AS errs, SUM(COALESCE(discard_delta_sum, 0)) AS discards, "
            "SUM(COALESCE(in_pkts_sum, 0) + COALESCE(out_pkts_sum, 0)) AS pkts "
            "FROM interface_telemetry_1m WHERE ts_minute >= ? AND device_id = ANY(?) GROUP BY device_id, interface_name",
            ((now_utc - timedelta(days=7)).isoformat(), dev_ids),
        ).fetchall():
            dev_stats[r["device_id"]][r["interface_name"]] = {"errs": int(r["errs"] or 0), "discards": int(r["discards"] or 0), "pkts": int(r["pkts"] or 0)}
        warnings = []
        for dev in devices:
            did, cpu, mem = dev['id'], float(dev['cpu_usage'] or 0), float(dev['memory_usage'] or 0)
            min_score, worst_risk, worst_name, worst_p95, worst_avg = 100, "healthy", "N/A", 0.0, 0.0
            reasons = ([f"CPU usage is {cpu}%"] if cpu >= 80.0 else []) + ([f"Memory usage is {mem}%"] if mem >= 80.0 else [])
            intfs = dev_intf.get(did, {})
            if intfs:
                for intf, (cur_p95, cur_avg) in intfs.items():
                    st = dev_stats.get(did, {}).get(intf, {"errs": 0, "discards": 0, "pkts": 0})
                    loss_rate = st["discards"] / st["pkts"] if st["pkts"] > 0 else 0.0
                    score, risk = calculate_capacity_score(cpu_util=cpu, mem_util=mem, intf_p95=cur_p95, err_count=st["errs"], discard_count=st["discards"], packet_loss_rate=loss_rate)
                    if score < min_score:
                        min_score, worst_risk, worst_name, worst_p95, worst_avg = score, risk, intf, cur_p95, cur_avg
            else:
                # Devices without interface telemetry still need CPU/memory risk scoring.
                score, risk = calculate_capacity_score(cpu_util=cpu, mem_util=mem, intf_p95=0.0, err_count=0, discard_count=0, packet_loss_rate=0.0)
                if score < min_score:
                    min_score, worst_risk = score, risk
            if worst_p95 >= 75.0:
                reasons.append(f"Interface {worst_name} P95 is {round(worst_p95, 1)}%")
            if min_score < 90:
                warnings.append({
                    'device_id': did, 'hostname': dev['hostname'], 'ip_address': dev['ip_address'], 'platform': dev['platform'],
                    'cpu': cpu, 'memory': mem, 'peak_link_util': round(worst_p95, 1), 'avg_link_util': round(worst_avg, 1),
                    'risk_level': worst_risk, 'capacity_score': min_score,
                    'reasons': reasons or [f"Capacity score is {min_score}"], 'worst_interface': worst_name,
                })
        warnings.sort(key=lambda w: ({"critical": 0, "high": 1, "warning": 2}.get(w['risk_level'], 3), w['capacity_score']))
        return {
            'total_warnings': len(warnings),
            'critical_count': sum(1 for w in warnings if w['risk_level'] == 'critical'),
            'warning_count': sum(1 for w in warnings if w['risk_level'] in ('warning', 'high')),
            'items': warnings,
        }
    finally:
        conn.close()
