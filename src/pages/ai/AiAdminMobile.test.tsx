import React from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgentManagementTab } from './Agents/AgentManagementTab';
import { SecurityPolicyTab } from './Security/SecurityPolicyTab';
import { IngestionJobsPanel } from './Knowledge/IngestionJobsPanel';
import {
  getAISecurityEventsPage,
  getAISecurityIncidentsPage,
  getAISecurityPolicy,
  getRegisteredAgents,
  getRegisteredTools,
  listKnowledgeIngestionJobs,
} from '../../api/ai';

vi.mock('../../contexts/AppDomainContext', () => ({
  useCoreApp: () => ({
    language: 'zh',
    showToast: vi.fn(),
    currentUser: { role: 'Administrator', username: 'admin' },
  }),
}));

vi.mock('../../api/ai', () => ({
  getRegisteredAgents: vi.fn(),
  getRegisteredTools: vi.fn(),
  runAgent: vi.fn(),
  getAISecurityPolicy: vi.fn(),
  getAISecurityEventsPage: vi.fn(),
  getAISecurityIncidentsPage: vi.fn(),
  resolveAISecurityIncident: vi.fn(),
  exportAISecurityEvents: vi.fn(),
  setAIKillSwitch: vi.fn(),
  setAIDevPassthrough: vi.fn(),
  setAITenantKillSwitch: vi.fn(),
  testAISecurityPayload: vi.fn(),
  updateAISecurityPolicy: vi.fn(),
  listKnowledgeIngestionJobs: vi.fn(),
  getKnowledgeIngestionJobErrors: vi.fn(),
  retryKnowledgeIngestionJob: vi.fn(),
}));

function mockMobileViewport(isMobile: boolean) {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes('max-width: 767px') ? isMobile : false,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

describe('AI Admin pages mobile card views (<768px)', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockMobileViewport(true);
  });

  afterEach(() => {
    cleanup();
    mockMobileViewport(false);
  });

  it('renders AgentManagementTab tools as mobile cards on <768px and table on desktop', async () => {
    vi.mocked(getRegisteredAgents).mockResolvedValue([
      {
        id: 'agent-1',
        code: 'troubleshooting_agent',
        name: '排障 Agent',
        enabled: true,
        max_steps: 5,
        timeout: 60,
        allowed_tools: ['ip_lookup'],
      },
    ] as any);
    vi.mocked(getRegisteredTools).mockResolvedValue([
      {
        name: 'ip_lookup',
        display_name: 'IP 查询',
        description: '查询资产 IP 归属',
        risk_level: 'R0',
      },
    ] as any);

    const { unmount } = render(<AgentManagementTab />);
    expect(await screen.findByText('IP 查询')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('查询资产 IP 归属')).toBeTruthy();
    unmount();

    mockMobileViewport(false);
    render(<AgentManagementTab />);
    await waitFor(() => expect(screen.getByRole('table')).toBeTruthy());
  });

  it('renders SecurityPolicyTab audit events as mobile cards on <768px', async () => {
    vi.mocked(getAISecurityPolicy).mockResolvedValue({
      external_ai_enabled: true,
      kill_switch: false,
      max_payload_bytes: 256000,
      identifiers_must_be_tokenized: true,
      allow_sensitive_minimization: true,
      allowed_provider_types: ['deepseek'],
      allowed_classifications: ['PUBLIC'],
      allowed_data_regions: ['cn'],
      tenant_kill_switches: {},
    } as any);
    vi.mocked(getAISecurityIncidentsPage).mockResolvedValue({
      items: [],
      total: 0,
      page: 1,
      page_size: 10,
      total_pages: 1,
    } as any);
    vi.mocked(getAISecurityEventsPage).mockResolvedValue({
      items: [
        {
          id: 'evt-1',
          created_at: '2026-12-28T10:00:00Z',
          decision: 'BLOCK',
          classification: 'SECRET',
          provider_id: 'prov-1',
          model_id: 'mod-1',
          finding_categories: ['credential'],
        },
      ],
      total: 1,
      page: 1,
      page_size: 10,
      total_pages: 1,
    } as any);

    render(<SecurityPolicyTab />);
    const providerCell = await screen.findByText('prov-1');
    expect(providerCell.closest('article')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(providerCell.closest('article')?.textContent).toContain('BLOCK');
    expect(screen.getByText('credential')).toBeTruthy();
  });

  it('renders IngestionJobsPanel jobs as mobile cards on <768px', async () => {
    vi.mocked(listKnowledgeIngestionJobs).mockResolvedValue({
      items: [
        {
          id: 'job-123',
          job_kind: 'enterprise_sop_import',
          execution_state: 'failed',
          phase: 'embedding_rebuild',
          progress_percent: 42.5,
          processed_count: 5,
          total_count: 10,
          succeeded_count: 4,
          failed_count: 1,
          last_error_code: 'EMBED_TIMEOUT',
          updated_at: '2026-12-28T10:00:00Z',
        },
      ],
      total: 1,
      page: 1,
      page_size: 10,
      total_pages: 1,
    } as any);

    render(<IngestionJobsPanel />);
    expect(await screen.findByText('job-123')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('EMBED_TIMEOUT')).toBeTruthy();
    expect(screen.getByText('42.50%')).toBeTruthy();
  });
});
