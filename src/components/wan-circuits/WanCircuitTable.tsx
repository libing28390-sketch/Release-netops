import React from 'react';
import { ChevronRight, Eye, Pencil } from 'lucide-react';
import { ActionIconButton } from '../ui/ActionIconButton';
import { TableActionCell, TableActionHeader } from '../ui/TableActionColumn';
import { DataTable, DataTableFrame } from '../DataTable';
import { auditStatusBadgeClass, severityBadgeClass } from '../shared';
import type { WanCircuitItem } from '../../types/wan-circuits';
import type { WanBusinessPurpose, WanServiceType } from '../../types/wan';

interface Props {
  items: WanCircuitItem[];
  selectedId?: string;
  language: 'zh' | 'en';
  canEdit: boolean;
  onSelect: (item: WanCircuitItem) => void;
  onEdit: (item: WanCircuitItem) => void;
}

const statusLabel = (status: string | undefined, zh: boolean) => {
  const labels: Record<string, string> = {
    healthy: zh ? '正常' : 'Healthy',
    degraded: zh ? '关注' : 'Degraded',
    critical: zh ? '严重' : 'Critical',
    unavailable: zh ? '不可用' : 'Unavailable',
    unknown: zh ? '无数据' : 'No data',
  };
  return labels[status || 'unknown'] || status || labels.unknown;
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

export const WanCircuitTable: React.FC<Props> = ({ items, selectedId, language, canEdit, onSelect, onEdit }) => {
  const zh = language === 'zh';
  return (
    <DataTableFrame className="overflow-hidden rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] shadow-sm" density="compact">
      <div className="overflow-x-auto">
        <DataTable className="min-w-[760px] w-full text-left text-xs">
          <thead>
            <tr>
              <th scope="col">{zh ? '线路' : 'Circuit'}</th>
              <th scope="col">{zh ? '站点 / 运营商' : 'Site / provider'}</th>
              <th scope="col">{zh ? '端点' : 'Endpoints'}</th>
              <th scope="col">{zh ? '状态' : 'Status'}</th>
              <th scope="col">{zh ? '带宽' : 'Bandwidth'}</th>
              <TableActionHeader>{zh ? '操作' : 'Actions'}</TableActionHeader>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const status = item.health_status || 'unknown';
              const hasSharedInterface = item.endpoints?.some((endpoint) => endpoint.measurement_scope === 'shared_interface');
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
                  <td><span className={`inline-flex rounded-full px-2 py-1 text-[11px] font-semibold ${statusBadgeClass(status)}`}>{statusLabel(status, zh)}</span></td>
                  <td><span className="block tabular-nums">↓ {formatMbps(item.contracted_download_bps)}</span><span className="mt-0.5 block text-xs tabular-nums text-[var(--ui-fg-muted)]">↑ {formatMbps(item.contracted_upload_bps)}</span></td>
                  <TableActionCell label={`${item.link_name} ${zh ? '操作' : 'actions'}`}>
                    <ActionIconButton icon={Eye} label={zh ? '查看详情' : 'View details'} variant="accent" onClick={() => onSelect(item)} />
                    {canEdit && <ActionIconButton icon={Pencil} label={zh ? '编辑线路' : 'Edit circuit'} onClick={() => onEdit(item)} />}
                    <ActionIconButton icon={ChevronRight} label={zh ? '打开线路' : 'Open circuit'} onClick={() => onSelect(item)} />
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
