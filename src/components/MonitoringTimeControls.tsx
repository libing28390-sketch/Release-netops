import type { ReactNode } from 'react';
import { RefreshCw } from 'lucide-react';

export const NETWORK_RANGES = [ { h: 1, label: '1h' }, { h: 6, label: '6h' }, { h: 24, label: '24h' }, { h: 168, label: '7d' }, ] as const;
export const SERVER_RANGES = [...NETWORK_RANGES, { h: 720, label: '30d' }] as const;

const pad = (n: number) => String(n).padStart(2, '0');

export function formatSampleTime(ts: string | undefined, rangeHours: number) {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  if (rangeHours <= 24) return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
  if (rangeHours <= 168) return `${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:00`;
  return `${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

export function fmtFullTime(ts?: string, precision: 'second' | 'minute' = 'second') {
  if (!ts) return '';
  const d = new Date(ts);
  if (Number.isNaN(d.getTime())) return String(ts);
  const stamp = `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
  return precision === 'minute' ? stamp : `${stamp}:${pad(d.getSeconds())}`;
}

interface MonitoringTimeControlsProps {
  ranges: readonly { h: number; label: string }[];
  rangeHours: number;
  setRangeHours: (hours: number) => void;
  autoRefresh: boolean;
  setAutoRefresh: (enabled: boolean) => void;
  refreshing: boolean;
  onRefresh: () => void;
  zh: boolean;
  children?: ReactNode;
}

export function MonitoringTimeControls({ranges, rangeHours, setRangeHours, autoRefresh, setAutoRefresh, refreshing, onRefresh, zh, children,}: MonitoringTimeControlsProps) {
  return (
    <>
      <div className="flex items-center p-0.5 rounded-xl bg-gray-100 dark:bg-zinc-800">
        {ranges.map((opt) => (
          <button
            key={opt.h}
            type="button"
            onClick={() => setRangeHours(opt.h)}
            className={`px-3 py-1 text-xs font-semibold rounded-lg transition-all cursor-pointer ${rangeHours === opt.h ? 'bg-white dark:bg-zinc-700 text-gray-900 dark:text-white shadow-2xs' : 'text-gray-500 dark:text-zinc-400 hover:text-gray-900'}`}
          >
            {opt.label}
          </button>
        ))}
      </div>
      <button
        type="button"
        onClick={() => setAutoRefresh(!autoRefresh)}
        className={`flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border transition-all cursor-pointer ${autoRefresh ? 'border-emerald-200/80 bg-emerald-50 text-emerald-700 dark:bg-emerald-950/40 dark:text-emerald-300 dark:border-emerald-800' : 'border-gray-200/70 bg-white text-gray-500 dark:bg-zinc-800 dark:border-zinc-700 dark:text-zinc-400'}`}
      >
        <span className={`h-1.5 w-1.5 rounded-full ${autoRefresh ? 'bg-emerald-500 animate-pulse' : 'bg-gray-300'}`} />
        {autoRefresh ? '30s' : 'OFF'}
      </button>
      {children}
      <button
        type="button"
        disabled={refreshing}
        onClick={onRefresh}
        className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-semibold border border-gray-200/70 dark:border-zinc-700 bg-white dark:bg-zinc-800 text-gray-700 dark:text-zinc-200 hover:bg-gray-50 transition-all cursor-pointer"
      >
        <RefreshCw size={12} className={refreshing ? 'animate-spin text-blue-600' : ''} />
        <span>{zh ? '刷新' : 'Refresh'}</span>
      </button>
    </>
  );
}

