// Generated from monitoring/grafana/dashboard_presentation_v2.json. Do not edit manually.
export const GRAFANA_DASHBOARD_NAVIGATION = {
  "defaultRefreshRate": "1m",
  "categories": [
    {
      "id": "network",
      "labelZh": "网络",
      "labelEn": "Network",
      "dashboardUids": [
        "nexora-network-overview",
        "nexora-network-device",
        "nexora-network-wireless",
        "nexora-network-interface"
      ]
    },
    {
      "id": "link-quality",
      "labelZh": "链路质量",
      "labelEn": "Link Quality",
      "dashboardUids": [
        "nexora-network-outbound",
        "nexora-outbound-probe-quality",
        "nexora-wan-circuits"
      ]
    },
    {
      "id": "hosts",
      "labelZh": "主机",
      "labelEn": "Hosts",
      "dashboardUids": [
        "nexora-linux-metrics",
        "nexora-windows-metrics",
        "nexora-snmp-hardware-appliances"
      ]
    },
    {
      "id": "platform-health",
      "labelZh": "平台健康",
      "labelEn": "Platform Health",
      "dashboardUids": [
        "nexora-monitoring-health",
        "nexora-platform-health",
        "nexora-alert-operations",
        "nexora-postgres-performance"
      ]
    },
    {
      "id": "realtime-telemetry",
      "labelZh": "实时遥测",
      "labelEn": "Real-time Telemetry",
      "dashboardUids": [
        "nexora-telemetry-realtime"
      ]
    }
  ],
  "dashboards": [
    {
      "uid": "nexora-network-overview",
      "titleZh": "01 网络总览",
      "titleEn": "01 Network Overview",
      "descZh": "全网全局 KPI、有线/无线流量与负荷概况",
      "descEn": "Global KPIs, wired/wireless traffic and load overview",
      "icon": "BarChart2",
      "defaultTimeRange": "6h",
      "categoryId": "network"
    },
    {
      "uid": "nexora-network-device",
      "titleZh": "02 设备详情",
      "titleEn": "02 Device Detail",
      "descZh": "单机多核 CPU、内存池、板卡温度与风扇电源",
      "descEn": "Multi-core CPU, memory pools, board temps and hardware health",
      "icon": "Server",
      "defaultTimeRange": "6h",
      "categoryId": "network"
    },
    {
      "uid": "nexora-network-wireless",
      "titleZh": "03 无线专网",
      "titleEn": "03 Wireless AP & Clients",
      "descZh": "全网 AC/AP 控制器、AP 在线/离线、无线客户端分布与高密排行",
      "descEn": "AC/AP controllers, AP online/offline status, wireless clients and density ranking",
      "icon": "Wifi",
      "defaultTimeRange": "15m",
      "categoryId": "network"
    },
    {
      "uid": "nexora-network-interface",
      "titleZh": "04 接口流量",
      "titleEn": "04 Interface Traffic",
      "descZh": "端口带宽利用率、速率走势、丢包与 CRC 错包诊断",
      "descEn": "Bandwidth utilization %, rates, discards and CRC diagnostics",
      "icon": "Activity",
      "defaultTimeRange": "6h",
      "categoryId": "network"
    },
    {
      "uid": "nexora-network-outbound",
      "titleZh": "06 互联网出口",
      "titleEn": "06 Internet Outbound & WAN",
      "descZh": "边界网关出入向实时带宽、利用率走势与出口链路丢包诊断",
      "descEn": "Gateway in/out bandwidth, utilization trends and WAN discards diagnostics",
      "icon": "Globe",
      "defaultTimeRange": "6h",
      "categoryId": "link-quality"
    },
    {
      "uid": "nexora-outbound-probe-quality",
      "titleZh": "11 WAN 链路健康与拨测",
      "titleEn": "11 WAN Health & Probe Quality",
      "descZh": "系统级 DNS、TCP、HTTP、ICMP 出向探测",
      "descEn": "System-wide outbound DNS, TCP, HTTP and ICMP probing",
      "icon": "Globe",
      "defaultTimeRange": "24h",
      "categoryId": "link-quality"
    },
    {
      "uid": "nexora-wan-circuits",
      "titleZh": "15 专线监控",
      "titleEn": "15 WAN Circuits",
      "descZh": "搜索线路，查看 A/Z 接口状态、流量、RTT、响应时延和抖动",
      "descEn": "Search circuits and view A/Z interface status, traffic, RTT, response latency and jitter",
      "icon": "Activity",
      "defaultTimeRange": "24h",
      "categoryId": "link-quality"
    },
    {
      "uid": "nexora-linux-metrics",
      "titleZh": "07 Linux 服务器",
      "titleEn": "07 Linux Server",
      "descZh": "Linux CPU、负载、物理内存/Swap、磁盘空间与 IOPS、网络流量与 TCP 连接",
      "descEn": "Linux CPU, Load, Memory/Swap, disk space & IOPS, network traffic & TCP sockets",
      "icon": "HardDrive",
      "defaultTimeRange": "6h",
      "categoryId": "hosts"
    },
    {
      "uid": "nexora-windows-metrics",
      "titleZh": "08 Windows 主机",
      "titleEn": "08 Windows Host",
      "descZh": "Windows CPU、物理内存、逻辑磁盘读写延迟、网络适配器与远程桌面会话",
      "descEn": "Windows CPU, physical memory, logical disk latency, NIC throughput & RDP sessions",
      "icon": "Monitor",
      "defaultTimeRange": "6h",
      "categoryId": "hosts"
    },
    {
      "uid": "nexora-snmp-hardware-appliances",
      "titleZh": "16 存储与无 Agent 硬件（SNMP）",
      "titleEn": "16 Storage & Agentless Hardware (SNMP)",
      "descZh": "ESXi、群晖 NAS、NVR 硬盘录像机与存储的 CPU、硬盘/存储池容量、网口流量与群晖磁盘/温度/RAID 健康",
      "descEn": "Agentless SNMP metrics for ESXi, Synology NAS, NVR & storage: CPU, disk/pool usage, NIC traffic & Synology disk/RAID health",
      "icon": "HardDrive",
      "defaultTimeRange": "6h",
      "categoryId": "hosts"
    },
    {
      "uid": "nexora-monitoring-health",
      "titleZh": "05 采集健康",
      "titleEn": "05 Scrape Health",
      "descZh": "按站点/设备搜索过滤；失败根因初判、慢采集拆解与单包RTT/重传/并发诊断",
      "descEn": "Filter by site/device; failure root-cause, slow-scrape breakdown, RTT, retries & concurrency diagnostics",
      "icon": "Layers",
      "defaultTimeRange": "1h",
      "categoryId": "platform-health"
    },
    {
      "uid": "nexora-platform-health",
      "titleZh": "10 监控平台健康",
      "titleEn": "10 Monitoring Platform Health",
      "descZh": "平台服务、写入队列、VictoriaMetrics 磁盘与容器资源",
      "descEn": "Platform services, write queue, VictoriaMetrics storage and container resources",
      "icon": "ShieldCheck",
      "defaultTimeRange": "1h",
      "categoryId": "platform-health"
    },
    {
      "uid": "nexora-alert-operations",
      "titleZh": "12 告警处置与通知",
      "titleEn": "12 Alert Operations & Notifications",
      "descZh": "告警持续时间、MTTA/MTTR、重复事件与通知投递效果",
      "descEn": "Alert age, MTTA/MTTR, duplicate open events and notification outcomes",
      "icon": "Activity",
      "defaultTimeRange": "24h",
      "categoryId": "platform-health"
    },
    {
      "uid": "nexora-postgres-performance",
      "titleZh": "13 PostgreSQL 数据库性能",
      "titleEn": "13 PostgreSQL Database Performance",
      "descZh": "语句统计采集状态、Top SQL 调用速率/执行耗时/Rows 与数据库级 共享缓冲区 命中率；按 查询 ID 展示，不含 SQL 文本",
      "descEn": "pg_stat_statements collection, Top SQL call rate/execution time/rows and database-level shared buffer hit rate; identified by 查询 ID without SQL text",
      "icon": "HardDrive",
      "defaultTimeRange": "1h",
      "categoryId": "platform-health"
    },
    {
      "uid": "nexora-telemetry-realtime",
      "titleZh": "14 Telemetry 实时遥测大盘",
      "titleEn": "14 Telemetry Real-time Streaming",
      "descZh": "华为 VRP / 华三 Comware V7 秒级 gRPC 遥测：CPU/内存、接口实时吞吐与错包丢包、光模块 DDM、单板温度、QoS 缓存与 PFC",
      "descEn": "Huawei VRP / H3C Comware V7 gRPC dial-out telemetry: CPU/Memory, interface traffic/errors, optical DDM, hardware temp, QoS buffer & PFC",
      "icon": "Activity",
      "defaultTimeRange": "15m",
      "categoryId": "realtime-telemetry"
    }
  ]
} as const;
