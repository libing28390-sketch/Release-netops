import { useMemo, useState } from 'react';
import { Tags, Plus, Pencil, Trash2, RefreshCw, Hash, ChevronDown, ChevronRight, Server, Shield, Cpu, Globe, Layers, Settings2, BarChart3, AlertCircle } from 'lucide-react';
import type { TagDefinition, TagCategory, TagStatistics } from '../types';
import { TAG_CATEGORY_LABELS } from '../types';
import { apiRequest } from '../api/http';
import { useApiMutation, useApiQuery } from '../hooks/useApiQuery';
import PageHero from '../components/PageHero';
import { ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { CrudModal, SchemaForm, VirtualDataTable, type FieldSpec, type VirtualColumnDef } from '../components/ui';
import { useIsMobile } from '../hooks/useIsMobile';
import { MobileCard, MobileCardField, MobileCardList } from '../components/ui/MobileCardList';

interface TagManagementTabProps { language: string; t: (key: string) => string; currentUser?: { role?: string };}

interface TagFormValues extends Record<string, unknown> {
  category: TagCategory;
  code: string;
  label: string;
  label_zh: string;
  color: string;
  icon: string;
  description: string;
  sort_order: number | '';
}

const CATEGORY_META: Record<string, { icon: typeof Tags; color: string }> = {
  business: { icon: Layers, color: 'text-blue-600' },
  environment: { icon: Globe, color: 'text-cyan-600' },
  network_zone: { icon: Server, color: 'text-violet-600' },
  operations: { icon: Settings2, color: 'text-rose-600' },
  security: { icon: Shield, color: 'text-red-600' },
  project: { icon: Hash, color: 'text-slate-600' },
  lifecycle: { icon: BarChart3, color: 'text-amber-600' },
  technology: { icon: Cpu, color: 'text-indigo-600' },
  system_auto: { icon: Cpu, color: 'text-emerald-600' },
};

const CATEGORIES: TagCategory[] = [ 'business', 'environment', 'network_zone', 'operations', 'security', 'project', 'lifecycle', 'technology', 'system_auto', ];
const CREATABLE_CATEGORIES: TagCategory[] = CATEGORIES.filter((c) => c !== 'system_auto');

const EMPTY_FORM: TagFormValues = { category: 'business', code: '', label: '', label_zh: '', color: '', icon: '', description: '', sort_order: 0, };

const TAG_CODE_RE = /^[a-z][a-z0-9]*(?:[._-][a-z0-9]+)*$/;

export default function TagManagementTab({ language, currentUser }: TagManagementTabProps) {
  const zh = language === 'zh';
  const isMobile = useIsMobile();
  const canManageTags = currentUser?.role === 'Administrator';
  const [mobileSearch, setMobileSearch] = useState('');
  const [categoryFilter, setCategoryFilter] = useState<TagCategory | ''>('');
  const [usageFilter, setUsageFilter] = useState('');
  const [activityFilter, setActivityFilter] = useState('');
  const [categoryPanelCollapsed, setCategoryPanelCollapsed] = useState(false);
  const [showModal, setShowModal] = useState(false);
  const [editingTag, setEditingTag] = useState<TagDefinition | null>(null);
  const [formData, setFormData] = useState<TagFormValues>(EMPTY_FORM);
  const [formError, setFormError] = useState('');
  const [deleteTarget, setDeleteTarget] = useState<TagDefinition | null>(null);
  const tagsUrl = categoryFilter ? `/api/tags/definitions?category=${categoryFilter}` : '/api/tags/definitions';
  const tagsQuery = useApiQuery<{ data?: TagDefinition[] }>(tagsUrl, { staleTimeMs: 15_000 });
  const statsQuery = useApiQuery<{ data?: TagStatistics }>('/api/tags/statistics', { staleTimeMs: 15_000 });
  const tags = tagsQuery.data?.data ?? [];
  const stats = statsQuery.data?.data ?? null;
  const saveMutation = useApiMutation(async (values: TagFormValues) => {
    const payload = { ...values, code: values.code.trim().toLowerCase(), sort_order: Number(values.sort_order) || 0, };
    if (editingTag) {
      await apiRequest(`/api/tags/definitions/${editingTag.id}`, {
        method: 'PUT',
        body: JSON.stringify({
          label: payload.label,
          label_zh: payload.label_zh,
          color: payload.color,
          icon: payload.icon,
          description: payload.description,
          sort_order: payload.sort_order,
        }),
      });
    } else {
      await apiRequest('/api/tags/definitions', { method: 'POST', body: JSON.stringify(payload), });
    }
  }, {invalidateKeys: ['/api/tags/definitions', '/api/tags/statistics'], onSuccess: () => setShowModal(false), onError: (err) => setFormError(err.message),});
  const deleteMutation = useApiMutation(async (tag: TagDefinition) => {
    await apiRequest(`/api/tags/definitions/${tag.id}`, { method: 'DELETE' });
  }, {invalidateKeys: ['/api/tags/definitions', '/api/tags/statistics'], onSuccess: () => setDeleteTarget(null),});
  const filtered = useMemo(() => (
    tags
      .filter((tag) => {
        if (usageFilter === 'used' && (tag.assignment_count || 0) === 0) return false;
        if (usageFilter === 'unused' && (tag.assignment_count || 0) > 0) return false;
        if (activityFilter === 'active' && tag.is_active === 0) return false;
        if (activityFilter === 'inactive' && tag.is_active !== 0) return false;
        return true;
      })
      .sort((a, b) => (a.sort_order - b.sort_order) || a.code.localeCompare(b.code))
  ), [activityFilter, tags, usageFilter]);
  const openCreateModal = () => { setEditingTag(null); setFormData(EMPTY_FORM); setFormError(''); setShowModal(true); };
  const openEditModal = (tag: TagDefinition) => {
    setEditingTag(tag);
    setFormData({
      category: tag.category,
      code: tag.code,
      label: tag.label,
      label_zh: tag.label_zh || '',
      color: tag.color || '',
      icon: tag.icon || '',
      description: tag.description || '',
      sort_order: tag.sort_order ?? 0,
    });
    setFormError('');
    setShowModal(true);
  };
  const handleSave = async () => {
    const code = formData.code.trim().toLowerCase();
    if (!code || !formData.label.trim()) {
      setFormError(zh ? '标签代码和英文标签不能为空' : 'Code and label are required');
      return;
    }
    if (!TAG_CODE_RE.test(code) || code.length > 96) {
      setFormError(zh
        ? '标签代码必须以小写字母开头，仅可使用小写字母、数字、点、短横线或下划线，最长 96 个字符'
        : 'Code must start with a lowercase letter and contain only lowercase letters, digits, dot, dash, or underscore (max 96 characters)');
      return;
    }
    setFormError('');
    await saveMutation.mutate(formData);
  };
  const formFields = useMemo<FieldSpec<TagFormValues>[]>(() => [
    {
      name: 'category',
      label: { zh: '分类', en: 'Category' },
      type: 'select',
      disabled: Boolean(editingTag),
      options: (editingTag ? CATEGORIES : CREATABLE_CATEGORIES).map((c) => ({ value: c, label: zh ? TAG_CATEGORY_LABELS[c]?.zh : TAG_CATEGORY_LABELS[c]?.en })),
    },
    {
      name: 'code',
      label: { zh: '标签代码 (唯一标识)', en: 'Tag code (stable ID)' },
      type: 'text',
      required: true,
      disabled: Boolean(editingTag),
      placeholder: 'e.g. env.production',
      helperText: {zh: '格式：小写字母开头，可包含数字、点、短横线和下划线，例如 business.sales', en: 'Start with a lowercase letter; digits, dot, dash, and underscore are allowed',},
    },
    { name: 'label', label: { zh: '英文标签', en: 'Label (EN)' }, type: 'text', required: true, placeholder: 'Cisco IOS-XE' },
    { name: 'label_zh', label: { zh: '中文标签', en: 'Label (ZH)' }, type: 'text', placeholder: '思科 IOS-XE' },
    {
      name: 'color',
      label: { zh: '颜色', en: 'Color' },
      type: 'custom',
      renderCustom: ({ value, onChange, disabled, id }) => (
        <div className="flex items-center gap-2">
          <input
            type="color"
            disabled={disabled}
            value={String(value || '#06b6d4')}
            onChange={(e) => onChange(e.target.value)}
            className="h-9 w-9 cursor-pointer rounded-lg border border-[var(--ui-border)]"
          />
          <input
            id={id}
            disabled={disabled}
            value={String(value || '')}
            onChange={(e) => onChange(e.target.value)}
            placeholder="#06b6d4"
            className="min-h-9 flex-1 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-3 py-1.5 font-mono text-xs text-[var(--ui-fg)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]"
          />
        </div>
      ),
    },
    { name: 'icon', label: { zh: '图标', en: 'Icon' }, type: 'text', placeholder: 'server, shield, cpu...' },
    { name: 'description', label: { zh: '描述', en: 'Description' }, type: 'textarea', rows: 2, colSpan: 2 },
    { name: 'sort_order', label: { zh: '排序权重', en: 'Sort Order' }, type: 'number' },
  ], [editingTag, zh]);
  const columns = useMemo<VirtualColumnDef<TagDefinition>[]>(() => [
    {
      key: 'label',
      header: zh ? '标签' : 'Tag',
      sortable: true,
      sortValue: (tag) => (zh ? (tag.label_zh || tag.label) : tag.label),
      exportValue: (tag) => (zh ? (tag.label_zh || tag.label) : tag.label),
      renderCell: (tag) => {
        const displayLabel = zh ? (tag.label_zh || tag.label) : tag.label;
        return (
          <div className="flex min-w-0 items-center gap-2">
            <span className="h-2.5 w-2.5 flex-none rounded-full" style={{ backgroundColor: tag.color || '#64748b' }} />
            <span className="truncate font-semibold" title={displayLabel}>{displayLabel}</span>
          </div>
        );
      },
    },
    {
      key: 'description',
      header: zh ? '描述' : 'Description',
      className: 'max-w-[280px] truncate text-xs text-black/45',
      exportValue: (tag) => tag.description || (zh ? '暂无描述' : 'No description'),
      renderCell: (tag) => <span title={tag.description || ''}>{tag.description || (zh ? '暂无描述' : 'No description')}</span>,
    },
    {key: 'code', header: zh ? '代码' : 'Code', sortable: true, className: 'font-mono text-xs text-black/60', renderCell: (tag) => tag.code,},
    {
      key: 'category',
      header: zh ? '分类' : 'Category',
      sortable: true,
      exportValue: (tag) => (zh ? TAG_CATEGORY_LABELS[tag.category]?.zh : TAG_CATEGORY_LABELS[tag.category]?.en) || tag.category,
      renderCell: (tag) => (zh ? TAG_CATEGORY_LABELS[tag.category]?.zh : TAG_CATEGORY_LABELS[tag.category]?.en) || tag.category,
    },
    {
      key: 'source',
      header: zh ? '来源' : 'Source',
      exportValue: (tag) => (tag.is_system === 1 ? (zh ? '系统' : 'System') : tag.built_in === 1 ? (zh ? '内置' : 'Built-in') : (zh ? '自定义' : 'Custom')),
      renderCell: (tag) => (
        <span className="rounded-md bg-slate-100 px-2 py-0.5 text-[10px] font-semibold text-slate-600">
          {tag.is_system === 1 ? (zh ? '系统' : 'System') : tag.built_in === 1 ? (zh ? '内置' : 'Built-in') : (zh ? '自定义' : 'Custom')}
        </span>
      ),
    },
    {
      key: 'assignment_count',
      header: zh ? '关联设备数' : 'Assigned devices',
      align: 'right',
      sortable: true,
      sortValue: (tag) => tag.assignment_count || 0,
      exportValue: (tag) => tag.assignment_count || 0,
      renderCell: (tag) => (
        <span className={`font-mono font-bold ${(tag.assignment_count || 0) > 0 ? 'text-violet-600' : 'text-black/30'}`}>
          {tag.assignment_count || 0}
        </span>
      ),
    },
    {
      key: 'is_active',
      header: zh ? '状态' : 'Status',
      exportValue: (tag) => (tag.is_active === 0 ? (zh ? '已停用' : 'Inactive') : (zh ? '已启用' : 'Active')),
      renderCell: (tag) => (
        <span className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-[10px] font-bold ${
          tag.is_active === 0 ? 'bg-slate-100 text-slate-500' : 'bg-emerald-50 text-emerald-700'
        }`}>
          <span className={`h-1.5 w-1.5 rounded-full ${tag.is_active === 0 ? 'bg-slate-400' : 'bg-emerald-500'}`} />
          {tag.is_active === 0 ? (zh ? '已停用' : 'Inactive') : (zh ? '已启用' : 'Active')}
        </span>
      ),
    },
    {
      key: 'actions',
      header: zh ? '操作' : 'Actions',
      isAction: true,
      align: 'right',
      renderCell: (tag) => (
        <ActionIconGroup label={zh ? '标签操作' : 'Tag actions'}>
          {canManageTags && tag.is_system !== 1 && (
            <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} variant="accent" onClick={() => openEditModal(tag)} />
          )}
          {canManageTags && tag.built_in !== 1 && (
            <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { deleteMutation.reset(); setDeleteTarget(tag); }} />
          )}
          {!canManageTags && <span className="text-black/25">—</span>}
        </ActionIconGroup>
      ),
    },
  ], [canManageTags, zh]);
  return (
    <div className="flex flex-col h-full overflow-hidden">
      <PageHero
        icon={Tags}
        eyebrow={zh ? '资产与配置 / 标签管理' : 'Assets & Config / Tag Management'}
        title={zh ? '标签管理' : 'Tag Management'}
        subtitle={zh ? '管理设备分类标签，支持按类型、厂商、系统、角色、环境、功能等维度进行标签化分组。' : 'Manage device classification tags across type, vendor, OS, role, environment, and function dimensions.'}
      />
      <div className="flex-1 overflow-x-hidden overflow-y-auto px-3.5 pt-4 pb-[calc(1rem+var(--safe-bottom))] space-y-4 sm:px-6 sm:py-5">
        {stats && (
          <div className="grid grid-cols-2 gap-2.5 sm:gap-3 lg:grid-cols-4">
            {[
              { label: zh ? '标签总数' : 'Total Tags', value: stats.total_definitions, color: 'text-[#06b6d4]' },
              { label: zh ? '已使用标签' : 'Used Tags', value: stats.used_definitions, color: 'text-violet-600' },
              { label: zh ? '未使用标签' : 'Unused Tags', value: stats.unused_definitions, color: 'text-amber-600' },
              { label: zh ? '已标记设备' : 'Tagged Devices', value: stats.tagged_devices, color: 'text-emerald-600' },
            ].map((s) => (
              <div key={s.label} className="flex min-w-0 items-center gap-3 rounded-2xl border border-black/5 bg-white px-3.5 py-3 shadow-sm sm:px-5 sm:py-3.5">
                <BarChart3 size={16} className={s.color} />
                <div>
                  <p className="text-xs text-black/40">{s.label}</p>
                  <p className={`text-lg font-bold ${s.color}`}>{s.value}</p>
                </div>
              </div>
            ))}
          </div>
        )}
        <div className={`grid grid-cols-1 items-start gap-4 ${categoryPanelCollapsed ? 'lg:grid-cols-[52px_minmax(0,1fr)]' : 'lg:grid-cols-[220px_minmax(0,1fr)]'}`}>
          <aside className="h-fit rounded-2xl border border-black/5 bg-white p-3 shadow-sm">
            <button
              type="button"
              onClick={() => setCategoryPanelCollapsed((c) => !c)}
              className={`flex w-full items-center rounded-xl py-2 text-xs font-bold text-[#164e63] transition-colors hover:bg-[#ecfeff] ${categoryPanelCollapsed ? 'justify-center px-0' : 'justify-between px-2'}`}
              title={categoryPanelCollapsed ? (zh ? '展开标签分类' : 'Expand categories') : (zh ? '折叠标签分类' : 'Collapse categories')}
              aria-label={categoryPanelCollapsed ? (zh ? '展开标签分类' : 'Expand categories') : (zh ? '折叠标签分类' : 'Collapse categories')}
            >
              <span className="flex items-center gap-2"><Tags size={14} /><span className={categoryPanelCollapsed ? 'hidden' : ''}>{zh ? '标签分类' : 'Categories'}</span></span>
              {categoryPanelCollapsed ? <ChevronRight size={14} /> : <ChevronDown size={14} />}
            </button>
            {!categoryPanelCollapsed && (
              <>
                <button
                  type="button"
                  onClick={() => setCategoryFilter('')}
                  className={`flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-xs font-semibold transition-all ${
                    categoryFilter === '' ? 'bg-[#ecfeff] text-[#0e7490]' : 'text-black/55 hover:bg-black/[0.025]'
                  }`}
                >
                  <span className="flex items-center gap-2"><Tags size={14} />{zh ? '全部标签' : 'All Tags'}</span>
                  <span className="tabular-nums text-[11px]">{stats?.total_definitions ?? tags.length}</span>
                </button>
                {CATEGORIES.map((cat) => {
                  const meta = CATEGORY_META[cat];
                  const catLabel = TAG_CATEGORY_LABELS[cat];
                  const CatIcon = meta?.icon || Tags;
                  return (
                    <button
                      type="button"
                      key={cat}
                      onClick={() => setCategoryFilter(cat)}
                      className={`mt-0.5 flex w-full items-center justify-between rounded-xl px-3 py-2.5 text-left text-xs font-semibold transition-all ${
                        categoryFilter === cat ? 'bg-[#ecfeff] text-[#0e7490]' : 'text-black/55 hover:bg-black/[0.025]'
                      }`}
                    >
                      <span className="flex min-w-0 items-center gap-2">
                        <CatIcon size={14} className={meta?.color} />
                        <span className="truncate">{zh ? catLabel?.zh : catLabel?.en}</span>
                      </span>
                      <span className="tabular-nums text-[11px]">{stats?.categories[cat] ?? 0}</span>
                    </button>
                  );
                })}
              </>
            )}
          </aside>
          <section className="min-w-0 rounded-2xl border border-black/5 bg-white p-3 shadow-sm sm:p-4">
            {isMobile ? (() => {
              const query = mobileSearch.trim().toLowerCase();
              const mobileRows = query
                ? filtered.filter((tag) => (
                    tag.code.toLowerCase().includes(query)
                    || tag.label.toLowerCase().includes(query)
                    || Boolean(tag.label_zh?.toLowerCase().includes(query))
                    || Boolean(tag.description?.toLowerCase().includes(query))
                  ))
                : filtered;
              return (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    {canManageTags && (
                      <button
                        type="button"
                        onClick={openCreateModal}
                        className="inline-flex min-h-10 shrink-0 items-center justify-center gap-2 rounded-md bg-blue-600 px-4 text-sm font-medium text-white transition-colors hover:bg-blue-700"
                      >
                        <Plus size={14} />
                        {zh ? '新建' : 'New'}
                      </button>
                    )}
                    <input
                      type="search"
                      value={mobileSearch}
                      onChange={(e) => setMobileSearch(e.target.value)}
                      placeholder={zh ? '搜索名称、代码或描述...' : 'Search name, code, or description...'}
                      aria-label={zh ? '搜索标签' : 'Search tags'}
                      className="min-h-10 min-w-0 flex-1 rounded-lg border border-black/10 bg-white px-3 text-xs outline-none focus:border-cyan-500"
                    />
                    <ActionIconButton
                      icon={RefreshCw}
                      label={zh ? '刷新标签' : 'Refresh tags'}
                      iconClassName={tagsQuery.isFetching ? 'animate-spin' : undefined}
                      disabled={tagsQuery.isFetching}
                      onClick={() => { void tagsQuery.refetch(); void statsQuery.refetch(); }}
                    />
                  </div>
                  <div className="grid grid-cols-2 gap-2">
                    <select
                      value={usageFilter}
                      onChange={(e) => setUsageFilter(e.target.value)}
                      aria-label={zh ? '使用状态筛选' : 'Filter by usage'}
                      className="min-h-10 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs outline-none"
                    >
                      <option value="">{zh ? '全部使用状态' : 'All usage states'}</option>
                      <option value="used">{zh ? '已使用' : 'Used'}</option>
                      <option value="unused">{zh ? '未使用' : 'Unused'}</option>
                    </select>
                    <select
                      value={activityFilter}
                      onChange={(e) => setActivityFilter(e.target.value)}
                      aria-label={zh ? '启用状态筛选' : 'Filter by activity'}
                      className="min-h-10 w-full rounded-lg border border-black/10 bg-white px-2.5 text-xs outline-none"
                    >
                      <option value="">{zh ? '全部启用状态' : 'All activity states'}</option>
                      <option value="active">{zh ? '已启用' : 'Active'}</option>
                      <option value="inactive">{zh ? '已停用' : 'Inactive'}</option>
                    </select>
                  </div>
                  {tagsQuery.error ? (
                    <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-3 py-2 text-xs text-rose-700">
                      <p>{tagsQuery.error instanceof Error ? tagsQuery.error.message : String(tagsQuery.error)}</p>
                      <button type="button" onClick={() => { void tagsQuery.refetch(); void statsQuery.refetch(); }} className="mt-1 font-semibold underline">{zh ? '重试' : 'Retry'}</button>
                    </div>
                  ) : tagsQuery.isLoading && mobileRows.length === 0 ? (
                    <div className="py-10 text-center text-xs text-black/40">{zh ? '加载中…' : 'Loading...'}</div>
                  ) : mobileRows.length === 0 ? (
                    <div className="py-10 text-center">
                      <p className="text-sm font-medium text-black/60">{zh ? '没有符合条件的标签' : 'No matching tags'}</p>
                      <p className="mt-1 text-xs text-black/40">{zh ? '可调整筛选条件，或清空筛选查看全部标签。' : 'Adjust the filters or clear them to view all tags.'}</p>
                    </div>
                  ) : (
                    <MobileCardList>
                      {mobileRows.map((tag) => {
                        const displayLabel = zh ? (tag.label_zh || tag.label) : tag.label;
                        const categoryLabel = (zh ? TAG_CATEGORY_LABELS[tag.category]?.zh : TAG_CATEGORY_LABELS[tag.category]?.en) || tag.category;
                        const sourceLabel = tag.is_system === 1 ? (zh ? '系统' : 'System') : tag.built_in === 1 ? (zh ? '内置' : 'Built-in') : (zh ? '自定义' : 'Custom');
                        const hasActions = canManageTags && (tag.is_system !== 1 || tag.built_in !== 1);
                        return (
                          <MobileCard
                            key={tag.id}
                            title={
                              <div className="flex items-center gap-2">
                                <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: tag.color || '#64748b' }} />
                                <span className="min-w-0 truncate">{displayLabel}</span>
                              </div>
                            }
                            subtitle={<span className="font-mono">{tag.code}</span>}
                            badge={
                              <span className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-bold ${
                                tag.is_active === 0 ? 'bg-slate-100 text-slate-500' : 'bg-emerald-50 text-emerald-700'
                              }`}>
                                <span className={`h-1.5 w-1.5 rounded-full ${tag.is_active === 0 ? 'bg-slate-400' : 'bg-emerald-500'}`} />
                                {tag.is_active === 0 ? (zh ? '已停用' : 'Inactive') : (zh ? '已启用' : 'Active')}
                              </span>
                            }
                            actions={hasActions ? (
                              <ActionIconGroup label={zh ? '标签操作' : 'Tag actions'}>
                                {tag.is_system !== 1 && (
                                  <ActionIconButton icon={Pencil} label={zh ? '编辑' : 'Edit'} variant="accent" onClick={() => openEditModal(tag)} />
                                )}
                                {tag.built_in !== 1 && (
                                  <ActionIconButton icon={Trash2} label={zh ? '删除' : 'Delete'} variant="danger" onClick={() => { deleteMutation.reset(); setDeleteTarget(tag); }} />
                                )}
                              </ActionIconGroup>
                            ) : undefined}
                          >
                            <MobileCardField label={zh ? '分类' : 'Category'} value={categoryLabel} />
                            <MobileCardField label={zh ? '来源' : 'Source'} value={sourceLabel} />
                            <MobileCardField label={zh ? '关联设备数' : 'Assigned devices'} value={<span className={`font-mono font-bold ${(tag.assignment_count || 0) > 0 ? 'text-violet-600' : 'text-black/40'}`}>{tag.assignment_count || 0}</span>} />
                            {tag.description && <MobileCardField label={zh ? '描述' : 'Description'} value={tag.description} />}
                          </MobileCard>
                        );
                      })}
                    </MobileCardList>
                  )}
                </div>
              );
            })() : (
            <VirtualDataTable
              rows={filtered}
              columns={columns}
              getRowKey={(tag) => tag.id}
              language={language}
              loading={tagsQuery.isLoading}
              error={tagsQuery.error}
              onRetry={() => { void tagsQuery.refetch(); void statsQuery.refetch(); }}
              searchPlaceholder={zh ? '搜索名称、代码或描述...' : 'Search name, code, or description...'}
              searchFilter={(tag, q) => (
                tag.code.toLowerCase().includes(q)
                || tag.label.toLowerCase().includes(q)
                || Boolean(tag.label_zh?.toLowerCase().includes(q))
                || Boolean(tag.description?.toLowerCase().includes(q))
              )}
              filters={[
                {
                  key: 'usage',
                  label: zh ? '全部使用状态' : 'All usage states',
                  value: usageFilter,
                  onChange: setUsageFilter,
                  options: [{ value: 'used', label: zh ? '已使用' : 'Used' }, { value: 'unused', label: zh ? '未使用' : 'Unused' },],
                },
                {
                  key: 'activity',
                  label: zh ? '全部启用状态' : 'All activity states',
                  value: activityFilter,
                  onChange: setActivityFilter,
                  options: [{ value: 'active', label: zh ? '已启用' : 'Active' }, { value: 'inactive', label: zh ? '已停用' : 'Inactive' },],
                },
              ]}
              toolbarStart={canManageTags ? (
                <button
                  type="button"
                  onClick={openCreateModal}
                  className="inline-flex h-9 shrink-0 items-center justify-center gap-2 rounded-md bg-blue-600 px-4 text-sm font-medium text-white transition-colors hover:bg-blue-700"
                >
                  <Plus size={14} />
                  {zh ? '新建' : 'New'}
                </button>
              ) : undefined}
              toolbarEnd={(
                <ActionIconButton
                  icon={RefreshCw}
                  label={zh ? '刷新标签' : 'Refresh tags'}
                  iconClassName={tagsQuery.isFetching ? 'animate-spin' : undefined}
                  disabled={tagsQuery.isFetching}
                  onClick={() => { void tagsQuery.refetch(); void statsQuery.refetch(); }}
                />
              )}
              exportFilename="tags"
              emptyTitle={zh ? '没有符合条件的标签' : 'No matching tags'}
              emptyDescription={zh ? '可调整筛选条件，或清空筛选查看全部标签。' : 'Adjust the filters or clear them to view all tags.'}
            />
            )}
          </section>
        </div>
        <CrudModal
          open={showModal}
          onClose={() => setShowModal(false)}
          title={editingTag ? (zh ? '编辑标签' : 'Edit Tag') : (zh ? '新建标签' : 'New Tag')}
          language={language}
          size="md"
          submitting={saveMutation.isPending}
          submitLabel={editingTag ? (zh ? '保存' : 'Save') : (zh ? '新建' : 'Create')}
          error={formError}
          onSubmit={handleSave}
        >
          <SchemaForm
            fields={formFields}
            values={formData}
            onChange={(next) => setFormData({ ...next, code: String(next.code || '').toLowerCase() })}
            language={language}
            disabled={saveMutation.isPending}
          />
        </CrudModal>
        <CrudModal
          open={Boolean(deleteTarget)}
          onClose={() => { deleteMutation.reset(); setDeleteTarget(null); }}
          title={zh ? '删除标签' : 'Delete Tag'}
          language={language}
          size="sm"
          submitting={deleteMutation.isPending}
          submitLabel={zh ? '删除' : 'Delete'}
          submitDisabled={deleteTarget?.built_in === 1}
          error={deleteMutation.error}
          onSubmit={async () => { if (deleteTarget) await deleteMutation.mutate(deleteTarget); }}
        >
          {deleteTarget && (
            <div className="space-y-3 text-sm text-[var(--ui-fg)]">
              <p>
                {zh
                  ? `确认删除标签「${deleteTarget.label_zh || deleteTarget.label}」？此操作不可撤销。`
                  : `Confirm deleting tag "${deleteTarget.label}"? This cannot be undone.`}
              </p>
              {deleteTarget.built_in === 1 && (
                <div className="flex items-center gap-2 rounded-md border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  <AlertCircle size={14} />
                  {zh ? '内置标签不允许删除' : 'Built-in tags cannot be deleted'}
                </div>
              )}
            </div>
          )}
        </CrudModal>
      </div>
    </div>
  );
}

