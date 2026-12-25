import { useMemo } from 'react';
import type { Language } from '../i18n.tsx';

interface UsePageTitleArgs {
  activeTab: string;
  automationPage: string;
  configPage: string;
  inventorySubPage: string;
  changeOrderPage: string;
  ipamPage: string;
  cmdbPage?: string;
  dcimPage?: string;
  dcimSubView?: string;
  language: Language;
  t: (key: string) => string;
}

/**
 * Resolves the human-readable page title for the current tab/sub-tab combination.
 * Extracted from App.tsx to keep the entry point focused on layout composition.
 */
export const usePageTitle = ({
  activeTab,
  automationPage,
  configPage,
  inventorySubPage,
  changeOrderPage,
  ipamPage,
  cmdbPage,
  dcimPage,
  dcimSubView,
  language,
  t,
}: UsePageTitleArgs): string => {
  return useMemo(() => {
    if (activeTab === 'automation') {
      const map: Record<string, string> = {
        execute: t('directExecution'),
        scenarios: t('scenarioLibrary'),
        history: t('executionHistory'),
        inspection: language === 'zh' ? '巡检概览' : 'Inspection Overview',
        'inspection-records': language === 'zh' ? '巡检记录' : 'Inspection Records',
        schedule: language === 'zh' ? '执行计划' : 'Execution Schedules',
        'schedule-history': language === 'zh' ? '执行历史' : 'Execution History',
        'scheduled-jobs': language === 'zh' ? '定时作业' : 'Scheduled Jobs',
        metrics: language === 'zh' ? '巡检指标' : 'Inspection Metrics',
        scripts: language === 'zh' ? '脚本管理' : 'Script Management',
        nsot: language === 'zh' ? 'NSOT 采集目录' : 'NSOT Collection Catalog',
        'textfsm-templates': language === 'zh' ? 'TextFSM 解析模板' : 'TextFSM Parse Templates',
        'textfsm-registry': language === 'zh' ? 'TextFSM 解析模板' : 'TextFSM Parse Templates',
      };
      return map[automationPage] || automationPage;
    }
    if (activeTab === 'config') {
      const map: Record<string, string> = {
        backup: t('backupHistory'),
        diff: t('diffCompare'),
        search: t('configSearchTab'),
        schedule: language === 'zh' ? '备份计划' : 'Backup Schedule',
        drift: language === 'zh' ? '配置漂移' : 'Config Drift',
        templates: language === 'zh' ? '配置管理' : 'Config Management',
      };
      return map[configPage] || configPage;
    }
    if (activeTab === 'inventory') {
      const map: Record<string, string> = {
        devices: t('deviceList'),
        servers: language === 'zh' ? '服务器' : 'Servers',
        'dumb-devices': language === 'zh' ? '哑设备' : 'Dumb Devices',
      };
      return map[inventorySubPage] || inventorySubPage;
    }
    if (activeTab.startsWith('ai-')) {
      const map: Record<string, string> = {
        'ai-providers': language === 'zh' ? 'AI Provider 供应商' : 'AI Providers',
        'ai-models': language === 'zh' ? 'AI 模型与路由' : 'AI Models & Routes',
        'ai-health': language === 'zh' ? 'AI 健康与 SLA' : 'AI Health & SLA',
        'ai-prompts': language === 'zh' ? 'AI Prompt 提示词' : 'AI Prompts',
        'ai-copilot': language === 'zh' ? 'AI Copilot 对话' : 'AI Copilot',
        'ai-agents': language === 'zh' ? 'AI Agent 注册表' : 'AI Agents',
        'ai-knowledge': language === 'zh' ? 'AI 知识库' : 'AI Knowledge',
        'ai-governance': language === 'zh' ? 'AI 变更治理' : 'AI Governance',
        'ai-usage': language === 'zh' ? 'AI Token 统计审计' : 'AI Token Usage',
        'ai-security': language === 'zh' ? 'AI 安全网关' : 'AI Security Gateway',
      };
      return map[activeTab] || (language === 'zh' ? 'AI 中心' : 'AI Center');
    }
    if (activeTab.startsWith('business-')) {
      const map: Record<string, string> = {
        'business-workbench': language === 'zh' ? '业务工作台' : 'Business Workbench',
        'business-checks': language === 'zh' ? '资源核查' : 'Resource Checks',
        'business-activations': language === 'zh' ? '开通实施' : 'Activations',
        'business-ownership': language === 'zh' ? '业务归属' : 'Business Ownership',
        'business-customers': language === 'zh' ? '客户管理' : 'Customers',
        'business-settings': language === 'zh' ? '流程配置' : 'Workflow Settings',
      };
      return map[activeTab] || (language === 'zh' ? '业务运营' : 'Business Operations');
    }
    if (activeTab === 'users') return t('userManagement');
    if (activeTab === 'tickets') return language === 'zh' ? '故障与服务工单' : 'Incidents & service requests';
    if (activeTab === 'storage') return language === 'zh' ? '存储配置' : 'Storage Settings';
    if (activeTab === 'storage-files') return language === 'zh' ? '文件浏览' : 'File Browser';
    if (activeTab === 'email-settings') return language === 'zh' ? '邮件通知' : 'Email Notifications';
    if (activeTab === 'open-platform') return language === 'zh' ? '开放平台' : 'Open Platform';
    if (activeTab === 'license') return language === 'zh' ? '授权管理' : 'License Management';
    if (activeTab === 'platform-registry') return language === 'zh' ? '平台注册' : 'Platform Registry';
    if (activeTab === 'snmp-metric-templates') return language === 'zh' ? 'LibreNMS 采集规则' : 'LibreNMS Collection Rules';
    if (activeTab === 'snmp-walk') return language === 'zh' ? 'SNMP 诊断' : 'SNMP Diagnostics';
    if (activeTab === 'alerts') return language === 'zh' ? '告警信息' : 'Alert Desk';
    if (activeTab === 'alert-history') return language === 'zh' ? '历史告警' : 'Alert History';
    if (activeTab === 'alert-rules') return language === 'zh' ? '告警规则' : 'Alert Rules';
    if (activeTab === 'maintenance') return language === 'zh' ? '维护期' : 'Maintenance';
    if (activeTab === 'history' || activeTab === 'audit') return t('auditLogs');
    if (activeTab === 'reports') return language === 'zh' ? '报表中心' : 'Reports';
    if (activeTab === 'capacity') return language === 'zh' ? '容量规划' : 'Capacity Planning';
    if (activeTab === 'ipam') {
      const map: Record<string, string> = {
        locate: language === 'zh' ? 'IP 定位' : 'IP Locator',
        prefixes: language === 'zh' ? '网段规划' : 'Prefixes',
        ips: language === 'zh' ? 'IP 地址' : 'IP Address Management',
        endpoints: language === 'zh' ? '发现终端' : 'Discovered Endpoints',
        pools: language === 'zh' ? '地址池' : 'IP Pool Management',
        vips: language === 'zh' ? 'VIP管理' : 'VIP Management',
        dhcp: language === 'zh' ? 'DHCP租约' : 'DHCP Leases',
        utilization: language === 'zh' ? '容量分析' : 'Capacity',
        reconciliation: language === 'zh' ? '异常治理' : 'Reconciliation',
        fhrp: language === 'zh' ? 'FHRP 与 Anycast' : 'FHRP & Anycast',
        'routing-contexts': language === 'zh' ? '设备上下文映射' : 'Device Context Mappings',
        resources: language === 'zh' ? '扩展台账' : 'Extended Models',
      };
      return map[ipamPage] || 'IPAM';
    }
    if (activeTab === 'dcim') {
      if (dcimSubView === 'invalid') {
        return language === 'zh' ? '无效路径 · 基础设施管理' : 'Invalid Route · DCIM';
      }
      if (dcimSubView === 'map') {
        return language === 'zh' ? '分布地图 · 资源总览' : 'Distribution Map · DCIM Overview';
      }
      if (dcimSubView === 'globe') {
        return language === 'zh' ? '3D 地球仪 · 资源总览' : '3D Globe · DCIM Overview';
      }
      if (dcimSubView === 'buildings' || dcimSubView === 'building-detail') {
        return language === 'zh' ? '楼栋空间 · 机房管理' : 'Buildings · Room Management';
      }
      if (dcimSubView === 'room-layout') {
        return language === 'zh' ? '2D 机房平面布局 · 机房管理' : '2D Room Layout · Room Management';
      }
      if (dcimSubView === 'room-scene') {
        return language === 'zh' ? '3D 机房孪生 · 机房管理' : '3D Room Twin · Room Management';
      }
      if (dcimSubView === 'rack-elevation') {
        return language === 'zh' ? '2D 正反面板 · 机柜管理' : '2D Rack Elevation · Rack Management';
      }
      if (dcimSubView === 'rack-scene') {
        return language === 'zh' ? '单柜 3D · 机柜管理' : 'Single Rack 3D · Rack Management';
      }
      const map: Record<string, string> = {
        overview: language === 'zh' ? '资源总览' : 'DCIM Overview',
        rooms: language === 'zh' ? '机房管理' : 'Room Management',
        racks: language === 'zh' ? '机柜管理' : 'Rack Management',
        odf: language === 'zh' ? '光配管理' : 'ODF Management',
      };
      return map[dcimPage || ''] || (language === 'zh' ? '基础设施管理' : 'DCIM');
    }
    if (activeTab === 'cmdb') {
      const map: Record<string, string> = {
        credentials: language === 'zh' ? '凭据中心' : 'Credentials',
        assets: language === 'zh' ? '资产与设备' : 'Assets & Devices',
        devices: language === 'zh' ? '资产与设备' : 'Assets & Devices',
        resources: language === 'zh' ? '资产与设备' : 'Assets & Devices',
        sites: language === 'zh' ? '站点管理' : 'Sites',
        vlans: language === 'zh' ? 'VLAN 与业务' : 'VLANs & Business',
        'vlan-business': language === 'zh' ? 'VLAN 与业务' : 'VLANs & Business',
        interfaces: language === 'zh' ? '接口与 VRF' : 'Interfaces & VRF',
        vrfs: language === 'zh' ? '接口与 VRF' : 'Interfaces & VRF',
      };
      return map[cmdbPage || ''] || (language === 'zh' ? 'CMDB 基础数据' : 'CMDB Core Data');
    }
    if (activeTab === 'ip-locator') return language === 'zh' ? 'IP 定位' : 'IP Locator';
    if (activeTab === 'assets') return language === 'zh' ? '资产管理' : 'Asset Management';
    if (activeTab === 'tags') return language === 'zh' ? '标签管理' : 'Tag Management';
    if (activeTab === 'racks') return language === 'zh' ? '机房管理' : 'Room Management';
    if (activeTab === 'credentials') return language === 'zh' ? '凭据轮换' : 'Credential Rotation';
    if (activeTab === 'change-orders') {
      if (changeOrderPage === 'all') return language === 'zh' ? '全部变更单' : 'All change orders';
      if (changeOrderPage === 'my-todo') return language === 'zh' ? '个人待办' : 'My Todo';
      if (changeOrderPage === 'group-todo') return language === 'zh' ? '组内待办' : 'Group Todo';
      if (changeOrderPage === 'participated') return language === 'zh' ? '我参与的' : 'My Participated';
      if (changeOrderPage === 'focus') return language === 'zh' ? '我的关注' : 'My Focus';
      if (changeOrderPage === 'drafts') return language === 'zh' ? '草稿箱' : 'Drafts';
      if (changeOrderPage === 'new') return language === 'zh' ? '新建变更工单' : 'New change order';
      return language === 'zh' ? '变更工单' : 'Change Orders';
    }
    if (activeTab === 'compliance') return t('compliance');
    if (activeTab === 'monitoring') return language === 'zh' ? '监控中心' : 'Monitoring Center';
    if (activeTab === 'server-monitoring') return language === 'zh' ? '服务器监控' : 'Server Monitoring';
    if (activeTab === 'network-monitoring') return language === 'zh' ? '网络监控' : 'Network Monitoring';
    if (activeTab === 'monitoring-dashboards') return language === 'zh' ? '监控大盘' : 'Monitoring Dashboards';
    if (activeTab === 'monitoring-reports') return language === 'zh' ? '监控报表' : 'Monitoring Reports';
    if (activeTab === 'monitoring-plans') return language === 'zh' ? '采集计划' : 'Collection Plans';
    if (activeTab === 'monitoring-modules') return language === 'zh' ? '模块目录' : 'Module Catalog';
    if (activeTab === 'monitoring-collectors') return language === 'zh' ? '采集器管理' : 'Collectors';
    if (activeTab === 'telemetry-management') return language === 'zh' ? 'Telemetry 采集' : 'Telemetry Collection';
    if (activeTab === 'monitoring-health') return language === 'zh' ? '采集健康' : 'Collection Health';
    if (activeTab === 'access') return language === 'zh' ? '操作工作台' : 'Operation Workspace';
    if (activeTab === 'access-favorites') return language === 'zh' ? '我的收藏' : 'My Favorites';
    if (activeTab === 'access-history') return language === 'zh' ? '我的历史记录' : 'My History';
    if (activeTab === 'pam-audit') return language === 'zh' ? 'PAM 受控审计' : 'PAM Session Audit';
    if (activeTab === 'topology') return language === 'zh' ? '网络拓扑' : 'Topology';
    return t('dashboard');
  }, [activeTab, automationPage, configPage, inventorySubPage, changeOrderPage, ipamPage, cmdbPage, dcimPage, dcimSubView, language, t]);
};

