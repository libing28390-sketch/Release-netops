import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as XLSX from 'xlsx';
import AssetManagementTab from './index';
// Load the real parser before the test clock; production still awaits its dynamic import.
import './importUtils';
import { useInventoryStore } from '../../store/inventoryStore';
import { jsonResponse, parseJsonBody, stubFetchRoutes, type FetchRouteHandler } from '../../test/http';

const DEFAULT_MOCK_MODULES = ['cmdb', 'dcim', 'monitoring', 'pam', 'terminal_basic', 'config_basic'];
let activeMockModules: string[] = [...DEFAULT_MOCK_MODULES];

vi.mock('../../hooks/useSystem', () => ({
  useSystem: () => ({
    systemInfo: {
      license: {
        valid: true,
        tier: 'commercial',
        effective_state: 'active',
        modules: activeMockModules,
      },
    },
    loading: false,
    error: null,
    hasModule: (mod: string) => activeMockModules.includes(mod),
    isReadOnlyModule: () => false,
    isMinimalRecovery: false,
    isExpiredReadonly: false,
    effectiveState: 'active',
  }),
}));
vi.mock('../../components/DataTable', () => ({
  DataTable: ({ children }: { children: React.ReactNode }) => <table>{children}</table>,
  DataTableFrame: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
}));
vi.mock('../../components/PageHero', () => ({ default: ({ title }: { title: string }) => <h1>{title}</h1> }));
vi.mock('./components/AssetModal', () => ({
  AssetModal: (props: any) => props.isOpen ? (
    <section role="dialog" aria-label="Asset editor">
      {(['Asset Tag', 'Management IP', 'Hostname', 'Rack', 'Rack ID', 'Planned Start U', 'Site ID'] as const).map((label) => {
        const keyMap = {
          'Asset Tag': 'asset_tag',
          'Management IP': 'management_ip',
          Hostname: 'hostname',
          Rack: 'rack',
          'Rack ID': 'rack_id',
          'Planned Start U': 'planned_start_u',
          'Site ID': 'site_id',
        } as const;
        const key = keyMap[label];
        return (
          <label key={key}>
            {label}
            <input aria-label={label} value={String(props.form[key] ?? '')} onChange={event => props.setForm((current: any) => ({ ...current, [key]: event.target.value }))} />
          </label>
        );
      })}
      <output data-testid="secret-values">{JSON.stringify([
        props.form.password, props.form.normal_password, props.form.admin_password,
        props.form.enable_password, props.form.snmp_community,
        ...(props.form.web_profiles || []).flatMap((profile: any) => [profile.normal_password, profile.admin_password]),
      ])}</output>
      <output data-testid="ssh-profile">{props.form.ssh_algorithm_profile}</output>
      <output data-testid="web-profiles">{JSON.stringify(props.form.web_profiles || [])}</output>
      <button type="button" onClick={() => props.setForm((current: any) => ({
        ...current,
        web_profiles: (current.web_profiles || []).map((p: any, i: number) => i === 0 ? { ...p, target_host: 'bmc-2.example.com' } : p),
      }))}>Update web target host</button>
      {props.modalError && <p role="alert">{props.modalError}</p>}
      <button type="button" onClick={() => { void props.doSave(); void props.doSave(); }}>Double save</button>
      <button type="button" onClick={() => props.setForm((current: any) => ({ ...current, normal_password: 'synthetic-test-password' }))}>Set synthetic secret</button>
      <button type="button" onClick={() => props.setForm((current: any) => ({
        ...current, asset_type: 'network_device', asset_tag: 'NET-H3C-DEVICE-1', vendor: 'H3C',
        platform: 'h3c_comware', management_ip: '192.0.2.44', enable_password: 'synthetic-enable-secret',
      }))}>Set H3C network fields</button>
      <button type="button" onClick={() => { void props.handleSave(); }}>Save</button>
    </section>
  ) : null,
}));
vi.mock('./components/DeleteConfirmModal', () => ({ DeleteConfirmModal: () => null }));
vi.mock('./components/AssetImportValidationModal', () => ({ AssetImportValidationModal: ({ isOpen }: any) => isOpen ? <div data-testid="import-validation-modal" /> : null }));
vi.mock('./components/TerminalAccessModal', () => ({ TerminalAccessModal: () => null }));
vi.mock('./components/AssetDetailDrawer', () => ({ AssetDetailDrawer: () => null }));
vi.mock('xlsx', () => ({
  read: vi.fn(() => ({ SheetNames: ['Sheet1'], Sheets: { Sheet1: {} } })),
  utils: { sheet_to_json: vi.fn(() => [{ 'Asset Tag': 'SRV-IMPORT-220', Hostname: 'progressive-import-server', 'Asset Type': 'server', 'Mgmt IP': '192.0.2.220' }]) },
}));

const response = (payload: unknown, status = 200) => jsonResponse(payload, status);

const assetSummary = (networkDevices: number, servers: number, extra: Record<string, unknown> = {}) => response({
  total: networkDevices + servers,
  by_type: { network_device: networkDevices, server: servers },
  by_status: {},
  by_severity: { critical: 0, major: 0, warning: 0, healthy: networkDevices + servers },
  by_vendor: {}, by_site: {}, by_department: {}, warranty_expiring_soon: 0,
  ...extra,
});

const makeAsset = (overrides: Record<string, unknown> = {}) => ({
  id: 'asset-1', asset_type: 'server', asset_tag: 'SRV-1', hostname: 'server-01',
  management_ip: '192.0.2.10', status: 'active', lifecycle_status: 'production', tags: [],
  ...overrides,
});

const makeSyncResult = (asset: { id: string; hostname: string; management_ip: string }, overrides: Record<string, unknown> = {}) => ({
  asset_id: asset.id, hostname: asset.hostname, management_ip: asset.management_ip,
  status: 'synced', message: '已同步',
  hostname_sync: { status: 'synced', hostname: asset.hostname, error: '' },
  detected_model: 'H3C S6850', synced_model: 'H3C S6850', model_source: 'entity_mib',
  rack_sync: { status: 'synced', message: '机柜型号已同步' },
  ...overrides,
});

const stubAssetFetch = (
  handler?: FetchRouteHandler,
  defaults: { items?: unknown[]; total?: number; summary?: [number, number] } = {},
) => {
  const [netCount, srvCount] = defaults.summary ?? [0, defaults.items?.length ?? 0];
  return stubFetchRoutes(async (url, init, parsed) => {
    const override = await handler?.(url, init, parsed);
    if (override) return override;
    if (url.startsWith('/api/assets?')) return response({ items: defaults.items ?? [], total: defaults.total ?? (defaults.items?.length ?? 0) });
    if (url === '/api/assets/summary') return assetSummary(netCount, srvCount);
    if (url === '/api/cmdb/sites' || url === '/api/tags/definitions') return response({ data: [] });
    if (url === '/api/racks') return response({ success: true, data: [] });
    return response({});
  });
};

const renderAssetPage = (currentUser?: { role: string }) => render(
  <AssetManagementTab language="en" t={key => key} {...(currentUser ? { currentUser } : {})} />,
);

const fillRequiredAssetFields = () => {
  fireEvent.change(screen.getByRole('textbox', { name: 'Asset Tag' }), { target: { value: 'NET-TEST-001' } });
  fireEvent.change(screen.getByRole('textbox', { name: 'Management IP' }), { target: { value: '192.0.2.250' } });
};

const chooseWorkbook = async (file: File, onRead?: (reader: FileReader) => void) => {
  const read = vi.spyOn(FileReader.prototype, 'readAsArrayBuffer');
  try {
    fireEvent.change(document.querySelector('input[type="file"]')!, { target: { files: [file] } });
    expect(read).toHaveBeenCalledWith(file);
    const reader = read.mock.contexts[0] as FileReader;
    const onLoad = reader.onload!;
    let finished!: Promise<unknown>;
    const loaded = new Promise<void>((resolve, reject) => {
      reader.onload = event => { finished = Promise.resolve(onLoad.call(reader, event)); };
      reader.addEventListener('loadend', () => reader.error ? reject(reader.error) : resolve(), { once: true });
    });
    onRead?.(reader);
    await act(async () => { await loaded; });
    return { finished };
  } finally {
    read.mockRestore();
  }
};

describe('AssetManagementTab request states', () => {
  beforeEach(() => {
    activeMockModules = [...DEFAULT_MOCK_MODULES];
    vi.stubGlobal('fetch', vi.fn());
    useInventoryStore.setState(useInventoryStore.getInitialState());
    vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
      { 'Asset Tag': 'SRV-IMPORT-220', Hostname: 'progressive-import-server', 'Asset Type': 'server', 'Mgmt IP': '192.0.2.220' },
    ]);
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('requires MFA before opening a privileged local SSH session from an asset row', async () => {
    const asset = makeAsset({ id: 'asset-privileged', asset_tag: 'SRV-MFA', hostname: 'mfa-device', management_ip: '192.0.2.40', management_port: 33226, connection_method: 'ssh' });
    stubAssetFetch((url) => {
      if (url === '/api/system/launch-terminal') return response({ success: true, client_side: true, session_token: 'fixture', terminal_mode: 'relay' });
      if (url.endsWith('/v1/terminal/relay')) return response({ success: true });
      return undefined;
    }, { items: [asset], summary: [0, 1] });
    renderAssetPage({ role: 'Operator' });
    await screen.findByText('mfa-device');
    fireEvent.click(screen.getByRole('button', { name: 'Privileged local SSH' }));
    const verify = screen.getByRole('button', { name: 'Verify & connect' }) as HTMLButtonElement;
    expect(verify.disabled).toBe(true);
    expect(vi.mocked(fetch).mock.calls.some(([url]) => url === '/api/system/launch-terminal')).toBe(false);
    fireEvent.change(screen.getByPlaceholderText('••••••'), { target: { value: '123456' } });
    fireEvent.change(screen.getByPlaceholderText('000000'), { target: { value: '654321' } });
    fireEvent.click(verify);
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('http://127.0.0.1:17890/v1/terminal/relay', expect.objectContaining({ method: 'POST' })));
    const request = vi.mocked(fetch).mock.calls.find(([url]) => url === '/api/system/launch-terminal');
    expect(parseJsonBody(request?.[1])).toMatchObject({ host: '192.0.2.40', access_level: 'admin', fixed_pin: '123456', mfa_code: '654321' });
  });

  it('keeps the batch takeover confirmation keyboard-contained and returns focus when cancelled', async () => {
    const asset = makeAsset({ id: 'asset-takeover-focus-1', asset_tag: 'SRV-FOCUS-1', hostname: 'batch-focus-1', management_ip: '192.0.2.31' });
    stubAssetFetch(undefined, { items: [asset], summary: [0, 1] });
    renderAssetPage();
    await screen.findByText('batch-focus-1');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    const trigger = screen.getByRole('button', { name: 'Takeover' });
    trigger.focus();
    fireEvent.click(trigger);
    const dialog = await screen.findByRole('alertdialog', { name: 'Confirm batch takeover' });
    const cancel = screen.getByRole('button', { name: 'Cancel' });
    await waitFor(() => expect(document.activeElement).toBe(cancel));
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('alertdialog', { name: 'Confirm batch takeover' })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(trigger));
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input) === '/api/assets/takeover/batch')).toBe(false);
    expect(dialog.isConnected).toBe(false);
  });

  it('uses the requested default columns and reveals optional columns on demand', async () => {
    window.localStorage.removeItem('netops:assets:columns:v1');
    const asset = makeAsset({ id: 'asset-columns-1', asset_tag: 'SRV-COLUMNS-1', hostname: 'server-columns-1', management_ip: '192.0.2.20' });
    stubAssetFetch(undefined, { items: [asset], summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('server-columns-1');
    await waitFor(() => expect(useInventoryStore.getState().assetsTotal).toBe(1));
    const defaultColumns = ['Device', 'Asset tag', 'Asset type', 'Device category', 'Device role', 'Site', 'Status', 'Vendor', 'Model', 'Serial', 'Management IP', 'Asset status'];
    for (const column of defaultColumns) expect(screen.getByRole('columnheader', { name: column })).toBeTruthy();
    for (const hidden of ['Rack', 'Rack U', 'Tags', 'SSH algorithm']) expect(screen.queryByRole('columnheader', { name: hidden })).toBeNull();
    expect(screen.getByRole('columnheader', { name: 'Actions' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Columns' }));
    for (const column of defaultColumns) expect((screen.getByRole('checkbox', { name: column }) as HTMLInputElement).checked).toBe(true);
    for (const column of ['Rack', 'Rack U', 'Tags', 'Created', 'Updated']) expect((screen.getByRole('checkbox', { name: column }) as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByRole('checkbox', { name: 'SSH algorithm' })).toBeNull();
    fireEvent.click(screen.getByRole('checkbox', { name: 'Rack' }));
    fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
    expect(await screen.findByRole('columnheader', { name: 'Rack' })).toBeTruthy();
  });

  it('uses server severity counts and server-side pagination for severity cards', async () => {
    window.localStorage.removeItem('netops:assets:columns:v1');
    const onlineAsset = makeAsset({ id: 'asset-online-1', asset_type: 'network_device', asset_tag: 'TAG-ONLINE-1', hostname: 'online-device', management_ip: '192.0.2.31', online_status: 'online' });
    const offlineAsset = makeAsset({ id: 'asset-offline-1', asset_type: 'network_device', asset_tag: 'TAG-OFFLINE-1', hostname: 'offline-device', management_ip: '192.0.2.32', online_status: 'offline' });
    stubAssetFetch((url, _init, parsed) => {
      if (url.startsWith('/api/assets?')) {
        return parsed.searchParams.get('severity') === 'critical'
          ? response({ items: [offlineAsset], total: 23 })
          : response({ items: [onlineAsset], total: 30 });
      }
      if (url === '/api/assets/summary') {
        return assetSummary(30, 0, { by_status: { active: 30 }, by_severity: { critical: 23, major: 2, warning: 3, healthy: 2 } });
      }
      return undefined;
    });
    renderAssetPage();
    expect(await screen.findByText('online-device')).toBeTruthy();
    const criticalCard = screen.getByRole('button', { name: /Critical/ });
    expect(criticalCard.textContent).toContain('23');
    fireEvent.click(criticalCard);
    expect(await screen.findByText('offline-device')).toBeTruthy();
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes('severity=critical'))).toBe(true));
    expect(screen.queryByText('online-device')).toBeNull();
    expect(screen.getByText('23 assets')).toBeTruthy();
  });

  it('refreshes the shared device count after an asset is saved', async () => {
    let summaryRequestCount = 0;
    stubAssetFetch((url, init) => {
      if (url === '/api/assets/summary') return (++summaryRequestCount) === 1 ? assetSummary(0, 0) : assetSummary(2, 1);
      if (url === '/api/assets' && init?.method === 'POST') return response({ ok: true });
      return undefined;
    });
    renderAssetPage();
    await screen.findByText('No asset records');
    await waitFor(() => expect(useInventoryStore.getState().assetsTotal).toBe(0));
    fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'new-device' } });
    fillRequiredAssetFields();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(useInventoryStore.getState().assetsTotal).toBe(3));
    expect(summaryRequestCount).toBe(2);
    expect(fetch).toHaveBeenCalledWith('/api/assets', expect.objectContaining({ method: 'POST' }));
  });

  it('does not send an Enable password when creating an H3C asset', async () => {
    stubAssetFetch((url, init) => (url === '/api/assets' && init?.method === 'POST' ? response({ ok: true }) : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'h3c-device' } });
    fireEvent.click(screen.getByRole('button', { name: 'Set H3C network fields' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => {
      const saveCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets' && init?.method === 'POST');
      expect(saveCall).toBeDefined();
      expect(parseJsonBody(saveCall?.[1]).enable_password).toBe('');
    });
  });

  it('uses the safe automatic SSH profile when copying a legacy-profile asset', async () => {
    const sourceAsset = makeAsset({
      id: 'asset-copy-legacy-profile', asset_type: 'network_device', asset_tag: 'SW-COPY-01',
      hostname: 'legacy-profile-switch', management_ip: '192.0.2.81', lifecycle_status: 'staging',
      vendor: 'Cisco', platform: 'cisco_ios', ssh_algorithm_profile: 'legacy_break_glass',
    });
    stubAssetFetch(undefined, { items: [sourceAsset], summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('legacy-profile-switch');
    fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
    expect((await screen.findByTestId('ssh-profile')).textContent).toBe('auto');
  });

  it('refreshes the visible list while a detailed import request is still running', async () => {
    const importedAsset = makeAsset({ id: 'asset-progressive-import', asset_tag: 'progressive-import-server', hostname: 'progressive-import-server', management_ip: '192.0.2.220', lifecycle_status: 'staging' });
    let importResolved = false;
    let finishImport!: (result: Response) => void;
    vi.stubGlobal('confirm', vi.fn(() => true));
    stubAssetFetch((url) => {
      if (url.startsWith('/api/assets?')) return response({ items: importResolved ? [importedAsset] : [], total: importResolved ? 1 : 0 });
      if (url === '/api/assets/summary') return assetSummary(importResolved ? 1 : 0, 0);
      if (url === '/api/assets/import?detailed=true') return new Promise<Response>(resolve => { finishImport = resolve; });
      return undefined;
    });
    renderAssetPage();
    await screen.findByText('No asset records');
    await chooseWorkbook(new File(['workbook'], 'assets.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/assets/import?detailed=true', expect.any(Object)));
    importResolved = true;
    expect((await screen.findAllByText('progressive-import-server', {}, { timeout: 3500 })).length).toBeGreaterThan(0);
    expect(screen.getByText(/Importing 1 row/)).toBeTruthy();
    finishImport(response({ created: 1, skipped: 0, failed: 0, skipped_items: [], failed_items: [] }));
    await screen.findByText(/Import done: 1 created/);
  });

  it.each([
    {
      label: 'missing Profile reference',
      result: { created: 0, skipped: 0, failed: 1, failed_items: [{ row: 1, hostname: 'snmp-feedback', code: 'ASSET_SNMP_CREDENTIAL_NOT_FOUND', message: 'generic row failure' }] },
      expected: /credential center/i,
    },
    {
      label: 'missing Community and Profile on a created asset',
      result: { created: 1, skipped: 0, failed: 0, enrichment_pending: true, results: [{ row: 1, status: 'created' }] },
      expected: /lack SNMP Community\/Profile/i,
    },
    {
      label: 'successful SNMP platform binding',
      result: { created: 1, skipped: 0, failed: 0, results: [{ row: 1, status: 'created', snmp_identification: { platform_binding_status: 'auto_bound', platform_profile_name: 'H3C Comware V7' } }] },
      expected: /automatically bound from SNMP.*H3C Comware V7/i,
    },
  ])('explains $label in the import feedback', async ({ result, expected }) => {
    vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
      { 'Asset Tag': 'NET-SNMP-FEEDBACK', Hostname: 'snmp-feedback', 'Asset Type': 'network_device', 'Mgmt IP': '192.0.2.222' },
    ]);
    stubAssetFetch((url) => (url === '/api/assets/import?detailed=true' ? response(result) : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    await chooseWorkbook(new File(['workbook'], 'snmp-feedback.xlsx'));
    await screen.findByText(/Import done:/);
    expect(screen.getByRole('alert').textContent).toMatch(expected);
    expect(screen.getByRole('alert').textContent).not.toContain('generic row failure');
  });

  it('reports every preflight error on a row with exact column letters and cell coordinates', async () => {
    vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
      { 'Asset Tag': '', Hostname: 'bad-row', 'Asset Type': 'network_device', 'Mgmt IP': '999.1.1.1', Vendor: 'UnknownVendor', 'SNMP Port': '70000' },
    ]);
    stubAssetFetch();
    renderAssetPage();
    await screen.findByText('No asset records');
    await chooseWorkbook(new File(['workbook'], 'bad-preflight.xlsx'));
    const alert = await screen.findByRole('alert');
    for (const coord of ['column A "Asset Tag" (A2)', 'column D "Mgmt IP" (D2)', 'column E "Vendor" (E2)', 'column F "SNMP Port" (F2)']) {
      expect(alert.textContent).toContain(coord);
    }
  });

  it('maps backend HTTP 422 array errors back to the uploaded sheet, row, and column', async () => {
    vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
      { 'Asset Tag': 'NET-422', Hostname: 'sw-422', 'Asset Type': 'network_device', 'Mgmt IP': '192.0.2.50', 'Mgmt Port': '99999' },
    ]);
    stubAssetFetch((url) => (url === '/api/assets/import?detailed=true'
      ? response({
          success: false, detail: '第 1 条 management_port：端口范围无效',
          error: { code: 'VALIDATION_ERROR', message: '第 1 条 management_port：端口范围无效', details: { errors: [{ type: 'value_error', loc: ['0', 'management_port'], msg: '端口范围无效', input: '99999' }] } },
        }, 422)
      : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    await chooseWorkbook(new File(['workbook'], 'bad-422.xlsx'));
    expect((await screen.findByRole('alert')).textContent).toContain('Sheet1 row 2 column E "Mgmt Port" (E2)：端口范围无效');
  });

  describe('background import job polling', () => {
    const importJobUrl = '/api/assets/import-jobs/batch-28';
    const pendingJob = { created: 1, skipped: 0, failed: 0, enrichment_pending: true, batch_id: 'batch-28', import_job: { batch_id: 'batch-28', status: 'pending' } };
    const mockImportWithJob = (importResult: Record<string, unknown>, jobResponses: Response[]) => {
      let assetListCalls = 0;
      stubAssetFetch((url) => {
        if (url.startsWith('/api/assets?')) { assetListCalls += 1; return response({ items: [], total: 0 }); }
        if (url === '/api/assets/import?detailed=true') return response(importResult);
        if (url === importJobUrl) return jobResponses.shift() ?? response({ batch_id: 'batch-28', status: 'running', total: 2, processed: 1 });
        return undefined;
      });
      return { assetListCalls: () => assetListCalls };
    };
    const importJobCalls = () => vi.mocked(fetch).mock.calls.filter(([input]) => String(input).startsWith('/api/assets/import-jobs/'));
    const startImport = async () => {
      renderAssetPage();
      await screen.findByText('No asset records');
      vi.useFakeTimers({ shouldAdvanceTime: true });
      await chooseWorkbook(new File(['workbook'], 'assets.xlsx'));
      await screen.findByText(/Import done:/);
    };
    const advancePoll = async () => { await act(async () => { await vi.advanceTimersByTimeAsync(3_000); }); };
    afterEach(() => { vi.useRealTimers(); });

    it.each(['reading', 'loading modules'])('does not submit a workbook after leaving while %s', async phase => {
      mockImportWithJob(pendingJob, [response({ batch_id: 'batch-28', status: 'running', total: 2, processed: 1 })]);
      const page = renderAssetPage();
      await screen.findByText('No asset records');
      const { finished } = await chooseWorkbook(new File(['workbook'], 'old.xlsx'), reader => {
        if (phase === 'reading') page.unmount();
        else reader.addEventListener('load', () => page.unmount(), { once: true });
      });
      await act(async () => { await finished; });
      const imports = () => vi.mocked(fetch).mock.calls.filter(([url]) => url === '/api/assets/import?detailed=true');
      expect(imports()).toHaveLength(0);
      await startImport();
      expect(imports()).toHaveLength(1);
      await advancePoll();
      expect(importJobCalls()).toHaveLength(1);
      expect(screen.getByTestId('asset-import-job-progress').textContent).toContain('1/2');
    });

    it.each(['submission', 'refresh', 'summary'])('does not restart requests if an old %s finishes after navigation', async phase => {
      mockImportWithJob(pendingJob, []);
      const respond = vi.mocked(fetch).getMockImplementation()!;
      let release!: () => void;
      const gate = new Promise<void>(resolve => { release = resolve; });
      let submitted = false;
      let waiting = false;
      vi.mocked(fetch).mockImplementation(async (url, options) => {
        const isSubmit = url === '/api/assets/import?detailed=true';
        if (isSubmit) submitted = true;
        const shouldHold = phase === 'submission' ? isSubmit : phase === 'summary' ? url === '/api/assets/summary' : String(url).startsWith('/api/assets?');
        if (submitted && shouldHold) { waiting = true; await gate; }
        return respond(url, options);
      });
      const page = renderAssetPage();
      await screen.findByText('No asset records');
      const { finished } = await chooseWorkbook(new File(['workbook'], 'leaving.xlsx'));
      await waitFor(() => expect(waiting).toBe(true));
      page.unmount();
      const previous = vi.mocked(fetch).mock.calls.length;
      vi.useFakeTimers();
      await act(async () => { release(); await finished; });
      await advancePoll();
      expect(fetch).toHaveBeenCalledTimes(previous);
      expect(importJobCalls()).toHaveLength(0);
    });

    it('polls the import job, shows progress and refreshes the list when it completes', async () => {
      const tracker = mockImportWithJob(
        { ...pendingJob, results: [{ row: 1, status: 'created' }] },
        [
          response({ batch_id: 'batch-28', status: 'running', total: 2, processed: 1, succeeded: 1, failed: 0, summary: {}, error: null }),
          response({ batch_id: 'batch-28', status: 'completed', total: 2, processed: 2, succeeded: 2, failed: 0, summary: { platform_bound: 2, sync_rows: [{ device_id: 'test', row: 1, hostname_status: 'synced', hostname: 'verified-name', model_status: 'synced', model: 'verified-model' }] }, error: null }),
        ],
      );
      await startImport();
      expect(screen.getByTestId('asset-import-job-progress')).toBeTruthy();
      expect(importJobCalls()).toHaveLength(0);
      await advancePoll();
      await waitFor(() => expect(screen.getByTestId('asset-import-job-progress').textContent).toContain('Background identification 1/2'));
      expect(screen.getByTestId('asset-import-job-progress').textContent).toContain('(50%)');
      expect(screen.getByTestId('asset-import-job-percent').getAttribute('aria-valuenow')).toBe('50');
      expect(importJobCalls()).toHaveLength(1);
      const listCallsBeforeCompletion = tracker.assetListCalls();
      await advancePoll();
      await screen.findByText('Background identification completed: 2 succeeded, 0 failed');
      expect(screen.getByText(/verified-name/).textContent).toContain('verified-model');
      await waitFor(() => expect(tracker.assetListCalls()).toBeGreaterThan(listCallsBeforeCompletion));
      expect(screen.queryByTestId('asset-import-job-progress')).toBeNull();
      await advancePoll();
      await advancePoll();
      expect(importJobCalls()).toHaveLength(2);
    });

    it('warns and refreshes the list when the import job fails', async () => {
      const tracker = mockImportWithJob(
        { ...pendingJob, results: [{ row: 1, status: 'created' }] },
        [response({ batch_id: 'batch-28', status: 'failed', total: 2, processed: 1, succeeded: 1, failed: 1, summary: {}, error: 'SNMP worker crashed' })],
      );
      await startImport();
      const listCallsBeforeFailure = tracker.assetListCalls();
      await advancePoll();
      await screen.findByText(/Background identification failed: 1\/2 processed, 1 succeeded, 1 failed/);
      expect(screen.getByRole('alert').textContent).toContain('SNMP worker crashed');
      await waitFor(() => expect(tracker.assetListCalls()).toBeGreaterThan(listCallsBeforeFailure));
      expect(screen.queryByTestId('asset-import-job-progress')).toBeNull();
    });

    it('stops polling when the import job no longer exists', async () => {
      mockImportWithJob({ created: 1, skipped: 0, failed: 0, enrichment_pending: true, batch_id: 'batch-28', import_job: null, results: [{ row: 1, status: 'created' }] }, [response({ detail: 'not found' }, 404)]);
      await startImport();
      await advancePoll();
      await screen.findByText(/background identification job was not found/i);
      await advancePoll();
      await advancePoll();
      expect(importJobCalls()).toHaveLength(1);
    });

    it('keeps the legacy behaviour and does not poll when the backend returns no batch id', async () => {
      mockImportWithJob({ created: 1, skipped: 0, failed: 0, enrichment_pending: true, results: [{ row: 1, status: 'created' }] }, []);
      await startImport();
      expect(screen.queryByTestId('asset-import-job-progress')).toBeNull();
      await advancePoll();
      await advancePoll();
      await advancePoll();
      expect(importJobCalls()).toHaveLength(0);
    });
  });

  it('sends one batch-delete request for the selected assets', async () => {
    const asset = makeAsset({ id: 'asset-batch-delete-1', asset_tag: 'tag-batch-delete-1', hostname: 'batch-delete-1', management_ip: '192.0.2.21' });
    vi.stubGlobal('confirm', vi.fn(() => true));
    stubAssetFetch((url, init) => (url === '/api/assets/batch-delete' && init?.method === 'POST'
      ? response({ deleted: 1, deleted_ids: [asset.id], failed: 0, failed_items: [] })
      : undefined), { items: [asset], summary: [0, 1] });
    renderAssetPage();
    await screen.findByText('batch-delete-1');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Delete selected' }));
    await screen.findByText('Delete complete: 1 deleted, 0 failed');
    const batchDeleteCalls = vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === '/api/assets/batch-delete' && init?.method === 'POST');
    expect(batchDeleteCalls).toHaveLength(1);
    expect(batchDeleteCalls[0][1]?.body).toBe(JSON.stringify({ asset_ids: [asset.id] }));
    expect(vi.mocked(fetch).mock.calls.some(([input, init]) => String(input) === `/api/assets/${asset.id}` && init?.method === 'DELETE')).toBe(false);
  });

  it('retries hostname and model sync for selected devices and refreshes the displayed asset', async () => {
    const asset = makeAsset({ id: 'asset-manual-snmp-sync-1', asset_type: 'network_device', asset_tag: 'NET-MANUAL-SYNC-1', hostname: 'switch-before-sync', management_ip: '192.0.2.81', model: '' });
    let syncCompleted = false;
    stubAssetFetch((url, init) => {
      if (url.startsWith('/api/assets?')) return response({ items: [syncCompleted ? { ...asset, hostname: 'switch-after-sync', model: 'H3C S6850' } : asset], total: 1 });
      if (url === '/api/assets/batch-snmp-sync' && init?.method === 'POST') {
        syncCompleted = true;
        return response({
          requested: 1, synced: 1, partial: 0, failed: 0, skipped: 0,
          results: [makeSyncResult({ ...asset, hostname: 'switch-after-sync' }, { device_id: 'device-manual-snmp-sync-1', message: '已获取主机名和型号', rack_sync: { status: 'synced', message: '机柜设备型号已同步' } })],
        });
      }
      return undefined;
    }, { summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('switch-before-sync');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Retry name/model sync' }));
    await screen.findByText('Manual sync results');
    expect(await screen.findAllByText('switch-after-sync')).toHaveLength(2);
    expect(screen.getAllByText('H3C S6850').length).toBeGreaterThan(0);
    expect((screen.getAllByRole('checkbox')[1] as HTMLInputElement).checked).toBe(false);
    const requests = vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === '/api/assets/batch-snmp-sync' && init?.method === 'POST');
    expect(requests).toHaveLength(1);
    expect(requests[0][1]?.body).toBe(JSON.stringify({ asset_ids: [asset.id] }));
  });

  it('keeps the in-progress message visible when manual sync takes longer than the toast lifetime', async () => {
    const asset = makeAsset({ id: 'asset-manual-snmp-long-running', asset_type: 'network_device', asset_tag: 'NET-MANUAL-SYNC-LONG', hostname: 'switch-long-running', management_ip: '192.0.2.83' });
    let resolveSync!: (value: Response) => void;
    const pendingSync = new Promise<Response>(resolve => { resolveSync = resolve; });
    stubAssetFetch((url, init) => (url === '/api/assets/batch-snmp-sync' && init?.method === 'POST' ? pendingSync : undefined), { items: [asset], summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('switch-long-running');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    fireEvent.click(screen.getByRole('button', { name: 'Retry name/model sync' }));
    const progressMessage = /Retrying hostname and model sync for 1 device/;
    expect(await screen.findByText(progressMessage)).toBeTruthy();
    await new Promise(resolve => setTimeout(resolve, 5200));
    expect(screen.getByText(progressMessage)).toBeTruthy();
    expect((screen.getByRole('button', { name: 'Syncing…' }) as HTMLButtonElement).disabled).toBe(true);
    resolveSync(response({ requested: 1, synced: 1, partial: 0, failed: 0, skipped: 0, results: [makeSyncResult(asset)] }));
    await screen.findByText('Manual sync results');
  }, 10000);

  it('keeps failed sync devices selected so the user can retry them', async () => {
    const asset = makeAsset({ id: 'asset-manual-snmp-retry-1', asset_type: 'network_device', asset_tag: 'NET-MANUAL-RETRY-1', hostname: 'switch-retry', management_ip: '192.0.2.82' });
    let attempts = 0;
    stubAssetFetch((url, init) => {
      if (url === '/api/assets/batch-snmp-sync' && init?.method === 'POST') {
        attempts += 1;
        return attempts === 1
          ? response({
              requested: 1, synced: 0, partial: 0, failed: 1, skipped: 0,
              results: [makeSyncResult(asset, { status: 'failed', message: 'SNMP 查询超时，请检查设备响应后重试', hostname_sync: { status: 'failed', hostname: '', error: 'timeout' }, detected_model: '', synced_model: '', model_source: '', rack_sync: { status: 'skipped', message: '型号未获取' } })],
            })
          : response({
              requested: 1, synced: 1, partial: 0, failed: 0, skipped: 0,
              results: [makeSyncResult({ ...asset, hostname: 'switch-retry-new' }, { rack_sync: { status: 'synced', message: '机柜设备型号已同步' } })],
            });
      }
      return undefined;
    }, { items: [asset], summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('switch-retry');
    fireEvent.click(screen.getAllByRole('checkbox')[1]);
    const retryButton = screen.getByRole('button', { name: 'Retry name/model sync' });
    fireEvent.click(retryButton);
    expect(await screen.findByText(/SNMP 查询超时/)).toBeTruthy();
    expect((screen.getAllByRole('checkbox')[1] as HTMLInputElement).checked).toBe(true);
    fireEvent.click(retryButton);
    await waitFor(() => expect(attempts).toBe(2));
    await screen.findByText(/Model: H3C S6850/);
    expect((screen.getAllByRole('checkbox')[1] as HTMLInputElement).checked).toBe(false);
  });

  it('submits all selected devices without a client-side batch cap', async () => {
    const assets = Array.from({ length: 11 }, (_unused, index) => makeAsset({
      id: `asset-manual-limit-${index + 1}`, asset_type: 'network_device', asset_tag: `NET-MANUAL-LIMIT-${index + 1}`,
      hostname: `switch-limit-${index + 1}`, management_ip: `192.0.2.${90 + index}`,
    }));
    stubAssetFetch((url, init) => (url === '/api/assets/batch-snmp-sync' && init?.method === 'POST'
      ? response({ requested: assets.length, synced: assets.length, partial: 0, failed: 0, skipped: 0, results: assets.map(asset => makeSyncResult(asset)) })
      : undefined), { items: assets, summary: [11, 0] });
    renderAssetPage();
    await screen.findByText('switch-limit-11');
    fireEvent.click(screen.getAllByRole('checkbox')[0]);
    fireEvent.click(screen.getByRole('button', { name: 'Retry name/model sync' }));
    expect(await screen.findByText(/11 synced/)).toBeTruthy();
    const requests = vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === '/api/assets/batch-snmp-sync' && init?.method === 'POST');
    expect(requests).toHaveLength(1);
    expect(requests[0][1]?.body).toBe(JSON.stringify({ asset_ids: assets.map(asset => asset.id) }));
  });

  it('migrates the previously auto-saved default columns', async () => {
    window.localStorage.setItem('netops:assets:columns:v1', JSON.stringify({
      hostname: true, asset_tag: false, asset_type: true, device_category: false, device_role: false, site: false,
      rack: true, rack_unit: true, status: true, tags: false, vendor: false, model: false, serial_number: false,
      management_ip: true, ssh_algorithm_profile: false, lifecycle: false, created_at: true, updated_at: true,
    }));
    stubAssetFetch();
    renderAssetPage();
    await screen.findByText('No asset records');
    fireEvent.click(screen.getByRole('button', { name: 'Columns' }));
    expect((screen.getByRole('checkbox', { name: 'Asset tag' }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole('checkbox', { name: 'Dumb Device' }) as HTMLInputElement).checked).toBe(true);
    expect((screen.getByRole('checkbox', { name: 'Rack' }) as HTMLInputElement).checked).toBe(false);
    expect((screen.getByRole('checkbox', { name: 'Created' }) as HTMLInputElement).checked).toBe(false);
  });

  it('shows a permission state instead of an empty inventory when the asset API returns 403', async () => {
    stubAssetFetch((url) => (url.startsWith('/api/assets?') ? response({ detail: 'forbidden' }, 403) : undefined));
    renderAssetPage();
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('You do not have permission to view asset list.');
    expect(screen.getByText('You do not have permission to view the asset list.')).toBeTruthy();
    expect(screen.queryByText('No asset records')).toBeNull();
  });

  it('deduplicates page saves and keeps the entered hostname after a validation failure', async () => {
    let finishSave!: (result: Response) => void;
    stubAssetFetch((url, init) => (url === '/api/assets' && init?.method === 'POST'
      ? new Promise<Response>(resolve => { finishSave = resolve; })
      : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'edge-01' } });
    fillRequiredAssetFields();
    fireEvent.click(screen.getByRole('button', { name: 'Double save' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/assets', expect.objectContaining({ method: 'POST' })));
    expect(vi.mocked(fetch).mock.calls.filter(([input, init]) => String(input) === '/api/assets' && (init as RequestInit | undefined)?.method === 'POST')).toHaveLength(1);
    finishSave(response({ detail: 'Invalid management address' }, 422));
    await screen.findByText('Invalid management address');
    expect(screen.getByText('Invalid management address').closest('[role="alert"]')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Hostname' })).toHaveProperty('value', 'edge-01');
  });

  it('shows structured asset validation details and redacts entered credentials', async () => {
    stubAssetFetch((url) => (url === '/api/assets'
      ? response({ success: false, error: { code: 'VALIDATION_ERROR', message: 'normal_password: synthetic-test-password does not match policy', details: { errors: [] } } }, 422)
      : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'validation-test-asset' } });
    fillRequiredAssetFields();
    fireEvent.click(screen.getByRole('button', { name: 'Set synthetic secret' }));
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('normal_password: [已隐藏] does not match policy');
    expect(alert.textContent).not.toContain('synthetic-test-password');
  });

  it('shows the specific backend detail instead of its generic validation summary', async () => {
    stubAssetFetch((url) => (url === '/api/assets'
      ? response({ success: false, error: { code: 'VALIDATION_ERROR', message: '保存校验失败，请检查填写内容。' }, detail: '设备口令上手状态为“待设置凭据”，请先保存凭据并验证连通性。' }, 422)
      : undefined));
    renderAssetPage();
    await screen.findByText('No asset records');
    fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
    fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'validation-detail-asset' } });
    fillRequiredAssetFields();
    fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('设备口令上手状态为“待设置凭据”');
    expect(alert.textContent).not.toContain('保存校验失败，请检查填写内容。');
  });

  it('does not prefill credential or community secrets when opening an existing asset', async () => {
    const asset = makeAsset({
      vendor: 'Dell', model: 'R760', site_id: '', rack: '', rack_unit: '', u_height: 1,
      business_ip: '', device_role: '', lifecycle_status: 'staging', platform: 'linux', connection_method: 'ssh',
      snmp_community: 'must-not-prefill', snmp_community_set: true, password: 'must-not-prefill',
      normal_password: 'must-not-prefill', admin_password: 'must-not-prefill', enable_password: 'must-not-prefill',
      web_profiles: [{ id: 'web-1', profile_name: 'BMC', scheme: 'https', port: 443, path: '/', enabled: true, normal_password: 'must-not-prefill', admin_password: 'must-not-prefill' }],
      created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z',
    });
    stubAssetFetch(undefined, { items: [asset], summary: [0, 1] });
    renderAssetPage();
    await screen.findByText('server-01');
    fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
    expect(JSON.parse(screen.getByTestId('secret-values').textContent || 'null')).toEqual(['', '', '', '', '', '', '']);
  });

  it('renders a dedicated Dumb Device column distinguishing dumb_device rows from managed devices', async () => {
    const base = { site_id: '', rack: '', rack_unit: '', created_at: '2026-01-01T00:00:00Z', updated_at: '2026-01-01T00:00:00Z' };
    const dumbAsset = makeAsset({ ...base, id: 'asset-dumb-1', asset_type: 'dumb_device', asset_tag: 'PRN-001', hostname: 'floor3-printer-01', serial_number: 'SN-PRN-001', vendor: 'HP', model: 'LaserJet Pro', device_category: 'printer', device_role: '', management_ip: '10.0.10.25', connection_method: 'icmp_only' });
    const managedAsset = makeAsset({ ...base, id: 'asset-net-1', asset_type: 'network_device', asset_tag: 'SW-001', hostname: 'core-sw-01', serial_number: 'SN-SW-001', vendor: 'Cisco', model: 'C9300', device_category: 'switch', device_role: 'core', management_ip: '10.0.1.1', connection_method: 'ssh' });
    stubAssetFetch(undefined, { items: [dumbAsset, managedAsset], summary: [1, 0] });
    renderAssetPage();
    await screen.findByText('floor3-printer-01');
    const header = screen.getByRole('columnheader', { name: 'Dumb Device' });
    expect(header).toBeTruthy();
    const colIndex = Array.from(header.parentElement!.children).indexOf(header);
    const dumbCell = screen.getByText('floor3-printer-01').closest('tr')!.children[colIndex];
    const managedCell = screen.getByText('core-sw-01').closest('tr')!.children[colIndex];
    expect(dumbCell.textContent).toBe('Yes');
    expect(dumbCell.querySelector('[data-testid="dumb-device-badge"]')).toBeTruthy();
    expect(managedCell.textContent).toBe('No');
    expect(managedCell.querySelector('[data-testid="dumb-device-badge"]')).toBeNull();
  });

  describe('standalone cmdb+dcim payload hygiene (PR10)', () => {
    const disallowedKeys = [
      'snmp_collection_enabled', 'snmp_community', 'community', 'snmp_credential_id',
      'snmp_credential_name', 'snmp_port', 'snmp_optical_power_mode', 'snmp_community_set',
      'username', 'password', 'normal_username', 'normal_password',
      'admin_username', 'admin_password', 'enable_password',
      'credential_id', 'admin_credential_id', 'ssh_algorithm_profile',
      'winrm_enabled', 'winrm_port', 'winrm_auth_mode', 'winrm_tls_mode',
      'winrm_cert_fingerprint', 'web_profiles', 'remote_desktop_profiles',
      'telemetry_config', 'telemetry_enabled', 'auth_model', 'takeover_exempt_reason',
    ];
    const expectNoDisallowedFields = (body: Record<string, unknown>) => {
      for (const key of disallowedKeys) {
        expect(Object.prototype.hasOwnProperty.call(body, key), `unexpected disallowed field "${key}"`).toBe(false);
      }
    };

    beforeEach(() => {
      activeMockModules = ['cmdb', 'dcim'];
    });

    it('creates a standalone asset without IP and omits all disallowed access fields', async () => {
      stubAssetFetch((url, init) => (url === '/api/assets' && init?.method === 'POST' ? response({ ok: true }) : undefined));
      renderAssetPage();
      await screen.findByText('No asset records');
      fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
      fireEvent.change(screen.getByRole('textbox', { name: 'Asset Tag' }), { target: { value: 'SRV-NOIP-001' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => {
        const postCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets' && init?.method === 'POST');
        expect(postCall).toBeDefined();
        const body = parseJsonBody(postCall?.[1]);
        expect(body.asset_tag).toBe('SRV-NOIP-001');
        expect(body.management_ip).toBe('');
        expectNoDisallowedFields(body);
      });
    });

    it('copies a legacy asset with SNMP/credentials without sending any disallowed access fields', async () => {
      const legacyAsset = makeAsset({
        id: 'asset-legacy-snmp', asset_type: 'network_device', asset_tag: 'SW-LEGACY-01',
        hostname: 'legacy-sw-01', management_ip: '', lifecycle_status: 'staging',
        snmp_collection_enabled: true, snmp_community: 'legacy-comm', snmp_port: 161,
        snmp_optical_power_mode: 'on', snmp_credential_id: 'snmp-cred-1',
        normal_username: 'ops', admin_username: 'admin', credential_id: 'cred-1',
        admin_credential_id: 'cred-2', ssh_algorithm_profile: 'legacy_break_glass',
        winrm_enabled: true, winrm_cert_fingerprint: 'AA:BB',
        web_profiles: [{ id: 'wp-1', profile_name: 'Web', scheme: 'https', port: 443, path: '/', enabled: true }],
      });
      stubAssetFetch((url, init) => (url === '/api/assets' && init?.method === 'POST' ? response({ ok: true }) : undefined), { items: [legacyAsset], summary: [1, 0] });
      renderAssetPage();
      await screen.findByText('legacy-sw-01');
      fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
      expect((await screen.findByTestId('ssh-profile')).textContent).toBe('auto');
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => {
        const postCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets' && init?.method === 'POST');
        expect(postCall).toBeDefined();
        const body = parseJsonBody(postCall?.[1]);
        expect(body.management_ip).toBe('');
        expectNoDisallowedFields(body);
      });
    });

    it('updates a standalone asset without sending disallowed access fields even when source asset has them', async () => {
      const legacyAsset = makeAsset({
        id: 'asset-edit-clean', asset_type: 'network_device', asset_tag: 'SW-EDIT-01',
        hostname: 'edit-sw-01', management_ip: '', lifecycle_status: 'staging',
        snmp_collection_enabled: true, snmp_community: 'legacy-comm', credential_id: 'cred-1',
        web_profiles: [{ id: 'wp-1', profile_name: 'Web', scheme: 'https', port: 443, path: '/', enabled: true }],
      });
      stubAssetFetch((url, init) => (url === `/api/assets/${legacyAsset.id}` && init?.method === 'PUT' ? response({ ok: true }) : undefined), { items: [legacyAsset], summary: [1, 0] });
      renderAssetPage();
      await screen.findByText('edit-sw-01');
      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'edit-sw-01-renamed' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => {
        const putCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === `/api/assets/${legacyAsset.id}` && init?.method === 'PUT');
        expect(putCall).toBeDefined();
        const body = parseJsonBody(putCall?.[1]);
        expect(body.hostname).toBe('edit-sw-01-renamed');
        expectNoDisallowedFields(body);
      });
    });

    it('imports a no-IP workbook without injecting ssh/web_profiles or sending disallowed SNMP fields', async () => {
      vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
        {
          'Asset Tag': 'SRV-LEDGER-01',
          Hostname: 'ledger-srv-01',
          'Asset Type': 'server',
          'SNMP Community': 'should-strip',
          'SNMP Port': '161',
          'Normal Password': 'should-strip-password',
        },
      ]);
      stubAssetFetch((url, init) => (url === '/api/assets/import?detailed=true' && init?.method === 'POST'
        ? response({ created: 1, skipped: 0, failed: 0, skipped_items: [], failed_items: [], results: [{ row: 1, status: 'created' }] })
        : undefined));
      renderAssetPage();
      await screen.findByText('No asset records');
      await chooseWorkbook(new File(['workbook'], 'ledger.xlsx'));
      await screen.findByText(/Import done: 1 created/);
      const importCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets/import?detailed=true' && init?.method === 'POST');
      expect(importCall).toBeDefined();
      const rows = parseJsonBody(importCall?.[1]) as unknown as Array<Record<string, unknown>>;
      expect(rows).toHaveLength(1);
      expect(rows[0].asset_tag).toBe('SRV-LEDGER-01');
      expect(Object.prototype.hasOwnProperty.call(rows[0], 'connection_method')).toBe(false);
      expectNoDisallowedFields(rows[0]);
      expect(screen.getByRole('alert').textContent).not.toMatch(/SNMP Community\/Profile/i);
    });
  });

  describe('rack placement sync and rack_unit display (Bugs 5 & 9)', () => {
    it('formats rack_unit values without double-prefixing U', async () => {
      window.localStorage.removeItem('netops:assets:columns:v1');
      const assets = [
        makeAsset({ id: 'u-prefixed', asset_tag: 'TAG-1', hostname: 'host-u37', rack: 'R1', rack_unit: 'U37' }),
        makeAsset({ id: 'u-range', asset_tag: 'TAG-2', hostname: 'host-range', rack: 'R1', rack_unit: 'U37-U38' }),
        makeAsset({ id: 'u-multi', asset_tag: 'TAG-3', hostname: 'host-multi', rack: '2处', rack_unit: '2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34' }),
        makeAsset({ id: 'u-legacy', asset_tag: 'TAG-4', hostname: 'host-legacy', rack: 'R1', rack_unit: '12' }),
        makeAsset({ id: 'u-legacy-range', asset_tag: 'TAG-5', hostname: 'host-legacy-range', rack: 'R1', rack_unit: '12-13' }),
        makeAsset({ id: 'u-side', asset_tag: 'TAG-6', hostname: 'host-front', rack: 'R1', rack_unit: 'front' }),
        makeAsset({ id: 'u-empty', asset_tag: 'TAG-7', hostname: 'host-empty', rack: 'R1', rack_unit: '' }),
      ];
      stubAssetFetch(undefined, { items: assets, summary: [0, assets.length] });
      renderAssetPage();
      await screen.findByText('host-u37');
      fireEvent.click(screen.getByRole('button', { name: 'Columns' }));
      fireEvent.click(screen.getByRole('checkbox', { name: 'Rack U' }));
      fireEvent.click(screen.getByRole('button', { name: 'Apply' }));
      expect(await screen.findByText('U37')).toBeTruthy();
      expect(screen.queryByText('UU37')).toBeNull();
      expect(screen.getByText('U37-U38')).toBeTruthy();
      expect(screen.queryByText('UU37-U38')).toBeNull();
      expect(screen.getByText('2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34')).toBeTruthy();
      expect(screen.getByText('U12')).toBeTruthy();
      expect(screen.getByText('U12-13')).toBeTruthy();
      expect(screen.getByText('front')).toBeTruthy();
    });

    it('sends planned_start_u: null when cleared and updated rack/rack_id when changed', async () => {
      const asset = makeAsset({
        id: 'asset-placement-1', asset_tag: 'SRV-PLC-1', hostname: 'plc-host-1',
        site_id: 'site-1', rack: 'A-01', rack_id: 'rack-1', rack_unit: 'U10', planned_start_u: 10,
      });
      const puts: Array<Record<string, unknown>> = [];
      stubAssetFetch((url, init) => {
        if (url === `/api/assets/${asset.id}` && init?.method === 'PUT') {
          puts.push(parseJsonBody(init));
          return response({ ok: true });
        }
        return undefined;
      }, { items: [asset], summary: [0, 1] });
      renderAssetPage();
      await screen.findByText('plc-host-1');

      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Planned Start U' }), { target: { value: '' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(puts).toHaveLength(1));
      expect(puts[0]).toMatchObject({ planned_start_u: null });
      expect(Object.prototype.hasOwnProperty.call(puts[0], 'rack')).toBe(false);
      expect(Object.prototype.hasOwnProperty.call(puts[0], 'rack_id')).toBe(false);

      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack' }), { target: { value: 'B-02' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack ID' }), { target: { value: 'rack-2' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(puts).toHaveLength(2));
      expect(puts[1]).toMatchObject({ rack: 'B-02', rack_id: 'rack-2' });

      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack' }), { target: { value: 'C-03' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack ID' }), { target: { value: '' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(puts).toHaveLength(3));
      expect(puts[2]).toMatchObject({ rack: 'C-03', rack_id: null });
    });

    it('saves non-placement edits on multi-placed assets without touching rack fields', async () => {
      const multiAsset = makeAsset({
        id: 'asset-multi-1', asset_tag: 'SW-MULTI-1', hostname: 'stack-sw-01',
        site_id: 'site-1', rack: 'WXTJY-08F-42U', rack_id: null,
        rack_unit: '2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34',
        rack_location_status: 'multi_placed', planned_start_u: null,
      });
      const puts: Array<Record<string, unknown>> = [];
      stubAssetFetch((url, init) => {
        if (url === `/api/assets/${multiAsset.id}` && init?.method === 'PUT') {
          puts.push(parseJsonBody(init));
          return response({ ok: true });
        }
        return undefined;
      }, { items: [multiAsset], summary: [0, 1] });
      renderAssetPage();
      await screen.findByText('stack-sw-01');
      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'stack-sw-01-renamed' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(puts).toHaveLength(1));
      expect(puts[0]).toEqual({ hostname: 'stack-sw-01-renamed' });
    });

    it('strips rack_id and all DCIM placement fields when dcim module is disabled', async () => {
      activeMockModules = ['cmdb'];
      const dcimKeys = [
        'rack', 'rack_unit', 'rack_id', 'rack_position', 'rack_mount_kind',
        'rack_height_u', 'rack_placement_status', 'rack_placement_source',
        'rack_dimension_status', 'rack_location_note', 'rack_model_key', 'planned_start_u',
      ];
      const existing = makeAsset({
        id: 'asset-ledger-edit', asset_tag: 'SRV-L-1', hostname: 'ledger-edit-1',
        management_ip: '', rack: 'A-01', rack_id: 'rack-1', rack_unit: 'U12', planned_start_u: 12,
      });
      stubAssetFetch((url, init) => {
        if (url === '/api/assets' && init?.method === 'POST') return response({ ok: true });
        if (url === `/api/assets/${existing.id}` && init?.method === 'PUT') return response({ ok: true });
        return undefined;
      }, { items: [existing], summary: [0, 1] });
      renderAssetPage();
      await screen.findByText('ledger-edit-1');

      fireEvent.click(screen.getAllByRole('button', { name: 'New' })[0]);
      fireEvent.change(screen.getByRole('textbox', { name: 'Asset Tag' }), { target: { value: 'SRV-L-NEW' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack' }), { target: { value: 'A-01' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack ID' }), { target: { value: 'rack-1' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Planned Start U' }), { target: { value: '5' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => {
        const postCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets' && init?.method === 'POST');
        expect(postCall).toBeDefined();
        const body = parseJsonBody(postCall?.[1]);
        for (const key of dcimKeys) {
          expect(Object.prototype.hasOwnProperty.call(body, key), `unexpected DCIM field "${key}"`).toBe(false);
        }
        expect(Object.prototype.hasOwnProperty.call(body, 'snmp_collection_enabled')).toBe(false);
      });

      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack' }), { target: { value: 'B-02' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Rack ID' }), { target: { value: 'rack-2' } });
      fireEvent.change(screen.getByRole('textbox', { name: 'Hostname' }), { target: { value: 'ledger-edit-1b' } });
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => {
        const putCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === `/api/assets/${existing.id}` && init?.method === 'PUT');
        expect(putCall).toBeDefined();
        const body = parseJsonBody(putCall?.[1]);
        expect(body.hostname).toBe('ledger-edit-1b');
        for (const key of dcimKeys) {
          expect(Object.prototype.hasOwnProperty.call(body, key), `unexpected DCIM field "${key}"`).toBe(false);
        }
      });
    });

    it('disambiguates same-named racks by site_id and rack_id in real AssetModal validate-u calls', async () => {
      const { AssetModal: RealAssetModal } = await vi.importActual<typeof import('./components/AssetModal')>('./components/AssetModal');
      const validateUrls: string[] = [];
      stubFetchRoutes(async (url) => {
        if (url === '/api/racks') {
          return response({
            success: true,
            data: [
              { id: 'rack-site-1', name: 'A-01', site_id: 'site-1' },
              { id: 'rack-site-2', name: 'A-01', site_id: 'site-2' },
            ],
          });
        }
        if (url === '/api/cmdb/sites') {
          return response({
            success: true,
            data: [
              { id: 'site-1', site_name: 'Site One', site_code: 'S1' },
              { id: 'site-2', site_name: 'Site Two', site_code: 'S2' },
            ],
          });
        }
        if (url === '/api/credentials') return response({ success: true, data: [] });
        if (url.startsWith('/api/racks/validate-u?')) {
          validateUrls.push(url);
          return response({ success: true });
        }
        return response({});
      });

      const Harness: React.FC = () => {
        const [form, setForm] = React.useState<any>({
          asset_type: 'server', asset_tag: 'SRV-SITE-2', serial_number: '', vendor: 'Dell', model: 'R760',
          hostname: 's2-host', site_id: '', rack: '', rack_id: '', rack_unit: '', u_height: '2', planned_start_u: '',
          management_ip: '192.0.2.50', business_ip: '', mac_address: '', physical_location: '', device_role: '',
          vlan: '', uplink_switch: '', uplink_port: '', status: 'active', lifecycle_status: 'staging',
          asset_origin: 'new', takeover_exempt_reason: '', purchase_date: '', warranty_expiry: '', department: '',
          notes: '', platform: 'linux', connection_method: 'ssh', ssh_algorithm_profile: 'auto',
          username: '', password: '', normal_username: '', normal_password: '', admin_username: '', admin_password: '',
          enable_password: '', auth_model: 'dual', snmp_community: '', snmp_community_set: false, snmp_port: '161',
          snmp_collection_enabled: false, snmp_optical_power_mode: 'auto', management_port: '22',
          winrm_enabled: false, winrm_port: '5986', winrm_auth_mode: 'ntlm', winrm_tls_mode: 'pin_fingerprint',
          winrm_cert_fingerprint: '', device_category: '', function: '', zone: 'Unknown', power_watts: '',
          credential_id: '', admin_credential_id: '', snmp_credential_id: '', tag_ids: [], web_profiles: [],
        });
        return (
          <RealAssetModal
            isOpen
            onClose={() => {}}
            isEditMode={false}
            editingAsset={null}
            form={form}
            setForm={setForm}
            saving={false}
            modalError={null}
            setModalError={() => {}}
            showEnableSecret={false}
            setShowEnableSecret={() => {}}
            showProductionConfirm={false}
            setShowProductionConfirm={() => {}}
            handleSave={() => {}}
            doSave={() => {}}
            language="zh"
            setFeedbackMsg={() => {}}
            allTags={[]}
          />
        );
      };

      render(<Harness />);
      fireEvent.click(screen.getByRole('button', { name: /更多信息（选填）/ }));
      await screen.findByRole('option', { name: 'Site Two' });
      fireEvent.change(screen.getByTitle('站点'), { target: { value: 'site-2' } });
      fireEvent.change(screen.getByLabelText('机柜'), { target: { value: 'A-01' } });
      fireEvent.change(screen.getByLabelText('计划起始U(选填)'), { target: { value: '10' } });

      await waitFor(() => {
        expect(validateUrls.length).toBeGreaterThan(0);
        const latest = new URL(validateUrls[validateUrls.length - 1], 'http://localhost');
        expect(latest.searchParams.get('rack')).toBe('A-01');
        expect(latest.searchParams.get('site_id')).toBe('site-2');
        expect(latest.searchParams.get('rack_id')).toBe('rack-site-2');
        expect(latest.searchParams.get('start_u')).toBe('10');
        expect(latest.searchParams.get('u_height')).toBe('2');
      });

      fireEvent.change(screen.getByTitle('站点'), { target: { value: 'site-1' } });
      expect((screen.getByLabelText('机柜') as HTMLInputElement).value).toBe('');
    });

    it('maps HTTP 409 RACK_NOT_UNIQUE from validate-u to a clear site-selection prompt in real AssetModal', async () => {
      const { AssetModal: RealAssetModal } = await vi.importActual<typeof import('./components/AssetModal')>('./components/AssetModal');
      const validateUrls: string[] = [];
      stubFetchRoutes(async (url) => {
        if (url === '/api/racks') {
          return response({
            success: true,
            data: [
              { id: 'rack-site-1', name: 'A-01', site_id: 'site-1' },
              { id: 'rack-site-2', name: 'A-01', site_id: 'site-2' },
            ],
          });
        }
        if (url === '/api/cmdb/sites') {
          return response({
            success: true,
            data: [
              { id: 'site-1', site_name: 'Site One', site_code: 'S1' },
              { id: 'site-2', site_name: 'Site Two', site_code: 'S2' },
            ],
          });
        }
        if (url === '/api/credentials') return response({ success: true, data: [] });
        if (url.startsWith('/api/racks/validate-u?')) {
          validateUrls.push(url);
          return response({ error: { code: 'RACK_NOT_UNIQUE', message: 'Multiple racks share name A-01' } }, 409);
        }
        return response({});
      });

      const Harness: React.FC = () => {
        const [form, setForm] = React.useState<any>({
          asset_type: 'server', asset_tag: 'SRV-AMB', serial_number: '', vendor: 'Dell', model: 'R760',
          hostname: 'amb-host', site_id: '', rack: '', rack_id: '', rack_unit: '', u_height: '1', planned_start_u: '',
          management_ip: '192.0.2.55', business_ip: '', mac_address: '', physical_location: '', device_role: '',
          vlan: '', uplink_switch: '', uplink_port: '', status: 'active', lifecycle_status: 'staging',
          asset_origin: 'new', takeover_exempt_reason: '', purchase_date: '', warranty_expiry: '', department: '',
          notes: '', platform: 'linux', connection_method: 'ssh', ssh_algorithm_profile: 'auto',
          username: '', password: '', normal_username: '', normal_password: '', admin_username: '', admin_password: '',
          enable_password: '', auth_model: 'dual', snmp_community: '', snmp_community_set: false, snmp_port: '161',
          snmp_collection_enabled: false, snmp_optical_power_mode: 'auto', management_port: '22',
          winrm_enabled: false, winrm_port: '5986', winrm_auth_mode: 'ntlm', winrm_tls_mode: 'pin_fingerprint',
          winrm_cert_fingerprint: '', device_category: '', function: '', zone: 'Unknown', power_watts: '',
          credential_id: '', admin_credential_id: '', snmp_credential_id: '', tag_ids: [], web_profiles: [],
        });
        return (
          <RealAssetModal
            isOpen
            onClose={() => {}}
            isEditMode={false}
            editingAsset={null}
            form={form}
            setForm={setForm}
            saving={false}
            modalError={null}
            setModalError={() => {}}
            showEnableSecret={false}
            setShowEnableSecret={() => {}}
            showProductionConfirm={false}
            setShowProductionConfirm={() => {}}
            handleSave={() => {}}
            doSave={() => {}}
            language="zh"
            setFeedbackMsg={() => {}}
            allTags={[]}
          />
        );
      };

      render(<Harness />);
      fireEvent.click(screen.getByRole('button', { name: /更多信息（选填）/ }));
      await screen.findByRole('option', { name: 'Site Two' });
      fireEvent.change(screen.getByLabelText('机柜'), { target: { value: 'A-01' } });
      fireEvent.change(screen.getByLabelText('计划起始U(选填)'), { target: { value: '10' } });

      await screen.findByText('存在多个同名机柜，请先选择站点后再校验机柜位置。');
      const latest = new URL(validateUrls[validateUrls.length - 1], 'http://localhost');
      expect(latest.searchParams.get('rack')).toBe('A-01');
      expect(latest.searchParams.get('site_id')).toBeNull();
      expect(latest.searchParams.get('rack_id')).toBeNull();
    });

    it('disables single-rack and start-U inputs and skips validate-u for multi-placed assets in real AssetModal', async () => {
      const { AssetModal: RealAssetModal } = await vi.importActual<typeof import('./components/AssetModal')>('./components/AssetModal');
      const validateUrls: string[] = [];
      stubFetchRoutes(async (url) => {
        if (url === '/api/racks') return response({ success: true, data: [{ id: 'rack-1', name: 'WXTJY-08F-42U', site_id: 'site-1' }] });
        if (url === '/api/cmdb/sites') return response({ success: true, data: [{ id: 'site-1', site_name: 'Site One', site_code: 'S1' }] });
        if (url === '/api/credentials') return response({ success: true, data: [] });
        if (url.startsWith('/api/racks/validate-u?')) {
          validateUrls.push(url);
          return response({ success: false, reason: 'should not be called' });
        }
        return response({});
      });

      const editingAsset = makeAsset({
        id: 'asset-multi-modal', asset_tag: 'SW-M-1', hostname: 'sw-multi',
        site_id: 'site-1', rack: 'WXTJY-08F-42U', rack_id: null,
        rack_unit: '2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34',
        rack_location_status: 'multi_placed', u_height: 1, planned_start_u: 37,
      }) as any;

      const Harness: React.FC = () => {
        const [form, setForm] = React.useState<any>({
          asset_type: 'network_device', asset_tag: 'SW-M-1', serial_number: '', vendor: 'H3C', model: 'S6850',
          hostname: 'sw-multi', site_id: 'site-2', rack: 'WXTJY-08F-42U', rack_id: '',
          rack_unit: editingAsset.rack_unit, u_height: '1', planned_start_u: '38',
          management_ip: '192.0.2.60', business_ip: '', mac_address: '', physical_location: '', device_role: '',
          vlan: '', uplink_switch: '', uplink_port: '', status: 'active', lifecycle_status: 'production',
          asset_origin: 'legacy', takeover_exempt_reason: '', purchase_date: '', warranty_expiry: '', department: '',
          notes: '', platform: 'h3c_comware', connection_method: 'ssh', ssh_algorithm_profile: 'auto',
          username: '', password: '', normal_username: '', normal_password: '', admin_username: '', admin_password: '',
          enable_password: '', auth_model: 'dual', snmp_community: '', snmp_community_set: false, snmp_port: '161',
          snmp_collection_enabled: false, snmp_optical_power_mode: 'auto', management_port: '22',
          winrm_enabled: false, winrm_port: '5986', winrm_auth_mode: 'ntlm', winrm_tls_mode: 'pin_fingerprint',
          winrm_cert_fingerprint: '', device_category: '', function: '', zone: 'Unknown', power_watts: '',
          credential_id: '', admin_credential_id: '', snmp_credential_id: '', tag_ids: [], web_profiles: [],
        });
        return (
          <RealAssetModal
            isOpen
            onClose={() => {}}
            isEditMode
            editingAsset={editingAsset}
            form={form}
            setForm={setForm}
            saving={false}
            modalError={null}
            setModalError={() => {}}
            showEnableSecret={false}
            setShowEnableSecret={() => {}}
            showProductionConfirm={false}
            setShowProductionConfirm={() => {}}
            handleSave={() => {}}
            doSave={() => {}}
            language="zh"
            setFeedbackMsg={() => {}}
            allTags={[]}
          />
        );
      };

      render(<Harness />);
      await screen.findByText('多机位/堆叠资产请在 DCIM 机柜视图或堆叠成员中调整机位');
      expect((screen.getByLabelText('机柜') as HTMLInputElement).disabled).toBe(true);
      expect((screen.getByLabelText('计划起始U(选填)') as HTMLInputElement).disabled).toBe(true);
      await new Promise(resolve => setTimeout(resolve, 400));
      expect(validateUrls).toHaveLength(0);
    });
  });

  describe('core UI bug fixes and frontend performance', () => {
    it('preserves web_profiles target_host in edit/copy modes and sends updates on save', async () => {
      const asset = makeAsset({
        id: 'asset-web-target', asset_tag: 'SRV-WEB-1', hostname: 'web-target-srv',
        web_profiles: [{
          id: 'wp-1', profile_name: 'BMC', target_host: 'bmc-1.example.com',
          scheme: 'https', port: 443, path: '/login', enabled: true, credential_mode: 'inherit_asset',
        }],
      });
      const puts: Array<Record<string, unknown>> = [];
      stubAssetFetch((url, init) => {
        if (url === `/api/assets/${asset.id}` && init?.method === 'PUT') {
          puts.push(parseJsonBody(init));
          return response({ ok: true });
        }
        return undefined;
      }, { items: [asset], summary: [0, 1] });
      renderAssetPage();
      await screen.findByText('web-target-srv');

      fireEvent.click(screen.getByRole('button', { name: 'Copy' }));
      const copyProfiles = JSON.parse(screen.getByTestId('web-profiles').textContent || '[]');
      expect(copyProfiles[0].target_host).toBe('bmc-1.example.com');
      fireEvent.keyDown(document, { key: 'Escape' });

      fireEvent.click(screen.getByRole('button', { name: 'Edit' }));
      const editProfiles = JSON.parse(screen.getByTestId('web-profiles').textContent || '[]');
      expect(editProfiles[0].target_host).toBe('bmc-1.example.com');
      fireEvent.click(screen.getByRole('button', { name: 'Update web target host' }));
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
      await waitFor(() => expect(puts).toHaveLength(1));
      expect((puts[0].web_profiles as Array<Record<string, unknown>>)[0].target_host).toBe('bmc-2.example.com');
    });

    it('clears selectedIds on page/filter change and evaluates select-all against displayed rows', async () => {
      const page1 = [makeAsset({ id: 'p1-a', hostname: 'p1-host-a' }), makeAsset({ id: 'p1-b', hostname: 'p1-host-b' })];
      const page2 = [makeAsset({ id: 'p2-a', hostname: 'p2-host-a' })];
      stubAssetFetch((url, _init, parsed) => {
        if (url.startsWith('/api/assets?')) {
          return response({ items: parsed.searchParams.get('page') === '2' ? page2 : page1, total: 11 });
        }
        return undefined;
      }, { summary: [0, 11] });
      renderAssetPage();
      await screen.findByText('p1-host-a');

      const checkboxes = () => screen.getAllByRole('checkbox') as HTMLInputElement[];
      fireEvent.click(checkboxes()[1]);
      expect(screen.getByText('1 selected')).toBeTruthy();
      expect(checkboxes()[0].checked).toBe(false);
      fireEvent.click(checkboxes()[0]);
      expect(checkboxes()[0].checked).toBe(true);
      expect(screen.getByText('2 selected')).toBeTruthy();

      fireEvent.click(screen.getByTitle('Next page'));
      await screen.findByText('p2-host-a');
      expect(screen.queryByText(/selected/)).toBeNull();
      expect(checkboxes()[0].checked).toBe(false);

      fireEvent.click(checkboxes()[1]);
      expect(screen.getByText('1 selected')).toBeTruthy();
      fireEvent.change(screen.getByTitle('Type'), { target: { value: 'server' } });
      await waitFor(() => expect(screen.queryByText(/selected/)).toBeNull());
    });

    it('includes dumb_device in All Assets totalCount when summary.total is omitted', async () => {
      stubAssetFetch((url) => {
        if (url === '/api/assets/summary') {
          return response({
            by_type: { network_device: 2, server: 3, dumb_device: 4 },
            by_status: {},
            by_severity: { critical: 0, major: 0, warning: 0, healthy: 5 },
            by_vendor: {}, by_site: {}, by_department: {}, warranty_expiring_soon: 0,
          });
        }
        return undefined;
      }, { items: [] });
      renderAssetPage();
      const allCard = await screen.findByRole('button', { name: /All Assets/ });
      await waitFor(() => expect(allCard.textContent).toContain('9'));
    });

    it('steps back from an empty last page when total > 0', async () => {
      const page1Item = makeAsset({ id: 'only-item', hostname: 'back-to-page-1' });
      const requestedPages: string[] = [];
      let page2Empty = false;
      stubAssetFetch((url, _init, parsed) => {
        if (url.startsWith('/api/assets?')) {
          const reqPage = parsed.searchParams.get('page') || '1';
          requestedPages.push(reqPage);
          if (reqPage === '2') {
            return page2Empty
              ? response({ items: [], total: 1 })
              : response({ items: [makeAsset({ id: 'p2-last', hostname: 'last-page-item' })], total: 11 });
          }
          return response({ items: [page1Item], total: page2Empty ? 1 : 11 });
        }
        return undefined;
      }, { summary: [0, 11] });
      renderAssetPage();
      await screen.findByText('back-to-page-1');
      fireEvent.click(screen.getByTitle('Next page'));
      await screen.findByText('last-page-item');

      page2Empty = true;
      fireEvent.click(screen.getByRole('button', { name: 'Refresh assets' }));
      await screen.findByText('back-to-page-1');
      expect(requestedPages[requestedPages.length - 1]).toBe('1');
    });

    it('gates action buttons by Viewer and Operator roles and hides monitoring status options when disabled', async () => {
      const netAsset = makeAsset({ id: 'role-net-1', asset_type: 'network_device', hostname: 'role-sw-01' });
      stubAssetFetch(undefined, { items: [netAsset], summary: [1, 0] });

      const viewer = renderAssetPage({ role: 'Viewer' });
      await screen.findByText('role-sw-01');
      expect(screen.queryByRole('button', { name: 'New' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Download template' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Import assets' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Import stack members' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Stack members' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Copy' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Edit' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
      fireEvent.click(screen.getAllByRole('checkbox')[1]);
      expect(screen.queryByRole('button', { name: 'Delete selected' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Takeover' })).toBeNull();
      viewer.unmount();

      activeMockModules = ['cmdb', 'dcim', 'pam'];
      renderAssetPage({ role: 'Operator' });
      await screen.findByText('role-sw-01');
      expect(screen.getByRole('button', { name: 'New' })).toBeTruthy();
      expect(screen.getByRole('button', { name: 'Edit' })).toBeTruthy();
      expect(screen.getByRole('button', { name: 'Copy' })).toBeTruthy();
      expect(screen.queryByRole('button', { name: 'Delete' })).toBeNull();
      fireEvent.click(screen.getAllByRole('checkbox')[1]);
      expect(screen.queryByRole('button', { name: 'Delete selected' })).toBeNull();
      expect(screen.queryByRole('button', { name: 'Takeover' })).toBeNull();
      const statusOptions = Array.from((screen.getByTitle('Status') as HTMLSelectElement).options).map(o => o.value);
      expect(statusOptions).not.toContain('online');
      expect(statusOptions).not.toContain('offline');
      expect(statusOptions).not.toContain('pending');
    });

    it('strips DCIM fields and skips missing-rack validation modal on import when dcim is disabled', async () => {
      activeMockModules = ['cmdb'];
      vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
        {
          'Asset Tag': 'SRV-NODCIM-1', Hostname: 'no-dcim-srv', 'Asset Type': 'server',
          Rack: 'MISSING-RACK-99', 'Rack Unit': '12', 'Planned Start U': '12',
        },
      ]);
      stubAssetFetch((url, init) => (url === '/api/assets/import?detailed=true' && init?.method === 'POST'
        ? response({ created: 1, skipped: 0, failed: 0, results: [{ row: 1, status: 'created' }] })
        : undefined));
      renderAssetPage();
      await screen.findByText('No asset records');
      await chooseWorkbook(new File(['workbook'], 'nodcim.xlsx'));
      await screen.findByText(/Import done: 1 created/);
      expect(screen.queryByTestId('import-validation-modal')).toBeNull();
      const importCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets/import?detailed=true' && init?.method === 'POST');
      const rows = parseJsonBody(importCall?.[1]) as unknown as Array<Record<string, unknown>>;
      expect(rows[0].rack).toBeUndefined();
      expect(rows[0].rack_unit).toBeUndefined();
      expect(rows[0].rack_id).toBeUndefined();
      expect(rows[0].planned_start_u).toBeUndefined();
    });

    it('parses dumb_device aliases in Excel import and skips network vendor/platform/role/category checks', async () => {
      vi.mocked(XLSX.utils.sheet_to_json).mockReturnValue([
        { 'Asset Tag': 'DMB-1', Hostname: 'printer-1', 'Asset Type': 'dumb_device', 'Mgmt IP': '192.0.2.101', Vendor: 'HP', Platform: 'custom_printer', 'Device Role': 'peripheral', 'Device Category': 'printer' },
        { 'Asset Tag': 'DMB-2', Hostname: 'camera-1', 'Asset Type': 'dumb', 'Mgmt IP': '192.0.2.102', Vendor: 'Hikvision', 'Device Category': 'camera' },
        { 'Asset Tag': 'DMB-3', Hostname: 'nvr-1', 'Asset Type': '哑终端', 'Mgmt IP': '192.0.2.103', Vendor: 'Dahua', 'Device Category': 'nvr' },
        { 'Asset Tag': 'DMB-4', Hostname: 'hub-1', 'Asset Type': '非网管', 'Mgmt IP': '192.0.2.104', Vendor: 'TP-Link', 'Device Category': 'unmanaged_switch' },
      ]);
      stubAssetFetch((url, init) => (url === '/api/assets/import?detailed=true' && init?.method === 'POST'
        ? response({ created: 4, skipped: 0, failed: 0, results: [1, 2, 3, 4].map(row => ({ row, status: 'created' })) })
        : undefined));
      renderAssetPage();
      await screen.findByText('No asset records');
      await chooseWorkbook(new File(['workbook'], 'dumb.xlsx'));
      await screen.findByText(/Import done: 4 created/);
      const importCall = vi.mocked(fetch).mock.calls.find(([input, init]) => String(input) === '/api/assets/import?detailed=true' && init?.method === 'POST');
      const rows = parseJsonBody(importCall?.[1]) as unknown as Array<Record<string, unknown>>;
      expect(rows.map(r => r.asset_type)).toEqual(['dumb_device', 'dumb_device', 'dumb_device', 'dumb_device']);
    });

    it('shows the English empty-filter subtitle when filters match no assets', async () => {
      stubAssetFetch();
      renderAssetPage();
      await screen.findByText('No asset records');
      fireEvent.change(screen.getByTitle('Type'), { target: { value: 'server' } });
      await screen.findByText('No assets match the filters');
      expect(screen.getByText('Try resetting the filters or switching the severity category')).toBeTruthy();
    });

    it('debounces search by 250ms, clears immediately, and fires one fetch when filtering from page 2', async () => {
      const listUrls: string[] = [];
      stubAssetFetch((url) => {
        if (url.startsWith('/api/assets?')) {
          listUrls.push(url);
          return response({ items: [makeAsset({ id: 'a1', hostname: 'host-a1' })], total: 11 });
        }
        return undefined;
      }, { summary: [0, 11] });
      renderAssetPage();
      await screen.findByText('host-a1');
      fireEvent.click(screen.getByTitle('Next page'));
      await waitFor(() => expect(listUrls.some(u => u.includes('page=2'))).toBe(true));

      const beforeFilter = listUrls.length;
      fireEvent.change(screen.getByTitle('Type'), { target: { value: 'server' } });
      await waitFor(() => expect(listUrls.length).toBe(beforeFilter + 1));
      expect(listUrls[listUrls.length - 1]).toContain('page=1');
      expect(listUrls[listUrls.length - 1]).toContain('asset_type=server');

      vi.useFakeTimers({ shouldAdvanceTime: true });
      try {
        const beforeSearch = listUrls.length;
        const input = screen.getByLabelText('Search IP, hostname, asset tag, or serial');
        fireEvent.change(input, { target: { value: 'co' } });
        fireEvent.change(input, { target: { value: 'core' } });
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        expect(listUrls.length).toBe(beforeSearch);
        await act(async () => { await vi.advanceTimersByTimeAsync(150); });
        await waitFor(() => expect(listUrls.length).toBe(beforeSearch + 1));
        expect(listUrls[listUrls.length - 1]).toContain('q=core');
        expect(listUrls[listUrls.length - 1]).toContain('page=1');

        const beforeClear = listUrls.length;
        fireEvent.change(input, { target: { value: '' } });
        await waitFor(() => expect(listUrls.length).toBe(beforeClear + 1));
        expect(listUrls[listUrls.length - 1]).not.toContain('q=');
      } finally {
        vi.useRealTimers();
      }
    });

    it('reuses non-empty initialSites and initialRacks in real AssetModal until Retry is clicked', async () => {
      const { AssetModal: RealAssetModal } = await vi.importActual<typeof import('./components/AssetModal')>('./components/AssetModal');
      const requested: string[] = [];
      stubFetchRoutes(async (url) => {
        requested.push(url);
        if (url === '/api/racks') return response({ success: true, data: [{ id: 'rack-fresh', name: 'B-02', site_id: 'site-1' }] });
        if (url === '/api/cmdb/sites') return response({ success: true, data: [{ id: 'site-1', site_name: 'Site One', site_code: 'S1' }] });
        if (url === '/api/credentials') return response({ success: false }, 500);
        return response({});
      });
      const initialSites = [{ id: 'site-1', site_name: 'Cached Site', site_code: 'CS1' }];
      const initialRacks = [{ id: 'rack-cached', name: 'C-01', site_id: 'site-1' }];
      const Harness: React.FC = () => {
        const [form, setForm] = React.useState<any>({
          asset_type: 'server', asset_tag: 'SRV-CACHE', hostname: 'cache-host', management_ip: '192.0.2.70',
          site_id: 'site-1', rack: '', rack_id: '', rack_unit: '', u_height: '1', planned_start_u: '',
          platform: 'linux', connection_method: 'ssh', ssh_algorithm_profile: 'auto', status: 'active',
          lifecycle_status: 'staging', asset_origin: 'new', tag_ids: [], web_profiles: [],
        });
        return (
          <RealAssetModal
            isOpen onClose={() => {}} isEditMode={false} editingAsset={null}
            form={form} setForm={setForm} saving={false} modalError={null} setModalError={() => {}}
            showEnableSecret={false} setShowEnableSecret={() => {}} showProductionConfirm={false}
            setShowProductionConfirm={() => {}} handleSave={() => {}} doSave={() => {}}
            language="en" setFeedbackMsg={() => {}} allTags={[]}
            initialSites={initialSites} initialRacks={initialRacks}
          />
        );
      };
      render(<Harness />);
      await screen.findByRole('button', { name: 'Retry options' });
      expect(requested.filter(u => u === '/api/cmdb/sites')).toHaveLength(0);
      expect(requested.filter(u => u === '/api/racks')).toHaveLength(0);
      expect(requested.filter(u => u === '/api/credentials')).toHaveLength(1);
      fireEvent.click(screen.getByRole('button', { name: /More details/ }));
      expect(screen.getByRole('option', { name: 'Cached Site' })).toBeTruthy();

      fireEvent.click(screen.getByRole('button', { name: 'Retry options' }));
      await waitFor(() => {
        expect(requested.filter(u => u === '/api/cmdb/sites')).toHaveLength(1);
        expect(requested.filter(u => u === '/api/racks')).toHaveLength(1);
        expect(requested.filter(u => u === '/api/credentials')).toHaveLength(2);
      });
    });
  });
});
