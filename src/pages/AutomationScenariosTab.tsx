import React, { useState, useMemo, useCallback } from 'react';
import { Play, Search, Star, ChevronDown, SlidersHorizontal, Plus, Eye, ArrowUpDown, Layers, Shield, X, FolderOpen } from 'lucide-react';
import PageHero from '../components/PageHero';
import { ActionButton, ActionIconButton, ActionIconGroup } from '../components/ui/ActionIconButton';
import { ListToolbar } from '../components/ui/TableListControls';

interface PlatformMeta { icon?: string; vendor?: string }
interface ScenarioPhaseCommands { pre_check?: string[]; execute?: string[]; post_check?: string[]; rollback?: string[] }
interface AutomationScenario {
  id: string; icon?: string; risk: 'low' | 'medium' | 'high'; name: string; name_zh?: string;
  description: string; description_zh?: string; category: string; is_custom?: boolean;
  supported_platforms?: string[]; default_platform?: string; platform_phases?: Record<string, ScenarioPhaseCommands>;
}
interface AutomationScenariosTabProps {
  t: (key: string) => string; language: string; scenarioSearch: string; filteredScenarios: AutomationScenario[];
  platforms: Record<string, PlatformMeta>; onScenarioSearchChange: (value: string) => void;
  onOpenManualScenarioDraft: () => void; onUseScenario: (scenario: AutomationScenario) => void;
}

const RISK_CFG = {
  high: { label: 'HIGH', dotCls: 'bg-red-500', badgeBg: 'bg-red-500/10 dark:bg-red-500/20', badgeText: 'text-red-600 dark:text-red-400', border: 'border-l-red-500' },
  medium: { label: 'MEDIUM', dotCls: 'bg-amber-500', badgeBg: 'bg-amber-500/10 dark:bg-amber-500/20', badgeText: 'text-amber-600 dark:text-amber-400', border: 'border-l-amber-500' },
  low: { label: 'LOW', dotCls: 'bg-emerald-500', badgeBg: 'bg-emerald-500/10 dark:bg-emerald-500/20', badgeText: 'text-emerald-600 dark:text-emerald-400', border: 'border-l-emerald-500' },
} as const;
type SortKey = 'risk' | 'name' | 'category';

const HighlightText: React.FC<{ text: string; keyword: string }> = ({ text, keyword }) => {
  if (!keyword.trim()) return <>{text}</>;
  const parts = text.split(new RegExp(`(${keyword.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')})`, 'gi'));
  return <>{parts.map((p, i) => p.toLowerCase() === keyword.toLowerCase() ? <mark key={i} className="bg-[#2563eb]/20 text-inherit rounded-sm px-0.5">{p}</mark> : p)}</>;
};

const FilterChip: React.FC<{ label: string; active: boolean; onClick: () => void; dot?: string }> = ({ label, active, onClick, dot }) => (
  <button onClick={onClick} className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-[11px] font-medium transition-all border cursor-pointer select-none whitespace-nowrap ${active ? 'bg-[#2563eb]/10 border-[#2563eb]/30 text-[#1d4ed8] dark:text-[#93c5fd] dark:bg-[#2563eb]/15' : 'bg-transparent border-black/8 text-black/50 hover:border-black/15 hover:text-black/70 dark:border-white/10 dark:text-white/40'}`}>
    {dot && <span className={`w-1.5 h-1.5 rounded-full ${dot}`} />}{label}
  </button>
);

const AutomationScenariosTab: React.FC<AutomationScenariosTabProps> = ({
  t, language, scenarioSearch, filteredScenarios, platforms, onScenarioSearchChange, onOpenManualScenarioDraft, onUseScenario,
}) => {
  const zh = language === 'zh';
  const L = <T,>(a: T, b: T): T => (zh ? a : b);
  const [riskFilter, setRiskFilter] = useState<'all' | 'high' | 'medium' | 'low'>('all');
  const [vendorFilter, setVendorFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [sortKey, setSortKey] = useState<SortKey>('risk');
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  const [favorites, setFavorites] = useState<Set<string>>(() => {
    try { const v = JSON.parse(localStorage.getItem('netops_scenario_favs') || '[]'); return new Set(Array.isArray(v) ? v : []); } catch { return new Set(); }
  });
  const [showFilters, setShowFilters] = useState(false);
  const allVendors = useMemo(() => Array.from(new Set(filteredScenarios.flatMap((s) => (s.supported_platforms || []).map((pk) => platforms[pk]?.vendor).filter((v): v is string => Boolean(v))))).sort(), [filteredScenarios, platforms]);
  const allCategories = useMemo(() => Array.from(new Set(filteredScenarios.map((s) => s.category))).sort(), [filteredScenarios]);
  const processed = useMemo(() => {
    const order: Record<string, number> = { high: 0, medium: 1, low: 2 };
    return filteredScenarios
      .filter((s) => (riskFilter === 'all' || s.risk === riskFilter) && (vendorFilter === 'all' || (s.supported_platforms || []).some((pk) => platforms[pk]?.vendor === vendorFilter)) && (categoryFilter === 'all' || s.category === categoryFilter))
      .sort((a, b) => {
        const fa = favorites.has(a.id) ? 0 : 1; const fb = favorites.has(b.id) ? 0 : 1;
        if (fa !== fb) return fa - fb;
        if (sortKey === 'risk') return (order[a.risk] ?? 9) - (order[b.risk] ?? 9);
        if (sortKey === 'name') return ((zh ? a.name_zh : a.name) || a.name).localeCompare((zh ? b.name_zh : b.name) || b.name);
        return a.category.localeCompare(b.category);
      });
  }, [filteredScenarios, riskFilter, vendorFilter, categoryFilter, sortKey, favorites, platforms, zh]);
  const toggleExpand = useCallback((id: string) => setExpandedIds((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); return n; }), []);
  const toggleFavorite = useCallback((id: string) => setFavorites((p) => { const n = new Set(p); n.has(id) ? n.delete(id) : n.add(id); localStorage.setItem('netops_scenario_favs', JSON.stringify([...n])); return n; }), []);
  const hasActiveFilter = riskFilter !== 'all' || vendorFilter !== 'all' || categoryFilter !== 'all';
  return (
    <div className="h-full flex flex-col overflow-hidden">
      <PageHero icon={FolderOpen} title={t('scenarioLibrary')} subtitle={t('scenarioLibraryDesc')} />
      <div className="flex-1 overflow-auto px-3 sm:px-6 pt-4 pb-[calc(1.25rem+var(--safe-bottom))] sm:py-5 scenario-library-scroll">
        <ListToolbar className="mb-4" leadingAction={<button type="button" onClick={onOpenManualScenarioDraft} className="inline-flex items-center gap-1.5 rounded-xl bg-blue-600 px-4 py-2.5 text-xs font-bold text-white shadow-sm hover:bg-blue-700"><Plus size={13} />{L('新建', 'New')}</button>}>
          <div className="relative w-full sm:w-auto">
            <Search className="absolute left-2.5 top-1/2 -translate-y-1/2 text-black/30 dark:text-white/30 pointer-events-none" size={13} />
            <input type="search" value={scenarioSearch} onChange={(e) => onScenarioSearchChange(e.target.value)} placeholder={L('搜索场景关键词…', 'Search scenarios…')} className="pl-8 pr-3 py-1.5 text-xs border border-black/10 dark:border-white/10 rounded-lg bg-transparent outline-none focus:border-[#2563eb]/40 text-black/80 dark:text-white/80 placeholder:text-black/30 w-full sm:w-56" />
          </div>
          <button type="button" onClick={() => setShowFilters((v) => !v)} className={`p-1.5 rounded-lg border transition-all ${showFilters || hasActiveFilter ? 'border-[#2563eb]/30 text-[#2563eb] bg-[#2563eb]/5' : 'border-black/10 dark:border-white/10 text-black/40 hover:text-black/60'}`} title={L('筛选', 'Filters')}><SlidersHorizontal size={14} /></button>
        </ListToolbar>
        {showFilters && (
          <div className="mb-4 p-3 rounded-lg border border-black/6 dark:border-white/8 bg-black/[.02] dark:bg-white/[.02] space-y-2.5">
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[10px] uppercase tracking-wider font-semibold text-black/35 w-14 shrink-0"><Shield size={10} className="inline mr-1 -mt-0.5" />{L('风险', 'Risk')}</span>
              {(['all', 'high', 'medium', 'low'] as const).map((r) => <FilterChip key={r} label={r === 'all' ? L('全部', 'All') : RISK_CFG[r].label} active={riskFilter === r} onClick={() => setRiskFilter(r)} dot={r !== 'all' ? RISK_CFG[r].dotCls : undefined} />)}
            </div>
            {allVendors.length > 0 && (
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[10px] uppercase tracking-wider font-semibold text-black/35 w-14 shrink-0"><Layers size={10} className="inline mr-1 -mt-0.5" />{L('厂商', 'Vendor')}</span>
                <FilterChip label={L('全部', 'All')} active={vendorFilter === 'all'} onClick={() => setVendorFilter('all')} />
                {allVendors.map((v) => <FilterChip key={v} label={v} active={vendorFilter === v} onClick={() => setVendorFilter(v)} />)}
              </div>
            )}
            {allCategories.length > 1 && (
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[10px] uppercase tracking-wider font-semibold text-black/35 w-14 shrink-0"><ArrowUpDown size={10} className="inline mr-1 -mt-0.5" />{L('分类', 'Type')}</span>
                <FilterChip label={L('全部', 'All')} active={categoryFilter === 'all'} onClick={() => setCategoryFilter('all')} />
                {allCategories.map((c) => <FilterChip key={c} label={c} active={categoryFilter === c} onClick={() => setCategoryFilter(c)} />)}
              </div>
            )}
            <div className="flex items-center gap-2 flex-wrap">
              <span className="text-[10px] uppercase tracking-wider font-semibold text-black/35 w-14 shrink-0"><ArrowUpDown size={10} className="inline mr-1 -mt-0.5" />{L('排序', 'Sort')}</span>
              {([['risk', '风险', 'Risk'], ['name', '名称', 'Name'], ['category', '分类', 'Category']] as [SortKey, string, string][]).map(([k, z, en]) => <FilterChip key={k} label={zh ? z : en} active={sortKey === k} onClick={() => setSortKey(k)} />)}
            </div>
            {hasActiveFilter && <button onClick={() => { setRiskFilter('all'); setVendorFilter('all'); setCategoryFilter('all'); }} className="text-[10px] text-[#2563eb] hover:underline inline-flex items-center gap-0.5"><X size={10} /> {L('清除筛选', 'Clear filters')}</button>}
          </div>
        )}
        <div className="flex items-center justify-between mb-3 text-[11px] text-black/35 dark:text-white/30">
          <span>{processed.length} {L('个场景', 'scenarios')}{hasActiveFilter && <span className="ml-1 text-[#2563eb]">({L('已筛选', 'filtered')})</span>}</span>
        </div>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-4">
          {processed.map((scenario) => {
            const risk = RISK_CFG[scenario.risk]; const expanded = expandedIds.has(scenario.id); const isFav = favorites.has(scenario.id);
            const name = (zh ? scenario.name_zh : scenario.name) || scenario.name;
            const desc = (zh ? scenario.description_zh : scenario.description) || scenario.description;
            const dp = scenario.default_platform || scenario.supported_platforms?.[0];
            const phases = dp ? scenario.platform_phases?.[dp] : undefined;
            const steps = phases ? (phases.pre_check?.length || 0) + (phases.execute?.length || 0) + (phases.post_check?.length || 0) + (phases.rollback?.length || 0) : 0;
            const visiblePlatforms = (scenario.supported_platforms || []).slice(0, 3);
            const hiddenCount = (scenario.supported_platforms?.length || 0) - visiblePlatforms.length;
            return (
              <div key={scenario.id} className={`group relative rounded-xl border-l-[3px] ${risk.border} border border-black/6 dark:border-white/8 bg-[var(--card-bg)] hover:shadow-md hover:-translate-y-0.5 transition-all duration-200`}>
                <div className="flex items-start gap-3 px-4 pt-4 pb-2">
                  <span className="text-2xl leading-none shrink-0 mt-0.5">{scenario.icon || '📦'}</span>
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center justify-between gap-2">
                      <h3 className="text-[13px] font-semibold truncate text-black/85 dark:text-white/90"><HighlightText text={name} keyword={scenarioSearch} /></h3>
                      <span className={`shrink-0 inline-flex items-center gap-1 text-[9px] font-bold uppercase px-1.5 py-0.5 rounded ${risk.badgeBg} ${risk.badgeText}`}><span className={`w-1.5 h-1.5 rounded-full ${risk.dotCls}`} />{risk.label}</span>
                    </div>
                    <div className="flex items-center gap-1 mt-1.5 flex-wrap">
                      <span className="text-[9px] font-semibold uppercase px-1.5 py-0.5 rounded bg-black/5 dark:bg-white/8 text-black/40">{scenario.category}</span>
                      {scenario.is_custom && <span className="text-[9px] font-semibold uppercase px-1.5 py-0.5 rounded bg-[#2563eb]/10 text-[#1d4ed8]">Custom</span>}
                      {visiblePlatforms.map((pk) => <span key={pk} className="text-[9px] px-1.5 py-0.5 rounded bg-black/[.04] dark:bg-white/6 text-black/35">{platforms[pk] ? `${platforms[pk].icon || ''} ${platforms[pk].vendor}` : pk}</span>)}
                      {hiddenCount > 0 && <span className="text-[9px] px-1.5 py-0.5 rounded bg-black/[.04] text-black/30">+{hiddenCount}</span>}
                    </div>
                  </div>
                </div>
                <div className="px-4 pb-2"><p className="text-[11px] leading-relaxed text-black/45 dark:text-white/45 line-clamp-2"><HighlightText text={desc} keyword={scenarioSearch} /></p></div>
                <div className="px-4 pb-3">
                  <button onClick={() => toggleExpand(scenario.id)} className="w-full flex items-center justify-between py-1.5 text-[10px] text-black/35 hover:text-black/55">
                    <span className="inline-flex items-center gap-1.5"><Layers size={10} />{steps > 0 ? `${steps} ${L('步骤', 'steps')} · ` : ''}{scenario.supported_platforms?.length || 0} {L('平台', 'platforms')}</span>
                    <ChevronDown size={11} className={`transition-transform duration-200 ${expanded ? 'rotate-180' : ''}`} />
                  </button>
                  {expanded && phases && (
                    <div className="grid grid-cols-2 gap-x-4 gap-y-1 pt-1 pb-2 text-[10px] text-black/40 border-t border-black/5">
                      {([['📋', 'Pre-Check', phases.pre_check], ['⚡', 'Execute', phases.execute], ['✅', 'Post-Check', phases.post_check], ['↩️', 'Rollback', phases.rollback]] as const).map(([ic, lbl, cmds]) => (
                        <div key={lbl} className="flex items-center gap-1"><span>{ic}</span><span>{lbl}:</span><span className="font-medium text-black/55">{cmds?.length || 0}</span></div>
                      ))}
                    </div>
                  )}
                  <ActionIconGroup label={L('场景操作', 'Scenario actions')} className="w-full mt-1">
                    <ActionButton icon={Play} variant="primary" onClick={() => onUseScenario(scenario)} className="flex-1">{t('useScenario')}</ActionButton>
                    <ActionIconButton icon={Eye} label={t('previewCommands')} variant="accent" onClick={() => onUseScenario(scenario)} />
                    <ActionIconButton icon={Star} label={L('收藏', 'Favorite')} variant={isFav ? 'accent' : 'default'} onClick={() => toggleFavorite(scenario.id)} iconClassName={isFav ? 'fill-current' : undefined} />
                  </ActionIconGroup>
                </div>
              </div>
            );
          })}
        </div>
        {processed.length === 0 && (
          <div className="flex flex-col items-center justify-center py-20 text-black/25">
            <Search size={32} className="mb-3 opacity-40" /><p className="text-sm">{L('没有匹配的场景', 'No matching scenarios')}</p>
            {hasActiveFilter && <button onClick={() => { setRiskFilter('all'); setVendorFilter('all'); setCategoryFilter('all'); }} className="mt-2 text-xs text-[#2563eb] hover:underline">{L('清除筛选条件', 'Clear all filters')}</button>}
          </div>
        )}
      </div>
    </div>
  );
};

export default AutomationScenariosTab;

