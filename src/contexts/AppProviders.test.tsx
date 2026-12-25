// @vitest-environment jsdom
import React from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render } from '@testing-library/react';
import { AppProviders, useShallowStableObject } from './AppProviders';
import { useCoreApp, useDashboard } from './AppDomainContext';

describe('useShallowStableObject', () => {
  afterEach(() => { cleanup(); });
  it('preserves object identity when all properties are shallowly equal and updates when any value changes', () => {
    const captured: Array<Record<string, unknown>> = [];
    const fn = () => undefined;
    const Probe = ({ a, b }: { a: number; b: () => void }) => { const stable = useShallowStableObject({ a, b }); captured.push(stable); return <span>{stable.a}</span>; };
    const { rerender } = render(<Probe a={1} b={fn} />);
    rerender(<Probe a={1} b={fn} />);
    expect(captured).toHaveLength(2);
    expect(captured[1]).toBe(captured[0]);
    rerender(<Probe a={2} b={fn} />);
    expect(captured).toHaveLength(3);
    expect(captured[2]).not.toBe(captured[1]);
    expect(captured[2].a).toBe(2);
  });
  it('isolates unrelated domain consumers when another domain context updates', () => {
    let coreRenders = 0;
    let dashRenders = 0;
    const CoreConsumer = React.memo(() => { const { activeTab } = useCoreApp(); coreRenders += 1; return <span data-testid="core">{activeTab}</span>; });
    const DashConsumer = React.memo(() => {
      const { unreadNotificationCount } = useDashboard();
      dashRenders += 1;
      return <span data-testid="dash">{unreadNotificationCount}</span>;
    });
    const baseCore = { activeTab: 'ipam', language: 'en' } as any;
    const empty = {} as any;
    const { rerender } = render(
      <AppProviders
        coreApp={{ ...baseCore }}
        dashboard={{ unreadNotificationCount: 1 } as any}
        inventory={empty}
        automation={empty}
        config={empty}
        management={empty}
        topology={empty}
      >
        <CoreConsumer />
        <DashConsumer />
      </AppProviders>,
    );
    expect(coreRenders).toBe(1);
    expect(dashRenders).toBe(1);
    // Tick dashboard unread count 10 times — CoreConsumer must NOT re-render!
    for (let i = 2; i <= 11; i += 1) {
      rerender(
        <AppProviders
          coreApp={{ ...baseCore }}
          dashboard={{ unreadNotificationCount: i } as any}
          inventory={empty}
          automation={empty}
          config={empty}
          management={empty}
          topology={empty}
        >
          <CoreConsumer />
          <DashConsumer />
        </AppProviders>,
      );
    }
    expect(coreRenders).toBe(1);
    expect(dashRenders).toBe(11);
  });
});

