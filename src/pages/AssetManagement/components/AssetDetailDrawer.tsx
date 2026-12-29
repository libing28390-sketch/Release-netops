import React, { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { X } from 'lucide-react';
import { Asset } from '../types';
import { apiRequest } from '../../../api/http';
import { AssetReadonlyDetailInner } from '../../../components/AssetReadonlyDetail';
import { useEscapeClose } from '../../../hooks/useEscapeClose';

interface AssetDetailDrawerProps {
  isOpen: boolean;
  onClose: () => void;
  drawerAsset: Asset | null;
  language: string;
  refreshKey?: number;
}

export const AssetDetailDrawer: React.FC<AssetDetailDrawerProps> = ({
  isOpen,
  onClose,
  drawerAsset,
  language,
  refreshKey,
}) => {
  const drawerRef = useRef<HTMLDivElement>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;
  const assetId = drawerAsset?.id;
  const [detailState, setDetailState] = useState<{ id: string; asset: Asset } | null>(null);
  useEscapeClose(isOpen && Boolean(drawerAsset), onClose);
  const zh = language === 'zh';
  useEffect(() => {
    if (!isOpen || !assetId) {
      setDetailState(null);
      return;
    }
    setDetailState((prev) => (prev?.id === assetId ? prev : null));
    const controller = new AbortController();
    apiRequest<Asset>(`/api/assets/${encodeURIComponent(assetId)}`, { signal: controller.signal })
      .then((fetched) => {
        if (controller.signal.aborted || !fetched || typeof fetched !== 'object') return;
        setDetailState({ id: assetId, asset: fetched });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || (err instanceof Error && err.name === 'AbortError')) return;
        // Gracefully keep rendering drawerAsset on transient detail fetch errors.
      });
    return () => {
      controller.abort();
    };
  }, [isOpen, assetId, refreshKey]);
  useEffect(() => {
    if (!isOpen || !drawerAsset) return;
    const handleOutsidePointerDown = (event: PointerEvent) => {
      const drawer = drawerRef.current;
      if (!drawer || !(event.target instanceof Node) || drawer.contains(event.target)) return;
      onCloseRef.current();
    };
    document.addEventListener('pointerdown', handleOutsidePointerDown);
    return () => document.removeEventListener('pointerdown', handleOutsidePointerDown);
  }, [isOpen, drawerAsset]);
  const detailAsset = assetId && detailState?.id === assetId ? detailState.asset : null;
  const effectiveAsset = drawerAsset ? (detailAsset ? { ...drawerAsset, ...detailAsset } : drawerAsset) : null;
  return (
    <AnimatePresence>
      {isOpen && effectiveAsset && (
        <motion.div
          ref={drawerRef}
          role="complementary"
          aria-label={zh ? '资产详情' : 'Asset details'}
          className="fixed inset-y-0 right-0 z-40 h-[100dvh] w-[min(24rem,100vw)] overflow-y-auto border-l border-black/5 bg-white shadow-2xl pt-safe pb-safe"
          initial={{ x: 384 }}
          animate={{ x: 0 }}
          exit={{ x: 384 }}
          transition={{ type: 'tween', duration: 0.2 }}
        >
          <div className="p-5">
            <div className="flex items-center justify-between mb-4">
              <h3 className="text-sm font-bold text-black/80">{effectiveAsset.hostname || effectiveAsset.asset_tag || '—'}</h3>
              <button type="button" onClick={onClose} aria-label={zh ? '关闭资产详情' : 'Close asset details'} className="min-h-10 min-w-10 rounded-lg p-1 text-black/50 hover:bg-slate-100 hover:text-slate-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-blue-500">
                <X size={16} />
              </button>
            </div>
            <AssetReadonlyDetailInner asset={effectiveAsset} zh={zh} />
          </div>
        </motion.div>
      )}
    </AnimatePresence>
  );
};

