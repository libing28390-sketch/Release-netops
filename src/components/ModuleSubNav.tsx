/**
 * ModuleSubNav — Left sidebar that shows only the current module's sub-items.
 * Detects the current module group from navConfig and renders sibling items vertically.
 * Supports collapsing to a thin rail.
 */
import React, { useState, useEffect } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Activity,
  Archive,
  BarChart2,
  BarChart3,
  Boxes,
  Bell,
  BookOpen,
  Building2,
  Cable,
  CalendarClock,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  ClipboardList,
  Clock,
  CloudCog,
  Code2,
  Columns3,
  Database,
  FileCode2,
  FileEdit,
  FileSearch,
  FileSpreadsheet,
  FileText,
  GitBranch,
  GitCompare,
  Globe,
  Gauge,
  History,
  Inbox,
  Key,
  Layers,
  LayoutDashboard,
  MapPin,
  Network,
  Package,
  PlusCircle,
  Router,
  Search,
  Server,
  Shield,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Star,
  Tag,
  Terminal,
  Timer,
  TrendingUp,
  User,
  UserCheck,
  Users,
  Wrench,
  Zap,
  Bot,
  Cpu,
  Layers3,
  MessageSquare,
  Plug,
  HeartPulse,
  SearchCheck,
  GitPullRequest,
  Coins,
  BrainCircuit,
} from 'lucide-react';
import { navConfig } from './AppSidebar/navConfig';
import { useSystem } from '../hooks/useSystem';

interface ModuleSubNavProps {
  language: string;
  userRole?: string;
  currentUser?: any;
}

const ROLE_LEVEL: Record<string, number> = { Administrator: 3, Operator: 2, Viewer: 1 };

const LS_KEY = 'nexora_module_nav';

/** Map icon string keys (from navConfig) → lucide component */
const iconMap: Record<string, React.ComponentType<any>> = {
  Activity, Archive, BarChart2, BarChart3, Bell, BookOpen, Bot, Boxes, BrainCircuit, Building2, Cable, CalendarClock, Coins,
  ClipboardCheck, ClipboardList, Clock, CloudCog, Code2, Columns3, Cpu, Database,
  FileCode2, FileEdit, FileSearch, FileSpreadsheet, FileText, GitBranch, GitCompare, GitPullRequest, Globe, HeartPulse, Plug, SearchCheck,
  Gauge, History, Inbox, Key, Layers, Layers3, LayoutDashboard, MapPin, MessageSquare, Network, Package,
  PlusCircle, Router, Search, Server, Shield, ShieldAlert, ShieldCheck,
  SlidersHorizontal, Star, Tag, Terminal, Timer, TrendingUp,
  User, UserCheck, Users, Wrench, Zap,
};

const ACCENT = '#0078d4';

const ModuleSubNav: React.FC<ModuleSubNavProps> = ({ language, userRole, currentUser }) => {
  const { systemInfo } = useSystem();
  const location = useLocation();
  const navigate = useNavigate();
  const zh = language === 'zh';
  const pathname = location.pathname;

  const [collapsed, setCollapsed] = useState(() => {
    try { return localStorage.getItem(LS_KEY) === 'collapsed'; } catch { return false; }
  });
  const [compactViewport, setCompactViewport] = useState(false);

  const [todoCounts, setTodoCounts] = useState<{ my: number; group: number; focus: number }>({ my: 0, group: 0, focus: 0 });

  const toggleCollapsed = () => {
    setCollapsed(prev => {
      const next = !prev;
      try { localStorage.setItem(LS_KEY, next ? 'collapsed' : 'expanded'); } catch { /* noop */ }
      return next;
    });
  };

  useEffect(() => {
    const updateViewportMode = () => setCompactViewport(window.innerWidth < 900);
    updateViewportMode();
    window.addEventListener('resize', updateViewportMode);
    return () => window.removeEventListener('resize', updateViewportMode);
  }, []);

  // The module rail must not consume the majority of a narrow embedded browser
  // viewport. Keep the user's preference for desktop, but use the compact rail
  // automatically when there is not enough room for a second navigation column.
  const isCompactNav = collapsed || compactViewport;

  const checkChildActive = (child: any, path: string): boolean => {
    if (child.activeMatch) {
      const prefixes = child.activeMatch.split(',');
      if (prefixes.some((p: string) => path === p || path.startsWith(p + '/'))) return true;
    }
    // Leaf routes match exactly. Prefix matching is opt-in through activeMatch,
    // otherwise sibling routes like /management/storage and /management/storage/files
    // incorrectly appear active at the same time.
    if (path === child.path) return true;
    if (child.children && Array.isArray(child.children)) {
      return child.children.some((sub: any) => checkChildActive(sub, path));
    }
    return false;
  };

  // Find group that owns the current path
  const currentGroup = navConfig.find(group =>
    group.children.some(child => checkChildActive(child, pathname))
  ) || (pathname.startsWith('/ai') ? navConfig.find(g => g.id === 'ai-center-group') : undefined);

  const [expandedNestedIds, setExpandedNestedIds] = useState<string[]>(() =>
    currentGroup?.id === 'ipam-group'
      ? currentGroup.children.filter(child => child.children?.length).map(child => child.id)
      : [],
  );

  useEffect(() => {
    if (currentGroup?.id !== 'ipam-group') return;
    setExpandedNestedIds(currentGroup.children
      .filter(child => child.children?.length)
      .map(child => child.id));
  }, [currentGroup?.id]);

  // Reveal the active section without closing other sections the user opened.
  useEffect(() => {
    const activeNestedParent = currentGroup?.children.find(child =>
      child.children?.some(nestedChild => checkChildActive(nestedChild, pathname))
    );

    setExpandedNestedIds(current => {
      const visibleIds = current.filter(id => currentGroup?.children.some(child => child.id === id));
      return activeNestedParent && !visibleIds.includes(activeNestedParent.id)
        ? [...visibleIds, activeNestedParent.id]
        : visibleIds;
    });
  }, [currentGroup?.id, pathname]);

  useEffect(() => {
    if (currentGroup?.id !== 'tickets' || !currentUser) return;

    let isMounted = true;
    const fetchCounts = async () => {
      try {
        const token = localStorage.getItem('netops_token');
        const headers = token ? { Authorization: `Bearer ${token}` } : undefined;

        if (currentUser.username) {
          const respMy = await fetch(`/api/change-orders?page=1&page_size=1&my_todo=${encodeURIComponent(currentUser.username)}`, { headers });
          const dataMy = await respMy.json();
          if (dataMy.success && isMounted) {
            setTodoCounts(prev => ({ ...prev, my: dataMy.total || 0 }));
          }
        }

        if (Array.isArray(currentUser.change_groups) && currentUser.change_groups.length > 0) {
          const respGrp = await fetch(`/api/change-orders?page=1&page_size=1&group_todo=${encodeURIComponent(currentUser.change_groups.join(','))}`, { headers });
          const dataGrp = await respGrp.json();
          if (dataGrp.success && isMounted) {
            setTodoCounts(prev => ({ ...prev, group: dataGrp.total || 0 }));
          }
        }

        if (currentUser.id) {
          const respFoc = await fetch(`/api/change-orders?page=1&page_size=1&bookmarked=${encodeURIComponent(currentUser.id)}`, { headers });
          const dataFoc = await respFoc.json();
          if (dataFoc.success && isMounted) {
            setTodoCounts(prev => ({ ...prev, focus: dataFoc.total || 0 }));
          }
        }
      } catch (e) {
        console.error('Failed to fetch todo counts', e);
      }
    };

    fetchCounts();

    const handleRefresh = () => {
      fetchCounts();
    };
    window.addEventListener('refresh-todo-badge', handleRefresh);

    return () => {
      isMounted = false;
      window.removeEventListener('refresh-todo-badge', handleRefresh);
    };
  }, [currentGroup?.id, currentUser?.id, currentUser?.username, currentUser?.change_groups, pathname]);

  if (!currentGroup) return null;

  const userLvl = ROLE_LEVEL[userRole ?? ''] ?? 0;
  const canView = (item: any) => {
    if (item.requiredRole && userLvl < (ROLE_LEVEL[item.requiredRole] ?? 99)) return false;
    if (!item.requiredPermission) return true;
    const customPermissions = Array.isArray(currentUser?.permissions) ? currentUser.permissions : [];
    if (customPermissions.includes(item.requiredPermission)) return true;
    if (item.requiredPermission === 'ai.copilot.use') {
      return userLvl >= ROLE_LEVEL.Operator
        || (userRole === 'Viewer' && currentUser?.ai_copilot_enabled === true);
    }
    return false;
  };
  const visibleChildren = currentGroup.children.filter(canView);

  if (visibleChildren.length === 0) return null;

  const isActive = (child: typeof visibleChildren[0]) => checkChildActive(child, pathname);

  const navigateInModule = (path: string) => {
    const destination = new URL(path, window.location.origin);
    const currentPrefixId = new URLSearchParams(location.search).get('prefix_id');
    if (
      currentPrefixId &&
      ['/ipam/ips', '/ipam/pools', '/ipam/vips'].includes(destination.pathname)
    ) {
      destination.searchParams.set('prefix_id', currentPrefixId);
    }
    navigate(`${destination.pathname}${destination.search}${destination.hash}`);
  };

  const groupLabel = zh ? currentGroup.label : (currentGroup.labelEn || currentGroup.label);
  const GroupIcon = currentGroup.icon ? iconMap[currentGroup.icon] : undefined;

  return (
    <aside
      className="flex-shrink-0 flex flex-col h-full border-r transition-all duration-200 select-none animate-[fadeIn_0.2s_ease-out]"
      style={{
        width: isCompactNav ? 48 : 200,
        background: 'var(--sidebar-bg)',
        borderColor: 'var(--header-border)',
      }}
    >
      {/* Group title */}
      {!isCompactNav ? (
        <div className="px-3 pt-4 pb-2 flex items-center gap-2">
          {GroupIcon && (
            <span
              className="flex items-center justify-center w-6 h-6 rounded-md flex-shrink-0"
              style={{ background: `${ACCENT}14`, color: ACCENT }}
            >
              <GroupIcon size={13} strokeWidth={1.8} />
            </span>
          )}
          <span
            className="text-[13px] font-semibold truncate"
            style={{ color: 'var(--muted-text)' }}
          >
            {groupLabel}
          </span>
        </div>
      ) : (
        GroupIcon && (
          <div className="pt-3 pb-2 flex justify-center">
            <span
              className="flex items-center justify-center w-7 h-7 rounded-md"
              style={{ background: `${ACCENT}14`, color: ACCENT }}
              title={groupLabel}
            >
              <GroupIcon size={14} strokeWidth={1.8} />
            </span>
          </div>
        )
      )}

      {/* Nav items */}
      <nav className={`min-h-0 flex-1 overflow-y-auto ${isCompactNav ? 'px-1.5 pt-2' : 'px-2'}`}>
        {visibleChildren.map(child => (
          <React.Fragment key={child.id}>
          {child.groupLabel && (isCompactNav
            ? <div aria-hidden className="mx-2 my-2 border-t border-line" />
            : <div className="px-3 pb-1 pt-3 text-xs font-medium text-fg-subtle first:pt-1">{zh ? child.groupLabel : (child.groupLabelEn || child.groupLabel)}</div>)}
          {(() => {
          const active = isActive(child);
          const label = zh ? child.label : (child.labelEn || child.label);
          const Icon = child.icon ? iconMap[child.icon] : undefined;
          const nestedChildren = (child.children || []).filter(canView);

          if (isCompactNav) {
            return (
              <button
                key={child.id}
                onClick={() => navigateInModule(child.path)}
                title={label}
                className="w-full flex items-center justify-center rounded-lg mb-1 transition-all relative"
                style={{
                  height: 36,
                  color: active ? ACCENT : 'var(--body-text)',
                  background: active ? 'rgba(0,120,212,0.08)' : 'transparent',
                }}
                onMouseEnter={e => {
                  if (!active) e.currentTarget.style.background = 'var(--app-hover-bg)';
                }}
                onMouseLeave={e => {
                  if (!active) e.currentTarget.style.background = 'transparent';
                }}
              >
                {Icon ? (
                  <Icon size={16} strokeWidth={active ? 2 : 1.7} />
                ) : (
                  <span className="text-[11px] font-semibold">{label.slice(0, 2)}</span>
                )}
                {child.id === 'my-todo' && todoCounts.my > 0 && (
                  <span className="absolute top-1 right-1 w-2 h-2 rounded-full bg-rose-500 animate-pulse" />
                )}
                {child.id === 'group-todo' && todoCounts.group > 0 && (
                  <span className="absolute top-1 right-1 w-2 h-2 rounded-full bg-amber-500 animate-pulse" />
                )}
                {child.id === 'my-focus' && todoCounts.focus > 0 && (
                  <span className="absolute top-1 right-1 w-2 h-2 rounded-full bg-indigo-500 animate-pulse" />
                )}
              </button>
            );
          }

          if (nestedChildren.length > 0) {
            const nestedActive = nestedChildren.some(nestedChild => isActive(nestedChild));
            const nestedExpanded = expandedNestedIds.includes(child.id);

            return (
              <div key={child.id} className="mb-1">
                <button
                  type="button"
                  onClick={() => {
                    setExpandedNestedIds(current =>
                      current.includes(child.id) ? current.filter(id => id !== child.id) : [...current, child.id]
                    );
                  }}
                  aria-expanded={nestedExpanded}
                  aria-controls={`module-nav-${child.id}`}
                  className="flex min-h-9 w-full items-center gap-2.5 px-3 py-2 rounded-lg text-[13px] transition-colors hover:bg-[var(--app-hover-bg)]"
                  style={{
                    color: nestedActive ? ACCENT : 'var(--body-text)',
                    fontWeight: nestedActive ? 600 : 500,
                  }}
                >
                  {Icon && (
                    <Icon
                      size={15}
                      strokeWidth={nestedActive ? 2 : 1.7}
                      className="flex-shrink-0"
                      style={{ color: nestedActive ? ACCENT : 'var(--muted-text)' }}
                    />
                  )}
                  <span className="truncate flex-1 text-left">{label}</span>
                  {nestedExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                </button>

                {nestedExpanded && (
                  <div id={`module-nav-${child.id}`} className="ml-5 pl-2 border-l border-slate-200/70 dark:border-white/10">
                    {nestedChildren.map(nestedChild => {
                      const nestedIsActive = isActive(nestedChild);
                      const nestedLabel = zh ? nestedChild.label : (nestedChild.labelEn || nestedChild.label);
                      const NestedIcon = nestedChild.icon ? iconMap[nestedChild.icon] : undefined;

                      return (
                        <button
                          key={nestedChild.id}
                          onClick={() => navigateInModule(nestedChild.path)}
                          className="group relative w-full flex items-center gap-2 pl-3 pr-2 py-1.5 rounded-md text-[12px] transition-all mb-0.5"
                          style={{
                            color: nestedIsActive ? ACCENT : 'var(--body-text)',
                            background: nestedIsActive ? 'rgba(0,120,212,0.08)' : 'transparent',
                            fontWeight: nestedIsActive ? 600 : 400,
                          }}
                          onMouseEnter={e => {
                            if (!nestedIsActive) e.currentTarget.style.background = 'var(--app-hover-bg)';
                          }}
                          onMouseLeave={e => {
                            if (!nestedIsActive) e.currentTarget.style.background = 'transparent';
                          }}
                        >
                          <span
                            aria-hidden
                            className="absolute left-0 top-1 bottom-1 w-[2px] rounded-full transition-opacity"
                            style={{ background: ACCENT, opacity: nestedIsActive ? 1 : 0 }}
                          />
                          {NestedIcon && (
                            <NestedIcon
                              size={13}
                              strokeWidth={nestedIsActive ? 2 : 1.7}
                              className="flex-shrink-0"
                              style={{ color: nestedIsActive ? ACCENT : 'var(--muted-text)' }}
                            />
                          )}
                          <span className="truncate flex-1 text-left">{nestedLabel}</span>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          }

          return (
            <button
              key={child.id}
              onClick={() => navigateInModule(child.path)}
              className="group relative w-full flex items-center gap-2.5 pl-3 pr-2.5 py-2 rounded-lg text-[13px] transition-all mb-0.5"
              style={{
                color: active ? ACCENT : 'var(--body-text)',
                background: active ? 'rgba(0,120,212,0.08)' : 'transparent',
                fontWeight: active ? 600 : 400,
              }}
              onMouseEnter={e => {
                if (!active) e.currentTarget.style.background = 'var(--app-hover-bg)';
              }}
              onMouseLeave={e => {
                if (!active) e.currentTarget.style.background = 'transparent';
              }}
            >
              {/* Left active bar */}
              <span
                aria-hidden
                className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full transition-opacity"
                style={{ background: ACCENT, opacity: active ? 1 : 0 }}
              />
              {Icon && (
                <Icon
                  size={15}
                  strokeWidth={active ? 2 : 1.7}
                  className="flex-shrink-0"
                  style={{
                    color: active ? ACCENT : 'var(--muted-text)',
                  }}
                />
              )}
              <span className="truncate flex-1 text-left">{label}</span>
              {child.id === 'my-todo' && todoCounts.my > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-rose-500 text-white leading-none min-w-[16px] text-center">
                  {todoCounts.my}
                </span>
              )}
              {child.id === 'group-todo' && todoCounts.group > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-amber-500 text-white leading-none min-w-[16px] text-center">
                  {todoCounts.group}
                </span>
              )}
              {child.id === 'my-focus' && todoCounts.focus > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-indigo-500 text-white leading-none min-w-[16px] text-center">
                  {todoCounts.focus}
                </span>
              )}
            </button>
          );
          })()}
          </React.Fragment>
        ))}
      </nav>

      {/* Collapse toggle */}
      <div className="flex-shrink-0 border-t px-2 py-2" style={{ borderColor: 'var(--header-border)' }}>
        <button
          onClick={toggleCollapsed}
          className="w-full flex items-center justify-center rounded-lg p-1.5 transition-colors"
          style={{ color: 'var(--dim-text)' }}
          title={zh ? (isCompactNav ? '展开导航' : '收起导航') : (isCompactNav ? 'Expand' : 'Collapse')}
          onMouseEnter={e => { e.currentTarget.style.background = 'var(--app-hover-bg)'; }}
          onMouseLeave={e => { e.currentTarget.style.background = 'transparent'; }}
        >
          {isCompactNav ? <ChevronRight size={14} /> : <ChevronLeft size={14} />}
        </button>
      </div>

      {/* Version Info Footer */}
      {!isCompactNav && (
        <div className="px-3 py-3 border-t flex flex-col gap-1 flex-shrink-0" style={{ borderColor: 'var(--header-border)', background: 'var(--app-hover-bg)' }}>
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold uppercase tracking-wider" style={{ color: 'var(--dim-text)' }}>
              {zh ? '版本' : 'VER'}
            </span>
            <span className="text-[10px] font-mono font-bold" style={{ color: ACCENT }}>
              v{systemInfo?.version || '1.0.9'}
            </span>
          </div>
        </div>
      )}
    </aside>
  );
};

export default ModuleSubNav;
