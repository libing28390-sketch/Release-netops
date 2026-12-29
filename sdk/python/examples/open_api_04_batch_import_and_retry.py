"""Example 04: Dry-run and compressed batch asset import with polling and retry."""
from __future__ import annotations

import os

from nexora_sdk import NexoraAPIError, NexoraOpenClient


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    api_key = os.getenv("NEXORA_API_KEY", "nxk_live_example_token")
    client = NexoraOpenClient(base_url=base_url, api_key=api_key)

    # 1. Dry-run preflight for sites
    site_job = client.batch_upsert_sites(
        [
            {
                "row": 1,
                "external_id": "cmdb-site-1002",
                "site_code": "DC-BJ-01",
                "site_name": "北京一区机房",
                "city": "Beijing",
                "timezone": "Asia/Shanghai",
            }
        ],
        dry_run=True,
        idempotency_key="batch-sites-dryrun-20261229-01",
    )
    print("Site dry-run result:", client.wait_import_job(site_job["batch_id"], poll_interval=1.0))

    # 2. Gzip-compressed asset batch upsert (max 200 items per batch)
    asset_job = client.batch_upsert_assets(
        [
            {
                "row": 1,
                "external_id": "cmdb-net-2001",
                "asset_type": "network_device",
                "hostname": "sh-dc1-tor-sw03",
                "management_ip": "198.51.100.21",
                "vendor": "huawei",
                "model": "CE6865-48S8CQ-EI",
                "site_code": "DC-SH-01",
                "rack_code": "B-01",
                "rack_position": "U20",
                "u_height": 1,
            }
        ],
        dry_run=False,
        enrollment_mode="inventory_only",
        idempotency_key="batch-assets-20261229-01",
        compress=True,
    )
    batch_id = asset_job["batch_id"]
    final_job = client.wait_import_job(batch_id, poll_interval=2.0, timeout=300.0)
    print("Final job status:", final_job["status"], final_job["summary"])

    # 3. Inspect any failed/conflict items and trigger in-place retry if retryable items exist
    bad_items = list(client.iter_import_job_items(batch_id, action="failed"))
    if bad_items:
        print("Failed items:", bad_items)
        try:
            retried = client.retry_import_job(batch_id)
            print("Retry accepted (attempt):", retried["attempt"])
        except NexoraAPIError as exc:
            print("Retry skipped:", exc.code, exc.message)


if __name__ == "__main__":
    main()
