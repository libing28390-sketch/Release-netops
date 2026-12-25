import React from 'react';
import { createRequire } from 'node:module';
import { act } from '@testing-library/react';
import * as THREE from 'three';
import { createRoot, extend, type RootState } from '@react-three/fiber';
import { expect, it, vi } from 'vitest';
import { FaceplateStatusLeds } from './FaceplateStatusLeds';

it('renders instanced PWR/SYS/ALM LEDs with stable colors and blink phases', async () => {
  const {
    Group,
    Mesh,
    InstancedMesh,
    BoxGeometry,
    CylinderGeometry,
    RingGeometry,
    MeshStandardMaterial,
    MeshBasicMaterial,
  } = createRequire(import.meta.url)('three') as typeof import('three');
  extend({ Group, Mesh, InstancedMesh, BoxGeometry, CylinderGeometry, RingGeometry, MeshStandardMaterial, MeshBasicMaterial, });
  const root = createRoot(document.createElement('canvas'));
  const gl = { render: vi.fn(), setSize: vi.fn(), setPixelRatio: vi.fn() };
  await root.configure({ frameloop: 'never', gl });
  let state!: RootState;
  const power = '42f5a7';
  const off = '1f2937';
  const cases = [
    ['healthy', [power, '42f5a7', '1b2a31'], [power, '42f5a7', '1b2a31']],
    ['warning', [power, '42f5a7', 'ffc34d'], [power, '42f5a7', '422c08']],
    ['critical', [power, 'ff5b61', 'ff4f58'], [power, 'ff5b61', '3b1014']],
    ['offline', [off, off, off], [off, off, off]],
    ['unknown', [power, '8aa4b8', '263542'], [power, '8aa4b8', '263542']],
  ] as const;
  const readInstanceHex = (inst: THREE.InstancedMesh) => {
    const color = new THREE.Color();
    return [0, 1, 2].map((index) => { inst.getColorAt(index, color); return color.getHexString(); });
  };
  try {
    for (const [status, first, second] of cases) {
      await act(async () => { state = root.render(<FaceplateStatusLeds width={4} height={1} healthStatus={status} />).getState(); });
      let instanced: THREE.InstancedMesh | null = null;
      state.scene.traverse((object) => { if (object instanceof InstancedMesh) { instanced = object as THREE.InstancedMesh; } });
      expect(instanced).not.toBeNull();
      expect(instanced!.count).toBe(3);
      state.advance(0.25, false);
      expect(readInstanceHex(instanced!)).toEqual(first);
      state.advance(1, false);
      expect(readInstanceHex(instanced!)).toEqual(second);
    }
  } finally {
    await act(async () => root.unmount());
  }
});

