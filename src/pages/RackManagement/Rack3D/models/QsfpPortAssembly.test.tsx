import React from 'react';
import { createRequire } from 'node:module';
import { act } from '@testing-library/react';
import type { BoxGeometry, Mesh, MeshStandardMaterial } from 'three';
import { createRoot, extend, type RootState } from '@react-three/fiber';
import { expect, it, vi } from 'vitest';
import { QsfpPortAssembly } from './QsfpPortAssembly';

it('pulses only linked QSFP lamps without rewriting their colors on every frame', async () => {
  // Use the same Three constructors as Fiber's Node renderer for instanceof checks.
  const THREE = createRequire(import.meta.url)('three') as typeof import('three');
  const { Group, Mesh, BoxGeometry, MeshStandardMaterial } = THREE;
  extend({ Group, Mesh, BoxGeometry, MeshStandardMaterial });
  const root = createRoot(document.createElement('canvas'));
  const gl = { render: vi.fn(), setSize: vi.fn(), setPixelRatio: vi.fn() };
  await root.configure({ frameloop: 'never', gl });
  let state: RootState;
  const renderPort = async (connected: boolean) => {
    await act(async () => { state = root.render(<QsfpPortAssembly x={0} frontZ={1} portNumber={49} connected={connected} />).getState(); });
  };
  try {
    await renderPort(true);
    const lamps = state.scene.children[0].children .filter(mesh => mesh.renderOrder === 11) .map(mesh => (mesh as Mesh<BoxGeometry, MeshStandardMaterial>).material);
    const [primary, secondary] = lamps;
    const colors = () => lamps.map(m => [m.color.getHexString(), m.emissive.getHexString()]);
    const linked = [['48ffc0', '20d889'], ['21785d', '0c5f43']];
    const setters = lamps.flatMap(m => [vi.spyOn(m.color, 'set'), vi.spyOn(m.emissive, 'set')]);
    for (const t of [1, 2]) {
      state.advance(t, false);
      const pulse = 2.1 + Math.sin(t * 2.6 + 49 * 0.21) * 0.3;
      expect(primary.emissiveIntensity).toBeCloseTo(pulse);
      expect(secondary.emissiveIntensity).toBeCloseTo(pulse * 0.42);
      expect(colors()).toEqual(linked);
    }
    for (const setter of setters) expect(setter).not.toHaveBeenCalled();
    await renderPort(false);
    for (const setter of setters) setter.mockClear();
    state.advance(3, false);
    expect(colors()).toEqual([['182c35', '000000'], ['182c35', '000000']]);
    expect(lamps.map(m => m.emissiveIntensity)).toEqual([0, 0]);
    for (const setter of setters) expect(setter).not.toHaveBeenCalled();
    await renderPort(true);
    state.advance(4, false);
    expect(colors()).toEqual(linked);
    expect(primary.emissiveIntensity).toBeGreaterThan(0);
  } finally {
    await act(async () => root.unmount());
  }
});

