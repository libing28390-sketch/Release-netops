import React, { useEffect, useMemo, useState } from 'react';
import { AlertTriangle, X } from 'lucide-react';
import { apiRequest } from '../../api/http';
import { API } from '../RackManagement/constants';
import type { RackSummary, RackType } from '../RackManagement/types';

export interface RackFormSiteOption {
  id: string;
  site_code: string;
  site_name: string;
}

export interface RackFormLocationOption {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
}

export interface RackFormModalProps {
  open: boolean;
  zh: boolean;
  editingRack: RackSummary | null;
  sites: RackFormSiteOption[];
  locations: RackFormLocationOption[];
  rackTypes: RackType[];
  defaultSiteId?: string;
  defaultRoomId?: string;
  onClose: () => void;
  onSaved: (message: string) => void;
}

interface FormState {
  name: string;
  rack_code: string;
  site_id: string;
  location_id: string;
  rack_type_id: string;
  floor: string;
  room: string;
  row: string;
  total_u: string;
  width_mm: string;
  depth_mm: string;
  power_capacity_watts: string;
  max_weight_kg: string;
  status: string;
  placement_strategy: 'bottom_first' | 'top_first';
  allow_front_rear_mount: boolean;
  remarks: string;
}

function parseOptionalInt(raw: string): number | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  const num = Number(trimmed);
  if (!Number.isInteger(num)) return Number.NaN;
  return num;
}

function extractErrorMessage(err: unknown, fallback: string): string {
  if (err && typeof err === 'object') {
    const anyErr = err as { message?: string; detail?: unknown };
    if (typeof anyErr.detail === 'string' && anyErr.detail.trim()) return anyErr.detail;
    if (anyErr.detail && typeof anyErr.detail === 'object') {
      const msg = (anyErr.detail as { message?: string }).message;
      if (typeof msg === 'string' && msg.trim()) return msg;
    }
    if (typeof anyErr.message === 'string' && anyErr.message.trim()) return anyErr.message;
  }
  return fallback;
}

function buildInitialState(
  editingRack: RackSummary | null,
  sites: RackFormSiteOption[],
  defaultSiteId: string,
  defaultRoomId: string,
): FormState {
  if (editingRack) {
    const rated = editingRack.power_capacity_watts ?? editingRack.power_capacity_w ?? 0;
    return {
      name: editingRack.name || '',
      rack_code: editingRack.rack_code || '',
      site_id: editingRack.site_id || defaultSiteId || sites[0]?.id || '',
      location_id: editingRack.location_id || '',
      rack_type_id: editingRack.rack_type_id || '',
      floor: editingRack.floor || '',
      room: editingRack.room || '',
      row: editingRack.row || '',
      total_u: String(editingRack.total_u ?? 42),
      width_mm: String(editingRack.width_mm ?? 600),
      depth_mm: String(editingRack.depth_mm ?? 1000),
      power_capacity_watts: rated > 0 ? String(rated) : '',
      max_weight_kg: editingRack.max_weight_kg != null && editingRack.max_weight_kg > 0 ? String(editingRack.max_weight_kg) : '',
      status: editingRack.status || 'active',
      placement_strategy: editingRack.placement_strategy === 'top_first' ? 'top_first' : 'bottom_first',
      allow_front_rear_mount: editingRack.allow_front_rear_mount !== false && editingRack.allow_front_rear_mount !== 0,
      remarks: editingRack.remarks || editingRack.description || '',
    };
  }
  return {
    name: '',
    rack_code: '',
    site_id: defaultSiteId || sites[0]?.id || '',
    location_id: defaultRoomId || '',
    rack_type_id: '',
    floor: '',
    room: '',
    row: '',
    total_u: '42',
    width_mm: '600',
    depth_mm: '1000',
    power_capacity_watts: '',
    max_weight_kg: '',
    status: 'active',
    placement_strategy: 'bottom_first',
    allow_front_rear_mount: true,
    remarks: '',
  };
}

export const RackFormModal: React.FC<RackFormModalProps> = ({
  open,
  zh,
  editingRack,
  sites,
  locations,
  rackTypes,
  defaultSiteId = '',
  defaultRoomId = '',
  onClose,
  onSaved,
}) => {
  const [form, setForm] = useState<FormState>(() => buildInitialState(editingRack, sites, defaultSiteId, defaultRoomId));
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open) return;
    setForm(buildInitialState(editingRack, sites, defaultSiteId, defaultRoomId));
    setError('');
  }, [open, editingRack, sites, defaultSiteId, defaultRoomId]);

  const roomOptions = useMemo(() => {
    return locations.filter((loc) => {
      if (form.site_id && loc.site_id !== form.site_id) return false;
      return loc.location_type === 'server_room' || loc.location_type === 'room' || loc.location_type === 'cage';
    });
  }, [locations, form.site_id]);

  if (!open) return null;

  const isEdit = Boolean(editingRack);

  const applyRackType = (typeId: string) => {
    const matched = rackTypes.find((rt) => rt.id === typeId);
    setForm((prev) => ({
      ...prev,
      rack_type_id: typeId,
      ...(matched
        ? {
            total_u: String(matched.total_u || prev.total_u || 42),
            width_mm: matched.width_mm ? String(matched.width_mm) : prev.width_mm,
            depth_mm: matched.depth_mm ? String(matched.depth_mm) : prev.depth_mm,
            power_capacity_watts: matched.power_capacity_watts ? String(matched.power_capacity_watts) : prev.power_capacity_watts,
            max_weight_kg: matched.max_weight_kg ? String(matched.max_weight_kg) : prev.max_weight_kg,
            allow_front_rear_mount:
              matched.allow_front_rear_mount !== undefined
                ? Boolean(matched.allow_front_rear_mount)
                : prev.allow_front_rear_mount,
          }
        : {}),
    }));
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    setError('');

    const name = form.name.trim();
    if (!name) {
      setError(zh ? '请输入机柜名称。' : 'Rack name is required.');
      return;
    }
    if (name.length > 64) {
      setError(zh ? '机柜名称不能超过 64 个字符。' : 'Rack name must be at most 64 characters.');
      return;
    }

    const totalU = parseOptionalInt(form.total_u);
    if (totalU == null || !Number.isInteger(totalU) || totalU < 1 || totalU > 100) {
      setError(zh ? '总U数必须为 1–100 之间的整数。' : 'Total U must be an integer between 1 and 100.');
      return;
    }
    const widthMm = parseOptionalInt(form.width_mm);
    if (widthMm == null || !Number.isInteger(widthMm) || widthMm < 1 || widthMm > 5000) {
      setError(zh ? '机柜宽度必须为 1–5000 mm 的整数。' : 'Width must be an integer between 1 and 5000 mm.');
      return;
    }
    const depthMm = parseOptionalInt(form.depth_mm);
    if (depthMm == null || !Number.isInteger(depthMm) || depthMm < 1 || depthMm > 5000) {
      setError(zh ? '机柜深度必须为 1–5000 mm 的整数。' : 'Depth must be an integer between 1 and 5000 mm.');
      return;
    }
    const ratedWatts = parseOptionalInt(form.power_capacity_watts);
    if (ratedWatts !== null && (!Number.isInteger(ratedWatts) || ratedWatts < 0 || ratedWatts > 1000000)) {
      setError(zh ? '额定功率必须为 0–1000000 W 的整数。' : 'Rated power must be an integer between 0 and 1,000,000 W.');
      return;
    }
    const maxWeight = parseOptionalInt(form.max_weight_kg);
    if (maxWeight !== null && (!Number.isInteger(maxWeight) || maxWeight < 0 || maxWeight > 100000)) {
      setError(zh ? '最大承重必须为 0–100000 kg 的整数。' : 'Max weight must be an integer between 0 and 100,000 kg.');
      return;
    }

    const selectedSite = sites.find((s) => s.id === form.site_id);
    const selectedLoc = roomOptions.find((l) => l.id === form.location_id);
    const payload: Record<string, unknown> = {
      name,
      rack_code: form.rack_code.trim() || undefined,
      site_id: form.site_id || undefined,
      datacenter: selectedSite?.site_code || undefined,
      location_id: form.location_id || null,
      rack_type_id: form.rack_type_id || '',
      floor: form.floor.trim(),
      room: form.room.trim() || selectedLoc?.name || '',
      row: form.row.trim(),
      total_u: totalU,
      width_mm: widthMm,
      depth_mm: depthMm,
      power_capacity_watts: ratedWatts ?? 0,
      power_capacity_w: ratedWatts ?? 0,
      max_weight_kg: maxWeight,
      status: form.status,
      placement_strategy: form.placement_strategy,
      allow_front_rear_mount: form.allow_front_rear_mount,
      remarks: form.remarks.trim(),
      description: form.remarks.trim(),
    };

    setSaving(true);
    try {
      if (isEdit && editingRack) {
        await apiRequest(`${API}/racks/${encodeURIComponent(editingRack.id)}`, {
          method: 'PUT',
          body: JSON.stringify(payload),
        });
        onSaved(zh ? `已更新机柜「${name}」。` : `Updated rack "${name}".`);
      } else {
        await apiRequest(`${API}/racks`, {
          method: 'POST',
          body: JSON.stringify(payload),
        });
        onSaved(zh ? `已新建机柜「${name}」。` : `Created rack "${name}".`);
      }
      onClose();
    } catch (err) {
      setError(extractErrorMessage(err, zh ? '保存机柜失败，请稍后重试。' : 'Failed to save rack. Please try again.'));
    } finally {
      setSaving(false);
    }
  };

  const inputStyle = {
    background: 'var(--card-bg)',
    borderColor: 'var(--card-border)',
    color: 'var(--body-text)',
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4"
      role="dialog"
      aria-modal="true"
      aria-label={isEdit ? (zh ? '编辑机柜' : 'Edit Rack') : (zh ? '新建机柜' : 'New Rack')}
      onClick={() => {
        if (!saving) onClose();
      }}
    >
      <form
        onSubmit={handleSubmit}
        onClick={(e) => e.stopPropagation()}
        className="flex max-h-[92dvh] w-full max-w-xl flex-col overflow-hidden rounded-2xl border shadow-2xl"
        style={{ background: 'var(--card-bg)', borderColor: 'var(--card-border)' }}
      >
        <div className="flex shrink-0 items-center justify-between border-b px-5 py-3.5" style={{ borderColor: 'var(--card-border)' }}>
          <h3 className="text-base font-bold" style={{ color: 'var(--heading-text)' }}>
            {isEdit ? (zh ? `编辑机柜 · ${editingRack?.name}` : `Edit Rack · ${editingRack?.name}`) : (zh ? '新建机柜' : 'New Rack')}
          </h3>
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            aria-label={zh ? '关闭弹窗' : 'Close dialog'}
            className="rounded p-1 hover:bg-slate-500/15"
            style={{ color: 'var(--muted-text)' }}
          >
            <X size={16} />
          </button>
        </div>

        <div className="space-y-3 overflow-y-auto px-5 py-4 text-xs">
          {error && (
            <div role="alert" className="flex items-start gap-2 rounded-lg border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-rose-600 dark:text-rose-300">
              <AlertTriangle size={14} className="mt-0.5 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜名称 *' : 'Rack Name *'}</span>
              <input
                required
                maxLength={64}
                value={form.name}
                onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
                placeholder={zh ? '例如 A01-CORE' : 'e.g. A01-CORE'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜编号（留空自动生成）' : 'Rack Code (auto if empty)'}</span>
              <input
                value={form.rack_code}
                onChange={(e) => setForm((f) => ({ ...f, rack_code: e.target.value }))}
                placeholder={zh ? '例如 RACK-A01' : 'e.g. RACK-A01'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>

            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '所属站点 *' : 'Site *'}</span>
              <select
                value={form.site_id}
                onChange={(e) => setForm((f) => ({ ...f, site_id: e.target.value, location_id: '' }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              >
                {sites.length === 0 && <option value="">{zh ? '默认站点' : 'Default Site'}</option>}
                {sites.map((s) => (
                  <option key={s.id} value={s.id}>{s.site_name}</option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '所属机房（空间定位）' : 'Server Room'}</span>
              <select
                value={form.location_id}
                onChange={(e) => setForm((f) => ({ ...f, location_id: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              >
                <option value="">{zh ? '暂不绑定（待定位）' : 'Unassigned'}</option>
                {roomOptions.map((loc) => (
                  <option key={loc.id} value={loc.id}>{loc.name}</option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '机柜型号模板' : 'Rack Type Preset'}</span>
              <select
                value={form.rack_type_id}
                onChange={(e) => applyRackType(e.target.value)}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              >
                <option value="">{zh ? '自定义规格' : 'Custom spec'}</option>
                {rackTypes.map((rt) => (
                  <option key={rt.id} value={rt.id}>
                    {rt.name} ({rt.total_u})
                  </option>
                ))}
              </select>
            </label>

            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '状态' : 'Status'}</span>
              <select
                value={form.status}
                onChange={(e) => setForm((f) => ({ ...f, status: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              >
                <option value="active">{zh ? '在用 (active)' : 'Active'}</option>
                <option value="planned">{zh ? '规划中 (planned)' : 'Planned'}</option>
                <option value="maintenance">{zh ? '维护中 (maintenance)' : 'Maintenance'}</option>
                <option value="inactive">{zh ? '停用 (inactive)' : 'Inactive'}</option>
              </select>
            </label>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '总U数 *' : 'Total U *'}</span>
              <input
                type="number"
                min={1}
                max={100}
                value={form.total_u}
                onChange={(e) => setForm((f) => ({ ...f, total_u: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '宽 (mm)' : 'Width (mm)'}</span>
              <input
                type="number"
                min={1}
                max={5000}
                value={form.width_mm}
                onChange={(e) => setForm((f) => ({ ...f, width_mm: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '深 (mm)' : 'Depth (mm)'}</span>
              <input
                type="number"
                min={1}
                max={5000}
                value={form.depth_mm}
                onChange={(e) => setForm((f) => ({ ...f, depth_mm: e.target.value }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '额定功率 (W)' : 'Rated Power (W)'}</span>
              <input
                type="number"
                min={0}
                max={1000000}
                value={form.power_capacity_watts}
                onChange={(e) => setForm((f) => ({ ...f, power_capacity_watts: e.target.value }))}
                placeholder={zh ? '0 / 未配置' : '0 / Unset'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '最大承重 (kg)' : 'Max Weight (kg)'}</span>
              <input
                type="number"
                min={0}
                max={100000}
                value={form.max_weight_kg}
                onChange={(e) => setForm((f) => ({ ...f, max_weight_kg: e.target.value }))}
                placeholder={zh ? '可选' : 'Optional'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 font-mono outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '排布策略' : 'Placement'}</span>
              <select
                value={form.placement_strategy}
                onChange={(e) => setForm((f) => ({ ...f, placement_strategy: e.target.value === 'top_first' ? 'top_first' : 'bottom_first' }))}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              >
                <option value="bottom_first">{zh ? '自下而上' : 'Bottom first'}</option>
                <option value="top_first">{zh ? '自上而下' : 'Top first'}</option>
              </select>
            </label>
          </div>

          <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-3">
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '楼层' : 'Floor'}</span>
              <input
                value={form.floor}
                onChange={(e) => setForm((f) => ({ ...f, floor: e.target.value }))}
                placeholder={zh ? '例如 2F' : 'e.g. 2F'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '机房文本' : 'Room Label'}</span>
              <input
                value={form.room}
                onChange={(e) => setForm((f) => ({ ...f, room: e.target.value }))}
                placeholder={zh ? '例如 核心机房' : 'e.g. Core Room'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
            <label className="block">
              <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '列号' : 'Row'}</span>
              <input
                value={form.row}
                onChange={(e) => setForm((f) => ({ ...f, row: e.target.value }))}
                placeholder={zh ? '例如 A 列' : 'e.g. Row A'}
                className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
                style={inputStyle}
              />
            </label>
          </div>

          <label className="inline-flex cursor-pointer items-center gap-2 pt-0.5">
            <input
              type="checkbox"
              checked={form.allow_front_rear_mount}
              onChange={(e) => setForm((f) => ({ ...f, allow_front_rear_mount: e.target.checked }))}
              className="rounded border-slate-400"
            />
            <span style={{ color: 'var(--body-text)' }}>
              {zh ? '允许正反两面独立上架半深设备' : 'Allow independent front/rear mounting for half-depth gear'}
            </span>
          </label>

          <label className="block">
            <span className="text-[11px] font-medium" style={{ color: 'var(--muted-text)' }}>{zh ? '备注' : 'Remarks'}</span>
            <input
              value={form.remarks}
              onChange={(e) => setForm((f) => ({ ...f, remarks: e.target.value }))}
              placeholder={zh ? '配电回路、用途说明等备注' : 'PDU feed, purpose, or notes…'}
              className="mt-1 w-full rounded-lg border px-2.5 py-1.5 outline-none focus:border-cyan-500"
              style={inputStyle}
            />
          </label>
        </div>

        <div className="flex shrink-0 items-center justify-end gap-2 border-t px-5 pt-3 pb-[calc(0.75rem+env(safe-area-inset-bottom,0px))]" style={{ borderColor: 'var(--card-border)' }}>
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            className="rounded-lg border px-3 py-1.5 text-xs font-medium hover:bg-slate-500/10"
            style={{ borderColor: 'var(--card-border)', color: 'var(--muted-text)' }}
          >
            {zh ? '取消' : 'Cancel'}
          </button>
          <button
            type="submit"
            disabled={saving}
            className="rounded-lg bg-cyan-600 px-4 py-1.5 text-xs font-semibold text-white hover:bg-cyan-700 disabled:opacity-50"
          >
            {saving ? (zh ? '保存中…' : 'Saving…') : isEdit ? (zh ? '保存修改' : 'Save Changes') : (zh ? '创建机柜' : 'Create Rack')}
          </button>
        </div>
      </form>
    </div>
  );
};
