import { useCallback, useEffect, useRef } from 'react';
import type { ConfigSnapshot, Device, SessionUser, User as UserType } from '../types';
import type { Language } from '../i18n.tsx';
import { useConfigStore } from '../store/configStore';
import { authHeaders } from '../api/http';
import { useSystem } from './useSystem';

interface UseConfigSnapshotsArgs {
  devices: Device[];
  language: Language;
  t: (key: string) => string;
  showToast: (message: string, type?: 'success' | 'error' | 'info') => void;
  currentUser: SessionUser;
  currentUserRecord?: UserType;
  copyTextWithFallback: (text: string) => Promise<boolean>;
  isAuthenticated: boolean;
  activeTab: string;
  configPage: string;
}

export const useConfigSnapshots = ({
  devices,
  language,
  t,
  showToast,
  currentUser,
  currentUserRecord,
  copyTextWithFallback,
  isAuthenticated,
  activeTab,
  configPage,
}: UseConfigSnapshotsArgs) => {
  const { hasModule } = useSystem();
  const automationAllowed = hasModule('automation');
  const configSnapshotKeyword = useConfigStore((s) => s.configSnapshotKeyword);
  const setConfigSnapshotKeyword = useConfigStore((s) => s.setConfigSnapshotKeyword);
  const configCenterDevice = useConfigStore((s) => s.configCenterDevice);
  const setConfigSnapshots = useConfigStore((s) => s.setConfigSnapshots);
  const setConfigSnapshotsLoading = useConfigStore((s) => s.setConfigSnapshotsLoading);
  const configViewContent = useConfigStore((s) => s.configViewContent);
  const setConfigViewContent = useConfigStore((s) => s.setConfigViewContent);
  const setConfigViewSnapshot = useConfigStore((s) => s.setConfigViewSnapshot);
  const setIsTakingSnapshot = useConfigStore((s) => s.setIsTakingSnapshot);
  const setActiveBackupRunId = useConfigStore((s) => s.setActiveBackupRunId);
  const scheduleEnabled = useConfigStore((s) => s.scheduleEnabled);
  const setScheduleEnabled = useConfigStore((s) => s.setScheduleEnabled);
  const scheduleCron = useConfigStore((s) => s.scheduleCron);
  const setScheduleCron = useConfigStore((s) => s.setScheduleCron);
  const setScheduleLoading = useConfigStore((s) => s.setScheduleLoading);
  const retentionDays = useConfigStore((s) => s.retentionDays);
  const setRetentionDays = useConfigStore((s) => s.setRetentionDays);
  const retentionMaxPerDevice = useConfigStore((s) => s.retentionMaxPerDevice);
  const setRetentionMaxPerDevice = useConfigStore((s) => s.setRetentionMaxPerDevice);
  const activeRunTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const latestBackupRunIdRef = useRef<string | null>(null);
  useEffect(() => () => {
    if (activeRunTimerRef.current) {
      clearTimeout(activeRunTimerRef.current);
      activeRunTimerRef.current = null;
    }
  }, []);
  const loadConfigSnapshots = useCallback(async (
    deviceId?: string,
    options?: { requireFilter?: boolean; q?: string },
  ) => {
    const q = (options?.q ?? configSnapshotKeyword).trim();
    const requireFilter = options?.requireFilter ?? false;
    const hasAnyFilter = Boolean(deviceId || q);
    if (requireFilter && !hasAnyFilter) {
      setConfigSnapshots([]);
      setConfigSnapshotsLoading(false);
      return;
    }
    setConfigSnapshotsLoading(true);
    try {
      const params = new URLSearchParams();
      if (deviceId) params.set('device_id', deviceId);
      if (q) params.set('q', q);
      const qs = params.toString();
      const url = qs ? `/api/configs/snapshots?${qs}` : '/api/configs/snapshots';
      const resp = await fetch(url, { headers: authHeaders() });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        const detail = typeof err?.detail === 'string' ? err.detail : `HTTP ${resp.status}`;
        throw new Error(detail);
      }
      const data = (await resp.json()) as ConfigSnapshot[];
      setConfigSnapshots(data);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      showToast(
        language === 'zh' ? `加载配置快照失败：${detail}` : `Failed to load config snapshots: ${detail}`,
        'error',
      );
    } finally {
      setConfigSnapshotsLoading(false);
    }
  }, [configSnapshotKeyword, language, setConfigSnapshots, setConfigSnapshotsLoading, showToast]);
  const loadSnapshotContent = useCallback(async (snap: ConfigSnapshot): Promise<string> => {
    if (snap.content) return snap.content;
    try {
      const resp = await fetch(`/api/configs/snapshots/${snap.id}/content`, { headers: authHeaders() });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        const detail = typeof err?.detail === 'string' ? err.detail : `HTTP ${resp.status}`;
        throw new Error(detail);
      }
      const data = await resp.json();
      return String(data?.content ?? '');
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      showToast(
        language === 'zh' ? `加载配置内容失败：${detail}` : `Failed to load snapshot content: ${detail}`,
        'error',
      );
      throw err;
    }
  }, [language, showToast]);
  const loadScheduleConfig = useCallback(async () => {
    if (!automationAllowed) return;
    try {
      const resp = await fetch('/api/configs/schedule', { headers: authHeaders() });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const cfg = await resp.json();
      setScheduleEnabled(cfg.enabled ?? true);
      setScheduleCron(cfg.cron || '0 2 * * *');
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      showToast(
        language === 'zh' ? `加载定时备份配置失败：${detail}` : `Failed to load backup schedule: ${detail}`,
        'error',
      );
    }
  }, [automationAllowed, language, setScheduleEnabled, setScheduleCron, showToast]);
  const loadRetentionConfig = useCallback(async () => {
    if (!automationAllowed) return;
    try {
      const resp = await fetch('/api/configs/retention', { headers: authHeaders() });
      if (!resp.ok) {
        throw new Error(`HTTP ${resp.status}`);
      }
      const cfg = await resp.json();
      setRetentionDays(Number(cfg.max_days) || 90);
      setRetentionMaxPerDevice(Number(cfg.max_per_device) || 30);
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      showToast(
        language === 'zh' ? `加载保留策略失败：${detail}` : `Failed to load retention policy: ${detail}`,
        'error',
      );
    }
  }, [automationAllowed, language, setRetentionDays, setRetentionMaxPerDevice, showToast]);
  // Load schedule config once on auth only when automation is enabled
  useEffect(() => {
    if (isAuthenticated && automationAllowed) {
      loadScheduleConfig();
      loadRetentionConfig();
    }
  }, [isAuthenticated, automationAllowed, loadScheduleConfig, loadRetentionConfig]);
  // Trigger snapshot load only when entering backup tab.
  useEffect(() => {
    if (activeTab !== 'config' || configPage !== 'backup') return;
    loadConfigSnapshots(configCenterDevice?.id, { requireFilter: true });
  }, [activeTab, configPage, configCenterDevice?.id, loadConfigSnapshots]);
  const takeConfigSnapshot = useCallback(async (
    device: Device,
    trigger: ConfigSnapshot['trigger'] | 'retry' = 'manual',
  ): Promise<ConfigSnapshot | null> => {
    const manualTrigger = trigger === 'retry' ? 'retry' : 'manual';
    setIsTakingSnapshot(true);
    try {
      const resp = await fetch(`/api/configs/devices/${encodeURIComponent(device.id)}/backup`, {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ trigger: manualTrigger }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        const detail = typeof err?.detail === 'string'
          ? err.detail
          : (err?.detail?.message || err?.detail?.reason || `HTTP ${resp.status}`);
        showToast(
          language === 'zh'
            ? `${device.hostname} 配置备份失败：${detail}`
            : `Backup failed for ${device.hostname}: ${detail}`,
          'error',
        );
        return null;
      }
      const data = await resp.json();
      if (data?.status === 'success' && data?.snapshot) {
        const snap = data.snapshot as ConfigSnapshot;
        setConfigSnapshots((prev) => [snap, ...prev]);
        showToast(`${t('snapshotSaved')} ${device.hostname}`, 'success');
        return snap;
      }
      const reasonText = [data?.reason, data?.detail].filter(Boolean).join('：');
      showToast(
        language === 'zh'
          ? `${device.hostname} 配置备份失败${reasonText ? `（${reasonText}）` : ''}`
          : `Backup failed for ${device.hostname}${reasonText ? ` (${reasonText})` : ''}`,
        'error',
      );
      return null;
    } catch (err) {
      showToast(
        (language === 'zh' ? '配置备份请求失败：' : 'Snapshot request failed: ')
          + (err instanceof Error ? err.message : String(err)),
        'error',
      );
    } finally {
      setIsTakingSnapshot(false);
    }
    return null;
  }, [setIsTakingSnapshot, setConfigSnapshots, showToast, language, t]);
  const saveScheduleConfig = useCallback(async () => {
    if (!automationAllowed) {
      showToast(
        language === 'zh' ? '定时备份策略需要自动化模块授权' : 'Scheduled backup policies require the Automation module',
        'error',
      );
      return;
    }
    setScheduleLoading(true);
    try {
      const resp = await fetch('/api/configs/schedule', { method: 'PUT', headers: authHeaders(true), body: JSON.stringify({ enabled: scheduleEnabled, cron: scheduleCron }), });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        showToast(err.detail || 'Invalid schedule', 'error');
        return;
      }
      const retentionResp = await fetch('/api/configs/retention', {
        method: 'PUT',
        headers: authHeaders(true),
        body: JSON.stringify({ max_days: Math.max(1, Math.round(retentionDays)), max_per_device: Math.max(1, Math.round(retentionMaxPerDevice)), }),
      });
      if (!retentionResp.ok) {
        const err = await retentionResp.json().catch(() => ({}));
        showToast(err.detail || 'Invalid retention policy', 'error');
        return;
      }
      showToast(t('scheduleUpdated'), 'success');
    } catch (err) {
      const detail = err instanceof Error ? err.message : String(err);
      showToast(
        language === 'zh' ? `保存备份策略失败：${detail}` : `Failed to save backup policy: ${detail}`,
        'error',
      );
    } finally {
      setScheduleLoading(false);
    }
  }, [automationAllowed, language, scheduleEnabled, scheduleCron, retentionDays, retentionMaxPerDevice, setScheduleLoading, showToast, t]);
  const handleSearchConfigSnapshots = useCallback(async (query = configSnapshotKeyword) => {
    await loadConfigSnapshots(configCenterDevice?.id, { requireFilter: true, q: query });
  }, [configSnapshotKeyword, configCenterDevice?.id, loadConfigSnapshots]);
  const handleClearConfigSnapshotSearch = useCallback(async () => {
    setConfigSnapshotKeyword('');
    await loadConfigSnapshots(configCenterDevice?.id, { requireFilter: true, q: '' });
  }, [configCenterDevice?.id, loadConfigSnapshots, setConfigSnapshotKeyword]);
  const handleRunBackupAllOnline = useCallback(async () => {
    setIsTakingSnapshot(true);
    try {
      const resp = await fetch('/api/configs/manual-backup', {
        method: 'POST',
        headers: authHeaders(true),
        body: JSON.stringify({ device_ids: [], trigger: 'manual' }),
      });
      if (!resp.ok) {
        const err = await resp.json().catch(() => ({}));
        const detail = typeof err?.detail === 'string'
          ? err.detail
          : (err?.detail?.message || err?.detail?.reason || `HTTP ${resp.status}`);
        showToast(
          (language === 'zh' ? '触发备份失败：' : 'Failed to trigger backup: ') + detail,
          'error',
        );
        return;
      }
      const data = await resp.json();
      const runId = data?.run_id || null;
      latestBackupRunIdRef.current = runId;
      setActiveBackupRunId(runId);
      if (activeRunTimerRef.current) {
        clearTimeout(activeRunTimerRef.current);
        activeRunTimerRef.current = null;
      }
      await loadConfigSnapshots(configCenterDevice?.id, { requireFilter: true });
      const total = Number(data?.total || 0);
      const success = Number(data?.success || 0);
      const failed = Number(data?.failed || 0);
      if (total === 0) {
        showToast(
          language === 'zh' ? '没有可备份的授权网络设备' : 'No authorized network devices available to back up',
          'info',
        );
      } else {
        const firstFailure = Array.isArray(data?.devices)
          ? data.devices.find((item: { status?: string; hostname?: string; reason?: string }) => item?.status === 'failed')
          : null;
        const failHint = firstFailure
          ? ` (${firstFailure.hostname || ''}: ${firstFailure.reason || 'failed'})`
          : '';
        showToast(
          language === 'zh'
            ? `备份完成：${success} 成功${failed > 0 ? `，${failed} 失败${failHint}` : ''}`
            : `Backup complete: ${success} succeeded${failed > 0 ? `, ${failed} failed${failHint}` : ''}`,
          failed > 0 ? 'error' : 'success',
        );
      }
      if (runId) {
        activeRunTimerRef.current = setTimeout(() => {
          activeRunTimerRef.current = null;
          if (latestBackupRunIdRef.current === runId) {
            setActiveBackupRunId((cur) => (cur === runId ? null : cur));
          }
        }, 3000);
      }
    } catch (err) {
      showToast(
        (language === 'zh' ? '网络错误' : 'Network error')
          + `: ${err instanceof Error ? err.message : String(err)}`,
        'error',
      );
    } finally {
      setIsTakingSnapshot(false);
    }
  }, [language, showToast, setIsTakingSnapshot, setActiveBackupRunId, loadConfigSnapshots, configCenterDevice?.id]);
  const handleBackupSingleDevice = useCallback(async (deviceId: string) => {
    const device = devices.find((d) => d.id === deviceId);
    if (!device) return;
    await takeConfigSnapshot(device, 'manual');
  }, [devices, takeConfigSnapshot]);
  const handleCopyConfigContent = useCallback(async () => {
    const copied = await copyTextWithFallback(configViewContent);
    showToast(copied ? t('configCopied') : (language === 'zh' ? '复制失败' : 'Copy failed'), copied ? 'success' : 'error');
  }, [configViewContent, copyTextWithFallback, language, showToast, t]);
  const handleFetchLiveConfig = useCallback(async () => {
    if (!configCenterDevice) return;
    const snapshot = await takeConfigSnapshot(configCenterDevice);
    if (snapshot) {
      setConfigViewSnapshot(snapshot);
      setConfigViewContent(snapshot.content || '');
    }
  }, [configCenterDevice, takeConfigSnapshot, setConfigViewSnapshot, setConfigViewContent]);
  const handleOpenConfigSnapshot = useCallback(async (snapshot: ConfigSnapshot) => {
    try {
      const content = await loadSnapshotContent(snapshot);
      setConfigViewSnapshot({ ...snapshot, content });
      setConfigViewContent(content);
    } catch {
      // error toast already displayed by loadSnapshotContent
    }
  }, [loadSnapshotContent, setConfigViewSnapshot, setConfigViewContent]);
  const handleCopyConfigSnapshot = useCallback(async (snapshot: ConfigSnapshot) => {
    try {
      const content = await loadSnapshotContent(snapshot);
      const copied = await copyTextWithFallback(content);
      showToast(copied ? t('configCopied') : (language === 'zh' ? '复制失败' : 'Copy failed'), copied ? 'success' : 'error');
    } catch {
      // error toast already displayed by loadSnapshotContent
    }
  }, [loadSnapshotContent, copyTextWithFallback, language, showToast, t]);
  const handleRunScheduledBackupNow = useCallback(async () => {
    if (!automationAllowed) {
      showToast(
        language === 'zh' ? '定时备份策略需要自动化模块授权，请使用手动备份' : 'Scheduled backup requires the Automation module; use manual backup instead',
        'error',
      );
      return;
    }
    await handleRunBackupAllOnline();
  }, [automationAllowed, language, showToast, handleRunBackupAllOnline]);
  return {
    loadConfigSnapshots,
    loadSnapshotContent,
    saveScheduleConfig,
    handleSearchConfigSnapshots,
    handleClearConfigSnapshotSearch,
    handleRunBackupAllOnline,
    handleBackupSingleDevice,
    handleCopyConfigContent,
    handleFetchLiveConfig,
    handleOpenConfigSnapshot,
    handleCopyConfigSnapshot,
    handleRunScheduledBackupNow,
  };
};

