import React, { useEffect, useState } from 'react';
import { Loader2, X } from 'lucide-react';

export interface OutboundProbeRecord {
  id?: string;
  target_name: string;
  host: string;
  port: number;
  probe_type: string;
  group_name: string;
  url: string;
  expected_status_code: number;
  expected_keyword: string;
  timeout_ms: number;
  enabled: boolean;
}

interface OutboundProbeModalProps {
  open: boolean;
  language: 'zh' | 'en';
  initialTarget: OutboundProbeRecord | null;
  onClose: () => void;
  onSaved: (message: string) => void;
}

const PROBE_TYPE_OPTIONS = [
  { value: 'ICMP_PING', labelZh: 'ICMP Ping', labelEn: 'ICMP Ping', defaultPort: 0 },
  { value: 'TCP_CONNECT', labelZh: 'TCP 端口连通', labelEn: 'TCP Connect', defaultPort: 443 },
  { value: 'HTTPS_GET', labelZh: 'HTTPS 请求', labelEn: 'HTTPS GET', defaultPort: 443 },
  { value: 'HTTP_GET', labelZh: 'HTTP 请求', labelEn: 'HTTP GET', defaultPort: 80 },
  { value: 'DNS_RESOLVE', labelZh: 'DNS 解析', labelEn: 'DNS Resolve', defaultPort: 53 },
] as const;

const GROUP_OPTIONS = [
  { value: 'domestic', labelZh: '国内出口 (domestic)', labelEn: 'Domestic' },
  { value: 'international', labelZh: '国际出口 (international)', labelEn: 'International' },
  { value: 'dns', labelZh: 'DNS 解析 (dns)', labelEn: 'DNS' },
  { value: 'web', labelZh: 'Web 站点 (web)', labelEn: 'Web' },
  { value: 'business', labelZh: '业务目标 (business)', labelEn: 'Business' },
] as const;

const EMPTY_FORM: OutboundProbeRecord = {
  target_name: '',
  host: '',
  port: 0,
  probe_type: 'ICMP_PING',
  group_name: 'domestic',
  url: '',
  expected_status_code: 200,
  expected_keyword: '',
  timeout_ms: 2000,
  enabled: true,
};

const authHeaders = (): Record<string, string> => {
  const token = localStorage.getItem('netops_token') || localStorage.getItem('sessionToken') || '';
  return token
    ? { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` }
    : { 'Content-Type': 'application/json' };
};

export const OutboundProbeModal: React.FC<OutboundProbeModalProps> = ({
  open,
  language,
  initialTarget,
  onClose,
  onSaved,
}) => {
  const zh = language === 'zh';
  const isEdit = Boolean(initialTarget?.id);
  const [form, setForm] = useState<OutboundProbeRecord>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setError(null);
    if (initialTarget) {
      setForm({
        id: initialTarget.id,
        target_name: initialTarget.target_name || '',
        host: initialTarget.host || '',
        port: Number.isFinite(initialTarget.port) ? initialTarget.port : 0,
        probe_type: (initialTarget.probe_type || 'ICMP_PING').toUpperCase(),
        group_name: (initialTarget.group_name || 'business').toLowerCase(),
        url: initialTarget.url || '',
        expected_status_code: initialTarget.expected_status_code || 200,
        expected_keyword: initialTarget.expected_keyword || '',
        timeout_ms: initialTarget.timeout_ms || 2000,
        enabled: initialTarget.enabled ?? true,
      });
    } else {
      setForm(EMPTY_FORM);
    }
  }, [open, initialTarget]);

  if (!open) return null;

  const isHttp = form.probe_type === 'HTTP_GET' || form.probe_type === 'HTTPS_GET';
  const isIcmp = form.probe_type === 'ICMP_PING';

  const handleProbeTypeChange = (nextType: string) => {
    const meta = PROBE_TYPE_OPTIONS.find((item) => item.value === nextType);
    setForm((prev) => ({
      ...prev,
      probe_type: nextType,
      port: meta ? meta.defaultPort : prev.port,
    }));
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const targetName = form.target_name.trim();
    const host = form.host.trim();
    if (!targetName) {
      setError(zh ? '请输入探针目标名称' : 'Target name is required');
      return;
    }
    if (!host) {
      setError(zh ? '请输入探测地址（IP 或域名）' : 'Target host is required');
      return;
    }
    setSaving(true);
    setError(null);
    try {
      const payload = {
        ...(isEdit && form.id ? { id: form.id } : {}),
        target_name: targetName,
        host,
        port: isIcmp ? 0 : Number(form.port) || 0,
        probe_type: form.probe_type,
        group_name: form.group_name,
        url: isHttp ? form.url.trim() : '',
        expected_status_code: isHttp ? Number(form.expected_status_code) || 200 : 200,
        expected_keyword: isHttp ? form.expected_keyword.trim() : '',
        timeout_ms: Math.min(10000, Math.max(100, Number(form.timeout_ms) || 2000)),
        enabled: form.enabled,
      };
      const url = isEdit && form.id
        ? `/api/monitoring/outbound-targets/${encodeURIComponent(form.id)}`
        : '/api/monitoring/outbound-targets';
      const res = await fetch(url, {
        method: isEdit ? 'PATCH' : 'POST',
        headers: authHeaders(),
        credentials: 'same-origin',
        body: JSON.stringify(payload),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        const detail = body?.detail;
        const msg = typeof detail === 'string'
          ? detail
          : detail?.message || (res.status === 403
            ? (zh ? '权限不足，需要 Operator 及以上角色' : 'Operator role or above is required')
            : (zh ? `保存探针失败 (HTTP ${res.status})` : `Failed to save probe (HTTP ${res.status})`));
        throw new Error(msg);
      }
      onSaved(isEdit
        ? (zh ? `探针「${targetName}」已更新` : `Probe "${targetName}" updated`)
        : (zh ? `探针「${targetName}」已新增` : `Probe "${targetName}" created`));
      onClose();
    } catch (err: any) {
      setError(err?.message || (zh ? '保存探针失败' : 'Failed to save probe'));
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-2 sm:p-4 backdrop-blur-[1px]">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="outbound-probe-modal-title"
        className="flex max-h-[92dvh] w-full max-w-lg flex-col rounded-2xl border border-slate-200 dark:border-zinc-800 bg-white dark:bg-zinc-900 shadow-2xl overflow-hidden"
      >
        <div className="flex shrink-0 items-center justify-between border-b border-slate-200 dark:border-zinc-800 px-4 sm:px-5 py-3.5">
          <h3 id="outbound-probe-modal-title" className="text-sm font-bold text-slate-900 dark:text-zinc-100">
            {isEdit ? (zh ? '编辑出口探针' : 'Edit Outbound Probe') : (zh ? '新增出口探针' : 'Add Outbound Probe')}
          </h3>
          <button
            type="button"
            onClick={onClose}
            aria-label={zh ? '关闭' : 'Close'}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600 dark:hover:bg-zinc-800 dark:hover:text-zinc-200"
          >
            <X size={16} />
          </button>
        </div>

        <form onSubmit={handleSubmit} className="min-h-0 flex-1 overflow-y-auto space-y-3.5 px-4 sm:px-5 py-4 text-xs">
          {error && (
            <div className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-rose-700 dark:border-rose-900/50 dark:bg-rose-950/40 dark:text-rose-300">
              {error}
            </div>
          )}

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <div>
              <label htmlFor="probe-target-name" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                {zh ? '探针目标名称 *' : 'Probe Name *'}
              </label>
              <input
                id="probe-target-name"
                type="text"
                required
                value={form.target_name}
                onChange={(e) => setForm((prev) => ({ ...prev, target_name: e.target.value }))}
                placeholder={zh ? '例如：阿里 DNS / 电信出口' : 'e.g. AliDNS / Primary ISP'}
                className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
              />
            </div>

            <div>
              <label htmlFor="probe-group-name" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                {zh ? '所属分组 / 线路' : 'Group'}
              </label>
              <select
                id="probe-group-name"
                value={form.group_name}
                onChange={(e) => setForm((prev) => ({ ...prev, group_name: e.target.value }))}
                className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
              >
                {GROUP_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{zh ? opt.labelZh : opt.labelEn}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
            <div>
              <label htmlFor="probe-type" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                {zh ? '探测协议' : 'Protocol'}
              </label>
              <select
                id="probe-type"
                value={form.probe_type}
                onChange={(e) => handleProbeTypeChange(e.target.value)}
                className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
              >
                {PROBE_TYPE_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{zh ? opt.labelZh : opt.labelEn}</option>
                ))}
              </select>
            </div>

            <div className={isIcmp ? 'sm:col-span-2' : ''}>
              <label htmlFor="probe-host" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                {zh ? '探测地址 (IP / 域名) *' : 'Target Host *'}
              </label>
              <input
                id="probe-host"
                type="text"
                required
                value={form.host}
                onChange={(e) => setForm((prev) => ({ ...prev, host: e.target.value }))}
                placeholder="223.5.5.5 / www.baidu.com"
                className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 font-mono text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
              />
            </div>

            {!isIcmp && (
              <div>
                <label htmlFor="probe-port" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                  {zh ? '端口' : 'Port'}
                </label>
                <input
                  id="probe-port"
                  type="number"
                  min={1}
                  max={65535}
                  value={form.port}
                  onChange={(e) => setForm((prev) => ({ ...prev, port: Number(e.target.value) }))}
                  className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 font-mono text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
                />
              </div>
            )}
          </div>

          {isHttp && (
            <div className="space-y-3 rounded-xl border border-slate-200/80 dark:border-zinc-800 bg-slate-50/60 dark:bg-zinc-950/40 p-3">
              <div>
                <label htmlFor="probe-url" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                  {zh ? '检测 URL（留空则自动拼接地址）' : 'URL (optional)'}
                </label>
                <input
                  id="probe-url"
                  type="text"
                  value={form.url}
                  onChange={(e) => setForm((prev) => ({ ...prev, url: e.target.value }))}
                  placeholder={form.probe_type === 'HTTPS_GET' ? 'https://example.com/health' : 'http://example.com/health'}
                  className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 font-mono text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label htmlFor="probe-status-code" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                    {zh ? '期望状态码' : 'Expected Status'}
                  </label>
                  <input
                    id="probe-status-code"
                    type="number"
                    min={100}
                    max={599}
                    value={form.expected_status_code}
                    onChange={(e) => setForm((prev) => ({ ...prev, expected_status_code: Number(e.target.value) }))}
                    className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 font-mono text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
                  />
                </div>
                <div>
                  <label htmlFor="probe-keyword" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                    {zh ? '响应关键字（可选）' : 'Expected Keyword'}
                  </label>
                  <input
                    id="probe-keyword"
                    type="text"
                    value={form.expected_keyword}
                    onChange={(e) => setForm((prev) => ({ ...prev, expected_keyword: e.target.value }))}
                    placeholder="OK"
                    className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
                  />
                </div>
              </div>
            </div>
          )}

          <div className="grid grid-cols-2 gap-3 items-end">
            <div>
              <label htmlFor="probe-timeout" className="mb-1 block font-semibold text-slate-700 dark:text-zinc-300">
                {zh ? '超时时间 (ms)' : 'Timeout (ms)'}
              </label>
              <input
                id="probe-timeout"
                type="number"
                min={100}
                max={10000}
                step={100}
                value={form.timeout_ms}
                onChange={(e) => setForm((prev) => ({ ...prev, timeout_ms: Number(e.target.value) }))}
                className="w-full rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-zinc-950 px-3 py-2 font-mono text-slate-800 dark:text-zinc-100 outline-none focus:border-cyan-500"
              />
            </div>

            <label className="flex items-center gap-2 rounded-xl border border-slate-200 dark:border-zinc-700 px-3 py-2 cursor-pointer">
              <input
                type="checkbox"
                checked={form.enabled}
                onChange={(e) => setForm((prev) => ({ ...prev, enabled: e.target.checked }))}
                className="h-4 w-4 rounded accent-cyan-600"
              />
              <span className="font-semibold text-slate-700 dark:text-zinc-200">
                {zh ? '启用该探针' : 'Enable probe'}
              </span>
            </label>
          </div>

          <div className="flex items-center justify-end gap-2 border-t border-slate-200 dark:border-zinc-800 pt-3">
            <button
              type="button"
              onClick={onClose}
              disabled={saving}
              className="rounded-xl border border-slate-200 dark:border-zinc-700 px-3.5 py-2 font-semibold text-slate-600 dark:text-zinc-300 hover:bg-slate-50 dark:hover:bg-zinc-800"
            >
              {zh ? '取消' : 'Cancel'}
            </button>
            <button
              type="submit"
              disabled={saving}
              className="inline-flex items-center gap-1.5 rounded-xl bg-cyan-600 px-4 py-2 font-semibold text-white hover:bg-cyan-700 disabled:opacity-60"
            >
              {saving && <Loader2 size={14} className="animate-spin" />}
              <span>{isEdit ? (zh ? '保存修改' : 'Save Changes') : (zh ? '新增探针' : 'Add Probe')}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
};
