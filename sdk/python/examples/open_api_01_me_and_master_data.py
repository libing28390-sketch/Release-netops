"""Example 01: Inspect API client identity and master data dictionaries."""
from __future__ import annotations

import os

from nexora_sdk import NexoraOpenClient


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    api_key = os.getenv("NEXORA_API_KEY", "nxk_live_example_token")
    client = NexoraOpenClient(base_url=base_url, api_key=api_key)

    me = client.me()
    print("Client:", me["client_id"], "scopes:", me["scopes"])

    sites = list(client.iter_sites(page_size=200))
    racks = list(client.iter_racks(page_size=200))
    tags = list(client.iter_tags(page_size=200))
    print(f"Loaded {len(sites)} sites, {len(racks)} racks, {len(tags)} tags")

    vendors = client.list_vendors()["items"]
    platforms = client.list_platforms()["items"]
    asset_types = client.list_asset_types()["items"]
    print(f"Dictionaries: {len(vendors)} vendors, {len(platforms)} platforms, {len(asset_types)} asset types")

    # Strictly masked summaries — never contains plaintext passwords or SNMP communities.
    snmp_creds = list(client.iter_credentials(protocol="snmp", page_size=200))
    print(f"Masked SNMP credentials: {[c['name'] for c in snmp_creds]}")


if __name__ == "__main__":
    main()
