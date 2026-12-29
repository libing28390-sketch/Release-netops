"""Example 02: Incremental Zabbix-style asset sync with zero-plaintext SNMP credential mapping."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from nexora_sdk import NexoraOpenClient

# Static mapping from Nexora masked credential ID -> downstream Zabbix Secret Macro template name.
SNMP_TEMPLATE_MAP: dict[str, str] = {
    "cred_snmp_dc1": "Template SNMPv3 - DC1 Core",
    "cred_snmp_branch": "Template SNMPv2c - Branch Access",
}


def compute_next_watermark(timestamps: list[str], overlap_seconds: int = 60) -> str | None:
    if not timestamps:
        return None
    latest = max(datetime.fromisoformat(ts.replace("Z", "+00:00")) for ts in timestamps)
    adjusted = latest.astimezone(timezone.utc) - timedelta(seconds=overlap_seconds)
    return adjusted.strftime("%Y-%m-%dT%H:%M:%SZ")


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    api_key = os.getenv("NEXORA_API_KEY", "nxk_live_example_token")
    last_sync_at = os.getenv("NEXORA_UPDATED_AFTER", "2026-12-01T00:00:00Z")

    client = NexoraOpenClient(base_url=base_url, api_key=api_key)

    # 1. Incremental pull across cursor pages
    updated_timestamps: list[str] = []
    for summary in client.iter_assets(updated_after=last_sync_at, page_size=200):
        public_id = summary["public_id"]
        if summary.get("updated_at"):
            updated_timestamps.append(summary["updated_at"])

        # Fetch detail only when extended fields (tags, snmp_port, snmp_credential_id) are needed.
        detail, etag = client.get_asset_with_etag(public_id)
        cred_id = detail.get("snmp_credential_id") or ""
        zabbix_template = SNMP_TEMPLATE_MAP.get(cred_id, "Template SNMP - Unmapped")

        host_payload = {
            "nexora_public_id": public_id,
            "host": detail.get("hostname"),
            "ip": detail.get("management_ip"),
            "snmp_port": detail.get("snmp_port") or 161,
            "credential_template": zabbix_template,
            "status": 0 if detail.get("status") == "active" else 1,
            "etag": etag,
        }
        print("Sync target:", host_payload)

    next_watermark = compute_next_watermark(updated_timestamps)
    print("Next sync watermark (60s overlap):", next_watermark)


if __name__ == "__main__":
    main()
