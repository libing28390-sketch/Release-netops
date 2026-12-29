import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CopilotSidebar, type ChatSession } from './CopilotSidebar';
import { CopilotHeader } from './CopilotHeader';
import { CopilotInspectorDrawer } from './CopilotInspectorDrawer';
import { CopilotComposer } from './CopilotComposer';

vi.mock('../../../api/ai', async (importOriginal) => {
  const actual = await importOriginal<typeof import('../../../api/ai')>();
  return {
    ...actual,
    listAIConversations: vi.fn().mockResolvedValue({
      items: [
        { id: 'conv_1', title: 'OSPF 排障', updated_at: '2026-12-28T10:00:00Z', status: 'active' },
        { id: 'conv_2', title: 'VLAN 规划', updated_at: '2026-12-28T10:05:00Z', status: 'active' },
      ],
    }),
    getAIConversation: vi.fn().mockImplementation((id: string) =>
      Promise.resolve({
        conversation: { id, title: id === 'conv_1' ? 'OSPF 排障' : 'VLAN 规划', status: 'active', updated_at: '2026-12-28T10:00:00Z' },
        messages: [],
      }),
    ),
    getAIProviders: vi.fn().mockResolvedValue([]),
    getAIModels: vi.fn().mockResolvedValue([]),
    getCopilotTools: vi.fn().mockResolvedValue({ tools: [] }),
    createAIConversation: vi.fn().mockResolvedValue({ id: 'conv_new', title: '新对话', updated_at: '2026-12-28T10:10:00Z', status: 'active' }),
  };
});

import { AssistantTab } from './AssistantTab';

const sessions: ChatSession[] = [
  { id: 'conv_1', title: 'OSPF 排障', updatedAt: '10:00', messages: [], status: 'active' },
  { id: 'conv_2', title: 'VLAN 规划', updatedAt: '10:05', messages: [], status: 'active' },
];

const mockMatchMedia = (matches: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
};

describe('Copilot mobile adaptation', () => {
  let prevElementScrollTo: PropertyDescriptor | undefined;

  afterEach(() => {
    cleanup();
    document.body.style.overflow = '';
    if (prevElementScrollTo) Object.defineProperty(Element.prototype, 'scrollTo', prevElementScrollTo);
    else delete (Element.prototype as Partial<Element>).scrollTo;
    prevElementScrollTo = undefined;
  });

  it('renders nothing (no w-14 strip) when mobile sidebar is closed', () => {
    const { container } = render(
      <CopilotSidebar
        sessions={sessions}
        activeSessionId="conv_1"
        collapsed={true}
        isMobile={true}
        mobileOpen={false}
        onCloseMobile={vi.fn()}
        showArchived={false}
        onToggleCollapsed={vi.fn()}
        onToggleArchived={vi.fn()}
        onSelectSession={vi.fn()}
        onNewSession={vi.fn()}
        onRenameSession={vi.fn()}
        onArchiveSession={vi.fn()}
        onDeleteSession={vi.fn()}
      />,
    );
    expect(container.innerHTML).toBe('');
    expect(container.querySelector('.w-14')).toBeNull();
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('opens mobile sidebar as an overlay drawer with backdrop and closes on backdrop, close button, and Escape', () => {
    const onCloseMobile = vi.fn();
    render(
      <CopilotSidebar
        sessions={sessions}
        activeSessionId="conv_1"
        collapsed={true}
        isMobile={true}
        mobileOpen={true}
        onCloseMobile={onCloseMobile}
        showArchived={false}
        onToggleCollapsed={vi.fn()}
        onToggleArchived={vi.fn()}
        onSelectSession={vi.fn()}
        onNewSession={vi.fn()}
        onRenameSession={vi.fn()}
        onArchiveSession={vi.fn()}
        onDeleteSession={vi.fn()}
      />,
    );

    const drawer = screen.getByTestId('copilot-sidebar-drawer');
    expect(drawer.className).toContain('fixed');
    expect(drawer.className).toContain('inset-y-0');
    expect(drawer.className).toContain('left-0');
    expect(drawer.className).toContain('z-50');
    expect(drawer.className).toContain('h-[100dvh]');
    expect(drawer.className).toContain('w-[min(85vw,288px)]');
    expect(drawer.className).toContain('pt-safe');
    expect(drawer.className).toContain('pb-safe');
    expect(drawer.className).not.toContain('w-14');

    const backdrop = screen.getByTestId('copilot-sidebar-backdrop');
    expect(backdrop.className).toContain('fixed');
    expect(backdrop.className).toContain('bg-black/40');
    expect(backdrop.className).toContain('z-[45]');

    const closeBtn = screen.getByRole('button', { name: '关闭会话列表' });
    expect(closeBtn.className).toContain('min-h-[44px]');
    expect(closeBtn.className).toContain('min-w-[44px]');

    fireEvent.click(backdrop);
    expect(onCloseMobile).toHaveBeenCalledTimes(1);

    fireEvent.click(closeBtn);
    expect(onCloseMobile).toHaveBeenCalledTimes(2);

    fireEvent.keyDown(document, { key: 'Escape' });
    expect(onCloseMobile).toHaveBeenCalledTimes(3);
  });

  it('auto-closes mobile drawer when selecting a session or creating a new chat', () => {
    const onSelectSession = vi.fn();
    const onNewSession = vi.fn();
    const onCloseMobile = vi.fn();
    render(
      <CopilotSidebar
        sessions={sessions}
        activeSessionId="conv_1"
        collapsed={false}
        isMobile={true}
        mobileOpen={true}
        onCloseMobile={onCloseMobile}
        showArchived={false}
        onToggleCollapsed={vi.fn()}
        onToggleArchived={vi.fn()}
        onSelectSession={onSelectSession}
        onNewSession={onNewSession}
        onRenameSession={vi.fn()}
        onArchiveSession={vi.fn()}
        onDeleteSession={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByText('VLAN 规划'));
    expect(onSelectSession).toHaveBeenCalledWith('conv_2');
    expect(onCloseMobile).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTitle('新建对话'));
    expect(onNewSession).toHaveBeenCalledTimes(1);
    expect(onCloseMobile).toHaveBeenCalledTimes(2);
  });

  it('preserves desktop w-64 expanded and w-14 collapsed inline sidebar behavior', () => {
    const { container, rerender } = render(
      <CopilotSidebar
        sessions={sessions}
        activeSessionId="conv_1"
        collapsed={false}
        isMobile={false}
        showArchived={false}
        onToggleCollapsed={vi.fn()}
        onToggleArchived={vi.fn()}
        onSelectSession={vi.fn()}
        onNewSession={vi.fn()}
        onRenameSession={vi.fn()}
        onArchiveSession={vi.fn()}
        onDeleteSession={vi.fn()}
      />,
    );

    const expandedAside = container.querySelector('aside');
    expect(expandedAside?.className).toContain('w-64');
    expect(expandedAside?.className).not.toContain('fixed');
    expect(screen.queryByTestId('copilot-sidebar-backdrop')).toBeNull();
    expect(screen.queryByRole('button', { name: '关闭会话列表' })).toBeNull();

    rerender(
      <CopilotSidebar
        sessions={sessions}
        activeSessionId="conv_1"
        collapsed={true}
        isMobile={false}
        showArchived={false}
        onToggleCollapsed={vi.fn()}
        onToggleArchived={vi.fn()}
        onSelectSession={vi.fn()}
        onNewSession={vi.fn()}
        onRenameSession={vi.fn()}
        onArchiveSession={vi.fn()}
        onDeleteSession={vi.fn()}
      />,
    );

    const collapsedAside = container.querySelector('aside');
    expect(collapsedAside?.className).toContain('w-14');
    expect(collapsedAside?.className).not.toContain('fixed');
  });

  it('renders a >=44px sidebar trigger button in CopilotHeader when onOpenSidebar is provided', () => {
    const onOpenSidebar = vi.fn();
    render(
      <CopilotHeader
        sessionTitle="OSPF 排障"
        selectedModel=""
        onClearChat={vi.fn()}
        onOpenSidebar={onOpenSidebar}
      />,
    );
    const trigger = screen.getByRole('button', { name: '打开会话列表' });
    expect(trigger.className).toContain('min-h-[44px]');
    expect(trigger.className).toContain('min-w-[44px]');
    fireEvent.click(trigger);
    expect(onOpenSidebar).toHaveBeenCalledTimes(1);
  });

  it('renders CopilotInspectorDrawer as a mobile bottom-sheet and CopilotComposer sticky with safe-bottom padding', () => {
    const { container: composerContainer } = render(<CopilotComposer onSend={vi.fn()} />);
    const composerRoot = composerContainer.firstElementChild as HTMLElement;
    expect(composerRoot.className).toContain('sticky');
    expect(composerRoot.className).toContain('bottom-0');
    expect(composerRoot.className).toContain('pb-[calc(0.75rem+var(--safe-bottom))]');

    render(<CopilotInspectorDrawer isOpen onClose={vi.fn()} activeMessage={{ intent: 'GENERAL_QA' }} />);
    const dialog = screen.getByRole('dialog', { name: '开发者调试 Trace (Inspector)' });
    expect(dialog.className).toContain('max-w-full');
    expect(dialog.className).toContain('max-h-[92dvh]');
    expect(dialog.className).toContain('rounded-t-2xl');
  });

  it('defaults AssistantTab sidebar closed on mobile viewport, opens via header trigger, and auto-closes on session select', async () => {
    mockMatchMedia(true);
    prevElementScrollTo = Object.getOwnPropertyDescriptor(Element.prototype, 'scrollTo');
    Object.defineProperty(Element.prototype, 'scrollTo', {
      configurable: true,
      writable: true,
      value: () => undefined,
    });
    const { container } = render(<AssistantTab />);

    await waitFor(() => expect(screen.getByRole('button', { name: '打开会话列表' })).toBeTruthy());
    expect(container.querySelector('.w-14')).toBeNull();
    expect(screen.queryByTestId('copilot-sidebar-drawer')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: '打开会话列表' }));
    await waitFor(() => expect(screen.getByTestId('copilot-sidebar-drawer')).toBeTruthy());

    fireEvent.click(screen.getByText('VLAN 规划'));
    await waitFor(() => expect(screen.queryByTestId('copilot-sidebar-drawer')).toBeNull());
    await waitFor(() => expect(screen.getByRole('heading', { name: 'VLAN 规划' })).toBeTruthy());
  });
});
