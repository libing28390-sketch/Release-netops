import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TextFSMDebugger } from './TextFSMDebugger';

const stubMatchMedia = (matches: boolean) => {
  vi.stubGlobal(
    'matchMedia',
    vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
};

const DebuggerHarness = () => {
  const [open, setOpen] = React.useState(false);
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>Open parser debugger</button>
      <TextFSMDebugger isOpen={open} onClose={() => setOpen(false)} platform="cisco_ios" command="show version" sampleOutput="" onSaveSuccess={() => undefined} />
    </>
  );
};

describe('TextFSMDebugger accessibility', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
  it('opens as a labelled dialog and returns focus after Escape', async () => {
    render(<DebuggerHarness />);
    const opener = screen.getByRole('button', { name: 'Open parser debugger' });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole('dialog', { name: '🧩 自定义命令 TextFSM 解析调试器' });
    expect(dialog.contains(document.activeElement)).toBe(true);
    expect(screen.queryByRole('tablist')).toBeNull();
    expect(screen.getByPlaceholderText('# Enter TextFSM rules here')).toBeTruthy();
    expect(screen.getByPlaceholderText('Paste device response here')).toBeTruthy();
    expect(screen.getByRole('button', { name: /运行测试解析/ })).toBeTruthy();
    fireEvent.keyDown(dialog, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(opener));
  });

  it('switches between raw output, template, and parsed results tabs on mobile (<768px)', () => {
    stubMatchMedia(true);
    render(
      <TextFSMDebugger
        isOpen
        onClose={vi.fn()}
        platform="cisco_ios"
        command="show version"
        sampleOutput=""
        onSaveSuccess={vi.fn()}
      />,
    );
    const dialog = screen.getByRole('dialog', { name: '🧩 自定义命令 TextFSM 解析调试器' });
    expect(dialog.className).toContain('w-full');
    expect(dialog.className).toContain('max-w-[1000px]');
    expect(dialog.className).toContain('h-[100dvh]');

    const tablist = screen.getByRole('tablist');
    expect(tablist).toBeTruthy();
    const rawTab = screen.getByRole('tab', { name: '原始输出' });
    const templateTab = screen.getByRole('tab', { name: '模板' });
    const resultTab = screen.getByRole('tab', { name: '解析结果' });

    // Default tab is template
    expect(templateTab.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByPlaceholderText('# Enter TextFSM rules here')).toBeTruthy();
    expect(screen.queryByPlaceholderText('Paste device response here')).toBeNull();

    // Switch to raw output tab
    fireEvent.click(rawTab);
    expect(rawTab.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByPlaceholderText('Paste device response here')).toBeTruthy();
    expect(screen.queryByPlaceholderText('# Enter TextFSM rules here')).toBeNull();

    // Switch to parsed results tab
    fireEvent.click(resultTab);
    expect(resultTab.getAttribute('aria-selected')).toBe('true');
    expect(screen.getByRole('button', { name: /运行测试解析/ })).toBeTruthy();
    expect(screen.queryByPlaceholderText('Paste device response here')).toBeNull();
  });
});

