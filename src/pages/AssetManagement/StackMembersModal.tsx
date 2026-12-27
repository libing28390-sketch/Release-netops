import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Download, RefreshCw, Replace, Upload } from 'lucide-react';
import { CrudModal } from '../../components/ui/CrudModal';
import { VirtualDataTable, type VirtualColumnDef } from '../../components/ui/VirtualDataTable';
import { authHeaders } from '../../api/http';

export interface StackMemberRecord {
  id: string;
  asset_id: string;
  member_number: number;
  physical_asset_tag: string;
  serial_number: string;
  model: string;
  rack_id: string | null;
  rack_name: string;
  u_start: number | null;
  u_height: number;
  status: 'active' | 'replaced' | 'retired';
  entity_index: number | null;
  last_reconciled_at: string | null;
  reconciliation_status: 'unverified' | 'matched' | 'missing_in_snmp' | 'sn_mismatch';
  replaced_by_id: string | null;
  retired_at: string | null;
  notes: string;
}

interface ImportPreviewResult {
  summary: { total: number; create: number; update: number; existing: number; conflict: number };
  items: Array<Record<string, unknown>>;
  conflicts: Array<{ row_number: number; field: string; message: string }>;
  can_commit: boolean;
}

interface ReconcileResult {
  matched_members: Array<{ member_number: number; serial_number: string; entity_index: number }>;
  missing_members: Array<{ member_number: number; serial_number: string }>;
  mismatched_members: Array<{ member_number: number; registered_sn: string; observed_sn: string }>;
  unregistered_chassis: Array<{ entity_index: number; serial_number: string; model: string }>;
}

interface StackMembersModalProps {
  mode: 'import' | 'members';
  asset?: { id: string; asset_tag?: string; hostname?: string; management_ip?: string } | null;
  language: string;
  monitoringAllowed?: boolean;
  onClose: () => void;
  onChanged?: () => void;
}

const TEMPLATE_CSV = [
  'stack_asset_tag,member_number,physical_asset_tag,serial_number,model,rack_name,u_start,u_height,notes',
  'WH-ACC-STACK01,1,PHY-S6850-01A,SN-STACK-01A,S6850-56HF,RACK-A01,40,1,Master chassis',
  'WH-ACC-STACK01,2,PHY-S6850-01B,SN-STACK-01B,S6850-56HF,RACK-A01,39,1,Standby chassis',
].join('\n');

const NUMERIC_COLUMNS = new Set(['member_number', 'u_start', 'u_height']);
const STRICT_INT_RE = /^-?\d+$/;

function parseCsvRows(text: string): string[][] {
  const input = text.replace(/^\uFEFF/, '');
  const rows: string[][] = [];
  let row: string[] = [];
  let field = '';
  let inQuotes = false;
  for (let i = 0; i < input.length; i += 1) {
    const ch = input[i];
    if (inQuotes) {
      if (ch === '"') {
        if (input[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          inQuotes = false;
        }
      } else {
        field += ch;
      }
      continue;
    }
    if (ch === '"' && field.trim() === '') {
      field = '';
      inQuotes = true;
    } else if (ch === ',') {
      row.push(field.trim());
      field = '';
    } else if (ch === '\r' || ch === '\n') {
      if (ch === '\r' && input[i + 1] === '\n') i += 1;
      row.push(field.trim());
      if (row.some((cell) => cell !== '')) rows.push(row);
      row = [];
      field = '';
    } else {
      field += ch;
    }
  }
  row.push(field.trim());
  if (row.some((cell) => cell !== '')) rows.push(row);
  return rows;
}

export function parseStackMemberCsv(text: string) {
  const rows = parseCsvRows(text);
  if (rows.length < 2) return [];
  const headers = rows[0].map((h) => h.trim().toLowerCase());
  return rows.slice(1).map((cols, idx) => {
    const rec: Record<string, unknown> = { row_number: idx + 2 };
    headers.forEach((h, i) => {
      const val = cols[i] ?? '';
      if (NUMERIC_COLUMNS.has(h)) {
        rec[h] = val === '' ? undefined : (STRICT_INT_RE.test(val) ? Number(val) : val);
      } else {
        rec[h] = val;
      }
    });
    return rec;
  });
}

export default function StackMembersModal({ mode, asset, language, monitoringAllowed = true, onClose, onChanged }: StackMembersModalProps) {
  const zh = language === 'zh';
  const [activeTab, setActiveTab] = useState<'members' | 'import'>(mode);
  const [members, setMembers] = useState<StackMemberRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [reconciling, setReconciling] = useState(false);
  const [reconcileResult, setReconcileResult] = useState<ReconcileResult | null>(null);
  const [replacingMember, setReplacingMember] = useState<StackMemberRecord | null>(null);
  const [replaceForm, setReplaceForm] = useState({ new_serial_number: '', new_physical_asset_tag: '', new_model: '', notes: '' });
  const [replaceSaving, setReplaceSaving] = useState(false);
  const [csvText, setCsvText] = useState('');
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [committing, setCommitting] = useState(false);
  const loadMembers = useCallback(async () => {
    if (!asset?.id) return;
    setLoading(true); setError('');
    try {
      const res = await fetch(`/api/assets/${encodeURIComponent(asset.id)}/stack-members?include_history=true`, { headers: authHeaders() });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload?.detail || `HTTP ${res.status}`);
      setMembers(Array.isArray(payload.items) ? payload.items : []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [asset?.id]);
  useEffect(() => { if (activeTab === 'members' && asset?.id) void loadMembers(); }, [activeTab, asset?.id, loadMembers]);
  const handleReconcile = async () => {
    if (!monitoringAllowed || !asset?.id || reconciling) return;
    setReconciling(true); setError(''); setNotice('');
    try {
      const res = await fetch(`/api/assets/${encodeURIComponent(asset.id)}/stack-members/reconcile-snmp`, { method: 'POST', headers: authHeaders() });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload?.detail || `HTTP ${res.status}`);
      setReconcileResult(payload as ReconcileResult);
      setNotice(zh
        ? `SNMP 对账完成：匹配 ${payload.matched_members?.length ?? 0}，缺失 ${payload.missing_members?.length ?? 0}，未登记机箱 ${payload.unregistered_chassis?.length ?? 0}。`
        : `SNMP reconciliation complete: ${payload.matched_members?.length ?? 0} matched, ${payload.missing_members?.length ?? 0} missing, ${payload.unregistered_chassis?.length ?? 0} unregistered.`);
      await loadMembers();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setReconciling(false);
    }
  };
  const handleReplaceSubmit = async () => {
    if (!replacingMember || replaceSaving || !replaceForm.new_serial_number.trim()) return;
    setReplaceSaving(true); setError(''); setNotice('');
    try {
      const res = await fetch(`/api/assets/stack-members/${encodeURIComponent(replacingMember.id)}/replace`, {
        method: 'POST', headers: authHeaders(true), body: JSON.stringify(replaceForm),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload?.detail || `HTTP ${res.status}`);
      const num = replacingMember.member_number;
      setReplacingMember(null);
      setReplaceForm({ new_serial_number: '', new_physical_asset_tag: '', new_model: '', notes: '' });
      setNotice(zh ? `成员 #${num} 换机完成，已继承原机柜 U 位并保留旧机箱退网记录。` : `Member #${num} replaced; rack position inherited.`);
      await loadMembers();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setReplaceSaving(false);
    }
  };
  const handleDownloadCsvTemplate = () => {
    const url = URL.createObjectURL(new Blob([`\uFEFF${TEMPLATE_CSV}`], { type: 'text/csv;charset=utf-8;' }));
    const a = document.createElement('a');
    a.href = url; a.download = 'stack-members-template.csv'; a.click(); URL.revokeObjectURL(url);
  };
  const handlePreviewImport = async () => {
    const rows = parseStackMemberCsv(csvText);
    if (rows.length === 0) { setError(zh ? '请先上传或粘贴包含表头和至少一行成员数据的 CSV。' : 'Provide CSV text with a header row and at least one member row.'); return; }
    setPreviewLoading(true); setError(''); setNotice('');
    try {
      const res = await fetch('/api/assets/stack-members/import-preview', { method: 'POST', headers: authHeaders(true), body: JSON.stringify({ rows }) });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload?.detail || `HTTP ${res.status}`);
      setPreview(payload as ImportPreviewResult);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setPreviewLoading(false);
    }
  };
  const handleCommitImport = async () => {
    if (!preview?.can_commit || committing) return;
    setCommitting(true); setError(''); setNotice('');
    try {
      const res = await fetch('/api/assets/stack-members/import-commit', {
        method: 'POST', headers: authHeaders(true), body: JSON.stringify({ rows: parseStackMemberCsv(csvText) }),
      });
      const payload = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(payload?.detail || `HTTP ${res.status}`);
      setNotice(zh
        ? `导入成功：新增 ${payload.created ?? 0}，更新 ${payload.updated ?? 0}，未变更 ${payload.unchanged ?? 0}。`
        : `Import committed: ${payload.created ?? 0} created, ${payload.updated ?? 0} updated, ${payload.unchanged ?? 0} unchanged.`);
      setPreview(null);
      if (asset?.id) await loadMembers();
      onChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setCommitting(false);
    }
  };
  const columns = useMemo<VirtualColumnDef<StackMemberRecord>[]>(() => [
    { key: 'member_number', header: zh ? '成员号' : 'Slot', renderCell: (m) => <span className="font-mono font-bold">#{m.member_number}</span> },
    { key: 'physical_asset_tag', header: zh ? '物理资产编号' : 'Physical Tag', renderCell: (m) => <span className="font-mono">{m.physical_asset_tag || '—'}</span> },
    { key: 'serial_number', header: 'SN', renderCell: (m) => <span className="font-mono">{m.serial_number || '—'}</span> },
    { key: 'model', header: zh ? '型号' : 'Model', renderCell: (m) => m.model || '—' },
    { key: 'rack', header: zh ? '机柜 / U位' : 'Rack / U', renderCell: (m) => `${m.rack_name || '—'}${m.u_start ? ` · U${m.u_start} (${m.u_height}U)` : ''}` },
    {
      key: 'status', header: zh ? '状态 / SNMP对账' : 'Status / SNMP',
      renderCell: (m) => {
        const cls = m.status !== 'active' ? 'bg-slate-200 text-slate-600'
          : m.reconciliation_status === 'matched' ? 'bg-emerald-50 text-emerald-700'
          : m.reconciliation_status === 'missing_in_snmp' || m.reconciliation_status === 'sn_mismatch' ? 'bg-amber-50 text-amber-800'
          : 'bg-slate-100 text-slate-600';
        const label = m.status !== 'active' ? (zh ? '已替换退网' : 'Replaced')
          : m.reconciliation_status === 'matched' ? (zh ? `已对账 (Entity ${m.entity_index})` : `Matched (Entity ${m.entity_index})`)
          : m.reconciliation_status === 'missing_in_snmp' ? (zh ? 'SNMP 缺失（保留台账）' : 'Missing in SNMP')
          : m.reconciliation_status === 'sn_mismatch' ? (zh ? 'SN 不一致' : 'SN mismatch')
          : (zh ? '未对账' : 'Unverified');
        return <span className={`inline-flex rounded-full px-2 py-0.5 text-[10px] font-bold ${cls}`}>{label}</span>;
      },
    },
    {
      key: 'actions', header: zh ? '操作' : 'Action', align: 'right',
      renderCell: (m) => m.status === 'active' ? (
        <button
          type="button"
          onClick={() => { setReplacingMember(m); setReplaceForm({ new_serial_number: '', new_physical_asset_tag: '', new_model: m.model || '', notes: '' }); }}
          className="inline-flex items-center gap-1 rounded-lg border border-slate-200 px-2 py-1 font-semibold text-slate-700 hover:bg-slate-50"
        >
          <Replace size={12} />{zh ? '更换机箱' : 'Replace'}
        </button>
      ) : '—',
    },
  ], [zh]);
  return (
    <CrudModal
      open
      onClose={onClose}
      title={zh ? '堆叠成员台账与导入' : 'Stack Member Inventory & Import'}
      description={asset ? `${asset.hostname || asset.asset_tag || asset.id}${asset.management_ip ? ` · ${asset.management_ip}` : ''}` : undefined}
      size="xl"
      language={language}
      error={error || null}
      submitting={committing || replaceSaving}
      hideSubmit
      cancelLabel={zh ? '关闭' : 'Close'}
    >
      <div className="space-y-4 text-xs">
        {asset?.id && (
          <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5">
            {(['members', 'import'] as const).map((tab) => (
              <button key={tab} type="button" onClick={() => setActiveTab(tab)} className={`rounded-md px-2.5 py-1 font-semibold ${activeTab === tab ? 'bg-white text-indigo-700 shadow-xs' : 'text-slate-600'}`}>
                {tab === 'members' ? (zh ? '成员台账' : 'Members') : (zh ? '成员导入' : 'Import')}
              </button>
            ))}
          </div>
        )}
        {notice && <div role="status" className="rounded-xl border border-emerald-200 bg-emerald-50 px-3.5 py-2.5 text-emerald-700">{notice}</div>}
        {activeTab === 'members' && asset?.id && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-slate-500">{zh ? '一组堆叠保持单一管理入口，以下为各物理机箱的独立台账、机柜位置与 SNMP 对账状态。' : 'Logical stack shares one management IP while each chassis maintains its own inventory record and rack coordinates.'}</p>
              {monitoringAllowed && (
                <button type="button" disabled={reconciling} onClick={() => void handleReconcile()} className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50">
                  <RefreshCw size={13} className={reconciling ? 'animate-spin' : ''} />{zh ? 'SNMP 对账' : 'Reconcile SNMP'}
                </button>
              )}
            </div>
            {reconcileResult && reconcileResult.unregistered_chassis.length > 0 && (
              <div className="rounded-xl border border-amber-200 bg-amber-50 px-3.5 py-2.5 text-amber-900">
                <div className="font-bold">{zh ? '发现未登记的 SNMP 机箱：' : 'Unregistered SNMP chassis detected:'}</div>
                <ul className="mt-1 list-disc pl-4">
                  {reconcileResult.unregistered_chassis.map((c) => <li key={`${c.entity_index}-${c.serial_number}`}>Entity #{c.entity_index} · SN: <code className="font-mono">{c.serial_number || '—'}</code> ({c.model || '—'})</li>)}
                </ul>
              </div>
            )}
            <VirtualDataTable
              rows={members}
              columns={columns}
              getRowKey={(m) => m.id}
              loading={loading}
              language={language}
              emptyTitle={zh ? '尚未录入堆叠成员台账，可切换至“成员导入”批量导入。' : 'No stack members recorded yet. Switch to Import to add chassis records.'}
            />
            {replacingMember && (
              <div className="space-y-3 rounded-xl border border-indigo-200 bg-indigo-50/40 p-4">
                <div className="font-bold text-indigo-900">
                  {zh ? `更换成员 #${replacingMember.member_number}（旧 SN: ${replacingMember.serial_number || '—'}，将继承机柜 ${replacingMember.rack_name || '—'} U${replacingMember.u_start || '—'}）` : `Replace Member #${replacingMember.member_number} (Old SN: ${replacingMember.serial_number || '—'})`}
                </div>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                  <input required placeholder={zh ? '新机箱 SN *' : 'New Serial Number *'} value={replaceForm.new_serial_number} onChange={(e) => setReplaceForm((p) => ({ ...p, new_serial_number: e.target.value }))} className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs" />
                  <input placeholder={zh ? '新物理资产编号' : 'New Physical Asset Tag'} value={replaceForm.new_physical_asset_tag} onChange={(e) => setReplaceForm((p) => ({ ...p, new_physical_asset_tag: e.target.value }))} className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs" />
                  <input placeholder={zh ? '型号（留空沿用）' : 'Model (optional)'} value={replaceForm.new_model} onChange={(e) => setReplaceForm((p) => ({ ...p, new_model: e.target.value }))} className="h-9 rounded-lg border border-slate-200 bg-white px-2.5 text-xs" />
                </div>
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setReplacingMember(null)} className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-600">{zh ? '取消' : 'Cancel'}</button>
                  <button type="button" disabled={replaceSaving || !replaceForm.new_serial_number.trim()} onClick={() => void handleReplaceSubmit()} className="rounded-lg bg-indigo-600 px-3 py-1.5 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50">
                    {replaceSaving ? (zh ? '提交中…' : 'Saving…') : (zh ? '确认换机' : 'Confirm Replace')}
                  </button>
                </div>
              </div>
            )}
          </div>
        )}
        {activeTab === 'import' && (
          <div className="space-y-4">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <p className="text-slate-500">{zh ? '每台物理机箱填一行，通过 stack_asset_tag 关联到已导入的逻辑堆叠网络设备；重复导入幂等。' : 'One row per physical chassis linked by stack_asset_tag. Re-imports are idempotent.'}</p>
              <div className="flex items-center gap-2">
                <button type="button" onClick={handleDownloadCsvTemplate} className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50"><Download size={13} />{zh ? '下载成员模板 CSV' : 'Download CSV Template'}</button>
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 font-semibold text-slate-700 hover:bg-slate-50">
                  <Upload size={13} />{zh ? '读取 CSV 文件' : 'Load CSV File'}
                  <input type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => { const f = e.target.files?.[0]; e.target.value = ''; if (f) void f.text().then((t) => { setCsvText(t.replace(/^\uFEFF/, '')); setPreview(null); }); }} />
                </label>
              </div>
            </div>
            <textarea rows={6} aria-label={zh ? '堆叠成员 CSV 内容' : 'Stack members CSV content'} placeholder={TEMPLATE_CSV} value={csvText} onChange={(e) => { setCsvText(e.target.value); setPreview(null); }} className="w-full rounded-xl border border-slate-200 p-3 font-mono text-[11px] text-slate-700 outline-none focus:border-indigo-400" />
            <div className="flex items-center justify-end gap-2">
              <button type="button" disabled={previewLoading || !csvText.trim()} onClick={() => void handlePreviewImport()} className="rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-1.5 font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50">{previewLoading ? (zh ? '校验中…' : 'Validating…') : (zh ? '预览校验' : 'Preview & Validate')}</button>
              <button type="button" disabled={committing || !preview?.can_commit} onClick={() => void handleCommitImport()} className="rounded-lg bg-indigo-600 px-3.5 py-1.5 font-semibold text-white hover:bg-indigo-700 disabled:opacity-50">{committing ? (zh ? '导入中…' : 'Committing…') : (zh ? '确认导入成员' : 'Commit Import')}</button>
            </div>
            {preview && (
              <div className="space-y-2 rounded-xl border border-slate-200 bg-slate-50/70 p-3.5">
                <div className="flex flex-wrap items-center gap-3 font-semibold text-slate-700">
                  <span>{zh ? `总计 ${preview.summary.total}` : `Total ${preview.summary.total}`}</span>
                  <span className="text-emerald-700">{zh ? `新增 ${preview.summary.create}` : `Create ${preview.summary.create}`}</span>
                  <span className="text-blue-700">{zh ? `更新 ${preview.summary.update}` : `Update ${preview.summary.update}`}</span>
                  <span className="text-slate-500">{zh ? `已有未变更 ${preview.summary.existing}` : `Unchanged ${preview.summary.existing}`}</span>
                  <span className="text-rose-700">{zh ? `冲突 ${preview.summary.conflict}` : `Conflicts ${preview.summary.conflict}`}</span>
                </div>
                {preview.conflicts.length > 0 && (
                  <ul role="alert" className="list-disc space-y-0.5 pl-4 text-rose-700">
                    {preview.conflicts.map((c, idx) => <li key={idx}>{zh ? `第 ${c.row_number} 行 (${c.field})：${c.message}` : `Row ${c.row_number} (${c.field}): ${c.message}`}</li>)}
                  </ul>
                )}
              </div>
            )}
          </div>
        )}
      </div>
    </CrudModal>
  );
}

