import React, { useEffect, useRef, useState } from 'react';
import { Save, X } from 'lucide-react';
import { ActionButton } from '../ui/ActionIconButton';
import { SelectField, TextField } from '../ui/FormField';
import { primaryActionBtnClass, secondaryActionBtnClass } from '../shared';
import type { WanCircuitEndpoint, WanCircuitFormPayload, WanCircuitItem, WanCircuitOptionQuery, WanCircuitOptions } from '../../types/wan-circuits';
import type { WanLinkOptionsResponse } from '../../types/wan';

interface Props {
  item: WanCircuitItem | null;
  options: WanCircuitOptions;
  language: 'zh' | 'en';
  saving?: boolean;
  onLoadOptions?: (query: WanCircuitOptionQuery, signal?: AbortSignal) => Promise<WanLinkOptionsResponse>;
  onRefreshDeviceInterfaces: (deviceId: string, action: 'create' | 'update') => Promise<void>;
  onSubmit: (payload: WanCircuitFormPayload) => void;
  onClose: () => void;
}

interface FormState {
  link_name: string;
  site_id: string;
  device_id: string;
  interface_id: string;
  provider: string;
  circuit_number: string;
  // Round-trip the legacy API value without exposing its ambiguous meaning in the form.
  public_ip: string;
  link_type: string;
  service_type: NonNullable<WanCircuitItem['service_type']>;
  business_purpose: NonNullable<WanCircuitItem['business_purpose']>;
  overlay_type: NonNullable<WanCircuitItem['overlay_type']>;
  access_medium: NonNullable<WanCircuitItem['access_medium']>;
  link_role: string;
  asymmetricBandwidth: boolean;
  direction_mode: 'normal' | 'reversed';
  contracted_download_mbps: string;
  contracted_upload_mbps: string;
  collection_interval_sec: string;
  customCollectionInterval: boolean;
  timezone: string;
  customTimezone: boolean;
  enabled: boolean;
  notes: string;
  aMeasurementScope: 'dedicated' | 'shared_interface';
  aEndpointRole: NonNullable<WanCircuitEndpoint['endpoint_role']>;
  aManagementDomain: NonNullable<WanCircuitEndpoint['management_domain']>;
  aVrfName: string;
  aPeerIp: string;
  aVlanId: string;
  zEndpoint: WanCircuitEndpoint;
}

const defaultZEndpoint = (item: WanCircuitItem | null): WanCircuitEndpoint => {
  const endpoint = item?.endpoints?.find((candidate) => candidate.side === 'Z');
  return endpoint
    ? {
        ...endpoint,
        side: 'Z',
        endpoint_type: endpoint.endpoint_type || 'unmanaged',
        site_id: endpoint.site_id || '',
        endpoint_role: endpoint.endpoint_role || 'unknown',
        management_domain: endpoint.management_domain || 'unknown',
        vrf_name: endpoint.vrf_name ?? '',
        peer_ip: endpoint.peer_ip ?? '',
        vlan_id: endpoint.vlan_id ?? null,
        counter_orientation: endpoint.counter_orientation || 'normal',
        measurement_scope: endpoint.measurement_scope || 'shared_interface',
      }
    : {
        side: 'Z',
        endpoint_type: 'unmanaged',
        site_id: item?.site_id || '',
        endpoint_name: '',
        endpoint_role: 'unknown',
        management_domain: 'unknown',
        vrf_name: '',
        peer_ip: '',
        vlan_id: null,
        counter_orientation: 'normal',
        measurement_scope: 'shared_interface',
      };
};

const initialState = (item: WanCircuitItem | null): FormState => ({
  link_name: item?.link_name || '',
  site_id: item?.site_id || '',
  device_id: item?.device_id || '',
  interface_id: item?.interface_id || '',
  provider: item?.provider || '',
  circuit_number: item?.circuit_number || '',
  public_ip: item?.public_ip || '',
  link_type: item?.link_type || '',
  service_type: item?.service_type || 'unknown',
  business_purpose: item?.business_purpose || 'unknown',
  overlay_type: item?.overlay_type || 'unknown',
  access_medium: item?.access_medium || 'unknown',
  link_role: item?.link_role || 'standalone',
  asymmetricBandwidth: Boolean(item?.contracted_download_bps && item?.contracted_upload_bps && item.contracted_download_bps !== item.contracted_upload_bps),
  direction_mode: item?.direction_mode === 'reversed' ? 'reversed' : 'normal',
  contracted_download_mbps: item?.contracted_download_bps ? String(item.contracted_download_bps / 1_000_000) : '',
  contracted_upload_mbps: item?.contracted_upload_bps ? String(item.contracted_upload_bps / 1_000_000) : '',
  collection_interval_sec: item?.collection_interval_sec ? String(item.collection_interval_sec) : '60',
  customCollectionInterval: Boolean(item?.collection_interval_sec && item.collection_interval_sec !== 60),
  timezone: item?.timezone || 'Asia/Shanghai',
  customTimezone: false,
  enabled: item?.enabled !== false && item?.enabled !== 0,
  notes: item?.notes || '',
  aMeasurementScope: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.measurement_scope || 'shared_interface',
  aEndpointRole: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.endpoint_role || 'unknown',
  aManagementDomain: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.management_domain || 'unknown',
  aVrfName: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.vrf_name || '',
  aPeerIp: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.peer_ip || '',
  aVlanId: item?.endpoints?.find((endpoint) => endpoint.side === 'A')?.vlan_id == null ? '' : String(item.endpoints.find((endpoint) => endpoint.side === 'A')?.vlan_id),
  zEndpoint: defaultZEndpoint(item),
});

const hasValidIfIndex = (ifIndex: number | null | undefined): ifIndex is number => typeof ifIndex === 'number' && Number.isInteger(ifIndex) && ifIndex > 0;
const isValidVlan = (value: string) => value === '' || (/^\d+$/.test(value) && Number(value) >= 1 && Number(value) <= 4094);
const isValidPeerIp = (value: string) => {
  if (!value.trim()) return true;
  const candidate = value.trim();
  const octets = candidate.split('.');
  if (octets.length === 4 && octets.every((part) => /^\d{1,3}$/.test(part) && Number(part) <= 255)) return true;
  if (!candidate.includes(':') || !/^[0-9a-f:]+$/i.test(candidate) || candidate.includes(':::')) return false;
  const halves = candidate.split('::');
  if (halves.length > 2) return false;
  const groups = halves.flatMap((half) => half ? half.split(':') : []);
  if (!groups.every((group) => /^[0-9a-f]{1,4}$/i.test(group))) return false;
  return halves.length === 2 ? groups.length < 8 : groups.length === 8;
};

type EndpointSide = 'A' | 'Z';
type OptionDevice = WanLinkOptionsResponse['devices'][number];
type OptionInterface = WanLinkOptionsResponse['interfaces'][number];
interface QueryStatus {
  page: number;
  total: number;
  hasMore: boolean;
  loading: boolean;
  error: string;
}
const emptyQueryStatus = (): QueryStatus => ({ page: 1, total: 0, hasMore: false, loading: false, error: '' });
const mergeById = <T extends { id: string }>(current: T[], incoming: T[]): T[] => {
  const values = new Map(current.map((item) => [item.id, item]));
  incoming.forEach((item) => values.set(item.id, item));
  return [...values.values()];
};

export const WanCircuitForm: React.FC<Props> = ({ item, options, language, saving, onLoadOptions, onRefreshDeviceInterfaces, onSubmit, onClose }) => {
  const zh = language === 'zh';
  const [form, setForm] = useState<FormState>(() => initialState(item));
  const [validationError, setValidationError] = useState('');
  const [interfaceRefreshing, setInterfaceRefreshing] = useState({ A: false, Z: false });
  const [interfaceRefreshErrors, setInterfaceRefreshErrors] = useState<{ A: string; Z: string }>({ A: '', Z: '' });
  const [deviceOptions, setDeviceOptions] = useState<Record<EndpointSide, OptionDevice[]>>({ A: options.devices, Z: options.devices });
  const [interfaceOptions, setInterfaceOptions] = useState<Record<EndpointSide, OptionInterface[]>>({ A: options.interfaces, Z: options.interfaces });
  const [deviceQueryStatus, setDeviceQueryStatus] = useState<Record<EndpointSide, QueryStatus>>({ A: emptyQueryStatus(), Z: emptyQueryStatus() });
  const [interfaceQueryStatus, setInterfaceQueryStatus] = useState<Record<EndpointSide, QueryStatus>>({ A: emptyQueryStatus(), Z: emptyQueryStatus() });
  const [deviceSearch, setDeviceSearch] = useState<Record<EndpointSide, string>>({ A: '', Z: '' });
  const [interfaceSearch, setInterfaceSearch] = useState<Record<EndpointSide, string>>({ A: '', Z: '' });
  const [verifiedDeviceIds, setVerifiedDeviceIds] = useState<Record<EndpointSide, string>>({ A: '', Z: '' });
  const [verifiedInterfaces, setVerifiedInterfaces] = useState<Record<EndpointSide, { deviceId: string; ids: string[] }>>({ A: { deviceId: '', ids: [] }, Z: { deviceId: '', ids: [] } });
  const requestSequence = useRef({ devices: { A: 0, Z: 0 }, interfaces: { A: 0, Z: 0 } });
  const requestControllers = useRef({ devices: { A: null as AbortController | null, Z: null as AbortController | null }, interfaces: { A: null as AbortController | null, Z: null as AbortController | null } });
  const deviceSearchTimers = useRef<Partial<Record<EndpointSide, ReturnType<typeof setTimeout>>>>({});
  const interfaceSearchTimers = useRef<Partial<Record<EndpointSide, ReturnType<typeof setTimeout>>>>({});
  const refreshSequence = useRef({ A: 0, Z: 0 });

  const selectedDeviceId = (side: EndpointSide) => side === 'A' ? form.device_id : String(form.zEndpoint.device_id || '');
  const selectedSiteId = (side: EndpointSide) => side === 'A' ? form.site_id : form.zEndpoint.site_id;

  const loadDevices = async (side: EndpointSide, args: { siteId?: string; keyword?: string; page?: number; deviceId?: string }) => {
    const page = args.page || 1;
    requestControllers.current.devices[side]?.abort();
    const controller = new AbortController();
    requestControllers.current.devices[side] = controller;
    const sequence = ++requestSequence.current.devices[side];
    setDeviceQueryStatus((current) => ({ ...current, [side]: { ...current[side], loading: true, error: '' } }));
    try {
      let incoming: OptionDevice[];
      let total: number;
      let hasMore: boolean;
      if (onLoadOptions) {
        const response = await onLoadOptions({
          mode: 'devices',
          site_id: args.siteId || undefined,
          device_id: args.deviceId || undefined,
          page,
          page_size: 50,
          keyword: args.keyword || '',
          service_type: form.service_type,
          recommended_only: false,
        }, controller.signal);
        incoming = response.devices;
        total = response.total ?? incoming.length;
        hasMore = Boolean(response.has_more);
      } else {
        const filtered = options.devices.filter((device) =>
          (!args.siteId || device.site_id === args.siteId)
          && (!args.deviceId || device.id === args.deviceId)
          && (!args.keyword || `${device.hostname || ''} ${device.ip_address || ''}`.toLowerCase().includes(args.keyword.toLowerCase())),
        );
        total = filtered.length;
        incoming = filtered.slice((page - 1) * 50, page * 50);
        hasMore = page * 50 < total;
      }
      if (requestSequence.current.devices[side] !== sequence) return;
      setDeviceOptions((current) => {
        const currentSelected = current[side].find((device) => device.id === selectedDeviceId(side));
        const pageItems = page > 1 ? current[side] : [];
        const protectedSelected = currentSelected && !incoming.some((device) => device.id === currentSelected.id) ? [currentSelected] : [];
        return { ...current, [side]: mergeById(protectedSelected, [...pageItems, ...incoming]) };
      });
      setDeviceQueryStatus((current) => ({ ...current, [side]: { page, total, hasMore, loading: false, error: '' } }));
      if (args.deviceId && incoming.some((device) => device.id === args.deviceId)) {
        setVerifiedDeviceIds((current) => ({ ...current, [side]: args.deviceId || '' }));
      }
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') return;
      if (requestSequence.current.devices[side] === sequence) {
        setDeviceQueryStatus((current) => ({ ...current, [side]: { ...current[side], loading: false, error: error instanceof Error ? error.message : (zh ? '设备列表加载失败。' : 'Could not load devices.') } }));
      }
    }
  };

  const loadInterfaces = async (side: EndpointSide, deviceId: string, args: { page?: number; keyword?: string; reset?: boolean } = {}) => {
    if (!deviceId) {
      setInterfaceOptions((current) => ({ ...current, [side]: [] }));
      setInterfaceQueryStatus((current) => ({ ...current, [side]: emptyQueryStatus() }));
      setVerifiedInterfaces((current) => ({ ...current, [side]: { deviceId: '', ids: [] } }));
      return;
    }
    const page = args.page || 1;
    requestControllers.current.interfaces[side]?.abort();
    const controller = new AbortController();
    requestControllers.current.interfaces[side] = controller;
    const sequence = ++requestSequence.current.interfaces[side];
    setInterfaceQueryStatus((current) => ({ ...current, [side]: { ...current[side], loading: true, error: '' } }));
    try {
      let incoming: OptionInterface[];
      let total: number;
      let hasMore: boolean;
      if (onLoadOptions) {
        const response = await onLoadOptions({ mode: 'interfaces', device_id: deviceId, page, page_size: 100, keyword: args.keyword || undefined }, controller.signal);
        incoming = response.interfaces;
        total = response.total ?? incoming.length;
        hasMore = Boolean(response.has_more);
        const responseDevice = response.device || response.devices.find((device) => device.id === deviceId);
        if (responseDevice) {
          setDeviceOptions((current) => ({ ...current, [side]: mergeById(current[side], [responseDevice]) }));
          setVerifiedDeviceIds((current) => ({ ...current, [side]: deviceId }));
        }
      } else {
        const filtered = options.interfaces.filter((entry) => entry.device_id === deviceId && (!args.keyword || `${entry.interface_name} ${entry.description || ''}`.toLowerCase().includes(args.keyword.toLowerCase())));
        total = filtered.length;
        incoming = filtered.slice((page - 1) * 100, page * 100);
        hasMore = page * 100 < total;
      }
      if (requestSequence.current.interfaces[side] !== sequence) return;
      setInterfaceOptions((current) => ({
        ...current,
        [side]: args.reset || page === 1 ? incoming : mergeById(current[side], incoming),
      }));
      setInterfaceQueryStatus((current) => ({ ...current, [side]: { page, total, hasMore, loading: false, error: '' } }));
      setVerifiedInterfaces((current) => {
        const prior = current[side].deviceId === deviceId ? current[side].ids : [];
        return { ...current, [side]: { deviceId, ids: [...new Set([...prior, ...incoming.map((entry) => entry.id)])] } };
      });
    } catch (error) {
      if (error instanceof Error && error.name === 'AbortError') return;
      if (requestSequence.current.interfaces[side] === sequence) {
        setInterfaceQueryStatus((current) => ({ ...current, [side]: { ...current[side], loading: false, error: error instanceof Error ? error.message : (zh ? '接口列表加载失败。' : 'Could not load interfaces.') } }));
      }
    }
  };

  useEffect(() => {
    const next = initialState(item);
    setForm(next);
    setValidationError('');
    setInterfaceRefreshing({ A: false, Z: false });
    setInterfaceRefreshErrors({ A: '', Z: '' });
    setDeviceOptions({ A: options.devices, Z: options.devices });
    setInterfaceOptions({ A: options.interfaces, Z: options.interfaces });
    setDeviceSearch({ A: '', Z: '' });
    setInterfaceSearch({ A: '', Z: '' });
    setVerifiedDeviceIds({ A: '', Z: '' });
    setVerifiedInterfaces({ A: { deviceId: '', ids: [] }, Z: { deviceId: '', ids: [] } });
    setDeviceQueryStatus({ A: emptyQueryStatus(), Z: emptyQueryStatus() });
    setInterfaceQueryStatus({ A: emptyQueryStatus(), Z: emptyQueryStatus() });
    requestSequence.current = {
      devices: { A: requestSequence.current.devices.A + 1, Z: requestSequence.current.devices.Z + 1 },
      interfaces: { A: requestSequence.current.interfaces.A + 1, Z: requestSequence.current.interfaces.Z + 1 },
    };
    if (onLoadOptions) {
      if (next.device_id) {
        void loadDevices('A', { siteId: next.site_id, deviceId: next.device_id });
        void loadInterfaces('A', next.device_id, { keyword: item?.interface_name || undefined });
      }
      if (next.zEndpoint.endpoint_type === 'managed' && next.zEndpoint.device_id) {
        void loadDevices('Z', { siteId: next.zEndpoint.site_id, deviceId: next.zEndpoint.device_id });
        void loadInterfaces('Z', next.zEndpoint.device_id, { keyword: next.zEndpoint.endpoint_name || undefined });
      }
    }
  }, [item, language]);

  useEffect(() => () => {
    Object.values(deviceSearchTimers.current).forEach((timer) => timer && clearTimeout(timer));
    Object.values(interfaceSearchTimers.current).forEach((timer) => timer && clearTimeout(timer));
    Object.values(requestControllers.current.devices).forEach((controller) => controller?.abort());
    Object.values(requestControllers.current.interfaces).forEach((controller) => controller?.abort());
  }, []);

  const visibleDevices = deviceOptions.A.filter((device) => !form.site_id || device.site_id === form.site_id);
  const visibleInterfaces = interfaceOptions.A.filter((entry) => entry.device_id === form.device_id && hasValidIfIndex(entry.if_index));
  const zDevices = deviceOptions.Z.filter((device) => !form.zEndpoint.site_id || device.site_id === form.zEndpoint.site_id);
  const zInterfaces = interfaceOptions.Z.filter((entry) => entry.device_id === form.zEndpoint.device_id && hasValidIfIndex(entry.if_index));
  const aDevice = visibleDevices.find((device) => device.id === form.device_id)
    || (item?.device_id === form.device_id && form.device_id ? { id: form.device_id, site_id: form.site_id, hostname: form.device_id } : undefined);
  const aInterface = visibleInterfaces.find((entry) => entry.id === form.interface_id)
    || (item?.interface_id === form.interface_id && form.interface_id ? { id: form.interface_id, device_id: form.device_id, interface_name: item.interface_name, if_index: item.if_index } : undefined);
  const zInterface = zInterfaces.find((entry) => entry.id === form.zEndpoint.interface_id)
    || (item?.endpoints?.some((endpoint) => endpoint.side === 'Z' && endpoint.interface_id === form.zEndpoint.interface_id) && form.zEndpoint.interface_id
      ? { id: form.zEndpoint.interface_id, device_id: String(form.zEndpoint.device_id || ''), interface_name: form.zEndpoint.endpoint_name || form.zEndpoint.interface_id, if_index: form.zEndpoint.if_index }
      : undefined);
  const aDeviceChoices = visibleDevices.some((device) => device.id === form.device_id) || !aDevice ? visibleDevices : [aDevice, ...visibleDevices];
  const zDeviceChoices = zDevices.some((device) => device.id === form.zEndpoint.device_id) || !form.zEndpoint.device_id
    ? zDevices
    : [{ id: String(form.zEndpoint.device_id), site_id: form.zEndpoint.site_id, hostname: String(form.zEndpoint.device_id) }, ...zDevices];
  const aInterfaceChoices = visibleInterfaces.some((entry) => entry.id === form.interface_id) || !aInterface ? visibleInterfaces : [aInterface, ...visibleInterfaces];
  const zInterfaceChoices = zInterfaces.some((entry) => entry.id === form.zEndpoint.interface_id) || !zInterface ? zInterfaces : [zInterface, ...zInterfaces];

  const update = <K extends keyof FormState>(key: K, value: FormState[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
  };
  const updateBandwidth = (direction: 'download' | 'upload', value: string) => {
    setForm((current) => {
      if (direction === 'download') {
        return {
          ...current,
          contracted_download_mbps: value,
          ...(current.asymmetricBandwidth ? {} : { contracted_upload_mbps: value }),
        };
      }
      return { ...current, contracted_upload_mbps: value };
    });
  };
  const setAsymmetricBandwidth = (checked: boolean) => {
    setForm((current) => ({
      ...current,
      asymmetricBandwidth: checked,
      ...(checked ? {} : { contracted_upload_mbps: current.contracted_download_mbps }),
    }));
  };
  const updateZ = (patch: Partial<WanCircuitEndpoint>) => {
    setForm((current) => ({ ...current, zEndpoint: { ...current.zEndpoint, ...patch, side: 'Z' } }));
  };
  const changeEndpointSite = (side: EndpointSide, siteId: string) => {
    requestControllers.current.devices[side]?.abort();
    requestControllers.current.interfaces[side]?.abort();
    if (deviceSearchTimers.current[side]) clearTimeout(deviceSearchTimers.current[side]);
    if (interfaceSearchTimers.current[side]) clearTimeout(interfaceSearchTimers.current[side]);
    requestSequence.current.devices[side] += 1;
    requestSequence.current.interfaces[side] += 1;
    if (side === 'A') {
      setForm((current) => ({
        ...current,
        site_id: siteId,
        device_id: '',
        interface_id: '',
        aVrfName: '',
        timezone: options.sites.find((site) => site.id === siteId)?.timezone || 'Asia/Shanghai',
        customTimezone: false,
      }));
    } else {
      setForm((current) => ({
        ...current,
        zEndpoint: { ...current.zEndpoint, site_id: siteId, device_id: null, interface_id: null, if_index: null, vrf_name: null, side: 'Z' },
      }));
    }
    setDeviceOptions((current) => ({ ...current, [side]: [] }));
    setInterfaceOptions((current) => ({ ...current, [side]: [] }));
    setVerifiedDeviceIds((current) => ({ ...current, [side]: '' }));
    setVerifiedInterfaces((current) => ({ ...current, [side]: { deviceId: '', ids: [] } }));
    setDeviceSearch((current) => ({ ...current, [side]: '' }));
    setDeviceQueryStatus((current) => ({ ...current, [side]: emptyQueryStatus() }));
    setInterfaceQueryStatus((current) => ({ ...current, [side]: emptyQueryStatus() }));
    if (siteId) void loadDevices(side, { siteId });
  };
  const changeEndpointDevice = (side: EndpointSide, deviceId: string) => {
    requestControllers.current.interfaces[side]?.abort();
    if (interfaceSearchTimers.current[side]) clearTimeout(interfaceSearchTimers.current[side]);
    requestSequence.current.interfaces[side] += 1;
    if (side === 'A') {
      setForm((current) => ({ ...current, device_id: deviceId, interface_id: '', aVrfName: '' }));
    } else {
      updateZ({ device_id: deviceId || null, interface_id: null, if_index: null, vrf_name: null });
    }
    setVerifiedDeviceIds((current) => ({ ...current, [side]: deviceId }));
    setVerifiedInterfaces((current) => ({ ...current, [side]: { deviceId: '', ids: [] } }));
    setInterfaceOptions((current) => ({ ...current, [side]: [] }));
    setInterfaceSearch((current) => ({ ...current, [side]: '' }));
    if (deviceId) void loadInterfaces(side, deviceId);
  };
  const searchDevices = (side: EndpointSide, value: string) => {
    requestControllers.current.devices[side]?.abort();
    setDeviceSearch((current) => ({ ...current, [side]: value }));
    requestSequence.current.devices[side] += 1;
    if (deviceSearchTimers.current[side]) clearTimeout(deviceSearchTimers.current[side]);
    deviceSearchTimers.current[side] = setTimeout(() => {
      void loadDevices(side, { siteId: selectedSiteId(side), keyword: value, page: 1 });
    }, 300);
  };
  const searchInterfaces = (side: EndpointSide, value: string) => {
    requestControllers.current.interfaces[side]?.abort();
    setInterfaceSearch((current) => ({ ...current, [side]: value }));
    requestSequence.current.interfaces[side] += 1;
    if (interfaceSearchTimers.current[side]) clearTimeout(interfaceSearchTimers.current[side]);
    interfaceSearchTimers.current[side] = setTimeout(() => {
      void loadInterfaces(side, selectedDeviceId(side), { keyword: value, page: 1, reset: true });
    }, 300);
  };
  const loadNextDevices = (side: EndpointSide) => {
    const status = deviceQueryStatus[side];
    if (!status.loading && status.hasMore) {
      void loadDevices(side, { siteId: selectedSiteId(side), keyword: deviceSearch[side], page: status.page + 1 });
    }
  };
  const loadNextInterfaces = (side: EndpointSide) => {
    const status = interfaceQueryStatus[side];
    if (!status.loading && status.hasMore) {
      void loadInterfaces(side, selectedDeviceId(side), { keyword: interfaceSearch[side], page: status.page + 1 });
    }
  };
  const refreshDeviceInterfaces = async (side: EndpointSide, deviceId: string) => {
    const sequence = ++refreshSequence.current[side];
    if (!deviceId) {
      setInterfaceRefreshing((current) => ({ ...current, [side]: false }));
      setInterfaceRefreshErrors((current) => ({ ...current, [side]: '' }));
      return;
    }
    setInterfaceRefreshing((current) => ({ ...current, [side]: true }));
    setInterfaceRefreshErrors((current) => ({ ...current, [side]: '' }));
    try {
      await onRefreshDeviceInterfaces(deviceId, item ? 'update' : 'create');
      await loadInterfaces(side, deviceId, { keyword: interfaceSearch[side], reset: true });
    } catch (error) {
      if (refreshSequence.current[side] === sequence) {
        setInterfaceRefreshErrors((current) => ({
          ...current,
          [side]: error instanceof Error ? error.message : (zh ? '读取端口失败，请重试。' : 'Failed to read ports. Please retry.'),
        }));
      }
    } finally {
      if (refreshSequence.current[side] === sequence) {
        setInterfaceRefreshing((current) => ({ ...current, [side]: false }));
      }
    }
  };

  const submit = (event: React.FormEvent) => {
    event.preventDefault();
    const down = Number(form.contracted_download_mbps);
    const up = Number(form.asymmetricBandwidth ? form.contracted_upload_mbps : form.contracted_download_mbps);
    if (!form.link_name.trim() || !form.site_id || !form.device_id || !form.interface_id || !Number.isFinite(down) || down <= 0 || down > 10_000_000 || !Number.isFinite(up) || up <= 0 || up > 10_000_000) {
      setValidationError(zh ? '请填写线路名称、本端站点/设备/端口及有效带宽（大于 0，最多 10,000,000 Mbps）。' : 'Circuit name, local site/device/port and valid capacity (over 0 and at most 10,000,000 Mbps) are required.');
      return;
    }
    const collectionInterval = Number(form.collection_interval_sec);
    if (form.customCollectionInterval && (!Number.isInteger(collectionInterval) || collectionInterval < 30 || collectionInterval > 3600)) {
      setValidationError(zh ? '自定义采集间隔必须是 30 至 3,600 秒之间的整数。' : 'The custom collection interval must be a whole number between 30 and 3,600 seconds.');
      return;
    }
    if (!item && form.service_type === 'unknown') {
      setValidationError(zh ? '请选择明确的接入服务类型；历史线路的 unknown 值无需因编辑其他字段而重分类。' : 'Choose an access service type. Existing unknown circuits can still be edited without reclassification.');
      return;
    }
    const zVlan = form.zEndpoint.vlan_id == null ? '' : String(form.zEndpoint.vlan_id);
    if (!isValidVlan(form.aVlanId) || !isValidVlan(zVlan) || !isValidPeerIp(form.aPeerIp) || !isValidPeerIp(String(form.zEndpoint.peer_ip || '')) || form.aVrfName.length > 128 || String(form.zEndpoint.vrf_name || '').length > 128) {
      setValidationError(zh ? 'VLAN 必须为空或为 1–4094 的整数；对端 IP 必须是单个 IPv4/IPv6 地址，VRF 名称最多 128 个字符。' : 'VLAN must be blank or an integer from 1 to 4094; peer IP must be one IPv4/IPv6 address and VRF names can contain up to 128 characters.');
      return;
    }
    if (!aDevice || verifiedDeviceIds.A !== form.device_id || !aInterface || !hasValidIfIndex(aInterface.if_index) || !verifiedInterfaces.A.ids.includes(form.interface_id)) {
      setValidationError(zh ? 'A 端设备或接口无法验证，或已超出当前权限。请重新加载候选项后再保存。' : 'The A-side device or interface could not be verified or is outside your current access. Reload the options before saving.');
      return;
    }
    if (form.zEndpoint.endpoint_type === 'managed' && (!form.zEndpoint.site_id || !form.zEndpoint.device_id || !form.zEndpoint.interface_id)) {
      setValidationError(zh ? '请选择 Z 端（线路对端）的站点、设备和接口。' : 'Select a site, device and interface for the managed Z endpoint.');
      return;
    }
    if (form.zEndpoint.endpoint_type === 'managed' && (!zInterface || !hasValidIfIndex(zInterface.if_index) || verifiedDeviceIds.Z !== form.zEndpoint.device_id || !verifiedInterfaces.Z.ids.includes(String(form.zEndpoint.interface_id || '')) || !zDevices.some((device) => device.id === form.zEndpoint.device_id))) {
      setValidationError(zh ? 'Z 端设备或接口无法验证，或已超出当前权限。请重新加载候选项后再保存。' : 'The Z-side device or interface could not be verified or is outside your current access. Reload the options before saving.');
      return;
    }
    if (form.zEndpoint.endpoint_type === 'unmanaged' && !form.zEndpoint.endpoint_name?.trim()) {
      setValidationError(zh ? '请填写线路对端名称。' : 'Enter a name for the remote circuit endpoint.');
      return;
    }

    const aEndpoint: WanCircuitEndpoint = {
      side: 'A',
      endpoint_type: 'managed',
      site_id: form.site_id,
      device_id: form.device_id,
      interface_id: form.interface_id,
      endpoint_name: aInterface.interface_name,
      if_index: aInterface.if_index,
      counter_orientation: form.direction_mode,
      measurement_scope: form.aMeasurementScope,
      endpoint_role: form.aEndpointRole,
      management_domain: form.aManagementDomain,
      vrf_name: form.aVrfName.trim() || null,
      peer_ip: form.aPeerIp.trim() || null,
      vlan_id: form.aVlanId.trim() ? Number(form.aVlanId) : null,
    };
    const zEndpoint: WanCircuitEndpoint = {
      ...form.zEndpoint,
      side: 'Z',
      endpoint_role: form.zEndpoint.endpoint_role || 'unknown',
      management_domain: form.zEndpoint.management_domain || 'unknown',
      vrf_name: String(form.zEndpoint.vrf_name || '').trim() || null,
      peer_ip: String(form.zEndpoint.peer_ip || '').trim() || null,
      vlan_id: form.zEndpoint.vlan_id == null ? null : Number(form.zEndpoint.vlan_id),
      site_id: form.zEndpoint.site_id || '',
      endpoint_name: form.zEndpoint.endpoint_type === 'managed'
        ? (zInterface?.interface_name || String(form.zEndpoint.endpoint_name || '').trim())
        : String(form.zEndpoint.endpoint_name || '').trim(),
      ...(form.zEndpoint.endpoint_type === 'unmanaged' ? { device_id: null, interface_id: null, if_index: null } : {}),
    };
    if (form.zEndpoint.endpoint_type === 'managed') zEndpoint.if_index = zInterface?.if_index ?? null;

    onSubmit({
      id: item?.id,
      link_name: form.link_name.trim(),
      site_id: form.site_id,
      device_id: form.device_id,
      interface_id: form.interface_id,
      provider: form.provider.trim(),
      circuit_number: form.circuit_number.trim(),
      public_ip: form.public_ip.trim(),
      link_type: form.link_type.trim() || item?.link_type || 'unknown',
      service_type: form.service_type,
      business_purpose: form.business_purpose,
      overlay_type: form.overlay_type,
      access_medium: form.access_medium,
      link_role: form.link_role,
      direction_mode: form.direction_mode,
      contracted_download_mbps: down,
      contracted_upload_mbps: up,
      collection_interval_sec: form.customCollectionInterval ? Math.max(30, Number(form.collection_interval_sec || 60)) : 60,
      timezone: form.timezone || 'Asia/Shanghai',
      enabled: form.enabled,
      notes: form.notes.trim(),
      endpoints: [aEndpoint, zEndpoint],
      expected_version: item?.configuration_version,
    });
  };

  const noAInterfaces = Boolean(form.device_id) && !interfaceQueryStatus.A.loading && visibleInterfaces.length === 0;
  const aInterfaceHelp: React.ReactNode = interfaceRefreshing.A
    ? (zh ? '正在刷新设备端口，请稍候…' : 'Refreshing device interfaces…')
    : interfaceQueryStatus.A.loading
      ? (zh ? '正在加载已选设备的接口列表…' : 'Loading interfaces for this device…')
      : deviceQueryStatus.A.error
        ? (zh ? `设备候选加载失败：${deviceQueryStatus.A.error}` : `Could not load device options: ${deviceQueryStatus.A.error}`)
        : interfaceQueryStatus.A.error
          ? (zh ? `接口列表加载失败：${interfaceQueryStatus.A.error}` : `Could not load interfaces: ${interfaceQueryStatus.A.error}`)
    : interfaceRefreshErrors.A
      ? (zh ? `SNMP 刷新失败：${interfaceRefreshErrors.A}` : `SNMP refresh failed: ${interfaceRefreshErrors.A}`)
      : !form.device_id
        ? (zh ? '选择设备后会读取已有接口清单；SNMP 刷新需要手动点击。' : 'Choosing a device loads its stored interfaces. SNMP refresh requires an explicit action.')
        : noAInterfaces
          ? (zh ? '没有可验证的接口。可手动刷新端口；刷新不会在普通页面加载时运行。' : 'No verified interfaces are available. You can refresh them manually; routine page loads never poll the device.')
          : (zh ? '请选择实际连接运营商线路的端口；不要选择管理口或内网口。' : 'Choose the port connected to the carrier circuit; do not select a management or LAN port.');
  const zInterfaceHelp: React.ReactNode = interfaceRefreshing.Z
    ? (zh ? '正在刷新对端设备端口，请稍候…' : 'Refreshing remote device interfaces…')
    : interfaceQueryStatus.Z.loading
      ? (zh ? '正在加载对端接口列表…' : 'Loading remote interfaces…')
      : deviceQueryStatus.Z.error
        ? (zh ? `对端设备候选加载失败：${deviceQueryStatus.Z.error}` : `Could not load remote device options: ${deviceQueryStatus.Z.error}`)
        : interfaceQueryStatus.Z.error
          ? (zh ? `对端接口列表加载失败：${interfaceQueryStatus.Z.error}` : `Could not load remote interfaces: ${interfaceQueryStatus.Z.error}`)
    : interfaceRefreshErrors.Z
      ? (zh ? `SNMP 刷新失败：${interfaceRefreshErrors.Z}` : `SNMP refresh failed: ${interfaceRefreshErrors.Z}`)
      : !form.zEndpoint.device_id
        ? (zh ? '选择对端设备后会读取已有接口清单；SNMP 刷新需要手动点击。' : 'Choosing a remote device loads stored interfaces. SNMP refresh requires an explicit action.')
        : zInterfaces.length === 0
          ? (zh ? '没有可验证的接口。可手动刷新端口；普通页面加载不会轮询设备。' : 'No verified interfaces are available. You can refresh them manually; routine page loads do not poll devices.')
          : (zh ? '选择实际连接本条专线的端口。' : 'Choose the port connected to this circuit.');

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4" role="dialog" aria-modal="true" aria-labelledby="wan-circuit-form-title">
      <form onSubmit={submit} className="max-h-[90vh] w-full max-w-5xl overflow-y-auto rounded-2xl border border-[var(--ui-border)] bg-[var(--ui-surface)] p-5 shadow-xl">
        <div className="flex items-start justify-between gap-3">
          <div>
            <p className="text-[10px] font-bold uppercase tracking-[0.16em] text-[var(--ui-accent)]">{item ? (zh ? '编辑线路' : 'Edit circuit') : (zh ? '注册线路' : 'Register circuit')}</p>
            <h2 id="wan-circuit-form-title" className="mt-1 text-base font-bold text-[var(--heading-text)]">{item?.link_name || (zh ? '新专线' : 'New circuit')}</h2>
          </div>
          <ActionButton icon={X} size="sm" onClick={onClose}>{zh ? '关闭' : 'Close'}</ActionButton>
        </div>

        <section className="mt-4 rounded-xl border border-[var(--ui-border)] p-4">
          <div className="mb-3">
            <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '线路信息' : 'Circuit information'}</h3>
            <p className="mt-1 text-[11px] text-[var(--muted-text)]">{zh ? '先描述线路本身；设备和端口在下一步选择。' : 'Describe the circuit first, then choose its devices and ports.'}</p>
          </div>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <TextField label={zh ? '线路名称 *' : 'Circuit name *'} value={form.link_name} onChange={(value) => update('link_name', value)} placeholder={zh ? '例如：武汉至上海电信专线' : 'e.g. Wuhan–Shanghai Telecom'} />
            <TextField label={zh ? '运营商' : 'Provider'} value={form.provider} onChange={(value) => update('provider', value)} suggestions={zh ? ['中国电信', '中国联通', '中国移动', '中国广电', '中国教育和科研计算机网', '阿里云', '腾讯云', '华为云', '其他'] : ['China Telecom', 'China Unicom', 'China Mobile', 'China Broadnet', 'CERNET', 'Alibaba Cloud', 'Tencent Cloud', 'Huawei Cloud', 'Other']} placeholder={zh ? '常见运营商可选，也可直接输入' : 'Choose a common provider or enter a custom value'} />
            <TextField label={zh ? '运营商电路编号' : 'Carrier circuit number'} value={form.circuit_number} onChange={(value) => update('circuit_number', value)} helperText={zh ? '填写合同、账单或运营商工单上的线路编号。' : 'Use the circuit ID from the contract or carrier ticket.'} />
            <SelectField
              label={zh ? '接入服务类型 *' : 'Access service type *'}
              value={form.service_type}
              onChange={(value) => update('service_type', value as FormState['service_type'])}
              options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' },
                { value: 'dia', label: zh ? '互联网专线（DIA）' : 'Dedicated Internet (DIA)' },
                { value: 'broadband', label: zh ? '宽带' : 'Broadband' },
                { value: 'mpls_l3vpn', label: 'MPLS L3VPN' },
                { value: 'mpls_l2vpn', label: 'MPLS L2VPN' },
                { value: 'ethernet_private', label: zh ? '以太网专线' : 'Private Ethernet' },
                { value: 'cloud_private', label: zh ? '云专线' : 'Cloud private circuit' },
                { value: 'dark_fiber', label: zh ? '暗光纤' : 'Dark fiber' },
                { value: 'other', label: zh ? '其他' : 'Other' },
              ]}
              language={language}
              helperText={zh ? '按运营商交付的接入服务选择；未知历史线路可保持“未确认”。' : 'Choose the carrier-delivered access service. Existing unknown circuits may stay unclassified.'}
            />
            <SelectField
              label={zh ? '主要业务用途' : 'Primary business purpose'}
              value={form.business_purpose}
              onChange={(value) => update('business_purpose', value as FormState['business_purpose'])}
              options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' },
                { value: 'internet_access', label: zh ? '互联网访问' : 'Internet access' },
                { value: 'branch_interconnect', label: zh ? '分支互联' : 'Branch interconnect' },
                { value: 'dc_interconnect', label: zh ? '数据中心互联' : 'Data center interconnect' },
                { value: 'cloud_interconnect', label: zh ? '云互联' : 'Cloud interconnect' },
                { value: 'other', label: zh ? '其他' : 'Other' },
              ]}
              language={language}
            />
            {item && form.service_type === 'unknown' && form.link_type && (
              <p className="rounded-lg border border-amber-300 bg-amber-50/70 p-3 text-xs text-amber-900 dark:border-amber-900/50 dark:bg-amber-950/20 dark:text-amber-200 sm:col-span-2">
                {zh ? '历史线路类型（原始值）' : 'Legacy circuit type (original value)'}：<strong>{form.link_type}</strong>
                {' · '}{zh ? '尚未确认服务类型；编辑其他字段不会推断或改写此值。' : 'Service type is unconfirmed. Editing other fields will not infer or rewrite this value.'}
              </p>
            )}
            <SelectField
              label={zh ? '冗余角色' : 'Redundancy role'}
              value={form.link_role}
              onChange={(value) => update('link_role', value)}
              options={[
                { value: 'standalone', label: zh ? '单线路' : 'Standalone' },
                { value: 'primary', label: zh ? '主线路' : 'Primary' },
                { value: 'backup', label: zh ? '备用线路' : 'Backup' },
                { value: 'load_balanced', label: zh ? '负载分担' : 'Load balanced' },
              ]}
              language={language}
              helperText={zh ? '单条线路选“单线路”；只有与其他线路组成冗余组时才选主线路、备用线路或负载分担。' : 'Choose Standalone for an independent circuit. Other roles apply only within a redundancy group.'}
            />
            <div className="sm:col-span-2 lg:col-span-3 rounded-lg bg-[var(--ui-surface-muted)] p-3">
              <TextField
                label={form.asymmetricBandwidth ? (zh ? '对端 → 本端（Z→A，下行 Mbps）' : 'Remote → local (Z→A, download Mbps)') : (zh ? '双向对称带宽（Mbps）' : 'Symmetric bandwidth (Mbps)')}
                type="number"
                min={0}
                max={10_000_000}
                step="any"
                value={form.contracted_download_mbps}
                onChange={(value) => updateBandwidth('download', value)}
                placeholder={zh ? '例如：100' : 'e.g. 100'}
                helperText={form.asymmetricBandwidth ? (zh ? '合同规定的数据从线路对端进入本端的带宽。' : 'Contracted capacity from the remote endpoint into the local endpoint.') : (zh ? '上下行相同的线路只需填写一次；系统会将相同带宽用于两个方向。' : 'For equal capacity in both directions, enter the value once.')}
              />
              <label className="mt-3 flex items-center gap-2 text-xs font-semibold text-[var(--heading-text)]">
                <input type="checkbox" checked={form.asymmetricBandwidth} onChange={(event) => setAsymmetricBandwidth(event.target.checked)} />
                {zh ? '上下行合同带宽不同（非对称）' : 'Different capacity in each direction (asymmetric)'}
              </label>
              {form.asymmetricBandwidth && (
                <TextField
                  className="mt-3"
                  label={zh ? '本端 → 对端（A→Z，上行 Mbps）' : 'Local → remote (A→Z, upload Mbps)'}
                  type="number"
                  min={0}
                  max={10_000_000}
                  step="any"
                  value={form.contracted_upload_mbps}
                  onChange={(value) => updateBandwidth('upload', value)}
                  placeholder={zh ? '例如：50' : 'e.g. 50'}
                  helperText={zh ? '合同规定的数据从本端发往线路对端的带宽。' : 'Contracted capacity from the local endpoint to the remote endpoint.'}
                />
              )}
            </div>
          </div>
        </section>

        <section className="mt-4 rounded-xl border border-[var(--ui-border)] p-4">
          <div className="mb-3">
            <h3 className="text-sm font-bold text-[var(--heading-text)]">{zh ? '线路两端' : 'Circuit endpoints'}</h3>
            <p className="mt-1 text-[11px] leading-5 text-[var(--muted-text)]">
              {zh ? 'A、Z 只是线路两端的代号，不代表上行或下行。本端用于采集线路流量；如果对端也是本系统纳管设备，可选择它并自动读取端口。' : 'A and Z are endpoint labels, not traffic directions. The local end anchors collection; choose a managed remote device to read its port too.'}
            </p>
          </div>
          <div className="grid gap-3 lg:grid-cols-2">
            <div className="rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface-muted)] p-3">
              <div className="mb-3">
                <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? '本端（A 端）' : 'Local endpoint (A)'}</h4>
                <p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '选择本系统用于监控这条专线的站点、设备和端口。' : 'Select the site, device and port used to monitor this circuit.'}</p>
              </div>
              <div className="space-y-3">
                <SelectField
                  label={zh ? '本端站点 *' : 'Local site *'}
                  value={form.site_id}
                  onChange={(value) => changeEndpointSite('A', value)}
                  options={options.sites.map((site) => ({ value: site.id, label: site.site_name }))}
                  language={language}
                />
                <TextField
                  label={zh ? '搜索本端设备' : 'Search local devices'}
                  value={deviceSearch.A}
                  onChange={(value) => searchDevices('A', value)}
                  disabled={!form.site_id}
                  placeholder={zh ? '按设备名称或 IP 搜索' : 'Search by hostname or IP'}
                />
                <SelectField
                  label={zh ? '本端设备 *' : 'Local device *'}
                  value={form.device_id}
                  onChange={(value) => changeEndpointDevice('A', value)}
                  options={aDeviceChoices.map((device) => ({
                    value: device.id,
                    label: `${device.hostname || device.ip_address || device.id}${device.recommended ? (zh ? ' · 推荐' : ' · Recommended') : ''}${device.has_monitorable_interfaces === false ? (zh ? ' · 暂无可验证接口' : ' · No verified interfaces') : ''}`,
                  }))}
                  language={language}
                  disabled={!form.site_id || deviceQueryStatus.A.loading}
                  helperText={deviceQueryStatus.A.error || (zh ? '按需搜索并分页加载；设备角色只用于推荐，不会限制合法候选。' : 'Search and page through candidates. Device roles affect recommendations, not eligibility.')}
                  helperTone={deviceQueryStatus.A.error ? 'warning' : 'neutral'}
                  helperRole={deviceQueryStatus.A.error ? 'alert' : undefined}
                />
                {deviceQueryStatus.A.hasMore && <button type="button" className="text-left text-xs font-semibold text-[var(--ui-accent)] disabled:opacity-50" disabled={deviceQueryStatus.A.loading} onClick={() => loadNextDevices('A')}>{deviceQueryStatus.A.loading ? (zh ? '加载中…' : 'Loading…') : (zh ? '加载更多设备' : 'Load more devices')}</button>}
                <div className="flex flex-wrap items-center gap-2">
                  <TextField
                    className="min-w-0 flex-1"
                    label={zh ? '搜索本端接口' : 'Search local interfaces'}
                    value={interfaceSearch.A}
                    onChange={(value) => searchInterfaces('A', value)}
                    disabled={!form.device_id || interfaceQueryStatus.A.loading}
                    placeholder={zh ? '输入接口名或描述筛选' : 'Filter by interface or description'}
                  />
                  {form.device_id && <button type="button" className="mt-5 rounded-lg border border-[var(--ui-border)] px-3 py-2 text-xs font-semibold text-[var(--ui-fg)] disabled:opacity-50" disabled={interfaceRefreshing.A} onClick={() => void refreshDeviceInterfaces('A', form.device_id)}>{interfaceRefreshing.A ? (zh ? '刷新中…' : 'Refreshing…') : (zh ? '刷新本端端口' : 'Refresh local interfaces')}</button>}
                </div>
                <SelectField
                    label={zh ? '本端连接专线的端口 *' : 'Local circuit port *'}
                  value={form.interface_id}
                  onChange={(value) => setForm((current) => ({
                    ...current, interface_id: value,
                    aVrfName: visibleInterfaces.find((entry) => entry.id === value)?.vrf_name || '',
                  }))}
                  options={aInterfaceChoices.map((entry) => ({ value: entry.id, label: `${entry.interface_name}${hasValidIfIndex(entry.if_index) ? '' : (zh ? ' · ifIndex 不可用' : ' · ifIndex unavailable')}` }))}
                  language={language}
                  disabled={interfaceRefreshing.A || interfaceQueryStatus.A.loading || !form.device_id}
                  helperText={aInterfaceHelp}
                  helperTone={interfaceRefreshErrors.A || interfaceQueryStatus.A.error || deviceQueryStatus.A.error || noAInterfaces ? 'warning' : 'neutral'}
                  helperRole={interfaceRefreshErrors.A || interfaceQueryStatus.A.error || deviceQueryStatus.A.error ? 'alert' : noAInterfaces ? 'status' : undefined}
                />
                {interfaceQueryStatus.A.hasMore && <button type="button" className="text-left text-xs font-semibold text-[var(--ui-accent)] disabled:opacity-50" disabled={interfaceQueryStatus.A.loading} onClick={() => loadNextInterfaces('A')}>{zh ? '加载更多接口' : 'Load more interfaces'}</button>}
              </div>
              <p className="mt-3 rounded-md bg-[var(--ui-surface)] px-2.5 py-2 text-[10px] text-[var(--muted-text)]">
                {options.sites.find((site) => site.id === form.site_id)?.site_name || (zh ? '未选择站点' : 'No site selected')}
                {' · '}{aDevice?.hostname || aDevice?.ip_address || (zh ? '未选择设备' : 'No device selected')}
                {' · '}{aInterface?.interface_name || (zh ? '尚未选择端口' : 'No port selected')}
              </p>
            </div>

            <div className="rounded-lg border border-[var(--ui-border)] p-3">
              <div className="mb-3 flex items-start justify-between gap-3">
                <div>
                  <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? '线路对端（Z 端）' : 'Remote endpoint (Z)'}</h4>
                  <p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '与本端结构一致；差别只在于对端是否由本系统纳管。' : 'The same endpoint structure; the only difference is whether Nexora manages the remote device.'}</p>
                </div>
                <div className="w-48 shrink-0">
                  <SelectField
                    label={zh ? '对端类型' : 'Remote endpoint type'}
                    value={form.zEndpoint.endpoint_type}
                    onChange={(value) => {
                      updateZ({ endpoint_type: value as 'managed' | 'unmanaged', device_id: null, interface_id: null, if_index: null, vrf_name: null });
                      void refreshDeviceInterfaces('Z', '');
                    }}
                    options={[
                      { value: 'managed', label: zh ? '本系统已纳管设备' : 'Managed device' },
                      { value: 'unmanaged', label: zh ? '外部/未纳管对端' : 'External or unmanaged' },
                    ]}
                    language={language}
                  />
                </div>
              </div>
              {form.zEndpoint.endpoint_type === 'managed' ? (
                <div className="space-y-3">
                  <SelectField
                    label={zh ? '对端站点 *' : 'Remote site *'}
                    value={form.zEndpoint.site_id}
                    onChange={(value) => changeEndpointSite('Z', value)}
                    options={options.sites.map((site) => ({ value: site.id, label: site.site_name }))}
                    language={language}
                  />
                  <TextField
                    label={zh ? '搜索对端设备' : 'Search remote devices'}
                    value={deviceSearch.Z}
                    onChange={(value) => searchDevices('Z', value)}
                    disabled={!form.zEndpoint.site_id}
                    placeholder={zh ? '按设备名称或 IP 搜索' : 'Search by hostname or IP'}
                  />
                  <SelectField
                    label={zh ? '对端设备 *' : 'Remote device *'}
                    value={form.zEndpoint.device_id || ''}
                    onChange={(value) => changeEndpointDevice('Z', value)}
                    options={zDeviceChoices.map((device) => ({
                      value: device.id,
                      label: `${device.hostname || device.ip_address || device.id}${device.recommended ? (zh ? ' · 推荐' : ' · Recommended') : ''}${device.has_monitorable_interfaces === false ? (zh ? ' · 暂无可验证接口' : ' · No verified interfaces') : ''}`,
                    }))}
                    language={language}
                    disabled={!form.zEndpoint.site_id || deviceQueryStatus.Z.loading}
                    helperText={deviceQueryStatus.Z.error || (zh ? '对端设备也按站点授权筛选；角色只影响推荐顺序。' : 'Remote candidates use the same site authorization. Roles only affect recommendation order.')}
                    helperTone={deviceQueryStatus.Z.error ? 'warning' : 'neutral'}
                    helperRole={deviceQueryStatus.Z.error ? 'alert' : undefined}
                  />
                  {deviceQueryStatus.Z.hasMore && <button type="button" className="text-left text-xs font-semibold text-[var(--ui-accent)] disabled:opacity-50" disabled={deviceQueryStatus.Z.loading} onClick={() => loadNextDevices('Z')}>{zh ? '加载更多设备' : 'Load more devices'}</button>}
                  <div className="flex flex-wrap items-center gap-2">
                    <TextField
                      className="min-w-0 flex-1"
                      label={zh ? '搜索对端接口' : 'Search remote interfaces'}
                      value={interfaceSearch.Z}
                      onChange={(value) => searchInterfaces('Z', value)}
                      disabled={!form.zEndpoint.device_id || interfaceQueryStatus.Z.loading}
                      placeholder={zh ? '输入接口名或描述筛选' : 'Filter by interface or description'}
                    />
                    {form.zEndpoint.device_id && <button type="button" className="mt-5 rounded-lg border border-[var(--ui-border)] px-3 py-2 text-xs font-semibold text-[var(--ui-fg)] disabled:opacity-50" disabled={interfaceRefreshing.Z} onClick={() => void refreshDeviceInterfaces('Z', String(form.zEndpoint.device_id || ''))}>{interfaceRefreshing.Z ? (zh ? '刷新中…' : 'Refreshing…') : (zh ? '刷新对端端口' : 'Refresh remote interfaces')}</button>}
                  </div>
                  <SelectField
                    label={zh ? '对端连接专线的端口 *' : 'Remote circuit port *'}
                    value={form.zEndpoint.interface_id || ''}
                    onChange={(value) => {
                      const selected = zInterfaces.find((entry) => entry.id === value);
                      updateZ({ interface_id: value, if_index: selected?.if_index ?? null, vrf_name: selected?.vrf_name ?? null });
                    }}
                    options={zInterfaceChoices.map((entry) => ({ value: entry.id, label: `${entry.interface_name}${hasValidIfIndex(entry.if_index) ? '' : (zh ? ' · ifIndex 不可用' : ' · ifIndex unavailable')}` }))}
                    language={language}
                    disabled={interfaceRefreshing.Z || interfaceQueryStatus.Z.loading || !form.zEndpoint.device_id}
                    helperText={zInterfaceHelp}
                    helperTone={interfaceRefreshErrors.Z || interfaceQueryStatus.Z.error || deviceQueryStatus.Z.error || (Boolean(form.zEndpoint.device_id) && zInterfaces.length === 0) ? 'warning' : 'neutral'}
                    helperRole={interfaceRefreshErrors.Z || interfaceQueryStatus.Z.error || deviceQueryStatus.Z.error ? 'alert' : Boolean(form.zEndpoint.device_id) && zInterfaces.length === 0 ? 'status' : undefined}
                  />
                  {interfaceQueryStatus.Z.hasMore && <button type="button" className="text-left text-xs font-semibold text-[var(--ui-accent)] disabled:opacity-50" disabled={interfaceQueryStatus.Z.loading} onClick={() => loadNextInterfaces('Z')}>{zh ? '加载更多接口' : 'Load more interfaces'}</button>}
                </div>
              ) : (
                <div className="space-y-3">
                  <SelectField
                    label={zh ? '对端站点（可选）' : 'Remote site (optional)'}
                    value={form.zEndpoint.site_id}
                    onChange={(value) => updateZ({ site_id: value })}
                    options={options.sites.map((site) => ({ value: site.id, label: site.site_name }))}
                    language={language}
                    helperText={zh ? '知道对端所在站点时选择；例如分支机构或运营商机房。' : 'Choose the site if known.'}
                  />
                  <TextField
                    label={zh ? '对端名称 *' : 'Remote endpoint name *'}
                    value={form.zEndpoint.endpoint_name || ''}
                    onChange={(value) => updateZ({ endpoint_name: value })}
                    placeholder={zh ? '例如：上海分公司路由器 / 运营商交接点' : 'e.g. Shanghai branch router / carrier handoff'}
                    helperText={zh ? '仅保存对端标识，不会从该对端采集流量。' : 'Identifies the remote end; traffic is not collected from it.'}
                  />
                </div>
              )}
            </div>
          </div>
        </section>

        <details className="mt-4 rounded-xl border border-[var(--ui-border)] p-4">
          <summary className="cursor-pointer text-sm font-bold text-[var(--heading-text)]">{zh ? '监控设置（可选）' : 'Monitoring settings (optional)'}</summary>
          <p className="mt-2 text-[11px] leading-5 text-[var(--muted-text)]">
            {zh ? '默认以本端设备端口采集流量；共享端口只能显示端口合计流量，不能拆分出专线流量。方向或承载范围通常保持默认，只有确认配置不同时再修改。' : 'Traffic is collected from the local device port. A shared port reports aggregate traffic only. Change direction or measurement scope only when you have verified the setup.'}
          </p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <label className="flex items-start gap-2 rounded-lg bg-[var(--ui-surface-muted)] p-3 text-xs font-semibold text-[var(--heading-text)]">
              <input className="mt-0.5" type="checkbox" checked={form.enabled} onChange={(event) => update('enabled', event.target.checked)} />
              <span>{zh ? '启用专线监控' : 'Enable circuit monitoring'}<span className="mt-1 block text-[10px] font-normal leading-4 text-[var(--muted-text)]">{zh ? '关闭后保留线路资料，但暂停该线路的流量采集和状态计算。' : 'When disabled, circuit details remain but traffic collection and health evaluation stop.'}</span></span>
            </label>
            <div className="rounded-lg bg-[var(--ui-surface-muted)] p-3">
              <label className="flex items-center gap-2 text-xs font-semibold text-[var(--heading-text)]">
                <input type="checkbox" checked={form.customCollectionInterval} onChange={(event) => update('customCollectionInterval', event.target.checked)} />
                {zh ? '自定义采集间隔' : 'Customize collection interval'}
              </label>
              {!form.customCollectionInterval && <p className="mt-1 text-[10px] text-[var(--muted-text)]">{zh ? '当前采用默认值：60 秒。' : 'Using the default interval: 60 seconds.'}</p>}
              {form.customCollectionInterval && <TextField className="mt-3" label={zh ? '采集间隔（秒，30 至 3,600 秒）' : 'Collection interval (30 to 3,600 seconds)'} type="number" min={30} max={3600} step={1} value={form.collection_interval_sec} onChange={(value) => update('collection_interval_sec', value)} />}
            </div>
            <div className="rounded-lg border border-[var(--ui-border)] p-3 text-[10px] leading-4 text-[var(--muted-text)] sm:col-span-2">
              <p>{zh ? `当前线路时区：${form.timezone || 'Asia/Shanghai'}。新线路默认继承本端站点时区。` : `Circuit timezone: ${form.timezone || 'Asia/Shanghai'}. New circuits inherit the local site's timezone by default.`}</p>
              <label className="mt-2 flex items-center gap-2 text-xs font-semibold text-[var(--heading-text)]">
                <input
                  type="checkbox"
                  checked={form.customTimezone}
                  onChange={(event) => {
                    const checked = event.target.checked;
                    const localSite = options.sites.find((site) => site.id === form.site_id);
                    setForm((current) => ({
                      ...current,
                      customTimezone: checked,
                      ...(checked ? {} : { timezone: localSite?.timezone || 'Asia/Shanghai' }),
                    }));
                  }}
                />
                {zh ? '为这条线路单独设置时区' : 'Set a timezone override for this circuit'}
              </label>
              {form.customTimezone && (
                <TextField
                  className="mt-2"
                  label={zh ? '线路时区' : 'Circuit timezone'}
                  value={form.timezone}
                  onChange={(value) => update('timezone', value)}
                  placeholder="Asia/Shanghai"
                  helperText={zh ? '填写时区名称，例如 Asia/Shanghai、Asia/Tokyo。' : 'Use a timezone name such as Asia/Shanghai or Asia/Tokyo.'}
                />
              )}
            </div>
          </div>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <CounterDirectionField side="A" value={form.direction_mode} onChange={(value) => update('direction_mode', value)} language={language} />
            <MeasurementScopeField side="A" value={form.aMeasurementScope} onChange={(value) => update('aMeasurementScope', value)} language={language} />
            {form.zEndpoint.endpoint_type === 'managed' && (
              <>
                <CounterDirectionField side="Z" value={form.zEndpoint.counter_orientation} onChange={(value) => updateZ({ counter_orientation: value })} language={language} />
                <MeasurementScopeField side="Z" value={form.zEndpoint.measurement_scope} onChange={(value) => updateZ({ measurement_scope: value })} language={language} />
              </>
            )}
          </div>
        </details>

        <details className="mt-3 rounded-xl border border-[var(--ui-border)] p-4">
          <summary className="cursor-pointer text-sm font-bold text-[var(--heading-text)]">{zh ? '高级分类与端点属性' : 'Advanced classification and endpoint attributes'}</summary>
          <p className="mt-2 text-[11px] leading-5 text-[var(--muted-text)]">{zh ? 'PE/CE 等是线路端点角色，不会自动修改 CMDB 设备主角色。只有已确认的信息才填写。' : 'PE/CE describe a circuit endpoint and never change a device’s CMDB primary role. Enter only verified information.'}</p>
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <SelectField
              label={zh ? '覆盖类型' : 'Overlay type'}
              value={form.overlay_type}
              onChange={(value) => update('overlay_type', value as FormState['overlay_type'])}
              options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' },
                { value: 'none', label: zh ? '无覆盖' : 'None' },
                { value: 'sdwan', label: 'SD-WAN' },
                { value: 'ipsec', label: 'IPsec' },
                { value: 'gre', label: 'GRE' },
                { value: 'other', label: zh ? '其他' : 'Other' },
              ]}
              language={language}
            />
            <SelectField
              label={zh ? '接入介质' : 'Access medium'}
              value={form.access_medium}
              onChange={(value) => update('access_medium', value as FormState['access_medium'])}
              options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' },
                { value: 'fiber', label: zh ? '光纤' : 'Fiber' },
                { value: 'copper', label: zh ? '铜缆' : 'Copper' },
                { value: 'cellular', label: zh ? '蜂窝网络' : 'Cellular' },
                { value: 'microwave', label: zh ? '微波' : 'Microwave' },
                { value: 'satellite', label: zh ? '卫星' : 'Satellite' },
                { value: 'other', label: zh ? '其他' : 'Other' },
              ]}
              language={language}
            />
          </div>
          <div className="mt-4 grid gap-3 lg:grid-cols-2">
            <div className="space-y-3 rounded-lg bg-[var(--ui-surface-muted)] p-3">
              <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? 'A 端属性' : 'A endpoint attributes'}</h4>
              <SelectField label={zh ? 'A 端角色' : 'A endpoint role'} value={form.aEndpointRole} onChange={(value) => update('aEndpointRole', value as FormState['aEndpointRole'])} language={language} options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' }, { value: 'ce', label: 'CE' }, { value: 'pe', label: 'PE' },
                { value: 'internet_edge', label: zh ? '互联网边缘' : 'Internet edge' }, { value: 'isp_gateway', label: zh ? '运营商网关' : 'ISP gateway' },
                { value: 'wan_edge', label: 'WAN edge' }, { value: 'dc_edge', label: zh ? '数据中心边缘' : 'Data center edge' },
                { value: 'cloud_gateway', label: zh ? '云网关' : 'Cloud gateway' }, { value: 'handoff', label: zh ? '交接点' : 'Handoff' },
              ]} />
              <SelectField label={zh ? 'A 端责任域' : 'A management domain'} value={form.aManagementDomain} onChange={(value) => update('aManagementDomain', value as FormState['aManagementDomain'])} language={language} options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' }, { value: 'enterprise', label: zh ? '企业' : 'Enterprise' },
                { value: 'provider', label: zh ? '服务提供商' : 'Provider' }, { value: 'partner', label: zh ? '合作方' : 'Partner' },
              ]} />
              <div className="grid gap-2 sm:grid-cols-2">
                <TextField label={zh ? 'A 端 VRF' : 'A endpoint VRF'} value={form.aVrfName} onChange={(value) => update('aVrfName', value)} />
                <TextField label={zh ? 'A 端对端 IP' : 'A peer IP'} value={form.aPeerIp} onChange={(value) => update('aPeerIp', value)} placeholder="192.0.2.1" />
                <TextField label={zh ? 'A 端 VLAN（1–4094）' : 'A VLAN (1–4094)'} type="number" min={1} max={4094} step={1} value={form.aVlanId} onChange={(value) => update('aVlanId', value)} />
              </div>
            </div>
            <div className="space-y-3 rounded-lg bg-[var(--ui-surface-muted)] p-3">
              <h4 className="text-xs font-bold text-[var(--heading-text)]">{zh ? 'Z 端属性' : 'Z endpoint attributes'}</h4>
              <SelectField label={zh ? 'Z 端角色' : 'Z endpoint role'} value={form.zEndpoint.endpoint_role || 'unknown'} onChange={(value) => updateZ({ endpoint_role: value as WanCircuitEndpoint['endpoint_role'] })} language={language} options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' }, { value: 'ce', label: 'CE' }, { value: 'pe', label: 'PE' },
                { value: 'internet_edge', label: zh ? '互联网边缘' : 'Internet edge' }, { value: 'isp_gateway', label: zh ? '运营商网关' : 'ISP gateway' },
                { value: 'wan_edge', label: 'WAN edge' }, { value: 'dc_edge', label: zh ? '数据中心边缘' : 'Data center edge' },
                { value: 'cloud_gateway', label: zh ? '云网关' : 'Cloud gateway' }, { value: 'handoff', label: zh ? '交接点' : 'Handoff' },
              ]} />
              <SelectField label={zh ? 'Z 端责任域' : 'Z management domain'} value={form.zEndpoint.management_domain || 'unknown'} onChange={(value) => updateZ({ management_domain: value as WanCircuitEndpoint['management_domain'] })} language={language} options={[
                { value: 'unknown', label: zh ? '未确认' : 'Unknown' }, { value: 'enterprise', label: zh ? '企业' : 'Enterprise' },
                { value: 'provider', label: zh ? '服务提供商' : 'Provider' }, { value: 'partner', label: zh ? '合作方' : 'Partner' },
              ]} />
              <div className="grid gap-2 sm:grid-cols-2">
                <TextField label={zh ? 'Z 端 VRF' : 'Z endpoint VRF'} value={String(form.zEndpoint.vrf_name || '')} onChange={(value) => updateZ({ vrf_name: value })} />
                <TextField label={zh ? 'Z 端对端 IP' : 'Z peer IP'} value={String(form.zEndpoint.peer_ip || '')} onChange={(value) => updateZ({ peer_ip: value })} placeholder="192.0.2.2" />
                <TextField label={zh ? 'Z 端 VLAN（1–4094）' : 'Z VLAN (1–4094)'} type="number" min={1} max={4094} step={1} value={form.zEndpoint.vlan_id == null ? '' : String(form.zEndpoint.vlan_id)} onChange={(value) => updateZ({ vlan_id: value === '' ? null : Number(value) })} />
              </div>
            </div>
          </div>
        </details>

        <details className="mt-3 rounded-xl border border-[var(--ui-border)] p-4">
          <summary className="cursor-pointer text-sm font-bold text-[var(--heading-text)]">{zh ? '其他信息（可选）' : 'Additional information (optional)'}</summary>
          <div className="mt-3 space-y-3">
            <TextField label={zh ? '备注' : 'Notes'} value={form.notes} onChange={(value) => update('notes', value)} multiline rows={2} />
          </div>
        </details>
        {validationError && <div className="mt-3 rounded-lg bg-rose-50 px-3 py-2 text-xs text-rose-700" role="alert">{validationError}</div>}
        <div className="mt-5 flex justify-end gap-2">
          <ActionButton className={secondaryActionBtnClass} onClick={onClose}>{zh ? '取消' : 'Cancel'}</ActionButton>
          <ActionButton icon={Save} className={primaryActionBtnClass} type="submit" disabled={saving}>{saving ? (zh ? '保存中…' : 'Saving…') : (zh ? '保存线路' : 'Save circuit')}</ActionButton>
        </div>
      </form>
    </div>
  );
};

const CounterDirectionField: React.FC<{
  side: 'A' | 'Z';
  value: 'normal' | 'reversed';
  onChange: (value: 'normal' | 'reversed') => void;
  language: 'zh' | 'en';
}> = ({ side, value, onChange, language }) => {
  const zh = language === 'zh';
  const endpointName = side === 'A' ? (zh ? '本端（A 端）' : 'Local endpoint (A)') : (zh ? '对端（Z 端）' : 'Remote endpoint (Z)');
  return (
    <SelectField
      label={zh ? `${endpointName}端口计数方向` : `${endpointName} port counter direction`}
      value={value}
      onChange={(nextValue) => onChange(nextValue as 'normal' | 'reversed')}
      options={[
        { value: 'normal', label: zh ? '按设备上报方向统计（默认）' : 'Use the direction reported by the device (default)' },
        { value: 'reversed', label: zh ? '设备上报方向相反时反转统计' : 'Reverse counters when the device reports the opposite direction' },
      ]}
      language={language}
      helperText={zh ? '这是采集校正项，一般保持默认；只有监控结果的两个方向确实颠倒时才反转。' : 'This is a collection correction. Keep the default unless observed traffic directions are reversed.'}
    />
  );
};

const MeasurementScopeField: React.FC<{
  side: 'A' | 'Z';
  value: 'dedicated' | 'shared_interface';
  onChange: (value: 'dedicated' | 'shared_interface') => void;
  language: 'zh' | 'en';
}> = ({ side, value, onChange, language }) => {
  const zh = language === 'zh';
  const endpointName = side === 'A' ? (zh ? '本端（A 端）' : 'Local endpoint (A)') : (zh ? '对端（Z 端）' : 'Remote endpoint (Z)');
  return (
    <SelectField
      label={zh ? `${endpointName}接口是否只承载本专线？` : `Does the ${endpointName.toLowerCase()} interface carry only this circuit?`}
      value={value}
      onChange={(nextValue) => onChange(nextValue as 'dedicated' | 'shared_interface')}
      options={[
        { value: 'dedicated', label: zh ? '是，只承载本专线（可计算线路利用率）' : 'Yes, this circuit only (utilisation available)' },
        { value: 'shared_interface', label: zh ? '否，还承载其他业务（只显示端口总流量）' : 'No, other traffic shares it (port total only)' },
      ]}
      language={language}
      helperText={value === 'shared_interface'
        ? (zh ? '设备只能提供整个端口的合计流量，无法拆分出本专线流量；本专线利用率和容量告警将停用。' : 'The device reports total port traffic and cannot isolate this circuit; circuit utilisation and capacity alerts are disabled.')
        : (zh ? '仅当这个端口没有承载其他线路或业务时，才能准确计算本专线利用率。' : 'Utilisation is accurate only when this port carries no other circuits or services.')}
    />
  );
};
