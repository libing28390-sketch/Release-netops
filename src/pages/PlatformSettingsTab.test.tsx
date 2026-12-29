import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import PlatformSettingsTab from './PlatformSettingsTab';

const jsonResponse = (payload: unknown, ok = true, status = 200) =>
  ({ ok, status, headers: new Headers(), json: vi.fn().mockResolvedValue(payload) }) as unknown as Response;

const officialTemplate = {
  id: 'tpl-official-1',
  name: 'Official SNMP',
  type: 'Jinja2' as const,
  category: 'snmp',
  vendor: 'Cisco',
  platform_family: 'cisco_iosxe',
  source_type: 'official',
  is_official: true,
  current_version: '1.0',
  content: 'snmp-server community {{ snmp_secret }} RO\nhostname {{ site_name }}',
  lastUsed: '2026-10-07T00:00:00Z',
};

const officialDetail = {
  ...officialTemplate,
  variable_schema: [
    { name: 'site_name', label: 'Site Name', type: 'string', required: true },
    { name: 'snmp_secret', label: 'SNMP Secret', type: 'password', required: true, is_secret: true },
  ],
  example_values: { site_name: 'core-1', snmp_secret: 'SuperSecret123' },
  quality: { score: 95, checks: {} },
  is_favorite: false,
  variable_count: 2,
  versions: [{ id: 'v1', version: '1.0' }],
  version: {
    version: '1.0',
    source: officialTemplate.content,
    variable_schema: [
      { name: 'site_name', label: 'Site Name', type: 'string', required: true },
      { name: 'snmp_secret', label: 'SNMP Secret', type: 'password', required: true, is_secret: true },
    ],
    example_values: { site_name: 'core-1', snmp_secret: 'SuperSecret123' },
  },
};

const makeProps = () => ({
  t: (k: string) => k,
  language: 'en',
  sectionHeaderRowClass: '',
  configTemplates: [officialTemplate],
  configVariableKeys: [],
  configMissingVariables: [],
  configScopedDevices: [],
  configScopedOnlineCount: 0,
  configReadinessScore: 100,
  configValidationIssues: [],
  configValidationWarnings: [],
  configWorkspaceView: 'source' as const,
  selectedTemplateId: officialTemplate.id,
  selectedConfigTemplate: officialTemplate,
  globalVars: [],
  editorContent: '',
  configRenderedPreview: '',
  configScopePlatform: 'all',
  configScopeRole: 'all',
  configScopeSite: 'all',
  configPlatformOptions: [],
  configRoleOptions: [],
  configSiteOptions: [],
  extractVars: () => [],
  getPlatformLabel: (p: string) => p,
  onImportVars: vi.fn(),
  onCreateTemplate: vi.fn(),
  onSelectTemplateIdChange: vi.fn(),
  onAddVar: vi.fn(),
  onDeleteVar: vi.fn(),
  onSelectedTemplateNameChange: vi.fn(),
  onSelectedTemplateVendorChange: vi.fn(),
  onSelectedTemplateTypeChange: vi.fn(),
  onDiscardChanges: vi.fn(),
  onConfigWorkspaceViewChange: vi.fn(),
  onValidate: vi.fn(),
  onSaveTemplate: vi.fn(),
  onCreateScenarioDraft: vi.fn(),
  onSendToAutomation: vi.fn(),
  onEditorContentChange: vi.fn(),
  onConfigScopePlatformChange: vi.fn(),
  onConfigScopeRoleChange: vi.fn(),
  onConfigScopeSiteChange: vi.fn(),
  showToast: vi.fn(),
});

describe('PlatformSettingsTab security & fail-closed behavior', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.stubGlobal('fetch', vi.fn());
  });
  afterEach(() => {
    cleanup();
    localStorage.clear();
    vi.unstubAllGlobals();
  });

  it('strips secrets from localStorage drafts, keeps official source read-only, and fails closed on render errors', async () => {
    let renderCalls = 0;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith('/parameter-profiles')) return jsonResponse([]);
      if (url.endsWith(`/api/config-templates/${officialTemplate.id}`)) return jsonResponse(officialDetail);
      if (url.endsWith('/render')) {
        renderCalls += 1;
        if (renderCalls === 1) {
          return jsonResponse({
            success: true,
            render_status: 'success',
            rendered_output: 'snmp-server community SuperSecret123 RO\nhostname core-1',
            line_count: 2,
            command_count: 2,
            used_variables: ['site_name', 'snmp_secret'],
            defaulted_variables: [],
            warnings: [],
            errors: [],
            risk_level: 'low',
            risk_items: [],
            source_map: [],
          });
        }
        return jsonResponse({ detail: 'Render backend error' }, false, 500);
      }
      return jsonResponse({ items: [officialTemplate], total: 1 });
    });

    render(
      <MemoryRouter>
        <PlatformSettingsTab {...makeProps()} />
      </MemoryRouter>,
    );

    // Wait for template detail to load and initial render to succeed
    const siteInput = await screen.findByLabelText(/Site Name/i);
    const secretInput = document.getElementById('template-secret-snmp_secret') as HTMLInputElement;
    expect(secretInput).toBeTruthy();

    fireEvent.change(siteInput, { target: { value: 'core-1' } });
    fireEvent.change(secretInput, { target: { value: 'SuperSecret123' } });

    const storedRaw = localStorage.getItem(`nexora.config-template-draft.${officialTemplate.id}`);
    expect(storedRaw).toBeTruthy();
    const stored = JSON.parse(storedRaw!);
    expect(stored.parameters.site_name).toBe('core-1');
    expect(stored.parameters.snmp_secret).toBeUndefined();
    expect(stored.source).toBe('');

    // Switch to Source tab: official template source must be read-only and have no Save button
    fireEvent.click(screen.getByRole('button', { name: /Source/i }));
    const textarea = document.querySelector('textarea') as HTMLTextAreaElement;
    expect(textarea).toBeTruthy();
    expect(textarea.readOnly).toBe(true);
    expect(screen.queryByRole('button', { name: /^Save$/i })).toBeNull();

    // Wait for first render (succeeds -> Create task enabled), then trigger second render (fails -> fail-closed)
    await waitFor(() => expect(renderCalls).toBeGreaterThanOrEqual(1), { timeout: 2000 });
    const createBtn = screen.getByRole('button', { name: /Create task/i }) as HTMLButtonElement;
    await waitFor(() => expect(createBtn.disabled).toBe(false), { timeout: 2000 });

    // Trigger another parameter change -> second render fails with 500 -> Create task MUST become disabled
    fireEvent.change(siteInput, { target: { value: 'core-2' } });
    await waitFor(() => expect(renderCalls).toBeGreaterThanOrEqual(2), { timeout: 2000 });
    await waitFor(() => expect(createBtn.disabled).toBe(true), { timeout: 2000 });
  });
});
