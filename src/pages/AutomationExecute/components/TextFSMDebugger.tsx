import React, { useState, useEffect, useRef } from 'react';
import { useEscapeClose } from '../../../hooks/useEscapeClose';
import { useFocusTrap } from '../../../hooks/useFocusTrap';
import { TableExportMenu } from '../../../components/ui/TableExportMenu';
import { useIsMobile } from '../../../hooks/useIsMobile';

interface TextFSMDebuggerProps { isOpen: boolean; onClose: () => void; platform: string; command: string; sampleOutput: string; actionCode?: string; onSaveSuccess: () => void;}

export const TextFSMDebugger: React.FC<TextFSMDebuggerProps> = ({isOpen, onClose, platform, command, sampleOutput, actionCode, onSaveSuccess,}) => {
  const isMobile = useIsMobile();
  const [mobileTab, setMobileTab] = useState<'raw' | 'template' | 'result'>('template');
  const dialogRef = useRef<HTMLDivElement>(null);
  useEscapeClose(isOpen, onClose);
  useFocusTrap(dialogRef, isOpen);
  const [templateContent, setTemplateContent] = useState('');
  const [sampleText, setSampleText] = useState(sampleOutput || '');
  const [records, setRecords] = useState<any[]>([]);
  const [fields, setFields] = useState<string[]>([]);
  const [selectedFields, setSelectedFields] = useState<string[]>([]);
  const [loading, setLoading] = useState(false);
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [conflictInfo, setConflictInfo] = useState<{ filename: string; contentHash: string | null; source: string | null } | null>(null);
  const [statusMsg, setStatusMsg] = useState({ type: '', text: '' });
  const previewTableRef = useRef<HTMLTableElement>(null);
  const genReqIdRef = useRef(0);
  const saveTimerRef = useRef<number | null>(null);
  const token = localStorage.getItem('netops_token') || '';
  useEffect(() => {
    return () => {
      genReqIdRef.current += 1;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
    };
  }, []);
  // Reset sample and generate initial template when open
  useEffect(() => {
    if (isOpen) {
      genReqIdRef.current += 1;
      if (saveTimerRef.current !== null) {
        window.clearTimeout(saveTimerRef.current);
        saveTimerRef.current = null;
      }
      setConflictInfo(null);
      setMobileTab('template');
      setSampleText(sampleOutput || '');
      setRecords([]);
      setFields([]);
      setSelectedFields([]);
      setStatusMsg({ type: '', text: '' });
      if (sampleOutput) {
        void handleAutoGenerate(sampleOutput);
      } else {
        setTemplateContent('');
      }
    }
    return () => {
      genReqIdRef.current += 1;
    };
  }, [isOpen, sampleOutput, platform, command, actionCode]);
  const handleAutoGenerate = async (sampleData: string) => {
    const reqId = ++genReqIdRef.current;
    setLoading(true);
    try {
      const res = await fetch('/api/textfsm/ai-generate', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({
          sample_output: sampleData,
          platform,
          command,
          action_code: actionCode || undefined,
          use_ai: true,
        }),
      });
      const data = await res.json();
      if (reqId !== genReqIdRef.current) return;
      if (data.success && data.data?.content) {
        setTemplateContent(data.data.content);
        const generatedRecords = data.data.records || [];
        setRecords(generatedRecords);
        const generatedFields = data.data.fields || data.data.columns || [];
        setFields(generatedFields);
        setSelectedFields(generatedFields);
        const matchRatePct = Math.round((data.data.match_rate || 0) * 100);
        const modeLabel = data.data.generator_mode === 'ai' ? 'AI 智能生成' : '规则引擎生成';
        const contractInfo = data.data.contract_validation
          ? (data.data.contract_validation.passed ? ' · 字段契约通过' : ` · ${data.data.contract_validation.message}`)
          : '';
        const warningSuffix = data.data.warnings?.length > 0 ? ` (警告: ${data.data.warnings[0]})` : '';
        setStatusMsg({
          type: data.data.sandbox_valid === false ? 'error' : 'success',
          text: `${modeLabel}完成！匹配率: ${matchRatePct}% (成功匹配 ${data.data.matched_rows || 0}/${data.data.candidate_rows || 0} 行)${contractInfo}${warningSuffix}`
        });
      } else {
        setStatusMsg({ type: 'error', text: data.detail || data.message || '自动分析失败' });
      }
    } catch (err: any) {
      if (reqId !== genReqIdRef.current) return;
      setStatusMsg({ type: 'error', text: err.message || '网络连接失败' });
    } finally {
      if (reqId === genReqIdRef.current) setLoading(false);
    }
  };
  const handleTestParse = async () => {
    if (!templateContent.trim()) {
      setStatusMsg({ type: 'warning', text: '模板内容不能为空' });
      return;
    }
    if (!sampleText.trim()) {
      setStatusMsg({ type: 'warning', text: '样本输出内容不能为空' });
      return;
    }
    setTesting(true);
    setStatusMsg({ type: '', text: '' });
    try {
      const res = await fetch('/api/textfsm/test', {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ content: templateContent, sample_output: sampleText, action_code: actionCode || undefined }),
      });
      const data = await res.json();
      if (data.success && data.data) {
        setRecords(data.data.records || []);
        setFields(data.data.fields || []);
        setSelectedFields(data.data.fields || []);
        const contractText = data.data.contract_validation
          ? (data.data.contract_validation.passed ? '（字段契约校验通过）' : `（${data.data.contract_validation.message}）`)
          : '';
        setStatusMsg({ type: 'success', text: `解析测试成功，共匹配到 ${data.data.count} 条记录！${contractText}` });
      } else {
        setRecords([]);
        setFields([]);
        setSelectedFields([]);
        setStatusMsg({ type: 'error', text: data.message || '模板匹配失败，请检查规则' });
      }
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: err.message || '解析测试异常' });
    } finally {
      setTesting(false);
    }
  };
  const handleSaveTemplate = async () => {
    if (!templateContent.trim()) {
      setStatusMsg({ type: 'warning', text: '模板内容不可为空' });
      return;
    }
    setSaving(true);
    try {
      const url = conflictInfo
        ? `/api/textfsm/templates/${encodeURIComponent(conflictInfo.filename)}`
        : '/api/textfsm/templates';
      const method = conflictInfo ? 'PUT' : 'POST';
      const payload = conflictInfo
        ? {
            action_code: actionCode || undefined,
            content: templateContent,
            ...(conflictInfo.contentHash ? { expected_hash: conflictInfo.contentHash } : {}),
            ...(conflictInfo.source ? { expected_source: conflictInfo.source } : {}),
          }
        : { platform: platform, command: command, action_code: actionCode || undefined, content: templateContent };
      const res = await fetch(url, {
        method,
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify(payload),
      });
      const data = await res.json();
      if (res.status === 409 && !conflictInfo) {
        const sanitizedCmd = command.trim().toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
        const candidateFilename = `${platform.trim().toLowerCase()}_${sanitizedCmd}.textfsm`;
        try {
          const existingRes = await fetch(`/api/textfsm/templates/${encodeURIComponent(candidateFilename)}`, {
            headers: { Authorization: `Bearer ${token}` },
          });
          const existingJson = await existingRes.json();
          if (existingRes.ok && existingJson?.data?.filename) {
            setConflictInfo({
              filename: String(existingJson.data.filename),
              contentHash: typeof existingJson.data.content_hash === 'string' ? existingJson.data.content_hash : null,
              source: typeof existingJson.data.source === 'string' ? existingJson.data.source : null,
            });
            setStatusMsg({
              type: 'warning',
              text: `已存在同名模板 (${existingJson.data.filename})；再次点击「覆盖更新现有模板」将以自定义覆盖方式保存。`,
            });
            return;
          }
        } catch {
          // Fall through to generic conflict message below
        }
        setStatusMsg({ type: 'error', text: data.detail || data.message || '已存在同名模板，保存冲突（409）' });
        return;
      }
      if (data.success) {
        setConflictInfo(null);
        setStatusMsg({ type: 'success', text: '自定义解析模板保存并热加载成功！正在应用中...' });
        if (saveTimerRef.current !== null) window.clearTimeout(saveTimerRef.current);
        saveTimerRef.current = window.setTimeout(() => {
          saveTimerRef.current = null;
          onSaveSuccess();
          onClose();
        }, 1200);
      } else {
        setStatusMsg({ type: 'error', text: data.detail || data.message || '保存失败' });
      }
    } catch (err: any) {
      setStatusMsg({ type: 'error', text: err.message || '网络连接异常' });
    } finally {
      setSaving(false);
    }
  };
  if (!isOpen) return null;
  const mobileTabs: Array<{ id: 'raw' | 'template' | 'result'; label: string }> = [
    { id: 'raw', label: '原始输出' },
    { id: 'template', label: '模板' },
    { id: 'result', label: records.length > 0 ? `解析结果 (${records.length})` : '解析结果' },
  ];
  const renderTemplateEditor = (compact: boolean) => (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
        <span className="text-sm font-semibold text-white/80">TextFSM 规则文件</span>
        <button
          type="button"
          onClick={() => handleAutoGenerate(sampleText)}
          disabled={loading || !sampleText}
          className="text-xs text-indigo-400 hover:text-indigo-300 disabled:opacity-50"
        >
          {loading ? '分析中...' : '💡 重新自动生成规则'}
        </button>
      </div>
      <textarea
        value={templateContent}
        onChange={(e) => setTemplateContent(e.target.value)}
        placeholder="# Enter TextFSM rules here"
        className={`${compact ? 'flex-1 min-h-[260px]' : 'h-64'} w-full rounded-xl border border-white/10 bg-black/40 p-3 sm:p-4 font-mono text-xs text-indigo-200 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500`}
      />
    </>
  );
  const renderRawOutputEditor = () => (
    <>
      <span className={`text-sm font-semibold text-white/80 mb-2 ${isMobile ? '' : 'mt-5'}`}>命令回显样本 (Raw Output)</span>
      <textarea
        value={sampleText}
        onChange={(e) => setSampleText(e.target.value)}
        placeholder="Paste device response here"
        className="flex-1 min-h-[200px] w-full rounded-xl border border-white/10 bg-black/40 p-3 sm:p-4 font-mono text-xs text-white/70 focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
      />
    </>
  );
  const renderParsedResults = () => (
    <>
      <div className="flex flex-wrap items-center justify-between gap-2 mb-4">
        <span className="text-sm font-semibold text-white/80">解析预览结果</span>
        <div className="space-x-2">
          <button
            type="button"
            onClick={handleTestParse}
            disabled={testing}
            className="rounded-lg bg-indigo-600 px-4 py-1.5 text-xs font-semibold hover:bg-indigo-500 disabled:opacity-50"
          >
            {testing ? '测试中...' : '⚡ 运行测试解析'}
          </button>
        </div>
      </div>
      {/* Status alerts */}
      {statusMsg.text && (
        <div
          role={statusMsg.type === 'success' ? 'status' : 'alert'}
          aria-live={statusMsg.type === 'success' ? 'polite' : 'assertive'}
          className={`mb-4 rounded-xl border p-3.5 text-xs ${
            statusMsg.type === 'success'
              ? 'border-emerald-500/20 bg-emerald-500/5 text-emerald-400'
              : 'border-rose-500/20 bg-rose-500/5 text-rose-400'
          }`}
        >
          {statusMsg.text}
        </div>
      )}
      {records.length > 0 ? (
        <div className="flex flex-col flex-1 overflow-hidden">
          {/* Column checkboxes */}
          <div className="mb-4 bg-white/5 p-3 rounded-xl border border-white/5">
            <div className="text-[10px] text-white/40 font-mono mb-2 uppercase tracking-wider">选择输出列</div>
            <div className="flex flex-wrap gap-2">
              {fields.map((f) => (
                <label key={f} className="flex items-center space-x-1.5 bg-black/30 px-2 py-1 rounded text-xs cursor-pointer hover:bg-black/50 select-none">
                  <input
                    type="checkbox"
                    checked={selectedFields.includes(f)}
                    onChange={(e) => {
                      if (e.target.checked) {
                        setSelectedFields([...selectedFields, f]);
                      } else {
                        setSelectedFields(selectedFields.filter((item) => item !== f));
                      }
                    }}
                    className="rounded border-white/20 text-indigo-600 focus:ring-0 focus:ring-offset-0 bg-transparent"
                  />
                  <span className="font-mono text-white/80">{f}</span>
                </label>
              ))}
            </div>
          </div>
          {/* Table preview */}
          <div className="flex min-h-0 flex-1 flex-col overflow-hidden rounded-xl border border-white/10 bg-black/20">
            <div className="flex justify-end border-b border-white/10 px-2 py-1.5">
              <TableExportMenu tableRef={previewTableRef} filename="textfsm-debug-results" language="zh" disabled={records.length === 0 || selectedFields.length === 0} />
            </div>
            <div className="min-h-0 flex-1 overflow-auto">
              <table ref={previewTableRef} className="nx-terminal-table min-w-full text-left text-xs text-white/80 border-collapse">
                <thead>
                  <tr className="bg-white/5 border-b border-white/10">
                    {selectedFields.map((f) => ( <th key={f} className="px-3 py-2 font-semibold font-mono text-indigo-400 border-r border-white/10">{f}</th> ))}
                  </tr>
                </thead>
                <tbody>
                  {records.map((rec, idx) => (
                    <tr key={idx} className="border-b border-white/5 hover:bg-white/5">
                      {selectedFields.map((f) => ( <td key={f} className="px-3 py-1.5 font-mono border-r border-white/5">{String(rec[f] ?? '')}</td> ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center border border-dashed border-white/10 rounded-xl p-8 bg-black/10 text-center">
          <span className="text-3xl mb-2">📥</span>
          <span className="text-xs text-white/40">暂无测试解析数据，请先配置规则并点击“运行测试解析”</span>
        </div>
      )}
    </>
  );
  return (
    <div className="fixed inset-0 z-[90] flex items-center justify-end bg-black/60 backdrop-blur-sm transition-all duration-300">
      <div ref={dialogRef} className="flex h-[100dvh] w-full max-w-[1000px] flex-col border-l border-white/10 bg-[#071324] text-white shadow-2xl" role="dialog" aria-modal="true" aria-labelledby="textfsm-debugger-title" tabIndex={-1}>
        {/* Header */}
        <div className="flex items-start sm:items-center justify-between gap-2 border-b border-white/10 px-4 sm:px-6 pt-[calc(0.75rem+var(--safe-top))] pb-3 sm:py-4">
          <div className="min-w-0 flex-1">
            <h3 id="textfsm-debugger-title" className="text-base sm:text-lg font-bold text-indigo-400">🧩 自定义命令 TextFSM 解析调试器</h3>
            <p className="text-xs text-white/50 mt-0.5 break-words">
              平台: <code className="bg-white/5 px-1.5 py-0.5 rounded text-white/80">{platform}</code> |
              命令: <code className="bg-white/5 px-1.5 py-0.5 rounded text-white/80 ml-1 sm:ml-2 break-all">{command}</code>
            </p>
          </div>
          <button type="button" onClick={onClose} aria-label="关闭 TextFSM 解析调试器" className="flex min-h-[40px] min-w-[40px] shrink-0 items-center justify-center rounded-lg p-2 text-white/60 hover:bg-white/5 hover:text-white" > ✕ </button>
        </div>
        {/* Mobile 3-tab switcher */}
        {isMobile && (
          <div role="tablist" aria-label="TextFSM 调试器视图" className="flex shrink-0 border-b border-white/10 bg-black/20 px-3 pt-2 gap-1">
            {mobileTabs.map((tab) => {
              const active = mobileTab === tab.id;
              return (
                <button
                  key={tab.id}
                  type="button"
                  role="tab"
                  aria-selected={active}
                  onClick={() => setMobileTab(tab.id)}
                  className={`flex-1 rounded-t-lg px-2 py-2.5 text-xs font-semibold transition-colors whitespace-nowrap ${
                    active
                      ? 'bg-[#0d1d35] text-indigo-300 border-t border-x border-indigo-400/40'
                      : 'text-white/55 hover:text-white/80'
                  }`}
                >
                  {tab.label}
                </button>
              );
            })}
          </div>
        )}
        {/* Content Body */}
        {isMobile ? (
          <div className="flex flex-1 min-h-0 flex-col p-4 overflow-y-auto">
            {mobileTab === 'raw' && <div role="tabpanel" className="flex flex-1 min-h-0 flex-col">{renderRawOutputEditor()}</div>}
            {mobileTab === 'template' && <div role="tabpanel" className="flex flex-1 min-h-0 flex-col">{renderTemplateEditor(true)}</div>}
            {mobileTab === 'result' && <div role="tabpanel" className="flex flex-1 min-h-0 flex-col">{renderParsedResults()}</div>}
          </div>
        ) : (
          <div className="flex flex-1 overflow-hidden">
            {/* Left Panel: Editor & Output */}
            <div className="flex w-1/2 flex-col border-r border-white/10 p-5 overflow-y-auto">
              {renderTemplateEditor(false)}
              {renderRawOutputEditor()}
            </div>
            {/* Right Panel: Parsed Results */}
            <div className="flex w-1/2 flex-col p-5 overflow-y-auto">
              {renderParsedResults()}
            </div>
          </div>
        )}
        {/* Footer Actions */}
        <div className="flex flex-wrap items-center justify-end gap-2 sm:gap-3 border-t border-white/10 px-4 sm:px-6 pt-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:py-4 bg-black/20">
          <button type="button" onClick={onClose} className="rounded-xl border border-white/15 px-4 sm:px-5 py-2 text-xs font-semibold hover:bg-white/5" > 取消 </button>
          <button
            type="button"
            onClick={handleSaveTemplate}
            disabled={saving || !templateContent}
            className="rounded-xl bg-indigo-600 px-4 sm:px-6 py-2 text-xs font-bold hover:bg-indigo-500 disabled:opacity-50"
          >
            {saving ? '保存中...' : (conflictInfo ? '💾 覆盖更新现有模板' : '💾 保存并应用该解析模板')}
          </button>
        </div>
      </div>
    </div>
  );
};

