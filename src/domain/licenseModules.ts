export interface LicenseModuleMeta {
  key: string;
  zh: string;
  en: string;
  descZh: string;
  descEn: string;
  tier: 'base' | 'paid';
}

export const BASE_MODULE_LIST: readonly LicenseModuleMeta[] = [
  {
    key: 'cmdb',
    zh: '资产与 CMDB 台账',
    en: 'Assets & CMDB Core',
    descZh: '资产/设备/服务器台账、站点与基础凭据、基础工单、审计日志',
    descEn: 'Assets, devices, sites, basic credentials, incident tickets, and audit logs',
    tier: 'base',
  },
  {
    key: 'monitoring',
    zh: '基础监控与告警',
    en: 'Basic Monitoring & Alerts',
    descZh: '运营总览、监控大盘、SNMP 诊断、采集计划/采集器、告警中心与维护期',
    descEn: 'Overview, dashboards, SNMP diagnostics, collectors, alerts, and maintenance',
    tier: 'base',
  },
  {
    key: 'config_basic',
    zh: '基础配置备份',
    en: 'Basic Config Backup',
    descZh: '手动配置备份、配置对比、配置全文搜索',
    descEn: 'Manual config backups, config diff, and full-text config search',
    tier: 'base',
  },
  {
    key: 'terminal_basic',
    zh: '普通终端接入',
    en: 'Basic Terminal Access',
    descZh: '操作工作台普通 Web SSH、我的收藏、我的历史记录',
    descEn: 'Standard Web SSH workspace, favorites, and session history',
    tier: 'base',
  },
] as const;

export const PAID_MODULE_LIST: readonly LicenseModuleMeta[] = [
  {
    key: 'dcim',
    zh: '基础设施管理 (DCIM)',
    en: 'Infrastructure (DCIM)',
    descZh: '地理大屏、楼栋/机房 2D/3D、机柜 2D/3D 与 U 位编排、光配 ODF 与光路追溯',
    descEn: 'DCIM geo overview, 2D/3D buildings & rooms, racks, and ODF/fiber path trace',
    tier: 'paid',
  },
  {
    key: 'ai',
    zh: 'AI 智能运维中心',
    en: 'AI Operations Center',
    descZh: 'Copilot 对话、Agent 注册表、RAG 知识库、模型路由、Token 审计与安全网关',
    descEn: 'AI Copilot, agent registry, RAG knowledge base, model routing, and AI security',
    tier: 'paid',
  },
  {
    key: 'ipam',
    zh: 'IPAM 与终端定位',
    en: 'IPAM & Endpoint Locator',
    descZh: 'IP/网段规划、发现终端、IP/MAC 精准定位、IP 对账、VIP/FHRP',
    descEn: 'IP/prefix planning, discovered endpoints, IP/MAC locator, reconciliation, VIP/FHRP',
    tier: 'paid',
  },
  {
    key: 'topology',
    zh: '智能拓扑与专线诊断',
    en: 'Topology & WAN Diagnostics',
    descZh: '网络拓扑图谱、证据图谱、NPA 路径诊断与专线中心 (WAN)',
    descEn: 'Network topology graph, evidence graph, NPA path diagnostics, and WAN circuits',
    tier: 'paid',
  },
  {
    key: 'automation',
    zh: '自动化运维与配置治理',
    en: 'Automation & Config Governance',
    descZh: '定时备份策略、配置模板/漂移、合规基线、快捷批量操作、巡检与定时作业、脚本库',
    descEn: 'Backup policies, templates, drift, compliance, bulk ops, inspections, scheduled jobs',
    tier: 'paid',
  },
  {
    key: 'pam',
    zh: '堡垒机审计与凭据轮换',
    en: 'PAM Audit & Credential Rotation',
    descZh: '受控审计录像回放、审批流、JIT 临时授权、远程桌面、密码自动轮换',
    descEn: 'Privileged session recording, approvals, JIT access, remote desktop, password rotation',
    tier: 'paid',
  },
  {
    key: 'enterprise',
    zh: '企业运营与扩展',
    en: 'Enterprise Operations & API',
    descZh: 'Telemetry 推流采集、变更审批流、业务运营、容量分析与报表中心、开放平台 API',
    descEn: 'Streaming telemetry, change orders, business ops, capacity/reports, Open API',
    tier: 'paid',
  },
] as const;

export const PAID_MODULE_BY_KEY: Record<string, LicenseModuleMeta> = Object.fromEntries(
  PAID_MODULE_LIST.map((item) => [item.key, item]),
);

const ROUTE_PAID_MODULE_PREFIXES: ReadonlyArray<readonly [string, string]> = [
  ['/dcim', 'dcim'],
  ['/elevation', 'dcim'],
  ['/ai', 'ai'],
  ['/ipam', 'ipam'],
  ['/assets/nsot', 'ipam'],
  ['/nsot', 'ipam'],
  ['/monitor/topology', 'topology'],
  ['/monitor/circuits', 'topology'],
  ['/assets/diagnose', 'topology'],
  ['/automation', 'automation'],
  ['/config/schedule', 'automation'],
  ['/config/templates', 'automation'],
  ['/access/pam-audit', 'pam'],
  ['/management/credentials', 'pam'],
  ['/monitor/telemetry-management', 'enterprise'],
  ['/change-orders', 'enterprise'],
  ['/business', 'enterprise'],
  ['/management/business', 'enterprise'],
  ['/capacity', 'enterprise'],
  ['/management/open-platform', 'enterprise'],
];

const ROUTE_BASE_MODULE_PREFIXES: ReadonlyArray<readonly [string, string]> = [
  ['/monitor', 'monitoring'],
  ['/overview', 'monitoring'],
  ['/monitoring', 'monitoring'],
  ['/health', 'monitoring'],
  ['/alerts', 'monitoring'],
  ['/alert-history', 'monitoring'],
  ['/alert-rules', 'monitoring'],
  ['/maintenance', 'monitoring'],
  ['/config', 'config_basic'],
  ['/compliance', 'automation'],
  ['/reports', 'enterprise'],
  ['/access', 'terminal_basic'],
  ['/assets', 'cmdb'],
  ['/inventory', 'cmdb'],
  ['/cmdb', 'cmdb'],
  ['/tags', 'cmdb'],
  ['/tickets', 'cmdb'],
];

const ALWAYS_ALLOWED_LICENSE_PATHS = ['/management/license', '/settings/license'] as const;

const PLATFORM_ADMIN_PREFIXES = [
  '/management/audit',
  '/management/users',
  '/management/notifications',
  '/management/storage',
  '/management/platform-registry',
  '/audit',
  '/users',
] as const;

const matchPrefix = (cleanPath: string, prefix: string): boolean => (
  cleanPath === prefix || cleanPath.startsWith(`${prefix}/`)
);

export function isLicenseRecoveryPath(pathname: string): boolean {
  const clean = (pathname || '').split('?')[0].split('#')[0];
  return ALWAYS_ALLOWED_LICENSE_PATHS.some((prefix) => matchPrefix(clean, prefix));
}

export function isPlatformAdminPath(pathname: string): boolean {
  const clean = (pathname || '').split('?')[0].split('#')[0];
  return PLATFORM_ADMIN_PREFIXES.some((prefix) => matchPrefix(clean, prefix));
}

/** Return the paid module key required by a frontend SPA route, or null for Base Free routes. */
export function resolveRoutePaidModule(pathname: string): string | null {
  const clean = (pathname || '').split('?')[0].split('#')[0];
  for (const [prefix, mod] of ROUTE_PAID_MODULE_PREFIXES) {
    if (matchPrefix(clean, prefix)) {
      return mod;
    }
  }
  return null;
}

/** Return the module key (base or paid) required by a frontend SPA route, or null for platform/recovery routes. */
export function resolveRouteModule(pathname: string): string | null {
  const clean = (pathname || '').split('?')[0].split('#')[0];
  if (!clean || clean === '/' || clean === '/dashboard') return null;
  if (isLicenseRecoveryPath(clean) || isPlatformAdminPath(clean)) return null;
  const paid = resolveRoutePaidModule(clean);
  if (paid) return paid;
  for (const [prefix, mod] of ROUTE_BASE_MODULE_PREFIXES) {
    if (matchPrefix(clean, prefix)) {
      return mod;
    }
  }
  return null;
}

export function resolveFirstPermittedRoute(args: {
  hasModule: (mod: string) => boolean;
  isReadOnlyModule: (mod: string) => boolean;
  isMinimalRecovery: boolean;
  isExpiredReadonly: boolean;
  defaultDcimPath?: string | null;
}): string {
  const { hasModule, isReadOnlyModule, isMinimalRecovery, isExpiredReadonly, defaultDcimPath } = args;
  if (isMinimalRecovery) return '/management/license';
  if (isExpiredReadonly) {
    return isReadOnlyModule('cmdb') ? '/assets/dashboard' : '/management/license';
  }
  if (hasModule('monitoring')) return '/dashboard';
  if (hasModule('cmdb')) return '/assets/dashboard';
  if (hasModule('dcim')) return defaultDcimPath || '/dcim/overview';
  if (hasModule('ipam')) return '/ipam/ips';
  if (hasModule('config_basic')) return '/config/backup';
  if (hasModule('terminal_basic')) return '/access/workspace';
  if (hasModule('automation')) return '/automation/quick-ops';
  if (hasModule('ai')) return '/ai/copilot';
  return '/management/license';
}

export const OPEN_LICENSE_MODAL_EVENT = 'nexora:open-license-modal';

export function requestOpenLicenseModal(): void {
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new CustomEvent(OPEN_LICENSE_MODAL_EVENT));
  }
}

export function formatLicenseErrorMessage(code: string | null | undefined, fallback: string | null | undefined, isZh: boolean): string {
  switch (code) {
    case 'LICENSE_TRIAL_EXPIRED':
      return isZh
        ? '30 天全功能免费试用已结束，高级模块已锁定；基础免费版（限 50 台设备）仍可正常使用。'
        : '30-day full-feature trial has ended. Paid modules are locked; Basic (Free, up to 50 devices) remains active.';
    case 'LICENSE_EXPIRED':
      return isZh
        ? '商业授权已到期，系统已进入受限模式，请导入新的商业授权证书以恢复功能。'
        : 'Commercial license has expired. Import a valid commercial license to restore access.';
    case 'LICENSE_REQUIRED':
    case 'LICENSE_RECOVERY_MODE':
      return isZh
        ? '当前尚未激活有效商业授权，系统运行于最小恢复模式，请先导入离线 .lic 授权证书。'
        : 'No valid license is active. Running in minimal recovery mode; import an offline .lic certificate.';
    case 'LICENSE_EXPIRED_READONLY':
      return isZh
        ? '商业授权已到期，当前仅保留 CMDB 资产只读查询，所有写入与外部采集已暂停。'
        : 'License expired; only CMDB read-only access remains enabled.';
    case 'LICENSE_CLOCK_TAMPERED':
      return isZh
        ? '检测到系统时钟异常回拨，试用期已终止并降级为基础免费版，请导入正式商业授权。'
        : 'System clock rollback detected; trial ended and downgraded to Basic (Free) tier.';
    case 'LICENSE_TRIAL_TAMPERED':
      return isZh
        ? '试用锚点完整性校验失败，系统已降级为基础免费版，请导入正式商业授权。'
        : 'Trial anchor integrity check failed; downgraded to Basic (Free) tier.';
    case 'LICENSE_SIGNATURE_INVALID':
      return isZh ? '授权签名校验失败，请确认 .lic 文件未被修改且与本系统公钥匹配。' : 'License signature verification failed.';
    case 'LICENSE_MACHINE_MISMATCH':
      return isZh ? '授权文件绑定的机器码与本机不匹配，请使用本机机器码重新签发。' : 'License machine fingerprint does not match this host.';
    case 'LICENSE_VERSION_EXCEEDED':
      return isZh ? '当前 Nexora 版本超出该授权允许的最高版本范围。' : 'Running Nexora version exceeds license max_version.';
    case 'LICENSE_NOT_YET_VALID':
      return isZh ? '该授权尚未到达生效时间。' : 'License is not valid yet.';
    case 'LICENSE_PUBLIC_KEY_MISSING':
      return isZh ? '服务端尚未配置 Ed25519 验签公钥（NEXORA_LICENSE_PUBLIC_KEY）。' : 'License verification public key is not configured on the server.';
    case 'LICENSE_MALFORMED':
    case 'LICENSE_FORMAT_UNSUPPORTED':
    case 'LICENSE_PAYLOAD_INVALID':
      return isZh ? '授权文件格式不正确或字段缺失，请上传厂商签发的完整 .lic 文件。' : 'Malformed or unsupported license file.';
    default:
      return fallback || (isZh ? '授权未激活或校验失败' : 'License inactive or invalid');
  }
}
