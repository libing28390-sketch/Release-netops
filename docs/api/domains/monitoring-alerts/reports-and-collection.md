# 运维看板报表与采集计划选项接口

本文件覆盖运维总览报表（`backend/api/reports.py`）与设备采集计划批量选项（`backend/api/collection_plans.py`）的已挂载路由（共 2 个接口）。公共鉴权与错误响应格式见 [authentication.md](../../authentication.md) 与 [error-codes.md](../../error-codes.md)。

> **挂载说明**：`backend/api/collection_plans.py` 在 `backend/core/app_bootstrap.py` 中以 `prefix="/api"` 挂载，模块内 `APIRouter(prefix="/collection-plans")` 当前仅注册了 `GET /api/collection-plans/bulk-options` 一条路由；模块内其余策略管理函数未绑定到路由表。

---

## 获取运维报表总览看板（`GET /api/reports/dashboard`）

### 1. 接口描述
- **功能说明**：聚合指定时间窗口内的 SLA 可用率、平均恢复时长（MTTR）、平均确认时长（MTTA）、近 14 天严重/重要告警趋势及 Top 5 告警设备与资源消耗设备。
- **鉴权与权限**：无显式 `require_role` 依赖（受平台全局认证中间件保护，需携带有效登录会话 Token）。
- **限额与约束**：时间范围仅支持 `7d`（默认）与 `30d`（其余值按 `7d` 处理）；趋势固定统计近 14 天，Top 5 告警设备固定统计近 7 天，带宽利用率统计近 24 小时。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/reports/dashboard`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数

| 参数名 | 位置 | 必选 | 类型 | 描述 |
|---|---|---|---|---|
| `range` | Query | 否 | `string` | 统计时间窗口，支持 `7d`（默认）或 `30d` |

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `sla_availability` | `number` | SLA 可用率百分比（保留 3 位小数，无样本时回退至在线设备占比，仍无设备时为 `100.0`） |
| `avg_mttr_minutes` | `number` | 时间窗口内已恢复告警的平均 MTTR（分钟，保留 1 位小数） |
| `avg_mtta_minutes` | `number` | 时间窗口内已确认告警的平均 MTTA（分钟，保留 1 位小数） |
| `incident_trend` | `object[]` | 近 14 天每日趋势，元素含 `date`（`string`，`YYYY-MM-DD`）、`incidents`（`integer`）、`mttr`（`number`） |
| `top_alerting` | `object[]` | 近 7 天 Top 5 告警设备，元素含 `name`（`string`）、`ip`（`string`）、`alerts`（`integer`）、`owner`（`string`）、`spark`（`integer[]`，7 日计数） |
| `top_consumers` | `object[]` | Top 5 资源消耗项（合并在线设备 CPU、MEM 与近 24 小时最大带宽利用率 BW），元素含 `name`、`ip`、`metric`（`CPU` / `MEM` / `BW`）、`value`（`number`）、`unit`（`%`） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/reports/dashboard?range=7d" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/reports/dashboard", params={'range': '7d'})
print(resp.data)
```
- **成功响应示例**：
```json
{
  "sla_availability": 99.942,
  "avg_mttr_minutes": 18.5,
  "avg_mtta_minutes": 4.2,
  "incident_trend": [
    { "date": "2026-12-28", "incidents": 2, "mttr": 15.0 }
  ],
  "top_alerting": [
    { "name": "core-sw01", "ip": "198.51.100.11", "alerts": 9, "owner": "NetOps Admin", "spark": [1, 0, 2, 1, 2, 1, 2] }
  ],
  "top_consumers": [
    { "name": "core-sw01", "ip": "198.51.100.11", "metric": "CPU", "value": 78.4, "unit": "%" }
  ]
}
```
- **失败响应示例（401）**：
```json
{
  "detail": "Not authenticated"
}
```

### 6. 业务错误码
无特有业务错误码；公共错误码参见 [error-codes.md](../../error-codes.md)。

---

## 获取批量采集计划可选项（`GET /api/collection-plans/bulk-options`）

### 1. 接口描述
- **功能说明**：按当前用户在 `asset:view` 授权范围内的设备集合，返回批量设置设备采集计划时可用的站点、角色、类别、平台等筛选选项与模板列表。
- **鉴权与权限**：需要 `Viewer` 及以上角色；`Administrator` 不受站点/设备组限制，其他角色按 `asset:view` 资源范围过滤，若授权范围为空返回 `403`。
- **限额与约束**：只读查询，无分页参数。

### 2. 请求说明
- **HTTP 方法与路径**：`GET /api/collection-plans/bulk-options`
- **请求头**：标准 `Authorization: Bearer <jwt_token>`。

### 3. 输入参数
无输入参数。

### 4. 输出参数
- **成功状态码**：`200 OK`
- **响应头**：标准 JSON 响应头。
- **响应体**：

| 字段名 | 类型 | 描述 |
|---|---|---|
| `success` | `boolean` | 固定为 `true` |
| `data` | `object` | 授权范围内的批量采集计划筛选项（站点、角色、类别、平台及可用采集模板等） |
| `message` | `string` | 提示信息（默认为空字符串） |

### 5. 调用示例
- **请求示例**：
```bash
curl -sS "https://<nexora-host>/api/collection-plans/bulk-options" \
  -H "Authorization: Bearer <jwt_token>"
```
- **Python SDK 示例**：
```python
from nexora_sdk import NexoraClient

client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")
resp = client.get("/api/collection-plans/bulk-options")
print(resp.data)
```
- **成功响应示例**：
```json
{
  "success": true,
  "data": {
    "sites": ["dc-sh-01"],
    "roles": ["core_switch"],
    "categories": ["switch"],
    "platforms": ["h3c_comware"]
  },
  "message": ""
}
```
- **失败响应示例（403）**：
```json
{
  "detail": "Insufficient permission for the device scope"
}
```

### 6. 业务错误码

| HTTP 状态码 | 错误码 / Detail | 说明 |
|---|---|---|
| `401` | `Authentication required` | 用户会话无效或缺失 |
| `403` | `Insufficient permission for the device scope` | 当前用户无任何 `asset:view` 设备授权范围 |
