import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../../../api/http';
import SshProfileEditor from './SshProfileEditor';
import { createSshAccessProfile, listSshAccessProfiles, updateSshAccessProfile } from '../../../api/pamSsh';

vi.mock('../../../api/pamSsh', () => ({
  createSshAccessProfile: vi.fn(),
  deleteSshAccessProfile: vi.fn(),
  listSshAccessProfiles: vi.fn(),
  updateSshAccessProfile: vi.fn(),
}));

describe('SshProfileEditor', () => {
  beforeEach(() => {
    vi.mocked(listSshAccessProfiles).mockResolvedValue([]);
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it('creates and updates extra SSH endpoints by profile ID without exposing credentials', async () => {
    vi.mocked(createSshAccessProfile).mockResolvedValue({ id: 'ssh-1', asset_id: 'asset-1', profile_name: 'OOB SSH', target_host: 'bmc.example.test', port: 2222, enabled: true });
    vi.mocked(updateSshAccessProfile).mockResolvedValue({ id: 'ssh-1', asset_id: 'asset-1', profile_name: 'OOB SSH', target_host: 'bmc-2.example.test', port: 2223, enabled: true });
    render(<SshProfileEditor assetId="asset-1" language="en" />);

    fireEvent.click(await screen.findByRole('button', { name: 'Add SSH entry' }));
    fireEvent.change(screen.getByRole('textbox', { name: 'SSH entry name' }), { target: { value: 'OOB SSH' } });
    fireEvent.change(screen.getByRole('textbox', { name: 'SSH target host' }), { target: { value: 'bmc.example.test' } });
    fireEvent.change(screen.getByRole('spinbutton', { name: 'SSH port' }), { target: { value: '2222' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(createSshAccessProfile).toHaveBeenCalledWith('asset-1', {
      profile_name: 'OOB SSH', target_host: 'bmc.example.test', port: 2222, enabled: true,
    }));
    await screen.findByDisplayValue('OOB SSH');
    fireEvent.change(screen.getByRole('textbox', { name: 'SSH target host' }), { target: { value: 'bmc-2.example.test' } });
    fireEvent.change(screen.getByRole('spinbutton', { name: 'SSH port' }), { target: { value: '2223' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));

    await waitFor(() => expect(updateSshAccessProfile).toHaveBeenCalledWith('asset-1', 'ssh-1', {
      profile_name: 'OOB SSH', target_host: 'bmc-2.example.test', port: 2223, enabled: true,
    }));
    expect(document.body.textContent).not.toContain('password');
  });

  it('shows permission denial distinctly and disables profile creation', async () => {
    vi.mocked(listSshAccessProfiles).mockRejectedValue(new ApiError(403, 'Forbidden'));
    render(<SshProfileEditor assetId="asset-1" language="zh" />);

    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('你没有权限读取或修改 SSH 入口');
    expect(screen.getByRole('button', { name: '添加 SSH 入口' })).toHaveProperty('disabled', true);
  });
});
