import React, { useState, useEffect, useRef } from 'react';
import { Sparkles, BookOpen, ThumbsUp, ThumbsDown, Copy, Check, Clock3, ChevronDown, ChevronUp, ListChecks, Loader2, CheckCircle2, AlertCircle, ExternalLink, AlertTriangle, Terminal, RotateCcw, Pencil } from 'lucide-react';
import {
  AIConversationMessage, AIExecutionMode, AITokenSource, AssistantClarification, AssistantClarificationAnswer,
  AssistantClarificationOption, AssistantProcessStep, AssistantRetrievalTrace, CopilotContract, chatAssistantStream,
  clearAIConversation, createAIConversation, deleteAIConversation, getAIConversation, getAIModels, getAIProviders,
  importAIConversationMessages, listAIConversations, renameAIConversation, archiveAIConversation, submitCopilotFeedback,
  checkCopilotAttachment, getCopilotTools, parseCopilotAttachment, type CopilotToolDefinition, handoffCopilotCase, runDiagnosticPlan,
} from '../../../api/ai';
import { MarkdownRenderer } from '../../../components/MarkdownRenderer';
import { copyTextWithFallback } from '../../../utils/clipboard';
import { cloneSelectionWithin, hasTextSelection, restoreSelection } from './selectionUtils';
import { CopilotSidebar, ChatSession } from './CopilotSidebar';
import { CopilotHeader } from './CopilotHeader';
import { buildExportFilename, formatConversationAsJson, formatConversationAsMarkdown, triggerTextDownload } from './exportUtils';
import { CopilotEmptyState } from './CopilotEmptyState';
import { CopilotComposer, CopilotModelOption } from './CopilotComposer';
import { buildCopilotModelOptions, pickCopilotModel } from './modelOptions';
import { buildLocalHistoryPayload } from './historyPayload';
import { StreamingText } from './StreamingText';
import { knowledgeNoMatchNotice } from './knowledgeNotice';
import { copilotCopy } from './AssistantTab.copy';
import { CopilotInspectorDrawer } from './CopilotInspectorDrawer';
import { ClarificationCard } from './ClarificationCard';
import { formatCopilotDuration, upsertCopilotProcessStep } from './progress';
import { formatAssistantStreamError } from './assistantError';
import { formatMessageDateTime } from './messageTime';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../../components/ui/ActionIconButton';
import { useIsMobile } from '../../../hooks/useIsMobile';

interface CopilotSelectionSnapshot { range: Range; messageRoot: Element; }
interface CitationSource {
  citation_id?: string; document: string; document_id?: string; section?: string; vendor?: string; product?: string;
  os_family?: string; software_version?: string; document_version?: string; url?: string; chunk_id?: string;
  source_type?: string; status?: string; trust?: string; validation?: string; updated_at?: string; claim_ids?: string[]; warnings?: string[];
}
interface ChatMessage {
  id: string; role: 'user' | 'assistant'; content: string; intent?: string; sources?: CitationSource[];
  retrieval?: AssistantRetrievalTrace; clarification?: AssistantClarification; created_at: string; latency_ms?: number;
  input_tokens?: number; output_tokens?: number; cached_tokens?: number; route_model?: string; provider_id?: string;
  route_reason?: string; execution_mode?: AIExecutionMode; external_egress?: boolean | null; token_source?: AITokenSource | null;
  processing_steps?: AssistantProcessStep[]; copilot?: CopilotContract; feedback?: 'positive' | 'negative';
  stream_status?: 'streaming' | 'completed' | 'aborted' | 'error'; truncated?: boolean;
}

const CONTINUE_PROMPT = '请从上一条回答中断的位置继续，不要重复已经输出的内容。';
const LEGACY_STORAGE_KEY = 'nexora_copilot_sessions_v4';
const SIDEBAR_COLLAPSED_KEY = 'nexora_copilot_sidebar_collapsed_v1';
const ARCHIVED_VIEW_KEY = 'nexora_copilot_archived_view_v1';
const FEEDBACK_REASONS = [['model_wrong', '型号错'], ['version_wrong', '版本错'], ['command_wrong', '命令错'], ['insufficient_evidence', '证据不足'], ['stale', '内容过时'], ['irrelevant', '内容无关']] as const;
const SOURCE_TYPE_LABELS: Record<string, string> = { web_search: '外部网页（未验证）', official_document: '官方文档', official_vendor_documentation: '厂商官方文档', internal_sop: '内部知识库', cmdb_system: 'CMDB' };
const COPILOT_SOURCE_LABELS: Record<string, string> = { official: '官方知识', enterprise: '企业知识', realtime_device: '实时设备', local_policy: '本地策略' };
const EXEC_MODE_BADGE: Record<string, string> = {
  local_knowledge: 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300',
  local_operation: 'border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-800 dark:bg-emerald-950/40 dark:text-emerald-300',
  local_clarification: 'border-violet-200 bg-violet-50 text-violet-700 dark:border-violet-800 dark:bg-violet-950/40 dark:text-violet-300',
  local_security_block: 'border-rose-200 bg-rose-50 text-rose-700 dark:border-rose-800 dark:bg-rose-950/40 dark:text-rose-300',
  local_sensitive_identifier: 'border-cyan-200 bg-cyan-50 text-cyan-700 dark:border-cyan-800 dark:bg-cyan-950/40 dark:text-cyan-300',
  provider_generated: 'border-indigo-200 bg-indigo-50 text-indigo-700 dark:border-indigo-800 dark:bg-indigo-950/40 dark:text-indigo-300',
  local_fallback: 'border-amber-200 bg-amber-50 text-amber-700 dark:border-amber-800 dark:bg-amber-950/40 dark:text-amber-300',
};
const EXEC_MODE_LABELS: Record<string, string> = {
  local_knowledge: '本地知识直出', local_operation: '本地数据计算', local_clarification: '本地范围确认',
  local_sensitive_identifier: '本地敏感标识定位', local_security_block: '本地安全拦截', local_fallback: '本地回退回答',
};

const currentStepLabel = (steps?: AssistantProcessStep[]): string => [...(steps || [])].reverse().find((s) => s.status === 'running')?.label || '准备回答';
const sourceTypeLabel = (st?: string): string => SOURCE_TYPE_LABELS[String(st || '').trim().toLowerCase()] || String(st || '来源');
const formatSessionTime = (v?: string): string => { if (!v) return ''; const d = new Date(v); return Number.isNaN(d.getTime()) ? v : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); };
const toChatSession = (c: { id: string; title?: string; updated_at?: string; created_at?: string; status?: 'active' | 'archived' }, fallbackTitle = '新对话'): ChatSession => ({
  id: c.id, title: c.title || fallbackTitle, updatedAt: formatSessionTime(c.updated_at), messages: [], status: c.status, created_at: c.created_at, updated_at: c.updated_at,
});
const strOpt = (v: unknown) => (v ? String(v) : undefined);
const mapConversationMessage = (m: AIConversationMessage): ChatMessage => ({
  id: m.id, role: m.role === 'user' ? 'user' : 'assistant', content: m.content || '', created_at: m.created_at,
  route_model: m.actual_model_id, provider_id: m.provider_id, route_reason: m.route_reason, execution_mode: m.execution_mode, external_egress: m.external_egress,
  input_tokens: typeof m.input_tokens === 'number' ? m.input_tokens : undefined, output_tokens: typeof m.output_tokens === 'number' ? m.output_tokens : undefined,
  cached_tokens: typeof m.cached_tokens === 'number' ? m.cached_tokens : undefined, latency_ms: typeof m.latency_ms === 'number' ? m.latency_ms : undefined,
  token_source: m.token_source,
  sources: Array.isArray(m.citations) ? m.citations.map((i: any) => ({
    citation_id: String(i?.citation_id || ''), document: String(i?.document || i?.document_name || 'Nexora'), document_id: strOpt(i?.document_id),
    section: strOpt(i?.section), vendor: strOpt(i?.vendor), product: strOpt(i?.product), os_family: strOpt(i?.os_family),
    software_version: strOpt(i?.software_version), document_version: strOpt(i?.document_version), url: strOpt(i?.url), chunk_id: strOpt(i?.chunk_id),
    source_type: strOpt(i?.source_type), status: strOpt(i?.status), trust: strOpt(i?.trust), validation: strOpt(i?.validation), updated_at: strOpt(i?.updated_at),
    claim_ids: Array.isArray(i?.claim_ids) ? i.claim_ids.map(String) : undefined, warnings: Array.isArray(i?.warnings) ? i.warnings.map(String) : undefined,
  })) : undefined,
});
const readLegacySessions = (): ChatSession[] => {
  try { const p = JSON.parse(localStorage.getItem(LEGACY_STORAGE_KEY) || '[]'); return Array.isArray(p) ? p : []; }
  catch (e) { console.error('Failed to load legacy Copilot sessions:', e); return []; }
};

const MemoMarkdown = React.memo(({ content }: { content: string }) => <MarkdownRenderer content={content} />);
MemoMarkdown.displayName = 'MemoMarkdown';

const AssistantProcessPanel: React.FC<{ steps: AssistantProcessStep[]; expanded: boolean; onToggle: () => void; isStreaming: boolean; elapsedMs: number; latencyMs?: number }> = React.memo(({ steps, expanded, onToggle, isStreaming, elapsedMs, latencyMs }) => {
  const durationLabel = `${isStreaming ? '处理中' : '耗时'} ${formatCopilotDuration(isStreaming ? elapsedMs : (latencyMs || 0)).replace('已处理 ', '')}`;
  return (
    <div className="pt-1 space-y-2">
      <div className="flex flex-wrap items-center gap-2 text-xs">
        <span className="inline-flex items-center gap-1.5 text-gray-500 dark:text-gray-400"><Clock3 className="w-3.5 h-3.5" />{durationLabel}</span>
        {steps.length > 0 && (
          <button type="button" onClick={onToggle} aria-expanded={expanded} aria-label={`${expanded ? '收起' : '展开'}处理过程，共 ${steps.length} 步`} className="inline-flex items-center gap-1.5 rounded-full border border-gray-200 dark:border-gray-700 bg-gray-50 dark:bg-gray-800/70 px-2.5 py-1 text-gray-600 dark:text-gray-300 hover:border-indigo-300 hover:text-indigo-600 dark:hover:text-indigo-300 transition">
            <ListChecks className="w-3.5 h-3.5" /><span>处理过程</span><span className="text-[10px] text-gray-400">{steps.length} 步</span>
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
        )}
      </div>
      {expanded && steps.length > 0 && (
        <div className="max-w-full sm:max-w-2xl min-w-0 rounded-xl border border-gray-200/80 dark:border-gray-700 bg-gray-50/80 dark:bg-gray-800/50 p-2.5 space-y-1.5 select-text">
          {steps.map((step) => (
            <div key={step.id} className="rounded-lg border border-gray-200/80 dark:border-gray-700/80 bg-white/80 dark:bg-gray-900/60 px-3 py-2.5 text-xs">
              <div className="flex items-start gap-2.5">
                <div className="mt-0.5 shrink-0">
                  {step.status === 'running' ? <Loader2 className="w-3.5 h-3.5 text-indigo-500 animate-spin" /> : step.status === 'error' ? <AlertCircle className="w-3.5 h-3.5 text-rose-500" /> : step.command ? <Terminal className="w-3.5 h-3.5 text-slate-500 dark:text-slate-400" /> : <CheckCircle2 className="w-3.5 h-3.5 text-emerald-500" />}
                </div>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5">
                    <span className="font-medium text-gray-700 dark:text-gray-200">{step.label}</span>
                    {step.status === 'running' && <span className="text-indigo-500">进行中</span>}
                    {step.status === 'error' && <span className="text-rose-500">失败</span>}
                  </div>
                  {step.detail && <div className="mt-1 text-gray-500 dark:text-gray-400">{step.detail}</div>}
                  {step.operation && <div className="mt-1.5 flex min-w-0 items-start gap-2"><span className="shrink-0 text-[10px] text-gray-400 dark:text-gray-500">调用</span><code className="min-w-0 break-all rounded bg-gray-100 dark:bg-gray-800 px-1.5 py-0.5 text-[10px] text-gray-500 dark:text-gray-400 select-text">{step.operation}</code></div>}
                  {step.command && <div className="mt-1.5 flex min-w-0 items-start gap-2"><span className="shrink-0 text-[10px] text-gray-400 dark:text-gray-500">命令</span><pre className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap break-words rounded bg-gray-900 px-2 py-1.5 text-[10px] leading-relaxed text-gray-200 select-text">{step.command}</pre></div>}
                </div>
              </div>
            </div>
          ))}
          <div className="border-t border-gray-200/80 dark:border-gray-700 px-1 pt-2 text-[11px] text-gray-400 dark:text-gray-500 select-text">本次 Copilot 对话仅执行只读查询、知识库检索和必要的公开网页检索，未执行设备 CLI 命令；外部网页内容仅作参考。</div>
        </div>
      )}
    </div>
  );
});

export const AssistantTab: React.FC = () => {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSessionId, setActiveSessionId] = useState('');
  const [selectedModel, setSelectedModel] = useState('');
  const [availableModels, setAvailableModels] = useState<CopilotModelOption[]>([]);
  const [loading, setLoading] = useState(false);
  const [sessionLoadingId, setSessionLoadingId] = useState<string | null>(null);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const isMobile = useIsMobile();
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => localStorage.getItem(SIDEBAR_COLLAPSED_KEY) === 'true');
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [showArchived, setShowArchived] = useState(() => localStorage.getItem(ARCHIVED_VIEW_KEY) === 'true');
  const [isInspectorOpen, setIsInspectorOpen] = useState(false);
  const [activeInspectorMsg, setActiveInspectorMsg] = useState<ChatMessage | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [copyFailedId, setCopyFailedId] = useState<string | null>(null);
  const [selectedText, setSelectedText] = useState<{ messageId: string; text: string } | null>(null);
  const [expandedSourcesId, setExpandedSourcesId] = useState<string | null>(null);
  const [expandedProcessId, setExpandedProcessId] = useState<string | null>(null);
  const [streamingMessageId, setStreamingMessageId] = useState<string | null>(null);
  const [liveElapsedMs, setLiveElapsedMs] = useState(0);
  const [copilotContext, setCopilotContext] = useState<Record<string, unknown>>({});
  const [feedbackMessageId, setFeedbackMessageId] = useState<string | null>(null);
  const [feedbackReasonMessageId, setFeedbackReasonMessageId] = useState<string | null>(null);
  const [feedbackNotice, setFeedbackNotice] = useState<string | null>(null);
  const [attachmentNotice, setAttachmentNotice] = useState<string | null>(null);
  const [copilotTools, setCopilotTools] = useState<CopilotToolDefinition[]>([]);
  const [caseNotice, setCaseNotice] = useState<string | null>(null);
  const [diagnosticPlan, setDiagnosticPlan] = useState<any | null>(null);
  const [authorizedDiagnosticSteps, setAuthorizedDiagnosticSteps] = useState<number[]>([]);
  const [diagnosticNotice, setDiagnosticNotice] = useState<string | null>(null);
  const [caseId] = useState<string | null>(null);
  const [editDraft, setEditDraft] = useState<string | null>(null);

  const messagesContainerRef = useRef<HTMLDivElement>(null);
  const requestStartedAtRef = useRef<number | null>(null);
  const loadedSessionIdsRef = useRef<Set<string>>(new Set());
  const abortControllerRef = useRef<AbortController | null>(null);
  const selectionBeforeContextMenuRef = useRef<CopilotSelectionSnapshot | null>(null);
  const selectedTextRef = useRef<{ messageId: string; text: string } | null>(null);
  const isSelectingTextRef = useRef(false);
  const shouldStickToBottomRef = useRef(true);
  const restoringSelectionRef = useRef(false);

  const activeSession = sessions.find((s) => s.id === activeSessionId);
  const messages = (activeSession?.messages || []) as ChatMessage[];
  const pendingClarification = activeSession?.pending_clarification?.required ? activeSession.pending_clarification : null;

  const patchActiveMsg = (targetId: string, updater: (m: ChatMessage) => ChatMessage) => {
    setSessions((prev) => prev.map((s) => s.id === activeSessionId ? { ...s, messages: s.messages.map((m) => m.id === targetId ? updater(m as ChatMessage) : m) } : s));
  };

  useEffect(() => {
    let active = true;
    if (typeof getCopilotTools === 'function') Promise.resolve(getCopilotTools()).then((r) => { if (active && Array.isArray(r?.tools)) setCopilotTools(r.tools); }).catch(() => {});
    return () => { active = false; };
  }, []);

  useEffect(() => {
    const rememberSelection = () => {
      if (restoringSelectionRef.current) return;
      const sel = window.getSelection();
      if (!sel || !hasTextSelection(sel)) { setSelectedText(null); return; }
      const el = sel.anchorNode instanceof Element ? sel.anchorNode : sel.anchorNode?.parentElement;
      const content = el?.closest('[data-copilot-message-content]'), root = content?.closest('[data-copilot-message-id]');
      if (!content || !root || !content.contains(sel.focusNode)) { setSelectedText(null); return; }
      const range = cloneSelectionWithin(sel, content);
      if (range) {
        const text = sel.toString();
        if (!text.trim()) { setSelectedText(null); return; }
        const next = { messageId: root.getAttribute('data-copilot-message-id') || '', text };
        selectedTextRef.current = next; setSelectedText(next); selectionBeforeContextMenuRef.current = { range, messageRoot: content };
      }
    };
    const finishSel = () => { isSelectingTextRef.current = false; };
    const restoreCtx = (e: MouseEvent) => {
      const root = (e.target instanceof Element ? e.target : null)?.closest('[data-copilot-message-content]');
      const snap = selectionBeforeContextMenuRef.current;
      if (!snap || !root || snap.messageRoot !== root) return;
      selectionBeforeContextMenuRef.current = null; restoringSelectionRef.current = true;
      const r = snap.range.cloneRange(); restoreSelection(r);
      window.setTimeout(() => { restoreSelection(r); restoringSelectionRef.current = false; selectionBeforeContextMenuRef.current = null; }, 0);
    };
    document.addEventListener('selectionchange', rememberSelection);
    document.addEventListener('contextmenu', restoreCtx, true);
    window.addEventListener('mouseup', finishSel);
    window.addEventListener('blur', finishSel);
    return () => {
      document.removeEventListener('selectionchange', rememberSelection);
      document.removeEventListener('contextmenu', restoreCtx, true);
      window.removeEventListener('mouseup', finishSel);
      window.removeEventListener('blur', finishSel);
    };
  }, []);

  const loadSessionMessages = async (sessionId: string) => {
    if (!sessionId.startsWith('conv_') || loadedSessionIdsRef.current.has(sessionId)) return;
    loadedSessionIdsRef.current.add(sessionId); setSessionLoadingId(sessionId);
    try {
      const ctx = await getAIConversation(sessionId);
      if (ctx.conversation.selected_model_id) setSelectedModel(ctx.conversation.selected_model_id);
      const msgs = ctx.messages.filter((m) => m.role === 'user' || m.role === 'assistant').map(mapConversationMessage);
      setSessions((p) => p.map((s) => s.id === sessionId ? { ...s, title: ctx.conversation.title || s.title || '新对话', status: ctx.conversation.status, updatedAt: formatSessionTime(ctx.conversation.updated_at), messages: msgs, pending_clarification: ctx.conversation.pending_clarification || null } : s));
    } catch (e: any) { loadedSessionIdsRef.current.delete(sessionId); setSessionError(e?.message || '会话内容加载失败'); }
    finally { setSessionLoadingId((c) => c === sessionId ? null : c); }
  };

  useEffect(() => {
    Promise.all([getAIProviders(), getAIModels()]).then(([p, m]) => {
      const valid = buildCopilotModelOptions(p, m);
      if (valid.length) { setAvailableModels(valid); setSelectedModel((c) => pickCopilotModel(valid, c)); }
    }).catch((e) => console.error('Failed to load dynamic AI providers/models:', e));
  }, []);

  useEffect(() => { localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(sidebarCollapsed)); }, [sidebarCollapsed]);
  useEffect(() => { localStorage.setItem(ARCHIVED_VIEW_KEY, String(showArchived)); }, [showArchived]);
  useEffect(() => { if (!isMobile) setMobileSidebarOpen(false); }, [isMobile]);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      const legacy = readLegacySessions();
      try {
        let remote = (await listAIConversations(true)).items.map((c) => toChatSession(c));
        if (!remote.length && legacy.length) {
          remote = [];
          for (const l of legacy.slice(0, 50)) {
            const c = await createAIConversation(l.title || '新对话');
            const msgs = Array.isArray(l.messages) ? l.messages.filter((m: any) => m?.role === 'user' || m?.role === 'assistant').map((m: any) => ({ role: m.role, content: String(m.content || '') })).slice(0, 200) : [];
            if (msgs.length) await importAIConversationMessages(c.id, msgs);
            remote.push(toChatSession(c, l.title || '新对话'));
          }
        }
        if (!remote.length) remote = [toChatSession(await createAIConversation())];
        if (cancelled) return;
        setSessions(remote);
        const first = remote.find((s) => s.status !== 'archived') || remote[0];
        setActiveSessionId(first.id); await loadSessionMessages(first.id);
      } catch (e: any) {
        if (cancelled) return;
        const fb = legacy.length ? legacy : [{ id: `local_${Date.now()}`, title: '新对话', updatedAt: formatSessionTime(new Date().toISOString()), messages: [] }];
        setSessions(fb); setActiveSessionId(fb[0].id); setSessionError(e?.message || '会话服务暂时不可用，当前显示本地缓存');
      }
    })();
    return () => { cancelled = true; };
  }, []);

  useEffect(() => { if (activeSessionId) void loadSessionMessages(activeSessionId); }, [activeSessionId]);
  useEffect(() => {
    const c = messagesContainerRef.current;
    if (!c || isSelectingTextRef.current || hasTextSelection(window.getSelection()) || !shouldStickToBottomRef.current) return;
    c.scrollTo({ top: c.scrollHeight, behavior: 'auto' });
  }, [messages, loading]);
  useEffect(() => {
    if (!loading || requestStartedAtRef.current === null) return;
    const upd = () => { if (requestStartedAtRef.current !== null) setLiveElapsedMs(Date.now() - requestStartedAtRef.current); };
    upd(); const t = window.setInterval(upd, 1000); return () => window.clearInterval(t);
  }, [loading]);

  const createAndSelectSession = async (): Promise<string | null> => {
    try {
      const s = toChatSession(await createAIConversation());
      setSessions((p) => [s, ...p]); setActiveSessionId(s.id); setSessionError(null); return s.id;
    } catch (e: any) { setSessionError(e?.message || '新建会话失败'); return null; }
  };
  const handleRenameSession = async (id: string, title: string) => {
    try {
      const u = id.startsWith('conv_') ? await renameAIConversation(id, title) : { title, updated_at: new Date().toISOString() };
      setSessions((p) => p.map((s) => s.id === id ? { ...s, title: u.title || title, updatedAt: formatSessionTime(u.updated_at) } : s));
    } catch (e: any) { setSessionError(e?.message || '重命名会话失败'); }
  };
  const handleArchiveSession = async (id: string, archived: boolean) => {
    try {
      const u = id.startsWith('conv_') ? await archiveAIConversation(id, archived) : { status: archived ? 'archived' as const : 'active' as const, updated_at: new Date().toISOString() };
      setSessions((p) => p.map((s) => s.id === id ? { ...s, status: u.status, updatedAt: formatSessionTime(u.updated_at), pending_clarification: u.status === 'archived' ? null : s.pending_clarification } : s));
      if (archived && activeSessionId === id) { const r = sessions.find((s) => s.id !== id && s.status !== 'archived'); if (r) setActiveSessionId(r.id); else await createAndSelectSession(); }
    } catch (e: any) { setSessionError(e?.message || '归档会话失败'); }
  };
  const handleDeleteSession = async (id: string) => {
    try {
      if (id.startsWith('conv_')) await deleteAIConversation(id);
      loadedSessionIdsRef.current.delete(id);
      const upd = sessions.filter((s) => s.id !== id); setSessions(upd);
      if (activeSessionId === id) { const r = upd.find((s) => s.status !== 'archived'); if (r) setActiveSessionId(r.id); else await createAndSelectSession(); }
    } catch (e: any) { setSessionError(e?.message || '删除会话失败'); }
  };
  const handleClearMessages = async () => {
    if (!activeSessionId) return;
    try {
      if (activeSessionId.startsWith('conv_')) await clearAIConversation(activeSessionId);
      setSessions((p) => p.map((s) => s.id === activeSessionId ? { ...s, messages: [], pending_clarification: null, updatedAt: formatSessionTime(new Date().toISOString()) } : s));
    } catch (e: any) { setSessionError(e?.message || '清空会话失败'); }
  };

  const handleMessageMouseDown = (e: React.MouseEvent<HTMLElement>) => {
    if (e.button === 0) { isSelectingTextRef.current = true; selectionBeforeContextMenuRef.current = null; return; }
    if (e.button !== 2) return;
    const root = e.currentTarget.closest('[data-copilot-message-content]'), range = cloneSelectionWithin(window.getSelection(), e.currentTarget);
    selectionBeforeContextMenuRef.current = root && range ? { range, messageRoot: root } : (!root || selectionBeforeContextMenuRef.current?.messageRoot !== root ? null : selectionBeforeContextMenuRef.current);
  };

  const handleSend = async (userMsg: string, clarificationAnswer?: AssistantClarificationAnswer) => {
    if (!userMsg.trim() || loading || !activeSession) return;
    shouldStickToBottomRef.current = true;
    const conversationId = activeSession.id.startsWith('conv_') ? activeSession.id : undefined;
    if (conversationId && activeSession.status === 'archived') {
      try { await archiveAIConversation(conversationId, false); setSessions((p) => p.map((s) => s.id === conversationId ? { ...s, status: 'active' } : s)); }
      catch (e: any) { setSessionError(e?.message || '归档会话恢复失败'); return; }
    }
    const createdAt = new Date().toISOString(), nowTime = formatSessionTime(createdAt), isFirst = messages.length === 0;
    const newTitle = isFirst ? (userMsg.length > 16 ? `${userMsg.slice(0, 16)}...` : userMsg) : activeSession.title;
    if (conversationId && isFirst) {
      void renameAIConversation(conversationId, newTitle).then((u) => { if (u?.title) setSessions((p) => p.map((s) => s.id === activeSessionId ? { ...s, title: u.title } : s)); }).catch((e) => console.warn('Failed to update conversation title:', e));
    }
    const assistantMsgId = `msg_ast_${Date.now() + 1}`;
    const updatedMsgs = [...messages, { id: `msg_${Date.now()}`, role: 'user' as const, content: userMsg, created_at: createdAt }, { id: assistantMsgId, role: 'assistant' as const, content: '', created_at: createdAt, processing_steps: [] }];
    setSessions((p) => p.map((s) => s.id === activeSessionId ? { ...s, title: conversationId && isFirst ? s.title : newTitle, updatedAt: nowTime, messages: updatedMsgs } : s));
    setLoading(true);
    const startTime = Date.now(); requestStartedAtRef.current = startTime; setStreamingMessageId(assistantMsgId); setLiveElapsedMs(0);
    let streamDurationMs: number | undefined, curId = assistantMsgId, pendingText = '', flushHandle: number | null = null, flushIsTimeout = false;
    const abortCtrl = new AbortController(); abortControllerRef.current = abortCtrl;
    const appendChunk = (chunk: string) => { if (chunk) patchActiveMsg(curId, (m) => ({ ...m, content: m.content + chunk, stream_status: 'streaming' })); };
    const flush = () => { flushHandle = null; const c = pendingText; pendingText = ''; appendChunk(c); };
    const scheduleFlush = () => { if (flushHandle !== null) return; flushIsTimeout = document.hidden; flushHandle = flushIsTimeout ? window.setTimeout(flush, 100) : window.requestAnimationFrame(flush); };
    const finalize = (keep: boolean) => { if (flushHandle !== null) { (flushIsTimeout ? window.clearTimeout : window.cancelAnimationFrame)(flushHandle); flushHandle = null; } const c = pendingText; pendingText = ''; if (keep) appendChunk(c); };

    try {
      await chatAssistantStream(
        userMsg, conversationId ? undefined : buildLocalHistoryPayload(messages),
        (token) => { pendingText += token; scheduleFlush(); },
        (meta) => {
          if (meta.assistant_message_id) finalize(true);
          const matchId = curId, nextId = meta.assistant_message_id || matchId;
          if (meta.assistant_message_id) curId = meta.assistant_message_id;
          setSessions((p) => p.map((s) => {
            if (s.id !== activeSessionId) return s;
            const clearClar = Boolean(s.pending_clarification) && ((meta.intent === 'knowledge' && meta.execution_mode !== 'local_clarification') || (Boolean(meta.intent) && meta.intent !== 'knowledge'));
            const nextClar = meta.clarification ? (meta.clarification.required ? meta.clarification : null) : (clarificationAnswer || clearClar ? null : s.pending_clarification);
            return {
              ...s, pending_clarification: nextClar,
              messages: s.messages.map((m) => (m.id === matchId || m.id === nextId) ? {
                ...m, id: nextId, stream_status: meta.assistant_message_id ? 'completed' as const : m.stream_status, intent: meta.intent || m.intent,
                sources: meta.citations || m.sources, retrieval: meta.retrieval || m.retrieval, clarification: meta.clarification || m.clarification, copilot: meta.copilot || m.copilot,
                route_model: meta.model_id || meta.requested_model_id || meta.copilot?.runtime?.model_id || m.route_model, provider_id: meta.provider_id || meta.copilot?.runtime?.provider_id || m.provider_id,
                route_reason: meta.route_reason || m.route_reason, execution_mode: meta.execution_mode || meta.copilot?.runtime?.execution_mode || m.execution_mode,
                external_egress: meta.external_egress ?? meta.copilot?.runtime?.external_egress ?? m.external_egress, token_source: meta.token_source ?? m.token_source,
                input_tokens: meta.input_tokens ?? m.input_tokens, output_tokens: meta.output_tokens ?? m.output_tokens, cached_tokens: meta.cached_tokens ?? m.cached_tokens, latency_ms: meta.latency_ms ?? m.latency_ms,
              } : m),
            };
          }));
        },
        (step) => patchActiveMsg(curId, (m) => ({ ...m, processing_steps: upsertCopilotProcessStep(m.processing_steps || [], step) })),
        (done) => {
          finalize(true);
          if (typeof done.duration_ms === 'number') streamDurationMs = done.duration_ms;
          patchActiveMsg(curId, (m) => ({
            ...m, latency_ms: typeof done.duration_ms === 'number' ? done.duration_ms : m.latency_ms,
            input_tokens: typeof done.input_tokens === 'number' ? done.input_tokens : m.input_tokens, output_tokens: typeof done.output_tokens === 'number' ? done.output_tokens : m.output_tokens,
            cached_tokens: typeof done.cached_tokens === 'number' ? done.cached_tokens : m.cached_tokens, route_model: done.model_id || m.route_model, provider_id: done.provider_id || m.provider_id,
            route_reason: done.route_reason || m.route_reason, execution_mode: done.execution_mode || m.execution_mode, external_egress: done.external_egress ?? m.external_egress,
            token_source: done.token_source ?? m.token_source, truncated: done.finish_reason === 'length',
          }));
        },
        (err) => { finalize(false); patchActiveMsg(curId, (m) => ({ ...m, content: formatAssistantStreamError(err), stream_status: 'error' })); },
        conversationId, selectedModel, copilotContext, abortCtrl.signal,
        (ev) => {
          const raw = ev.citation as Record<string, unknown>, cit = { ...raw, document: String(raw.document || raw.document_name || 'Nexora') } as CitationSource;
          patchActiveMsg(curId, (m) => { const ex = m.sources || []; return cit.citation_id && ex.some((x) => x.citation_id === cit.citation_id) ? m : { ...m, sources: [...ex, cit] }; });
        },
        undefined, undefined, undefined, clarificationAnswer,
      );
      finalize(true);
      const elapsed = streamDurationMs ?? Date.now() - startTime;
      patchActiveMsg(curId, (m) => {
        const upd = { ...m, latency_ms: m.latency_ms ?? elapsed, stream_status: m.stream_status === 'error' ? 'error' as const : 'completed' as const };
        setActiveInspectorMsg((c) => c?.id === upd.id ? upd : c);
        return upd;
      });
    } catch (err: any) {
      finalize(false);
      const aborted = err?.name === 'AbortError' || abortCtrl.signal.aborted;
      patchActiveMsg(curId, (m) => ({ ...m, content: aborted ? '[已停止生成，可重试、修改问题或继续排查]' : formatAssistantStreamError({ code: err?.code, message: err?.message }), latency_ms: streamDurationMs ?? Date.now() - startTime, stream_status: aborted ? 'aborted' : 'error' }));
    } finally {
      abortControllerRef.current = null; setLoading(false); setStreamingMessageId(null); requestStartedAtRef.current = null; setLiveElapsedMs(0);
    }
  };

  const handleClarificationOption = (c: AssistantClarification, opt: AssistantClarificationOption) => {
    if (opt.value === 'display_version') { setEditDraft('请粘贴设备的 display version / show version 输出：\n'); return; }
    const field = opt.field || (c.missing_fields?.includes('feature') ? 'feature' : c.missing_fields?.includes('target_device') ? 'target_device' : 'cli_platform');
    void handleSend(opt.label || opt.value, { state_id: c.state_id || undefined, revision: c.revision, values: { [field]: opt.value }, action: 'submit' });
  };
  const handleCancelClarification = (c: AssistantClarification) => void handleSend('取消配置引导', { state_id: c.state_id || undefined, revision: c.revision, action: 'cancel' });

  const handleCopyMessage = async (id: string, text: string) => {
    try {
      if (!(await copyTextWithFallback(text))) { setCopyFailedId(id); window.setTimeout(() => setCopyFailedId((c) => c === id ? null : c), 2500); return; }
      setCopyFailedId(null); setCopiedId(id); window.setTimeout(() => setCopiedId(null), 2000);
    } catch (e) { console.error('Copy failed:', e); }
  };

  const handleFeedback = async (msg: ChatMessage, rating: 'positive' | 'negative', reason?: string) => {
    if (!activeSessionId.startsWith('conv_')) { setFeedbackNotice('请在已保存会话中提交反馈'); return; }
    setFeedbackMessageId(msg.id);
    try {
      await submitCopilotFeedback({ conversation_id: activeSessionId, message_id: msg.id, rating, reasons: rating === 'negative' ? [reason || 'insufficient_evidence'] : [] });
      patchActiveMsg(msg.id, (m) => ({ ...m, feedback: rating }));
      setFeedbackNotice(rating === 'positive' ? '已记录为有帮助' : '已记录改进原因'); setFeedbackReasonMessageId(null);
    } catch (e: any) { setFeedbackNotice(e?.message || '反馈提交失败'); }
    finally { setFeedbackMessageId(null); window.setTimeout(() => setFeedbackNotice(null), 2500); }
  };

  const handleAttachmentText = async (text: string) => {
    try { const r = await checkCopilotAttachment(text); setAttachmentNotice(r.decision === 'ALLOW' ? '附件已通过预检' : `附件${r.decision === 'BLOCK' ? '已阻止' : '需脱敏'}：${r.user_message}`); }
    catch (e: any) { setAttachmentNotice(e?.message || '附件预检失败，已阻止上传'); }
  };
  const handleHandoffCase = async (msg: ChatMessage) => {
    if (!caseId) return;
    try { await handoffCopilotCase(caseId, { summary: msg.content.slice(0, 2000), ticket_draft: `【Nexora Copilot】${msg.content.slice(0, 1200)}` }); setCaseNotice(`案例 ${caseId} 已生成交接草稿`); }
    catch (e: any) { setCaseNotice(e?.message || '案例交接失败'); }
  };
  const handleRunDiagnosticPlan = async () => {
    if (!diagnosticPlan || !authorizedDiagnosticSteps.length) { setDiagnosticNotice('请先逐步授权至少一项只读检查'); return; }
    try {
      const res = await runDiagnosticPlan({ plan: diagnosticPlan, authorized_steps: authorizedDiagnosticSteps, context: { ...copilotContext, case_id: copilotContext.case_id || activeSession?.id || activeSessionId } });
      setDiagnosticPlan({ ...diagnosticPlan, ...res }); setDiagnosticNotice('只读诊断已完成，结果已记录');
    } catch (e: any) { setDiagnosticNotice(e?.message || '只读诊断执行失败'); }
  };

  const exportSession = (ext: 'md' | 'json') => {
    if (!activeSession || !messages.length) return;
    const modelObj = availableModels.find((m) => m.id === selectedModel) || availableModels[0], title = activeSession.title || '新对话';
    const payload = { id: activeSession.id, title, modelName: modelObj?.name || selectedModel, messages };
    triggerTextDownload(buildExportFilename(title, ext), ext === 'md' ? formatConversationAsMarkdown(payload) : formatConversationAsJson(payload), ext === 'md' ? 'text/markdown' : 'application/json');
  };

  const lastAssistantId = [...messages].reverse().find((i) => i.role === 'assistant')?.id;

  return (
    <div className="flex h-full min-h-0 min-w-0 w-full max-w-full flex-1 bg-white dark:bg-gray-900 rounded-none sm:rounded-2xl border-0 sm:border border-gray-200/80 dark:border-gray-800 overflow-hidden shadow-xs font-sans">
      <CopilotSidebar
        sessions={sessions}
        activeSessionId={activeSessionId}
        collapsed={sidebarCollapsed}
        isMobile={isMobile}
        mobileOpen={mobileSidebarOpen}
        onCloseMobile={() => setMobileSidebarOpen(false)}
        showArchived={showArchived}
        onToggleCollapsed={() => setSidebarCollapsed((v) => !v)}
        onToggleArchived={() => setShowArchived((v) => !v)}
        onSelectSession={(id) => { setSessionError(null); setActiveSessionId(id); void loadSessionMessages(id); }}
        onNewSession={() => { void createAndSelectSession(); }}
        onRenameSession={handleRenameSession}
        onArchiveSession={handleArchiveSession}
        onDeleteSession={handleDeleteSession}
      />
      <div className="flex min-h-0 min-w-0 max-w-full flex-1 flex-col bg-white dark:bg-gray-900 relative">
        <CopilotHeader
          sessionTitle={activeSession?.title || '新对话'}
          selectedModel={selectedModel}
          models={availableModels}
          onClearChat={handleClearMessages}
          canExport={messages.length > 0}
          onExportMarkdown={() => exportSession('md')}
          onExportJson={() => exportSession('json')}
          onOpenSidebar={isMobile ? () => setMobileSidebarOpen(true) : undefined}
        />
        {sessionError && <div className="mx-3 sm:mx-4 mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-700 flex items-center justify-between gap-3"><span className="min-w-0 break-words">{sessionError}</span><button type="button" onClick={() => setSessionError(null)} className="shrink-0 text-amber-600 hover:text-amber-900">关闭</button></div>}
        <div ref={messagesContainerRef} onScroll={() => { const c = messagesContainerRef.current; if (c) shouldStickToBottomRef.current = c.scrollHeight - c.scrollTop - c.clientHeight <= 120; }} className="flex min-h-0 min-w-0 max-w-full flex-1 flex-col overflow-y-auto overflow-x-hidden">
          {!messages.length && !pendingClarification ? <CopilotEmptyState onSelectPrompt={handleSend} /> : (
            <div className="max-w-[820px] mx-auto w-full min-w-0 px-3 sm:px-4 py-5 sm:py-8 space-y-6 sm:space-y-8">
              {messages.map((m) => {
                const msgTime = formatMessageDateTime(m.created_at);
                if (m.role === 'user') {
                  return (
                    <div key={m.id} data-copilot-message-id={m.id} className="flex min-w-0 flex-col items-end gap-1 select-text">
                      {msgTime && <time dateTime={m.created_at} data-copilot-message-time="true" className="text-[11px] leading-4 text-gray-400 dark:text-gray-500">{msgTime}</time>}
                      <div className="max-w-[88%] sm:max-w-[78%] min-w-0 break-words cursor-text rounded-[20px] rounded-tr-none bg-[#f4f4f5] px-4 py-3 font-sans text-sm leading-relaxed text-gray-900 selection:bg-indigo-200 selection:text-gray-900 dark:bg-gray-800 dark:text-gray-100 dark:selection:bg-indigo-700/70 dark:selection:text-white" data-copilot-message-content="true" style={{ userSelect: 'text', WebkitUserSelect: 'text' }} onMouseDownCapture={handleMessageMouseDown}>
                        <p className="whitespace-pre-wrap break-words">{m.content}</p>
                      </div>
                      <ActionIconGroup className="text-gray-400 select-none" label="用户消息操作">
                        <ActionIconButton icon={copiedId === m.id ? Check : Copy} label="复制问题" size="xs" variant={copiedId === m.id ? 'success' : 'accent'} onClick={() => void handleCopyMessage(m.id, m.content)} className="dark:text-gray-400 dark:hover:text-white" />
                        <ActionIconButton icon={Pencil} label="编辑并发送问题" size="xs" variant="default" onClick={() => setEditDraft(m.content)} disabled={loading} className="dark:text-gray-400 dark:hover:text-white" />
                        <ActionIconButton icon={RotateCcw} label="重新发送问题" size="xs" variant="default" onClick={() => { if (!loading) void handleSend(m.content); }} disabled={loading} className="dark:text-gray-400 dark:hover:text-white" />
                      </ActionIconGroup>
                    </div>
                  );
                }
                const isStreaming = streamingMessageId === m.id;
                const curClar = m.clarification?.required && pendingClarification && (!m.clarification.state_id || m.clarification.state_id === pendingClarification.state_id) && (m.clarification.revision === undefined || m.clarification.revision === pendingClarification.revision) ? m.clarification : null;
                const showSummary = Boolean(m.copilot?.intent && !['consultation', 'general_qa', 'chitchat', 'knowledge_retrieval'].includes(String(m.copilot.intent)));
                const provName = m.route_model ? availableModels.find((x) => x.id === m.route_model)?.provider_name : undefined;
                const dispProv = provName?.toLowerCase() === 'deepseek' ? 'DeepSeek' : provName;
                const execLabel = m.execution_mode === 'provider_generated' ? `${dispProv || '外部模型'} 生成` : (m.execution_mode && EXEC_MODE_LABELS[m.execution_mode]) || (isStreaming ? '处理中' : '历史消息 · 路由未知');
                const execBadge = (m.execution_mode && EXEC_MODE_BADGE[m.execution_mode]) || 'border-gray-200 bg-gray-50 text-gray-600 dark:border-gray-700 dark:bg-gray-800 dark:text-gray-300';
                const noMatchNotice = !isStreaming ? knowledgeNoMatchNotice({ retrievalStatus: m.retrieval?.status, knowledgeFallback: (m.copilot?.runtime as { knowledge_fallback?: string | null } | undefined)?.knowledge_fallback, executionMode: m.execution_mode }) : null;
                const uniqueSources = m.sources?.length ? Array.from(new Map(m.sources.map((s) => [s.citation_id || s.document + (s.section || ''), s])).values()) : [];
                const webCount = uniqueSources.filter((s) => s.source_type === 'web_search').length, localCount = uniqueSources.length - webCount;
                const steps = m.processing_steps || [];

                return (
                  <div key={m.id} data-copilot-message-id={m.id} className="min-w-0 max-w-full space-y-3 select-text">
                    <div className="flex flex-wrap items-start justify-between gap-2 select-none">
                      <div className="flex flex-wrap items-center gap-2">
                        <div className="w-6 h-6 rounded-full bg-indigo-600 flex items-center justify-center text-white shadow-xs"><Sparkles className="w-3.5 h-3.5" /></div>
                        <span className="font-bold text-gray-900 dark:text-white text-sm tracking-tight">Nexora AI</span>
                        <span className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${execBadge}`}>{execLabel}</span>
                        {msgTime && <time dateTime={m.created_at} data-copilot-message-time="true" className="text-[11px] leading-4 text-gray-400 dark:text-gray-500">{msgTime}</time>}
                      </div>
                    </div>
                    <div className="min-w-0 max-w-full overflow-x-hidden break-words [&_pre]:max-w-full [&_pre]:overflow-x-auto [&_p_code]:break-all [&_li_code]:break-all cursor-text pl-1 text-gray-800 select-text selection:bg-indigo-200 selection:text-gray-900 dark:text-gray-100 dark:selection:bg-indigo-700/70 dark:selection:text-white" data-copilot-message-content="true" style={{ userSelect: 'text', WebkitUserSelect: 'text' }}>
                      {isStreaming ? (m.content ? <StreamingText content={m.content} className="whitespace-pre-wrap break-words leading-relaxed select-text" /> : <div className="flex items-center gap-2 text-xs text-indigo-500 select-none" data-copilot-stage="true"><span className="h-3.5 w-3.5 animate-spin rounded-full border-2 border-indigo-500 border-t-transparent" /><span>正在{currentStepLabel(steps)}…</span></div>) : <MemoMarkdown content={m.content || (loading ? '...' : '')} />}
                    </div>
                    {noMatchNotice && <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-800 dark:border-amber-800/60 dark:bg-amber-950/20 dark:text-amber-200" role="note" aria-label={copilotCopy.noMatchAria} data-copilot-no-match="true"><AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" aria-hidden="true" /><span>{noMatchNotice}</span></div>}
                    {curClar && <ClarificationCard clarification={curClar} disabled={loading} onSelect={(opt) => handleClarificationOption(curClar, opt)} onCancel={() => handleCancelClarification(curClar)} />}
                    {m.copilot && showSummary && (
                      <div className="rounded-xl border border-indigo-100 dark:border-indigo-900/60 bg-indigo-50/60 dark:bg-indigo-950/20 p-3 text-xs space-y-2">
                        <div className="flex flex-wrap items-center gap-2 font-semibold text-indigo-700 dark:text-indigo-300">
                          <span>诊断摘要</span>
                          <span className="rounded-full bg-white/80 dark:bg-gray-900/70 px-2 py-0.5">{m.copilot.intent || 'consultation'}</span>
                          <span className="rounded-full bg-white/80 dark:bg-gray-900/70 px-2 py-0.5">风险 {m.copilot.risk || 'low'}</span>
                          <span className="rounded-full bg-white/80 dark:bg-gray-900/70 px-2 py-0.5">置信度 {Math.round((m.copilot.confidence || 0) * 100)}%</span>
                        </div>
                        {m.copilot.confirmed_facts?.length ? <div><span className="font-medium text-gray-600 dark:text-gray-300">已确认：</span>{m.copilot.confirmed_facts.join('；')}</div> : null}
                        {m.copilot.required_evidence?.length ? <div className="text-amber-700 dark:text-amber-300"><span className="font-medium">待补证据：</span>{m.copilot.required_evidence.join('；')}</div> : null}
                        <div className="flex flex-wrap gap-1.5 text-[11px] text-gray-500 dark:text-gray-400">
                          {(m.copilot.source_labels || []).map((l) => <span key={l} className="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5">{COPILOT_SOURCE_LABELS[l] || '模型推断'}</span>)}
                          <span className="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5">{m.copilot.runtime?.external_egress ? '已通过安全网关外发' : '未外发'}</span>
                          <span className="rounded border border-gray-200 dark:border-gray-700 px-1.5 py-0.5">{m.copilot.runtime?.cli_executed ? '已执行 CLI' : '未执行 CLI'}</span>
                        </div>
                        {m.copilot.context_budget && <div className="text-[11px] text-gray-500 dark:text-gray-400">上下文预算 {m.copilot.context_budget.used_chars || 0}/{m.copilot.context_budget.limit_chars || 0} 字符 · {m.copilot.context_budget.truncated ? '已截断并保留结构化摘要' : '未截断'}</div>}
                        {m.copilot.next_checks?.length ? <div><span className="font-medium text-gray-600 dark:text-gray-300">下一步：</span>{m.copilot.next_checks.slice(0, 3).join('；')}</div> : null}
                      </div>
                    )}
                    {uniqueSources.length > 0 && (
                      <div className="pt-1 select-none">
                        <button onClick={() => setExpandedSourcesId(expandedSourcesId === m.id ? null : m.id)} className="inline-flex items-center gap-1.5 px-3 py-1 bg-indigo-50/70 dark:bg-indigo-950/40 hover:bg-indigo-100 dark:hover:bg-indigo-900/60 text-indigo-700 dark:text-indigo-300 rounded-full text-xs font-medium border border-indigo-200/60 dark:border-indigo-800/60 transition cursor-pointer">
                          <BookOpen className="w-3.5 h-3.5" />
                          <span>{webCount && localCount ? `已参考 ${localCount} 个本地来源、${webCount} 个外部网页来源` : webCount ? `已参考 ${webCount} 个外部网页来源` : `已参考 ${localCount} 个本地来源`}</span>
                          <span className="text-[10px] opacity-70 ml-0.5">{expandedSourcesId === m.id ? '▲ 收起' : '▼ 展开'}</span>
                        </button>
                        {expandedSourcesId === m.id && (
                          <div className="mt-2 p-3 bg-gray-50 dark:bg-gray-800/60 rounded-xl border border-gray-200/70 dark:border-gray-700 text-xs space-y-1.5 max-w-full sm:max-w-md min-w-0 break-words shadow-xs transition-all">
                            <div className="font-semibold text-gray-800 dark:text-gray-200 mb-1 flex items-center justify-between"><span>参考来源清单</span>{uniqueSources.some((s) => s.url) && <span className="text-[10px] text-gray-400 font-normal">点击链接打开来源</span>}</div>
                            {uniqueSources.map((src, i) => (
                              <div key={src.citation_id || i} className="rounded-lg p-2 hover:bg-gray-100 dark:hover:bg-gray-700/50 text-gray-700 dark:text-gray-300 space-y-1.5">
                                <div className="flex min-w-0 items-center justify-between gap-2">
                                  {src.url ? <a href={src.url} target="_blank" rel="noreferrer" className="min-w-0 font-medium truncate text-indigo-700 dark:text-indigo-300 hover:underline inline-flex items-center gap-1"><span className="truncate">{src.document}</span><ExternalLink className="w-3 h-3 shrink-0" /></a> : <span className="min-w-0 font-medium truncate">{src.document}</span>}
                                  <span className="text-[11px] text-gray-400 font-mono flex-shrink-0 ml-2">{src.section || '未标注章节'}</span>
                                </div>
                                <div className="flex flex-wrap gap-1 text-[10px] text-gray-500">
                                  {[src.source_type && sourceTypeLabel(src.source_type), src.product, src.os_family, src.software_version, src.updated_at && `更新 ${src.updated_at}`].filter(Boolean).map((tag, ti) => <span key={ti} className="rounded bg-white dark:bg-gray-900 px-1.5 py-0.5">{tag}</span>)}
                                </div>
                                {src.warnings?.length ? <div className="flex items-start gap-1 text-[10px] text-amber-600 dark:text-amber-300"><AlertTriangle className="w-3 h-3 mt-0.5 shrink-0" />{src.warnings.join('、')}</div> : null}
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    )}
                    {(isStreaming || m.latency_ms !== undefined || steps.length > 0) && (
                      <AssistantProcessPanel steps={steps} expanded={expandedProcessId === m.id} onToggle={() => setExpandedProcessId(expandedProcessId === m.id ? null : m.id)} isStreaming={isStreaming} elapsedMs={liveElapsedMs} latencyMs={m.latency_ms} />
                    )}
                    {!isStreaming && m.truncated && (
                      <div className="flex flex-wrap items-center gap-2 rounded-lg border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs text-amber-800 select-none dark:border-amber-800/60 dark:bg-amber-950/20 dark:text-amber-200" data-copilot-truncated="true">
                        <span>回答已达到单次输出长度上限，内容未完整。</span>
                        {m.id === lastAssistantId && <button type="button" disabled={loading} onClick={() => void handleSend(CONTINUE_PROMPT)} className="rounded border border-amber-300 bg-white/80 px-2 py-0.5 font-medium hover:bg-amber-100 disabled:opacity-50 dark:border-amber-700 dark:bg-gray-900/50">继续生成</button>}
                      </div>
                    )}
                    {!isStreaming && (
                      <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 pt-1 text-gray-400 select-none text-xs">
                        {selectedText?.messageId === m.id && (
                          <ActionButton type="button" icon={copiedId === `${m.id}:selection` ? Check : Copy} variant={copiedId === `${m.id}:selection` ? 'success' : copyFailedId === `${m.id}:selection` ? 'danger' : 'default'} size="sm" onPointerDown={(e) => e.preventDefault()} onClick={() => { const live = window.getSelection()?.toString() || '', saved = selectionBeforeContextMenuRef.current?.range.toString() || '', cached = selectedTextRef.current?.messageId === m.id ? selectedTextRef.current.text : ''; void handleCopyMessage(`${m.id}:selection`, live.trim() ? live : cached.trim() ? cached : saved.trim() ? saved : selectedText.text); }} className="!h-7 !px-2 !text-[11px]">
                            {copyFailedId === `${m.id}:selection` ? '复制失败' : copiedId === `${m.id}:selection` ? '已复制' : '复制选中'}
                          </ActionButton>
                        )}
                        <ActionIconButton type="button" icon={copiedId === m.id ? Check : Copy} label={copyFailedId === m.id ? '复制失败' : copiedId === m.id ? '已复制' : '复制全文'} variant={copiedId === m.id ? 'success' : copyFailedId === m.id ? 'danger' : 'default'} size="sm" onPointerDown={(e) => e.preventDefault()} onClick={() => handleCopyMessage(m.id, m.content)} />
                        <button onClick={() => void handleFeedback(m, 'positive')} disabled={feedbackMessageId === m.id} className={`hover:text-emerald-600 p-1 transition ${m.feedback === 'positive' ? 'text-emerald-600' : ''}`} title="好评（记录到反馈）"><ThumbsUp className="w-3.5 h-3.5" /></button>
                        <button onClick={() => setFeedbackReasonMessageId(m.id)} disabled={feedbackMessageId === m.id} className={`hover:text-red-500 p-1 transition ${m.feedback === 'negative' ? 'text-red-500' : ''}`} title="差评（记录改进原因）"><ThumbsDown className="w-3.5 h-3.5" /></button>
                        {(typeof m.input_tokens === 'number' || typeof m.output_tokens === 'number' || typeof m.cached_tokens === 'number') && (
                          <span className="ml-0 sm:ml-2 text-[11px] text-gray-400 dark:text-gray-500 tabular-nums select-none" data-testid="message-token-usage">输入 {m.input_tokens ?? 0} · 输出 {m.output_tokens ?? 0} · 缓存 {m.cached_tokens ?? 0}</span>
                        )}
                      </div>
                    )}
                    {feedbackReasonMessageId === m.id && (
                      <div className="flex flex-wrap items-center gap-1.5 rounded-lg border border-rose-100 bg-rose-50/70 px-2 py-1.5 text-[11px] text-rose-700 dark:border-rose-900/60 dark:bg-rose-950/20 dark:text-rose-300">
                        <span>请选择差评原因：</span>
                        {FEEDBACK_REASONS.map(([code, label]) => <button key={code} type="button" onClick={() => void handleFeedback(m, 'negative', code)} className="rounded border border-rose-200 bg-white/80 px-1.5 py-0.5 hover:bg-rose-100 dark:border-rose-900/60 dark:bg-gray-900/50">{label}</button>)}
                      </div>
                    )}
                  </div>
                );
              })}
              {pendingClarification && !messages.some((m) => m.role === 'assistant' && m.clarification?.required && m.clarification.state_id === pendingClarification.state_id && m.clarification.revision === pendingClarification.revision) && (
                <ClarificationCard clarification={pendingClarification} disabled={loading} onSelect={(opt) => handleClarificationOption(pendingClarification, opt)} onCancel={() => handleCancelClarification(pendingClarification)} />
              )}
              {loading && !streamingMessageId && <div className="flex gap-2 items-center text-xs text-indigo-500 font-medium p-2 select-none"><div className="w-4 h-4 border-2 border-indigo-500 border-t-transparent rounded-full animate-spin" />AI 正在思考中...</div>}
              {feedbackNotice && <div className="text-center text-xs text-gray-500 dark:text-gray-400">{feedbackNotice}</div>}
              {caseNotice && <div className="flex items-center justify-center gap-2 text-center text-xs text-indigo-500 dark:text-indigo-300"><span>{caseNotice}</span>{caseId && <button type="button" onClick={() => { const la = [...messages].reverse().find((i) => i.role === 'assistant'); if (la) void handleHandoffCase(la); }} className="rounded border border-indigo-200 px-2 py-0.5 hover:bg-indigo-50 dark:border-indigo-800 dark:hover:bg-indigo-950/40">交接草稿</button>}</div>}
            </div>
          )}
        </div>
        {diagnosticPlan && (
          <div className="mx-3 sm:mx-auto mb-2 w-[calc(100%-1.5rem)] sm:w-full max-w-[820px] min-w-0 rounded-xl border border-amber-200 bg-amber-50/70 px-3 py-2 text-xs dark:border-amber-900/60 dark:bg-amber-950/20">
            <div className="flex flex-wrap items-center justify-between gap-2"><span className="font-semibold text-amber-800 dark:text-amber-300">只读诊断计划 · {diagnosticPlan.playbook || 'network'}</span><span className="text-amber-700 dark:text-amber-400">默认不连接设备、不执行写操作</span></div>
            <div className="mt-2 flex flex-wrap gap-2">{(diagnosticPlan.steps || []).map((st: any) => <label key={`${st.step_no}-${st.purpose}`} className="inline-flex items-center gap-1.5 rounded border border-amber-200 bg-white/70 px-2 py-1 dark:border-amber-900/60 dark:bg-gray-900/40"><input type="checkbox" checked={authorizedDiagnosticSteps.includes(st.step_no)} onChange={(e) => setAuthorizedDiagnosticSteps((c) => e.target.checked ? [...new Set([...c, st.step_no])] : c.filter((x) => x !== st.step_no))} />{st.purpose}{st.command ? ` · ${st.command}` : ''}</label>)}</div>
            <div className="mt-2 flex flex-wrap items-center gap-2"><button type="button" onClick={() => void handleRunDiagnosticPlan()} className="rounded-lg bg-amber-600 px-2.5 py-1.5 font-semibold text-white hover:bg-amber-700">执行已授权只读检查</button><button type="button" onClick={() => setDiagnosticPlan(null)} className="rounded-lg border border-amber-200 px-2.5 py-1.5 text-amber-800 dark:border-amber-900/60 dark:text-amber-300">关闭计划</button>{diagnosticNotice && <span className="text-amber-700 dark:text-amber-300">{diagnosticNotice}</span>}</div>
            {diagnosticPlan.conclusion && <div className="mt-2 text-amber-800 dark:text-amber-300">结论：{diagnosticPlan.conclusion}</div>}
          </div>
        )}
        <CopilotComposer onSend={handleSend} selectedModel={selectedModel} onSelectModel={setSelectedModel} models={availableModels} context={copilotContext} onContextChange={setCopilotContext} attachmentNotice={attachmentNotice} onAttachmentText={handleAttachmentText} editDraft={editDraft} onEditDraftConsumed={() => setEditDraft(null)} onStop={() => abortControllerRef.current?.abort()} isStreaming={loading} disabled={loading || sessionLoadingId === activeSessionId || !activeSession} tools={copilotTools} onUploadFile={parseCopilotAttachment} />
      </div>
      <CopilotInspectorDrawer isOpen={isInspectorOpen} onClose={() => setIsInspectorOpen(false)} activeMessage={activeInspectorMsg} />
    </div>
  );
};

export default AssistantTab;
