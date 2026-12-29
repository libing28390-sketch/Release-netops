import { useState, useRef, useCallback, useMemo, useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import type { ConfigSnapshot } from '../types';
import { computeDiff, buildDiffDerivedData, filterDiffChangeBlocks, normalizeConfigForDiff } from '../utils/configDiffEngine';
import { authHeaders } from '../api/http';

export interface UseConfigDiffOptions {
  language: string;
  configSnapshots: ConfigSnapshot[];
  loadSnapshotContent: (snap: ConfigSnapshot) => Promise<string>;
  showToast: (msg: string, type?: 'success' | 'error' | 'info') => void;
}

function snapshotFromContent(id: string, data: Partial<ConfigSnapshot> & { timestamp?: string }): ConfigSnapshot & { timestamp: string } {
  return {
    id,
    device_id: data.device_id || '',
    hostname: data.hostname || '',
    vendor: data.vendor || '',
    timestamp: data.timestamp || '',
    trigger: data.trigger || 'manual',
    content: data.content,
    author: data.author || '',
    created_at: data.created_at || data.timestamp || '',
  };
}

export function useConfigDiff({language, configSnapshots, loadSnapshotContent, showToast,}: UseConfigDiffOptions) {
  const navigate = useNavigate();
  const [configDiffLeft, setConfigDiffLeft] = useState<ConfigSnapshot | null>(null);
  const [configDiffRight, setConfigDiffRight] = useState<ConfigSnapshot | null>(null);
  const [diffPreSelectedDeviceId, setDiffPreSelectedDeviceId] = useState<string | null>(null);
  const [diffOnlyChanges, setDiffOnlyChanges] = useState(false);
  const [diffShowFullBoth, setDiffShowFullBoth] = useState(false);
  const [diffMode, setDiffMode] = useState<'normalized' | 'raw'>('normalized');
  const [diffFocusChangeIdx, setDiffFocusChangeIdx] = useState(0);
  const [diffBlockQuery, setDiffBlockQuery] = useState('');
  const diffLineRefs = useRef<Record<number, HTMLDivElement | null>>({});
  const pairAbortRef = useRef<AbortController | null>(null);
  const loadSeqRef = useRef(0);
  useEffect(() => () => {
    pairAbortRef.current?.abort();
    loadSeqRef.current += 1;
  }, []);
  // ── Snapshot compare key ──
  const getSnapshotCompareKey = useCallback((snap: ConfigSnapshot | null): string => {
    if (!snap) return '';
    const ip = (snap.ip_address || '').trim();
    if (ip) return `ip:${ip}`;
    return `device:${snap.device_id}`;
  }, []);
  const sameTargetSnapshots = useMemo(() => {
    const key = getSnapshotCompareKey(configDiffLeft);
    if (!key) return [];
    return configSnapshots.filter((snap) => snap.id !== configDiffLeft?.id && getSnapshotCompareKey(snap) === key);
  }, [configDiffLeft, configSnapshots, getSnapshotCompareKey]);
  // Snapshot content drives LCS; searching or jumping must not rebuild its matrix.
  const left = configDiffLeft ? configDiffLeft.content || '' : null;
  const right = configDiffRight ? configDiffRight.content || '' : null;
  const activeDiffLines = useMemo(() => {
    if (left === null || right === null) return [];
    return diffMode === 'normalized' ? computeDiff(normalizeConfigForDiff(left), normalizeConfigForDiff(right)) : computeDiff(left, right);
  }, [left, right, diffMode]);
  const derived = useMemo( () => buildDiffDerivedData(activeDiffLines, diffOnlyChanges, '', language), [activeDiffLines, diffOnlyChanges, language], );
  const filteredDiffChangeBlocks = useMemo( () => filterDiffChangeBlocks(derived.diffChangeBlocks, diffBlockQuery), [derived.diffChangeBlocks, diffBlockQuery], );
  // ── Navigation helpers ──
  const scrollLineIntoViewIfNotVirtualized = useCallback((targetLine: number) => {
    window.requestAnimationFrame(() => {
      const el = diffLineRefs.current[targetLine];
      if (!el || el.hasAttribute('data-index')) return;
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    });
  }, []);
  const focusDiffChangeAt = useCallback((changeIdx: number) => {
    if (derived.activeChangeLineIndexes.length === 0) return;
    const safeIdx = Math.max(0, Math.min(changeIdx, derived.activeChangeLineIndexes.length - 1));
    const targetLine = derived.activeChangeLineIndexes[safeIdx];
    setDiffFocusChangeIdx(safeIdx);
    scrollLineIntoViewIfNotVirtualized(targetLine);
  }, [derived.activeChangeLineIndexes, scrollLineIntoViewIfNotVirtualized]);
  const jumpToDiff = useCallback((direction: 'prev' | 'next') => {
    const total = derived.activeChangeLineIndexes.length;
    if (total === 0) return;
    setDiffFocusChangeIdx((prev) => {
      const next = direction === 'next' ? (prev + 1) % total : (prev - 1 + total) % total;
      const targetLine = derived.activeChangeLineIndexes[next];
      scrollLineIntoViewIfNotVirtualized(targetLine);
      return next;
    });
  }, [derived.activeChangeLineIndexes, scrollLineIntoViewIfNotVirtualized]);
  // ── Reset ──
  const handleResetDiffView = useCallback(() => {
    pairAbortRef.current?.abort();
    pairAbortRef.current = null;
    loadSeqRef.current += 1;
    setConfigDiffLeft(null);
    setConfigDiffRight(null);
    setDiffFocusChangeIdx(0);
    setDiffBlockQuery('');
    diffLineRefs.current = {};
  }, []);
  // ── Navigate to diff view for a specific device ──
  const handleNavigateToConfigDiff = useCallback((deviceId: string) => {
    setDiffPreSelectedDeviceId(deviceId);
    handleResetDiffView();
    navigate('/config/diff');
  }, [handleResetDiffView, navigate]);
  // ── Select snapshot pair by ID (used by config backup page) ──
  const handleSelectSnapshotPair = useCallback(async (leftId: string, rightId: string) => {
    pairAbortRef.current?.abort();
    const ctrl = new AbortController();
    pairAbortRef.current = ctrl;
    const seq = ++loadSeqRef.current;
    try {
      const [leftResp, rightResp] = await Promise.all([
        fetch(`/api/configs/snapshots/${leftId}/content`, { headers: authHeaders(), signal: ctrl.signal }),
        fetch(`/api/configs/snapshots/${rightId}/content`, { headers: authHeaders(), signal: ctrl.signal }),
      ]);
      if (ctrl.signal.aborted || seq !== loadSeqRef.current) return;
      if (!leftResp.ok || !rightResp.ok) {
        showToast(language === 'zh' ? '快照内容加载失败' : 'Failed to load snapshot content', 'error');
        return;
      }
      const leftData = await leftResp.json();
      const rightData = await rightResp.json();
      if (ctrl.signal.aborted || seq !== loadSeqRef.current) return;
      setConfigDiffLeft(snapshotFromContent(leftId, leftData));
      setConfigDiffRight(snapshotFromContent(rightId, rightData));
      setDiffFocusChangeIdx(0);
      setDiffBlockQuery('');
      diffLineRefs.current = {};
    } catch {
      if (ctrl.signal.aborted || seq !== loadSeqRef.current) return;
      showToast(language === 'zh' ? '对比加载失败' : 'Failed to load comparison', 'error');
    }
  }, [language, showToast]);
  // ── Select individual snapshot for left or right side ──
  const handleSelectDiffSnapshot = useCallback(async (side: 'left' | 'right', snapshotId: string) => {
    pairAbortRef.current?.abort();
    pairAbortRef.current = null;
    const seq = ++loadSeqRef.current;
    const snapshotList = side === 'right' && configDiffLeft ? sameTargetSnapshots : configSnapshots;
    const snapshot = snapshotList.find((item) => item.id === snapshotId) || null;
    let selected: ConfigSnapshot | null = null;
    if (snapshot) {
      try {
        const content = await loadSnapshotContent(snapshot);
        if (seq !== loadSeqRef.current) return;
        selected = { ...snapshot, content };
      } catch {
        if (seq !== loadSeqRef.current) return;
        showToast(language === 'zh' ? '快照内容加载失败' : 'Failed to load snapshot content', 'error');
        return;
      }
    }
    if (seq !== loadSeqRef.current) return;
    if (side === 'left') {
      setConfigDiffLeft(selected);
      setDiffBlockQuery('');
      if (!selected || (configDiffRight && (
        configDiffRight.id === selected.id || getSnapshotCompareKey(configDiffRight) !== getSnapshotCompareKey(selected)
      ))) {
        setConfigDiffRight(null);
      }
    } else {
      const mismatch = selected && configDiffLeft && getSnapshotCompareKey(selected) !== getSnapshotCompareKey(configDiffLeft);
      setConfigDiffRight(mismatch ? null : selected);
    }
    setDiffFocusChangeIdx(0);
    diffLineRefs.current = {};
  }, [configDiffLeft, configDiffRight, configSnapshots, sameTargetSnapshots, getSnapshotCompareKey, loadSnapshotContent, language, showToast]);
  // ── Open diff page for a specific snapshot ──
  const handleOpenConfigDiff = useCallback((snapshot: ConfigSnapshot) => {
    setDiffPreSelectedDeviceId(snapshot.device_id || null);
    handleResetDiffView();
    navigate('/config/diff');
  }, [handleResetDiffView, navigate]);
  return {
    // State
    configDiffLeft,
    configDiffRight,
    diffPreSelectedDeviceId,
    diffOnlyChanges,
    diffShowFullBoth,
    diffMode,
    diffFocusChangeIdx,
    diffBlockQuery,
    diffLineRefs,
    // Setters (only expose those used as props)
    setConfigDiffLeft,
    setConfigDiffRight,
    setDiffOnlyChanges,
    setDiffShowFullBoth,
    setDiffMode,
    setDiffFocusChangeIdx,
    setDiffBlockQuery,
    // Derived data
    activeDiffLines,
    ...derived,
    filteredDiffChangeBlocks,
    sameTargetSnapshots,
    // Actions
    handleResetDiffView,
    handleNavigateToConfigDiff,
    handleSelectSnapshotPair,
    handleSelectDiffSnapshot,
    handleOpenConfigDiff,
    focusDiffChangeAt,
    jumpToDiff,
  };
}

