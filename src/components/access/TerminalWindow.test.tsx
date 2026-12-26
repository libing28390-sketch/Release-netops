import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import TerminalWindow from './TerminalWindow';

const written: string[] = [];
const mockTermInstance = {
  loadAddon: vi.fn(),
  open: vi.fn(),
  focus: vi.fn(),
  dispose: vi.fn(),
  writeln: vi.fn((text: string) => written.push(text)),
  write: vi.fn((text: string) => written.push(text)),
  onSelectionChange: vi.fn(),
  hasSelection: vi.fn(() => false),
  getSelection: vi.fn(() => ''),
  onData: vi.fn((cb: (data: string) => void) => {
    onDataCallback = cb;
  }),
  attachCustomKeyEventHandler: vi.fn(),
  cols: 80,
  rows: 24,
  options: { cursorBlink: true },
};
let onDataCallback: ((data: string) => void) | null = null;
let latestWs: MockWebSocket | null = null;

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

describe('TerminalWindow disconnect handling', () => {
  beforeEach(() => {
    written.length = 0;
    onDataCallback = null;
    latestWs = null;
    mockTermInstance.options.cursorBlink = true;
    vi.stubGlobal('WebSocket', MockWebSocket);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('shows disconnect card, stops cursor blinking, and blocks input on code=1000 user_disconnect', () => {
    render(<TerminalWindow sessionToken="tok-1" hostname="Chun-568-SW38" language="zh" />);
    expect(latestWs).not.toBeNull();
    latestWs!.onclose?.({ code: 1000, reason: 'user_disconnect' });

    expect(mockTermInstance.options.cursorBlink).toBe(false);
    expect(written.some((line) => line.includes('会话已断开'))).toBe(true);
    expect(written.some((line) => line.includes('user_disconnect'))).toBe(false);

    const beforeCount = latestWs!.sent.length;
    onDataCallback?.('show version\r');
    expect(latestWs!.sent.length).toBe(beforeCount);
  });

  it('renders idle timeout card on code=1000 reason=idle_timeout when error notice was missed', () => {
    render(<TerminalWindow sessionToken="tok-2" hostname="Chun-568-SW38" language="zh" />);
    latestWs!.onclose?.({ code: 1000, reason: 'idle_timeout' });

    expect(mockTermInstance.options.cursorBlink).toBe(false);
    expect(written.some((line) => line.includes('超过空闲时长被自动断开'))).toBe(true);
  });

  it('stops cursor blinking without duplicating a card when error notice already rendered', () => {
    render(<TerminalWindow sessionToken="tok-3" hostname="Chun-568-SW38" language="zh" />);
    latestWs!.onmessage?.({
      data: JSON.stringify({
        type: 'notice',
        level: 'error',
        message: '[系统提示] 会话空闲超时（5 分钟），已自动断开。',
      }),
    });
    const countAfterNotice = written.length;
    latestWs!.onclose?.({ code: 1000, reason: 'idle_timeout' });

    expect(mockTermInstance.options.cursorBlink).toBe(false);
    expect(written.length).toBe(countAfterNotice);
  });
});
