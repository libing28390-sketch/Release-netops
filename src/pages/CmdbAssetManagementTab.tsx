import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ChevronRight, Filter, FolderTree, Package, RefreshCw, Server, SlidersHorizontal, Tag, X } from "lucide-react";
import PageHero from "../components/PageHero";
import TagFilterDropdown from "../components/TagFilterDropdown";
import Pagination from "../components/Pagination";
import CmdbInterfaceCollectionProgress from "../components/CmdbInterfaceCollectionProgress";
import { ActionIconButton } from "../components/ui/ActionIconButton";
import { ColumnSettingsButton, ListSearchInput, ListToolbar } from "../components/ui/TableListControls";
import { TableExportMenu } from "../components/ui/TableExportMenu";
import { MobileCard, MobileCardField, MobileCardList } from "../components/ui/MobileCardList";
import { useIsMobile } from "../hooks/useIsMobile";
import { useJobPolling } from "../hooks/useJobPolling";
import { apiRequest } from "../api/http";
import { fetchAllPaginatedItems } from "../utils/pagination";
import { buildCmdbExportData } from "./cmdbExport";
import { buildCmdbAssetTree, CMDB_ASSET_TYPE_LABELS, type TreeNode, type TreeRow } from "./cmdbAssetTree";
import { BatchTagModal } from "./AssetManagement/components/BatchTagModal";
import type { SessionUser, TagDefinition } from "../types";
import { DEVICE_CATEGORY_LABELS, deviceCategoryLabel, deviceRoleLabel } from "../domain/deviceLabels";

interface Props {
  language?: string;
  currentUser?: Pick<SessionUser, "role">;
  defaultView?: "devices";
  defaultAdvanced?: boolean;
}

interface AssetTag { id: string; code?: string; label: string; label_zh: string; color: string; category: string; }

interface AssetRow {
  id?: string;
  asset_id?: string;
  device_id?: string;
  hostname: string;
  asset_tag: string;
  serial_number: string;
  asset_type: string;
  device_category: string;
  device_role: string;
  vendor: string;
  model: string;
  platform?: string;
  site_id?: string;
  site_code?: string;
  site_name?: string;
  management_ip: string;
  business_ip?: string;
  online_status: string;
  status?: string;
  lifecycle_status: string;
  interface_count?: number;
  link_count?: number;
  created_at?: string;
  updated_at?: string;
  tags?: AssetTag[];
}

interface AdvancedFilters {
  search_field: string;
  search_mode: "fuzzy" | "exact";
  asset_type: string;
  device_category: string;
  vendor: string;
  platform: string;
  lifecycle_status: string;
  tag_match_all: boolean;
}

type ColumnKey =
  | "hostname" | "management_ip" | "type_role" | "site_name" | "status" | "tags"
  | "asset_tag" | "asset_type" | "category" | "role" | "vendor" | "model"
  | "platform" | "serial" | "business_ip" | "lifecycle" | "interface_count"
  | "link_count" | "created" | "updated";
type ColumnVisibility = Record<ColumnKey, boolean>;

const INITIAL_ADVANCED: AdvancedFilters = {
  search_field: "all",
  search_mode: "fuzzy",
  asset_type: "all",
  device_category: "",
  vendor: "",
  platform: "",
  lifecycle_status: "all",
  tag_match_all: true,
};

const FIELD_OPTIONS = [
  ["all", "全部字段", "All fields"],
  ["hostname", "设备名称", "Hostname"],
  ["asset_tag", "资产编号", "Asset tag"],
  ["serial_number", "序列号 / SN", "Serial / SN"],
  ["ip", "管理 / 业务 IP", "Management / business IP"],
  ["management_ip", "管理 IP", "Management IP"],
  ["business_ip", "业务 IP", "Business IP"],
  ["vendor", "厂商", "Vendor"],
  ["model", "型号", "Model"],
  ["platform", "平台", "Platform"],
] as const;

const TYPE_OPTIONS = [
  ["all", "全部类型", "All types"],
  ["network_device", "网络设备", "Network device"],
  ["server", "服务器", "Server"],
  ["other", "其他资产", "Other"],
] as const;

const CATEGORY_OPTIONS: Array<[string, string, string]> = [
  ["", "全部设备类别", "All device categories"],
  ...Object.entries(DEVICE_CATEGORY_LABELS)
    .filter(([value]) => !["network_device", "server", "unknown"].includes(value))
    .map(([value, label]): [string, string, string] => [value, label.zh, label.en]),
];

const STATUS_LABELS: Record<string, [string, string]> = {
  online: ["在线", "Online"],
  offline: ["离线", "Offline"],
  pending: ["待确认", "Pending"],
};

const LIFECYCLE_LABELS: Record<string, [string, string]> = {
  production: ["已投产", "Production"],
  staging: ["待投产", "Staging"],
  maintenance: ["维护中", "Maintenance"],
  decommissioned: ["已退役", "Decommissioned"],
};

const DUPLICATE_TAG_CATEGORIES = new Set(["status", "online_status", "vendor", "platform", "lifecycle"]);
const DUPLICATE_STATUS_TOKENS = new Set(["online", "offline", "pending", "在线", "离线", "待确认"]);

const COLUMN_DEFS: Array<{ key: ColumnKey; zh: string; en: string; required?: boolean }> = [
  { key: "hostname", zh: "设备名称", en: "Hostname", required: true },
  { key: "management_ip", zh: "管理 IP", en: "Management IP", required: true },
  { key: "type_role", zh: "类型 / 角色", en: "Type / Role", required: true },
  { key: "site_name", zh: "站点", en: "Site", required: true },
  { key: "status", zh: "在线状态", en: "Status", required: true },
  { key: "tags", zh: "业务标签", en: "Tags" },
  { key: "asset_tag", zh: "资产编号", en: "Asset tag" },
  { key: "asset_type", zh: "资产类型", en: "Asset type" },
  { key: "category", zh: "设备类别", en: "Device category" },
  { key: "role", zh: "设备角色", en: "Device role" },
  { key: "vendor", zh: "厂商", en: "Vendor" },
  { key: "model", zh: "型号", en: "Model" },
  { key: "platform", zh: "平台", en: "Platform" },
  { key: "serial", zh: "序列号", en: "Serial" },
  { key: "business_ip", zh: "业务 IP", en: "Business IP" },
  { key: "lifecycle", zh: "生命周期", en: "Lifecycle" },
  { key: "interface_count", zh: "接口数", en: "Interfaces" },
  { key: "link_count", zh: "链路数", en: "Links" },
  { key: "created", zh: "创建时间", en: "Created" },
  { key: "updated", zh: "更新时间", en: "Updated" },
];

const DEFAULT_COLUMNS: ColumnVisibility = {
  hostname: true, management_ip: true, type_role: true, site_name: true, status: true, tags: true,
  asset_tag: false, asset_type: false, category: false, role: false, vendor: false, model: false,
  platform: false, serial: false, business_ip: false, lifecycle: false, interface_count: false,
  link_count: false, created: false, updated: false,
};

const COLUMN_STORAGE_KEY = "cmdb-asset-catalog-columns-v3";

function authHeaders(): Record<string, string> {
  return { Authorization: `Bearer ${localStorage.getItem("netops_token") || ""}` };
}
function rowKeyOf(row: AssetRow): string {
  return String(row.id || row.asset_id || row.device_id || row.hostname || "");
}
function labelOf(map: Record<string, [string, string]>, value: string, zh: boolean): string {
  return map[value]?.[zh ? 0 : 1] || value || (zh ? "未分配" : "Unassigned");
}
function formatDate(value?: string): string {
  return value ? value.replace("T", " ").replace(/\+00:00$/, "").slice(0, 19) : "—";
}
function filterBusinessTags(row: AssetRow): AssetTag[] {
  const tags = row.tags || [];
  if (!tags.length) return [];
  const vendor = String(row.vendor || "").trim().toLowerCase();
  const platform = String(row.platform || "").trim().toLowerCase();
  return tags.filter((tag) => {
    const cat = String(tag.category || "").trim().toLowerCase();
    if (DUPLICATE_TAG_CATEGORIES.has(cat)) return false;
    const lblZh = String(tag.label_zh || "").trim().toLowerCase();
    const lblEn = String(tag.label || "").trim().toLowerCase();
    if (DUPLICATE_STATUS_TOKENS.has(lblZh) || DUPLICATE_STATUS_TOKENS.has(lblEn)) return false;
    if (vendor && (lblZh === vendor || lblEn === vendor)) return false;
    if (platform && (lblZh === platform || lblEn === platform)) return false;
    return true;
  });
}

const CmdbAssetManagementTab: React.FC<Props> = ({ language = "zh", currentUser, defaultView, defaultAdvanced }) => {
  const zh = language !== "en";
  const isMobile = useIsMobile();
  const role = currentUser?.role;
  const canWrite = !role || role === "Operator" || role === "Administrator";
  const canManageTags = !role || role === "Administrator";
  const [searchParams] = useSearchParams();
  const isDeviceView = defaultView === "devices" || searchParams.get("view") === "devices";
  const initialAdvancedOpen = Boolean(defaultAdvanced || searchParams.get("advanced") === "1");

  const [treeRows, setTreeRows] = useState<TreeRow[]>([]);
  const [assets, setAssets] = useState<AssetRow[]>([]);
  const [allTags, setAllTags] = useState<TagDefinition[]>([]);
  const [expanded, setExpanded] = useState<Set<string>>(new Set(["root"]));
  const [treeCollapsed, setTreeCollapsed] = useState<boolean>(() => typeof window !== "undefined" && window.innerWidth < 1024);
  const [selectedBranch, setSelectedBranch] = useState<Record<string, string>>({});
  const [selectedLabel, setSelectedLabel] = useState(zh ? "全部资产" : "All assets");
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [selectedTagIds, setSelectedTagIds] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [status, setStatus] = useState("all");
  const [filterTagIds, setFilterTagIds] = useState<string[]>([]);
  const [advancedOpen, setAdvancedOpen] = useState(initialAdvancedOpen);
  const [advanced, setAdvanced] = useState<AdvancedFilters>(() => ({
    ...INITIAL_ADVANCED,
    ...(isDeviceView ? { asset_type: "network_device" } : {}),
  }));
  const [debouncedVendor, setDebouncedVendor] = useState("");
  const [debouncedPlatform, setDebouncedPlatform] = useState("");
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [treeLoading, setTreeLoading] = useState(true);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [tagModalOpen, setTagModalOpen] = useState(false);
  const [batchTagSaving, setBatchTagSaving] = useState(false);
  const [interfaceSyncing, setInterfaceSyncing] = useState(false);
  const [interfaceJobStatus, setInterfaceJobStatus] = useState<any | null>(null);
  const [interfaceJobSummary, setInterfaceJobSummary] = useState<any | null>(null);
  const assetTableRef = useRef<HTMLTableElement>(null);
  const assetRequestIdRef = useRef(0);
  const batchTagSavingRef = useRef(false);

  useEffect(() => {
    const trimmed = query.trim();
    if (!trimmed) {
      setDebouncedQuery("");
      setPage(1);
      setSelectedIds([]);
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setDebouncedQuery(trimmed);
      setPage(1);
      setSelectedIds([]);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [query]);

  useEffect(() => {
    const trimmed = advanced.vendor.trim();
    if (!trimmed) {
      setDebouncedVendor("");
      setPage(1);
      setSelectedIds([]);
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setDebouncedVendor(trimmed);
      setPage(1);
      setSelectedIds([]);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [advanced.vendor]);

  useEffect(() => {
    const trimmed = advanced.platform.trim();
    if (!trimmed) {
      setDebouncedPlatform("");
      setPage(1);
      setSelectedIds([]);
      return undefined;
    }
    const timer = window.setTimeout(() => {
      setDebouncedPlatform(trimmed);
      setPage(1);
      setSelectedIds([]);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [advanced.platform]);

  const [visibleColumns, setVisibleColumns] = useState<ColumnVisibility>(() => {
    const base = isDeviceView ? { ...DEFAULT_COLUMNS, platform: true, interface_count: true } : DEFAULT_COLUMNS;
    try {
      const stored = JSON.parse(localStorage.getItem(COLUMN_STORAGE_KEY) || "{}");
      return { ...base, ...stored };
    } catch {
      return base;
    }
  });
  useEffect(() => { localStorage.setItem(COLUMN_STORAGE_KEY, JSON.stringify(visibleColumns)); }, [visibleColumns]);
  useEffect(() => {
    if (defaultAdvanced || searchParams.get("advanced") === "1") setAdvancedOpen(true);
    if (defaultView === "devices" || searchParams.get("view") === "devices") {
      setAdvanced((cur) => (cur.asset_type === "network_device" ? cur : { ...cur, asset_type: "network_device" }));
      setVisibleColumns((cur) => ({ ...cur, platform: true, interface_count: true }));
    }
  }, [defaultAdvanced, defaultView, searchParams]);

  const activeColumns = useMemo(() => COLUMN_DEFS.filter((column) => visibleColumns[column.key]), [visibleColumns]);
  const activeAdvancedCount = useMemo(() => {
    let count = 0;
    if (advanced.search_field !== "all" || advanced.search_mode !== "fuzzy") count += 1;
    if (advanced.asset_type !== "all" || advanced.device_category) count += 1;
    if (debouncedVendor || debouncedPlatform) count += 1;
    if (advanced.lifecycle_status !== "all") count += 1;
    if (!advanced.tag_match_all) count += 1;
    return count;
  }, [advanced.asset_type, advanced.device_category, advanced.lifecycle_status, advanced.search_field, advanced.search_mode, advanced.tag_match_all, debouncedPlatform, debouncedVendor]);

  const endpoint = isDeviceView ? "/api/cmdb/resources" : "/api/cmdb/assets";
  const includeCounts = !isDeviceView && (visibleColumns.interface_count || visibleColumns.link_count);
  const [listError, setListError] = useState("");

  const loadTree = useCallback(async () => {
    setTreeLoading(true);
    try {
      const response = await fetch("/api/cmdb/assets/tree", { headers: authHeaders() });
      const json = await response.json();
      if (!response.ok || json.success === false) throw new Error(json.detail || json.message || "Failed to load tree");
      setTreeRows(json.data?.items || []);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setTreeLoading(false);
    }
  }, []);

  const loadTags = useCallback(async () => {
    try {
      const response = await fetch("/api/tags/definitions", { headers: authHeaders() });
      const json = await response.json();
      if (response.ok) setAllTags(json.data || []);
    } catch { /* empty tag list renders safely */ }
  }, []);

  const buildParams = useCallback((requestedPage: number, requestedPageSize: number) => {
    const params = new URLSearchParams({
      page: String(requestedPage),
      page_size: String(requestedPageSize),
      q: debouncedQuery,
      status,
    });
    Object.entries(selectedBranch).forEach(([key, value]) => {
      if (value) params.set(key, value);
    });
    if (filterTagIds.length) params.set("tag_ids", filterTagIds.join(","));
    if (includeCounts) params.set("include_counts", "true");
    params.set("search_field", advanced.search_field);
    params.set("search_mode", advanced.search_mode);
    params.set("lifecycle_status", advanced.lifecycle_status);
    params.set("tag_match_all", String(advanced.tag_match_all));
    if (!params.get("asset_type") && advanced.asset_type !== "all") params.set("asset_type", advanced.asset_type);
    if (!params.get("device_category") && advanced.device_category) params.set("device_category", advanced.device_category);
    if (selectedBranch.device_role) params.set("device_role", selectedBranch.device_role);
    if (debouncedVendor) params.set("vendor", debouncedVendor);
    if (debouncedPlatform) params.set("platform", debouncedPlatform);
    return params;
  }, [advanced.asset_type, advanced.device_category, advanced.lifecycle_status, advanced.search_field, advanced.search_mode, advanced.tag_match_all, debouncedPlatform, debouncedQuery, debouncedVendor, filterTagIds, selectedBranch, status, includeCounts]);

  const loadAssets = useCallback(async (signal?: AbortSignal) => {
    const requestId = ++assetRequestIdRef.current;
    setLoading(true);
    try {
      const response = await fetch(`${endpoint}?${buildParams(page, pageSize).toString()}`, { headers: authHeaders(), signal });
      const json = await response.json();
      if (signal?.aborted || requestId !== assetRequestIdRef.current) return;
      if (!response.ok || json.success === false) throw new Error(json.detail || json.message || "Failed to load assets");
      setListError("");
      setAssets(json.data?.items || []);
      setTotal(Number(json.data?.total || 0));
    } catch (err) {
      if (signal?.aborted || requestId !== assetRequestIdRef.current) return;
      setAssets([]);
      setSelectedIds([]);
      setTotal(0);
      setListError(err instanceof Error ? err.message : String(err));
    } finally {
      if (!signal?.aborted && requestId === assetRequestIdRef.current) setLoading(false);
    }
  }, [buildParams, page, pageSize, endpoint]);

  useEffect(() => { void loadTree(); void loadTags(); }, [loadTags, loadTree]);
  useEffect(() => {
    const controller = new AbortController();
    void loadAssets(controller.signal);
    return () => { controller.abort(); assetRequestIdRef.current += 1; };
  }, [loadAssets]);

  const loadInterfaceJob = useCallback(async (jobId: string, signal: AbortSignal) => {
    const p = await apiRequest<any>(`/api/cmdb/interfaces/sync/${encodeURIComponent(jobId)}`, { signal });
    return { ...(p.data || p), job_id: jobId };
  }, []);
  useJobPolling({
    jobId: interfaceJobStatus?.job_id,
    enabled: Boolean(interfaceJobStatus?.job_id),
    loadJob: loadInterfaceJob,
    onJob: setInterfaceJobStatus,
    intervalMs: 2000,
    onTerminal: useCallback(async (job: any) => {
      setInterfaceSyncing(false);
      setInterfaceJobSummary(job);
      setInterfaceJobStatus(null);
      setNotice(zh ? `接口采集完成：成功 ${job.success_count || 0} 台，失败 ${Number(job.failed_count || 0)} 台。` : `Interface collection finished: ${job.success_count || 0} succeeded, ${Number(job.failed_count || 0)} failed.`);
      await loadAssets();
    }, [loadAssets, zh]),
    onUnauthorized: useCallback(() => {
      setInterfaceSyncing(false);
      setInterfaceJobStatus(null);
      setError(zh ? "登录状态已失效，请重新登录。" : "Your session expired. Sign in again.");
    }, [zh]),
  });

  const triggerDeviceInterfaceSync = async (asset: AssetRow) => {
    if (!canWrite) return;
    const deviceId = String(asset.device_id || "").trim();
    if (!deviceId || interfaceSyncing) return;
    setInterfaceSyncing(true);
    setError("");
    try {
      const json = await apiRequest<any>("/api/cmdb/interfaces/sync", {
        method: "POST",
        body: JSON.stringify({ device_ids: [deviceId] }),
      });
      const job = json.data?.job || json.data || {};
      const jobId = json.data?.job_id || job.job_id || job.id;
      if (!jobId) throw new Error(zh ? "接口采集任务未返回任务编号" : "Interface collection did not return a job id");
      setInterfaceJobSummary(null);
      setInterfaceJobStatus({ ...job, job_id: jobId });
      setNotice(zh ? `已启动接口采集（${asset.hostname || deviceId}）` : `Interface collection started (${asset.hostname || deviceId})`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setInterfaceSyncing(false);
    }
  };

  const tree = useMemo(() => buildCmdbAssetTree(treeRows, zh), [treeRows, zh]);
  const allPageSelected = assets.length > 0 && assets.every((asset) => selectedIds.includes(rowKeyOf(asset)));
  const selectBranch = (node: TreeNode) => { setSelectedBranch(node.branch || {}); setSelectedLabel(node.label); setPage(1); setSelectedIds([]); };
  const toggleNode = (node: TreeNode) => setExpanded((cur) => { const next = new Set(cur); if (next.has(node.id)) next.delete(node.id); else next.add(node.id); return next; });
  const resetFilters = () => {
    setQuery("");
    setDebouncedQuery("");
    setStatus("all");
    setFilterTagIds([]);
    setAdvanced({
      ...INITIAL_ADVANCED,
      ...(isDeviceView ? { asset_type: "network_device" } : {}),
    });
    setDebouncedVendor("");
    setDebouncedPlatform("");
    setSelectedBranch({});
    setSelectedLabel(zh ? "全部资产" : "All assets");
    setPage(1);
    setSelectedIds([]);
  };

  const batchTag = async () => {
    if (!canManageTags || batchTagSavingRef.current) return;
    const deviceIds = assets.filter((asset) => selectedIds.includes(rowKeyOf(asset)) && asset.device_id).map((asset) => asset.device_id as string);
    if (!deviceIds.length || !selectedTagIds.length) return;
    batchTagSavingRef.current = true;
    setBatchTagSaving(true);
    setError("");
    try {
      const response = await fetch("/api/tags/devices/batch", {
        method: "POST",
        headers: { ...authHeaders(), "Content-Type": "application/json" },
        body: JSON.stringify({ device_ids: deviceIds, tag_ids: selectedTagIds }),
      });
      const json = await response.json().catch(() => ({}));
      if (!response.ok || json.success === false) {
        setError(json.detail || json.message || (zh ? "标签更新失败" : "Tag update failed"));
        return;
      }
      setTagModalOpen(false);
      setSelectedTagIds([]);
      setSelectedIds([]);
      await loadAssets();
      await loadTree();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : (zh ? "网络错误，标签更新失败" : "Network error while updating tags"));
    } finally {
      batchTagSavingRef.current = false;
      setBatchTagSaving(false);
    }
  };

  const renderNode = (node: TreeNode, depth = 0): React.ReactNode => {
    const isExpanded = expanded.has(node.id);
    const isSelected = JSON.stringify(selectedBranch) === JSON.stringify(node.branch || {});
    return (
      <div key={node.id}>
        <div className={`group flex items-center gap-1.5 rounded-lg px-2 py-2 text-xs transition-colors ${isSelected ? "bg-cyan-50 text-cyan-800" : "text-slate-600 hover:bg-slate-50"}`} style={{ paddingLeft: `${8 + depth * 14}px` }}>
          {node.children.length > 0 ? (
            <button type="button" onClick={() => toggleNode(node)} className="shrink-0 text-slate-400" aria-label={isExpanded ? (zh ? "折叠" : "Collapse") : (zh ? "展开" : "Expand")}>
              <ChevronRight size={14} className={isExpanded ? "rotate-90 transition-transform" : "transition-transform"} />
            </button>
          ) : <span className="w-[14px]" />}
          <button type="button" onClick={() => selectBranch(node)} className="flex min-w-0 flex-1 items-center gap-2 text-left">
            {node.kind === "site" ? <FolderTree size={14} className="text-cyan-600" /> : node.kind === "type" ? <Server size={14} className="text-indigo-500" /> : node.kind === "root" ? <Package size={14} className="text-cyan-600" /> : <Tag size={13} className="text-slate-400" />}
            <span className="truncate">{node.label}</span>
            <span className="ml-auto rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] tabular-nums text-slate-500">{node.count}</span>
          </button>
        </div>
        {isExpanded && node.children.map((child) => renderNode(child, depth + 1))}
      </div>
    );
  };

  const renderCell = (asset: AssetRow, key: ColumnKey): React.ReactNode => {
    if (key === "hostname") return <span className="font-semibold text-slate-800 dark:text-slate-100">{asset.hostname || "—"}</span>;
    if (key === "management_ip" || key === "business_ip" || key === "asset_tag" || key === "serial") {
      const val = key === "serial" ? asset.serial_number : asset[key];
      return <span className="whitespace-nowrap font-mono text-slate-600 dark:text-slate-300">{val || "—"}</span>;
    }
    if (key === "type_role") {
      const typeLabel = labelOf(CMDB_ASSET_TYPE_LABELS, asset.asset_type, zh);
      const roleText = asset.device_role ? deviceRoleLabel(asset.device_role, zh ? "zh" : "en") : "";
      return (
        <div className="min-w-0">
          <div className="truncate text-slate-700 dark:text-slate-200">{typeLabel}</div>
          {roleText && <div className="truncate text-[11px] text-slate-400">{roleText}</div>}
        </div>
      );
    }
    if (key === "asset_type") return <span className="text-slate-700">{labelOf(CMDB_ASSET_TYPE_LABELS, asset.asset_type, zh)}</span>;
    if (key === "category") return <span className="text-slate-700">{deviceCategoryLabel(asset.device_category || "other", zh ? "zh" : "en")}</span>;
    if (key === "role") return <span className="text-slate-600">{deviceRoleLabel(asset.device_role, zh ? "zh" : "en")}</span>;
    if (key === "site_name") return <span className="text-slate-700">{asset.site_name || "—"}</span>;
    if (key === "status") {
      return (
        <span className={`inline-flex rounded-full px-2 py-0.5 text-[11px] font-semibold ${asset.online_status === "online" ? "bg-emerald-50 text-emerald-700" : asset.online_status === "offline" ? "bg-rose-50 text-rose-700" : "bg-amber-50 text-amber-700"}`}>
          {labelOf(STATUS_LABELS, asset.online_status, zh)}
        </span>
      );
    }
    if (key === "tags") {
      const filtered = filterBusinessTags(asset);
      if (!filtered.length) return <span className="text-slate-300">—</span>;
      return (
        <div className="flex max-w-[200px] flex-wrap gap-1">
          {filtered.slice(0, 2).map((tag) => (
            <span key={tag.id} className="rounded-full px-2 py-0.5 text-[10px]" style={{ backgroundColor: `${tag.color || "#94a3b8"}18`, color: tag.color || "#64748b" }}>
              {zh ? tag.label_zh || tag.label : tag.label}
            </span>
          ))}
          {filtered.length > 2 && <span className="rounded-full bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-500">+{filtered.length - 2}</span>}
        </div>
      );
    }
    if (key === "interface_count" || key === "link_count") {
      return <span className="inline-flex min-w-7 justify-center rounded-full bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700">{Number(asset[key] || 0)}</span>;
    }
    const textMap: Record<string, string | undefined> = {
      vendor: asset.vendor, model: asset.model, platform: asset.platform,
      lifecycle: labelOf(LIFECYCLE_LABELS, asset.lifecycle_status, zh),
      created: formatDate(asset.created_at), updated: formatDate(asset.updated_at),
    };
    return <span className="text-slate-600">{textMap[key] || "—"}</span>;
  };

  const assetExportValue = (asset: AssetRow, key: ColumnKey): string | number => {
    if (key === "hostname") return asset.hostname || "—";
    if (key === "management_ip") return asset.management_ip || "—";
    if (key === "business_ip") return asset.business_ip || "—";
    if (key === "type_role") return [labelOf(CMDB_ASSET_TYPE_LABELS, asset.asset_type, zh), asset.device_role ? deviceRoleLabel(asset.device_role, zh ? "zh" : "en") : ""].filter(Boolean).join(" / ") || "—";
    if (key === "asset_tag") return asset.asset_tag || "—";
    if (key === "asset_type") return labelOf(CMDB_ASSET_TYPE_LABELS, asset.asset_type, zh);
    if (key === "category") return deviceCategoryLabel(asset.device_category || "other", zh ? "zh" : "en");
    if (key === "role") return deviceRoleLabel(asset.device_role, zh ? "zh" : "en");
    if (key === "site_name") return asset.site_name || "—";
    if (key === "status") return labelOf(STATUS_LABELS, asset.online_status, zh);
    if (key === "tags") return filterBusinessTags(asset).map((t) => (zh ? t.label_zh || t.label : t.label)).filter(Boolean).join(" · ") || "—";
    if (key === "vendor") return asset.vendor || "—";
    if (key === "model") return asset.model || "—";
    if (key === "platform") return asset.platform || "—";
    if (key === "serial") return asset.serial_number || "—";
    if (key === "lifecycle") return labelOf(LIFECYCLE_LABELS, asset.lifecycle_status, zh);
    if (key === "interface_count") return Number(asset.interface_count || 0);
    if (key === "link_count") return Number(asset.link_count || 0);
    if (key === "created") return formatDate(asset.created_at);
    return formatDate(asset.updated_at);
  };

  return (
    <div className="flex h-full min-h-0 min-w-0 w-full flex-col overflow-hidden">
      <PageHero icon={Server} eyebrow="CMDB" title={zh ? "资产与设备" : "Assets & Devices"} />
      <div className="min-h-0 min-w-0 flex-1 overflow-auto bg-slate-50/70 p-3 pb-[calc(0.75rem+var(--safe-bottom))] sm:p-4 md:p-5">
        {error && (
          <div className="mb-3 flex items-center justify-between rounded-xl border border-rose-200 bg-rose-50 px-4 py-2.5 text-xs text-rose-700">
            <span>{error}</span><button type="button" onClick={() => setError("")}><X size={14} /></button>
          </div>
        )}
        {notice && (
          <div className="mb-3 flex items-center justify-between rounded-xl border border-emerald-200 bg-emerald-50 px-4 py-2.5 text-xs text-emerald-700">
            <span>{notice}</span><button type="button" onClick={() => setNotice("")}><X size={14} /></button>
          </div>
        )}
        {(interfaceJobStatus?.job_id || interfaceJobSummary?.job_id || interfaceSyncing) && (
          <div className="mb-3">
            {!interfaceSyncing && !interfaceJobStatus?.job_id && interfaceJobSummary?.job_id && (
              <div className="mb-1 flex justify-end"><button type="button" onClick={() => setInterfaceJobSummary(null)} className="flex items-center gap-1 text-xs text-slate-500 hover:text-slate-700"><X size={14} />{zh ? "关闭采集结果" : "Dismiss"}</button></div>
            )}
            <CmdbInterfaceCollectionProgress job={interfaceJobStatus || interfaceJobSummary} language={language} loading={interfaceSyncing && !interfaceJobStatus?.job_id} />
          </div>
        )}
        <div className={`grid min-w-0 items-stretch gap-3 sm:gap-4 ${treeCollapsed ? "lg:grid-cols-[48px_minmax(0,1fr)]" : "lg:grid-cols-[240px_minmax(0,1fr)]"}`}>
          <aside className={`rounded-2xl border border-slate-200 bg-white shadow-sm ${treeCollapsed ? "p-2" : "p-3"}`}>
            <div className={`flex items-center border-slate-100 ${treeCollapsed ? "justify-between px-1 lg:mb-2 lg:justify-center lg:border-b lg:px-0 lg:pb-2.5" : "mb-2 justify-between border-b px-2 pb-2.5"}`}>
              {treeCollapsed ? (
                <button
                  type="button"
                  onClick={() => setTreeCollapsed(false)}
                  className="flex min-h-[38px] min-w-0 flex-1 items-center gap-2 rounded-lg px-2 text-left text-xs font-semibold text-slate-700 lg:hidden"
                >
                  <FolderTree size={14} className="shrink-0 text-cyan-600" />
                  <span className="truncate">{zh ? "资产分类" : "Asset tree"}: {selectedLabel}</span>
                </button>
              ) : (
                <span className="text-xs font-bold text-slate-800">{zh ? "资产分类" : "Asset tree"}</span>
              )}
              <div className="flex shrink-0 items-center gap-1">
                {!treeCollapsed && treeLoading && <RefreshCw size={13} className="animate-spin text-cyan-600" />}
                <button
                  type="button"
                  onClick={() => setTreeCollapsed((cur) => !cur)}
                  className="flex min-h-[36px] min-w-[36px] items-center justify-center rounded-lg p-1 text-slate-400 transition-colors hover:bg-cyan-50 hover:text-cyan-700 lg:min-h-0 lg:min-w-0"
                  title={treeCollapsed ? (zh ? "展开分类树" : "Expand tree") : (zh ? "收起分类树" : "Collapse tree")}
                  aria-label={treeCollapsed ? (zh ? "展开分类树" : "Expand tree") : (zh ? "收起分类树" : "Collapse tree")}
                >
                  {treeCollapsed ? <FolderTree size={14} /> : <ChevronRight size={14} className="rotate-180" />}
                </button>
              </div>
            </div>
            {!treeCollapsed && (
              <div className="max-h-[45dvh] overflow-y-auto lg:max-h-[calc(100vh-260px)]">
                {tree.length ? tree.map((node) => renderNode(node)) : <div className="px-2 py-8 text-center text-xs text-slate-400">{treeLoading ? "Loading…" : zh ? "暂无资产" : "No assets"}</div>}
              </div>
            )}
          </aside>
          <section className="flex min-h-0 min-w-0 flex-col rounded-2xl border border-slate-200 bg-white shadow-sm lg:min-h-[calc(100vh-200px)]">
            <ListToolbar className="relative border-b border-slate-100 p-3 sm:p-3.5">
              <ListSearchInput
                language={language}
                className="w-full min-w-0 sm:w-auto sm:min-w-[210px]"
                value={query}
                onChange={(event) => { setQuery(event.target.value); }}
                placeholder={zh ? "搜索设备名、编号、SN、IP、厂商…" : "Search hostname, tag, SN, IP, vendor…"}
                onClear={() => { setQuery(""); setDebouncedQuery(""); setPage(1); setSelectedIds([]); }}
              />
              <select value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); setSelectedIds([]); }} className="min-h-[40px] min-w-0 max-md:!min-w-[108px] flex-1 rounded-xl border border-slate-200 bg-white px-3 py-2 text-xs text-slate-600 sm:min-h-0 sm:flex-none">
                <option value="all">{zh ? "全部状态" : "All statuses"}</option>
                <option value="online">{zh ? "在线" : "Online"}</option>
                <option value="offline">{zh ? "离线" : "Offline"}</option>
                <option value="pending">{zh ? "待确认" : "Pending"}</option>
              </select>
              <TagFilterDropdown allTags={allTags} selectedTagIds={filterTagIds} onChange={(ids) => { setFilterTagIds(ids); setPage(1); setSelectedIds([]); }} language={language} />
              <button
                type="button"
                onClick={() => setAdvancedOpen((cur) => !cur)}
                className={`inline-flex min-h-[40px] items-center gap-1.5 rounded-xl border px-3 py-2 text-xs font-medium transition sm:min-h-0 ${advancedOpen || activeAdvancedCount ? "border-cyan-200 bg-cyan-50 text-cyan-700" : "border-slate-200 bg-white text-slate-600 hover:border-cyan-300"}`}
              >
                <SlidersHorizontal size={13} />
                {zh ? "高级筛选" : "Advanced"}
                {activeAdvancedCount > 0 && <span className="rounded-full bg-cyan-600 px-1.5 text-[10px] text-white">{activeAdvancedCount}</span>}
              </button>
              <ColumnSettingsButton
                columns={COLUMN_DEFS.map((column) => ({ key: column.key, label: zh ? column.zh : column.en, required: column.required }))}
                visibleKeys={COLUMN_DEFS.filter((column) => visibleColumns[column.key]).map((column) => column.key)}
                defaultVisibleKeys={COLUMN_DEFS.filter((column) => DEFAULT_COLUMNS[column.key]).map((column) => column.key)}
                onApply={(keys) => setVisibleColumns(Object.fromEntries(COLUMN_DEFS.map((column) => [column.key, keys.includes(column.key)])) as ColumnVisibility)}
                language={language}
                label={zh ? "列设置" : "Columns"}
              />
              <TableExportMenu
                tableRef={assetTableRef}
                filename="cmdb-assets-devices"
                language={zh ? "zh" : "en"}
                disabled={loading || !!listError}
                exportData={async () => {
                  const allAssets = await fetchAllPaginatedItems<AssetRow>(endpoint, buildParams(1, 1000), 1000);
                  return buildCmdbExportData(allAssets, activeColumns.map((column) => ({
                    key: column.key,
                    header: zh ? column.zh : column.en,
                    value: (asset: AssetRow) => assetExportValue(asset, column.key),
                  })));
                }}
              />
              {canManageTags && (
                <button disabled={!selectedIds.length} onClick={() => setTagModalOpen(true)} className="inline-flex min-h-[40px] items-center gap-1.5 rounded-xl bg-cyan-600 px-3 py-2 text-xs font-semibold text-white shadow-sm hover:bg-cyan-700 disabled:cursor-not-allowed disabled:opacity-40 sm:min-h-0">
                  <Tag size={13} />{zh ? "编辑标签" : "Edit tags"}{selectedIds.length ? ` (${selectedIds.length})` : ""}
                </button>
              )}
            </ListToolbar>
            {advancedOpen && (
              <div className="border-b border-slate-100 bg-slate-50/70 px-3.5 py-3">
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4 xl:grid-cols-7">
                  <select value={advanced.search_field} onChange={(e) => { setAdvanced((c) => ({ ...c, search_field: e.target.value })); setPage(1); setSelectedIds([]); }} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 sm:min-h-0">
                    {FIELD_OPTIONS.map(([value, zhL, enL]) => <option key={value} value={value}>{zh ? zhL : enL}</option>)}
                  </select>
                  <div className="flex min-h-[40px] rounded-lg border border-slate-200 bg-white p-0.5 sm:min-h-0">
                    {(["fuzzy", "exact"] as const).map((mode) => (
                      <button key={mode} type="button" onClick={() => { setAdvanced((c) => ({ ...c, search_mode: mode })); setPage(1); setSelectedIds([]); }} className={`flex-1 rounded-md px-2 py-1 text-[11px] font-semibold ${advanced.search_mode === mode ? "bg-slate-800 text-white" : "text-slate-500"}`}>
                        {mode === "fuzzy" ? (zh ? "模糊" : "Fuzzy") : (zh ? "精确" : "Exact")}
                      </button>
                    ))}
                  </div>
                  <select value={advanced.asset_type} onChange={(e) => { setAdvanced((c) => ({ ...c, asset_type: e.target.value })); setPage(1); setSelectedIds([]); }} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 sm:min-h-0">
                    {TYPE_OPTIONS.map(([value, zhL, enL]) => <option key={value} value={value}>{zh ? zhL : enL}</option>)}
                  </select>
                  <select value={advanced.device_category} onChange={(e) => { setAdvanced((c) => ({ ...c, device_category: e.target.value })); setPage(1); setSelectedIds([]); }} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 sm:min-h-0">
                    {CATEGORY_OPTIONS.map(([value, zhL, enL]) => <option key={value} value={value}>{zh ? zhL : enL}</option>)}
                  </select>
                  <input value={advanced.vendor} onChange={(e) => { setAdvanced((c) => ({ ...c, vendor: e.target.value })); }} placeholder={zh ? "厂商" : "Vendor"} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-cyan-400 sm:min-h-0" />
                  <input value={advanced.platform} onChange={(e) => { setAdvanced((c) => ({ ...c, platform: e.target.value })); }} placeholder={zh ? "平台" : "Platform"} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-cyan-400 sm:min-h-0" />
                  <select value={advanced.lifecycle_status} onChange={(e) => { setAdvanced((c) => ({ ...c, lifecycle_status: e.target.value })); setPage(1); setSelectedIds([]); }} className="min-h-[40px] w-full min-w-0 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-600 sm:min-h-0">
                    <option value="all">{zh ? "全部生命周期" : "All lifecycle"}</option>
                    {Object.entries(LIFECYCLE_LABELS).map(([k, v]) => <option key={k} value={k}>{zh ? v[0] : v[1]}</option>)}
                  </select>
                </div>
                <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-0.5">
                    <button type="button" onClick={() => { setAdvanced((c) => ({ ...c, tag_match_all: true })); setPage(1); setSelectedIds([]); }} className={`rounded px-2 py-1 text-[10px] font-semibold ${advanced.tag_match_all ? "bg-cyan-50 text-cyan-700" : "text-slate-400"}`}>{zh ? "标签全部匹配" : "All tags"}</button>
                    <button type="button" onClick={() => { setAdvanced((c) => ({ ...c, tag_match_all: false })); setPage(1); setSelectedIds([]); }} className={`rounded px-2 py-1 text-[10px] font-semibold ${!advanced.tag_match_all ? "bg-cyan-50 text-cyan-700" : "text-slate-400"}`}>{zh ? "标签任一匹配" : "Any tag"}</button>
                  </div>
                  <button type="button" onClick={resetFilters} className="rounded-lg border border-slate-200 bg-white px-2.5 py-1 text-[11px] font-medium text-slate-600 hover:border-cyan-300 hover:text-cyan-700">{zh ? "重置条件" : "Reset"}</button>
                </div>
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2 border-b border-slate-100 px-3.5 py-2 text-[11px] text-slate-500">
              <Filter size={12} className="text-cyan-600" />
              <span className="rounded-full bg-cyan-50 px-2 py-0.5 text-cyan-700">{selectedLabel}</span>
              <span className="ml-auto">{total} {zh ? "条" : "items"}</span>
            </div>
            <div className="min-h-0 min-w-0 flex-1 overflow-auto">
              {isMobile ? (
                <div className="p-3">
                  {loading ? (
                    <div className="py-12 text-center text-xs text-slate-400"><RefreshCw size={18} className="mx-auto mb-2 animate-spin text-cyan-600" />{zh ? "加载中…" : "Loading…"}</div>
                  ) : listError ? (
                    <div role="alert" className="rounded-xl border border-rose-200 bg-rose-50 px-4 py-8 text-center text-xs text-rose-700">
                      <p className="break-words">{listError}</p>
                      <button type="button" className="mt-2 min-h-[36px] rounded-lg border border-rose-200 bg-white px-3 py-1 font-semibold underline" onClick={() => void loadAssets()}>{zh ? "重试" : "Retry"}</button>
                    </div>
                  ) : assets.length === 0 ? (
                    <div className="py-12 text-center text-xs text-slate-400">{zh ? "暂无匹配资产" : "No matching assets"}</div>
                  ) : (
                    <>
                      {canManageTags && (
                        <label className="mb-2.5 flex min-h-[40px] items-center gap-2 rounded-xl border border-slate-200 bg-slate-50/70 px-3 text-xs font-medium text-slate-600">
                          <input
                            type="checkbox"
                            checked={allPageSelected}
                            onChange={(e) => setSelectedIds(e.target.checked ? assets.map(rowKeyOf) : [])}
                            className="h-4 w-4 accent-cyan-600"
                          />
                          <span>{zh ? "全选本页资产" : "Select all on page"}</span>
                          {selectedIds.length > 0 && <span className="ml-auto text-cyan-700">{selectedIds.length} {zh ? "已选" : "selected"}</span>}
                        </label>
                      )}
                      <MobileCardList>
                        {assets.map((asset) => {
                          const rk = rowKeyOf(asset);
                          const checked = selectedIds.includes(rk);
                          const typeLabel = labelOf(CMDB_ASSET_TYPE_LABELS, asset.asset_type, zh);
                          const roleText = asset.device_role ? deviceRoleLabel(asset.device_role, zh ? "zh" : "en") : "";
                          const extraCols = activeColumns.filter((c) => !["hostname", "management_ip", "type_role", "site_name", "status", "tags"].includes(c.key));
                          return (
                            <MobileCard
                              key={rk}
                              className={checked ? "border-cyan-300 bg-cyan-50/30" : ""}
                              title={(
                                <label className="flex min-w-0 items-center gap-2">
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    aria-label={asset.hostname || rk}
                                    onChange={(e) => setSelectedIds((cur) => (e.target.checked ? [...cur, rk] : cur.filter((id) => id !== rk)))}
                                    className="h-4 w-4 shrink-0 accent-cyan-600"
                                  />
                                  <span className="min-w-0 break-words">{asset.hostname || "—"}</span>
                                </label>
                              )}
                              subtitle={<span className="font-mono">{asset.management_ip || "—"}</span>}
                              badge={renderCell(asset, "status")}
                              actions={canWrite && asset.device_id ? (
                                <button
                                  type="button"
                                  disabled={interfaceSyncing}
                                  onClick={() => void triggerDeviceInterfaceSync(asset)}
                                  className="inline-flex min-h-[38px] items-center gap-1.5 rounded-lg border border-cyan-200 bg-cyan-50 px-3 text-xs font-semibold text-cyan-700 disabled:opacity-50"
                                >
                                  <RefreshCw size={13} className={interfaceSyncing ? "animate-spin" : ""} />
                                  {zh ? "采集接口" : "Collect interfaces"}
                                </button>
                              ) : undefined}
                            >
                              {visibleColumns.type_role && (
                                <MobileCardField label={zh ? "类型 / 角色" : "Type / Role"} value={[typeLabel, roleText].filter(Boolean).join(" · ") || "—"} />
                              )}
                              {visibleColumns.site_name && (
                                <MobileCardField label={zh ? "站点" : "Site"} value={asset.site_name || "—"} />
                              )}
                              {extraCols.map((column) => (
                                <MobileCardField key={column.key} label={zh ? column.zh : column.en} value={renderCell(asset, column.key)} />
                              ))}
                              {visibleColumns.tags && filterBusinessTags(asset).length > 0 && (
                                <div className="pt-1">{renderCell(asset, "tags")}</div>
                              )}
                            </MobileCard>
                          );
                        })}
                      </MobileCardList>
                    </>
                  )}
                </div>
              ) : (
              <table ref={assetTableRef} className="nx-data-table w-full min-w-[760px] text-left text-xs">
                <thead className="sticky top-0 z-10 bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="w-10 px-3 py-3">
                      <input type="checkbox" checked={allPageSelected} onChange={(e) => setSelectedIds(e.target.checked ? assets.map(rowKeyOf) : [])} />
                    </th>
                    {activeColumns.map((column) => <th key={column.key} className="whitespace-nowrap px-3.5 py-3">{zh ? column.zh : column.en}</th>)}
                    <th className="sticky right-0 z-[2] w-16 whitespace-nowrap bg-slate-50 px-3.5 py-3 text-right shadow-[-1px_0_0_rgba(148,163,184,0.2)]">{zh ? "操作" : "Actions"}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {loading ? (
                    <tr><td colSpan={activeColumns.length + 2} className="py-12 text-center text-slate-400"><RefreshCw size={18} className="mx-auto mb-2 animate-spin text-cyan-600" />{zh ? "加载中…" : "Loading…"}</td></tr>
                  ) : listError ? (
                    <tr><td role="alert" colSpan={activeColumns.length + 2} className="py-12 text-center text-rose-700">
                      {listError}
                      <button type="button" className="ml-3 underline" onClick={() => void loadAssets()}>{zh ? "重试" : "Retry"}</button>
                    </td></tr>
                  ) : assets.length === 0 ? (
                    <tr><td colSpan={activeColumns.length + 2} className="py-12 text-center text-slate-400">{zh ? "暂无匹配资产" : "No matching assets"}</td></tr>
                  ) : assets.map((asset) => {
                    const rk = rowKeyOf(asset);
                    const checked = selectedIds.includes(rk);
                    return (
                      <tr key={rk} data-selected={checked || undefined} aria-selected={checked} className={`hover:bg-cyan-50/40 ${checked ? "bg-cyan-50/60" : ""}`}>
                        <td className="px-3 py-2.5">
                          <input type="checkbox" checked={checked} onChange={(e) => setSelectedIds((cur) => (e.target.checked ? [...cur, rk] : cur.filter((id) => id !== rk)))} />
                        </td>
                        {activeColumns.map((column) => <td key={column.key} className="px-3.5 py-2.5 align-middle">{renderCell(asset, column.key)}</td>)}
                        <td className="sticky right-0 z-[1] bg-white px-3.5 py-2.5 text-right shadow-[-1px_0_0_rgba(148,163,184,0.2)]">
                          {canWrite && asset.device_id ? (
                            <ActionIconButton
                              icon={RefreshCw}
                              label={zh ? "采集接口" : "Collect interfaces"}
                              variant="accent"
                              size="sm"
                              disabled={interfaceSyncing}
                              onClick={() => void triggerDeviceInterfaceSync(asset)}
                            />
                          ) : <span className="text-slate-300">—</span>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              )}
            </div>
            <Pagination
              currentPage={page}
              totalItems={total}
              onPageChange={(nextPage) => { setPage(nextPage); setSelectedIds([]); }}
              itemsPerPage={pageSize}
              onItemsPerPageChange={(size) => { setPageSize(size); setPage(1); setSelectedIds([]); }}
              language={language}
              alwaysVisible
              compactWhenSinglePage
            />
          </section>
        </div>
      </div>
      <BatchTagModal
        isOpen={tagModalOpen}
        onClose={() => { if (!batchTagSaving) setTagModalOpen(false); }}
        selectedCount={selectedIds.length}
        allTags={allTags}
        selectedTagIds={selectedTagIds}
        setSelectedTagIds={setSelectedTagIds}
        batchTag={() => { void batchTag(); }}
        language={language}
      />
    </div>
  );
};

export default CmdbAssetManagementTab;
