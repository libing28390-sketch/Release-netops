import React from 'react';
import { AlertCircle, Plus, Trash2 } from 'lucide-react';

// ---------------------------------------------------------------------------
// 1. Lightweight Python Syntax Highlighter (zero external deps, TCE light theme)
// ---------------------------------------------------------------------------
const PY_KEYWORDS = new Set([
  'import', 'from', 'as', 'def', 'return', 'if', 'else', 'elif', 'for', 'in',
  'while', 'try', 'except', 'with', 'True', 'False', 'None', 'and', 'or', 'not',
]);

const PY_TOKEN_RE = /(#.*$)|("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')|\b(\d+(?:\.\d+)?)\b|\b([A-Za-z_][A-Za-z0-9_]*)\b/g;

export function highlightPythonLine(line: string): React.ReactNode {
  if (!line) return ' ';
  const nodes: React.ReactNode[] = [];
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  PY_TOKEN_RE.lastIndex = 0;

  while ((match = PY_TOKEN_RE.exec(line)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(line.slice(lastIndex, match.index));
    }
    const [full, comment, str, num, ident] = match;
    if (comment) {
      nodes.push(<span key={match.index} className="text-[#86909C] italic">{comment}</span>);
    } else if (str) {
      nodes.push(<span key={match.index} className="text-[#059669]">{str}</span>);
    } else if (num) {
      nodes.push(<span key={match.index} className="text-[#D97706]">{num}</span>);
    } else if (ident) {
      if (PY_KEYWORDS.has(ident)) {
        nodes.push(<span key={match.index} className="font-semibold text-[#0052D9]">{ident}</span>);
      } else if (ident === 'print' || ident === 'NexoraOpenClient') {
        nodes.push(<span key={match.index} className="text-[#7C3AED]">{ident}</span>);
      } else {
        nodes.push(ident);
      }
    } else {
      nodes.push(full);
    }
    lastIndex = match.index + full.length;
  }

  if (lastIndex < line.length) {
    nodes.push(line.slice(lastIndex));
  }
  return nodes;
}

// ---------------------------------------------------------------------------
// 2. Lightweight JSON Syntax Highlighter (TCE light theme)
// ---------------------------------------------------------------------------
const JSON_TOKEN_RE = /("(?:\\.|[^"\\])*")(\s*:)?|\b(true|false|null)\b|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/g;

export const HighlightedJson: React.FC<{ text: string; className?: string; 'data-testid'?: string }> = ({
  text,
  className = '',
  'data-testid': testId,
}) => {
  const lines = (text || '').split('\n');
  return (
    <pre className={`overflow-auto font-mono text-[11px] leading-5 ${className}`}>
      <code data-testid={testId}>
        {lines.map((line, lineIdx) => {
          const nodes: React.ReactNode[] = [];
          let last = 0;
          let m: RegExpExecArray | null;
          JSON_TOKEN_RE.lastIndex = 0;
          while ((m = JSON_TOKEN_RE.exec(line)) !== null) {
            if (m.index > last) nodes.push(line.slice(last, m.index));
            const [, str, colon, kw, num] = m;
            if (str && colon) {
              nodes.push(<span key={m.index} className="text-[#0052D9]">{str}</span>);
              nodes.push(colon);
            } else if (str) {
              nodes.push(<span key={m.index} className="text-[#059669]">{str}</span>);
            } else if (kw) {
              nodes.push(<span key={m.index} className="font-semibold text-[#7C3AED]">{kw}</span>);
            } else if (num) {
              nodes.push(<span key={m.index} className="text-[#D97706]">{num}</span>);
            }
            last = m.index + m[0].length;
          }
          if (last < line.length) nodes.push(line.slice(last));
          return (
            <div key={lineIdx}>{nodes.length ? nodes : ' '}</div>
          );
        })}
      </code>
    </pre>
  );
};

// ---------------------------------------------------------------------------
// 3. Chinese Error Diagnosis (API Doctor style)
// ---------------------------------------------------------------------------
const ERROR_DIAGNOSIS_MAP: Record<string, { title: string; fix: string }> = {
  INVALID_API_KEY: { title: 'API Key 无效或格式错误', fix: '请检查密钥是否完整（须以 nxk_live_ 开头），或留空由系统自动签发临时密钥。' },
  API_KEY_REVOKED: { title: 'API Key 已被删除或失效', fix: '请在「API 客户端」重新创建客户端或轮换密钥。' },
  INSUFFICIENT_SCOPE: { title: '当前密钥权限不足', fix: '请在「API 客户端」为该密钥勾选对应权限（如资产写入/资产删除），或留空使用管理员临时密钥。' },
  SITE_ACCESS_DENIED: { title: '超出当前密钥允许访问的站点范围', fix: '请检查该客户端的「限定访问站点」配置，或改用有该站点权限的密钥。' },
  ASSET_NOT_FOUND: { title: '未找到目标资产', fix: '请核对主机名 / 管理 IP 是否正确，或点「从平台选择」直接选取现有设备。' },
  SITE_NOT_FOUND: { title: '未找到目标站点', fix: '请核对站点编码或站点名称是否正确，或先通过「查询站点列表」确认。' },
  RACK_NOT_FOUND: { title: '未找到目标机柜', fix: '请核对机柜编码或名称是否正确。' },
  TAG_NOT_FOUND: { title: '未找到目标标签', fix: '请先创建标签，或在「更多可选参数」中将「自动创建标签」设为是。' },
  SITE_IN_USE: { title: '该站点下仍有机柜或资产，禁止直接删除', fix: '请先删除或迁移该站点下的机柜与资产，再删除空站点。' },
  RACK_IN_USE: { title: '该机柜下仍有资产，禁止直接删除', fix: '请先将机柜内的设备下架或迁移到其他机柜，再删除空机柜。' },
  ASSET_IDENTITY_CONFLICT: { title: '设备标识冲突（主机名 / 管理 IP / 外部 ID 已存在）', fix: '若要更新已有设备，请改用「创建或更新资产」接口或修改冲突字段。' },
  VERSION_CONFLICT: { title: '版本校验不匹配（If-Match ETag 过期）', fix: '请清空 If-Match 请求头后重新点击「发起调用」，系统会自动获取最新 ETag。' },
  FIELD_NOT_WRITABLE: { title: '包含未授权修改的字段', fix: '请在「API 客户端」的高级设置中将该字段加入「允许修改的资产字段」白名单。' },
  VALIDATION_ERROR: { title: '请求参数格式校验未通过', fix: '请展开下方 JSON 中的 details 查看具体出错字段及原因。' },
  BAD_REQUEST: { title: '请求参数格式或过滤字段不合法', fix: '请检查 filter / fields 拼写及 Idempotency-Key 格式。' },
  RATE_LIMIT_EXCEEDED: { title: '触发每分钟调用频率限制', fix: '请稍等数秒后重试（参考响应头 Retry-After），或在「API 客户端」调高每分钟限流值。' },
  ACTIVE_JOB_QUOTA_EXCEEDED: { title: '同时进行的批量导入任务达到上限', fix: '请等待当前排队中的导入任务完成后再提交新批次。' },
};

export function diagnoseApiError(status?: number, bodyText?: string): { title: string; fix: string } | null {
  if (!status || status < 400) return null;
  let code = '';
  try {
    const parsed = JSON.parse(bodyText || '{}') as { code?: string };
    if (typeof parsed.code === 'string') code = parsed.code;
  } catch {
    // non-JSON response
  }
  if (code && ERROR_DIAGNOSIS_MAP[code]) return ERROR_DIAGNOSIS_MAP[code];
  if (status === 401) return ERROR_DIAGNOSIS_MAP.INVALID_API_KEY;
  if (status === 403) return ERROR_DIAGNOSIS_MAP.INSUFFICIENT_SCOPE;
  if (status === 404) return { title: '目标资源不存在', fix: '请核对输入的名称、编码或 IP 是否正确。' };
  if (status === 409) return { title: '数据冲突', fix: '目标记录已存在或仍被其他资源引用，请按下方详情处理。' };
  if (status === 422) return ERROR_DIAGNOSIS_MAP.VALIDATION_ERROR;
  if (status === 429) return ERROR_DIAGNOSIS_MAP.RATE_LIMIT_EXCEEDED;
  if (status >= 500) return { title: '服务端处理异常', fix: '请检查后端服务日志并保留响应中的 request_id 排查。' };
  return null;
}

export const ErrorDiagnosisBanner: React.FC<{ status?: number; bodyText?: string }> = ({ status, bodyText }) => {
  const diag = diagnoseApiError(status, bodyText);
  if (!diag) return null;
  return (
    <div className="flex items-start gap-2 rounded-[2px] border border-rose-200 bg-rose-50/80 px-3 py-2 text-[12px] leading-5">
      <AlertCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
      <div className="min-w-0">
        <div className="font-semibold text-rose-800">诊断建议：{diag.title}</div>
        <div className="text-rose-700">{diag.fix}</div>
      </div>
    </div>
  );
};

// ---------------------------------------------------------------------------
// 4. Visual Row Editor for Batch Import `items`
// ---------------------------------------------------------------------------
interface BatchColDef {
  key: string;
  label: string;
  placeholder: string;
  type?: 'text' | 'number' | 'select';
  options?: Array<{ value: string; label: string }>;
}

const BATCH_COLUMNS: Record<string, BatchColDef[]> = {
  '/sites/batch-upsert': [
    { key: 'site_code', label: '站点编码 *', placeholder: '如 DC-BJ-01' },
    { key: 'site_name', label: '站点名称 *', placeholder: '如 北京一区机房' },
    { key: 'city', label: '城市', placeholder: '如 北京' },
    { key: 'external_id', label: '外部 ID *', placeholder: '如 cmdb-site-01' },
  ],
  '/racks/batch-upsert': [
    { key: 'site_code', label: '所属站点编码 *', placeholder: '如 DC-SH-01' },
    { key: 'rack_code', label: '机柜编码 *', placeholder: '如 B-01' },
    { key: 'rack_name', label: '机柜名称 *', placeholder: '如 接入柜 B01' },
    { key: 'total_u', label: '总 U 数', placeholder: '42', type: 'number' },
    { key: 'external_id', label: '外部 ID *', placeholder: '如 cmdb-rack-b01' },
  ],
  '/tags/batch-upsert': [
    { key: 'category', label: '标签分类 *', placeholder: '如 monitor / role' },
    { key: 'code', label: '标签编码 *', placeholder: '如 zabbix-synced' },
    { key: 'label_zh', label: '中文名', placeholder: '如 已同步至Zabbix' },
    { key: 'label', label: '英文名 *', placeholder: '如 Zabbix Synced' },
  ],
  '/assets/batch-upsert': [
    { key: 'hostname', label: '主机名 *', placeholder: '如 sh-dc1-tor-sw03' },
    { key: 'management_ip', label: '管理 IP *', placeholder: '如 198.51.100.21' },
    {
      key: 'asset_type',
      label: '资产类型',
      placeholder: 'network_device',
      type: 'select',
      options: [
        { value: 'network_device', label: '网络设备' },
        { value: 'server', label: '服务器' },
        { value: 'storage', label: '存储设备' },
        { value: 'security', label: '安全设备' },
        { value: 'power', label: '电源/UPS' },
        { value: 'optical', label: '光传输/ODF' },
        { value: 'other', label: '其他' },
      ],
    },
    {
      key: 'vendor',
      label: '厂商',
      placeholder: 'huawei',
      type: 'select',
      options: [
        { value: '', label: '-- 请选择厂商 --' },
        { value: 'huawei', label: '华为 (huawei)' },
        { value: 'h3c', label: '华三 (h3c)' },
        { value: 'cisco', label: '思科 (cisco)' },
        { value: 'ruijie', label: '锐捷 (ruijie)' },
        { value: 'juniper', label: 'Juniper (juniper)' },
        { value: 'arista', label: 'Arista (arista)' },
        { value: 'fortinet', label: '飞塔 (fortinet)' },
        { value: 'paloalto', label: 'Palo Alto (paloalto)' },
        { value: 'hillstone', label: '山石网科 (hillstone)' },
        { value: 'sangfor', label: '深信服 (sangfor)' },
        { value: 'dell', label: '戴尔 (dell)' },
        { value: 'hpe', label: '惠普 (hpe)' },
        { value: 'lenovo', label: '联想 (lenovo)' },
        { value: 'inspur', label: '浪潮 (inspur)' },
        { value: 'generic', label: '通用 (generic)' },
      ],
    },
    { key: 'model', label: '型号', placeholder: '如 CE6865-48S8CQ-EI' },
    { key: 'site_code', label: '站点编码', placeholder: '如 DC-SH-01' },
    { key: 'external_id', label: '外部 ID *', placeholder: '如 cmdb-net-2001' },
  ],
};

export const BatchItemsEditor: React.FC<{
  rawPath: string;
  value: string;
  onChange: (nextJson: string) => void;
}> = ({ rawPath, value, onChange }) => {
  const cols = BATCH_COLUMNS[rawPath];
  if (!cols) return null;

  let rows: Array<Record<string, unknown>> | null = null;
  try {
    const parsed = JSON.parse(value || '[]');
    if (Array.isArray(parsed)) rows = parsed as Array<Record<string, unknown>>;
  } catch {
    rows = null;
  }

  if (!rows) {
    return (
      <div className="space-y-1">
        <div className="text-[11px] text-amber-700">当前 items JSON 格式不合法，已回退为文本编辑：</div>
        <textarea
          rows={7}
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className="w-full rounded-[2px] border border-[#D9D9D9] bg-white p-2 font-mono text-[11px] text-[#1D2129] outline-none focus:border-[#0052D9]"
        />
      </div>
    );
  }

  const emit = (nextRows: Array<Record<string, unknown>>) => {
    const numbered = nextRows.map((r, idx) => ({ ...r, row: idx + 1 }));
    onChange(JSON.stringify(numbered, null, 2));
  };

  const updateCell = (idx: number, key: string, rawVal: string, isNum?: boolean) => {
    const next = rows!.map((r, i) => {
      if (i !== idx) return r;
      const copy = { ...r };
      if (rawVal === '') delete copy[key];
      else copy[key] = isNum ? Number.parseInt(rawVal, 10) || 42 : rawVal;
      return copy;
    });
    emit(next);
  };

  const addRow = () => {
    const blank: Record<string, unknown> = { row: rows!.length + 1 };
    if (rawPath === '/assets/batch-upsert') blank.asset_type = 'network_device';
    if (rawPath === '/racks/batch-upsert') blank.total_u = 42;
    emit([...rows!, blank]);
  };

  const removeRow = (idx: number) => {
    emit(rows!.filter((_, i) => i !== idx));
  };

  return (
    <div className="border-l-2 border-[#E5E7EB] pl-3">
      <div className="space-y-3">
        {rows.map((row, idx) => (
          <div key={idx} className="flex items-start gap-2.5">
            <span className="mt-2 w-4 shrink-0 text-right font-mono text-[12px] text-[#4E5969]">{idx + 1}</span>
            <div className="min-w-0 flex-1 rounded-[2px] bg-[#F5F7FA] p-3">
              {rows!.length > 1 && (
                <div className="mb-1.5 flex justify-end">
                  <button
                    type="button"
                    onClick={() => removeRow(idx)}
                    className="inline-flex items-center gap-0.5 text-[11px] text-[#86909C] hover:text-rose-600"
                  >
                    <Trash2 className="h-3 w-3" />删除
                  </button>
                </div>
              )}
              <div className="space-y-2.5">
                {cols.map((col) => {
                  const cellVal = row[col.key] == null ? '' : String(row[col.key]);
                  return (
                    <div key={col.key} className="space-y-1">
                      <label className="block text-[12px] text-[#4E5969]">{col.label}</label>
                      {col.type === 'select' && col.options ? (
                        <select
                          value={cellVal}
                          onChange={(e) => updateCell(idx, col.key, e.target.value)}
                          className="h-8 w-full rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#1D2129] outline-none focus:border-[#0052D9]"
                        >
                          {col.options.map((opt) => (
                            <option key={opt.value} value={opt.value}>{opt.label}</option>
                          ))}
                        </select>
                      ) : (
                        <input
                          type={col.type === 'number' ? 'number' : 'text'}
                          value={cellVal}
                          placeholder={col.placeholder}
                          onChange={(e) => updateCell(idx, col.key, e.target.value, col.type === 'number')}
                          className="h-8 w-full rounded-[2px] border border-[#D9D9D9] bg-white px-2.5 text-[12px] text-[#1D2129] outline-none placeholder:text-[#B0B7C3] focus:border-[#0052D9]"
                        />
                      )}
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
        ))}
      </div>
      <button
        type="button"
        onClick={addRow}
        className="mt-2.5 ml-6 inline-flex items-center gap-1 text-[12px] font-medium text-[#0052D9] hover:underline"
      >
        <Plus className="h-3.5 w-3.5" />
        添加
      </button>
    </div>
  );
};
