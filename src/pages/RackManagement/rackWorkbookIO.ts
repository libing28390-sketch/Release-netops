import { API, ROLE_COLORS } from './constants';
import { authHeaders, getNormalizedRoleColor } from './helpers';
import { validateImportRackTypes } from './spatialTree';
import type { RackImportPreviewRow } from './components/RackImportPreviewDialog';
import type { RackLayout, RackSummary, RackType } from './types';

export interface RackWorkbookSiteOption { id: string; site_code?: string; site_name?: string; }

export interface RackWorkbookLocationOption { id: string; site_id: string; parent_id?: string | null; location_type: string; name: string; }

export type RackImportPayload = Record<string, unknown> & { excel_row: number; name: string; };

const COL_MAP: Record<string, string> = {
  '机柜名称*': 'name', '机柜名称': 'name', 'Name*': 'name', Name: 'name', name: 'name',
  '机柜编码': 'rack_code', 'Rack Code': 'rack_code', rack_code: 'rack_code',
  '机柜类型': 'rack_type_name', 'Rack Type': 'rack_type_name', 'Rack Type Name': 'rack_type_name', rack_type: 'rack_type_name', rack_type_name: 'rack_type_name',
  '站点': 'site_id', Site: 'site_id', '站点编码': 'site_id', 'Site Code': 'site_id', site_id: 'site_id',
  '数据中心': 'datacenter', Datacenter: 'datacenter', datacenter: 'datacenter',
  '所属楼栋': 'building', '楼栋': 'building', '楼宇/车间': 'building', Building: 'building', building: 'building',
  '所属楼层': 'floor', '楼层': 'floor', Floor: 'floor', floor: 'floor',
  '所属机房/空间': 'room', '所属机房': 'room', '机房/空间': 'room', '空间': 'room', '机房': 'room', 'Room/Space': 'room', 'Location/Room': 'room', Location: 'room', Room: 'room', room: 'room',
  '列': 'row', Row: 'row', row: 'row',
  '安装方式': 'mount_form', 'Mount Form': 'mount_form', mount_form: 'mount_form',
  '防护等级': 'ip_rating', 'IP Rating': 'ip_rating', ip_rating: 'ip_rating',
  '总U位': 'total_u', '总U': 'total_u', 'Total U': 'total_u', total_u: 'total_u',
  '宽度(mm)': 'width_mm', 'Width(mm)': 'width_mm', 'Width MM': 'width_mm', width_mm: 'width_mm',
  '深度(mm)': 'depth_mm', 'Depth(mm)': 'depth_mm', 'Depth MM': 'depth_mm', depth_mm: 'depth_mm',
  '最大承重(kg)': 'max_weight_kg', 'Max Weight(kg)': 'max_weight_kg', 'Max Weight KG': 'max_weight_kg', max_weight_kg: 'max_weight_kg',
  '最大功率(W)': 'power_capacity_watts', '最大功率': 'power_capacity_watts', 'Max Power(W)': 'power_capacity_watts', 'Max Power': 'power_capacity_watts', power_capacity_watts: 'power_capacity_watts',
  '允许正反面': 'allow_front_rear_mount', 'Allow Front/Rear': 'allow_front_rear_mount', allow_front_rear_mount: 'allow_front_rear_mount',
  '散热区域': 'cooling_zone', 'Cooling Zone': 'cooling_zone', cooling_zone: 'cooling_zone',
  '上架策略': 'placement_strategy', 'Placement Strategy': 'placement_strategy', placement_strategy: 'placement_strategy',
  '状态': 'status', Status: 'status', status: 'status',
  '备注': 'remarks', Notes: 'remarks', Description: 'remarks', Remarks: 'remarks', remarks: 'remarks',
};

const COL_MAP_LOWER: Record<string, string> = Object.fromEntries(
  Object.entries(COL_MAP).map(([k, v]) => [k.trim().toLowerCase(), v]),
);

const NUMERIC_RULES: Record<string, { zh: string; en: string; min: number; max: number }> = {
  total_u: { zh: '总U位', en: 'Total U', min: 1, max: 60 },
  width_mm: { zh: '宽度(mm)', en: 'Width(mm)', min: 1, max: 5000 },
  depth_mm: { zh: '深度(mm)', en: 'Depth(mm)', min: 1, max: 5000 },
  max_weight_kg: { zh: '最大承重(kg)', en: 'Max Weight(kg)', min: 0, max: 100000 },
  power_capacity_watts: { zh: '最大功率(W)', en: 'Max Power(W)', min: 0, max: 1000000 },
};

const BOOL_TRUE = new Set(['true', '1', 'yes', 'y', '是', '允许']);
const BOOL_FALSE = new Set(['false', '0', 'no', 'n', '否', '不允许']);

function cleanHeaderKey(header: string): string {
  return String(header || '').replace(/^\uFEFF/, '').trim();
}

function lookupColumnKey(header: string): string | undefined {
  const cleaned = cleanHeaderKey(header);
  return COL_MAP[cleaned] ?? COL_MAP_LOWER[cleaned.toLowerCase()];
}

function normalizeMountFormImport(rawVal: string): { value?: 'floor_standing' | 'wall_mount' | 'pillar_mount' | 'outdoor_cabinet'; invalid?: boolean } {
  const v = String(rawVal || '').trim().toLowerCase();
  if (!v) return {};
  if (['floor_standing', 'floor', '落地', '落地式', '落地机柜', '标准落地'].includes(v)) return { value: 'floor_standing' };
  if (['wall_mount', 'wall', '壁挂', '壁挂式', '挂墙', '墙挂'].includes(v)) return { value: 'wall_mount' };
  if (['pillar_mount', 'pillar', 'pole', '抱杆', '抱杆式', '立柱', '抱柱'].includes(v)) return { value: 'pillar_mount' };
  if (['outdoor_cabinet', 'outdoor', '户外', '户外柜', '室外', '室外柜'].includes(v)) return { value: 'outdoor_cabinet' };
  return { invalid: true };
}

function formatMountFormExport(rawVal: string | undefined, zh: boolean): string {
  const v = String(rawVal || 'floor_standing').trim().toLowerCase();
  if (v === 'wall_mount') return zh ? '壁挂' : 'wall_mount';
  if (v === 'pillar_mount') return zh ? '抱杆' : 'pillar_mount';
  if (v === 'outdoor_cabinet') return zh ? '户外柜' : 'outdoor_cabinet';
  return zh ? '落地' : 'floor_standing';
}

function normalizeStatusImport(rawVal: string): { value?: 'active' | 'planned' | 'decommissioned'; invalid?: boolean } {
  const v = String(rawVal || '').trim().toLowerCase();
  if (!v) return {};
  if (['active', '在用', '启用', '运行中', '在线'].includes(v)) return { value: 'active' };
  if (['planned', '规划', '规划中', '计划中'].includes(v)) return { value: 'planned' };
  if (['decommissioned', '下线', '停用', '退役', '已下线'].includes(v)) return { value: 'decommissioned' };
  return { invalid: true };
}

function formatStatusExport(rawVal: string | undefined, zh: boolean): string {
  const v = String(rawVal || 'active').trim().toLowerCase();
  if (v === 'planned') return zh ? '规划' : 'planned';
  if (v === 'decommissioned') return zh ? '下线' : 'decommissioned';
  return zh ? '在用' : 'active';
}

function normalizePlacementStrategyImport(rawVal: string): { value?: 'bottom_first' | 'top_first'; invalid?: boolean } {
  const v = String(rawVal || '').trim().toLowerCase();
  if (!v) return {};
  if (['bottom_first', '底部优先', '从下到上', '自下而上'].includes(v)) return { value: 'bottom_first' };
  if (['top_first', '顶部优先', '从上到下', '自上而下'].includes(v)) return { value: 'top_first' };
  return { invalid: true };
}

function resolveLocationHierarchyLabels(
  rack: Pick<RackSummary, 'location_id' | 'floor' | 'room' | 'room_name'>,
  locationById: Map<string, RackWorkbookLocationOption>,
): { building: string; floor: string; room: string } {
  if (!rack.location_id) {
    return {
      building: '',
      floor: String(rack.floor || '').trim(),
      room: String(rack.room_name || rack.room || '').trim(),
    };
  }
  const chain: RackWorkbookLocationOption[] = [];
  const visited = new Set<string>();
  let currentId: string | null | undefined = rack.location_id;
  while (currentId && !visited.has(currentId)) {
    visited.add(currentId);
    const node = locationById.get(currentId);
    if (!node) break;
    chain.unshift(node);
    currentId = node.parent_id;
  }
  const building = chain.find((n) => n.location_type === 'building')?.name || '';
  const floor = chain.find((n) => n.location_type === 'floor')?.name || String(rack.floor || '').trim();
  const roomNode = chain[chain.length - 1];
  const room = roomNode && roomNode.location_type !== 'building' && roomNode.location_type !== 'floor'
    ? roomNode.name
    : String(rack.room_name || rack.room || '').trim();
  return { building, floor, room };
}

function decodeCsvText(bytes: Uint8Array): string {
  try {
    const decoded = new TextDecoder('utf-8', { fatal: true }).decode(bytes);
    return decoded.replace(/^\uFEFF/, '');
  } catch {
    return new TextDecoder('gb18030').decode(bytes).replace(/^\uFEFF/, '');
  }
}

async function readWorkbookFromFile(XLSX: typeof import('xlsx'), file: File) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  const isCsv = /\.csv$/i.test(file.name || '') || (file.type || '').toLowerCase().includes('csv');
  if (isCsv) {
    return XLSX.read(decodeCsvText(bytes), { type: 'string' });
  }
  return XLSX.read(bytes, { type: 'array' });
}

function parseStrictIntegerCell(raw: unknown): { value?: number; empty?: boolean; invalid?: boolean } {
  if (raw === null || raw === undefined) return { empty: true };
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw) || !Number.isInteger(raw) || !Number.isSafeInteger(raw)) return { invalid: true };
    return { value: raw };
  }
  const text = String(raw).trim();
  if (!text) return { empty: true };
  if (!/^[+-]?\d+(?:\.0+)?$/.test(text)) return { invalid: true };
  const num = Number(text);
  if (!Number.isSafeInteger(num)) return { invalid: true };
  return { value: num };
}

function rackExportHeaders(zh: boolean): string[] {
  return zh
    ? ['机柜名称*', '机柜编码', '机柜类型', '站点', '所属楼栋', '所属楼层', '所属机房/空间', '列', '安装方式', '防护等级', '总U位', '宽度(mm)', '深度(mm)', '最大承重(kg)', '最大功率(W)', '允许正反面', '散热区域', '状态', '备注']
    : ['Name*', 'Rack Code', 'Rack Type', 'Site', 'Building', 'Floor', 'Room/Space', 'Row', 'Mount Form', 'IP Rating', 'Total U', 'Width(mm)', 'Depth(mm)', 'Max Weight(kg)', 'Max Power(W)', 'Allow Front/Rear', 'Cooling Zone', 'Status', 'Notes'];
}

export async function downloadRackImportTemplate(params: {
  zh: boolean;
  locations: RackWorkbookLocationOption[];
  locationById: Map<string, RackWorkbookLocationOption>;
  siteOptions: RackWorkbookSiteOption[];
  siteById: Map<string, RackWorkbookSiteOption>;
  rackTypes: RackType[];
}): Promise<void> {
  const { zh, locations, locationById, siteOptions, siteById, rackTypes } = params;
  const XLSX = await import('xlsx');
  const wb = XLSX.utils.book_new();
  const importRoomTypes = new Set(['server_room', 'telecom_closet', 'workshop', 'zone', 'outdoor']);
  const roomLocations = locations.filter((loc) => {
    if (!importRoomTypes.has(loc.location_type)) return false;
    const floor = loc.parent_id ? locationById.get(loc.parent_id) : undefined;
    const building = floor?.parent_id ? locationById.get(floor.parent_id) : undefined;
    return Boolean(floor?.location_type === 'floor' && building?.location_type === 'building' && floor.site_id === loc.site_id && building.site_id === loc.site_id);
  });
  const headers = rackExportHeaders(zh);
  const ws = XLSX.utils.aoa_to_sheet([headers]);
  ws['!cols'] = headers.map((h) => ({ wch: Math.max(14, h.length + 4) }));
  XLSX.utils.book_append_sheet(wb, ws, zh ? '机柜模板' : 'Rack Template');
  const liveRoomPaths = roomLocations.slice(0, 25).map((loc) => {
    const floor = loc.parent_id ? locationById.get(loc.parent_id) : undefined;
    const building = floor?.parent_id ? locationById.get(floor.parent_id) : undefined;
    const siteLabel = siteById.get(loc.site_id)?.site_code || siteById.get(loc.site_id)?.site_name || loc.site_id;
    return `${siteLabel}：${[building?.name, floor?.name, loc.name].filter(Boolean).join(' / ')}`;
  });
  const sitesStr = siteOptions.map(s => s.site_name || s.site_code || s.id).join(zh ? '、' : ', ') || (zh ? '无' : 'none');
  const typesStr = rackTypes.map(t => t.name).join(zh ? '、' : ', ') || (zh ? '无' : 'none');
  const guideRows: Array<[string, string]> = zh
    ? [
        ['字段', '说明 / 可选值'],
        ['机柜名称*', '必填，同一站点下唯一'],
        ['机柜编码', '选填；留空时系统自动生成，填写时需全局唯一'],
        ['站点', `填写系统已有站点名称或编码；多站点时必填（当前：${sitesStr}）`],
        ['空间层级', '填写所属楼栋、楼层、机房/空间；已有层级自动复用，缺失层级在其上级下创建。'],
        ['已建机房路径', liveRoomPaths.join('；') || '无'],
        ['安装方式', '落地 (floor_standing)、壁挂 (wall_mount)、抱杆 (pillar_mount)、户外柜 (outdoor_cabinet)'],
        ['机柜类型', `须匹配字典名称（当前：${typesStr}）`],
        ['总U位', '整数，范围 1–60（默认 42）'],
        ['宽度(mm) / 深度(mm)', '正整数，范围 1–5000（默认 600 / 1000）'],
        ['最大承重(kg) / 最大功率(W)', '非负整数（最大承重 0–100000，最大功率 0–1000000）'],
        ['允许正反面', '是 / 否（yes / no），默认 是'],
        ['状态', '在用 (active)、规划 (planned)、下线 (decommissioned)，默认 在用'],
      ]
    : [
        ['Field', 'Description / Allowed Values'],
        ['Name*', 'Required, unique within the same site'],
        ['Rack Code', 'Optional; auto-generated when blank, globally unique when provided'],
        ['Site', `Existing site name or code; required when multiple sites exist (available: ${sitesStr})`],
        ['Space hierarchy', 'Fill Building, Floor, and Room/Space; existing levels are reused and missing levels created under their parent.'],
        ['Existing room paths', liveRoomPaths.join('; ') || 'none'],
        ['Mount Form', 'floor_standing | wall_mount | pillar_mount | outdoor_cabinet'],
        ['Rack Type', `Catalog match (available: ${typesStr})`],
        ['Total U', 'Integer, 1–60 (default: 42)'],
        ['Width(mm) / Depth(mm)', 'Positive integer, 1–5000 (default: 600 / 1000)'],
        ['Max Weight(kg) / Max Power(W)', 'Non-negative integer (weight 0–100000, power 0–1000000)'],
        ['Allow Front/Rear', 'yes / no (default: yes)'],
        ['Status', 'active | planned | decommissioned (default: active)'],
      ];
  const guideWs = XLSX.utils.aoa_to_sheet(guideRows);
  guideWs['!cols'] = [{ wch: 24 }, { wch: 92 }];
  XLSX.utils.book_append_sheet(wb, guideWs, zh ? '填写说明' : 'Field Guide');
  XLSX.writeFile(wb, zh ? '机柜导入模板.xlsx' : 'rack_import_template.xlsx');
}

export async function exportRacksWorkbook(params: {
  zh: boolean;
  racks: RackSummary[];
  locationById: Map<string, RackWorkbookLocationOption>;
  siteById: Map<string, RackWorkbookSiteOption>;
  rackTypes: RackType[];
}): Promise<number> {
  const { zh, racks, locationById, siteById, rackTypes } = params;
  const XLSX = await import('xlsx');
  const rackTypeById = new Map(rackTypes.map((rt) => [rt.id, rt]));
  const headers = rackExportHeaders(zh);
  const dataRows = racks.map((rack) => {
    const loc = resolveLocationHierarchyLabels(rack, locationById);
    const siteObj = rack.site_id ? siteById.get(rack.site_id) : undefined;
    const siteText = siteObj?.site_name || siteObj?.site_code || rack.site_name || rack.site_code || rack.datacenter || '';
    const rtName = rack.rack_type_id ? (rackTypeById.get(rack.rack_type_id)?.name || '') : '';
    const allowFR = !(rack.allow_front_rear_mount === false || rack.allow_front_rear_mount === 0);
    const powerW = Number(rack.power_capacity_watts ?? rack.power_capacity_w ?? 0);
    return [
      rack.name || '',
      rack.rack_code || '',
      rtName,
      siteText,
      loc.building,
      loc.floor,
      loc.room,
      rack.row || rack.row_name || '',
      formatMountFormExport(rack.mount_form, zh),
      rack.ip_rating || '',
      rack.total_u ?? 42,
      rack.width_mm ?? 600,
      rack.depth_mm ?? 1000,
      rack.max_weight_kg ?? '',
      Number.isFinite(powerW) ? powerW : 0,
      allowFR ? (zh ? '是' : 'yes') : (zh ? '否' : 'no'),
      rack.cooling_zone || '',
      formatStatusExport(rack.status, zh),
      rack.remarks || rack.description || '',
    ];
  });
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([headers, ...dataRows]);
  ws['!cols'] = headers.map((h) => ({ wch: Math.max(14, h.length + 4) }));
  XLSX.utils.book_append_sheet(wb, ws, zh ? '机柜清单' : 'Racks');

  const summaryHeaders = zh
    ? ['机柜名称', '机柜编码', '站点', '机房/空间', '设备数', '总U', '已用', '剩余', '占用率(%)', '实测/汇总功耗(W)', '额定功耗(W)', '定位状态']
    : ['Rack Name', 'Rack Code', 'Site', 'Room/Space', 'Devices', 'Total U', 'Used', 'Free', 'Utilization(%)', 'Used Power(W)', 'Rated Power(W)', 'Located'];
  const summaryRows = racks.map((rack) => {
    const loc = resolveLocationHierarchyLabels(rack, locationById);
    const siteObj = rack.site_id ? siteById.get(rack.site_id) : undefined;
    const siteText = siteObj?.site_name || siteObj?.site_code || rack.site_name || rack.site_code || rack.datacenter || '';
    const powerCap = Number(rack.power_capacity_watts ?? rack.power_capacity_w ?? 0);
    return [
      rack.name || '',
      rack.rack_code || '',
      siteText,
      [loc.building, loc.floor, loc.room].filter(Boolean).join(' / '),
      rack.device_count ?? 0,
      rack.total_u ?? 0,
      rack.used_u ?? 0,
      rack.available_u ?? 0,
      rack.total_u > 0 && rack.u_utilization_pct != null ? Number(rack.u_utilization_pct.toFixed(1)) : '',
      rack.power_used_watts ?? 0,
      Number.isFinite(powerCap) ? powerCap : 0,
      rack.location_id ? (zh ? '已定位' : 'Located') : (zh ? '待定位' : 'Unlocated'),
    ];
  });
  const summaryWs = XLSX.utils.aoa_to_sheet([summaryHeaders, ...summaryRows]);
  summaryWs['!cols'] = summaryHeaders.map((h) => ({ wch: Math.max(14, h.length + 4) }));
  XLSX.utils.book_append_sheet(wb, summaryWs, zh ? '机柜容量统计' : 'Capacity Summary');

  const stamp = new Date().toISOString().slice(0, 10);
  XLSX.writeFile(wb, zh ? `机柜清单-${stamp}.xlsx` : `racks-export-${stamp}.xlsx`);
  return racks.length;
}

export async function requestRackImport(dryRun: boolean, racks: RackImportPayload[], zh: boolean) {
  const response = await fetch(`${API}/racks/import`, { method: 'POST', headers: authHeaders(), body: JSON.stringify({ dry_run: dryRun, racks }) });
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.success !== true) {
    const detail = result?.error ?? result?.detail;
    let detailMessage =
      typeof detail === 'string' ? detail
        : typeof detail?.message === 'string' ? detail.message
          : typeof result?.detail === 'string' ? result.detail
            : typeof result?.detail?.message === 'string' ? result.detail.message
              : typeof result?.message === 'string' ? result.message
                : Array.isArray(detail) ? detail.map((item: any) => item?.msg || String(item)).join('; ')
                  : zh ? `请求失败（HTTP ${response.status}）` : `Request failed (HTTP ${response.status})`;
    const row = Number(detail?.details?.row ?? result?.detail?.details?.row);
    if (Number.isInteger(row) && row > 0) {
      const re = zh ? new RegExp(`^第\\s*${row}\\s*行[：:]\\s*`) : new RegExp(`^Row\\s+${row}:\\s*`, 'i');
      detailMessage = `${zh ? `第 ${row} 行：` : `Row ${row}: `}${detailMessage.replace(re, '')}`;
    }
    const prefix = response.status === 403
      ? (zh ? '当前账号没有导入机柜的权限。' : 'Your account does not have permission to import racks.')
      : response.status === 401
        ? (zh ? '登录状态已失效，请重新登录。' : 'Your session has expired. Sign in again to continue.')
        : '';
    throw new Error([prefix, detailMessage].filter(Boolean).join(' '));
  }
  return result as { success: true; data: unknown; message?: string };
}

export async function parseAndPreviewRackImport(params: {
  file: File;
  zh: boolean;
  rackTypes: RackType[];
  rackTypesLoaded: boolean;
  loadRackTypes: () => Promise<RackType[]>;
  onPreviewStage: () => void;
}): Promise<{ racks: RackImportPayload[]; rows: RackImportPreviewRow[] }> {
  const { file, zh, rackTypes, rackTypesLoaded, loadRackTypes, onPreviewStage } = params;
  const XLSX = await import('xlsx');
  const wb = await readWorkbookFromFile(XLSX, file);
  const sheet = wb.SheetNames[0] ? wb.Sheets[wb.SheetNames[0]] : undefined;
  if (!sheet) throw new Error(zh ? '工作簿中没有可读取的首个工作表。' : 'The workbook has no readable first sheet.');

  const headerMatrix = XLSX.utils.sheet_to_json<unknown[]>(sheet, { header: 1, defval: '' });
  const headerCells = Array.isArray(headerMatrix[0]) ? headerMatrix[0].map((c) => cleanHeaderKey(String(c ?? ''))) : [];
  const matchedHeaders = headerCells.map((h) => lookupColumnKey(h)).filter(Boolean);
  if (matchedHeaders.length === 0) {
    throw new Error(zh ? '未识别到有效的机柜列头，请先下载并使用标准机柜导入模板。' : 'No recognized rack headers found. Please use the standard rack import template.');
  }
  if (!matchedHeaders.includes('name')) {
    throw new Error(zh ? '缺少必填列「机柜名称*」，请先下载并使用标准机柜导入模板。' : 'Missing required column "Name*". Please use the standard rack import template.');
  }

  const raw = XLSX.utils.sheet_to_json<Record<string, any>>(sheet, { defval: '', blankrows: false });
  const parsedRows: Array<{ excelRow: number; obj: Record<string, any> }> = [];
  const errors: string[] = [];
  for (let idx = 0; idx < raw.length; idx += 1) {
    const row = raw[idx] as Record<string, any> & { __rowNum__?: number };
    const excelRow = Number.isInteger(row.__rowNum__) ? row.__rowNum__! + 1 : idx + 2;
    if (!Object.values(row).some((v) => String(v ?? '').trim() !== '')) continue;
    const obj: Record<string, any> = {};
    for (const [col, val] of Object.entries(row)) {
      const key = lookupColumnKey(col);
      if (!key) continue;
      if (key in NUMERIC_RULES) {
        const parsedNum = parseStrictIntegerCell(val);
        if (parsedNum.empty) continue;
        const rule = NUMERIC_RULES[key];
        if (parsedNum.invalid || parsedNum.value === undefined) {
          errors.push(zh ? `第 ${excelRow} 行「${rule.zh}」必须是整数（当前值：${String(val).trim()}）` : `Row ${excelRow} "${rule.en}" must be an integer (${String(val).trim()})`);
          continue;
        }
        if (parsedNum.value < rule.min || parsedNum.value > rule.max) {
          errors.push(
            zh
              ? `第 ${excelRow} 行「${rule.zh}」必须在 ${rule.min}–${rule.max} 之间（当前值：${parsedNum.value}）`
              : `Row ${excelRow} "${rule.en}" must be between ${rule.min} and ${rule.max} (${parsedNum.value})`,
          );
          continue;
        }
        obj[key] = parsedNum.value;
        continue;
      }
      let mappedVal: any = String(val ?? '').trim();
      if (key === 'allow_front_rear_mount') {
        if (!mappedVal) continue;
        const low = mappedVal.toLowerCase();
        if (BOOL_TRUE.has(low)) mappedVal = true;
        else if (BOOL_FALSE.has(low)) mappedVal = false;
        else {
          errors.push(zh ? `第 ${excelRow} 行「允许正反面」值“${mappedVal}”无效（仅支持 是/否/yes/no/true/false/1/0）` : `Row ${excelRow} invalid "Allow Front/Rear" value "${mappedVal}"`);
          continue;
        }
      } else if (key === 'mount_form') {
        const norm = normalizeMountFormImport(mappedVal);
        if (norm.invalid) {
          errors.push(zh ? `第 ${excelRow} 行安装方式“${mappedVal}”无效` : `Row ${excelRow} invalid mount form "${mappedVal}"`);
          continue;
        }
        if (!norm.value) continue;
        mappedVal = norm.value;
      } else if (key === 'status') {
        const norm = normalizeStatusImport(mappedVal);
        if (norm.invalid) {
          errors.push(zh ? `第 ${excelRow} 行状态“${mappedVal}”无效（仅支持 在用/规划/下线 或 active/planned/decommissioned）` : `Row ${excelRow} invalid status "${mappedVal}"`);
          continue;
        }
        if (!norm.value) continue;
        mappedVal = norm.value;
      } else if (key === 'placement_strategy') {
        const norm = normalizePlacementStrategyImport(mappedVal);
        if (norm.invalid) {
          errors.push(zh ? `第 ${excelRow} 行上架策略“${mappedVal}”无效` : `Row ${excelRow} invalid placement strategy "${mappedVal}"`);
          continue;
        }
        if (!norm.value) continue;
        mappedVal = norm.value;
      } else if (key === 'ip_rating') {
        mappedVal = mappedVal.toUpperCase();
      }
      obj[key] = mappedVal;
    }
    obj.name = String(obj.name || '').trim();
    if (!obj.name) {
      errors.push(zh ? `第 ${excelRow} 行有数据但缺少机柜名称` : `Row ${excelRow} contains data but has no rack name`);
      continue;
    }
    parsedRows.push({ excelRow, obj });
  }
  if (errors.length > 0) throw new Error(zh ? `导入已中止：${errors.join('；')}` : `Import aborted: ${errors.join('; ')}`);
  if (!parsedRows.length) throw new Error(zh ? '未找到有效的机柜数据' : 'No rack data found in the first sheet');

  // Check duplicate rack names within the same workbook + site reference
  const seenRackKeys = new Map<string, number>();
  const dupErrors: string[] = [];
  for (const { excelRow, obj } of parsedRows) {
    const siteKey = String(obj.site_id || obj.datacenter || '').trim().toLowerCase();
    const key = `${siteKey}::${String(obj.name).trim().toLowerCase()}`;
    const prevRow = seenRackKeys.get(key);
    if (prevRow !== undefined) {
      dupErrors.push(
        zh
          ? `第 ${excelRow} 行与第 ${prevRow} 行机柜名称「${obj.name}」重复`
          : `Row ${excelRow} duplicates rack name "${obj.name}" from row ${prevRow}`,
      );
    } else {
      seenRackKeys.set(key, excelRow);
    }
  }
  if (dupErrors.length > 0) throw new Error(zh ? `导入已中止：${dupErrors.join('；')}` : `Import aborted: ${dupErrors.join('; ')}`);

  let effectiveRackTypes = rackTypes;
  const hasAnyRackTypeName = parsedRows.some(({ obj }) => Boolean(String(obj.rack_type_name || '').trim()));
  if (!rackTypesLoaded || effectiveRackTypes.length === 0) {
    try {
      effectiveRackTypes = await loadRackTypes();
    } catch (dictErr: any) {
      if (hasAnyRackTypeName) {
        throw new Error(zh ? `机柜类型字典加载失败：${dictErr?.message || '请求失败'}` : `Failed to load rack types: ${dictErr?.message || 'request failed'}`);
      }
    }
  }
  const validation = validateImportRackTypes(parsedRows.map(({ excelRow, obj }) => ({ excelRow, rackTypeName: obj.rack_type_name })), effectiveRackTypes, zh);
  if (!validation.valid) {
    throw new Error(zh ? `导入已中止，请修正机柜类型后重试：${validation.errors.join('；')}` : `Import aborted: ${validation.errors.join('; ')}`);
  }
  const siteErrors: string[] = [];
  const mapped: RackImportPayload[] = [];
  for (const { excelRow, obj } of parsedRows) {
    const rawSiteRef = String(obj.site_id || '').trim();
    const rawDcRef = String(obj.datacenter || '').trim();
    const hasHierarchy = ['building', 'floor', 'room'].some((k) => Boolean(String(obj[k] || '').trim()));
    if (hasHierarchy && !rawSiteRef && !rawDcRef) {
      siteErrors.push(zh ? `第 ${excelRow} 行：填写空间层级时必须指定系统已有站点` : `Row ${excelRow}: site is required with space hierarchy`);
      continue;
    }
    if (rawSiteRef) obj.site_id = rawSiteRef; else delete obj.site_id;
    if (rawDcRef) obj.datacenter = rawDcRef; else delete obj.datacenter;
    const rt = validation.matchedByExcelRow.get(excelRow);
    if (rt) {
      obj.rack_type_id = rt.id;
      obj.total_u ??= rt.total_u;
      obj.width_mm ??= rt.width_mm || 600;
      obj.depth_mm ??= rt.depth_mm || 1000;
      if (obj.max_weight_kg === undefined && rt.max_weight_kg !== undefined) obj.max_weight_kg = rt.max_weight_kg;
      obj.power_capacity_watts ??= rt.power_capacity_watts || 0;
      obj.allow_front_rear_mount ??= !(rt.allow_front_rear_mount === false || rt.allow_front_rear_mount === 0);
    }
    delete obj.rack_type_name;
    obj.total_u ??= 42;
    obj.power_capacity_watts ??= 0;
    obj.width_mm ??= 600;
    obj.depth_mm ??= 1000;
    obj.mount_form ||= 'floor_standing';
    if (!obj.rack_code) delete obj.rack_code;
    obj.excel_row = excelRow;
    mapped.push(obj as RackImportPayload);
  }
  if (siteErrors.length > 0) throw new Error(zh ? `导入已中止：${siteErrors.join('；')}` : `Import aborted: ${siteErrors.join('; ')}`);
  onPreviewStage();
  const result = await requestRackImport(true, mapped, zh);
  if (!Array.isArray(result.data) || result.data.length !== mapped.length) {
    throw new Error(zh ? '服务器预览结果不完整，未提交任何更改。请重试。' : 'Incomplete server preview. No changes submitted.');
  }
  const expectedNames = new Map(mapped.map((r) => [r.excel_row, r.name]));
  const rows: RackImportPreviewRow[] = result.data.map((item: any) => {
    const row = Number(item?.row);
    if (!Number.isInteger(row) || expectedNames.get(row) !== String(item?.name || '') || !Array.isArray(item?.created_spaces)) {
      throw new Error(zh ? '服务器预览结果与工作簿行不匹配，未提交任何更改。' : 'Server preview row mismatch.');
    }
    return {
      row,
      name: String(item.name),
      site_name: String(item.site_name || ''),
      location_path: String(item.location_path || ''),
      created_spaces: item.created_spaces.map((p: unknown) => String(p)),
    };
  });
  return { racks: mapped, rows };
}

function drawElevationPanel(
  ctx: CanvasRenderingContext2D,
  layout: RackLayout,
  side: 'front' | 'rear',
  offsetX: number,
  headerH: number,
  uH: number,
  lw: number,
  rw: number,
  zh: boolean,
) {
  const totalU = layout.total_u;
  const panelW = lw + rw + lw;
  const devices = layout.devices.filter(
    (d) => (d.position === side || d.position === 'full_depth') && (d.mount_kind || 'u_mount') === 'u_mount' && d.start_u != null && (d.height_u ?? d.u_height ?? 0) >= 1,
  );
  ctx.fillStyle = '#94a3b8';
  ctx.font = 'bold 13px system-ui, sans-serif';
  ctx.textAlign = 'center';
  ctx.fillText(side === 'front' ? (zh ? '前视图' : 'Front') : (zh ? '后视图' : 'Rear'), offsetX + panelW / 2, headerH - 16);

  ctx.fillStyle = '#1e293b';
  ctx.fillRect(offsetX + lw - 6, headerH - 6, rw + 12, totalU * uH + 12);
  ctx.fillStyle = '#020617';
  ctx.fillRect(offsetX + lw, headerH, rw, totalU * uH);
  const devMap = new Map(devices.map((d) => [d.start_u ?? 1, d]));
  for (let i = 0; i < totalU; i++) {
    const uNumber = totalU - i;
    const y = headerH + i * uH;
    ctx.strokeStyle = '#1e293b';
    ctx.lineWidth = 0.5;
    ctx.beginPath();
    ctx.moveTo(offsetX + lw, y);
    ctx.lineTo(offsetX + lw + rw, y);
    ctx.stroke();
    ctx.textAlign = 'center';
    ctx.font = 'bold 10px monospace';
    ctx.fillStyle = '#475569';
    ctx.fillText(String(uNumber), offsetX + lw / 2, y + uH / 2);
    ctx.fillText(String(uNumber), offsetX + lw + rw + lw / 2, y + uH / 2);
    const device = devMap.get(uNumber);
    if (device) {
      const h = (device.height_u ?? device.u_height ?? 1) * uH;
      const rc = getNormalizedRoleColor(device.device_role, device.name, device.model);
      ctx.fillStyle = rc.bg;
      ctx.fillRect(offsetX + lw + 2, y + 1, rw - 4, h - 2);
      ctx.fillStyle = device.status === 'active' ? '#4ade80' : device.status === 'planned' ? '#fbbf24' : '#ef4444';
      ctx.beginPath();
      ctx.arc(offsetX + lw + 28, y + h / 2, 4, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = '#ffffff';
      ctx.textAlign = 'left';
      ctx.font = 'bold 13px system-ui, sans-serif';
      ctx.fillText(`${device.name}  ${device.vendor} ${device.model}`.trim(), offsetX + lw + 44, y + h / 2);
      ctx.textAlign = 'right';
      ctx.font = 'bold 10px monospace';
      ctx.fillStyle = 'rgba(255,255,255,0.75)';
      ctx.fillText(`${device.height_u ?? device.u_height ?? 1}U`, offsetX + lw + rw - 16, y + h / 2);
    }
  }
}

export function exportRackElevationPng(layout: RackLayout, viewSide: 'front' | 'rear' | 'both', zh: boolean): void {
  const totalU = layout.total_u;
  const sides: Array<'front' | 'rear'> = viewSide === 'both' ? ['front', 'rear'] : [viewSide];
  const scale = 3, uH = 32, lw = 44, rw = 520, panelW = lw + rw + lw, gap = 36, headerH = 88, footerH = 72;
  const totalW = sides.length === 2 ? panelW * 2 + gap : panelW;
  const totalH = headerH + totalU * uH + footerH;
  const canvas = document.createElement('canvas');
  canvas.width = totalW * scale;
  canvas.height = totalH * scale;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  ctx.scale(scale, scale);
  const bgGrad = ctx.createLinearGradient(0, 0, 0, totalH);
  bgGrad.addColorStop(0, '#0f172a');
  bgGrad.addColorStop(1, '#020617');
  ctx.fillStyle = bgGrad;
  ctx.fillRect(0, 0, totalW, totalH);
  ctx.textBaseline = 'middle';
  ctx.textAlign = 'center';
  ctx.fillStyle = '#f8fafc';
  ctx.font = 'bold 20px system-ui, sans-serif';
  const titleSuffix = viewSide === 'both' ? (zh ? '前后视图' : 'Front & Rear') : viewSide === 'rear' ? (zh ? '后视图' : 'Rear') : (zh ? '前视图' : 'Front');
  ctx.fillText(`${layout.name} - ${titleSuffix}`, totalW / 2, 24);
  ctx.fillStyle = '#94a3b8';
  ctx.font = '12px system-ui, sans-serif';
  ctx.fillText(`${layout.datacenter}${layout.room ? ' / ' + layout.room : ''} | ${layout.total_used} / ${totalU}`, totalW / 2, 46);

  sides.forEach((s, idx) => {
    const offsetX = idx * (panelW + gap);
    drawElevationPanel(ctx, layout, s, offsetX, headerH, uH, lw, rw, zh);
  });

  let lx = 20;
  const legendY = headerH + totalU * uH + 26;
  ctx.textAlign = 'left';
  ctx.font = '10px system-ui, sans-serif';
  Object.entries(ROLE_COLORS).slice(0, 7).forEach(([, rc]) => {
    ctx.fillStyle = rc.bg;
    ctx.fillRect(lx, legendY - 5, 10, 10);
    ctx.fillStyle = '#94a3b8';
    const lbl = zh ? rc.labelZh : rc.label;
    ctx.fillText(lbl, lx + 14, legendY);
    lx += ctx.measureText(lbl).width + 26;
  });
  const link = document.createElement('a');
  link.download = `rack-${layout.name}-${viewSide}-${new Date().toISOString().slice(0, 10)}.png`;
  link.href = canvas.toDataURL('image/png');
  link.click();
}
