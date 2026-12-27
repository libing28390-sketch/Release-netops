import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { AlertCircle, ArrowDown, ArrowUp, ArrowUpDown, RefreshCw, Search } from 'lucide-react';
import { DataTableFrame, type DataTableDensity } from '../DataTable';
import Pagination from '../Pagination';
import { EmptyState } from './EmptyState';
import { ColumnSettingsButton } from './TableListControls';
import { TableExportMenu, type TableExportData } from './TableExportMenu';
import { loadVisibleColumnKeys, saveVisibleColumnKeys, type ColumnPreferenceDefinition } from './columnPreferences';

export type SortDirection = 'asc' | 'desc';

export interface VirtualColumnDef<T> {
  key: string;
  header: React.ReactNode;
  exportLabel?: string;
  width?: number | string;
  minWidth?: number;
  align?: 'left' | 'center' | 'right';
  sortable?: boolean;
  sortValue?: (row: T) => string | number | boolean | null | undefined;
  renderCell: (row: T, index: number) => React.ReactNode;
  exportValue?: (row: T) => string | number | boolean | null | undefined;
  defaultVisible?: boolean;
  required?: boolean;
  isAction?: boolean;
  className?: string;
  headerClassName?: string;
}

export interface VirtualTableFilterOption { value: string; label: string;}

export interface VirtualTableFilter {
  key: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  options: readonly VirtualTableFilterOption[];
  allLabel?: string;
}

export interface VirtualTablePagination {
  currentPage: number;
  totalItems: number;
  itemsPerPage: number;
  onPageChange: (page: number) => void;
  onItemsPerPageChange?: (size: number) => void;
  itemLabel?: string;
  pageUnitLabel?: string;
  alwaysVisible?: boolean;
  compactWhenSinglePage?: boolean;
}

export interface VirtualDataTableProps<T> {
  rows: readonly T[];
  columns: readonly VirtualColumnDef<T>[];
  getRowKey: (row: T, index: number) => string | number;
  language?: string;
  loading?: boolean;
  error?: string | Error | null;
  onRetry?: () => void;
  emptyTitle?: React.ReactNode;
  emptyDescription?: React.ReactNode;
  emptyAction?: React.ReactNode;
  // Virtualization
  /** Force virtualization on/off. Defaults to auto when `rows.length > virtualizeThreshold`. */
  virtualized?: boolean;
  virtualizeThreshold?: number;
  estimateRowHeight?: number;
  overscan?: number;
  maxHeight?: number;
  // Search & Filters
  searchValue?: string;
  onSearchChange?: (value: string) => void;
  searchPlaceholder?: string;
  searchDebounceMs?: number;
  /** Optional client-side filter predicate when `searchValue` is managed internally or externally. */
  searchFilter?: (row: T, query: string) => boolean;
  filters?: readonly VirtualTableFilter[];
  toolbarStart?: React.ReactNode;
  toolbarEnd?: React.ReactNode;
  // Sorting
  sortKey?: string | null;
  sortDir?: SortDirection;
  onSortChange?: (key: string, dir: SortDirection) => void;
  // Selection
  selectable?: boolean;
  selectedKeys?: readonly (string | number)[];
  onSelectionChange?: (keys: (string | number)[]) => void;
  bulkActions?: (selectedRows: T[], clearSelection: () => void) => React.ReactNode;
  // Density & Column Preferences
  density?: DataTableDensity;
  showDensityToggle?: boolean;
  columnPreferencesStorageKey?: string;
  // Export & Pagination
  tableRef?: React.RefObject<HTMLTableElement | null>;
  exportFilename?: string;
  pagination?: VirtualTablePagination;
  onRowClick?: (row: T, index: number) => void;
  rowClassName?: (row: T, index: number) => string;
  className?: string;
}

function defaultCompare(a: unknown, b: unknown): number {
  if (a === b) return 0;
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
}

const ALIGN_CLASS: Record<'left' | 'center' | 'right', string> = { left: 'text-left', center: 'text-center', right: 'text-right', };

/**
 * Shared virtualized data table built on `@tanstack/react-virtual`.
 * Automatically virtualizes large datasets (>50 rows by default) to O(viewport) DOM nodes
 * while preserving native `<table>` semantics, search, filters, sorting, column prefs,
 * bulk selection, pagination, and lazy XLSX/CSV export.
 */
export function VirtualDataTable<T>({
  rows,
  columns,
  getRowKey,
  language = 'zh',
  loading = false,
  error = null,
  onRetry,
  emptyTitle,
  emptyDescription,
  emptyAction,
  virtualized,
  virtualizeThreshold = 50,
  estimateRowHeight = 44,
  overscan = 10,
  maxHeight = 560,
  searchValue,
  onSearchChange,
  searchPlaceholder,
  searchDebounceMs = 200,
  searchFilter,
  filters,
  toolbarStart,
  toolbarEnd,
  sortKey: controlledSortKey,
  sortDir: controlledSortDir,
  onSortChange,
  selectable = false,
  selectedKeys: controlledSelectedKeys,
  onSelectionChange,
  bulkActions,
  density: initialDensity = 'comfortable',
  showDensityToggle = false,
  columnPreferencesStorageKey,
  tableRef: externalTableRef,
  exportFilename,
  pagination,
  onRowClick,
  rowClassName,
  className = '',
}: VirtualDataTableProps<T>) {
  const zh = language === 'zh';
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const internalTableRef = useRef<HTMLTableElement | null>(null);
  const tableRef = externalTableRef ?? internalTableRef;
  // Search state (debounced if external handler provided, or internal client-side search)
  const [internalSearch, setInternalSearch] = useState(searchValue ?? '');
  const [debouncedSearch, setDebouncedSearch] = useState(searchValue ?? '');
  const onSearchChangeRef = useRef(onSearchChange);
  onSearchChangeRef.current = onSearchChange;
  const lastEmittedSearchRef = useRef(searchValue ?? '');
  useEffect(() => {
    if (searchValue !== undefined) {
      setInternalSearch(searchValue);
      setDebouncedSearch(searchValue);
      lastEmittedSearchRef.current = searchValue;
    }
  }, [searchValue]);
  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(internalSearch);
      if (onSearchChangeRef.current && internalSearch !== lastEmittedSearchRef.current) {
        lastEmittedSearchRef.current = internalSearch;
        onSearchChangeRef.current(internalSearch);
      }
    }, searchDebounceMs);
    return () => clearTimeout(timer);
  }, [internalSearch, searchDebounceMs]);
  // Density state
  const [density, setDensity] = useState<DataTableDensity>(initialDensity);
  useEffect(() => { setDensity(initialDensity); }, [initialDensity]);
  // Column visibility preferences
  const colPrefDefs = useMemo<ColumnPreferenceDefinition<string>[]>(
    () => columns.map((col) => ({ key: col.key, defaultVisible: col.defaultVisible !== false, required: col.required, isAction: col.isAction, })),
    [columns],
  );
  const defaultVisibleKeys = useMemo( () => colPrefDefs.filter((c) => c.defaultVisible || c.required).map((c) => c.key), [colPrefDefs], );
  const [visibleKeys, setVisibleKeys] = useState<string[]>(() => (
    columnPreferencesStorageKey
      ? loadVisibleColumnKeys(columnPreferencesStorageKey, colPrefDefs)
      : defaultVisibleKeys
  ));
  useEffect(() => {
    setVisibleKeys((prev) => {
      if (!columnPreferencesStorageKey) {
        if (defaultVisibleKeys.length === prev.length && defaultVisibleKeys.every((k, i) => k === prev[i])) {
          return prev;
        }
        return defaultVisibleKeys;
      }
      const valid = new Set(columns.map((c) => c.key));
      const kept = prev.filter((k) => valid.has(k));
      const next = kept.length > 0 ? kept : defaultVisibleKeys;
      if (next.length === prev.length && next.every((k, i) => k === prev[i])) {
        return prev;
      }
      return next;
    });
  }, [columns, defaultVisibleKeys, columnPreferencesStorageKey]);
  const handleApplyVisibleColumns = (nextKeys: string[]) => {
    setVisibleKeys(nextKeys);
    if (columnPreferencesStorageKey) {
      saveVisibleColumnKeys(columnPreferencesStorageKey, colPrefDefs, nextKeys);
    }
  };
  const visibleColumns = useMemo(() => { const set = new Set(visibleKeys); return columns.filter((col) => set.has(col.key)); }, [columns, visibleKeys]);
  // Sorting (controlled or uncontrolled)
  const [internalSortKey, setInternalSortKey] = useState<string | null>(null);
  const [internalSortDir, setInternalSortDir] = useState<SortDirection>('asc');
  const activeSortKey = controlledSortKey !== undefined ? controlledSortKey : internalSortKey;
  const activeSortDir = controlledSortDir !== undefined ? controlledSortDir : internalSortDir;
  const handleToggleSort = (colKey: string) => {
    const nextDir: SortDirection = activeSortKey === colKey && activeSortDir === 'asc' ? 'desc' : 'asc';
    if (onSortChange) {
      onSortChange(colKey, nextDir);
    } else {
      setInternalSortKey(colKey);
      setInternalSortDir(nextDir);
    }
  };
  // Filter & sort rows
  const displayedRows = useMemo(() => {
    let list: readonly T[] = rows;
    const query = debouncedSearch.trim().toLowerCase();
    if (query && searchFilter) {
      list = list.filter((row) => searchFilter(row, query));
    }
    if (activeSortKey && !onSortChange) {
      const sortCol = columns.find((c) => c.key === activeSortKey);
      if (sortCol?.sortable) {
        const getVal = sortCol.sortValue ?? sortCol.exportValue ?? ((r: T) => (r as Record<string, unknown>)[sortCol.key]);
        const dir = activeSortDir === 'asc' ? 1 : -1;
        list = [...list].sort((a, b) => defaultCompare(getVal(a), getVal(b)) * dir);
      }
    }
    return list;
  }, [activeSortDir, activeSortKey, columns, debouncedSearch, onSortChange, rows, searchFilter]);
  // Selection (controlled or uncontrolled)
  const [internalSelectedKeys, setInternalSelectedKeys] = useState<(string | number)[]>([]);
  const activeSelectedKeys = controlledSelectedKeys !== undefined ? controlledSelectedKeys : internalSelectedKeys;
  const selectedKeySet = useMemo(() => new Set(activeSelectedKeys), [activeSelectedKeys]);
  const updateSelection = (nextKeys: (string | number)[]) => { if (onSelectionChange) onSelectionChange(nextKeys); else setInternalSelectedKeys(nextKeys); };
  const allDisplayedKeys = useMemo( () => displayedRows.map((row, index) => getRowKey(row, index)), [displayedRows, getRowKey], );
  const allSelected = allDisplayedKeys.length > 0 && allDisplayedKeys.every((k) => selectedKeySet.has(k));
  const someSelected = !allSelected && allDisplayedKeys.some((k) => selectedKeySet.has(k));
  const toggleAllSelection = () => {
    if (allSelected) {
      updateSelection(activeSelectedKeys.filter((k) => !allDisplayedKeys.includes(k)));
    } else {
      updateSelection(Array.from(new Set([...activeSelectedKeys, ...allDisplayedKeys])));
    }
  };
  const toggleRowSelection = (key: string | number) => {
    if (selectedKeySet.has(key)) {
      updateSelection(activeSelectedKeys.filter((k) => k !== key));
    } else {
      updateSelection([...activeSelectedKeys, key]);
    }
  };
  const selectedRows = useMemo( () => displayedRows.filter((row, index) => selectedKeySet.has(getRowKey(row, index))), [displayedRows, getRowKey, selectedKeySet], );
  // Virtualization
  const shouldVirtualize = virtualized === true || (virtualized !== false && displayedRows.length > virtualizeThreshold);
  const effectiveRowHeight = density === 'compact' ? Math.max(34, estimateRowHeight - 8) : estimateRowHeight;
  const rowVirtualizer = useVirtualizer({
    count: shouldVirtualize ? displayedRows.length : 0,
    getScrollElement: () => scrollContainerRef.current,
    estimateSize: () => effectiveRowHeight,
    overscan,
    initialRect: { width: 1000, height: maxHeight },
    observeElementRect: (instance, cb) => {
      const el = instance.scrollElement;
      if (!el) return undefined;
      const emit = () => { const rect = el.getBoundingClientRect(); cb({ width: rect.width > 0 ? rect.width : 1000, height: rect.height > 0 ? rect.height : maxHeight, }); };
      emit();
      if (typeof ResizeObserver === 'undefined') return undefined;
      const observer = new ResizeObserver(emit);
      observer.observe(el);
      return () => observer.disconnect();
    },
  });
  const virtualItems = shouldVirtualize ? rowVirtualizer.getVirtualItems() : [];
  const paddingTop = shouldVirtualize && virtualItems.length > 0 ? virtualItems[0].start : 0;
  const paddingBottom = shouldVirtualize && virtualItems.length > 0 ? Math.max(0, rowVirtualizer.getTotalSize() - virtualItems[virtualItems.length - 1].end) : 0;
  // Export data source (exports all filtered rows, not just visible virtual slice)
  const exportData = useMemo<TableExportData | undefined>(() => {
    if (!exportFilename) return undefined;
    const exportCols = visibleColumns.filter((col) => !col.isAction);
    return {
      headers: exportCols.map((col) => col.exportLabel || (typeof col.header === 'string' ? col.header : col.key)),
      rows: displayedRows.map((row) => exportCols.map((col) => {
        const val = col.exportValue ? col.exportValue(row) : (row as Record<string, unknown>)[col.key];
        return val === null || val === undefined ? '' : String(val);
      })),
    };
  }, [displayedRows, exportFilename, visibleColumns]);
  const showSearch = Boolean(onSearchChange || searchFilter || searchValue !== undefined);
  const hasToolbar = showSearch
    || Boolean(filters?.length)
    || Boolean(toolbarStart)
    || Boolean(toolbarEnd)
    || showDensityToggle
    || Boolean(columnPreferencesStorageKey)
    || Boolean(exportFilename);
  const errorMessage = error instanceof Error ? error.message : (typeof error === 'string' ? error : null);
  const totalColSpan = visibleColumns.length + (selectable ? 1 : 0);
  const renderRow = (row: T, index: number) => {
    const key = getRowKey(row, index);
    const checked = selectable && selectedKeySet.has(key);
    return (
      <tr
        key={key}
        data-index={index}
        onClick={onRowClick ? () => onRowClick(row, index) : undefined}
        className={`${onRowClick ? 'cursor-pointer' : ''} ${checked ? 'bg-[var(--ui-accent-subtle)]' : ''} ${rowClassName ? rowClassName(row, index) : ''}`.trim()}
      >
        {selectable && (
          <td className="w-10 px-3 text-center" onClick={(e) => e.stopPropagation()}>
            <input
              type="checkbox"
              checked={checked}
              aria-label={zh ? `选择第 ${index + 1} 行` : `Select row ${index + 1}`}
              onChange={() => toggleRowSelection(key)}
              className="h-4 w-4 cursor-pointer accent-[var(--ui-accent)]"
            />
          </td>
        )}
        {visibleColumns.map((col) => (
          <td
            key={col.key}
            className={`${ALIGN_CLASS[col.align ?? 'left']} ${col.className ?? ''}`.trim()}
            style={{ width: col.width, minWidth: col.minWidth }}
          >
            {col.renderCell(row, index)}
          </td>
        ))}
      </tr>
    );
  };
  return (
    <div className={`flex flex-col gap-3 ${className}`.trim()}>
      {hasToolbar && (
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div className="flex flex-wrap items-center gap-2">
            {toolbarStart}
            {showSearch && (
              <label className="relative flex items-center">
                <Search size={14} className="pointer-events-none absolute left-2.5 text-[var(--ui-fg-subtle)]" aria-hidden="true" />
                <input
                  type="search"
                  value={internalSearch}
                  onChange={(e) => setInternalSearch(e.target.value)}
                  placeholder={searchPlaceholder || (zh ? '搜索...' : 'Search...')}
                  aria-label={searchPlaceholder || (zh ? '搜索' : 'Search')}
                  className="h-9 w-56 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] pl-8 pr-3 text-xs text-[var(--ui-fg)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)] sm:w-64"
                />
              </label>
            )}
            {filters?.map((filter) => (
              <select
                key={filter.key}
                value={filter.value}
                aria-label={filter.label}
                onChange={(e) => filter.onChange(e.target.value)}
                className="h-9 rounded-lg border border-[var(--ui-border)] bg-[var(--ui-surface)] px-2.5 text-xs text-[var(--ui-fg)] outline-none focus-visible:ring-2 focus-visible:ring-[var(--ui-accent)]"
              >
                <option value="">{filter.allLabel || filter.label}</option>
                {filter.options.map((opt) => ( <option key={opt.value} value={opt.value}>{opt.label}</option> ))}
              </select>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {toolbarEnd}
            {showDensityToggle && (
              <button
                type="button"
                onClick={() => setDensity((d) => (d === 'compact' ? 'comfortable' : 'compact'))}
                className="nx-table-tool-button px-2.5 text-xs"
                title={zh ? '切换表格密度' : 'Toggle table density'}
              >
                {density === 'compact' ? (zh ? '紧凑' : 'Compact') : (zh ? '标准' : 'Normal')}
              </button>
            )}
            {columnPreferencesStorageKey && (
              <ColumnSettingsButton
                columns={columns.map((col) => ({
                  key: col.key,
                  label: col.exportLabel || (typeof col.header === 'string' ? col.header : col.key),
                  required: col.required,
                  isAction: col.isAction,
                }))}
                visibleKeys={visibleKeys}
                defaultVisibleKeys={defaultVisibleKeys}
                onApply={handleApplyVisibleColumns}
                language={language}
              />
            )}
            {exportFilename && (
              <TableExportMenu
                tableRef={tableRef}
                filename={exportFilename}
                language={language === 'zh' ? 'zh' : 'en'}
                disabled={displayedRows.length === 0}
                exportData={exportData}
              />
            )}
          </div>
        </div>
      )}
      {selectable && selectedRows.length > 0 && bulkActions && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--ui-accent)]/30 bg-[var(--ui-accent-subtle)] px-3.5 py-2 text-xs text-[var(--ui-fg)]">
          <span className="font-medium">
            {zh ? `已选择 ${selectedRows.length} 项` : `${selectedRows.length} selected`}
          </span>
          <div className="flex items-center gap-2"> {bulkActions(selectedRows, () => updateSelection([]))} </div>
        </div>
      )}
      {errorMessage && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs text-red-700 dark:border-red-900/60 dark:bg-red-950/40 dark:text-red-300"
        >
          <div className="flex items-center gap-2"> <AlertCircle size={16} className="shrink-0" aria-hidden="true" /> <span>{errorMessage}</span> </div>
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="inline-flex items-center gap-1 rounded-md border border-red-300 bg-white px-2.5 py-1 font-medium text-red-700 hover:bg-red-50 dark:border-red-800 dark:bg-red-950 dark:text-red-200"
            >
              <RefreshCw size={12} />
              <span>{zh ? '重试' : 'Retry'}</span>
            </button>
          )}
        </div>
      )}
      <DataTableFrame density={density}>
        <div ref={scrollContainerRef} className="w-full overflow-auto" style={shouldVirtualize ? { maxHeight } : undefined} >
          <table
            ref={tableRef}
            className={`nx-data-table ${density === 'compact' ? 'nx-data-table--compact' : ''}`.trim()}
          >
            <thead className={shouldVirtualize ? 'sticky top-0 z-10 bg-[var(--ui-surface-muted)]' : undefined}>
              <tr>
                {selectable && (
                  <th className="w-10 px-3 text-center">
                    <input
                      type="checkbox"
                      checked={allSelected}
                      ref={(el) => {
                        if (el) el.indeterminate = someSelected;
                      }}
                      aria-label={zh ? '全选' : 'Select all'}
                      onChange={toggleAllSelection}
                      className="h-4 w-4 cursor-pointer accent-[var(--ui-accent)]"
                    />
                  </th>
                )}
                {visibleColumns.map((col) => (
                  <th
                    key={col.key}
                    className={`${ALIGN_CLASS[col.align ?? 'left']} ${col.headerClassName ?? ''}`.trim()}
                    style={{ width: col.width, minWidth: col.minWidth }}
                  >
                    {col.sortable ? (
                      <button type="button" onClick={() => handleToggleSort(col.key)} className="inline-flex items-center gap-1 font-semibold hover:text-[var(--ui-fg)]" >
                        <span>{col.header}</span>
                        {activeSortKey === col.key ? (
                          activeSortDir === 'asc' ? <ArrowUp size={13} /> : <ArrowDown size={13} />
                        ) : (
                          <ArrowUpDown size={13} className="opacity-40" />
                        )}
                      </button>
                    ) : col.header}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {loading && displayedRows.length === 0 ? (
                <tr> <td colSpan={totalColSpan} className="py-10 text-center text-xs text-[var(--ui-fg-muted)]"> {zh ? '加载中...' : 'Loading...'} </td> </tr>
              ) : displayedRows.length === 0 ? (
                <tr>
                  <td colSpan={totalColSpan} className="p-4">
                    <EmptyState title={emptyTitle || (zh ? '暂无数据' : 'No data')} description={emptyDescription} action={emptyAction} className="border-0 py-8" />
                  </td>
                </tr>
              ) : shouldVirtualize ? (
                <>
                  {paddingTop > 0 && (
                    <tr aria-hidden="true"> <td colSpan={totalColSpan} style={{ height: paddingTop, padding: 0, border: 0 }} /> </tr>
                  )}
                  {virtualItems.map((virtualRow) => renderRow(displayedRows[virtualRow.index], virtualRow.index))}
                  {paddingBottom > 0 && (
                    <tr aria-hidden="true"> <td colSpan={totalColSpan} style={{ height: paddingBottom, padding: 0, border: 0 }} /> </tr>
                  )}
                </>
              ) : (
                displayedRows.map((row, index) => renderRow(row, index))
              )}
            </tbody>
          </table>
        </div>
        {pagination && (
          <Pagination
            currentPage={pagination.currentPage}
            totalItems={pagination.totalItems}
            itemsPerPage={pagination.itemsPerPage}
            onPageChange={pagination.onPageChange}
            onItemsPerPageChange={pagination.onItemsPerPageChange}
            language={language}
            alwaysVisible={pagination.alwaysVisible}
            compactWhenSinglePage={pagination.compactWhenSinglePage}
            itemLabel={pagination.itemLabel}
            pageUnitLabel={pagination.pageUnitLabel}
          />
        )}
      </DataTableFrame>
    </div>
  );
}

export default VirtualDataTable;

