"""Example 06: Calling all 6 Nexora platform domains, SSE streaming, and WebSocket URL builder."""
from __future__ import annotations

import os

from nexora_sdk import NexoraClient


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    token = os.getenv("NEXORA_TOKEN", "<jwt_token>")
    client = NexoraClient(base_url=base_url, token=token)

    # 1. System domain
    print("Health:", client.system.health())

    # 2. Assets & DCIM domain
    assets = client.assets_dcim.list_assets(params={"limit": 20})
    print("Assets count:", len(assets) if isinstance(assets, list) else type(assets).__name__)

    # 3. Network & IPAM domain
    devices = client.network_ipam.list_devices(params={"limit": 20})
    print("Devices loaded:", type(devices).__name__)

    # 4. Monitoring & Alerts domain
    alerts = client.monitoring_alerts.list_alerts(params={"limit": 20})
    print("Alerts loaded:", type(alerts).__name__)

    # 5. Automation & Config domain (+ WebSocket URL)
    playbooks = client.automation_config.list_playbooks(params={"limit": 10})
    ws_endpoint = client.ws_url("/api/ws/playbook/exec_01j8abc")
    print("Playbooks loaded:", type(playbooks).__name__, "WS URL:", ws_endpoint)

    # 6. Ops & AI domain (+ SSE streaming)
    for event in client.stream_sse("POST", "/api/v1/ai/chat-stream", json_body={"message": "Summarize active alerts"}):
        print("SSE event:", event["event"], event["data"])


if __name__ == "__main__":
    main()
