/** Sales: the services I own, with monitoring status and a quality detail. */
import React, { useEffect, useState } from 'react';
import { Eye, Globe, RefreshCw } from 'lucide-react';
import { DataTable } from '../../components/DataTable';
import Pagination from '../../components/Pagination';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../components/ui/ActionIconButton';
import { EmptyState } from '../../components/ui/EmptyState';
import { PageHeader } from '../../components/ui/PageHeader';
import { StatusBadge } from '../../components/ui/StatusBadge';
import { TableActionCell, TableActionHeader } from '../../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../../components/ui/TableListControls';
import { TicketDialog, TicketFacts } from '../../components/tickets/TicketUI';
import { formatBandwidth, monitoringStatusLabel } from '../../domain/businessProfile';
import { businessApi, type MyServiceItem, type QualityPoint } from './api';
import { FailureState, LoadingState, PageShell, Section, StaleNotice, segmentedClass, usePagedList } from './components';
import { fmtNumber, formatDateTime, monitoringTone, serviceTypeLabel } from './labels';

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

const endpointText = (item: MyServiceItem) =>
  (item.endpoints || []).map((e) => e.name || e.site_name || e.endpoint_key).filter(Boolean).join(' ↔ ') || '—';

export const MyServicesPage: React.FC<{ language: string }> = ({ language }) => {
  const zh = language === 'zh';
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selected, setSelected] = useState<MyServiceItem | null>(null);
  const { data, phase, stale, reload } = usePagedList<MyServiceItem>(
    (signal) => businessApi.myServices({ search, page, page_size: pageSize }, signal), [search, page, pageSize], { pollMs: 60_000 });
  const rows = data?.items || [];
  const abnormal = rows.filter((r) => ['down', 'degraded', 'stale'].includes(r.monitoring_status || '')).length;

  return (
    <PageShell label={zh ? '我的线路' : 'My services'}>
      <PageHeader
        title={zh ? '我的线路' : 'My services'}
        description={zh ? '只显示分配给你的专线业务。时延为往返时间，未采集到的样本不计入也不当作丢包。' : 'Only services assigned to you. RTT is round-trip; unmeasured samples are excluded.'}
        actions={<ActionButton icon={RefreshCw} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="min-w-[240px] flex-1"
            aria-label={zh ? '搜索业务编号、名称或客户' : 'Search code, name or customer'} placeholder={zh ? '业务编号 / 名称 / 客户' : 'Code / name / customer'}
            onChange={(e) => setSearchInput(e.target.value)} onSearch={() => { setPage(1); setSearch(searchInput.trim()); }}
            onClear={() => { setSearchInput(''); setSearch(''); setPage(1); }} />
          <span className="text-xs text-[var(--ui-fg-muted)]">
            {zh ? `共 ${data?.total ?? 0} 条${abnormal ? `，本页异常 ${abnormal} 条` : ''} · 每 60 秒刷新` : `${data?.total ?? 0} services · refreshes every 60 s`}
          </span>
        </ListToolbar>
        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && (
          <EmptyState className="m-4" icon={Globe}
            title={search ? (zh ? '没有符合条件的线路' : 'No matching services') : (zh ? '目前没有分配给你的线路' : 'No services assigned to you yet')}
            description={zh ? '开通实施归档后，业务会自动归属到发起的销售。' : 'Archived activations are assigned to the requesting sales person.'} />
        )}
        {phase === 'ready' && rows.length > 0 && (
          <div className="overflow-x-auto">
            <DataTable unstyled className="nx-data-table min-w-[1080px] text-[13px]" exportConfig={{ filename: 'my-services', language: zh ? 'zh' : 'en' }}>
              <thead className="sticky top-0 z-10 border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                <tr className="text-xs text-[var(--ui-fg-muted)]">
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '业务编号 · 名称' : 'Service'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户' : 'Customer'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '端点' : 'Endpoints'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '签约带宽（下/上）' : 'Contracted'}</th>
                  <th className="px-4 py-3 text-center font-semibold">{zh ? '状态' : 'State'}</th>
                  <th className="px-4 py-3 text-right font-semibold">{zh ? '最新时延' : 'RTT'}</th>
                  <th className="px-4 py-3 text-right font-semibold">{zh ? '丢包' : 'Loss'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '更新时间' : 'Updated'}</th>
                  <TableActionHeader className="px-4 py-3 text-center font-semibold">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {rows.map((item) => (
                  <tr key={item.id} onClick={() => setSelected(item)} className="cursor-pointer hover:bg-[var(--ui-surface-muted)]">
                    <td className="px-4 py-3">
                      <div className="font-medium">{item.name}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-[var(--ui-fg-muted)]">{item.service_code} · {serviceTypeLabel(item.service_type, zh)}</div>
                    </td>
                    <td className="px-4 py-3">{item.customer_name || <span className="text-[var(--ui-fg-muted)]">{zh ? '未关联' : 'Not linked'}</span>}</td>
                    <td className="max-w-[240px] truncate px-4 py-3" title={endpointText(item)}>{endpointText(item)}</td>
                    <td className="whitespace-nowrap px-4 py-3">{formatBandwidth(item.contracted_down_bps, zh)} / {formatBandwidth(item.contracted_up_bps, zh)}</td>
                    <td className="px-4 py-3 text-center"><StatusBadge tone={monitoringTone(item.monitoring_status)} dot>{monitoringStatusLabel(item.monitoring_status, zh)}</StatusBadge></td>
                    <td className="px-4 py-3 text-right tabular-nums">{fmtNumber(item.latest_rtt_ms, ' ms')}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{fmtNumber(item.latest_loss_percent, '%')}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-[var(--ui-fg-muted)]">{formatDateTime(item.last_sample_at)}</td>
                    <TableActionCell className="px-4 py-3 text-center">
                      <ActionIconGroup label={zh ? '线路操作' : 'Actions'}>
                        <ActionIconButton icon={Eye} label={zh ? `查看 ${item.service_code}` : `View ${item.service_code}`} onClick={(e) => { e.stopPropagation(); setSelected(item); }} />
                      </ActionIconGroup>
                    </TableActionCell>
                  </tr>
                ))}
              </tbody>
            </DataTable>
          </div>
        )}
        <div className="border-t border-[var(--ui-border)]">
          <Pagination currentPage={page} itemsPerPage={pageSize} totalItems={data?.total || 0} onPageChange={setPage}
            onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible />
        </div>
      </div>
      {selected && <ServiceDialog item={selected} language={language} onClose={() => setSelected(null)} />}
    </PageShell>
  );
};

const ServiceDialog: React.FC<{ item: MyServiceItem; language: string; onClose: () => void }> = ({ item, language, onClose }) => {
  const zh = language === 'zh';
  const [range, setRange] = useState<QualityRange>('24h');
  const [points, setPoints] = useState<QualityPoint[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let cancelled = false;
    setPoints(null);
    setFailed(false);
    businessApi.myServiceQuality(item.id, range)
      .then((body) => { if (!cancelled) setPoints(body.points || []); })
      .catch(() => { if (!cancelled) setFailed(true); });
    return () => { cancelled = true; };
  }, [item.id, range]);
  const summary = points ? summarizeQuality(points) : null;
  return (
    <TicketDialog title={item.name} description={<span className="font-mono">{item.service_code}</span>} onClose={onClose} language={language} widthClassName="max-w-3xl" bodyClassName="space-y-4">
      <Section title={zh ? '业务信息' : 'Service'}>
        <TicketFacts items={[
          { label: zh ? '客户' : 'Customer', value: item.customer_name || (zh ? '未关联' : 'Not linked') },
          { label: zh ? '类型' : 'Type', value: serviceTypeLabel(item.service_type, zh) },
          { label: zh ? '端点' : 'Endpoints', value: endpointText(item) },
          { label: zh ? '签约带宽' : 'Contracted', value: `${zh ? '下行' : 'down'} ${formatBandwidth(item.contracted_down_bps, zh)} · ${zh ? '上行' : 'up'} ${formatBandwidth(item.contracted_up_bps, zh)}` },
          { label: zh ? '监控状态' : 'Monitoring', value: <StatusBadge tone={monitoringTone(item.monitoring_status)} dot>{monitoringStatusLabel(item.monitoring_status, zh)}</StatusBadge> },
          { label: zh ? '最近样本' : 'Last sample', value: formatDateTime(item.last_sample_at) },
        ]} />
      </Section>
      <Section title={zh ? '线路质量' : 'Path quality'} actions={(
        <div role="group" aria-label={zh ? '时间范围' : 'Range'} className="flex gap-1">
          {(['1h', '24h', '7d', '30d'] as QualityRange[]).map((value) => (
            <button key={value} type="button" aria-pressed={range === value} className={segmentedClass(range === value)} onClick={() => setRange(value)}>{value}</button>
          ))}
        </div>
      )}>
        {failed && <FailureState failure="error" zh={zh} className="m-0" />}
        {!failed && !summary && <LoadingState zh={zh} />}
        {summary && summary.total === 0 && <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '该时间段没有监测样本，不显示任何数值。' : 'No samples in this range; nothing is shown.'}</p>}
        {summary && summary.total > 0 && (
          <TicketFacts items={[
            { label: zh ? '样本 / 有效' : 'Samples / valid', value: `${summary.total} / ${summary.valid}（${summary.coverage}%）` },
            { label: zh ? '平均往返时延' : 'Avg RTT', value: fmtNumber(summary.avgRtt, ' ms') },
            { label: zh ? '最大丢包' : 'Max loss', value: fmtNumber(summary.maxLoss, '%') },
          ]} />
        )}
      </Section>
    </TicketDialog>
  );
};

export default MyServicesPage;
