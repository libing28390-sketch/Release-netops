import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import AuditTab from './AuditTab';
import type { AuditEvent } from '../types';

vi.mock('../components/DataTable', () => ({ DataTable: ({ children }: React.PropsWithChildren) => <table>{children}</table>, }));
vi.mock('../components/PageHero', () => ({ default: () => <header /> }));
vi.mock('../components/Pagination', () => ({ default: () => null }));

const renderAuditTab = (language = 'en', activeFilters = false) => {
  const setAuditCategoryFilter = vi.fn();
  const setAuditSeverityFilter = vi.fn();
  const setAuditStatusFilter = vi.fn();
  const setAuditTimeFilter = vi.fn();
  const setAuditPage = vi.fn();
  render(
    <AuditTab
      auditRows={[]}
      auditTotal={0}
      auditPage={activeFilters ? 4 : 1}
      setAuditPage={setAuditPage}
      auditPageSize={10}
      setAuditPageSize={vi.fn()}
      auditLoading={false}
      auditCategoryFilter={activeFilters ? 'auth' : 'all'}
      setAuditCategoryFilter={setAuditCategoryFilter}
      auditSeverityFilter={activeFilters ? 'critical' : 'all'}
      setAuditSeverityFilter={setAuditSeverityFilter}
      auditStatusFilter={activeFilters ? 'failed' : 'all'}
      setAuditStatusFilter={setAuditStatusFilter}
      auditTimeFilter={activeFilters ? '7d' : 'all'}
      setAuditTimeFilter={setAuditTimeFilter}
      openAuditEventDetail={vi.fn()}
      language={language}
      t={(key) => key}
    />,
  );
  return { setAuditCategoryFilter, setAuditSeverityFilter, setAuditStatusFilter, setAuditTimeFilter, setAuditPage };
};

describe('AuditTab filter controls', () => {
  afterEach(() => cleanup());
  it('gives each filter a localized accessible name and the shared focus treatment', () => {
    renderAuditTab();
    const filters = [
      screen.getByRole('combobox', { name: 'Category' }),
      screen.getByRole('combobox', { name: 'Severity' }),
      screen.getByRole('combobox', { name: 'Status' }),
      screen.getByRole('combobox', { name: 'Time range' }),
    ];
    for (const filter of filters) {
      expect(filter.className).toContain('focus-visible:ring-2');
      expect(filter.className).toContain('var(--ui-surface)');
    }
    cleanup();
    renderAuditTab('zh');
    expect(screen.getByRole('combobox', { name: '分类' })).toBeTruthy();
  });
  it('keeps each selection wired to its existing filter state setter', () => {
    const setters = renderAuditTab();
    fireEvent.change(screen.getByRole('combobox', { name: 'Category' }), { target: { value: 'auth' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Severity' }), { target: { value: 'critical' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Status' }), { target: { value: 'failed' } });
    fireEvent.change(screen.getByRole('combobox', { name: 'Time range' }), { target: { value: '7d' } });
    expect(setters.setAuditCategoryFilter).toHaveBeenCalledWith('auth');
    expect(setters.setAuditSeverityFilter).toHaveBeenCalledWith('critical');
    expect(setters.setAuditStatusFilter).toHaveBeenCalledWith('failed');
    expect(setters.setAuditTimeFilter).toHaveBeenCalledWith('7d');
  });
  it('resets all filters and pagination from a single action', () => {
    const setters = renderAuditTab('en', true);
    fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
    expect(setters.setAuditCategoryFilter).toHaveBeenCalledWith('all');
    expect(setters.setAuditSeverityFilter).toHaveBeenCalledWith('all');
    expect(setters.setAuditStatusFilter).toHaveBeenCalledWith('all');
    expect(setters.setAuditTimeFilter).toHaveBeenCalledWith('all');
    expect(setters.setAuditPage).toHaveBeenCalledWith(1);
  });
});

describe('AuditTab mobile card view', () => {
  const originalMatchMedia = window.matchMedia;
  afterEach(() => {
    cleanup();
    Object.defineProperty(window, 'matchMedia', { configurable: true, writable: true, value: originalMatchMedia });
  });

  it('renders MobileCardList with event details and >=40px action button below 768px', () => {
    Object.defineProperty(window, 'matchMedia', {
      configurable: true,
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        onchange: null,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
        dispatchEvent: vi.fn(),
      })),
    });
    const openAuditEventDetail = vi.fn();
    const sampleEvent: AuditEvent = {
      id: 'evt-1',
      created_at: '2026-12-28T10:00:00Z',
      summary: 'User admin logged in',
      event_type: 'LOGIN_SUCCESS',
      category: 'auth',
      target_name: 'nexora-ui',
      actor_username: 'admin',
      source_ip: '10.0.0.5',
      status: 'success',
      severity: 'low',
    };
    render(
      <AuditTab
        auditRows={[sampleEvent]}
        auditTotal={1}
        auditPage={1}
        setAuditPage={vi.fn()}
        auditPageSize={10}
        setAuditPageSize={vi.fn()}
        auditLoading={false}
        auditCategoryFilter="all"
        setAuditCategoryFilter={vi.fn()}
        auditSeverityFilter="all"
        setAuditSeverityFilter={vi.fn()}
        auditStatusFilter="all"
        setAuditStatusFilter={vi.fn()}
        auditTimeFilter="all"
        setAuditTimeFilter={vi.fn()}
        openAuditEventDetail={openAuditEventDetail}
        language="zh"
        t={(key) => key}
      />,
    );
    expect(screen.getByTestId('audit-mobile-card-list')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('用户 admin 登录')).toBeTruthy();
    expect(screen.getByText('10.0.0.5')).toBeTruthy();
    const detailBtn = screen.getByRole('button', { name: '查看详情' });
    expect(detailBtn.className).toContain('min-h-[40px]');
    fireEvent.click(detailBtn);
    expect(openAuditEventDetail).toHaveBeenCalledWith(sampleEvent);
  });
});

