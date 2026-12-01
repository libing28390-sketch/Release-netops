import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { SpatialRoom2DEditor } from './SpatialRoom2DEditor';

const apiRequestMock = vi.fn();

vi.mock('../../../api/http', () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(status: number, message: string) {
      super(message);
      this.status = status;
    }
  },
  apiRequest: (...args: any[]) => apiRequestMock(...args),
  authHeaders: () => ({}),
}));

function makePlanLayout(planId: string, name: string, itemLabel: string, revision = 1) {
  return {
    data: {
      plan: {
        id: planId,
        site_id: 'site-1',
        location_id: `loc-${planId}`,
        plan_kind: 'room',
        name,
        width_m: 12,
        depth_m: 10,
        origin_x_m: 0,
        origin_y_m: 0,
        axis_convention: 'right_forward_up',
        meters_per_px: null,
        rotation_deg: 0,
        background_storage_key: '',
        background_width_px: null,
        background_height_px: null,
        calibration_revision: 1,
        revision,
      },
      items: [
        {
          id: `item-${planId}`,
          plan_id: planId,
          item_type: 'crac',
          label: itemLabel,
          x_m: 2,
          y_m: 2,
          z_m: 0,
          width_m: 1,
          depth_m: 1,
          height_m: 2,
          rotation_deg: 0,
          mount_surface: 'floor',
          is_authoritative: 1,
        },
      ],
      collisions: [],
      calibrated: false,
    },
  };
}

describe('SpatialRoom2DEditor Item 01 plan-switch save guard', () => {
  beforeEach(() => {
    apiRequestMock.mockReset();
  });

  it('locks Save while switching from plan A to delayed plan B and never saves A items to B', async () => {
    let resolvePlanB!: (val: any) => void;
    const planBPromise = new Promise((resolve) => {
      resolvePlanB = resolve;
    });
    const putCalls: Array<{ url: string; body: any }> = [];

    apiRequestMock.mockImplementation((url: string, init?: RequestInit) => {
      if (url.includes('/api/racks/summary')) {
        return Promise.resolve({ data: { items: [] } });
      }
      if (init?.method === 'PUT') {
        const parsed = JSON.parse(String(init.body || '{}'));
        putCalls.push({ url, body: parsed });
        const targetId = url.includes('plan-b') ? 'plan-b' : 'plan-a';
        return Promise.resolve(makePlanLayout(targetId, targetId === 'plan-b' ? 'Room B' : 'Room A', 'CRAC-B', 2));
      }
      if (url.includes('/plan-a/layout')) {
        return Promise.resolve(makePlanLayout('plan-a', 'Room A', 'CRAC-A', 1));
      }
      if (url.includes('/plan-b/layout')) {
        return planBPromise;
      }
      return Promise.resolve({ data: {} });
    });

    const { rerender } = render(<SpatialRoom2DEditor planId="plan-a" zh />);

    // Wait for Plan A to load and verify Save is enabled.
    await waitFor(() => {
      const saveBtn = screen.getByRole('button', { name: /保存布局/ }) as HTMLButtonElement;
      expect(saveBtn.disabled).toBe(false);
    });

    // Switch to Plan B (whose fetch is delayed with same revision = 1).
    rerender(<SpatialRoom2DEditor planId="plan-b" zh />);

    // Save button MUST be unavailable while Plan B is still loading (editor shows loading placeholder, zero stale Plan A controls)!
    expect(screen.queryByRole('button', { name: /保存布局/ })).toBeNull();
    expect(screen.getByText(/正在加载 2D 空间平面布局/)).toBeTruthy();
    expect(putCalls).toHaveLength(0);

    // Resolve Plan B and save -> must ONLY save Plan B's own item to plan-b!
    resolvePlanB(makePlanLayout('plan-b', 'Room B', 'CRAC-B', 1));
    await waitFor(() => {
      const btn = screen.getByRole('button', { name: /保存布局/ }) as HTMLButtonElement;
      expect(btn.disabled).toBe(false);
    });

    fireEvent.click(screen.getByRole('button', { name: /保存布局/ }));
    await waitFor(() => {
      expect(putCalls).toHaveLength(1);
    });
    expect(putCalls[0].url).toContain('/plan-b/layout');
    expect(putCalls[0].body.items[0].label).toBe('CRAC-B');
  });
});
