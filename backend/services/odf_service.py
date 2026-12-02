"""
odf_service.py — ODF 光纤配线架 CMDB 服务层

Provides authoritative CMDB CRUD and fiber cross-connect lifecycle management for:
  - ``odf_frames``: Optical Distribution Frame cabinets (site/floor/room/row/vendor/model/capacity)
  - ``odf_trays``:  Modular splice/patch subracks (e.g. 12 trays × 48 cores = 576F)
  - ``odf_ports``:  Sparse-stored active/reserved/faulty LC/SC/MPO fiber terminations
                    linking A-end (network device + interface) <-> ODF tray/port <-> Z-end
                    (peer device, peer ODF, or carrier circuit).

Uses sparse storage in ``odf_ports`` (only non-idle or annotated ports are persisted)
and projects full tray matrices on read so even 100+ ODF frames (50,000+ cores) stay fast.
"""

from __future__ import annotations

import logging
import re
import threading
import uuid
from datetime import datetime, timezone
from typing import Any

from services import rack_service

logger = logging.getLogger(__name__)
_ODF_SCHEMA_LOCK = threading.Lock()
_ODF_SCHEMA_READY = False

VALID_CONNECTOR_TYPES = frozenset({'LC/UPC', 'LC/APC', 'SC/UPC', 'SC/APC', 'MPO-12', 'MPO-24', 'FC/UPC'})
VALID_FIBER_MODES = frozenset({'OS2', 'OM4', 'OM3', 'mixed'})
VALID_FRAME_STATUSES = frozenset({'active', 'planned', 'maintenance', 'retired'})
VALID_PORT_STATUSES = frozenset({'idle', 'occupied', 'reserved', 'fault'})
VALID_ALLOCATION_STATES = frozenset({'idle', 'occupied', 'reserved'})
VALID_SIGNAL_STATUSES = frozenset({'unmonitored', 'healthy', 'degraded', 'los'})
VALID_Z_ENDPOINT_TYPES = frozenset({'device', 'odf', 'carrier', 'other'})

_PORT_CODE_RE = re.compile(r'^A(\d{1,3})-(\d{1,3})$', re.IGNORECASE)


class OdfServiceError(ValueError):
    """Structured domain error for ODF validation (422) and conflict (409) responses."""

    def __init__(
        self,
        message: str,
        *,
        code: str = 'ODF_VALIDATION_ERROR',
        status_code: int = 422,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details or {}


def _is_sqlite_conn(conn) -> bool:
    mod = getattr(type(conn), '__module__', '') or ''
    return mod.startswith('sqlite3')


def _table_exists(conn, table_name: str) -> bool:
    if _is_sqlite_conn(conn):
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name = ? LIMIT 1",
            (table_name,),
        ).fetchone()
        return row is not None
    row = conn.execute("SELECT to_regclass(?)", (table_name,)).fetchone()
    return bool(row and row[0])


def _extract_polish(connector_type: str) -> str | None:
    upper = str(connector_type or '').strip().upper()
    if '/UPC' in upper:
        return 'UPC'
    if '/APC' in upper:
        return 'APC'
    return None


def _has_connection_facts(port: dict[str, Any]) -> bool:
    for key in (
        'a_device_id', 'a_device_name', 'a_interface_name',
        'z_device_id', 'z_device_name', 'z_interface_name',
        'z_odf_frame_id', 'z_odf_port_code', 'z_peer_label',
        'cable_tag', 'circuit_id',
    ):
        if str(port.get(key) or '').strip():
            return True
    return False


def _normalize_port_record(port: dict[str, Any]) -> dict[str, Any]:
    """Ensure decoupled state dimensions (allocation_state, fault_flag, signal_status) are populated consistently."""
    p = dict(port)
    raw_status = str(p.get('status') or 'idle').strip().lower()
    raw_alloc = str(p.get('allocation_state') or '').strip().lower()

    if raw_alloc in VALID_ALLOCATION_STATES:
        alloc = raw_alloc
        fault_flag = bool(p.get('fault_flag'))
    else:
        if raw_status in VALID_ALLOCATION_STATES:
            alloc = raw_status
            fault_flag = bool(p.get('fault_flag'))
        elif raw_status == 'fault':
            alloc = 'occupied' if _has_connection_facts(p) else 'idle'
            fault_flag = True
        else:
            alloc = 'idle'
            fault_flag = bool(p.get('fault_flag'))

    sig = str(p.get('signal_status') or 'unmonitored').strip().lower()
    if sig not in VALID_SIGNAL_STATUSES:
        sig = 'unmonitored'

    p['allocation_state'] = alloc
    p['fault_flag'] = fault_flag
    p['fault_reason'] = str(p.get('fault_reason') or '')
    p['signal_status'] = sig
    p['status'] = 'fault' if fault_flag else alloc
    return p


def _parse_port_code(port_code: str) -> tuple[int, int] | None:
    m = _PORT_CODE_RE.match(str(port_code or '').strip())
    if not m:
        return None
    return int(m.group(1)), int(m.group(2))


def _metrics_scope_dict(occupied_cores: int, patch_cord_count: int) -> dict[str, Any]:
    return {
        'unit': 'fiber_core',
        'capacity_basis': 'installed_tray_ports',
        'utilization_formula': 'occupied_cores / installed_cores * 100',
        'occupied_cores': occupied_cores,
        'patch_cord_count': patch_cord_count,
        'note': 'occupied_cores 按唯一已安装光纤芯数统计（含故障在用芯）；patch_cord_count 按逻辑跳纤/电路条数统计。',
    }


def _compute_frame_metrics(
    frame: dict[str, Any],
    trays: list[dict[str, Any]],
    ports: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[int, dict[str, int]]]:
    """Single source of truth for unique installed channel capacity, decoupled state counts, and patch-cord counts."""
    tray_port_limits: dict[int, int] = {}
    for t in trays:
        tno = int(t['tray_no'])
        tray_port_limits[tno] = max(0, int(t.get('port_count') or 0))

    installed_cores = sum(tray_port_limits.values())
    design_cores = max(0, int(frame.get('tray_count') or 0) * int(frame.get('ports_per_tray') or 0))

    # Deduplicate by unique installed channel ID (tray_no, port_no)
    unique_ports: dict[tuple[int, int], dict[str, Any]] = {}
    for raw in ports:
        p = _normalize_port_record(raw)
        tno = int(p.get('tray_no') or 0)
        pno = int(p.get('port_no') or 0)
        limit = tray_port_limits.get(tno, 0)
        if pno < 1 or pno > limit:
            continue
        unique_ports[(tno, pno)] = p

    tray_stats: dict[int, dict[str, int]] = {
        tno: {'occupied': 0, 'reserved': 0, 'fault': 0, 'allocatable': limit}
        for tno, limit in tray_port_limits.items()
    }

    occupied = 0
    reserved = 0
    fault = 0
    occupied_and_fault = 0
    non_allocatable = 0
    patch_cord_keys: set[tuple[str, ...]] = set()

    for (tno, pno), p in unique_ports.items():
        alloc = p['allocation_state']
        is_fault = bool(p['fault_flag'])
        if alloc == 'occupied':
            occupied += 1
            tray_stats[tno]['occupied'] += 1
            cable_tag = str(p.get('cable_tag') or '').strip()
            circuit_id = str(p.get('circuit_id') or '').strip()
            if cable_tag:
                patch_cord_keys.add(('cable', cable_tag))
            elif circuit_id:
                patch_cord_keys.add(('circuit', circuit_id))
            else:
                patch_cord_keys.add(('port', str(tno), str(pno)))
        elif alloc == 'reserved':
            reserved += 1
            tray_stats[tno]['reserved'] += 1
        if is_fault:
            fault += 1
            tray_stats[tno]['fault'] += 1
            if alloc == 'occupied':
                occupied_and_fault += 1
        if alloc != 'idle' or is_fault:
            non_allocatable += 1
            tray_stats[tno]['allocatable'] = max(0, tray_stats[tno]['allocatable'] - 1)

    allocatable = max(0, installed_cores - non_allocatable)
    utilization_pct = round((occupied / installed_cores) * 100, 1) if installed_cores > 0 else 0.0
    patch_cord_count = len(patch_cord_keys)

    metrics = {
        'design_cores': design_cores,
        'installed_cores': installed_cores,
        'total_cores': installed_cores,
        'occupied_cores': occupied,
        'reserved_cores': reserved,
        'fault_cores': fault,
        'occupied_and_fault_cores': occupied_and_fault,
        'allocatable_cores': allocatable,
        'idle_cores': allocatable,
        'patch_cord_count': patch_cord_count,
        'utilization_pct': utilization_pct,
        'metrics_scope': _metrics_scope_dict(occupied, patch_cord_count),
    }
    return metrics, tray_stats


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _row_to_dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if hasattr(row, 'keys'):
        return {k: row[k] for k in row.keys()}
    return dict(row)


def ensure_odf_tables(conn, *, force: bool = False) -> None:
    """Idempotently ensure ODF CMDB tables and indexes exist on PostgreSQL."""
    global _ODF_SCHEMA_READY
    if _ODF_SCHEMA_READY and not force:
        return
    with _ODF_SCHEMA_LOCK:
        if _ODF_SCHEMA_READY and not force:
            return
        _ensure_odf_tables_locked(conn)
        _ODF_SCHEMA_READY = True


def _ensure_odf_tables_locked(conn) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS odf_frames (
            id VARCHAR(50) PRIMARY KEY,
            site_id VARCHAR(50) NOT NULL,
            frame_code VARCHAR(64) NOT NULL UNIQUE,
            name VARCHAR(120) NOT NULL,
            vendor VARCHAR(80) DEFAULT '',
            model VARCHAR(120) DEFAULT '',
            floor VARCHAR(100) DEFAULT '',
            room VARCHAR(100) DEFAULT '',
            row VARCHAR(50) DEFAULT '',
            rack_id VARCHAR(50) DEFAULT '',
            tray_count INTEGER NOT NULL DEFAULT 12,
            ports_per_tray INTEGER NOT NULL DEFAULT 48,
            total_cores INTEGER NOT NULL DEFAULT 576,
            connector_type VARCHAR(24) NOT NULL DEFAULT 'LC/UPC',
            fiber_mode VARCHAR(24) NOT NULL DEFAULT 'OS2',
            status VARCHAR(24) NOT NULL DEFAULT 'active',
            remarks TEXT DEFAULT '',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            FOREIGN KEY (site_id) REFERENCES sites (id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS odf_trays (
            id VARCHAR(50) PRIMARY KEY,
            frame_id VARCHAR(50) NOT NULL,
            tray_no INTEGER NOT NULL,
            tray_code VARCHAR(32) NOT NULL,
            label VARCHAR(160) DEFAULT '',
            port_count INTEGER NOT NULL DEFAULT 48,
            fiber_mode VARCHAR(24) NOT NULL DEFAULT 'OS2',
            connector_type VARCHAR(24) NOT NULL DEFAULT 'LC/UPC',
            status VARCHAR(24) NOT NULL DEFAULT 'active',
            remarks TEXT DEFAULT '',
            created_at TEXT DEFAULT '',
            updated_at TEXT DEFAULT '',
            FOREIGN KEY (frame_id) REFERENCES odf_frames (id) ON DELETE CASCADE,
            UNIQUE (frame_id, tray_no)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS odf_ports (
            id VARCHAR(50) PRIMARY KEY,
            frame_id VARCHAR(50) NOT NULL,
            tray_id VARCHAR(50) NOT NULL,
            tray_no INTEGER NOT NULL,
            port_no INTEGER NOT NULL,
            port_code VARCHAR(48) NOT NULL,
            status VARCHAR(24) NOT NULL DEFAULT 'occupied',
            allocation_state VARCHAR(24) NOT NULL DEFAULT '',
            fault_flag INTEGER NOT NULL DEFAULT 0,
            fault_reason TEXT DEFAULT '',
            signal_status VARCHAR(24) NOT NULL DEFAULT 'unmonitored',
            fiber_type VARCHAR(24) NOT NULL DEFAULT 'OS2',
            connector_type VARCHAR(24) NOT NULL DEFAULT 'LC/UPC',
            a_device_id VARCHAR(64) DEFAULT '',
            a_device_name VARCHAR(160) DEFAULT '',
            a_interface_name VARCHAR(120) DEFAULT '',
            a_rack_name VARCHAR(120) DEFAULT '',
            z_endpoint_type VARCHAR(24) NOT NULL DEFAULT 'device',
            z_device_id VARCHAR(64) DEFAULT '',
            z_device_name VARCHAR(160) DEFAULT '',
            z_interface_name VARCHAR(120) DEFAULT '',
            z_odf_frame_id VARCHAR(50) DEFAULT '',
            z_odf_port_code VARCHAR(48) DEFAULT '',
            z_peer_label VARCHAR(200) DEFAULT '',
            cable_tag VARCHAR(120) DEFAULT '',
            circuit_id VARCHAR(120) DEFAULT '',
            attenuation_db REAL,
            remarks TEXT DEFAULT '',
            updated_by VARCHAR(80) DEFAULT '',
            updated_at TEXT DEFAULT '',
            FOREIGN KEY (frame_id) REFERENCES odf_frames (id) ON DELETE CASCADE,
            FOREIGN KEY (tray_id) REFERENCES odf_trays (id) ON DELETE CASCADE,
            UNIQUE (tray_id, port_no)
        )
        """
    )

    _ensure_odf_port_columns(conn)
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_frames_site_id ON odf_frames(site_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_trays_frame_no ON odf_trays(frame_id, tray_no)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_ports_frame_tray_port ON odf_ports(frame_id, tray_no, port_no)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_ports_a_device ON odf_ports(a_device_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_ports_z_device ON odf_ports(z_device_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_ports_z_odf ON odf_ports(z_odf_frame_id, z_odf_port_code)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_odf_ports_status ON odf_ports(frame_id, status)")
    conn.commit()


def _ensure_odf_port_columns(conn) -> None:
    """Idempotently add decoupled state columns to pre-existing odf_ports tables (SQLite & PostgreSQL)."""
    new_columns = (
        ('allocation_state', "VARCHAR(24) NOT NULL DEFAULT ''"),
        ('fault_flag', "INTEGER NOT NULL DEFAULT 0"),
        ('fault_reason', "TEXT DEFAULT ''"),
        ('signal_status', "VARCHAR(24) NOT NULL DEFAULT 'unmonitored'"),
    )
    existing: set[str] = set()
    if _is_sqlite_conn(conn):
        rows = conn.execute("PRAGMA table_info(odf_ports)").fetchall()
        for r in rows:
            existing.add(str(_row_to_dict(r).get('name') or '').lower())
    else:
        rows = conn.execute(
            """
            SELECT column_name
            FROM information_schema.columns
            WHERE table_name = 'odf_ports' AND table_schema = current_schema()
            """
        ).fetchall()
        for r in rows:
            existing.add(str(_row_to_dict(r).get('column_name') or '').lower())
    for col_name, col_ddl in new_columns:
        if col_name.lower() not in existing:
            conn.execute(f"ALTER TABLE odf_ports ADD COLUMN {col_name} {col_ddl}")


def _format_tray_code(tray_no: int) -> str:
    return f"A{tray_no:02d}"


def _format_port_code(tray_code: str, port_no: int) -> str:
    return f"{tray_code}-{port_no:02d}"


def _build_scope_filters(
    *,
    site_id: str = '',
    keyword: str = '',
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> tuple[str, list[Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if site_id:
        clauses.append("f.site_id = ?")
        params.append(site_id)
    if tenant_id is not None:
        clauses.append("COALESCE(s.tenant_id, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            clauses.append("1 = 0")
        else:
            ph = ','.join('?' for _ in allowed_site_ids)
            clauses.append(f"f.site_id IN ({ph})")
            params.extend(allowed_site_ids)
    if keyword.strip():
        pat = f"%{keyword.strip().lower()}%"
        clauses.append(
            "("
            "LOWER(COALESCE(f.name, '')) LIKE ? OR "
            "LOWER(COALESCE(f.frame_code, '')) LIKE ? OR "
            "LOWER(COALESCE(f.vendor, '')) LIKE ? OR "
            "LOWER(COALESCE(f.model, '')) LIKE ? OR "
            "LOWER(COALESCE(f.room, '')) LIKE ? OR "
            "LOWER(COALESCE(s.site_code, '')) LIKE ? OR "
            "LOWER(COALESCE(s.site_name, '')) LIKE ?"
            ")"
        )
        params.extend([pat] * 7)
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    return where_sql, params


def list_odf_frames(
    conn,
    *,
    site_id: str = '',
    keyword: str = '',
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> list[dict[str, Any]]:
    where_sql, params = _build_scope_filters(
        site_id=site_id,
        keyword=keyword,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    rows = conn.execute(
        f"""
        SELECT f.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
        FROM odf_frames f
        LEFT JOIN sites s ON s.id = f.site_id
        {where_sql}
        ORDER BY COALESCE(s.site_code, ''), COALESCE(f.room, ''), COALESCE(f.row, ''), f.name
        """,
        tuple(params),
    ).fetchall()
    frames = [_row_to_dict(r) for r in rows]
    if not frames:
        return []

    frame_ids = [str(f['id']) for f in frames]
    ph = ','.join('?' for _ in frame_ids)

    # Fetch all trays and sparse ports for these frames in 2 batched queries and compute unified metrics
    tray_rows = conn.execute(
        f"""
        SELECT id, frame_id, tray_no, tray_code, label, port_count, fiber_mode, connector_type, status, remarks
        FROM odf_trays
        WHERE frame_id IN ({ph})
        ORDER BY frame_id, tray_no
        """,
        tuple(frame_ids),
    ).fetchall()
    trays_raw_by_frame: dict[str, list[dict[str, Any]]] = {fid: [] for fid in frame_ids}
    for raw in tray_rows:
        t = _row_to_dict(raw)
        fid = str(t.get('frame_id') or '')
        if fid in trays_raw_by_frame:
            trays_raw_by_frame[fid].append(t)

    port_rows = conn.execute(
        f"""
        SELECT *
        FROM odf_ports
        WHERE frame_id IN ({ph})
        """,
        tuple(frame_ids),
    ).fetchall()
    ports_raw_by_frame: dict[str, list[dict[str, Any]]] = {fid: [] for fid in frame_ids}
    for raw in port_rows:
        p = _row_to_dict(raw)
        fid = str(p.get('frame_id') or '')
        if fid in ports_raw_by_frame:
            ports_raw_by_frame[fid].append(p)

    enriched: list[dict[str, Any]] = []
    for f in frames:
        fid = str(f['id'])
        raw_trays = trays_raw_by_frame.get(fid, [])
        raw_ports = ports_raw_by_frame.get(fid, [])
        metrics, tray_stats = _compute_frame_metrics(f, raw_trays, raw_ports)
        tray_summaries: list[dict[str, Any]] = []
        for t in raw_trays:
            tno = int(t['tray_no'])
            st = tray_stats.get(tno, {'occupied': 0, 'reserved': 0, 'fault': 0, 'allocatable': int(t.get('port_count') or 0)})
            tray_summaries.append({
                'id': t['id'],
                'tray_no': tno,
                'tray_code': t['tray_code'],
                'label': t.get('label') or '',
                'port_count': max(0, int(t.get('port_count') or 0)),
                'fiber_mode': t.get('fiber_mode') or 'OS2',
                'connector_type': t.get('connector_type') or 'LC/UPC',
                'occupied_count': st['occupied'],
                'reserved_count': st['reserved'],
                'fault_count': st['fault'],
                'allocatable_count': st['allocatable'],
                'idle_count': st['allocatable'],
            })
        enriched.append({
            **f,
            'site_label': f.get('site_name') or f.get('site_code') or f.get('site_id') or '',
            **metrics,
            'trays': tray_summaries,
        })
    return enriched


def get_odf_stats(
    conn,
    *,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    frames = list_odf_frames(
        conn,
        tenant_id=tenant_id,
        allowed_site_ids=allowed_site_ids,
    )
    design_cores = sum(int(f.get('design_cores') or 0) for f in frames)
    installed_cores = sum(int(f.get('installed_cores') or 0) for f in frames)
    occupied = sum(int(f.get('occupied_cores') or 0) for f in frames)
    reserved = sum(int(f.get('reserved_cores') or 0) for f in frames)
    fault = sum(int(f.get('fault_cores') or 0) for f in frames)
    occupied_and_fault = sum(int(f.get('occupied_and_fault_cores') or 0) for f in frames)
    allocatable = sum(int(f.get('allocatable_cores') or 0) for f in frames)
    patch_cord_count = sum(int(f.get('patch_cord_count') or 0) for f in frames)
    return {
        'total_frames': len(frames),
        'total_trays': sum(len(f.get('trays') or []) for f in frames),
        'design_cores': design_cores,
        'installed_cores': installed_cores,
        'total_cores': installed_cores,
        'occupied_cores': occupied,
        'reserved_cores': reserved,
        'fault_cores': fault,
        'occupied_and_fault_cores': occupied_and_fault,
        'allocatable_cores': allocatable,
        'idle_cores': allocatable,
        'patch_cord_count': patch_cord_count,
        'utilization_pct': round((occupied / installed_cores) * 100, 1) if installed_cores > 0 else 0.0,
        'metrics_scope': _metrics_scope_dict(occupied, patch_cord_count),
    }


def get_odf_frame(conn, frame_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.*, s.site_code, s.site_name, s.tenant_id AS site_tenant_id
        FROM odf_frames f
        LEFT JOIN sites s ON s.id = f.site_id
        WHERE f.id = ?
        """,
        (frame_id,),
    ).fetchone()
    if not row:
        raise ValueError(f"ODF frame not found: {frame_id}")
    data = _row_to_dict(row)
    data['site_label'] = data.get('site_name') or data.get('site_code') or data.get('site_id') or ''
    return data


def create_odf_frame(
    conn,
    *,
    name: str,
    site_id: str = '',
    frame_code: str = '',
    vendor: str = 'Huawei',
    model: str = 'GPX147-576F',
    floor: str = '',
    room: str = '',
    row: str = '',
    rack_id: str = '',
    tray_count: int = 12,
    ports_per_tray: int = 48,
    connector_type: str = 'LC/UPC',
    fiber_mode: str = 'OS2',
    status: str = 'active',
    remarks: str = '',
) -> dict[str, Any]:
    cleaned_name = str(name or '').strip()
    if not cleaned_name:
        raise ValueError("ODF name is required")
    tray_count = max(1, min(24, int(tray_count or 12)))
    ports_per_tray = max(12, min(96, int(ports_per_tray or 48)))
    connector_type = str(connector_type or 'LC/UPC').strip()
    if connector_type not in VALID_CONNECTOR_TYPES:
        raise ValueError(f"connector_type must be one of {sorted(VALID_CONNECTOR_TYPES)}")
    fiber_mode = str(fiber_mode or 'OS2').strip()
    if fiber_mode not in VALID_FIBER_MODES:
        raise ValueError(f"fiber_mode must be one of {sorted(VALID_FIBER_MODES)}")
    status = str(status or 'active').strip().lower()
    if status not in VALID_FRAME_STATUSES:
        raise ValueError(f"status must be one of {sorted(VALID_FRAME_STATUSES)}")

    resolved_site_id, _site_code, _site_name = rack_service._resolve_site(conn, site_id, '')
    frame_id = str(uuid.uuid4())
    code = str(frame_code or '').strip() or f"ODF_{uuid.uuid4().hex[:8].upper()}"
    dup = conn.execute("SELECT id FROM odf_frames WHERE frame_code = ? LIMIT 1", (code,)).fetchone()
    if dup:
        raise ValueError(f"ODF frame_code already exists: {code}")

    total_cores = tray_count * ports_per_tray
    now = _utc_now()
    conn.execute(
        """
        INSERT INTO odf_frames (
            id, site_id, frame_code, name, vendor, model, floor, room, row, rack_id,
            tray_count, ports_per_tray, total_cores, connector_type, fiber_mode, status,
            remarks, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            frame_id, resolved_site_id, code, cleaned_name,
            str(vendor or '').strip(), str(model or '').strip(),
            str(floor or '').strip(), str(room or '').strip(), str(row or '').strip(),
            str(rack_id or '').strip(),
            tray_count, ports_per_tray, total_cores, connector_type, fiber_mode, status,
            str(remarks or '').strip(), now, now,
        ),
    )

    # Auto-provision modular splice/patch trays
    for tray_no in range(1, tray_count + 1):
        tray_mode = (
            ('OM4' if tray_no > max(1, int(tray_count * 2 / 3)) else 'OS2')
            if fiber_mode == 'mixed'
            else fiber_mode
        )
        tray_code = _format_tray_code(tray_no)
        conn.execute(
            """
            INSERT INTO odf_trays (
                id, frame_id, tray_no, tray_code, label, port_count,
                fiber_mode, connector_type, status, remarks, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', '', ?, ?)
            """,
            (
                str(uuid.uuid4()), frame_id, tray_no, tray_code,
                f"第 {tray_no:02d} 熔配盘", ports_per_tray,
                tray_mode, connector_type, now, now,
            ),
        )
    conn.commit()
    return get_odf_frame_detail(conn, frame_id)


def update_odf_frame(conn, frame_id: str, **fields) -> dict[str, Any]:
    existing = get_odf_frame(conn, frame_id)
    updates: list[str] = []
    params: list[Any] = []

    if 'site_id' in fields and fields['site_id'] is not None:
        if not str(fields['site_id']).strip():
            raise ValueError("site_id cannot be empty")
        resolved_site_id, _, _ = rack_service._resolve_site(
            conn,
            str(fields['site_id']),
            '',
            allow_single_active_fallback=False,
        )
        fields['site_id'] = resolved_site_id

    for key in ('name', 'frame_code', 'site_id', 'vendor', 'model', 'floor', 'room', 'row', 'rack_id', 'connector_type', 'fiber_mode', 'status', 'remarks'):
        if key in fields and fields[key] is not None:
            val = str(fields[key]).strip()
            if key == 'connector_type' and val not in VALID_CONNECTOR_TYPES:
                raise ValueError(f"Invalid connector_type: {val}")
            if key == 'fiber_mode' and val not in VALID_FIBER_MODES:
                raise ValueError(f"Invalid fiber_mode: {val}")
            if key == 'status' and val not in VALID_FRAME_STATUSES:
                raise ValueError(f"Invalid status: {val}")
            if key == 'frame_code' and val != existing.get('frame_code'):
                dup = conn.execute("SELECT id FROM odf_frames WHERE frame_code = ? AND id <> ? LIMIT 1", (val, frame_id)).fetchone()
                if dup:
                    raise ValueError(f"ODF frame_code already exists: {val}")
            updates.append(f"{key} = ?")
            params.append(val)

    if updates:
        updates.append("updated_at = ?")
        params.append(_utc_now())
        params.append(frame_id)
        conn.execute(f"UPDATE odf_frames SET {', '.join(updates)} WHERE id = ?", tuple(params))
        conn.commit()
    return get_odf_frame_detail(conn, frame_id)


def _collect_active_port_dependencies(
    conn,
    frame_id: str,
    *,
    tray_id: str | None = None,
    min_port_no_exclusive: int | None = None,
) -> dict[str, Any]:
    """Collect active/reserved/connected ports and inbound ODF references for safe delete/shrink checks."""
    frame = get_odf_frame(conn, frame_id)
    trays_rows = conn.execute(
        "SELECT id, tray_no, tray_code, port_count FROM odf_trays WHERE frame_id = ? ORDER BY tray_no ASC",
        (frame_id,),
    ).fetchall()
    tray_by_id = {str(r['id']): _row_to_dict(r) for r in trays_rows}

    if tray_id is not None:
        port_rows = conn.execute(
            "SELECT * FROM odf_ports WHERE frame_id = ? AND tray_id = ? ORDER BY tray_no ASC, port_no ASC",
            (frame_id, tray_id),
        ).fetchall()
    else:
        port_rows = conn.execute(
            "SELECT * FROM odf_ports WHERE frame_id = ? ORDER BY tray_no ASC, port_no ASC",
            (frame_id,),
        ).fetchall()

    occupied_count = 0
    reserved_count = 0
    fault_with_connection_count = 0
    affected_trays_map: dict[int, dict[str, Any]] = {}
    connected_ports: list[dict[str, Any]] = []
    patch_cords: set[str] = set()

    for raw in port_rows:
        p = _normalize_port_record(_row_to_dict(raw))
        pno = int(p.get('port_no') or 0)
        if min_port_no_exclusive is not None and pno <= min_port_no_exclusive:
            continue
        alloc = p['allocation_state']
        has_conn = _has_connection_facts(p)
        is_blocking = alloc in ('occupied', 'reserved') or (p['fault_flag'] and has_conn)
        if not is_blocking:
            continue
        if alloc == 'occupied':
            occupied_count += 1
        elif alloc == 'reserved':
            reserved_count += 1
        if p['fault_flag'] and has_conn:
            fault_with_connection_count += 1

        tno = int(p.get('tray_no') or 0)
        tinfo = tray_by_id.get(str(p.get('tray_id') or ''), {})
        tcode = str(tinfo.get('tray_code') or _format_tray_code(tno))
        if tno not in affected_trays_map:
            affected_trays_map[tno] = {
                'tray_no': tno,
                'tray_code': tcode,
                'active_port_count': 0,
            }
        affected_trays_map[tno]['active_port_count'] += 1

        cable_tag = str(p.get('cable_tag') or '').strip()
        circuit_id = str(p.get('circuit_id') or '').strip()
        if cable_tag:
            patch_cords.add(cable_tag)
        elif circuit_id:
            patch_cords.add(circuit_id)

        connected_ports.append({
            'tray_no': tno,
            'port_no': pno,
            'port_code': str(p.get('port_code') or _format_port_code(tcode, pno)),
            'allocation_state': alloc,
            'fault_flag': bool(p['fault_flag']),
            'a_device_name': str(p.get('a_device_name') or ''),
            'z_peer_label': str(p.get('z_peer_label') or p.get('z_device_name') or ''),
            'cable_tag': cable_tag,
            'circuit_id': circuit_id,
        })

    # Check inbound references from OTHER ODF frames pointing to this frame (or ports being shrunk)
    inbound_rows = conn.execute(
        """
        SELECT p.frame_id, f.name AS frame_name, p.port_code, p.z_odf_port_code, p.cable_tag, p.circuit_id
        FROM odf_ports p
        LEFT JOIN odf_frames f ON f.id = p.frame_id
        WHERE p.z_endpoint_type = 'odf' AND p.z_odf_frame_id = ? AND p.frame_id <> ?
        """,
        (frame_id, frame_id),
    ).fetchall()
    inbound_refs: list[dict[str, Any]] = []
    target_tray_no = int(tray_by_id[tray_id]['tray_no']) if tray_id and tray_id in tray_by_id else None
    for raw in inbound_rows:
        r = _row_to_dict(raw)
        z_code = str(r.get('z_odf_port_code') or '').strip()
        if target_tray_no is not None:
            parsed = _parse_port_code(z_code)
            if not parsed or parsed[0] != target_tray_no:
                continue
            if min_port_no_exclusive is not None and parsed[1] <= min_port_no_exclusive:
                continue
        inbound_refs.append({
            'source_frame_id': str(r.get('frame_id') or ''),
            'source_frame_name': str(r.get('frame_name') or ''),
            'source_port_code': str(r.get('port_code') or ''),
            'target_port_code': z_code,
            'cable_tag': str(r.get('cable_tag') or ''),
        })
        ctag = str(r.get('cable_tag') or '').strip()
        if ctag:
            patch_cords.add(ctag)

    return {
        'frame_id': frame_id,
        'frame_name': str(frame.get('name') or ''),
        'occupied_count': occupied_count,
        'reserved_count': reserved_count,
        'fault_with_connection_count': fault_with_connection_count,
        'inbound_reference_count': len(inbound_refs),
        'affected_trays': [affected_trays_map[k] for k in sorted(affected_trays_map)],
        'connected_ports': connected_ports,
        'inbound_references': inbound_refs,
        'patch_cords': sorted(patch_cords),
    }


def delete_odf_frame(conn, frame_id: str, *, force: bool = False) -> None:
    get_odf_frame(conn, frame_id)
    if not force:
        deps = _collect_active_port_dependencies(conn, frame_id)
        blocking_cnt = len(deps['connected_ports'])
        inbound_cnt = deps['inbound_reference_count']
        if blocking_cnt > 0 or inbound_cnt > 0:
            raise OdfServiceError(
                f"无法删除：该 ODF 配线架仍有 {blocking_cnt} 芯在用/预留跳纤"
                + (f" 及 {inbound_cnt} 条外部 ODF 互联引用" if inbound_cnt > 0 else "")
                + "，请先释放端子后再删除。",
                code='ODF_DELETE_BLOCKED',
                status_code=409,
                details=deps,
            )
    conn.execute("DELETE FROM odf_ports WHERE frame_id = ?", (frame_id,))
    conn.execute("DELETE FROM odf_trays WHERE frame_id = ?", (frame_id,))
    conn.execute("DELETE FROM odf_frames WHERE id = ?", (frame_id,))
    conn.commit()


def update_odf_tray(conn, tray_id: str, **fields) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM odf_trays WHERE id = ?", (tray_id,)).fetchone()
    if not row:
        raise ValueError(f"ODF tray not found: {tray_id}")
    tray = _row_to_dict(row)
    updates: list[str] = []
    params: list[Any] = []
    port_count_changed = False
    new_port_count: int | None = None

    if 'port_count' in fields and fields['port_count'] is not None:
        new_port_count = int(fields['port_count'])
        if new_port_count < 1 or new_port_count > 96:
            raise OdfServiceError(
                "port_count must be between 1 and 96",
                code='INVALID_TRAY_CAPACITY',
                status_code=422,
            )
        current_port_count = int(tray.get('port_count') or 0)
        if new_port_count < current_port_count:
            deps = _collect_active_port_dependencies(
                conn,
                str(tray['frame_id']),
                tray_id=tray_id,
                min_port_no_exclusive=new_port_count,
            )
            if deps['connected_ports'] or deps['inbound_reference_count'] > 0:
                deps.update({
                    'tray_id': tray_id,
                    'tray_no': int(tray['tray_no']),
                    'tray_code': str(tray.get('tray_code') or ''),
                    'current_port_count': current_port_count,
                    'requested_port_count': new_port_count,
                })
                raise OdfServiceError(
                    f"无法缩容：熔配盘 {tray.get('tray_code')} 在第 {new_port_count + 1}~{current_port_count} 芯存在 "
                    f"{len(deps['connected_ports'])} 芯在用/预留跳纤，请先释放端子。",
                    code='ODF_TRAY_SHRINK_BLOCKED',
                    status_code=409,
                    details=deps,
                )
        if new_port_count != current_port_count:
            updates.append("port_count = ?")
            params.append(new_port_count)
            port_count_changed = True

    for key in ('label', 'fiber_mode', 'connector_type', 'status', 'remarks'):
        if key in fields and fields[key] is not None:
            val = str(fields[key]).strip()
            if key == 'fiber_mode' and val not in {'OS2', 'OM4', 'OM3'}:
                raise ValueError(f"Invalid tray fiber_mode: {val}")
            if key == 'connector_type' and val not in VALID_CONNECTOR_TYPES:
                raise ValueError(f"Invalid connector_type: {val}")
            updates.append(f"{key} = ?")
            params.append(val)
    if updates:
        now = _utc_now()
        updates.append("updated_at = ?")
        params.append(now)
        params.append(tray_id)
        conn.execute(f"UPDATE odf_trays SET {', '.join(updates)} WHERE id = ?", tuple(params))
        if port_count_changed and new_port_count is not None:
            # Remove any leftover idle/unconnected sparse rows beyond the new capacity
            conn.execute(
                "DELETE FROM odf_ports WHERE tray_id = ? AND port_no > ?",
                (tray_id, new_port_count),
            )
            # Keep odf_frames.total_cores in sync with installed tray capacities
            sum_row = conn.execute(
                "SELECT COALESCE(SUM(port_count), 0) AS total FROM odf_trays WHERE frame_id = ?",
                (tray['frame_id'],),
            ).fetchone()
            new_total = int(_row_to_dict(sum_row).get('total') or 0)
            conn.execute(
                "UPDATE odf_frames SET total_cores = ?, updated_at = ? WHERE id = ?",
                (new_total, now, tray['frame_id']),
            )
        conn.commit()
    updated = _row_to_dict(conn.execute("SELECT * FROM odf_trays WHERE id = ?", (tray_id,)).fetchone())
    return updated


def get_odf_frame_detail(conn, frame_id: str) -> dict[str, Any]:
    frame = get_odf_frame(conn, frame_id)
    tray_rows = conn.execute(
        "SELECT * FROM odf_trays WHERE frame_id = ? ORDER BY tray_no ASC",
        (frame_id,),
    ).fetchall()
    trays = [_row_to_dict(r) for r in tray_rows]

    port_rows = conn.execute(
        "SELECT * FROM odf_ports WHERE frame_id = ? ORDER BY tray_no ASC, port_no ASC",
        (frame_id,),
    ).fetchall()
    raw_ports = [_row_to_dict(r) for r in port_rows]
    metrics, tray_stats = _compute_frame_metrics(frame, trays, raw_ports)

    ports_by_key: dict[tuple[int, int], dict[str, Any]] = {}
    active_links: list[dict[str, Any]] = []
    for raw in raw_ports:
        p = _normalize_port_record(raw)
        ports_by_key[(int(p['tray_no']), int(p['port_no']))] = p
        if p['allocation_state'] != 'idle' or p['fault_flag']:
            active_links.append(p)

    detailed_trays: list[dict[str, Any]] = []
    for t in trays:
        tno = int(t['tray_no'])
        tcode = str(t.get('tray_code') or _format_tray_code(tno))
        pcount = max(0, int(t.get('port_count') or 0))
        ports_list: list[dict[str, Any]] = []
        for pno in range(1, pcount + 1):
            stored = ports_by_key.get((tno, pno))
            if stored:
                ports_list.append(stored)
            else:
                ports_list.append({
                    'id': '',
                    'frame_id': frame_id,
                    'tray_id': t['id'],
                    'tray_no': tno,
                    'port_no': pno,
                    'port_code': _format_port_code(tcode, pno),
                    'status': 'idle',
                    'allocation_state': 'idle',
                    'fault_flag': False,
                    'fault_reason': '',
                    'signal_status': 'unmonitored',
                    'fiber_type': t.get('fiber_mode') or 'OS2',
                    'connector_type': t.get('connector_type') or 'LC/UPC',
                    'a_device_id': '',
                    'a_device_name': '',
                    'a_interface_name': '',
                    'a_rack_name': '',
                    'z_endpoint_type': 'device',
                    'z_device_id': '',
                    'z_device_name': '',
                    'z_interface_name': '',
                    'z_odf_frame_id': '',
                    'z_odf_port_code': '',
                    'z_peer_label': '',
                    'cable_tag': '',
                    'circuit_id': '',
                    'attenuation_db': None,
                    'remarks': '',
                    'updated_by': '',
                    'updated_at': '',
                })
        st = tray_stats.get(tno, {'occupied': 0, 'reserved': 0, 'fault': 0, 'allocatable': pcount})
        detailed_trays.append({
            **t,
            'port_count': pcount,
            'occupied_count': st['occupied'],
            'reserved_count': st['reserved'],
            'fault_count': st['fault'],
            'allocatable_count': st['allocatable'],
            'idle_count': st['allocatable'],
            'ports': ports_list,
        })

    return {
        **frame,
        **metrics,
        'trays': detailed_trays,
        'active_links': active_links,
    }


def upsert_odf_port(
    conn,
    *,
    frame_id: str,
    tray_no: int,
    port_no: int,
    status: str = 'occupied',
    allocation_state: str | None = None,
    fault_flag: bool | None = None,
    fault_reason: str | None = None,
    signal_status: str | None = None,
    fiber_type: str = '',
    connector_type: str = '',
    a_device_id: str = '',
    a_device_name: str = '',
    a_interface_name: str = '',
    a_rack_name: str = '',
    z_endpoint_type: str = 'device',
    z_device_id: str = '',
    z_device_name: str = '',
    z_interface_name: str = '',
    z_odf_frame_id: str = '',
    z_odf_port_code: str = '',
    z_peer_label: str = '',
    cable_tag: str = '',
    circuit_id: str = '',
    attenuation_db: float | None = None,
    remarks: str = '',
    pair_next: bool = False,
    allow_overwrite: bool = True,
    updated_by: str = '',
) -> list[dict[str, Any]]:
    """Bind, update, or release a single ODF port (or TX/RX duplex pair when pair_next=True) atomically."""
    get_odf_frame(conn, frame_id)
    tray_row = conn.execute(
        "SELECT * FROM odf_trays WHERE frame_id = ? AND tray_no = ?",
        (frame_id, int(tray_no)),
    ).fetchone()
    if not tray_row:
        raise ValueError(f"Tray {tray_no} not found in ODF frame {frame_id}")
    tray = _row_to_dict(tray_row)
    max_ports = int(tray.get('port_count') or 48)
    port_no = int(port_no)
    if port_no < 1 or port_no > max_ports:
        raise ValueError(f"port_no must be between 1 and {max_ports}")

    status = str(status or 'occupied').strip().lower()
    if status not in VALID_PORT_STATUSES:
        raise ValueError(f"status must be one of {sorted(VALID_PORT_STATUSES)}")
    if allocation_state is not None:
        allocation_state = str(allocation_state).strip().lower()
        if allocation_state not in VALID_ALLOCATION_STATES:
            raise ValueError(f"allocation_state must be one of {sorted(VALID_ALLOCATION_STATES)}")
    if signal_status is not None:
        signal_status = str(signal_status).strip().lower()
        if signal_status not in VALID_SIGNAL_STATUSES:
            raise ValueError(f"signal_status must be one of {sorted(VALID_SIGNAL_STATUSES)}")
    z_endpoint_type = str(z_endpoint_type or 'device').strip().lower()
    if z_endpoint_type not in VALID_Z_ENDPOINT_TYPES:
        raise ValueError(f"z_endpoint_type must be one of {sorted(VALID_Z_ENDPOINT_TYPES)}")

    target_ports = [port_no]
    if pair_next:
        if port_no + 1 > max_ports:
            raise OdfServiceError(
                f"无法配对双芯：端口 {port_no + 1} 超出熔配盘最大容量 {max_ports}。",
                code='PAIR_PORT_OUT_OF_RANGE',
                status_code=422,
                details={'tray_no': int(tray_no), 'port_no': port_no, 'max_ports': max_ports},
            )
        target_ports.append(port_no + 1)

    tcode = str(tray.get('tray_code') or _format_tray_code(int(tray_no)))
    eff_fiber = str(fiber_type or tray.get('fiber_mode') or 'OS2').strip()
    eff_conn = str(connector_type or tray.get('connector_type') or 'LC/UPC').strip()
    if connector_type and eff_conn not in VALID_CONNECTOR_TYPES:
        raise OdfServiceError(
            f"connector_type must be one of {sorted(VALID_CONNECTOR_TYPES)}",
            code='INVALID_CONNECTOR_TYPE',
            status_code=422,
        )

    c_a_device_id = str(a_device_id or '').strip()
    c_a_device_name = str(a_device_name or '').strip()
    c_a_interface_name = str(a_interface_name or '').strip()
    c_a_rack_name = str(a_rack_name or '').strip()
    c_z_device_id = str(z_device_id or '').strip()
    c_z_device_name = str(z_device_name or '').strip()
    c_z_interface_name = str(z_interface_name or '').strip()
    c_z_odf_frame_id = str(z_odf_frame_id or '').strip()
    c_z_odf_port_code = str(z_odf_port_code or '').strip().upper()
    c_z_peer_label = str(z_peer_label or '').strip()
    c_cable_tag = str(cable_tag or '').strip()
    c_circuit_id = str(circuit_id or '').strip()
    c_remarks = str(remarks or '').strip()

    incoming_has_conn = any([
        c_a_device_id, c_a_device_name, c_a_interface_name,
        c_z_device_id, c_z_device_name, c_z_interface_name,
        c_z_odf_frame_id, c_z_odf_port_code, c_z_peer_label,
        c_cable_tag, c_circuit_id,
    ])

    # Load existing rows for all target ports before any validation or write
    existing_by_pno: dict[int, dict[str, Any]] = {}
    for pno in target_ports:
        row = conn.execute(
            "SELECT * FROM odf_ports WHERE tray_id = ? AND port_no = ?",
            (tray['id'], pno),
        ).fetchone()
        if row:
            existing_by_pno[pno] = _normalize_port_record(_row_to_dict(row))

    # Build per-port execution plan and validate ALL ports before writing any row
    plan: list[dict[str, Any]] = []
    target_port_codes = {_format_port_code(tcode, pno).upper() for pno in target_ports}

    # Pre-validate tray endface polish mismatch if explicit connector_type was supplied
    tray_polish = _extract_polish(str(tray.get('connector_type') or ''))
    port_polish = _extract_polish(eff_conn)
    if connector_type and tray_polish and port_polish and tray_polish != port_polish:
        raise OdfServiceError(
            f"端面类型不匹配：熔配盘为 {tray.get('connector_type')}，目标端口为 {eff_conn}，禁止混接 UPC 与 APC。",
            code='ENDFACE_POLISH_MISMATCH',
            status_code=422,
            details={'source_connector': eff_conn, 'target_connector': tray.get('connector_type')},
        )

    for idx, pno in enumerate(target_ports):
        pcode = _format_port_code(tcode, pno)
        existing_norm = existing_by_pno.get(pno)

        if allocation_state is not None:
            resolved_alloc = allocation_state
            if fault_flag is not None:
                resolved_fault = bool(fault_flag)
            elif existing_norm is not None:
                resolved_fault = bool(existing_norm['fault_flag'])
            else:
                resolved_fault = (status == 'fault')
        elif status == 'fault':
            resolved_fault = True if fault_flag is None else bool(fault_flag)
            if existing_norm is not None:
                resolved_alloc = existing_norm['allocation_state']
                if resolved_alloc == 'idle' and incoming_has_conn:
                    resolved_alloc = 'occupied'
            else:
                resolved_alloc = 'occupied' if incoming_has_conn else 'idle'
        else:
            resolved_alloc = status
            resolved_fault = bool(fault_flag) if fault_flag is not None else False

        resolved_fault_reason = (
            str(fault_reason).strip()
            if fault_reason is not None
            else (str(existing_norm.get('fault_reason') or '') if (existing_norm and resolved_fault) else '')
        )
        if not resolved_fault:
            resolved_fault_reason = ''

        resolved_signal = (
            signal_status
            if signal_status is not None
            else (str(existing_norm.get('signal_status') or 'unmonitored') if existing_norm else 'unmonitored')
        )

        # Preserve existing connection facts when toggling fault without resending connection fields
        preserve_existing = bool(
            existing_norm
            and resolved_alloc in ('occupied', 'reserved')
            and not incoming_has_conn
            and (resolved_fault or (fault_flag is False and existing_norm['fault_flag']))
        )

        p_a_device_id = str(existing_norm.get('a_device_id') or '') if preserve_existing else c_a_device_id
        p_a_device_name = str(existing_norm.get('a_device_name') or '') if preserve_existing else c_a_device_name
        p_a_interface_name = str(existing_norm.get('a_interface_name') or '') if preserve_existing else c_a_interface_name
        p_a_rack_name = str(existing_norm.get('a_rack_name') or '') if preserve_existing else c_a_rack_name
        p_z_endpoint_type = str(existing_norm.get('z_endpoint_type') or 'device') if preserve_existing else z_endpoint_type
        p_z_device_id = str(existing_norm.get('z_device_id') or '') if preserve_existing else c_z_device_id
        p_z_device_name = str(existing_norm.get('z_device_name') or '') if preserve_existing else c_z_device_name
        p_z_interface_name = str(existing_norm.get('z_interface_name') or '') if preserve_existing else c_z_interface_name
        p_z_odf_frame_id = str(existing_norm.get('z_odf_frame_id') or '') if preserve_existing else c_z_odf_frame_id
        p_z_odf_port_code = str(existing_norm.get('z_odf_port_code') or '') if preserve_existing else c_z_odf_port_code
        p_z_peer_label = str(existing_norm.get('z_peer_label') or '') if preserve_existing else c_z_peer_label
        p_cable_tag = str(existing_norm.get('cable_tag') or '') if preserve_existing else c_cable_tag
        p_circuit_id = str(existing_norm.get('circuit_id') or '') if preserve_existing else c_circuit_id
        p_attenuation_db = existing_norm.get('attenuation_db') if (preserve_existing and attenuation_db is None) else attenuation_db
        p_fiber = str(existing_norm.get('fiber_type') or eff_fiber) if (preserve_existing and not fiber_type) else eff_fiber
        p_conn = str(existing_norm.get('connector_type') or eff_conn) if (preserve_existing and not connector_type) else eff_conn
        p_remarks = str(existing_norm.get('remarks') or '') if (preserve_existing and not c_remarks) else c_remarks

        # Conflict check on single-fiber face
        if resolved_alloc in ('occupied', 'reserved') and existing_norm is not None:
            if not allow_overwrite and existing_norm['allocation_state'] in ('occupied', 'reserved'):
                raise OdfServiceError(
                    f"端口冲突：{pcode} 已被占用或预留（{existing_norm['allocation_state']}），禁止重复分配。",
                    code='PORT_CONFLICT',
                    status_code=409,
                    details={'frame_id': frame_id, 'tray_no': int(tray_no), 'port_no': pno, 'port_code': pcode},
                )
            if pair_next and idx == 1 and existing_norm['allocation_state'] in ('occupied', 'reserved'):
                same_link = (
                    (p_cable_tag and p_cable_tag == str(existing_norm.get('cable_tag') or ''))
                    or (p_circuit_id and p_circuit_id == str(existing_norm.get('circuit_id') or ''))
                    or (
                        p_a_device_name
                        and p_a_device_name == str(existing_norm.get('a_device_name') or '')
                        and p_a_interface_name == str(existing_norm.get('a_interface_name') or '')
                    )
                )
                if not same_link:
                    raise OdfServiceError(
                        f"双芯配对冲突：配对端口 {pcode} 已被其他链路占用（{existing_norm.get('cable_tag') or existing_norm.get('a_device_name') or existing_norm['allocation_state']}），操作已回滚。",
                        code='PORT_CONFLICT',
                        status_code=409,
                        details={'frame_id': frame_id, 'tray_no': int(tray_no), 'port_no': pno, 'port_code': pcode},
                    )

        # Endpoint existence, self-loop, polish mismatch, and peer conflict checks for active writes
        if resolved_alloc in ('occupied', 'reserved') and not preserve_existing:
            if p_a_device_id and _table_exists(conn, 'devices'):
                dev_row = conn.execute("SELECT id FROM devices WHERE id = ? LIMIT 1", (p_a_device_id,)).fetchone()
                if not dev_row:
                    raise OdfServiceError(
                        f"A 端设备不存在：{p_a_device_id}",
                        code='A_DEVICE_NOT_FOUND',
                        status_code=422,
                        details={'a_device_id': p_a_device_id},
                    )
            if p_z_endpoint_type == 'device' and p_z_device_id and _table_exists(conn, 'devices'):
                dev_row = conn.execute("SELECT id FROM devices WHERE id = ? LIMIT 1", (p_z_device_id,)).fetchone()
                if not dev_row:
                    raise OdfServiceError(
                        f"Z 端设备不存在：{p_z_device_id}",
                        code='Z_DEVICE_NOT_FOUND',
                        status_code=422,
                        details={'z_device_id': p_z_device_id},
                    )
            if (
                p_a_device_id and p_z_device_id and p_a_device_id == p_z_device_id
                and p_a_interface_name and p_z_interface_name
                and p_a_interface_name.lower() == p_z_interface_name.lower()
            ):
                raise OdfServiceError(
                    f"禁止自环连接：A 端与 Z 端指向同一设备接口 ({p_a_device_id}:{p_a_interface_name})。",
                    code='SELF_LOOP_NOT_ALLOWED',
                    status_code=422,
                    details={'device_id': p_a_device_id, 'interface_name': p_a_interface_name},
                )

            if p_z_endpoint_type == 'odf' and p_z_odf_frame_id:
                peer_frame = conn.execute(
                    "SELECT id, name, connector_type FROM odf_frames WHERE id = ? LIMIT 1",
                    (p_z_odf_frame_id,),
                ).fetchone()
                if not peer_frame:
                    raise OdfServiceError(
                        f"对端 ODF 配线架不存在：{p_z_odf_frame_id}",
                        code='Z_ODF_FRAME_NOT_FOUND',
                        status_code=422,
                        details={'z_odf_frame_id': p_z_odf_frame_id},
                    )
                peer_frame_dict = _row_to_dict(peer_frame)
                peer_connector = str(peer_frame_dict.get('connector_type') or '')

                if p_z_odf_port_code:
                    if p_z_odf_frame_id == frame_id and p_z_odf_port_code.upper() == pcode.upper():
                        raise OdfServiceError(
                            f"禁止自环跳纤：端口 {pcode} 不能连接到自身。",
                            code='SELF_LOOP_NOT_ALLOWED',
                            status_code=422,
                            details={'frame_id': frame_id, 'port_code': pcode},
                        )
                    parsed_peer = _parse_port_code(p_z_odf_port_code)
                    if not parsed_peer:
                        raise OdfServiceError(
                            f"对端 ODF 端口编码格式无效：{p_z_odf_port_code}（应如 A01-01）。",
                            code='Z_ODF_PORT_NOT_FOUND',
                            status_code=422,
                            details={'z_odf_frame_id': p_z_odf_frame_id, 'z_odf_port_code': p_z_odf_port_code},
                        )
                    peer_tno, peer_pno = parsed_peer
                    peer_tray = conn.execute(
                        "SELECT id, port_count, connector_type FROM odf_trays WHERE frame_id = ? AND tray_no = ? LIMIT 1",
                        (p_z_odf_frame_id, peer_tno),
                    ).fetchone()
                    if not peer_tray or peer_pno < 1 or peer_pno > int(_row_to_dict(peer_tray).get('port_count') or 0):
                        raise OdfServiceError(
                            f"对端 ODF 端口不存在：{p_z_odf_frame_id} / {p_z_odf_port_code}",
                            code='Z_ODF_PORT_NOT_FOUND',
                            status_code=422,
                            details={'z_odf_frame_id': p_z_odf_frame_id, 'z_odf_port_code': p_z_odf_port_code},
                        )
                    peer_tray_dict = _row_to_dict(peer_tray)
                    peer_connector = str(peer_tray_dict.get('connector_type') or peer_connector)

                    peer_port_row = conn.execute(
                        "SELECT connector_type FROM odf_ports WHERE frame_id = ? AND tray_no = ? AND port_no = ? LIMIT 1",
                        (p_z_odf_frame_id, peer_tno, peer_pno),
                    ).fetchone()
                    if peer_port_row and str(_row_to_dict(peer_port_row).get('connector_type') or ''):
                        peer_connector = str(_row_to_dict(peer_port_row).get('connector_type') or '')

                    # Peer port conflict: another port already points to (p_z_odf_frame_id, p_z_odf_port_code)
                    conflict_rows = conn.execute(
                        """
                        SELECT frame_id, port_code
                        FROM odf_ports
                        WHERE z_endpoint_type = 'odf'
                          AND z_odf_frame_id = ?
                          AND UPPER(z_odf_port_code) = ?
                          AND (allocation_state IN ('occupied', 'reserved') OR status IN ('occupied', 'reserved'))
                        """,
                        (p_z_odf_frame_id, p_z_odf_port_code.upper()),
                    ).fetchall()
                    for crow in conflict_rows:
                        cd = _row_to_dict(crow)
                        if not (str(cd.get('frame_id') or '') == frame_id and str(cd.get('port_code') or '').upper() in target_port_codes):
                            raise OdfServiceError(
                                f"对端端口冲突：{p_z_odf_port_code} 已被 {cd.get('port_code')} 占用。",
                                code='PEER_PORT_CONFLICT',
                                status_code=409,
                                details={
                                    'z_odf_frame_id': p_z_odf_frame_id,
                                    'z_odf_port_code': p_z_odf_port_code,
                                    'conflicting_frame_id': cd.get('frame_id'),
                                    'conflicting_port_code': cd.get('port_code'),
                                },
                            )

                src_polish = _extract_polish(p_conn)
                dst_polish = _extract_polish(peer_connector)
                if src_polish and dst_polish and src_polish != dst_polish:
                    raise OdfServiceError(
                        f"端面类型不匹配：本端为 {p_conn}，对端 ODF 为 {peer_connector}，禁止混接 UPC 与 APC。",
                        code='ENDFACE_POLISH_MISMATCH',
                        status_code=422,
                        details={'source_connector': p_conn, 'target_connector': peer_connector},
                    )

            # Device interface double-booking check (same device + interface on a different non-paired ODF port)
            if p_a_device_id and p_a_interface_name:
                iface_rows = conn.execute(
                    """
                    SELECT frame_id, tray_no, port_no, port_code, cable_tag, circuit_id
                    FROM odf_ports
                    WHERE a_device_id = ?
                      AND LOWER(a_interface_name) = ?
                      AND (allocation_state IN ('occupied', 'reserved') OR status IN ('occupied', 'reserved'))
                    """,
                    (p_a_device_id, p_a_interface_name.lower()),
                ).fetchall()
                for irow in iface_rows:
                    idict = _row_to_dict(irow)
                    is_self_or_pair = (
                        str(idict.get('frame_id') or '') == frame_id
                        and int(idict.get('tray_no') or 0) == int(tray_no)
                        and int(idict.get('port_no') or 0) in target_ports
                    )
                    if not is_self_or_pair:
                        raise OdfServiceError(
                            f"接口冲突：设备接口 {p_a_device_id}:{p_a_interface_name} 已绑定至端口 {idict.get('port_code')}。",
                            code='INTERFACE_ALREADY_BOUND',
                            status_code=409,
                            details={
                                'a_device_id': p_a_device_id,
                                'a_interface_name': p_a_interface_name,
                                'conflicting_frame_id': idict.get('frame_id'),
                                'conflicting_port_code': idict.get('port_code'),
                            },
                        )

        plan.append({
            'idx': idx,
            'pno': pno,
            'pcode': pcode,
            'existing': existing_norm,
            'resolved_alloc': resolved_alloc,
            'resolved_fault': resolved_fault,
            'resolved_fault_reason': resolved_fault_reason,
            'resolved_signal': resolved_signal,
            'effective_status': 'fault' if resolved_fault else resolved_alloc,
            'fiber_type': p_fiber,
            'connector_type': p_conn,
            'a_device_id': p_a_device_id,
            'a_device_name': p_a_device_name,
            'a_interface_name': p_a_interface_name,
            'a_rack_name': p_a_rack_name,
            'z_endpoint_type': p_z_endpoint_type,
            'z_device_id': p_z_device_id,
            'z_device_name': p_z_device_name,
            'z_interface_name': p_z_interface_name,
            'z_odf_frame_id': p_z_odf_frame_id,
            'z_odf_port_code': p_z_odf_port_code,
            'z_peer_label': p_z_peer_label,
            'cable_tag': p_cable_tag,
            'circuit_id': p_circuit_id,
            'attenuation_db': p_attenuation_db,
            'remarks': p_remarks,
        })

    now = _utc_now()
    saved: list[dict[str, Any]] = []
    try:
        for item in plan:
            pno = item['pno']
            pcode = item['pcode']
            idx = item['idx']
            item_has_data = any([
                item['a_device_name'], item['z_device_name'], item['z_odf_frame_id'],
                item['z_peer_label'], item['cable_tag'], item['circuit_id'], item['remarks'],
            ])
            if item['resolved_alloc'] == 'idle' and not item['resolved_fault'] and not item_has_data:
                conn.execute("DELETE FROM odf_ports WHERE tray_id = ? AND port_no = ?", (tray['id'], pno))
                saved.append({
                    'tray_no': int(tray_no),
                    'port_no': pno,
                    'port_code': pcode,
                    'status': 'idle',
                    'allocation_state': 'idle',
                    'fault_flag': False,
                    'fault_reason': '',
                    'signal_status': 'unmonitored',
                })
                continue

            role_suffix = ''
            if len(target_ports) == 2 and item['remarks']:
                role_suffix = f" ({'TX' if idx == 0 else 'RX'})" if '(TX)' not in item['remarks'] and '(RX)' not in item['remarks'] else ''

            existing_norm = item['existing']
            if existing_norm and existing_norm.get('id'):
                pid = existing_norm['id']
                conn.execute(
                    """
                    UPDATE odf_ports SET
                        status = ?, allocation_state = ?, fault_flag = ?, fault_reason = ?, signal_status = ?,
                        fiber_type = ?, connector_type = ?,
                        a_device_id = ?, a_device_name = ?, a_interface_name = ?, a_rack_name = ?,
                        z_endpoint_type = ?, z_device_id = ?, z_device_name = ?, z_interface_name = ?,
                        z_odf_frame_id = ?, z_odf_port_code = ?, z_peer_label = ?,
                        cable_tag = ?, circuit_id = ?, attenuation_db = ?, remarks = ?,
                        updated_by = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        item['effective_status'], item['resolved_alloc'], 1 if item['resolved_fault'] else 0,
                        item['resolved_fault_reason'], item['resolved_signal'],
                        item['fiber_type'], item['connector_type'],
                        item['a_device_id'], item['a_device_name'],
                        item['a_interface_name'], item['a_rack_name'],
                        item['z_endpoint_type'], item['z_device_id'], item['z_device_name'],
                        item['z_interface_name'], item['z_odf_frame_id'],
                        item['z_odf_port_code'], item['z_peer_label'],
                        item['cable_tag'], item['circuit_id'],
                        item['attenuation_db'], f"{item['remarks']}{role_suffix}",
                        str(updated_by or '').strip(), now, pid,
                    ),
                )
            else:
                pid = str(uuid.uuid4())
                conn.execute(
                    """
                    INSERT INTO odf_ports (
                        id, frame_id, tray_id, tray_no, port_no, port_code, status,
                        allocation_state, fault_flag, fault_reason, signal_status,
                        fiber_type, connector_type,
                        a_device_id, a_device_name, a_interface_name, a_rack_name,
                        z_endpoint_type, z_device_id, z_device_name, z_interface_name,
                        z_odf_frame_id, z_odf_port_code, z_peer_label,
                        cable_tag, circuit_id, attenuation_db, remarks, updated_by, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        pid, frame_id, tray['id'], int(tray_no), pno, pcode, item['effective_status'],
                        item['resolved_alloc'], 1 if item['resolved_fault'] else 0,
                        item['resolved_fault_reason'], item['resolved_signal'],
                        item['fiber_type'], item['connector_type'],
                        item['a_device_id'], item['a_device_name'],
                        item['a_interface_name'], item['a_rack_name'],
                        item['z_endpoint_type'], item['z_device_id'], item['z_device_name'],
                        item['z_interface_name'], item['z_odf_frame_id'],
                        item['z_odf_port_code'], item['z_peer_label'],
                        item['cable_tag'], item['circuit_id'],
                        item['attenuation_db'], f"{item['remarks']}{role_suffix}",
                        str(updated_by or '').strip(), now,
                    ),
                )
            saved.append(_normalize_port_record(_row_to_dict(conn.execute("SELECT * FROM odf_ports WHERE id = ?", (pid,)).fetchone())))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return saved


def set_odf_port_fault(
    conn,
    *,
    frame_id: str,
    tray_no: int,
    port_no: int,
    fault_flag: bool,
    fault_reason: str = '',
    updated_by: str = '',
) -> dict[str, Any]:
    """Toggle fault_flag on an ODF port without ever wiping allocation_state or A/Z connection facts."""
    get_odf_frame(conn, frame_id)
    tray_row = conn.execute(
        "SELECT * FROM odf_trays WHERE frame_id = ? AND tray_no = ?",
        (frame_id, int(tray_no)),
    ).fetchone()
    if not tray_row:
        raise ValueError(f"Tray {tray_no} not found in ODF frame {frame_id}")
    tray = _row_to_dict(tray_row)
    max_ports = int(tray.get('port_count') or 48)
    port_no = int(port_no)
    if port_no < 1 or port_no > max_ports:
        raise ValueError(f"port_no must be between 1 and {max_ports}")

    tcode = str(tray.get('tray_code') or _format_tray_code(int(tray_no)))
    pcode = _format_port_code(tcode, port_no)
    now = _utc_now()
    row = conn.execute(
        "SELECT * FROM odf_ports WHERE tray_id = ? AND port_no = ?",
        (tray['id'], port_no),
    ).fetchone()

    if row:
        existing = _normalize_port_record(_row_to_dict(row))
        alloc = existing['allocation_state']
        new_fault = bool(fault_flag)
        new_reason = str(fault_reason or '').strip() if new_fault else ''
        new_status = 'fault' if new_fault else alloc

        if alloc == 'idle' and not new_fault and not _has_connection_facts(existing) and not str(existing.get('remarks') or '').strip():
            conn.execute("DELETE FROM odf_ports WHERE id = ?", (existing['id'],))
            conn.commit()
            return {
                'id': '',
                'frame_id': frame_id,
                'tray_id': tray['id'],
                'tray_no': int(tray_no),
                'port_no': port_no,
                'port_code': pcode,
                'status': 'idle',
                'allocation_state': 'idle',
                'fault_flag': False,
                'fault_reason': '',
                'signal_status': 'unmonitored',
            }

        conn.execute(
            """
            UPDATE odf_ports
            SET status = ?, allocation_state = ?, fault_flag = ?, fault_reason = ?,
                updated_by = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                new_status, alloc, 1 if new_fault else 0, new_reason,
                str(updated_by or '').strip(), now, existing['id'],
            ),
        )
        conn.commit()
        return _normalize_port_record(_row_to_dict(conn.execute("SELECT * FROM odf_ports WHERE id = ?", (existing['id'],)).fetchone()))

    if not fault_flag:
        return {
            'id': '',
            'frame_id': frame_id,
            'tray_id': tray['id'],
            'tray_no': int(tray_no),
            'port_no': port_no,
            'port_code': pcode,
            'status': 'idle',
            'allocation_state': 'idle',
            'fault_flag': False,
            'fault_reason': '',
            'signal_status': 'unmonitored',
        }

    pid = str(uuid.uuid4())
    conn.execute(
        """
        INSERT INTO odf_ports (
            id, frame_id, tray_id, tray_no, port_no, port_code, status,
            allocation_state, fault_flag, fault_reason, signal_status,
            fiber_type, connector_type, updated_by, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'fault', 'idle', 1, ?, 'unmonitored', ?, ?, ?, ?)
        """,
        (
            pid, frame_id, tray['id'], int(tray_no), port_no, pcode,
            str(fault_reason or '').strip(),
            str(tray.get('fiber_mode') or 'OS2'),
            str(tray.get('connector_type') or 'LC/UPC'),
            str(updated_by or '').strip(), now,
        ),
    )
    conn.commit()
    return _normalize_port_record(_row_to_dict(conn.execute("SELECT * FROM odf_ports WHERE id = ?", (pid,)).fetchone()))


def trace_odf_links(
    conn,
    *,
    query: str,
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    q = str(query or '').strip().lower()
    if not q:
        return []
    pat = f"%{q}%"
    clauses = [
        "("
        "LOWER(COALESCE(p.port_code, '')) LIKE ? OR "
        "LOWER(COALESCE(p.a_device_name, '')) LIKE ? OR "
        "LOWER(COALESCE(p.a_interface_name, '')) LIKE ? OR "
        "LOWER(COALESCE(p.z_device_name, '')) LIKE ? OR "
        "LOWER(COALESCE(p.z_interface_name, '')) LIKE ? OR "
        "LOWER(COALESCE(p.z_peer_label, '')) LIKE ? OR "
        "LOWER(COALESCE(p.cable_tag, '')) LIKE ? OR "
        "LOWER(COALESCE(p.circuit_id, '')) LIKE ? OR "
        "LOWER(COALESCE(f.name, '')) LIKE ?"
        ")"
    ]
    params: list[Any] = [pat] * 9
    if tenant_id is not None:
        clauses.append("COALESCE(s.tenant_id, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            return []
        ph = ','.join('?' for _ in allowed_site_ids)
        clauses.append(f"f.site_id IN ({ph})")
        params.extend(allowed_site_ids)
    params.append(max(1, min(200, int(limit or 100))))

    rows = conn.execute(
        f"""
        SELECT p.*, f.name AS frame_name, f.frame_code, f.room, f.row,
               s.site_code, s.site_name
        FROM odf_ports p
        JOIN odf_frames f ON f.id = p.frame_id
        LEFT JOIN sites s ON s.id = f.site_id
        WHERE {' AND '.join(clauses)}
        ORDER BY f.name, p.tray_no, p.port_no
        LIMIT ?
        """,
        tuple(params),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for r in rows:
        item = _normalize_port_record(_row_to_dict(r))
        item['site_label'] = item.get('site_name') or item.get('site_code') or ''
        results.append(item)
    return results


def _load_port_with_frame(conn, frame_id: str, port_code: str) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT p.*, f.name AS frame_name, f.frame_code, f.site_id, f.room, f.row,
               s.site_code, s.site_name
        FROM odf_ports p
        JOIN odf_frames f ON f.id = p.frame_id
        LEFT JOIN sites s ON s.id = f.site_id
        WHERE p.frame_id = ? AND UPPER(p.port_code) = ?
        LIMIT 1
        """,
        (frame_id, str(port_code or '').strip().upper()),
    ).fetchone()
    if not row:
        return None
    item = _normalize_port_record(_row_to_dict(row))
    item['site_label'] = item.get('site_name') or item.get('site_code') or item.get('site_id') or ''
    return item


def _format_trace_hop(port: dict[str, Any]) -> dict[str, Any]:
    return {
        'frame_id': str(port.get('frame_id') or ''),
        'frame_name': str(port.get('frame_name') or ''),
        'frame_code': str(port.get('frame_code') or ''),
        'site_label': str(port.get('site_label') or ''),
        'tray_no': int(port.get('tray_no') or 0),
        'port_no': int(port.get('port_no') or 0),
        'port_code': str(port.get('port_code') or ''),
        'status': port['status'],
        'allocation_state': port['allocation_state'],
        'fault_flag': bool(port['fault_flag']),
        'fault_reason': str(port.get('fault_reason') or ''),
        'signal_status': port['signal_status'],
        'fiber_type': str(port.get('fiber_type') or ''),
        'connector_type': str(port.get('connector_type') or ''),
        'a_endpoint': {
            'device_id': str(port.get('a_device_id') or ''),
            'device_name': str(port.get('a_device_name') or ''),
            'interface_name': str(port.get('a_interface_name') or ''),
            'rack_name': str(port.get('a_rack_name') or ''),
        },
        'z_endpoint': {
            'type': str(port.get('z_endpoint_type') or 'device'),
            'device_id': str(port.get('z_device_id') or ''),
            'device_name': str(port.get('z_device_name') or ''),
            'interface_name': str(port.get('z_interface_name') or ''),
            'odf_frame_id': str(port.get('z_odf_frame_id') or ''),
            'odf_port_code': str(port.get('z_odf_port_code') or ''),
            'peer_label': str(port.get('z_peer_label') or ''),
        },
        'cable_tag': str(port.get('cable_tag') or ''),
        'circuit_id': str(port.get('circuit_id') or ''),
        'attenuation_db': port.get('attenuation_db'),
    }


def trace_optical_path(
    conn,
    *,
    frame_id: str,
    port_code: str = '',
    tray_no: int | None = None,
    port_no: int | None = None,
    direction: str = 'both',
    max_hops: int = 16,
) -> dict[str, Any]:
    """
    Bidirectional A->Z / Z->A optical path trace (ODF-006).

    Strictly follows explicit CMDB bindings (`z_odf_frame_id` + `z_odf_port_code` forward,
    and reverse exact matches backward). Never guesses paths by name or number similarity.
    Stops cleanly with explicit `path_status` (`complete` | `incomplete` | `disconnected` |
    `loop` | `limit`) and structured `warnings[]`.
    """
    frame = get_odf_frame(conn, frame_id)
    direction = str(direction or 'both').strip().lower()
    if direction not in {'a_to_z', 'z_to_a', 'both'}:
        raise ValueError("direction must be one of ['a_to_z', 'z_to_a', 'both']")
    max_hops = max(1, min(64, int(max_hops or 16)))

    resolved_code = str(port_code or '').strip().upper()
    if not resolved_code:
        if tray_no is None or port_no is None:
            raise ValueError("port_code or (tray_no and port_no) is required")
        resolved_code = _format_port_code(_format_tray_code(int(tray_no)), int(port_no))

    start_port = _load_port_with_frame(conn, frame_id, resolved_code)
    start_meta = {
        'frame_id': frame_id,
        'frame_name': str(frame.get('name') or ''),
        'frame_code': str(frame.get('frame_code') or ''),
        'port_code': resolved_code,
    }
    warnings: list[dict[str, str]] = []

    if not start_port or (start_port['allocation_state'] == 'idle' and not _has_connection_facts(start_port)):
        warnings.append({
            'code': 'START_PORT_IDLE',
            'message': f"起始端口 {frame.get('name')} {resolved_code} 当前为空闲，无有效跳纤连接。",
            'frame_id': frame_id,
            'port_code': resolved_code,
        })
        return {
            'start': start_meta,
            'direction': direction,
            'path_status': 'disconnected',
            'hop_count': 0,
            'total_attenuation_db': None,
            'hops': [],
            'a_to_z_hops': [],
            'z_to_a_hops': [],
            'warnings': warnings,
        }

    hit_loop = False
    hit_limit = False
    hit_incomplete = False
    hit_disconnected = False

    start_key = (frame_id, resolved_code)

    # Forward traversal: A -> Z following explicit z_odf_frame_id + z_odf_port_code
    forward_ports: list[dict[str, Any]] = [start_port]
    if direction in ('a_to_z', 'both'):
        visited_fwd: set[tuple[str, str]] = {start_key}
        curr = start_port
        while True:
            if curr['fault_flag']:
                warnings.append({
                    'code': 'PORT_FAULT_FLAGGED',
                    'message': f"端口 {curr.get('frame_name')} {curr['port_code']} 存在故障标记"
                    + (f"（{curr['fault_reason']}）" if curr.get('fault_reason') else "") + "。",
                    'frame_id': str(curr['frame_id']),
                    'port_code': str(curr['port_code']),
                })
            z_type = str(curr.get('z_endpoint_type') or 'device').lower()
            if z_type != 'odf':
                # Concrete non-ODF Z termination: check if Z endpoint info actually exists
                if not any([
                    str(curr.get('z_device_id') or '').strip(),
                    str(curr.get('z_device_name') or '').strip(),
                    str(curr.get('z_peer_label') or '').strip(),
                ]):
                    hit_incomplete = True
                    warnings.append({
                        'code': 'MISSING_Z_ENDPOINT',
                        'message': f"端口 {curr.get('frame_name')} {curr['port_code']} 缺少 Z 端设备/对端信息。",
                        'frame_id': str(curr['frame_id']),
                        'port_code': str(curr['port_code']),
                    })
                break

            next_fid = str(curr.get('z_odf_frame_id') or '').strip()
            next_pcode = str(curr.get('z_odf_port_code') or '').strip().upper()
            if not next_fid or not next_pcode:
                hit_incomplete = True
                warnings.append({
                    'code': 'MISSING_Z_MAPPING',
                    'message': f"端口 {curr.get('frame_name')} {curr['port_code']} 的 Z 端为 ODF 互联，但缺少对端配线架或端口映射。",
                    'frame_id': str(curr['frame_id']),
                    'port_code': str(curr['port_code']),
                })
                break

            next_key = (next_fid, next_pcode)
            if next_key in visited_fwd:
                hit_loop = True
                warnings.append({
                    'code': 'CYCLE_DETECTED',
                    'message': f"检测到光路环路：{curr['port_code']} -> {next_pcode} 指向已访问节点，追踪已安全停止。",
                    'frame_id': next_fid,
                    'port_code': next_pcode,
                })
                break

            if len(forward_ports) >= max_hops:
                hit_limit = True
                warnings.append({
                    'code': 'HOP_LIMIT_REACHED',
                    'message': f"光路跳数达到上限 ({max_hops})，追踪已安全停止。",
                    'frame_id': next_fid,
                    'port_code': next_pcode,
                })
                break

            next_port = _load_port_with_frame(conn, next_fid, next_pcode)
            if not next_port:
                # Check if frame exists at all
                frame_exists = conn.execute("SELECT id FROM odf_frames WHERE id = ? LIMIT 1", (next_fid,)).fetchone()
                if not frame_exists:
                    hit_incomplete = True
                    warnings.append({
                        'code': 'PEER_FRAME_NOT_FOUND',
                        'message': f"对端 ODF 配线架不存在：{next_fid}。",
                        'frame_id': next_fid,
                        'port_code': next_pcode,
                    })
                else:
                    hit_disconnected = True
                    warnings.append({
                        'code': 'PEER_PORT_IDLE',
                        'message': f"对端 ODF 端口 {next_pcode} 未成端或为空闲，光路在此中断。",
                        'frame_id': next_fid,
                        'port_code': next_pcode,
                    })
                break

            visited_fwd.add(next_key)
            forward_ports.append(next_port)
            curr = next_port

    # Backward traversal: Z -> A looking up ports that explicitly point to current (frame_id, port_code)
    backward_prefix: list[dict[str, Any]] = []
    if direction in ('z_to_a', 'both'):
        visited_bwd: set[tuple[str, str]] = {start_key}
        curr = start_port
        while True:
            # Look for explicit inbound ODF port whose z_odf_frame_id & z_odf_port_code match curr
            in_rows = conn.execute(
                """
                SELECT p.*, f.name AS frame_name, f.frame_code, f.site_id, f.room, f.row,
                       s.site_code, s.site_name
                FROM odf_ports p
                JOIN odf_frames f ON f.id = p.frame_id
                LEFT JOIN sites s ON s.id = f.site_id
                WHERE p.z_endpoint_type = 'odf'
                  AND p.z_odf_frame_id = ?
                  AND UPPER(p.z_odf_port_code) = ?
                ORDER BY p.frame_id, p.tray_no, p.port_no
                """,
                (curr['frame_id'], str(curr['port_code']).upper()),
            ).fetchall()
            inbound = [_normalize_port_record(_row_to_dict(r)) for r in in_rows]
            for it in inbound:
                it['site_label'] = it.get('site_name') or it.get('site_code') or it.get('site_id') or ''
            if not inbound:
                # Reached A-end of chain: verify A-end device info exists
                if not any([
                    str(curr.get('a_device_id') or '').strip(),
                    str(curr.get('a_device_name') or '').strip(),
                ]):
                    hit_incomplete = True
                    warnings.append({
                        'code': 'MISSING_A_ENDPOINT',
                        'message': f"上游起始端口 {curr.get('frame_name')} {curr['port_code']} 缺少 A 端设备或上游 ODF 映射。",
                        'frame_id': str(curr['frame_id']),
                        'port_code': str(curr['port_code']),
                    })
                break

            if len(inbound) > 1:
                hit_incomplete = True
                warnings.append({
                    'code': 'AMBIGUOUS_UPSTREAM_BRANCH',
                    'message': f"端口 {curr['port_code']} 存在 {len(inbound)} 条上游 ODF 指向，追踪已停止以避免猜测。",
                    'frame_id': str(curr['frame_id']),
                    'port_code': str(curr['port_code']),
                })
                break

            prev_port = inbound[0]
            prev_key = (str(prev_port['frame_id']), str(prev_port['port_code']).upper())
            if prev_key in visited_bwd:
                hit_loop = True
                warnings.append({
                    'code': 'CYCLE_DETECTED',
                    'message': f"反向追踪检测到光路环路：{prev_port['port_code']} -> {curr['port_code']}，追踪已安全停止。",
                    'frame_id': str(prev_port['frame_id']),
                    'port_code': str(prev_port['port_code']),
                })
                break

            if len(backward_prefix) + len(forward_ports) >= max_hops:
                hit_limit = True
                warnings.append({
                    'code': 'HOP_LIMIT_REACHED',
                    'message': f"光路总跳数达到上限 ({max_hops})，反向追踪已安全停止。",
                    'frame_id': str(prev_port['frame_id']),
                    'port_code': str(prev_port['port_code']),
                })
                break

            if prev_port['fault_flag']:
                warnings.append({
                    'code': 'PORT_FAULT_FLAGGED',
                    'message': f"上游端口 {prev_port.get('frame_name')} {prev_port['port_code']} 存在故障标记。",
                    'frame_id': str(prev_port['frame_id']),
                    'port_code': str(prev_port['port_code']),
                })

            visited_bwd.add(prev_key)
            backward_prefix.append(prev_port)
            curr = prev_port

    # Assemble ordered A -> Z hops (deduplicated while preserving order)
    ordered_ports: list[dict[str, Any]] = []
    seen_ordered: set[tuple[str, str]] = set()
    for p in list(reversed(backward_prefix)) + forward_ports:
        k = (str(p['frame_id']), str(p['port_code']).upper())
        if k not in seen_ordered:
            seen_ordered.add(k)
            ordered_ports.append(p)

    # Deduplicate warnings by (code, frame_id, port_code)
    seen_warn: set[tuple[str, str, str]] = set()
    dedup_warnings: list[dict[str, str]] = []
    for w in warnings:
        wk = (w.get('code', ''), w.get('frame_id', ''), w.get('port_code', ''))
        if wk not in seen_warn:
            seen_warn.add(wk)
            dedup_warnings.append(w)

    if hit_loop:
        path_status = 'loop'
    elif hit_limit:
        path_status = 'limit'
    elif hit_disconnected:
        path_status = 'disconnected'
    elif hit_incomplete:
        path_status = 'incomplete'
    else:
        path_status = 'complete'

    att_values = [float(p['attenuation_db']) for p in ordered_ports if p.get('attenuation_db') is not None]
    total_attenuation_db = round(sum(att_values), 3) if att_values else None

    hops = [_format_trace_hop(p) for p in ordered_ports]
    a_to_z_hops = [_format_trace_hop(p) for p in forward_ports]
    z_to_a_hops = [_format_trace_hop(p) for p in ([start_port] + backward_prefix)]

    return {
        'start': start_meta,
        'direction': direction,
        'path_status': path_status,
        'hop_count': len(hops),
        'total_attenuation_db': total_attenuation_db,
        'hops': hops,
        'a_to_z_hops': a_to_z_hops,
        'z_to_a_hops': z_to_a_hops,
        'warnings': dedup_warnings,
    }


_IFACE_VIRTUAL_PREFIXES = (
    'vlan', 'loopback', 'inloop', 'null', 'bridge-agg', 'route-agg',
    'eth-trunk', 'port-channel', 'po', 'tunnel', 'm-eth', 'm-gigabit',
    'm-ge', 'management', 'mgmt', 'meth', 'console', 'aux', 'register',
    'sslvpn', 'dialer', 'virtual', 'bvi', 'nve', 'lo', 'veth', 'docker', 'br-',
)


def _natural_sort_key(text: str) -> list[Any]:
    return [int(tok) if tok.isdigit() else tok.lower() for tok in re.split(r'(\d+)', str(text or ''))]


def lookup_bindable_devices(
    conn,
    *,
    keyword: str = '',
    tenant_id: str | None = None,
    allowed_site_ids: tuple[str, ...] | None = None,
    limit: int = 80,
) -> list[dict[str, Any]]:
    """Lightweight CMDB network device + rack lookup for A-end / Z-end ODF port binding."""
    clauses: list[str] = []
    params: list[Any] = []
    if tenant_id is not None:
        clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
        params.append(tenant_id)
    if allowed_site_ids is not None:
        if not allowed_site_ids:
            return []
        ph = ','.join('?' for _ in allowed_site_ids)
        clauses.append(f"COALESCE(NULLIF(pa.site_id, ''), NULLIF(d.site_id, '')) IN ({ph})")
        params.extend(allowed_site_ids)
    if keyword.strip():
        pat = f"%{keyword.strip().lower()}%"
        clauses.append(
            "("
            "LOWER(COALESCE(d.hostname, '')) LIKE ? OR "
            "LOWER(COALESCE(d.ip_address, '')) LIKE ? OR "
            "LOWER(COALESCE(d.vendor, '')) LIKE ? OR "
            "LOWER(COALESCE(d.model, '')) LIKE ? OR "
            "LOWER(COALESCE(r.name, r2.name, '')) LIKE ? OR "
            "LOWER(COALESCE(pa.asset_tag, '')) LIKE ?"
            ")"
        )
        params.extend([pat] * 6)
    where_sql = f" WHERE {' AND '.join(clauses)}" if clauses else ''
    effective_limit = max(1, min(200, int(limit or 80)))
    params.append(effective_limit * 2)
    rows = conn.execute(
        f"""
        SELECT d.id, d.hostname, d.ip_address, d.vendor, d.model, d.role,
               COALESCE(NULLIF(r.name, ''), NULLIF(r2.name, ''), '') AS rack_name
        FROM devices d
        LEFT JOIN physical_assets pa ON pa.id = d.asset_id
        LEFT JOIN rack_devices rd ON rd.asset_id = d.asset_id AND rd.asset_id IS NOT NULL AND rd.asset_id <> ''
        LEFT JOIN racks r ON r.id = rd.rack_id
        LEFT JOIN racks r2 ON r2.id = d.rack_id
        {where_sql}
        ORDER BY d.hostname
        LIMIT ?
        """,
        tuple(params),
    ).fetchall()
    seen_ids: set[str] = set()
    deduped: list[dict[str, Any]] = []
    for raw in rows:
        item = _row_to_dict(raw)
        dev_id = str(item.get('id') or '')
        if not dev_id or dev_id in seen_ids:
            continue
        seen_ids.add(dev_id)
        deduped.append(item)
        if len(deduped) >= effective_limit:
            break
    return deduped


def lookup_device_interfaces(conn, device_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT interface_name, oper_status, speed, description
        FROM interfaces
        WHERE device_id = ?
        ORDER BY interface_name
        """,
        (device_id,),
    ).fetchall()
    items = []
    for raw in rows:
        item = _row_to_dict(raw)
        name = str(item.get('interface_name') or '').strip()
        low = name.lower()
        if not name or '.' in low or any(low.startswith(p) for p in _IFACE_VIRTUAL_PREFIXES):
            continue
        items.append(item)
    items.sort(key=lambda it: _natural_sort_key(it.get('interface_name') or ''))
    return items
