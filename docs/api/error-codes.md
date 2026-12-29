# 公共错误格式与状态码规范

本文档定义 Nexora 内部平台 API（主应用）的统一异常处理器输出格式、HTTP 状态码语义及常见通用错误场景。各接口特有的业务错误码在对应接口的 **“6. 业务错误码”** 小节单独列出。

> 开放平台数据面 `/api/v1/*`（不含 `/api/v1/ai/*`）使用独立的 `ErrorEnvelope` 错误体，参见 [../open-api/error-codes.md](../open-api/error-codes.md)。

---

## 1. 错误响应体格式

主应用全局异常处理器（`backend/core/app_bootstrap.py` + `backend/api/knowledge_response.py`）根据请求路径是否属于“稳定契约路径”返回两种错误体格式：

### 1.1 稳定契约路径（`is_stable_api_path`）
适用于以下前缀：
- `/api/knowledge*`、`/api/ai*`、`/api/v1/ai*`
- `/api/racks*`、`/api/rack-*`、`/api/device-types*`
- `/api/assets*`、`/api/device-health*`、`/api/topology*`

响应同时附带 `X-Request-ID` 响应头，JSON 体格式如下：

```json
{
  "success": false,
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "page_size：Input should be less than or equal to 100",
    "request_id": "req_01j8example",
    "details": {
      "errors": [
        {
          "type": "less_than_equal",
          "loc": ["query", "page_size"],
          "msg": "Input should be less than or equal to 100",
          "input": "500"
        }
      ]
    }
  },
  "detail": "page_size：Input should be less than or equal to 100"
}
```

| 字段名 | 必选 | 类型 | 描述 |
|---|---|---|---|
| `success` | 是 | `boolean` | 固定为 `false` |
| `error.code` | 是 | `string` | 错误码（大写下划线），由 `detail.code` 或 HTTP 状态码映射生成 |
| `error.message` | 是 | `string` | 面向用户或调用方的可读错误说明 |
| `error.request_id` | 是 | `string \| null` | 链路追踪 ID |
| `error.details` | 否 | `object` | 可选的结构化错误详情（参数校验错误时为 `{"errors": [...]}`） |
| `detail` | 是 | `string` | 与 `error.message` 相同，用于兼容旧客户端读取习惯 |

### 1.2 传统内部路径
除上述稳定契约路径外的其他 `/api/*` 路径：

- **常规 `HTTPException`**：
  ```json
  {
    "detail": "Audit event not found"
  }
  ```
  当业务代码将字典传入 `HTTPException(detail={...})` 时，`detail` 字段为该字典（如 `{"code": "RESOURCE_SCOPE_DENIED", "message": "...", "resource_type": "user", "action": "view"}`）。
- **参数校验失败（`RequestValidationError`，HTTP `422`）**：
  ```json
  {
    "detail": "page_size：Input should be less than or equal to 100",
    "errors": [
      {
        "type": "less_than_equal",
        "loc": ["query", "page_size"],
        "msg": "Input should be less than or equal to 100",
        "input": "500"
      }
    ]
  }
  ```
  > 服务端已清洗 Pydantic v2 `ctx` 中可能不可序列化的原始异常对象，避免二次触发 500；`Value error, ` 前缀会被自动移除。
- **AI 网关异常（`AIException`）**：
  ```json
  {
    "success": false,
    "error": {
      "code": "AI_PROVIDER_ERROR",
      "message": "Provider call failed",
      "request_id": "req_01j8ai",
      "details": {}
    }
  }
  ```
- **请求体超限（中间件直接返回，HTTP `413`）**：
  ```json
  {
    "detail": "request body exceeds the configured limit",
    "code": "REQUEST_BODY_TOO_LARGE",
    "limit_bytes": 157286400
  }
  ```

---

## 2. HTTP 状态码与默认错误码映射

稳定契约路径下 `backend/api/knowledge_response.py` 将状态码映射为默认 `error.code`：

| HTTP 状态码 | 稳定路径默认 `error.code` | 典型触发原因 |
|---|---|---|
| `400 Bad Request` | `BAD_REQUEST` | 业务参数不合法（密码强度不足、验证码错误/过期、非 S3 后端、枚举值不支持等） |
| `401 Unauthorized` | `AUTHENTICATION_REQUIRED` | 缺失 `Authorization: Bearer` 请求头、会话无效/过期或被踢出、密码/MFA 校验失败 |
| `403 Forbidden` | `PERMISSION_DENIED` | 角色等级不足、资源作用域越权（`RESOURCE_SCOPE_DENIED`）、业务账号越界（`BUSINESS_PROFILE_ROUTE_DENIED`）、管理员二次认证失败（`REAUTH_REQUIRED`）、尝试修改系统内置标签 |
| `404 Not Found` | `RESOURCE_NOT_FOUND` | 目标资源不存在或不在当前租户范围内 |
| `409 Conflict` | `CONFLICT` | 唯一键冲突（用户名/标签/存储供应商重名）、MFA 已开启、尝试删除/停用最后一个超级管理员、资源被引用无法删除或修改 |
| `413 Content Too Large` | `REQUEST_BODY_TOO_LARGE` | `Content-Length` 超过 `REQUEST_BODY_MAX_BYTES`（默认 150 MiB） |
| `422 Unprocessable Entity` | `VALIDATION_ERROR` | FastAPI/Pydantic 请求参数类型、必填项、长度或范围校验失败，或业务语义字段校验失败 |
| `429 Too Many Requests` | `RATE_LIMITED` | 触发 SlowAPI 限流（如 `/api/login` 20/min、`/api/captcha/generate` 60/min、找回密码接口）或账号登录失败锁定 |
| `500 Internal Server Error` | `API_ERROR` | 未预期服务端异常（响应仅返回 `"服务内部异常，请联系管理员查看后端日志"`，不暴露堆栈） |
| `502 Bad Gateway` | `API_ERROR` | 调用外部通知渠道（飞书/钉钉/企业微信）Webhook 失败 |
| `503 Service Unavailable` | `API_ERROR` | 外部存储/S3 不可用、审计服务不可用（`PAM_AUDIT_UNAVAILABLE`）、二次认证库不可用（`REAUTH_UNAVAILABLE`）或硬件指标数据库暂不可用 |

---

## 3. 常见通用错误场景

| 场景 | 状态码 | 典型 `detail` / `code` | 处理建议 |
|---|---|---|---|
| 未携带或会话过期 | `401` | `Authentication required` / `Not authenticated` | 重新调用 `POST /api/login` 获取新 `token` |
| 角色不足 | `403` | `Insufficient permissions` / `Administrator permission required` | 使用具备对应角色或画像的账号 |
| 资源作用域越权 | `403` | `code: "RESOURCE_SCOPE_DENIED"` | 联系管理员检查 `PUT /api/users/{user_id}/resource-scopes` |
| 业务受限账号访问非允许路由 | `403` | `code: "BUSINESS_PROFILE_ROUTE_DENIED"` | 仅允许访问业务接口及个人自助接口 |
| 登录连续失败 3 次以上未传验证码 | `400` / `401` | 响应头带 `X-Captcha-Required: true` | 先调用 `GET /api/captcha/generate` 获取验证码后重试 |
| 账号锁定 | `429` | `密码错误次数过多，账号已被锁定...` | 按提示等待秒数或联系管理员 |
| 管理员许可操作缺密码二次校验 | `403` | `code: "REAUTH_REQUIRED"` | 在请求体传入当前管理员 `current_password` |
| 内部未捕获异常 | `500` | `服务内部异常，请联系管理员查看后端日志` | 记录响应头 `X-Request-ID` 排查服务端日志 |

> **WebSocket 关闭码**：许可吊销或模块关闭时，服务端主动关闭连接并返回 Close Code `4403`（原因 `LICENSE_REVOKED`）；终端中继鉴权或协议失败返回 `1008`；正常关闭返回 `1000`；服务端内部错误返回 `1011`。
