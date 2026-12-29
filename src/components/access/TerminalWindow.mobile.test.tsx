import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import TerminalWindow from './TerminalWindow';

let onDataCallback: ((data: string) => void) | null = null;
let latestWs: MockWebSocket | null = null;

const mockTermInstance = {
  loadAddon: vi.fn(),
  open: vi.fn(),
  focus: vi.fn(),
  dispose: vi.fn(),
  writeln: vi.fn(),
  write: vi.fn(),
  onSelectionChange: vi.fn(),
  hasSelection: vi.fn(() => false),
  getSelection: vi.fn(() => ''),
  onData: vi.fn((cb: (data: string) => void) => {
    onDataCallback = cb;
  }),
  attachCustomKeyEventHandler: vi.fn(),
  cols: 80,
  rows: 24,
  options: { cursorBlink: true, fontSize: 15 },
};

class MockWebSocket {
  static OPEN = 1;
  readyState = MockWebSocket.OPEN;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: ((err: unknown) => void) | null = null;
  onclose: ((event: { code: number; reason?: string }) => void) | null = null;
  constructor(_url: string) {
    latestWs = this;
  }
  send(payload: string) {
    this.sent.push(payload);
  }
  close() {
    this.readyState = 3;
  }
}

vi.mock('xterm', () => ({
  Terminal: vi.fn(function () {
    return mockTermInstance;
  }),
}));

vi.mock('xterm-addon-fit', () => ({
  FitAddon: vi.fn(function () {
    return { fit: vi.fn() };
  }),
}));

function stubMobileViewport(matches: boolean) {
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: query.includes('767px') ? matches : false,
    media: query,
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  })));
}

function sentInputs(): string[] {
  return (latestWs?.sent || [])
    .map((raw) => JSON.parse(raw))
    .filter((msg) => msg.type === 'input')
    .map((msg) => msg.data);
}

describe('TerminalWindow mobile shortcut bar', () => {
  beforeEach(() => {
    onDataCallback = null;
    latestWs = null;
    mockTermInstance.options.cursorBlink = true;
    mockTermInstance.options.fontSize = 15;
    mockTermInstance.focus.mockClear();
    vi.stubGlobal('WebSocket', MockWebSocket);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('sends Esc, Tab, sticky Ctrl+key, arrow sequences, and clipboard paste on <768px', async () => {
    stubMobileViewport(true);
    const readText = vi.fn().mockResolvedValue('show ip int br\r');
    Object.defineProperty(navigator, 'clipboard', {
      value: { readText, writeText: vi.fn().mockResolvedValue(undefined) },
      configurable: true,
    });

    render(<TerminalWindow sessionToken="mob-tok-1" hostname="edge-sw-01" language="zh" />);

    const bar = screen.getByTestId('terminal-mobile-shortcuts');
    expect(bar).toBeTruthy();
    expect(screen.getByText('edge-sw-01')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: 'Esc' }));
    fireEvent.click(screen.getByRole('button', { name: 'Tab' }));

    const ctrlBtn = screen.getByRole('button', { name: 'Ctrl' });
    expect(ctrlBtn.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(ctrlBtn);
    expect(ctrlBtn.getAttribute('aria-pressed')).toBe('true');
    act(() => {
      onDataCallback?.('c');
    });
    expect(ctrlBtn.getAttribute('aria-pressed')).toBe('false');

    fireEvent.click(screen.getByRole('button', { name: '上箭头' }));
    fireEvent.click(screen.getByRole('button', { name: '下箭头' }));
    fireEvent.click(screen.getByRole('button', { name: '左箭头' }));
    fireEvent.click(screen.getByRole('button', { name: '右箭头' }));

    fireEvent.click(screen.getByRole('button', { name: '粘贴' }));
    await waitFor(() => expect(readText).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(sentInputs()).toContain('show ip int br\r'));

    expect(sentInputs()).toEqual([
      '\x1b',
      '\t',
      '\x03',
      '\x1b[A',
      '\x1b[B',
      '\x1b[D',
      '\x1b[C',
      'show ip int br\r',
    ]);
  });

  it('hides the mobile shortcut bar on desktop viewports (>=768px)', () => {
    stubMobileViewport(false);
    render(<TerminalWindow sessionToken="desk-tok-1" hostname="core-sw-01" language="en" />);
    expect(screen.queryByTestId('terminal-mobile-shortcuts')).toBeNull();
  });
});
