import { parseDcimPath } from '../domain/dcimRoutes';

export interface RouteContext {
  activeTab: string;
  subPage: string;
  configPage: string;
  automationPage: string;
  inventorySubPage: string;
  changeOrderPage: string;
  ipamPage: string;
  cmdbPage: string;
  dcimPage: string;
}

export function getRouteContext(pathname: string): RouteContext {
  const parts = pathname.split('/').filter(Boolean);
  const first = parts[0] || 'dashboard';
  const second = parts[1] || '';
  let activeTab = first;
  let subPage = second;
  let configPage = 'backup';
  let automationPage = '';
  let inventorySubPage = 'devices';
  let changeOrderPage = '';
  let ipamPage = 'ips';
  let cmdbPage = 'credentials';
  let dcimPage = '';
  // 1. Dashboard / Home
  if (first === 'dashboard') {
    activeTab = 'dashboard';
  }
  // Business operations (/business/...)
  else if (first === 'business') {
    const BUSINESS_TABS: Record<string, string> = {
      'resource-checks': 'business-checks',
      activations: 'business-activations',
      ownership: 'business-ownership',
      customers: 'business-customers',
      settings: 'business-settings',
    };
    activeTab = BUSINESS_TABS[second] || 'business-workbench';
  }
  // 2. Real-time Monitoring (/monitor/...)
  else if (first === 'monitor') {
    if (second === 'overview') {
      activeTab = 'overview';
    } else if (second === 'telemetry') {
      activeTab = 'monitoring';
    } else if (second === 'outbound') {
      activeTab = 'outbound-monitoring';
    } else if (second === 'circuits') {
      activeTab = 'wan-circuits';
      subPage = parts[2] || '';
    } else if (second === 'servers') {
      activeTab = 'server-monitoring';
    } else if (second === 'networks') {
      activeTab = 'inventory';
      subPage = 'devices';
    } else if (second === 'dashboards') {
      activeTab = 'monitoring-dashboards';
    } else if (second === 'snmp-walk') {
      activeTab = 'snmp-walk';
    } else if (second === 'reports') {
      activeTab = 'monitoring-reports';
      subPage = parts[2] || 'interfaces';
    } else if (second === 'collection-plans') {
      activeTab = 'monitoring-plans';
    } else if (second === 'modules') {
      activeTab = 'monitoring-modules';
    } else if (second === 'collectors') {
      activeTab = 'monitoring-collectors';
    } else if (second === 'telemetry-management') {
      activeTab = 'telemetry-management';
      subPage = parts[2] || 'onboarding';
    } else if (second === 'collection-health') {
      activeTab = 'monitoring-health';
    } else if (second === 'topology') {
      activeTab = 'topology';
    } else {
      activeTab = 'overview';
    }
  }
  // 3. Terminal Access (/access/...)
  else if (first === 'access') {
    if (second === 'workspace') {
      activeTab = 'access';
    } else if (second === 'favorites') {
      activeTab = 'access-favorites';
    } else if (second === 'history') {
      activeTab = 'access-history';
    } else if (second === 'pam-audit') {
      activeTab = 'pam-audit';
    } else {
      activeTab = 'access';
    }
  }
  // 4. Alerts (/alerts/...)
  else if (first === 'alerts') {
    if (second === 'desk') {
      activeTab = 'alerts';
    } else if (second === 'history') {
      activeTab = 'alert-history';
    } else if (second === 'rules') {
      activeTab = 'alert-rules';
    } else if (second === 'maintenance') {
      activeTab = 'maintenance';
    } else {
      activeTab = 'alerts';
    }
  }
  // 5. Assets & Config (/assets/...)
  else if (first === 'assets') {
    if (second === 'dashboard') {
      activeTab = 'assets';
    } else if (second === 'network-devices' || second === 'devices') {
      activeTab = 'inventory';
      inventorySubPage = 'devices';
    } else if (second === 'servers') {
      activeTab = 'inventory';
      inventorySubPage = 'servers';
    } else if (second === 'dumb-devices') {
      activeTab = 'inventory';
      inventorySubPage = 'dumb-devices';
    } else if (second === 'ipam') {
      activeTab = 'ipam';
    } else if (second === 'diagnose') {
      activeTab = 'path-diagnose';
    } else if (second === 'toolbox') {
      activeTab = 'ip-locator';
    } else if (second === 'nsot') {
      activeTab = 'nsot';
    } else if (second === 'tags') {
      activeTab = 'tags';
    } else if (second === 'racks') {
      activeTab = 'racks';
    } else if (second === 'cmdb') {
      activeTab = 'cmdb';
    } else {
      activeTab = 'assets';
    }
  }
  // 6. Config (/config/...)
  else if (first === 'config') {
    activeTab = 'config';
    configPage = second || 'backup';
  }
  // 7. Automation (/automation/...)
  else if (first === 'automation') {
    activeTab = 'automation';
    if (second === 'quick-ops' || second === 'tasks' || second === 'execute' || second === 'actions') {
      automationPage = 'execute';
    } else if (second === 'inspections') {
      automationPage = 'inspection';
    } else if (second === 'records') {
      automationPage = 'inspection-records';
    } else if (second === 'schedules') {
      automationPage = 'schedule';
    } else if (second === 'history') {
      automationPage = 'history';
    } else if (second === 'scheduled-jobs') {
      automationPage = 'scheduled-jobs';
    } else if (second === 'metrics') {
      automationPage = 'metrics';
    } else if (second === 'textfsm') {
      automationPage = 'textfsm-templates';
    } else if (second === 'textfsm-registry') {
      // Keep old bookmarks working while the retired lifecycle URL points to
      // the direct, save-as-active template page.
      automationPage = 'textfsm-templates';
    } else if (second === 'platforms') {
      activeTab = 'platform-registry';
    } else if (second === 'scripts') {
      automationPage = 'scripts';
    } else if (second === 'nsot') {
      // Retired NSOT template catalog bookmarks now land on ordinary script management.
      automationPage = 'scripts';
    } else {
      automationPage = second || 'execute';
    }
  }
  // 8. Tickets (Change Orders) (/change-orders/...)
  else if (first === 'change-orders') {
    activeTab = 'change-orders';
    changeOrderPage = second || 'all';
  }
  // 9. Capacity (/capacity/...)
  else if (first === 'capacity') {
    if (second === 'analysis') {
      activeTab = 'capacity';
    } else if (second === 'reports') {
      activeTab = 'reports';
    } else {
      activeTab = 'capacity';
    }
  }
  // 10. Management (/management/...)
  else if (first === 'management') {
    if (second === 'snmp-metric-templates') {
      activeTab = 'monitoring';
    } else if (second === 'audit') {
      activeTab = 'audit';
    } else if (second === 'users') {
      activeTab = 'users';
    } else if (second === 'business') {
      activeTab = 'business-ownership';
    } else if (second === 'credentials') {
      activeTab = 'credentials';
    } else if (second === 'storage') {
      activeTab = parts[2] === 'files' ? 'storage-files' : 'storage';
    } else if (second === 'notifications') {
      activeTab = 'email-settings';
    } else if (second === 'open-platform') {
      activeTab = 'open-platform';
    } else if (second === 'license') {
      activeTab = 'license';
    } else {
      activeTab = 'audit';
    }
  }
  // 11. IPAM (/ipam/...)
  else if (first === 'ipam') {
    activeTab = 'ipam';
    if (second === 'locate') {
      ipamPage = 'locate';
    } else if (second === 'prefixes') {
      ipamPage = 'prefixes';
    } else if (second === 'ips') {
      ipamPage = 'ips';
    } else if (second === 'endpoints') {
      ipamPage = 'endpoints';
    } else if (second === 'pools') {
      ipamPage = 'pools';
    } else if (second === 'vips') {
      ipamPage = 'vips';
    } else if (second === 'dhcp') {
      ipamPage = 'dhcp';
    } else if (second === 'utilization') {
      ipamPage = 'utilization';
    } else if (second === 'reconciliation') {
      ipamPage = 'reconciliation';
    } else if (second === 'routing-contexts') {
      ipamPage = 'routing-contexts';
    } else if (second === 'fhrp') {
      ipamPage = 'fhrp';
    } else if (second === 'resources') {
      ipamPage = 'resources';
    } else {
      ipamPage = 'ips';
    }
  }
  // 12. DCIM (/dcim/...)
  else if (first === 'dcim') {
    const parsed = parseDcimPath(pathname);
    activeTab = 'dcim';
    dcimPage = parsed.section;
    subPage = parsed.subView;
  }
  // 13. CMDB (/cmdb/...)
  else if (first === 'cmdb') {
    activeTab = 'cmdb';
    if (second === 'credentials') {
      cmdbPage = 'credentials';
    } else if (second === 'assets') {
      cmdbPage = 'assets';
    } else if (second === 'resources') {
      cmdbPage = 'resources';
    } else if (second === 'devices') {
      cmdbPage = 'devices';
    } else if (second === 'interfaces') {
      cmdbPage = 'interfaces';
    } else if (second === 'sites') {
      cmdbPage = 'sites';
    } else if (second === 'vrfs') {
      cmdbPage = 'vrfs';
    } else if (second === 'vlans') {
      cmdbPage = 'vlans';
    } else if (second === 'vlan-business') {
      cmdbPage = 'vlan-business';
    } else {
      cmdbPage = 'credentials';
    }
  }
  // 14. AI Center (/ai/...)
  else if (first === 'ai') {
    if (second === 'providers') activeTab = 'ai-providers';
    else if (second === 'models') activeTab = 'ai-models';
    else if (second === 'health') activeTab = 'ai-health';
    else if (second === 'prompts') activeTab = 'ai-prompts';
    else if (second === 'copilot') activeTab = 'ai-copilot';
    else if (second === 'agents') activeTab = 'ai-agents';
    else if (second === 'knowledge') activeTab = 'ai-knowledge';
    else if (second === 'retrieval-test') activeTab = 'ai-retrieval-test';
    else if (second === 'catalog') activeTab = 'ai-catalog';
    else if (second === 'governance') activeTab = 'ai-governance';
    else if (second === 'usage') activeTab = 'ai-usage';
    else if (second === 'security') activeTab = 'ai-security';
    else activeTab = 'ai-providers';
  }
  // 12. Legacy or other direct paths
  else {
    if (first === 'overview') activeTab = 'overview';
    else if (first === 'ai-center' || first === 'ai') activeTab = 'ai-providers';
    else if (first === 'ai-providers') activeTab = 'ai-providers';
    else if (first === 'ai-models') activeTab = 'ai-models';
    else if (first === 'ai-health') activeTab = 'ai-health';
    else if (first === 'ai-prompts') activeTab = 'ai-prompts';
    else if (first === 'ai-copilot') activeTab = 'ai-copilot';
    else if (first === 'ai-agents') activeTab = 'ai-agents';
    else if (first === 'ai-governance') activeTab = 'ai-governance';
    else if (first === 'ai-usage') activeTab = 'ai-usage';
    else if (first === 'ai-security') activeTab = 'ai-security';
    else if (first === 'monitoring') activeTab = 'monitoring';
    else if (first === 'topology') activeTab = 'topology';
    else if (first === 'pam-audit') activeTab = 'pam-audit';
    else if (first === 'alert-history') activeTab = 'alert-history';
    else if (first === 'alert-rules') activeTab = 'alert-rules';
    else if (first === 'maintenance') activeTab = 'maintenance';
    else if (first === 'path-diagnose') activeTab = 'path-diagnose';
    else if (first === 'ip-locator') activeTab = 'ip-locator';
    else if (first === 'nsot') activeTab = 'nsot';
    else if (first === 'tags') activeTab = 'tags';
    else if (first === 'racks') activeTab = 'racks';
    else if (first === 'audit') activeTab = 'audit';
    else if (first === 'users') activeTab = 'users';
    else if (first === 'credentials') activeTab = 'credentials';
    else if (first === 'reports') activeTab = 'reports';
  }
  return { activeTab, subPage, configPage, automationPage, inventorySubPage, changeOrderPage, ipamPage, cmdbPage, dcimPage, };
}

