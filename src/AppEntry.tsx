import React, { Suspense, useCallback, useEffect, useState } from 'react';
import { useI18n } from './i18n';
import { useAuth } from './hooks/useAuth';
import { useSystem } from './hooks/useSystem';
import { useTheme } from './hooks/useTheme';
import { useUiStore } from './store/uiStore';
import { lazyWithRetry } from './utils/lazyWithRetry';
import LoginScreen from './components/LoginScreen';
import { StartupScreen } from './components/StartupScreen';
import type { ToastState } from './components/ToastNotification';

const Console = lazyWithRetry(() => import('./App'));

function useStartup() {
  const { language, setLanguage } = useI18n();
  const theme = useTheme();
  const setShowSetupWizard = useUiStore(s => s.setShowSetupWizard);
  const setShowUserMenu = useUiStore(s => s.setShowUserMenu);
  const setShowNotifications = useUiStore(s => s.setShowNotifications);
  const [toast, setToast] = useState<ToastState | null>(null);
  const showToast = useCallback((message: string, type: 'success' | 'error' | 'info' = 'info') => {
    setToast({ message, type });
    // 自动清除
    setTimeout(() => { setToast(null); }, 5000);
  }, []);
  const auth = useAuth({ language, setLanguage, showToast, setShowSetupWizard, setShowUserMenu, setShowNotifications });
  const system = useSystem();
  const { fetchSystemInfo } = system;
  const token = localStorage.getItem('netops_token');
  useEffect(() => {
    // Same-tab login and MFA do not fire a storage event.
    if (auth.isAuthenticated && token) void fetchSystemInfo(false);
  }, [auth.isAuthenticated, token, fetchSystemInfo]);
  return { auth, system, theme, toast, setToast, showToast };
}

export type ConsoleProps = ReturnType<typeof useStartup>;

export default function AppEntry() {
  const startup = useStartup();
  const { auth, system, theme } = startup;
  const { t, language } = useI18n();
  const {
    isAuthenticated,
    authChecking,
    isAuthenticating,
    loginError,
    setLoginError,
    loginForm,
    setLoginForm,
    handleLogin,
    rememberMe,
    setRememberMe,
    showLoginPwd,
    setShowLoginPwd,
    mfaRequired,
    setMfaRequired,
    handleMfaVerify,
    captchaRequired,
    captchaImage,
    captchaCode,
    setCaptchaCode,
    loadingCaptcha,
    refreshCaptcha,
  } = auth;
  const pending = <StartupScreen language={language} />;
  // A redacted system response can precede a session 401. Avoid showing
  // recovery controls before the initial session check has settled.
  if (authChecking || (auth.restoringSnapshot && system.error && !system.systemInfo)) return pending;
  return (
    <Suspense fallback={pending}>
      {isAuthenticated ? <Console {...startup} /> : (
        <LoginScreen
          isDark={theme.resolvedTheme === 'dark'}
          branding={system.systemInfo}
          t={t}
          loginForm={loginForm}
          loginError={loginError}
          showLoginPwd={showLoginPwd}
          rememberMe={rememberMe}
          isAuthenticating={isAuthenticating}
          mfaRequired={mfaRequired}
          onMfaSubmit={handleMfaVerify}
          onCancelMfa={() => {
            setMfaRequired(false);
            setLoginError(null);
          }}
          onUsernameChange={(value) => {
            setLoginForm({ ...loginForm, username: value });
            setLoginError(null);
          }}
          onPasswordChange={(value) => {
            setLoginForm({ ...loginForm, password: value });
            setLoginError(null);
          }}
          onTogglePassword={() => setShowLoginPwd((value) => !value)}
          onRememberMeChange={setRememberMe}
          captchaRequired={captchaRequired}
          captchaImage={captchaImage}
          captchaCode={captchaCode}
          onCaptchaChange={setCaptchaCode}
          loadingCaptcha={loadingCaptcha}
          onRefreshCaptcha={refreshCaptcha}
          onSubmit={handleLogin}
        />
      )}
    </Suspense>
  );
}
