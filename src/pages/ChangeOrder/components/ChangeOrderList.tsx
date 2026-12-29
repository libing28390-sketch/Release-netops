import { DataTable } from '../../../components/DataTable';
import React, { useCallback, useMemo } from 'react';
import {
  ClipboardList, RefreshCw, SlidersHorizontal,
  BookmarkCheck, Bookmark, Copy, Star, Eye, Pencil, Trash2,
  Clock, Zap, CheckCircle2, AlertTriangle, ChevronDown
} from 'lucide-react';
import { AnimatePresence, motion } from 'motion/react';
import Pagination from '../../../components/Pagination';
import type { ChangeOrder, Summary } from '../types';
import type { User as UserOption, SessionUser } from '../../../types';
import { STATUS_META, PRIORITY_META, ORDER_TYPE_META } from '../constants';
import { describeCurrentResponsibility, describeHandlingHint, fmtDate, fmtTime, formatLocalDateTimeInput, getChangeOrderWindowState, localDateTimeInputToIso, typeLabel, priorityLabel, statusLabel } from '../helpers';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../../../components/ui/ActionIconButton';

import { TableActionCell, TableActionHeader } from '../../../components/ui/TableActionColumn';
import { ListSearchInput, ListToolbar } from '../../../components/ui/TableListControls';
import { TicketEmptyState } from '../../../components/tickets/TicketUI';
import { fetchAllPaginatedItems } from '../../../utils/pagination';
import { TableExportMenu, type TableExportData } from '../../../components/ui/TableExportMenu';
import { useIsMobile } from '../../../hooks/useIsMobile';
import { MobileCardList, MobileCard, MobileCardField } from '../../../components/ui/MobileCardList';
interface Props {
  language: string;
  orders: ChangeOrder[];
  total: number;
  loading: boolean;
  loadError: 'permission' | 'load' | null;
  page: number;
  pageSize: number;
  setPage: (p: number) => void;
  setPageSize: (sz: number) => void;
  search: string;
  setSearch: (s: string) => void;
  statusFilter: string;
  setStatusFilter: (s: string) => void;
  priorityFilter: string;
  setPriorityFilter: (p: string) => void;
  bookmarkFilter: boolean;
  setBookmarkFilter: (b: boolean) => void;
  showAdvancedSearch: boolean;
  setShowAdvancedSearch: React.Dispatch<React.SetStateAction<boolean>>;
  requesterFilter: string;
  setRequesterFilter: (r: string) => void;
  assigneeFilter: string;
  setAssigneeFilter: (a: string) => void;
  orderTypeFilter: string;
  setOrderTypeFilter: (ot: string) => void;
  createdFrom: string;
  setCreatedFrom: (d: string) => void;
  createdTo: string;
  setCreatedTo: (d: string) => void;
  completedFrom: string;
  setCompletedFrom: (d: string) => void;
  completedTo: string;
  setCompletedTo: (d: string) => void;
  scheduledFrom: string;
  setScheduledFrom: (d: string) => void;
  scheduledTo: string;
  setScheduledTo: (d: string) => void;
  viewTab: string;
  myTodoSubTab: string;
  setMyTodoSubTab: (tab: 'review' | 'implement' | 'modify') => void;
  users: UserOption[];
  currentUser: SessionUser;
  bookmarkedIds: Set<string>;
  advancedFilterCount: number;
  fetchOrders: () => void;
  fetchSummary: () => void;
  fetchBookmarks: () => void;
  openDetail: (order: ChangeOrder) => void;
  openEdit: (order: ChangeOrder) => void;
  onCopyOrder?: (order: ChangeOrder) => void;
  handleDelete: (id: string) => void;
  summary: Summary | null;
  FEATURE_TODO_SUBTABS: boolean;
  DEFAULT_PAGE_SIZE: number;
}

export const ChangeOrderList: React.FC<Props> = ({
  language,
  orders,
  total,
  loading,
  loadError,
  page,
  pageSize,
  setPage,
  setPageSize,
  search,
  setSearch,
  statusFilter,
  setStatusFilter,
  priorityFilter,
  setPriorityFilter,
  bookmarkFilter,
  setBookmarkFilter,
  showAdvancedSearch,
  setShowAdvancedSearch,
  requesterFilter,
  setRequesterFilter,
  assigneeFilter,
  setAssigneeFilter,
  orderTypeFilter,
  setOrderTypeFilter,
  createdFrom,
  setCreatedFrom,
  createdTo,
  setCreatedTo,
  completedFrom,
  setCompletedFrom,
  completedTo,
  setCompletedTo,
  scheduledFrom,
  setScheduledFrom,
  scheduledTo,
  setScheduledTo,
  viewTab,
  myTodoSubTab,
  setMyTodoSubTab,
  users,
  currentUser,
  bookmarkedIds,
  advancedFilterCount,
  fetchOrders,
  fetchSummary,
  fetchBookmarks,
  openDetail,
  openEdit,
  onCopyOrder,
  handleDelete,
  summary,
  FEATURE_TODO_SUBTABS,
}) => {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const loadErrorMessage = loadError === 'permission'
    ? (zh ? '无权查看工单，或登录状态已失效。' : 'You are not authorized to view change orders, or your session has expired.')
    : (zh ? '工单列表加载失败。' : 'Could not load change orders.');
  const staleLoadErrorMessage = loadError === 'permission'
    ? (zh ? '无权刷新工单，或登录状态已失效；当前列表可能已过期。' : 'You are not authorized to refresh change orders, or your session has expired. The displayed results may be stale.')
    : (zh ? '工单列表刷新失败，当前显示的内容可能已过期。' : 'Could not refresh change orders. The displayed results may be stale.');
  const exportAllOrders = useCallback(async (): Promise<TableExportData> => {
    const params = new URLSearchParams({ mode: 'summary' });
    if (search) params.set('search', search);
    if (statusFilter) params.set('status', statusFilter);
    if (priorityFilter) params.set('priority', priorityFilter);
    if (requesterFilter) params.set('requester', requesterFilter);
    if (assigneeFilter) params.set('assignee', assigneeFilter);
    if (bookmarkFilter && currentUser.id) params.set('bookmarked', String(currentUser.id));
    if (orderTypeFilter) params.set('order_type', orderTypeFilter);
    if (createdFrom) params.set('created_from', localDateTimeInputToIso(createdFrom));
    if (createdTo) params.set('created_to', localDateTimeInputToIso(createdTo));
    if (completedFrom) params.set('completed_from', localDateTimeInputToIso(completedFrom));
    if (completedTo) params.set('completed_to', localDateTimeInputToIso(completedTo));
    if (scheduledFrom) params.set('scheduled_from', scheduledFrom);
    if (scheduledTo) params.set('scheduled_to', scheduledTo);
    if (viewTab === 'my_todo' && currentUser.username) {
      params.set('my_todo', currentUser.username);
    } else if (viewTab === 'group_todo') {
      params.set('group_todo', Array.isArray(currentUser.change_groups) && currentUser.change_groups.length > 0 ? currentUser.change_groups.join(',') : '__none__');
    } else if (viewTab === 'my_focus' && currentUser.id) {
      params.set('bookmarked', String(currentUser.id));
    } else if (viewTab === 'my_participated' && currentUser.username) {
      params.set('my_participated', currentUser.username);
    } else if (viewTab === 'my_drafts' && currentUser.username) {
      params.set('my_drafts', currentUser.username);
    }
    const allOrders = await fetchAllPaginatedItems<ChangeOrder>('/api/change-orders', params, 100);
    return {
      headers: [zh ? '工单号' : 'Order #', zh ? '标题' : 'Title', zh ? '类型' : 'Type', zh ? '优先级' : 'Priority', zh ? '状态' : 'Status', zh ? '申请人' : 'Requester', zh ? '创建时间' : 'Created'],
      rows: allOrders.map((order) => [
        order.order_number,
        order.title,
        typeLabel(order.order_type, language),
        priorityLabel(order.priority, language),
        statusLabel(order.status, language),
        order.requester_username || '—',
        fmtTime(order.created_at),
      ]),
    };
  }, [search, statusFilter, priorityFilter, requesterFilter, assigneeFilter, bookmarkFilter, orderTypeFilter, createdFrom, createdTo, completedFrom, completedTo, scheduledFrom, scheduledTo, viewTab, currentUser.id, currentUser.username, currentUser.change_groups, language, zh]);
  const summaryCards = useMemo(() => {
    if (!summary) return [];
    const s = summary.by_status;
    const pickTarget = (statuses: string[], fallback: string) => statuses.find((st) => (s[st] || 0) > 0) || fallback;
    const reviewingStatuses = ['initial_review', 'final_review', 'implementation_review', 'implementation_result_review', 'pending'];
    const failedRollbackStatuses = ['failed', 'rollback_in_progress', 'rolled_back'];
    const otherStatuses = ['draft', 'rejected', 'cancelled'];
    const cards = [
      { key: 'total', value: summary.total, label: zh ? '全部' : 'Total', icon: ClipboardList, color: 'text-slate-700', iconBg: 'bg-slate-100', activeRing: 'ring-[var(--ui-accent)] bg-[var(--ui-accent-subtle)]', statuses: [] as string[], target: '' },
      { key: 'reviewing', value: reviewingStatuses.reduce((sum, st) => sum + (s[st] || 0), 0), label: zh ? '审核中' : 'Reviewing', icon: Clock, color: 'text-amber-600', iconBg: 'bg-amber-50', activeRing: 'ring-amber-400 bg-amber-50/70', statuses: reviewingStatuses, target: pickTarget(reviewingStatuses, 'initial_review') },
      { key: 'approved', value: s.approved || 0, label: zh ? '待实施' : 'Approved', icon: CheckCircle2, color: 'text-blue-600', iconBg: 'bg-blue-50', activeRing: 'ring-blue-400 bg-blue-50/70', statuses: ['approved'], target: 'approved' },
      { key: 'implementing', value: (s.implementing || 0) + (s.executing || 0), label: zh ? '实施中' : 'Implementing', icon: Zap, color: 'text-cyan-600', iconBg: 'bg-cyan-50', activeRing: 'ring-cyan-400 bg-cyan-50/70', statuses: ['implementing', 'executing'], target: 'implementing' },
      { key: 'completed', value: s.completed || 0, label: zh ? '已完成' : 'Completed', icon: CheckCircle2, color: 'text-emerald-600', iconBg: 'bg-emerald-50', activeRing: 'ring-emerald-400 bg-emerald-50/70', statuses: ['completed'], target: 'completed' },
      { key: 'failed_rollback', value: failedRollbackStatuses.reduce((sum, st) => sum + (s[st] || 0), 0), label: zh ? '失败/回退' : 'Failed / Rollback', icon: AlertTriangle, color: 'text-violet-600', iconBg: 'bg-violet-50', activeRing: 'ring-violet-400 bg-violet-50/70', statuses: failedRollbackStatuses, target: pickTarget(failedRollbackStatuses, 'failed') },
    ];
    const otherCount = otherStatuses.reduce((sum, st) => sum + (s[st] || 0), 0);
    if (otherCount > 0) {
      cards.push({ key: 'other', value: otherCount, label: zh ? '草稿/其他' : 'Draft / Other', icon: ClipboardList, color: 'text-slate-500', iconBg: 'bg-slate-100', activeRing: 'ring-slate-400 bg-slate-50', statuses: otherStatuses, target: pickTarget(otherStatuses, 'draft') });
    }
    return cards;
  }, [summary, zh]);
  const statusOptions = useMemo(() => {
    const entries = Object.entries(STATUS_META);
    if (viewTab === 'group_todo') return entries.filter(([k]) => k === 'initial_review' || k === 'final_review');
    if (viewTab === 'my_todo') return entries.filter(([k]) => !['completed', 'rolled_back', 'cancelled'].includes(k));
    return entries;
  }, [viewTab]);
  return (
    <div className="min-w-0 shrink-0">
      <div className="bg-[var(--ui-surface)] rounded-xl border border-[var(--ui-border)] shadow-sm overflow-hidden">
        {/* ── Summary Pills (only on "all" view) ── */}
        {viewTab === 'all' && summaryCards.length > 0 && (
          <div className="flex flex-nowrap items-center gap-1.5 overflow-x-auto border-b border-[var(--ui-border)] bg-[var(--ui-surface-muted)]/40 px-3 py-2 [scrollbar-width:none] sm:flex-wrap sm:px-4 [&::-webkit-scrollbar]:hidden" aria-label={zh ? '工单数量概览' : 'Change order summary'}>
            {summaryCards.map((card) => {
              const isActive = card.key === 'total' ? !statusFilter : card.statuses.includes(statusFilter);
              return (
                <button
                  key={card.key}
                  type="button"
                  aria-pressed={isActive}
                  onClick={() => {
                    if (card.key === 'total') setStatusFilter('');
                    else setStatusFilter(isActive ? '' : card.target);
                    setPage(1);
                  }}
                  className={`inline-flex shrink-0 whitespace-nowrap items-center gap-1.5 rounded-full border px-2.5 py-1.5 text-xs transition-all sm:py-1 ${
                    isActive
                      ? `border-transparent ring-1 font-semibold ${card.activeRing}`
                      : 'border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:border-[var(--ui-accent)]/50 hover:text-[var(--ui-fg)]'
                  }`}
                >
                  <card.icon size={12} className={card.color} />
                  <span>{card.label}</span>
                  <strong className={`tabular-nums ${card.color}`}>{card.value}</strong>
                </button>
              );
            })}
          </div>
        )}
        {/* ── Filters bar ── */}
        <ListToolbar className="gap-2 border-b border-[var(--ui-border)] p-3 sm:px-4 sm:py-3">
          <ListSearchInput language={language} aria-label={zh ? '搜索工单号或标题' : 'Search order number or title'} value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} onClear={() => { setSearch(''); setPage(1); }} placeholder={zh ? '搜索工单号或标题' : 'Search order number or title'} className="w-full min-w-0 sm:min-w-[220px] sm:flex-1" />
          {viewTab !== 'my_drafts' && (
            <select
              aria-label={zh ? '按状态筛选工单' : 'Filter change orders by status'}
              title={zh ? '按状态筛选' : 'Filter by status'}
              value={statusFilter}
              onChange={e => { setStatusFilter(e.target.value); setPage(1); }}
              className="min-w-[120px] flex-1 bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)] sm:flex-none"
            >
              <option value="">{zh ? '全部状态' : 'All Status'}</option>
              {statusOptions.map(([k, v]) => ( <option key={k} value={k}>{v.label[zh ? 'zh' : 'en']}</option> ))}
            </select>
          )}
          <select
            aria-label={zh ? '按优先级筛选工单' : 'Filter change orders by priority'}
            title={zh ? '按优先级筛选' : 'Filter by priority'}
            value={priorityFilter}
            onChange={e => { setPriorityFilter(e.target.value); setPage(1); }}
            className="min-w-[120px] flex-1 bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)] sm:flex-none"
          >
            <option value="">{zh ? '全部优先级' : 'All Priority'}</option>
            {Object.entries(PRIORITY_META).map(([k, v]) => ( <option key={k} value={k}>{v.label[zh ? 'zh' : 'en']}</option> ))}
          </select>
          <button
            type="button"
            aria-expanded={showAdvancedSearch}
            onClick={() => setShowAdvancedSearch(v => !v)}
            className={`inline-flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs font-medium border transition-all ${
              showAdvancedSearch || advancedFilterCount > 0
                ? 'bg-[var(--ui-accent-subtle)] text-[var(--ui-accent)] border-[var(--ui-accent)]'
                : 'bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] border-[var(--ui-border)] hover:border-[var(--ui-accent)] hover:text-[var(--ui-accent)]'
            }`}
          >
            <SlidersHorizontal size={12} />
            {zh ? '高级筛选' : 'Advanced'}
            {advancedFilterCount > 0 && (
              <span className="ml-0.5 px-1.5 py-0.5 rounded-full text-[11px] font-bold bg-[var(--ui-accent)] text-white leading-none">{advancedFilterCount}</span>
            )}
            <ChevronDown size={11} className={`transition-transform ${showAdvancedSearch ? 'rotate-180' : ''}`} />
          </button>
          <ActionIconButton icon={bookmarkFilter ? BookmarkCheck : Bookmark} label={zh ? (bookmarkFilter ? '显示全部工单' : '只看收藏工单') : (bookmarkFilter ? 'Show all change orders' : 'Show bookmarked change orders')} aria-pressed={bookmarkFilter} variant={bookmarkFilter ? 'accent' : 'default'} onClick={() => { setBookmarkFilter(!bookmarkFilter); setPage(1); }} />
          <ActionIconButton icon={RefreshCw} label={zh ? '刷新工单列表' : 'Refresh change order list'} disabled={loading} iconClassName={loading ? 'animate-spin' : ''} onClick={() => { void fetchOrders(); fetchSummary(); fetchBookmarks(); }} />
          {isMobile && <TableExportMenu filename="change-orders" language={zh ? 'zh' : 'en'} disabled={loading || total === 0} exportData={exportAllOrders} />}
          {(search || statusFilter || priorityFilter || advancedFilterCount > 0) && <ActionButton onClick={() => { setSearch(''); setStatusFilter(''); setPriorityFilter(''); setRequesterFilter(''); setAssigneeFilter(''); setBookmarkFilter(false); setOrderTypeFilter(''); setCreatedFrom(''); setCreatedTo(''); setCompletedFrom(''); setCompletedTo(''); setScheduledFrom(''); setScheduledTo(''); setPage(1); }}>{zh ? '重置' : 'Reset'}</ActionButton>}
        </ListToolbar>
        {/* ── Advanced search panel ── */}
        <AnimatePresence>
          {showAdvancedSearch && (
            <motion.div
              key="advanced-search-panel"
              initial={{ height: 0, opacity: 0 }}
              animate={{ height: 'auto', opacity: 1 }}
              exit={{ height: 0, opacity: 0 }}
              transition={{ duration: 0.2 }}
              className="overflow-hidden"
            >
              <div className="space-y-3 border-t border-[var(--ui-border)] px-3 pb-3 pt-3 sm:px-4 sm:pb-4">
                {/* Row 1: Creator / Assignee / Order Type */}
                <div className="flex flex-wrap gap-3 items-end">
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '创建人' : 'Creator'}</label>
                    <select
                      value={requesterFilter}
                      onChange={e => { setRequesterFilter(e.target.value); setPage(1); }}
                      title={zh ? '按创建人筛选' : 'Filter by creator'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    >
                      <option value="">{zh ? '全部创建人' : 'All Creators'}</option>
                      {users.map(u => (
                        <option key={u.id} value={u.username}>{u.username}{u.group_name ? ` · ${u.group_name}` : ''}</option>
                      ))}
                    </select>
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '处理人' : 'Assignee'}</label>
                    <select
                      value={assigneeFilter}
                      onChange={e => { setAssigneeFilter(e.target.value); setPage(1); }}
                      title={zh ? '按处理人筛选' : 'Filter by assignee'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    >
                      <option value="">{zh ? '全部处理人' : 'All Assignees'}</option>
                      {users.filter(u => u.role !== 'Viewer').map(u => (
                        <option key={u.id} value={u.username}>{u.username}{u.group_name ? ` · ${u.group_name}` : ''}</option>
                      ))}
                    </select>
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '工单类型' : 'Order Type'}</label>
                    <select
                      value={orderTypeFilter}
                      onChange={e => { setOrderTypeFilter(e.target.value); setPage(1); }}
                      title={zh ? '按类型筛选' : 'Filter by type'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    >
                      <option value="">{zh ? '全部类型' : 'All Types'}</option>
                      {Object.entries(ORDER_TYPE_META).map(([k, v]) => ( <option key={k} value={k}>{v.label[zh ? 'zh' : 'en']}</option> ))}
                    </select>
                  </div>
                </div>
                {/* Row 2: Date range filters */}
                <div className="flex flex-wrap gap-3 items-end">
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '创建时间（从）' : 'Created From'}</label>
                    <input
                      type="datetime-local"
                      value={createdFrom}
                      onChange={e => { setCreatedFrom(e.target.value); setPage(1); }}
                      title={zh ? '创建时间（从）' : 'Created From'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '创建时间（至）' : 'Created To'}</label>
                    <input
                      type="datetime-local"
                      value={createdTo}
                      onChange={e => { setCreatedTo(e.target.value); setPage(1); }}
                      title={zh ? '创建时间（至）' : 'Created To'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '完成时间（从）' : 'Completed From'}</label>
                    <input
                      type="datetime-local"
                      value={completedFrom}
                      onChange={e => { setCompletedFrom(e.target.value); setPage(1); }}
                      title={zh ? '完成时间（从）' : 'Completed From'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '完成时间（至）' : 'Completed To'}</label>
                    <input
                      type="datetime-local"
                      value={completedTo}
                      onChange={e => { setCompletedTo(e.target.value); setPage(1); }}
                      title={zh ? '完成时间（至）' : 'Completed To'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                </div>
                {/* Row 3: Scheduled range + Quick presets + Clear */}
                <div className="flex flex-wrap gap-3 items-end">
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '计划开始（从）' : 'Scheduled From'}</label>
                    <input
                      type="datetime-local"
                      value={scheduledFrom}
                      onChange={e => { setScheduledFrom(e.target.value); setPage(1); }}
                      title={zh ? '计划开始（从）' : 'Scheduled From'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                  <div className="w-full min-w-0 sm:w-auto sm:min-w-[170px]">
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '计划结束（至）' : 'Scheduled To'}</label>
                    <input
                      type="datetime-local"
                      value={scheduledTo}
                      onChange={e => { setScheduledTo(e.target.value); setPage(1); }}
                      title={zh ? '计划结束（至）' : 'Scheduled To'}
                      className="w-full bg-[var(--ui-surface)] border border-[var(--ui-border)] rounded-xl px-3 py-2 text-xs outline-none focus:border-[var(--ui-accent)]"
                    />
                  </div>
                  {/* Quick date presets */}
                  <div>
                    <label className="block text-[11px] font-semibold text-[var(--ui-fg-muted)] mb-1">{zh ? '快捷选择' : 'Quick Range'}</label>
                    <div className="flex flex-wrap gap-1.5">
                      {([
                        { label: zh ? '今天' : 'Today', days: 0 },
                        { label: zh ? '近7天' : '7d', days: 7 },
                        { label: zh ? '近30天' : '30d', days: 30 },
                        { label: zh ? '近90天' : '90d', days: 90 },
                      ] as const).map(preset => (
                        <button
                          key={preset.days}
                          onClick={() => {
                            const now = new Date();
                            const to = formatLocalDateTimeInput(now);
                            const from = preset.days === 0
                              ? formatLocalDateTimeInput(new Date(now.getFullYear(), now.getMonth(), now.getDate()))
                              : formatLocalDateTimeInput(new Date(now.getTime() - preset.days * 86400000));
                            setCreatedFrom(from);
                            setCreatedTo(to);
                            setPage(1);
                          }}
                          className="px-2.5 py-1.5 rounded-lg text-[11px] font-medium border border-[var(--ui-border)] bg-[var(--ui-surface)] text-[var(--ui-fg-muted)] hover:text-[var(--ui-accent)] hover:border-[var(--ui-accent)] transition-all"
                        >
                          {preset.label}
                        </button>
                      ))}
                    </div>
                  </div>
                  {/* Clear all advanced filters */}
                  {advancedFilterCount > 0 && (
                    <button
                      onClick={() => {
                        setRequesterFilter(''); setAssigneeFilter(''); setBookmarkFilter(false);
                        setOrderTypeFilter('');
                        setCreatedFrom(''); setCreatedTo('');
                        setCompletedFrom(''); setCompletedTo('');
                        setScheduledFrom(''); setScheduledTo('');
                        setPage(1);
                      }}
                      className="px-3 py-2 rounded-xl text-xs font-medium text-rose-500 bg-rose-50 border border-rose-200 hover:bg-rose-100 transition-all"
                    >
                      {zh ? '清空高级筛选' : 'Clear advanced'}
                    </button>
                  )}
                </div>
              </div>
            </motion.div>
          )}
        </AnimatePresence>
        {/* ── My-Todo Sub-tabs (待我审核 / 待我实施 / 待我修改) ── */}
        {FEATURE_TODO_SUBTABS && viewTab === 'my_todo' && (
            <div className="flex items-center gap-1 overflow-x-auto border-b border-[var(--ui-border)] px-3 pt-3 pb-0 [scrollbar-width:none] sm:px-4 [&::-webkit-scrollbar]:hidden">
              {([
                { key: 'review',     zh: '待我审核', en: 'Pending Review' },
                { key: 'implement',  zh: '待我实施', en: 'Pending Implementation' },
                { key: 'modify',     zh: '待我修改', en: 'Pending Modification' },
              ] as const).map(tab => (
                <button
                  key={tab.key}
                  type="button"
                  aria-pressed={myTodoSubTab === tab.key}
                  onClick={() => { setMyTodoSubTab(tab.key); setPage(1); }}
                  className={`shrink-0 whitespace-nowrap rounded-t-xl border-b-2 px-3 py-2 text-sm font-medium transition-all -mb-px sm:px-4 ${
                    myTodoSubTab === tab.key
                      ? 'border-[var(--ui-accent)] text-[var(--ui-accent)] bg-[var(--ui-accent-subtle)]'
                      : 'border-transparent text-[var(--ui-fg-muted)] hover:text-[var(--ui-fg)] hover:border-black/20'
                  }`}
                >
                  {zh ? tab.zh : tab.en}
                </button>
              ))}
            </div>
          )}
          {loadError && orders.length > 0 && (
            <div role="alert" className="flex flex-wrap items-center gap-3 border-b border-rose-200 bg-rose-50/80 px-5 py-3 text-sm text-rose-800">
              <span className="min-w-0 flex-1">{staleLoadErrorMessage}</span>
              <button type="button" onClick={() => void fetchOrders()} disabled={loading} className="shrink-0 rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold hover:bg-rose-100 disabled:cursor-not-allowed disabled:opacity-50">
                {zh ? '重试' : 'Retry'}
              </button>
            </div>
          )}
          {loading && orders.length === 0 ? (
            <div role="status" aria-live="polite" className="flex items-center justify-center py-24 text-[var(--ui-fg-subtle)]">
              <RefreshCw size={18} className="animate-spin mr-2" /> {zh ? '加载中...' : 'Loading...'}
            </div>
          ) : loadError && orders.length === 0 ? (
            <div role="alert" className="flex flex-col items-center justify-center gap-3 py-24 text-center">
              <p className="text-sm text-rose-700">{loadErrorMessage}</p>
              <button type="button" onClick={() => void fetchOrders()} disabled={loading} className="rounded-lg border border-rose-300 px-3 py-1.5 text-xs font-semibold text-rose-800 hover:bg-rose-50 disabled:cursor-not-allowed disabled:opacity-50">
                {zh ? '重试' : 'Retry'}
              </button>
            </div>
          ) : orders.length === 0 ? (
            <TicketEmptyState title={zh ? '暂无变更工单' : 'No change orders'} description={zh ? '当前视图没有匹配的变更单，可调整筛选条件后查看。' : 'No change orders match this view. Adjust the filters to broaden the results.'} />
          ) : isMobile ? (
            <div className="p-3" data-testid="change-order-mobile-list">
              <MobileCardList>
                {orders.map((order) => {
                  const sm = STATUS_META[order.status] || STATUS_META.draft;
                  const pm = PRIORITY_META[order.priority] || PRIORITY_META.medium;
                  const responsibility = describeCurrentResponsibility(order, language);
                  const handlingHint = describeHandlingHint(order, language);
                  const showWindowPill = ['approved', 'implementing', 'executing'].includes(order.status) && Boolean(order.scheduled_start);
                  const windowState = showWindowPill ? getChangeOrderWindowState(order) : 'invalid';
                  const windowExpired = order.status === 'approved' && windowState === 'ended';
                  const canCopyExpired = order.status === 'approved' && windowState === 'ended' && Boolean(onCopyOrder);
                  const canEdit = ['draft', 'rejected'].includes(order.status) && order.requester_username === currentUser.username;
                  const canDelete = ['draft', 'cancelled'].includes(order.status) && currentUser.role === 'Administrator';
                  return (
                    <MobileCard
                      key={order.id}
                      onClick={() => openDetail(order)}
                      title={order.title || (zh ? '未命名工单' : 'Untitled order')}
                      subtitle={(
                        <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5 font-mono text-[11px]">
                          <span className="inline-flex items-center gap-1 font-semibold">
                            {bookmarkedIds.has(order.id) && <Star size={10} className="shrink-0 fill-amber-400 text-amber-400" />}
                            {order.order_number}
                          </span>
                          <span className="font-sans">{typeLabel(order.order_type, language)}</span>
                        </span>
                      )}
                      badge={(
                        <span className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ${sm.bg} ${sm.ring}`}>
                          <span className={`h-1.5 w-1.5 rounded-full ${sm.dot}`} />
                          {statusLabel(order.status, language)}
                        </span>
                      )}
                      actions={(
                        <>
                          <button
                            type="button"
                            aria-label={zh ? `查看工单 ${order.order_number}` : `View change order ${order.order_number}`}
                            onClick={() => openDetail(order)}
                            className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-xs font-medium text-[var(--ui-fg)] active:bg-[var(--ui-surface-muted)]"
                          >
                            <Eye size={14} />
                            {zh ? '查看' : 'View'}
                          </button>
                          {canCopyExpired && onCopyOrder && (
                            <button
                              type="button"
                              aria-label={zh ? `复制重提 ${order.order_number}` : `Copy & resubmit ${order.order_number}`}
                              onClick={() => onCopyOrder(order)}
                              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-[var(--ui-accent)]/35 bg-[var(--ui-accent-subtle)] px-3 text-xs font-medium text-[var(--ui-accent)] active:opacity-80"
                            >
                              <Copy size={14} />
                              {zh ? '复制重提' : 'Copy'}
                            </button>
                          )}
                          {canEdit && (
                            <button
                              type="button"
                              aria-label={zh ? `编辑工单 ${order.order_number}` : `Edit change order ${order.order_number}`}
                              onClick={() => openEdit(order)}
                              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 text-xs font-medium text-[var(--ui-fg)] active:bg-[var(--ui-surface-muted)]"
                            >
                              <Pencil size={14} />
                              {zh ? '编辑' : 'Edit'}
                            </button>
                          )}
                          {canDelete && (
                            <button
                              type="button"
                              aria-label={zh ? `删除工单 ${order.order_number}` : `Delete change order ${order.order_number}`}
                              onClick={() => handleDelete(order.id)}
                              className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-rose-200 bg-rose-50 px-3 text-xs font-medium text-rose-700 active:bg-rose-100"
                            >
                              <Trash2 size={14} />
                              {zh ? '删除' : 'Delete'}
                            </button>
                          )}
                        </>
                      )}
                    >
                      <MobileCardField
                        label={zh ? '优先级' : 'Priority'}
                        value={(
                          <span data-testid="priority-badge" className={`inline-flex items-center rounded-lg px-2 py-0.5 text-[11px] font-medium ${pm.bg} ${pm.color}`}>
                            {priorityLabel(order.priority, language)}
                          </span>
                        )}
                      />
                      <MobileCardField
                        label={zh ? '当前处理' : 'Current handling'}
                        value={(
                          <span className="inline-flex flex-col items-end">
                            <span>{responsibility.owner}</span>
                            {handlingHint && (
                              <span className={`text-[11px] ${windowExpired ? 'font-medium text-rose-600' : 'text-[var(--ui-fg-muted)]'}`}>{handlingHint}</span>
                            )}
                          </span>
                        )}
                      />
                      <MobileCardField
                        label={zh ? '实施窗口' : 'Change window'}
                        value={order.scheduled_start ? (
                          <span className="inline-flex flex-col items-end gap-0.5 tabular-nums">
                            <span>{fmtTime(order.scheduled_start)} — {order.scheduled_end ? fmtTime(order.scheduled_end) : '—'}</span>
                            {showWindowPill && windowState !== 'invalid' && (
                              <span className={`inline-flex items-center rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                                windowState === 'ended'
                                  ? 'bg-rose-50 text-rose-700 ring-1 ring-rose-200'
                                  : windowState === 'open'
                                    ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200'
                                    : 'bg-slate-100 text-slate-600 ring-1 ring-slate-200'
                              }`}>
                                {windowState === 'ended' ? (zh ? '已过期' : 'Expired') : windowState === 'open' ? (zh ? '窗口内' : 'In window') : (zh ? '未开始' : 'Not started')}
                              </span>
                            )}
                          </span>
                        ) : '—'}
                      />
                      <MobileCardField label={zh ? '申请人' : 'Requester'} value={order.requester_username || '—'} />
                    </MobileCard>
                  );
                })}
              </MobileCardList>
            </div>
          ) : (
            <DataTable unstyled exportConfig={{ filename: 'change-orders', language: zh ? 'zh' : 'en', disabled: loading || total === 0, exportData: exportAllOrders }} className="nx-data-table min-w-[1100px] text-[13px]">
              <thead className="sticky top-0 z-10 bg-[var(--ui-surface-muted)] border-b border-[var(--ui-border)]">
                <tr className="text-[var(--ui-fg-muted)] text-xs">
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '工单号' : 'Order #'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '标题' : 'Title'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '类型' : 'Type'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '优先级' : 'Priority'}</th>
                  <th className="text-center px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '状态' : 'Status'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '当前处理' : 'Current handling'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '申请人' : 'Requester'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '实施窗口' : 'Change window'}</th>
                  <th className="text-left px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '创建时间' : 'Created'}</th>
                  <TableActionHeader className="text-right px-3 py-2.5 font-semibold whitespace-nowrap">{zh ? '操作' : 'Actions'}</TableActionHeader>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--ui-border)]">
                {orders.map((order) => {
                  const sm = STATUS_META[order.status] || STATUS_META.draft;
                  const pm = PRIORITY_META[order.priority] || PRIORITY_META.medium;
                  const responsibility = describeCurrentResponsibility(order, language);
                  const handlingHint = describeHandlingHint(order, language);
                  const showWindowPill = ['approved', 'implementing', 'executing'].includes(order.status) && Boolean(order.scheduled_start);
                  const windowState = showWindowPill ? getChangeOrderWindowState(order) : 'invalid';
                  const windowExpired = order.status === 'approved' && windowState === 'ended';
                  return (
                    <tr key={order.id} onClick={() => openDetail(order)} className="cursor-pointer transition-colors hover:bg-[var(--ui-surface-muted)]" >
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className="inline-flex items-center gap-1 font-mono text-xs font-semibold tracking-wide text-[var(--ui-fg-muted)]">
                          {bookmarkedIds.has(order.id) && <Star size={10} className="text-amber-400 fill-amber-400 flex-shrink-0" />}
                          {order.order_number}
                        </span>
                      </td>
                      <td className="max-w-[280px] px-3 py-2.5">
                        <button type="button" className="block max-w-[280px] truncate text-left font-medium text-[var(--ui-fg)] hover:text-[var(--ui-accent)]" title={order.title} onClick={(event) => { event.stopPropagation(); openDetail(order); }}>
                          {order.title || (zh ? '未命名工单' : 'Untitled order')}
                        </button>
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-xs text-[var(--ui-fg-muted)]">
                        {typeLabel(order.order_type, language)}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap">
                        <span className={`inline-flex items-center px-2 py-0.5 rounded-lg text-xs font-medium ${pm.bg} ${pm.color}`}>
                          {priorityLabel(order.priority, language)}
                        </span>
                      </td>
                      <td className="px-3 py-2.5 text-center whitespace-nowrap">
                        <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-medium ring-1 ${sm.bg} ${sm.ring}`}>
                          <span className={`w-1.5 h-1.5 rounded-full ${sm.dot}`} />
                          {statusLabel(order.status, language)}
                        </span>
                      </td>
                      <td className="px-3 py-2.5">
                        <div className="max-w-[160px] truncate text-[13px] font-medium text-[var(--ui-fg)]" title={responsibility.owner}>{responsibility.owner}</div>
                        {handlingHint && (
                          <div className={`mt-0.5 text-xs ${windowExpired ? 'font-medium text-rose-600' : 'text-[var(--ui-fg-muted)]'}`}>{handlingHint}</div>
                        )}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-xs text-[var(--ui-fg-muted)]">
                        {order.requester_username || '—'}
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-xs text-[var(--ui-fg-muted)]">
                        {order.scheduled_start ? (
                          <div className="space-y-0.5">
                            <time dateTime={order.scheduled_start} title={fmtDate(order.scheduled_start)} className="block tabular-nums">{fmtTime(order.scheduled_start)}</time>
                            <div className="flex items-center gap-1.5">
                              <time dateTime={order.scheduled_end} title={order.scheduled_end ? fmtDate(order.scheduled_end) : undefined} className="tabular-nums">{zh ? '至 ' : 'to '}{order.scheduled_end ? fmtTime(order.scheduled_end) : '—'}</time>
                              {showWindowPill && windowState !== 'invalid' && (
                                <span className={`inline-flex items-center rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                                  windowState === 'ended'
                                    ? 'bg-rose-50 text-rose-700 ring-1 ring-rose-200'
                                    : windowState === 'open'
                                      ? 'bg-emerald-50 text-emerald-700 ring-1 ring-emerald-200'
                                      : 'bg-slate-100 text-slate-600 ring-1 ring-slate-200'
                                }`}>
                                  {windowState === 'ended' ? (zh ? '已过期' : 'Expired') : windowState === 'open' ? (zh ? '窗口内' : 'In window') : (zh ? '未开始' : 'Not started')}
                                </span>
                              )}
                            </div>
                          </div>
                        ) : '—'}
                      </td>
                      <td className="px-3 py-2.5 whitespace-nowrap text-xs text-[var(--ui-fg-muted)] tabular-nums">
                        <time dateTime={order.created_at} title={fmtDate(order.created_at)}>{fmtTime(order.created_at)}</time>
                      </td>
                      <TableActionCell className="px-3 py-2.5 text-right whitespace-nowrap">
                        <ActionIconGroup label={zh ? '工单操作' : 'Change order actions'}>
                          <ActionIconButton
                            icon={Eye}
                            label={zh ? `查看工单 ${order.order_number}` : `View change order ${order.order_number}`}
                            onClick={(e) => { e.stopPropagation(); openDetail(order); }}
                          />
                          {order.status === 'approved' && windowState === 'ended' && onCopyOrder && (
                            <ActionIconButton
                              icon={Copy}
                              label={zh ? `复制重提 ${order.order_number}` : `Copy & resubmit ${order.order_number}`}
                              onClick={(e) => { e.stopPropagation(); onCopyOrder(order); }}
                            />
                          )}
                          {['draft', 'rejected'].includes(order.status) && order.requester_username === currentUser.username && (
                            <ActionIconButton
                              icon={Pencil}
                              label={zh ? `编辑工单 ${order.order_number}` : `Edit change order ${order.order_number}`}
                              onClick={(e) => { e.stopPropagation(); openEdit(order); }}
                            />
                          )}
                          {['draft', 'cancelled'].includes(order.status) && currentUser.role === 'Administrator' && (
                            <ActionIconButton
                              icon={Trash2}
                              label={zh ? `删除工单 ${order.order_number}` : `Delete change order ${order.order_number}`}
                              variant="danger"
                              onClick={(e) => { e.stopPropagation(); handleDelete(order.id); }}
                            />
                          )}
                        </ActionIconGroup>
                      </TableActionCell>
                    </tr>
                  );
                })}
              </tbody>
            </DataTable>
          )}
        <div className="border-t border-[var(--ui-border)]">
          <Pagination
            currentPage={page}
            itemsPerPage={pageSize}
            totalItems={total}
            onPageChange={setPage}
            onItemsPerPageChange={(v) => { setPageSize(v); setPage(1); }}
            language={language}
            alwaysVisible
          />
        </div>
      </div>
    </div>
  );
};

