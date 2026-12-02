"""Support per-stack-member rack placements with hybrid Option A unique indexes."""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any

VERSION = 357
NAME = "stack_member_rack_placements"

logger = logging.getLogger(__name__)


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _table_exists(cursor, table_name: str) -> bool:
    row = cursor.execute("SELECT to_regclass(?)", (table_name,)).fetchone()
    if not row:
        return False
    return row[0] is not None


def _record_unverified_stack_placements(cursor) -> int:
    """Flag legacy asset-level placements that belong to multi-member stacks.

    Never auto-bind an ambiguous legacy placement to Master and never copy or
    delete existing rows.  Record an open quality issue so operators can
    verify which physical member occupies that rack position.
    """
    if not _table_exists(cursor, "rack_data_quality_issues"):
        return 0

    rows = cursor.execute(
        """
        SELECT rd.id,
               rd.rack_id,
               rd.asset_id,
               rd.start_u,
               rd.position,
               COALESCE(sm.active_members, 0) AS stack_member_count,
               COALESCE(cm.chassis_members, 0) AS chassis_member_count
          FROM rack_devices rd
          LEFT JOIN (
              SELECT asset_id, COUNT(*) AS active_members
                FROM asset_stack_members
               WHERE status = 'active'
               GROUP BY asset_id
          ) sm ON sm.asset_id = rd.asset_id
          LEFT JOIN (
              SELECT asset_id, COUNT(*) AS chassis_members
                FROM asset_chassis_members
               GROUP BY asset_id
          ) cm ON cm.asset_id = rd.asset_id
         WHERE rd.asset_id IS NOT NULL
           AND BTRIM(rd.asset_id) <> ''
           AND (rd.stack_member_id IS NULL OR BTRIM(rd.stack_member_id) = '')
           AND (COALESCE(sm.active_members, 0) >= 2 OR COALESCE(cm.chassis_members, 0) >= 2)
         ORDER BY rd.id
        """
    ).fetchall()

    now = _utc_now_iso()
    flagged = 0
    for row in rows:
        placement_id = str(row[0])
        rack_id = str(row[1] or "")
        asset_id = str(row[2] or "")
        start_u = row[3]
        position = str(row[4] or "")
        stack_member_count = int(row[5] or 0)
        chassis_member_count = int(row[6] or 0)

        issue_id = str(
            uuid.uuid5(
                uuid.NAMESPACE_URL,
                f"rackvision:stack-placement-member-unverified:{placement_id}",
            )
        )
        details = json.dumps(
            {
                "placement_id": placement_id,
                "asset_id": asset_id,
                "rack_id": rack_id,
                "start_u": start_u,
                "position": position,
                "stack_member_count": stack_member_count,
                "chassis_member_count": chassis_member_count,
                "verification_status": "pending_member_verification",
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        cursor.execute(
            """
            INSERT INTO rack_data_quality_issues (
                id, entity_type, entity_id, issue_code, severity,
                details_json, status, detected_at
            ) VALUES (?, ?, ?, ?, ?, CAST(? AS JSONB), ?, ?)
            ON CONFLICT (id) DO UPDATE SET
                details_json = EXCLUDED.details_json,
                status = EXCLUDED.status,
                detected_at = EXCLUDED.detected_at
            """,
            (
                issue_id,
                "rack_device",
                placement_id,
                "STACK_PLACEMENT_MEMBER_UNVERIFIED",
                "warning",
                details,
                "open",
                now,
            ),
        )
        flagged += 1
    return flagged


def check_rollback_safety(cursor) -> dict[str, Any]:
    """Verify whether multi-member placements exist before any index rollback."""
    rows = cursor.execute(
        """
        SELECT asset_id, COUNT(*) AS placement_count
          FROM rack_devices
         WHERE asset_id IS NOT NULL AND BTRIM(asset_id) <> ''
         GROUP BY asset_id
        HAVING COUNT(*) > 1
         ORDER BY asset_id
        """
    ).fetchall()
    multi_assets = [
        {"asset_id": str(row[0]), "placement_count": int(row[1])}
        for row in rows
    ]
    return {
        "safe_to_restore_legacy_unique_index": len(multi_assets) == 0,
        "multi_placed_assets": multi_assets,
    }


def upgrade(cursor, use_pg: bool) -> None:
    if not use_pg:
        raise RuntimeError("Stack member rack placement migration requires PostgreSQL")

    # 1. Extend asset_stack_members with identity, presence, source, and evidence columns.
    member_columns = (
        "role TEXT NOT NULL DEFAULT 'unknown'",
        "presence_status TEXT NOT NULL DEFAULT 'unknown'",
        "identity_status TEXT NOT NULL DEFAULT 'confirmed'",
        "source TEXT NOT NULL DEFAULT 'manual'",
        "observed_serial_number TEXT NOT NULL DEFAULT ''",
        "last_seen_at TIMESTAMPTZ",
        "evidence_json TEXT NOT NULL DEFAULT '{}'",
    )
    for col_def in member_columns:
        cursor.execute(f"ALTER TABLE asset_stack_members ADD COLUMN IF NOT EXISTS {col_def}")

    # 2. Extend rack_devices with nullable stack_member_id FK and Option A hybrid unique indexes.
    cursor.execute(
        """
        ALTER TABLE rack_devices
        ADD COLUMN IF NOT EXISTS stack_member_id TEXT
            REFERENCES asset_stack_members(id) ON DELETE RESTRICT
        """
    )
    cursor.execute(
        """
        CREATE INDEX IF NOT EXISTS ix_rack_devices_stack_member_id
            ON rack_devices (stack_member_id)
        """
    )
    cursor.execute("DROP INDEX IF EXISTS uq_rack_devices_nonempty_asset")
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_rack_devices_stack_member
            ON rack_devices (stack_member_id)
         WHERE stack_member_id IS NOT NULL AND BTRIM(stack_member_id) <> ''
        """
    )
    cursor.execute(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS uq_rack_devices_standalone_asset
            ON rack_devices (asset_id)
         WHERE asset_id IS NOT NULL
           AND BTRIM(asset_id) <> ''
           AND (stack_member_id IS NULL OR BTRIM(stack_member_id) = '')
        """
    )

    # 3. Record quality issues for any ambiguous legacy placements on multi-member assets.
    flagged = _record_unverified_stack_placements(cursor)
    if flagged:
        logger.info(
            "[m0357] Recorded %d STACK_PLACEMENT_MEMBER_UNVERIFIED quality issue(s)",
            flagged,
        )


def downgrade(cursor, use_pg: bool) -> None:  # noqa: ARG001
    # Never destructively drop multi-member placement rows or columns during rollback.
    # Operators must inspect check_rollback_safety(cursor) before restoring legacy indexes.
    return None
