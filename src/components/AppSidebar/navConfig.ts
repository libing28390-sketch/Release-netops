/**
 * Navigation configuration for AppSidebar.
 * Defines section groups, items, routes, and badge bindings.
 *
 * Paths map to the actual React Router routes used by the app.
 * Use `activeMatch` for items that should highlight across
 * multiple sub-routes (e.g. /config/backup, /config/diff).
 */
import type { NavChild, NavGroup } from './types';
import type { DcimPermissionMap } from '../../domain/dcimRoutes';
import { isLicenseRecoveryPath, resolveRouteModule } from '../../domain/licenseModules';

export const ROLE_LEVEL: Record<string, number> = { Administrator: 3, Operator: 2, Viewer: 1, };

export interface NavAccessUser { role?: string; ai_copilot_enabled?: boolean; permissions?: string[]; dcim_permissions?: DcimPermissionMap;}

export interface NavEntitlementAccess {
  hasModule: (moduleKey: string) => boolean;
  isReadOnlyModule?: (moduleKey: string) => boolean;
  isMinimalRecovery?: boolean;
}

export function isNavItemEntitled(
  item: Pick<NavChild, 'path'>,
  entitlements?: NavEntitlementAccess | null,
): boolean {
  if (!entitlements) return true;
  if (isLicenseRecoveryPath(item.path)) return true;
  if (entitlements.isMinimalRecovery) return false;
  const requiredModule = resolveRouteModule(item.path);
  if (!requiredModule) return true;
  return entitlements.hasModule(requiredModule) || Boolean(entitlements.isReadOnlyModule?.(requiredModule));
}

const DCIM_PERMISSION_BY_KEY = { 'dcim.overview.view': 'overview', 'dcim.rooms.view': 'rooms', 'dcim.racks.view': 'racks', 'dcim.odf.view': 'odf', } as const;

export function resolveDcimPermissions(
  userRole?: string,
  currentUser?: NavAccessUser | null,
): DcimPermissionMap {
  const effectiveRole = userRole ?? currentUser?.role ?? '';
  const userLvl = ROLE_LEVEL[effectiveRole] ?? 0;
  const customPermissions = Array.isArray(currentUser?.permissions) ? currentUser.permissions : [];
  if (currentUser?.dcim_permissions && typeof currentUser.dcim_permissions === 'object') {
    return {
      overview: Boolean(currentUser.dcim_permissions.overview),
      rooms: Boolean(currentUser.dcim_permissions.rooms),
      racks: Boolean(currentUser.dcim_permissions.racks),
      odf: Boolean(currentUser.dcim_permissions.odf),
    };
  }
  if (customPermissions.includes('dcim.none')) {
    return { overview: false, rooms: false, racks: false, odf: false };
  }
  const hasExplicitDcimGrants = customPermissions.some((perm) => perm.startsWith('dcim.'));
  if (hasExplicitDcimGrants) {
    const allowAll = customPermissions.includes('dcim.*');
    return {
      overview: allowAll || customPermissions.includes('dcim.overview.view'),
      rooms: allowAll || customPermissions.includes('dcim.rooms.view'),
      racks: allowAll || customPermissions.includes('dcim.racks.view'),
      odf: allowAll || customPermissions.includes('dcim.odf.view'),
    };
  }
  const canViewByRole = userLvl >= ROLE_LEVEL.Viewer;
  return { overview: canViewByRole, rooms: canViewByRole, racks: canViewByRole, odf: canViewByRole, };
}

export function hasAnyDcimPermission(perms: DcimPermissionMap): boolean {
  return Boolean(perms.overview || perms.rooms || perms.racks || perms.odf);
}

export function canViewNavItem(
  item: Pick<NavChild, 'requiredRole' | 'requiredPermission'> & { path?: string },
  userRole?: string,
  currentUser?: NavAccessUser | null,
  entitlements?: NavEntitlementAccess | null,
): boolean {
  if (entitlements && item.path && !isNavItemEntitled({ path: item.path }, entitlements)) {
    return false;
  }
  const effectiveRole = userRole ?? currentUser?.role ?? '';
  const userLvl = ROLE_LEVEL[effectiveRole] ?? 0;
  if (item.requiredPermission && item.requiredPermission in DCIM_PERMISSION_BY_KEY) {
    const key = DCIM_PERMISSION_BY_KEY[item.requiredPermission as keyof typeof DCIM_PERMISSION_BY_KEY];
    const dcimPerms = resolveDcimPermissions(userRole, currentUser);
    return Boolean(dcimPerms[key]);
  }
  if (item.requiredRole && userLvl < (ROLE_LEVEL[item.requiredRole] ?? 99)) {
    return false;
  }
  if (!item.requiredPermission) return true;
  const customPermissions = Array.isArray(currentUser?.permissions) ? currentUser.permissions : [];
  if (customPermissions.includes(item.requiredPermission)) return true;
  if (item.requiredPermission === 'ai.copilot.use') {
    return ( userLvl >= ROLE_LEVEL.Operator || (effectiveRole === 'Viewer' && currentUser?.ai_copilot_enabled === true) );
  }
  return false;
}

export const navConfig: NavGroup[] = [
  {
    id: 'realtime',
    label: '实时监控',
    labelEn: 'REAL-TIME',
    icon: 'Activity',
    badge: 'monitoring',
    children: [
      { id: 'dashboard',         label: '运营总览',   labelEn: 'Overview',          path: '/monitor/overview',    icon: 'LayoutDashboard' },
      { id: 'monitoring-dashboards', label: '监控大盘', labelEn: 'Monitoring Dashboards', path: '/monitor/dashboards', icon: 'BarChart2' },
      { id: 'wan-circuits', label: '专线中心', labelEn: 'WAN Circuits', path: '/monitor/circuits', activeMatch: '/monitor/circuits', icon: 'Globe' },
      { id: 'snmp-walk', label: 'SNMP 诊断', labelEn: 'SNMP Diagnostics', path: '/monitor/snmp-walk', icon: 'Search', requiredRole: 'Operator' },
      {
        id: 'monitoring-reports',
        label: '监控报表',
        labelEn: 'Monitoring Reports',
        path: '/monitor/reports/interfaces',
        activeMatch: '/monitor/reports',
        icon: 'FileSpreadsheet',
        children: [
          { id: 'reports-interfaces', label: '全网接口流量与利用率', labelEn: 'Interface Traffic & Util', path: '/monitor/reports/interfaces', icon: 'Activity' },
          { id: 'reports-devices',    label: '网络设备运行与资源',   labelEn: 'Device Load & Resources', path: '/monitor/reports/devices',    icon: 'Server' },
          { id: 'reports-outbound',   label: '互联网出口与 WAN 链路', labelEn: 'Outbound & WAN Probes',   path: '/monitor/reports/outbound',   icon: 'Globe' },
        ],
      },
      { id: 'monitoring-plans', label: '采集计划', labelEn: 'Collection Plans', path: '/monitor/collection-plans', icon: 'ClipboardList', requiredRole: 'Viewer' },
      { id: 'monitoring-collectors', label: '采集器管理', labelEn: 'Collectors', path: '/monitor/collectors', icon: 'CloudCog', requiredRole: 'Operator' },
      {
        id: 'telemetry-management',
        label: 'Telemetry 采集',
        labelEn: 'Telemetry Collection',
        path: '/monitor/telemetry-management/onboarding',
        activeMatch: '/monitor/telemetry-management',
        icon: 'Activity',
        children: [
          {id: 'telemetry-onboarding', label: '快速开通与 CLI', labelEn: 'Quick Onboarding & CLI', path: '/monitor/telemetry-management/onboarding', icon: 'Terminal',},
          {id: 'telemetry-subscriptions', label: '订阅管理与推流', labelEn: 'Subscriptions & Simulation', path: '/monitor/telemetry-management/subscriptions', icon: 'Activity',},
          {id: 'telemetry-protocols', label: '内置协议与型号库', labelEn: 'Protocols & Model Matrix', path: '/monitor/telemetry-management/protocols', icon: 'ShieldCheck',},
          {id: 'telemetry-capacity', label: '采集器与容量', labelEn: 'Collector & Capacity', path: '/monitor/telemetry-management/capacity', icon: 'CloudCog',},
        ],
      },
      { id: 'topology',          label: '网络拓扑',  labelEn: 'Topology',          path: '/monitor/topology',    icon: 'Network' },
    ],
  },
  {
    id: 'terminal-access',
    label: '终端接入',
    labelEn: 'TERMINAL ACCESS',
    icon: 'Terminal',
    children: [
      { id: 'access-center',    label: '操作工作台',   labelEn: 'Operation Workspace', path: '/access/workspace',  icon: 'Terminal' },
      { id: 'access-favorites', label: '我的收藏',     labelEn: 'My Favorites',         path: '/access/favorites',  icon: 'Star' },
      { id: 'access-history',   label: '我的历史记录', labelEn: 'My History',           path: '/access/history',    icon: 'History' },
      { id: 'pam-audit',        label: '受控审计',     labelEn: 'PAM Audit',             path: '/access/pam-audit',   icon: 'ShieldCheck', requiredRole: 'Administrator' },
    ],
  },
  {
    id: 'alerts',
    label: '告警处置',
    labelEn: 'ALERTS',
    icon: 'Bell',
    children: [
      { id: 'alert-desk',    label: '告警中心', labelEn: 'Alert Center',  path: '/alerts/desk',         icon: 'Bell' },
      { id: 'alert-history', label: '历史告警', labelEn: 'Alert History', path: '/alerts/history',  icon: 'History' },
      { id: 'alert-rules',   label: '告警规则', labelEn: 'Alert Rules',   path: '/alerts/rules',    icon: 'SlidersHorizontal', requiredRole: 'Viewer' },
      { id: 'maintenance',   label: '维护期',   labelEn: 'Maintenance',   path: '/alerts/maintenance',    icon: 'Wrench', requiredRole: 'Viewer' },
    ],
  },
  {
    id: 'assets-config',
    label: '资产与配置',
    labelEn: 'ASSETS & CONFIG',
    icon: 'Server',
    children: [
      { id: 'assets',     label: '资产管理',    labelEn: 'Assets',          path: '/assets/dashboard',   icon: 'Package' },
      { id: 'devices',    label: '网络设备',    labelEn: 'Network Devices', path: '/assets/network-devices', icon: 'Router' },
      { id: 'servers',    label: '服务器',      labelEn: 'Servers',         path: '/assets/servers',     icon: 'Server' },
      { id: 'dumb-devices', label: '哑设备',    labelEn: 'Dumb Devices',    path: '/assets/dumb-devices', icon: 'Cpu' },
      { id: 'path-diagnose', label: 'NPA 智能路径诊断', labelEn: 'NPA Path Diagnostics', path: '/assets/diagnose', icon: 'ShieldAlert' },
      { id: 'nsot',          label: '网络事实库',      labelEn: 'Network Facts (NSOT)', path: '/assets/nsot',     icon: 'Database' },
      { id: 'tags',       label: '标签管理',    labelEn: 'Tags',            path: '/assets/tags',        icon: 'Tag' },
    ],
  },
  {
    id: 'dcim-group',
    label: '基础设施管理',
    labelEn: 'DCIM',
    icon: 'Building2',
    children: [
      { id: 'dcim-overview', label: '资源总览', labelEn: 'Overview', path: '/dcim/overview', activeMatch: '/dcim/overview', icon: 'LayoutDashboard', requiredRole: 'Viewer', requiredPermission: 'dcim.overview.view' },
      { id: 'dcim-rooms',    label: '机房管理', labelEn: 'Rooms',    path: '/dcim/rooms',    activeMatch: '/dcim/rooms',    icon: 'Building2',       requiredRole: 'Viewer', requiredPermission: 'dcim.rooms.view' },
      { id: 'dcim-racks',    label: '机柜管理', labelEn: 'Racks',    path: '/dcim/racks',    activeMatch: '/dcim/racks',    icon: 'Columns3',        requiredRole: 'Viewer', requiredPermission: 'dcim.racks.view' },
      { id: 'dcim-odf',      label: '光配管理', labelEn: 'ODF',      path: '/dcim/odf',      activeMatch: '/dcim/odf',      icon: 'Cable',           requiredRole: 'Viewer', requiredPermission: 'dcim.odf.view' },
    ],
  },
  {
    id: 'cmdb-group',
    label: 'CMDB基础数据',
    labelEn: 'CMDB Core',
    icon: 'Database',
    children: [
      { id: 'cmdb-assets',      label: '资产与设备',  labelEn: 'Assets & Devices',  path: '/cmdb/assets',      activeMatch: '/cmdb/assets,/cmdb/devices,/cmdb/resources', icon: 'Server',    requiredRole: 'Viewer' },
      { id: 'cmdb-credentials', label: '凭据中心',    labelEn: 'Credentials',       path: '/cmdb/credentials', icon: 'Key',                                                             requiredRole: 'Operator' },
      { id: 'cmdb-sites',       label: '站点管理',    labelEn: 'Sites',             path: '/cmdb/sites',       icon: 'Building2',                                                       requiredRole: 'Viewer' },
      { id: 'cmdb-vlans',       label: 'VLAN 与业务', labelEn: 'VLANs & Business',  path: '/cmdb/vlans',       activeMatch: '/cmdb/vlans,/cmdb/vlan-business',            icon: 'Layers',    requiredRole: 'Viewer' },
      { id: 'cmdb-interfaces',  label: '接口与 VRF',  labelEn: 'Interfaces & VRF',  path: '/cmdb/interfaces',  activeMatch: '/cmdb/interfaces,/cmdb/vrfs',                icon: 'Network',   requiredRole: 'Viewer' },
    ],
  },
  {
    id: 'ipam-group',
    label: 'IPAM',
    labelEn: 'IPAM',
    icon: 'Globe',
    children: [
      {
        id: 'ipam-workbench',
        label: '地址空间',
        labelEn: 'Address Space',
        path: '/ipam/ips',
        activeMatch: '/ipam/ips,/ipam/prefixes',
        icon: 'Activity',
        children: [
          { id: 'ipam-ips', label: 'IP 地址', labelEn: 'IP Addresses', path: '/ipam/ips', icon: 'Globe' },
          { id: 'ipam-prefixes', label: '网段规划', labelEn: 'Prefixes', path: '/ipam/prefixes', icon: 'Globe' },
        ],
      },
      {
        id: 'ipam-terminal-tools',
        label: '终端与定位',
        labelEn: 'Endpoints & Location',
        path: '/ipam/endpoints',
        activeMatch: '/ipam/endpoints,/ipam/locate',
        icon: 'Terminal',
        children: [
          { id: 'ipam-endpoints', label: '发现终端', labelEn: 'Discovered Endpoints', path: '/ipam/endpoints', icon: 'Terminal' },
          { id: 'ipam-locate', label: 'IP 定位', labelEn: 'IP Locator', path: '/ipam/locate', icon: 'Globe' },
        ],
      },
      { id: 'ipam-reconciliation', label: '异常治理', labelEn: 'Reconciliation', path: '/ipam/reconciliation', icon: 'ClipboardList' },
      { id: 'ipam-utilization', label: '容量分析', labelEn: 'Capacity', path: '/ipam/utilization', icon: 'BarChart2' },
      {
        id: 'ipam-address-space',
        label: '高级配置',
        labelEn: 'Advanced',
        path: '/ipam/vips',
        activeMatch: '/ipam/pools,/ipam/dhcp,/ipam/vips,/ipam/routing-contexts,/ipam/fhrp,/ipam/resources',
        icon: 'Layers',
        children: [
          { id: 'ipam-pools', label: '地址池', labelEn: 'Address Pools', path: '/ipam/pools', icon: 'Layers' },
          { id: 'ipam-dhcp', label: 'DHCP 租约', labelEn: 'DHCP Leases', path: '/ipam/dhcp', icon: 'Network' },
          { id: 'ipam-vips', label: 'VIP 虚地址', labelEn: 'VIPs', path: '/ipam/vips', icon: 'ShieldCheck' },
          { id: 'ipam-fhrp', label: 'FHRP 与 Anycast', labelEn: 'FHRP & Anycast', path: '/ipam/fhrp', icon: 'ShieldCheck' },
          { id: 'ipam-routing-contexts', label: '设备上下文映射', labelEn: 'Device Context Mappings', path: '/ipam/routing-contexts', icon: 'Network' },
          { id: 'ipam-resources', label: '扩展台账', labelEn: 'Extended Models', path: '/ipam/resources', icon: 'Layers' },
        ],
      },
    ]
  },
  {
    id: 'config-mgmt',
    label: '配置管理',
    labelEn: 'CONFIG',
    icon: 'FileText',
    children: [
      { id: 'config-backup',   label: '备份中心', labelEn: 'Backup Center',   path: '/config/backup',    icon: 'Archive' },
      { id: 'config-schedule', label: '备份计划', labelEn: 'Backup Schedule', path: '/config/schedule',  icon: 'CalendarClock', requiredRole: 'Viewer' },
      { id: 'config-diff',     label: '配置对比', labelEn: 'Config Diff',     path: '/config/diff',      icon: 'GitCompare' },
      { id: 'config-search',   label: '配置搜索', labelEn: 'Config Search',   path: '/config/search',    icon: 'Search' },
      { id: 'configuration',   label: '配置模板', labelEn: 'Templates',       path: '/config/templates', icon: 'FileCode2', requiredRole: 'Viewer' },
    ],
  },
  {
    id: 'automation',
    label: '自动化',
    labelEn: 'AUTOMATION',
    icon: 'Zap',
    children: [
      { id: 'auto-exec',           label: '快捷操作',   labelEn: 'Quick Operations',     path: '/automation/quick-ops', activeMatch: '/automation/quick-ops,/automation/tasks,/automation/execute,/automation/playbooks,/automation/scenarios', icon: 'Zap' },
      { id: 'inspection',          label: '巡检概览',   labelEn: 'Inspection Overview',  path: '/automation/inspections',          icon: 'ClipboardCheck' },
      { id: 'inspection-records',  label: '巡检记录',   labelEn: 'Inspection Records',   path: '/automation/records',              icon: 'FileSearch' },
      { id: 'exec-schedule',       label: '执行计划',   labelEn: 'Execution Schedules',  path: '/automation/schedules',            icon: 'CalendarClock', requiredRole: 'Operator' },
      { id: 'exec-history',        label: '执行历史',   labelEn: 'Execution History',    path: '/automation/history',             icon: 'History' },
      { id: 'scheduled-jobs',      label: '定时作业',   labelEn: 'Scheduled Jobs',       path: '/automation/scheduled-jobs',      icon: 'Timer', requiredRole: 'Operator' },
      { id: 'inspection-metrics',  label: '巡检指标',   labelEn: 'Inspection Metrics',   path: '/automation/metrics',             icon: 'BarChart2' },
      { id: 'textfsm-templates',   label: '解析模板',   labelEn: 'Parse Templates',      path: '/automation/textfsm',             icon: 'FileCode2', requiredRole: 'Operator' },
      {
        id: 'scripts',
        label: '操作管理',
        labelEn: 'Operations',
        path: '/automation/scripts/network',
        activeMatch: '/automation/scripts',
        icon: 'Code2',
        requiredRole: 'Operator',
        children: [
          { id: 'script-network', label: '网络设备脚本', labelEn: 'Network device scripts', path: '/automation/scripts/network', icon: 'Network', requiredRole: 'Operator' },
          { id: 'script-server', label: '服务器脚本', labelEn: 'Server scripts', path: '/automation/scripts/server', icon: 'Server', requiredRole: 'Operator' },
        ],
      },
    ],
  },
  {
    id: 'tickets',
    label: '工单管理',
    labelEn: 'TICKETS',
    icon: 'ClipboardList',
    children: [
      { id: 'incident-tickets', label: '故障与服务', labelEn: 'Incidents & requests', path: '/tickets', icon: 'Activity' },
      { id: 'new-order',       label: '新建工单', labelEn: 'New Order',       path: '/change-orders/new',         icon: 'PlusCircle' },
      { id: 'my-todo',         label: '个人待办', labelEn: 'My Todo',         path: '/change-orders/my-todo',     icon: 'Inbox' },
      { id: 'group-todo',      label: '组内待办', labelEn: 'Group Todo',      path: '/change-orders/group-todo',  icon: 'Users' },
      { id: 'my-participated', label: '我参与的', labelEn: 'My Participated', path: '/change-orders/participated', icon: 'UserCheck' },
      { id: 'my-focus',        label: '我的关注', labelEn: 'My Focus',        path: '/change-orders/focus',       icon: 'Star' },
      { id: 'change-orders',   label: '全部变更单', labelEn: 'All Change Orders', path: '/change-orders/all',       icon: 'ClipboardList' },
      { id: 'my-drafts',       label: '草稿箱',   labelEn: 'Drafts',          path: '/change-orders/drafts',      icon: 'FileEdit' },
    ],
  },
  {
    id: 'business-ops',
    label: '业务运营',
    labelEn: 'BUSINESS',
    icon: 'Briefcase',
    children: [
      { id: 'business-workbench', label: '业务工作台', labelEn: 'Workbench', path: '/business/workbench', icon: 'LayoutDashboard', requiredRole: 'Operator' },
      { id: 'business-checks', label: '资源核查', labelEn: 'Resource Checks', path: '/business/resource-checks', icon: 'ClipboardCheck', requiredRole: 'Operator' },
      { id: 'business-activations', label: '开通实施', labelEn: 'Activations', path: '/business/activations', icon: 'Rocket', requiredRole: 'Operator' },
      { id: 'business-ownership', label: '业务归属', labelEn: 'Ownership', path: '/business/ownership', activeMatch: '/business/ownership,/management/business', icon: 'UserCheck', requiredRole: 'Administrator' },
      { id: 'business-customers', label: '客户管理', labelEn: 'Customers', path: '/business/customers', icon: 'Building2', requiredRole: 'Administrator' },
      { id: 'business-settings', label: '流程配置', labelEn: 'Workflow Settings', path: '/business/settings', icon: 'Settings', requiredRole: 'Administrator' },
    ],
  },
  {
    id: 'capacity',
    label: '容量与报表',
    labelEn: 'CAPACITY',
    icon: 'BarChart2',
    children: [
      { id: 'capacity', label: '容量分析', labelEn: 'Capacity', path: '/capacity/analysis', icon: 'TrendingUp' },
      { id: 'reports',  label: '报表中心', labelEn: 'Reports',  path: '/capacity/reports',  icon: 'BarChart3' },
    ],
  },
  {
    id: 'ai-center-group',
    label: 'AI 中心',
    labelEn: 'AI CENTER',
    icon: 'BrainCircuit',
    children: [
      // 基础设施
      { id: 'ai-providers',  label: 'Provider 供应商', labelEn: 'Providers',    path: '/ai/providers', activeMatch: '/ai/center,/ai/providers', icon: 'Plug', requiredRole: 'Administrator', groupLabel: '基础设施', groupLabelEn: 'Infrastructure' },
      { id: 'ai-models',     label: '模型与路由',     labelEn: 'Models & Routing', path: '/ai/models', icon: 'Cpu', requiredRole: 'Administrator' },
      { id: 'ai-health',     label: '健康与 SLA',     labelEn: 'Health & SLA', path: '/ai/health',      icon: 'HeartPulse', requiredRole: 'Administrator' },
      // 应用
      { id: 'ai-copilot',    label: 'Copilot 对话',   labelEn: 'Copilot',      path: '/ai/copilot',    icon: 'MessageSquare', requiredPermission: 'ai.copilot.use', groupLabel: '应用', groupLabelEn: 'Applications' },
      { id: 'ai-agents',     label: 'Agent 注册表',    labelEn: 'Agents',       path: '/ai/agents',     icon: 'Bot', requiredRole: 'Administrator' },
      { id: 'ai-prompts',    label: 'Prompt 提示词',   labelEn: 'Prompts',      path: '/ai/prompts',    icon: 'FileCode2', requiredRole: 'Administrator' },
      // 知识
      { id: 'ai-knowledge',  label: '知识库管理',      labelEn: 'Knowledge',    path: '/ai/knowledge',  icon: 'BookOpen', requiredRole: 'Administrator', groupLabel: '知识', groupLabelEn: 'Knowledge' },
      { id: 'ai-retrieval-test', label: '检索测试', labelEn: 'Retrieval Test', path: '/ai/retrieval-test', icon: 'SearchCheck', requiredRole: 'Administrator' },
      { id: 'ai-catalog',    label: '产品目录',        labelEn: 'Product Catalog', path: '/ai/catalog', icon: 'Package', requiredRole: 'Administrator' },
      // 治理
      { id: 'ai-governance', label: '变更治理',       labelEn: 'Governance',   path: '/ai/governance', icon: 'GitPullRequest', requiredRole: 'Administrator', groupLabel: '治理', groupLabelEn: 'Governance' },
      { id: 'ai-usage',      label: 'Token 统计审计',  labelEn: 'Token Usage',  path: '/ai/usage',      icon: 'Coins', requiredRole: 'Administrator' },
      { id: 'ai-security',   label: 'AI 安全网关',     labelEn: 'AI Security',  path: '/ai/security',   icon: 'ShieldCheck', requiredRole: 'Administrator' },
    ],
  },
  {
    id: 'management',
    label: '平台管理',
    labelEn: 'MANAGEMENT',
    section: true,
    children: [
      { id: 'audit',        label: '审计日志', labelEn: 'Audit Logs',        icon: 'Clock',  path: '/management/audit',       requiredRole: 'Administrator' },
      { id: 'users',        label: '用户管理', labelEn: 'Users',             icon: 'User',   path: '/management/users',       requiredRole: 'Administrator' },
      { id: 'credentials',  label: '凭据轮换', labelEn: 'Password Rotation', icon: 'Key',    path: '/management/credentials', requiredRole: 'Administrator' },
      { id: 'email-settings', label: '邮件通知', labelEn: 'Email Notifications', icon: 'Bell', path: '/management/notifications', requiredRole: 'Administrator' },
      { id: 'open-platform',  label: '开放平台', labelEn: 'Open Platform',       icon: 'Plug', path: '/management/open-platform', requiredRole: 'Administrator' },
      { id: 'license',        label: '授权管理', labelEn: 'License Management',  icon: 'ShieldCheck', path: '/management/license', requiredRole: 'Viewer' },
      {
        id: 'storage',
        label: '对象存储',
        labelEn: 'Object Storage',
        icon: 'CloudCog',
        path: '/management/storage',
        requiredRole: 'Administrator',
        children: [
          { id: 'storage-settings', label: '存储配置', labelEn: 'Storage Settings', icon: 'Settings', path: '/management/storage', requiredRole: 'Administrator' },
          { id: 'storage-files', label: '文件浏览', labelEn: 'File Browser', icon: 'FolderOpen', path: '/management/storage/files', requiredRole: 'Administrator' },
        ],
      },
    ],
  },
];

