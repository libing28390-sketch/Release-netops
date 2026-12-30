import React, { useCallback, useState } from 'react';
import { useLocation } from 'react-router-dom';
import CommandPalette from './CommandPalette';
import GlobalNavRail from './GlobalNavRail';
import ModuleSubNav from './ModuleSubNav';
import TopHeader from './TopHeader';
import VersionBanner from './VersionBanner';
import LicenseBanner from './LicenseBanner';
import LicenseModuleGuard from './LicenseModuleGuard';
import VersionUpdateNotifier from './VersionUpdateNotifier';
import ToastNotification, { type ToastState } from './ToastNotification';
import type { NotificationItem, ThemeMode, User as UserType } from '../types';
import { useSystem } from '../hooks/useSystem';
import { useIsMobile } from '../hooks/useIsMobile';

interface CommandItem { path: string; label: string; group: string;}

interface AppLayoutProps {
  language: 'zh' | 'en';
  resolvedTheme: 'light' | 'dark';
  themeMode: ThemeMode;
  sidebarCollapsed: boolean;
  activeTab: string;
  pageTitle: string;
  currentUser: UserType;
  currentUserRole: string;
  currentAvatar: string;
  currentUserLastLogin?: string;
  unreadNotificationCount: number;
  unreadNotifications: NotificationItem[];
  showNotifications: boolean;
  showUserMenu: boolean;
  userMenuRef: React.RefObject<HTMLDivElement | null>;
  renderAvatarContent: (avatarValue: string, fallbackIconSize: number) => React.ReactNode;
  onToggleSidebar: () => void;
  onToggleNotifications: () => void;
  onToggleUserMenu: () => void;
  onOpenProfile: () => void;
  onOpenDashboard: () => void;
  onOpenMonitoring: () => void;
  onOpenHealth: () => void;
  onOpenHistory: () => void;
  onThemeModeChange: (mode: ThemeMode) => void;
  onLanguageChange: (language: 'zh' | 'en') => void;
  onSwitchUser: (username: string) => void;
  availableUsers?: any[];
  onLogout: () => void;
  onMarkAllNotificationsRead: () => void;
  onMarkNotificationRead: (id: string) => void;
  onNotificationClick: (item: NotificationItem) => void;
  onNavigate: (path: string) => void;
  cmdPaletteOpen: boolean;
  cmdPaletteQuery: string;
  cmdPaletteFiltered: CommandItem[];
  pinnedPaths: string[];
  setCmdPaletteOpen: (open: boolean) => void;
  setCmdPaletteQuery: (query: string) => void;
  togglePin: (path: string) => void;
  toast: ToastState | null;
  onCloseToast: () => void;
  children?: React.ReactNode;
}

const AppLayout: React.FC<AppLayoutProps> = ({
  language,
  resolvedTheme,
  themeMode,
  sidebarCollapsed,
  activeTab,
  pageTitle,
  currentUser,
  currentUserRole,
  currentAvatar,
  currentUserLastLogin,
  unreadNotificationCount,
  unreadNotifications,
  showNotifications,
  showUserMenu,
  userMenuRef,
  renderAvatarContent,
  onToggleSidebar,
  onToggleNotifications,
  onToggleUserMenu,
  onOpenProfile,
  onOpenDashboard,
  onOpenMonitoring,
  onOpenHealth,
  onOpenHistory,
  onThemeModeChange,
  onLanguageChange,
  onSwitchUser,
  availableUsers,
  onLogout,
  onMarkAllNotificationsRead,
  onMarkNotificationRead,
  onNotificationClick,
  onNavigate,
  cmdPaletteOpen,
  cmdPaletteQuery,
  cmdPaletteFiltered,
  pinnedPaths,
  setCmdPaletteOpen,
  setCmdPaletteQuery,
  togglePin,
  toast,
  onCloseToast,
  children,
}) => {
  const location = useLocation();
  const { systemInfo } = useSystem();
  const isMobile = useIsMobile();
  React.useEffect(() => {
    const baseTitle = systemInfo?.system_name || 'Nexora';
    document.title = pageTitle ? `${pageTitle} | ${baseTitle}` : baseTitle;
  }, [systemInfo?.system_name, pageTitle]);
  const handleCloseCmdPalette = useCallback(() => setCmdPaletteOpen(false), [setCmdPaletteOpen]);
  const handleCmdNavigate = useCallback((path: string) => { onNavigate(path); setCmdPaletteOpen(false); }, [onNavigate, setCmdPaletteOpen]);
  const handleCloseSidebar = useCallback(() => {
    if (!sidebarCollapsed) onToggleSidebar();
  }, [sidebarCollapsed, onToggleSidebar]);
  const [railCompactPref, setRailCompactPref] = useState<'auto' | 'compact' | 'expanded'>(() => {
    try {
      const saved = localStorage.getItem('nexora_global_rail');
      return saved === 'compact' || saved === 'expanded' ? saved : 'auto';
    } catch {
      return 'auto';
    }
  });
  const isDashboard = activeTab === 'dashboard';
  const railCompact = railCompactPref === 'compact';
  const handleToggleRail = useCallback(() => {
    const nextCompact = !railCompact;
    const nextPref = nextCompact ? 'compact' : 'expanded';
    setRailCompactPref(nextPref);
    try { localStorage.setItem('nexora_global_rail', nextPref); } catch { /* noop */ }
  }, [railCompact]);
  const handleExpandRail = useCallback(() => {
    setRailCompactPref('expanded');
    try { localStorage.setItem('nexora_global_rail', 'expanded'); } catch { /* noop */ }
  }, []);
  const handleOpenSearch = useCallback(() => setCmdPaletteOpen(true), [setCmdPaletteOpen]);
  return (
    <div className="app-shell flex h-screen h-[100dvh] overflow-hidden">
      <GlobalNavRail
        language={language}
        userRole={currentUserRole}
        currentUser={currentUser}
        compact={railCompact}
        onNavigate={onNavigate}
        onOpenDashboard={onOpenDashboard}
        onExpandRail={handleExpandRail}
      />
      <div className="flex-1 flex flex-col overflow-hidden min-w-0">
        <VersionBanner />
        <LicenseBanner language={language} />
        <TopHeader
          language={language}
          resolvedTheme={resolvedTheme}
          themeMode={themeMode}
          sidebarCollapsed={sidebarCollapsed}
          railCompact={railCompact}
          isHomePage={isDashboard}
          pageTitle={pageTitle}
          currentUser={currentUser}
          currentAvatar={currentAvatar}
          currentUserLastLogin={currentUserLastLogin}
          unreadNotificationCount={unreadNotificationCount}
          unreadNotifications={unreadNotifications}
          showNotifications={showNotifications}
          showUserMenu={showUserMenu}
          userMenuRef={userMenuRef}
          renderAvatarContent={renderAvatarContent}
          onToggleSidebar={onToggleSidebar}
          onToggleRail={handleToggleRail}
          onOpenSearch={handleOpenSearch}
          onToggleNotifications={onToggleNotifications}
          onToggleUserMenu={onToggleUserMenu}
          onOpenProfile={onOpenProfile}
          onOpenDashboard={onOpenDashboard}
          onOpenMonitoring={onOpenMonitoring}
          onOpenHealth={onOpenHealth}
          onOpenHistory={onOpenHistory}
          onThemeModeChange={onThemeModeChange}
          onLanguageChange={onLanguageChange}
          onSwitchUser={onSwitchUser}
          availableUsers={availableUsers}
          onLogout={onLogout}
          onMarkAllNotificationsRead={onMarkAllNotificationsRead}
          onMarkNotificationRead={onMarkNotificationRead}
          onNotificationClick={onNotificationClick}
          onNavigate={onNavigate}
        />
        <div className="flex flex-1 overflow-hidden min-h-0 min-w-0">
          {isMobile && activeTab !== 'dashboard' && !sidebarCollapsed && (
            <ModuleSubNav
              language={language}
              userRole={currentUserRole}
              currentUser={currentUser}
              isMobile={isMobile}
              onClose={handleCloseSidebar}
            />
          )}
          <div className="flex-1 overflow-hidden flex flex-col min-h-0 min-w-0">
            <LicenseModuleGuard language={language}>{children}</LicenseModuleGuard>
          </div>
        </div>
        {!isDashboard && (
          <footer className="hidden md:flex h-9 px-6 border-t items-center justify-between nx-micro-text border-[var(--header-border)] text-[var(--muted-text)] bg-[var(--sidebar-bg)]">
            <span>Copyright (c) {new Date().getFullYear()} {systemInfo?.system_name || 'Nexora'}. All rights reserved.</span>
            <span className="font-mono">{systemInfo?.version || 'v1.11.1'}</span>
          </footer>
        )}
      </div>
      <CommandPalette
        open={cmdPaletteOpen}
        language={language}
        query={cmdPaletteQuery}
        items={cmdPaletteFiltered}
        pinnedPaths={pinnedPaths}
        currentPath={location.pathname}
        onClose={handleCloseCmdPalette}
        onQueryChange={setCmdPaletteQuery}
        onNavigate={handleCmdNavigate}
        onTogglePin={togglePin}
      />
      <ToastNotification toast={toast} onClose={onCloseToast} />
      <VersionUpdateNotifier language={language} />
    </div>
  );
};

export default React.memo(AppLayout);

