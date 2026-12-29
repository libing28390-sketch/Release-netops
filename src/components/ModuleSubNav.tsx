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
  Lock,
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
  X,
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
  Briefcase,
  Rocket,
  Settings,
} from 'lucide-react';
import { canViewNavItem, navConfig } from './AppSidebar/navConfig';
import { useSystem } from '../hooks/useSystem';
import { useIsMobile } from '../hooks/useIsMobile';
import { resolveRouteModule } from '../domain/licenseModules';

interface ModuleSubNavProps {
  language: string;
  userRole?: string;
  currentUser?: any;
  isMobile?: boolean;
  onClose?: () => void;
}

const LS_KEY = 'nexora_module_nav';
const LS_WIDTH_KEY = 'nexora_module_nav_width';
const DEFAULT_NAV_WIDTH = 224;
const MIN_NAV_WIDTH = 180;
const MAX_NAV_WIDTH = 360;

const clampNavWidth = (value: number): number => Math.min(MAX_NAV_WIDTH, Math.max(MIN_NAV_WIDTH, Math.round(value)));

/** Map icon string keys (from navConfig) → lucide component */
const iconMap: Record<string, React.ComponentType<any>> = {
  Activity, Archive, Briefcase, Rocket, Settings, BarChart2, BarChart3, Bell, BookOpen, Bot, Boxes, BrainCircuit, Building2, Cable, CalendarClock, Coins,
  ClipboardCheck, ClipboardList, Clock, CloudCog, Code2, Columns3, Cpu, Database,
  FileCode2, FileEdit, FileSearch, FileSpreadsheet, FileText, GitBranch, GitCompare, GitPullRequest, Globe, HeartPulse, Plug, SearchCheck,
  Gauge, History, Inbox, Key, Layers, Layers3, LayoutDashboard, MapPin, MessageSquare, Network, Package,
  PlusCircle, Router, Search, Server, Shield, ShieldAlert, ShieldCheck,
  SlidersHorizontal, Star, Tag, Terminal, Timer, TrendingUp,
  User, UserCheck, Users, Wrench, Zap,
};

const ACCENT = '#0078d4';

const ModuleSubNav: React.FC<ModuleSubNavProps> = ({ language, userRole, currentUser, isMobile, onClose }) => {
  const { systemInfo, hasModule, isReadOnlyModule, isMinimalRecovery } = useSystem();
  const detectedMobile = useIsMobile();
  const mobileMode = isMobile ?? detectedMobile;
  const checkModule = (mod: string): boolean => (typeof hasModule === 'function' ? hasModule(mod) : true);
  const entitlements = typeof hasModule === 'function'
    ? { hasModule, isReadOnlyModule, isMinimalRecovery }
    : null;
  const isPathLocked = (itemPath: string): boolean => {
    const reqMod = resolveRouteModule(itemPath);
    return Boolean(reqMod && !checkModule(reqMod) && !isReadOnlyModule?.(reqMod));
  };
  const location = useLocation();
  const navigate = useNavigate();
  const zh = language === 'zh';
  const pathname = location.pathname;
  const [collapsed, setCollapsed] = useState(() => { try { return localStorage.getItem(LS_KEY) === 'collapsed'; } catch { return false; } });
  const [navWidth, setNavWidth] = useState<number>(() => {
    try {
      const saved = Number(localStorage.getItem(LS_WIDTH_KEY));
      return Number.isFinite(saved) && saved >= MIN_NAV_WIDTH ? clampNavWidth(saved) : DEFAULT_NAV_WIDTH;
    } catch {
      return DEFAULT_NAV_WIDTH;
    }
  });
  const [resizing, setResizing] = useState(false);
  const [compactViewport, setCompactViewport] = useState(false);
  const [todoCounts, setTodoCounts] = useState<{ my: number; group: number; focus: number }>({ my: 0, group: 0, focus: 0 });
  const startResize = (event: React.MouseEvent<HTMLDivElement>) => {
    if (isCompactNav) return;
    event.preventDefault();
    const startX = event.clientX;
    const startWidth = navWidth;
    let latestWidth = startWidth;
    setResizing(true);
    const prevCursor = document.body.style.cursor;
    const prevSelect = document.body.style.userSelect;
    document.body.style.cursor = 'col-resize';
    document.body.style.userSelect = 'none';
    const onMouseMove = (moveEvent: MouseEvent) => {
      latestWidth = clampNavWidth(startWidth + (moveEvent.clientX - startX));
      setNavWidth(latestWidth);
    };
    const onMouseUp = () => {
      setResizing(false);
      document.body.style.cursor = prevCursor;
      document.body.style.userSelect = prevSelect;
      try { localStorage.setItem(LS_WIDTH_KEY, String(latestWidth)); } catch { /* noop */ }
      window.removeEventListener('mousemove', onMouseMove);
      window.removeEventListener('mouseup', onMouseUp);
    };
    window.addEventListener('mousemove', onMouseMove);
    window.addEventListener('mouseup', onMouseUp);
  };
  const resetNavWidth = () => {
    setNavWidth(DEFAULT_NAV_WIDTH);
    try { localStorage.setItem(LS_WIDTH_KEY, String(DEFAULT_NAV_WIDTH)); } catch { /* noop */ }
  };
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
  useEffect(() => {
    if (!mobileMode || !onClose) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [mobileMode, onClose]);
  // On mobile (<768px) render a full overlay drawer instead of the 48px icon rail.
  // For tablet/narrow desktop (768px–899px), keep the compact rail automatically.
  const isCompactNav = mobileMode ? false : (collapsed || compactViewport);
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
  const currentGroup = navConfig.find(group => group.children.some(child => checkChildActive(child, pathname)))
    || (pathname === '/dcim' || pathname.startsWith('/dcim/')
      ? navConfig.find(g => g.id === 'dcim-group')
      : undefined)
    || (pathname.startsWith('/ai') ? navConfig.find(g => g.id === 'ai-center-group') : undefined);
  const [expandedNestedIds, setExpandedNestedIds] = useState<string[]>([]);
  useEffect(() => {
    if (currentGroup?.id === 'ipam-group') {
      setExpandedNestedIds(['ipam-workbench', 'ipam-terminal-tools']);
    }
  }, [currentGroup?.id]);
  // Reveal the active section without closing other sections the user opened.
  useEffect(() => {
    const activeNestedParent = currentGroup?.children.find(child => child.children?.some(nestedChild => checkChildActive(nestedChild, pathname)) );
    setExpandedNestedIds(current => {
      const visibleIds = current.filter(id => currentGroup?.children.some(child => child.id === id));
      return activeNestedParent && !visibleIds.includes(activeNestedParent.id) ? [...visibleIds, activeNestedParent.id] : visibleIds;
    });
  }, [currentGroup?.id, pathname]);
  useEffect(() => {
    if (currentGroup?.id !== 'tickets' || !currentUser) return;
    let isMounted = true;
    const fetchCounts = async () => {
      try {
        if (!checkModule('enterprise')) return;
        const token = localStorage.getItem('netops_token');
        const headers = token ? { Authorization: `Bearer ${token}` } : undefined;
        const resp = await fetch('/api/change-orders/summary', { headers });
        if (!resp.ok) return;
        const payload = await resp.json();
        if (!isMounted || !payload?.success || !payload?.data) return;
        const data = payload.data;
        const nextCounts = {
          my: Number(data.my_todo_count ?? 0),
          group: Number(data.group_todo_count ?? 0),
          focus: data.bookmarked_count !== undefined ? Number(data.bookmarked_count || 0) : 0,
        };
        if (data.bookmarked_count === undefined && currentUser.id) {
          const respFoc = await fetch(`/api/change-orders?page=1&page_size=1&bookmarked=${encodeURIComponent(currentUser.id)}`, { headers });
          const dataFoc = await respFoc.json();
          if (dataFoc?.success) nextCounts.focus = Number(dataFoc.total || 0);
        }
        if (isMounted) setTodoCounts(nextCounts);
      } catch (e) {
        console.error('Failed to fetch todo counts', e);
      }
    };
    fetchCounts();
    const handleRefresh = () => { fetchCounts(); };
    window.addEventListener('refresh-todo-badge', handleRefresh);
    return () => { isMounted = false; window.removeEventListener('refresh-todo-badge', handleRefresh); };
  }, [currentGroup?.id, currentUser?.id, currentUser?.username, currentUser?.change_groups]);
  if (!currentGroup) return null;
  const canView = (item: any) => canViewNavItem(item, userRole, currentUser, entitlements);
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
    if (mobileMode) onClose?.();
  };
  const groupLabel = zh ? currentGroup.label : (currentGroup.labelEn || currentGroup.label);
  const GroupIcon = currentGroup.icon ? iconMap[currentGroup.icon] : undefined;
  const asideElement = (
    <aside
      role={mobileMode ? 'dialog' : undefined}
      aria-modal={mobileMode ? true : undefined}
      aria-label={mobileMode ? groupLabel : undefined}
      className={
        mobileMode
          ? 'nx-mobile-drawer fixed inset-y-0 left-0 z-50 flex flex-col w-[min(85vw,300px)] h-[100dvh] border-r shadow-2xl select-none pt-safe animate-[fadeIn_0.2s_ease-out]'
          : `relative flex-shrink-0 flex flex-col h-full border-r select-none animate-[fadeIn_0.2s_ease-out] ${resizing ? '' : 'transition-all duration-200'}`
      }
      style={
        mobileMode
          ? { background: 'var(--sidebar-bg)', borderColor: 'var(--header-border)' }
          : { width: isCompactNav ? 48 : navWidth, background: 'var(--sidebar-bg)', borderColor: 'var(--header-border)' }
      }
    >
      {!mobileMode && !isCompactNav && (
        <div
          role="separator"
          aria-orientation="vertical"
          aria-label={zh ? '拖拽调整侧边栏宽度（双击恢复默认）' : 'Drag to resize sidebar (double-click to reset)'}
          title={zh ? '拖拽调整宽度，双击恢复默认' : 'Drag to resize, double-click to reset'}
          onMouseDown={startResize}
          onDoubleClick={resetNavWidth}
          className="absolute top-0 right-0 bottom-0 w-1.5 cursor-col-resize z-20 transition-colors hover:bg-[#0078d4]/30 active:bg-[#0078d4]/50"
        />
      )}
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
          <span className="text-[13px] font-semibold truncate flex-1" style={{ color: 'var(--muted-text)' }} > {groupLabel} </span>
          {mobileMode && (
            <button
              type="button"
              onClick={() => onClose?.()}
              aria-label={zh ? '关闭导航' : 'Close navigation'}
              className="nx-touch-target inline-flex items-center justify-center w-11 h-11 -mr-1.5 rounded-lg transition-colors hover:bg-[var(--app-hover-bg)]"
              style={{ color: 'var(--muted-text)' }}
            >
              <X size={18} />
            </button>
          )}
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
                style={{height: 36, color: active ? ACCENT : 'var(--body-text)', background: active ? 'rgba(0,120,212,0.08)' : 'transparent',}}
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
                    setExpandedNestedIds(current => current.includes(child.id) ? current.filter(id => id !== child.id) : [...current, child.id]);
                  }}
                  aria-expanded={nestedExpanded}
                  aria-controls={`module-nav-${child.id}`}
                  className="flex min-h-9 w-full items-center gap-2.5 px-3 py-2 rounded-lg text-[13px] transition-colors hover:bg-[var(--app-hover-bg)]"
                  style={{color: nestedActive ? ACCENT : 'var(--body-text)', fontWeight: nestedActive ? 600 : 500,}}
                >
                  {Icon && (
                    <Icon size={15} strokeWidth={nestedActive ? 2 : 1.7} className="flex-shrink-0" style={{ color: nestedActive ? ACCENT : 'var(--muted-text)' }} />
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
                          {isPathLocked(nestedChild.path) && (
                            <Lock size={11} className="shrink-0 text-amber-500/80" />
                          )}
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
              style={{color: active ? ACCENT : 'var(--body-text)', background: active ? 'rgba(0,120,212,0.08)' : 'transparent', fontWeight: active ? 600 : 400,}}
              onMouseEnter={e => {
                if (!active) e.currentTarget.style.background = 'var(--app-hover-bg)';
              }}
              onMouseLeave={e => {
                if (!active) e.currentTarget.style.background = 'transparent';
              }}
            >
              {/* Left active bar */}
              <span aria-hidden className="absolute left-0 top-1.5 bottom-1.5 w-[3px] rounded-full transition-opacity" style={{ background: ACCENT, opacity: active ? 1 : 0 }} />
              {Icon && (
                <Icon size={15} strokeWidth={active ? 2 : 1.7} className="flex-shrink-0" style={{ color: active ? ACCENT : 'var(--muted-text)', }} />
              )}
              <span className="truncate flex-1 text-left">{label}</span>
              {isPathLocked(child.path) && (
                <Lock size={12} className="shrink-0 text-amber-500/80" />
              )}
              {child.id === 'my-todo' && todoCounts.my > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-rose-500 text-white leading-none min-w-[16px] text-center"> {todoCounts.my} </span>
              )}
              {child.id === 'group-todo' && todoCounts.group > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-amber-500 text-white leading-none min-w-[16px] text-center"> {todoCounts.group} </span>
              )}
              {child.id === 'my-focus' && todoCounts.focus > 0 && (
                <span className="px-1.5 py-0.5 text-[10px] font-bold rounded-full bg-indigo-500 text-white leading-none min-w-[16px] text-center"> {todoCounts.focus} </span>
              )}
            </button>
          );
          })()}
          </React.Fragment>
        ))}
      </nav>
      {/* Collapse toggle (desktop/tablet only) */}
      {!mobileMode && (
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
      )}
      {/* Version Info Footer */}
      {!isCompactNav && (
        <div
          className={`px-3 py-3 border-t flex flex-col gap-1 flex-shrink-0 ${mobileMode ? 'pb-[calc(0.75rem+var(--safe-bottom))]' : ''}`}
          style={{ borderColor: 'var(--header-border)', background: 'var(--app-hover-bg)' }}
        >
          <div className="flex items-center justify-between">
            <span className="text-[9px] font-bold uppercase tracking-wider" style={{ color: 'var(--dim-text)' }}> {zh ? '版本' : 'VER'} </span>
            <span className="text-[10px] font-mono font-bold" style={{ color: ACCENT }}> v{systemInfo?.version || '1.0.9'} </span>
          </div>
        </div>
      )}
    </aside>
  );
  if (!mobileMode) return asideElement;
  return (
    <>
      <div
        data-testid="mobile-nav-backdrop"
        aria-hidden="true"
        className="fixed inset-0 z-[45] bg-black/40"
        onClick={() => onClose?.()}
      />
      {asideElement}
    </>
  );
};

export default ModuleSubNav;

