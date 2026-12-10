import React, { useCallback, useEffect, useState } from 'react';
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

interface BusinessPortalProps {
  session: BusinessSession;
}

/** Stand-alone shell for Sales / Business Staff accounts, built from the same pages as the console. */
const BusinessPortal: React.FC<BusinessPortalProps> = ({ session }) => {
  const zh = (session.preferred_language || 'zh') !== 'en';
  const language = zh ? 'zh' : 'en';
  const isStaff = session.role_profile === BUSINESS_STAFF_PROFILE;
  const [page, setPage] = useState<PortalPage>(() => portalPageFromPath(typeof window !== 'undefined' ? window.location.pathname : '', isStaff));
  const [toast, setToast] = useState('');

  const leave = useCallback(() => {
    localStorage.removeItem('netops_token');
    sessionStorage.removeItem('netops_session_snapshot');
    window.location.replace('/');
  }, []);

  const logout = () => {
    if (!localStorage.getItem('netops_token')) return leave();
    void fetch('/api/logout', { method: 'POST', headers: authHeaders(), keepalive: true }).catch(() => undefined).finally(leave);
  };

  useEffect(() => {
    window.addEventListener('netops:auth-expired', leave);
    const onPop = () => setPage(portalPageFromPath(window.location.pathname, isStaff));
    window.addEventListener('popstate', onPop);
    return () => { window.removeEventListener('netops:auth-expired', leave); window.removeEventListener('popstate', onPop); };
  }, [leave, isStaff]);

  useEffect(() => {
    if (!toast) return undefined;
    const timer = window.setTimeout(() => setToast(''), 4000);
    return () => window.clearTimeout(timer);
  }, [toast]);

  const go = (next: PortalPage) => {
    setPage(next);
    if (window.location.pathname !== PAGE_PATHS[next]) window.history.pushState(null, '', PAGE_PATHS[next]);
  };

  const items: { key: PortalPage; label: string; icon: LucideIcon }[] = [
    { key: 'workbench', label: zh ? '业务工作台' : 'Workbench', icon: LayoutDashboard },
    ...(!isStaff ? [{ key: 'services' as PortalPage, label: zh ? '我的线路' : 'My services', icon: Globe }] : []),
    { key: 'checks', label: zh ? '资源核查' : 'Resource checks', icon: ClipboardCheck },
    { key: 'activations', label: zh ? '开通实施' : 'Activations', icon: Rocket },
  ];

  const onNavigate = (target: WorkbenchTarget) => go(target === 'services' ? 'services' : target);

  return (
    <div className="flex h-screen flex-col bg-[var(--ui-bg,#f7f8fa)] text-[var(--ui-fg)]">
      <header className="flex h-14 shrink-0 items-center justify-between border-b border-[var(--header-border,var(--ui-border))] bg-[var(--header-bg,var(--ui-surface))] px-5">
        <div className="flex items-center gap-2.5">
          <span className="flex h-8 w-8 items-center justify-center rounded-lg bg-[var(--ui-accent)] text-white"><Briefcase size={16} aria-hidden="true" /></span>
          <div>
            <p className="text-sm font-semibold leading-tight">{zh ? '业务运营' : 'Business Operations'}</p>
            <p className="text-[11px] leading-tight text-[var(--ui-fg-muted)]">Nexora</p>
          </div>
        </div>
        <div className="flex items-center gap-3 text-sm">
          <span className="text-[var(--ui-fg-muted)]">{session.display_name || session.username}{zh ? (isStaff ? ' · 业务人员' : ' · 销售') : ''}</span>
          <ActionButton size="sm" icon={LogOut} onClick={logout}>{zh ? '退出' : 'Sign out'}</ActionButton>
        </div>
      </header>
      <div className="flex min-h-0 flex-1">
        <nav aria-label={zh ? '业务运营导航' : 'Business navigation'} className="w-52 shrink-0 border-r border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-4">
          <ul className="space-y-1">
            {items.map((item) => (
              <li key={item.key}>
                <button type="button" aria-current={page === item.key ? 'page' : undefined} onClick={() => go(item.key)}
                  className={`flex w-full items-center gap-2.5 rounded-lg px-3 py-2 text-left text-[13px] font-medium transition-colors ${page === item.key
                    ? 'bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)]'
                    : 'text-[var(--ui-fg-muted)] hover:bg-[var(--ui-surface-muted)] hover:text-[var(--ui-fg)]'}`}>
                  <item.icon size={15} aria-hidden="true" />{item.label}
                </button>
              </li>
            ))}
          </ul>
        </nav>
        <main className="min-w-0 flex-1">
          {page === 'workbench' && <WorkbenchPage language={language} onNavigate={onNavigate} />}
          {page === 'services' && !isStaff && <MyServicesPage language={language} />}
          {page === 'checks' && <RequestListPage key="checks" language={language} kind="resource_check" canCreate={!isStaff} onToast={setToast} />}
          {page === 'activations' && <RequestListPage key="acts" language={language} kind="activation" defaultScope={isStaff ? 'todo' : 'mine'} onToast={setToast} />}
        </main>
      </div>
      {toast && (
        <div role="status" aria-live="polite" className="fixed right-5 top-16 z-[120] rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-4 py-2.5 text-sm shadow-lg">{toast}</div>
      )}
    </div>
  );
};

export default BusinessPortal;
