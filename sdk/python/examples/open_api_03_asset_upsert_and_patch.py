"""Example 03: Idempotent asset create/upsert and RFC 7396 PATCH with strong ETag."""
from __future__ import annotations

import os

from nexora_sdk import NexoraAPIError, NexoraOpenClient


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    api_key = os.getenv("NEXORA_API_KEY", "nxk_live_example_token")
    client = NexoraOpenClient(base_url=base_url, api_key=api_key)

    # 1. Idempotent upsert by external_id
    upserted = client.upsert_asset(
        {
            "external_id": "cmdb-net-1002",
            "asset_type": "network_device",
            "hostname": "sh-dc1-acc-sw02",
            "management_ip": "198.51.100.12",
            "vendor": "h3c",
            "model": "S5560X-54C-EI",
            "site_id": "site_dc1",
            "status": "active",
            "lifecycle_status": "production",
        },
        idempotency_key="upsert-sw02-20261229-01",
    )
    asset_id = upserted["asset"]["public_id"]
    print("Upserted:", upserted["action"], asset_id)

    # 2. Read current state + strong ETag, then apply RFC 7396 Merge Patch
    _, etag = client.get_asset_with_etag(asset_id)
    try:
        patched = client.patch_asset(
            asset_id,
            {"lifecycle_status": "maintenance", "notes": None},
            if_match=etag,
        )
        print("Patched version:", patched["asset"]["version"])
    except NexoraAPIError as exc:
        if exc.status_code == 412 and exc.code == "VERSION_CONFLICT":
            # Never retry 412 blindly: re-fetch latest state and ETag first.
            latest, fresh_etag = client.get_asset_with_etag(asset_id)
            print("Reloaded after conflict:", latest["public_id"], fresh_etag)
        else:
            raise


if __name__ == "__main__":
    main()
