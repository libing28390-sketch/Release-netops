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
import { businessApi, classifyFailure, type LoadFailure, type MyServiceItem, type QualityPoint, type ServiceChangeRow } from './api';
import { useIsMobile } from '../../hooks/useIsMobile';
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

const endpointText = (item: MyServiceItem) => (item.endpoints || []).map((e) => e.name || e.site_name || e.endpoint_key).filter(Boolean).join(' ↔ ') || '—';

const deliveryLabel = (status: string | undefined, zh: boolean) => {
  if (status === 'delivered') return zh ? '已交付' : 'Delivered';
  if (status === 'legacy') return zh ? '存量线路' : 'Legacy service';
  return zh ? '交付状态未知' : 'Delivery unknown';
};

const monitoringAdvice = (status: string | undefined, zh: boolean) => {
  switch (status) {
    case 'not_configured':
      return zh ? '尚未配置监控，无法判断线路是否正常。请将业务编号发给运维，确认监控接入。' : 'Monitoring is not configured. Share the service code with operations to arrange monitoring.';
    case 'stale':
      return zh ? '最近样本已过期，不能代表当前状态。请联系运维检查采集。' : 'The last sample is stale. Ask operations to check collection.';
    case 'down':
    case 'degraded':
      return zh ? '请核对最近样本时间，将业务编号和异常时段发给运维排查。' : 'Check the latest sample and share the service code and affected period with operations.';
    case 'normal':
      return zh ? '最近样本正常。可切换时间范围，核对客户反馈时段的线路质量。' : 'The latest sample is normal. Select a range to review the reported period.';
    default:
      return zh ? '暂无可靠的监测结果，不能据此判断线路中断。请稍后刷新或联系运维。' : 'No reliable reading yet. This does not establish an outage. Refresh later or contact operations.';
  }
};

export const MyServicesPage: React.FC<{ language: string }> = ({ language }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const { data, phase, stale, reload } = usePagedList<MyServiceItem>(
    (signal) => businessApi.myServices({ search, page, page_size: pageSize }, signal), [search, page, pageSize], { pollMs: 60_000 });
  const rows = data?.items || [];
  const selected = phase === 'ready' && rows.find((row) => row.id === selectedId);
  const abnormal = rows.filter((r) => ['down', 'degraded'].includes(r.monitoring_status || '')).length;
  const clearSearch = () => { setSearchInput(''); setSearch(''); setPage(1); };
  const pastEnd = page > 1 && !!data?.total;
  return (
    <PageShell label={zh ? '我的线路' : 'My services'}>
      <PageHeader
        title={zh ? '我的线路' : 'My services'}
        description={zh ? '只显示分配给你的线路。已交付表示开通已归档，不代表监控正常。点击线路查看历史质量。' : 'Assigned services only. Delivery confirms archiving, not network health. Select a service to review quality.'}
        actions={<ActionButton icon={RefreshCw} onClick={() => void reload()}>{zh ? '刷新' : 'Refresh'}</ActionButton>}
      />
      <div className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm">
        <ListToolbar className="p-3 sm:p-4">
          <ListSearchInput language={language} value={searchInput} className="w-full sm:min-w-[240px] sm:flex-1"
            aria-label={zh ? '搜索业务编号、名称或客户' : 'Search code, name or customer'} placeholder={zh ? '业务编号 / 名称 / 客户' : 'Code / name / customer'}
            onChange={(e) => setSearchInput(e.target.value)} onSearch={() => { setPage(1); setSearch(searchInput.trim()); }}
            onClear={clearSearch} maxLength={100} />
          {phase === 'ready' && <span className="text-xs text-[var(--ui-fg-muted)]" role="status">
            {zh ? `共 ${data?.total ?? 0} 条 · 本页中断或质量下降 ${abnormal} 条 · 每 60 秒刷新` : `${data?.total ?? 0} services · ${abnormal} down or degraded on this page · refreshes every 60 s`}
          </span>}
        </ListToolbar>
        {stale && <StaleNotice zh={zh} onRetry={() => void reload()} />}
        {phase === 'loading' && <LoadingState zh={zh} />}
        {phase !== 'loading' && phase !== 'ready' && <FailureState failure={phase} zh={zh} onRetry={() => void reload()} />}
        {phase === 'ready' && rows.length === 0 && (
          <EmptyState className="m-4" icon={Globe}
            title={pastEnd ? (zh ? '当前页已无线路' : 'No more services on this page')
              : search ? (zh ? '没有符合条件的线路' : 'No matching services') : (zh ? '目前没有分配给你的线路' : 'No services assigned to you yet')}
            description={pastEnd ? undefined : search ? (zh ? '请核对业务编号、线路名称或客户名称。' : 'Check the service code, name or customer.')
              : (zh ? '开通实施归档后，线路会分配给发起销售。若已归档，请核对线路归属。' : 'Archived activations are assigned to the requesting sales person. If already archived, verify the assignment.')}
            action={pastEnd || search
              ? <button type="button" className="text-sm font-medium text-[var(--ui-accent)] underline" onClick={pastEnd ? () => setPage(1) : clearSearch}>
                  {pastEnd ? (zh ? '返回第一页' : 'First page') : (zh ? '清除搜索条件' : 'Clear search')}
                </button>
              : <a className="text-sm font-medium text-[var(--ui-accent)] underline" href="/business/activations">{zh ? '查看开通进度' : 'Check activations'}</a>} />
        )}
        {phase === 'ready' && rows.length > 0 && isMobile && (
          <div className="divide-y divide-[var(--ui-border)]">
            {rows.map((item) => (
              <div
                key={item.id}
                onClick={() => setSelectedId(item.id)}
                className="cursor-pointer space-y-2.5 p-3.5 active:bg-[var(--ui-surface-muted)]"
              >
                <div className="flex items-start justify-between gap-2">
                  <div className="min-w-0">
                    <div className="truncate text-sm font-semibold text-[var(--ui-fg)]">{item.name}</div>
                    <div className="mt-0.5 font-mono text-[11px] text-[var(--ui-fg-muted)]">
                      {item.service_code} · {serviceTypeLabel(item.service_type, zh)}
                    </div>
                  </div>
                  <StatusBadge tone={monitoringTone(item.monitoring_status)} dot>
                    {monitoringStatusLabel(item.monitoring_status, zh)}
                  </StatusBadge>
                </div>
                <div className="grid grid-cols-2 gap-2 rounded-lg bg-[var(--ui-surface-muted)]/50 p-2.5 text-xs">
                  <div className="min-w-0">
                    <div className="text-[10px] text-[var(--ui-fg-muted)]">{zh ? '客户' : 'Customer'}</div>
                    <div className="truncate font-medium">{item.customer_name || (zh ? '未关联' : 'Not linked')}</div>
                  </div>
                  <div className="min-w-0">
                    <div className="text-[10px] text-[var(--ui-fg-muted)]">{zh ? '签约带宽' : 'Bandwidth'}</div>
                    <div className="truncate font-mono font-medium">
                      {formatBandwidth(item.contracted_down_bps, zh)} / {formatBandwidth(item.contracted_up_bps, zh)}
                    </div>
                  </div>
                  <div className="col-span-2 min-w-0">
                    <div className="text-[10px] text-[var(--ui-fg-muted)]">{zh ? '端点' : 'Endpoints'}</div>
                    <div className="truncate">{endpointText(item)}</div>
                  </div>
                </div>
                <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-[var(--ui-fg-muted)]">
                  <div className="flex flex-wrap items-center gap-2 font-mono">
                    <span>RTT: {fmtNumber(item.latest_rtt_ms, 'ms')}</span>
                    <span>{zh ? '丢包' : 'Loss'}: {fmtNumber(item.latest_loss_percent, '%')}</span>
                  </div>
                  <span className="inline-flex items-center gap-1 font-medium text-[var(--ui-accent)]">
                    <Eye size={13} aria-hidden="true" />
                    {zh ? '质量与履历' : 'Details'}
                  </span>
                </div>
              </div>
            ))}
          </div>
        )}
        {phase === 'ready' && rows.length > 0 && !isMobile && (
          <div className="overflow-x-auto">
            <DataTable unstyled className="nx-data-table min-w-[1080px] text-[13px]" exportConfig={{ filename: 'my-services', language: zh ? 'zh' : 'en' }}>
              <thead className="sticky top-0 z-10 border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]">
                <tr className="text-xs text-[var(--ui-fg-muted)]">
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '业务编号 · 名称' : 'Service'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '客户' : 'Customer'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '端点' : 'Endpoints'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '签约带宽（下/上）' : 'Contracted'}</th>
                  <th className="px-4 py-3 text-center font-semibold">{zh ? '交付状态' : 'Delivery'}</th>
                  <th className="px-4 py-3 text-center font-semibold">{zh ? '监控状态' : 'Monitoring'}</th>
                  <th className="px-4 py-3 text-right font-semibold">{zh ? '往返时延' : 'RTT'}</th>
                  <th className="px-4 py-3 text-right font-semibold">{zh ? '丢包' : 'Loss'}</th>
                  <th className="px-4 py-3 text-left font-semibold">{zh ? '最近样本' : 'Last sample'}</th>
                  <TableActionHeader className="px-4 py-3 text-center font-semibold">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {rows.map((item) => (
                  <tr key={item.id} onClick={() => setSelectedId(item.id)} className="cursor-pointer hover:bg-[var(--ui-surface-muted)]">
                    <td className="px-4 py-3">
                      <div className="font-medium">{item.name}</div>
                      <div className="mt-0.5 font-mono text-[11px] text-[var(--ui-fg-muted)]">{item.service_code} · {serviceTypeLabel(item.service_type, zh)}</div>
                    </td>
                    <td className="px-4 py-3">{item.customer_name || <span className="text-[var(--ui-fg-muted)]">{zh ? '未关联' : 'Not linked'}</span>}</td>
                    <td className="max-w-[240px] truncate px-4 py-3" title={endpointText(item)}>{endpointText(item)}</td>
                    <td className="whitespace-nowrap px-4 py-3">{formatBandwidth(item.contracted_down_bps, zh)} / {formatBandwidth(item.contracted_up_bps, zh)}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-center">{deliveryLabel(item.delivery_status, zh)}</td>
                    <td className="px-4 py-3 text-center"><StatusBadge tone={monitoringTone(item.monitoring_status)} dot>{monitoringStatusLabel(item.monitoring_status, zh)}</StatusBadge></td>
                    <td className="px-4 py-3 text-right tabular-nums">{fmtNumber(item.latest_rtt_ms, ' ms')}</td>
                    <td className="px-4 py-3 text-right tabular-nums">{fmtNumber(item.latest_loss_percent, '%')}</td>
                    <td className="whitespace-nowrap px-4 py-3 text-xs text-[var(--ui-fg-muted)]">{formatDateTime(item.last_sample_at)}</td>
                    <TableActionCell className="px-4 py-3 text-center">
                      <ActionIconGroup label={zh ? '线路操作' : 'Actions'}>
                        <ActionIconButton icon={Eye} label={zh ? `查看 ${item.service_code}` : `View ${item.service_code}`} onClick={(e) => { e.stopPropagation(); setSelectedId(item.id); }} />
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
      {selected && <ServiceDialog item={selected} language={language} onClose={() => setSelectedId(null)} />}
    </PageShell>
  );
};

const ServiceDialog: React.FC<{ item: MyServiceItem; language: string; onClose: () => void }> = ({ item, language, onClose }) => {
  const zh = language === 'zh';
  const [range, setRange] = useState<QualityRange>('24h');
  const [points, setPoints] = useState<QualityPoint[] | null>(null);
  const [changes, setChanges] = useState<ServiceChangeRow[] | null>(null);
  const [changesFailure, setChangesFailure] = useState<LoadFailure | null>(null);
  const [changesAttempt, setChangesAttempt] = useState(0);
  const [failure, setFailure] = useState<LoadFailure | null>(null);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let cancelled = false;
    setChanges(null);
    setChangesFailure(null);
    businessApi.myServiceChanges(item.id, controller.signal)
      .then((body) => { if (!cancelled && !controller.signal.aborted) setChanges(body.items || []); })
      .catch((error) => {
        if (!cancelled && !controller.signal.aborted && (error as { name?: string })?.name !== 'AbortError') {
          setChangesFailure(classifyFailure(error));
        }
      });
    return () => { cancelled = true; controller.abort(); };
  }, [item.id, changesAttempt]);
  useEffect(() => {
    let cancelled = false;
    setPoints(null);
    setFailure(null);
    businessApi.myServiceQuality(item.id, range) .then((body) => { if (!cancelled) setPoints(body.points || []); })
      .catch((error) => { if (!cancelled) setFailure(classifyFailure(error)); });
    return () => { cancelled = true; };
  }, [item.id, range, attempt]);
  const summary = points ? summarizeQuality(points) : null;
  return (
    <TicketDialog title={item.name} description={<span className="font-mono">{item.service_code}</span>} onClose={onClose} language={language} widthClassName="max-w-3xl" bodyClassName="space-y-4">
      <Section title={zh ? '业务信息' : 'Service'}>
        <TicketFacts items={[
          { label: zh ? '客户' : 'Customer', value: item.customer_name || (zh ? '未关联' : 'Not linked') },
          { label: zh ? '类型' : 'Type', value: serviceTypeLabel(item.service_type, zh) },
          { label: zh ? '端点' : 'Endpoints', value: endpointText(item) },
          { label: zh ? '签约带宽' : 'Contracted', value: `${zh ? '下行' : 'down'} ${formatBandwidth(item.contracted_down_bps, zh)} · ${zh ? '上行' : 'up'} ${formatBandwidth(item.contracted_up_bps, zh)}` },
          { label: zh ? '交付状态' : 'Delivery', value: deliveryLabel(item.delivery_status, zh) },
          { label: zh ? '监控状态' : 'Monitoring', value: <StatusBadge tone={monitoringTone(item.monitoring_status)} dot>{monitoringStatusLabel(item.monitoring_status, zh)}</StatusBadge> },
          { label: zh ? '最近样本' : 'Last sample', value: formatDateTime(item.last_sample_at) },
        ]} />
        <p className="mt-3 text-sm text-[var(--ui-fg-muted)]">{monitoringAdvice(item.monitoring_status, zh)}</p>
      </Section>
      <Section title={zh ? '线路质量' : 'Path quality'} actions={(
        <div role="group" aria-label={zh ? '时间范围' : 'Range'} className="flex gap-1">
          {(['1h', '24h', '7d', '30d'] as QualityRange[]).map((value) => (
            <button key={value} type="button" aria-pressed={range === value} className={segmentedClass(range === value)} onClick={() => setRange(value)}>{value}</button>
          ))}
        </div>
      )}>
        {failure && <FailureState failure={failure} zh={zh} className="m-0" onRetry={() => setAttempt((value) => value + 1)} />}
        {!failure && !summary && <LoadingState zh={zh} />}
        {summary && summary.total === 0 && <p className="text-[var(--ui-text-caption)] text-[var(--ui-fg-muted)]">{zh ? '该时间段没有监测样本，不显示任何数值。' : 'No samples in this range; nothing is shown.'}</p>}
        {summary && summary.total > 0 && summary.valid === 0 && (
          <p className="text-sm text-[var(--ui-fg-muted)]">{zh ? '该时段没有有效样本，不能据此判断时延或丢包。' : 'No valid samples. RTT and loss cannot be assessed.'}</p>
        )}
        {summary && summary.valid > 0 && (
          <TicketFacts items={[
            { label: zh ? '样本 / 有效' : 'Samples / valid', value: `${summary.total} / ${summary.valid}（${summary.coverage}%）` },
            { label: zh ? '平均往返时延' : 'Avg RTT', value: fmtNumber(summary.avgRtt, ' ms') },
            { label: zh ? '最大丢包' : 'Max loss', value: fmtNumber(summary.maxLoss, '%') },
          ]} />
        )}
      </Section>
      {(changesFailure || (changes && changes.length > 0)) && (
        <Section title={zh ? '带宽与生命周期变更履历' : 'Bandwidth & lifecycle history'}>
          {changesFailure ? (
            <FailureState failure={changesFailure} zh={zh} className="m-0" onRetry={() => setChangesAttempt((value) => value + 1)} />
          ) : (
            <ol className="space-y-0" aria-label={zh ? '专线变更履历' : 'Circuit change history'}>
              {(changes || []).map((c) => (
                <li key={c.id} className="relative border-l border-[var(--ui-border)] pb-3 pl-4 last:border-l-transparent last:pb-0 text-xs">
                  <span className="absolute -left-[4.5px] top-1.5 h-2 w-2 rounded-full bg-[var(--ui-accent)]" aria-hidden="true" />
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge tone={c.change_type === 'upgrade' ? 'accent' : c.change_type === 'downgrade' ? 'warning' : 'success'} dot>
                      {c.change_type === 'upgrade' ? (zh ? '升速扩容' : 'Upgrade') : c.change_type === 'downgrade' ? (zh ? '降速调整' : 'Downgrade') : c.change_type === 'activation' ? (zh ? '首次开通' : 'Activation') : c.change_type}
                    </StatusBadge>
                    {(c.before_down_bps || c.after_down_bps) && (
                      <span className="font-mono font-semibold text-[var(--ui-fg)]">
                        {c.before_down_bps ? formatBandwidth(c.before_down_bps, zh) : (zh ? '初始' : 'Initial')} → {c.after_down_bps ? formatBandwidth(c.after_down_bps, zh) : '—'}
                      </span>
                    )}
                    {c.effective_date && <span className="text-[var(--ui-fg-muted)]">{zh ? `生效 ${c.effective_date}` : `Effective ${c.effective_date}`}</span>}
                  </div>
                  <p className="mt-1 text-[var(--ui-fg)]">{c.reason}</p>
                  <p className="mt-0.5 text-[11px] text-[var(--ui-fg-muted)]">{c.actor_username} · {formatDateTime(c.created_at)}</p>
                </li>
              ))}
            </ol>
          )}
        </Section>
      )}
    </TicketDialog>
  );
};

export default MyServicesPage;

