import React, { useCallback, useEffect, useRef, useState } from 'react';
import { authHeaders } from '../../api/http';
import {
  BUSINESS_STAFF_PROFILE,
  formatBandwidth,
  monitoringStatusLabel,
  type BusinessSession,
} from '../../domain/businessProfile';
import { BusinessWorkbench } from './BusinessRequests';

export interface MyServiceEndpoint {
  endpoint_key: string;
  name: string;
  site_name?: string | null;
}

export interface MyServiceItem {
  id: string;
  service_code: string;
  name: string;
  service_type: string;
  status: string;
  delivery_status?: string;
  customer_name?: string | null;
  contracted_down_bps?: number | null;
  contracted_up_bps?: number | null;
  updated_at?: string;
  monitoring_status?: string;
  last_sample_at?: string | null;
  latest_rtt_ms?: number | null;
  latest_loss_percent?: number | null;
  endpoints?: MyServiceEndpoint[];
}

interface QualityPoint {
  observed_at: string;
  path_scope: string;
  status: string;
  valid: boolean;
  rtt_ms: number | null;
  loss_percent: number | null;
}

type QualityRange = '1h' | '24h' | '7d' | '30d';

/** Summary over valid samples only; no samples means no numbers. */
export function summarizeQuality(points: QualityPoint[]) {
  const valid = points.filter((p) => p.valid);
  const rtts = valid.map((p) => p.rtt_ms).filter((v): v is number => typeof v === 'number');
  const losses = valid.map((p) => p.loss_percent).filter((v): v is number => typeof v === 'number');
  return {
    total: points.length,
    valid: valid.length,
    coverage: points.length ? Math.round((valid.length / points.length) * 100) : null,
    avgRtt: rtts.length ? Math.round((rtts.reduce((a, b) => a + b, 0) / rtts.length) * 10) / 10 : null,
    maxLoss: losses.length ? Math.max(...losses) : null,
  };
}

const fmtNumber = (value: number | null | undefined, unit: string) =>
  typeof value === 'number' ? `${value}${unit}` : '—';

interface ListResponse {
  items: MyServiceItem[];
  total: number;
  page: number;
  page_size: number;
}

type LoadState = 'loading' | 'ready' | 'empty' | 'forbidden' | 'disabled' | 'error';

const PAGE_SIZE = 20;
const REFRESH_MS = 60_000;

const SERVICE_TYPES: Record<string, [string, string]> = {
  l3vpn: ['MPLS L3VPN', 'MPLS L3VPN'],
  l2vpn: ['L2VPN', 'L2VPN'],
  sdwan_overlay: ['SD-WAN', 'SD-WAN'],
  ipsec_vpn: ['IPsec VPN', 'IPsec VPN'],
  cloud_private: ['云专线', 'Cloud private line'],
  other: ['其他', 'Other'],
  unknown: ['未分类', 'Unclassified'],
};

const endpointText = (item: MyServiceItem) =>
  (item.endpoints || []).map((e) => e.name || e.site_name || e.endpoint_key).filter(Boolean).join(' ↔ ') || '—';

async function readError(response: Response): Promise<{ code?: string }> {
  try {
    const body = await response.json();
    return typeof body?.detail === 'object' && body.detail ? body.detail : {};
  } catch {
    return {};
  }
}

export const MyServicesView: React.FC<{ zh: boolean }> = ({ zh }) => {
  const [state, setState] = useState<LoadState>('loading');
  const [data, setData] = useState<ListResponse>({ items: [], total: 0, page: 1, page_size: PAGE_SIZE });
  const [search, setSearch] = useState('');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<MyServiceItem | null>(null);
  const requestSeq = useRef(0);

  const load = useCallback(async () => {
    const seq = ++requestSeq.current;
    const params = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
    if (query) params.set('search', query);
    try {
      const response = await fetch(`/api/business/my-services?${params}`, { headers: authHeaders() });
      if (seq !== requestSeq.current) return; // a newer search or page superseded this one
      if (response.status === 401) {
        // Session expired or revoked: leave the portal and sign in again.
        localStorage.removeItem('netops_token');
        sessionStorage.removeItem('netops_session_snapshot');
        window.location.replace('/');
        return;
      }
      if (response.status === 403) {
        const detail = await readError(response);
        setState(detail.code === 'BUSINESS_OPS_DISABLED' ? 'disabled' : 'forbidden');
        return;
      }
      if (!response.ok) {
        setState('error');
        return;
      }
      const body = (await response.json()) as ListResponse;
      if (seq !== requestSeq.current) return;
      setData(body);
      setState(body.total === 0 ? 'empty' : 'ready');
    } catch {
      if (seq === requestSeq.current) setState('error');
    }
  }, [page, query]);

  useEffect(() => {
    setState((current) => (current === 'ready' ? current : 'loading'));
    void load();
  }, [load]);

  // Refresh the visible page every 60 s, only while the tab is visible.
  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void load();
    }, REFRESH_MS);
    return () => window.clearInterval(timer);
  }, [load]);

  const totalPages = Math.max(1, Math.ceil(data.total / PAGE_SIZE));
  const typeLabel = (type: string) => (SERVICE_TYPES[type] || SERVICE_TYPES.unknown)[zh ? 0 : 1];

  return (
    <section aria-label={zh ? '我的线路' : 'My services'} className="space-y-4">
      <form
        className="flex flex-wrap items-center gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          setPage(1);
          setQuery(search.trim());
        }}
      >
        <input
          aria-label={zh ? '搜索业务编号、名称或客户' : 'Search code, name or customer'}
          value={search}
          maxLength={100}
          onChange={(event) => setSearch(event.target.value)}
          placeholder={zh ? '业务编号 / 名称 / 客户' : 'Code / name / customer'}
          className="w-72 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-sm"
        />
        <button type="submit" className="rounded-lg bg-[var(--ui-accent)] px-3 py-2 text-sm font-semibold text-white">
          {zh ? '搜索' : 'Search'}
        </button>
        <span className="text-xs text-[var(--ui-fg-muted)]">
          {zh ? `共 ${data.total} 条，每 60 秒自动刷新` : `${data.total} services, refreshed every 60 s`}
        </span>
      </form>

      {state === 'loading' && <p role="status" className="text-sm text-[var(--ui-fg-muted)]">{zh ? '正在加载…' : 'Loading…'}</p>}
      {state === 'disabled' && (
        <p role="alert" className="text-sm text-[var(--ui-fg-muted)]">
          {zh ? '业务运营功能尚未开放，请联系管理员。' : 'Business operations are not enabled yet. Contact an administrator.'}
        </p>
      )}
      {state === 'forbidden' && (
        <p role="alert" className="text-sm text-red-600">{zh ? '当前账号无权查看线路。' : 'This account may not view services.'}</p>
      )}
      {state === 'error' && (
        <p role="alert" className="text-sm text-red-600">
          {zh ? '加载失败，请稍后重试。' : 'Failed to load. Try again later.'}{' '}
          <button type="button" className="underline" onClick={() => void load()}>{zh ? '重试' : 'Retry'}</button>
        </p>
      )}
      {state === 'empty' && (
        <p className="text-sm text-[var(--ui-fg-muted)]">
          {query
            ? (zh ? '没有符合条件的线路。' : 'No matching services.')
            : (zh ? '目前没有分配给你的线路。' : 'No services are assigned to you yet.')}
        </p>
      )}

      {state === 'ready' && (
        <div className="overflow-x-auto rounded-xl border border-[var(--ui-border)]">
          <table className="w-full text-left text-sm">
            <thead className="bg-[var(--ui-surface-muted)] text-xs text-[var(--ui-fg-muted)]">
              <tr>
                <th className="px-4 py-3">{zh ? '业务编号' : 'Code'}</th>
                <th className="px-4 py-3">{zh ? '名称' : 'Name'}</th>
                <th className="px-4 py-3">{zh ? '客户' : 'Customer'}</th>
                <th className="px-4 py-3">{zh ? '类型' : 'Type'}</th>
                <th className="px-4 py-3">{zh ? '端点' : 'Endpoints'}</th>
                <th className="px-4 py-3">{zh ? '签约带宽（下/上）' : 'Contracted (down/up)'}</th>
                <th className="px-4 py-3">{zh ? '监控' : 'Monitoring'}</th>
                <th className="px-4 py-3">{zh ? '最新时延（往返）' : 'Latest RTT'}</th>
                <th className="px-4 py-3">{zh ? '丢包' : 'Loss'}</th>
                <th className="px-4 py-3">{zh ? '更新时间' : 'Updated'}</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((item) => (
                <tr
                  key={item.id}
                  tabIndex={0}
                  onClick={() => setSelected(item)}
                  onKeyDown={(event) => { if (event.key === 'Enter') setSelected(item); }}
                  className="cursor-pointer border-t border-[var(--ui-border)] hover:bg-[var(--ui-surface-muted)]"
                >
                  <td className="px-4 py-3 font-mono text-xs">{item.service_code}</td>
                  <td className="px-4 py-3 font-medium">{item.name}</td>
                  <td className="px-4 py-3">{item.customer_name || (zh ? '未关联' : 'Not linked')}</td>
                  <td className="px-4 py-3">{typeLabel(item.service_type)}</td>
                  <td className="px-4 py-3">{endpointText(item)}</td>
                  <td className="px-4 py-3">
                    {formatBandwidth(item.contracted_down_bps, zh)} / {formatBandwidth(item.contracted_up_bps, zh)}
                  </td>
                  <td className="px-4 py-3">{monitoringStatusLabel(item.monitoring_status, zh)}</td>
                  <td className="px-4 py-3">{fmtNumber(item.latest_rtt_ms, ' ms')}</td>
                  <td className="px-4 py-3">{fmtNumber(item.latest_loss_percent, '%')}</td>
                  <td className="px-4 py-3 text-xs">{item.last_sample_at ? new Date(item.last_sample_at).toLocaleString() : '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {state === 'ready' && totalPages > 1 && (
        <nav className="flex items-center gap-2 text-sm" aria-label={zh ? '分页' : 'Pagination'}>
          <button type="button" disabled={page <= 1} onClick={() => setPage(page - 1)} className="rounded border px-2 py-1 disabled:opacity-40">
            {zh ? '上一页' : 'Previous'}
          </button>
          <span>{page} / {totalPages}</span>
          <button type="button" disabled={page >= totalPages} onClick={() => setPage(page + 1)} className="rounded border px-2 py-1 disabled:opacity-40">
            {zh ? '下一页' : 'Next'}
          </button>
        </nav>
      )}

      {selected && (
        <aside
          role="dialog"
          aria-label={selected.name}
          className="fixed inset-y-0 right-0 z-50 w-full max-w-md space-y-3 overflow-y-auto border-l border-[var(--ui-border)] bg-[var(--ui-surface)] p-6 shadow-xl"
        >
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="font-mono text-xs text-[var(--ui-fg-muted)]">{selected.service_code}</p>
              <h2 className="text-lg font-semibold">{selected.name}</h2>
            </div>
            <button type="button" onClick={() => setSelected(null)} className="text-sm underline">{zh ? '关闭' : 'Close'}</button>
          </div>
          <dl className="grid grid-cols-3 gap-y-2 text-sm">
            <dt className="text-[var(--ui-fg-muted)]">{zh ? '客户' : 'Customer'}</dt>
            <dd className="col-span-2">{selected.customer_name || (zh ? '未关联' : 'Not linked')}</dd>
            <dt className="text-[var(--ui-fg-muted)]">{zh ? '类型' : 'Type'}</dt>
            <dd className="col-span-2">{typeLabel(selected.service_type)}</dd>
            <dt className="text-[var(--ui-fg-muted)]">{zh ? '端点' : 'Endpoints'}</dt>
            <dd className="col-span-2">{endpointText(selected)}</dd>
            <dt className="text-[var(--ui-fg-muted)]">{zh ? '签约带宽' : 'Contracted'}</dt>
            <dd className="col-span-2">
              {zh ? '下行 ' : 'Down '}{formatBandwidth(selected.contracted_down_bps, zh)}，
              {zh ? '上行 ' : 'up '}{formatBandwidth(selected.contracted_up_bps, zh)}
            </dd>
            <dt className="text-[var(--ui-fg-muted)]">{zh ? '监控' : 'Monitoring'}</dt>
            <dd className="col-span-2">{monitoringStatusLabel(selected.monitoring_status, zh)}</dd>
          </dl>
          <QualityPanel serviceId={selected.id} zh={zh} />
        </aside>
      )}
    </section>
  );
};

const QualityPanel: React.FC<{ serviceId: string; zh: boolean }> = ({ serviceId, zh }) => {
  const [range, setRange] = useState<QualityRange>('24h');
  const [points, setPoints] = useState<QualityPoint[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setPoints(null);
    setFailed(false);
    fetch(`/api/business/my-services/${encodeURIComponent(serviceId)}/quality?range=${range}`, { headers: authHeaders() })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error(String(r.status)))))
      .then((body) => { if (!cancelled) setPoints(body.points || []); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [serviceId, range]);
  const summary = points ? summarizeQuality(points) : null;
  return (
    <section className="space-y-2 rounded-lg bg-[var(--ui-surface-muted)] p-3 text-sm" aria-label={zh ? '线路质量' : 'Path quality'}>
      <div className="flex items-center gap-1">
        {(['1h', '24h', '7d', '30d'] as QualityRange[]).map((value) => (
          <button key={value} type="button" onClick={() => setRange(value)}
            className={`rounded px-2 py-0.5 text-xs ${range === value ? 'bg-[var(--ui-accent)] text-white' : 'border'}`}>{value}</button>
        ))}
      </div>
      {failed && <p className="text-xs text-red-600">{zh ? '质量数据加载失败。' : 'Failed to load quality.'}</p>}
      {!failed && !summary && <p className="text-xs">{zh ? '加载中…' : 'Loading…'}</p>}
      {summary && summary.total === 0 && (
        <p className="text-xs text-[var(--ui-fg-muted)]">{zh ? '该时间段没有监测样本，不显示任何数值。' : 'No samples in this range; nothing is shown.'}</p>
      )}
      {summary && summary.total > 0 && (
        <dl className="grid grid-cols-2 gap-1 text-xs">
          <dt>{zh ? '样本 / 有效' : 'Samples / valid'}</dt><dd>{summary.total} / {summary.valid}（{summary.coverage}%）</dd>
          <dt>{zh ? '平均往返时延' : 'Avg RTT'}</dt><dd>{fmtNumber(summary.avgRtt, ' ms')}</dd>
          <dt>{zh ? '最大丢包' : 'Max loss'}</dt><dd>{fmtNumber(summary.maxLoss, '%')}</dd>
        </dl>
      )}
      <p className="text-[10px] text-[var(--ui-fg-muted)]">{zh ? '时延为往返时间；未采集到的样本不计入，也不当作丢包。' : 'RTT is round-trip; unmeasured samples are excluded, not counted as loss.'}</p>
    </section>
  );
};

interface BusinessPortalProps {
  session: BusinessSession;
}

/** Stand-alone shell for Sales / Business Staff accounts. */
const BusinessPortal: React.FC<BusinessPortalProps> = ({ session }) => {
  const zh = (session.preferred_language || 'zh') !== 'en';
  const logout = () => {
    const token = localStorage.getItem('netops_token');
    const done = () => {
      localStorage.removeItem('netops_token');
      sessionStorage.removeItem('netops_session_snapshot');
      window.location.replace('/');
    };
    if (!token) return done();
    void fetch('/api/logout', { method: 'POST', headers: authHeaders(), keepalive: true }).catch(() => undefined).finally(done);
  };
  const isStaff = session.role_profile === BUSINESS_STAFF_PROFILE;
  const [tab, setTab] = useState<'services' | 'requests'>(isStaff ? 'requests' : 'services');
  const tabButton = (key: 'services' | 'requests', label: string) => (
    <button type="button" onClick={() => setTab(key)} aria-pressed={tab === key}
      className={`rounded px-2 py-1 font-medium ${tab === key ? 'bg-[var(--ui-surface-muted)]' : ''}`}>{label}</button>
  );

  return (
    <div className="min-h-screen bg-[var(--ui-bg,#f7f8fa)] text-[var(--ui-fg)]">
      <header className="flex items-center justify-between border-b border-[var(--ui-border)] bg-[var(--ui-surface)] px-6 py-3">
        <div className="flex items-center gap-3">
          <span className="text-base font-semibold">Nexora · {zh ? '业务运营' : 'Business Operations'}</span>
          <nav className="flex gap-1 text-sm">
            {!isStaff && tabButton('services', zh ? '我的线路' : 'My services')}
            {tabButton('requests', zh ? '业务工单' : 'Requests')}
          </nav>
        </div>
        <div className="flex items-center gap-3 text-sm">
          <span>{session.display_name || session.username}{zh ? (isStaff ? '（业务人员）' : '（销售）') : ''}</span>
          <button type="button" onClick={logout} className="rounded border border-[var(--ui-border)] px-3 py-1">{zh ? '退出' : 'Sign out'}</button>
        </div>
      </header>
      <main className="mx-auto max-w-6xl px-6 py-6">
        {tab === 'services' && !isStaff ? (
          <>
            <h1 className="mb-4 text-xl font-semibold">{zh ? '我的线路' : 'My services'}</h1>
            <MyServicesView zh={zh} />
          </>
        ) : (
          <>
            <h1 className="mb-4 text-xl font-semibold">{zh ? '业务工单' : 'Requests'}</h1>
            <BusinessWorkbench zh={zh} allowCreate={!isStaff} />
          </>
        )}
      </main>
    </div>
  );
};

export default BusinessPortal;
