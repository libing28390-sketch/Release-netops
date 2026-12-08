# 专线总览租户数据源

专线总览采用标准 Prometheus 查询响应。Nexora 根据请求的 Bearer 会话重新检查 WAN、资产、租户、站点和设备组权限。总览读当前快照，质量图支持单个探测序列的历史查询。完整采集证据可在 Nexora 专线中心查看。

在独立的 Grafana 组织中配置 Prometheus 数据源。组织成员必须具有该数据源所用 Nexora 会话的同等读取范围。按授权范围配置独立数据源与组织，避免在同一组织内共享更宽的会话。使用专门的只读账号，并在其会话轮换时更新数据源。部署已有的共享 VictoriaMetrics 使用原有全局访问规则。

```yaml
apiVersion: 1
datasources:
  - name: Nexora WAN scoped
    type: prometheus
    access: proxy
    orgId: <scoped-org-id>
    url: https://<nexora-host>/api/monitoring/wan-grafana
    editable: false
    jsonData:
      httpMethod: GET
      prometheusType: Prometheus
      prometheusVersion: '2.55.0'
      httpHeaderName1: Authorization
      manageAlerts: false
    secureJsonData:
      httpHeaderValue1: 'Bearer $NEXORA_WAN_VIEWER_TOKEN'
```

导入 `nexora-wan-scoped-overview.json` 并选择已配置的数据源。站点分布按稳定站点 ID 显示，运营商和站点分别保留线路数最多的 25 组。历史图可通过 Nexora 的「逐探测质量趋势」查看线路 ID、采集来源与探测序列 ID，单次查询最长 24 小时，只读取当前绑定对应的样本。质量曲线保留缺样断点。

## Linux VRF 执行器

在运行探测的 Linux 网络命名空间中预先配置 VRF，并通过部署环境变量 `WAN_PROBE_VRF_ASSIGNMENTS` 以 `tenant-a:wan-blue,tenant-b:wan-green` 形式分配。API 与独立调度容器使用同一份分配。每个 VRF 只允许归属一个租户。现有目标地址访问规则仍应用于字面 IP。执行器确认设备类型为 VRF 后才启动 ICMP。线路 SLA 仍需可信路径证据。
