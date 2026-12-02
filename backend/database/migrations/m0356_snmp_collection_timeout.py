"""Apply the 45-second SNMP timeout to existing monitoring plans and variants."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone

from services.monitoring_compiler import duration_seconds
from services.snmp_collection_policy_service import SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_SECONDS


VERSION = 356
NAME = "snmp_collection_timeout"
logger = logging.getLogger(__name__)


def upgrade(cursor, use_pg: bool) -> None:
    now = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    if use_pg:
        cursor.execute(
            f"""ALTER TABLE snmp_module_variants
                 ALTER COLUMN request_timeout_ms SET DEFAULT {SNMP_COLLECTION_TIMEOUT_MS},
                 ALTER COLUMN scrape_timeout_ms SET DEFAULT {SNMP_COLLECTION_TIMEOUT_MS}"""
        )
    cursor.execute(
        """UPDATE snmp_module_variants
              SET request_timeout_ms = ?, scrape_timeout_ms = ?, updated_at = ?
            WHERE request_timeout_ms <> ? OR scrape_timeout_ms <> ?""",
        (SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_MS, now,
         SNMP_COLLECTION_TIMEOUT_MS, SNMP_COLLECTION_TIMEOUT_MS),
    )
    plans = cursor.execute("SELECT id, config_json FROM monitoring_collection_plans").fetchall()
    scrape_timeout = f"{SNMP_COLLECTION_TIMEOUT_SECONDS}s"
    for row in plans:
        plan_id = row.get("id") if hasattr(row, "get") else row[0]
        raw = row.get("config_json") if hasattr(row, "get") else row[1]
        try:
            config = json.loads(raw or "{}")
        except (TypeError, ValueError):
            logger.warning("Skipping SNMP timeout update for invalid monitoring plan %s", plan_id)
            continue
        if not isinstance(config, dict):
            continue
        entries = config.get("modules")
        if not isinstance(entries, list):
            continue
        changed = False
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            try:
                interval = duration_seconds(entry.get("interval", entry.get("interval_seconds", 60)), field="interval")
            except ValueError:
                logger.warning("Skipping SNMP timeout update for invalid interval in plan %s", plan_id)
                continue
            if interval <= SNMP_COLLECTION_TIMEOUT_SECONDS:
                entry["interval"] = "60s"
                entry.pop("interval_seconds", None)
                changed = True
            if entry.get("scrape_timeout") != scrape_timeout or "scrape_timeout_seconds" in entry:
                entry["scrape_timeout"] = scrape_timeout
                entry.pop("scrape_timeout_seconds", None)
                changed = True
        if changed:
            cursor.execute(
                "UPDATE monitoring_collection_plans SET config_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(config, ensure_ascii=False, sort_keys=True), now, plan_id),
            )
