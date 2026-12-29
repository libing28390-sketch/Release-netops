import { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { authHeaders } from '../../api/http';
import { alertPanelClass } from '../shared';

type Evidence = {
  record: Record<string, string | number | boolean | null>;
  audit?: { action: string; actor_name: string; created_at: string }[];
  maintenance?: { name: string; starts_at: string; ends_at: string }[];
  samples?: { sampled_at: string; collection_status: string; upload_bps?: number; download_bps?: number; in_errors?: number; out_errors?: number; in_discards?: number; out_discards?: number }[];
};

const labels: Record<string, [string, string]> = {
  hostname: ['设备名', 'Hostname'], vendor: ['厂商', 'Vendor'], model: ['型号', 'Model'], platform: ['平台', 'Platform'], role: ['角色', 'Role'],
  site_name: ['站点', 'Site'], snmp_collection_enabled: ['启用 SNMP', 'SNMP enabled'], interface_name: ['接口名', 'Interface'],
  description: ['描述', 'Description'], if_index: ['ifIndex', 'ifIndex'], speed: ['端口带宽 (bps)', 'Port capacity (bps)'],
  interface_role: ['接口用途', 'Interface role'], measurement_scope: ['计量范围', 'Measurement scope'], counter_orientation: ['计数器方向', 'Counter orientation'],
  vrf_name: ['VRF', 'VRF'], title: ['标题', 'Title'], message: ['说明', 'Message'], metric: ['指标', 'Metric'], severity: ['级别', 'Severity'],
  status: ['状态', 'Status'], metric_value: ['观测值', 'Observed value'], threshold_value: ['阈值', 'Threshold'],
  started_at: ['开始时间', 'Started'], last_seen_at: ['最后发现', 'Last seen'], recovered_at: ['恢复时间', 'Recovered'],
};

export function WanCircuitEvidence({ linkId, selection, zh }: { linkId: string; selection: string; zh: boolean }) {
  const split = selection.indexOf(':');
  const kind = selection.slice(0, split);
  const identifier = selection.slice(split + 1);
  const valid = split > 0 && (kind === 'event' ? Boolean(identifier) : (kind === 'interface' || kind === 'device') && ['A', 'Z'].includes(identifier));
  const [result, setResult] = useState<Evidence | null>();
  const section = useRef<HTMLElement>(null);
  useEffect(() => { section.current?.scrollIntoView?.({ block: 'nearest' }); }, []);
  useEffect(() => {
    if (!valid) return;
    const controller = new AbortController();
    const query = new URLSearchParams({ kind, [kind === 'event' ? 'event_id' : 'side']: identifier });
    void fetch(`/api/monitoring/wan-links/${encodeURIComponent(linkId)}/evidence?${query}`, { headers: authHeaders(), signal: controller.signal })
      .then(async (response) => response.ok ? await response.json() as Evidence : null)
      .then((evidence) => { if (!controller.signal.aborted) setResult(evidence); })
      .catch(() => { if (!controller.signal.aborted) setResult(null); });
    return () => controller.abort();
  }, [identifier, kind, linkId, valid]);

  const heading = kind === 'device' ? (zh ? '端点设备详情' : 'Endpoint device details')
    : kind === 'interface' ? (zh ? '端点接口详情' : 'Endpoint interface details') : (zh ? '告警事件详情' : 'Alert event details');
  const showTime = (time: string) => new Date(time).toLocaleString(zh ? 'zh-CN' : 'en-US');
  return <section ref={section} aria-label={heading} className={`${alertPanelClass} p-4`}>
    <div className="flex justify-between gap-2"><h3 className="text-sm font-bold">{heading}</h3><Link to="?" className="text-xs underline">{zh ? '关闭下钻' : 'Close details'}</Link></div>
    {!valid || result === null ? <p role="status" className="mt-2 text-sm">{zh ? '证据不存在、已失效或不可访问。' : 'Evidence is unavailable or access is restricted.'}</p>
      : !result ? <p role="status" className="mt-2 text-sm">{zh ? '加载证据…' : 'Loading evidence…'}</p>
      : <>
        <dl className="mt-2 grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
          {Object.entries(labels).filter(([key]) => result.record[key] != null && result.record[key] !== '').map(([key, label]) => {
            const value = result.record[key];
            return <div key={key} className="contents"><dt>{label[zh ? 0 : 1]}</dt><dd className="break-words">{typeof value === 'boolean' ? (value ? (zh ? '是' : 'Yes') : (zh ? '否' : 'No')) : key.endsWith('_at') && typeof value === 'string' ? showTime(value) : value}</dd></div>;
          })}
        </dl>
        {result.audit?.length ? <ul className="mt-3 space-y-1 text-xs">{result.audit.map((row, index) => <li key={`${row.created_at}-${index}`}>{showTime(row.created_at)} · {row.action} · {row.actor_name || '--'}</li>)}</ul> : null}
        {result.maintenance?.length ? <div className="mt-3 text-xs"><h4 className="font-semibold">{zh ? '时间重叠的线路维护' : 'Overlapping circuit maintenance'}</h4><ul className="mt-1 space-y-1">
          {result.maintenance.map((row, index) => <li key={`${row.starts_at}-${index}`}>{row.name} · {showTime(row.starts_at)} – {showTime(row.ends_at)}</li>)}
        </ul></div> : null}
        {result.samples && (result.samples.length ? <div className="nx-scroll-hint-x mt-3 overflow-x-auto"><table className="min-w-[540px] w-full text-left text-xs tabular-nums">
          <thead><tr><th className="nx-mobile-sticky-col px-2 py-1.5">{zh ? '采样时间' : 'Time'}</th><th className="px-2 py-1.5">{zh ? '采集状态' : 'Status'}</th><th className="px-2 py-1.5">{zh ? '下/上行 bps' : 'Down/up bps'}</th><th className="px-2 py-1.5">{zh ? '入/出错误累计' : 'In/out errors'}</th><th className="px-2 py-1.5">{zh ? '入/出丢弃累计' : 'In/out discards'}</th></tr></thead>
          <tbody>{result.samples.map((sample) => <tr key={sample.sampled_at}><td className="nx-mobile-sticky-col whitespace-nowrap px-2 py-1.5">{showTime(sample.sampled_at)}</td><td className="px-2 py-1.5">{sample.collection_status}</td><td className="whitespace-nowrap px-2 py-1.5">{sample.download_bps ?? '--'} / {sample.upload_bps ?? '--'}</td><td className="whitespace-nowrap px-2 py-1.5">{sample.in_errors ?? '--'} / {sample.out_errors ?? '--'}</td><td className="whitespace-nowrap px-2 py-1.5">{sample.in_discards ?? '--'} / {sample.out_discards ?? '--'}</td></tr>)}</tbody>
        </table></div> : <p className="mt-2 text-sm">{zh ? '当前绑定尚无样本。' : 'The current binding has no samples yet.'}</p>)}
      </>}
  </section>;
}
