import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ChevronDown, Loader2, Search, X } from 'lucide-react';
import { ODF_STYLES } from './odfUtils';

export interface DeviceOption { id: string; hostname: string; ip_address: string; vendor?: string; model?: string; rack_name?: string;}

export interface InterfaceOption { interface_name: string; oper_status?: string; speed?: string; description?: string;}

function mergeDeviceLists(primary: DeviceOption[], secondary: DeviceOption[]): DeviceOption[] {
  const map = new Map<string, DeviceOption>();
  for (const item of primary) if (item?.id) map.set(item.id, item);
  for (const item of secondary) if (item?.id && !map.has(item.id)) map.set(item.id, item);
  return Array.from(map.values());
}

function matchesDeviceQuery(device: DeviceOption, q: string): boolean {
  if (!q) return true;
  return [device.hostname, device.ip_address, device.vendor, device.model, device.rack_name] .filter(Boolean).join(' ').toLowerCase().includes(q);
}

function usePickerNavigation<T>(
  open: boolean,
  setOpen: (value: boolean) => void,
  items: T[],
  onPick: (value: T) => void,
  kind: 'device' | 'interface',
) {
  const containerRef = useRef<HTMLDivElement>(null);
  const [activeIndex, setActiveIndex] = useState(0);
  useEffect(() => {
    const onMouseDown = (e: MouseEvent) => { if (containerRef.current && !containerRef.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener('mousedown', onMouseDown);
    return () => document.removeEventListener('mousedown', onMouseDown);
  }, [setOpen]);
  useEffect(() => { setActiveIndex(0); }, [items.length, open]);
  const handleKeyDown = (e: React.KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Escape') { setOpen(false); return; }
    if (!open) {
      const canOpen = kind === 'device' ? e.key === 'ArrowDown' || e.key === 'Enter' : e.key === 'ArrowDown' && items.length > 0;
      if (canOpen) setOpen(true);
      return;
    }
    if (!items.length) return;
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      setActiveIndex(prev => (prev + (e.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      const target = items[activeIndex] || items[0];
      if (target) onPick(target);
    }
  };
  return { containerRef, activeIndex, setActiveIndex, handleKeyDown };
}

interface PickerShellProps {
  containerRef: React.RefObject<HTMLDivElement | null>;
  open: boolean;
  setOpen: React.Dispatch<React.SetStateAction<boolean>>;
  value: string;
  onValueChange: (val: string) => void;
  onKeyDown: (e: React.KeyboardEvent<HTMLInputElement>) => void;
  placeholder: string;
  ariaLabel: string;
  inputClassName?: string;
  leadingIcon?: React.ReactNode;
  loading?: boolean;
  showClear?: boolean;
  onClear?: (e: React.MouseEvent) => void;
  clearTitle?: string;
  showToggle?: boolean;
  toggleAriaLabel: string;
  dropdownMaxHeight: string;
  showDropdown: boolean;
  children: React.ReactNode;
}

const PickerShell: React.FC<PickerShellProps> = ({
  containerRef, open, setOpen, value, onValueChange, onKeyDown,
  placeholder, ariaLabel, inputClassName = '', leadingIcon,
  loading, showClear, onClear, clearTitle, showToggle = true, toggleAriaLabel,
  dropdownMaxHeight, showDropdown, children,
}) => (
  <div ref={containerRef} className="relative">
    <div className="flex items-center gap-1.5 rounded-lg border px-2 py-1.5" style={{ background: 'var(--input-bg)', borderColor: open ? '#06b6d4' : 'var(--card-border)' }} >
      {leadingIcon}
      <input
        value={value}
        onFocus={() => setOpen(true)}
        onChange={e => { onValueChange(e.target.value); if (!open) setOpen(true); }}
        onKeyDown={onKeyDown}
        placeholder={placeholder}
        className={`min-w-0 flex-1 bg-transparent text-xs outline-none ${inputClassName}`}
        style={ODF_STYLES.body}
        aria-label={ariaLabel}
      />
      {loading && <Loader2 size={12} className="shrink-0 animate-spin text-cyan-500" />}
      {showClear && onClear && (
        <button type="button" onClick={onClear} className="rounded p-0.5 text-slate-400 hover:bg-slate-500/15 hover:text-slate-700 dark:hover:text-slate-200" title={clearTitle} aria-label={clearTitle} > <X size={12} /> </button>
      )}
      {showToggle && (
        <button type="button" onClick={() => setOpen(o => !o)} className="rounded p-0.5 text-slate-400 hover:text-slate-700 dark:hover:text-slate-200" aria-label={toggleAriaLabel} >
          <ChevronDown size={12} className={open ? 'rotate-180 transition-transform' : 'transition-transform'} />
        </button>
      )}
    </div>
    {showDropdown && (
      <div
        className={`absolute left-0 right-0 z-40 mt-1 ${dropdownMaxHeight} overflow-y-auto rounded-xl border shadow-2xl`}
        style={ODF_STYLES.card}
      >
        {children}
      </div>
    )}
  </div>
);

interface SearchableDevicePickerProps {
  valueId: string;
  valueName: string;
  initialDevices: DeviceOption[];
  onSearchRemote?: (q: string) => Promise<DeviceOption[]>;
  onSelect: (device: DeviceOption | null) => void;
  placeholder?: string;
  zh: boolean;
}

export const SearchableDevicePicker: React.FC<SearchableDevicePickerProps> = ({valueId, valueName, initialDevices, onSearchRemote, onSelect, placeholder, zh,}) => {
  const selectedDevice = useMemo( () => (valueId ? initialDevices.find(d => d.id === valueId) || null : null), [valueId, initialDevices], );
  const formattedSelected = selectedDevice
    ? `${selectedDevice.hostname} (${selectedDevice.ip_address})`
    : valueId && valueName ? valueName : '';
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState(formattedSelected);
  const [remoteItems, setRemoteItems] = useState<DeviceOption[]>([]);
  const [loadingRemote, setLoadingRemote] = useState(false);
  useEffect(() => { if (!open) setQuery(formattedSelected); }, [formattedSelected, open]);
  useEffect(() => {
    if (!open || !onSearchRemote) return;
    const trimmed = query.trim();
    if (!trimmed || trimmed === formattedSelected) {
      setRemoteItems([]);
      setLoadingRemote(false);
      return;
    }
    let cancelled = false;
    setLoadingRemote(true);
    const timer = window.setTimeout(async () => {
      try {
        const res = await onSearchRemote(trimmed);
        if (!cancelled) setRemoteItems(Array.isArray(res) ? res : []);
      } catch {
        if (!cancelled) setRemoteItems([]);
      } finally {
        if (!cancelled) setLoadingRemote(false);
      }
    }, 220);
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [open, query, formattedSelected, onSearchRemote]);
  const effectiveFilter = useMemo(() => {
    const trimmed = query.trim().toLowerCase();
    return formattedSelected && trimmed === formattedSelected.toLowerCase() ? '' : trimmed;
  }, [query, formattedSelected]);
  const options = useMemo(() => {
    const localFiltered = initialDevices.filter(d => matchesDeviceQuery(d, effectiveFilter));
    return mergeDeviceLists(remoteItems, localFiltered).slice(0, 50);
  }, [remoteItems, initialDevices, effectiveFilter]);
  const pickOption = (dev: DeviceOption) => {
    onSelect(dev);
    setQuery(dev.ip_address ? `${dev.hostname} (${dev.ip_address})` : dev.hostname);
    setOpen(false);
  };
  const { containerRef, activeIndex, setActiveIndex, handleKeyDown } = usePickerNavigation(open, setOpen, options, pickOption, 'device');
  return (
    <PickerShell
      containerRef={containerRef}
      open={open}
      setOpen={setOpen}
      value={query}
      onValueChange={setQuery}
      onKeyDown={handleKeyDown}
      placeholder={placeholder || (zh ? '搜索设备名 / IP / 型号 / 机柜…' : 'Search device, IP, model, rack…')}
      ariaLabel={zh ? '搜索 CMDB 网络设备' : 'Search CMDB device'}
      leadingIcon={<Search size={12} className="shrink-0 text-slate-400" />}
      loading={loadingRemote}
      showClear={Boolean(valueId || query)}
      onClear={e => { e.stopPropagation(); setQuery(''); setRemoteItems([]); onSelect(null); setOpen(true); }}
      clearTitle={zh ? '清除已选设备' : 'Clear selected device'}
      toggleAriaLabel={zh ? '展开/收起设备列表' : 'Toggle device list'}
      dropdownMaxHeight="max-h-56"
      showDropdown={open}
    >
      {options.length === 0 ? (
        <div className="px-3 py-3 text-center text-[11px]" style={ODF_STYLES.muted}>
          {loadingRemote
            ? (zh ? '正在检索 CMDB 设备…' : 'Searching CMDB devices…')
            : (zh ? '未找到匹配的 CMDB 设备，可在下方手填' : 'No matching CMDB device')}
        </div>
      ) : (
        options.map((dev, idx) => {
          const isSelected = dev.id === valueId;
          return (
            <button
              key={dev.id}
              type="button"
              onMouseEnter={() => setActiveIndex(idx)}
              onMouseDown={e => { e.preventDefault(); pickOption(dev); }}
              className={`flex w-full flex-col gap-0.5 border-b px-2.5 py-1.5 text-left last:border-b-0 ${
                isSelected ? 'bg-cyan-500/15 text-cyan-400' : idx === activeIndex ? 'bg-slate-500/10' : 'hover:bg-slate-500/10'
              }`}
              style={ODF_STYLES.border}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="truncate text-xs font-semibold" style={{ color: isSelected ? undefined : 'var(--heading-text)' }}> {dev.hostname} </span>
                {dev.rack_name && (
                  <span className="shrink-0 rounded border border-cyan-500/35 bg-cyan-500/10 px-1.5 py-0.5 font-mono text-[9px] text-cyan-500"> {dev.rack_name} </span>
                )}
              </div>
              <div className="truncate font-mono text-[10px]" style={ODF_STYLES.muted}>
                {dev.ip_address}{(dev.vendor || dev.model) ? ` · ${[dev.vendor, dev.model].filter(Boolean).join(' ')}` : ''}
              </div>
            </button>
          );
        })
      )}
    </PickerShell>
  );
};

interface SearchableInterfacePickerProps { value: string; options: InterfaceOption[]; loading?: boolean; onChange: (value: string) => void; placeholder?: string; zh: boolean;}

export const SearchableInterfacePicker: React.FC<SearchableInterfacePickerProps> = ({value, options, loading = false, onChange, placeholder, zh,}) => {
  const [open, setOpen] = useState(false);
  const filtered = useMemo(() => {
    const q = value.trim().toLowerCase();
    return (q ? options.filter(itf => itf.interface_name.toLowerCase().includes(q) || (itf.description || '').toLowerCase().includes(q)) : options ).slice(0, 60);
  }, [options, value]);
  const pickOption = (item: InterfaceOption) => { onChange(item.interface_name); setOpen(false); };
  const { containerRef, activeIndex, setActiveIndex, handleKeyDown } = usePickerNavigation(open, setOpen, filtered, pickOption, 'interface');
  return (
    <PickerShell
      containerRef={containerRef}
      open={open}
      setOpen={setOpen}
      value={value}
      onValueChange={onChange}
      onKeyDown={handleKeyDown}
      placeholder={placeholder || (zh ? '搜索或手填物理接口（如 GE1/0/49）' : 'Search or type interface…')}
      ariaLabel={zh ? '搜索物理接口' : 'Search interface'}
      inputClassName="font-mono"
      loading={loading}
      showClear={Boolean(value)}
      onClear={() => { onChange(''); setOpen(true); }}
      clearTitle={zh ? '清空接口' : 'Clear interface'}
      showToggle={options.length > 0}
      toggleAriaLabel={zh ? '展开/收起接口列表' : 'Toggle interface list'}
      dropdownMaxHeight="max-h-48"
      showDropdown={open && options.length > 0}
    >
      {filtered.length === 0 ? (
        <div className="px-2.5 py-2 text-[11px]" style={ODF_STYLES.muted}> {zh ? '无匹配已采集端口，将按手动输入保存' : 'No matching interface; custom value will be kept'} </div>
      ) : (
        filtered.map((itf, idx) => {
          const isUp = String(itf.oper_status || '').toLowerCase() === 'up';
          return (
            <button
              key={itf.interface_name}
              type="button"
              onMouseEnter={() => setActiveIndex(idx)}
              onMouseDown={e => { e.preventDefault(); pickOption(itf); }}
              className={`flex w-full items-center justify-between gap-2 border-b px-2.5 py-1.5 text-left last:border-b-0 ${
                idx === activeIndex ? 'bg-slate-500/10' : 'hover:bg-slate-500/10'
              }`}
              style={ODF_STYLES.border}
            >
              <div className="flex min-w-0 items-center gap-1.5">
                <span className={`h-1.5 w-1.5 shrink-0 rounded-full ${isUp ? 'bg-emerald-400' : 'bg-slate-500'}`} />
                <span className="truncate font-mono text-[11px] font-medium" style={ODF_STYLES.heading}> {itf.interface_name} </span>
              </div>
              {itf.description && (
                <span className="max-w-[96px] truncate text-[10px]" style={ODF_STYLES.muted}>{itf.description}</span>
              )}
            </button>
          );
        })
      )}
    </PickerShell>
  );
};

