import { DataTable } from './DataTable';
import React, { useState, useCallback, useEffect, useMemo, useRef } from 'react';
import Pagination from './Pagination';
import { motion } from 'motion/react';
import {
  RefreshCw, Shield, Loader2, Search, ShieldCheck, ShieldAlert, ShieldX,
  Key, KeyRound, Eye, EyeOff, Copy, Check, X, LockKeyhole, SlidersHorizontal, ChevronDown,
} from 'lucide-react';
import { ActionIconButton } from './ui/ActionIconButton';
import { MobileCard, MobileCardField, MobileCardList } from './ui/MobileCardList';
import { PasswordInputField } from './ui/PasswordInputField';
import { TableExportMenu } from './ui/TableExportMenu';
import { useEscapeClose } from '../hooks/useEscapeClose';
import { useIsMobile } from '../hooks/useIsMobile';
import { buildPasswordRotationExportData, buildRotationExportRow, type RotationExportGroup } from './PasswordRotationPanel.export';

interface RotationDevice {
  id: string; hostname: string; ip_address: string; platform: string; auth_model: string;
  username?: string; credential_id?: string; admin_credential_id?: string;
  normal_username: string; normal_password_last_rotated: string; normal_password_expires_at: string;
  normal_password_days_remaining: number | null; normal_password_expired: boolean;
  admin_username: string; admin_password_last_rotated: string; admin_password_expires_at: string;
  admin_password_days_remaining: number | null; admin_password_expired: boolean;
  enable_password_last_rotated: string; enable_password_expires_at: string;
  enable_password_days_remaining: number | null; enable_password_expired: boolean;
}
interface RotationDeviceSummary { id: string; hostname: string; ip_address: string; platform: string; }
interface RotationCredentialGroup {
  key: string; credentialId: string; credentialName: string; username: string;
  isCredential: boolean; accounts: any[]; devices: RotationDeviceSummary[];
}
interface RotationDevicePage { items: RotationDeviceSummary[]; total: number; page: number; page_size: number; }
interface PasswordRotationPanelProps { language: string; currentUser?: { role?: string }; }
type RoleKey = 'normal' | 'admin' | 'enable';
type StatusFilter = 'all' | 'healthy' | 'expiring' | 'expired' | 'unconfigured';
type TargetFilter = 'all' | 'credential' | 'unbound';
type RoleFilter = 'all' | RoleKey;
interface RotationPolicy {
  auto_rotate_enabled: boolean; interval_days: number; notify_days: number;
  schedule_hour: number; schedule_minute: number; included_roles: RoleKey[];
  updated_by: string; updated_at: string | null; next_scheduled_run_at: string | null;
}
interface RotationPolicyImpact {
  total_devices: number; included_roles: string[]; expired_accounts_count: number;
  expiring_soon_accounts_count: number; unconfigured_accounts_count: number; schedule_window: string;
}

const API_BASE = import.meta.env.VITE_API_BASE || '';
const DEFAULT_POLICY: RotationPolicy = {
  auto_rotate_enabled: false, interval_days: 90, notify_days: 14, schedule_hour: 2, schedule_minute: 0,
  included_roles: ['admin'], updated_by: '', updated_at: null, next_scheduled_run_at: null,
};
const SELECT_CLS = 'h-9 rounded-xl border border-slate-200 bg-white px-2.5 text-xs font-semibold text-slate-600 outline-none transition focus:border-cyan-400 focus:ring-2 focus:ring-cyan-400/10';
const isServer = (p: string) => /linux|ubuntu|centos|server|debian/.test((p || '').toLowerCase());
const authHeader = () => ({ Authorization: `Bearer ${localStorage.getItem('netops_token') || ''}` });

const SECRET_AUTO_HIDE_MS = 30_000;
const isAbortError = (e: unknown) => (e as { name?: string })?.name === 'AbortError';

const sleepWithSignal = (ms: number, signal: AbortSignal) => new Promise<boolean>((resolve) => {
  if (signal.aborted) { resolve(false); return; }
  const onAbort = () => { window.clearTimeout(timer); resolve(false); };
  const timer = window.setTimeout(() => { signal.removeEventListener('abort', onAbort); resolve(true); }, ms);
  signal.addEventListener('abort', onAbort, { once: true });
});

async function rotationApi(path: string, init: RequestInit = {}, fallbackErr = 'Request failed') {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: { ...authHeader(), ...(init.body ? { 'Content-Type': 'application/json' } : {}), ...(init.headers || {}) },
  });
  const payload = await res.json().catch(() => ({}));
  if (!res.ok || !payload.success) throw new Error(payload.detail || payload.message || fallbackErr);
  return payload;
}

const rotationStatus = (
  acc: { currentExpired?: boolean; currentDays?: number | null; currentLastRotated?: string | null },
  zh: boolean, notifyDays = 14,
) => {
  const days = typeof acc.currentDays === 'number' ? acc.currentDays : null;
  if (acc.currentExpired || (days !== null && days < 0)) return { label: zh ? '已过期' : 'Expired', className: 'border-rose-200 bg-rose-50 text-rose-700' };
  if (days !== null && days <= notifyDays) return { label: zh ? `剩余 ${days} 天` : `${days}d left`, className: 'border-amber-200 bg-amber-50 text-amber-700' };
  if (days !== null) return { label: zh ? '状态正常' : 'Healthy', className: 'border-emerald-200 bg-emerald-50 text-emerald-700' };
  return { label: acc.currentLastRotated ? (zh ? '未配置周期' : 'Cycle not set') : (zh ? '未曾轮换' : 'Never rotated'), className: 'border-slate-200 bg-slate-100 text-slate-600' };
};

const roleRotationStatus = (
  accs: Array<{ currentExpired?: boolean; currentDays?: number | null; currentLastRotated?: string | null }>,
  zh: boolean, notifyDays = 14,
) => rotationStatus({
  currentExpired: accs.some((a) => a.currentExpired || (typeof a.currentDays === 'number' && a.currentDays < 0)),
  currentDays: accs.reduce<number | null>((n, a) => typeof a.currentDays !== 'number' ? n : n === null ? a.currentDays : Math.min(n, a.currentDays), null),
  currentLastRotated: accs.some((a) => Boolean(a.currentLastRotated)) ? accs[0]?.currentLastRotated : null,
}, zh, notifyDays);

const isSharedCred = (acc: any) => {
  const priv = acc.roleKey === 'admin' || acc.roleKey === 'enable';
  const id = priv ? acc.admin_credential_id : acc.credential_id;
  const role = String((priv ? acc.admin_credential_account_role : acc.credential_account_role) || 'unbound').trim().toLowerCase();
  return Boolean(id && role !== 'unbound');
};
const credIdFor = (acc: any) => isSharedCred(acc) ? String((acc.roleKey === 'admin' || acc.roleKey === 'enable' ? acc.admin_credential_id : acc.credential_id) || '') : '';
const credNameFor = (acc: any) => String((acc.roleKey === 'admin' || acc.roleKey === 'enable' ? acc.admin_credential_name : acc.credential_name) || '');

const ModalShell: React.FC<{
  z?: string; ariaLabel?: string; onBackdrop?: () => void; boxClass?: string; children: React.ReactNode;
}> = ({ z = 'z-[130]', ariaLabel, onBackdrop, boxClass = 'max-w-md rounded-3xl border-amber-200 p-5 sm:p-6', children }) => (
  <div className={`fixed inset-0 ${z} flex items-center justify-center px-3 pt-[calc(0.75rem+var(--safe-top))] pb-[calc(0.75rem+var(--safe-bottom))] sm:p-4`} role="presentation">
    <div className="absolute inset-0 bg-black/45 backdrop-blur-sm" onClick={onBackdrop} />
    <section role="dialog" aria-modal="true" aria-label={ariaLabel} className={`relative max-h-[92dvh] w-full overflow-y-auto border bg-white shadow-2xl ${boxClass}`}>{children}</section>
  </div>
);

const NoticeBar: React.FC<{ tone: 'rose' | 'emerald'; role: 'alert' | 'status'; children: React.ReactNode }> = ({ tone, role, children }) => (
  <div className={`flex items-start gap-3 rounded-2xl border px-4 py-3 text-xs leading-5 shadow-sm ${tone === 'rose' ? 'border-rose-200 bg-rose-50 text-rose-700' : 'border-emerald-200 bg-emerald-50 text-emerald-700'}`} role={role}>
    {tone === 'rose' ? <ShieldAlert size={15} className="mt-0.5 shrink-0" /> : <Check size={15} className="mt-0.5 shrink-0" />}
    {children}
  </div>
);

export default function PasswordRotationPanel({ language, currentUser }: PasswordRotationPanelProps) {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const isAdmin = String(currentUser?.role || '').trim().toLowerCase() === 'administrator';
  const [devices, setDevices] = useState<RotationDevice[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [statusFilter, setStatusFilter] = useState<StatusFilter>('all');
  const [targetFilter, setTargetFilter] = useState<TargetFilter>('all');
  const [roleFilter, setRoleFilter] = useState<RoleFilter>('all');
  const [expandedId, setExpandedId] = useState<string | null>(null);
  const [deviceDrawerGroup, setDeviceDrawerGroup] = useState<RotationCredentialGroup | null>(null);
  const [deviceSearchDraft, setDeviceSearchDraft] = useState('');
  const [deviceSearch, setDeviceSearch] = useState('');
  const [devicePlatform, setDevicePlatform] = useState('');
  const [devicePage, setDevicePage] = useState(1);
  const [devicePageSize, setDevicePageSize] = useState(10);
  const [devicePageData, setDevicePageData] = useState<RotationDevicePage | null>(null);
  const [deviceListLoading, setDeviceListLoading] = useState(false);
  const [deviceListError, setDeviceListError] = useState('');
  const [deviceRequestVersion, setDeviceRequestVersion] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [revealedSecret, setRevealedSecret] = useState<{ id: string; type: 'password' | 'enable_password'; secret: string } | null>(null);
  const [secretLoading, setSecretLoading] = useState<string | null>(null);
  const [secretCopied, setSecretCopied] = useState(false);
  const [localRevealedSecret, setLocalRevealedSecret] = useState<{ deviceId: string; role: RoleKey; secret: string } | null>(null);
  const [localSecretLoading, setLocalSecretLoading] = useState<string | null>(null);
  const [localSecretCopied, setLocalSecretCopied] = useState(false);
  const [editingCredential, setEditingCredential] = useState<{ id: string; type: 'password' | 'enable_password'; label: string; username: string; deviceName: string } | null>(null);
  const [credentialForm, setCredentialForm] = useState({ oldSecret: '', newSecret: '' });
  const [credentialSaving, setCredentialSaving] = useState(false);
  const [credentialError, setCredentialError] = useState('');
  const [notice, setNotice] = useState('');
  const [pendingRotation, setPendingRotation] = useState<any | null>(null);
  const [rotatingPassword, setRotatingPassword] = useState(false);
  const [bulkRole, setBulkRole] = useState<RoleKey>('admin');
  const [showBulkConfirm, setShowBulkConfirm] = useState(false);
  const [bulkProgress, setBulkProgress] = useState<any | null>(null);
  const [policy, setPolicy] = useState<RotationPolicy>(DEFAULT_POLICY);
  const [policySaving, setPolicySaving] = useState(false);
  const [showEnableAutoConfirm, setShowEnableAutoConfirm] = useState(false);
  const [policyImpact, setPolicyImpact] = useState<RotationPolicyImpact | null>(null);
  const [showPolicyEditor, setShowPolicyEditor] = useState(false);
  const [policyDraft, setPolicyDraft] = useState<{ interval_days: number; notify_days: number; included_roles: RoleKey[] }>({ interval_days: 90, notify_days: 14, included_roles: ['admin'] });
  const zhRef = useRef(zh);
  zhRef.current = zh;
  const mountedRef = useRef(true);
  const statusSeqRef = useRef(0);
  const statusAbortRef = useRef<AbortController | null>(null);
  const secretSeqRef = useRef(0);
  const secretAbortRef = useRef<AbortController | null>(null);
  const localSecretSeqRef = useRef(0);
  const localSecretAbortRef = useRef<AbortController | null>(null);
  const bulkAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      statusSeqRef.current += 1;
      statusAbortRef.current?.abort();
      secretSeqRef.current += 1;
      secretAbortRef.current?.abort();
      localSecretSeqRef.current += 1;
      localSecretAbortRef.current?.abort();
      bulkAbortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!revealedSecret) return undefined;
    const timer = window.setTimeout(() => { setRevealedSecret(null); setSecretCopied(false); }, SECRET_AUTO_HIDE_MS);
    return () => window.clearTimeout(timer);
  }, [revealedSecret]);

  useEffect(() => {
    if (!localRevealedSecret) return undefined;
    const timer = window.setTimeout(() => { setLocalRevealedSecret(null); setLocalSecretCopied(false); }, SECRET_AUTO_HIDE_MS);
    return () => window.clearTimeout(timer);
  }, [localRevealedSecret]);

  useEscapeClose(showBulkConfirm, () => setShowBulkConfirm(false));
  useEscapeClose(Boolean(pendingRotation) && !rotatingPassword, () => setPendingRotation(null));
  useEscapeClose(Boolean(editingCredential) && !credentialSaving, () => setEditingCredential(null));
  useEscapeClose(Boolean(deviceDrawerGroup), () => setDeviceDrawerGroup(null));
  useEscapeClose(showEnableAutoConfirm && !policySaving, () => setShowEnableAutoConfirm(false));
  useEscapeClose(showPolicyEditor && !policySaving, () => setShowPolicyEditor(false));

  const fetchStatus = useCallback(async () => {
    const seq = ++statusSeqRef.current;
    statusAbortRef.current?.abort();
    const controller = new AbortController();
    statusAbortRef.current = controller;
    setLoading(true); setError(null);
    try {
      const headers = authHeader();
      const [resp, policyResp] = await Promise.all([
        fetch(`${API_BASE}/api/devices/rotation/status`, { headers, signal: controller.signal }),
        fetch(`${API_BASE}/api/devices/rotation/policy`, { headers, signal: controller.signal }).catch(() => null),
      ]);
      const data = await resp.json().catch(() => ({}));
      if (seq !== statusSeqRef.current || controller.signal.aborted) return;
      if (!resp.ok || !data?.success) {
        throw new Error(data?.detail || data?.message || (zhRef.current ? '凭据轮换状态加载失败' : 'Failed to load rotation status'));
      }
      setDevices(Array.isArray(data.data) ? data.data : []);
      if (policyResp?.ok) {
        const pp = await policyResp.json().catch(() => null);
        if (seq === statusSeqRef.current && !controller.signal.aborted && pp?.success && pp?.data) {
          setPolicy({ ...DEFAULT_POLICY, ...pp.data });
        }
      }
    } catch (e: unknown) {
      if (seq === statusSeqRef.current && !controller.signal.aborted && !isAbortError(e)) {
        setError(e instanceof Error ? e.message : String(e));
      }
    } finally {
      if (seq === statusSeqRef.current && !controller.signal.aborted) setLoading(false);
    }
  }, []);

  useEffect(() => { fetchStatus(); }, [fetchStatus]);
  useEffect(() => { setPage(1); }, [roleFilter, search, statusFilter, targetFilter]);

  const activeDeviceCredId = deviceDrawerGroup?.isCredential ? deviceDrawerGroup.credentialId : '';
  useEffect(() => {
    if (!activeDeviceCredId) { setDevicePageData(null); setDeviceListLoading(false); return; }
    const controller = new AbortController();
    const params = new URLSearchParams({ page: String(devicePage), page_size: String(devicePageSize) });
    if (deviceSearch) params.set('keyword', deviceSearch);
    if (devicePlatform) params.set('platform', devicePlatform);
    setDeviceListLoading(true); setDeviceListError(''); setDevicePageData(null);
    fetch(`${API_BASE}/api/devices/rotation/credentials/${encodeURIComponent(activeDeviceCredId)}/devices?${params}`, { headers: authHeader(), signal: controller.signal })
      .then(async (res) => {
        const p = await res.json().catch(() => ({}));
        if (!res.ok || !p.success || !Array.isArray(p.data?.items)) throw new Error(p.detail || p.message || (zh ? '关联设备加载失败' : 'Failed to load linked devices'));
        return p.data as RotationDevicePage;
      })
      .then(setDevicePageData)
      .catch((e: unknown) => { if (!controller.signal.aborted) setDeviceListError(e instanceof Error ? e.message : String(e)); })
      .finally(() => { if (!controller.signal.aborted) setDeviceListLoading(false); });
    return () => controller.abort();
  }, [activeDeviceCredId, devicePage, devicePageSize, devicePlatform, deviceRequestVersion, deviceSearch, zh]);

  const revealSecret = async (acc: any, type: 'password' | 'enable_password', local: boolean) => {
    if (!isAdmin) return;
    setCredentialError('');
    if (local) {
      if (!acc?.id) return;
      const role = acc.roleKey as RoleKey, key = `${acc.id}:${role}`;
      if (localRevealedSecret?.deviceId === acc.id && localRevealedSecret.role === role) { setLocalRevealedSecret(null); setLocalSecretCopied(false); return; }
      const seq = ++localSecretSeqRef.current;
      localSecretAbortRef.current?.abort();
      const controller = new AbortController();
      localSecretAbortRef.current = controller;
      setLocalSecretLoading(key); setLocalSecretCopied(false);
      try {
        const p = await rotationApi(`/api/devices/${encodeURIComponent(acc.id)}/reveal-password?role=${encodeURIComponent(role)}`, { signal: controller.signal }, zh ? '设备本地密码读取失败' : 'Unable to read device-local password');
        if (seq !== localSecretSeqRef.current || controller.signal.aborted) return;
        setLocalRevealedSecret({ deviceId: acc.id, role, secret: String(p.data?.password || '') });
      } catch (e: any) {
        if (seq === localSecretSeqRef.current && !controller.signal.aborted && !isAbortError(e)) setCredentialError(e.message || String(e));
      } finally {
        if (seq === localSecretSeqRef.current && !controller.signal.aborted) setLocalSecretLoading(null);
      }
    } else {
      const id = credIdFor(acc);
      if (!id) return;
      if (revealedSecret?.id === id && revealedSecret.type === type) { setRevealedSecret(null); setSecretCopied(false); return; }
      const key = `${id}:${type}`;
      const seq = ++secretSeqRef.current;
      secretAbortRef.current?.abort();
      const controller = new AbortController();
      secretAbortRef.current = controller;
      setSecretLoading(key); setSecretCopied(false);
      try {
        const p = await rotationApi(`/api/credentials/${encodeURIComponent(id)}/secret?type=${encodeURIComponent(type)}`, { signal: controller.signal }, zh ? '凭据密码读取失败' : 'Unable to read credential secret');
        if (seq !== secretSeqRef.current || controller.signal.aborted) return;
        setRevealedSecret({ id, type, secret: String(p.data?.secret || '') });
      } catch (e: any) {
        if (seq === secretSeqRef.current && !controller.signal.aborted && !isAbortError(e)) setCredentialError(e.message || String(e));
      } finally {
        if (seq === secretSeqRef.current && !controller.signal.aborted) setSecretLoading(null);
      }
    }
  };

  const copySecret = async (local: boolean) => {
    const src = local ? localRevealedSecret : revealedSecret;
    if (!src?.secret) return;
    const url = local
      ? `/api/devices/${encodeURIComponent(localRevealedSecret!.deviceId)}/reveal-password/copy?role=${encodeURIComponent(localRevealedSecret!.role)}`
      : `/api/credentials/${encodeURIComponent(revealedSecret!.id)}/secret/copy?type=${encodeURIComponent(revealedSecret!.type)}`;
    const setCopied = local ? setLocalSecretCopied : setSecretCopied;
    try {
      await rotationApi(url, { method: 'POST' }, zh ? '复制审计失败' : 'Copy audit failed');
      await navigator.clipboard.writeText(src.secret);
      setCopied(true); window.setTimeout(() => setCopied(false), 2000);
    } catch (e: any) { setCredentialError(e.message || String(e)); }
  };

  const openDeviceDrawer = (group: RotationCredentialGroup) => {
    setDeviceDrawerGroup(group); setDeviceSearchDraft(''); setDeviceSearch(''); setDevicePlatform('');
    setDevicePage(1); setDevicePageSize(10); setDevicePageData(null); setDeviceListError('');
  };
  const openCredentialEditor = (acc: any, type: 'password' | 'enable_password') => {
    const id = credIdFor(acc);
    if (!isAdmin || !id) return;
    setCredentialError(''); setNotice(''); setCredentialForm({ oldSecret: '', newSecret: '' });
    setEditingCredential({
      id, type, username: String(acc.currentUsername || '-'), deviceName: String(acc.hostname || acc.ip_address || acc.id || ''),
      label: type === 'enable_password' ? (zh ? 'Enable 密码' : 'Enable password') : acc.roleKey === 'admin' ? (zh ? '特权账号密码' : 'Privileged password') : (zh ? '普通账号密码' : 'Normal account password'),
    });
  };

  const submitCredentialUpdate = async () => {
    if (!editingCredential || credentialSaving) return;
    if (!credentialForm.oldSecret || !credentialForm.newSecret) { setCredentialError(zh ? '请输入旧密码和新密码。' : 'Enter both the current and new passwords.'); return; }
    setCredentialSaving(true); setCredentialError('');
    try {
      const body = editingCredential.type === 'enable_password'
        ? { old_enable_password: credentialForm.oldSecret, enable_password: credentialForm.newSecret }
        : { old_password: credentialForm.oldSecret, password: credentialForm.newSecret };
      const p = await rotationApi(`/api/credentials/${encodeURIComponent(editingCredential.id)}`, { method: 'PUT', body: JSON.stringify(body) }, zh ? '凭据密码更新失败' : 'Credential password update failed');
      setEditingCredential(null); setCredentialForm({ oldSecret: '', newSecret: '' });
      setNotice(p.job_id ? (zh ? `凭据密码更新任务已提交，将同步 ${p.device_count || 0} 台关联设备。` : `Credential password update queued for ${p.device_count || 0} bound devices.`) : (zh ? '凭据中心密码已更新。' : 'Credential center password updated.'));
      await fetchStatus();
    } catch (e: any) {
      const raw = String(e.message || e);
      setCredentialError(raw.includes('old_password is incorrect') ? (zh ? '当前密码不正确，请确认输入的是凭据中心中保存的旧密码。' : 'The current password is incorrect.')
        : raw.includes('old_enable_password is incorrect') ? (zh ? '当前 Enable 密码不正确，请确认输入的是凭据中心中保存的旧 Enable 密码。' : 'The current Enable password is incorrect.') : raw);
    } finally { setCredentialSaving(false); }
  };

  const rotateDevicePassword = async () => {
    if (!pendingRotation || rotatingPassword) return;
    setRotatingPassword(true); setCredentialError(''); setNotice('');
    try {
      await rotationApi(`/api/devices/${encodeURIComponent(pendingRotation.id)}/rotate-password?role=${encodeURIComponent(pendingRotation.roleKey)}`, { method: 'POST' }, zh ? '设备密码轮换失败' : 'Device password rotation failed');
      setNotice(zh ? `${pendingRotation.hostname || pendingRotation.ip_address} 的${pendingRotation.roleLabel}已完成轮换并验证。` : `${pendingRotation.roleLabel} password rotated and verified for ${pendingRotation.hostname || pendingRotation.ip_address}.`);
      setPendingRotation(null); await fetchStatus();
    } catch (e: any) { setCredentialError(e.message || String(e)); }
    finally { setRotatingPassword(false); }
  };

  const startBulkRotation = async () => {
    if (bulkProgress?.status === 'running' || bulkProgress?.status === 'starting') return;
    bulkAbortRef.current?.abort();
    const controller = new AbortController();
    bulkAbortRef.current = controller;
    setShowBulkConfirm(false); setCredentialError(''); setNotice('');
    try {
      const p = await rotationApi(`/api/devices/rotation/rotate-all?role=${encodeURIComponent(bulkRole)}`, { method: 'POST', signal: controller.signal }, zh ? '批量轮换启动失败' : 'Failed to start bulk rotation');
      if (controller.signal.aborted || !mountedRef.current) return;
      const runId = String(p.data?.run_id || '');
      if (!runId) throw new Error(zh ? '批量轮换启动失败' : 'Failed to start bulk rotation');
      setBulkProgress({ status: 'starting', run_id: runId, total: 0, done: 0, rotated: 0, failed: 0 });
      for (let i = 0; i < 200; i += 1) {
        const keptGoing = await sleepWithSignal(1500, controller.signal);
        if (!keptGoing || !mountedRef.current) return;
        const res = await fetch(`${API_BASE}/api/devices/rotation/rotate-all/${encodeURIComponent(runId)}/progress`, { headers: authHeader(), signal: controller.signal });
        const pp = await res.json().catch(() => ({}));
        if (controller.signal.aborted || !mountedRef.current) return;
        if (!res.ok || !pp.success) continue;
        const prog = pp.data || {};
        setBulkProgress(prog);
        if (prog.status === 'completed') {
          setNotice(zh ? `批量轮换完成：成功 ${prog.rotated || 0}，失败 ${prog.failed || 0}。` : `Bulk rotation completed: ${prog.rotated || 0} succeeded, ${prog.failed || 0} failed.`);
          await fetchStatus(); return;
        }
      }
      throw new Error(zh ? '批量轮换仍在后台执行，请稍后刷新状态。' : 'Bulk rotation is still running; refresh status later.');
    } catch (e: any) {
      if (!controller.signal.aborted && mountedRef.current && !isAbortError(e)) setCredentialError(e.message || String(e));
    }
  };

  const openEnableAutoDialog = async () => {
    if (!isAdmin || policySaving) return;
    setCredentialError(''); setPolicyImpact(null); setShowEnableAutoConfirm(true);
    try {
      const p = await rotationApi('/api/devices/rotation/policy/impact');
      if (p.data) setPolicyImpact(p.data);
    } catch { /* Advisory preview */ }
  };
  const updatePolicy = async (body: Record<string, unknown>, okMsg: string, onDone: () => void, errFallback: string) => {
    if (!isAdmin || policySaving) return;
    setPolicySaving(true); setCredentialError(''); setNotice('');
    try {
      const p = await rotationApi('/api/devices/rotation/policy', { method: 'PUT', body: JSON.stringify(body) }, errFallback);
      setPolicy({ ...DEFAULT_POLICY, ...p.data }); onDone(); setNotice(okMsg);
    } catch (e: any) { setCredentialError(e.message || String(e)); }
    finally { setPolicySaving(false); }
  };
  const savePolicyDraft = (e: React.FormEvent) => {
    e.preventDefault();
    if (!policyDraft.included_roles.length) { setCredentialError(zh ? '请至少选择一种纳入轮换的账号角色。' : 'Select at least one account role.'); return; }
    void updatePolicy({ interval_days: Number(policyDraft.interval_days), notify_days: Number(policyDraft.notify_days), included_roles: policyDraft.included_roles },
      zh ? '凭据轮换周期与账号范围策略已保存并生效。' : 'Rotation interval and role scope policy saved.', () => setShowPolicyEditor(false), zh ? '保存轮换策略失败' : 'Failed to save rotation policy');
  };
  const toggleAutoRotation = (next: boolean) => void updatePolicy(
    { auto_rotate_enabled: next },
    next ? (zh ? '已开启定时自动轮换；系统将在每日调度窗口自动处理到期账号。' : 'Automatic password rotation enabled for the daily schedule window.') : (zh ? '已关闭定时自动轮换；到期提醒与手动轮换保持有效。' : 'Automatic password rotation disabled; expiry reminders and manual rotation remain active.'),
    () => setShowEnableAutoConfirm(false), zh ? '更新自动轮换策略失败' : 'Failed to update rotation policy',
  );

  const stats = useMemo(() => {
    let total = 0, expired = 0, healthy = 0, expiring = 0, unconfigured = 0;
    devices.forEach((d) => (['normal', 'admin', 'enable'] as const).forEach((r) => {
      const days = (d as any)[`${r}_password_days_remaining`], isExp = (d as any)[`${r}_password_expired`];
      if (days !== null || r === 'admin') {
        total++;
        if (days === null && !(d as any)[`${r}_password_last_rotated`]) unconfigured++;
        else if (isExp) expired++;
        else if (days !== null && days <= policy.notify_days) expiring++;
        else healthy++;
      }
    }));
    return { total, healthy, expiring, expired, unconfigured };
  }, [devices, policy.notify_days]);

  const accountList = useMemo(() => {
    const roles: Array<{ key: RoleKey; label: string }> = [
      { key: 'normal', label: zh ? '普通账号' : 'Normal' }, { key: 'admin', label: zh ? '特权账号' : 'Privileged' }, { key: 'enable', label: zh ? '提权密码' : 'Enable' },
    ];
    let list: any[] = [];
    devices.forEach((dev) => roles.forEach((role) => {
      const u = (dev as any)[`${role.key}_username`], days = (dev as any)[`${role.key}_password_days_remaining`];
      if (role.key === 'admin' || (isServer(dev.platform || '') && role.key === 'normal') || u || days !== null) {
        list.push({
          ...dev, roleKey: role.key, roleLabel: role.label,
          currentUsername: u || dev.username || (role.key === 'admin' ? 'admin' : ''),
          currentDays: days, currentExpired: (dev as any)[`${role.key}_password_expired`],
          currentLastRotated: (dev as any)[`${role.key}_password_last_rotated`], currentExpiresAt: (dev as any)[`${role.key}_password_expires_at`],
        });
      }
    }));
    if (search.trim()) { const q = search.toLowerCase(); list = list.filter((a) => [a.hostname, a.ip_address, a.currentUsername].some((v) => (v || '').toLowerCase().includes(q))); }
    if (statusFilter !== 'all') list = list.filter((a) => statusFilter === 'expired' ? a.currentExpired : statusFilter === 'expiring' ? a.currentDays !== null && a.currentDays <= policy.notify_days && a.currentDays >= 0 : statusFilter === 'healthy' ? !a.currentExpired && a.currentDays !== null && a.currentDays > policy.notify_days : a.currentDays === null && !a.currentLastRotated);
    if (roleFilter !== 'all') list = list.filter((a) => a.roleKey === roleFilter);
    if (targetFilter !== 'all') list = list.filter((a) => targetFilter === 'credential' ? isSharedCred(a) : !isSharedCred(a));
    return list;
  }, [devices, policy.notify_days, roleFilter, search, statusFilter, targetFilter, zh]);

  const rotationGroups = useMemo(() => {
    const groups = new Map<string, RotationCredentialGroup>();
    accountList.forEach((acc) => {
      const cid = credIdFor(acc), key = cid ? `credential:${cid}` : `device:${acc.id}`;
      let g = groups.get(key);
      if (!g) { g = { key, credentialId: cid, credentialName: credNameFor(acc), username: String(acc.currentUsername || ''), isCredential: Boolean(cid), accounts: [], devices: [] }; groups.set(key, g); }
      g.accounts.push(acc);
      if (!g.credentialName) g.credentialName = credNameFor(acc);
      if (!g.username) g.username = String(acc.currentUsername || '');
      if (!g.devices.some((d) => d.id === acc.id)) g.devices.push({ id: acc.id, hostname: acc.hostname, ip_address: acc.ip_address, platform: acc.platform });
    });
    return Array.from(groups.values());
  }, [accountList]);

  const devicePlatformOptions = useMemo(() => Array.from(new Set((deviceDrawerGroup?.devices || []).map((d) => String(d.platform || '').trim()).filter(Boolean))).sort((a, b) => a.localeCompare(b)), [deviceDrawerGroup]);
  const localDeviceMatches = useMemo(() => {
    if (!deviceDrawerGroup || deviceDrawerGroup.isCredential) return [];
    const kw = deviceSearch.trim().toLowerCase(), pf = devicePlatform.toLowerCase();
    return deviceDrawerGroup.devices.filter((d) => (!kw || [d.hostname, d.ip_address].some((v) => (v || '').toLowerCase().includes(kw))) && (!pf || String(d.platform || '').toLowerCase() === pf));
  }, [deviceDrawerGroup, devicePlatform, deviceSearch]);
  const drawerDeviceRows = deviceDrawerGroup?.isCredential ? devicePageData?.items || [] : localDeviceMatches.slice((devicePage - 1) * devicePageSize, devicePage * devicePageSize);
  const drawerDeviceTotal = deviceDrawerGroup?.isCredential ? devicePageData?.total || 0 : localDeviceMatches.length;
  const getRotationExportData = useCallback(() => buildPasswordRotationExportData(rotationGroups, zh), [rotationGroups, zh]);

  const statCards = [
    { key: 'total', value: stats.total, label: zh ? '凭据总数' : 'Total', sub: zh ? '已纳管' : 'MANAGED', Icon: KeyRound, filter: 'all' as StatusFilter, tone: 'neutral' },
    { key: 'healthy', value: stats.healthy, label: zh ? '状态正常' : 'Healthy', sub: zh ? '安全' : 'SECURE', Icon: ShieldCheck, filter: 'healthy' as StatusFilter, tone: 'healthy' },
    { key: 'expiring', value: stats.expiring, label: zh ? '即将过期' : 'Expiring', sub: `≤${policy.notify_days}D`, Icon: ShieldAlert, filter: 'expiring' as StatusFilter, tone: 'expiring' },
    { key: 'expired', value: stats.expired, label: zh ? '已过期' : 'Expired', sub: zh ? '紧急' : 'URGENT', Icon: ShieldX, filter: 'expired' as StatusFilter, tone: 'expired' },
    { key: 'unconfigured', value: stats.unconfigured, label: zh ? '未配置周期' : 'Unconfigured', sub: zh ? '待完善' : 'SETUP', Icon: Shield, filter: 'unconfigured' as StatusFilter, tone: 'neutral' },
  ];
  const hasActiveFilters = Boolean(search || statusFilter !== 'all' || targetFilter !== 'all' || roleFilter !== 'all');
  const accountRoleColumns: Array<{ key: RoleKey; label: string }> = [
    { key: 'normal', label: zh ? '普通账号' : 'Normal' }, { key: 'admin', label: zh ? '特权账号' : 'Privileged' }, { key: 'enable', label: zh ? '提权账号' : 'Enable' },
  ];
  const visibleRoleColumns = roleFilter === 'all' ? accountRoleColumns : accountRoleColumns.filter((r) => r.key === roleFilter);
  const roleName = (k: RoleKey) => k === 'normal' ? (zh ? '普通账号' : 'Normal') : k === 'admin' ? (zh ? '特权账号' : 'Admin') : 'Enable';

  return (
    <div className="flex h-full min-h-0 flex-col overflow-hidden bg-slate-50/70">
      <div className="min-h-0 flex-1 space-y-3 overflow-auto px-3 py-3 pb-[calc(1rem+var(--safe-bottom))] sm:px-6 sm:py-4 lg:px-7">
        {/* Top Control & Policy Bar */}
        <div
          className="flex flex-col gap-3 rounded-xl border border-slate-200/90 bg-white px-4 py-3 shadow-xs xl:flex-row xl:items-center xl:justify-between"
          role="region"
          aria-label={zh ? '自动轮换生效策略' : 'Effective rotation policy'}
        >
          <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-xs">
            <span
              className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-[11px] font-semibold ${
                policy.auto_rotate_enabled
                  ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                  : 'border-amber-200 bg-amber-50 text-amber-800'
              }`}
            >
              <span className={`h-1.5 w-1.5 rounded-full ${policy.auto_rotate_enabled ? 'bg-emerald-500' : 'bg-amber-500'}`} />
              {policy.auto_rotate_enabled
                ? (zh ? '定时自动更新：已开启' : 'Auto Rotation: ON')
                : (zh ? '定时自动更新：已关闭（到期后需手动轮换）' : 'Auto Rotation: OFF (manual rotation required)')}
            </span>
            <div className="flex flex-wrap items-center gap-x-3.5 gap-y-1 text-slate-600">
              <span>
                <span className="text-slate-400">{zh ? '周期 ' : 'Interval '}</span>
                <strong className="font-semibold text-slate-800">{zh ? `${policy.interval_days} 天` : `${policy.interval_days}d`}</strong>
              </span>
              <span className="hidden h-3 w-px bg-slate-200 sm:inline-block" />
              <span>
                <span className="text-slate-400">{zh ? '提前提醒 ' : 'Notify '}</span>
                <strong className="font-semibold text-slate-800">{zh ? `${policy.notify_days} 天` : `${policy.notify_days}d`}</strong>
              </span>
              <span className="hidden h-3 w-px bg-slate-200 sm:inline-block" />
              <span>
                <span className="text-slate-400">{zh ? '纳入 ' : 'Roles '}</span>
                <strong className="font-semibold text-slate-800">
                  {policy.included_roles.map((r) => roleName(r)).join(' / ')}
                </strong>
              </span>
              {policy.auto_rotate_enabled && (
                <>
                  <span className="hidden h-3 w-px bg-slate-200 sm:inline-block" />
                  <span className="text-slate-500">
                    {zh ? `每日 ${String(policy.schedule_hour).padStart(2, '0')}:${String(policy.schedule_minute).padStart(2, '0')} UTC` : `Daily ${String(policy.schedule_hour).padStart(2, '0')}:${String(policy.schedule_minute).padStart(2, '0')} UTC`}
                  </span>
                </>
              )}
            </div>
          </div>
          {isAdmin && (
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={policySaving}
                onClick={() => {
                  setPolicyDraft({ interval_days: policy.interval_days, notify_days: policy.notify_days, included_roles: [...policy.included_roles] });
                  setCredentialError('');
                  setShowPolicyEditor(true);
                }}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-700 transition hover:border-slate-300 hover:bg-slate-50 disabled:opacity-50"
              >
                <SlidersHorizontal size={12} className="text-slate-400" />
                {zh ? '策略配置' : 'Configure Policy'}
              </button>
              <button
                type="button"
                disabled={policySaving}
                onClick={() => (policy.auto_rotate_enabled ? toggleAutoRotation(false) : void openEnableAutoDialog())}
                className={`inline-flex h-8 items-center gap-1.5 rounded-lg border px-2.5 text-xs font-semibold transition disabled:opacity-50 ${
                  policy.auto_rotate_enabled
                    ? 'border-rose-200 bg-rose-50 text-rose-700 hover:bg-rose-100'
                    : 'border-emerald-200 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                }`}
              >
                {policy.auto_rotate_enabled ? (zh ? '关闭自动更新' : 'Disable Auto Rotation') : (zh ? '开启自动更新' : 'Enable Auto Rotation')}
              </button>
              <span className="hidden h-4 w-px bg-slate-200 sm:inline-block" />
              <div className="inline-flex items-center overflow-hidden rounded-lg border border-slate-200 bg-white shadow-xs">
                <select
                  value={bulkRole}
                  onChange={(e) => setBulkRole(e.target.value as RoleKey)}
                  className="h-8 border-r border-slate-200 bg-slate-50/70 px-2.5 text-xs font-medium text-slate-700 outline-none focus:bg-white"
                  aria-label={zh ? '批量轮换账号类型' : 'Bulk rotation account type'}
                >
                  <option value="normal">{zh ? '普通账号' : 'Normal'}</option>
                  <option value="admin">{zh ? '特权账号' : 'Privileged'}</option>
                  <option value="enable">Enable</option>
                </select>
                <button
                  type="button"
                  onClick={() => setShowBulkConfirm(true)}
                  disabled={bulkProgress?.status === 'running' || bulkProgress?.status === 'starting'}
                  className="inline-flex h-8 items-center gap-1.5 bg-[#0052D9] px-3 text-xs font-semibold text-white transition hover:bg-[#003CAB] disabled:cursor-wait disabled:opacity-50"
                >
                  <RefreshCw size={12} className={bulkProgress?.status === 'running' ? 'animate-spin' : ''} />
                  {zh ? '批量轮换' : 'Bulk Rotate'}
                </button>
              </div>
            </div>
          )}
        </div>

        {error && <NoticeBar tone="rose" role="alert"><div><p className="font-bold">{zh ? '状态加载失败' : 'Unable to load rotation status'}</p><p className="mt-0.5 text-rose-700/80">{error}</p></div></NoticeBar>}
        {notice && <NoticeBar tone="emerald" role="status"><span className="font-medium">{notice}</span></NoticeBar>}
        {bulkProgress && ['starting', 'running'].includes(bulkProgress.status) && (
          <div className="rounded-xl border border-blue-200 bg-blue-50/80 px-4 py-3 text-xs text-blue-900 shadow-xs">
            <div className="flex flex-wrap items-center justify-between gap-2 font-semibold">
              <span>{zh ? '批量轮换进度' : 'Bulk rotation progress'}</span>
              <span className="tabular-nums">{bulkProgress.done || 0}/{bulkProgress.total || 0} · {zh ? '成功' : 'Succeeded'} {bulkProgress.rotated || 0} · {zh ? '失败' : 'Failed'} {bulkProgress.failed || 0}</span>
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-blue-100"><div className="h-full rounded-full bg-[#0052D9] transition-all" style={{ width: `${Math.min(100, bulkProgress.total ? ((bulkProgress.done || 0) / bulkProgress.total) * 100 : 0)}%` }} /></div>
          </div>
        )}

        {/* KPI Status Cards */}
        <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 xl:grid-cols-5">
          {statCards.map((c) => {
            const active = statusFilter === c.filter;
            const palette: Record<string, { border: string; accent: string; icon: string; num: string }> = {
              total: { border: 'border-slate-200/90 bg-white', accent: 'bg-[#0052D9]', icon: 'bg-blue-50 text-[#0052D9]', num: 'text-slate-900' },
              healthy: { border: 'border-slate-200/90 bg-white', accent: 'bg-emerald-500', icon: 'bg-emerald-50 text-emerald-600', num: c.value > 0 ? 'text-emerald-700' : 'text-slate-800' },
              expiring: { border: c.value > 0 ? 'border-amber-200 bg-amber-50/40' : 'border-slate-200/90 bg-white', accent: 'bg-amber-500', icon: 'bg-amber-50 text-amber-600', num: c.value > 0 ? 'text-amber-700' : 'text-slate-800' },
              expired: { border: c.value > 0 ? 'border-rose-200 bg-rose-50/40' : 'border-slate-200/90 bg-white', accent: 'bg-rose-500', icon: 'bg-rose-50 text-rose-600', num: c.value > 0 ? 'text-rose-700' : 'text-slate-800' },
              unconfigured: { border: 'border-slate-200/90 bg-white', accent: 'bg-slate-400', icon: 'bg-slate-100 text-slate-600', num: 'text-slate-800' },
            };
            const p = palette[c.key] || palette.unconfigured;
            return (
              <motion.button
                key={c.key}
                whileHover={{ y: -1 }}
                whileTap={{ scale: 0.995 }}
                onClick={() => setStatusFilter(active && c.filter !== 'all' ? 'all' : c.filter)}
                aria-pressed={active}
                aria-label={`${c.label}: ${c.value} · ${c.sub}`}
                className={`relative flex min-h-[66px] items-center justify-between gap-2 overflow-hidden rounded-xl border px-4 py-2.5 text-left shadow-xs transition hover:shadow-sm ${p.border} ${
                  active ? 'border-[#0052D9] ring-2 ring-[#0052D9]/15' : ''
                }`}
              >
                <span className={`absolute inset-y-0 left-0 w-1 ${active ? 'bg-[#0052D9]' : p.accent} opacity-75`} />
                <div className="min-w-0 pl-1">
                  <p className="truncate text-[11px] font-medium text-slate-500">{c.label}</p>
                  <p className={`mt-1 text-xl font-bold leading-none tabular-nums ${p.num}`}>{c.value}</p>
                </div>
                <span className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${p.icon}`} title={c.sub}>
                  <c.Icon size={16} />
                </span>
              </motion.button>
            );
          })}
        </div>

        {/* Unified Toolbar + Table Card */}
        <div className="overflow-hidden rounded-xl border border-slate-200/90 bg-white shadow-xs">
          <div className="flex flex-col gap-2.5 border-b border-slate-100 bg-white px-4 py-3 lg:flex-row lg:items-center lg:justify-between">
            <div className="flex min-w-0 flex-1 flex-wrap items-center gap-2">
              <div className="relative w-full min-w-0 sm:w-56">
                <Search size={14} className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-slate-400" />
                <input
                  type="search"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  placeholder={zh ? '搜索凭据、设备或用户名...' : 'Search credential, device, or user...'}
                  className="h-8 w-full rounded-lg border border-slate-200 bg-slate-50/70 pr-3 pl-8 text-xs text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-[#0052D9] focus:bg-white focus:ring-2 focus:ring-[#0052D9]/15"
                />
              </div>
              <select value={targetFilter} onChange={(e) => setTargetFilter(e.target.value as TargetFilter)} className="h-8 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 outline-none transition focus:border-[#0052D9]">
                <option value="all">{zh ? '全部目标' : 'All targets'}</option>
                <option value="credential">{zh ? '共享凭据' : 'Shared credentials'}</option>
                <option value="unbound">{zh ? '设备本地' : 'Device local'}</option>
              </select>
              <select value={roleFilter} onChange={(e) => setRoleFilter(e.target.value as RoleFilter)} className="h-8 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 outline-none transition focus:border-[#0052D9]">
                <option value="all">{zh ? '全部账号类型' : 'All account types'}</option>
                <option value="normal">{zh ? '普通账号' : 'Normal'}</option>
                <option value="admin">{zh ? '特权账号' : 'Privileged'}</option>
                <option value="enable">{zh ? 'Enable 凭据' : 'Enable'}</option>
              </select>
              {hasActiveFilters && (
                <button
                  type="button"
                  onClick={() => { setSearch(''); setStatusFilter('all'); setTargetFilter('all'); setRoleFilter('all'); }}
                  className="inline-flex h-8 items-center gap-1 rounded-lg px-2 text-xs font-semibold text-[#0052D9] transition hover:bg-blue-50"
                >
                  <X size={13} />{zh ? '清空筛选' : 'Clear'}
                </button>
              )}
            </div>
            <div className="flex items-center justify-between gap-2 lg:justify-end">
              <span className="text-xs text-slate-500">
                {zh ? `共 ${rotationGroups.length} 个凭据组` : `${rotationGroups.length} groups`}
              </span>
              <button
                onClick={fetchStatus}
                disabled={loading}
                className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 text-xs font-medium text-slate-600 transition hover:border-[#0052D9] hover:text-[#0052D9] disabled:cursor-wait disabled:opacity-60"
                title={zh ? '刷新状态' : 'Refresh status'}
                aria-label={zh ? '刷新状态' : 'Refresh status'}
              >
                <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
                <span className="hidden sm:inline">{zh ? '刷新' : 'Refresh'}</span>
              </button>
              <TableExportMenu filename="password-rotation-credentials" language={zh ? 'zh' : 'en'} disabled={loading || !rotationGroups.length} exportData={getRotationExportData} />
            </div>
          </div>
          {isMobile ? (
            <div className="p-3">
              {loading && !accountList.length ? (
                <div className="flex flex-col items-center gap-3 py-16 text-slate-400"><Loader2 className="animate-spin text-[#0052D9]" size={24} /><span className="text-sm font-medium">{zh ? '正在加载凭据状态…' : 'Loading credential status…'}</span></div>
              ) : !accountList.length ? (
                <div className="mx-auto flex max-w-sm flex-col items-center gap-2 py-16 text-center text-slate-400"><span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-slate-100 text-slate-400"><LockKeyhole size={20} /></span><p className="text-sm font-bold text-slate-600">{zh ? (hasActiveFilters ? '没有符合条件的凭据' : '暂无凭据数据') : (hasActiveFilters ? 'No credentials match these filters' : 'No credential data yet')}</p><p className="text-xs leading-5">{zh ? (hasActiveFilters ? '尝试清空筛选条件，或使用设备名称、IP 和账号搜索。' : '加载设备后，这里会显示凭据周期与同步状态。') : (hasActiveFilters ? 'Clear a filter or search by device, IP, or account.' : 'Credential rotation status will appear after devices are loaded.')}</p></div>
              ) : (
                <MobileCardList>
                  {rotationGroups.slice((page - 1) * pageSize, page * pageSize).map((group) => {
                    const isDevServer = group.devices.length > 0 && group.devices.every((d) => isServer(d.platform || ''));
                    const exportRow = buildRotationExportRow(group as RotationExportGroup, zh);
                    const isExpanded = expandedId === group.key;
                    const groupName = group.isCredential ? exportRow[0] : group.devices[0]?.hostname || (zh ? '未绑定设备' : 'Unbound device');
                    const previewDevices = group.devices.slice(0, 2).map((d) => d.hostname || d.ip_address || '—').join('、');
                    return (
                      <MobileCard
                        key={group.key}
                        title={groupName}
                        subtitle={`${group.devices.length} ${zh ? '台设备' : 'devices'}${previewDevices ? ` · ${previewDevices}` : ''}${group.devices.length > 2 ? ` +${group.devices.length - 2}` : ''}`}
                        badge={<span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-medium ${group.isCredential ? 'bg-blue-50 text-[#0052D9]' : 'bg-slate-100 text-slate-600'}`}>{group.isCredential ? (zh ? '共享凭据' : 'Shared credential') : (zh ? '设备本地' : 'Device local')}</span>}
                        actions={(
                          <>
                            <button type="button" aria-expanded={isExpanded} onClick={() => setExpandedId(isExpanded ? null : group.key)} className="inline-flex min-h-[38px] items-center gap-1 rounded-lg border border-slate-200 bg-white px-3 text-xs font-semibold text-slate-700">
                              <ChevronDown size={14} className={`transition-transform ${isExpanded ? 'rotate-180' : ''}`} />{isExpanded ? (zh ? '收起详情' : 'Hide details') : (zh ? '查看详情' : 'View details')}
                            </button>
                            <button type="button" onClick={() => openDeviceDrawer(group)} className="inline-flex min-h-[38px] items-center rounded-lg border border-blue-200 bg-blue-50 px-3 text-xs font-semibold text-[#0052D9]">{zh ? '查看设备列表' : 'View device list'}</button>
                          </>
                        )}
                      >
                        <MobileCardField label={zh ? '平台' : 'Platform'} value={exportRow[4] || '—'} />
                        <div className="space-y-2 pt-1">
                          {visibleRoleColumns.map((role) => {
                            const roleAccs = group.accounts.filter((a) => a.roleKey === role.key), acc = roleAccs[0];
                            if (!acc) {
                              return (
                                <div key={role.key} className="flex items-center justify-between gap-2 rounded-lg bg-slate-50 px-3 py-2 text-xs">
                                  <span className="font-medium text-slate-500">{role.label}</span>
                                  <span className="text-slate-400">{role.key === 'enable' && isDevServer ? (zh ? '不适用' : 'Not applicable') : (zh ? '未配置' : 'Not configured')}</span>
                                </div>
                              );
                            }
                            const cid = credIdFor(acc), st: 'password' | 'enable_password' = role.key === 'enable' ? 'enable_password' : 'password';
                            const isLocal = !cid, isRev = isLocal ? (localRevealedSecret?.deviceId === acc.id && localRevealedSecret.role === acc.roleKey) : Boolean(revealedSecret?.id === cid && revealedSecret?.type === st);
                            const isBusy = isLocal ? localSecretLoading === `${acc.id}:${acc.roleKey}` : secretLoading === `${cid}:${st}`;
                            const secretVal = isRev ? (isLocal ? localRevealedSecret?.secret : revealedSecret?.secret) : '';
                            const copied = isLocal ? localSecretCopied : secretCopied;
                            const status = roleRotationStatus(roleAccs, zh, policy.notify_days);
                            return (
                              <div key={role.key} className="rounded-lg border border-slate-200 bg-slate-50/40 px-3 py-2.5">
                                <div className="flex items-start justify-between gap-2">
                                  <div className="min-w-0">
                                    <p className="text-[11px] font-medium text-slate-500">{role.label}</p>
                                    <p className="break-all font-mono text-xs font-semibold text-slate-800">{acc.currentUsername || '—'}</p>
                                  </div>
                                  <span className={`shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ${status.className}`}>{status.label}</span>
                                </div>
                                {isAdmin && (
                                  <div className="mt-2 flex flex-wrap items-center gap-1.5">
                                    <button type="button" onClick={() => void revealSecret(acc, st, isLocal)} disabled={isBusy} className={`inline-flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg border ${isRev ? 'border-blue-200 bg-blue-50 text-[#0052D9]' : 'border-slate-200 bg-white text-slate-500'}`} title={isRev ? (zh ? '隐藏密码' : 'Hide password') : (zh ? '查看凭据密码' : 'View password')} aria-label={isRev ? (zh ? '隐藏密码' : 'Hide password') : (zh ? '查看凭据密码' : 'View password')}>
                                      {isBusy ? <RefreshCw size={13} className="animate-spin" /> : isRev ? <EyeOff size={14} /> : <Eye size={14} />}
                                    </button>
                                    {isRev && <ActionIconButton icon={copied ? Check : Copy} label={zh ? '复制并记录审计' : 'Copy and audit'} size="sm" variant={copied ? 'success' : 'accent'} onClick={() => void copySecret(isLocal)} />}
                                    {cid ? (
                                      <button type="button" onClick={() => openCredentialEditor(group.isCredential ? { ...acc, hostname: `${group.credentialName || '凭据'}（${group.devices.length}台设备）` } : acc, st)} className="inline-flex min-h-[36px] items-center rounded-lg border border-blue-200 bg-blue-50 px-3 text-xs font-semibold text-[#0052D9]">{zh ? '轮换同步' : 'Rotate'}</button>
                                    ) : (
                                      <button type="button" onClick={() => setPendingRotation(acc)} className="inline-flex min-h-[36px] items-center rounded-lg border border-amber-200 bg-amber-50 px-3 text-xs font-semibold text-amber-700">{zh ? '立即轮换' : 'Rotate now'}</button>
                                    )}
                                  </div>
                                )}
                                {secretVal && <div className={`mt-2 break-all rounded-lg bg-slate-900 px-2.5 py-1.5 font-mono text-xs ${isLocal ? 'text-amber-300' : 'text-emerald-300'}`}>{secretVal}</div>}
                              </div>
                            );
                          })}
                        </div>
                        {isExpanded && (
                          <div className="mt-2 space-y-2 border-t border-slate-100 pt-2.5">
                            {visibleRoleColumns.map((role) => {
                              const roleAccs = group.accounts.filter((a) => a.roleKey === role.key), idx = 5 + accountRoleColumns.findIndex((c) => c.key === role.key) * 5;
                              const status = roleAccs.length ? roleRotationStatus(roleAccs, zh, policy.notify_days) : null;
                              const fields = [
                                [zh ? '设备数' : 'Devices', exportRow[idx + 1]],
                                [zh ? '状态' : 'Status', status?.label || (role.key === 'enable' && isDevServer ? (zh ? '不适用' : 'Not applicable') : (zh ? '未配置' : 'Not configured'))],
                                [zh ? '最近轮换' : 'Last rotated', exportRow[idx + 3]],
                                [zh ? '到期时间' : 'Expires', exportRow[idx + 4]],
                              ];
                              return (
                                <div key={role.key} className="rounded-lg border border-slate-200 bg-white p-2.5">
                                  <p className="text-xs font-semibold text-slate-700">{role.label}</p>
                                  <dl className="mt-1.5 grid grid-cols-2 gap-x-3 gap-y-1.5">{fields.map(([l, v]) => <div key={l} className="min-w-0"><dt className="text-[11px] text-slate-400">{l}</dt><dd className="break-words text-xs font-medium text-slate-700">{v}</dd></div>)}</dl>
                                </div>
                              );
                            })}
                          </div>
                        )}
                      </MobileCard>
                    );
                  })}
                </MobileCardList>
              )}
            </div>
          ) : (
          <DataTable unstyled className="nx-data-table nx-data-table--compact w-full min-w-[860px] table-fixed">
            <thead>
              <tr className="border-b border-slate-200 bg-slate-50/90">
                <th className="w-[23%] whitespace-nowrap px-4 py-2.5 text-left text-xs font-semibold text-slate-500">{zh ? '凭据组 / 设备' : 'Credential / Device'}</th>
                <th className="w-[27%] whitespace-nowrap px-4 py-2.5 text-left text-xs font-semibold text-slate-500">{zh ? '关联设备' : 'Devices'}</th>
                <th className="w-[17%] whitespace-nowrap px-4 py-2.5 text-left text-xs font-semibold text-slate-500">{zh ? '账号与角色' : 'Account & Role'}</th>
                <th className="w-[18%] whitespace-nowrap px-4 py-2.5 text-left text-xs font-semibold text-slate-500">{zh ? '轮换状态' : 'Rotation Status'}</th>
                <th className="w-[15%] whitespace-nowrap px-4 py-2.5 text-right text-xs font-semibold text-slate-500">{zh ? '操作' : 'Actions'}</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {loading && !accountList.length ? (
                <tr><td colSpan={5} className="py-20 text-center"><div className="flex flex-col items-center gap-3 text-slate-400"><Loader2 className="animate-spin text-[#0052D9]" size={24} /><span className="text-sm font-medium">{zh ? '正在加载凭据状态…' : 'Loading credential status…'}</span></div></td></tr>
              ) : !accountList.length ? (
                <tr><td colSpan={5} className="py-20 text-center"><div className="mx-auto flex max-w-sm flex-col items-center gap-2 text-slate-400"><span className="flex h-11 w-11 items-center justify-center rounded-2xl bg-slate-100 text-slate-400"><LockKeyhole size={20} /></span><p className="text-sm font-bold text-slate-600">{zh ? (hasActiveFilters ? '没有符合条件的凭据' : '暂无凭据数据') : (hasActiveFilters ? 'No credentials match these filters' : 'No credential data yet')}</p><p className="text-xs leading-5">{zh ? (hasActiveFilters ? '尝试清空筛选条件，或使用设备名称、IP 和账号搜索。' : '加载设备后，这里会显示凭据周期与同步状态。') : (hasActiveFilters ? 'Clear a filter or search by device, IP, or account.' : 'Credential rotation status will appear after devices are loaded.')}</p></div></td></tr>
              ) : rotationGroups.slice((page - 1) * pageSize, page * pageSize).map((group) => {
                const isDevServer = group.devices.length > 0 && group.devices.every((d) => isServer(d.platform || ''));
                const exportRow = buildRotationExportRow(group as RotationExportGroup, zh);
                const isExpanded = expandedId === group.key;
                const groupName = group.isCredential ? exportRow[0] : group.devices[0]?.hostname || (zh ? '未绑定设备' : 'Unbound device');
                const previewDevices = group.devices.slice(0, 2).map((d) => d.hostname || d.ip_address || '—').join('、');
                const activeRoles = visibleRoleColumns
                  .map((role) => {
                    const roleAccs = group.accounts.filter((a) => a.roleKey === role.key);
                    const acc = roleAccs[0];
                    if (!acc) return null;
                    const idx = 5 + accountRoleColumns.findIndex((c) => c.key === role.key) * 5;
                    const cid = credIdFor(acc);
                    const st: 'password' | 'enable_password' = role.key === 'enable' ? 'enable_password' : 'password';
                    const isLocal = !cid;
                    const isRev = isLocal
                      ? (localRevealedSecret?.deviceId === acc.id && localRevealedSecret.role === acc.roleKey)
                      : Boolean(revealedSecret?.id === cid && revealedSecret?.type === st);
                    const isBusy = isLocal ? localSecretLoading === `${acc.id}:${acc.roleKey}` : secretLoading === `${cid}:${st}`;
                    const secretVal = isRev ? (isLocal ? localRevealedSecret?.secret : revealedSecret?.secret) : '';
                    const copied = isLocal ? localSecretCopied : secretCopied;
                    const status = roleRotationStatus(roleAccs, zh, policy.notify_days);
                    const roleBadgeCls = role.key === 'admin'
                      ? 'bg-indigo-50 text-indigo-700 ring-1 ring-indigo-200/70'
                      : role.key === 'enable'
                        ? 'bg-amber-50 text-amber-700 ring-1 ring-amber-200/70'
                        : 'bg-slate-100 text-slate-600 ring-1 ring-slate-200/80';
                    const roleShort = role.key === 'admin' ? (zh ? '特权' : 'Admin') : role.key === 'enable' ? 'Enable' : (zh ? '普通' : 'Normal');
                    const expiresText = exportRow[idx + 4];
                    const lastRotatedText = exportRow[idx + 3];
                    return { role, roleAccs, acc, cid, st, isLocal, isRev, isBusy, secretVal, copied, status, roleBadgeCls, roleShort, expiresText, lastRotatedText };
                  })
                  .filter((item): item is NonNullable<typeof item> => item !== null);
                return (
                  <React.Fragment key={group.key}>
                    <tr className="transition-colors hover:bg-slate-50/80">
                      <td className="px-4 py-3 align-middle">
                        <div className="min-w-0">
                          <div className="flex items-center gap-2">
                            <p className="truncate text-[13px] font-semibold text-slate-800" title={groupName}>{groupName}</p>
                            <span className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${group.isCredential ? 'bg-blue-50 text-[#0052D9]' : 'bg-slate-100 text-slate-600'}`}>
                              {group.isCredential ? (zh ? '共享凭据' : 'Shared') : (zh ? '设备本地' : 'Local')}
                            </span>
                          </div>
                          <div className="mt-1.5 flex items-center gap-2">
                            {exportRow[4] && (
                              <span className="inline-block max-w-[125px] truncate rounded bg-slate-100/90 px-1.5 py-0.5 font-mono text-[10px] text-slate-500" title={exportRow[4]}>
                                {exportRow[4]}
                              </span>
                            )}
                            <button
                              type="button"
                              aria-expanded={isExpanded}
                              onClick={() => setExpandedId(isExpanded ? null : group.key)}
                              className="inline-flex items-center gap-0.5 text-[11px] font-medium text-slate-500 transition hover:text-[#0052D9]"
                            >
                              <ChevronDown size={12} className={`transition-transform ${isExpanded ? 'rotate-180' : ''}`} />
                              {isExpanded ? (zh ? '收起详情' : 'Hide') : (zh ? '展开详情' : 'Details')}
                            </button>
                          </div>
                        </div>
                      </td>
                      <td className="px-4 py-3 align-middle">
                        <div className="flex items-center gap-1.5">
                          <span className="text-[13px] font-semibold tabular-nums text-slate-800">{group.devices.length}</span>
                          <span className="text-xs text-slate-400">{zh ? '台' : 'devices'}</span>
                          <button type="button" onClick={() => openDeviceDrawer(group)} className="ml-1 text-[11px] font-medium text-[#0052D9] hover:underline">
                            {zh ? '查看全部' : 'View all'}
                          </button>
                        </div>
                        <p className="mt-1 max-w-[190px] truncate text-xs text-slate-500" title={previewDevices}>
                          {previewDevices || '—'}
                          {group.devices.length > 2 && <span className="ml-1 font-medium text-[#0052D9]">+{group.devices.length - 2}</span>}
                        </p>
                      </td>
                      <td className="px-4 py-3 align-middle">
                        <div className="space-y-2">
                          {activeRoles.map((item) => (
                            <div key={item.role.key} className="space-y-1">
                              <div className="flex min-w-0 items-center gap-2">
                                <span className={`inline-flex shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold ${item.roleBadgeCls}`}>
                                  {item.roleShort}
                                </span>
                                <span className="min-w-0 truncate font-mono text-[13px] font-semibold text-slate-800" title={item.acc.currentUsername || ''}>
                                  {item.acc.currentUsername || '—'}
                                </span>
                              </div>
                              {item.secretVal && (
                                <div className={`inline-block max-w-full truncate rounded-md bg-slate-900 px-2 py-0.5 font-mono text-[11px] ${item.isLocal ? 'text-amber-300' : 'text-emerald-300'}`} title={item.secretVal}>
                                  {item.secretVal}
                                </div>
                              )}
                            </div>
                          ))}
                        </div>
                      </td>
                      <td className="px-4 py-3 align-middle">
                        <div className="space-y-2">
                          {activeRoles.map((item) => {
                            const isRealDate = (v?: string) => Boolean(v && /\d{4}[-/]/.test(v));
                            const subMeta = isRealDate(item.expiresText)
                              ? (zh ? `${item.expiresText} 到期` : `Exp ${item.expiresText}`)
                              : isRealDate(item.lastRotatedText)
                                ? (zh ? `更新于 ${item.lastRotatedText}` : `Updated ${item.lastRotatedText}`)
                                : '';
                            return (
                              <div key={item.role.key} className="flex min-h-[26px] flex-wrap items-center gap-1.5">
                                <span className={`inline-flex shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ${item.status.className}`}>
                                  {item.status.label}
                                </span>
                                {subMeta && <span className="truncate text-[11px] text-slate-400" title={subMeta}>{subMeta}</span>}
                              </div>
                            );
                          })}
                        </div>
                      </td>
                      <td className="px-4 py-3 align-middle text-right">
                        <div className="space-y-2">
                          {activeRoles.map((item) => (
                            <div key={item.role.key} className="flex min-h-[24px] items-center justify-end gap-1.5 whitespace-nowrap">
                              {isAdmin ? (
                                <>
                                  <button
                                    type="button"
                                    onClick={() => void revealSecret(item.acc, item.st, item.isLocal)}
                                    disabled={item.isBusy}
                                    className={`inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-md border transition ${
                                      item.isRev
                                        ? 'border-blue-200 bg-blue-50 text-[#0052D9]'
                                        : 'border-slate-200 bg-white text-slate-500 hover:border-[#0052D9] hover:text-[#0052D9]'
                                    }`}
                                    title={item.isRev ? (zh ? '隐藏密码' : 'Hide password') : (zh ? '查看凭据密码' : 'View password')}
                                    aria-label={item.isRev ? (zh ? '隐藏密码' : 'Hide password') : (zh ? '查看凭据密码' : 'View password')}
                                  >
                                    {item.isBusy ? <RefreshCw size={12} className="animate-spin" /> : item.isRev ? <EyeOff size={13} /> : <Eye size={13} />}
                                  </button>
                                  {item.isRev && <ActionIconButton icon={item.copied ? Check : Copy} label={zh ? '复制并记录审计' : 'Copy and audit'} size="xs" variant={item.copied ? 'success' : 'accent'} onClick={() => void copySecret(item.isLocal)} />}
                                  {item.cid ? (
                                    <button
                                      type="button"
                                      onClick={() => openCredentialEditor(group.isCredential ? { ...item.acc, hostname: `${group.credentialName || '凭据'}（${group.devices.length}台设备）` } : item.acc, item.st)}
                                      className="inline-flex h-7 items-center rounded-md border border-blue-200 bg-blue-50/80 px-2.5 text-xs font-semibold text-[#0052D9] transition hover:bg-blue-100/80"
                                      title={zh ? '轮换权威密码并同步关联设备' : 'Rotate the authoritative password and synchronize bound devices'}
                                    >
                                      {zh ? '轮换同步' : 'Rotate'}
                                    </button>
                                  ) : (
                                    <button
                                      type="button"
                                      onClick={() => setPendingRotation(item.acc)}
                                      className="inline-flex h-7 items-center rounded-md border border-amber-200 bg-amber-50 px-2.5 text-xs font-semibold text-amber-700 transition hover:bg-amber-100"
                                      title={zh ? '在设备上生成新密码、验证后写回权威存储' : 'Generate a new password on the device, verify it, then update authoritative storage'}
                                    >
                                      {zh ? '立即轮换' : 'Rotate now'}
                                    </button>
                                  )}
                                </>
                              ) : (
                                <span className="text-xs text-slate-400">—</span>
                              )}
                            </div>
                          ))}
                        </div>
                      </td>
                    </tr>
                    {isExpanded && (
                      <tr className="bg-slate-50/70"><td colSpan={5} className="px-4 py-3.5">
                        <div className="grid gap-3 xl:grid-cols-[minmax(0,1.6fr)_minmax(260px,1fr)]">
                          <section>
                            <h3 className="text-xs font-semibold text-slate-600">{zh ? '账号轮换详情' : 'Account rotation details'}</h3>
                            <div className="mt-2 grid gap-2 sm:grid-cols-2 2xl:grid-cols-3">
                              {visibleRoleColumns.map((role) => {
                                const roleAccs = group.accounts.filter((a) => a.roleKey === role.key), idx = 5 + accountRoleColumns.findIndex((c) => c.key === role.key) * 5;
                                const status = roleAccs.length ? roleRotationStatus(roleAccs, zh, policy.notify_days) : null;
                                const fields = [
                                  [zh ? '用户名' : 'Username', roleAccs[0]?.currentUsername || '—'], [zh ? '设备数' : 'Devices', exportRow[idx + 1]],
                                  [zh ? '状态' : 'Status', status?.label || (role.key === 'enable' && isDevServer ? (zh ? '不适用' : 'Not applicable') : (zh ? '未配置' : 'Not configured'))],
                                  [zh ? '最近轮换' : 'Last rotated', exportRow[idx + 3]], [zh ? '到期时间' : 'Expires', exportRow[idx + 4]],
                                ];
                                return (
                                  <article key={role.key} className="rounded-lg border border-slate-200 bg-white p-3">
                                    <div className="flex items-center justify-between gap-2"><h4 className="text-xs font-semibold text-slate-700">{role.label}</h4>{status && <span className={`rounded-full border px-2 py-0.5 text-[10px] font-medium ${status.className}`}>{status.label}</span>}</div>
                                    <dl className="mt-2.5 grid grid-cols-2 gap-x-3 gap-y-1.5">{fields.map(([l, v]) => <div key={l} className="min-w-0"><dt className="text-[11px] text-slate-400">{l}</dt><dd className="mt-0.5 truncate text-xs font-medium text-slate-700" title={v}>{v}</dd></div>)}</dl>
                                  </article>
                                );
                              })}
                            </div>
                          </section>
                          <section>
                            <h3 className="text-xs font-semibold text-slate-600">{zh ? '关联设备' : 'Linked devices'}</h3>
                            <div className="mt-2 rounded-lg border border-slate-200 bg-white p-3">
                              <p className="text-xs font-semibold tabular-nums text-slate-800">{group.devices.length} {zh ? '台设备绑定到此凭据' : 'devices bound to this credential'}</p>
                              <p className="mt-1 truncate text-xs text-slate-500" title={previewDevices}>{previewDevices || '—'}{group.devices.length > 2 && <span className="ml-1 font-semibold text-[#0052D9]">+{group.devices.length - 2}</span>}</p>
                              <button type="button" onClick={() => openDeviceDrawer(group)} className="mt-2.5 inline-flex h-7 items-center rounded-md border border-blue-200 bg-blue-50 px-2.5 text-xs font-semibold text-[#0052D9] hover:bg-blue-100">{zh ? `搜索或查看全部 ${group.devices.length} 台` : `Search or view all ${group.devices.length}`}</button>
                            </div>
                          </section>
                        </div>
                      </td></tr>
                    )}
                  </React.Fragment>
                );
              })}
              </tbody>
          </DataTable>
          )}
          <div className="flex flex-col gap-2 border-t border-slate-100 bg-slate-50/70 px-4 py-2.5 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-3 text-xs text-slate-500">
              <div className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-emerald-500" />{zh ? '状态正常' : 'Healthy'}</div>
              <div className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-amber-500" />{zh ? '即将过期' : 'Expiring'}</div>
              <div className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-rose-500" />{zh ? '凭据过期' : 'Expired'}</div>
              {!isAdmin && <span className="inline-flex items-center gap-1 text-[11px] text-slate-400"><LockKeyhole size={11} />{zh ? '只读视图' : 'Read-only view'}</span>}
            </div>
            <Pagination currentPage={page} totalItems={rotationGroups.length} itemsPerPage={pageSize} onItemsPerPageChange={(v) => { setPage(1); setPageSize(v); }} onPageChange={setPage} language={language} itemLabel={zh ? '个凭据组' : 'groups'} pageUnitLabel={zh ? '组/页' : 'groups/page'} />
          </div>
        </div>
      </div>

      {showPolicyEditor && (
        <ModalShell z="z-[90]" ariaLabel={zh ? '配置凭据轮换策略' : 'Configure rotation policy'} boxClass="max-w-md rounded-2xl border-slate-200 p-5">
          <h3 className="text-sm font-bold text-slate-900">{zh ? '凭据轮换策略配置' : 'Credential Rotation Policy'}</h3>
          <form onSubmit={savePolicyDraft} className="mt-3 space-y-3 text-xs">
            <label className="block space-y-1"><span className="font-semibold text-slate-700">{zh ? '密码轮换周期（天）' : 'Rotation interval (days)'}</span><input type="number" min={1} max={3650} value={policyDraft.interval_days} onChange={(e) => setPolicyDraft((p) => ({ ...p, interval_days: Math.max(1, Number(e.target.value) || 90) }))} className="h-9 w-full rounded-lg border border-slate-200 px-3 text-xs text-slate-800" /></label>
            <label className="block space-y-1"><span className="font-semibold text-slate-700">{zh ? '到期前提醒提前量（天）' : 'Expiry reminder window (days)'}</span><input type="number" min={1} max={365} value={policyDraft.notify_days} onChange={(e) => setPolicyDraft((p) => ({ ...p, notify_days: Math.max(1, Number(e.target.value) || 14) }))} className="h-9 w-full rounded-lg border border-slate-200 px-3 text-xs text-slate-800" /></label>
            <fieldset className="space-y-1.5">
              <legend className="font-semibold text-slate-700">{zh ? '纳入定时扫描与轮换的账号角色' : 'Included account roles'}</legend>
              <div className="flex flex-wrap gap-3 pt-1">{(['normal', 'admin', 'enable'] as const).map((r) => <label key={r} className="inline-flex items-center gap-1.5 text-slate-700"><input type="checkbox" checked={policyDraft.included_roles.includes(r)} onChange={() => setPolicyDraft((p) => ({ ...p, included_roles: p.included_roles.includes(r) ? p.included_roles.filter((x) => x !== r) : [...p.included_roles, r] }))} /><span>{roleName(r)}</span></label>)}</div>
            </fieldset>
            <div className="flex justify-end gap-2 pt-2">
              <button type="button" disabled={policySaving} onClick={() => setShowPolicyEditor(false)} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50">{zh ? '取消' : 'Cancel'}</button>
              <button type="submit" disabled={policySaving || !policyDraft.included_roles.length} className="rounded-lg bg-cyan-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50">{policySaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存策略' : 'Save Policy')}</button>
            </div>
          </form>
        </ModalShell>
      )}
      {showEnableAutoConfirm && (
        <ModalShell z="z-[90]" ariaLabel={zh ? '确认开启自动更新密码' : 'Confirm automatic password rotation'} boxClass="max-w-md rounded-2xl border-slate-200 p-5">
          <h3 className="text-sm font-bold text-slate-900">{zh ? '确认开启定时自动更新密码？' : 'Enable scheduled automatic password rotation?'}</h3>
          <p className="mt-2 text-xs leading-5 text-slate-600">{zh ? '开启后，系统将在每日调度窗口对纳入范围内已到期的设备账号执行实际改密并校验新密码登录。' : 'When enabled, the scheduler will actively change expired device passwords and verify login during the daily schedule window.'}</p>
          {policyImpact && (
            <div className="mt-3 space-y-1 rounded-xl border border-amber-200 bg-amber-50/80 p-3 text-xs text-amber-900">
              <div>{zh ? `纳管设备总数：${policyImpact.total_devices}` : `Managed devices: ${policyImpact.total_devices}`}</div>
              <div>{zh ? `纳入账号角色：${policyImpact.included_roles.join(' / ')}` : `Included roles: ${policyImpact.included_roles.join(', ')}`}</div>
              <div className="font-bold">{zh ? `当前已过期账号数：${policyImpact.expired_accounts_count}` : `Currently expired accounts: ${policyImpact.expired_accounts_count}`}</div>
              <div>{zh ? `执行窗口：每日 ${policyImpact.schedule_window}` : `Schedule window: Daily ${policyImpact.schedule_window}`}</div>
            </div>
          )}
          <div className="mt-4 flex justify-end gap-2">
            <button type="button" disabled={policySaving} onClick={() => setShowEnableAutoConfirm(false)} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-600 hover:bg-slate-50">{zh ? '取消' : 'Cancel'}</button>
            <button type="button" disabled={policySaving} onClick={() => toggleAutoRotation(true)} className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50">{policySaving ? (zh ? '保存中…' : 'Saving…') : (zh ? '确认开启' : 'Confirm Enable')}</button>
          </div>
        </ModalShell>
      )}
      {deviceDrawerGroup && (
        <div className="fixed inset-0 z-[115] bg-slate-950/35">
          <button type="button" aria-label={zh ? '关闭关联设备列表' : 'Close linked devices'} onClick={() => setDeviceDrawerGroup(null)} className="absolute inset-0 cursor-default" />
          <section role="dialog" aria-modal="true" aria-labelledby="rotation-device-drawer-title" className="absolute inset-y-0 right-0 flex h-[100dvh] w-full max-w-2xl flex-col overflow-hidden bg-white pt-[env(safe-area-inset-top,0px)] shadow-2xl">
            <header className="flex items-start justify-between gap-4 border-b border-slate-200 px-4 py-3.5 sm:px-6 sm:py-4">
              <div className="min-w-0"><p className="text-xs font-semibold text-cyan-700">{zh ? '凭据关联设备' : 'Credential devices'}</p><h2 id="rotation-device-drawer-title" className="mt-1 break-words text-base font-bold text-slate-900">{deviceDrawerGroup.credentialName || deviceDrawerGroup.devices[0]?.hostname || (zh ? '设备列表' : 'Device list')}</h2><p className="mt-1 text-xs text-slate-500">{zh ? `共绑定 ${deviceDrawerGroup.devices.length} 台设备` : `${deviceDrawerGroup.devices.length} bound devices`}</p></div>
              <button type="button" onClick={() => setDeviceDrawerGroup(null)} className="flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-lg p-2 text-slate-400 hover:bg-slate-100 hover:text-slate-700" aria-label={zh ? '关闭' : 'Close'}><X size={18} /></button>
            </header>
            <form onSubmit={(e) => { e.preventDefault(); setDevicePage(1); setDeviceSearch(deviceSearchDraft.trim()); }} className="grid gap-2 border-b border-slate-200 bg-slate-50/70 p-3 sm:grid-cols-[minmax(0,1fr)_180px_auto] sm:items-center sm:p-4">
              <label className="relative block min-w-0"><Search size={15} className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-slate-400" /><input type="search" value={deviceSearchDraft} onChange={(e) => setDeviceSearchDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); e.currentTarget.form?.requestSubmit(); } }} placeholder={zh ? '搜索设备名称或管理 IP' : 'Search device name or management IP'} className="h-10 w-full min-w-0 rounded-xl border border-slate-200 bg-white pl-9 pr-3 text-sm text-slate-700 outline-none transition placeholder:text-slate-400 focus:border-cyan-300 focus:ring-2 focus:ring-cyan-100" /></label>
              <select value={devicePlatform} onChange={(e) => { setDevicePage(1); setDevicePlatform(e.target.value); }} aria-label={zh ? '按平台筛选' : 'Filter by platform'} className="h-10 w-full rounded-xl border border-slate-200 bg-white px-3 text-sm text-slate-700 outline-none focus:border-cyan-300 focus:ring-2 focus:ring-cyan-100"><option value="">{zh ? '全部平台' : 'All platforms'}</option>{devicePlatformOptions.map((p) => <option key={p} value={p}>{p}</option>)}</select>
              <button type="button" onClick={() => { setDeviceSearchDraft(''); setDeviceSearch(''); setDevicePlatform(''); setDevicePage(1); }} className="h-10 rounded-xl border border-slate-200 bg-white px-3 text-sm font-medium text-slate-600 hover:bg-slate-100">{zh ? '重置' : 'Reset'}</button>
            </form>
            <div className="min-h-0 flex-1 overflow-y-auto p-3 sm:p-5">
              {deviceListLoading ? <div className="flex min-h-48 flex-col items-center justify-center gap-3 text-sm text-slate-500"><Loader2 className="animate-spin text-cyan-600" size={24} />{zh ? '正在查询关联设备…' : 'Loading linked devices…'}</div>
                : deviceListError ? <div className="flex min-h-48 flex-col items-center justify-center gap-3 text-center"><p role="alert" className="max-w-md text-sm text-rose-600">{deviceListError}</p><button type="button" onClick={() => setDeviceRequestVersion((v) => v + 1)} className="rounded-lg border border-slate-200 px-3 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">{zh ? '重试' : 'Retry'}</button></div>
                  : !drawerDeviceRows.length ? <div className="flex min-h-48 flex-col items-center justify-center gap-2 text-center"><Search size={22} className="text-slate-300" /><p className="text-sm font-semibold text-slate-600">{zh ? (deviceSearch || devicePlatform ? '没有匹配的设备' : '暂无关联设备') : (deviceSearch || devicePlatform ? 'No devices match these filters' : 'No linked devices')}</p>{(deviceSearch || devicePlatform) && <p className="text-xs text-slate-400">{zh ? '请调整搜索词或平台筛选。' : 'Adjust the search or platform filter.'}</p>}</div>
                    : isMobile ? (
                      <MobileCardList>
                        {drawerDeviceRows.map((d) => (
                          <MobileCard key={d.id} title={d.hostname || '—'} subtitle={<span className="font-mono">{d.ip_address || '—'}</span>}>
                            <MobileCardField label={zh ? '平台' : 'Platform'} value={d.platform || '—'} />
                          </MobileCard>
                        ))}
                      </MobileCardList>
                    ) : (
                      <div className="overflow-hidden rounded-xl border border-slate-200">
                        <table className="w-full table-fixed text-left">
                          <thead className="bg-slate-50 text-xs font-semibold text-slate-500"><tr><th className="px-3 py-3 sm:px-4">{zh ? '设备名称' : 'Device'}</th><th className="w-[38%] px-3 py-3 sm:px-4">{zh ? '管理 IP' : 'Management IP'}</th><th className="w-[24%] px-3 py-3 sm:px-4">{zh ? '平台' : 'Platform'}</th></tr></thead>
                          <tbody className="divide-y divide-slate-100 bg-white">{drawerDeviceRows.map((d) => <tr key={d.id} className="hover:bg-cyan-50/40"><td className="px-3 py-3 sm:px-4"><span className="block truncate text-sm font-medium text-slate-700" title={d.hostname}>{d.hostname || '—'}</span></td><td className="px-3 py-3 font-mono text-xs text-slate-500 sm:px-4"><span className="block truncate" title={d.ip_address}>{d.ip_address || '—'}</span></td><td className="px-3 py-3 text-xs text-slate-500 sm:px-4"><span className="block truncate" title={d.platform}>{d.platform || '—'}</span></td></tr>)}</tbody>
                        </table>
                      </div>
                    )}
            </div>
            <div className="border-t border-slate-200 bg-white px-3 pt-2 pb-[calc(0.5rem+var(--safe-bottom))] sm:px-4 sm:py-2"><Pagination currentPage={devicePage} totalItems={drawerDeviceTotal} itemsPerPage={devicePageSize} onItemsPerPageChange={(s) => { setDevicePage(1); setDevicePageSize(s); }} onPageChange={setDevicePage} language={language} alwaysVisible itemLabel={zh ? '台设备' : 'devices'} pageUnitLabel={zh ? '台/页' : 'devices/page'} /></div>
          </section>
        </div>
      )}
      {showBulkConfirm && (
        <ModalShell onBackdrop={() => setShowBulkConfirm(false)}>
          <h3 className="text-lg font-semibold text-slate-800">{zh ? '确认批量轮换' : 'Confirm Bulk Rotation'}</h3>
          <p className="mt-3 text-sm leading-6 text-slate-600">{zh ? `将对全部符合条件设备的${bulkRole === 'admin' ? '特权账号' : bulkRole === 'normal' ? '普通账号' : ' Enable 凭据'}执行真实改密、连接验证和权威值更新。失败设备会保留原凭据并记录原因。` : 'This performs real password changes, verification, and authoritative updates for the selected account type on every eligible device. Failed targets retain their previous secret.'}</p>
          <div className="mt-6 flex justify-end gap-2">
            <button onClick={() => setShowBulkConfirm(false)} className="h-10 rounded-xl border border-black/10 px-4 text-sm font-semibold text-slate-600">{zh ? '取消' : 'Cancel'}</button>
            <button onClick={() => void startBulkRotation()} className="h-10 rounded-xl bg-amber-500 px-5 text-sm font-bold text-white hover:bg-amber-600">{zh ? '确认执行' : 'Confirm'}</button>
          </div>
        </ModalShell>
      )}
      {pendingRotation && (
        <ModalShell onBackdrop={() => !rotatingPassword && setPendingRotation(null)}>
          <h3 className="text-lg font-semibold text-slate-800">{zh ? '确认设备密码轮换' : 'Confirm Device Rotation'}</h3>
          <p className="mt-3 text-sm leading-6 text-slate-600">{zh ? `目标：${pendingRotation.hostname || pendingRotation.ip_address} · ${pendingRotation.roleLabel}。系统会先在设备上修改密码，验证成功后再更新权威存储；验证失败将尝试回滚。` : `Target: ${pendingRotation.hostname || pendingRotation.ip_address} · ${pendingRotation.roleLabel}. The authoritative secret is updated only after the device change is verified; failures trigger rollback.`}</p>
          <div className="mt-6 flex justify-end gap-2">
            <button disabled={rotatingPassword} onClick={() => setPendingRotation(null)} className="h-10 rounded-xl border border-black/10 px-4 text-sm font-semibold text-slate-600 disabled:opacity-50">{zh ? '取消' : 'Cancel'}</button>
            <button disabled={rotatingPassword} onClick={() => void rotateDevicePassword()} className="inline-flex h-10 items-center gap-2 rounded-xl bg-amber-500 px-5 text-sm font-bold text-white hover:bg-amber-600 disabled:cursor-wait disabled:opacity-50">{rotatingPassword && <RefreshCw size={14} className="animate-spin" />}{zh ? '执行轮换' : 'Rotate'}</button>
          </div>
        </ModalShell>
      )}
      {editingCredential && (
        <ModalShell z="z-[120]" onBackdrop={() => !credentialSaving && setEditingCredential(null)} boxClass="max-w-md rounded-3xl border-black/10 p-6">
          <div className="flex items-start justify-between gap-4 border-b border-black/5 pb-4">
            <div><h3 className="text-lg font-semibold text-[#164e63]">{zh ? '轮换并同步凭据密码' : 'Rotate and synchronize credential password'}</h3><p className="mt-1 text-xs text-black/45">{editingCredential.deviceName} · {editingCredential.label} · {editingCredential.username}</p></div>
            <button type="button" disabled={credentialSaving} onClick={() => setEditingCredential(null)} className="rounded-xl border border-black/10 p-1.5 text-black/45 hover:bg-black/[0.03] disabled:opacity-40"><X size={16} /></button>
          </div>
          <div className="mt-5 space-y-4">
            {([
              ['oldSecret', editingCredential.type === 'enable_password' ? (zh ? '旧 Enable 密码' : 'Current Enable password') : (zh ? '旧密码' : 'Current password'), zh ? '显示旧密码' : 'Show current password', zh ? '隐藏旧密码' : 'Hide current password', 'current-password'],
              ['newSecret', editingCredential.type === 'enable_password' ? (zh ? '新 Enable 密码' : 'New Enable password') : (zh ? '新密码' : 'New password'), zh ? '显示新密码' : 'Show new password', zh ? '隐藏新密码' : 'Hide new password', 'new-password'],
            ] as const).map(([field, label, showLbl, hideLbl, ac]) => (
              <div key={field}><label className="mb-1 block text-xs font-semibold text-black/55">{label}</label><PasswordInputField showPasswordLabel={showLbl} hidePasswordLabel={hideLbl} value={credentialForm[field]} onChange={(e) => setCredentialForm((p) => ({ ...p, [field]: e.target.value }))} autoComplete={ac} className="w-full rounded-xl border border-black/10 px-3 py-2.5 text-sm text-[#164e63] outline-none focus:border-cyan-400 focus:ring-2 focus:ring-cyan-400/10" /></div>
            ))}
            {credentialError && <div className="flex items-start gap-1.5 rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs leading-5 text-rose-600" role="alert"><ShieldAlert size={14} className="mt-0.5 shrink-0" /><span>{credentialError}</span></div>}
            <p className="text-[11px] leading-5 text-black/45">{zh ? '修改绑定凭据后，系统会按凭据关联范围创建同步任务；所有目标设备验证成功后才更新权威值。' : 'For a bound credential, the system creates a synchronization job and updates the authoritative value only after all target devices verify successfully.'}</p>
          </div>
          <div className="mt-6 flex justify-end gap-2 border-t border-black/5 pt-4">
            <button type="button" disabled={credentialSaving} onClick={() => setEditingCredential(null)} className="h-10 rounded-xl border border-black/10 px-4 text-sm font-semibold text-black/60 hover:bg-black/[0.02] disabled:opacity-40">{zh ? '取消' : 'Cancel'}</button>
            <button type="button" disabled={credentialSaving} onClick={() => void submitCredentialUpdate()} className="inline-flex h-10 items-center gap-1.5 rounded-xl bg-cyan-500 px-5 text-sm font-semibold text-white shadow-md hover:bg-cyan-600 disabled:cursor-not-allowed disabled:opacity-50">{credentialSaving ? <RefreshCw size={14} className="animate-spin" /> : <Check size={14} />}{zh ? '提交更新' : 'Submit update'}</button>
          </div>
        </ModalShell>
      )}
    </div>
  );
}
