import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Download, FileSpreadsheet, Upload } from 'lucide-react';
import { CrudModal } from '../../components/ui/CrudModal';
import { MobileCard, MobileCardField, MobileCardList } from '../../components/ui/MobileCardList';
import { useIsMobile } from '../../hooks/useIsMobile';
import {
  IMPORT_FIELD_DEFS,
  MAX_IMPORT_ROWS,
  buildImportPayloadRows,
  createEmptyMapping,
  downloadIpImportTemplate,
  readSpreadsheetFile,
  type BatchImportResponse,
  type ImportColumnMapping,
  type ImportFieldKey,
  type ParsedSpreadsheet,
} from './ipAddressImport';

interface PrefixOption {
  id: string;
  prefix: string;
  name: string;
  vrf_name?: string;
}

export interface IPAddressImportModalProps {
  open: boolean;
  zh: boolean;
  language: string;
  prefixes: PrefixOption[];
  defaultPrefixId?: string;
  authHeaders: () => Record<string, string>;
  onClose: () => void;
  onImported: () => void;
}

const PREVIEW_ROW_LIMIT = 100;

const STATUS_BADGE: Record<string, { zh: string; en: string; cls: string }> = {
  will_update: { zh: '将更新', en: 'Will update', cls: 'border-cyan-200 bg-cyan-50 text-cyan-700' },
  updated: { zh: '已更新', en: 'Updated', cls: 'border-emerald-200 bg-emerald-50 text-emerald-700' },
  will_create: { zh: '将新建', en: 'Will create', cls: 'border-blue-200 bg-blue-50 text-blue-700' },
  created: { zh: '已新建', en: 'Created', cls: 'border-emerald-200 bg-emerald-50 text-emerald-700' },
  unchanged: { zh: '无变化', en: 'Unchanged', cls: 'border-slate-200 bg-slate-50 text-slate-600' },
  not_found: { zh: '未找到', en: 'Not found', cls: 'border-amber-200 bg-amber-50 text-amber-700' },
  no_prefix: { zh: '无匹配网段', en: 'No prefix', cls: 'border-amber-200 bg-amber-50 text-amber-700' },
  ambiguous: { zh: '记录歧义', en: 'Ambiguous', cls: 'border-orange-200 bg-orange-50 text-orange-700' },
  ambiguous_prefix: { zh: '网段歧义', en: 'Ambiguous prefix', cls: 'border-orange-200 bg-orange-50 text-orange-700' },
  duplicate_in_file: { zh: '文件重复', en: 'Duplicate', cls: 'border-amber-200 bg-amber-50 text-amber-700' },
  forbidden: { zh: '无权限', en: 'Forbidden', cls: 'border-rose-200 bg-rose-50 text-rose-700' },
  invalid: { zh: '格式无效', en: 'Invalid', cls: 'border-rose-200 bg-rose-50 text-rose-700' },
  failed: { zh: '失败', en: 'Failed', cls: 'border-rose-200 bg-rose-50 text-rose-700' },
};

const OK_STATUSES = new Set(['will_update', 'updated', 'will_create', 'created', 'unchanged']);

export const IPAddressImportModal: React.FC<IPAddressImportModalProps> = ({
  open,
  zh,
  language,
  prefixes,
  defaultPrefixId = '',
  authHeaders,
  onClose,
  onImported,
}) => {
  const isMobile = useIsMobile();
  const fileRef = useRef<HTMLInputElement>(null);
  const reqRef = useRef<AbortController | null>(null);
  const parseReqIdRef = useRef(0);
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [sheetNames, setSheetNames] = useState<string[]>([]);
  const [activeSheet, setActiveSheet] = useState('');
  const [parsed, setParsed] = useState<ParsedSpreadsheet | null>(null);
  const [mapping, setMapping] = useState<ImportColumnMapping>(createEmptyMapping);
  const [targetPrefixId, setTargetPrefixId] = useState(defaultPrefixId);
  const [createMissing, setCreateMissing] = useState(false);
  const [loadingFile, setLoadingFile] = useState(false);
  const [previewing, setPreviewing] = useState(false);
  const [committing, setCommitting] = useState(false);
  const [preview, setPreview] = useState<BatchImportResponse | null>(null);
  const [commitResult, setCommitResult] = useState<BatchImportResponse | null>(null);
  const [issuesOnly, setIssuesOnly] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) {
      parseReqIdRef.current += 1;
      reqRef.current?.abort();
      setSelectedFile(null);
      setSheetNames([]);
      setActiveSheet('');
      setParsed(null);
      setMapping(createEmptyMapping());
      setCreateMissing(false);
      setPreview(null);
      setCommitResult(null);
      setIssuesOnly(false);
      setError('');
      setLoadingFile(false);
      setPreviewing(false);
      setCommitting(false);
      return;
    }
    setTargetPrefixId(defaultPrefixId || '');
  }, [open, defaultPrefixId]);

  useEffect(() => () => {
    parseReqIdRef.current += 1;
    reqRef.current?.abort();
  }, []);

  const payloadState = useMemo(() => {
    if (!parsed) return { rows: [], error: '' };
    return buildImportPayloadRows(parsed.dataRows, mapping, MAX_IMPORT_ROWS, zh);
  }, [parsed, mapping, zh]);

  const loadWorkbook = async (file: File, preferredSheet?: string) => {
    const reqId = ++parseReqIdRef.current;
    setLoadingFile(true);
    setError('');
    setPreview(null);
    setCommitResult(null);
    try {
      const result = await readSpreadsheetFile(file, zh, preferredSheet);
      if (reqId !== parseReqIdRef.current) return;
      setSelectedFile(file);
      setSheetNames(result.sheetNames);
      setActiveSheet(result.activeSheet);
      setParsed(result.parsed);
      setMapping(result.parsed.mapping);
    } catch (exc) {
      if (reqId !== parseReqIdRef.current) return;
      setSelectedFile(null);
      setSheetNames([]);
      setActiveSheet('');
      setParsed(null);
      setMapping(createEmptyMapping());
      setError(exc instanceof Error ? exc.message : (zh ? '解析文件失败' : 'Failed to parse file'));
    } finally {
      if (reqId === parseReqIdRef.current) setLoadingFile(false);
    }
  };

  const handleFileChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    void loadWorkbook(file);
  };

  const updateMapping = (field: ImportFieldKey, rawVal: string) => {
    const colIdx = rawVal === '' ? null : Number(rawVal);
    setMapping(prev => ({ ...prev, [field]: Number.isInteger(colIdx) ? colIdx : null }));
    setPreview(null);
    setCommitResult(null);
    setError('');
  };

  const runBatchImport = async (dryRun: boolean) => {
    if (mapping.address === null) {
      setError(zh ? '未检测到“IP 地址”列，请先选择 IP 地址对应的列或下载标准模板。' : 'Map the IP Address column first.');
      return;
    }
    if (payloadState.error) {
      setError(payloadState.error);
      return;
    }
    if (payloadState.rows.length === 0) {
      setError(zh ? '文件中没有可导入的数据行。' : 'No non-empty rows found to import.');
      return;
    }
    reqRef.current?.abort();
    const controller = new AbortController();
    reqRef.current = controller;
    setError('');
    if (dryRun) {
      setPreviewing(true);
      setCommitResult(null);
    } else {
      setCommitting(true);
    }
    try {
      const res = await fetch('/api/ipam/addresses/batch-import', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...authHeaders() },
        body: JSON.stringify({
          prefix_id: targetPrefixId,
          create_missing: createMissing,
          dry_run: dryRun,
          rows: payloadState.rows,
        }),
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.json().catch(() => ({}));
        const detail = typeof body?.detail === 'string' ? body.detail : '';
        if (res.status === 401) throw new Error(zh ? '登录已过期，请重新登录后重试。' : 'Session expired.');
        if (res.status === 403) throw new Error(zh ? '当前账号没有批量导入 IP 的权限。' : 'Permission denied.');
        throw new Error(detail || (zh ? '批量导入请求失败' : 'Batch import failed'));
      }
      const data = (await res.json()) as BatchImportResponse;
      if (dryRun) {
        setPreview(data);
      } else {
        setCommitResult(data);
        setPreview(null);
        if (data.summary.updated > 0 || data.summary.created > 0) {
          onImported();
        }
      }
    } catch (exc) {
      if (controller.signal.aborted) return;
      setError(exc instanceof Error ? exc.message : (zh ? '批量导入失败' : 'Batch import failed'));
    } finally {
      if (!controller.signal.aborted) {
        setPreviewing(false);
        setCommitting(false);
      }
    }
  };

  const activeResult = commitResult || preview;
  const visibleResults = useMemo(() => {
    if (!activeResult) return [];
    const list = issuesOnly
      ? activeResult.results.filter(item => !OK_STATUSES.has(item.status))
      : activeResult.results;
    return list.slice(0, PREVIEW_ROW_LIMIT);
  }, [activeResult, issuesOnly]);

  const actionableCount = preview ? preview.summary.updated + preview.summary.created : 0;

  const summaryItems = activeResult
    ? [
        { label: zh ? (commitResult ? '已更新' : '将更新') : (commitResult ? 'Updated' : 'To update'), value: activeResult.summary.updated, cls: 'text-emerald-700 bg-emerald-50 border-emerald-200' },
        { label: zh ? (commitResult ? '已新建' : '将新建') : (commitResult ? 'Created' : 'To create'), value: activeResult.summary.created, cls: 'text-blue-700 bg-blue-50 border-blue-200' },
        { label: zh ? '无变化' : 'Unchanged', value: activeResult.summary.unchanged, cls: 'text-slate-600 bg-slate-50 border-slate-200' },
        { label: zh ? '未找到' : 'Not found', value: activeResult.summary.not_found, cls: 'text-amber-700 bg-amber-50 border-amber-200' },
        { label: zh ? '歧义/重复' : 'Ambiguous/Dup', value: activeResult.summary.ambiguous + activeResult.summary.duplicate, cls: 'text-orange-700 bg-orange-50 border-orange-200' },
        { label: zh ? '无效/无权限/失败' : 'Errors', value: activeResult.summary.invalid + activeResult.summary.forbidden + activeResult.summary.failed, cls: 'text-rose-700 bg-rose-50 border-rose-200' },
      ]
    : [];

  return (
    <CrudModal
      open={open}
      onClose={onClose}
      title={zh ? '批量导入 / 回填 IP 信息' : 'Bulk Import / Backfill IP Info'}
      description={zh ? '支持 .xlsx / .xls / .csv；默认仅回填已有记录的非空字段，空白单元格不会覆盖原数据。' : 'Supports .xlsx / .xls / .csv. Only non-empty fields are updated by default.'}
      size="xl"
      language={language}
      error={error || payloadState.error || null}
      submitting={committing}
      hideSubmit={Boolean(commitResult)}
      submitDisabled={!preview || actionableCount === 0 || previewing || loadingFile}
      submitLabel={preview ? (zh ? `确认导入 (${actionableCount} 条)` : `Apply (${actionableCount})`) : (zh ? '确认导入' : 'Apply')}
      cancelLabel={commitResult ? (zh ? '完成' : 'Done') : (zh ? '取消' : 'Cancel')}
      onSubmit={() => runBatchImport(false)}
      footerExtra={
        parsed && !commitResult ? (
          <button
            type="button"
            disabled={previewing || committing || loadingFile || mapping.address === null || Boolean(payloadState.error)}
            onClick={() => void runBatchImport(true)}
            className="rounded-xl border border-cyan-200 bg-cyan-50 px-3.5 py-2 text-xs font-bold text-cyan-700 hover:bg-cyan-100 disabled:cursor-not-allowed disabled:opacity-50"
          >
            {previewing ? (zh ? '预检中…' : 'Checking…') : (zh ? '预检匹配结果' : 'Preview')}
          </button>
        ) : undefined
      }
    >
      <div className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-dashed border-slate-300 bg-slate-50/70 p-3.5">
          <div className="flex min-w-0 items-center gap-2.5">
            <FileSpreadsheet size={18} className="shrink-0 text-cyan-600" />
            <div className="min-w-0">
              <div className="truncate text-xs font-bold text-slate-800">
                {selectedFile ? selectedFile.name : (zh ? '选择 Excel 或 CSV 文件（最大 5 MB / 2000 行）' : 'Choose an Excel or CSV file (max 5 MB / 2000 rows)')}
              </div>
              {parsed && (
                <div className="text-[11px] text-slate-500">
                  {zh ? `识别表头：第 ${parsed.headerRowNumber} 行 · 数据行：${payloadState.rows.length || parsed.dataRows.length} 条（已自动跳过空行）` : `Header row ${parsed.headerRowNumber} · ${payloadState.rows.length || parsed.dataRows.length} rows`}
                </div>
              )}
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <button
              type="button"
              onClick={() => void downloadIpImportTemplate(zh)}
              className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50"
            >
              <Download size={13} />
              {zh ? '下载模板' : 'Template'}
            </button>
            <button
              type="button"
              disabled={loadingFile}
              onClick={() => fileRef.current?.click()}
              className="flex cursor-pointer items-center gap-1.5 rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-bold text-white hover:bg-cyan-700 disabled:opacity-60"
            >
              <Upload size={13} />
              {loadingFile ? (zh ? '解析中…' : 'Reading…') : (zh ? '选择文件' : 'Select file')}
            </button>
            <input ref={fileRef} type="file" accept=".xlsx,.xls,.csv" className="hidden" onChange={handleFileChange} />
          </div>
        </div>

        {sheetNames.length > 1 && selectedFile && (
          <label className="flex items-center gap-2 text-xs">
            <span className="font-bold text-slate-600">{zh ? '工作表' : 'Sheet'}</span>
            <select
              value={activeSheet}
              onChange={e => void loadWorkbook(selectedFile, e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700"
            >
              {sheetNames.map(name => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-bold text-slate-600">{zh ? '限定归属网段（可选）' : 'Restrict to prefix (optional)'}</span>
            <select
              value={targetPrefixId}
              onChange={e => { setTargetPrefixId(e.target.value); setPreview(null); setCommitResult(null); setError(''); }}
              className="w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs font-medium text-slate-700"
            >
              <option value="">{zh ? '自动跨可见网段匹配' : 'Auto-match across visible prefixes'}</option>
              {prefixes.map(p => (
                <option key={p.id} value={p.id}>
                  {p.prefix}{p.name ? ` · ${p.name}` : ''}{p.vrf_name ? ` [VRF: ${p.vrf_name}]` : ''}
                </option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2 self-end rounded-xl border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={createMissing}
              onChange={e => { setCreateMissing(e.target.checked); setPreview(null); setCommitResult(null); setError(''); }}
              className="rounded border-slate-300 text-cyan-600"
            />
            <span>{zh ? '未登记 IP 自动新建（需建 IP 权限且命中唯一网段）' : 'Auto-create missing IPs (requires create permission)'}</span>
          </label>
        </div>

        {parsed && (
          <div className="space-y-2 rounded-xl border border-slate-200 bg-white p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="text-xs font-bold text-slate-700">{zh ? '列映射确认' : 'Column mapping'}</h4>
              {mapping.address === null && (
                <span className="text-[11px] font-semibold text-rose-600">
                  {zh ? '未检测到“IP 地址”列，请先选择 IP 地址对应的列或下载标准模板。' : 'IP Address column not detected. Please select it or download the template.'}
                </span>
              )}
            </div>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-4">
              {IMPORT_FIELD_DEFS.map(def => (
                <label key={def.key} className="space-y-1 text-[11px]">
                  <span className={`font-semibold ${def.required ? 'text-rose-700' : 'text-slate-600'}`}>
                    {zh ? def.zh : def.en}{def.required ? ' *' : ''}
                  </span>
                  <select
                    aria-label={zh ? `映射列：${def.zh}` : `Map column: ${def.en}`}
                    value={mapping[def.key] === null ? '' : String(mapping[def.key])}
                    onChange={e => updateMapping(def.key, e.target.value)}
                    className={`w-full rounded-lg border px-2 py-1.5 text-xs ${def.required && mapping[def.key] === null ? 'border-rose-300 bg-rose-50/40' : 'border-slate-200 bg-slate-50/60'}`}
                  >
                    <option value="">{def.required ? (zh ? '请选择…' : 'Select…') : (zh ? '（跳过）' : '(Skip)')}</option>
                    {parsed.columns.map(col => (
                      <option key={col.index} value={String(col.index)}>{col.label}</option>
                    ))}
                  </select>
                </label>
              ))}
            </div>
          </div>
        )}

        {activeResult && (
          <div className="space-y-3">
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-6">
              {summaryItems.map(item => (
                <div key={item.label} className={`rounded-xl border px-2.5 py-2 text-center ${item.cls}`}>
                  <div className="text-[10px] font-semibold opacity-80">{item.label}</div>
                  <div className="text-lg font-extrabold tabular-nums">{item.value}</div>
                </div>
              ))}
            </div>
            <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
              <span className="font-semibold text-slate-600">
                {commitResult
                  ? (zh ? '执行结果明细' : 'Import results')
                  : (zh ? '预检结果明细（尚未写入数据库）' : 'Dry-run preview (not saved yet)')}
                {activeResult.results.length > PREVIEW_ROW_LIMIT && (
                  <span className="ml-1.5 font-normal text-slate-400">
                    {zh ? `仅展示前 ${PREVIEW_ROW_LIMIT} 条` : `Showing first ${PREVIEW_ROW_LIMIT}`}
                  </span>
                )}
              </span>
              <label className="flex cursor-pointer items-center gap-1.5 text-[11px] font-medium text-slate-600">
                <input type="checkbox" checked={issuesOnly} onChange={e => setIssuesOnly(e.target.checked)} className="rounded border-slate-300 text-cyan-600" />
                {zh ? '仅看异常 / 跳过' : 'Issues only'}
              </label>
            </div>
            {isMobile ? (
              <div className="max-h-64 overflow-y-auto pr-0.5">
                {visibleResults.length > 0 ? (
                  <MobileCardList>
                    {visibleResults.map((row, idx) => {
                      const badge = STATUS_BADGE[row.status] || { zh: row.status, en: row.status, cls: 'border-slate-200 bg-slate-50 text-slate-600' };
                      return (
                        <MobileCard
                          key={`${row.row_number}-${idx}`}
                          title={<span className="font-mono">{row.address || '—'}</span>}
                          subtitle={`#${row.row_number}${row.prefix ? ` · ${row.prefix}` : ''}`}
                          badge={
                            <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-bold ${badge.cls}`}>
                              {zh ? badge.zh : badge.en}
                            </span>
                          }
                        >
                          <MobileCardField label={zh ? '说明' : 'Detail'} value={row.message || '—'} />
                        </MobileCard>
                      );
                    })}
                  </MobileCardList>
                ) : (
                  <div className="rounded-xl border border-slate-200 px-3 py-6 text-center text-xs text-slate-400">
                    {zh ? '当前筛选下无记录' : 'No rows match the current filter'}
                  </div>
                )}
              </div>
            ) : (
              <div className="max-h-64 overflow-auto rounded-xl border border-slate-200">
                <table className="w-full text-left text-xs">
                  <thead className="sticky top-0 bg-slate-50 text-[11px] font-bold text-slate-500">
                    <tr>
                      <th className="px-3 py-2">{zh ? '行号' : 'Row'}</th>
                      <th className="px-3 py-2">IP</th>
                      <th className="px-3 py-2">{zh ? '网段' : 'Prefix'}</th>
                      <th className="px-3 py-2">{zh ? '状态' : 'Status'}</th>
                      <th className="px-3 py-2">{zh ? '说明' : 'Detail'}</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {visibleResults.map((row, idx) => {
                      const badge = STATUS_BADGE[row.status] || { zh: row.status, en: row.status, cls: 'border-slate-200 bg-slate-50 text-slate-600' };
                      return (
                        <tr key={`${row.row_number}-${idx}`}>
                          <td className="px-3 py-1.5 font-mono text-slate-500">{row.row_number}</td>
                          <td className="px-3 py-1.5 font-mono font-semibold text-slate-800">{row.address || '—'}</td>
                          <td className="px-3 py-1.5 font-mono text-[11px] text-slate-500">{row.prefix || '—'}</td>
                          <td className="px-3 py-1.5">
                            <span className={`inline-flex rounded-full border px-2 py-0.5 text-[10px] font-bold ${badge.cls}`}>
                              {zh ? badge.zh : badge.en}
                            </span>
                          </td>
                          <td className="px-3 py-1.5 text-[11px] text-slate-600">{row.message}</td>
                        </tr>
                      );
                    })}
                    {visibleResults.length === 0 && (
                      <tr>
                        <td colSpan={5} className="px-3 py-6 text-center text-xs text-slate-400">
                          {zh ? '当前筛选下无记录' : 'No rows match the current filter'}
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
    </CrudModal>
  );
};
