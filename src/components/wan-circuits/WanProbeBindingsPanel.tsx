import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { Pencil, Plus, RefreshCw, Save, Trash2, X } from 'lucide-react';
import { ActionButton, ActionIconButton } from '../ui/ActionIconButton';
import { alertPanelClass } from '../shared';
import type {
  WanProbeBinding,
  WanProbeBindingEvidenceRefreshResponse,
  WanProbeBindingPayload,
  WanProbeCapabilitiesResponse,
  WanProbePurpose,
  WanProbeTarget,
} from '../../types/wan-circuits';
import { EmptyState, ErrorState, ForbiddenState, LoadingState } from './WanCircuitStates';

interface Props {
  linkId: string;
  language: 'zh' | 'en';
  canEdit: boolean;
  showToast?: (message: string, type?: 'success' | 'error' | 'info') => void;
}

const authHeaders = (json = false): Record<string, string> => {
  const token = localStorage.getItem('netops_token');
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(json ? { 'Content-Type': 'application/json' } : {}),
  };
};

const parseError = async (response: Response, fallback: string) => {
  let message = '';
  try {
    const body = await response.json() as { detail?: { message?: string } | string; message?: string };
    message = typeof body.detail === 'string' ? body.detail : body.detail?.message || body.message || '';
  } catch {
    // Keep the localized fallback for non-JSON errors.
  }
  const error = new Error(message || fallback);
  (error as Error & { status?: number }).status = response.status;
  return error;
};

const PURPOSES: WanProbePurpose[] = ['availability', 'quality', 'application'];
const canonicalProbeType = (probeType?: string) => {
  const normalized = String(probeType || '').trim().toUpperCase().replace(/[\s-]+/g, '_');
  return ({
    ICMP: 'ICMP_PING', PING: 'ICMP_PING', TCP: 'TCP_CONNECT',
    HTTP: 'HTTP_GET', HTTPS: 'HTTPS_GET', DNS: 'DNS_RESOLVE',
  } as Record<string, string>)[normalized] || normalized;
};
const isIpLiteral = (host?: string) => {
  const value = String(host || '').trim();
  const ipv4Parts = value.split('.');
  if (ipv4Parts.length === 4 && ipv4Parts.every((part) => /^(0|[1-9]\d{0,2})$/.test(part) && Number(part) <= 255)) return true;
  const ipv6 = value.replace(/^\[|\]$/g, '');
  if (!ipv6.includes(':')) return false;
  try {
    return new URL(`http://[${ipv6}]/`).hostname.startsWith('[');
  } catch {
    return false;
  }
};
const supportedPurposes = (probeType?: string): WanProbePurpose[] => {
  const protocol = canonicalProbeType(probeType);
  if (protocol === 'ICMP_PING') return ['availability', 'quality'];
  if (protocol === 'TCP_CONNECT') return ['availability'];
  if (protocol === 'HTTP_GET' || protocol === 'HTTPS_GET' || protocol === 'DNS_RESOLVE') return ['application'];
  return [];
};

const purposeLabel = (purpose: WanProbePurpose, zh: boolean) => ({
  availability: zh ? '可用性' : 'Availability',
  quality: zh ? '质量' : 'Quality',
  application: zh ? '应用' : 'Application',
}[purpose]);

const scopeLabel = (scope: string, zh: boolean) => ({
  access_segment: zh ? '接入段' : 'Access segment',
  end_to_end_service: zh ? '端到端服务' : 'End-to-end service',
  application: zh ? '应用' : 'Application',
}[scope] || scope);

const routeModeLabel = (mode: string, zh: boolean) => ({
  default: zh ? '默认路由' : 'Default route',
  source_ip: zh ? '来源 IP' : 'Source IP',
  source_interface: zh ? '来源接口' : 'Source interface',
  vrf: 'VRF',
}[mode] || mode);

const executorTypeLabel = (type: string, zh: boolean) => ({
  platform: zh ? '平台执行器' : 'Platform executor',
  device_native: zh ? '设备原生' : 'Device native',
  agent: zh ? '探针 Agent' : 'Probe agent',
}[type] || type);

const evidenceLabel = (status: string | null | undefined, zh: boolean) => {
  if (status === 'verified') return zh ? '已验证' : 'Verified';
  if (status === 'expired' || status === 'path_evidence_expired' || status === 'path_evidence_stale') return zh ? '证据过期' : 'Evidence expired';
  if (status === 'configuration_changed' || status === 'context_changed' || status === 'path_evidence_context_version_mismatch') return zh ? '配置已变化' : 'Configuration changed';
  if (status === 'insufficient_capability' || status === 'unsupported' || status === 'path_capability_unsupported') return zh ? '执行能力不足' : 'Executor capability unavailable';
  if (status === 'source_ip_configured_unverified' || status === 'source_ip_only') return zh ? '来源地址已配置，路径未验证' : 'Source configured; path unverified';
  if (status === 'insufficient_default_route' || status === 'default_route_unverified') return zh ? '默认路由未验证' : 'Default route unverified';
  if (status === 'unverified' || !status) return zh ? '未验证' : 'Unverified';
  return status;
};

const evidenceDirectionLabel = (direction: string | null | undefined, status: string | null | undefined, zh: boolean) => {
  if (direction === 'forward_only') {
    if (status === 'verified') {
      return zh
        ? '仅正向路径已验证 / 不代表双向线路 SLA'
        : 'Forward path verified only / does not establish bidirectional circuit SLA';
    }
    return zh ? '仅正向路径证据 / 不代表双向线路 SLA' : 'Forward-only path evidence / does not establish bidirectional circuit SLA';
  }
  if (direction === 'bidirectional') {
    return status === 'verified'
      ? (zh ? '双向路径已验证' : 'Bidirectional path verified')
      : (zh ? '双向路径证据' : 'Bidirectional path evidence');
  }
  return '';
};

const optionReason = (reason: string | null | undefined, zh: boolean) => reason || (zh ? '该执行上下文未提供此能力' : 'This execution context does not provide this capability');

const endpointBindingReason = (endpoint: WanProbeCapabilitiesResponse['endpoints'][number] | undefined, zh: boolean) => {
  if (!endpoint) return zh ? '所选端点未配置或已失效。' : 'The selected endpoint is not configured or no longer exists.';
  if (endpoint.endpoint_type !== 'managed') return zh ? '非托管端点不能用于探测绑定。' : 'Unmanaged endpoints cannot be used for probe bindings.';
  if (endpoint.binding_valid === true) return '';
  if (!endpoint.device_id || !endpoint.interface_id) {
    return zh ? '线路端点未关联设备或接口。' : 'The circuit endpoint is missing its device or interface mapping.';
  }
  if (!endpoint.cmdb_device_id || endpoint.cmdb_device_id !== endpoint.device_id) {
    return zh ? 'CMDB 中未找到对应设备，或设备 ID 已变化。' : 'The CMDB device is missing or its ID no longer matches the endpoint.';
  }
  if ((endpoint.cmdb_device_tenant_id || 'tenant-default') !== (endpoint.tenant_id || 'tenant-default')) {
    return zh ? 'CMDB 设备不属于线路所在租户。' : 'The CMDB device does not belong to the circuit tenant.';
  }
  if (endpoint.site_id && endpoint.cmdb_device_site_id && endpoint.site_id !== endpoint.cmdb_device_site_id) {
    return zh ? '设备当前站点已变化，需先同步线路端点。' : 'The device has moved to another site; sync the circuit endpoint first.';
  }
  if (!endpoint.cmdb_interface_id || endpoint.cmdb_interface_id !== endpoint.interface_id) {
    return zh ? 'CMDB 中未找到对应接口，或接口 ID 已变化。' : 'The CMDB interface is missing or its ID no longer matches the endpoint.';
  }
  if (endpoint.cmdb_interface_device_id !== endpoint.device_id) {
    return zh ? 'CMDB 接口所属设备与线路绑定设备不一致。' : 'The CMDB interface belongs to a different device than the circuit endpoint.';
  }
  if (!Number.isInteger(endpoint.if_index) || (endpoint.if_index || 0) <= 0 || endpoint.cmdb_if_index !== endpoint.if_index) {
    return zh ? '接口 ifIndex 与 CMDB 当前值不一致或无效。' : 'The interface ifIndex is invalid or does not match the current CMDB value.';
  }
  return zh
    ? 'CMDB 设备/接口/ifIndex 映射校验失败，请重新选择或同步端点。'
    : 'CMDB device/interface/ifIndex validation failed; reselect or sync the endpoint.';
};

export const WanProbeBindingsPanel: React.FC<Props> = ({ linkId, language, canEdit, showToast }) => {
  const zh = language === 'zh';
  const [targets, setTargets] = useState<WanProbeTarget[]>([]);
  const [bindings, setBindings] = useState<WanProbeBinding[]>([]);
  const [capabilities, setCapabilities] = useState<WanProbeCapabilitiesResponse | null>(null);
  const [selectedBinding, setSelectedBinding] = useState<WanProbeBinding | null>(null);
  const [targetId, setTargetId] = useState('');
  const [purpose, setPurpose] = useState<string>('availability');
  const [probeScope, setProbeScope] = useState<string>('access_segment');
  const [endpointSide, setEndpointSide] = useState<string>('A');
  const [executorType, setExecutorType] = useState<string>('platform');
  const [executorId, setExecutorId] = useState('');
  const [routeMode, setRouteMode] = useState<string>('default');
  const [sourceIp, setSourceIp] = useState('');
  const [sourceInterfaceId, setSourceInterfaceId] = useState('');
  const [vrfName, setVrfName] = useState('');
  const [priority, setPriority] = useState('100');
  const [enabled, setEnabled] = useState(true);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [capabilityError, setCapabilityError] = useState('');
  const [refreshingBindingIds, setRefreshingBindingIds] = useState<string[]>([]);
  const [refreshErrors, setRefreshErrors] = useState<Record<string, string>>({});
  const [forbidden, setForbidden] = useState(false);

  const load = useCallback(async (signal: AbortSignal) => {
    setLoading(true);
    setError('');
    setCapabilityError('');
    setForbidden(false);
    const [targetResponse, bindingResponse] = await Promise.all([
      fetch('/api/monitoring/outbound-targets', { headers: authHeaders(), signal }),
      fetch(`/api/monitoring/wan-probe-bindings?link_id=${encodeURIComponent(linkId)}`, { headers: authHeaders(), signal }),
    ]);
    if (!targetResponse.ok) throw await parseError(targetResponse, zh ? '探针目标加载失败' : 'Probe targets failed to load');
    if (!bindingResponse.ok) throw await parseError(bindingResponse, zh ? '探针绑定加载失败' : 'Probe bindings failed to load');

    const targetBody = await targetResponse.json() as { items?: WanProbeTarget[] };
    const bindingBody = await bindingResponse.json() as { items?: WanProbeBinding[] };
    setTargets(targetBody.items || []);
    setBindings(bindingBody.items || []);

    try {
      const capabilityResponse = await fetch(
        `/api/monitoring/wan-probe-capabilities?link_id=${encodeURIComponent(linkId)}`,
        { headers: authHeaders(), signal },
      );
      if (!capabilityResponse.ok) throw await parseError(capabilityResponse, zh ? '探针能力加载失败' : 'Probe capabilities failed to load');
      const capabilityBody = await capabilityResponse.json() as WanProbeCapabilitiesResponse;
      if (!Array.isArray(capabilityBody.executors) || !Array.isArray(capabilityBody.endpoints)) {
        throw new Error(zh ? '探针能力响应格式无效' : 'Probe capability response is invalid');
      }
      setCapabilities(capabilityBody);
    } catch (cause) {
      if (signal.aborted) return;
      setCapabilities(null);
      setCapabilityError(cause instanceof Error ? cause.message : (zh ? '探针能力不可用' : 'Probe capabilities are unavailable'));
    }
    if (!signal.aborted) setLoading(false);
  }, [linkId, zh]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal).catch((cause: unknown) => {
      if (controller.signal.aborted) return;
      setLoading(false);
      if ((cause as Error & { status?: number }).status === 403) setForbidden(true);
      else setError(cause instanceof Error ? cause.message : (zh ? '探针绑定加载失败' : 'Probe bindings failed to load'));
    });
    return () => controller.abort();
  }, [load, zh]);

  const availableTargets = useMemo(
    () => targets.filter((target) => target.is_active !== false || bindings.some((binding) => binding.target_id === target.id)),
    [targets, bindings],
  );
  const selectedTarget = targets.find((target) => target.id === targetId);
  const allowedPurposes = supportedPurposes(selectedTarget?.probe_type);
  const selectedExecutor = capabilities?.executors.find((executor) => executor.id === executorId)
    || capabilities?.executors.find((executor) => executor.type === executorType);
  const selectedEndpoint = capabilities?.endpoints.find((endpoint) => endpoint.side === endpointSide);

  useEffect(() => {
    if (selectedBinding || executorId || !capabilities) return;
    const preferred = capabilities.executors.find((executor) => executor.type === executorType && executor.online)
      || capabilities.executors.find((executor) => executor.online);
    if (preferred) {
      setExecutorId(preferred.id);
      setExecutorType(preferred.type);
    }
  }, [capabilities, executorId, executorType, selectedBinding]);

  const availableScopes = selectedExecutor?.probe_scopes || [];
  const availableRouteModes = selectedExecutor?.route_modes || [];
  const scopeOption = availableScopes.find((option) => option.scope === probeScope);
  const routeOption = availableRouteModes.find((option) => option.mode === routeMode);
  const selectedExecutorOnline = Boolean(selectedExecutor?.online);
  const selectedEndpointReason = endpointBindingReason(selectedEndpoint, zh);
  const applicationScopeEligibilityReason = () => purpose !== 'application'
    ? (zh ? '应用范围必须使用应用探测用途。' : 'Application scope requires the application probe purpose.')
    : !['HTTP_GET', 'HTTPS_GET', 'DNS_RESOLVE'].includes(canonicalProbeType(selectedTarget?.probe_type))
      ? (zh ? '所选目标协议不支持应用探测。' : 'The selected target protocol does not support application probes.')
      : '';
  const applicationScopeReason = probeScope === 'application' ? applicationScopeEligibilityReason() : '';
  const selectedScopeSupported = Boolean(scopeOption?.supported && !selectedEndpointReason && !applicationScopeReason);
  const capabilityAllowsSave = Boolean(
    capabilities
    && selectedExecutorOnline
    && !selectedEndpointReason
    && selectedScopeSupported
    && routeOption?.supported,
  );
  const missingRouteValue = (routeMode === 'source_ip' && !sourceIp.trim())
    || (routeMode === 'source_interface' && !sourceInterfaceId)
    || (routeMode === 'vrf' && !selectedExecutor?.vrf_names?.includes(vrfName));
  const targetRouteReason = routeMode === 'vrf' && (canonicalProbeType(selectedTarget?.probe_type) !== 'ICMP_PING' || !isIpLiteral(selectedTarget?.host))
    ? (zh ? 'VRF 仅支持目标为 IP 地址的 ICMP 探测。' : 'VRF probes require an explicit IP address and ICMP.')
    : routeMode === 'source_ip'
    && purpose === 'application'
    && canonicalProbeType(selectedTarget?.probe_type) === 'DNS_RESOLVE'
    && !isIpLiteral(selectedTarget?.host)
    ? (zh ? 'DNS 主机名目标不支持来源 IP 绑定；仅 IP 字面量目标支持。' : 'DNS hostname targets do not support source IP binding; only IP literal targets are supported.')
    : '';
  const purposeSupported = allowedPurposes.includes(purpose as WanProbePurpose);
  const canSubmit = canEdit && !saving && Boolean(targetId) && purposeSupported && capabilityAllowsSave && !missingRouteValue && !targetRouteReason;

  const resetForm = () => {
    setSelectedBinding(null);
    setTargetId('');
    setPurpose('availability');
    setProbeScope('access_segment');
    setEndpointSide('A');
    setExecutorType('platform');
    setExecutorId('');
    setRouteMode('default');
    setSourceIp('');
    setSourceInterfaceId('');
    setVrfName('');
    setPriority('100');
    setEnabled(true);
  };

  const changeTarget = (nextTargetId: string) => {
    setTargetId(nextTargetId);
    if (!selectedBinding) {
      const nextTarget = targets.find((target) => target.id === nextTargetId);
      const nextPurposes = supportedPurposes(nextTarget?.probe_type);
      const nextPurpose = nextPurposes.length && !nextPurposes.includes(purpose as WanProbePurpose)
        ? nextPurposes[0]
        : purpose as WanProbePurpose;
      if (nextPurpose !== purpose) setPurpose(nextPurpose);
      if (nextPurpose === 'application') setProbeScope('application');
      else if (purpose === 'application') setProbeScope('access_segment');
    }
  };

  const changePurpose = (nextPurpose: WanProbePurpose) => {
    setPurpose(nextPurpose);
    if (selectedBinding) return;
    if (nextPurpose === 'application') setProbeScope('application');
    else if (purpose === 'application') setProbeScope('access_segment');
  };

  const editBinding = (binding: WanProbeBinding) => {
    const activeExecutor = capabilities?.executors.find((executor) => executor.id === binding.executor_id)
      || capabilities?.executors.find((executor) => executor.type === (binding.executor_type || 'platform') && executor.online)
      || capabilities?.executors.find((executor) => executor.online);
    setSelectedBinding(binding);
    setTargetId(binding.target_id);
    setPurpose(binding.purpose || 'availability');
    setProbeScope(binding.probe_scope || 'access_segment');
    setEndpointSide(binding.endpoint_side || 'A');
    setExecutorType(binding.executor_type || 'platform');
    setExecutorId(binding.executor_id || activeExecutor?.id || '');
    setRouteMode(binding.route_mode || 'default');
    setSourceIp(binding.source_ip || '');
    setSourceInterfaceId(binding.source_interface_id || '');
    setVrfName(binding.vrf_name || '');
    setPriority(String(binding.priority ?? 100));
    setEnabled(binding.enabled !== false);
  };

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canSubmit) return;
    setSaving(true);
    const payload: WanProbeBindingPayload = {
      link_id: linkId,
      target_id: targetId,
      purpose,
      probe_scope: probeScope,
      endpoint_side: endpointSide,
      executor_type: executorType,
      executor_id: executorId,
      route_mode: routeMode,
      source_ip: routeMode === 'source_ip' ? sourceIp.trim() : sourceIp,
      source_interface_id: sourceInterfaceId,
      vrf_name: routeMode === 'vrf' ? vrfName.trim() : '',
      priority: Math.max(1, Number(priority) || 100),
      enabled,
      ...(selectedBinding ? { expected_version: selectedBinding.binding_configuration_version ?? 1 } : {}),
    };
    try {
      const response = await fetch(
        selectedBinding ? `/api/monitoring/wan-probe-bindings/${encodeURIComponent(selectedBinding.id)}` : '/api/monitoring/wan-probe-bindings',
        { method: selectedBinding ? 'PATCH' : 'POST', headers: authHeaders(true), body: JSON.stringify(payload) },
      );
      if (!response.ok) throw await parseError(response, zh ? '探针绑定保存失败' : 'Probe binding save failed');
      resetForm();
      await load(new AbortController().signal);
      showToast?.(zh ? '探针绑定已保存' : 'Probe binding saved', 'success');
    } catch (cause) {
      if ((cause as Error & { status?: number }).status === 403) setForbidden(true);
      else {
        const message = cause instanceof Error ? cause.message : (zh ? '探针绑定保存失败' : 'Probe binding save failed');
        setError(message);
        showToast?.(message, 'error');
      }
    } finally {
      setSaving(false);
    }
  };

  const remove = async (binding: WanProbeBinding) => {
    if (!canEdit || !window.confirm(zh ? '确认删除此探针绑定？' : 'Delete this probe binding?')) return;
    try {
      const response = await fetch(`/api/monitoring/wan-probe-bindings/${encodeURIComponent(binding.id)}`, {
        method: 'DELETE',
        headers: authHeaders(),
      });
      if (!response.ok) throw await parseError(response, zh ? '探针绑定删除失败' : 'Probe binding delete failed');
      await load(new AbortController().signal);
      showToast?.(zh ? '探针绑定已删除' : 'Probe binding deleted', 'success');
    } catch (cause) {
      if ((cause as Error & { status?: number }).status === 403) setForbidden(true);
      else {
        const message = cause instanceof Error ? cause.message : (zh ? '探针绑定删除失败' : 'Probe binding delete failed');
        setError(message);
        showToast?.(message, 'error');
      }
    }
  };

  const refreshEvidence = async (binding: WanProbeBinding) => {
    if (!canEdit || refreshingBindingIds.includes(binding.id)) return;
    setRefreshingBindingIds((current) => [...new Set([...current, binding.id])]);
    setRefreshErrors((current) => {
      const next = { ...current };
      delete next[binding.id];
      return next;
    });
    try {
      const response = await fetch(
        `/api/monitoring/wan-probe-bindings/${encodeURIComponent(binding.id)}/refresh-evidence`,
        { method: 'POST', headers: authHeaders() },
      );
      if (!response.ok) throw await parseError(response, zh ? '路径证据刷新失败' : 'Path evidence refresh failed');
      const body = await response.json() as WanProbeBindingEvidenceRefreshResponse;
      const refreshedEvidence = body.item?.route_evidence;
      if (!refreshedEvidence) throw new Error(zh ? '后端未返回路径证据状态' : 'The server did not return a path evidence status');

      setBindings((current) => current.map((item) => item.id === binding.id
        ? { ...item, route_evidence: refreshedEvidence }
        : item));
      await load(new AbortController().signal);

      const evidenceStatus = refreshedEvidence.evidence_status;
      const directionLabel = evidenceDirectionLabel(refreshedEvidence.path_direction, evidenceStatus, zh);
      const evidenceReason = refreshedEvidence.reason;
      const summary = `${evidenceLabel(evidenceStatus, zh)}${directionLabel ? ` · ${directionLabel}` : ''}${evidenceReason ? ` · ${evidenceReason}` : ''}`;
      showToast?.(zh ? `路径证据已刷新：${summary}` : `Path evidence refreshed: ${summary}`, evidenceStatus === 'verified' ? 'success' : 'info');
    } catch (cause) {
      if ((cause as Error & { status?: number }).status === 403) setForbidden(true);
      else {
        const message = cause instanceof Error ? cause.message : (zh ? '路径证据刷新失败' : 'Path evidence refresh failed');
        setRefreshErrors((current) => ({ ...current, [binding.id]: message }));
        showToast?.(message, 'error');
      }
    } finally {
      setRefreshingBindingIds((current) => current.filter((id) => id !== binding.id));
    }
  };

  const capabilityNote = capabilityError || (!capabilities ? (zh ? '能力信息不可用，当前不能安全保存绑定。' : 'Capabilities are unavailable, so bindings cannot be saved safely.') : '');
  const selectedRouteReason = targetRouteReason || (routeOption?.supported ? '' : optionReason(routeOption?.reason, zh));
  const selectedScopeReason = selectedEndpointReason || applicationScopeReason || (scopeOption?.supported ? '' : optionReason(scopeOption?.reason, zh));
  const executorReason = selectedExecutor?.online ? '' : selectedExecutor?.reason || (zh ? '执行器离线或未注册。' : 'Executor is offline or not registered.');

  return (
    <section className={`${alertPanelClass} p-4`} aria-label={zh ? '探针绑定' : 'Probe bindings'}>
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '探针绑定' : 'Probe bindings'}</h3>
          <p className="mt-1 text-[11px] text-[var(--muted-text)]">
            {zh ? 'SLA 策略只设定目标；还需启用“可用性”探针，并由支持路径核验的执行器采样，才会产生线路健康和 SLA 时段。目标可达本身不证明经过这条专线。' : 'An SLA policy sets targets only. Enable an availability probe and use an executor that verifies the route to create circuit health and SLA slots. Target reachability alone does not prove traffic used this circuit.'}
          </p>
        </div>
        {!canEdit && <span className="rounded-full bg-slate-100 px-2 py-1 text-[10px] text-slate-600">{zh ? '只读' : 'Read only'}</span>}
      </div>

      {forbidden ? <div className="mt-3"><ForbiddenState message={zh ? '当前账号无权查看或编辑探针绑定。' : 'Your account cannot view or edit probe bindings.'} /></div>
        : loading ? <div className="mt-3"><LoadingState label={zh ? '加载探针绑定…' : 'Loading probe bindings…'} /></div>
          : error ? <div className="mt-3"><ErrorState title={zh ? '探针绑定加载失败' : 'Probe bindings failed'} message={error} onAction={() => { const controller = new AbortController(); void load(controller.signal); }} actionLabel={zh ? '重试' : 'Retry'} /></div>
            : <>
              {capabilityNote && <p className="mt-3 rounded-md border border-amber-300 bg-amber-50 px-3 py-2 text-[11px] text-amber-800" role="status">{capabilityNote}</p>}
              {canEdit && <form onSubmit={save} className="mt-3 grid gap-2 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3 sm:grid-cols-2 lg:grid-cols-4">
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '探针目标' : 'Probe target'}
                  <select value={targetId} onChange={(event) => changeTarget(event.target.value)} aria-label={zh ? '探针目标' : 'Probe target'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    <option value="">{zh ? '选择已有目标' : 'Select target'}</option>
                    {availableTargets.map((target) => <option key={target.id} value={target.id}>{target.target_name} · {target.probe_type}</option>)}
                  </select>
                </label>
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '探针用途' : 'Probe purpose'}
                  <select value={purpose} onChange={(event) => changePurpose(event.target.value as WanProbePurpose)} aria-label={zh ? '探针用途' : 'Probe purpose'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    {!PURPOSES.includes(purpose as WanProbePurpose) && <option value={purpose} disabled>{purpose} · {zh ? '未知值已保留' : 'unknown value preserved'}</option>}
                    {PURPOSES.map((option) => <option key={option} value={option} disabled={!allowedPurposes.includes(option)}>{purposeLabel(option, zh)} · {option}{!allowedPurposes.includes(option) ? (zh ? '（协议不支持）' : ' (unsupported)') : ''}</option>)}
                  </select>
                </label>
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '测量范围' : 'Probe scope'}
                  <select value={probeScope} onChange={(event) => setProbeScope(event.target.value)} aria-label={zh ? '测量范围' : 'Probe scope'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    {availableScopes.map((option) => {
                      const localReason = selectedEndpointReason || (option.scope === 'application' ? applicationScopeEligibilityReason() : '');
                      const supported = option.supported && !localReason;
                      const reason = localReason || option.reason || (zh ? '不支持' : 'unsupported');
                      return <option key={option.scope} value={option.scope} disabled={!supported}>{scopeLabel(option.scope, zh)}{!supported ? ` · ${reason}` : ''}</option>;
                    })}
                    {!availableScopes.some((option) => option.scope === probeScope) && <option value={probeScope} disabled>{scopeLabel(probeScope, zh)} · {zh ? '能力不可用' : 'capability unavailable'}</option>}
                  </select>
                  {selectedScopeReason && <span className="mt-1 block text-[10px] text-amber-700">{selectedScopeReason}</span>}
                </label>
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '端点' : 'Endpoint'}
                  <select value={endpointSide} onChange={(event) => setEndpointSide(event.target.value)} aria-label={zh ? '端点' : 'Endpoint side'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    {(['A', 'Z'] as const).map((side) => {
                      const endpoint = capabilities?.endpoints.find((item) => item.side === side);
                      const endpointReason = endpointBindingReason(endpoint, zh);
                      const endpointCanBeBound = Boolean(endpoint && !endpointReason);
                      const endpointLabel = endpoint
                        ? `${endpoint.endpoint_name || endpoint.interface_id || endpoint.endpoint_type}${endpointCanBeBound ? '' : ` · ${endpointReason}`}`
                        : (zh ? '未配置' : 'not configured');
                      return <option key={side} value={side} disabled={!endpointCanBeBound}>{side} · {endpointLabel}</option>;
                    })}
                  </select>
                  {selectedEndpointReason && <span className="mt-1 block text-[10px] text-amber-700" role="status">{selectedEndpointReason}</span>}
                </label>
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '执行器' : 'Executor'}
                  <select value={executorId} onChange={(event) => {
                    const next = capabilities?.executors.find((executor) => executor.id === event.target.value);
                    setExecutorId(event.target.value);
                    if (next) setExecutorType(next.type);
                  }} aria-label={zh ? '执行器' : 'Executor'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    {capabilities?.executors.map((executor) => <option key={executor.id} value={executor.id} disabled={!executor.online}>{executor.label} · {executorTypeLabel(executor.type, zh)}{!executor.online ? ` · ${executor.reason || (zh ? '离线' : 'offline')}` : ''}</option>)}
                    {executorId && !capabilities?.executors.some((executor) => executor.id === executorId) && <option value={executorId} disabled>{executorId} · {zh ? '能力不可用' : 'capability unavailable'}</option>}
                  </select>
                  {executorReason && <span className="mt-1 block text-[10px] text-amber-700">{executorReason}</span>}
                </label>
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '路由模式' : 'Route mode'}
                  <select value={routeMode} onChange={(event) => setRouteMode(event.target.value)} aria-label={zh ? '路由模式' : 'Route mode'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    {availableRouteModes.map((option) => <option key={option.mode} value={option.mode} disabled={!option.supported}>{routeModeLabel(option.mode, zh)}{!option.supported ? ` · ${option.reason || (zh ? '不支持' : 'unsupported')}` : ''}</option>)}
                    {!availableRouteModes.some((option) => option.mode === routeMode) && <option value={routeMode} disabled>{routeModeLabel(routeMode, zh)} · {zh ? '能力不可用' : 'capability unavailable'}</option>}
                  </select>
                  {selectedRouteReason && <span className="mt-1 block text-[10px] text-amber-700">{selectedRouteReason}</span>}
                </label>
                {routeMode === 'source_ip' && <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '来源 IP' : 'Source IP'}
                  <input value={sourceIp} onChange={(event) => setSourceIp(event.target.value)} aria-label={zh ? '来源 IP' : 'Source IP'} placeholder={zh ? '仅配置，不代表路径已验证' : 'Configuration only; not path proof'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]" />
                </label>}
                {routeMode === 'source_interface' && <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '来源接口' : 'Source interface'}
                  <select value={sourceInterfaceId} onChange={(event) => setSourceInterfaceId(event.target.value)} aria-label={zh ? '来源接口' : 'Source interface'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    <option value="">{zh ? '选择端点接口' : 'Select endpoint interface'}</option>
                    {sourceInterfaceId && !capabilities?.endpoints.some((endpoint) => endpoint.interface_id === sourceInterfaceId) && <option value={sourceInterfaceId} disabled>{sourceInterfaceId} · {zh ? '接口能力不可用' : 'interface capability unavailable'}</option>}
                    {capabilities?.endpoints.filter((endpoint) => endpoint.side === endpointSide && endpoint.interface_id).map((endpoint) => <option key={endpoint.id} value={endpoint.interface_id || ''}>{endpoint.endpoint_name || endpoint.interface_id}</option>)}
                  </select>
                </label>}
                {routeMode === 'vrf' && <label className="text-[10px] font-semibold text-[var(--muted-text)]">VRF
                  <select value={vrfName} onChange={(event) => setVrfName(event.target.value)} aria-label="VRF" className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]">
                    <option value="">{zh ? '选择 VRF' : 'Select VRF'}</option>
                    {vrfName && !selectedExecutor?.vrf_names?.includes(vrfName) && <option value={vrfName} disabled>{vrfName}</option>}
                    {selectedExecutor?.vrf_names?.map((name) => <option key={name} value={name}>{name}</option>)}
                  </select>
                </label>}
                <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '优先级' : 'Priority'}
                  <input type="number" min="1" value={priority} onChange={(event) => setPriority(event.target.value)} aria-label={zh ? '优先级' : 'Priority'} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 py-2 text-xs text-[var(--ui-fg)]" />
                </label>
                <label className="flex items-end gap-2 pb-2 text-xs text-[var(--muted-text)]"><input type="checkbox" checked={enabled} onChange={(event) => setEnabled(event.target.checked)} />{zh ? '启用' : 'Enabled'}</label>
                <div className="flex items-end gap-2">
                  <ActionButton icon={selectedBinding ? Save : Plus} variant="accent" size="sm" type="submit" disabled={!canSubmit}>{saving ? (zh ? '保存中…' : 'Saving…') : (selectedBinding ? (zh ? '保存修改' : 'Save changes') : (zh ? '添加绑定' : 'Add binding'))}</ActionButton>
                  {selectedBinding && <ActionButton icon={X} size="sm" onClick={resetForm}>{zh ? '取消' : 'Cancel'}</ActionButton>}
                </div>
              </form>}
              {capabilities?.executors.length ? <p className="mt-2 text-[10px] text-[var(--muted-text)]">
                {selectedExecutor?.supports_path_verification
                  ? (zh ? '该执行器可以提供路径核验；探测成功仍需通过证据校验后才进入 SLA。' : 'This executor can provide path verification; a successful probe still needs valid evidence before entering SLA.')
                  : (zh ? '当前执行器不能验证实际路径。探测结果会保留为诊断证据，不会标记线路 SLA 可用。' : 'The selected executor cannot verify the actual path. Probe results remain diagnostic and will not mark circuit SLA as available.')}
              </p> : null}
              {bindings.length === 0 ? <div className="mt-3"><EmptyState title={zh ? '暂无探针绑定' : 'No probe bindings'} message={availableTargets.length ? (zh ? '可从已有探针目标中添加绑定。' : 'Add a binding from an existing probe target.') : (zh ? '当前租户没有可用的探针目标。' : 'No probe targets are available for this tenant.')} /></div>
                : <div className="mt-3 space-y-2">{bindings.map((binding) => <div key={binding.id} className="rounded-lg border border-[var(--ui-border)] p-3">
                  <div className="flex flex-wrap items-start justify-between gap-2">
                    <div className="min-w-0">
                      <p className="truncate text-xs font-semibold text-[var(--heading-text)]">{binding.target_name || binding.target_id} · {binding.probe_type || '--'}</p>
                      <p className="mt-1 text-[10px] text-[var(--muted-text)]">
                        {binding.host || '--'} · {routeModeLabel(binding.route_mode, zh)}{binding.route_mode === 'source_ip' ? ` · ${binding.source_ip || '--'}` : ''}
                        {' · '}{PURPOSES.includes((binding.purpose || 'availability') as WanProbePurpose) ? purposeLabel((binding.purpose || 'availability') as WanProbePurpose, zh) : binding.purpose}
                        {' · '}{scopeLabel(binding.probe_scope || 'access_segment', zh)} · {binding.endpoint_side || 'A'}
                        {' · '}{executorTypeLabel(binding.executor_type || 'platform', zh)}
                        {' · '}priority {binding.priority ?? 100}
                      </p>
                    </div>
                    <div className="flex items-center gap-1">{canEdit && <>
                      <ActionIconButton
                        icon={RefreshCw}
                        label={refreshingBindingIds.includes(binding.id) ? (zh ? '正在刷新路径证据' : 'Refreshing path evidence') : (zh ? '刷新路径证据' : 'Refresh path evidence')}
                        disabled={refreshingBindingIds.includes(binding.id)}
                        iconClassName={refreshingBindingIds.includes(binding.id) ? 'animate-spin' : undefined}
                        onClick={() => void refreshEvidence(binding)}
                      />
                      <ActionIconButton icon={Pencil} label={zh ? '编辑绑定' : 'Edit binding'} onClick={() => editBinding(binding)} />
                      <ActionIconButton icon={Trash2} label={zh ? '删除绑定' : 'Delete binding'} variant="danger" onClick={() => void remove(binding)} />
                    </>}</div>
                  </div>
                  <p className="mt-2 text-[10px] text-amber-700">
                    {zh ? '路径证据' : 'Route evidence'}：{evidenceLabel(binding.route_evidence?.evidence_status, zh)}
                    {evidenceDirectionLabel(binding.route_evidence?.path_direction, binding.route_evidence?.evidence_status, zh) && ` · ${evidenceDirectionLabel(binding.route_evidence?.path_direction, binding.route_evidence?.evidence_status, zh)}`}
                    {binding.route_evidence?.reason && ` · ${binding.route_evidence.reason}`}
                    {' · '}{binding.route_evidence?.evidence_status === 'verified'
                      ? (zh ? 'SLA 仍按覆盖和策略判断' : 'SLA still depends on coverage and policy')
                      : (zh ? '目标可达不等于路径已验证或 SLA 达标' : 'Target reachability does not verify the path or establish SLA')}
                  </p>
                  {refreshErrors[binding.id] && <p className="mt-1 text-[10px] text-rose-700" role="alert">{refreshErrors[binding.id]}</p>}
                </div>)}</div>}
            </>}
    </section>
  );
};
