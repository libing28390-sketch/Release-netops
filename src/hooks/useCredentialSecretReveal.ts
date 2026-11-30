import { useCallback, useEffect, useRef, useState } from 'react';
import { apiRequest } from '../api/http';

export type CredentialSecretType = 'password' | 'enable_password';

export interface RevealedCredentialSecret {
  id: string;
  type: CredentialSecretType;
  secret: string;
}

export interface UseCredentialSecretRevealOptions {
  enabled: boolean;
  autoHideMs?: number;
  onError?: (message: string) => void;
}

export interface UseCredentialSecretRevealResult {
  revealedSecret: RevealedCredentialSecret | null;
  loadingKey: string | null;
  copied: boolean;
  revealSecret: (id: string, type: CredentialSecretType) => Promise<void>;
  copySecret: () => Promise<void>;
  clearSecret: () => void;
}

export function useCredentialSecretReveal({
  enabled,
  autoHideMs = 30000,
  onError,
}: UseCredentialSecretRevealOptions): UseCredentialSecretRevealResult {
  const [revealedSecret, setRevealedSecret] = useState<RevealedCredentialSecret | null>(null);
  const [loadingKey, setLoadingKey] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const requestSeqRef = useRef(0);
  const activeControllerRef = useRef<AbortController | null>(null);
  const autoHideTimerRef = useRef<number | undefined>(undefined);
  const copyTimerRef = useRef<number | undefined>(undefined);

  const clearTimers = useCallback(() => {
    if (autoHideTimerRef.current !== undefined) {
      window.clearTimeout(autoHideTimerRef.current);
      autoHideTimerRef.current = undefined;
    }
    if (copyTimerRef.current !== undefined) {
      window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = undefined;
    }
  }, []);

  const clearSecret = useCallback(() => {
    requestSeqRef.current += 1;
    activeControllerRef.current?.abort();
    activeControllerRef.current = null;
    clearTimers();
    setRevealedSecret(null);
    setLoadingKey(null);
    setCopied(false);
  }, [clearTimers]);

  useEffect(() => {
    if (!enabled) {
      clearSecret();
    }
    return () => {
      clearSecret();
    };
  }, [enabled, clearSecret]);

  const revealSecret = useCallback(async (id: string, type: CredentialSecretType) => {
    const cleanId = String(id || '').trim();
    if (!enabled || !cleanId) return;
    if (revealedSecret?.id === cleanId && revealedSecret.type === type) {
      clearSecret();
      return;
    }

    activeControllerRef.current?.abort();
    const controller = new AbortController();
    activeControllerRef.current = controller;
    const seq = ++requestSeqRef.current;
    const key = `${cleanId}:${type}`;

    clearTimers();
    setRevealedSecret(null);
    setCopied(false);
    setLoadingKey(key);

    try {
      const payload = await apiRequest<{ success?: boolean; data?: { secret?: string }; message?: string }>(
        `/api/credentials/${encodeURIComponent(cleanId)}/secret?type=${encodeURIComponent(type)}`,
        { signal: controller.signal },
      );
      if (controller.signal.aborted || seq !== requestSeqRef.current) return;
      if (payload.success === false) {
        throw new Error(payload.message || 'Failed to reveal credential secret');
      }
      setRevealedSecret({ id: cleanId, type, secret: String(payload.data?.secret || '') });
      if (autoHideMs > 0) {
        autoHideTimerRef.current = window.setTimeout(() => {
          if (seq === requestSeqRef.current) {
            setRevealedSecret(null);
            setCopied(false);
          }
        }, autoHideMs);
      }
    } catch (error) {
      if (controller.signal.aborted || seq !== requestSeqRef.current) return;
      onError?.(error instanceof Error ? error.message : String(error));
    } finally {
      if (seq === requestSeqRef.current) {
        if (activeControllerRef.current === controller) {
          activeControllerRef.current = null;
        }
        setLoadingKey(null);
      }
    }
  }, [autoHideMs, clearSecret, clearTimers, enabled, onError, revealedSecret]);

  const copySecret = useCallback(async () => {
    if (!enabled || !revealedSecret?.secret) return;
    const { id, type, secret } = revealedSecret;
    const seq = requestSeqRef.current;
    try {
      const payload = await apiRequest<{ success?: boolean; message?: string }>(
        `/api/credentials/${encodeURIComponent(id)}/secret/copy?type=${encodeURIComponent(type)}`,
        { method: 'POST' },
      );
      if (seq !== requestSeqRef.current) return;
      if (payload.success === false) {
        throw new Error(payload.message || 'Failed to audit secret copy');
      }
      await navigator.clipboard.writeText(secret);
      if (seq !== requestSeqRef.current) return;
      setCopied(true);
      if (copyTimerRef.current !== undefined) {
        window.clearTimeout(copyTimerRef.current);
      }
      copyTimerRef.current = window.setTimeout(() => {
        setCopied(false);
      }, 2000);
    } catch (error) {
      onError?.(error instanceof Error ? error.message : String(error));
    }
  }, [enabled, onError, revealedSecret]);

  return {
    revealedSecret,
    loadingKey,
    copied,
    revealSecret,
    copySecret,
    clearSecret,
  };
}
