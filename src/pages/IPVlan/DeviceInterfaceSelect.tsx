import React, { useEffect, useMemo, useRef, useState } from 'react';
import { LoaderCircle, RefreshCw } from 'lucide-react';

export interface DeviceInterfaceOption {
  id: string;
  interface_name: string;
  admin_status?: string;
  oper_status?: string;
  speed?: number | null;
  description?: string;
  interface_type?: string;
  is_virtual?: boolean;
  bound_ips?: string[];
}

interface DeviceInterfaceSelectProps {
  deviceId: string;
  interfaceId: string;
  interfaceName: string;
  onChange: (next: { interface_id: string; interface_name: string }) => void;
  zh: boolean;
  authHeaders: () => Record<string, string>;
}

const formatSpeed = (speed?: number | null): string => {
  const num = Number(speed || 0);
  if (!Number.isFinite(num) || num <= 0) return '';
  if (num >= 1_000_000_000) return `${Math.round(num / 1_000_000_000)}G`;
  if (num >= 1_000_000) return `${Math.round(num / 1_000_000)}M`;
  if (num >= 1000) return `${Math.round(num / 1000)}G`;
  return `${num}M`;
};

export const DeviceInterfaceSelect: React.FC<DeviceInterfaceSelectProps> = ({
  deviceId,
  interfaceId,
  interfaceName,
  onChange,
  zh,
  authHeaders,
}) => {
  const [open, setOpen] = useState(false);
  const [includeVirtual, setIncludeVirtual] = useState(false);
  const [options, setOptions] = useState<DeviceInterfaceOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [totalInterfaces, setTotalInterfaces] = useState(0);
  const wrapRef = useRef<HTMLDivElement>(null);
  const cacheRef = useRef<Map<string, { items: DeviceInterfaceOption[]; total: number; at: number }>>(new Map());
  const reqRef = useRef<AbortController | null>(null);

  useEffect(() => {
    const onDoc = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, []);

  useEffect(() => {
    const cleanId = deviceId.trim();
    if (!cleanId) {
      setOptions([]);
      setTotalInterfaces(0);
      setError('');
      setLoading(false);
      return;
    }
    const cacheKey = `${cleanId}|${includeVirtual ? '1' : '0'}`;
    const cached = cacheRef.current.get(cacheKey);
    if (cached && Date.now() - cached.at < 60_000) {
      setOptions(cached.items);
      setTotalInterfaces(cached.total);
      setError('');
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    reqRef.current?.abort();
    reqRef.current = controller;
    setLoading(true);
    setError('');
    const qs = includeVirtual ? '?include_virtual=true' : '';
    fetch(`/api/ipam/devices/${encodeURIComponent(cleanId)}/interfaces${qs}`, {
      headers: authHeaders(),
      signal: controller.signal,
    })
      .then(async (res) => {
        if (controller.signal.aborted || reqRef.current !== controller) return;
        if (!res.ok) {
          setOptions([]);
          setTotalInterfaces(0);
          setError(res.status === 403
            ? (zh ? '无权读取该设备接口列表，可手动输入' : 'No permission to list interfaces; manual entry allowed')
            : (zh ? '接口列表加载失败，可手动输入' : 'Failed to load interfaces; manual entry allowed'));
          return;
        }
        const data = await res.json();
        if (controller.signal.aborted || reqRef.current !== controller) return;
        const items = Array.isArray(data?.items) ? (data.items as DeviceInterfaceOption[]) : [];
        const total = Number(data?.total_interfaces ?? items.length);
        cacheRef.current.set(cacheKey, { items, total, at: Date.now() });
        setOptions(items);
        setTotalInterfaces(total);
      })
      .catch(() => {
        if (!controller.signal.aborted && reqRef.current === controller) {
          setOptions([]);
          setError(zh ? '接口列表加载失败，可手动输入' : 'Failed to load interfaces; manual entry allowed');
        }
      })
      .finally(() => {
        if (!controller.signal.aborted && reqRef.current === controller) {
          reqRef.current = null;
          setLoading(false);
        }
      });
    return () => {
      controller.abort();
      if (reqRef.current === controller) reqRef.current = null;
    };
  }, [deviceId, includeVirtual, authHeaders, zh]);

  const filtered = useMemo(() => {
    const q = interfaceName.trim().toLowerCase();
    if (!q) return options;
    return options.filter(
      (opt) =>
        opt.interface_name.toLowerCase().includes(q)
        || String(opt.description || '').toLowerCase().includes(q),
    );
  }, [options, interfaceName]);

  const handleForceRefresh = () => {
    const cleanId = deviceId.trim();
    if (!cleanId) return;
    cacheRef.current.delete(`${cleanId}|${includeVirtual ? '1' : '0'}`);
    setOpen(true);
    setLoading(true);
    const qs = includeVirtual ? '?include_virtual=true' : '';
    fetch(`/api/ipam/devices/${encodeURIComponent(cleanId)}/interfaces${qs}`, {
      headers: authHeaders(),
    })
      .then(async (res) => {
        if (!res.ok) return;
        const data = await res.json();
        const items = Array.isArray(data?.items) ? (data.items as DeviceInterfaceOption[]) : [];
        const total = Number(data?.total_interfaces ?? items.length);
        cacheRef.current.set(`${cleanId}|${includeVirtual ? '1' : '0'}`, { items, total, at: Date.now() });
        setOptions(items);
        setTotalInterfaces(total);
        setError('');
      })
      .finally(() => setLoading(false));
  };

  return (
    <div ref={wrapRef} className="relative">
      <div className="relative">
        <input
          type="text"
          role="combobox"
          aria-expanded={open && Boolean(deviceId)}
          aria-label={zh ? '登记接口（可搜索选择或手输）' : 'Interface (select or type)'}
          value={interfaceName}
          onFocus={() => { if (deviceId) setOpen(true); }}
          onChange={(e) => {
            onChange({ interface_id: '', interface_name: e.target.value });
            if (deviceId) setOpen(true);
          }}
          placeholder={
            deviceId
              ? (zh ? '选择或输入物理接口号...' : 'Select or type interface...')
              : 'e.g. Vlan100, GigabitEthernet0/1'
          }
          className="w-full rounded-xl border border-gray-200 bg-gray-50/50 px-4 py-2.5 pr-8 text-xs font-medium outline-none focus:border-cyan-400 focus:bg-white"
        />
        {loading && (
          <LoaderCircle size={13} className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 animate-spin text-cyan-500" />
        )}
      </div>
      {deviceId && (
        <div className="mt-1 flex items-center justify-between gap-2 text-[10px] text-gray-400">
          <label className="inline-flex cursor-pointer items-center gap-1 select-none hover:text-gray-600">
            <input
              type="checkbox"
              checked={includeVirtual}
              onChange={(e) => setIncludeVirtual(e.target.checked)}
              className="h-3 w-3 rounded accent-cyan-500"
            />
            {zh ? '显示虚拟/逻辑口' : 'Show virtual/logical'}
          </label>
          <span className="inline-flex items-center gap-1">
            {interfaceId ? (zh ? '已关联端口' : 'Linked') : totalInterfaces > 0 ? `${options.length}${zh ? ' 个可选' : ' avail.'}` : ''}
            <button
              type="button"
              onClick={handleForceRefresh}
              title={zh ? '刷新接口列表' : 'Refresh interfaces'}
              className="rounded p-0.5 hover:bg-gray-100 hover:text-cyan-600"
            >
              <RefreshCw size={10} />
            </button>
          </span>
        </div>
      )}
      {error && <p className="mt-1 text-[10px] text-amber-600">{error}</p>}
      {open && deviceId && (
        <div className="absolute z-50 mt-1 max-h-60 w-full min-w-[260px] overflow-auto rounded-xl border border-gray-200 bg-white py-1 shadow-xl">
          {loading && options.length === 0 ? (
            <div className="px-4 py-4 text-center text-xs text-gray-400">
              {zh ? '正在加载接口…' : 'Loading interfaces…'}
            </div>
          ) : filtered.length === 0 ? (
            <div className="px-4 py-4 text-center text-xs text-gray-400">
              {totalInterfaces === 0
                ? (zh ? '该设备暂无已采集接口，可直接手动输入接口名' : 'No collected interfaces; type manually')
                : (zh ? '没有匹配接口，可直接使用当前输入值' : 'No matching interface; manual input kept')}
            </div>
          ) : (
            filtered.map((opt) => {
              const isUp = String(opt.oper_status || '').toLowerCase() === 'up';
              const spd = formatSpeed(opt.speed);
              const bound = opt.bound_ips || [];
              const selected = (interfaceId && interfaceId === opt.id) || opt.interface_name === interfaceName;
              return (
                <button
                  key={opt.id || opt.interface_name}
                  type="button"
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => {
                    onChange({ interface_id: opt.id, interface_name: opt.interface_name });
                    setOpen(false);
                  }}
                  className={`flex w-full flex-col gap-0.5 px-3 py-2 text-left text-xs hover:bg-cyan-50 ${selected ? 'bg-cyan-50/70 font-semibold text-cyan-800' : 'text-gray-700'}`}
                >
                  <div className="flex items-center gap-1.5">
                    <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isUp ? 'bg-emerald-500' : 'bg-gray-300'}`} />
                    <span className="font-mono font-semibold">{opt.interface_name}</span>
                    {spd && <span className="rounded bg-slate-100 px-1 text-[9px] text-slate-500">{spd}</span>}
                    {opt.is_virtual && <span className="rounded bg-indigo-50 px-1 text-[9px] text-indigo-600">{zh ? '逻辑' : 'virt'}</span>}
                    {bound.length > 0 && (
                      <span className="ml-auto rounded bg-amber-50 px-1.5 py-0.5 text-[9px] font-medium text-amber-700" title={bound.join(', ')}>
                        {zh ? `已登记 ${bound[0]}${bound.length > 1 ? ` +${bound.length - 1}` : ''}` : `Used: ${bound[0]}`}
                      </span>
                    )}
                  </div>
                  {opt.description && (
                    <span className="truncate pl-3 text-[10px] text-gray-400">{opt.description}</span>
                  )}
                </button>
              );
            })
          )}
        </div>
      )}
    </div>
  );
};
