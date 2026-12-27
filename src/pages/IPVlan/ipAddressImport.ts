export type ImportFieldKey =
  | 'address'
  | 'info_point'
  | 'department'
  | 'owner'
  | 'hostname'
  | 'interface_name'
  | 'mac_address'
  | 'description';

export interface ImportFieldDef {
  key: ImportFieldKey;
  zh: string;
  en: string;
  required?: boolean;
  aliases: readonly string[];
}

export const MAX_IMPORT_FILE_BYTES = 5 * 1024 * 1024;
export const MAX_IMPORT_ROWS = 2000;

export const IMPORT_FIELD_DEFS: readonly ImportFieldDef[] = [
  {
    key: 'address',
    zh: 'IP 地址',
    en: 'IP Address',
    required: true,
    aliases: ['ip', 'ip地址', 'ipaddress', 'address', 'ipaddr', '主机ip', '终端ip', 'ipv4', 'ipv6'],
  },
  {
    key: 'info_point',
    zh: '座位号 / 信息点号',
    en: 'Seat / Info Point',
    aliases: ['座位号', '座位', '信息点', '信息点号', '点位', '点位号', '工位', '工位号', 'seat', 'infopoint', 'info_point', 'portno'],
  },
  {
    key: 'department',
    zh: '部门',
    en: 'Department',
    aliases: ['部门', '部门编号', '科室', '所属部门', 'department', 'dept'],
  },
  {
    key: 'owner',
    zh: '使用人 / 姓名',
    en: 'Owner / Name',
    aliases: ['姓名', '使用人', '责任人', '联系人', '归属人', '用户', 'owner', 'user', 'username', 'name'],
  },
  {
    key: 'hostname',
    zh: '主机名',
    en: 'Hostname',
    aliases: ['主机名', '设备名', '电脑名', '终端名', 'hostname', 'host'],
  },
  {
    key: 'interface_name',
    zh: '接口',
    en: 'Interface',
    aliases: ['接口', '端口', '接口名', '交换机端口', 'interface', 'interfacename', 'port', 'switchport'],
  },
  {
    key: 'mac_address',
    zh: 'MAC 地址',
    en: 'MAC Address',
    aliases: ['mac', 'mac地址', 'macaddress', '物理地址'],
  },
  {
    key: 'description',
    zh: '备注',
    en: 'Notes',
    aliases: ['备注', '说明', '描述', '备注说明', 'description', 'note', 'notes', 'remark', 'remarks'],
  },
];

export type ImportColumnMapping = Record<ImportFieldKey, number | null>;

export interface ParsedSheetColumn {
  index: number;
  label: string;
}

export interface ParsedSheetDataRow {
  rowNumber: number; // 1-based Excel row number
  cells: string[];
}

export interface ParsedSpreadsheet {
  headerRowNumber: number;
  columns: ParsedSheetColumn[];
  dataRows: ParsedSheetDataRow[];
  mapping: ImportColumnMapping;
}

export interface BatchImportRowPayload {
  row_number: number;
  address: string;
  info_point?: string;
  department?: string;
  owner?: string;
  hostname?: string;
  interface_name?: string;
  mac_address?: string;
  description?: string;
}

export interface BatchImportSummary {
  total: number;
  updated: number;
  created: number;
  unchanged: number;
  not_found: number;
  ambiguous: number;
  duplicate: number;
  forbidden: number;
  invalid: number;
  failed: number;
}

export interface BatchImportResultItem {
  row_number: number;
  address: string;
  status: string;
  prefix?: string;
  id?: string;
  changed_fields?: string[];
  message: string;
}

export interface BatchImportResponse {
  dry_run: boolean;
  prefix_id: string;
  create_missing: boolean;
  summary: BatchImportSummary;
  results: BatchImportResultItem[];
}

const normalizeHeaderToken = (value: string): string =>
  value.toLowerCase().replace(/[\s_\-:/（）()【】\[\]*·]/g, '');

export function cellValueToCleanString(value: unknown): string {
  if (value === null || value === undefined) return '';
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) return '';
    return Number.isInteger(value) ? String(value) : String(value).replace(/\.0+$/, '');
  }
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  return String(value).trim();
}

export function createEmptyMapping(): ImportColumnMapping {
  return {
    address: null,
    info_point: null,
    department: null,
    owner: null,
    hostname: null,
    interface_name: null,
    mac_address: null,
    description: null,
  };
}

function matchHeaderAliases(headerText: string, usedFields: Set<ImportFieldKey>): ImportFieldKey | null {
  const token = normalizeHeaderToken(headerText);
  if (!token) return null;
  for (const def of IMPORT_FIELD_DEFS) {
    if (usedFields.has(def.key)) continue;
    if (def.aliases.some(alias => normalizeHeaderToken(alias) === token)) {
      return def.key;
    }
  }
  for (const def of IMPORT_FIELD_DEFS) {
    if (usedFields.has(def.key)) continue;
    if (def.aliases.some(alias => {
      const a = normalizeHeaderToken(alias);
      return a.length >= 2 && token.includes(a);
    })) {
      return def.key;
    }
  }
  return null;
}

function autoMapHeaders(headers: string[]): { mapping: ImportColumnMapping; matchCount: number } {
  const mapping = createEmptyMapping();
  const usedFields = new Set<ImportFieldKey>();
  let matchCount = 0;
  headers.forEach((h, colIdx) => {
    const matched = matchHeaderAliases(h, usedFields);
    if (matched) {
      mapping[matched] = colIdx;
      usedFields.add(matched);
      matchCount += 1;
    }
  });
  return { mapping, matchCount };
}

export function parseSpreadsheetMatrix(matrix: unknown[][], zh = true): ParsedSpreadsheet {
  const nonEmptyRows: { rowNumber: number; cells: string[] }[] = [];
  let maxCols = 0;
  for (let i = 0; i < matrix.length; i += 1) {
    const rawRow = Array.isArray(matrix[i]) ? matrix[i] : [];
    const cells = rawRow.map(cellValueToCleanString);
    if (cells.some(c => c !== '')) {
      nonEmptyRows.push({ rowNumber: i + 1, cells });
      if (cells.length > maxCols) maxCols = cells.length;
    }
  }
  if (nonEmptyRows.length === 0) {
    return { headerRowNumber: 1, columns: [], dataRows: [], mapping: createEmptyMapping() };
  }

  let bestPos = 0;
  let bestScore = -1;
  let bestMapping = createEmptyMapping();
  const scanLimit = Math.min(nonEmptyRows.length, 8);
  for (let pos = 0; pos < scanLimit; pos += 1) {
    const { mapping, matchCount } = autoMapHeaders(nonEmptyRows[pos].cells);
    const hasIp = mapping.address !== null ? 2 : 0;
    const score = matchCount + hasIp;
    if (score > bestScore) {
      bestScore = score;
      bestPos = pos;
      bestMapping = mapping;
    }
  }

  const headerRow = nonEmptyRows[bestPos];
  const columns: ParsedSheetColumn[] = [];
  for (let c = 0; c < maxCols; c += 1) {
    const label = headerRow.cells[c] || (zh ? `第 ${c + 1} 列` : `Col ${c + 1}`);
    columns.push({ index: c, label });
  }

  const dataRows = nonEmptyRows.slice(bestPos + 1).map(row => ({
    rowNumber: row.rowNumber,
    cells: Array.from({ length: maxCols }, (_, c) => row.cells[c] || ''),
  }));

  return {
    headerRowNumber: headerRow.rowNumber,
    columns,
    dataRows,
    mapping: bestMapping,
  };
}

export function buildImportPayloadRows(
  dataRows: ParsedSheetDataRow[],
  mapping: ImportColumnMapping,
  maxRows = MAX_IMPORT_ROWS,
  zh = true,
): { rows: BatchImportRowPayload[]; error?: string } {
  if (mapping.address === null) {
    return { rows: [] };
  }
  const rows: BatchImportRowPayload[] = [];
  for (const row of dataRows) {
    const payload: BatchImportRowPayload = {
      row_number: row.rowNumber,
      address: row.cells[mapping.address] || '',
    };
    let hasAnyValue = Boolean(payload.address);
    for (const def of IMPORT_FIELD_DEFS) {
      if (def.key === 'address') continue;
      const colIdx = mapping[def.key];
      if (colIdx === null) continue;
      const value = row.cells[colIdx] || '';
      payload[def.key] = value;
      if (value) hasAnyValue = true;
    }
    if (!hasAnyValue) continue;
    rows.push(payload);
    if (rows.length > maxRows) {
      return {
        rows: [],
        error: zh
          ? `单次最多导入 ${maxRows} 行，请拆分文件后再试。`
          : `At most ${maxRows} rows can be imported at once. Split the file and retry.`,
      };
    }
  }
  return { rows };
}

export async function readSpreadsheetFile(
  file: File,
  zh = true,
  preferredSheet?: string,
): Promise<{ sheetNames: string[]; activeSheet: string; parsed: ParsedSpreadsheet }> {
  if (file.size > MAX_IMPORT_FILE_BYTES) {
    throw new Error(zh ? '文件超过 5 MB 上限，请拆分后上传。' : 'File exceeds the 5 MB limit.');
  }
  const XLSX = await import('xlsx');
  const buf = await file.arrayBuffer();
  const isCsv = file.name.toLowerCase().endsWith('.csv');
  const wb = isCsv
    ? XLSX.read(new TextDecoder('utf-8').decode(new Uint8Array(buf)), { type: 'string' })
    : XLSX.read(new Uint8Array(buf), { type: 'array' });
  const sheetNames = wb.SheetNames || [];
  if (sheetNames.length === 0) {
    throw new Error(zh ? '未在文件中找到工作表。' : 'No worksheet found in the uploaded file.');
  }
  const activeSheet = preferredSheet && sheetNames.includes(preferredSheet) ? preferredSheet : sheetNames[0];
  const ws = wb.Sheets[activeSheet];
  const matrix = XLSX.utils.sheet_to_json<unknown[]>(ws, { header: 1, raw: true, defval: '' });
  return {
    sheetNames,
    activeSheet,
    parsed: parseSpreadsheetMatrix(matrix, zh),
  };
}

export async function downloadIpImportTemplate(zh: boolean): Promise<void> {
  const XLSX = await import('xlsx');
  const headers = zh
    ? ['IP地址', '座位号', '部门', '姓名', '主机名', '接口', 'MAC地址', '备注']
    : ['IP Address', 'Seat', 'Department', 'Owner', 'Hostname', 'Interface', 'MAC Address', 'Notes'];
  const sample = zh
    ? ['10.0.0.10', '99', '809', '文煜', 'pc-99', 'GigabitEthernet0/0/1', '', '示例行（导入前请替换或删除）']
    : ['10.0.0.10', '99', '809', 'Alice', 'pc-99', 'GigabitEthernet0/0/1', '', 'Sample row (replace before import)'];
  const ws = XLSX.utils.aoa_to_sheet([headers, sample]);
  const range = ws['!ref'] ? XLSX.utils.decode_range(ws['!ref']) : null;
  if (range) {
    for (let r = range.s.r; r <= range.e.r; r += 1) {
      for (let c = range.s.c; c <= range.e.c; c += 1) {
        const ref = XLSX.utils.encode_cell({ r, c });
        if (ws[ref]) {
          ws[ref].t = 's';
          ws[ref].z = '@';
        }
      }
    }
  }
  ws['!cols'] = [16, 12, 12, 12, 16, 22, 18, 28].map(wch => ({ wch }));
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(wb, ws, zh ? 'IP台账回填' : 'IP Import');
  XLSX.writeFile(wb, zh ? 'IP地址批量导入模板.xlsx' : 'ipam_address_import_template.xlsx');
}
