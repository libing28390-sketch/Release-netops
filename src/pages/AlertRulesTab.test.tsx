import React from 'react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { buildEmptyRule } from './alertManagementShared';
import AlertRulesTab from './AlertRulesTab';

vi.mock('motion/react', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: {div: ({ children }: React.PropsWithChildren) => <div>{children}</div>, section: ({ children }: React.PropsWithChildren) => <section>{children}</section>,},
}));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('does not carry a late verification from a cancelled deletion to a different rule', async () => {
  let finish!: () => void;
  const verification = new Promise<void>(resolve => { finish = resolve; });
  const items = ['First', 'Second'].map(name => ({ ...buildEmptyRule('operator'), id: name.toLowerCase(), name }));
  vi.stubGlobal('fetch', vi.fn(async (url: string) => {
    if (url.endsWith('/verify')) await verification;
    const data = url.endsWith('/approvers') ? [{ id: 'a', username: 'reviewer' }] : url.includes('/config-approval/') ? { success: true, approval_token: 'mock' } : { items };
    return { ok: true, json: async () => data };
  }));
  render(<AlertRulesTab language="en" currentUsername="operator" activeAlertSection="alert-rules" showToast={vi.fn()} onNavigateAlertSection={vi.fn()} />);
  const open = (name: string) => fireEvent.click(within(screen.getByText(name).closest('tr')!) .getByRole('button', { name: 'Delete' }));
  await screen.findByText('First');
  open('First');
  fireEvent.change(screen.getByPlaceholderText('Enter reason...'), { target: { value: 'retired' } });
  fireEvent.change(screen.getByRole('option', { name: 'reviewer' }).parentElement!, { target: { value: 'reviewer' } });
  fireEvent.click(screen.getByText('Send Code'));
  fireEvent.change(await screen.findByPlaceholderText('000000'), { target: { value: '123456' } });
  fireEvent.click(screen.getByText('Verify'));
  expect(fetch).toHaveBeenCalledWith('/api/config-approval/verify', expect.anything());
  fireEvent.keyDown(document, { key: 'Escape' });
  open('Second');
  await act(async () => { finish(); await verification; });
  expect((screen.getByRole('button', { name: 'Secure Delete' }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.queryByPlaceholderText('000000')).toBeNull();
});

