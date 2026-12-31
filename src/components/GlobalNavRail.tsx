import React, { useMemo, useRef, useState, useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import {
  Activity,
  BarChart2,
  Bell,
  Bot,
  Briefcase,
  Building2,
  ChevronRight,
  ClipboardList,
  Database,
  FileCode2,
  Globe,
  Grid3X3,
  Layers3,
  LayoutDashboard,
  Network,
  Server,
  SlidersHorizontal,
  Terminal,
  X,
  Zap,
} from 'lucide-react';
import { useSystem } from '../hooks/useSystem';
import {
  canViewNavItem,
  hasAnyDcimPermission,
  isNavItemEntitled,
  navConfig,
  resolveDcimPermissions,
} from './AppSidebar/navConfig';
import type { NavChild } from './AppSidebar/types';
import { resolveDefaultDcimPath } from '../domain/dcimRoutes';
import './GlobalNavRail.css';

interface GlobalNavRailProps {
  language: 'zh' | 'en';
  userRole: string;
  currentUser?: any;
  compact: boolean;
  onNavigate: (path: string) => void;
  onOpenDashboard: () => void;
  onExpandRail?: () => void;
}

interface RailEntry {
  id: string;
  label: string;
  labelEn: string;
  path: string;
  matchPrefixes: string[];
  navGroupId: string;
  icon: React.ComponentType<{ size?: number; className?: string }>;
  /** Optional filter to keep topology separate from monitoring sub-items. */
  childFilter?: (child: NavChild) => boolean;
}

interface RailGroup {
  id: string;
  label: string;
  labelEn: string;
  entries: RailEntry[];
}

function flattenNavItems(items: any[]): any[] {
  return items.flatMap((item) => [item, ...flattenNavItems(item.children || [])]);
}

function isChildActive(child: NavChild, pathname: string): boolean {
  if (child.activeMatch) {
    const prefixes = child.activeMatch.split(',').map((p) => p.trim()).filter(Boolean);
    if (prefixes.some((p) => pathname === p || pathname.startsWith(p + '/'))) return true;
  }
  if (pathname === child.path) return true;
  if (child.children && Array.isArray(child.children)) {
    return child.children.some((sub) => isChildActive(sub, pathname));
  }
  return false;
}

const RAIL_GROUPS_DEF: Array<{ id: string; label: string; labelEn: string; items: RailEntry[] }> = [
  {
    id: 'network',
    label: '网络运维',
    labelEn: 'Network Ops',
    items: [
      {
        id: 'monitor', label: '实时监控', labelEn: 'Monitoring', path: '/monitor/overview',
        navGroupId: 'realtime',
        matchPrefixes: ['/monitor/overview', '/monitor/dashboards', '/monitor/circuits', '/monitor/snmp-walk', '/monitor/reports', '/monitor/collection-plans', '/monitor/collectors', '/monitor/telemetry-management'],
        icon: Activity,
        childFilter: (c) => c.id !== 'topology',
      },
      {
        id: 'alerts', label: '告警管理', labelEn: 'Alerts', path: '/alerts/desk',
        navGroupId: 'alerts', matchPrefixes: ['/alerts'], icon: Bell,
      },
      {
        id: 'topology', label: '网络拓扑', labelEn: 'Topology', path: '/monitor/topology',
        navGroupId: 'realtime', matchPrefixes: ['/monitor/topology'], icon: Network,
        childFilter: () => false,
      },
      {
        id: 'access', label: '操作工作台', labelEn: 'Access', path: '/access/workspace',
        navGroupId: 'terminal-access', matchPrefixes: ['/access'], icon: Terminal,
      },
    ],
  },
  {
    id: 'assets',
    label: '资源与资产',
    labelEn: 'Resources',
    items: [
      {
        id: 'assets', label: '资产管理', labelEn: 'Assets', path: '/assets/dashboard',
        navGroupId: 'assets-config', matchPrefixes: ['/assets'], icon: Server,
      },
      {
        id: 'cmdb', label: 'CMDB 基础数据', labelEn: 'CMDB', path: '/cmdb/assets',
        navGroupId: 'cmdb-group', matchPrefixes: ['/cmdb'], icon: Database,
      },
      {
        id: 'ipam', label: 'IPAM 地址管理', labelEn: 'IPAM', path: '/ipam/ips',
        navGroupId: 'ipam-group', matchPrefixes: ['/ipam'], icon: Globe,
      },
    ],
  },
  {
    id: 'infrastructure',
    label: '基础设施',
    labelEn: 'Infrastructure',
    items: [
      {
        id: 'dcim', label: '基础设施管理', labelEn: 'DCIM', path: '/dcim/overview',
        navGroupId: 'dcim-group', matchPrefixes: ['/dcim'], icon: Building2,
      },
    ],
  },
  {
    id: 'management',
    label: '管理与智能',
    labelEn: 'Management',
    items: [
      {
        id: 'config', label: '配置管理', labelEn: 'Config', path: '/config/backup',
        navGroupId: 'config-mgmt', matchPrefixes: ['/config'], icon: FileCode2,
      },
      {
        id: 'automation', label: '自动化', labelEn: 'Automation', path: '/automation/quick-ops',
        navGroupId: 'automation', matchPrefixes: ['/automation'], icon: Zap,
      },
      {
        id: 'tickets', label: '工单管理', labelEn: 'Tickets', path: '/change-orders/all',
        navGroupId: 'tickets', matchPrefixes: ['/change-orders', '/tickets'], icon: ClipboardList,
      },
      {
        id: 'business', label: '业务运营', labelEn: 'Business', path: '/business/workbench',
        navGroupId: 'business-ops', matchPrefixes: ['/business'], icon: Briefcase,
      },
      {
        id: 'capacity', label: '容量与报表', labelEn: 'Capacity', path: '/capacity/analysis',
        navGroupId: 'capacity', matchPrefixes: ['/capacity'], icon: BarChart2,
      },
      {
        id: 'ai', label: 'AI 中心', labelEn: 'AI Center', path: '/ai/providers',
        navGroupId: 'ai-center-group', matchPrefixes: ['/ai'], icon: Bot,
      },
      {
        id: 'platform', label: '平台管理', labelEn: 'Platform', path: '/management/audit',
        navGroupId: 'management', matchPrefixes: ['/management'], icon: SlidersHorizontal,
      },
    ],
  },
];

const GlobalNavRail: React.FC<GlobalNavRailProps> = ({
  language,
  userRole,
  currentUser,
  compact,
  onNavigate,
  onOpenDashboard,
  onExpandRail,
}) => {
  const zh = language === 'zh';
  const location = useLocation();
  const pathname = location.pathname;
  const { systemInfo, hasModule, isReadOnlyModule, isMinimalRecovery } = useSystem();
  const [appsOpen, setAppsOpen] = useState(false);
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [openSubId, setOpenSubId] = useState<string | null>(null);
  const dialogRef = useRef<HTMLDialogElement>(null);
  const navRef = useRef<HTMLElement>(null);

  const entitlements = useMemo(
    () => (typeof hasModule === 'function' ? { hasModule, isReadOnlyModule, isMinimalRecovery } : null),
    [hasModule, isReadOnlyModule, isMinimalRecovery],
  );
  const dcimPermissions = useMemo(
    () => resolveDcimPermissions(userRole, currentUser),
    [userRole, currentUser],
  );
  const navItems = useMemo(() => flattenNavItems(navConfig as any[]), []);
  const role = userRole || currentUser?.role || '';

  const isDashboard = pathname === '/' || pathname === '/dashboard';
  const isEntryActive = (entry: RailEntry): boolean => {
    if (isDashboard) return false;
    return entry.matchPrefixes.some((prefix) => pathname === prefix || pathname.startsWith(prefix + '/'));
  };

  const getSubItems = (entry: RailEntry): NavChild[] => {
    const group = navConfig.find((g) => g.id === entry.navGroupId);
    if (!group) return [];
    const base = entry.childFilter ? group.children.filter(entry.childFilter) : group.children;
    return base.filter((child) => canViewNavItem(child, role, currentUser, entitlements));
  };

  const visibleGroups: RailGroup[] = useMemo(() => {
    return RAIL_GROUPS_DEF.flatMap((group) => {
      const entries = group.items.flatMap((item): RailEntry[] => {
        if (item.id === 'dcim') {
          if (entitlements && !isNavItemEntitled({ path: '/dcim/overview' }, entitlements)) return [];
          if (!hasAnyDcimPermission(dcimPermissions)) return [];
          return [{ ...item, path: resolveDefaultDcimPath(dcimPermissions) || '/dcim/overview' }];
        }
        if (entitlements && !isNavItemEntitled({ path: item.path }, entitlements)) return [];
        if (item.id === 'ai' && role !== 'Administrator') {
          const copilot = navItems.find((n) => n.path === '/ai/copilot');
          return copilot && canViewNavItem(copilot, role, currentUser, entitlements)
            ? [{ ...item, path: '/ai/copilot' }]
            : [];
        }
        const matchedNav = navItems.find((n) => n.path === item.path);
        if (matchedNav && !canViewNavItem(matchedNav, role, currentUser, entitlements)) return [];
        return [item];
      });
      return entries.length > 0 ? [{ id: group.id, label: group.label, labelEn: group.labelEn, entries }] : [];
    });
  }, [dcimPermissions, entitlements, navItems, role, currentUser]);

  // Auto-expand the active module and nested submenu whenever the route changes.
  useEffect(() => {
    if (isDashboard) {
      setExpandedId(null);
      setOpenSubId(null);
      return;
    }
    const active = RAIL_GROUPS_DEF.flatMap((g) => g.items).find((item) =>
      item.matchPrefixes.some((p) => pathname === p || pathname.startsWith(p + '/')),
    );
    setExpandedId(active ? active.id : null);
    if (active) {
      const activeSub = getSubItems(active).find(
        (child) => (child.children?.length ?? 0) > 0 && isChildActive(child, pathname),
      );
      setOpenSubId(activeSub ? activeSub.id : null);
    } else {
      setOpenSubId(null);
    }
  }, [pathname, isDashboard]);

  // Keep the active leaf item scrolled into view after route navigation.
  useEffect(() => {
    if (compact) return;
    const frame = window.requestAnimationFrame(() => {
      const activeEl = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
      activeEl?.scrollIntoView?.({ block: 'nearest' });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [pathname, compact, expandedId, openSubId]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (appsOpen) {
      if (dialog.showModal) {
        if (!dialog.open) dialog.showModal();
      } else {
        dialog.setAttribute('open', '');
      }
    } else if (dialog.open) {
      dialog.close?.();
    }
  }, [appsOpen]);

  const brandName = systemInfo?.system_name || 'Nexora';
  const versionText = systemInfo?.version ? String(systemInfo.version) : '';

  const handleEntryClick = (entry: RailEntry, subItems: NavChild[]) => {
    if (compact) {
      if (subItems.length > 1 && onExpandRail) {
        onExpandRail();
        setExpandedId(entry.id);
      }
      onNavigate(entry.path);
      return;
    }
    if (subItems.length > 1) {
      const nextOpen = expandedId !== entry.id;
      setExpandedId(nextOpen ? entry.id : null);
      if (!isEntryActive(entry) && nextOpen) {
        onNavigate(entry.path);
      }
    } else {
      onNavigate(entry.path);
    }
  };

  return (
    <>
      <aside
        className={`nx-rail${compact ? ' is-compact' : ''}`}
        aria-label={zh ? '全局主导航' : 'Global navigation'}
      >
        <button type="button" className="nx-rail-brand" onClick={onOpenDashboard} title={brandName}>
          <Layers3 size={28} />
          <span>{brandName}</span>
        </button>
        <nav ref={navRef}>
          <button
            type="button"
            className="nx-rail-item"
            aria-current={isDashboard ? 'page' : undefined}
            title={zh ? '运行总览' : 'Overview'}
            onClick={onOpenDashboard}
          >
            <LayoutDashboard size={17} />
            <span>{zh ? '运行总览' : 'Overview'}</span>
          </button>
          {visibleGroups.map((group) => (
            <React.Fragment key={group.id}>
              <span className="nx-rail-group-label">{zh ? group.label : group.labelEn}</span>
              {group.entries.map((entry) => {
                const Icon = entry.icon;
                const label = zh ? entry.label : entry.labelEn;
                const active = isEntryActive(entry);
                const subItems = getSubItems(entry);
                const hasSub = subItems.length > 1;
                const isOpen = !compact && hasSub && expandedId === entry.id;
                return (
                  <React.Fragment key={entry.id}>
                    <button
                      type="button"
                      className={`nx-rail-item${active && hasSub ? ' is-parent-active' : ''}`}
                      aria-current={active && !hasSub ? 'page' : undefined}
                      aria-expanded={hasSub && !compact ? isOpen : undefined}
                      aria-label={label}
                      title={label}
                      onClick={() => handleEntryClick(entry, subItems)}
                    >
                      <Icon size={17} />
                      <span>{label}</span>
                      {hasSub && <ChevronRight size={13} className={`nx-rail-chevron${isOpen ? ' is-open' : ''}`} />}
                    </button>
                    {isOpen && (
                      <div className="nx-rail-sublist" role="region" aria-label={label}>
                        {subItems.map((child) => {
                          const childLabel = zh ? child.label : (child.labelEn || child.label);
                          const nested = (child.children || []).filter((n) =>
                            canViewNavItem(n, role, currentUser, entitlements),
                          );
                          const hasNested = nested.length > 0;
                          const nestedOpen = hasNested && openSubId === child.id;
                          const nestedHasActive = hasNested && nested.some((sub) => isChildActive(sub, pathname));
                          const childIsCurrent = !nestedHasActive && (pathname === child.path || (!hasNested && isChildActive(child, pathname)));
                          const groupHdr = zh ? child.groupLabel : (child.groupLabelEn || child.groupLabel);
                          return (
                            <React.Fragment key={child.id}>
                              {groupHdr && <span className="nx-rail-sublabel">{groupHdr}</span>}
                              <button
                                type="button"
                                className={`nx-rail-subitem${hasNested ? ' has-children' : ''}${nestedHasActive ? ' is-subparent-active' : ''}`}
                                aria-current={childIsCurrent ? 'page' : undefined}
                                aria-expanded={hasNested ? nestedOpen : undefined}
                                title={childLabel}
                                onClick={() => {
                                  if (hasNested) {
                                    const nextOpen = openSubId !== child.id;
                                    setOpenSubId(nextOpen ? child.id : null);
                                    if (nextOpen && !isChildActive(child, pathname)) {
                                      onNavigate(child.path);
                                    }
                                  } else {
                                    onNavigate(child.path);
                                  }
                                }}
                              >
                                <span>{childLabel}</span>
                                {hasNested && <ChevronRight size={12} className={`nx-rail-chevron${nestedOpen ? ' is-open' : ''}`} />}
                              </button>
                              {nestedOpen && (
                                <div className="nx-rail-childlist">
                                  {nested.map((sub) => {
                                    const subLabel = zh ? sub.label : (sub.labelEn || sub.label);
                                    return (
                                      <button
                                        key={sub.id}
                                        type="button"
                                        className="nx-rail-subitem is-child"
                                        aria-current={isChildActive(sub, pathname) ? 'page' : undefined}
                                        title={subLabel}
                                        onClick={() => onNavigate(sub.path)}
                                      >
                                        <span>{subLabel}</span>
                                      </button>
                                    );
                                  })}
                                </div>
                              )}
                            </React.Fragment>
                          );
                        })}
                      </div>
                    )}
                  </React.Fragment>
                );
              })}
            </React.Fragment>
          ))}
        </nav>
        <button
          type="button"
          className="nx-rail-footer"
          title={zh ? '全部应用' : 'All apps'}
          onClick={() => setAppsOpen(true)}
        >
          <Grid3X3 size={16} />
          <span>{zh ? '全部应用' : 'All apps'}</span>
          {versionText && <small>{versionText}</small>}
        </button>
      </aside>

      {appsOpen && (
        <dialog
          ref={dialogRef}
          className="nx-apps-dialog"
          aria-label={zh ? '全部应用' : 'All apps'}
          onCancel={() => setAppsOpen(false)}
          onClick={(e) => { if (e.target === e.currentTarget) setAppsOpen(false); }}
        >
          <div className="flex items-center justify-between border-b border-[var(--card-border)] px-5 py-3">
            <h2 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '全部应用' : 'All Applications'}</h2>
            <button
              type="button"
              onClick={() => setAppsOpen(false)}
              aria-label={zh ? '关闭' : 'Close'}
              className="rounded-md p-1 text-[var(--muted-text)] hover:bg-[var(--app-hover-bg)] hover:text-[var(--heading-text)]"
            >
              <X size={18} />
            </button>
          </div>
          <div className="space-y-4 overflow-y-auto p-5">
            {visibleGroups.map((group) => (
              <div key={group.id}>
                <h3 className="mb-2 text-xs font-semibold text-[var(--muted-text)]">{zh ? group.label : group.labelEn}</h3>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {group.entries.map((entry) => {
                    const Icon = entry.icon;
                    return (
                      <button
                        key={entry.id}
                        type="button"
                        onClick={() => { setAppsOpen(false); onNavigate(entry.path); }}
                        className="flex items-center gap-2.5 rounded-lg border border-[var(--card-border)] px-3 py-2.5 text-left text-xs font-medium text-[var(--heading-text)] transition hover:border-blue-400 hover:bg-blue-50/50 dark:hover:bg-blue-500/10"
                      >
                        <Icon size={16} className="shrink-0 text-blue-600 dark:text-blue-400" />
                        <span className="truncate">{zh ? entry.label : entry.labelEn}</span>
                      </button>
                    );
                  })}
                </div>
              </div>
            ))}
          </div>
        </dialog>
      )}
    </>
  );
};

export default React.memo(GlobalNavRail);
