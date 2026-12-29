import React from 'react';
import { Eye, Pencil, Trash2 } from 'lucide-react';
import { ActionIconButton } from '../ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../ui/TableActionColumn';
import { DataTable, DataTableFrame } from '../DataTable';
import { auditStatusBadgeClass, severityBadgeClass } from '../shared';
import { useIsMobile } from '../../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../ui/MobileCardList';
import type { WanCircuitItem } from '../../types/wan-circuits';
import type { WanBusinessPurpose, WanServiceType } from '../../types/wan';

interface Props {
  items: WanCircuitItem[];
  selectedId?: string;
  language: 'zh' | 'en';
  canEdit: boolean;
  onSelect: (item: WanCircuitItem) => void;
  onEdit: (item: WanCircuitItem) => void;
  onDelete: (item: WanCircuitItem) => void;
}

const statusLabel = (status: string | undefined, zh: boolean) => {
  const labels: Record<string, string> = {
    healthy: zh ? '接口侧正常' : 'Interfaces healthy',
    degraded: zh ? '关注' : 'Degraded',
    critical: zh ? '严重' : 'Critical',
    unavailable: zh ? '不可用' : 'Unavailable',
    unknown: zh ? '未知' : 'Unknown',
  };
  return labels[status || 'unknown'] || status || labels.unknown;
};

export const circuitHealthReasonLabel = (reason: string | null | undefined, zh: boolean) => {
  const labels: Record<string, string> = {
    interface_admin_down: zh ? 'A/Z 端接口被管理性关闭' : 'An A/Z endpoint interface is administratively down',
    interface_oper_down: zh ? 'A/Z 端接口当前为 DOWN' : 'An A/Z endpoint interface is DOWN',
    interface_status_stale: zh ? '两端接口状态采样已超过线路采集周期允许的有效期' : 'Endpoint interface samples are older than the allowed collection freshness window',
    dedicated_traffic_observed: zh ? '近期专用端点有非零流量' : 'Fresh positive traffic on a dedicated endpoint',
    endpoint_collection_incomplete: zh ? 'A/Z 两端未能同时完成接口采集' : 'Interface collection did not complete at both endpoints',
    endpoint_pair_incomplete: zh ? '线路未配置完整的 A/Z 两端设备接口' : 'The circuit does not have a complete managed A/Z endpoint pair',
    interface_state_unknown: zh ? '接口采集成功，但设备未返回明确的管理/运行状态' : 'Collection succeeded, but an endpoint did not report explicit admin/oper status',
    availability_probe_not_configured: zh ? '未配置线路可用性探测；健康状态按 A/Z 接口状态判断' : 'No active availability probe; health is based on A/Z interface state',
  };
  return reason ? labels[reason] || reason : '';
};

const serviceLabels: Record<WanServiceType, { zh: string; en: string }> = {
  unknown: { zh: '类型待确认', en: 'Type unconfirmed' },
  dia: { zh: '互联网专线（DIA）', en: 'Dedicated Internet (DIA)' },
  broadband: { zh: '宽带', en: 'Broadband' },
  mpls_l3vpn: { zh: 'MPLS L3VPN', en: 'MPLS L3VPN' },
  mpls_l2vpn: { zh: 'MPLS L2VPN', en: 'MPLS L2VPN' },
  ethernet_private: { zh: '以太网专线', en: 'Private Ethernet' },
  cloud_private: { zh: '云专线', en: 'Cloud private circuit' },
  dark_fiber: { zh: '暗光纤', en: 'Dark fiber' },
  other: { zh: '其他服务', en: 'Other service' },
};
const purposeLabels: Record<WanBusinessPurpose, { zh: string; en: string }> = {
  unknown: { zh: '用途待确认', en: 'Purpose unconfirmed' },
  internet_access: { zh: '互联网访问', en: 'Internet access' },
  branch_interconnect: { zh: '分支互联', en: 'Branch interconnect' },
  dc_interconnect: { zh: '数据中心互联', en: 'Data center interconnect' },
  cloud_interconnect: { zh: '云互联', en: 'Cloud interconnect' },
  other: { zh: '其他用途', en: 'Other purpose' },
};
export const circuitServiceTypeLabel = (value: WanServiceType | undefined, zh: boolean) => (serviceLabels[value || 'unknown'] || serviceLabels.unknown)[zh ? 'zh' : 'en'];
export const circuitBusinessPurposeLabel = (value: WanBusinessPurpose | undefined, zh: boolean) => (purposeLabels[value || 'unknown'] || purposeLabels.unknown)[zh ? 'zh' : 'en'];

const formatMbps = (value: number | null | undefined) => {
  if (value == null) return '--';
  const mbps = Number(value) / 1_000_000;
  return `${mbps >= 10 ? mbps.toFixed(0) : mbps.toFixed(1)} Mbps`;
};

const statusBadgeClass = (status: string | undefined) => auditStatusBadgeClass(status === 'healthy' ? 'success' : status === 'degraded' ? 'warning' : status === 'critical' || status === 'unavailable' ? 'failed' : 'unknown');

export const WanCircuitTable: React.FC<Props> = ({ items, selectedId, language, canEdit, onSelect, onEdit, onDelete }) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  if (isMobile) {
    return (
      <MobileCardList>
        {items.map((item) => {
          const status = item.health_status || 'unknown';
          const hasSharedInterface = item.endpoints?.some((endpoint) => endpoint.measurement_scope === 'shared_interface');
          const hasTrafficRate = item.download_bps != null || item.upload_bps != null;
          const trafficIsIdle = item.download_bps === 0 && item.upload_bps === 0;
          return (
            <MobileCard
              key={item.id}
              onClick={() => onSelect(item)}
              className={selectedId === item.id ? 'ring-2 ring-[var(--ui-accent)]/40' : ''}
              title={item.link_name || item.id}
              subtitle={`${item.circuit_number || item.interface_name || '--'} · ${circuitServiceTypeLabel(item.service_type, zh)}`}
              badge={<span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${statusBadgeClass(status)}`}>{statusLabel(status, zh)}</span>}
              actions={
                <>
                  <ActionIconButton icon={Eye} label={zh ? '查看详情' : 'View details'} variant="accent" onClick={() => onSelect(item)} />
                  {canEdit && <ActionIconButton icon={Pencil} label={zh ? '编辑线路' : 'Edit circuit'} onClick={() => onEdit(item)} />}
                  {canEdit && <ActionIconButton icon={Trash2} variant="danger" label={zh ? '删除线路' : 'Delete circuit'} onClick={() => onDelete(item)} />}
                </>
              }
            >
              <MobileCardField label={zh ? '站点 / 运营商' : 'Site / provider'} value={`${item.site_name || item.site_id || '--'} · ${item.provider || '--'}`} />
              <MobileCardField label={zh ? '业务用途' : 'Purpose'} value={circuitBusinessPurposeLabel(item.business_purpose, zh)} />
              <MobileCardField
                label={zh ? '端点' : 'Endpoints'}
                value={
                  <span className="inline-flex flex-wrap items-center justify-end gap-1.5 tabular-nums">
                    {item.endpoints?.length ?? '--'}
                    {hasSharedInterface && <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-semibold ${auditStatusBadgeClass('warning')}`}>{zh ? '共享接口' : 'Shared interface'}</span>}
                  </span>
                }
              />
              <MobileCardField label={zh ? '合同带宽' : 'Contract'} value={<span className="tabular-nums">↓ {formatMbps(item.contracted_download_bps)} · ↑ {formatMbps(item.contracted_upload_bps)}</span>} />
              {item.health_status_reason && <div className="pt-0.5 text-[11px] leading-4 text-[var(--muted-text)]">{circuitHealthReasonLabel(item.health_status_reason, zh)}</div>}
              {hasSharedInterface ? (
                <div className="text-[11px] text-amber-700 dark:text-amber-300">{zh ? '共享接口流量不可归属到本线路' : 'Shared-interface traffic is not circuit-specific'}</div>
              ) : hasTrafficRate ? (
                <div className="text-[11px] tabular-nums text-[var(--ui-fg-muted)]">{trafficIsIdle ? (zh ? '当前无流量（接口状态独立判定）' : 'No traffic now; interface state is evaluated separately') : `${zh ? '流量' : 'Traffic'}：↓ ${formatMbps(item.download_bps)} · ↑ ${formatMbps(item.upload_bps)}`}</div>
              ) : (
                <div className="text-[11px] text-[var(--muted-text)]">{zh ? '暂无有效流量速率样本' : 'No valid traffic rate sample'}</div>
              )}
            </MobileCard>
          );
        })}
      </MobileCardList>
    );
  }
  return (
    <DataTableFrame className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm" density="compact">
      <div className="overflow-x-auto">
        <DataTable className="min-w-[760px] w-full text-left text-sm">
          <thead>
            <tr>
              <th scope="col">{zh ? '线路' : 'Circuit'}</th>
              <th scope="col">{zh ? '站点 / 运营商' : 'Site / provider'}</th>
              <th scope="col">{zh ? '端点' : 'Endpoints'}</th>
              <th scope="col">{zh ? '状态' : 'Status'}</th>
              <th scope="col">{zh ? '合同带宽' : 'Contract bandwidth'}</th>
              <TableActionHeader>{zh ? '操作' : 'Actions'}</TableActionHeader>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const status = item.health_status || 'unknown';
              const hasSharedInterface = item.endpoints?.some((endpoint) => endpoint.measurement_scope === 'shared_interface');
              const hasTrafficRate = item.download_bps != null || item.upload_bps != null;
              const trafficIsIdle = item.download_bps === 0 && item.upload_bps === 0;
              return (
                <tr key={item.id} className={selectedId === item.id ? 'bg-[var(--ui-surface-muted)]' : undefined}>
                  <td>
                    <button type="button" className="group text-left" onClick={() => onSelect(item)}>
                      <span className="block max-w-[220px] truncate font-semibold text-[var(--heading-text)] group-hover:text-[var(--ui-accent)]">{item.link_name || item.id}</span>
                      <span className="mt-0.5 block text-xs text-[var(--ui-fg-muted)]">{item.circuit_number || item.interface_name || '--'} · {circuitServiceTypeLabel(item.service_type, zh)}</span>
                      {item.service_type === 'unknown' && item.link_type && <span className="mt-0.5 block max-w-[220px] truncate text-[10px] text-[var(--muted-text)]" title={item.link_type}>{zh ? '历史类型' : 'Legacy type'}: {item.link_type}</span>}
                    </button>
                  </td>
                  <td>
                    <span className="block max-w-[190px] truncate text-[var(--ui-fg)]">{item.site_name || item.site_id || '--'}</span>
                    <span className="mt-0.5 block max-w-[190px] truncate text-xs text-[var(--ui-fg-muted)]">{item.provider || '--'} · {circuitBusinessPurposeLabel(item.business_purpose, zh)}</span>
                  </td>
                  <td><span className="block tabular-nums">{item.endpoints?.length ?? '--'}</span>{hasSharedInterface && <span className={`mt-1 inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ${auditStatusBadgeClass('warning')}`}>{zh ? '共享接口' : 'Shared interface'}</span>}</td>
                  <td>
                    <span className={`inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ${statusBadgeClass(status)}`}>{statusLabel(status, zh)}</span>
                    {item.health_status_reason && <span className="mt-1 block max-w-[240px] text-xs leading-5 text-[var(--muted-text)]">{circuitHealthReasonLabel(item.health_status_reason, zh)}</span>}
                    {hasSharedInterface ? <span className="mt-1 block text-[10px] text-amber-700 dark:text-amber-300">{zh ? '共享接口流量不可归属到本线路' : 'Shared-interface traffic is not circuit-specific'}</span> : hasTrafficRate ? <span className="mt-1 block whitespace-nowrap text-[10px] tabular-nums text-[var(--ui-fg-muted)]">{trafficIsIdle ? (zh ? '当前无流量（接口状态独立判定）' : 'No traffic now; interface state is evaluated separately') : `${zh ? '流量' : 'Traffic'}：↓ ${formatMbps(item.download_bps)} · ↑ ${formatMbps(item.upload_bps)}`}</span> : <span className="mt-1 block text-[10px] text-[var(--muted-text)]">{zh ? '暂无有效流量速率样本' : 'No valid traffic rate sample'}</span>}
                  </td>
                  <td><span className="block tabular-nums">↓ {formatMbps(item.contracted_download_bps)}</span><span className="mt-0.5 block text-xs tabular-nums text-[var(--ui-fg-muted)]">↑ {formatMbps(item.contracted_upload_bps)}</span></td>
                  <TableActionCell label={`${item.link_name} ${zh ? '操作' : 'actions'}`}>
                    <ActionIconButton icon={Eye} label={zh ? '查看详情' : 'View details'} variant="accent" onClick={() => onSelect(item)} />
                    {canEdit && <ActionIconButton icon={Pencil} label={zh ? '编辑线路' : 'Edit circuit'} onClick={() => onEdit(item)} />}
                    {canEdit && <ActionIconButton icon={Trash2} variant="danger" label={zh ? '删除线路' : 'Delete circuit'} onClick={() => onDelete(item)} />}
                  </TableActionCell>
                </tr>
              );
            })}
          </tbody>
        </DataTable>
      </div>
    </DataTableFrame>
  );
};

export const circuitStatusBadgeClass = statusBadgeClass;
export const circuitStatusLabel = statusLabel;
export const circuitSeverityClass = severityBadgeClass;
