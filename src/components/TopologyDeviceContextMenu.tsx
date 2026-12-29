import React, { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  Archive,
  Bell,
  FileCode2,
  GitFork,
  Info,
  Network,
  Search,
  Server,
  ShieldAlert,
  Terminal,
} from 'lucide-react';
import type { Device } from '../types';
import { pickLang } from '../i18n.tsx';
import {
  resolveTopologyQuickOpsActions,
  type TopologyQuickOpId,
  type TopologyQuickOpResolvedAction,
} from '../domain/topologyQuickOps';

export interface TopologyDeviceContextMenuPosition {
  x: number;
  y: number;
}

export interface TopologyDeviceContextMenuProps {
  device: Device | null;
  position: TopologyDeviceContextMenuPosition | null;
  userRole?: string | null;
  hasModule: (moduleKey: string) => boolean;
  allowedDeviceIds?: ReadonlySet<string> | readonly string[] | null;
  language?: string;
  onSelectAction: (action: TopologyQuickOpResolvedAction, device: Device) => void;
  onClose: () => void;
  viewportPadding?: number;
}

const DEFAULT_MENU_WIDTH = 256;
const DEFAULT_MENU_HEIGHT = 280;

const ACTION_ICON: Record<TopologyQuickOpId, React.ComponentType<{ size?: number; className?: string; 'aria-hidden'?: boolean }>> = {
  asset_details: Server,
  interfaces: Network,
  neighbors: GitFork,
  monitoring: Activity,
  alerts: Bell,
  ssh_terminal: Terminal,
  configuration: FileCode2,
  config_backup: Archive,
  diagnostics: Search,
};

function clampMenuPosition(
  pos: TopologyDeviceContextMenuPosition,
  menuWidth: number,
  menuHeight: number,
  padding: number,
): TopologyDeviceContextMenuPosition {
  if (typeof window === 'undefined') {
    return { x: Math.max(padding, pos.x), y: Math.max(padding, pos.y) };
  }
  const vw = window.innerWidth || DEFAULT_MENU_WIDTH + padding * 2;
  const vh = window.innerHeight || DEFAULT_MENU_HEIGHT + padding * 2;
  const maxX = Math.max(padding, vw - menuWidth - padding);
  const maxY = Math.max(padding, vh - menuHeight - padding);
  return {
    x: Math.max(padding, Math.min(pos.x, maxX)),
    y: Math.max(padding, Math.min(pos.y, maxY)),
  };
}

const TopologyDeviceContextMenu: React.FC<TopologyDeviceContextMenuProps> = ({
  device,
  position,
  userRole,
  hasModule,
  allowedDeviceIds,
  language = 'zh',
  onSelectAction,
  onClose,
  viewportPadding = 8,
}) => {
  const L = <T,>(zhVal: T, enVal: T) => pickLang(language, zhVal, enVal);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const itemRefs = useRef<Array<HTMLButtonElement | null>>([]);
  const [focusedIndex, setFocusedIndex] = useState<number>(0);

  const resolved = useMemo(
    () =>
      resolveTopologyQuickOpsActions({
        device,
        userRole,
        hasModule,
        allowedDeviceIds,
      }),
    [allowedDeviceIds, device, hasModule, userRole],
  );

  const readonlyActions = useMemo(
    () => resolved.actions.filter((a) => a.sideEffect === 'readonly'),
    [resolved.actions],
  );
  const controlledActions = useMemo(
    () => resolved.actions.filter((a) => a.sideEffect === 'controlled_entry'),
    [resolved.actions],
  );
  const orderedActions = useMemo(
    () => [...readonlyActions, ...controlledActions],
    [controlledActions, readonlyActions],
  );

  const [clampedPos, setClampedPos] = useState<TopologyDeviceContextMenuPosition>(() =>
    position
      ? clampMenuPosition(position, DEFAULT_MENU_WIDTH, DEFAULT_MENU_HEIGHT, viewportPadding)
      : { x: viewportPadding, y: viewportPadding },
  );

  const isOpen = Boolean(device && position);

  useLayoutEffect(() => {
    if (!position) return;
    const rect = menuRef.current?.getBoundingClientRect();
    const width = rect && rect.width > 0 ? rect.width : DEFAULT_MENU_WIDTH;
    const height = rect && rect.height > 0 ? rect.height : DEFAULT_MENU_HEIGHT;
    setClampedPos(clampMenuPosition(position, width, height, viewportPadding));
  }, [position, orderedActions.length, resolved.isUnmanaged, viewportPadding]);

  useEffect(() => {
    if (!isOpen) return;
    setFocusedIndex(0);
    itemRefs.current = itemRefs.current.slice(0, orderedActions.length);
    if (orderedActions.length > 0) {
      itemRefs.current[0]?.focus();
    } else {
      menuRef.current?.focus();
    }
  }, [isOpen, device?.id, position?.x, position?.y, orderedActions.length]);

  useEffect(() => {
    if (!isOpen) return;
    const handleOutsidePointer = (event: MouseEvent) => {
      const target = event.target as Node | null;
      if (menuRef.current && target && !menuRef.current.contains(target)) {
        onClose();
      }
    };
    const handleWindowKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        onClose();
      }
    };
    const handleResize = () => onClose();

    document.addEventListener('mousedown', handleOutsidePointer, true);
    window.addEventListener('keydown', handleWindowKeyDown, true);
    window.addEventListener('resize', handleResize, { passive: true });
    return () => {
      document.removeEventListener('mousedown', handleOutsidePointer, true);
      window.removeEventListener('keydown', handleWindowKeyDown, true);
      window.removeEventListener('resize', handleResize);
    };
  }, [isOpen, onClose]);

  if (!device || !position) return null;

  const focusItem = (nextIndex: number) => {
    if (!orderedActions.length) return;
    const wrapped = ((nextIndex % orderedActions.length) + orderedActions.length) % orderedActions.length;
    setFocusedIndex(wrapped);
    itemRefs.current[wrapped]?.focus();
  };

  const handleTriggerAction = (action: TopologyQuickOpResolvedAction) => {
    // Defense-in-depth: only allow actions present in the authorized resolved set.
    if (!orderedActions.some((item) => item.id === action.id)) return;
    onSelectAction(action, device);
    onClose();
  };

  const handleMenuKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    switch (event.key) {
      case 'ArrowDown':
        event.preventDefault();
        focusItem(focusedIndex + 1);
        break;
      case 'ArrowUp':
        event.preventDefault();
        focusItem(focusedIndex - 1);
        break;
      case 'Home':
        event.preventDefault();
        focusItem(0);
        break;
      case 'End':
        event.preventDefault();
        focusItem(orderedActions.length - 1);
        break;
      case 'Enter':
      case ' ': {
        event.preventDefault();
        const activeAction = orderedActions[focusedIndex];
        if (activeAction) {
          handleTriggerAction(activeAction);
        }
        break;
      }
      case 'Escape':
        event.preventDefault();
        event.stopPropagation();
        onClose();
        break;
      case 'Tab':
        onClose();
        break;
      default:
        break;
    }
  };

  const displayTitle = device.hostname || device.ip_address || device.id;
  const displaySub =
    device.ip_address && device.ip_address !== displayTitle
      ? device.ip_address
      : '';

  const renderItem = (action: TopologyQuickOpResolvedAction, index: number) => {
    const Icon = ACTION_ICON[action.id];
    const label = language === 'zh' ? action.labelZh : action.labelEn;
    const isControlled = action.sideEffect === 'controlled_entry';
    return (
      <button
        key={action.id}
        ref={(el) => {
          itemRefs.current[index] = el;
        }}
        type="button"
        role="menuitem"
        tabIndex={focusedIndex === index ? 0 : -1}
        data-quick-op-id={action.id}
        data-side-effect={action.sideEffect}
        onFocus={() => setFocusedIndex(index)}
        onMouseEnter={() => setFocusedIndex(index)}
        onClick={() => handleTriggerAction(action)}
        className="flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-xs font-medium text-slate-700 transition-colors hover:bg-sky-50 hover:text-sky-700 focus-visible:bg-sky-50 focus-visible:text-sky-700 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-sky-500/60 dark:text-zinc-200 dark:hover:bg-sky-950/50 dark:hover:text-sky-300 dark:focus-visible:bg-sky-950/50 dark:focus-visible:text-sky-300 cursor-pointer"
      >
        <Icon size={14} className="shrink-0 text-slate-400 dark:text-zinc-400" aria-hidden={true} />
        <span className="min-w-0 flex-1 truncate">{label}</span>
        {isControlled && (
          <span className="shrink-0 rounded bg-slate-100 px-1.5 py-0.5 text-[10px] font-semibold text-slate-500 dark:bg-zinc-800 dark:text-zinc-400">
            {L('受控入口', 'Entry')}
          </span>
        )}
      </button>
    );
  };

  return (
    <div
      ref={menuRef}
      role="menu"
      tabIndex={-1}
      aria-label={L(`${displayTitle} 设备快捷运维菜单`, `Quick operations for ${displayTitle}`)}
      data-testid="topology-device-context-menu"
      data-device-id={device.id}
      data-unmanaged={resolved.isUnmanaged ? 'true' : 'false'}
      onKeyDown={handleMenuKeyDown}
      onContextMenu={(e) => e.preventDefault()}
      style={{ left: clampedPos.x, top: clampedPos.y }}
      className="fixed z-50 w-64 max-w-[calc(100vw-16px)] rounded-xl border border-slate-200 bg-white/98 p-1.5 shadow-xl backdrop-blur-sm focus:outline-none dark:border-zinc-700 dark:bg-zinc-900/98 dark:shadow-black/50"
    >
      <div className="mb-1 border-b border-slate-100 px-2.5 py-1.5 dark:border-zinc-800">
        <div className="truncate text-xs font-bold text-slate-900 dark:text-zinc-100" title={displayTitle}>
          {displayTitle}
        </div>
        {displaySub && (
          <div className="truncate font-mono text-[10px] text-slate-500 dark:text-zinc-400">
            {displaySub}
          </div>
        )}
      </div>

      {resolved.isUnmanaged && (
        <div
          role="note"
          data-testid="topology-context-menu-unmanaged-notice"
          className="mx-1 mb-1.5 flex items-start gap-1.5 rounded-lg border border-amber-200/80 bg-amber-50/90 px-2 py-1.5 text-[11px] leading-4 text-amber-900 dark:border-amber-900/60 dark:bg-amber-950/35 dark:text-amber-200"
        >
          <Info size={13} className="mt-0.5 shrink-0 text-amber-600 dark:text-amber-400" aria-hidden={true} />
          <span>
            {L(
              '未纳管邻居（仅只读查看，不提供纳管设备操作）',
              'Unmanaged neighbor (read-only; managed device actions unavailable)',
            )}
          </span>
        </div>
      )}

      {orderedActions.length === 0 ? (
        <div
          role="status"
          data-testid="topology-context-menu-empty"
          className="mx-1 my-1 flex items-start gap-2 rounded-lg bg-slate-50 px-2.5 py-2 text-[11px] leading-4 text-slate-500 dark:bg-zinc-800/70 dark:text-zinc-400"
        >
          <ShieldAlert size={14} className="mt-0.5 shrink-0 text-slate-400 dark:text-zinc-500" aria-hidden={true} />
          <span>
            {resolved.outOfScope
              ? L('当前设备不在授权访问范围内', 'This device is outside your authorized scope')
              : L('当前账号暂无可用的快捷操作', 'No quick operations available for your role or license')}
          </span>
        </div>
      ) : (
        <div className="space-y-0.5">
          {readonlyActions.map((action, idx) => renderItem(action, idx))}
          {readonlyActions.length > 0 && controlledActions.length > 0 && (
            <div role="separator" className="my-1 border-t border-slate-100 dark:border-zinc-800" />
          )}
          {controlledActions.map((action, idx) =>
            renderItem(action, readonlyActions.length + idx),
          )}
        </div>
      )}
    </div>
  );
};

export default TopologyDeviceContextMenu;
