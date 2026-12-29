import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import CastPlayer from './CastPlayer';

vi.mock('xterm', () => ({
  Terminal: vi.fn(function () {
    return {
      loadAddon: vi.fn(),
      open: vi.fn(),
      clear: vi.fn(),
      write: vi.fn(),
      dispose: vi.fn(),
    };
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

class MockResizeObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
}

describe('CastPlayer mobile layout', () => {
  beforeEach(() => {
    vi.stubGlobal('ResizeObserver', MockResizeObserver);
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/recording')) {
        return new Response('{"version":2,"width":80,"height":24}\n[0.1,"o","hello"]\n', { status: 200 });
      }
      if (url.endsWith('/commands')) {
        return new Response(JSON.stringify({
          commands: [{ time: 0.1, text: 'show version', risk_level: 0 }],
        }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response('{}', { status: 200 });
    }));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('stacks the event panel below the player stage and allows collapsing on <768px', async () => {
    stubMobileViewport(true);
    render(
      <CastPlayer
        sessionId="sess-1"
        totalDuration={10}
        sessionMeta={{ hostname: 'sw-edge-01', ip: '10.0.0.1', loginUser: 'ops' }}
        onClose={vi.fn()}
        isZh
      />,
    );

    const panel = await screen.findByTestId('cast-player-events-panel');
    expect(panel.className).toContain('w-full');
    expect(panel.className).toContain('md:w-72');
    expect(panel.parentElement?.className).toContain('flex-col');
    expect(panel.parentElement?.className).toContain('md:flex-row');
    expect(screen.getByText('show version')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '收起指令面板' }));
    await waitFor(() => expect(screen.queryByTestId('cast-player-events-panel')).toBeNull());

    const reopenBtn = screen.getByRole('button', { name: /会话指令流/ });
    fireEvent.click(reopenBtn);
    expect(await screen.findByTestId('cast-player-events-panel')).toBeTruthy();
  });
});
