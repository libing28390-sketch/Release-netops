import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ImagePlus, Loader2, Network, RotateCcw, Upload, X } from 'lucide-react';
import { pickLang } from '../i18n.tsx';
import { getTopologyIconDataUrl, setTopologyDeviceIcon, setTopologyIconTypeDefault, uploadTopologyIcon, type TopologyIcon, type TopologyIconCatalog } from '../api/topologyIcons';
import { TOPOLOGY_ICON_TYPES, topologyIconTypeLabel, type TopologyIconType } from '../domain/topologyDeviceIcons';
import { CrudModal } from './ui/CrudModal';

type IconScope = 'type' | 'device';

interface TopologyIconLibraryProps {
  catalog: TopologyIconCatalog;
  device?: { id: string; hostname: string; deviceType: TopologyIconType };
  language?: string;
  builtinIconUrl: (type: TopologyIconType) => string | undefined;
  onChanged: () => Promise<void>;
  onClose: () => void;
}

const IconPreview: React.FC<{ icon?: TopologyIcon; builtinUrl?: string; alt: string; size: 'tile' | 'canvas' }> = ({ icon, builtinUrl, alt, size }) => {
  const [source, setSource] = useState<string | undefined>(builtinUrl);
  const [loadError, setLoadError] = useState(false);
  useEffect(() => {
    let active = true;
    setSource(icon ? undefined : builtinUrl);
    setLoadError(false);
    if (!icon) return () => { active = false; };
    void getTopologyIconDataUrl(icon).then((u) => { if (active) setSource(u); }).catch(() => { if (active) setLoadError(true); });
    return () => { active = false; };
  }, [builtinUrl, icon]);
  const box = size === 'canvas' ? 'h-[72px] w-[72px]' : 'h-[50px] w-[50px]';
  if (loadError || (!source && icon)) {
    return <span className={`flex shrink-0 items-center justify-center rounded-lg bg-slate-50 text-slate-400 ${box}`} aria-label={loadError ? '图标加载失败' : undefined}>{loadError ? <X size={18} /> : <Loader2 size={17} className="animate-spin" />}</span>;
  }
  if (!source) return <span className={`flex shrink-0 items-center justify-center rounded-lg bg-slate-100 text-slate-500 ${box}`}><Network size={size === 'canvas' ? 25 : 21} aria-hidden="true" /></span>;
  return <span className={`flex shrink-0 items-center justify-center rounded-lg bg-white ${box}`}><img src={source} alt={alt} className={`${size === 'canvas' ? 'h-[58px] w-[58px]' : 'h-[42px] w-[42px]'} object-contain`} /></span>;
};

const TopologyIconLibrary: React.FC<TopologyIconLibraryProps> = ({ catalog, device, language = 'zh', builtinIconUrl, onChanged, onClose }) => {
  const L = <T,>(zh: T, en: T) => pickLang(language, zh, en);
  const [deviceType, setDeviceType] = useState<TopologyIconType>(device?.deviceType || TOPOLOGY_ICON_TYPES[0]);
  const [scope, setScope] = useState<IconScope>(device ? 'device' : 'type');
  const [selectedIconId, setSelectedIconId] = useState<string | null>(null);
  const [icons, setIcons] = useState(catalog.icons);
  const uploadInputRef = useRef<HTMLInputElement>(null);
  const [uploadName, setUploadName] = useState('');
  const [uploadFile, setUploadFile] = useState<File | null>(null);
  const [uploadError, setUploadError] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState<'upload' | 'apply' | null>(null);
  const deviceOverride = device ? catalog.device_overrides[device.id] : undefined;
  const matchingOverride = deviceOverride?.device_type === deviceType ? deviceOverride : undefined;
  const currentIconId = scope === 'device' && device ? matchingOverride?.icon_id ?? null : catalog.type_defaults[deviceType] ?? null;
  const typeIcons = useMemo(() => icons.filter((i) => i.device_type === deviceType), [deviceType, icons]);
  const previewIconId = scope === 'device' && selectedIconId === null ? catalog.type_defaults[deviceType] ?? null : selectedIconId;
  const previewIcon = typeIcons.find((i) => i.id === previewIconId);
  const selectionIsCurrent = selectedIconId === currentIconId;
  const hasOverride = Boolean(matchingOverride?.icon_id);
  useEffect(() => setIcons(catalog.icons), [catalog.icons]);
  useEffect(() => { setSelectedIconId(currentIconId); setError(''); setNotice(''); }, [currentIconId, deviceType, scope]);
  const selectDeviceType = (nextType: TopologyIconType) => {
    setDeviceType(nextType); setUploadName(''); setUploadFile(null); setUploadError(''); setError(''); setNotice('');
    if (uploadInputRef.current) uploadInputRef.current.value = '';
    setSelectedIconId(scope === 'device' && device ? (deviceOverride?.device_type === nextType ? deviceOverride.icon_id : null) : catalog.type_defaults[nextType] ?? null);
  };
  const applySelection = async () => {
    if (!catalog.can_manage || busy) return;
    setBusy('apply'); setError(''); setNotice('');
    try {
      if (scope === 'device' && device) await setTopologyDeviceIcon(device.id, deviceType, selectedIconId);
      else await setTopologyIconTypeDefault(deviceType, selectedIconId);
      await onChanged();
      setNotice(L('图标设置已保存。', 'Icon setting saved.'));
    } catch (e) {
      setError(e instanceof Error ? e.message : L('保存图标设置失败。', 'Could not save the icon setting.'));
    } finally { setBusy(null); }
  };
  const restoreDefault = async () => {
    if (!device || busy || !catalog.can_manage) return;
    setBusy('apply'); setError(''); setNotice('');
    try {
      await setTopologyDeviceIcon(device.id, deviceType, null);
      setSelectedIconId(null);
      await onChanged();
      setNotice(L('当前设备已恢复跟随类型默认图标。', 'Device now follows its type default.'));
    } catch (e) {
      setError(e instanceof Error ? e.message : L('恢复类型默认图标失败。', 'Could not restore the device default.'));
    } finally { setBusy(null); }
  };
  const uploadVariant = async () => {
    if (!catalog.can_manage || !uploadFile || !uploadName.trim() || busy) { setUploadError(L('请选择 PNG 或 SVG 文件，并填写图标名称。', 'Choose a PNG or SVG file and enter a name.')); return; }
    if (!['image/png', 'image/svg+xml'].includes(uploadFile.type.toLowerCase()) || !/\.(png|svg)$/i.test(uploadFile.name)) { setUploadError(L('目前只支持 PNG 和 SVG 图片。', 'Only PNG and SVG files are supported.')); return; }
    if (uploadFile.size > 4 * 1024 * 1024) { setUploadError(L('图标文件不能超过 4 MiB。', 'The file must be 4 MiB or smaller.')); return; }
    setBusy('upload'); setUploadError(''); setError(''); setNotice('');
    try {
      const created = await uploadTopologyIcon({ deviceType, name: uploadName, file: uploadFile });
      setIcons((cur) => [...cur.filter((i) => i.id !== created.id), created]);
      setSelectedIconId(created.id); setUploadName(''); setUploadFile(null);
      if (uploadInputRef.current) uploadInputRef.current.value = '';
      await onChanged();
      setNotice(L('上传完成。请检查预览，再手动应用图标。', 'Uploaded. Review the preview and apply it when ready.'));
    } catch (e) {
      setUploadError(e instanceof Error ? e.message : L('图标上传失败。', 'The icon upload failed.'));
    } finally { setBusy(null); }
  };
  const selectedLabel = previewIcon?.name || (scope === 'device' ? L('跟随类型默认', 'Follow type default') : L('系统默认', 'System default'));
  const tileCls = (active: boolean) => `group relative flex min-h-[108px] flex-col items-center justify-center gap-2 rounded-xl border p-3 text-center transition ${active ? 'border-blue-500 bg-blue-50/70 ring-2 ring-blue-100' : 'border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50'}`;
  return (
    <CrudModal
      open
      onClose={onClose}
      title={L('选择设备图标', 'Choose a device icon')}
      description={device ? device.hostname : L('拓扑设备图标', 'Topology icon library')}
      language={language}
      size="xl"
      submitting={busy === 'apply'}
      submitDisabled={Boolean(busy) || selectionIsCurrent}
      hideSubmit={!catalog.can_manage}
      submitLabel={scope === 'device' ? L('应用到此设备', 'Apply to device') : L('设为类型默认', 'Set type default')}
      cancelLabel={L('关闭', 'Done')}
      error={error || null}
      onSubmit={applySelection}
      footerExtra={<span className="text-xs text-slate-500">{selectionIsCurrent ? L('当前选择已生效。', 'This choice is currently active.') : L('仅预览，确认后才会应用。', 'Preview only until you apply this selection.')}</span>}
    >
      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_285px]">
        <div className="space-y-5">
          <label className="block max-w-sm text-sm font-semibold text-slate-700">
            {L('设备类型', 'Device type')}
            <select value={deviceType} disabled={Boolean(device) || Boolean(busy)} onChange={(e) => selectDeviceType(e.target.value as TopologyIconType)}
              className="mt-2 block h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-800 shadow-sm outline-none transition focus:border-blue-500 focus:ring-2 focus:ring-blue-100 disabled:bg-slate-100">
              {TOPOLOGY_ICON_TYPES.map((t) => <option key={t} value={t}>{topologyIconTypeLabel(t, language)}</option>)}
            </select>
          </label>
          <div>
            <div className="mb-3 flex items-center justify-between gap-3">
              <div>
                <h3 className="text-sm font-bold text-slate-800">{L('可选图标', 'Available variants')}</h3>
                <p className="mt-0.5 text-xs text-slate-500">{L('每种设备类型分别维护多款图标。', 'Variants are independent for each device type.')}</p>
              </div>
              <span className="rounded-full bg-slate-100 px-2.5 py-1 text-xs font-semibold tabular-nums text-slate-600">{typeIcons.length + 1}</span>
            </div>
            <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
              <button type="button" aria-pressed={selectedIconId === null} disabled={Boolean(busy)} onClick={() => setSelectedIconId(null)} className={tileCls(selectedIconId === null)}>
                {selectedIconId === null && <span className="absolute right-2 top-2 grid h-5 w-5 place-items-center rounded-full bg-blue-600 text-white"><Check size={12} /></span>}
                <IconPreview icon={scope === 'device' ? typeIcons.find((i) => i.id === catalog.type_defaults[deviceType]) : undefined} builtinUrl={builtinIconUrl(deviceType)}
                  alt={scope === 'device' ? L('跟随类型默认', 'Follows the type default') : L('系统默认图标', 'System default icon')} size="tile" />
                <span className="text-xs font-semibold text-slate-700">{scope === 'device' ? L('跟随类型默认', 'Follow type default') : L('系统默认', 'System default')}</span>
                {((scope === 'type' && catalog.type_defaults[deviceType] == null) || (scope === 'device' && !hasOverride)) && <span className="text-[10px] text-slate-500">{L('当前生效', 'Currently active')}</span>}
              </button>
              {typeIcons.map((icon) => {
                const active = selectedIconId === icon.id;
                const isDef = catalog.type_defaults[deviceType] === icon.id;
                const isOvr = matchingOverride?.icon_id === icon.id;
                return (
                  <button key={icon.id} type="button" aria-pressed={active} disabled={Boolean(busy)} onClick={() => setSelectedIconId(icon.id)} className={tileCls(active)}>
                    {active && <span className="absolute right-2 top-2 grid h-5 w-5 place-items-center rounded-full bg-blue-600 text-white"><Check size={12} /></span>}
                    <IconPreview icon={icon} alt={icon.name} size="tile" />
                    <span className="max-w-full truncate text-xs font-semibold text-slate-700" title={icon.name}>{icon.name}</span>
                    {(isDef || isOvr) && <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[10px] font-semibold text-emerald-700">{isOvr ? L('单台使用', 'Device override') : L('类型默认', 'Type default')}</span>}
                  </button>
                );
              })}
            </div>
          </div>
          {catalog.can_manage ? (
            <section className="rounded-xl border border-dashed border-slate-300 bg-slate-50/70 p-4">
              <div className="flex items-center gap-2 text-sm font-bold text-slate-800"><ImagePlus size={17} className="text-blue-600" />{L('上传新图标', 'Add a variant')}</div>
              <p className="mt-1 text-xs leading-5 text-slate-500">{L('支持 PNG 或 SVG，文件不超过 4 MiB。上传只加入图标库，不会更改当前使用项。', 'PNG or SVG, up to 4 MiB. Uploading adds a variant without changing the current assignment.')}</p>
              <div className="mt-3 grid gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,1.2fr)_auto] sm:items-end">
                <label className="block text-xs font-semibold text-slate-600">{L('图标名称', 'Variant name')}
                  <input value={uploadName} onChange={(e) => setUploadName(e.target.value)} maxLength={80} placeholder={L('例如：型号 A', 'e.g. Model A')} className="mt-1.5 h-10 w-full rounded-lg border border-slate-300 bg-white px-3 text-sm font-medium text-slate-800 outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100" />
                </label>
                <label className="block text-xs font-semibold text-slate-600">{L('PNG 或 SVG 文件', 'PNG or SVG file')}
                  <input ref={uploadInputRef} type="file" accept="image/png,image/svg+xml,.png,.svg" onChange={(e) => { setUploadFile(e.target.files?.[0] || null); setUploadError(''); }}
                    className="mt-1.5 block h-10 w-full cursor-pointer rounded-lg border border-slate-300 bg-white text-xs text-slate-600 file:mr-2 file:h-full file:border-0 file:bg-slate-100 file:px-3 file:font-semibold file:text-slate-700 hover:file:bg-slate-200" />
                </label>
                <button type="button" onClick={() => void uploadVariant()} disabled={busy !== null} className="inline-flex h-10 items-center justify-center gap-2 rounded-lg bg-slate-900 px-4 text-sm font-semibold text-white transition hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-50">
                  {busy === 'upload' ? <Loader2 size={15} className="animate-spin" /> : <Upload size={15} />}{L('上传', 'Upload')}
                </button>
              </div>
              {uploadError && <p role="alert" className="mt-2 text-xs font-medium text-rose-700">{uploadError}</p>}
            </section>
          ) : (
            <p className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs leading-5 text-slate-600">{L('当前为只读浏览。可由操作员或管理员上传图标并修改使用设置。', 'You can browse available icons. Ask an operator or administrator to add variants or change assignments.')}</p>
          )}
        </div>
        <aside className="space-y-4 rounded-xl border border-slate-200 bg-slate-50/70 p-4 lg:sticky lg:top-0 lg:self-start">
          {device && (
            <fieldset>
              <legend className="text-xs font-bold uppercase tracking-[0.12em] text-slate-500">{L('应用范围', 'Apply to')}</legend>
              <div className="mt-2 grid grid-cols-2 rounded-lg bg-slate-200/75 p-1">
                {(['device', 'type'] as const).map((s) => (
                  <button key={s} type="button" aria-pressed={scope === s}
                    onClick={() => { setScope(s); setSelectedIconId(s === 'device' ? matchingOverride?.icon_id ?? null : catalog.type_defaults[deviceType] ?? null); setError(''); setNotice(''); }}
                    className={`rounded-md px-2 py-2 text-xs font-semibold transition ${scope === s ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600 hover:text-slate-900'}`}>
                    {s === 'device' ? L('仅此设备', 'This device') : L('设为类型默认', 'Device type')}
                  </button>
                ))}
              </div>
            </fieldset>
          )}
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.12em] text-slate-500">{L('画布效果预览', 'Canvas preview')}</p>
            <div className="mt-2 flex min-h-[151px] flex-col items-center justify-center rounded-xl border border-slate-200 bg-[radial-gradient(circle,#aab8ca35_.7px,transparent_.8px)] bg-[length:13px_13px] p-4">
              <IconPreview icon={previewIcon} builtinUrl={previewIcon ? undefined : builtinIconUrl(deviceType)} alt={selectedLabel} size="canvas" />
              <span className="mt-1 max-w-full truncate rounded border border-slate-200 bg-white px-2 py-1 text-[11px] font-bold text-slate-700" title={device?.hostname || topologyIconTypeLabel(deviceType, language)}>{device?.hostname || topologyIconTypeLabel(deviceType, language)}</span>
            </div>
            <p className="mt-2 truncate text-xs text-slate-600" title={selectedLabel}>{L('准备应用', 'Selected')} · {selectedLabel}</p>
            {scope === 'device' && device && <p className="mt-1 text-[11px] leading-4 text-slate-500">{hasOverride ? L('当前设备已有单独图标设置。', 'A device-specific icon is active.') : L('当前设备沿用类型默认图标。', 'This device follows the device-type default.')}</p>}
          </div>
          {catalog.can_manage && scope === 'device' && device && (
            <button type="button" disabled={busy !== null || !hasOverride} onClick={() => void restoreDefault()} className="inline-flex h-9 w-full items-center justify-center gap-2 rounded-lg border border-slate-300 bg-white px-3 text-xs font-semibold text-slate-700 transition hover:bg-slate-100 disabled:cursor-not-allowed disabled:opacity-50">
              <RotateCcw size={14} />{L('恢复类型默认', 'Follow type default')}
            </button>
          )}
          {notice && <p role="status" className="text-xs font-medium text-emerald-700">{notice}</p>}
        </aside>
      </div>
    </CrudModal>
  );
};

export default TopologyIconLibrary;

