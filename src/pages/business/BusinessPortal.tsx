import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Briefcase, ClipboardCheck, Globe, LayoutDashboard, LogOut, Rocket, type LucideIcon } from 'lucide-react';
import { authHeaders } from '../../api/http';
import { ActionButton } from '../../components/ui/ActionIconButton';
import { BUSINESS_STAFF_PROFILE, type BusinessSession } from '../../domain/businessProfile';
import MyServicesPage from './MyServicesPage';
import RequestListPage from './RequestListPage';
import WorkbenchPage, { type WorkbenchTarget } from './WorkbenchPage';

export { summarizeQuality } from './MyServicesPage';

type PortalPage = 'workbench' | 'services' | 'checks' | 'activations';

const PAGE_PATHS: Record<PortalPage, string> = {
  workbench: '/business/workbench',
  services: '/business/my-services',
  checks: '/business/resource-checks',
  activations: '/business/activations',
};

export function portalPageFromPath(pathname: string, isStaff: boolean): PortalPage {
  const found = (Object.entries(PAGE_PATHS) as [PortalPage, string][]).find(([, path]) => pathname.startsWith(path));
  const page = found ? found[0] : 'workbench';
  return isStaff && page === 'services' ? 'workbench' : page;
}

interface BusinessPortalProps { session: BusinessSession;}

/** Stand-alone shell for Sales / Business Staff accounts, built from the same pages as the console. */
const BusinessPortal: React.FC<BusinessPortalProps> = ({ session }) => {
  const zh = (session.preferred_language || 'zh') !== 'en';
  const language = zh ? 'zh' : 'en';
  const isStaff = session.role_profile === BUSINESS_STAFF_PROFILE;
  const [page, setPage] = useState<PortalPage>(() => portalPageFromPath(typeof window !== 'undefined' ? window.location.pathname : '', isStaff));
  const [toast, setToast] = useState('');
  const [loggingOut, setLoggingOut] = useState(false);
  const mainRef = useRef<HTMLElement>(null);
  const previousPage = useRef(page);
  useEffect(() => {
    if (typeof window !== 'undefined' && window.location.pathname !== PAGE_PATHS[page]) {
      window.history.replaceState(null, '', PAGE_PATHS[page]);
    }
  }, [page]);
  useEffect(() => {
    // A workbench shortcut unmounts on navigation. Keep focus on persistent links otherwise.
    if (previousPage.current !== page && document.activeElement === document.body) {
      mainRef.current?.focus({ preventScroll: true });
    }
    previousPage.current = page;
  }, [page]);
  const leave = useCallback(() => { localStorage.removeItem('netops_token'); sessionStorage.removeItem('netops_session_snapshot'); window.location.replace('/'); }, []);
  const logout = () => {
    if (loggingOut) return;
    setLoggingOut(true);
    if (!localStorage.getItem('netops_token')) return leave();
    void fetch('/api/logout', { method: 'POST', headers: authHeaders(), keepalive: true }).catch(() => undefined).finally(leave);
  };
  useEffect(() => {
    window.addEventListener('netops:auth-expired', leave);
    const onPop = () => setPage(portalPageFromPath(window.location.pathname, isStaff));
    window.addEventListener('popstate', onPop);
    return () => { window.removeEventListener('netops:auth-expired', leave); window.removeEventListener('popstate', onPop); };
  }, [leave, isStaff]);
  useEffect(() => { if (!toast) return undefined; const timer = window.setTimeout(() => setToast(''), 4000); return () => window.clearTimeout(timer); }, [toast]);
  const go = (next: PortalPage) => { setPage(next); if (window.location.pathname !== PAGE_PATHS[next]) window.history.pushState(null, '', PAGE_PATHS[next]); };
  const items: { key: PortalPage; label: string; icon: LucideIcon }[] = [
    { key: 'workbench', label: zh ? '业务工作台' : 'Workbench', icon: LayoutDashboard },
    ...(!isStaff ? [{ key: 'services' as PortalPage, label: zh ? '我的线路' : 'My services', icon: Globe }] : []),
    { key: 'checks', label: zh ? '资源核查' : 'Resource checks', icon: ClipboardCheck },
    { key: 'activations', label: zh ? '开通实施' : 'Activations', icon: Rocket },
  ];
  const onNavigate = (target: WorkbenchTarget) => { if (isStaff && target === 'services') return; go(target); };
  const account = session.display_name || session.username;
  const role = isStaff ? (zh ? '业务人员' : 'Business Staff') : (zh ? '销售' : 'Sales');
  const currentLabel = items.find((item) => item.key === page)?.label;
  return (
    <div lang={language} className="flex h-screen min-w-0 flex-col bg-[var(--ui-bg,#f7f8fa)] text-[var(--ui-fg)] supports-[height:100dvh]:h-[100dvh]">
      <a href="#business-main" className="sr-only focus:not-sr-only focus:fixed focus:left-2 focus:top-2 focus:z-50 focus:rounded-lg focus:bg-[var(--ui-surface)] focus:p-3">
        {zh ? '跳至主要内容' : 'Skip to content'}
      </a>
      <header className="grid min-h-14 shrink-0 grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-2 border-b border-[var(--header-border,var(--ui-border))] bg-[var(--header-bg,var(--ui-surface))] pt-[calc(0.5rem+var(--safe-top))] pb-2 pl-[calc(0.75rem+var(--safe-left))] pr-[calc(0.75rem+var(--safe-right))] sm:grid-cols-[auto_auto_minmax(0,1fr)_auto] sm:gap-x-3 sm:px-5">
        <span className="row-span-2 flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--ui-accent)] text-white sm:row-span-1">
          <Briefcase size={16} aria-hidden="true" />
        </span>
        <div>
          <p className="text-sm font-semibold leading-tight">{zh ? '业务运营' : 'Business Operations'}</p>
          <p className="hidden text-[11px] leading-tight text-[var(--ui-fg-muted)] sm:block">Nexora</p>
        </div>
        <div className="col-start-2 row-start-2 flex min-w-0 items-center gap-1 text-xs text-[var(--ui-fg-muted)] sm:col-start-3 sm:row-start-1 sm:justify-end sm:text-sm">
          <span className="truncate" title={account}>{account}</span>
          <span className="shrink-0">· {role}</span>
        </div>
        <ActionButton size="sm" icon={LogOut} disabled={loggingOut} className="col-start-3 row-span-2 row-start-1 sm:col-start-4 sm:row-span-1" onClick={logout}>
          {zh ? '退出' : 'Sign out'}
        </ActionButton>
      </header>
      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <nav aria-label={zh ? '业务运营导航' : 'Business navigation'}
          className="shrink-0 border-b border-[var(--ui-border)] bg-[var(--ui-surface)] pt-1.5 pb-1.5 pl-[calc(0.375rem+var(--safe-left))] pr-[calc(0.375rem+var(--safe-right))] lg:w-52 lg:overflow-y-auto lg:border-b-0 lg:border-r lg:px-3 lg:py-4">
          <ul className="flex gap-1 overflow-x-auto lg:grid lg:grid-cols-1 lg:overflow-visible">
            {items.map((item) => (
              <li key={item.key} className="shrink-0 lg:shrink">
                <a
                  href={PAGE_PATHS[item.key]}
                  aria-current={page === item.key ? 'page' : undefined}
                  onClick={(event) => {
                    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
                    event.preventDefault();
                    go(item.key);
                  }}
                  className={`flex h-full min-h-[44px] items-center justify-center gap-1.5 whitespace-nowrap rounded-lg px-3 py-2 text-center text-[13px] leading-tight transition-colors focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-[var(--ui-accent)] lg:min-h-10 lg:justify-start lg:text-left ${page === item.key
                    ? 'bg-[var(--ui-accent-subtle)] font-semibold text-[var(--ui-accent)]'
                    : 'font-medium text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)] hover:text-[var(--ui-fg)]'}`}>
                  <item.icon size={16} className="shrink-0" aria-hidden="true" />
                  {item.label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
        <main ref={mainRef} id="business-main" tabIndex={-1} aria-label={currentLabel}
          className="min-h-0 min-w-0 flex-1 focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-[var(--ui-accent)]">
          {page === 'workbench' && <WorkbenchPage language={language} onNavigate={onNavigate} />}
          {page === 'services' && !isStaff && <MyServicesPage language={language} />}
          {page === 'checks' && <RequestListPage key="checks" language={language} kind="resource_check" canCreate={!isStaff} onToast={setToast} />}
          {page === 'activations' && <RequestListPage key="acts" language={language} kind="activation" defaultScope={isStaff ? 'todo' : 'mine'} onOpenChecks={() => go('checks')} onToast={setToast} />}
        </main>
      </div>
      {toast && (
        <div role="status" aria-live="polite" className="pointer-events-none fixed bottom-[calc(1rem+var(--safe-bottom))] right-4 z-[120] max-w-[calc(100%-2rem)] [overflow-wrap:anywhere] rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-4 py-2.5 text-sm shadow-lg">{toast}</div>
      )}
    </div>
  );
};

export default BusinessPortal;

