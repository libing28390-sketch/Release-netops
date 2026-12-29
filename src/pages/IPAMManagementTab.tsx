import React, { Suspense, useEffect, useMemo, useState } from 'react';
import { lazyWithRetry as lazy } from '../utils/lazyWithRetry';
import { useLocation, useNavigate } from 'react-router-dom';
import { authHeaders } from '../api/http';
import { cachedIpamFetchJson } from './IPVlan/ipamReferenceCache';

// Lazy load children to optimize initial package size
const PrefixManagementTab = lazy(() => import('./IPVlan/PrefixManagementTab'));
const IPAddressTab = lazy(() => import('./IPVlan/IPAddressTab'));
const IPPoolTab = lazy(() => import('./IPVlan/IPPoolTab'));
const VIPManagementTab = lazy(() => import('./IPVlan/VIPManagementTab'));
const DHCPLeaseTab = lazy(() => import('./IPVlan/DHCPLeaseTab'));
const IPUtilizationTab = lazy(() => import('./IPVlan/IPUtilizationTab'));
const IPReconciliationTab = lazy(() => import('./IPVlan/IPReconciliationTab'));
const DiscoveredEndpointsTab = lazy(() => import('./IPVlan/DiscoveredEndpointsTab'));
const DeviceRoutingContextTab = lazy(() => import('./IPVlan/DeviceRoutingContextTab'));
const FhrpGroupsTab = lazy(() => import('./IPVlan/FhrpGroupsTab'));
const IPAMNativeModelsTab = lazy(() => import('./IPVlan/IPAMNativeModelsTab'));
const IPLocatorPage = lazy(() => import('./IPLocatorPage'));

interface IPAMPrefixContext { id: string; prefix: string; name?: string; tenant_id?: string | null;}

interface IPAMManagementTabProps { language: string; t: (key: string) => string; ipamPage: string; currentUser?: { role?: string } | null;}

const lazyPanelFallback = (
  <div className="flex min-h-[240px] items-center justify-center rounded-2xl border border-black/5 bg-white/70 text-sm text-black/40"> Loading IPAM panel... </div>
);

const IPAMManagementTab: React.FC<IPAMManagementTabProps> = ({ language, t, ipamPage, currentUser }) => {
  const navigate = useNavigate();
  const location = useLocation();
  const zh = language === 'zh';
  const currentUserRole = currentUser?.role;
  const [prefixes, setPrefixes] = useState<IPAMPrefixContext[]>([]);
  const prefixId = useMemo( () => new URLSearchParams(location.search).get('prefix_id') || '', [location.search], );
  const showsPrefixContextBar = ipamPage === 'pools';
  useEffect(() => {
    // Only the Pools page renders the prefix context selector; loading the full
    // prefix list (with per-prefix capacity metrics) on Prefixes / IP Addresses
    // duplicated the request those pages already make.
    if (!showsPrefixContextBar) return;
    const controller = new AbortController();
    cachedIpamFetchJson<unknown>('/api/ipam/subnets?include_metrics=false', {
      headers: authHeaders(false),
      signal: controller.signal,
    })
      .then((response) => {
        if (controller.signal.aborted || !response.ok) return;
        const payload = response.data as { items?: unknown; data?: unknown } | unknown[] | null;
        const data = Array.isArray(payload) ? payload : (payload?.items || payload?.data || []);
        setPrefixes(Array.isArray(data) ? (data as IPAMPrefixContext[]) : []);
      })
      .catch((error) => {
        if (!controller.signal.aborted) console.error('Failed to load IPAM prefix context', error);
      });
    return () => controller.abort();
  }, [showsPrefixContextBar]);
  const changePrefixContext = (nextPrefixId: string) => {
    const params = new URLSearchParams(location.search);
    if (nextPrefixId) params.set('prefix_id', nextPrefixId);
    else params.delete('prefix_id');
    const query = params.toString();
    navigate(`${location.pathname}${query ? `?${query}` : ''}`);
  };
  return (
    <div className="flex h-full min-h-0 w-full min-w-0 flex-col overflow-hidden bg-slate-50/60 dark:bg-zinc-950">
      {showsPrefixContextBar && (
        <div className="flex flex-shrink-0 flex-col gap-3 border-b border-slate-200/70 dark:border-zinc-800 bg-white/85 dark:bg-zinc-900/85 px-4 py-3 backdrop-blur-xs sm:flex-row sm:items-center sm:justify-between sm:px-6">
          <div className="flex min-w-0 items-center gap-3">
            <span className="whitespace-nowrap text-[11px] font-bold uppercase tracking-wider text-slate-400 dark:text-zinc-500"> {zh ? '当前网段' : 'Current Prefix'} </span>
            <select
              aria-label={zh ? '当前工作网段' : 'Current working prefix'}
              value={prefixId}
              onChange={(event) => changePrefixContext(event.target.value)}
              className="min-w-0 flex-1 max-w-[min(100%,34rem)] rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-800 px-3 py-1.5 text-xs font-semibold text-slate-700 dark:text-zinc-200 outline-none transition focus:border-cyan-50"
            >
              <option value="">{zh ? '全部网段' : 'All prefixes'}</option>
              {prefixes.map((prefix) => (
                <option key={prefix.id} value={prefix.id}>
                  {prefix.prefix}{prefix.name ? ` · ${prefix.name}` : ''}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}
      <div className="min-h-0 w-full min-w-0 flex-1 overflow-hidden">
        <Suspense fallback={lazyPanelFallback}>
          {ipamPage === 'prefixes' && <PrefixManagementTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'ips' && <IPAddressTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'pools' && <IPPoolTab language={language} t={t} prefixId={prefixId} currentUserRole={currentUserRole} />}
          {ipamPage === 'vips' && <VIPManagementTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'dhcp' && <DHCPLeaseTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'utilization' && <IPUtilizationTab language={language} t={t} />}
          {ipamPage === 'reconciliation' && <IPReconciliationTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'endpoints' && <DiscoveredEndpointsTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'routing-contexts' && <DeviceRoutingContextTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'fhrp' && <FhrpGroupsTab language={language} t={t} currentUserRole={currentUserRole} />}
          {ipamPage === 'resources' && <IPAMNativeModelsTab language={language} t={t} />}
          {ipamPage === 'locate' && <IPLocatorPage language={language} t={t} mode="toolbox" />}
        </Suspense>
      </div>
    </div>
  );
};

export default IPAMManagementTab;

