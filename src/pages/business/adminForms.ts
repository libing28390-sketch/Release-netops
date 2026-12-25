import { useRef, useState } from 'react';
import { ApiError } from '../../api/http';
import { errorCode } from './api';

export interface AdminPageProps { language: string; showToast: (message: string, type?: 'success' | 'error' | 'info') => void;}

/** Keep drafts in the dialog. Only a successful mutation may close or clear them. */
export function useAdminSubmit(
  validationError: string | false,
  save: () => Promise<void>,
  describeFailure: (code: string | undefined) => string | undefined,
) {
  const pending = useRef(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const submit = async () => {
    if (pending.current) return;
    setError(validationError || '');
    if (validationError) return;
    pending.current = true;
    setBusy(true);
    try {
      await save();
    } catch (exc) {
      setError(describeFailure(errorCode(exc)) ?? (exc instanceof ApiError ? exc.message : String(exc)));
    } finally {
      pending.current = false;
      setBusy(false);
    }
  };
  return { busy, error, submit };
}

