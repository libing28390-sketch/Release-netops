#!/usr/bin/env python3
"""Idempotent full-module demo data seeder for Nexora (5 sites x 6 buildings x 3000 devices).

Usage (inside backend container or repo root with backend on PYTHONPATH):
    python scripts/seed_demo_showcase.py --dry-run
    python scripts/seed_demo_showcase.py --apply
    python scripts/seed_demo_showcase.py --cleanup

Safety guarantees:
- All created primary keys use the deterministic prefix ``demo-``.
- Never modifies or deletes existing users, licenses, settings, or non-``demo-`` rows.
- Uses RFC 1918 / RFC 2544 / RFC 5737 documentation/reserved IPs (10.200.x.x, 198.18.x.x, 203.0.113.x).
- Stores zero real passwords, tokens, SSH keys, or live credentials.
- Dynamically resolves ``admin`` user's ``tenant_id`` (fallback ``tenant-default``) so every module
  renders immediately after login.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import random
import sys
from typing import Any

# Ensure backend package imports work when run from repo root or /app/backend
_HERE = Path(__file__).resolve()
for _cand in (str(_HERE.parent.parent / "backend"), str(Path.cwd()), "/app/backend"):
    if os.path.isdir(_cand) and _cand not in sys.path:
        sys.path.insert(0, _cand)

from database.core import get_db_connection  # noqa: E402

PREFIX = "demo-"
SEED = 20261227

SITE_SPECS = [
    ("01", "DEMO-SH", "华东-上海张江数据中心", "CN", "上海市", "上海市", "浦东新区", "张江高科技园区科苑路88号", 31.2047, 121.5906),
    ("02", "DEMO-BJ", "华北-北京亦庄云计算中心", "CN", "北京市", "北京市", "大兴区", "亦庄经济技术开发区荣华中路12号", 39.7955, 116.5067),
    ("03", "DEMO-SZ", "华南-深圳前海枢纽中心", "CN", "广东省", "深圳市", "南山区", "前海深港合作区桂湾四路66号", 22.5219, 113.9045),
    ("04", "DEMO-CD", "西南-成都高新灾备中心", "CN", "四川省", "成都市", "武侯区", "高新区天府软件园G区18号", 30.5382, 104.0631),
    ("05", "DEMO-WH", "华中-武汉光谷核心节点", "CN", "湖北省", "武汉市", "洪山区", "光谷大道77号金融港B座", 30.4536, 114.4216),
]

BUILDING_NAMES = ("A栋核心机房楼", "B栋云计算楼", "C栋研发办公楼", "D栋汇聚枢纽楼", "E栋灾备存储楼", "F栋动力保障楼")

DEVICE_PROFILES = [
    # (role, platform, vendor, model, version, u_height, count_weight, port_prefix, port_count)
    ("core_switch", "h3c_comware", "H3C", "S10508X", "7.1.070", 8, 2, "HundredGigE1/0/", 8),
    ("core_switch", "huawei_vrpv8", "Huawei", "CE12804", "V200R022", 8, 1, "100GE1/0/", 8),
    ("router", "cisco_ios", "Cisco", "ASR-1001-X", "17.6.5", 1, 2, "TenGigabitEthernet0/0/", 4),
    ("firewall", "h3c_comware", "H3C", "SecPath F1090", "7.1.064", 1, 3, "GigabitEthernet1/0/", 4),
    ("agg_switch", "h3c_comware", "H3C", "S6850-56HF", "7.1.070", 1, 8, "Ten-GigabitEthernet1/0/", 4),
    ("agg_switch", "huawei_vrpv8", "Huawei", "CE6865-48S8CQ", "V200R021", 1, 6, "25GE1/0/", 4),
    ("access_switch", "h3c_comware", "H3C", "S5130S-52S-EI", "7.1.070", 1, 24, "GigabitEthernet1/0/", 3),
    ("access_switch", "huawei_vrp", "Huawei", "S5735-L48T4X-A", "V200R021", 1, 18, "GigabitEthernet0/0/", 3),
    ("access_switch", "ruijie_rgos", "Ruijie", "RG-S2915-48GT4MS", "12.5(1)", 1, 8, "GigabitEthernet0/", 3),
    ("wireless_ac", "h3c_comware", "H3C", "WX3540X", "7.1.064", 1, 2, "Ten-GigabitEthernet1/0/", 2),
    ("server", "linux", "Dell", "PowerEdge R750", "ESXi 8.0", 2, 16, "eno", 2),
    ("server", "linux", "HPE", "ProLiant DL380 Gen10", "Ubuntu 22.04", 2, 8, "ens", 2),
    ("storage", "linux", "Inspur", "AS5600G5", "V6.2", 2, 2, "eth", 2),
]

TOTAL_DEVICES = 3000
RACKS_PER_BUILDING = 5  # 5 sites * 6 buildings * 5 racks = 150 racks


def _table_exists(conn, table: str) -> bool:
    row = conn.execute("SELECT to_regclass(?)", (f"public.{table}",)).fetchone()
    return bool(row and row[0])


def _table_columns(conn, table: str) -> set[str]:
    rows = conn.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = ?",
        (table,),
    ).fetchall()
    return {r[0] for r in rows}


def _bulk_insert(conn, table: str, cols: list[str], rows: list[tuple[Any, ...]], conflict_clause: str = "ON CONFLICT DO NOTHING") -> int:
    if not rows or not _table_exists(conn, table):
        return 0
    existing_cols = _table_columns(conn, table)
    keep_idx = [i for i, c in enumerate(cols) if c in existing_cols]
    if not keep_idx:
        return 0
    use_cols = [cols[i] for i in keep_idx]
    quoted_cols = ", ".join(f'"{c}"' for c in use_cols)
    trimmed = [tuple(r[i] for i in keep_idx) for r in rows]
    # Execute in chunks of 500 via native psycopg2 cursor (execute_values emits bytes SQL).
    raw_pg = getattr(conn, "_conn", None)
    if raw_pg is not None and hasattr(raw_pg, "_conn"):
        raw_pg = raw_pg._conn
    if raw_pg is not None and hasattr(raw_pg, "cursor"):
        raw_cur = None
        try:
            from psycopg2.extras import execute_values
            raw_cur = raw_pg.cursor()
            sql = f'INSERT INTO "{table}" ({quoted_cols}) VALUES %s {conflict_clause}'
            for i in range(0, len(trimmed), 500):
                execute_values(raw_cur, sql, trimmed[i : i + 500], page_size=500)
            raw_cur.close()
            return len(trimmed)
        except Exception:
            if raw_cur is not None:
                try:
                    raw_cur.close()
                except Exception:
                    pass
            raise
    placeholders = ", ".join("?" for _ in use_cols)
    sql = f'INSERT INTO "{table}" ({quoted_cols}) VALUES ({placeholders}) {conflict_clause}'
    for r in trimmed:
        conn.execute(sql, r)
    return len(trimmed)


def _resolve_admin_context(conn) -> tuple[str, str, str]:
    tenant_id = "tenant-default"
    admin_id = ""
    admin_user = "admin"
    if _table_exists(conn, "users"):
        row = conn.execute(
            "SELECT id, username, COALESCE(tenant_id, '') FROM users WHERE username = 'admin' LIMIT 1"
        ).fetchone()
        if row:
            admin_id = str(row[0] or "")
            admin_user = str(row[1] or "admin")
            if str(row[2] or "").strip():
                tenant_id = str(row[2]).strip()
    if tenant_id == "tenant-default" and _table_exists(conn, "tenants"):
        trow = conn.execute("SELECT id FROM tenants ORDER BY id LIMIT 1").fetchone()
        if trow and str(trow[0] or "").strip():
            tenant_id = str(trow[0]).strip()
    return tenant_id, admin_id, admin_user


def _build_device_role_pool() -> list[tuple]:
    weighted: list[tuple] = []
    for p in DEVICE_PROFILES:
        weighted.extend([p] * p[6])
    return weighted


def cleanup_demo_data(conn) -> dict[str, int]:
    """Delete only rows tagged with ``demo-`` prefix in reverse dependency order."""
    targets: list[tuple[str, str]] = [
        ("ai_messages", "conversation_id LIKE 'demo-%' OR id LIKE 'demo-%'"),
        ("ai_diagnostic_cases", "id LIKE 'demo-%'"),
        ("ai_conversations", "id LIKE 'demo-%'"),
        ("ai_document", "id LIKE 'demo-%'"),
        ("ai_knowledge_base", "id LIKE 'demo-%'"),
        ("audit_events", "id LIKE 'demo-%'"),
        ("pam_sessions", "id LIKE 'demo-%'"),
        ("service_requests", "id LIKE 'demo-%'"),
        ("service_catalog_versions", "id LIKE 'demo-%'"),
        ("service_catalog_items", "id LIKE 'demo-%'"),
        ("incident_tickets", "id LIKE 'demo-%'"),
        ("monitoring_incidents", "id LIKE 'demo-%'"),
        ("change_orders", "id LIKE 'demo-%'"),
        ("scheduled_job_runs", "run_id LIKE 'demo-%' OR job_id LIKE 'demo-%'"),
        ("scheduled_jobs", "id LIKE 'demo-%'"),
        ("jobs", "id LIKE 'demo-%'"),
        ("compliance_findings", "id LIKE 'demo-%'"),
        ("compliance_rules", "id LIKE 'demo-%'"),
        ("config_drift_results", "id LIKE 'demo-%'"),
        ("config_compliance_scan_results", "id LIKE 'demo-%'"),
        ("config_compliance_rules", "id LIKE 'demo-%'"),
        ("config_backups", "id LIKE 'demo-%'"),
        ("config_backup_policies", "id LIKE 'demo-%'"),
        ("inspection_runs", "id LIKE 'demo-%'"),
        ("capacity_snapshots", "id LIKE 'demo-%'"),
        ("device_health_samples", "device_id LIKE 'demo-%'"),
        ("alert_maintenance_windows", "id LIKE 'demo-%'"),
        ("alert_events", "id LIKE 'demo-%'"),
        ("alarms", "id LIKE 'demo-%'"),
        ("alert_rules", "id LIKE 'demo-%'"),
        ("monitoring_collection_plans", "id LIKE 'demo-%'"),
        ("monitoring_collectors", "id LIKE 'demo-%'"),
        ("wan_link_current_status", "link_id LIKE 'demo-%'"),
        ("wan_link_sla_policies", "link_id LIKE 'demo-%'"),
        ("wan_links", "id LIKE 'demo-%'"),
        ("topology_edges", "id LIKE 'demo-%'"),
        ("topology_links", "id LIKE 'demo-%'"),
        ("topology_nodes", "id LIKE 'demo-%'"),
        ("ipam_current_endpoint_observations", "source_device_id LIKE 'demo-%'"),
        ("ipam_fhrp_group_vips", "id LIKE 'demo-%'"),
        ("ipam_fhrp_group_members", "id LIKE 'demo-%'"),
        ("ipam_fhrp_groups", "id LIKE 'demo-%'"),
        ("ipam_dhcp_leases", "id LIKE 'demo-%'"),
        ("ipam_vips", "id LIKE 'demo-%'"),
        ("ip_addresses", "id LIKE 'demo-%'"),
        ("ipam_pools", "id LIKE 'demo-%'"),
        ("prefixes", "id LIKE 'demo-%'"),
        ("vlan_business_bindings", "id LIKE 'demo-%'"),
        ("vlans", "id LIKE 'demo-%'"),
        ("ipam_vlan_groups", "id LIKE 'demo-%'"),
        ("ipam_asns", "id LIKE 'demo-%'"),
        ("ipam_aggregates", "id LIKE 'demo-%'"),
        ("ipam_route_targets", "id LIKE 'demo-%'"),
        ("ipam_rirs", "id LIKE 'demo-%'"),
        ("ipam_address_spaces", "id LIKE 'demo-%'"),
        ("vrfs", "id LIKE 'demo-%'"),
        ("odf_ports", "id LIKE 'demo-%'"),
        ("odf_trays", "id LIKE 'demo-%'"),
        ("odf_frames", "id LIKE 'demo-%'"),
        ("spatial_layout_items", "id LIKE 'demo-%'"),
        ("spatial_plans", "id LIKE 'demo-%'"),
        ("tag_assignments", "resource_id LIKE 'demo-%' OR tag_id LIKE 'demo-%'"),
        ("tag_definitions", "id LIKE 'demo-%'"),
        ("tag_categories", "code LIKE 'demo_%'"),
        ("interfaces", "id LIKE 'demo-%'"),
        ("rack_devices", "id LIKE 'demo-%'"),
        ("physical_assets", "id LIKE 'demo-%'"),
        ("devices", "id LIKE 'demo-%'"),
        ("device_types", "id LIKE 'demo-%'"),
        ("credentials", "id LIKE 'demo-%'"),
        ("racks", "id LIKE 'demo-%'"),
        ("rack_types", "id LIKE 'demo-%'"),
        ("locations", "id LIKE 'demo-%'"),
        ("sites", "id LIKE 'demo-%'"),
    ]
    deleted: dict[str, int] = {}
    for table, where in targets:
        if not _table_exists(conn, table):
            continue
        if table in ("service_catalog_versions", "service_catalog_items", "scheduled_job_runs"):
            # Published ITSM catalog versions and scheduled job runs are protected by immutable audit triggers.
            # Deactivate demo catalog items instead of bypassing database integrity triggers.
            if table == "service_catalog_items":
                cur = conn.execute("UPDATE service_catalog_items SET active = FALSE WHERE id LIKE 'demo-%'")
                deleted[f"{table}:deactivated"] = int(getattr(cur, "rowcount", 0) or 0)
            continue
        cur = conn.execute(f'DELETE FROM "{table}" WHERE {where}')
        deleted[table] = int(getattr(cur, "rowcount", 0) or 0)
    conn.commit()
    return {k: v for k, v in deleted.items() if v > 0}


def seed_demo_data(conn, *, dry_run: bool = False) -> dict[str, int]:
    rng = random.Random(SEED)
    now = datetime.now(timezone.utc).replace(microsecond=0)
    now_iso = now.isoformat()
    counts: dict[str, int] = {}

    tenant_id, admin_id, admin_user = _resolve_admin_context(conn)

    # 1. Sites (5), Buildings (30), Floors (30), Server Rooms (30), Racks (150), Spatial Plans (5)
    site_rows = []
    loc_rows = []
    rack_rows = []
    plan_rows = []
    plan_item_rows = []

    rack_meta: list[dict[str, Any]] = []
    building_meta: list[dict[str, Any]] = []

    for s_idx, (sid, scode, sname, country, prov, city, dist, addr, lat, lon) in enumerate(SITE_SPECS):
        site_id = f"{PREFIX}site-{sid}"
        site_rows.append((
            site_id, scode, sname, country, prov, city, dist,
            "演示值班主管", "400-000-0000", "demo@mynexora.cn", "Asia/Shanghai",
            f"[DEMO模拟] {addr}", "active", tenant_id, now_iso, now_iso,
        ))
        plan_id = f"{PREFIX}plan-{sid}"
        plan_rows.append((
            plan_id, tenant_id, site_id, None, "room", f"{sname}-核心机房布局",
            28.0, 18.0, 0.0, 0.0, "right_forward_up", 0.02, 0.0, "", 1400, 900, 1, 1, "active",
            now_iso, now_iso,
        ))
        site_rack_idx = 0
        for b_idx, bname in enumerate(BUILDING_NAMES, start=1):
            b_id = f"{PREFIX}bld-{sid}-{b_idx:02d}"
            f_id = f"{PREFIX}flr-{sid}-{b_idx:02d}"
            r_id = f"{PREFIX}rm-{sid}-{b_idx:02d}"
            b_code = f"{scode}-B{b_idx}"
            f_code = f"{b_code}-F2"
            r_code = f"{f_code}-R201"
            loc_rows.append((b_id, tenant_id, site_id, None, "building", b_code, f"{bname}", "active", 1, json.dumps({"demo": True, "lat": lat + b_idx * 0.0005, "lon": lon + b_idx * 0.0005}), now_iso, now_iso))
            loc_rows.append((f_id, tenant_id, site_id, b_id, "floor", f_code, f"{bname} 2F", "active", 1, json.dumps({"demo": True}), now_iso, now_iso))
            loc_rows.append((r_id, tenant_id, site_id, f_id, "server_room", r_code, f"{bname} 201机房", "active", 1, json.dumps({"demo": True}), now_iso, now_iso))
            building_meta.append({"site_id": site_id, "site_code": scode, "site_name": sname, "b_idx": b_idx, "b_id": b_id, "b_name": bname, "r_id": r_id, "r_name": f"{bname} 201机房"})

            for k in range(1, RACKS_PER_BUILDING + 1):
                rack_id = f"{PREFIX}rack-{sid}-{b_idx:02d}-{k:02d}"
                rack_code = f"{scode}-B{b_idx}-R{k:02d}"
                rack_name = f"{scode}-B{b_idx}-A{k:02d}"
                row_label = f"R{((b_idx - 1) // 2) + 1}"
                rack_rows.append((
                    rack_id, site_id, rack_code, rack_name, rack_name, sname, "2F", f"{bname} 201机房",
                    row_label, f"{bname} 201机房", row_label, 42, 0, 42, 8000, 8000, 0, 0.0, 1200, 0,
                    f"CZ-{(b_idx % 2) + 1}", "active", "bottom_first", "front_rear", 1, "[DEMO模拟] 标准42U机柜",
                    "[DEMO模拟] 演示机柜", "", 600, 1000, 1, r_id, "floor_standing", "",
                ))
                col = site_rack_idx % 10
                row_i = site_rack_idx // 10
                plan_item_rows.append((
                    f"{PREFIX}sli-{sid}-{site_rack_idx + 1:03d}", plan_id, "rack", rack_name,
                    rack_id, None, None, r_id,
                    round(-10.0 + col * 2.1, 2), 0.0, round(-6.0 + row_i * 3.4, 2),
                    0.6, 1.0, 2.0, 0.0, "floor", 1, json.dumps({"demo": True}), 1, now_iso, now_iso,
                ))
                rack_meta.append({
                    "rack_id": rack_id, "rack_name": rack_name, "site_id": site_id, "site_code": scode,
                    "site_name": sname, "b_idx": b_idx, "b_id": b_id, "b_name": bname, "r_id": r_id,
                    "r_name": f"{bname} 201机房", "row_label": row_label, "next_u": 1, "used_u": 0, "power_w": 0,
                })
                site_rack_idx += 1

    # 2. Credentials (4 redacted placeholders) + Device Types + Rack Types + Tags
    cred_rows = [
        (f"{PREFIX}cred-ssh-net", "DEMO-网络运维SSH凭据", "ssh", "demo_netops", "operator", "", "", "", "", now_iso, "", "", "", "", "", "", ""),
        (f"{PREFIX}cred-ssh-srv", "DEMO-服务器SSH凭据", "ssh", "demo_sysops", "operator", "", "", "", "", now_iso, "", "", "", "", "", "", ""),
        (f"{PREFIX}cred-snmp-ro", "DEMO-SNMPv2只读团体字", "snmp", "", "readonly", "", "", "", "demo-ro-placeholder", now_iso, "", "", "", "", "", "", ""),
        (f"{PREFIX}cred-snmp-v3", "DEMO-SNMPv3安全采集", "snmpv3", "demo_snmpv3", "readonly", "", "", "", "", now_iso, "", "authPriv", "SHA", "", "AES", "", ""),
    ]
    rack_type_rows = [
        (f"{PREFIX}rt-42u", "DEMO-标准42U机柜", "Generic", "R42-600x1000", 42, 600, 1000, 1200, 8000, 1, "front_rear", "[DEMO模拟] 42U标准网络/服务器机柜", now_iso, now_iso),
    ]
    dt_rows = []
    dt_id_by_key: dict[tuple[str, str], str] = {}
    for idx, (_role, _plat, vendor, model, _ver, u_h, _w, _pp, _pc) in enumerate(DEVICE_PROFILES):
        key = (vendor, model)
        if key in dt_id_by_key:
            continue
        dt_id = f"{PREFIX}dt-{idx + 1:02d}"
        dt_id_by_key[key] = dt_id
        dt_rows.append((
            dt_id, vendor, model, f"PN-DEMO-{idx + 1:03d}", u_h, _role, 1, "full",
            442, 480 if u_h <= 2 else 720, u_h * 44, 12.0 * u_h, "measured", "u_mount",
            model.lower().replace(" ", "_"), "", f"[DEMO模拟] {vendor} {model}", now_iso, now_iso,
            320 if _role == "core_switch" else 480 if _role == "server" else 120,
        ))
    tag_cat_rows = [
        ("demo_env", "Demo Environment", "演示环境", "[DEMO模拟] 环境分类", 1, 90, 0, 1),
        ("demo_tier", "Demo Tier", "业务等级", "[DEMO模拟] 等级分类", 1, 91, 0, 1),
    ]
    tag_def_rows = [
        (f"{PREFIX}tag-prod", "demo_env", "demo_env_prod", "Prod-Demo", "生产演示", "#10b981", "", "[DEMO模拟] 核心生产区", '["device"]', "demo_env", 10, "manual", 0, 1, 1, 0, now_iso, now_iso),
        (f"{PREFIX}tag-dr", "demo_env", "demo_env_dr", "DR-Demo", "灾备演示", "#0ea5e9", "", "[DEMO模拟] 容灾备份区", '["device"]', "demo_env", 20, "manual", 0, 1, 2, 0, now_iso, now_iso),
        (f"{PREFIX}tag-p1", "demo_tier", "demo_tier_p1", "Tier-1", "一级核心", "#ef4444", "", "[DEMO模拟] 一级核心设备", '["device"]', "demo_tier", 10, "manual", 0, 1, 1, 0, now_iso, now_iso),
        (f"{PREFIX}tag-p2", "demo_tier", "demo_tier_p2", "Tier-2", "二级汇聚", "#f59e0b", "", "[DEMO模拟] 二级汇聚设备", '["device"]', "demo_tier", 20, "manual", 0, 1, 2, 0, now_iso, now_iso),
        (f"{PREFIX}tag-p3", "demo_tier", "demo_tier_p3", "Tier-3", "三级接入", "#64748b", "", "[DEMO模拟] 三级接入/主机", '["device"]', "demo_tier", 30, "manual", 0, 1, 3, 0, now_iso, now_iso),
    ]

    # 2b. Resolve real device_types IDs (existing catalog rows win over demo-dt-* on UNIQUE(vendor, model)).
    if not dry_run and _table_exists(conn, "device_types"):
        _bulk_insert(conn, "device_types", ["id","vendor","model","part_number","u_height","device_role","is_full_depth","depth_class","width_mm","depth_mm","height_mm","weight_kg","dimension_status","default_mount_kind","model_family","catalog_key","description","created_at","updated_at","power_watts"], dt_rows)
        for existing_id, ex_vendor, ex_model in conn.execute("SELECT id, vendor, model FROM device_types").fetchall():
            dt_id_by_key[(str(ex_vendor or ""), str(ex_model or ""))] = str(existing_id)

    # 3. 3000 Devices + 3000 Physical Assets + Interfaces + Rack Placements + Tag Assignments
    role_pool = _build_device_role_pool()
    device_rows = []
    asset_rows = []
    iface_rows = []
    rack_dev_rows = []
    tag_assign_rows = []
    core_nodes_info: list[dict[str, Any]] = []
    rack_usage = {r["rack_id"]: r for r in rack_meta}
    # Index racks per building for balanced distribution (3000 / 30 = 100 devices/building, 20/rack)
    devices_per_site = TOTAL_DEVICES // len(SITE_SPECS)
    status_choices = ["online"] * 88 + ["warning"] * 7 + ["offline"] * 3 + ["maintenance"] * 2
    comp_choices = ["compliant"] * 80 + ["non_compliant"] * 12 + ["unknown"] * 8

    for d_idx in range(TOTAL_DEVICES):
        s_i = d_idx // devices_per_site
        in_site = d_idx % devices_per_site
        b_i = in_site // (devices_per_site // len(BUILDING_NAMES))  # 0..5
        in_bld = in_site % (devices_per_site // len(BUILDING_NAMES))  # 0..99
        r_i = in_bld % RACKS_PER_BUILDING  # 0..4
        rack = rack_meta[s_i * len(BUILDING_NAMES) * RACKS_PER_BUILDING + b_i * RACKS_PER_BUILDING + r_i]

        # Ensure first 2 devices in each building are core switches, next 2 are agg, then firewall/router, then weighted pool
        if in_bld == 0:
            prof = DEVICE_PROFILES[0]
        elif in_bld == 1:
            prof = DEVICE_PROFILES[1] if b_i % 2 == 0 else DEVICE_PROFILES[0]
        elif in_bld == 2:
            prof = DEVICE_PROFILES[2]
        elif in_bld == 3:
            prof = DEVICE_PROFILES[3]
        elif in_bld in (4, 5, 6, 7):
            prof = DEVICE_PROFILES[4] if in_bld % 2 == 0 else DEVICE_PROFILES[5]
        else:
            prof = role_pool[(d_idx * 37) % len(role_pool)]

        role, platform, vendor, model, version, u_h, _w, port_prefix, port_cnt = prof
        short_role = {
            "core_switch": "COR", "router": "RTR", "firewall": "FW", "agg_switch": "AGG",
            "access_switch": "ACC", "wireless_ac": "WAC", "server": "SRV", "storage": "STG",
        }[role]
        dev_id = f"{PREFIX}dev-{d_idx + 1:04d}"
        hostname = f"{rack['site_code']}-B{b_i + 1}-{short_role}-{in_bld + 1:03d}"
        ip_b2 = 10 + s_i * 10 + b_i
        ip_b3 = (in_bld // 200) + (1 if role in ("server", "storage") else 0)
        ip_b4 = (in_bld % 200) + 10
        mgmt_ip = f"10.200.{ip_b2}.{ip_b4}" if ip_b3 == 0 else f"10.201.{ip_b2}.{ip_b4}"
        status = status_choices[(d_idx * 13) % len(status_choices)]
        compliance = comp_choices[(d_idx * 17) % len(comp_choices)]
        sn = f"DEMO{vendor[:3].upper()}{s_i + 1}{b_i + 1}{d_idx + 1:05d}"
        cpu = rng.randint(12, 58) if status == "online" else (rng.randint(78, 96) if status == "warning" else 0)
        mem = rng.randint(24, 68) if status == "online" else (rng.randint(80, 95) if status == "warning" else 0)
        temp = rng.randint(26, 44) if status == "online" else (rng.randint(52, 66) if status == "warning" else 22)
        uptime = f"{rng.randint(12, 420)}d {rng.randint(0, 23)}h" if status in ("online", "warning") else "0d 0h"
        cred_id = f"{PREFIX}cred-ssh-srv" if role in ("server", "storage") else f"{PREFIX}cred-ssh-net"
        dt_id = dt_id_by_key[(vendor, model)]

        # Fit up to 42U cleanly per rack; overflow devices remain in room inventory as unplaced
        start_u = None
        if rack["next_u"] + u_h - 1 <= 42:
            start_u = rack["next_u"]
            rack["next_u"] += u_h
            rack["used_u"] += u_h
            pw = 320 if role == "core_switch" else 480 if role == "server" else 120
            rack["power_w"] += pw

        device_rows.append((
            dev_id, hostname, mgmt_ip, platform, status, compliance, sn, model, version, role,
            rack["site_name"], uptime, "ssh", "", "", "", "[]",
            cpu, mem, "demo-ro-placeholder", 161, "", "", "",
            json.dumps([max(5, cpu + rng.randint(-8, 8)) for _ in range(12)]),
            json.dumps([max(10, mem + rng.randint(-5, 5)) for _ in range(12)]),
            temp, "ok" if status != "warning" else "warning", "redundant",
            tenant_id, cred_id, f"{PREFIX}cred-snmp-ro",
            "auto", True, "STANDALONE",
        ))
        asset_type = "server" if role == "server" else ("storage" if role == "storage" else "network_device")
        asset_rows.append((
            f"{PREFIX}asset-{d_idx + 1:04d}", asset_type, f"AST-DEMO-{d_idx + 1:05d}", sn,
            vendor, model, hostname, rack["site_id"],
            rack["rack_name"] if start_u else "",
            f"U{start_u}" if start_u else "",
            rack["rack_id"] if start_u else None,
            "front" if start_u else None,
            "u_mount" if start_u else None,
            "placed" if start_u else "unplaced",
            mgmt_ip, "", role, str(100 + b_i * 10), "", "",
            "active" if status != "maintenance" else "maintenance",
            "2024-06-01", "[DEMO模拟] 全模块演示资产", now_iso, now_iso, u_h, start_u,
            role, tenant_id,
        ))
        if start_u is not None:
            rack_dev_rows.append((
                f"{PREFIX}rdev-{d_idx + 1:04d}", hostname, rack["rack_id"], dt_id,
                start_u, "front", "u_mount", u_h, "placed", "demo_seed", "measured",
                "[DEMO模拟]", model.lower().replace(" ", "_"), "active", sn,
                f"{PREFIX}asset-{d_idx + 1:04d}", now_iso, now_iso, None,
            ))

        # Keep interfaces concise (3-8 per core/agg, 2 for access/server) => ~7500 rows
        actual_ports = port_cnt if role in ("core_switch", "router", "firewall", "agg_switch") else 2
        for p_no in range(1, actual_ports + 1):
            if_name = f"{port_prefix}{p_no}"
            mac = f"02:de:{s_i:02x}:{b_i:02x}:{(d_idx >> 8) & 0xff:02x}:{d_idx & 0xff:02x}"
            # Make last octet unique per port
            mac = f"02:{(d_idx >> 16) & 0xff:02x}:{(d_idx >> 8) & 0xff:02x}:{d_idx & 0xff:02x}:{s_i:02x}:{p_no:02x}"
            oper = "up" if status in ("online", "warning") else "down"
            speed = 100000.0 if "100" in port_prefix or "Hundred" in port_prefix else (25000.0 if "25GE" in port_prefix else (10000.0 if "Ten" in port_prefix else 1000.0))
            iface_rows.append((
                f"{PREFIX}if-{d_idx + 1:04d}-{p_no}", dev_id, if_name,
                f"[DEMO模拟] {'上联核心' if p_no == 1 else '业务互联'}", "up", oper,
                mac, 1500, speed, "physical", "full", speed, None, None, None,
                "trunk" if role in ("core_switch", "agg_switch") else "access",
                100 + b_i * 10, 1, "1-4094" if role in ("core_switch", "agg_switch") else "", 1 if p_no == 1 else 0,
                None, "uplink" if p_no == 1 else "access",
            ))

        # Tag assignment
        tag_assign_rows.append(("device", dev_id, f"{PREFIX}tag-dr" if s_i == 3 else f"{PREFIX}tag-prod", "manual", "", "", "", "", now_iso, admin_user))
        tier_tag = f"{PREFIX}tag-p1" if role in ("core_switch", "router", "firewall") else (f"{PREFIX}tag-p2" if role == "agg_switch" else f"{PREFIX}tag-p3")
        tag_assign_rows.append(("device", dev_id, tier_tag, "manual", "", "", "", "", now_iso, admin_user))

        if role in ("core_switch", "router", "firewall") and len(core_nodes_info) < 120:
            core_nodes_info.append({
                "id": dev_id, "hostname": hostname, "ip": mgmt_ip, "role": role,
                "site_id": rack["site_id"], "site_code": rack["site_code"], "site_name": rack["site_name"],
                "b_idx": b_i + 1, "if_id": f"{PREFIX}if-{d_idx + 1:04d}-1", "if_name": f"{port_prefix}1",
                "status": status, "rack_id": rack["rack_id"], "rack_name": rack["rack_name"],
            })

    # Recompute used_u/available_u/power on rack_rows
    final_rack_rows = []
    for row_t in rack_rows:
        rm = rack_usage[row_t[0]]
        used_u = rm["used_u"]
        pw = rm["power_w"]
        util = round((pw / 8000.0) * 100, 2)
        mutable = list(row_t)
        mutable[12] = used_u
        mutable[13] = max(0, 42 - used_u)
        mutable[16] = pw
        mutable[17] = util
        final_rack_rows.append(tuple(mutable))

    # 4. ODF Frames (10), Trays (40), Ports (480)
    odf_frame_rows = []
    odf_tray_rows = []
    odf_port_rows = []
    for s_idx, (sid, scode, sname, *_) in enumerate(SITE_SPECS):
        for f_no in (1, 2):
            fid = f"{PREFIX}odf-{sid}-{f_no}"
            fcode = f"{scode}-ODF-{f_no:02d}"
            odf_frame_rows.append((
                fid, f"{PREFIX}site-{sid}", fcode, f"{sname}主光配架-{f_no}",
                "Huawei", "GPX147-576", "2F", "A栋核心机房", "R1",
                f"{PREFIX}rack-{sid}-01-01", 4, 12, 48, "LC/UPC", "OS2", "active",
                "[DEMO模拟] 主干光纤配线架", now_iso, now_iso,
            ))
            for t_no in range(1, 5):
                tid = f"{PREFIX}odft-{sid}-{f_no}-{t_no}"
                odf_tray_rows.append((
                    tid, fid, t_no, f"T{t_no:02d}", f"熔接盘-{t_no} (OS2)", 12, "OS2", "LC/UPC", "active", "[DEMO模拟]", now_iso, now_iso,
                ))
                for p_no in range(1, 13):
                    status = "occupied" if p_no <= 8 else ("reserved" if p_no == 9 else "available")
                    peer_idx = (s_idx * 4 + f_no * 2 + p_no) % max(1, len(core_nodes_info))
                    peer = core_nodes_info[peer_idx] if core_nodes_info else None
                    odf_port_rows.append((
                        f"{PREFIX}odfp-{sid}-{f_no}-{t_no}-{p_no:02d}", fid, tid, t_no, p_no,
                        f"T{t_no:02d}-P{p_no:02d}", status, "allocated" if status == "occupied" else "free",
                        0, "", "normal" if status == "occupied" else "unmonitored", "OS2", "LC/UPC",
                        peer["id"] if (status == "occupied" and peer) else "",
                        peer["hostname"] if (status == "occupied" and peer) else "",
                        peer["if_name"] if (status == "occupied" and peer) else "",
                        peer["rack_name"] if (status == "occupied" and peer) else "",
                        "device", "", "", "", "", "", "",
                        f"FBR-{scode}-{f_no}-{t_no}-{p_no:02d}" if status == "occupied" else "",
                        f"CKT-{scode}-{t_no}{p_no:02d}" if status == "occupied" else "",
                        round(rng.uniform(0.18, 0.85), 2) if status == "occupied" else None,
                        "[DEMO模拟]", admin_user, now_iso,
                    ))

    # 5. IPAM (Spaces, VRFs, VLANs, Prefixes, Pools, IPs, VIPs, DHCP, FHRP, Endpoints, Native Models)
    vrf_rows = [
        (f"{PREFIX}vrf-prod", "DEMO-VRF-PROD", "4200000001:100", "[DEMO模拟] 生产业务VRF", tenant_id),
        (f"{PREFIX}vrf-mgmt", "DEMO-VRF-MGMT", "4200000001:10", "[DEMO模拟] 带外管理VRF", tenant_id),
        (f"{PREFIX}vrf-dmz", "DEMO-VRF-DMZ", "4200000001:200", "[DEMO模拟] 外联DMZ区VRF", tenant_id),
        (f"{PREFIX}vrf-oa", "DEMO-VRF-OFFICE", "4200000001:300", "[DEMO模拟] 办公园区VRF", tenant_id),
        (f"{PREFIX}vrf-dr", "DEMO-VRF-BACKUP", "4200000001:400", "[DEMO模拟] 灾备复制VRF", tenant_id),
        (f"{PREFIX}vrf-iot", "DEMO-VRF-DC-OOB", "4200000001:500", "[DEMO模拟] 动环物联VRF", tenant_id),
    ]
    space_rows = [
        (f"{PREFIX}space-global", tenant_id, "DEMO-全局核心地址空间", "global", None, "active", 1, now_iso, now_iso),
        (f"{PREFIX}space-prod", tenant_id, "DEMO-生产业务空间", "vrf", f"{PREFIX}vrf-prod", "active", 1, now_iso, now_iso),
        (f"{PREFIX}space-mgmt", tenant_id, "DEMO-带外管理空间", "vrf", f"{PREFIX}vrf-mgmt", "active", 1, now_iso, now_iso),
        (f"{PREFIX}space-dmz", tenant_id, "DEMO-DMZ边界空间", "vrf", f"{PREFIX}vrf-dmz", "active", 1, now_iso, now_iso),
        (f"{PREFIX}space-oa", tenant_id, "DEMO-办公终端空间", "vrf", f"{PREFIX}vrf-oa", "active", 1, now_iso, now_iso),
    ]
    rir_rows = [
        (f"{PREFIX}rir-rfc1918", "RFC1918-DEMO", "rfc1918-demo", True, "[DEMO模拟] 私有地址注册局", tenant_id, now_iso, now_iso),
        (f"{PREFIX}rir-apnic", "APNIC-DEMO", "apnic-demo", False, "[DEMO模拟] 亚太公网演示段", tenant_id, now_iso, now_iso),
    ]
    agg_rows = [
        (f"{PREFIX}agg-10-200", "10.200.0.0/16", "10.200.0.0/16", 4, f"{PREFIX}rir-rfc1918", "2024-01-01", "[DEMO模拟] 生产管理聚合", tenant_id, now_iso, now_iso),
        (f"{PREFIX}agg-10-201", "10.201.0.0/16", "10.201.0.0/16", 4, f"{PREFIX}rir-rfc1918", "2024-01-01", "[DEMO模拟] 计算存储聚合", tenant_id, now_iso, now_iso),
        (f"{PREFIX}agg-v6", "2001:db8:200::/48", "2001:db8:200::/48", 6, f"{PREFIX}rir-rfc1918", "2024-01-01", "[DEMO模拟] IPv6演示聚合", tenant_id, now_iso, now_iso),
    ]
    asn_rows = [
        (f"{PREFIX}asn-{i}", 4200000000 + i, f"{PREFIX}rir-rfc1918", f"{PREFIX}site-{SITE_SPECS[i - 1][0]}", f"[DEMO模拟] {SITE_SPECS[i - 1][2]} AS", tenant_id, now_iso, now_iso)
        for i in range(1, 6)
    ]
    rt_rows = [
        (f"{PREFIX}rt-{i}", f"4200000001:{i * 100}", f"[DEMO模拟] RT-{i}", tenant_id, now_iso, now_iso)
        for i in range(1, 5)
    ]
    vlan_group_rows = [
        (f"{PREFIX}vg-{sid}", f"{scode}-VLAN组", f"{scode.lower()}-vlan-grp", "site", f"{PREFIX}site-{sid}", 10, 4000, "[DEMO模拟]", tenant_id, now_iso, now_iso)
        for sid, scode, *_ in SITE_SPECS
    ]

    vlan_rows = []
    binding_rows = []
    prefix_rows = []
    pool_rows = []
    ip_rows = []
    vip_rows = []
    lease_rows = []
    fhrp_rows = []
    fhrp_mem_rows = []
    fhrp_vip_rows = []
    endpoint_rows = []

    for s_idx, (sid, scode, sname, *_) in enumerate(SITE_SPECS):
        site_id = f"{PREFIX}site-{sid}"
        for v_i in range(8):
            vid = 100 + v_i * 10
            vpk = f"{PREFIX}vlan-{sid}-{vid}"
            vname = f"{scode}-{'MGMT' if v_i == 0 else 'APP' if v_i <= 4 else 'SRV'}-{vid}"
            vlan_rows.append((vpk, vid, vname, site_id, "active", tenant_id, "manual", now_iso, now_iso, "", f"{PREFIX}vg-{sid}"))
            if v_i < 3:
                binding_rows.append((
                    f"{PREFIX}vbb-{sid}-{vid}", site_id, f"{PREFIX}vrf-prod" if v_i > 0 else f"{PREFIX}vrf-mgmt", vid,
                    ["带外管理系统", "核心交易平台", "云原生容器集群"][v_i], "网络平台部", "演示负责人",
                    "P1" if v_i == 1 else "P2", "active", "[DEMO模拟]", now_iso, now_iso,
                ))
        for p_i in range(10):
            pid = f"{PREFIX}pfx-{sid}-{p_i + 1:02d}"
            oct2 = 10 + s_idx * 10 + p_i
            cidr = f"10.200.{oct2}.0/24"
            gw = f"10.200.{oct2}.1"
            vrf_id = f"{PREFIX}vrf-mgmt" if p_i == 0 else (f"{PREFIX}vrf-dmz" if p_i == 9 else f"{PREFIX}vrf-prod")
            sp_id = f"{PREFIX}space-mgmt" if p_i == 0 else (f"{PREFIX}space-dmz" if p_i == 9 else f"{PREFIX}space-prod")
            vpk = f"{PREFIX}vlan-{sid}-{100 + (p_i % 8) * 10}"
            prefix_rows.append((
                pid, cidr, 1, vrf_id, vpk, site_id, tenant_id, "active",
                f"{scode}-网段-{p_i + 1:02d}", gw, f"[DEMO模拟] {sname} 业务子网 {p_i + 1}",
                now_iso, now_iso, None, "management" if p_i == 0 else "server",
                None, None, 1, cidr, 4, 24, "auto", "demo_seed", 1.0, 1, sp_id,
            ))
            if p_i < 6:
                pool_id = f"{PREFIX}pool-{sid}-{p_i + 1:02d}"
                is_dhcp = p_i >= 4
                pool_rows.append((
                    pool_id, f"{scode}-{'DHCP' if is_dhcp else 'STATIC'}-池{p_i + 1}", pid, 1, sp_id,
                    f"10.200.{oct2}.50", f"10.200.{oct2}.199", "[DEMO模拟]", "active",
                    "external_dhcp" if is_dhcp else "local_static", not is_dhcp, False, False,
                    tenant_id, now_iso, now_iso,
                ))
                for h_i in range(40):
                    host_oct = 10 + h_i
                    addr = f"10.200.{oct2}.{host_oct}"
                    dev_ref = f"{PREFIX}dev-{(s_idx * 600 + p_i * 40 + h_i) % TOTAL_DEVICES + 1:04d}"
                    ip_rows.append((
                        f"{PREFIX}ip-{sid}-{p_i + 1:02d}-{host_oct:03d}", pid, 1, addr, pool_id if host_oct >= 50 else None,
                        f"{scode}-host-{p_i + 1}-{host_oct}", dev_ref, "eth0",
                        f"02:aa:{s_idx:02x}:{p_i:02x}:00:{host_oct:02x}", "server" if p_i > 0 else "switch",
                        "active" if h_i < 34 else "reserved", "[DEMO模拟]", now_iso, now_iso, now_iso,
                        addr, pid, vrf_id, tenant_id, site_id, None, addr, 4,
                        None, None, None, "业务分配", admin_user, "demo_seed", "", now_iso, admin_user, sp_id,
                    ))
                if is_dhcp:
                    for l_i in range(12):
                        l_oct = 60 + l_i
                        lease_rows.append((
                            f"{PREFIX}lease-{sid}-{p_i + 1}-{l_oct}", f"10.200.{oct2}.{l_oct}", 1,
                            sp_id, pool_id, f"ext-demo-{sid}-{p_i}-{l_oct}", "scope_resolved",
                            f"02:dd:{s_idx:02x}:{p_i:02x}:01:{l_oct:02x}", f"{scode}-dhcp-{l_oct}",
                            f"10.200.{oct2}.2", "active", tenant_id, now_iso,
                            (now + timedelta(days=7)).isoformat(), now_iso, now_iso,
                        ))
            # 4 VIPs + 2 FHRP groups per site
            if p_i in (1, 2, 3, 4):
                vip_addr = f"10.200.{oct2}.254"
                vip_id = f"{PREFIX}vip-{sid}-{p_i}"
                vip_rows.append((
                    vip_id, vip_addr, 1, vip_addr, pid, sp_id, "vrrp" if p_i <= 2 else "slb",
                    core_nodes_info[s_idx * 2 % max(1, len(core_nodes_info))]["id"] if core_nodes_info else None,
                    "Vlan-interface" + str(100 + p_i * 10), f"[DEMO模拟] {scode} 高可用VIP-{p_i}",
                    json.dumps([f"10.200.{oct2}.11", f"10.200.{oct2}.12"]), "active", tenant_id, now_iso, now_iso, None,
                ))
                if p_i in (1, 2):
                    gid = f"{PREFIX}fhrp-{sid}-{p_i}"
                    fhrp_rows.append((
                        gid, tenant_id, sp_id, "fhrp", "vrrp", str(p_i), 4,
                        f"{scode}-VRRP-G{p_i}", "active", 1, now_iso, now_iso,
                    ))
                    c1 = core_nodes_info[(s_idx * 4) % max(1, len(core_nodes_info))]
                    c2 = core_nodes_info[(s_idx * 4 + 1) % max(1, len(core_nodes_info))]
                    fhrp_mem_rows.append((f"{PREFIX}fhm-{sid}-{p_i}-1", gid, c1["id"], None, f"Vlan-interface{100 + p_i * 10}", f"vlan-interface{100 + p_i * 10}", "active", 120, "active", 1, now_iso, now_iso))
                    fhrp_mem_rows.append((f"{PREFIX}fhm-{sid}-{p_i}-2", gid, c2["id"], None, f"Vlan-interface{100 + p_i * 10}", f"vlan-interface{100 + p_i * 10}", "standby", 100, "active", 1, now_iso, now_iso))
                    fhrp_vip_rows.append((f"{PREFIX}fhv-{sid}-{p_i}", gid, vip_id, now_iso))

    for e_i in range(150):
        c = core_nodes_info[e_i % max(1, len(core_nodes_info))]
        s_i = e_i % 5
        ep_ip = f"10.200.{11 + s_i * 10}.{100 + (e_i % 100)}"
        endpoint_rows.append((
            c["id"], "arp", "snmp", "global", "global", "global",
            ep_ip, f"02:ee:{s_i:02x}:00:{(e_i // 100):02x}:{e_i % 100:02x}",
            c["if_name"], c["if_name"].lower(), 100, 1, now_iso, f"{PREFIX}run-arp",
            json.dumps({"demo": True}),
        ))

    # 6. Topology Nodes (<=120), Links & Edges, WAN Links (15)
    topo_node_rows = []
    topo_link_rows = []
    topo_edge_rows = []
    for n in core_nodes_info:
        nid = f"{PREFIX}tnode-{n['id']}"
        topo_node_rows.append((
            nid, tenant_id, "device", f"device:{n['id']}", n["hostname"], n["id"], n["site_id"],
            n["role"], n["role"], n["site_code"], "active", json.dumps({"demo": True, "ip": n["ip"]}),
            None, now_iso, now_iso, now_iso, now_iso,
        ))
    # Connect intra-site ring + cross-site backbone
    for i in range(len(core_nodes_info)):
        if i + 1 >= len(core_nodes_info):
            continue
        a = core_nodes_info[i]
        b = core_nodes_info[(i + 1) % len(core_nodes_info)]
        lid = f"{PREFIX}tlink-{i + 1:03d}"
        lkey = f"demo:{a['id']}:{b['id']}:{i}"
        topo_link_rows.append((
            lid, lkey, a["id"], a["if_id"], a["hostname"], a["if_name"], a["if_name"].lower(),
            b["id"], b["if_id"], b["hostname"], b["if_name"], b["if_name"].lower(),
            "lldp", 0.98, "up", 0, 3, json.dumps({"demo": True}), now_iso, now_iso, now_iso,
            a["site_id"], b["site_id"], "physical", "", "", "", 0, 0, 100000.0, "[]",
        ))
        topo_edge_rows.append((
            f"{PREFIX}tedge-{i + 1:03d}", tenant_id, f"{PREFIX}tnode-{a['id']}", f"{PREFIX}tnode-{b['id']}",
            a["if_name"], b["if_name"], "lldp_physical", "undirected", "observed", 0.98, 0.95,
            "active", 0, json.dumps({"demo": True}), now_iso, now_iso, None, now_iso, now_iso, 1, "uplink",
        ))

    wan_rows = []
    wan_status_rows = []
    wan_sla_rows = []
    providers = ("中国电信", "中国联通", "中国移动")
    for s_idx, (sid, scode, sname, *_) in enumerate(SITE_SPECS):
        for w_i in range(3):
            wl_id = f"{PREFIX}wan-{sid}-{w_i + 1}"
            node = core_nodes_info[(s_idx * 4 + w_i) % max(1, len(core_nodes_info))]
            bw = [1_000_000_000, 500_000_000, 200_000_000][w_i]
            dl_bps = int(bw * rng.uniform(0.28, 0.72))
            ul_bps = int(bw * rng.uniform(0.15, 0.48))
            health = "healthy" if w_i < 2 or s_idx != 2 else "warning"
            wan_rows.append((
                wl_id, f"{scode}-{providers[w_i]}专线-{w_i + 1}", f"{PREFIX}site-{sid}", sname,
                node["id"], node["if_id"], node["if_name"], w_i + 1, providers[w_i],
                f"CKT-DEMO-{scode}-{w_i + 1:02d}", f"203.0.113.{10 + s_idx * 10 + w_i}",
                "Internet" if w_i < 2 else "MPLS", "primary" if w_i == 0 else "backup", "normal",
                bw, bw // 2, 60, "Asia/Shanghai", True, "", "[DEMO模拟] 演示专线", now_iso, now_iso,
                tenant_id, 1, "dia" if w_i < 2 else "mpls_l3vpn", "internet_access" if w_i < 2 else "dc_interconnect",
                "none", "fiber",
            ))
            wan_status_rows.append((
                wl_id, now_iso, dl_bps, ul_bps,
                round(dl_bps / bw * 100, 2), round(ul_bps / (bw / 2) * 100, 2),
                "up", "up", "ok", health, 1 if health == "warning" else 0, now_iso, 0, now_iso,
                "up", "up", "up", "up",
            ))
            if w_i == 0:
                wan_sla_rows.append((
                    wl_id, tenant_id, 1, json.dumps({"availability_pct": 99.95, "latency_ms": 25, "loss_pct": 0.1, "demo": True}),
                    admin_user, now_iso,
                ))

    # 7. Monitoring Collectors, Plans, Alert Rules, Alarms, Alert Events, Maintenance, Health Samples, Capacity, Inspection
    collector_rows = [
        (f"{PREFIX}col-{sid}", f"{scode}-采集器-01", f"DEMO-COL-{sid}", f"{PREFIX}site-{sid}", "REMOTE", "ONLINE", 1,
         f"10.200.{10 + i * 10}.5", f"http://10.200.{10 + i * 10}.5:8428/api/v1/write", now_iso, 12, now_iso, "applied",
         16, 4096, "1.11.0", "1.103.0", "0.26.0", now_iso, now_iso)
        for i, (sid, scode, *_) in enumerate(SITE_SPECS)
    ]
    plan_mon_rows = [
        (f"{PREFIX}mplan-core", "DEMO-核心网络高频采集", "h3c_comware", "[DEMO模拟] 核心/汇聚 60s 采集", json.dumps({"interval_sec": 60, "metrics": ["cpu", "mem", "interface"]}), 1, now_iso, now_iso),
        (f"{PREFIX}mplan-access", "DEMO-接入层标准采集", "h3c_comware", "[DEMO模拟] 接入层 180s 采集", json.dumps({"interval_sec": 180, "metrics": ["cpu", "mem", "status"]}), 1, now_iso, now_iso),
        (f"{PREFIX}mplan-server", "DEMO-主机资源采集", "linux", "[DEMO模拟] 服务器 120s 采集", json.dumps({"interval_sec": 120, "metrics": ["cpu", "mem", "disk"]}), 1, now_iso, now_iso),
    ]
    alert_rule_rows = [
        (f"{PREFIX}ar-{i + 1:02d}", name, metric, "global", "exact", "", sev, thr, 1, now_iso, admin_user, now_iso, 180, json.dumps(["workspace"]), tenant_id, json.dumps([]))
        for i, (name, metric, sev, thr) in enumerate([
            ("DEMO-CPU利用率过高", "cpu_usage", "major", 85.0),
            ("DEMO-内存利用率过高", "memory_usage", "major", 85.0),
            ("DEMO-核心设备温度告警", "temperature_c", "critical", 60.0),
            ("DEMO-上联接口Down", "interface_down", "critical", 1.0),
            ("DEMO-接口丢包率偏高", "interface_error_pct", "warning", 1.0),
            ("DEMO-BGP邻居震荡", "bgp_peer_down", "critical", 1.0),
            ("DEMO-OSPF邻居中断", "ospf_peer_down", "major", 1.0),
            ("DEMO-光功率衰减告警", "optical_rx_power", "warning", -18.0),
            ("DEMO-专线带宽拥塞", "wan_util_pct", "major", 80.0),
            ("DEMO-电源冗余异常", "psu_status", "critical", 1.0),
        ])
    ]
    alarm_rows = []
    alert_event_rows = []
    sev_seq = ["critical", "major", "warning", "info"]
    for i in range(45):
        dev = core_nodes_info[i % max(1, len(core_nodes_info))]
        sev = sev_seq[i % 4]
        is_open = i < 24
        ts = (now - timedelta(minutes=i * 37)).isoformat()
        resolved = None if is_open else (now - timedelta(minutes=max(1, i * 10))).isoformat()
        alarm_rows.append((
            f"{PREFIX}alm-{i + 1:03d}", dev["id"], sev, "snmp_collector",
            ["CPU_HIGH", "MEM_HIGH", "IF_DOWN", "BGP_FLAP", "TEMP_HIGH"][i % 5],
            ts, resolved, "active" if is_open else "cleared",
        ))
        alert_event_rows.append((
            f"{PREFIX}alev-{i + 1:03d}", f"demo:dedupe:{dev['id']}:{i}", "snmp", sev,
            f"[DEMO模拟] {dev['hostname']} {['CPU利用率达到89%', '内存利用率超过86%', '上联口链路闪断', 'BGP邻居状态震荡', '机箱进风温度偏高'][i % 5]}",
            f"[DEMO模拟] 设备 {dev['hostname']} ({dev['ip']}) 触发监控阈值",
            dev["id"], dev["if_name"], ts, resolved, "open" if is_open else "resolved",
            admin_user if i % 3 == 0 else None, admin_user if i % 2 == 0 else None,
            ts if i % 2 == 0 else None, "[DEMO模拟]", ts, None, None,
            None if is_open else "auto", i % 4, 0, None, None, None, None, 0.0, None, sev, 50.0 + (i % 45), 1,
        ))
    maint_rows = [
        (f"{PREFIX}mw-{i + 1}", f"DEMO-计划割接窗口-{i + 1}", f"10.200.{11 + i * 10}.10",
         json.dumps([f"10.200.{11 + i * 10}.10"]), "resources", "all", "[]", "", "",
         (now + timedelta(days=i + 1)).isoformat(), (now + timedelta(days=i + 1, hours=2)).isoformat(),
         "[]", "[DEMO模拟] 季度版本升级维护", "scheduled", admin_user, now_iso, now_iso, 0)
        for i in range(3)
    ]
    health_sample_rows = []
    for dev in core_nodes_info[:20]:
        for h in range(12):
            ts = (now - timedelta(hours=h * 2)).isoformat()
            score = rng.randint(72, 98) if dev["status"] == "online" else rng.randint(45, 70)
            health_sample_rows.append((
                ts, dev["id"], dev["hostname"], dev["status"],
                "healthy" if score >= 80 else "warning", score,
                1 if score < 80 else 0, 0, 1 if score < 80 else 0, 0, 0, 0, 0, 0,
                "[DEMO模拟] 健康度采集快照", "[]", 1, "up", "ok", 100,
            ))
    cap_rows = []
    for day in range(30):
        dstr = (now - timedelta(days=day)).strftime("%Y-%m-%d")
        for dev in core_nodes_info[:5]:
            cap_rows.append((
                f"{PREFIX}cap-{dev['id']}-{dstr}", dev["id"], dev["hostname"], dev["if_name"], dstr,
                round(rng.uniform(22, 55), 1), round(rng.uniform(18, 48), 1),
                round(rng.uniform(56, 86), 1), round(rng.uniform(49, 78), 1),
                100000.0, round(rng.uniform(20, 52), 1), round(rng.uniform(30, 62), 1), now_iso,
            ))
    insp_rows = [
        (f"{PREFIX}insp-{i + 1}", None, "manual", "site", SITE_SPECS[i][1], "completed",
         (now - timedelta(days=i + 1, minutes=12)).isoformat(), (now - timedelta(days=i + 1)).isoformat(),
         600, 588, 7, 5, 540, 38, 10, 91.5, json.dumps({"demo": True}), admin_user, json.dumps({"demo": True}))
        for i in range(5)
    ]

    # 8. Config Backups, Compliance, Drift
    cfg_policy_rows = [
        (f"{PREFIX}cbp-{i + 1}", name, "[DEMO模拟] 自动备份策略", 1, cron, "Asia/Shanghai", 100,
         "{}", '["running"]', 1, 90, 30, 10, 1, 30, 1, 0, "", 69, "backups",
         admin_user, admin_user, now_iso, now_iso, "tftp", "", "")
        for i, (name, cron) in enumerate([
            ("DEMO-核心层每日备份", "0 2 * * *"),
            ("DEMO-汇聚层每周备份", "0 3 * * 0"),
            ("DEMO-边界防火墙双时备份", "0 2,14 * * *"),
        ])
    ]
    cfg_backup_rows = [
        (f"{PREFIX}cbk-{i + 1:03d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         "running", (now - timedelta(hours=i * 6)).isoformat(),
         f"demo/backups/{core_nodes_info[i % max(1, len(core_nodes_info))]['hostname']}.cfg",
         hashlib.sha256(f"demo-cfg-{i}".encode()).hexdigest())
        for i in range(120)
    ]
    cfg_rule_rows = [
        (f"{PREFIX}ccr-{i + 1:02d}", name, "[DEMO模拟] 基线检查项", "{}", "must_contain", pat, 1, sev, rem, 1, admin_user, now_iso, now_iso)
        for i, (name, pat, sev, rem) in enumerate([
            ("DEMO-启用SSHv2", "ssh server enable", "high", "启用 SSHv2 并禁用 Telnet"),
            ("DEMO-配置NTP同步", "ntp-service", "medium", "配置统一内网 NTP 服务器"),
            ("DEMO-配置Syslog审计", "info-center loghost", "medium", "指向集中日志平台"),
            ("DEMO-禁用Telnet服务", "undo telnet server", "high", "关闭明文 Telnet 服务"),
            ("DEMO-配置AAA认证", "aaa", "high", "启用集中 AAA 认证授权"),
            ("DEMO-配置SNMP ACL", "snmp-agent acl", "medium", "限制采集器源 IP"),
            ("DEMO-配置Login Banner", "header login", "low", "添加合规登录横幅"),
            ("DEMO-启用STP保护", "stp bpdu-protection", "medium", "接入端口启用 BPDU 保护"),
        ])
    ]
    cfg_scan_rows = [
        (f"{PREFIX}ccs-{i + 1:03d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         f"{PREFIX}cbk-{i + 1:03d}", 7 if i % 5 else 6, 1 if i % 5 else 2, 88 if i % 5 else 75,
         json.dumps([]), "completed", admin_user, (now - timedelta(hours=i)).isoformat())
        for i in range(120)
    ]
    cfg_drift_rows = [
        (f"{PREFIX}cdr-{i + 1:02d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         core_nodes_info[i % max(1, len(core_nodes_info))]["hostname"],
         f"{PREFIX}cbk-{i + 1:03d}", f"{PREFIX}cbk-{i + 2:03d}",
         "drifted" if i % 2 == 0 else "matched", 4 if i % 2 == 0 else 0, 1 if i % 2 == 0 else 0, 2 if i % 2 == 0 else 0,
         "[DEMO模拟] 检测到描述字段与 ACL 变更" if i % 2 == 0 else "无漂移", now_iso, "previous", "normalized")
        for i in range(12)
    ]
    comp_rule_rows = [
        (f"{PREFIX}crule-{i + 1:02d}", name, "[DEMO模拟] 巡检合规规则", cat, sev, '["h3c_comware","huawei_vrpv8","cisco_ios"]', "{}", rem, "GB/T 22239", 1, 0, now_iso, now_iso)
        for i, (name, cat, sev, rem) in enumerate([
            ("DEMO-等保密码复杂度", "security", "high", "启用强口令策略"),
            ("DEMO-会话超时控制", "security", "medium", "VTY idle-timeout 15 分钟"),
            ("DEMO-NTP时钟一致性", "ops", "medium", "配置双 NTP 源"),
            ("DEMO-日志外发完整性", "audit", "high", "启用 Syslog UDP/TCP"),
            ("DEMO-SNMPv3加密校验", "security", "high", "升级至 authPriv"),
            ("DEMO-管理面隔离", "network", "high", "仅允许带外管理段访问"),
            ("DEMO-链路冗余检查", "availability", "medium", "配置 LAG/M-LAG"),
            ("DEMO-路由认证检查", "network", "low", "开启 OSPF/BGP MD5"),
        ])
    ]
    comp_finding_rows = [
        (f"{PREFIX}cfind-{i + 1:03d}", f"demo:fp:{i + 1}", f"{PREFIX}crule-{(i % 8) + 1:02d}",
         core_nodes_info[i % max(1, len(core_nodes_info))]["id"], None,
         ["high", "medium", "low"][i % 3], "security", f"[DEMO模拟] 合规偏差项 #{i + 1}",
         "[DEMO模拟] 核查发现未满足基线要求", "open" if i < 16 else "resolved",
         "non_compliant", "evidence snippet [DEMO]", "请参考基线模板整改", admin_user, "[DEMO模拟]",
         now_iso, now_iso, None if i < 16 else now_iso)
        for i in range(25)
    ]

    # 9. Automation Jobs, Scheduled Jobs & Runs, Change Orders, Incident Tickets, Service Catalog & Requests
    job_rows = [
        (f"{PREFIX}job-{i + 1:02d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         f"DEMO-{'批量配置巡检' if i % 2 == 0 else '只读状态采集'}-{i + 1}",
         "completed" if i % 5 != 4 else "failed", "[DEMO模拟] 执行完成",
         (now - timedelta(hours=i * 4)).isoformat(), "inspection" if i % 2 == 0 else "command",
         admin_user, (now - timedelta(hours=i * 4)).isoformat(), (now - timedelta(hours=i * 4) + timedelta(minutes=2)).isoformat(),
         now_iso, 100, 20, 20 if i % 5 != 4 else 17, 0 if i % 5 != 4 else 3, 0, "" if i % 5 != 4 else "[DEMO模拟] 3台超时",
         5, 0, 300, "{}")
        for i in range(15)
    ]
    sjob_rows = [
        (f"{PREFIX}sjob-{i + 1:02d}", name, "cron", "command", cron, "", "all", "", "display version",
         "[]", "h3c_comware", 1, now_iso, (now + timedelta(hours=i + 1)).isoformat(), "completed",
         admin_user, now_iso, now_iso, None)
        for i, (name, cron) in enumerate([
            ("DEMO-全网版本每日核查", "0 1 * * *"),
            ("DEMO-核心路由表摘要采集", "*/30 * * * *"),
            ("DEMO-接口光功率巡检", "0 6 * * *"),
            ("DEMO-防火墙会话数巡检", "0 */2 * * *"),
            ("DEMO-配置漂移比对任务", "0 4 * * *"),
            ("DEMO-弱口令合规复核", "0 5 * * 1"),
        ])
    ]
    sjob_run_rows = [
        (f"{PREFIX}sjrun-{i + 1:02d}", f"demo:sjrun:{i + 1}", f"{PREFIX}sjob-{(i % 6) + 1:02d}",
         f"DEMO-定时任务-{(i % 6) + 1}", "cron", "command", "cron",
         (now - timedelta(hours=i * 3)).isoformat(), None, 0, "", "", "", "", "", "", "",
         admin_id or admin_user, tenant_id, "succeeded" if i % 6 != 5 else "partial_failure",
         (now - timedelta(hours=i * 3)).isoformat(), (now - timedelta(hours=i * 3) + timedelta(minutes=1)).isoformat(),
         15, 15 if i % 6 != 5 else 13, 0 if i % 6 != 5 else 2, "", "", "", "", "", "", "", None, "",
         now_iso, now_iso)
        for i in range(24)
    ]
    chg_rows = [
        (f"{PREFIX}chg-{i + 1:03d}", f"CHG-DEMO-2026-{i + 1:03d}",
         f"[DEMO模拟] {['核心交换机OSPF参数优化', '业务VLAN跨机房扩容', '防火墙安全策略调整', 'DCIM机柜供电扩容割接', 'WAN专线切换演练'][i % 5]} #{i + 1}",
         "[DEMO模拟] 变更实施计划与回退方案已评审", ["config_change", "vlan_change", "firewall_rule", "emergency"][i % 4],
         ["low", "medium", "high", "critical"][i % 4],
         ["completed", "approved", "pending_review", "in_progress", "draft"][i % 5],
         admin_id or admin_user, 0, now_iso, "", "", now_iso, now_iso, admin_id or admin_user, "{}", None,
         tenant_id, "", "", None, "", "", "", None, "")
        for i in range(15)
    ]
    mon_inc_rows = [
        (f"{PREFIX}inc-src-{i + 1:03d}", f"demo:inc:{i + 1}",
         f"[DEMO模拟] {['上联口闪断故障', '机房空调回风温度偏高', '接入交换机CPU告警', '专线时延抖动'][i % 4]} #{i + 1}",
         "[DEMO模拟] 监控告警聚合生成的故障事件", ["warning", "major", "critical"][i % 3],
         "closed" if i % 4 == 3 else "open", "alert_events",
         f"{PREFIX}alev-{(i % 45) + 1:03d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         core_nodes_info[i % max(1, len(core_nodes_info))]["site_name"], now_iso, now_iso,
         1 + (i % 4), 2 + (i % 5), admin_user, now_iso, admin_user,
         now_iso if i % 4 == 3 else None, now_iso, now_iso)
        for i in range(18)
    ]
    ticket_rows = [
        (f"{PREFIX}tkt-{i + 1:03d}", f"INC-DEMO-2026-{i + 1:03d}", f"{PREFIX}inc-src-{i + 1:03d}", tenant_id,
         f"[DEMO模拟] {['上联口闪断故障处理', '机房空调回风温度偏高', '接入交换机CPU告警', '专线时延抖动排查'][i % 4]} #{i + 1}",
         "[DEMO模拟] 关联告警自动建单", ["warning", "major", "critical"][i % 3],
         ["P3", "P2", "P1"][i % 3], ["open", "in_progress", "pending_confirmation", "closed"][i % 4],
         core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         core_nodes_info[i % max(1, len(core_nodes_info))]["site_id"], "", None,
         admin_id or None, admin_user, admin_id or admin_user, admin_user, None, "active",
         now_iso, now_iso, now_iso if i % 4 == 3 else None)
        for i in range(18)
    ]
    cat_rows = []
    cat_ver_rows = []
    req_rows = []
    for i, name in enumerate(["网络端口开通", "防火墙策略申请", "IP网段分配", "机柜U位上架", "临时SSH提权申请", "光路跳纤申请"]):
        cid = f"{PREFIX}cat-{i + 1:02d}"
        vid = f"{PREFIX}catv-{i + 1:02d}"
        cat_rows.append((cid, tenant_id, f"demo_svc_{i + 1}", f"[DEMO] {name}", f"[DEMO模拟] {name}标准服务目录", 1, True, admin_id or admin_user, admin_user, now_iso, now_iso))
        cat_ver_rows.append((vid, cid, 1, json.dumps({"fields": ["site", "target", "reason"]}), False, None, None, "按标准流程实施", "业务可达并留痕", None, admin_id or admin_user, admin_user, now_iso))
        for j in range(2):
            idx = i * 2 + j + 1
            req_rows.append((
                f"{PREFIX}sreq-{idx:03d}", f"SRQ-DEMO-{idx:03d}", cid, vid, tenant_id,
                f"[DEMO模拟] {name} #{idx}", ["P3", "P2"][j], ["submitted", "in_progress", "accepted", "completed"][idx % 4],
                admin_id or admin_user, admin_user, None, admin_id or admin_user, admin_user, None,
                json.dumps({"site": SITE_SPECS[idx % 5][2], "demo": True}),
                json.dumps({"name": name, "version": 1}),
                "[DEMO模拟] 已完成交付" if idx % 4 == 3 else "", json.dumps([]),
                now_iso, now_iso, now_iso if idx % 4 == 3 else None,
            ))

    # 10. PAM Sessions & Audit Events
    pam_rows = [
        (f"{PREFIX}pam-{i + 1:03d}", None, f"{PREFIX}asset-{i + 1:04d}", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         admin_user, "operator", "ssh", "demo_netops", "ssh",
         core_nodes_info[i % max(1, len(core_nodes_info))]["ip"], 22, "ssh", "", None, "", "", now_iso,
         "recorded", "closed", (now - timedelta(hours=i * 2 + 1)).isoformat(), (now - timedelta(hours=i * 2)).isoformat(),
         "normal_close", rng.randint(120, 1800), rng.randint(5, 42), "",
         ["low", "medium", "high"][i % 3], "[DEMO模拟] 运维命令行审计",
         core_nodes_info[i % max(1, len(core_nodes_info))]["hostname"], 0, f"demo-expired-{i + 1}", now_iso, 1,
         now_iso, now_iso, tenant_id, "manual", admin_id or admin_user, "")
        for i in range(25)
    ]
    audit_rows = [
        (f"{PREFIX}aud-{i + 1:03d}", ["DEVICE_QUERY", "CONFIG_BACKUP", "CHANGE_ORDER_APPROVED", "USER_LOGIN", "IPAM_ALLOC"][i % 5],
         ["cmdb", "config", "change", "auth", "ipam"][i % 5], ["info", "info", "warning"][i % 3], "success",
         admin_id or admin_user, admin_user, "Administrator", "198.18.0.10",
         "device", core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         core_nodes_info[i % max(1, len(core_nodes_info))]["hostname"],
         core_nodes_info[i % max(1, len(core_nodes_info))]["id"],
         "", "", "", f"[DEMO模拟] 系统审计示例记录 #{i + 1}", json.dumps({"demo": True}),
         (now - timedelta(minutes=i * 20)).isoformat(), f"req-demo-{i + 1}", "{}", "{}")
        for i in range(80)
    ]

    # 11. AI Center (Knowledge Bases, Documents, Conversations, Messages, Diagnostic Cases)
    kb_rows = [
        (f"{PREFIX}kb-netops", "DEMO-网络排障知识库", "[DEMO模拟] 覆盖 H3C / Huawei / Cisco 常见故障手册", 1, admin_user, now_iso, tenant_id, "[]"),
        (f"{PREFIX}kb-sop", "DEMO-变更与应急SOP库", "[DEMO模拟] 标准化割接与回退流程文档", 1, admin_user, now_iso, tenant_id, "[]"),
        (f"{PREFIX}kb-dcim", "DEMO-数据中心基础设施规范", "[DEMO模拟] 供配电、制冷、布线与 GB50174 规范", 1, admin_user, now_iso, tenant_id, "[]"),
    ]
    doc_rows = []
    for k_i, (kb_id, kb_name, *_) in enumerate(kb_rows):
        for d_i in range(3):
            doc_id = f"{PREFIX}doc-{k_i + 1}-{d_i + 1}"
            content = f"# {kb_name} 示范文档 {d_i + 1}\n\n[DEMO模拟] 本文档用于演示 RAG 检索与引用溯源能力。\n"
            chash = hashlib.sha256(content.encode("utf-8")).hexdigest()
            doc_rows.append((
                doc_id, kb_id, f"[DEMO] {kb_name}-规范文档-{d_i + 1}.md", "manual",
                ["H3C", "Huawei", "Cisco"][d_i], "multi", "1.0", "indexed", now_iso, now_iso,
                tenant_id, "[]", "internal", "upload", json.dumps({"demo": True}), content, chash,
                "network-structure-v2", "completed", doc_id, "sop", "campus", "core", "multi",
                "comware", "v7", "7.1", "7.1.070", "h3c_comware", "routing", "bgp", "flap",
                "low", "verified", 80, "ok", "", content, 0, "local", 384, "v1",
                "network-structure-v2", "markdown-network-parser-v2", "1.0", "v1", "local", "embedding-v1",
                content, "retrieval-v1", "", "upload", chash, now_iso, "", "", 200, len(content),
                "markdown", "v1", "", "valid", "published", 1, now_iso, admin_user, "demo", None, "ready", "",
            ))
    conv_rows = []
    msg_rows = []
    case_rows = []
    for c_i in range(4):
        cid = f"{PREFIX}conv-{c_i + 1}"
        title = ["[DEMO] 上海张江核心交换机CPU偏高排查", "[DEMO] 深圳前海WAN专线丢包分析", "[DEMO] 武汉光谷VLAN规划核查", "[DEMO] 成都灾备机房容量趋势评估"][c_i]
        conv_rows.append((cid, tenant_id, admin_id or admin_user, title, "active", 8192, now_iso, now_iso, None, 0, "{}", 0, now_iso))
        msg_rows.append((f"{PREFIX}msg-{c_i + 1}-1", cid, 1, "user", f"请帮我排查：{title}", None, "[]", "[]", 32, now_iso, None, None, None, "", 0, "mock", 0, 32, 0, 120, "estimated", 0, ""))
        msg_rows.append((f"{PREFIX}msg-{c_i + 1}-2", cid, 2, "assistant", "[DEMO模拟] 已完成设备告警、接口误码与最近变更比对：建议优先核查上联光功率与近期 ACL 策略变更。", None, "[]", "[]", 88, now_iso, None, None, None, "demo", 0, "mock", 0, 32, 88, 420, "estimated", 0, ""))
        msg_rows.append((f"{PREFIX}msg-{c_i + 1}-3", cid, 3, "user", "生成简要处置建议", None, "[]", "[]", 16, now_iso, None, None, None, "", 0, "mock", 0, 16, 0, 90, "estimated", 0, ""))
        case_rows.append((
            f"{PREFIX}case-{c_i + 1}", tenant_id, cid, title, ["open", "investigating", "resolved", "open"][c_i],
            "[DEMO模拟] 典型故障诊断演示案例", json.dumps({"site": SITE_SPECS[c_i][2]}),
            json.dumps(["检查CPU/内存趋势", "核查接口报错", "比对最近配置变更"]),
            json.dumps([]), json.dumps({"summary": "[DEMO模拟] 初步定位为突发流量/策略波动"}), json.dumps({}),
            admin_user, now_iso, now_iso, admin_id or admin_user,
        ))

    if dry_run:
        return {
            "sites": len(site_rows), "locations": len(loc_rows), "racks": len(final_rack_rows),
            "devices": len(device_rows), "physical_assets": len(asset_rows), "rack_devices": len(rack_dev_rows),
            "interfaces": len(iface_rows), "odf_frames": len(odf_frame_rows), "odf_ports": len(odf_port_rows),
            "prefixes": len(prefix_rows), "ip_addresses": len(ip_rows), "topology_links": len(topo_link_rows),
            "wan_links": len(wan_rows), "alarms": len(alarm_rows), "config_backups": len(cfg_backup_rows),
            "change_orders": len(chg_rows), "incident_tickets": len(ticket_rows), "ai_document": len(doc_rows),
        }

    # Execute inserts in dependency order
    counts["sites"] = _bulk_insert(conn, "sites", ["id","site_code","site_name","country","state_province","city","district","contact_name","contact_phone","contact_email","timezone","address","status","tenant_id","created_at","updated_at"], site_rows)
    counts["locations"] = _bulk_insert(conn, "locations", ["id","tenant_id","site_id","parent_id","location_type","code","name","status","revision","metadata_json","created_at","updated_at"], loc_rows)
    counts["rack_types"] = _bulk_insert(conn, "rack_types", ["id","name","vendor","model","total_u","width_mm","depth_mm","max_weight_kg","power_capacity_watts","allow_front_rear_mount","mount_policy","description","created_at","updated_at"], rack_type_rows)
    counts["racks"] = _bulk_insert(conn, "racks", ["id","site_id","rack_code","rack_name","name","datacenter","floor","room","row","room_name","row_name","total_u","used_u","available_u","power_capacity_w","power_capacity_watts","current_power_w","power_utilization","max_weight_kg","current_weight_kg","cooling_zone","status","placement_strategy","mount_policy","layout_revision","remarks","description","rack_type_id","width_mm","depth_mm","allow_front_rear_mount","location_id","mount_form","ip_rating"], final_rack_rows)
    counts["spatial_plans"] = _bulk_insert(conn, "spatial_plans", ["id","tenant_id","site_id","location_id","plan_kind","name","width_m","depth_m","origin_x_m","origin_y_m","axis_convention","meters_per_px","rotation_deg","background_storage_key","background_width_px","background_height_px","calibration_revision","revision","status","created_at","updated_at"], plan_rows)
    counts["spatial_layout_items"] = _bulk_insert(conn, "spatial_layout_items", ["id","plan_id","item_type","label","rack_id","asset_id","odf_frame_id","anchor_location_id","x_m","y_m","z_m","width_m","depth_m","height_m","rotation_deg","mount_surface","is_authoritative","metadata_json","revision","created_at","updated_at"], plan_item_rows)

    counts["credentials"] = _bulk_insert(conn, "credentials", ["id","credential_name","credential_type","username","account_role","encrypted_password","enable_password","private_key","snmp_community","created_at","snmp_server","snmp_security_level","snmp_auth_protocol","snmp_auth_password","snmp_priv_protocol","snmp_priv_password","snmp_context_name"], cred_rows)
    counts["device_types"] = len(dt_rows)
    counts["tag_categories"] = _bulk_insert(conn, "tag_categories", ["code","label","label_zh","description","exclusive","sort_order","is_system","is_active"], tag_cat_rows)
    counts["tag_definitions"] = _bulk_insert(conn, "tag_definitions", ["id","category","code","label","label_zh","color","icon","description","resource_types","exclusive_group","priority","source_type","is_system","is_active","sort_order","built_in","created_at","updated_at"], tag_def_rows)

    counts["devices"] = _bulk_insert(conn, "devices", ["id","hostname","ip_address","platform","status","compliance","sn","model","version","role","site","uptime","connection_method","username","password","current_config","config_history","cpu_usage","memory_usage","snmp_community","snmp_port","snmp_cpu_oid","snmp_memory_oid","snmp_metric_profile_id","cpu_history","memory_history","temp","fan_status","psu_status","tenant_id","credential_id","snmp_credential_id","ssh_algorithm_profile","snmp_collection_enabled","ha_role"], device_rows)
    counts["physical_assets"] = _bulk_insert(conn, "physical_assets", ["id","asset_type","asset_tag","serial_number","vendor","model","hostname","site_id","rack","rack_unit","rack_id","rack_position","rack_mount_kind","rack_location_status","management_ip","business_ip","device_role","vlan","uplink_switch","uplink_port","status","purchase_date","notes","created_at","updated_at","u_height","planned_start_u","device_category","tenant_id"], asset_rows)
    counts["rack_devices"] = _bulk_insert(conn, "rack_devices", ["id","name","rack_id","device_type_id","start_u","position","mount_kind","height_u","placement_status","placement_source","dimension_status","location_note","model_key","status","serial_number","asset_id","created_at","updated_at","stack_member_id"], rack_dev_rows)
    counts["interfaces"] = _bulk_insert(conn, "interfaces", ["id","device_id","interface_name","description","admin_status","oper_status","mac_address","mtu","speed","interface_type","duplex","bandwidth","parent_interface_id","channel_group","vrf_id","switchport_mode","access_vlan","native_vlan","allowed_vlans","ip_enabled","last_flapped","interface_role"], iface_rows)
    counts["tag_assignments"] = _bulk_insert(conn, "tag_assignments", ["resource_type","resource_id","tag_id","source_type","rule_id","inherited_from_type","inherited_from_id","expires_at","created_at","created_by"], tag_assign_rows)

    counts["odf_frames"] = _bulk_insert(conn, "odf_frames", ["id","site_id","frame_code","name","vendor","model","floor","room","row","rack_id","tray_count","ports_per_tray","total_cores","connector_type","fiber_mode","status","remarks","created_at","updated_at"], odf_frame_rows)
    counts["odf_trays"] = _bulk_insert(conn, "odf_trays", ["id","frame_id","tray_no","tray_code","label","port_count","fiber_mode","connector_type","status","remarks","created_at","updated_at"], odf_tray_rows)
    counts["odf_ports"] = _bulk_insert(conn, "odf_ports", ["id","frame_id","tray_id","tray_no","port_no","port_code","status","allocation_state","fault_flag","fault_reason","signal_status","fiber_type","connector_type","a_device_id","a_device_name","a_interface_name","a_rack_name","z_endpoint_type","z_device_id","z_device_name","z_interface_name","z_odf_frame_id","z_odf_port_code","z_peer_label","cable_tag","circuit_id","attenuation_db","remarks","updated_by","updated_at"], odf_port_rows)

    counts["vrfs"] = _bulk_insert(conn, "vrfs", ["id","vrf_name","rd","description","tenant_id"], vrf_rows)
    counts["ipam_address_spaces"] = _bulk_insert(conn, "ipam_address_spaces", ["id","security_tenant_id","name","kind","vrf_id","status","revision","created_at","updated_at"], space_rows)
    counts["ipam_rirs"] = _bulk_insert(conn, "ipam_rirs", ["id","name","slug","is_private","description","tenant_id","created_at","updated_at"], rir_rows)
    counts["ipam_aggregates"] = _bulk_insert(conn, "ipam_aggregates", ["id","prefix","prefix_cidr","ip_version","rir_id","date_added","description","tenant_id","created_at","updated_at"], agg_rows)
    counts["ipam_asns"] = _bulk_insert(conn, "ipam_asns", ["id","asn","rir_id","site_id","description","tenant_id","created_at","updated_at"], asn_rows)
    counts["ipam_route_targets"] = _bulk_insert(conn, "ipam_route_targets", ["id","name","description","tenant_id","created_at","updated_at"], rt_rows)
    counts["ipam_vlan_groups"] = _bulk_insert(conn, "ipam_vlan_groups", ["id","name","slug","scope_type","scope_id","min_vid","max_vid","description","tenant_id","created_at","updated_at"], vlan_group_rows)
    counts["vlans"] = _bulk_insert(conn, "vlans", ["id","vlan_id","name","site_id","status","tenant_id","discovery_source","first_discovered_at","last_discovered_at","discovery_run_id","vlan_group_id"], vlan_rows)
    counts["vlan_business_bindings"] = _bulk_insert(conn, "vlan_business_bindings", ["id","site_id","vrf_id","vlan_id","business_system","department","owner","business_level","status","description","created_at","updated_at"], binding_rows)
    counts["prefixes"] = _bulk_insert(conn, "prefixes", ["id","prefix","revision","vrf_id","vlan_id","site_id","tenant_id","status","name","gateway","description","created_at","updated_at","parent_prefix_id","network_type","gateway_device_id","gateway_interface_id","traceable","prefix_cidr","ip_version","prefix_len","classification_status","classification_source","classification_confidence","is_active","address_space_id"], prefix_rows)
    counts["ipam_pools"] = _bulk_insert(conn, "ipam_pools", ["id","name","prefix_id","revision","address_space_id","start_ip","end_ip","description","status","management_mode","allocation_allowed","mark_populated","mark_utilized","tenant_id","created_at","updated_at"], pool_rows)
    counts["ip_addresses"] = _bulk_insert(conn, "ip_addresses", ["id","subnet_id","revision","address","pool_id","hostname","device_id","interface_name","mac_address","device_type","status","description","last_seen","created_at","updated_at","ip_address","prefix_id","vrf_id","tenant_id","site_id","interface_id","address_inet","ip_version","released_at","available_after","expires_at","purpose","requested_by","source_type","source_ref","last_confirmed_at","confirmed_by","address_space_id"], ip_rows)
    counts["ipam_vips"] = _bulk_insert(conn, "ipam_vips", ["id","address","revision","address_inet","prefix_id","address_space_id","vip_type","device_id","interface_name","description","real_servers","status","tenant_id","created_at","updated_at","backup_device_id"], vip_rows)
    counts["ipam_dhcp_leases"] = _bulk_insert(conn, "ipam_dhcp_leases", ["id","address","revision","address_space_id","pool_id","external_id","scope_status","mac_address","hostname","dhcp_server","lease_state","tenant_id","lease_start","lease_end","created_at","updated_at"], lease_rows)
    counts["ipam_fhrp_groups"] = _bulk_insert(conn, "ipam_fhrp_groups", ["id","security_tenant_id","address_space_id","group_type","protocol","group_id","address_family","display_name","status","revision","created_at","updated_at"], fhrp_rows)
    counts["ipam_fhrp_group_members"] = _bulk_insert(conn, "ipam_fhrp_group_members", ["id","group_id","device_id","interface_id","interface_name","normalized_interface_name","role","priority","status","revision","created_at","updated_at"], fhrp_mem_rows)
    counts["ipam_fhrp_group_vips"] = _bulk_insert(conn, "ipam_fhrp_group_vips", ["id","group_id","vip_id","created_at"], fhrp_vip_rows)
    counts["ipam_current_endpoint_observations"] = _bulk_insert(conn, "ipam_current_endpoint_observations", ["source_device_id","observation_source","context_source","context_type","local_context_key","local_context_name","ip_address","mac_address","interface_name","normalized_interface_name","vlan_key","generation","observed_at","run_id","metadata_json"], endpoint_rows)

    counts["topology_nodes"] = _bulk_insert(conn, "topology_nodes", ["id","tenant_id","node_type","canonical_key","display_name","device_id","site_id","role_identity","function","zone","status","metadata_json","layout_override_json","first_seen","last_seen","created_at","updated_at"], topo_node_rows)
    counts["topology_links"] = _bulk_insert(conn, "topology_links", ["id","link_key","source_device_id","source_interface_id","source_hostname","source_port","source_port_normalized","target_device_id","target_interface_id","target_hostname","target_port","target_port_normalized","discovery_source","confidence","status","is_inferred","evidence_count","metadata_json","created_at","updated_at","last_seen","source_site_id","target_site_id","link_kind","source_aggregation_name","target_aggregation_name","aggregation_protocol","member_count","active_member_count","aggregation_bandwidth_mbps","members_json"], topo_link_rows)
    counts["topology_edges"] = _bulk_insert(conn, "topology_edges", ["id","tenant_id","source_node_id","target_node_id","source_interface","target_interface","relation_type","direction","existence","existence_confidence","semantic_confidence","status","is_manual","metadata_json","first_seen","last_seen","stale_at","created_at","updated_at","manual_confirmed","semantic_relation"], topo_edge_rows)
    counts["wan_links"] = _bulk_insert(conn, "wan_links", ["id","link_name","site_id","site_name","device_id","interface_id","interface_name","if_index","provider","circuit_number","public_ip","link_type","link_role","direction_mode","contracted_download_bps","contracted_upload_bps","collection_interval_sec","timezone","enabled","maintenance_window","notes","created_at","updated_at","tenant_id","configuration_version","service_type","business_purpose","overlay_type","access_medium"], wan_rows)
    counts["wan_link_current_status"] = _bulk_insert(conn, "wan_link_current_status", ["link_id","sampled_at","download_bps","upload_bps","download_util_pct","upload_util_pct","admin_status","oper_status","collection_status","health_status","active_alert_count","last_success_at","consecutive_down_count","updated_at","z_admin_status","z_oper_status","transport_status","application_status"], wan_status_rows)
    counts["wan_link_sla_policies"] = _bulk_insert(conn, "wan_link_sla_policies", ["link_id","tenant_id","policy_version","policy_json","updated_by","updated_at"], wan_sla_rows)

    counts["monitoring_collectors"] = _bulk_insert(conn, "monitoring_collectors", ["id","name","code","site_id","collector_type","status","enabled","management_address","remote_write_endpoint","last_heartbeat_at","last_config_version","last_config_applied_at","last_config_status","max_concurrency","queue_disk_limit_mb","software_version","vmagent_version","snmp_exporter_version","created_at","updated_at"], collector_rows)
    counts["monitoring_collection_plans"] = _bulk_insert(conn, "monitoring_collection_plans", ["id","name","cli_platform","description","config_json","enabled","created_at","updated_at"], plan_mon_rows)
    counts["alert_rules"] = _bulk_insert(conn, "alert_rules", ["id","name","metric_type","scope_type","scope_match_mode","scope_value","severity","threshold","enabled","created_at","updated_by","updated_at","for_duration_seconds","notification_channels_json","tenant_id","notification_group_names_json"], alert_rule_rows)
    counts["alarms"] = _bulk_insert(conn, "alarms", ["id","device_id","severity","source","alarm_type","alarm_time","clear_time","status"], alarm_rows)
    counts["alert_events"] = _bulk_insert(conn, "alert_events", ["id","dedupe_key","source","severity","title","message","device_id","interface_name","created_at","resolved_at","workflow_status","assignee","ack_by","ack_at","note","updated_at","pending_since","recovery_since","resolve_type","flap_count","is_suppressed","suppression_type","suppressed_by_alert_id","root_alert_id","correlation_id","correlation_confidence","storm_id","suggested_severity","impact_score","rule_version"], alert_event_rows)
    counts["alert_maintenance_windows"] = _bulk_insert(conn, "alert_maintenance_windows", ["id","name","target_ip","target_ips_json","selection_mode","condition_logic","match_conditions_json","title_pattern","message_pattern","starts_at","ends_at","notify_user_ids","reason","status","created_by","created_at","updated_at","last_match_count"], maint_rows)
    counts["device_health_samples"] = _bulk_insert(conn, "device_health_samples", ["ts","device_id","hostname","status","health_status","health_score","open_alert_count","critical_open_alerts","major_open_alerts","warning_open_alerts","interface_down_count","interface_flap_count","high_util_interface_count","interface_error_count","health_summary","health_reasons_json","health_score_available","availability_status","collection_status","data_confidence"], health_sample_rows)
    counts["capacity_snapshots"] = _bulk_insert(conn, "capacity_snapshots", ["id","device_id","hostname","interface_name","snapshot_date","avg_in_util","avg_out_util","peak_in_util","peak_out_util","bandwidth_mbps","cpu_avg","memory_avg","created_at"], cap_rows)
    counts["inspection_runs"] = _bulk_insert(conn, "inspection_runs", ["id","schedule_id","trigger_type","scope_type","scope_filter","status","started_at","completed_at","total_devices","success_count","failed_count","unreachable_count","healthy_count","warning_count","critical_count","avg_health_score","summary_json","created_by","analysis_summary_json"], insp_rows)

    counts["config_backup_policies"] = _bulk_insert(conn, "config_backup_policies", ["id","name","description","enabled","cron_expr","timezone","priority","scope_json","config_types_json","change_only","retention_days","max_versions_per_device","concurrency","retry_count","timeout_seconds","collect_startup_config","tftp_enabled","tftp_server","tftp_port","tftp_path_prefix","created_by","updated_by","created_at","updated_at","tftp_protocol","tftp_username","tftp_password"], cfg_policy_rows)
    counts["config_backups"] = _bulk_insert(conn, "config_backups", ["id","device_id","config_type","backup_time","file_path","config_hash"], cfg_backup_rows)
    counts["config_compliance_rules"] = _bulk_insert(conn, "config_compliance_rules", ["id","name","description","scope_json","rule_type","pattern","minimum_count","severity","remediation","enabled","created_by","created_at","updated_at"], cfg_rule_rows)
    counts["config_compliance_scan_results"] = _bulk_insert(conn, "config_compliance_scan_results", ["id","device_id","snapshot_id","compliant_count","noncompliant_count","compliance_rate","findings_json","status","created_by","created_at"], cfg_scan_rows)
    counts["config_drift_results"] = _bulk_insert(conn, "config_drift_results", ["id","device_id","hostname","baseline_snapshot_id","current_snapshot_id","drift_status","added_lines","removed_lines","changed_lines","diff_summary","checked_at","baseline_source","diff_mode"], cfg_drift_rows)
    counts["compliance_rules"] = _bulk_insert(conn, "compliance_rules", ["id","name","description","category","severity","platforms_json","logic_json","remediation","reference","enabled","is_builtin","created_at","updated_at"], comp_rule_rows)
    counts["compliance_findings"] = _bulk_insert(conn, "compliance_findings", ["id","fingerprint","rule_id","device_id","run_id","severity","category","title","description","status","observed_value","evidence","remediation","owner","note","first_seen_at","last_seen_at","resolved_at"], comp_finding_rows)

    counts["jobs"] = _bulk_insert(conn, "jobs", ["id","device_id","task_name","status","output","created_at","job_type","created_by","started_at","finished_at","updated_at","progress","total_targets","success_count","failed_count","cancel_requested","error_summary","concurrency_limit","retry_limit","timeout_seconds","scope_json"], job_rows)
    counts["scheduled_jobs"] = _bulk_insert(conn, "scheduled_jobs", ["id","name","job_type","action_type","cron_expr","scheduled_at","device_scope","device_filter","command","device_ids_json","platform","enabled","created_at","updated_at","last_status","created_by","next_run_at","last_run_at","deleted_at"], sjob_rows)
    counts["scheduled_job_runs"] = _bulk_insert(conn, "scheduled_job_runs", ["run_id","run_key","job_id","job_name","job_type","action_type","trigger_type","scheduled_for","grant_id","grant_version","snapshot_hash","ticket_source_type","ticket_id","ticket_number","ticket_title","change_order_id","change_order_number","owner_id","tenant_id","status","started_at","finished_at","target_count","success_count","failed_count","error_code","error_summary","execution_id","resolved_from_status","resolved_outcome","resolved_by_id","resolved_by_username","resolved_at","resolution_note","created_at","updated_at"], sjob_run_rows)
    counts["change_orders"] = _bulk_insert(conn, "change_orders", ["id","order_number","title","description","order_type","priority","status","requester_id","authorization_exempt","actual_start","approval_token","rejected_reason","created_at","updated_at","initial_reviewer_id","control_sheet_json","incident_id","tenant_id","emergency_reason","emergency_review_owner_id","emergency_review_due_at","emergency_review_status","emergency_reviewed_by_id","emergency_reviewed_by","emergency_reviewed_at","emergency_review_note"], chg_rows)
    counts["monitoring_incidents"] = _bulk_insert(conn, "monitoring_incidents", ["id","incident_key","title","summary","severity","status","source","root_cause_alert_id","primary_device_id","site","first_seen_at","last_seen_at","impact_device_count","impact_alert_count","acknowledged_by","acknowledged_at","assigned_to","resolved_at","created_at","updated_at"], mon_inc_rows)
    counts["incident_tickets"] = _bulk_insert(conn, "incident_tickets", ["id","ticket_number","source_incident_id","tenant_id","title","description","severity","priority","status","primary_device_id","site_id","device_group_id","assigned_group_id","assignee_id","assignee_username","created_by_id","created_by_username","merged_into_id","source_status","created_at","updated_at","closed_at"], ticket_rows)
    counts["service_catalog_items"] = _bulk_insert(conn, "service_catalog_items", ["id","tenant_id","item_key","name","description","current_version","active","created_by_id","created_by_username","created_at","updated_at"], cat_rows)
    counts["service_catalog_versions"] = _bulk_insert(conn, "service_catalog_versions", ["id","catalog_item_id","version","request_schema_json","requires_approval","assignment_group_id","approval_group_id","fulfillment_instructions","acceptance_criteria","sla_policy_version_id","published_by_id","published_by_username","published_at"], cat_ver_rows)
    counts["service_requests"] = _bulk_insert(conn, "service_requests", ["id","request_number","catalog_item_id","catalog_version_id","tenant_id","title","priority","status","requester_id","requester_username","assignment_group_id","assignee_id","assignee_username","approval_group_id","details_json","catalog_snapshot_json","delivery_summary","delivery_evidence_json","created_at","updated_at","completed_at"], req_rows)

    counts["pam_sessions"] = _bulk_insert(conn, "pam_sessions", ["id","request_id","asset_id","device_id","requester_username","access_level","session_kind","login_username","connect_method","target_ip","target_port","target_scheme","target_path","web_profile_id","agent_id","agent_token_hash","last_heartbeat_at","recording_status","status","connected_at","closed_at","close_reason","duration_seconds","command_count","recording_path","risk_level","risk_summary","target_hostname","archived","session_token","token_expires_at","token_consumed","created_at","updated_at","tenant_id","source_type","platform_user_id","device_account_id"], pam_rows)
    counts["audit_events"] = _bulk_insert(conn, "audit_events", ["id","event_type","category","severity","status","actor_id","actor_username","actor_role","source_ip","target_type","target_id","target_name","device_id","job_id","execution_id","snapshot_id","summary","details_json","created_at","request_id","before_json","after_json"], audit_rows)

    counts["ai_knowledge_base"] = _bulk_insert(conn, "ai_knowledge_base", ["id","name","description","enabled","created_by","created_at","tenant_id","acl_json"], kb_rows)
    counts["ai_document"] = _bulk_insert(conn, "ai_document", ["id","knowledge_base_id","name","source","vendor","platform","version","status","created_at","updated_at","tenant_id","acl_json","source_trust_level","knowledge_source_type","metadata_json","normalized_content","content_hash","chunking_version","ingestion_status","document_id","document_category","product_family","product_series","product_model","os_family","os_generation","software_train","software_release","cli_platform","feature_domain","feature","subfeature","risk_level","verification_level","rag_priority","metadata_parse_status","metadata_parse_error","original_content","exclude_from_rag","embedding_model","embedding_dimensions","embedding_version","chunker_version","parser_version","document_version","index_version","embedding_mode","embedding_contract_version","fts_text","retrieval_index_version","canonical_url","source_kind","source_content_hash","source_fetched_at","source_etag","source_last_modified","source_http_status","source_byte_size","source_parser_name","source_parser_version","source_raw_content_ref","source_validation_status","lifecycle_status","lifecycle_revision","lifecycle_changed_at","lifecycle_changed_by","lifecycle_reason","current_version_id","metadata_governance_status","metadata_governance_reason"], doc_rows)
    counts["ai_conversations"] = _bulk_insert(conn, "ai_conversations", ["id","tenant_id","user_id_opaque","title","status","context_budget","created_at","updated_at","selected_model_id","model_locked","clarification_state_json","clarification_state_version","clarification_updated_at"], conv_rows)
    counts["ai_messages"] = _bulk_insert(conn, "ai_messages", ["id","conversation_id","sequence_no","role","content_safe","reasoning_internal","tool_calls_json","citations_json","token_count","created_at","requested_model_id","actual_model_id","provider_id","route_reason","fallback_used","execution_mode","external_egress","input_tokens","output_tokens","latency_ms","token_source","cached_tokens","authorization_scope_hash"], msg_rows)
    counts["ai_diagnostic_cases"] = _bulk_insert(conn, "ai_diagnostic_cases", ["id","tenant_id","conversation_id","title","status","symptom_safe","scope_json","plan_json","evidence_json","conclusion_json","handoff_json","created_by","created_at","updated_at","created_by_opaque"], case_rows)

    # Bump CMDB read versions so cached views immediately refresh
    if _table_exists(conn, "cmdb_read_versions"):
        for ns in ("sites", "locations", "devices", "interfaces", "vlans", "vrfs", "bindings", "assets", "racks", "ipam"):
            conn.execute(
                "INSERT INTO cmdb_read_versions (domain, scope_key, revision, updated_at) VALUES (?, '', 1, ?) "
                "ON CONFLICT (domain, scope_key) DO UPDATE SET revision = cmdb_read_versions.revision + 1, updated_at = EXCLUDED.updated_at",
                (ns, now_iso),
            )

    conn.commit()
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed or clean idempotent full-module Nexora demo data.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dry-run", action="store_true", help="Preview row counts without modifying DB.")
    group.add_argument("--apply", action="store_true", help="Insert demo data idempotently (demo- prefix).")
    group.add_argument("--cleanup", action="store_true", help="Delete only demo- prefixed rows.")
    args = parser.parse_args()

    with get_db_connection() as conn:
        if args.cleanup:
            res = cleanup_demo_data(conn)
            print(json.dumps({"action": "cleanup", "deleted": res}, ensure_ascii=False, indent=2))
        elif args.dry_run:
            res = seed_demo_data(conn, dry_run=True)
            print(json.dumps({"action": "dry-run", "planned": res}, ensure_ascii=False, indent=2))
        else:
            res = seed_demo_data(conn, dry_run=False)
            print(json.dumps({"action": "apply", "inserted_or_checked": res}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
