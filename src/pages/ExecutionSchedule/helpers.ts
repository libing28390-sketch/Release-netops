import type { ScheduledJob } from './types';

/* ═══════════════════════════════════════════════════════ */
/*  Formatters                                             */
/* ═══════════════════════════════════════════════════════ */

export const fmtDateTime = (iso: string | undefined, zh: boolean): string => {
  if (!iso) return '—';
  return new Date(iso).toLocaleString(zh ? 'zh-CN' : 'en-US', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false, });
};

export const formatScheduleTimestamp = (iso: string | undefined): string => {
  if (!iso) return '—';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '—';
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
};

export const formatFuturePlanName = (iso: string | undefined, zh: boolean): string => {
  if (!iso) return zh ? '定时作业_时间未知' : 'Scheduled Job_Unknown Time';
  const formatted = formatScheduleTimestamp(iso);
  return `${zh ? '定时作业' : 'Scheduled Job'}_${formatted.replace(' ', '_')}`;
};

export const getScheduleStatus = (sch: ScheduledJob, zh: boolean) => {
  if (!sch.enabled) return { label: zh ? '已停用' : 'Disabled', cls: 'bg-blue-50 text-blue-700', icon: 'disabled' as const };
  // Future-run rows are projections. A job-level last_run_at only proves that
  // some occurrence ran previously; it cannot mark this occurrence executed.
  if (sch.run_at) {
    const runAt = new Date(sch.run_at);
    if (!Number.isNaN(runAt.getTime()) && runAt.getTime() > Date.now()) {
      return { label: zh ? '待执行' : 'Pending', cls: 'bg-blue-50 text-blue-700', icon: 'pending' as const };
    }
    return { label: zh ? '无对应执行记录' : 'No matching run', cls: 'bg-blue-50 text-blue-700', icon: 'ready' as const };
  }
  if (sch.last_run_at) return { label: zh ? '已执行' : 'Executed', cls: 'bg-emerald-50 text-emerald-600', icon: 'done' as const };
  const now = new Date();
  if (sch.scheduled_at && new Date(sch.scheduled_at) > now) return { label: zh ? '等待中' : 'Pending', cls: 'bg-blue-50 text-blue-700', icon: 'pending' as const };
  return { label: zh ? '就绪' : 'Ready', cls: 'bg-blue-50 text-blue-700', icon: 'ready' as const };
};

export const describeScope = (scope: string, filter: string, zh: boolean): string => {
  if (scope === 'all') return zh ? '全部设备' : 'All devices';
  if (scope === 'ip') {
    const ips = filter.split(/[,\n;]+/).map(s => s.trim()).filter(Boolean);
    if (ips.length === 0) return zh ? 'IP 地址' : 'IP addresses';
    if (ips.length <= 2) return ips.join(', ');
    return `${ips[0]}, ${ips[1]} +${ips.length - 2}`;
  }
  if (scope === 'tag' || scope === 'tags') {
    try {
      const cfg = JSON.parse(filter);
      // New format: groups[]
      if (Array.isArray(cfg.groups)) {
        const n = cfg.groups.reduce((s: number, g: { tag_ids?: string[] }) => s + (g.tag_ids?.length || 0), 0) + (cfg.exclude_tag_ids?.length || 0);
        return zh ? `${n} 个标签条件` : `${n} tag conditions`;
      }
      // Old format compat
      const n = (cfg.tag_ids?.length || 0) + (cfg.exclude_tag_ids?.length || 0);
      return zh ? `${n} 个标签条件` : `${n} tag conditions`;
    } catch { /* ignore */ }
    return filter || (zh ? '标签' : 'Tags');
  }
  return filter || scope;
};
export { splitOutputByCommand } from '../../utils/splitCommandOutput';

/* ═══════════════════════════════════════════════════════ */
/*  Export Helpers                                         */
/* ═══════════════════════════════════════════════════════ */

/** Export parsed records to .xlsx */
export const downloadInspExcel = async (records: Record<string, any>[], fields: string[], filename: string) => {
  if (!records?.length) return;
  const XLSX = await import('xlsx');
  const data = records.map(r => { const row: Record<string, any> = {}; for (const f of fields) row[f] = r[f] ?? ''; return row; });
  const ws = XLSX.utils.json_to_sheet(data, { header: fields });
  ws['!cols'] = fields.map(f => { const maxLen = Math.max(f.length, ...data.map(r => String(r[f] ?? '').length)); return { wch: Math.min(Math.max(maxLen + 2, 10), 60) }; });
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, 'Parsed');
  XLSX.writeFile(wb, filename.endsWith('.xlsx') ? filename : `${filename}.xlsx`);
};

/** Export parsed records as JSON */
export const downloadInspJSON = (records: Record<string, any>[], filename: string) => {
  if (!records?.length) return;
  const blob = new Blob([JSON.stringify(records, null, 2)], { type: 'application/json;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename.endsWith('.json') ? filename : `${filename}.json`;
  a.click();
  URL.revokeObjectURL(url);
};

