export { splitOutputByCommand } from '../../utils/splitCommandOutput';

/** Export parsed records to a real .xlsx file */
export async function downloadExcel(records: Record<string, any>[], fields: string[], filename: string): Promise<void> {
  if (!records || records.length === 0) return;
  const XLSX = await import('xlsx');
  const data = records.map(r => { const row: Record<string, any> = {}; for (const f of fields) row[f] = r[f] ?? ''; return row; });
  const ws = XLSX.utils.json_to_sheet(data, { header: fields });
  // Auto column width
  ws['!cols'] = fields.map(f => { const maxLen = Math.max(f.length, ...data.map(r => String(r[f] ?? '').length)); return { wch: Math.min(Math.max(maxLen + 2, 10), 60) }; });
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, 'Parsed');
  XLSX.writeFile(wb, filename.endsWith('.xlsx') ? filename : `${filename}.xlsx`);
}

/** Export parsed records as pretty-printed JSON */
export function downloadJSON(records: Record<string, any>[], filename: string): void {
  if (!records || records.length === 0) return;
  const text = JSON.stringify(records, null, 2);
  const blob = new Blob([text], { type: 'application/json;charset=utf-8;' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename.endsWith('.json') ? filename : `${filename}.json`;
  a.click();
  URL.revokeObjectURL(url);
}

/** Copy text to clipboard with fallback */
export function copyToClipboard(text: string): void {
  navigator.clipboard.writeText(text).catch(() => {
    const ta = document.createElement('textarea');
    ta.value = text;
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
  });
}

/** Download text content as a file */
export function downloadTextFile(text: string, filename: string): void {
  const blob = new Blob([text], { type: 'text/plain' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** Helper mapping for execution status badge */
export function getStatusMap(status: string | undefined, isZh: boolean): { label: string; cls: string; dot: string } {
  const statusMap: Record<string, { label: string; cls: string; dot: string }> = {
    success: { label: isZh ? '执行成功' : 'Success', cls: 'bg-emerald-50 text-emerald-700', dot: 'bg-emerald-500' },
    running: { label: isZh ? '执行中' : 'Running', cls: 'bg-cyan-50 text-cyan-700', dot: 'bg-cyan-500 animate-pulse' },
    pending: { label: isZh ? '排队中' : 'Pending', cls: 'bg-blue-50 text-blue-700', dot: 'bg-blue-500' },
    dry_run_complete: { label: isZh ? '模拟完成' : 'Dry-Run', cls: 'bg-amber-50 text-amber-700', dot: 'bg-amber-500' },
  };
  return statusMap[status || ''] || { label: isZh ? '执行失败' : 'Failed', cls: 'bg-red-50 text-red-700 border-red-100', dot: 'bg-red-500' };
}

