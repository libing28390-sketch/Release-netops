import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Edit2, Plus, RefreshCw, Save, Trash2, X } from 'lucide-react';
import { Link } from 'react-router-dom';
import Pagination from '../Pagination';
import { ActionButton } from '../ui/ActionIconButton';
import { alertPanelClass } from '../shared';
import type { WanCircuitOptions } from '../../types/wan-circuits';
import type {
  WanLogicalServiceEndpoint,
  WanLogicalServiceEndpointRole,
  WanLogicalServiceItem,
  WanLogicalServiceListResponse,
  WanLogicalServiceMember,
  WanLogicalServiceOverviewResponse,
  WanLogicalServicePayload,
  WanLogicalServiceStatus,
  WanLogicalServiceSummary,
  WanLogicalServiceType,
  WanServiceCorrelationEvent,
  WanServiceCorrelationListResponse,
  WanServicePathScope,
  WanServiceSlaResponse,
} from '../../types/wan-services';
import { EmptyState, ErrorState, ForbiddenState, LoadingState } from './WanCircuitStates';

type Language = 'zh' | 'en';
type CircuitCandidate = { id: string; link_name: string; circuit_number?: string; site_name?: string };
type MemberDraft = { circuit_id: string; membership_role: string; sort_order: number };
type EndpointDraft = WanLogicalServiceEndpoint;
type ServiceDraft = {
  name: string;
  service_code: string;
  service_type: WanLogicalServiceType | string;
  description: string;
  status: WanLogicalServiceStatus;
  endpoints: EndpointDraft[];
  members: MemberDraft[];
};

interface Props {
  language: Language;
  canEdit: boolean;
  sites: WanCircuitOptions['sites'];
  showToast?: (message: string, type?: 'success' | 'error' | 'info') => void;
}

const SERVICE_TYPES: WanLogicalServiceType[] = ['unknown', 'l3vpn', 'l2vpn', 'sdwan_overlay', 'ipsec_vpn', 'cloud_private', 'other'];
const SERVICE_STATUSES = ['active', 'inactive', 'retired'] as const;
const ENDPOINT_ROLES: WanLogicalServiceEndpointRole[] = ['unknown', 'ce', 'pe', 'internet_edge', 'isp_gateway', 'wan_edge', 'dc_edge', 'cloud_gateway', 'handoff'];
const MEMBERSHIP_ROLES = ['transport', 'access', 'primary', 'backup', 'other'] as const;
const PATH_SCOPES: WanServicePathScope[] = ['ce_pe', 'ce_ce', 'end_to_end'];
type SlaScopeState = { loading: boolean; error: string; forbidden: boolean; item: WanServiceSlaResponse | null };

const typeLabel = (value: string, zh: boolean) => ({
  unknown: zh ? '待确认' : 'Unknown',
  l3vpn: 'L3VPN',
  l2vpn: 'L2VPN',
  sdwan_overlay: zh ? 'SD-WAN 覆盖' : 'SD-WAN overlay',
  ipsec_vpn: 'IPsec VPN',
  cloud_private: zh ? '云专网' : 'Cloud private',
  other: zh ? '其他' : 'Other',
}[value] || value);

const endpointRoleLabel = (value: string, zh: boolean) => ({
  unknown: zh ? '待确认' : 'Unknown',
  ce: 'CE',
  pe: 'PE',
  internet_edge: zh ? '互联网边界' : 'Internet edge',
  isp_gateway: zh ? '运营商网关' : 'ISP gateway',
  wan_edge: zh ? 'WAN 边缘' : 'WAN edge',
  dc_edge: zh ? '数据中心边缘' : 'Data center edge',
  cloud_gateway: zh ? '云网关' : 'Cloud gateway',
  handoff: zh ? '交接点' : 'Handoff',
}[value] || value);

const serviceStatusLabel = (value: string | null | undefined, zh: boolean) => ({
  active: zh ? '启用' : 'Active',
  inactive: zh ? '停用' : 'Inactive',
  retired: zh ? '已退役' : 'Retired',
}[String(value || '').toLowerCase()] || value || (zh ? '未知' : 'Unknown'));

const slaStatusLabel = (value: string | null | undefined, zh: boolean) => {
  const normalized = String(value || '').trim().toLowerCase();
  if (normalized === 'insufficient_data') return zh ? '不可评估' : 'Not evaluable';
  if (!normalized || normalized === 'unknown') return zh ? '未知' : 'Unknown';
  return value || (zh ? '未知' : 'Unknown');
};

const pathStatusLabel = (value: string | null | undefined, zh: boolean) => {
  const normalized = String(value || '').trim().toLowerCase();
  if (!normalized || normalized === 'unknown' || normalized === 'insufficient_data') return zh ? '未知' : 'Unknown';
  return ({
    healthy: zh ? '正常' : 'Healthy',
    degraded: zh ? '需关注' : 'Degraded',
    unhealthy: zh ? '异常' : 'Unhealthy',
  } as Record<string, string>)[normalized] || value || (zh ? '未知' : 'Unknown');
};

const evidenceReason = (reason: string | null | undefined, zh: boolean) => ({
  insufficient_data: zh ? '暂无可用路径样本' : 'No usable path samples',
  stale_evidence: zh ? '最近样本已过期' : 'Latest sample is stale',
  future_evidence: zh ? '样本时间异常，请检查采集端时钟' : 'Invalid sample timestamp. Check the collector clock.',
  collection_failed: zh ? '采集失败，请检查采集器' : 'Collection failed. Check the collector.',
  insufficient_coverage: zh ? '覆盖不足，请检查观测范围和采样周期' : 'Insufficient coverage. Check the observed scope and sampling interval.',
  policy_missing: zh ? '缺少服务级 SLA 策略' : 'Service SLA policy is missing',
  policy_and_coverage_unavailable: zh ? '缺少服务级 SLA 策略和覆盖率计算' : 'Service SLA policy and coverage calculation are unavailable',
}[reason || ''] || reason || '');

const servicePathLabel = (service: WanLogicalServiceItem, zh: boolean) => {
  if (service.status === 'inactive' || service.status === 'retired') return zh ? '未监控 · 服务未启用' : 'Not monitored · Service is inactive';
  const status = pathStatusLabel(service.service_path_status, zh);
  const reason = evidenceReason(service.service_path_reason, zh);
  return reason ? `${status} · ${reason}` : status;
};

const pathScopeLabel = (value: WanServicePathScope, zh: boolean) => ({
  ce_pe: 'CE–PE',
  ce_ce: 'CE–CE',
  end_to_end: zh ? '端到端' : 'End to end',
}[value]);

const emptyEndpoint = (endpointKey: string, siteId = ''): EndpointDraft => ({
  endpoint_key: endpointKey,
  endpoint_role: 'unknown',
  endpoint_type: 'unmanaged',
  site_id: siteId,
  endpoint_name: '',
  device_id: '',
  interface_id: '',
  if_index: null,
});

const createDraft = (firstSiteId = ''): ServiceDraft => ({
  name: '',
  service_code: '',
  service_type: 'unknown',
  description: '',
  status: 'active',
  endpoints: [emptyEndpoint('endpoint-1', firstSiteId), emptyEndpoint('endpoint-2', firstSiteId)],
  members: [],
});

const memberDrafts = (members?: WanLogicalServiceMember[] | null): MemberDraft[] => (members || []).map((member, index) => ({
  circuit_id: String(member.circuit_id || ''),
  membership_role: String(member.membership_role || ''),
  sort_order: Number.isFinite(Number(member.sort_order)) ? Number(member.sort_order) : index + 1,
})).filter((member) => member.circuit_id);

const endpointDrafts = (endpoints?: WanLogicalServiceEndpoint[] | null, firstSiteId = ''): EndpointDraft[] => {
  const drafts = (endpoints || []).map((endpoint, index) => {
    const endpointKey = String(endpoint.endpoint_key || `endpoint-${index + 1}`);
    return { ...emptyEndpoint(endpointKey, firstSiteId), ...endpoint, endpoint_key: endpointKey, endpoint_role: String(endpoint.endpoint_role || 'unknown') };
  });
  while (drafts.length < 2) drafts.push(emptyEndpoint(`endpoint-${drafts.length + 1}`, firstSiteId));
  return drafts;
};

const authHeaders = (json = false): Record<string, string> => {
  const token = localStorage.getItem('netops_token');
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...(json ? { 'Content-Type': 'application/json' } : {}),
  };
};

const responseError = async (response: Response, fallback: string) => {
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

const isForbidden = (cause: unknown) => (cause as Error & { status?: number })?.status === 403;

const formatTimestamp = (value: string | null | undefined, zh: boolean) => {
  if (!value) return '--';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString(zh ? 'zh-CN' : 'en-US');
};

const summaryCards: Array<{ key: keyof WanLogicalServiceSummary; label: (zh: boolean) => string }> = [
  { key: 'total_services', label: (zh) => zh ? '逻辑服务总数' : 'Logical services' },
  { key: 'active_services', label: (zh) => zh ? '启用服务' : 'Active services' },
  { key: 'inactive_services', label: (zh) => zh ? '停用服务' : 'Inactive services' },
  { key: 'retired_services', label: (zh) => zh ? '已退役服务' : 'Retired services' },
];

export const WanServiceOverviewPanel: React.FC<Props> = ({ language, canEdit, sites, showToast }) => {
  const zh = language === 'zh';
  const [overview, setOverview] = useState<WanLogicalServiceOverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(true);
  const [overviewError, setOverviewError] = useState('');
  const [overviewForbidden, setOverviewForbidden] = useState(false);
  const [services, setServices] = useState<WanLogicalServiceItem[]>([]);
  const [listLoading, setListLoading] = useState(true);
  const [listError, setListError] = useState('');
  const [listForbidden, setListForbidden] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [serviceTypeFilter, setServiceTypeFilter] = useState('');
  const [keyword, setKeyword] = useState('');
  const [appliedKeyword, setAppliedKeyword] = useState('');
  const [selectedServiceId, setSelectedServiceId] = useState('');
  const [serviceDetail, setServiceDetail] = useState<WanLogicalServiceItem | null>(null);
  const [serviceDetailLoading, setServiceDetailLoading] = useState(false);
  const [serviceDetailError, setServiceDetailError] = useState('');
  const [serviceDetailForbidden, setServiceDetailForbidden] = useState(false);
  const [reloadToken, setReloadToken] = useState(0);
  const [formOpen, setFormOpen] = useState(false);
  const [formItem, setFormItem] = useState<WanLogicalServiceItem | null>(null);
  const [draft, setDraft] = useState<ServiceDraft>(() => createDraft(sites[0]?.id || ''));
  const [candidateLinks, setCandidateLinks] = useState<CircuitCandidate[]>([]);
  const [candidatesLoaded, setCandidatesLoaded] = useState(false);
  const [candidatesLoading, setCandidatesLoading] = useState(false);
  const [candidatesError, setCandidatesError] = useState('');
  const [memberToAdd, setMemberToAdd] = useState('');
  const [formError, setFormError] = useState('');
  const [saving, setSaving] = useState(false);
  const [slaScopeStates, setSlaScopeStates] = useState<Record<WanServicePathScope, SlaScopeState>>({
    ce_pe: { loading: false, error: '', forbidden: false, item: null },
    ce_ce: { loading: false, error: '', forbidden: false, item: null },
    end_to_end: { loading: false, error: '', forbidden: false, item: null },
  });
  const [memberCorrelations, setMemberCorrelations] = useState<WanServiceCorrelationEvent[]>([]);
  const [correlationsLoading, setCorrelationsLoading] = useState(false);
  const [correlationsError, setCorrelationsError] = useState('');
  const [correlationsForbidden, setCorrelationsForbidden] = useState(false);
  const [correlationsTotal, setCorrelationsTotal] = useState(0);
  const candidateController = useRef<AbortController | null>(null);

  const loadOverview = useCallback(async (signal: AbortSignal) => {
    setOverviewLoading(true);
    setOverviewError('');
    setOverviewForbidden(false);
    try {
      const response = await fetch('/api/monitoring/wan-services/overview', { headers: authHeaders(), signal });
      if (!response.ok) throw await responseError(response, zh ? '逻辑服务总览加载失败' : 'Logical service overview failed to load');
      const body = await response.json() as WanLogicalServiceOverviewResponse;
      setOverview(body && typeof body === 'object' ? body : null);
    } catch (cause) {
      if (signal.aborted) return;
      setOverview(null);
      if (isForbidden(cause)) setOverviewForbidden(true);
      else setOverviewError(cause instanceof Error ? cause.message : (zh ? '逻辑服务总览加载失败' : 'Logical service overview failed to load'));
    } finally {
      if (!signal.aborted) setOverviewLoading(false);
    }
  }, [zh]);

  const loadList = useCallback(async (signal: AbortSignal) => {
    setListLoading(true);
    setListError('');
    setListForbidden(false);
    try {
      const query = new URLSearchParams({ page: String(page), page_size: String(pageSize) });
      if (appliedKeyword.trim()) query.set('keyword', appliedKeyword.trim());
      if (serviceTypeFilter) query.set('service_type', serviceTypeFilter);
      const response = await fetch(`/api/monitoring/wan-services?${query.toString()}`, { headers: authHeaders(), signal });
      if (!response.ok) throw await responseError(response, zh ? '逻辑服务列表加载失败' : 'Logical service list failed to load');
      const body = await response.json() as WanLogicalServiceListResponse;
      if (!Array.isArray(body.items) || typeof body.total !== 'number') {
        throw new Error(zh ? '逻辑服务列表响应格式无效' : 'Logical service list response is invalid');
      }
      setServices(body.items);
      setTotal(body.total);
      setSelectedServiceId((current) => (current && body.items.some((item) => item.id === current)
        ? current : body.items.length === 1 ? body.items[0].id : ''));
    } catch (cause) {
      if (signal.aborted) return;
      setServices([]);
      setTotal(0);
      if (isForbidden(cause)) setListForbidden(true);
      else setListError(cause instanceof Error ? cause.message : (zh ? '逻辑服务列表加载失败' : 'Logical service list failed to load'));
    } finally {
      if (!signal.aborted) setListLoading(false);
    }
  }, [appliedKeyword, page, pageSize, serviceTypeFilter, zh]);

  useEffect(() => {
    const controller = new AbortController();
    void loadOverview(controller.signal);
    return () => controller.abort();
  }, [loadOverview, reloadToken]);

  useEffect(() => {
    const controller = new AbortController();
    void loadList(controller.signal);
    return () => controller.abort();
  }, [loadList, reloadToken]);

  useEffect(() => () => candidateController.current?.abort(), []);

  const selectedService = useMemo(
    () => services.find((service) => service.id === selectedServiceId) || null,
    [selectedServiceId, services],
  );

  useEffect(() => {
    if (!selectedServiceId) {
      setServiceDetail(null);
      setServiceDetailLoading(false);
      setServiceDetailError('');
      setServiceDetailForbidden(false);
      return;
    }
    const controller = new AbortController();
    setServiceDetail(null);
    setServiceDetailLoading(true);
    setServiceDetailError('');
    setServiceDetailForbidden(false);
    const loadDetail = async () => {
      try {
        const response = await fetch(`/api/monitoring/wan-services/${encodeURIComponent(selectedServiceId)}`, { headers: authHeaders(), signal: controller.signal });
        if (!response.ok) throw await responseError(response, zh ? '逻辑服务详情加载失败' : 'Logical service detail failed to load');
        const body = await response.json() as { item?: WanLogicalServiceItem };
        if (!body.item) throw new Error(zh ? '逻辑服务详情响应缺少服务数据' : 'Logical service detail response has no service item');
        setServiceDetail(body.item);
      } catch (cause) {
        if (controller.signal.aborted) return;
        if (isForbidden(cause)) setServiceDetailForbidden(true);
        else setServiceDetailError(cause instanceof Error ? cause.message : (zh ? '逻辑服务详情加载失败' : 'Logical service detail failed to load'));
      } finally {
        if (!controller.signal.aborted) setServiceDetailLoading(false);
      }
    };
    void loadDetail();
    return () => controller.abort();
  }, [reloadToken, selectedServiceId, zh]);

  useEffect(() => {
    if (!selectedServiceId) {
      setSlaScopeStates({
        ce_pe: { loading: false, error: '', forbidden: false, item: null },
        ce_ce: { loading: false, error: '', forbidden: false, item: null },
        end_to_end: { loading: false, error: '', forbidden: false, item: null },
      });
      setMemberCorrelations([]);
      setCorrelationsTotal(0);
      setCorrelationsError('');
      setCorrelationsForbidden(false);
      setCorrelationsLoading(false);
      return;
    }

    const controller = new AbortController();
    setSlaScopeStates({
      ce_pe: { loading: true, error: '', forbidden: false, item: null },
      ce_ce: { loading: true, error: '', forbidden: false, item: null },
      end_to_end: { loading: true, error: '', forbidden: false, item: null },
    });
    setMemberCorrelations([]);
    setCorrelationsTotal(0);
    setCorrelationsLoading(true);
    setCorrelationsError('');
    setCorrelationsForbidden(false);

    const loadScope = async (pathScope: WanServicePathScope) => {
      try {
        const query = new URLSearchParams({ hours: '24', path_scope: pathScope });
        const response = await fetch(`/api/monitoring/wan-services/${encodeURIComponent(selectedServiceId)}/sla?${query.toString()}`, { headers: authHeaders(), signal: controller.signal });
        if (!response.ok) throw await responseError(response, zh ? `${pathScopeLabel(pathScope, zh)} 服务路径证据加载失败` : `${pathScopeLabel(pathScope, zh)} service path evidence failed to load`);
        const body = await response.json() as WanServiceSlaResponse;
        if (!controller.signal.aborted) setSlaScopeStates((current) => ({
          ...current,
          [pathScope]: { loading: false, error: '', forbidden: false, item: body },
        }));
      } catch (cause) {
        if (controller.signal.aborted) return;
        setSlaScopeStates((current) => ({
          ...current,
          [pathScope]: {
            loading: false,
            error: cause instanceof Error ? cause.message : (zh ? '服务路径证据加载失败' : 'Service path evidence failed to load'),
            forbidden: isForbidden(cause),
            item: null,
          },
        }));
      }
    };

    const loadCorrelations = async () => {
      try {
        const response = await fetch(`/api/monitoring/wan-services/${encodeURIComponent(selectedServiceId)}/correlations?page=1&page_size=20`, { headers: authHeaders(), signal: controller.signal });
        if (!response.ok) throw await responseError(response, zh ? '成员线路关联事件加载失败' : 'Member circuit correlations failed to load');
        const body = await response.json() as WanServiceCorrelationListResponse;
        if (!Array.isArray(body.items) || typeof body.total !== 'number') throw new Error(zh ? '关联事件响应格式无效' : 'Correlation response is invalid');
        if (!controller.signal.aborted) {
          setMemberCorrelations(body.items);
          setCorrelationsTotal(body.total);
        }
      } catch (cause) {
        if (controller.signal.aborted) return;
        setCorrelationsForbidden(isForbidden(cause));
        setCorrelationsError(cause instanceof Error ? cause.message : (zh ? '成员线路关联事件加载失败' : 'Member circuit correlations failed to load'));
      } finally {
        if (!controller.signal.aborted) setCorrelationsLoading(false);
      }
    };

    void Promise.all([loadCorrelations(), ...PATH_SCOPES.map(loadScope)]);
    return () => controller.abort();
  }, [reloadToken, selectedServiceId, zh]);

  const loadCircuitCandidates = async () => {
    if (!canEdit || candidatesLoaded || candidatesLoading) return;
    candidateController.current?.abort();
    const controller = new AbortController();
    candidateController.current = controller;
    setCandidatesLoading(true);
    setCandidatesError('');
    try {
      const collected: CircuitCandidate[] = [];
      let pageNumber = 1;
      let expectedTotal = Number.POSITIVE_INFINITY;
      while (collected.length < expectedTotal) {
        const response = await fetch(`/api/monitoring/wan-links?page=${pageNumber}&page_size=100`, {
          headers: authHeaders(),
          signal: controller.signal,
        });
        if (!response.ok) throw await responseError(response, zh ? '可选接入线路加载失败' : 'Available access circuits failed to load');
        const body = await response.json() as { items?: Array<Partial<CircuitCandidate> & { id: string }>; total?: number };
        const items = Array.isArray(body.items) ? body.items : [];
        collected.push(...items.map((item) => ({
          id: item.id,
          link_name: String(item.link_name || item.id),
          circuit_number: item.circuit_number,
          site_name: item.site_name,
        })));
        expectedTotal = typeof body.total === 'number' ? body.total : collected.length;
        if (items.length === 0 || collected.length >= expectedTotal) break;
        pageNumber += 1;
      }
      if (!controller.signal.aborted) {
        setCandidateLinks(collected);
        setCandidatesLoaded(true);
      }
    } catch (cause) {
      if (controller.signal.aborted) return;
      setCandidatesError(cause instanceof Error ? cause.message : (zh ? '可选接入线路加载失败' : 'Available access circuits failed to load'));
    } finally {
      if (!controller.signal.aborted) setCandidatesLoading(false);
    }
  };

  const openCreate = () => {
    if (!canEdit) return;
    setFormItem(null);
    setDraft(createDraft(sites[0]?.id || ''));
    setMemberToAdd('');
    setFormError('');
    setFormOpen(true);
    void loadCircuitCandidates();
  };

  const openEdit = (service: WanLogicalServiceItem) => {
    if (!canEdit) return;
    setFormItem(service);
    setDraft({
      name: String(service.name || ''),
      service_code: String(service.service_code || ''),
      service_type: String(service.service_type || 'unknown'),
      description: String(service.description || ''),
      status: String(service.status || 'active'),
      endpoints: endpointDrafts(service.endpoints, sites[0]?.id || ''),
      members: memberDrafts(service.members),
    });
    setMemberToAdd('');
    setFormError('');
    setFormOpen(true);
    void loadCircuitCandidates();
  };

  const closeForm = () => {
    if (saving) return;
    setFormOpen(false);
    setFormItem(null);
    setFormError('');
  };

  const updateEndpoint = (index: number, patch: Partial<EndpointDraft>) => {
    setDraft((current) => ({
      ...current,
      endpoints: current.endpoints.map((endpoint, endpointIndex) => endpointIndex === index
        ? { ...endpoint, ...patch }
        : endpoint),
    }));
  };

  const addEndpoint = () => {
    setDraft((current) => {
      let suffix = current.endpoints.length + 1;
      let endpointKey = `endpoint-${suffix}`;
      while (current.endpoints.some((endpoint) => endpoint.endpoint_key === endpointKey)) {
        suffix += 1;
        endpointKey = `endpoint-${suffix}`;
      }
      return { ...current, endpoints: [...current.endpoints, emptyEndpoint(endpointKey, sites[0]?.id || '')] };
    });
  };

  const removeEndpoint = (index: number) => {
    setDraft((current) => current.endpoints.length <= 2
      ? current
      : { ...current, endpoints: current.endpoints.filter((_, endpointIndex) => endpointIndex !== index) });
  };

  const addMember = () => {
    if (!memberToAdd || draft.members.some((member) => member.circuit_id === memberToAdd)) return;
    setDraft((current) => ({
      ...current,
      members: [...current.members, { circuit_id: memberToAdd, membership_role: '', sort_order: current.members.length + 1 }],
    }));
    setMemberToAdd('');
  };

  const removeMember = (circuitId: string) => {
    setDraft((current) => ({
      ...current,
      members: current.members.filter((member) => member.circuit_id !== circuitId)
        .map((member, index) => ({ ...member, sort_order: index + 1 })),
    }));
  };

  const saveService = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!canEdit || saving) return;
    if (!draft.name.trim() || !draft.service_code.trim()) {
      setFormError(zh ? '请填写服务名称和服务编号。' : 'Enter a service name and service code.');
      return;
    }
    if (draft.endpoints.length < 2) {
      setFormError(zh ? '逻辑服务至少需要两个端点。' : 'A logical service requires at least two endpoints.');
      return;
    }
    const endpointKeys = draft.endpoints.map((endpoint) => endpoint.endpoint_key.trim());
    if (endpointKeys.some((key) => !key) || new Set(endpointKeys).size !== endpointKeys.length) {
      setFormError(zh ? '请填写不重复的端点标识。' : 'Endpoint keys must be present and unique.');
      return;
    }
    const invalidEndpoint = draft.endpoints.find((endpoint) => (
      !endpoint.endpoint_key.trim()
      || !endpoint.site_id.trim()
      || !endpoint.endpoint_role.trim()
      || !endpoint.endpoint_name.trim()
      || (endpoint.endpoint_type === 'managed' && (!endpoint.device_id?.trim() || !endpoint.interface_id?.trim() || !Number.isInteger(endpoint.if_index) || (endpoint.if_index || 0) <= 0))
    ));
    if (invalidEndpoint) {
      setFormError(zh ? `${invalidEndpoint.endpoint_key || '端点'} 需要站点、角色、名称；托管端点还需设备、接口和有效 ifIndex。` : `${invalidEndpoint.endpoint_key || 'Endpoint'} needs a site, role and name; managed endpoints also need a device, interface and valid ifIndex.`);
      return;
    }
    if (!SERVICE_TYPES.includes(draft.service_type as WanLogicalServiceType)) {
      setFormError(zh ? '请选择有效的逻辑服务类型。' : 'Select a valid logical service type.');
      return;
    }
    if (!SERVICE_STATUSES.includes(draft.status as typeof SERVICE_STATUSES[number])) {
      setFormError(zh ? '请选择有效的服务状态。' : 'Select a valid service status.');
      return;
    }
    if (draft.members.some((member) => member.membership_role && !MEMBERSHIP_ROLES.includes(member.membership_role as typeof MEMBERSHIP_ROLES[number]))) {
      setFormError(zh ? '成员角色必须是 transport、access、primary、backup 或 other。' : 'Membership role must be transport, access, primary, backup or other.');
      return;
    }
    if (!candidatesLoaded) {
      setFormError(candidatesError || (zh ? '请先加载可见接入线路候选。' : 'Load the visible access circuit candidates first.'));
      return;
    }

    const payload: WanLogicalServicePayload = {
      name: draft.name.trim(),
      service_code: draft.service_code.trim(),
      service_type: draft.service_type as WanLogicalServiceType,
      description: draft.description.trim(),
      status: draft.status as 'active' | 'inactive' | 'retired',
      endpoints: draft.endpoints.map((endpoint) => ({
        ...endpoint,
        endpoint_key: endpoint.endpoint_key.trim(),
        endpoint_role: endpoint.endpoint_role.trim(),
        endpoint_name: endpoint.endpoint_name.trim(),
        site_id: endpoint.site_id.trim(),
        ...(endpoint.endpoint_type === 'managed' ? {
          device_id: endpoint.device_id?.trim() || '',
          interface_id: endpoint.interface_id?.trim() || '',
          if_index: Number(endpoint.if_index),
        } : { device_id: null, interface_id: null, if_index: null }),
      })),
      members: draft.members.map((member, index) => ({
        circuit_id: member.circuit_id,
        ...(member.membership_role.trim() ? { membership_role: member.membership_role.trim() } : {}),
        sort_order: index + 1,
      })),
      ...(formItem ? { expected_version: formItem.configuration_version ?? 1 } : {}),
    };

    setSaving(true);
    setFormError('');
    try {
      const response = await fetch(
        formItem ? `/api/monitoring/wan-services/${encodeURIComponent(formItem.id)}` : '/api/monitoring/wan-services',
        {
          method: formItem ? 'PATCH' : 'POST',
          headers: authHeaders(true),
          body: JSON.stringify(payload),
        },
      );
      if (!response.ok) throw await responseError(response, zh ? '逻辑服务保存失败' : 'Logical service save failed');
      const body = await response.json() as { item?: WanLogicalServiceItem };
      const savedService = body.item;
      setFormOpen(false);
      setFormItem(null);
      if (savedService?.id) setSelectedServiceId(savedService.id);
      setReloadToken((value) => value + 1);
      showToast?.(zh ? '逻辑服务已保存' : 'Logical service saved', 'success');
    } catch (cause) {
      if (isForbidden(cause)) setFormError(zh ? '当前账号无权编辑逻辑服务。' : 'Your account cannot edit logical services.');
      else {
        const message = cause instanceof Error ? cause.message : (zh ? '逻辑服务保存失败' : 'Logical service save failed');
        setFormError(message);
        showToast?.(message, 'error');
      }
    } finally {
      setSaving(false);
    }
  };

  const applySearch = (event: React.FormEvent) => {
    event.preventDefault();
    setPage(1);
    setAppliedKeyword(keyword);
  };

  const overviewSummary: WanLogicalServiceSummary = overview?.summary || overview || {};
  const pathCounts = [overviewSummary.path_healthy_services, overviewSummary.path_degraded_services, overviewSummary.path_unhealthy_services];
  const observed = pathCounts.every((count) => typeof count === 'number')
    ? pathCounts.reduce<number>((total, count) => total + (count ?? 0), 0)
    : undefined;

  return (
    <section className={`${alertPanelClass} p-4 md:p-5`} aria-label={zh ? '逻辑服务总览' : 'Logical service overview'}>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h2 className="mt-1 text-lg font-extrabold text-[var(--heading-text)]">{zh ? '逻辑服务总览' : 'Logical services overview'}</h2>
        </div>
        <div className="flex flex-wrap gap-2">
          <ActionButton icon={RefreshCw} size="sm" onClick={() => setReloadToken((value) => value + 1)} disabled={overviewLoading || listLoading}>
            {zh ? '刷新' : 'Refresh'}
          </ActionButton>
          {canEdit && <ActionButton icon={Plus} variant="accent" size="sm" onClick={openCreate}>{zh ? '新建逻辑服务' : 'New logical service'}</ActionButton>}
        </div>
      </div>

      <div className="mt-4">
        {overviewForbidden ? <div className="mt-2"><ForbiddenState message={zh ? '当前账号无权读取逻辑服务总览。' : 'Your account cannot view the logical service overview.'} /></div>
          : overviewError ? <div className="mt-2"><ErrorState title={zh ? '逻辑服务总览加载失败' : 'Logical service overview failed'} message={overviewError} onAction={() => setReloadToken((value) => value + 1)} actionLabel={zh ? '重试' : 'Retry'} /></div>
            : overviewLoading ? <div className="mt-2"><LoadingState label={zh ? '加载逻辑服务总览…' : 'Loading logical service summary…'} /></div>
              : <>
                <div className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] px-3 py-2 text-xs" role="status">
                  <p className="font-semibold text-[var(--heading-text)]">
                    {observed == null ? (zh ? '暂无监控汇总' : 'Monitoring summary unavailable')
                      : observed === 0 ? (zh ? '暂无可判定路径状态的服务' : 'No services with a determinable path status')
                      : (zh ? `路径可判定 ${observed} 项 · 待判定 ${overviewSummary.path_unknown_services ?? '—'} 项`
                        : `${observed} path statuses known · ${overviewSummary.path_unknown_services ?? '—'} undetermined`)}
                  </p>
                  {observed === 0 && <p className="mt-1 text-[var(--muted-text)]">{zh ? '打开服务查看未监控原因、路径样本和 SLA 评估条件。' : 'Open a service to check monitoring gaps, path samples and SLA requirements.'}</p>}
                  {typeof observed === 'number' && observed > 0 && <p className="mt-1 text-[var(--muted-text)]">{zh ? `正常 ${pathCounts[0]} · 需关注 ${pathCounts[1]} · 异常 ${pathCounts[2]}` : `Healthy ${pathCounts[0]} · Degraded ${pathCounts[1]} · Unhealthy ${pathCounts[2]}`}</p>}
                </div>
                <div className="mt-2 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
                  {summaryCards.map(({ key, label }) => {
                    const value = overviewSummary[key];
                    return <div key={key} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3">
                      <div className="text-[10px] text-[var(--muted-text)]">{label(zh)}</div>
                      <div className="mt-1 text-lg font-bold text-[var(--heading-text)]">{value == null ? '--' : value}</div>
                    </div>;
                  })}
                </div>
                {overview?.generated_at && <p className="mt-2 text-right text-[10px] text-[var(--muted-text)]">{zh ? '汇总生成时间' : 'Summary generated'}：{formatTimestamp(overview.generated_at, zh)}</p>}
              </>}
      </div>

      <div className="mt-5 border-t border-[var(--ui-border)] pt-4">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '逻辑服务列表' : 'Logical service list'}</h3>
          </div>
          <form onSubmit={applySearch} className="flex flex-wrap gap-2">
            <input type="search" value={keyword} onChange={(event) => setKeyword(event.target.value)} placeholder={zh ? '搜索名称或编号' : 'Search name or code'} aria-label={zh ? '搜索逻辑服务' : 'Search logical services'} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" />
            <select value={serviceTypeFilter} onChange={(event) => { setServiceTypeFilter(event.target.value); setPage(1); }} aria-label={zh ? '逻辑服务类型' : 'Logical service type'} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]">
              <option value="">{zh ? '全部类型' : 'All types'}</option>
              {SERVICE_TYPES.map((type) => <option key={type} value={type}>{typeLabel(type, zh)}</option>)}
            </select>
            <ActionButton type="submit" size="sm">{zh ? '筛选' : 'Filter'}</ActionButton>
          </form>
        </div>

        {listForbidden ? <div className="mt-3"><ForbiddenState message={zh ? '当前账号无权读取逻辑服务列表。' : 'Your account cannot view the logical service list.'} /></div>
          : listLoading ? <div className="mt-3"><LoadingState label={zh ? '加载逻辑服务…' : 'Loading logical services…'} /></div>
            : listError ? <div className="mt-3"><ErrorState title={zh ? '逻辑服务列表加载失败' : 'Logical service list failed'} message={listError} onAction={() => setReloadToken((value) => value + 1)} actionLabel={zh ? '重试' : 'Retry'} /></div>
              : services.length === 0 ? <div className="mt-3"><EmptyState title={zh ? '暂无逻辑服务' : 'No logical services'} message={zh ? '当前筛选条件没有匹配的服务。' : 'No services match the current filters.'} /></div>
                : <div className={`mt-3 grid items-start gap-3 ${services.length > 1 ? 'xl:grid-cols-[minmax(14rem,1fr)_minmax(0,3fr)]' : ''}`}>
                  <div className="min-w-0 space-y-2">
                    {services.map((service) => {
                      const isSelected = selectedServiceId === service.id;
                      return <article key={service.id} className={`rounded-xl border p-3 ${isSelected ? 'border-cyan-500 bg-cyan-50/40' : 'border-[var(--ui-border)] bg-[var(--ui-surface)]'}`}>
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <button type="button" onClick={() => setSelectedServiceId(service.id)} aria-pressed={isSelected} className="min-w-0 flex-1 text-left">
                            <span className="block truncate text-xs font-bold text-[var(--heading-text)]">{service.name || service.service_code || service.id}</span>
                            <span className="mt-1 block text-[10px] text-[var(--muted-text)]">{service.service_code || service.id} · {typeLabel(String(service.service_type || 'unknown'), zh)} · {serviceStatusLabel(service.status, zh)}</span>
                          </button>
                        </div>
                        <p className="mt-2 text-[10px] text-[var(--muted-text)]">
                          {zh ? '路径监控' : 'Path monitoring'}：<span className="font-semibold text-[var(--heading-text)]">{servicePathLabel(service, zh)}</span>
                        </p>
                      </article>;
                    })}
                    <Pagination currentPage={page} totalItems={total} onPageChange={setPage} itemsPerPage={pageSize} onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); }} language={language} alwaysVisible itemLabel={zh ? '项服务' : 'services'} />
                  </div>
                  <div className="rounded-xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-4">
                    {!selectedService ? <p className="flex min-h-40 items-center justify-center text-xs text-[var(--muted-text)]">{zh ? '选择一项逻辑服务查看端点和成员线路。' : 'Select a logical service to view its endpoints and member circuits.'}</p>
                      : serviceDetailForbidden ? <ForbiddenState message={zh ? '当前账号无权查看该逻辑服务详情。' : 'Your account cannot view this logical service detail.'} />
                        : serviceDetailError ? <ErrorState title={zh ? '逻辑服务详情加载失败' : 'Logical service detail failed'} message={serviceDetailError} onAction={() => setReloadToken((value) => value + 1)} actionLabel={zh ? '重试' : 'Retry'} />
                          : serviceDetailLoading || !serviceDetail ? <LoadingState label={zh ? '加载逻辑服务详情…' : 'Loading logical service detail…'} />
                            : <ServiceDetail
                              item={serviceDetail}
                              language={language}
                              canEdit={canEdit}
                              onEdit={() => openEdit(serviceDetail)}
                              slaEvidence={slaScopeStates}
                              memberCorrelations={memberCorrelations}
                              correlationsLoading={correlationsLoading}
                              correlationsError={correlationsError}
                              correlationsForbidden={correlationsForbidden}
                              correlationsTotal={correlationsTotal}
                            />}
                  </div>
                </div>}
      </div>

      {formOpen && canEdit && <div className="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/40 p-4" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) closeForm(); }}>
        <section role="dialog" aria-modal="true" aria-label={formItem ? (zh ? '编辑逻辑服务' : 'Edit logical service') : (zh ? '新建逻辑服务' : 'New logical service')} className="my-4 w-full max-w-4xl rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-4 shadow-xl md:p-6">
          <div className="flex items-start justify-between gap-3">
            <div><h3 className="text-base font-bold text-[var(--heading-text)]">{formItem ? (zh ? '编辑逻辑服务' : 'Edit logical service') : (zh ? '新建逻辑服务' : 'New logical service')}</h3><p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '成员线路与服务路径状态分开呈现；提交后由服务端校验访问范围和版本。' : 'Member circuits are separate from service path status; the server validates scope and version on save.'}</p></div>
            <ActionButton icon={X} size="sm" disabled={saving} onClick={closeForm}>{zh ? '关闭' : 'Close'}</ActionButton>
          </div>

          <form onSubmit={saveService} className="mt-4 space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '服务名称 *' : 'Service name *'}<input required value={draft.name} onChange={(event) => setDraft((current) => ({ ...current, name: event.target.value }))} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" /></label>
              <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '服务编号 *' : 'Service code *'}<input required value={draft.service_code} onChange={(event) => setDraft((current) => ({ ...current, service_code: event.target.value }))} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" /></label>
              <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '逻辑服务类型' : 'Logical service type'}<select value={draft.service_type} onChange={(event) => setDraft((current) => ({ ...current, service_type: event.target.value as WanLogicalServiceType }))} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]">
                {!SERVICE_TYPES.includes(draft.service_type as WanLogicalServiceType) && <option value={draft.service_type} disabled>{draft.service_type} · {zh ? '未知值已保留' : 'unknown value preserved'}</option>}
                {SERVICE_TYPES.map((type) => <option key={type} value={type}>{typeLabel(type, zh)}</option>)}
              </select></label>
              <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '服务状态' : 'Service status'}<select value={draft.status} onChange={(event) => setDraft((current) => ({ ...current, status: event.target.value }))} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]">
                {!SERVICE_STATUSES.includes(draft.status as typeof SERVICE_STATUSES[number]) && <option value={draft.status} disabled>{draft.status} · {zh ? '未知值已保留' : 'unknown value preserved'}</option>}
                {SERVICE_STATUSES.map((status) => <option key={status} value={status}>{serviceStatusLabel(status, zh)}</option>)}
              </select></label>
            </div>
            <label className="block text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '说明' : 'Description'}<textarea rows={2} value={draft.description} onChange={(event) => setDraft((current) => ({ ...current, description: event.target.value }))} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-2 text-xs text-[var(--ui-fg)]" /></label>

            <div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div><h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? '站点端点' : 'Site endpoints'} · {draft.endpoints.length}</h4><p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '至少保留两个端点；端点通过唯一标识区分。' : 'Keep at least two endpoints; each uses a unique key.'}</p></div>
                <ActionButton type="button" icon={Plus} size="sm" onClick={addEndpoint}>{zh ? '添加端点' : 'Add endpoint'}</ActionButton>
              </div>
              <div className="mt-2 grid gap-3 lg:grid-cols-2">
                {draft.endpoints.map((endpoint, index) => <div key={`${endpoint.endpoint_key}-${index}`} className="rounded-xl border border-[var(--ui-border)] p-3">
                  <div className="flex items-center justify-between gap-2"><p className="text-xs font-bold text-[var(--heading-text)]">{endpoint.endpoint_key || `${zh ? '端点' : 'Endpoint'} ${index + 1}`}</p>{draft.endpoints.length > 2 && <ActionButton type="button" icon={Trash2} size="sm" onClick={() => removeEndpoint(index)}>{zh ? '删除端点' : 'Remove endpoint'}</ActionButton>}</div>
                  <div className="mt-2 grid gap-2 sm:grid-cols-2">
                    <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '端点标识 *' : 'Endpoint key *'}<input value={endpoint.endpoint_key} onChange={(event) => updateEndpoint(index, { endpoint_key: event.target.value })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]" /></label>
                    <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '站点 *' : 'Site *'}<select value={endpoint.site_id} onChange={(event) => updateEndpoint(index, { site_id: event.target.value })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]">
                      <option value="">{zh ? '选择可见站点' : 'Select a visible site'}</option>
                      {endpoint.site_id && !sites.some((site) => site.id === endpoint.site_id) && <option value={endpoint.site_id}>{endpoint.site_id} · {zh ? '当前已保存' : 'currently saved'}</option>}
                      {sites.map((site) => <option key={site.id} value={site.id}>{site.site_name}</option>)}
                    </select></label>
                    <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '端点角色 *' : 'Endpoint role *'}<select value={endpoint.endpoint_role} onChange={(event) => updateEndpoint(index, { endpoint_role: event.target.value as WanLogicalServiceEndpointRole })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]">
                      {!ENDPOINT_ROLES.includes(endpoint.endpoint_role as WanLogicalServiceEndpointRole) && <option value={endpoint.endpoint_role} disabled>{endpoint.endpoint_role} · {zh ? '未知值已保留' : 'unknown value preserved'}</option>}
                      {ENDPOINT_ROLES.map((role) => <option key={role} value={role}>{endpointRoleLabel(role, zh)}</option>)}
                    </select></label>
                    <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '端点类型' : 'Endpoint type'}<select value={endpoint.endpoint_type} onChange={(event) => updateEndpoint(index, { endpoint_type: event.target.value, ...(event.target.value === 'unmanaged' ? { device_id: '', interface_id: '', if_index: null } : {}) })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]"><option value="managed">{zh ? '托管' : 'Managed'}</option><option value="unmanaged">{zh ? '非托管' : 'Unmanaged'}</option></select></label>
                    <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '端点名称 *' : 'Endpoint name *'}<input value={endpoint.endpoint_name} onChange={(event) => updateEndpoint(index, { endpoint_name: event.target.value })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]" /></label>
                    {endpoint.endpoint_type === 'managed' && <>
                      <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '设备 ID *' : 'Device ID *'}<input value={endpoint.device_id || ''} onChange={(event) => updateEndpoint(index, { device_id: event.target.value })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]" /></label>
                      <label className="text-[10px] font-semibold text-[var(--muted-text)]">{zh ? '接口 ID *' : 'Interface ID *'}<input value={endpoint.interface_id || ''} onChange={(event) => updateEndpoint(index, { interface_id: event.target.value })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]" /></label>
                      <label className="text-[10px] font-semibold text-[var(--muted-text)]">ifIndex *<input type="number" min="1" step="1" value={endpoint.if_index ?? ''} onChange={(event) => updateEndpoint(index, { if_index: event.target.value === '' ? null : Number(event.target.value) })} className="mt-1 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]" /></label>
                    </>}
                  </div>
                </div>)}
              </div>
            </div>

            <div>
              <div className="flex flex-wrap items-end gap-2">
                <div className="min-w-[240px] flex-1">
                  <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? '成员接入线路' : 'Member access circuits'}</h4>
                  <select value={memberToAdd} onChange={(event) => setMemberToAdd(event.target.value)} disabled={candidatesLoading || Boolean(candidatesError)} aria-label={zh ? '添加成员线路' : 'Add member circuit'} className="mt-2 w-full rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-2 text-xs text-[var(--ui-fg)]">
                    <option value="">{candidatesLoading ? (zh ? '加载可见线路…' : 'Loading visible circuits…') : zh ? '选择要加入的线路' : 'Select a circuit to add'}</option>
                    {candidateLinks.filter((link) => !draft.members.some((member) => member.circuit_id === link.id)).map((link) => <option key={link.id} value={link.id}>{link.link_name}{link.circuit_number ? ` · ${link.circuit_number}` : ''}{link.site_name ? ` · ${link.site_name}` : ''}</option>)}
                  </select>
                </div>
                <ActionButton type="button" icon={Plus} size="sm" onClick={addMember} disabled={!memberToAdd}>{zh ? '添加成员' : 'Add member'}</ActionButton>
                {!candidatesLoaded && !candidatesLoading && <ActionButton type="button" icon={RefreshCw} size="sm" onClick={() => void loadCircuitCandidates()}>{zh ? '加载线路候选' : 'Load circuit candidates'}</ActionButton>}
              </div>
              {candidatesError && <p className="mt-2 text-[10px] text-rose-700" role="alert">{candidatesError}</p>}
              {draft.members.length > 0 ? <div className="mt-2 space-y-2">{draft.members.map((member) => {
                const candidate = candidateLinks.find((link) => link.id === member.circuit_id);
                const memberName = candidate?.link_name || member.circuit_id;
                return <div key={member.circuit_id} className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--ui-border)] px-3 py-2">
                  <span className="min-w-[180px] flex-1 text-xs text-[var(--heading-text)]">{memberName}{candidate?.circuit_number ? ` · ${candidate.circuit_number}` : ''}</span>
                  <select aria-label={`${memberName} ${zh ? '成员角色' : 'membership role'}`} value={member.membership_role} onChange={(event) => setDraft((current) => ({ ...current, members: current.members.map((item) => item.circuit_id === member.circuit_id ? { ...item, membership_role: event.target.value } : item) }))} className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2 py-1.5 text-[10px] text-[var(--ui-fg)]">
                    <option value="">{zh ? '角色未指定' : 'No role'}</option>
                    {!MEMBERSHIP_ROLES.includes(member.membership_role as typeof MEMBERSHIP_ROLES[number]) && member.membership_role && <option value={member.membership_role} disabled>{member.membership_role} · {zh ? '未知值已保留' : 'unknown value preserved'}</option>}
                    {MEMBERSHIP_ROLES.map((role) => <option key={role} value={role}>{role}</option>)}
                  </select>
                  <ActionButton type="button" icon={Trash2} size="sm" onClick={() => removeMember(member.circuit_id)}>{zh ? '移除' : 'Remove'}</ActionButton>
                </div>;
              })}</div> : <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '尚未添加成员线路。' : 'No member circuits added.'}</p>}
            </div>

            {formError && <p role="alert" className="rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">{formError}</p>}
            <div className="flex justify-end gap-2 border-t border-[var(--ui-border)] pt-3">
              <ActionButton type="button" icon={X} size="sm" disabled={saving} onClick={closeForm}>{zh ? '取消' : 'Cancel'}</ActionButton>
              <ActionButton type="submit" icon={Save} variant="accent" size="sm" disabled={saving || candidatesLoading || !candidatesLoaded}>
                {saving ? (zh ? '保存中…' : 'Saving…') : formItem ? (zh ? '保存修改' : 'Save changes') : (zh ? '创建逻辑服务' : 'Create logical service')}
              </ActionButton>
            </div>
          </form>
        </section>
      </div>}
    </section>
  );
};

interface ServiceDetailProps {
  item: WanLogicalServiceItem;
  language: Language;
  canEdit: boolean;
  onEdit: () => void;
  slaEvidence: Record<WanServicePathScope, SlaScopeState>;
  memberCorrelations: WanServiceCorrelationEvent[];
  correlationsLoading: boolean;
  correlationsError: string;
  correlationsForbidden: boolean;
  correlationsTotal: number;
}

const ServiceDetail: React.FC<ServiceDetailProps> = ({ item, language, canEdit, onEdit, slaEvidence, memberCorrelations, correlationsLoading, correlationsError, correlationsForbidden, correlationsTotal }) => {
  const zh = language === 'zh';
  const endpoints = item.endpoints || [];
  const members = [...(item.members || [])].sort((left, right) => (left.sort_order ?? 0) - (right.sort_order ?? 0));
  const serviceDisabled = item.status === 'inactive' || item.status === 'retired';
  const unmanagedOnly = endpoints.length > 0 && endpoints.every((endpoint) => endpoint.endpoint_type === 'unmanaged');
  const policyUnavailable = PATH_SCOPES.some((scope) => slaEvidence[scope].item?.sla_reason === 'policy_and_coverage_unavailable');
  return <div>
    <div className="flex flex-wrap items-start justify-between gap-2">
      <div className="min-w-0">
        <h3 className="truncate text-sm font-bold text-[var(--heading-text)]">{item.name || item.service_code || item.id}</h3>
        <p className="mt-1 text-[10px] text-[var(--muted-text)]">{item.service_code || item.id} · {typeLabel(String(item.service_type || 'unknown'), zh)} · {serviceStatusLabel(item.status, zh)}</p>
      </div>
      <div className="flex items-center gap-2">
        <span className="rounded-full border border-[var(--ui-border)] px-2 py-1 text-[10px] text-[var(--muted-text)]">{zh ? '配置版本' : 'Configuration version'} · {item.configuration_version ?? '--'}</span>
        {canEdit && <ActionButton icon={Edit2} size="sm" onClick={onEdit}>{zh ? '编辑服务' : 'Edit service'}</ActionButton>}
      </div>
    </div>
    <section className="mt-3" aria-label={zh ? '路径监控与 SLA' : 'Path monitoring and SLA'}>
      <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? '路径监控与 SLA' : 'Path monitoring and SLA'}</h4>
      <div className="mt-2 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] px-3 py-2 text-xs text-[var(--heading-text)]">
        <p className="font-semibold">{servicePathLabel(item, zh)}</p>
        {unmanagedOnly && <p className="mt-1 text-[var(--muted-text)]">{zh ? '当前端点均为非托管端点。需要设备侧监控时，请核对端点的设备与接口绑定。' : 'All endpoints are unmanaged. For device monitoring, check the endpoint device and interface bindings.'}</p>}
        {policyUnavailable && <p className="mt-1 text-[var(--muted-text)]">{zh ? '当前缺少服务级路径采集、SLA 策略和覆盖率计算。' : 'Service path collection, SLA policy and coverage calculation are unavailable.'}{members.length > 0 && (zh ? '可先查看下方的成员线路监控。' : ' Open a member circuit below to see its monitoring.')}</p>}
      </div>
      <div className="mt-2 grid gap-2 sm:grid-cols-3">
        {PATH_SCOPES.map((pathScope) => {
          const state = slaEvidence[pathScope];
          const evidence = state.item?.service_id === item.id
            && (state.item.configuration_version == null || state.item.configuration_version === item.configuration_version)
            ? state.item : null;
          const latestPathStatus = evidence?.latest_path_status;
          const latestPathReason = evidenceReason(evidence?.latest_path_reason, zh);
          return <div key={pathScope} className="rounded-lg border border-[var(--ui-border)] p-3">
            <p className="text-[10px] font-bold text-[var(--heading-text)]">{pathScopeLabel(pathScope, zh)}</p>
            {state.forbidden ? <p className="mt-2 text-[10px] text-amber-700">{zh ? '无权查看该路径范围证据。' : 'You cannot view this path scope evidence.'}</p>
              : state.error ? <p role="alert" className="mt-2 text-[10px] text-rose-700">{zh ? '读取监控证据失败，请刷新重试。' : 'Could not load monitoring evidence. Refresh to retry.'} {state.error}</p>
                : state.loading ? <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '加载证据…' : 'Loading evidence…'}</p>
                  : evidence ? <>
                    <p className="mt-1 text-xs font-semibold text-[var(--heading-text)]">SLA：{slaStatusLabel(evidence.sla_status, zh)}</p>
                    {evidence.sla_reason !== 'policy_and_coverage_unavailable' && evidence.sla_reason !== 'insufficient_data' && <p className="mt-1 text-xs text-[var(--muted-text)]">{evidenceReason(evidence.sla_reason, zh)}</p>}
                    <p className="mt-2 text-xs text-[var(--heading-text)]">{zh ? '路径' : 'Path'}：{serviceDisabled ? (zh ? '未监控' : 'Not monitored') : pathStatusLabel(latestPathStatus, zh)}</p>
                    {!serviceDisabled && latestPathReason && <p className="mt-1 text-xs text-[var(--muted-text)]">{latestPathReason}</p>}
                    {evidence.evidence_count != null && <p className="mt-1 text-xs text-[var(--muted-text)]">{zh ? `最近 ${evidence.window_hours ?? 24} 小时 · ${evidence.evidence_count} 个有效样本` : `${evidence.evidence_count} valid samples in the last ${evidence.window_hours ?? 24} hours`}</p>}
                    {evidence.last_observed_at && <p className="text-xs text-[var(--muted-text)]">{zh ? '最近观测' : 'Last observed'}：{formatTimestamp(evidence.last_observed_at, zh)}</p>}
                    {evidence?.samples?.slice(0, 2).map((sample, index) => <div key={sample.id || `${pathScope}-${index}`} className="mt-2 border-t border-[var(--ui-border)] pt-2 text-[10px] text-[var(--muted-text)]">
                      <p>{pathStatusLabel(sample.effective_path_status || sample.latest_path_status || sample.effective_status || sample.path_status || sample.status, zh)} · {formatTimestamp(sample.observed_at, zh)}</p>
                      <p>{evidenceReason(sample.effective_path_reason || sample.latest_path_reason || sample.effective_reason || sample.path_reason || sample.reason, zh)}</p>
                      <p>{sample.latency_ms != null && <span className="mr-2">{zh ? '延迟' : 'Latency'} {sample.latency_ms} ms</span>}{sample.packet_loss_percent != null && <span>{zh ? '丢包' : 'Packet loss'} {sample.packet_loss_percent}%</span>}</p>
                    </div>)}
                  </> : <p className="mt-2 text-xs text-[var(--muted-text)]">{zh ? '暂未取得路径证据。' : 'Path evidence is unavailable.'}</p>}
          </div>;
        })}
      </div>
    </section>
    {item.description && <p className="mt-3 whitespace-pre-wrap text-xs text-[var(--muted-text)]">{item.description}</p>}
    <div className="mt-4">
      <h4 className="text-[11px] font-bold text-[var(--heading-text)]">{zh ? '站点端点' : 'Site endpoints'} · {endpoints.length}</h4>
      {endpoints.length ? <div className="mt-2 grid gap-3 sm:grid-cols-2">{endpoints.map((endpoint, index) => <div key={`${endpoint.endpoint_key}-${index}`} className="rounded-lg border border-[var(--ui-border)] p-3">
        <h5 className="text-[10px] font-bold text-[var(--heading-text)]">{endpoint.endpoint_key}</h5>
        <div className="mt-2 space-y-1 text-[10px] text-[var(--muted-text)]">
          <p>{zh ? '名称' : 'Name'}：{endpoint.endpoint_name || '--'}</p>
          <p>{zh ? '角色' : 'Role'}：{endpointRoleLabel(String(endpoint.endpoint_role || 'unknown'), zh)} · {endpoint.endpoint_type || '--'}</p>
          <p>{zh ? '站点' : 'Site'}：{endpoint.site_name || endpoint.site_id || '--'}</p>
          {endpoint.device_id && <p>{zh ? '设备' : 'Device'}：{endpoint.device_id}</p>}
          {endpoint.interface_id && <p>{zh ? '接口' : 'Interface'}：{endpoint.interface_id}{endpoint.if_index != null ? ` · ifIndex ${endpoint.if_index}` : ''}</p>}
        </div>
      </div>)}</div> : <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '未配置站点端点。' : 'No site endpoints configured.'}</p>}
    </div>
    <div className="mt-4">
      <h4 className="text-[11px] font-bold text-[var(--heading-text)]">{zh ? '成员接入线路' : 'Member access circuits'} · {members.length}</h4>
      {members.length ? <ul className="mt-2 space-y-1">{members.map((member, index) => <li key={`${member.circuit_id}-${index}`} className="flex flex-wrap justify-between gap-2 rounded-md bg-[var(--ui-surface-muted)] px-3 py-2 text-[10px]">
        <span className="text-[var(--heading-text)]">{member.link_name || member.circuit_name || member.circuit_id} · {member.membership_role || '—'}</span>
        <Link className="font-semibold text-[var(--ui-accent)] underline" to={`/monitor/circuits/${encodeURIComponent(member.circuit_id)}`}>{zh ? '查看线路监控' : 'View circuit monitoring'}</Link>
      </li>)}</ul> : <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '暂无成员线路。' : 'No member circuits.'}</p>}
    </div>
    <section className="mt-4" aria-label={zh ? '成员线路关联事件' : 'Member circuit correlations'}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h4 className="text-[11px] font-bold text-[var(--heading-text)]">{zh ? '成员线路关联事件' : 'Member circuit correlations'} · {correlationsTotal}</h4>
        <span className="rounded-full bg-amber-50 px-2 py-1 text-[9px] font-semibold text-amber-800">{zh ? '不作为服务健康或 SLA 证据' : 'Not service health or SLA evidence'}</span>
      </div>
      <p className="mt-2 rounded-md border border-amber-200 bg-amber-50/70 px-2 py-1.5 text-[10px] text-amber-800">{zh ? '这些事件关联到成员接入线路（service_health_evidence=false），仅供上下文参考，不参与逻辑服务健康或 SLA 判断。' : 'These events are associated with member access circuits (service_health_evidence=false) for context only; they do not determine logical service health or SLA.'}</p>
      {correlationsForbidden ? <ForbiddenState message={zh ? '当前账号无权读取成员线路关联事件。' : 'Your account cannot view member circuit correlations.'} />
        : correlationsError ? <p role="alert" className="mt-2 text-[10px] text-rose-700">{correlationsError}</p>
          : correlationsLoading ? <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '加载关联事件…' : 'Loading correlations…'}</p>
            : memberCorrelations.length ? <div className="mt-2 space-y-2">{memberCorrelations.map((event) => <article key={event.id} className="rounded-lg border border-[var(--ui-border)] p-2">
              <p className="text-[10px] font-semibold text-[var(--heading-text)]">{event.title || event.root_cause_code || event.id}</p>
              <p className="mt-1 text-[9px] text-[var(--muted-text)]">{event.resource_type || 'wan_link'} · {event.resource_id || '--'} · {event.association_type || 'service_member'} · {event.status || '--'} · {event.severity || '--'} · {formatTimestamp(event.starts_at, zh)}</p>
              {event.summary && <p className="mt-1 text-[10px] text-[var(--muted-text)]">{event.summary}</p>}
            </article>)}</div>
              : <p className="mt-2 text-[10px] text-[var(--muted-text)]">{zh ? '暂无成员线路关联事件。' : 'No member circuit correlations.'}</p>}
    </section>
  </div>;
};

export default WanServiceOverviewPanel;
