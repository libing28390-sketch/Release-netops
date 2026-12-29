import React, { useEffect, useRef, useState } from 'react';
import { AlertCircle, CheckCircle2, FileSpreadsheet, Plus, Upload, X } from 'lucide-react';
import { ApiError, apiRequest } from '../../api/http';
import { API } from '../RackManagement/constants';
import { DeviceOption, SearchableDevicePicker } from './SearchablePickers';
import { ODF_STYLES, extractOdfApiError } from './odfUtils';

export interface StaticPortImportResultItem {
  id: string;
  device_id: string;
  interface_name: string;
  action?: 'created' | 'updated' | string;
  preserved_existing_id?: boolean;
}

export interface StaticPortImportResult {
  items: StaticPortImportResultItem[];
  total: number;
  created_count: number;
  updated_count: number;
}

interface StaticPortImportModalProps {
  open: boolean;
  devices: DeviceOption[];
  onSearchRemoteDevices: (q: string) => Promise<DeviceOption[]>;
  onClose: () => void;
  onSuccess: () => void | Promise<void>;
  zh: boolean;
}

const PORT_TYPE_OPTIONS = ['sfp', 'sfp+', 'sfp28', 'qsfp', 'qsfp28', 'fiber', 'copper', 'physical'];
const SAMPLE_CSV = [
  'device_id,interface_name,port_type,speed_mbps,description',
  'dev-example-01,GE1/0/1,fiber,1000,Uplink to ODF-01',
  'dev-example-01,XGE1/0/2,sfp+,10000,Core trunk',
].join('\n');

const parseErrorInfo = (err: unknown, zh: boolean): { message: string; row?: number; field?: string; code?: string } => {
  if (err instanceof ApiError) {
    const odfErr = extractOdfApiError(err.status, { detail: err.detail, message: err.message });
    const details = (odfErr as { details?: Record<string, unknown> }).details
      || (typeof err.detail === 'object' && err.detail !== null ? (err.detail as Record<string, unknown>).details as Record<string, unknown> | undefined : undefined);
    const row = typeof details?.row === 'number' ? details.row : undefined;
    const field = typeof details?.field === 'string' ? details.field : undefined;
    return { message: odfErr.message || err.message, row, field, code: odfErr.code };
  }
  return { message: err instanceof Error ? err.message : (zh ? '请求失败，请重试。' : 'Request failed. Please retry.') };
};

export const StaticPortImportModal: React.FC<StaticPortImportModalProps> = ({
  open,
  devices,
  onSearchRemoteDevices,
  onClose,
  onSuccess,
  zh,
}) => {
  const [tab, setTab] = useState<'single' | 'csv'>('single');
  const [submitting, setSubmitting] = useState(false);
  const [errorInfo, setErrorInfo] = useState<{ message: string; row?: number; field?: string; code?: string } | null>(null);
  const [successMsg, setSuccessMsg] = useState<string>('');
  const [importResult, setImportResult] = useState<StaticPortImportResult | null>(null);

  // Single port form state
  const [deviceId, setDeviceId] = useState('');
  const [deviceName, setDeviceName] = useState('');
  const [interfaceName, setInterfaceName] = useState('');
  const [portType, setPortType] = useState('fiber');
  const [speedMbps, setSpeedMbps] = useState('');
  const [description, setDescription] = useState('');

  // CSV bulk import state
  const [csvContent, setCsvContent] = useState('');
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !submitting) onClose();
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [open, submitting, onClose]);

  if (!open) return null;

  const resetFeedback = () => {
    setErrorInfo(null);
    setSuccessMsg('');
    setImportResult(null);
  };

  const handleSingleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    resetFeedback();
    if (!deviceId.trim()) {
      setErrorInfo({ message: zh ? '请先选择目标设备。' : 'Select a target device first.' });
      return;
    }
    if (!interfaceName.trim()) {
      setErrorInfo({ message: zh ? '请填写接口名称（如 GE1/0/1）。' : 'Enter an interface name (e.g. GE1/0/1).' });
      return;
    }
    let parsedSpeed: number | null = null;
    if (speedMbps.trim() !== '') {
      const n = Number(speedMbps);
      if (!Number.isFinite(n) || n < 0) {
        setErrorInfo({ message: zh ? '速率 (Mbps) 必须为非负数字。' : 'Speed (Mbps) must be a non-negative number.' });
        return;
      }
      parsedSpeed = n;
    }
    setSubmitting(true);
    try {
      const res = await apiRequest<{ success?: boolean; data?: StaticPortImportResultItem }>(`${API}/odf/static-ports`, {
        method: 'POST',
        body: JSON.stringify({
          device_id: deviceId.trim(),
          interface_name: interfaceName.trim(),
          port_type: portType.trim(),
          interface_type: portType.trim(),
          speed_mbps: parsedSpeed,
          description: description.trim(),
        }),
      });
      const saved = res?.data;
      setSuccessMsg(
        zh
          ? `已登记静态端口 ${saved?.interface_name || interfaceName.trim()}${saved?.action === 'updated' ? '（已保留原有接口 ID 并合并元数据）' : '（初始状态为未知，不会伪造 UP）'}。`
          : `Registered static port ${saved?.interface_name || interfaceName.trim()}${saved?.action === 'updated' ? ' (merged into existing port ID)' : ' (status initialized as unknown)'}.`,
      );
      setInterfaceName('');
      setDescription('');
      await onSuccess();
    } catch (err) {
      setErrorInfo(parseErrorInfo(err, zh));
    } finally {
      setSubmitting(false);
    }
  };

  const handleCsvFile = (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      setCsvContent(String(reader.result || ''));
      resetFeedback();
    };
    reader.readAsText(file, 'utf-8');
    e.target.value = '';
  };

  const handleCsvImport = async (e: React.FormEvent) => {
    e.preventDefault();
    resetFeedback();
    const trimmed = csvContent.trim();
    if (!trimmed) {
      setErrorInfo({ message: zh ? '请上传 CSV 文件或粘贴 CSV 内容。' : 'Upload a CSV file or paste CSV rows first.' });
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiRequest<{ success?: boolean; data?: StaticPortImportResult }>(`${API}/odf/static-ports/import`, {
        method: 'POST',
        body: JSON.stringify({ csv_content: trimmed }),
      });
      const data = res?.data || { items: [], total: 0, created_count: 0, updated_count: 0 };
      setImportResult(data);
      setSuccessMsg(
        zh
          ? `原子导入成功：共 ${data.total} 条（新增 ${data.created_count}，更新合并 ${data.updated_count}）。`
          : `Atomic import succeeded: ${data.total} total (${data.created_count} created, ${data.updated_count} updated).`,
      );
      await onSuccess();
    } catch (err) {
      setErrorInfo(parseErrorInfo(err, zh));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={zh ? '登记静态端口 / 批量导入' : 'Static Ports Registration & Import'}
      onClick={() => { if (!submitting) onClose(); }}
    >
      <div
        onClick={e => e.stopPropagation()}
        className="flex max-h-[92dvh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={ODF_STYLES.card}
      >
        <div className="flex items-center justify-between border-b px-5 py-3.5" style={ODF_STYLES.border}>
          <div>
            <h3 className="text-sm font-bold" style={ODF_STYLES.heading}>
              {zh ? '登记静态端口 / 批量导入' : 'Static Ports Registration & Import'}
            </h3>
            <p className="mt-0.5 text-[11px]" style={ODF_STYLES.muted}>
              {zh
                ? '仅写入静态台账（不触发 SNMP/SSH 采集），支持无 IP 设备，新端口初始状态为 unknown。'
                : 'Ledger-only (zero SNMP/SSH I/O), supports no-IP devices, new ports default to unknown status.'}
            </p>
          </div>
          <button
            type="button"
            disabled={submitting}
            onClick={onClose}
            aria-label={zh ? '关闭弹窗' : 'Close dialog'}
            className="rounded-lg p-1 hover:bg-slate-500/10 disabled:opacity-50"
            style={ODF_STYLES.muted}
          >
            <X size={16} />
          </button>
        </div>

        <div className="flex items-center gap-1 border-b px-5 py-2 text-xs" style={ODF_STYLES.border}>
          <button
            type="button"
            onClick={() => { setTab('single'); resetFeedback(); }}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition-colors ${
              tab === 'single' ? 'bg-cyan-600 text-white' : 'hover:bg-slate-500/10'
            }`}
            style={tab === 'single' ? undefined : ODF_STYLES.muted}
          >
            <Plus size={13} />
            {zh ? '单个登记' : 'Single Port'}
          </button>
          <button
            type="button"
            onClick={() => { setTab('csv'); resetFeedback(); }}
            className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 font-semibold transition-colors ${
              tab === 'csv' ? 'bg-cyan-600 text-white' : 'hover:bg-slate-500/10'
            }`}
            style={tab === 'csv' ? undefined : ODF_STYLES.muted}
          >
            <FileSpreadsheet size={13} />
            {zh ? '批量 CSV 导入' : 'Bulk CSV Import'}
          </button>
        </div>

        <div className="flex-1 overflow-y-auto px-5 py-4 text-xs space-y-3">
          {errorInfo && (
            <div role="alert" className="flex items-start gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-700 dark:text-rose-300">
              <AlertCircle size={14} className="mt-0.5 shrink-0" />
              <div className="min-w-0 space-y-0.5">
                <div className="font-semibold">
                  {errorInfo.row ? (zh ? `第 ${errorInfo.row} 行校验失败` : `Row ${errorInfo.row} failed`) : (zh ? '操作未完成（未写入部分数据）' : 'Operation rejected (no partial writes)')}
                  {errorInfo.code ? <span className="ml-1.5 font-mono text-[10px] opacity-80">[{errorInfo.code}]</span> : null}
                </div>
                <div className="text-[11px]">{errorInfo.message}{errorInfo.field ? ` (${errorInfo.field})` : ''}</div>
              </div>
            </div>
          )}

          {successMsg && (
            <div role="status" className="flex items-start gap-2 rounded-xl border border-emerald-500/40 bg-emerald-500/10 px-3 py-2 text-emerald-700 dark:text-emerald-300">
              <CheckCircle2 size={14} className="mt-0.5 shrink-0" />
              <div className="min-w-0 space-y-1">
                <div className="font-semibold">{successMsg}</div>
                {importResult && importResult.items.length > 0 && (
                  <ul className="max-h-28 space-y-0.5 overflow-y-auto font-mono text-[10px] opacity-90">
                    {importResult.items.slice(0, 12).map(item => (
                      <li key={item.id}>
                        {item.device_id} · {item.interface_name} · {item.action === 'updated' ? (zh ? '合并更新' : 'updated') : (zh ? '新建' : 'created')}
                        {item.preserved_existing_id ? (zh ? ' (保留原ID)' : ' (ID kept)') : ''}
                      </li>
                    ))}
                    {importResult.items.length > 12 && (
                      <li>{zh ? `…另有 ${importResult.items.length - 12} 条` : `…and ${importResult.items.length - 12} more`}</li>
                    )}
                  </ul>
                )}
              </div>
            </div>
          )}

          {tab === 'single' ? (
            <form onSubmit={handleSingleSubmit} className="space-y-3">
              <div>
                <label className="mb-1 block text-[11px] font-semibold" style={ODF_STYLES.muted}>
                  {zh ? '目标设备 *' : 'Target Device *'}
                </label>
                <SearchableDevicePicker
                  valueId={deviceId}
                  valueName={deviceName}
                  initialDevices={devices}
                  onSearchRemote={onSearchRemoteDevices}
                  onSelect={dev => {
                    setDeviceId(dev?.id || '');
                    setDeviceName(dev ? (dev.ip_address ? `${dev.hostname} (${dev.ip_address})` : dev.hostname) : '');
                  }}
                  placeholder={zh ? '搜索设备名 / IP / 型号 / 机柜（支持无 IP 设备）…' : 'Search device (including no-IP)…'}
                  zh={zh}
                />
                {deviceId && (
                  <div className="mt-1 font-mono text-[10px]" style={ODF_STYLES.muted}>
                    device_id: {deviceId}
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '接口名称 *' : 'Interface Name *'}</span>
                  <input
                    required
                    value={interfaceName}
                    onChange={e => setInterfaceName(e.target.value)}
                    placeholder="e.g. GE1/0/1, XGE0/0/2"
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono"
                    style={ODF_STYLES.input}
                  />
                </label>
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '端口 / 介质类型' : 'Port / Media Type'}</span>
                  <input
                    list="odf-static-port-types"
                    value={portType}
                    onChange={e => setPortType(e.target.value)}
                    placeholder="fiber / sfp+ / copper"
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                    style={ODF_STYLES.input}
                  />
                  <datalist id="odf-static-port-types">
                    {PORT_TYPE_OPTIONS.map(t => <option key={t} value={t} />)}
                  </datalist>
                </label>
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '速率 (Mbps)' : 'Speed (Mbps)'}</span>
                  <input
                    type="number"
                    min="0"
                    step="any"
                    value={speedMbps}
                    onChange={e => setSpeedMbps(e.target.value)}
                    placeholder="e.g. 1000 / 10000"
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono"
                    style={ODF_STYLES.input}
                  />
                </label>
                <label className="block">
                  <span className="text-[11px] font-semibold" style={ODF_STYLES.muted}>{zh ? '端口说明 / 描述' : 'Description'}</span>
                  <input
                    value={description}
                    onChange={e => setDescription(e.target.value)}
                    placeholder={zh ? '如：上联至 ODF-01 A01' : 'e.g. Uplink to ODF-01'}
                    maxLength={500}
                    className="mt-1 w-full rounded-lg border px-2.5 py-1.5"
                    style={ODF_STYLES.input}
                  />
                </label>
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  disabled={submitting}
                  onClick={onClose}
                  className="rounded-lg border px-3 py-1.5 disabled:opacity-50"
                  style={ODF_STYLES.borderedMuted}
                >
                  {zh ? '关闭' : 'Close'}
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-1.5 font-semibold text-white hover:bg-cyan-700 disabled:opacity-50"
                >
                  <Plus size={13} />
                  {submitting ? (zh ? '登记中…' : 'Registering…') : (zh ? '登记静态端口' : 'Register Port')}
                </button>
              </div>
            </form>
          ) : (
            <form onSubmit={handleCsvImport} className="space-y-3">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border px-3 py-2 text-[11px]" style={ODF_STYLES.hover}>
                <span style={ODF_STYLES.muted}>
                  {zh
                    ? '表头列：device_id,interface_name,port_type,speed_mbps,description（整批原子校验，任意行出错则零写入）。'
                    : 'Columns: device_id,interface_name,port_type,speed_mbps,description (atomic: zero writes on any row error).'}
                </span>
                <div className="flex items-center gap-2">
                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".csv,.txt"
                    className="hidden"
                    onChange={handleCsvFile}
                  />
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1 rounded-md border px-2 py-1 font-semibold hover:bg-slate-500/10"
                    style={ODF_STYLES.borderedBody}
                  >
                    <Upload size={12} />
                    {zh ? '上传 CSV' : 'Upload CSV'}
                  </button>
                  <button
                    type="button"
                    onClick={() => { setCsvContent(SAMPLE_CSV); resetFeedback(); }}
                    className="rounded-md border px-2 py-1 font-medium hover:bg-slate-500/10"
                    style={ODF_STYLES.borderedMuted}
                  >
                    {zh ? '填入示例' : 'Load Sample'}
                  </button>
                </div>
              </div>

              <textarea
                value={csvContent}
                onChange={e => { setCsvContent(e.target.value); if (errorInfo) setErrorInfo(null); }}
                rows={8}
                placeholder={SAMPLE_CSV}
                className="w-full rounded-xl border p-3 font-mono text-[11px]"
                style={ODF_STYLES.input}
              />

              <div className="flex justify-end gap-2 pt-1 pb-[env(safe-area-inset-bottom,0px)]">
                <button
                  type="button"
                  disabled={submitting}
                  onClick={onClose}
                  className="rounded-lg border px-3 py-1.5 disabled:opacity-50"
                  style={ODF_STYLES.borderedMuted}
                >
                  {zh ? '关闭' : 'Close'}
                </button>
                <button
                  type="submit"
                  disabled={submitting || !csvContent.trim()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-cyan-600 px-4 py-1.5 font-semibold text-white hover:bg-cyan-700 disabled:opacity-50"
                >
                  <Upload size={13} />
                  {submitting ? (zh ? '原子导入中…' : 'Importing…') : (zh ? '批量导入' : 'Import CSV')}
                </button>
              </div>
            </form>
          )}
        </div>
      </div>
    </div>
  );
};
