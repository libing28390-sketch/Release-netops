import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  ChevronsDownUp,
  ChevronsUpDown,
  Clock,
  Copy,
  Eye,
  EyeOff,
  Info,
  Loader2,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
  Search,
  Sparkles,
  Star,
  Trash2,
} from 'lucide-react';
import { createOpenApiClient } from '../../api/openApiAdmin';
import { BatchItemsEditor, ErrorDiagnosisBanner, HighlightedJson, highlightPythonLine } from './explorerHelpers';

interface OpenApiSchema {
  $ref?: string;
  type?: string;
  format?: string;
  description?: string;
  default?: unknown;
  enum?: unknown[];
  minimum?: number;
  maximum?: number;
  nullable?: boolean;
  anyOf?: OpenApiSchema[];
  items?: OpenApiSchema;
  properties?: Record<string, OpenApiSchema>;
  required?: string[];
  _refName?: string;
  _nullable?: boolean;
}

interface OpenApiParameter {
  name: string;
  in: 'path' | 'query' | 'header' | 'cookie';
  required?: boolean;
  description?: string;
  schema?: OpenApiSchema;
}

interface OpenApiOperation {
  summary?: string;
  description?: string;
  tags?: string[];
  parameters?: OpenApiParameter[];
  requestBody?: {
    required?: boolean;
    content?: Record<string, { schema?: OpenApiSchema }>;
  };
  responses?: Record<
    string,
    {
      description?: string;
      content?: Record<string, { schema?: OpenApiSchema }>;
    }
  >;
}

interface OpenApiDocument {
  openapi?: string;
  info?: { title?: string; version?: string; description?: string };
  paths?: Record<string, Record<string, OpenApiOperation>>;
  components?: { schemas?: Record<string, OpenApiSchema> };
}

interface ParsedOperation {
  id: string;
  method: 'get' | 'post' | 'put' | 'patch' | 'delete';
  methodUpper: string;
  rawPath: string;
  fullPath: string;
  tag: string;
  summary: string;
  description: string;
  params: OpenApiParameter[];
  bodySchema: OpenApiSchema | null;
  resp2xx: { code: string; description: string; schema: OpenApiSchema | null } | null;
}

interface OpInputState {
  path: Record<string, string>;
  query: Record<string, string>;
  header: Record<string, string>;
  bodyText: string;
  bodyFields: Record<string, string>;
  bodyError: string | null;
  paramsJsonText: string;
  paramsJsonError: string | null;
}

interface InvokeResponse {
  status?: number;
  statusText?: string;
  elapsedMs: number;
  url: string;
  headers?: Record<string, string>;
  bodyText?: string;
  error?: string;
  time: string;
}

interface HistoryItem {
  id: string;
  opId: string;
  summary: string;
  methodUpper: string;
  url: string;
  status: number;
  elapsedMs: number;
  time: string;
  snapshot: OpInputState;
  response: InvokeResponse;
}

export interface ApiExplorerTabProps {
  injectedApiKey?: string;
  injectedKeyVersion?: number;
  showToast?: (message: string, type?: 'success' | 'error' | 'info') => void;
}

const MOUNT_PREFIX = '/api/v1';
const OPENAPI_URL = '/api/v1/openapi.json';
const TAG_ORDER = ['基础与主数据', '资产管理', '批量导入任务'];
const METHOD_ORDER: Record<string, number> = { get: 0, post: 1, put: 2, patch: 3, delete: 4 };
const MAX_HISTORY = 10;

// Clean TCE-style Chinese grouping, labels, and logical workflow order for all 20 /api/v1/* routes.
const ZH_ROUTE_META: Record<string, { tag: string; summary: string; order: number; desc: string }> = {
  'GET /me': { tag: '基础与主数据', summary: '查询客户端信息', order: 1, desc: '返回当前 API Key 对应的客户端身份、权限范围（Scopes）、授权站点与限流配额。' },
  'GET /sites': { tag: '基础与主数据', summary: '查询站点列表', order: 2, desc: '游标分页查询授权范围内的机房/站点核心信息，支持 filter 过滤与 fields 按需返回字段。' },
  'DELETE /sites/{site_id}': { tag: '基础与主数据', summary: '删除站点', order: 3, desc: '删除授权范围内的空站点；若站点下仍有机柜或资产将返回 409 SITE_IN_USE 拦截。' },
  'GET /racks': { tag: '基础与主数据', summary: '查询机柜列表', order: 4, desc: '游标分页查询授权范围内的机柜及 U 位使用情况，支持按 site_id、filter 与 fields 筛选。' },
  'DELETE /racks/{rack_id}': { tag: '基础与主数据', summary: '删除机柜', order: 5, desc: '删除授权范围内的空机柜；若机柜下仍有资产将返回 409 RACK_IN_USE 拦截。' },
  'GET /tags': { tag: '基础与主数据', summary: '查询标签列表', order: 6, desc: '游标分页查询系统标签定义，支持按分类 category、filter 与 fields 筛选。' },
  'DELETE /tags/{tag_id}': { tag: '基础与主数据', summary: '删除标签', order: 7, desc: '按标签 ID 或标签编码删除标签定义及其关联记录。' },
  'GET /vendors': { tag: '基础与主数据', summary: '查询厂商列表', order: 8, desc: '获取系统支持的标准设备厂商编码字典（如 huawei、h3c、cisco）。' },
  'GET /platforms': { tag: '基础与主数据', summary: '查询平台列表', order: 9, desc: '获取当前租户可见的标准设备操作系统平台与连接驱动字典。' },
  'GET /asset-types': { tag: '基础与主数据', summary: '查询资产类型', order: 10, desc: '获取标准资产类型枚举字典（network_device / server / storage 等）。' },
  'GET /credentials': { tag: '基础与主数据', summary: '查询凭据列表', order: 11, desc: '分页查询可供资产绑定的凭据摘要（严格脱敏，永不返回明文密码或 SNMP 团体字）。' },
  'GET /assets': { tag: '资产管理', summary: '查询资产列表', order: 1, desc: '游标分页查询物理资产核心信息，支持 updated_after 增量同步、filter 组合过滤与 fields 字段裁剪。' },
  'GET /assets/{asset_id}': { tag: '资产管理', summary: '查询资产详情', order: 2, desc: '按资产 ID 或 public_id 查询完整资产详情，并在响应头返回强 ETag 供 PATCH 乐观锁使用。' },
  'POST /assets': { tag: '资产管理', summary: '创建资产', order: 3, desc: '创建单条物理资产记录，须携带 Idempotency-Key 保证幂等不重复创建。' },
  'POST /assets/upsert': { tag: '资产管理', summary: '创建或更新资产', order: 4, desc: '按外部系统主键 external_id 幂等写入：不存在则新建，已存在则按 on_conflict 策略更新或跳过。' },
  'PATCH /assets/{asset_id}': { tag: '资产管理', summary: '更新资产属性', order: 5, desc: '局部更新指定设备的属性（只改传入字段，未传字段保持不变），系统自动校验版本防止多人同时修改冲突。' },
  'DELETE /assets/{asset_id}': { tag: '资产管理', summary: '删除资产', order: 6, desc: '删除设备：默认仅标记为已退役（保留记录），选择彻底删除（hard=true）才会从数据库删除。' },
  'POST /sites/batch-upsert': { tag: '批量导入任务', summary: '批量导入站点', order: 1, desc: '异步批量写入或更新最多 200 条站点数据，返回 batch_id 供轮询进度（推荐先 dry_run=true 预检）。' },
  'POST /racks/batch-upsert': { tag: '批量导入任务', summary: '批量导入机柜', order: 2, desc: '异步批量写入或更新最多 200 条机柜数据，返回 batch_id 供轮询进度。' },
  'POST /tags/batch-upsert': { tag: '批量导入任务', summary: '批量导入标签', order: 3, desc: '异步批量写入或更新最多 200 条标签定义，返回 batch_id 供轮询进度。' },
  'POST /assets/batch-upsert': { tag: '批量导入任务', summary: '批量导入资产', order: 4, desc: '异步批量写入物理资产，并可选触发设备识别（identify）或监控纳管（monitor）。' },
  'GET /import-jobs/{batch_id}': { tag: '批量导入任务', summary: '查询导入任务状态', order: 5, desc: '查询指定批量导入任务的执行状态、阶段进度及成功/失败分类统计汇总。' },
  'GET /import-jobs/{batch_id}/items': { tag: '批量导入任务', summary: '查询导入任务明细', order: 6, desc: '分页查询批量导入任务的逐行执行结果、变更对比与失败原因。' },
  'POST /import-jobs/{batch_id}/retry': { tag: '批量导入任务', summary: '重试导入失败项', order: 7, desc: '仅将任务中 retryable=true 的失败项重新入队执行，原地递增 attempt 次数。' },
};

const hasCjk = (text?: string): boolean => Boolean(text && /[\u4e00-\u9fff]/.test(text));

const METHOD_BADGE: Record<string, string> = {
  get: 'bg-emerald-50 text-emerald-700 ring-emerald-200',
  post: 'bg-blue-50 text-[#0052D9] ring-blue-200',
  patch: 'bg-amber-50 text-amber-700 ring-amber-200',
  put: 'bg-violet-50 text-violet-700 ring-violet-200',
  delete: 'bg-rose-50 text-rose-700 ring-rose-200',
};

const KEY_RESPONSE_HEADERS = new Set([
  'x-request-id',
  'etag',
  'location',
  'x-idempotency-replayed',
  'x-ratelimit-limit',
  'x-ratelimit-remaining',
  'x-ratelimit-reset',
  'retry-after',
  'content-type',
]);

const COMMON_ERRORS: Array<{ status: string; code: string; desc: string }> = [
  { status: '400', code: 'BAD_REQUEST / INVALID_CURSOR', desc: '请求语法、游标或 Idempotency-Key 格式错误' },
  { status: '401', code: 'INVALID_API_KEY / API_KEY_REVOKED', desc: '缺少有效 nxk_live_* 密钥或密钥已失效/吊销' },
  { status: '403', code: 'INSUFFICIENT_SCOPE / SITE_ACCESS_DENIED', desc: '缺少所需 Scope 或超出授权站点/IP 白名单' },
  { status: '404', code: 'ASSET_NOT_FOUND / IMPORT_JOB_NOT_FOUND', desc: '目标资源不存在或不在授权站点范围内' },
  { status: '409', code: 'IDEMPOTENCY_KEY_CONFLICT / ASSET_IDENTITY_CONFLICT', desc: '幂等键冲突、标识重复或机柜 U 位被占' },
  { status: '412', code: 'VERSION_CONFLICT', desc: 'PATCH 强 If-Match ETag 不匹配，需重新 GET 后更新' },
  { status: '422', code: 'VALIDATION_ERROR / FIELD_NOT_WRITABLE', desc: '参数校验失败或包含未授权写入字段' },
  { status: '429', code: 'RATE_LIMIT_EXCEEDED / ACTIVE_JOB_QUOTA_EXCEEDED', desc: '超出分钟级限流或并发活跃作业上限' },
];

const REQUIRED_HEADERS_LOWER = new Set(['idempotency-key', 'if-match']);

const FIELD_DESC_ZH: Record<string, string> = {
  'Idempotency-Key': '防重复提交的唯一编号（已自动生成，同编号重复提交不会重复创建）',
  'If-Match': '资产版本校验值（留空点「发起调用」会自动获取，防止多人同时修改互相覆盖）',
  asset_id: '要操作的设备（直接填主机名、管理 IP、资产标签号或序列号即可）',
  tag_id: '标签编码或标签名称（如 core_sw）',
  hard: '默认 false 仅把设备标记为「已退役」保留记录；选 true 则彻底删除不可恢复',
  batch_id: '批量导入后返回的任务编号（用于查进度和失败原因）',
  limit: '每页返回多少条数据（默认 50，最多 200）',
  offset: '从第几条开始返回（默认 0；如每页 20 条，第 2 页填 20）',
  cursor: '翻页凭证（翻下一页时直接粘贴上一页返回的 next_cursor）',
  filter: '筛选条件：可直接输关键字（如 sh-dc1），或用 字段:值 组合（如 vendor:huawei,status:active）',
  fields: '只返回想要的字段（逗号分隔），如 hostname,management_ip,vendor,status',
  external_id: '外部系统（如 Zabbix / CMDB）里的设备唯一编号，用于跨系统对账',
  updated_after: '只查该时间之后新增或修改过的记录（如 2026-12-01T00:00:00Z）',
  site_id: '机房/站点编码或名称（如 DC-SH-01 或 上海一区机房）',
  site_name: '机房/站点名称',
  site_code: '机房/站点编码（唯一）',
  rack_id: '机柜编码或名称（如 A-01）',
  rack: '机柜名称或编码',
  rack_code: '机柜编码',
  rack_name: '机柜名称',
  rack_position: '设备安装的起始 U 位（如 U10 或 10）',
  u_height: '设备占用高度（几 U，默认 1）',
  total_u: '机柜总高度（几 U，默认 42）',
  used_u: '机柜已用 U 数',
  available_u: '机柜剩余可用 U 数',
  asset_type: '设备大类（网络设备 / 服务器 / 存储 / 安全设备 / 电源UPS / 光传输 / 其他）',
  asset_tag: '企业固定资产编号',
  serial_number: '设备机身序列号（SN）',
  hostname: '设备主机名（如 core-sw01）',
  management_ip: '设备带内/带外管理 IP（如 10.0.0.1）',
  business_ip: '设备业务 IP',
  vendor: '设备厂商（如 huawei、h3c、cisco）',
  model: '设备型号（如 CE6865-48S8CQ-EI）',
  platform: '设备操作系统/驱动类型（如 huawei_vrp、h3c_comware）',
  device_role: '设备角色（如核心交换机、汇聚交换机、出口防火墙）',
  status: '当前状态（在用 / 停用 / 维护中 / 已下线 / 规划中）',
  lifecycle_status: '生命周期阶段（待上线 / 生产运行 / 维护中 / 已下线 / 已退役）',
  department: '归属部门或业务组',
  notes: '备注信息',
  category: '标签所属分类（如 role、env、monitor）',
  protocol: '凭据协议（snmp / ssh）',
  dry_run: '是否只演练不入库（选 true 仅检查数据格式与冲突，不会改动真实数据）',
  on_conflict: '遇到已存在设备时的处理方式：覆盖更新 或 跳过',
  items: '要批量导入的数据列表（每次 1~200 条）',
  enrollment_mode: '导入后的自动化动作：仅入台账 / 自动识别型号 / 自动加监控',
  auto_create_tags: '标签不存在时是否自动新建（需具备「创建标签」权限）',
  source_updated_at: '来源侧更新时间（ISO-8601 UTC）',
  attempt: '当前执行尝试次数（/retry 原地递增）',
  resource_type: '资源类型（site / rack / tag / asset）',
  status_url: '作业状态查询相对路径',
  items_url: '逐行明细查询相对路径',
  summary: '批处理结果分类统计汇总',
  has_more: '是否存在下一页',
  next_cursor: '下一页游标（has_more=true 时非空）',
  action: '执行动作（create / update / unchanged / skip / conflict / invalid / failed）',
  stage: '阶段过滤（如 monitor:failed、inventory_failed）',
  id: '资源内部 ID',
  public_id: '公开稳定 ID（跨系统对账唯一锚点）',
  version: '乐观锁版本号',
  created_at: '创建时间（ISO-8601 UTC）',
  updated_at: '更新时间（ISO-8601 UTC）',
  started_at: '作业开始执行时间',
  finished_at: '作业结束时间',
  client_id: 'API 客户端 ID',
  name: '名称',
  tenant_id: '租户 ID',
  source_code: '外部来源编码',
  scopes: '已授予权限范围列表',
  allowed_site_ids: '授权站点白名单（空数组表示不限）',
  writable_fields: '可写资产字段白名单',
  rate_limit_rpm: '每分钟请求限流配额',
  max_active_jobs: '并发活跃导入作业上限',
  expires_at: '密钥过期时间（null 表示长期有效）',
  asset: '写入后的完整资产详情对象',
  changes: '变更字段前后对比字典',
  tags: '关联标签列表',
  tag_names: '标签名列表别名',
  snmp_port: 'SNMP 端口（默认 161）',
  snmp_credential_id: '绑定的 SNMP 凭据 ID（永不含明文密码）',
  snmp_credential_name: '按名称绑定 SNMP 凭据（需 credentials:bind 权限）',
  credential_id: '绑定的普通登录凭据 ID',
  admin_credential_id: '绑定的特权登录凭据 ID',
  is_managed: '是否已纳管（系统只读）',
  account_role: '凭据账号角色（normal / admin / snmp / unbound）',
  country: '所在国家或地区',
  state_province: '所在省/直辖市',
  city: '所在城市',
  district: '所在区/县',
  timezone: '时区（默认 Asia/Shanghai）',
  address: '机房详细地址',
  floor: '机柜所在楼层',
  room: '机柜所在机房/房间号',
  row: '机柜列号或批量条目行号（从 1 开始）',
  row_index: '批量条目内部序号（从 0 开始）',
  description: '详细描述说明',
  code: '标准编码（厂商/资产类型/标签/错误码）',
  label: '标签英文显示名',
  label_zh: '标签中文显示名',
  color: '标签展示颜色（Hex 如 #0052D9）',
  source_type: '标签来源类型（manual / system / open_api）',
  is_active: '是否启用',
  platform_code: '标准平台编码（如 huawei_vrp / h3c_comware）',
  name_en: '平台英文名称',
  name_zh: '平台中文名称',
  connection_driver: '底层连接驱动（如 netmiko / snmp）',
  connection_method: '管理连接方式（ssh / telnet / snmp / http）',
  management_port: '管理连接端口（如 SSH 默认 22）',
  device_category: '设备细分类别（如 switch / router / firewall）',
  function: '设备业务用途/职能说明',
  zone: '网络区域/安全域（如 Core / DMZ / Access）',
  vlan: '所属管理 VLAN',
  uplink_switch: '上联交换机名称',
  uplink_port: '上联端口名称',
  purchase_date: '采购日期（YYYY-MM-DD）',
  warranty_expiry: '维保到期日期（YYYY-MM-DD）',
  power_watts: '额定功耗（瓦特 W）',
  resource_public_id: '关联内部资源的公开稳定 ID',
  retryable: '该失败条目是否支持原地重试',
  message: '结果说明或错误详情提示',
  stage_inventory: '资产入库阶段状态（pending / succeeded / failed / skipped）',
  stage_identify: '设备识别阶段状态（pending / succeeded / failed / skipped）',
  stage_monitor: '监控纳管阶段状态（pending / succeeded / failed / skipped）',
  total: '本批次总条目数',
  created: '新建成功条数',
  updated: '更新成功条数',
  unchanged: '无变更跳过条数',
  skipped: '按 on_conflict=skip 跳过条数',
  conflicts: '标识或 U 位冲突条数',
  invalid: '参数校验不通过条数',
  failed: '执行异常失败条数',
  detail: '校验错误详情列表',
  loc: '出错字段路径位置',
  msg: '校验错误原因描述',
  type: '校验错误类型标识',
  input: '触发校验失败的原始输入值',
  ctx: '校验错误附加上下文',
};

const FIELD_SAMPLE_ZH: Record<string, unknown> = {
  id: 'ast-001',
  public_id: '8514612c-89fb-4096-8531-02711fde04f4',
  action: 'create',
  client_id: 'oac_01j8demo',
  name: 'Zabbix 资产同步',
  tenant_id: 'tenant-default',
  source_code: 'zabbix_sync',
  site_id: 'DC-SH-01',
  site_code: 'DC-SH-01',
  site_name: '上海一区机房',
  city: '上海',
  address: '张江高科技园区数据中心',
  rack_code: 'A-01',
  rack_name: '核心机柜 A01',
  hostname: 'sh-dc1-core-sw01',
  management_ip: '198.51.100.10',
  asset_type: 'network_device',
  vendor: 'huawei',
  model: 'CE6865-48S8CQ-EI',
  status: 'active',
  lifecycle_status: 'production',
  code: 'huawei',
  label: 'Core Switch',
  label_zh: '核心交换机',
  category: 'role',
  protocol: 'snmp',
  account_role: 'snmp',
  batch_id: 'imp_20261229_demo01',
  status_url: '/api/v1/import-jobs/imp_20261229_demo01',
  created_at: '2026-12-29T08:00:00Z',
  updated_at: '2026-12-29T08:00:00Z',
};

const ALL_DEBUG_SCOPES = [
  'assets:read', 'assets:write', 'assets:delete', 'master_data:read', 'master_data:write', 'master_data:delete',
  'tags:create', 'credentials:read', 'credentials:bind',
  'identify:trigger', 'monitor:enroll', 'import_jobs:read', 'import_jobs:write',
];

const ALL_DEBUG_WRITABLE_FIELDS = [
  'asset_type', 'asset_tag', 'serial_number', 'vendor', 'model', 'hostname',
  'management_ip', 'business_ip', 'site_id', 'site_name', 'rack_id', 'rack',
  'rack_position', 'u_height', 'device_role', 'platform', 'status',
  'lifecycle_status', 'department', 'notes', 'vlan', 'uplink_switch',
  'uplink_port', 'purchase_date', 'warranty_expiry', 'connection_method',
  'management_port', 'snmp_port', 'device_category', 'function', 'zone',
  'power_watts', 'credential_id', 'admin_credential_id', 'snmp_credential_id',
  'snmp_credential_name', 'tags', 'tag_names',
];

function genIdempotencyKey(rawPath: string): string {
  const slug = rawPath.replace(/[^a-zA-Z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 18) || 'req';
  return `nxk-${slug}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

function resolveSchemaRef(doc: OpenApiDocument | null, schema?: OpenApiSchema, seen = new Set<string>()): OpenApiSchema {
  if (!schema || typeof schema !== 'object') return {};
  if (!schema.$ref) return schema;
  if (seen.has(schema.$ref)) return {};
  seen.add(schema.$ref);
  const prefix = '#/components/schemas/';
  if (schema.$ref.startsWith(prefix) && doc?.components?.schemas) {
    const name = schema.$ref.slice(prefix.length);
    const target = doc.components.schemas[name];
    if (target) return { ...resolveSchemaRef(doc, target, seen), _refName: name };
  }
  return {};
}

function unwrapSchema(doc: OpenApiDocument | null, schema?: OpenApiSchema): OpenApiSchema {
  const base = resolveSchemaRef(doc, schema);
  let nullable = Boolean(base.nullable);
  if (Array.isArray(base.anyOf)) {
    const nonNull: OpenApiSchema[] = [];
    for (const part of base.anyOf) {
      const r = resolveSchemaRef(doc, part);
      if (r.type === 'null') nullable = true;
      else nonNull.push(r);
    }
    if (nonNull.length === 1) return { ...base, ...nonNull[0], _nullable: nullable };
  }
  return { ...base, _nullable: nullable };
}

function formatSchemaType(doc: OpenApiDocument | null, schema?: OpenApiSchema): string {
  if (!schema) return 'object';
  const s = unwrapSchema(doc, schema);
  let t = s.type || s._refName || 'object';
  if (s.type === 'array') t = `${s.items ? formatSchemaType(doc, s.items) : 'object'}[]`;
  else if (s.type === 'object' && s._refName) t = s._refName;
  return s._nullable ? `${t} | null` : t;
}

function buildSampleValue(doc: OpenApiDocument | null, schema?: OpenApiSchema, depth = 0, fieldName?: string): unknown {
  if (depth > 3) return {};
  if (fieldName === 'asset') {
    return {
      hostname: 'sh-dc1-core-sw01',
      management_ip: '198.51.100.10',
      asset_type: 'network_device',
      vendor: 'huawei',
      model: 'CE6865-48S8CQ-EI',
      site_name: '上海一区机房',
      status: 'active',
    };
  }
  if (fieldName && fieldName in FIELD_SAMPLE_ZH) return FIELD_SAMPLE_ZH[fieldName];
  const s = unwrapSchema(doc, schema);
  if (s.default !== undefined) return s.default;
  if (Array.isArray(s.enum) && s.enum.length) return s.enum[0];
  if (s.type === 'boolean') return false;
  if (s.type === 'integer') return s.minimum ?? 1;
  if (s.type === 'number') return 0;
  if (s.type === 'array') return s.items ? [buildSampleValue(doc, s.items, depth + 1)] : [];
  if (s.type === 'object' || s.properties) {
    const props = s.properties || {};
    const keys = Object.keys(props);
    const preferred = ['action', 'batch_id', 'status', 'hostname', 'management_ip', 'site_code', 'site_name', 'rack_code', 'rack_name', 'vendor', 'model', 'code', 'label_zh', 'name', 'protocol', 'items', 'has_more', 'asset'];
    const picked: string[] = [];
    for (const k of preferred) {
      if (k in props && !picked.includes(k)) picked.push(k);
    }
    for (const k of s.required || []) {
      if (k in props && !picked.includes(k) && k !== 'id' && k !== 'public_id') picked.push(k);
    }
    if (!picked.length) {
      for (const k of keys.slice(0, 5)) picked.push(k);
    }
    const obj: Record<string, unknown> = {};
    for (const k of picked.slice(0, 8)) {
      obj[k] = buildSampleValue(doc, props[k], depth + 1, k);
    }
    return obj;
  }
  return '';
}

function getDefaultBody(doc: OpenApiDocument | null, op: ParsedOperation): Record<string, unknown> | null {
  if (!op.bodySchema) return null;
  if (op.rawPath === '/assets' && op.method === 'post') {
    return {
      external_id: 'cmdb-net-1002',
      asset_type: 'network_device',
      hostname: 'sh-dc1-acc-sw02',
      management_ip: '198.51.100.12',
      vendor: 'h3c',
      model: 'S5560X-54C-EI',
      site_name: '上海一区机房',
      status: 'active',
      lifecycle_status: 'production',
    };
  }
  if (op.rawPath === '/assets/upsert') {
    return { external_id: 'cmdb-net-1002', on_conflict: 'update', department: '核心网络组', notes: '已迁入二期核心区' };
  }
  if (op.rawPath === '/assets/{asset_id}' && op.method === 'patch') {
    return { status: 'maintenance', notes: '计划内维护' };
  }
  if (op.rawPath === '/sites/batch-upsert') {
    return {
      dry_run: true,
      on_conflict: 'update',
      items: [{ row: 1, external_id: 'cmdb-site-1002', site_code: 'DC-BJ-01', site_name: '北京一区机房', city: 'Beijing', timezone: 'Asia/Shanghai' }],
    };
  }
  if (op.rawPath === '/racks/batch-upsert') {
    return {
      dry_run: true,
      on_conflict: 'update',
      items: [{ row: 1, external_id: 'cmdb-rack-b01', site_code: 'DC-SH-01', rack_code: 'B-01', rack_name: '接入柜 B01', total_u: 42 }],
    };
  }
  if (op.rawPath === '/tags/batch-upsert') {
    return {
      dry_run: true,
      on_conflict: 'update',
      items: [{ row: 1, category: 'monitor', code: 'zabbix-synced', label: 'Zabbix Synced', label_zh: '已同步至Zabbix', color: '#0052D9' }],
    };
  }
  if (op.rawPath === '/assets/batch-upsert') {
    return {
      dry_run: true,
      on_conflict: 'update',
      enrollment_mode: 'inventory_only',
      auto_create_tags: false,
      items: [{ row: 1, external_id: 'cmdb-net-2001', asset_type: 'network_device', hostname: 'sh-dc1-tor-sw03', management_ip: '198.51.100.21', vendor: 'huawei', model: 'CE6865-48S8CQ-EI', site_code: 'DC-SH-01' }],
    };
  }
  const sample = buildSampleValue(doc, op.bodySchema, 0);
  return sample && typeof sample === 'object' && !Array.isArray(sample) ? (sample as Record<string, unknown>) : {};
}

function pyLit(val: unknown, indent = 0): string {
  const pad = ' '.repeat(indent);
  const inner = `${pad}    `;
  if (val === null || val === undefined) return 'None';
  if (val === true) return 'True';
  if (val === false) return 'False';
  if (typeof val === 'number') return String(val);
  if (typeof val === 'string') return JSON.stringify(val);
  if (Array.isArray(val)) {
    if (!val.length) return '[]';
    return `[\n${val.map((it) => `${inner}${pyLit(it, indent + 4)}`).join(',\n')},\n${pad}]`;
  }
  const obj = val as Record<string, unknown>;
  const keys = Object.keys(obj);
  if (!keys.length) return '{}';
  return `{\n${keys.map((k) => `${inner}${JSON.stringify(k)}: ${pyLit(obj[k], indent + 4)}`).join(',\n')},\n${pad}}`;
}

function parseOperations(doc: OpenApiDocument): ParsedOperation[] {
  const ops: ParsedOperation[] = [];
  const paths = doc.paths || {};
  for (const rawPath of Object.keys(paths)) {
    const methods = paths[rawPath] || {};
    for (const m of Object.keys(methods)) {
      const lower = m.toLowerCase();
      if (!(lower in METHOD_ORDER)) continue;
      const def = methods[m];
      const opKey = `${lower.toUpperCase()} ${rawPath}`;
      const fallback = ZH_ROUTE_META[opKey];
      const rawTag = Array.isArray(def.tags) && def.tags[0];
      const tag = fallback?.tag || (hasCjk(rawTag) ? rawTag! : (rawTag || '其他接口'));
      const summary = fallback?.summary || (hasCjk(def.summary) ? def.summary! : (def.summary || rawPath));
      const bodyRaw = def.requestBody?.content?.['application/json']?.schema;
      let resp2xx: ParsedOperation['resp2xx'] = null;
      for (const code of ['200', '201', '202']) {
        const r = def.responses?.[code];
        if (!resp2xx && r) {
          resp2xx = { code, description: r.description || '成功', schema: r.content?.['application/json']?.schema || null };
        }
      }
      const normalizedParams: OpenApiParameter[] = (Array.isArray(def.parameters) ? def.parameters : []).map((p) => {
        if (p.in === 'header' && REQUIRED_HEADERS_LOWER.has(p.name.toLowerCase())) {
          return {
            ...p,
            required: true,
            schema: { type: 'string' },
            description: p.description || FIELD_DESC_ZH[p.name] || '',
          };
        }
        return {
          ...p,
          description: p.description || FIELD_DESC_ZH[p.name] || '',
        };
      });
      ops.push({
        id: opKey,
        method: lower as ParsedOperation['method'],
        methodUpper: lower.toUpperCase(),
        rawPath,
        fullPath: `${MOUNT_PREFIX}${rawPath}`,
        tag,
        summary,
        description: hasCjk(def.description) ? def.description! : (fallback?.desc || def.description || ''),
        params: normalizedParams,
        bodySchema: bodyRaw ? unwrapSchema(doc, bodyRaw) : null,
        resp2xx,
      });
    }
  }
  ops.sort((a, b) => {
    const ta = TAG_ORDER.indexOf(a.tag);
    const tb = TAG_ORDER.indexOf(b.tag);
    if (ta !== tb) return (ta === -1 ? 99 : ta) - (tb === -1 ? 99 : tb);
    if (a.tag !== b.tag) return a.tag.localeCompare(b.tag, 'zh-CN');
    const oa = ZH_ROUTE_META[a.id]?.order ?? 99;
    const ob = ZH_ROUTE_META[b.id]?.order ?? 99;
    if (oa !== ob) return oa - ob;
    if (a.rawPath !== b.rawPath) return a.rawPath.localeCompare(b.rawPath);
    return (METHOD_ORDER[a.method] ?? 9) - (METHOD_ORDER[b.method] ?? 9);
  });
  return ops;
}

function buildParamsJsonObject(doc: OpenApiDocument | null, op: ParsedOperation, path: Record<string, string>, query: Record<string, string>): Record<string, unknown> {
  const obj: Record<string, unknown> = {};
  for (const p of op.params) {
    if (p.in !== 'path' && p.in !== 'query') continue;
    const raw = p.in === 'path' ? (path[p.name] ?? '') : (query[p.name] ?? '');
    const s = unwrapSchema(doc, p.schema);
    if (raw === '') {
      obj[p.name] = '';
    } else if (s.type === 'integer' && /^-?\d+$/.test(raw)) {
      obj[p.name] = Number.parseInt(raw, 10);
    } else if (s.type === 'boolean' && (raw === 'true' || raw === 'false')) {
      obj[p.name] = raw === 'true';
    } else {
      obj[p.name] = raw;
    }
  }
  return obj;
}

function createInitialInput(doc: OpenApiDocument | null, op: ParsedOperation): OpInputState {
  const path: Record<string, string> = {};
  const query: Record<string, string> = {};
  const header: Record<string, string> = {};
  for (const p of op.params) {
    const s = unwrapSchema(doc, p.schema);
    const defVal = s.default !== undefined ? String(s.default) : '';
    if (p.in === 'path') path[p.name] = defVal;
    else if (p.in === 'query') query[p.name] = defVal;
    else if (p.in === 'header' && p.name.toLowerCase() !== 'authorization') {
      header[p.name] = p.name.toLowerCase() === 'idempotency-key' ? genIdempotencyKey(op.rawPath) : defVal;
    }
  }
  const sample = getDefaultBody(doc, op);
  const bodyFields: Record<string, string> = {};
  if (sample) {
    for (const [k, v] of Object.entries(sample)) {
      if (v === null || v === undefined) bodyFields[k] = v === null ? 'null' : '';
      else if (typeof v === 'object') bodyFields[k] = JSON.stringify(v, null, 2);
      else bodyFields[k] = String(v);
    }
  }
  const paramsJsonObj = buildParamsJsonObject(doc, op, path, query);
  return {
    path,
    query,
    header,
    bodyText: sample ? JSON.stringify(sample, null, 2) : '',
    bodyFields,
    bodyError: null,
    paramsJsonText: JSON.stringify(paramsJsonObj, null, 2),
    paramsJsonError: null,
  };
}

function buildUrl(op: ParsedOperation, vals: OpInputState): string {
  let path = op.fullPath;
  for (const [k, v] of Object.entries(vals.path)) {
    const clean = v.trim();
    path = path.replace(`{${k}}`, clean ? encodeURIComponent(clean) : `{${k}}`);
  }
  const qs = new URLSearchParams();
  for (const [k, v] of Object.entries(vals.query)) {
    if (v.trim() !== '') qs.set(k, v.trim());
  }
  const qStr = qs.toString();
  return qStr ? `${path}?${qStr}` : path;
}

function parseBody(doc: OpenApiDocument | null, op: ParsedOperation, vals: OpInputState, mode: 'form' | 'json'): { hasBody: boolean; value: Record<string, unknown> | null; error: string | null } {
  if (!op.bodySchema) return { hasBody: false, value: null, error: null };
  if (mode === 'json' || !op.bodySchema.properties || !Object.keys(op.bodySchema.properties).length) {
    const raw = vals.bodyText.trim();
    if (!raw) return { hasBody: true, value: {}, error: null };
    try {
      return { hasBody: true, value: JSON.parse(raw) as Record<string, unknown>, error: null };
    } catch (err) {
      return { hasBody: true, value: null, error: `JSON 格式错误：${err instanceof Error ? err.message : String(err)}` };
    }
  }
  const out: Record<string, unknown> = {};
  for (const [k, rawSchema] of Object.entries(op.bodySchema.properties)) {
    const rawVal = vals.bodyFields[k];
    if (rawVal === undefined || rawVal === '') continue;
    const ps = unwrapSchema(doc, rawSchema);
    if (ps.type === 'boolean') {
      if (rawVal === 'true') out[k] = true;
      else if (rawVal === 'false') out[k] = false;
    } else if (ps.type === 'integer') {
      const n = Number.parseInt(rawVal, 10);
      if (Number.isNaN(n)) return { hasBody: true, value: null, error: `字段 ${k} 必须为整数` };
      out[k] = n;
    } else if (ps.type === 'number') {
      const f = Number.parseFloat(rawVal);
      if (Number.isNaN(f)) return { hasBody: true, value: null, error: `字段 ${k} 必须为数字` };
      out[k] = f;
    } else if (ps.type === 'array' || ps.type === 'object') {
      try {
        out[k] = JSON.parse(rawVal);
      } catch (err) {
        return { hasBody: true, value: null, error: `字段 ${k} JSON 格式错误：${err instanceof Error ? err.message : String(err)}` };
      }
    } else {
      out[k] = rawVal === 'null' && ps._nullable ? null : rawVal;
    }
  }
  return { hasBody: true, value: out, error: null };
}

function generatePythonSnippet(doc: OpenApiDocument | null, op: ParsedOperation, vals: OpInputState, mode: 'form' | 'json', hasKey: boolean): string {
  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'https://198.51.100.10';
  const apiKeyDisplay = hasKey ? 'nxk_live_***REDACTED***' : 'nxk_live_example_token';
  const parsed = parseBody(doc, op, vals, mode);
  const bodyVal = !parsed.error && parsed.value ? parsed.value : {};
  const pathVal = (name: string, fallback: string) => vals.path[name]?.trim() || fallback;
  const headerVal = (name: string) => vals.header[name]?.trim() || '';

  const queryKwargs: string[] = [];
  for (const [k, v] of Object.entries(vals.query)) {
    const clean = v.trim();
    if (!clean) continue;
    const pDef = op.params.find((p) => p.name === k);
    const ps = unwrapSchema(doc, pDef?.schema);
    if (ps.type === 'boolean') queryKwargs.push(`${k}=${clean === 'true' ? 'True' : 'False'}`);
    else if (ps.type === 'integer' && /^\d+$/.test(clean)) queryKwargs.push(`${k}=${clean}`);
    else queryKwargs.push(`${k}=${JSON.stringify(clean)}`);
  }

  const lines = [
    'import json',
    'from nexora_sdk import NexoraOpenClient',
    '',
    'client = NexoraOpenClient(',
    `    base_url=${JSON.stringify(origin)},`,
    `    api_key=${JSON.stringify(apiKeyDisplay)},`,
    ')',
    '',
  ];

  const rp = op.rawPath;
  if (rp === '/me') lines.push('result = client.me()');
  else if (rp === '/sites' && op.method === 'get') lines.push(`result = client.list_sites(${queryKwargs.join(', ')})`);
  else if (rp === '/racks' && op.method === 'get') lines.push(`result = client.list_racks(${queryKwargs.join(', ')})`);
  else if (rp === '/tags' && op.method === 'get') lines.push(`result = client.list_tags(${queryKwargs.join(', ')})`);
  else if (rp === '/vendors') lines.push('result = client.list_vendors()');
  else if (rp === '/platforms') lines.push('result = client.list_platforms()');
  else if (rp === '/asset-types') lines.push('result = client.list_asset_types()');
  else if (rp === '/credentials') lines.push(`result = client.list_credentials(${queryKwargs.join(', ')})`);
  else if (rp === '/assets' && op.method === 'get') lines.push(`result = client.list_assets(${queryKwargs.join(', ')})`);
  else if (rp === '/assets/{asset_id}' && op.method === 'get') {
    lines.push(`asset, etag = client.get_asset_with_etag(${JSON.stringify(pathVal('asset_id', 'sh-dc1-core-sw01'))})`);
    lines.push('print("ETag:", etag)');
    lines.push('result = asset');
  } else if (rp === '/assets' && op.method === 'post') {
    lines.push('result = client.create_asset(');
    lines.push(`    ${pyLit(bodyVal, 4)},`);
    lines.push(`    idempotency_key=${JSON.stringify(headerVal('Idempotency-Key') || 'create-asset-001')},`);
    lines.push(')');
  } else if (rp === '/assets/upsert') {
    lines.push('result = client.upsert_asset(');
    lines.push(`    ${pyLit(bodyVal, 4)},`);
    lines.push(`    idempotency_key=${JSON.stringify(headerVal('Idempotency-Key') || 'upsert-asset-001')},`);
    lines.push(')');
  } else if (rp === '/assets/{asset_id}' && op.method === 'patch') {
    lines.push('result = client.patch_asset(');
    lines.push(`    ${JSON.stringify(pathVal('asset_id', 'sh-dc1-core-sw01'))},`);
    lines.push(`    ${pyLit(bodyVal, 4)},`);
    lines.push(`    if_match=${JSON.stringify(headerVal('If-Match') || '"v3-9f86d081884c7d659a2feaa0"')},`);
    if (vals.query.auto_create_tags === 'true') lines.push('    auto_create_tags=True,');
    lines.push(')');
  } else if (rp.endsWith('/batch-upsert')) {
    const fnMap: Record<string, string> = {
      '/sites/batch-upsert': 'batch_upsert_sites',
      '/racks/batch-upsert': 'batch_upsert_racks',
      '/tags/batch-upsert': 'batch_upsert_tags',
      '/assets/batch-upsert': 'batch_upsert_assets',
    };
    const items = Array.isArray(bodyVal.items) ? bodyVal.items : [];
    lines.push(`result = client.${fnMap[rp] || 'batch_upsert_assets'}(`);
    lines.push(`    ${pyLit(items, 4)},`);
    lines.push(`    dry_run=${bodyVal.dry_run ? 'True' : 'False'},`);
    lines.push(`    on_conflict=${JSON.stringify(bodyVal.on_conflict || 'update')},`);
    if (rp === '/assets/batch-upsert') {
      lines.push(`    enrollment_mode=${JSON.stringify(bodyVal.enrollment_mode || 'inventory_only')},`);
      lines.push(`    auto_create_tags=${bodyVal.auto_create_tags ? 'True' : 'False'},`);
    }
    lines.push(`    idempotency_key=${JSON.stringify(headerVal('Idempotency-Key') || 'batch-upsert-001')},`);
    lines.push(')');
  } else if (rp === '/import-jobs/{batch_id}') {
    lines.push(`result = client.get_import_job(${JSON.stringify(pathVal('batch_id', 'imp_20261229_demo01'))})`);
  } else if (rp === '/import-jobs/{batch_id}/items') {
    const args = [JSON.stringify(pathVal('batch_id', 'imp_20261229_demo01')), ...queryKwargs];
    lines.push(`result = client.list_import_job_items(${args.join(', ')})`);
  } else if (rp === '/assets/{asset_id}' && op.method === 'delete') {
    const hardArg = vals.query.hard === 'true' ? ', hard=True' : '';
    lines.push(`result = client.delete_asset(${JSON.stringify(pathVal('asset_id', 'sh-dc1-core-sw01'))}${hardArg})`);
  } else if (rp === '/sites/{site_id}' && op.method === 'delete') {
    lines.push(`result = client.delete_site(${JSON.stringify(pathVal('site_id', 'DC-SH-01'))})`);
  } else if (rp === '/racks/{rack_id}' && op.method === 'delete') {
    lines.push(`result = client.delete_rack(${JSON.stringify(pathVal('rack_id', 'A-01'))})`);
  } else if (rp === '/tags/{tag_id}' && op.method === 'delete') {
    lines.push(`result = client.delete_tag(${JSON.stringify(pathVal('tag_id', 'core_sw'))})`);
  } else if (rp === '/import-jobs/{batch_id}/retry') {
    lines.push(`result = client.retry_import_job(${JSON.stringify(pathVal('batch_id', 'imp_20261229_demo01'))})`);
  } else {
    lines.push(`result = client.request(${JSON.stringify(op.methodUpper)}, ${JSON.stringify(buildUrl(op, vals))}).data`);
  }

  lines.push('print(json.dumps(result, ensure_ascii=False, indent=2))');
  return lines.join('\n');
}

function generatePythonHttpSnippet(doc: OpenApiDocument | null, op: ParsedOperation, vals: OpInputState, mode: 'form' | 'json', hasKey: boolean): string {
  const origin = typeof window !== 'undefined' && window.location?.origin ? window.location.origin : 'https://198.51.100.10';
  const apiKeyDisplay = hasKey ? 'nxk_live_***REDACTED***' : 'nxk_live_你的密钥';
  const parsed = parseBody(doc, op, vals, mode);
  const bodyVal = !parsed.error && parsed.value ? parsed.value : null;
  const fullUrl = `${origin}${buildUrl(op, vals)}`;
  const hdrs: Record<string, string> = {
    Authorization: `Bearer ${apiKeyDisplay}`,
    Accept: 'application/json',
  };
  for (const [k, v] of Object.entries(vals.header)) {
    if (v.trim()) hdrs[k] = v.trim();
  }
  const lines = [
    'import json',
    'import requests',
    '',
    `url = ${JSON.stringify(fullUrl)}`,
    `headers = ${pyLit(hdrs, 0)}`,
  ];
  if (parsed.hasBody && bodyVal && op.methodUpper !== 'GET' && op.methodUpper !== 'HEAD') {
    lines.push(`payload = ${pyLit(bodyVal, 0)}`);
    lines.push('');
    lines.push(`resp = requests.request(${JSON.stringify(op.methodUpper)}, url, headers=headers, json=payload, timeout=15)`);
  } else {
    lines.push('');
    lines.push(`resp = requests.request(${JSON.stringify(op.methodUpper)}, url, headers=headers, timeout=15)`);
  }
  lines.push('resp.raise_for_status()');
  lines.push('print(json.dumps(resp.json(), ensure_ascii=False, indent=2))');
  return lines.join('\n');
}

const INPUT_CLS = 'w-full rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 py-1.5 text-[13px] text-[#1D2129] outline-none transition placeholder:text-[#86909C] focus:border-[#0052D9]';

const ENUM_LABEL_ZH: Record<string, string> = {
  inventory_only: '仅录入资产台账 (inventory_only)',
  identify: '录入并自动识别设备 (identify)',
  monitor: '录入、识别并加入监控 (monitor)',
  update: '覆盖更新已有记录 (update)',
  skip: '跳过已存在记录 (skip)',
  network_device: '网络设备 (network_device)',
  server: '服务器 (server)',
  storage: '存储设备 (storage)',
  security: '安全设备 (security)',
  power: '电源 / UPS (power)',
  optical: '光传输 / ODF (optical)',
  other: '其他设备 (other)',
  active: '在用 (active)',
  inactive: '停用 (inactive)',
  maintenance: '维护中 (maintenance)',
  decommissioned: '已下线 (decommissioned)',
  planned: '规划中 (planned)',
  staging: '待上线 (staging)',
  production: '生产运行 (production)',
  retired: '已退役 (retired)',
  create: '新建 (create)',
  unchanged: '无变更 (unchanged)',
  conflict: '冲突 (conflict)',
  invalid: '校验失败 (invalid)',
  failed: '执行失败 (failed)',
};

const FIELD_ENUM_OPTIONS: Record<string, Array<{ value: string; label: string }>> = {
  asset_type: [
    { value: 'network_device', label: '网络设备 (network_device)' },
    { value: 'server', label: '服务器 (server)' },
    { value: 'storage', label: '存储设备 (storage)' },
    { value: 'security', label: '安全设备 (security)' },
    { value: 'power', label: '电源 / UPS (power)' },
    { value: 'optical', label: '光传输 / ODF (optical)' },
    { value: 'other', label: '其他设备 (other)' },
  ],
  status: [
    { value: 'active', label: '在用 (active)' },
    { value: 'inactive', label: '停用 (inactive)' },
    { value: 'maintenance', label: '维护中 (maintenance)' },
    { value: 'decommissioned', label: '已下线 (decommissioned)' },
    { value: 'planned', label: '规划中 (planned)' },
  ],
  lifecycle_status: [
    { value: 'staging', label: '待上线 (staging)' },
    { value: 'production', label: '生产运行 (production)' },
    { value: 'maintenance', label: '维护中 (maintenance)' },
    { value: 'decommissioned', label: '已下线 (decommissioned)' },
    { value: 'retired', label: '已退役 (retired)' },
    { value: 'planned', label: '规划中 (planned)' },
  ],
  vendor: [
    { value: 'huawei', label: '华为 (huawei)' },
    { value: 'h3c', label: '华三 (h3c)' },
    { value: 'cisco', label: '思科 (cisco)' },
    { value: 'ruijie', label: '锐捷 (ruijie)' },
    { value: 'juniper', label: 'Juniper (juniper)' },
    { value: 'arista', label: 'Arista (arista)' },
    { value: 'fortinet', label: '飞塔 (fortinet)' },
    { value: 'paloalto', label: 'Palo Alto (paloalto)' },
    { value: 'hillstone', label: '山石网科 (hillstone)' },
    { value: 'sangfor', label: '深信服 (sangfor)' },
    { value: 'dell', label: '戴尔 (dell)' },
    { value: 'hpe', label: '惠普 (hpe)' },
    { value: 'lenovo', label: '联想 (lenovo)' },
    { value: 'inspur', label: '浪潮 (inspur)' },
    { value: 'generic', label: '通用 (generic)' },
  ],
  protocol: [
    { value: 'snmp', label: 'SNMP (snmp)' },
    { value: 'ssh', label: 'SSH (ssh)' },
  ],
  connection_method: [
    { value: 'ssh', label: 'SSH (ssh)' },
    { value: 'snmp', label: 'SNMP (snmp)' },
    { value: 'telnet', label: 'Telnet (telnet)' },
    { value: 'http', label: 'HTTP / HTTPS (http)' },
  ],
  action: [
    { value: 'create', label: '新建 (create)' },
    { value: 'update', label: '更新 (update)' },
    { value: 'unchanged', label: '无变更 (unchanged)' },
    { value: 'skip', label: '跳过 (skip)' },
    { value: 'conflict', label: '冲突 (conflict)' },
    { value: 'invalid', label: '校验失败 (invalid)' },
    { value: 'failed', label: '执行失败 (failed)' },
  ],
  on_conflict: [
    { value: 'update', label: '覆盖更新已有设备 (update)' },
    { value: 'skip', label: '跳过不修改已有设备 (skip)' },
  ],
  enrollment_mode: [
    { value: 'inventory_only', label: '仅录入资产台账 (inventory_only)' },
    { value: 'identify', label: '录入并自动识别设备 (identify)' },
    { value: 'monitor', label: '录入、识别并加入监控 (monitor)' },
  ],
};

const FIELD_LABEL_ZH: Record<string, string> = {
  'Idempotency-Key': '防重复提交编号',
  'If-Match': '防并发覆盖校验',
  limit: '每页条数',
  offset: '偏移量',
  cursor: '分页游标',
  filter: '条件过滤',
  fields: '返回字段',
  site_id: '站点名称',
  site_name: '站点名称',
  site_code: '站点编码',
  rack_id: '机柜名称',
  rack: '机柜名称',
  rack_code: '机柜编码',
  rack_name: '机柜名称',
  rack_position: '起始 U 位',
  u_height: '占用 U 高',
  total_u: '机柜总 U 数',
  external_id: '外部系统 ID',
  updated_after: '更新时间',
  asset_id: '设备（主机名 / 管理 IP）',
  asset_type: '资产类型',
  asset_tag: '资产标签号',
  serial_number: '序列号 (SN)',
  hostname: '主机名',
  management_ip: '管理 IP',
  business_ip: '业务 IP',
  vendor: '厂商',
  model: '设备型号',
  platform: '平台类型',
  device_role: '设备角色',
  status: '运行状态',
  lifecycle_status: '生命周期',
  department: '归属部门',
  notes: '备注',
  category: '标签分类',
  tag_id: '标签编码',
  protocol: '凭据协议',
  hard: '彻底删除',
  dry_run: '仅演练校验',
  on_conflict: '冲突处理方式',
  items: '批量数据列表',
  enrollment_mode: '导入后纳管动作',
  auto_create_tags: '自动创建标签',
  batch_id: '导入任务号',
  action: '执行动作',
  stage: '执行阶段',
  connection_method: '管理连接方式',
  management_port: '管理端口',
  snmp_port: 'SNMP 端口',
  device_category: '设备细分类别',
  function: '业务用途',
  zone: '安全域 / 网络区域',
  vlan: '管理 VLAN',
  uplink_switch: '上联交换机',
  uplink_port: '上联端口',
  purchase_date: '采购日期',
  warranty_expiry: '维保到期日',
  power_watts: '额定功耗 (W)',
  credential_id: '登录凭据',
  admin_credential_id: '特权凭据',
  snmp_credential_id: 'SNMP 凭据',
  snmp_credential_name: 'SNMP 凭据名称',
  tags: '关联标签',
  tag_names: '标签名称列表',
  source_updated_at: '来源侧更新时间',
  id: '记录编号',
  public_id: '公开稳定编号',
  version: '版本号',
  created_at: '创建时间',
  updated_at: '更新时间',
  started_at: '开始时间',
  finished_at: '结束时间',
  client_id: '客户端编号',
  name: '名称',
  tenant_id: '租户标识',
  source_code: '来源代号',
  scopes: '已授予权限',
  allowed_site_ids: '限定访问站点',
  writable_fields: '允许修改字段',
  rate_limit_rpm: '每分钟限流',
  max_active_jobs: '并发任务上限',
  expires_at: '过期时间',
  asset: '资产详情',
  changes: '变更对比',
  has_more: '是否有下一页',
  next_cursor: '下一页游标',
  attempt: '执行次数',
  resource_type: '资源类型',
  status_url: '进度查询路径',
  items_url: '明细查询路径',
  summary: '结果统计汇总',
  is_managed: '是否已纳管',
};

const SchemaTable: React.FC<{ doc: OpenApiDocument | null; schema: OpenApiSchema; title: string }> = ({ doc, schema, title }) => {
  const s = unwrapSchema(doc, schema);
  if (s.type === 'array' && s.items) return <SchemaTable doc={doc} schema={s.items} title={`${title}[]`} />;
  const props = s.properties || {};
  const keys = Object.keys(props);
  if (!keys.length) return null;
  const req = new Set(s.required || []);
  return (
    <div className="space-y-1.5">
      <div className="text-[11px] font-semibold text-slate-700">{title}</div>
      <div className="overflow-x-auto rounded-lg border border-[#E5E7EB]">
        <table className="w-full text-left text-[11px]">
          <thead className="bg-[#F5F7FA] text-slate-500">
            <tr>
              <th className="px-2.5 py-1.5 font-medium">字段名</th>
              <th className="px-2.5 py-1.5 font-medium">类型</th>
              <th className="px-2.5 py-1.5 font-medium">必选</th>
              <th className="px-2.5 py-1.5 font-medium">说明</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#E5E7EB] bg-white">
            {keys.map((k) => (
              <tr key={k}>
                <td className="px-2.5 py-1.5 text-slate-800">
                  {FIELD_LABEL_ZH[k] && <span className="mr-1.5 font-medium">{FIELD_LABEL_ZH[k]}</span>}
                  <code className="font-mono text-[10px] text-slate-500">{k}</code>
                </td>
                <td className="px-2.5 py-1.5 font-mono text-slate-500">{formatSchemaType(doc, props[k])}</td>
                <td className="px-2.5 py-1.5 whitespace-nowrap">
                  {req.has(k) ? <span className="font-semibold text-rose-600">必填 *</span> : <span className="text-slate-400">可选</span>}
                </td>
                <td className="px-2.5 py-1.5 text-slate-500">{hasCjk(props[k].description) ? props[k].description : (FIELD_DESC_ZH[k] || props[k].description || '-')}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
};

export const ApiExplorerTab: React.FC<ApiExplorerTabProps> = ({
  injectedApiKey,
  injectedKeyVersion = 0,
  showToast,
}) => {
  const [doc, setDoc] = useState<OpenApiDocument | null>(null);
  const [ops, setOps] = useState<ParsedOperation[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [search, setSearch] = useState('');
  const [showPath, setShowPath] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [favoriteIds, setFavoriteIds] = useState<string[]>(() => {
    try {
      const raw = typeof window !== 'undefined' ? window.localStorage.getItem('nexora_open_api_explorer_favorites_v1') : null;
      const parsed = raw ? JSON.parse(raw) : [];
      return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === 'string') : [];
    } catch {
      return [];
    }
  });
  const [favoritesCollapsed, setFavoritesCollapsed] = useState(false);
  const [collapsedTags, setCollapsedTags] = useState<Record<string, boolean>>({
    '基础与主数据': true,
    '资产管理': true,
    '批量导入任务': true,
  });
  const [activeOpId, setActiveOpId] = useState<string | null>(null);

  const toggleFavorite = useCallback((op: ParsedOperation, e?: React.MouseEvent) => {
    e?.stopPropagation();
    setFavoriteIds((prev) => {
      const exists = prev.includes(op.id);
      const next = exists ? prev.filter((id) => id !== op.id) : [op.id, ...prev];
      try {
        window.localStorage.setItem('nexora_open_api_explorer_favorites_v1', JSON.stringify(next));
      } catch {
        // ignore storage quota / privacy mode errors
      }
      showToast?.(exists ? `已取消收藏「${op.summary}」` : `已收藏「${op.summary}」`, 'info');
      return next;
    });
  }, [showToast]);

  const [apiKey, setApiKey] = useState(injectedApiKey || '');
  const [showKey, setShowKey] = useState(false);
  const [moreOptionsOpen, setMoreOptionsOpen] = useState(Boolean(injectedApiKey));
  const [issuingTempKey, setIssuingTempKey] = useState(false);
  const [usingTempKey, setUsingTempKey] = useState(false);

  const [paramMode, setParamMode] = useState<'form' | 'json'>('form');
  const [rightTab, setRightTab] = useState<'invoke' | 'python' | 'doc'>('invoke');
  const [codeAccessMode, setCodeAccessMode] = useState<'sdk' | 'http'>('sdk');
  const [inputsByOp, setInputsByOp] = useState<Record<string, OpInputState>>({});
  const [responsesByOp, setResponsesByOp] = useState<Record<string, InvokeResponse>>({});
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [sending, setSending] = useState(false);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [pickerOptions, setPickerOptions] = useState<Record<string, Array<{ value: string; title: string; subtitle: string }>>>({});
  const [pickerOpenField, setPickerOpenField] = useState<string | null>(null);
  const [pickerQuery, setPickerQuery] = useState('');
  const [pickerLoading, setPickerLoading] = useState<string | null>(null);

  useEffect(() => {
    if (injectedKeyVersion > 0 && injectedApiKey) {
      setApiKey(injectedApiKey);
      setMoreOptionsOpen(true);
    }
  }, [injectedApiKey, injectedKeyVersion]);

  const loadSchema = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const resp = await fetch(OPENAPI_URL, { headers: { Accept: 'application/json' } });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = (await resp.json()) as OpenApiDocument;
      const parsed = parseOperations(json);
      setDoc(json);
      setOps(parsed);
      setActiveOpId((prev) => (prev && parsed.some((o) => o.id === prev) ? prev : parsed[0]?.id || null));
    } catch (err) {
      setLoadError(err instanceof Error ? err.message : '无法加载 OpenAPI 规范');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadSchema();
  }, [loadSchema]);

  const activeOp = useMemo(
    () => ops.find((o) => o.id === activeOpId) || ops[0] || null,
    [ops, activeOpId],
  );

  const activeInput = useMemo<OpInputState | null>(() => {
    if (!activeOp) return null;
    return inputsByOp[activeOp.id] || createInitialInput(doc, activeOp);
  }, [activeOp, doc, inputsByOp]);

  const updateActiveInput = useCallback(
    (updater: (prev: OpInputState) => OpInputState) => {
      if (!activeOp) return;
      setInputsByOp((prev) => {
        const cur = prev[activeOp.id] || createInitialInput(doc, activeOp);
        return { ...prev, [activeOp.id]: updater(cur) };
      });
    },
    [activeOp, doc],
  );

  const groups = useMemo(() => {
    const tokens = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const map = new Map<string, ParsedOperation[]>();
    for (const op of ops) {
      if (tokens.length > 0) {
        const haystack = `${op.summary} ${op.description} ${op.rawPath} ${op.fullPath} ${op.method} ${op.tag}`.toLowerCase();
        if (!tokens.every((t) => haystack.includes(t))) continue;
      }
      const list = map.get(op.tag) || [];
      list.push(op);
      map.set(op.tag, list);
    }
    return Array.from(map.entries()).map(([tag, items]) => ({ tag, items }));
  }, [ops, search]);

  const favoriteOps = useMemo(() => {
    if (!favoriteIds.length) return [];
    const tokens = search.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const byId = new Map(ops.map((o) => [o.id, o]));
    return favoriteIds
      .map((id) => byId.get(id))
      .filter((op): op is ParsedOperation => {
        if (!op) return false;
        if (!tokens.length) return true;
        const haystack = `${op.summary} ${op.description} ${op.rawPath} ${op.fullPath} ${op.method} ${op.tag}`.toLowerCase();
        return tokens.every((t) => haystack.includes(t));
      });
  }, [favoriteIds, ops, search]);

  const allGroupsCollapsed = useMemo(
    () => groups.length > 0 && groups.every(({ tag }) => Boolean(collapsedTags[tag])),
    [groups, collapsedTags],
  );

  const toggleAllGroups = useCallback(() => {
    const nextCollapsed = !allGroupsCollapsed;
    setCollapsedTags((prev) => {
      const next = { ...prev };
      for (const { tag } of groups) next[tag] = nextCollapsed;
      return next;
    });
  }, [allGroupsCollapsed, groups]);

  const pythonCode = useMemo(() => {
    if (!activeOp || !activeInput) return '';
    return codeAccessMode === 'sdk'
      ? generatePythonSnippet(doc, activeOp, activeInput, paramMode, Boolean(apiKey.trim()))
      : generatePythonHttpSnippet(doc, activeOp, activeInput, paramMode, Boolean(apiKey.trim()));
  }, [doc, activeOp, activeInput, paramMode, apiKey, codeAccessMode]);

  const requestPreview = useMemo(() => {
    if (!activeOp || !activeInput) return null;
    const headers: Record<string, string> = {
      Accept: 'application/json',
      Authorization: apiKey.trim() ? 'Bearer nxk_live_***REDACTED***' : 'Bearer <请填写 API Key>',
    };
    for (const [k, v] of Object.entries(activeInput.header)) {
      if (v.trim()) headers[k] = v.trim();
    }
    const parsed = parseBody(doc, activeOp, activeInput, paramMode);
    if (parsed.hasBody && activeOp.methodUpper !== 'GET' && activeOp.methodUpper !== 'HEAD') {
      headers['Content-Type'] = 'application/json; charset=utf-8';
    }
    return {
      url: buildUrl(activeOp, activeInput),
      headers,
      bodyText: parsed.hasBody && !parsed.error ? JSON.stringify(parsed.value, null, 2) : parsed.error || null,
    };
  }, [doc, activeOp, activeInput, paramMode, apiKey]);

  const handleCopy = useCallback(
    async (text: string, id: string) => {
      try {
        await navigator.clipboard?.writeText(text);
        setCopiedId(id);
        setTimeout(() => setCopiedId((prev) => (prev === id ? null : prev)), 1500);
        showToast?.('已复制到剪贴板', 'success');
      } catch {
        showToast?.('复制失败，请手动选中复制', 'error');
      }
    },
    [showToast],
  );

  const handleSwitchMode = (nextMode: 'form' | 'json') => {
    if (!activeOp || !activeInput || nextMode === paramMode) return;
    if (nextMode === 'json') {
      const nextParamsJson = JSON.stringify(buildParamsJsonObject(doc, activeOp, activeInput.path, activeInput.query), null, 2);
      const parsed = parseBody(doc, activeOp, activeInput, 'form');
      updateActiveInput((prev) => ({
        ...prev,
        paramsJsonText: nextParamsJson,
        paramsJsonError: null,
        bodyText: !parsed.error && parsed.hasBody ? JSON.stringify(parsed.value, null, 2) : prev.bodyText,
        bodyError: null,
      }));
    } else {
      // Sync params JSON back into path/query
      if (!activeOp.bodySchema && activeInput.paramsJsonText.trim()) {
        try {
          const obj = JSON.parse(activeInput.paramsJsonText) as Record<string, unknown>;
          if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
            const nextPath = { ...activeInput.path };
            const nextQuery = { ...activeInput.query };
            for (const p of activeOp.params) {
              if (p.in === 'path' && p.name in obj) nextPath[p.name] = obj[p.name] == null ? '' : String(obj[p.name]);
              if (p.in === 'query' && p.name in obj) nextQuery[p.name] = obj[p.name] == null ? '' : String(obj[p.name]);
            }
            updateActiveInput((prev) => ({ ...prev, path: nextPath, query: nextQuery, paramsJsonError: null }));
          }
        } catch {
          // Keep current form values when JSON is temporarily invalid
        }
      }
      if (activeOp.bodySchema?.properties && activeInput.bodyText.trim()) {
        try {
          const obj = JSON.parse(activeInput.bodyText) as Record<string, unknown>;
          if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
            const nextFields: Record<string, string> = {};
            for (const [k, v] of Object.entries(obj)) {
              if (v === null) nextFields[k] = 'null';
              else if (typeof v === 'object') nextFields[k] = JSON.stringify(v, null, 2);
              else nextFields[k] = String(v);
            }
            updateActiveInput((prev) => ({ ...prev, bodyFields: nextFields, bodyError: null }));
          }
        } catch {
          // Keep current form fields when JSON is temporarily invalid
        }
      }
    }
    setParamMode(nextMode);
  };

  const handleApplyRecommendedParams = () => {
    if (!activeOp) return;
    const init = createInitialInput(doc, activeOp);
    if (!activeOp.bodySchema) {
      if ('limit' in init.query) init.query.limit = '20';
      if ('filter' in init.query) {
        init.query.filter = activeOp.rawPath === '/assets' ? 'status:active' : '';
      }
      init.paramsJsonText = JSON.stringify(buildParamsJsonObject(doc, activeOp, init.path, init.query), null, 2);
    }
    setInputsByOp((prev) => ({ ...prev, [activeOp.id]: init }));
    showToast?.('已填入推荐调试参数', 'info');
  };

  const issueTempDebugKey = useCallback(async (): Promise<string | null> => {
    setIssuingTempKey(true);
    try {
      const expiresAt = new Date(Date.now() + 60 * 60 * 1000).toISOString().replace(/\.\d{3}Z$/, 'Z');
      const result = await createOpenApiClient({
        name: `API Explorer 临时密钥 (${new Date().toLocaleTimeString('zh-CN', { hour12: false })})`,
        source_code: 'api_explorer_debug',
        scopes: ALL_DEBUG_SCOPES,
        writable_fields: ALL_DEBUG_WRITABLE_FIELDS,
        rate_limit_rpm: 300,
        max_active_jobs: 5,
        expires_at: expiresAt,
      });
      setApiKey(result.api_key);
      setUsingTempKey(true);
      showToast?.('已通过当前管理员账号自动签发 1 小时临时调试密钥', 'success');
      return result.api_key;
    } catch (err) {
      showToast?.(err instanceof Error ? err.message : '自动签发临时调试密钥失败', 'error');
      return null;
    } finally {
      setIssuingTempKey(false);
    }
  }, [showToast]);

  const handleSend = async (switchToInvoke = true) => {
    if (!activeOp || !activeInput || sending) return;
    for (const p of activeOp.params) {
      if (p.in === 'path' && !activeInput.path[p.name]?.trim()) {
        setResponsesByOp((prev) => ({
          ...prev,
          [activeOp.id]: { error: `请先填写路径参数：${p.name}`, elapsedMs: 0, url: buildUrl(activeOp, activeInput), time: new Date().toLocaleTimeString('zh-CN', { hour12: false }) },
        }));
        if (switchToInvoke) setRightTab('invoke');
        return;
      }
    }

    const parsedBody = parseBody(doc, activeOp, activeInput, paramMode);
    if (parsedBody.error) {
      updateActiveInput((prev) => ({ ...prev, bodyError: parsedBody.error }));
      setResponsesByOp((prev) => ({
        ...prev,
        [activeOp.id]: { error: parsedBody.error || '请求体格式错误', elapsedMs: 0, url: buildUrl(activeOp, activeInput), time: new Date().toLocaleTimeString('zh-CN', { hour12: false }) },
      }));
      if (switchToInvoke) setRightTab('invoke');
      return;
    }
    updateActiveInput((prev) => ({ ...prev, bodyError: null }));

    let effectiveKey = apiKey.trim();
    if (!effectiveKey) {
      const issued = await issueTempDebugKey();
      if (issued) effectiveKey = issued;
    }

    const url = buildUrl(activeOp, activeInput);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (effectiveKey) headers.Authorization = `Bearer ${effectiveKey}`;
    for (const [k, v] of Object.entries(activeInput.header)) {
      if (v.trim()) headers[k] = v.trim();
    }
    // Auto-fetch fresh strong ETag for PATCH /assets/{asset_id} when If-Match is blank
    if (activeOp.rawPath === '/assets/{asset_id}' && activeOp.method === 'patch' && !headers['If-Match']) {
      const targetRef = activeInput.path.asset_id?.trim();
      if (targetRef && effectiveKey) {
        try {
          const preResp = await fetch(`${MOUNT_PREFIX}/assets/${encodeURIComponent(targetRef)}`, {
            headers: { Accept: 'application/json', Authorization: `Bearer ${effectiveKey}` },
          });
          const preEtag = preResp.headers.get('etag');
          if (preResp.ok && preEtag) {
            headers['If-Match'] = preEtag;
            updateActiveInput((prev) => ({ ...prev, header: { ...prev.header, 'If-Match': preEtag } }));
          }
        } catch {
          // Proceed and let PATCH surface the exact error
        }
      }
    }
    const init: RequestInit = { method: activeOp.methodUpper, headers };
    if (parsedBody.hasBody && activeOp.methodUpper !== 'GET' && activeOp.methodUpper !== 'HEAD') {
      headers['Content-Type'] = 'application/json; charset=utf-8';
      init.body = JSON.stringify(parsedBody.value);
    }

    setSending(true);
    if (switchToInvoke) setRightTab('invoke');
    const started = performance.now();
    try {
      const resp = await fetch(url, init);
      const rawText = await resp.text();
      const elapsedMs = Math.round(performance.now() - started);
      const respHeaders: Record<string, string> = {};
      resp.headers.forEach((value, key) => {
        if (KEY_RESPONSE_HEADERS.has(key.toLowerCase())) respHeaders[key] = value;
      });
      let bodyText = rawText;
      let parsedJson: Record<string, unknown> | null = null;
      if (rawText.trim()) {
        try {
          const parsed = JSON.parse(rawText);
          if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
            parsedJson = parsed as Record<string, unknown>;
          }
          bodyText = JSON.stringify(parsed, null, 2);
        } catch {
          bodyText = rawText;
        }
      }
      // Auto-propagate real IDs / ETag across related operations for seamless testing
      if (resp.ok && parsedJson) {
        const returnedBatchId = typeof parsedJson.batch_id === 'string' ? parsedJson.batch_id : '';
        const returnedEtag = respHeaders.etag || '';
        const firstAssetRef =
          activeOp.rawPath === '/assets' && activeOp.method === 'get' && Array.isArray(parsedJson.items) && parsedJson.items[0]
            ? String((parsedJson.items[0] as Record<string, unknown>).hostname || (parsedJson.items[0] as Record<string, unknown>).management_ip || '')
            : String((parsedJson.asset as Record<string, unknown> | undefined)?.hostname || (parsedJson.asset as Record<string, unknown> | undefined)?.management_ip || '');
        if (returnedBatchId || returnedEtag || firstAssetRef) {
          setInputsByOp((prev) => {
            const next = { ...prev };
            if (returnedBatchId) {
              for (const targetId of ['GET /import-jobs/{batch_id}', 'GET /import-jobs/{batch_id}/items', 'POST /import-jobs/{batch_id}/retry']) {
                if (next[targetId]) next[targetId] = { ...next[targetId], path: { ...next[targetId].path, batch_id: returnedBatchId } };
              }
            }
            if (firstAssetRef) {
              for (const targetId of ['GET /assets/{asset_id}', 'PATCH /assets/{asset_id}', 'DELETE /assets/{asset_id}']) {
                if (next[targetId]) next[targetId] = { ...next[targetId], path: { ...next[targetId].path, asset_id: firstAssetRef } };
              }
            }
            if (returnedEtag && next['PATCH /assets/{asset_id}']) {
              next['PATCH /assets/{asset_id}'] = {
                ...next['PATCH /assets/{asset_id}'],
                header: { ...next['PATCH /assets/{asset_id}'].header, 'If-Match': returnedEtag },
              };
            }
            return next;
          });
        }
      }
      const time = new Date().toLocaleTimeString('zh-CN', { hour12: false });
      const record: InvokeResponse = { status: resp.status, statusText: resp.statusText, elapsedMs, url, headers: respHeaders, bodyText, time };
      setResponsesByOp((prev) => ({ ...prev, [activeOp.id]: record }));
      setHistory((prev) => [
        {
          id: `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`,
          opId: activeOp.id,
          summary: activeOp.summary,
          methodUpper: activeOp.methodUpper,
          url,
          status: resp.status,
          elapsedMs,
          time,
          snapshot: {
            path: { ...activeInput.path },
            query: { ...activeInput.query },
            header: { ...activeInput.header },
            bodyText: activeInput.bodyText,
            bodyFields: { ...activeInput.bodyFields },
            bodyError: null,
            paramsJsonText: activeInput.paramsJsonText,
            paramsJsonError: null,
          },
          response: record,
        },
        ...prev,
      ].slice(0, MAX_HISTORY));
    } catch (err) {
      const elapsedMs = Math.round(performance.now() - started);
      setResponsesByOp((prev) => ({
        ...prev,
        [activeOp.id]: { error: `请求失败：${err instanceof Error ? err.message : String(err)}`, elapsedMs, url, time: new Date().toLocaleTimeString('zh-CN', { hour12: false }) },
      }));
    } finally {
      setSending(false);
    }
  };

  const loadResourceOptions = useCallback(async (fieldName: 'asset_id' | 'site_id' | 'rack_id' | 'tag_id') => {
    if (pickerOpenField === fieldName) {
      setPickerOpenField(null);
      return;
    }
    setPickerQuery('');
    setPickerOpenField(fieldName);
    setPickerLoading(fieldName);
    try {
      let key = apiKey.trim();
      if (!key) {
        const issued = await issueTempDebugKey();
        if (issued) key = issued;
      }
      if (!key) return;
      const endpointMap: Record<typeof fieldName, string> = {
        asset_id: '/api/v1/assets?limit=200',
        site_id: '/api/v1/sites?limit=200',
        rack_id: '/api/v1/racks?limit=200',
        tag_id: '/api/v1/tags?limit=200',
      };
      const resp = await fetch(endpointMap[fieldName], {
        headers: { Accept: 'application/json', Authorization: `Bearer ${key}` },
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const json = (await resp.json()) as { items?: Array<Record<string, unknown>> };
      const rows = Array.isArray(json.items) ? json.items : [];
      const opts = rows.map((r) => {
        if (fieldName === 'asset_id') {
          const host = String(r.hostname || '').trim();
          const ip = String(r.management_ip || '').trim();
          const val = host || ip || String(r.asset_tag || r.serial_number || '');
          const title = val;
          const subParts = [ip && ip !== title ? ip : '', r.vendor, r.model, r.site_name].filter(Boolean).map(String);
          return { value: val, title, subtitle: subParts.join(' · ') };
        }
        if (fieldName === 'site_id') {
          const code = String(r.site_code || '').trim();
          const name = String(r.site_name || '').trim();
          const val = name || code;
          return { value: val, title: name || code, subtitle: [code && code !== name ? code : '', r.city].filter(Boolean).join(' · ') };
        }
        if (fieldName === 'rack_id') {
          const code = String(r.rack_code || '').trim();
          const name = String(r.rack_name || '').trim();
          const val = name || code;
          return { value: val, title: name || code, subtitle: [code && code !== name ? code : '', r.room].filter(Boolean).join(' · ') };
        }
        const code = String(r.code || '').trim();
        const labelText = String(r.label_zh || r.label || '').trim();
        const val = code || labelText;
        return { value: val, title: labelText || code, subtitle: [r.category, code].filter(Boolean).join(' · ') };
      }).filter((o) => o.value);
      setPickerOptions((prev) => ({ ...prev, [fieldName]: opts }));
      if (!opts.length) showToast?.('当前平台暂无可选记录', 'info');
    } catch (err) {
      showToast?.(err instanceof Error ? `加载选项失败：${err.message}` : '加载选项失败', 'error');
    } finally {
      setPickerLoading(null);
    }
  }, [apiKey, issueTempDebugKey, pickerOpenField, showToast]);

  const FIELD_PLACEHOLDER_ZH: Record<string, string> = {
  limit: '如 20 或 50（最大 200）',
  offset: '默认 0；翻页时如 20、40（与 cursor 二选一）',
  cursor: '留空查第 1 页；翻页时粘贴上一页的 next_cursor',
  filter: '如 vendor:huawei,status:active 或关键字 sh-dc1',
  fields: '如 hostname,management_ip,vendor,model,status',
  site_id: '填入站点编码或站点名称（如 DC-SH-01，或点右侧「从平台选择」）',
  external_id: '如 cmdb-net-1002（外部 CMDB/Zabbix 的唯一 ID）',
  updated_after: '如 2026-12-01T00:00:00Z（只查该时间后变更的数据）',
  asset_type: '如 network_device / server / storage',
  category: '如 role / env / monitor',
  protocol: '如 snmp / ssh',
  asset_id: '填入主机名或管理 IP（如 sh-dc1-core-sw01 / 198.51.100.10）',
  batch_id: '填入批量导入返回的任务号（如 imp_20261229_...）',
  rack_id: '填入机柜编码或机柜名称（如 A-01，或点右侧「从平台选择」）',
  tag_id: '填入标签编码 code（如 core_sw，或点右侧「从平台选择」）',
};

const renderFieldInput = (label: string, rawSchema: OpenApiSchema | undefined, required: boolean, value: string, onChange: (val: string) => void, hint?: string, isPatchBody = false) => {
    const s = unwrapSchema(doc, rawSchema);
    const typeLabel = formatSchemaType(doc, rawSchema);
    const resolvedHint = hasCjk(hint) ? hint! : (FIELD_DESC_ZH[label] || hint || '');
    const zhLabel = FIELD_LABEL_ZH[label];
    const isWriteBody = activeOp?.method === 'post' || activeOp?.method === 'patch' || activeOp?.method === 'put';
    const placeholderText = isPatchBody && s._nullable
      ? '留空不修改，填 null 清空该字段'
      : (FIELD_PLACEHOLDER_ZH[label] || (required ? `请输入 ${zhLabel || label}` : (isWriteBody ? `选填，输入 ${zhLabel || label}` : '选填，留空不筛选')));
    return (
      <div key={label} className="space-y-1.5">
        <div className="flex items-center justify-between gap-2 text-[12px]">
          <span className="inline-flex items-center gap-1 text-[#4E5969]">
            <span className="font-medium text-[#1D2129]">{zhLabel || label}</span>
            {zhLabel && !['site_id', 'asset_id', 'rack_id', 'tag_id'].includes(label) && (
              <code className="font-mono text-[11px] text-[#86909C]">{label}</code>
            )}
            {required ? (
              <span className="font-medium text-rose-600">(必填*)</span>
            ) : (
              <span className="text-[#86909C]">(选填)</span>
            )}
            {resolvedHint && (
              <span title={resolvedHint} className="inline-flex cursor-help items-center text-[#86909C] hover:text-[#0052D9]">
                <Info className="h-3.5 w-3.5" />
              </span>
            )}
          </span>
          <span className="font-mono text-[10px] text-[#B0B7C3]">
            {typeLabel.replace(/\s*\|\s*null$/, '')}
            {(s.minimum !== undefined || s.maximum !== undefined) ? ` · ${s.minimum ?? ''}..${s.maximum ?? ''}` : ''}
          </span>
        </div>
        {Array.isArray(s.enum) && s.enum.length > 0 ? (
          <select className={INPUT_CLS} value={value} onChange={(e) => onChange(e.target.value)}>
            <option value="">-- 请选择 --</option>
            {s.enum.map((ev) => {
              const rawOpt = String(ev);
              return (
                <option key={rawOpt} value={rawOpt}>
                  {ENUM_LABEL_ZH[rawOpt] || rawOpt}
                </option>
              );
            })}
          </select>
        ) : FIELD_ENUM_OPTIONS[label] ? (
          <select className={INPUT_CLS} value={value} onChange={(e) => onChange(e.target.value)}>
            <option value="">{isWriteBody ? '-- 请选择 --' : '-- 全部 / 不限制 --'}</option>
            {FIELD_ENUM_OPTIONS[label].map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        ) : s.type === 'boolean' ? (
          <select className={INPUT_CLS} value={value} onChange={(e) => onChange(e.target.value)}>
            <option value="">-- 未设置 --</option>
            <option value="true">
              {label === 'hard'
                ? '是 — 彻底删除记录，不可恢复 (true)'
                : label === 'dry_run'
                  ? '是 — 仅演练校验，不写入数据库 (true)'
                  : '是 (true)'}
            </option>
            <option value="false">
              {label === 'hard'
                ? '否 — 仅标记已退役，保留记录 (false)'
                : label === 'dry_run'
                  ? '否 — 正式写入数据库 (false)'
                  : '否 (false)'}
            </option>
          </select>
        ) : s.type === 'array' && label === 'items' && activeOp?.rawPath.endsWith('/batch-upsert') ? (
          <BatchItemsEditor rawPath={activeOp.rawPath} value={value} onChange={onChange} />
        ) : s.type === 'array' || s.type === 'object' ? (
          <textarea
            rows={7}
            className={`${INPUT_CLS} font-mono text-[11px] leading-relaxed`}
            value={value}
            placeholder={s.type === 'array' ? 'JSON 数组，如 [...]' : 'JSON 对象，如 {...}'}
            onChange={(e) => onChange(e.target.value)}
          />
        ) : (
          <div className="space-y-1.5">
            <div className="flex items-center gap-1.5">
              <input
                type={s.type === 'integer' || s.type === 'number' ? 'number' : 'text'}
                className={INPUT_CLS}
                value={value}
                placeholder={placeholderText}
                onChange={(e) => onChange(e.target.value)}
              />
              {(label === 'asset_id' || label === 'site_id' || label === 'site_name' || label === 'rack_id' || label === 'rack' || label === 'tag_id') && (
                <button
                  type="button"
                  disabled={pickerLoading === label}
                  onClick={() => void loadResourceOptions(label === 'site_name' ? 'site_id' : label === 'rack' ? 'rack_id' : label)}
                  className="inline-flex h-8 shrink-0 items-center gap-1 rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#0052D9] hover:border-[#0052D9] hover:bg-[#F2F6FF] disabled:opacity-50"
                >
                  {pickerLoading === (label === 'site_name' ? 'site_id' : label === 'rack' ? 'rack_id' : label) ? <Loader2 className="h-3 w-3 animate-spin" /> : null}
                  从平台选择
                </button>
              )}
            </div>
            {(label === 'asset_id' || label === 'site_id' || label === 'site_name' || label === 'rack_id' || label === 'rack' || label === 'tag_id') && (() => {
              const pickerKey = label === 'site_name' ? 'site_id' : label === 'rack' ? 'rack_id' : label;
              if (pickerOpenField !== pickerKey) return null;
              const allOpts = pickerOptions[pickerKey] || [];
              const q = pickerQuery.trim().toLowerCase();
              const filtered = q
                ? allOpts.filter((o) =>
                    o.title.toLowerCase().includes(q) ||
                    o.subtitle.toLowerCase().includes(q) ||
                    o.value.toLowerCase().includes(q),
                  )
                : allOpts;
              return (
                <div className="overflow-hidden rounded-[2px] border border-[#D9D9D9] bg-white shadow-sm">
                  <div className="flex items-center gap-2 border-b border-[#E5E7EB] bg-[#F7F8FA] px-2.5 py-1.5">
                    <Search className="h-3.5 w-3.5 shrink-0 text-[#86909C]" />
                    <input
                      type="search"
                      autoFocus
                      value={pickerQuery}
                      onChange={(e) => setPickerQuery(e.target.value)}
                      placeholder={`搜索${zhLabel || label}（主机名 / IP / 编码 / 名称）...`}
                      className="w-full bg-transparent text-[12px] text-[#1D2129] outline-none placeholder:text-[#86909C]"
                    />
                    <span className="shrink-0 text-[11px] text-[#86909C]">{filtered.length}/{allOpts.length}</span>
                    <button
                      type="button"
                      onClick={() => setPickerOpenField(null)}
                      className="shrink-0 text-[11px] text-[#86909C] hover:text-[#1D2129]"
                    >
                      收起
                    </button>
                  </div>
                  <div className="max-h-56 divide-y divide-[#F2F3F5] overflow-y-auto">
                    {pickerLoading === pickerKey && allOpts.length === 0 ? (
                      <div className="flex items-center justify-center gap-1.5 py-4 text-[12px] text-[#86909C]">
                        <Loader2 className="h-3.5 w-3.5 animate-spin text-[#0052D9]" />
                        加载中...
                      </div>
                    ) : filtered.length === 0 ? (
                      <div className="py-4 text-center text-[12px] text-[#86909C]">无匹配项</div>
                    ) : (
                      filtered.map((opt) => {
                        const isSelected = opt.value === value;
                        return (
                          <button
                            key={opt.value}
                            type="button"
                            onClick={() => {
                              onChange(opt.value);
                              setPickerOpenField(null);
                            }}
                            className={`flex w-full items-center justify-between gap-2 px-3 py-2 text-left transition ${isSelected ? 'bg-[#F2F6FF]' : 'hover:bg-[#F7F8FA]'}`}
                          >
                            <div className="min-w-0">
                              <div className={`truncate text-[12px] ${isSelected ? 'font-semibold text-[#0052D9]' : 'font-medium text-[#1D2129]'}`}>
                                {opt.title}
                              </div>
                              {opt.subtitle && <div className="truncate text-[11px] text-[#86909C]">{opt.subtitle}</div>}
                            </div>
                            {isSelected && <Check className="h-3.5 w-3.5 shrink-0 text-[#0052D9]" />}
                          </button>
                        );
                      })
                    )}
                  </div>
                </div>
              );
            })()}
          </div>
        )}
      </div>
    );
  };

  if (loading) {
    return (
      <div className="flex min-h-[520px] items-center justify-center rounded-2xl border border-[#E5E7EB] bg-white text-xs text-slate-500">
        <Loader2 className="mr-2 h-4 w-4 animate-spin text-[#0052D9]" />
        正在加载 OpenAPI v1 规范...
      </div>
    );
  }

  if (loadError) {
    return (
      <div className="flex min-h-[420px] flex-col items-center justify-center gap-3 rounded-2xl border border-rose-200 bg-white p-6 text-center">
        <AlertTriangle className="h-8 w-8 text-rose-500" />
        <div className="text-sm font-semibold text-slate-900">无法加载 /api/v1/openapi.json</div>
        <p className="text-xs text-slate-500">{loadError}</p>
        <button type="button" onClick={() => void loadSchema()} className="inline-flex items-center gap-1.5 rounded-lg bg-[#0052D9] px-3.5 py-2 text-xs font-semibold text-white hover:bg-[#003CAB]">
          <RefreshCw className="h-3.5 w-3.5" />重新加载
        </button>
      </div>
    );
  }

  const pathParams = activeOp?.params.filter((p) => p.in === 'path') || [];
  const queryParams = activeOp?.params.filter((p) => p.in === 'query') || [];
  const headerParams = activeOp?.params.filter((p) => p.in === 'header' && p.name.toLowerCase() !== 'authorization') || [];
  const activeResponse = activeOp ? responsesByOp[activeOp.id] : undefined;

  return (
    <section
      aria-label="API Explorer 在线调试台"
      className={`grid w-full grid-cols-1 overflow-hidden bg-white xl:h-full xl:min-h-[560px] ${
        sidebarCollapsed
          ? 'xl:grid-cols-[44px_minmax(360px,46%)_1fr]'
          : 'xl:grid-cols-[256px_minmax(360px,44%)_1fr]'
      }`}
      style={{ fontFamily: '"PingFang SC", "Microsoft YaHei", system-ui, -apple-system, sans-serif' }}
    >
      {/* Left Sidebar: Flat White Navigation with Favorites & Collapse */}
      {sidebarCollapsed ? (
        <aside className="flex flex-row items-center justify-between border-b border-[#E5E7EB] bg-[#FAFAFA] px-2 py-2 xl:flex-col xl:justify-start xl:gap-3 xl:border-r xl:border-b-0 xl:px-0 xl:py-3">
          <button
            type="button"
            onClick={() => setSidebarCollapsed(false)}
            title="展开接口列表"
            aria-label="展开接口列表"
            className="inline-flex h-8 w-8 items-center justify-center rounded-[2px] border border-[#E5E7EB] bg-white text-[#4E5969] hover:border-[#0052D9] hover:text-[#0052D9]"
          >
            <PanelLeftOpen className="h-4 w-4" />
          </button>
          <button
            type="button"
            onClick={() => setSidebarCollapsed(false)}
            className="flex items-center gap-1.5 text-[12px] font-medium text-[#4E5969] hover:text-[#0052D9] xl:flex-col xl:gap-2"
          >
            <span className="xl:[writing-mode:vertical-rl] xl:tracking-[0.2em]">接口列表</span>
            {favoriteIds.length > 0 && (
              <span className="inline-flex items-center gap-0.5 rounded-full bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-600">
                <Star className="h-2.5 w-2.5 fill-amber-400 text-amber-400" />
                {favoriteIds.length}
              </span>
            )}
          </button>
        </aside>
      ) : (
        <aside className="flex min-h-0 flex-col border-b border-[#E5E7EB] bg-white xl:border-r xl:border-b-0">
          <div className="flex items-center gap-1.5 p-3 pb-2">
            <div className="relative flex-1">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 h-3.5 w-3.5 -translate-y-1/2 text-[#86909C]" />
              <input
                type="search"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜索接口，支持中英文搜索"
                aria-label="搜索接口，支持中英文搜索"
                className="h-8 w-full rounded-[2px] border border-[#D9D9D9] bg-white pr-2.5 pl-8 text-[12px] text-[#1D2129] outline-none placeholder:text-[#86909C] focus:border-[#0052D9]"
              />
            </div>
            <button
              type="button"
              onClick={toggleAllGroups}
              title={allGroupsCollapsed ? '展开全部分组' : '收起全部分组'}
              aria-label={allGroupsCollapsed ? '展开全部分组' : '收起全部分组'}
              className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[2px] border border-[#D9D9D9] bg-white text-[#4E5969] hover:border-[#0052D9] hover:text-[#0052D9]"
            >
              {allGroupsCollapsed ? <ChevronsUpDown className="h-3.5 w-3.5" /> : <ChevronsDownUp className="h-3.5 w-3.5" />}
            </button>
          </div>
          <div className="max-h-72 flex-1 overflow-y-auto px-0 py-1 xl:max-h-none">
            {/* Favorites Group */}
            {favoriteOps.length > 0 && (
              <div className="mb-1 border-b border-[#F2F3F5] pb-1">
                <button
                  type="button"
                  onClick={() => setFavoritesCollapsed((prev) => !prev)}
                  className="flex w-full items-center justify-between px-4 py-2 text-left text-[12px] font-medium text-[#1D2129] hover:bg-[#F7F8FA]"
                >
                  <span className="inline-flex items-center gap-1.5 truncate">
                    <Star className="h-3.5 w-3.5 fill-amber-400 text-amber-400" />
                    <span>我的收藏</span>
                    <span className="rounded-full bg-[#F2F3F5] px-1.5 text-[10px] font-normal text-[#86909C]">
                      {favoriteOps.length}
                    </span>
                  </span>
                  {favoritesCollapsed && !search.trim() ? (
                    <ChevronRight className="h-3.5 w-3.5 text-[#86909C]" />
                  ) : (
                    <ChevronDown className="h-3.5 w-3.5 text-[#86909C]" />
                  )}
                </button>
                {(!favoritesCollapsed || Boolean(search.trim())) && (
                  <div>
                    {favoriteOps.map((op) => {
                      const selected = op.id === activeOp?.id;
                      return (
                        <div
                          key={`fav-${op.id}`}
                          className={`group flex items-center border-l-[3px] transition ${
                            selected
                              ? 'border-[#0052D9] bg-[#F2F6FF] font-medium text-[#0052D9]'
                              : 'border-transparent text-[#1D2129] hover:bg-[#F7F8FA]'
                          }`}
                        >
                          <button
                            type="button"
                            onClick={() => {
                              setActiveOpId(op.id);
                              setHistoryOpen(false);
                              setPickerOpenField(null);
                              setPickerQuery('');
                            }}
                            className="min-w-0 flex-1 py-2 pr-1 pl-5 text-left"
                          >
                            <div className="truncate text-[13px] leading-5">{op.summary}</div>
                            {showPath && (
                              <div className="mt-0.5 truncate font-mono text-[11px] text-[#86909C]">
                                {op.methodUpper} {op.fullPath}
                              </div>
                            )}
                          </button>
                          <button
                            type="button"
                            onClick={(e) => toggleFavorite(op, e)}
                            title="取消收藏"
                            aria-label={`取消收藏 ${op.summary}`}
                            className="mr-2 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[2px] text-amber-400 hover:bg-amber-50"
                          >
                            <Star className="h-3.5 w-3.5 fill-amber-400" />
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}

            {groups.length === 0 ? (
              <div className="py-8 text-center text-xs text-[#86909C]">未找到匹配接口</div>
            ) : (
              groups.map(({ tag, items }) => {
                const collapsed = Boolean(collapsedTags[tag]) && !search.trim();
                return (
                  <div key={tag} className="mb-1">
                    <button
                      type="button"
                      onClick={() => setCollapsedTags((prev) => ({ ...prev, [tag]: !collapsed }))}
                      className="flex w-full items-center justify-between px-4 py-2 text-left text-[12px] font-medium text-[#4E5969] hover:bg-[#F7F8FA]"
                    >
                      <span className="truncate">{tag}</span>
                      {collapsed ? <ChevronRight className="h-3.5 w-3.5 text-[#86909C]" /> : <ChevronDown className="h-3.5 w-3.5 text-[#86909C]" />}
                    </button>
                    {!collapsed && (
                      <div>
                        {items.map((op) => {
                          const selected = op.id === activeOp?.id;
                          const isFav = favoriteIds.includes(op.id);
                          return (
                            <div
                              key={op.id}
                              className={`group flex items-center border-l-[3px] transition ${
                                selected
                                  ? 'border-[#0052D9] bg-[#F2F6FF] font-medium text-[#0052D9]'
                                  : 'border-transparent text-[#1D2129] hover:bg-[#F7F8FA]'
                              }`}
                            >
                              <button
                                type="button"
                                onClick={() => {
                                  setActiveOpId(op.id);
                                  setHistoryOpen(false);
                                  setPickerOpenField(null);
                                  setPickerQuery('');
                                }}
                                className="min-w-0 flex-1 py-2 pr-1 pl-5 text-left"
                              >
                                <div className="truncate text-[13px] leading-5">{op.summary}</div>
                                {showPath && (
                                  <div className="mt-0.5 truncate font-mono text-[11px] text-[#86909C]">
                                    {op.methodUpper} {op.fullPath}
                                  </div>
                                )}
                              </button>
                              <button
                                type="button"
                                onClick={(e) => toggleFavorite(op, e)}
                                title={isFav ? '取消收藏' : '收藏'}
                                aria-label={isFav ? `取消收藏 ${op.summary}` : `收藏 ${op.summary}`}
                                className={`mr-2 inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[2px] transition ${
                                  isFav
                                    ? 'text-amber-400 opacity-100 hover:bg-amber-50'
                                    : 'text-[#86909C] opacity-0 group-hover:opacity-100 hover:bg-[#E5E7EB]/60 hover:text-amber-500'
                                }`}
                              >
                                <Star className={`h-3.5 w-3.5 ${isFav ? 'fill-amber-400' : ''}`} />
                              </button>
                            </div>
                          );
                        })}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
          <div className="flex h-11 shrink-0 items-center justify-between border-t border-[#E5E7EB] px-4">
            <label className="inline-flex cursor-pointer items-center gap-2 text-[12px] text-[#4E5969]">
              <span className="relative inline-flex items-center">
                <input type="checkbox" checked={showPath} onChange={(e) => setShowPath(e.target.checked)} className="peer sr-only" />
                <span className="h-4 w-7 rounded-full bg-[#C9CDD4] transition peer-checked:bg-[#0052D9]" />
                <span className="absolute left-0.5 h-3 w-3 rounded-full bg-white transition peer-checked:translate-x-3" />
              </span>
              <span>展示英文接口</span>
            </label>
            <button
              type="button"
              onClick={() => setSidebarCollapsed(true)}
              title="收起接口列表"
              aria-label="收起接口列表"
              className="inline-flex h-7 w-7 items-center justify-center rounded-[2px] text-[#86909C] hover:bg-[#F2F3F5] hover:text-[#1D2129]"
            >
              <PanelLeftClose className="h-4 w-4" />
            </button>
          </div>
        </aside>
      )}

      {/* Center Column: TCE Parameters & Actions */}
      <main className="relative flex min-h-0 min-w-0 flex-col border-b border-[#E5E7EB] bg-white xl:border-r xl:border-b-0">
        {activeOp && activeInput ? (
          <>
            <div className="flex-1 space-y-4 overflow-y-auto px-6 py-4">
              {/* Compact Header */}
              <div className="space-y-1">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex min-w-0 items-center gap-1.5">
                    <h3 className="truncate text-[16px] font-semibold text-[#1D2129]">{activeOp.summary}</h3>
                    <button
                      type="button"
                      onClick={(e) => toggleFavorite(activeOp, e)}
                      title={favoriteIds.includes(activeOp.id) ? '取消收藏' : '收藏该接口'}
                      aria-label={favoriteIds.includes(activeOp.id) ? '取消收藏该接口' : '收藏该接口'}
                      className={`inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-[2px] transition ${
                        favoriteIds.includes(activeOp.id)
                          ? 'text-amber-400 hover:bg-amber-50'
                          : 'text-[#86909C] hover:bg-[#F2F3F5] hover:text-amber-500'
                      }`}
                    >
                      <Star className={`h-4 w-4 ${favoriteIds.includes(activeOp.id) ? 'fill-amber-400' : ''}`} />
                    </button>
                  </div>
                  <button
                    type="button"
                    onClick={() => setRightTab('doc')}
                    className="shrink-0 text-[12px] text-[#0052D9] hover:underline"
                  >
                    查看文档
                  </button>
                </div>
                <div className="font-mono text-[12px] text-[#86909C]">
                  {activeOp.methodUpper} {activeOp.fullPath}
                </div>
              </div>

              {/* Clean Collapsible Auth Override */}
              <div className="space-y-2">
                <button
                  type="button"
                  onClick={() => setMoreOptionsOpen((prev) => !prev)}
                  className="inline-flex items-center gap-1 text-[12px] text-[#4E5969] hover:text-[#0052D9]"
                >
                  <span>鉴权设置（API Key）</span>
                  {moreOptionsOpen ? <ChevronDown className="h-3.5 w-3.5 text-[#86909C]" /> : <ChevronRight className="h-3.5 w-3.5 text-[#86909C]" />}
                </button>

                {moreOptionsOpen && (
                  <div className="space-y-1.5 rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA] p-3">
                    <div className="flex items-center justify-between">
                      <label htmlFor="explorer-api-key" className="text-[12px] font-medium text-[#1D2129]">
                        API Key（Bearer nxk_live_*）
                      </label>
                      <span className="text-[11px] text-[#86909C]">
                        {usingTempKey ? '当前使用自动签发的 1 小时管理员临时调试密钥' : '留空点击「发起调用」将自动获取临时密钥'}
                      </span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <input
                        id="explorer-api-key"
                        name="nexora-explorer-token"
                        type="text"
                        value={apiKey}
                        autoComplete="off"
                        data-lpignore="true"
                        spellCheck={false}
                        style={showKey ? undefined : ({ WebkitTextSecurity: 'disc' } as React.CSSProperties)}
                        onChange={(e) => {
                          setApiKey(e.target.value);
                          setUsingTempKey(false);
                        }}
                        placeholder="留空自动签发临时密钥，或手动粘贴 nxk_live_* 密钥"
                        className={`${INPUT_CLS} h-8 font-mono text-[12px]`}
                      />
                      <button
                        type="button"
                        disabled={issuingTempKey}
                        onClick={() => void issueTempDebugKey()}
                        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#0052D9] hover:border-[#0052D9] hover:bg-[#F2F6FF] disabled:opacity-50"
                      >
                        {issuingTempKey ? <Loader2 className="h-3 w-3 animate-spin" /> : <Sparkles className="h-3 w-3" />}
                        自动获取临时密钥
                      </button>
                      <button
                        type="button"
                        disabled={!apiKey.trim()}
                        aria-label="复制 API Key"
                        onClick={() => void handleCopy(apiKey.trim(), 'apikey')}
                        className="inline-flex h-8 shrink-0 items-center gap-1 rounded-[2px] border border-[#D9D9D9] bg-white px-2 text-[12px] text-[#4E5969] hover:border-[#0052D9] hover:text-[#0052D9] disabled:opacity-40"
                      >
                        {copiedId === 'apikey' ? <Check className="h-3.5 w-3.5 text-emerald-600" /> : <Copy className="h-3.5 w-3.5" />}
                        {copiedId === 'apikey' ? '已复制' : '复制'}
                      </button>
                      <button
                        type="button"
                        aria-label={showKey ? '隐藏密钥' : '显示密钥'}
                        onClick={() => setShowKey((prev) => !prev)}
                        className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-[2px] border border-[#D9D9D9] bg-white text-[#4E5969] hover:border-[#0052D9] hover:text-[#0052D9]"
                      >
                        {showKey ? <EyeOff className="h-3.5 w-3.5" /> : <Eye className="h-3.5 w-3.5" />}
                      </button>
                    </div>
                  </div>
                )}
              </div>

              {/* Special Request Headers */}
              {headerParams.length > 0 && (
                <div className="space-y-2">
                  <div className="text-[13px] font-semibold text-[#1D2129]">请求头</div>
                  {headerParams.map((p) => {
                    const isIdem = p.name.toLowerCase() === 'idempotency-key';
                    return (
                      <div key={p.name} className="space-y-1">
                        <div className="flex items-center justify-between text-[12px]">
                          <span className="inline-flex items-center gap-1.5 font-medium text-[#1D2129]">
                            {FIELD_LABEL_ZH[p.name] && <span>{FIELD_LABEL_ZH[p.name]}</span>}
                            <code className="font-mono text-[11px] font-normal text-[#86909C]">{p.name}</code>
                            {p.required && (
                              <span className="rounded-[2px] bg-rose-50 px-1.5 py-0.5 text-[10px] font-semibold text-rose-600 ring-1 ring-rose-200">
                                必填 *
                              </span>
                            )}
                          </span>
                          <span className="font-mono text-[11px] text-[#86909C]">{formatSchemaType(doc, p.schema)}</span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <input
                            type="text"
                            className={`${INPUT_CLS} h-8 font-mono text-[12px]`}
                            value={activeInput.header[p.name] || ''}
                            placeholder={isIdem ? '1–128 位无空白可见 ASCII' : '强 ETag，如 "v1-..."'}
                            onChange={(e) => updateActiveInput((prev) => ({ ...prev, header: { ...prev.header, [p.name]: e.target.value } }))}
                          />
                          {isIdem && (
                            <button
                              type="button"
                              onClick={() => updateActiveInput((prev) => ({ ...prev, header: { ...prev.header, [p.name]: genIdempotencyKey(activeOp.rawPath) } }))}
                              className="inline-flex h-8 shrink-0 items-center gap-1 rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#1D2129] hover:border-[#0052D9] hover:text-[#0052D9]"
                            >
                              <Sparkles className="h-3 w-3 text-[#0052D9]" />自动生成
                            </button>
                          )}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}

              {/* Single-row Params Header + Mode Switch */}
              <div className="space-y-3">
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-3">
                    <span className="text-[13px] font-semibold text-[#1D2129]">输入参数</span>
                    <div role="tablist" aria-label="参数输入方式" className="inline-flex">
                      {(['form', 'json'] as const).map((m, idx) => (
                        <button
                          key={m}
                          type="button"
                          role="tab"
                          aria-selected={paramMode === m}
                          onClick={() => handleSwitchMode(m)}
                          className={`h-7 border px-3 text-[12px] font-medium transition ${idx === 0 ? 'rounded-l-[2px]' : '-ml-px rounded-r-[2px]'} ${
                            paramMode === m
                              ? 'relative z-10 border-[#0052D9] bg-white text-[#0052D9]'
                              : 'border-[#D9D9D9] bg-white text-[#4E5969] hover:text-[#1D2129]'
                          }`}
                        >
                          {m === 'form' ? '表单' : 'JSON'}
                        </button>
                      ))}
                    </div>
                  </div>
                  {(pathParams.length > 0 || queryParams.length > 0 || activeOp.bodySchema) && (
                    <button
                      type="button"
                      onClick={handleApplyRecommendedParams}
                      className="h-7 rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#0052D9] hover:border-[#0052D9] hover:bg-[#F2F6FF]"
                    >
                      填入示例
                    </button>
                  )}
                </div>

                {/* GET / no-body endpoints in JSON mode */}
                {!activeOp.bodySchema && paramMode === 'json' ? (
                  pathParams.length > 0 || queryParams.length > 0 ? (
                    <div className="space-y-1.5">
                      <div className="flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold text-slate-500">查询 / 路径参数（JSON）</span>
                        <button
                          type="button"
                          onClick={() => {
                            try {
                              const formatted = JSON.stringify(JSON.parse(activeInput.paramsJsonText || '{}'), null, 2);
                              updateActiveInput((prev) => ({ ...prev, paramsJsonText: formatted, paramsJsonError: null }));
                            } catch (err) {
                              updateActiveInput((prev) => ({ ...prev, paramsJsonError: `JSON 格式错误：${err instanceof Error ? err.message : String(err)}` }));
                            }
                          }}
                          className="ml-auto rounded border border-[#E5E7EB] px-2 py-0.5 text-[10px] font-medium text-slate-600 hover:bg-[#F5F7FA]"
                        >
                          格式化 JSON
                        </button>
                      </div>
                      <textarea
                        rows={8}
                        spellCheck={false}
                        aria-label="参数 JSON 编辑器"
                        value={activeInput.paramsJsonText}
                        onChange={(e) => {
                          const raw = e.target.value;
                          try {
                            const obj = JSON.parse(raw) as Record<string, unknown>;
                            if (obj && typeof obj === 'object' && !Array.isArray(obj)) {
                              const nextPath = { ...activeInput.path };
                              const nextQuery = { ...activeInput.query };
                              for (const p of activeOp.params) {
                                if (p.in === 'path' && p.name in obj) nextPath[p.name] = obj[p.name] == null ? '' : String(obj[p.name]);
                                if (p.in === 'query' && p.name in obj) nextQuery[p.name] = obj[p.name] == null ? '' : String(obj[p.name]);
                              }
                              updateActiveInput((prev) => ({ ...prev, path: nextPath, query: nextQuery, paramsJsonText: raw, paramsJsonError: null }));
                              return;
                            }
                          } catch {
                            // Allow intermediate typing while invalid JSON
                          }
                          updateActiveInput((prev) => ({ ...prev, paramsJsonText: raw }));
                        }}
                        className={`${INPUT_CLS} font-mono text-[11px] leading-relaxed`}
                      />
                      {activeInput.paramsJsonError && (
                        <div className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] text-rose-700">
                          {activeInput.paramsJsonError}
                        </div>
                      )}
                    </div>
                  ) : (
                    <div className="space-y-1.5">
                      <pre className="rounded-[2px] border border-[#E5E7EB] bg-[#F5F7FA] px-3 py-2.5 font-mono text-[12px] text-[#4E5969]">{'{}'}</pre>
                      <div className="text-[11px] text-[#86909C]">此接口无需输入参数，JSON 参数为空对象。</div>
                    </div>
                  )
                ) : (
                  <>
                    {pathParams.length > 0 && (
                      <div className="space-y-2.5">
                        {pathParams.map((p) =>
                          renderFieldInput(p.name, p.schema, true, activeInput.path[p.name] || '', (v) =>
                            updateActiveInput((prev) => ({ ...prev, path: { ...prev.path, [p.name]: v } })), p.description),
                        )}
                      </div>
                    )}

                    {queryParams.length > 0 && (() => {
                      const SECONDARY_QUERY = new Set(['offset', 'limit', 'cursor', 'auto_create_tags', 'external_id', 'updated_after', 'hard']);
                      const primaryQ = queryParams.filter((p) => p.required || !SECONDARY_QUERY.has(p.name));
                      const secondaryOrder = ['offset', 'limit', 'cursor', 'updated_after', 'external_id', 'auto_create_tags', 'hard'];
                      const secondaryQ = queryParams
                        .filter((p) => !p.required && SECONDARY_QUERY.has(p.name))
                        .sort((a, b) => secondaryOrder.indexOf(a.name) - secondaryOrder.indexOf(b.name));
                      return (
                        <div className="space-y-2.5">
                          {primaryQ.map((p) =>
                            renderFieldInput(p.name, p.schema, Boolean(p.required), activeInput.query[p.name] || '', (v) =>
                              updateActiveInput((prev) => ({ ...prev, query: { ...prev.query, [p.name]: v } })), p.description),
                          )}
                          {secondaryQ.length > 0 && (
                            <details className="rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA]">
                              <summary className="cursor-pointer select-none px-3 py-1.5 text-[12px] text-[#4E5969] hover:text-[#1D2129]">
                                更多可选参数（{secondaryQ.map((p) => FIELD_LABEL_ZH[p.name] || p.name).join(' / ')}）
                              </summary>
                              <div className="space-y-2.5 border-t border-[#E5E7EB] bg-white p-3">
                                {secondaryQ.map((p) =>
                                  renderFieldInput(p.name, p.schema, false, activeInput.query[p.name] || '', (v) =>
                                    updateActiveInput((prev) => ({ ...prev, query: { ...prev.query, [p.name]: v } })), p.description),
                                )}
                              </div>
                            </details>
                          )}
                        </div>
                      );
                    })()}

                    {!pathParams.length && !queryParams.length && !activeOp.bodySchema && (
                      <div className="rounded-[2px] border border-dashed border-[#E5E7EB] bg-[#F5F7FA] px-3 py-4 text-center text-xs text-slate-400">
                        此接口无需输入参数，直接发起调用即可。
                      </div>
                    )}
                  </>
                )}

                {activeOp.bodySchema && (
                  <div className="space-y-2">
                    <div className="text-[11px] font-semibold text-slate-500">请求体（JSON Body）</div>
                    {paramMode === 'json' || !activeOp.bodySchema.properties || !Object.keys(activeOp.bodySchema.properties).length ? (
                      <div className="space-y-1.5">
                        <div className="flex items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => {
                              try {
                                const formatted = JSON.stringify(JSON.parse(activeInput.bodyText || '{}'), null, 2);
                                updateActiveInput((prev) => ({ ...prev, bodyText: formatted, bodyError: null }));
                              } catch (err) {
                                updateActiveInput((prev) => ({ ...prev, bodyError: `JSON 格式错误：${err instanceof Error ? err.message : String(err)}` }));
                              }
                            }}
                            className="rounded border border-[#E5E7EB] px-2 py-1 text-[10px] font-medium text-slate-600 hover:bg-[#F5F7FA]"
                          >
                            格式化 JSON
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              const sample = getDefaultBody(doc, activeOp);
                              const nextFields: Record<string, string> = {};
                              if (sample) {
                                for (const [k, v] of Object.entries(sample)) {
                                  if (v === null) nextFields[k] = 'null';
                                  else if (typeof v === 'object') nextFields[k] = JSON.stringify(v, null, 2);
                                  else nextFields[k] = String(v);
                                }
                              }
                              updateActiveInput((prev) => ({
                                ...prev,
                                bodyText: sample ? JSON.stringify(sample, null, 2) : '{}',
                                bodyFields: nextFields,
                                bodyError: null,
                              }));
                            }}
                            className="rounded border border-[#E5E7EB] px-2 py-1 text-[10px] font-medium text-slate-600 hover:bg-[#F5F7FA]"
                          >
                            恢复示例
                          </button>
                        </div>
                        <textarea
                          rows={12}
                          spellCheck={false}
                          value={activeInput.bodyText}
                          onChange={(e) => updateActiveInput((prev) => ({ ...prev, bodyText: e.target.value, bodyError: null }))}
                          className={`${INPUT_CLS} font-mono text-[11px] leading-relaxed`}
                        />
                      </div>
                    ) : (() => {
                      const entries = Object.entries(activeOp.bodySchema.properties);
                      const isLongAssetForm = (activeOp.rawPath === '/assets' || activeOp.rawPath === '/assets/upsert') && entries.length > 10;
                      const CORE_ASSET_FIELDS = new Set(['external_id', 'on_conflict', 'hostname', 'management_ip', 'asset_type', 'vendor', 'model', 'site_name', 'status', 'department', 'notes']);
                      const primaryEntries = isLongAssetForm
                        ? entries.filter(([k]) => Boolean(activeOp.bodySchema?.required?.includes(k)) || CORE_ASSET_FIELDS.has(k))
                        : entries;
                      const secondaryEntries = isLongAssetForm
                        ? entries.filter(([k]) => !activeOp.bodySchema?.required?.includes(k) && !CORE_ASSET_FIELDS.has(k))
                        : [];
                      return (
                        <div className="space-y-2.5">
                          {primaryEntries.map(([k, ps]) =>
                            renderFieldInput(
                              k,
                              ps,
                              Boolean(activeOp.bodySchema?.required?.includes(k)),
                              activeInput.bodyFields[k] || '',
                              (v) => updateActiveInput((prev) => ({ ...prev, bodyFields: { ...prev.bodyFields, [k]: v }, bodyError: null })),
                              ps.description,
                              activeOp.method === 'patch',
                            ),
                          )}
                          {secondaryEntries.length > 0 && (
                            <details className="rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA]">
                              <summary className="cursor-pointer select-none px-3 py-1.5 text-[12px] text-[#4E5969] hover:text-[#1D2129]">
                                更多资产属性（可选，共 {secondaryEntries.length} 项）
                              </summary>
                              <div className="space-y-2.5 border-t border-[#E5E7EB] bg-white p-3">
                                {secondaryEntries.map(([k, ps]) =>
                                  renderFieldInput(
                                    k,
                                    ps,
                                    false,
                                    activeInput.bodyFields[k] || '',
                                    (v) => updateActiveInput((prev) => ({ ...prev, bodyFields: { ...prev.bodyFields, [k]: v }, bodyError: null })),
                                    ps.description,
                                    activeOp.method === 'patch',
                                  ),
                                )}
                              </div>
                            </details>
                          )}
                        </div>
                      );
                    })()}
                    {activeInput.bodyError && (
                      <div className="rounded-lg border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] text-rose-700">
                        {activeInput.bodyError}
                      </div>
                    )}
                  </div>
                )}
              </div>
            </div>

            {/* History Drawer */}
            {historyOpen && (
              <div className="border-t border-[#E5E7EB] bg-[#F5F7FA] p-3">
                <div className="mb-2 flex items-center justify-between text-[11px] font-semibold text-slate-700">
                  <span>最近调用历史（最多 {MAX_HISTORY} 条，仅内存）</span>
                  <button type="button" onClick={() => setHistory([])} className="inline-flex items-center gap-1 text-slate-500 hover:text-rose-600">
                    <Trash2 className="h-3 w-3" />清空
                  </button>
                </div>
                {history.length === 0 ? (
                  <div className="py-3 text-center text-[11px] text-slate-400">暂无调用记录</div>
                ) : (
                  <div className="max-h-40 space-y-1.5 overflow-y-auto">
                    {history.map((h) => (
                      <button
                        key={h.id}
                        type="button"
                        onClick={() => {
                          setActiveOpId(h.opId);
                          setInputsByOp((prev) => ({ ...prev, [h.opId]: h.snapshot }));
                          setResponsesByOp((prev) => ({ ...prev, [h.opId]: h.response }));
                          setRightTab('invoke');
                          setHistoryOpen(false);
                        }}
                        className="flex w-full items-center justify-between gap-2 rounded-lg border border-[#E5E7EB] bg-white px-2.5 py-1.5 text-left text-[11px] hover:border-[#0052D9]"
                      >
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5">
                            <span className="font-mono text-[10px] font-bold text-slate-600">{h.methodUpper}</span>
                            <span className="truncate font-medium text-slate-800">{h.summary}</span>
                          </div>
                          <div className="truncate font-mono text-[10px] text-slate-400">{h.url}</div>
                        </div>
                        <div className="shrink-0 text-right">
                          <span className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-semibold ${h.status < 400 ? 'bg-emerald-50 text-emerald-700' : 'bg-rose-50 text-rose-700'}`}>{h.status}</span>
                          <div className="mt-0.5 text-[10px] text-slate-400">{h.elapsedMs}ms</div>
                        </div>
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Fixed Footer (TCE square buttons) */}
            <div className="flex h-11 shrink-0 items-center gap-2 border-t border-[#E5E7EB] bg-white px-6">
              <button
                type="button"
                disabled={sending}
                onClick={() => void handleSend()}
                className="inline-flex h-8 items-center gap-1.5 rounded-[2px] bg-[#0052D9] px-4 text-[13px] font-medium text-white transition hover:bg-[#003CAB] disabled:opacity-60"
              >
                {sending && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {sending ? '调用中...' : '发起调用'}
              </button>
              <button
                type="button"
                onClick={() => setHistoryOpen((prev) => !prev)}
                className="inline-flex h-8 items-center gap-1.5 rounded-[2px] border border-[#D9D9D9] bg-white px-3 text-[13px] text-[#1D2129] hover:border-[#0052D9] hover:text-[#0052D9]"
              >
                调用历史{history.length > 0 ? ` (${history.length})` : ''}
              </button>
            </div>
          </>
        ) : null}
      </main>

      {/* Right Column: TCE Flat White Tabs */}
      <section className="flex min-h-0 min-w-0 flex-col bg-white">
        <div role="tablist" aria-label="调试结果与文档" className="flex h-11 shrink-0 items-center gap-7 border-b border-[#E5E7EB] bg-white px-6">
          {([
            { id: 'invoke', label: '在线调用' },
            { id: 'python', label: '代码示例' },
            { id: 'doc', label: '文档说明' },
          ] as const).map(({ id, label }) => {
            const selected = rightTab === id;
            return (
              <button
                key={id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setRightTab(id)}
                className={`inline-flex h-full items-center border-b-2 text-[13px] transition ${selected ? 'border-[#0052D9] font-medium text-[#0052D9]' : 'border-transparent text-[#4E5969] hover:text-[#1D2129]'}`}
              >
                {label}
              </button>
            );
          })}
        </div>

        <div className="flex-1 space-y-4 overflow-y-auto px-6 py-4">
          {activeOp && activeInput && rightTab === 'invoke' && (
            <>
              {activeOp.method !== 'get' && (
                <div className="flex items-center gap-2 rounded-[2px] bg-[#FFF4E5] px-3 py-2 text-[12px] text-[#4E5969]">
                  <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[#FA8C16]" />
                  <span>此接口会修改真实数据，点击左下角「发起调用」前请确认参数。</span>
                </div>
              )}
              {!activeResponse ? (
                <div className="space-y-3 rounded-[2px] border border-[#E5E7EB] bg-white p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="text-[12px] font-semibold text-[#1D2129]">即将发送的请求预览</span>
                    <span className="text-[11px] text-[#86909C]">填写 API Key 后点击左下角「发起调用」</span>
                  </div>
                  {requestPreview && (
                    <>
                      <div className="flex items-center gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2">
                        <span className={`shrink-0 rounded px-1.5 py-0.5 font-mono text-[10px] font-bold ring-1 ${METHOD_BADGE[activeOp.method] || ''}`}>
                          {activeOp.methodUpper}
                        </span>
                        <code className="break-all font-mono text-xs text-slate-800">{requestPreview.url}</code>
                      </div>
                      <div className="space-y-1">
                        <div className="text-[10px] font-semibold text-slate-500">请求头（Headers）</div>
                        <div className="flex flex-wrap gap-1.5">
                          {Object.entries(requestPreview.headers).map(([k, v]) => (
                            <span key={k} className="inline-flex max-w-full items-center gap-1 rounded-full bg-slate-100 px-2.5 py-0.5 text-[10px]">
                              <span className="shrink-0 font-semibold text-slate-500">{k}:</span>
                              <code className="truncate font-mono text-slate-800">{v}</code>
                            </span>
                          ))}
                        </div>
                      </div>
                      {requestPreview.bodyText && (
                        <div className="space-y-1">
                          <div className="text-[10px] font-semibold text-slate-500">请求体（JSON Body）</div>
                          <HighlightedJson
                            text={requestPreview.bodyText}
                            className="max-h-[340px] rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA] p-3 text-[#1D2129]"
                          />
                        </div>
                      )}
                    </>
                  )}
                </div>
              ) : activeResponse.error ? (
                <div className="rounded-xl border border-rose-200 bg-rose-50 px-3.5 py-3 text-xs text-rose-700">{activeResponse.error}</div>
              ) : (
                <>
                  <div className="flex flex-wrap items-center gap-2">
                    <span className={`rounded-full px-2.5 py-0.5 font-mono text-[11px] font-bold ${(activeResponse.status || 0) < 400 ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200' : 'bg-rose-50 text-rose-700 ring-1 ring-rose-200'}`}>
                      {activeResponse.status} {activeResponse.statusText}
                    </span>
                    <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                      <Clock className="h-3 w-3" />耗时 {activeResponse.elapsedMs} ms
                    </span>
                    <button
                      type="button"
                      onClick={() => void handleCopy(activeResponse.bodyText || '', 'resp')}
                      className="ml-auto inline-flex items-center gap-1 rounded-md border border-[#E5E7EB] bg-white px-2 py-1 text-[11px] font-medium text-slate-600 hover:bg-[#F5F7FA]"
                    >
                      {copiedId === 'resp' ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                      {copiedId === 'resp' ? '已复制' : '复制响应'}
                    </button>
                  </div>

                  {activeResponse.headers && Object.keys(activeResponse.headers).length > 0 && (
                    <details className="rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA] text-[11px]">
                      <summary className="cursor-pointer select-none px-3 py-1.5 text-[#4E5969] hover:text-[#1D2129]">
                        响应头（{Object.keys(activeResponse.headers).length}）
                      </summary>
                      <div className="flex flex-wrap gap-1.5 border-t border-[#E5E7EB] bg-white p-2.5">
                        {Object.entries(activeResponse.headers).map(([k, v]) => (
                          <span key={k} className="inline-flex max-w-full items-center gap-1 rounded bg-slate-100 px-2 py-0.5 text-[10px]">
                            <span className="shrink-0 font-semibold text-slate-500">{k}:</span>
                            <code className="truncate font-mono text-slate-800">{v}</code>
                          </span>
                        ))}
                      </div>
                    </details>
                  )}

                  <ErrorDiagnosisBanner status={activeResponse.status} bodyText={activeResponse.bodyText} />

                  <HighlightedJson
                    text={activeResponse.bodyText || '(空响应体)'}
                    className="max-h-[460px] rounded-[2px] border border-[#E5E7EB] bg-[#FAFAFA] p-3.5 text-[#1D2129]"
                  />
                </>
              )}
            </>
          )}

          {activeOp && activeInput && rightTab === 'python' && (
            <div className="space-y-4 text-[12px]">
              {/* TCE-style 接入方式 & 开发语言 */}
              <div className="space-y-2.5 border-b border-[#E5E7EB] pb-3.5">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="w-16 shrink-0 text-[#4E5969]">接入方式</span>
                  <div className="inline-flex">
                    {([
                      { id: 'sdk', label: '通过 SDK 接入' },
                      { id: 'http', label: '通过原生 HTTP 接入' },
                    ] as const).map((item, idx) => (
                      <button
                        key={item.id}
                        type="button"
                        onClick={() => setCodeAccessMode(item.id)}
                        className={`h-7 border px-3 text-[12px] transition ${idx === 0 ? 'rounded-l-[2px]' : '-ml-px rounded-r-[2px]'} ${
                          codeAccessMode === item.id
                            ? 'relative z-10 border-[#0052D9] bg-[#F2F6FF] font-medium text-[#0052D9]'
                            : 'border-[#D9D9D9] bg-white text-[#4E5969] hover:text-[#1D2129]'
                        }`}
                      >
                        {item.label}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-3">
                  <span className="w-16 shrink-0 text-[#4E5969]">开发语言</span>
                  <div className="inline-flex items-center gap-2">
                    <span className="inline-flex h-7 items-center rounded-[2px] border border-[#0052D9] bg-[#F2F6FF] px-3 text-[12px] font-medium text-[#0052D9]">
                      Python
                    </span>
                    <span className="text-[11px] text-[#86909C]">
                      {codeAccessMode === 'sdk' ? '推荐：内置自动重试、分页与限流退避' : '无需安装 SDK，使用标准 requests 直接调用'}
                    </span>
                  </div>
                </div>
              </div>

              {/* TCE-style 安装依赖 */}
              <div className="space-y-1.5">
                <div className="text-[12px] font-semibold text-[#1D2129]">安装依赖</div>
                <div className="flex items-center justify-between gap-2 rounded-[2px] border border-[#E5E7EB] bg-[#F7F8FA] px-3 py-2 font-mono text-[12px] text-[#1D2129]">
                  <code className="truncate">
                    {codeAccessMode === 'sdk' ? 'pip install -e sdk/python' : 'pip install requests'}
                  </code>
                  <button
                    type="button"
                    onClick={() => void handleCopy(codeAccessMode === 'sdk' ? 'pip install -e sdk/python' : 'pip install requests', 'install')}
                    className="inline-flex shrink-0 items-center gap-1 text-[11px] text-[#0052D9] hover:underline"
                  >
                    {copiedId === 'install' ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                    {copiedId === 'install' ? '已复制' : '复制'}
                  </button>
                </div>
              </div>

              {/* TCE-style 代码示例块（带行号 + 运行预览 + 复制） */}
              <div className="overflow-hidden rounded-[2px] border border-[#E5E7EB]">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#E5E7EB] bg-[#F7F8FA] px-3 py-2">
                  <span className="text-[12px] font-semibold text-[#1D2129]">
                    代码示例（{codeAccessMode === 'sdk' ? 'nexora_sdk' : 'requests'}）
                  </span>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={sending}
                      onClick={() => void handleSend(false)}
                      className="inline-flex h-7 items-center gap-1 rounded-[2px] bg-[#0052D9] px-3 text-[12px] font-medium text-white hover:bg-[#003CAB] disabled:opacity-60"
                    >
                      {sending && <Loader2 className="h-3 w-3 animate-spin" />}
                      {sending ? '运行中...' : '运行并预览输出'}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleCopy(pythonCode, 'py')}
                      className="inline-flex h-7 items-center gap-1 rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#1D2129] hover:border-[#0052D9] hover:text-[#0052D9]"
                    >
                      {copiedId === 'py' ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
                      {copiedId === 'py' ? '已复制' : '复制代码'}
                    </button>
                  </div>
                </div>
                <div className="max-h-[380px] overflow-auto bg-[#FAFAFA] font-mono text-[12px] leading-6">
                  <table className="w-full border-collapse">
                    <tbody data-testid="explorer-python-code">
                      {pythonCode.split('\n').map((line, i) => (
                        <tr key={i} className="hover:bg-[#F2F3F5]/60">
                          <td aria-hidden="true" className="w-10 select-none border-r border-[#E5E7EB] bg-[#F2F3F5] px-2.5 text-right align-top text-[11px] text-[#86909C]">
                            {i + 1}
                          </td>
                          <td className="whitespace-pre px-3 text-[#1D2129]">{highlightPythonLine(line)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Python Execution / Output Preview */}
              <div className="overflow-hidden rounded-[2px] border border-[#E5E7EB]">
                <div className="flex items-center justify-between gap-2 border-b border-[#E5E7EB] bg-[#F7F8FA] px-3 py-2">
                  <span className="text-[12px] font-semibold text-[#1D2129]">
                    {activeResponse ? '实时运行输出' : '返回结果示例'}
                  </span>
                  {activeResponse && !activeResponse.error ? (
                    <span className={`rounded-full px-2 py-0.5 font-mono text-[10px] font-semibold ${(activeResponse.status || 0) < 400 ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200' : 'bg-rose-50 text-rose-700 ring-1 ring-rose-200'}`}>
                      HTTP {activeResponse.status} · {activeResponse.elapsedMs} ms
                    </span>
                  ) : (
                    <span className="text-[11px] text-[#86909C]">点击上方「运行并预览输出」获取实时数据</span>
                  )}
                </div>
                {activeResponse?.error ? (
                  <div className="bg-rose-50 px-3 py-2.5 text-xs text-rose-700">{activeResponse.error}</div>
                ) : (
                  <HighlightedJson
                    data-testid="explorer-python-preview"
                    className="max-h-[240px] bg-white p-3 text-[#1D2129]"
                    text={
                      activeResponse
                        ? (activeResponse.bodyText || '(空响应体)')
                        : JSON.stringify(
                            activeOp.method === 'delete'
                              ? (activeOp.rawPath.includes('/assets/') ? { deleted: true, mode: 'soft', id: 'ast-001' } : { deleted: true })
                              : (activeOp.resp2xx?.schema ? buildSampleValue(doc, activeOp.resp2xx.schema, 0) : { status: 'ok' }),
                            null,
                            2,
                          )
                    }
                  />
                )}
              </div>
            </div>
          )}

          {activeOp && rightTab === 'doc' && (
            <div className="space-y-5 text-[12px] text-[#1D2129]">
              {/* 1. 接口描述 (TCE 1:1) */}
              <section className="space-y-2">
                <h4 className="border-l-[3px] border-[#0052D9] pl-2 text-[13px] font-semibold text-[#1D2129]">1. 接口描述</h4>
                <div className="space-y-1.5 pl-3 text-[12px] leading-6 text-[#4E5969]">
                  <div>
                    接口路径：<code className="rounded bg-[#F5F7FA] px-1.5 py-0.5 font-mono text-[#1D2129]">{activeOp.methodUpper} {activeOp.fullPath}</code>
                  </div>
                  {activeOp.description && <div>{activeOp.description.split('\n')[0]}</div>}
                  <div>
                    默认接口请求频率限制：<strong className="text-[#1D2129]">120 次/分钟</strong>（可在「API 客户端」自定义；响应头返回 <code className="font-mono">X-RateLimit-*</code>，超限返回 <code className="font-mono">429</code> + <code className="font-mono">Retry-After</code>）。
                  </div>
                </div>
              </section>

              {/* 2. 输入参数 (TCE 1:1) */}
              <section className="space-y-2">
                <h4 className="border-l-[3px] border-[#0052D9] pl-2 text-[13px] font-semibold text-[#1D2129]">2. 输入参数</h4>
                {activeOp.params.length === 0 && !activeOp.bodySchema ? (
                  <div className="pl-3 text-[12px] text-[#86909C]">无输入参数。</div>
                ) : (
                  <div className="space-y-3">
                    {activeOp.params.length > 0 && (
                      <div className="overflow-x-auto rounded-[2px] border border-[#E5E7EB]">
                        <table className="w-full text-left text-[11px]">
                          <thead className="bg-[#F5F7FA] text-[#4E5969]">
                            <tr>
                              <th className="px-2.5 py-2 font-medium">参数名称</th>
                              <th className="px-2.5 py-2 font-medium">必选</th>
                              <th className="px-2.5 py-2 font-medium">类型</th>
                              <th className="px-2.5 py-2 font-medium">描述</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-[#E5E7EB] bg-white">
                            {activeOp.params.map((p) => (
                              <tr key={`${p.in}-${p.name}`}>
                                <td className="px-2.5 py-2 text-[#1D2129]">
                                  {FIELD_LABEL_ZH[p.name] && <div className="font-medium">{FIELD_LABEL_ZH[p.name]}</div>}
                                  <code className="font-mono text-[10px] text-[#86909C]">{p.name} ({p.in})</code>
                                </td>
                                <td className="px-2.5 py-2 whitespace-nowrap">
                                  {p.required ? <span className="font-semibold text-rose-600">必填 *</span> : <span className="text-[#86909C]">可选</span>}
                                </td>
                                <td className="px-2.5 py-2 font-mono text-[#86909C]">{formatSchemaType(doc, p.schema).replace(/\s*\|\s*null$/, '')}</td>
                                <td className="px-2.5 py-2 leading-5 text-[#4E5969]">{hasCjk(p.description) ? p.description : (FIELD_DESC_ZH[p.name] || p.description || '-')}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                    {activeOp.bodySchema && <SchemaTable doc={doc} schema={activeOp.bodySchema} title="请求体参数（JSON）" />}
                  </div>
                )}
              </section>

              {/* 3. 输出参数 (TCE 1:1) */}
              {activeOp.resp2xx?.schema && (
                <section className="space-y-2">
                  <h4 className="border-l-[3px] border-[#0052D9] pl-2 text-[13px] font-semibold text-[#1D2129]">
                    3. 输出参数（HTTP {activeOp.resp2xx.code}）
                  </h4>
                  <SchemaTable doc={doc} schema={activeOp.resp2xx.schema} title="" />
                </section>
              )}

              {/* 4. 示例 (TCE 1:1 输入示例 + 输出示例) */}
              <section className="space-y-2">
                <h4 className="border-l-[3px] border-[#0052D9] pl-2 text-[13px] font-semibold text-[#1D2129]">4. 示例</h4>
                <div className="space-y-2.5">
                  <div className="overflow-hidden rounded-[2px] border border-[#E5E7EB]">
                    <div className="border-b border-[#E5E7EB] bg-[#F7F8FA] px-3 py-1.5 text-[11px] font-medium text-[#4E5969]">输入示例</div>
                    <pre className="overflow-x-auto bg-white p-3 font-mono text-[11px] leading-5 text-[#1D2129]">
                      <code>
                        {`${activeOp.methodUpper} ${requestPreview?.url || activeOp.fullPath}${requestPreview?.bodyText ? `\n\n${requestPreview.bodyText}` : ''}`}
                      </code>
                    </pre>
                  </div>
                  <div className="overflow-hidden rounded-[2px] border border-[#E5E7EB]">
                    <div className="border-b border-[#E5E7EB] bg-[#F7F8FA] px-3 py-1.5 text-[11px] font-medium text-[#4E5969]">输出示例</div>
                    <HighlightedJson
                      className="max-h-[220px] bg-white p-3 text-[#1D2129]"
                      text={JSON.stringify(
                        activeOp.method === 'delete'
                          ? (activeOp.rawPath.includes('/assets/') ? { deleted: true, mode: 'soft', id: 'ast-001' } : { deleted: true })
                          : (activeOp.resp2xx?.schema ? buildSampleValue(doc, activeOp.resp2xx.schema, 0) : { status: 'ok' }),
                        null,
                        2,
                      )}
                    />
                  </div>
                </div>
              </section>

              {/* 5. 错误码 (TCE 1:1) */}
              <section className="space-y-2">
                <h4 className="border-l-[3px] border-[#0052D9] pl-2 text-[13px] font-semibold text-[#1D2129]">5. 错误码</h4>
                <div className="overflow-x-auto rounded-[2px] border border-[#E5E7EB]">
                  <table className="w-full text-left text-[11px]">
                    <thead className="bg-[#F5F7FA] text-[#4E5969]">
                      <tr>
                        <th className="w-12 px-2.5 py-1.5 font-medium">HTTP</th>
                        <th className="px-2.5 py-1.5 font-medium">错误码</th>
                        <th className="px-2.5 py-1.5 font-medium">说明</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-[#E5E7EB] bg-white">
                      {COMMON_ERRORS.map((ce) => (
                        <tr key={ce.status}>
                          <td className="px-2.5 py-1.5 font-mono text-[#1D2129]">{ce.status}</td>
                          <td className="px-2.5 py-1.5 font-mono text-[10px] text-[#4E5969]">{ce.code}</td>
                          <td className="px-2.5 py-1.5 text-[#4E5969]">{ce.desc}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}
        </div>
      </section>
    </section>
  );
};

export default ApiExplorerTab;
