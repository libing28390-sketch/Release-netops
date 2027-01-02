import React, { StrictMode } from 'react';
import {createRoot} from 'react-dom/client';
import { BrowserRouter } from 'react-router-dom';
import AppEntry from './AppEntry';
import { readBusinessSession } from './domain/businessProfile';
import './index.css';
import { I18nProvider } from './i18n.tsx';
import { lazyWithRetry, clearChunkReloadGuard, installChunkPreloadRecovery, isChunkLoadError } from './utils/lazyWithRetry';

installChunkPreloadRecovery();

// 防御性拦截 Node 原生 removeChild 与 insertBefore，防止浏览器/Webview 自动翻译或扩展篡改 DOM 导致 React 运行时崩溃
if (typeof window !== 'undefined') {
  const originalRemoveChild = Node.prototype.removeChild;
  Node.prototype.removeChild = function <T extends Node>(child: T): T {
    if (child.parentNode !== this) {
      if (console && console.warn) {
        console.warn('Prevented invalid removeChild: node parent mismatch', child, this);
      }
      return child;
    }
    return originalRemoveChild.call(this, child) as T;
  };
  const originalInsertBefore = Node.prototype.insertBefore;
  Node.prototype.insertBefore = function <T extends Node>(newNode: T, referenceNode: Node | null): T {
    if (referenceNode && referenceNode.parentNode !== this) {
      if (console && console.warn) {
        console.warn('Prevented invalid insertBefore: reference node parent mismatch', referenceNode, this);
      }
      return newNode;
    }
    return originalInsertBefore.call(this, newNode, referenceNode) as T;
  };
}

interface RootErrorBoundaryState { hasError: boolean; errorMessage: string; isChunkError: boolean;}

class RootErrorBoundary extends React.Component<{ children: React.ReactNode }, RootErrorBoundaryState> {
  declare props: Readonly<{ children: React.ReactNode }>;
  state: RootErrorBoundaryState = { hasError: false, errorMessage: '', isChunkError: false };
  static getDerivedStateFromError(error: Error): RootErrorBoundaryState {
    return {
      hasError: true,
      errorMessage: error?.message || 'Unknown runtime error',
      isChunkError: isChunkLoadError(error),
    };
  }
  componentDidCatch(error: Error, errorInfo: React.ErrorInfo): void {
    console.error('Root runtime crash:', error, errorInfo);
  }
  render() {
    if (!this.state.hasError) return this.props.children;
    const isZh = navigator.language?.toLowerCase().includes('zh');
    const title = this.state.isChunkError
      ? (isZh ? '页面资源加载失败' : 'Failed to load page module')
      : (isZh ? '应用崩溃已拦截（避免白屏）' : 'Application crash intercepted (white screen prevented)');
    const description = this.state.isChunkError
      ? (isZh
        ? '检测到前端资源分包拉取失败（可能因版本刚更新或浏览器与服务器连接短暂中断）。请点击重新加载获取最新资源。'
        : 'A frontend page chunk failed to load (the app may have been updated or the connection was briefly interrupted). Click Reload to fetch the latest assets.')
      : (isZh
        ? '页面发生运行时错误，请点击重新加载。若问题持续，请把下方错误文本发给我继续修复。'
        : 'A runtime error occurred. Click Reload. If it persists, share the error text below for further fixing.');
    return (
      <div style={{ minHeight: '100vh', background: '#061324', color: '#fff', display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
        <div style={{ maxWidth: 760, width: '100%', border: '1px solid rgba(255,255,255,0.18)', borderRadius: 16, padding: 20, background: 'rgba(255,255,255,0.06)' }}>
          <h2 style={{ margin: 0, fontSize: 22 }}>{title}</h2>
          <p style={{ marginTop: 10, opacity: 0.86, lineHeight: 1.6 }}>
            {description}
          </p>
          <pre style={{ marginTop: 14, padding: 12, borderRadius: 10, background: 'rgba(0,0,0,0.35)', border: '1px solid rgba(255,255,255,0.12)', color: '#fecaca', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
            {this.state.errorMessage}
          </pre>
          <button
            onClick={() => { clearChunkReloadGuard(); window.location.reload(); }}
            style={{ marginTop: 14, padding: '9px 14px', borderRadius: 8, border: 'none', background: '#00bceb', color: '#fff', fontWeight: 700, cursor: 'pointer' }}
          >
            {isZh ? '重新加载' : 'Reload'}
          </button>
        </div>
      </div>
    );
  }
}

const savedThemeMode = localStorage.getItem('netops_theme_mode') as 'light' | 'dark' | null;
const initialResolvedTheme = savedThemeMode || (window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
document.documentElement.setAttribute('data-theme', initialResolvedTheme);

// Sales / business accounts get a dedicated portal instead of the operations console.
const businessSession = readBusinessSession();
// Load the route chunk alongside session restoration. Fetch data only after authorization.
if (!businessSession && window.location.pathname === '/monitor/telemetry' && localStorage.getItem('netops_token')) {
  void import('./components/MonitoringCenter').catch(() => {
    // The route's lazy loader handles chunk recovery when mounted.
  });
}
const BusinessPortal = lazyWithRetry(() => import('./pages/business/BusinessPortal'));

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <RootErrorBoundary>
      <I18nProvider> <BrowserRouter> {businessSession ? <React.Suspense fallback={null}><BusinessPortal session={businessSession} /></React.Suspense> : <AppEntry />} </BrowserRouter> </I18nProvider>
    </RootErrorBoundary>
  </StrictMode>,
);

