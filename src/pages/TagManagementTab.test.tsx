// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import TagManagementTab from './TagManagementTab';
import { clearApiQueryCache } from '../hooks/useApiQuery';

const jsonRes = (body: unknown, status = 200) => new Response(JSON.stringify(body), {
  status,
  headers: { 'Content-Type': 'application/json' },
});

const customTag = {
  id: 't1',
  category: 'business',
  code: 'biz.alpha',
  label: 'Alpha',
  label_zh: '阿尔法',
  color: '#06b6d4',
  icon: 'layers',
  description: 'desc',
  sort_order: 1,
  is_system: 0,
  built_in: 0,
  is_active: 1,
  assignment_count: 0,
};

describe('TagManagementTab fixes', () => {
  beforeEach(() => {
    clearApiQueryCache();
    localStorage.setItem('netops_token', 'test-token');
  });
  afterEach(() => {
    cleanup();
    clearApiQueryCache();
    localStorage.removeItem('netops_token');
    vi.unstubAllGlobals();
  });

  it('excludes system_auto from the create form while keeping it in the sidebar filter', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/tags/definitions')) return jsonRes({ data: [customTag] });
      if (url.includes('/api/tags/statistics')) {
        return jsonRes({
          data: {
            total_definitions: 1,
            used_definitions: 0,
            unused_definitions: 1,
            tagged_devices: 0,
            categories: { business: 1, system_auto: 2 },
          },
        });
      }
      return jsonRes({ data: [] });
    }));

    render(<TagManagementTab language="zh" t={(k) => k} currentUser={{ role: 'Administrator' }} />);
    expect(await screen.findByText('系统自动')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '新建' }));
    const dialog = await screen.findByRole('dialog');
    const select = within(dialog).getByLabelText('分类') as HTMLSelectElement;
    const values = Array.from(select.options).map((o) => o.value);
    expect(values).not.toContain('system_auto');
    expect(values).toContain('business');
  });

  it('resets delete error when closing and reopening the delete modal', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (init?.method === 'DELETE') return jsonRes({ detail: 'tag is in use' }, 409);
      if (url.includes('/api/tags/definitions')) return jsonRes({ data: [customTag] });
      if (url.includes('/api/tags/statistics')) {
        return jsonRes({
          data: {
            total_definitions: 1,
            used_definitions: 0,
            unused_definitions: 1,
            tagged_devices: 0,
            categories: { business: 1 },
          },
        });
      }
      return jsonRes({ data: [] });
    }));

    render(<TagManagementTab language="zh" t={(k) => k} currentUser={{ role: 'Administrator' }} />);
    const deleteBtn = await screen.findByRole('button', { name: '删除' });
    fireEvent.click(deleteBtn);

    let dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: '删除' }));
    expect(await within(dialog).findByText(/tag is in use/)).toBeTruthy();

    fireEvent.click(within(dialog).getByRole('button', { name: '取消' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());

    fireEvent.click(screen.getByRole('button', { name: '删除' }));
    dialog = await screen.findByRole('dialog');
    expect(within(dialog).queryByText(/tag is in use/)).toBeNull();
  });
});
