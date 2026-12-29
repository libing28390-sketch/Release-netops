import React, { useEffect, useState } from 'react';

export function StartupScreen({ language }: { language: string }) {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const timer = window.setTimeout(() => setSlow(true), 1200);
    return () => window.clearTimeout(timer);
  }, []);
  const label = language === 'zh' ? '正在加载…' : 'Loading…';
  return (
    <div role="status" aria-label={label} className="flex min-h-screen flex-col items-center justify-center gap-3 bg-[var(--app-bg)] text-sm text-[var(--muted-text)]">
      <span className="text-lg font-semibold tracking-tight text-[var(--heading-text)]">Nexora</span>
      <div aria-hidden="true" className="h-7 w-7 rounded-full border-2 border-cyan-500 border-t-transparent motion-safe:animate-spin" />
      {slow && <span>{label}</span>}
    </div>
  );
}
