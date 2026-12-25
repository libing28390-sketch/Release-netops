import React from 'react';
import { cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TopologyGraph, { TOPOLOGY_CANVAS_EDGE_THRESHOLD } from './TopologyGraph';

vi.mock('../hooks/useTopologyIcons', () => ({
  useTopologyIcons: () => ({catalog: null, reload: vi.fn().mockResolvedValue(undefined), iconUrl: () => undefined, customIconUrl: () => undefined,}),
}));

const makeDevice = (index: number, role = index === 0 ? 'core' : 'access') => ({
  id: `dev-${index}`,
  hostname: `sw-${index}`,
  ip_address: `10.0.${Math.floor(index / 250)}.${(index % 250) + 1}`,
  status: 'online',
  role,
  site: 'HQ',
  site_id: 'site-hq',
});

const makeLink = (srcIdx: number, tgtIdx: number) => ({
  id: `link-${srcIdx}-${tgtIdx}`,
  link_key: `link-${srcIdx}-${tgtIdx}`,
  source_device_id: `dev-${srcIdx}`,
  target_device_id: `dev-${tgtIdx}`,
  source_port: `GE1/0/${tgtIdx}`,
  target_port: 'GE1/0/1',
  relation_type: 'PHYSICAL',
  bandwidth_mbps: 10_000,
});

let origClientWidth: PropertyDescriptor | undefined;
let origClientHeight: PropertyDescriptor | undefined;
let canvasOps: string[];
let strokeSpy: ReturnType<typeof vi.fn>;
let fillSpy: ReturnType<typeof vi.fn>;

beforeEach(() => {
  localStorage.clear();
  origClientWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth');
  origClientHeight = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientHeight');
  Object.defineProperty(HTMLElement.prototype, 'clientWidth', { configurable: true, value: 1200 });
  Object.defineProperty(HTMLElement.prototype, 'clientHeight', { configurable: true, value: 760 });
  canvasOps = [];
  strokeSpy = vi.fn(() => { canvasOps.push('stroke'); });
  fillSpy = vi.fn(() => { canvasOps.push('fill'); });
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(() => ({
    save: vi.fn(), restore: vi.fn(), setTransform: vi.fn(), fillRect: vi.fn(),
    translate: vi.fn(), scale: vi.fn(), beginPath: vi.fn(), moveTo: vi.fn(),
    lineTo: vi.fn(), quadraticCurveTo: vi.fn(), closePath: vi.fn(),
    fill: fillSpy, stroke: strokeSpy, setLineDash: vi.fn(),
  }) as unknown as CanvasRenderingContext2D);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  if (origClientWidth) Object.defineProperty(HTMLElement.prototype, 'clientWidth', origClientWidth);
  if (origClientHeight) Object.defineProperty(HTMLElement.prototype, 'clientHeight', origClientHeight);
});

describe('TopologyGraph O(1) interaction & Canvas edge layer', () => {
  it('does NOT destroy or recreate SVG nodes/links on selection, link hover, or callback prop updates', () => {
    const devices = Array.from({ length: 12 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 11 }, (_, i) => makeLink(i % 2, i + 1));
    const { container, rerender } = render(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        selectedNodeId={null}
        selectedLinkKey={null}
        onNodeClick={vi.fn()}
        onLinkClick={vi.fn()}
        onDeviceOrderChange={vi.fn()}
      />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    expect(svg.getAttribute('data-edge-mode')).toBe('svg');
    const initialDefs = svg.querySelector('defs');
    const initialNodes = Array.from(svg.querySelectorAll('g.topology-node'));
    const initialLinks = Array.from(svg.querySelectorAll('path.link-visible'));
    const initialHitLinks = Array.from(svg.querySelectorAll('path.link-hit'));
    expect(initialNodes).toHaveLength(12);
    expect(initialLinks).toHaveLength(11);
    rerender(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        selectedNodeId="dev-0"
        selectedLinkKey={null}
        onNodeClick={vi.fn()}
        onLinkClick={vi.fn()}
        onDeviceOrderChange={vi.fn()}
      />,
    );
    expect(svg.querySelector('defs')).toBe(initialDefs);
    const afterSelectNodes = Array.from(svg.querySelectorAll('g.topology-node'));
    const afterSelectLinks = Array.from(svg.querySelectorAll('path.link-visible'));
    afterSelectNodes.forEach((el, idx) => expect(el).toBe(initialNodes[idx]));
    afterSelectLinks.forEach((el, idx) => expect(el).toBe(initialLinks[idx]));
    expect(afterSelectNodes.filter((n) => n.classList.contains('topology-node-selected'))).toHaveLength(1);
    expect(afterSelectLinks.some((l) => l.classList.contains('topology-link-focused'))).toBe(true);
    rerender(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        selectedNodeId="dev-0"
        selectedLinkKey="link-0-1"
        onNodeClick={vi.fn()}
        onLinkClick={vi.fn()}
        onDeviceOrderChange={vi.fn()}
      />,
    );
    fireEvent.pointerEnter(initialHitLinks[0]);
    fireEvent.pointerMove(initialHitLinks[0]);
    fireEvent.pointerLeave(initialHitLinks[0]);
    fireEvent.pointerEnter(initialNodes[1]);
    fireEvent.pointerLeave(initialNodes[1]);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    Array.from(svg.querySelectorAll('g.topology-node')).forEach((el, idx) => expect(el).toBe(initialNodes[idx]));
    Array.from(svg.querySelectorAll('path.link-visible')).forEach((el, idx) => expect(el).toBe(initialLinks[idx]));
  });
  it('switches to Canvas edge layer for >150 nodes without SVG backdrop occlusion, preserves world-space edges on export, and keeps O(1) selection', () => {
    const nodeCount = TOPOLOGY_CANVAS_EDGE_THRESHOLD + 10;
    const devices = Array.from({ length: nodeCount }, (_, i) => makeDevice(i, i < 4 ? 'core' : 'access'));
    const links = Array.from({ length: nodeCount - 1 }, (_, i) => makeLink(i % 4, i + 1));
    const { container, rerender } = render( <TopologyGraph devices={devices} links={links} language="zh" selectedNodeId={null} selectedLinkKey={null} />, );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void };
    const canvas = container.querySelector('canvas.topology-edge-canvas') as HTMLCanvasElement;
    expect(canvas).toBeTruthy();
    expect(canvas.getAttribute('data-edge-renderer')).toBe('canvas');
    expect(svg.getAttribute('data-edge-mode')).toBe('canvas');
    expect(svg.querySelectorAll('path.link-visible')).toHaveLength(0);
    expect(svg.querySelectorAll('path.link-hit')).toHaveLength(0);
    // 1. Verify siteGuide backdrop rects do NOT have opaque fills occluding the Canvas edge layer
    const backdropRects = Array.from(svg.querySelectorAll('rect.topology-site-frame, rect.topology-role-band-bg, rect.topology-wireless-control-frame'));
    expect(backdropRects.length).toBeGreaterThan(0);
    backdropRects.forEach((rect) => expect(rect.getAttribute('fill')).toBe('none'));
    // 2. Verify Canvas painted backdrops before stroking edges
    expect(fillSpy).toHaveBeenCalled();
    expect(strokeSpy).toHaveBeenCalled();
    expect(canvasOps.indexOf('fill')).toBeLessThan(canvasOps.indexOf('stroke'));
    // 3. Verify world-space edges and backdrop fills are injected for export and cleanly removed afterward
    expect(typeof svg.__injectTopologyExportEdges).toBe('function');
    const cleanupExport = svg.__injectTopologyExportEdges!();
    const exportedEdges = Array.from(svg.querySelectorAll('g.topology-export-canvas-edges path.link-visible'));
    expect(exportedEdges.length).toBeGreaterThan(0);
    exportedEdges.forEach((p) => expect(p.getAttribute('d')).toMatch(/^M /));
    backdropRects.forEach((rect) => expect(rect.getAttribute('fill')).not.toBe('none'));
    cleanupExport();
    expect(svg.querySelectorAll('path.link-visible')).toHaveLength(0);
    backdropRects.forEach((rect) => expect(rect.getAttribute('fill')).toBe('none'));
    // 4. Verify O(1) selection preserves exact DOM node references and triggers Canvas redraw
    const initialNodes = Array.from(svg.querySelectorAll('g.topology-node'));
    expect(initialNodes).toHaveLength(nodeCount);
    const strokesBefore = strokeSpy.mock.calls.length;
    rerender( <TopologyGraph devices={devices} links={links} language="zh" selectedNodeId="dev-2" selectedLinkKey="link-2-3" />,);
    const afterNodes = Array.from(svg.querySelectorAll('g.topology-node'));
    afterNodes.forEach((el, idx) => expect(el).toBe(initialNodes[idx]));
    expect(afterNodes.filter((n) => n.classList.contains('topology-node-selected'))).toHaveLength(1);
    expect(strokeSpy.mock.calls.length).toBeGreaterThan(strokesBefore);
    // 5. Verify minimap button stays visible while collapsed and opens on click
    const openBtn = container.querySelector('button[aria-label="打开拓扑导航器"]') as HTMLButtonElement;
    expect(openBtn).toBeTruthy();
    fireEvent.click(openBtn);
    expect(container.querySelector('button[aria-label="隐藏拓扑导航器"]')).toBeTruthy();
  });

  it('omits the orphaned bandwidth legend when a site has 0 links', () => {
    const devices = [makeDevice(0, 'core'), makeDevice(1, 'access')];
    const { container } = render(
      <TopologyGraph devices={devices} links={[]} language="zh" selectedNodeId={null} selectedLinkKey={null} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    expect(svg.querySelectorAll('.topology-link-color-legend')).toHaveLength(0);
  });

  it('shows hidden non-backbone link count hint in backbone-only mode and clears it when showing all links', () => {
    const devices = Array.from({ length: 34 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 33 }, (_, i) => makeLink(i % 2, i + 1));
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" selectedNodeId={null} selectedLinkKey={null} />,
    );
    const toggle = container.querySelector('button[aria-label="显示全部链路"]') as HTMLButtonElement;
    expect(toggle.textContent).toBe('链路 · 仅主干');
    expect(container.textContent).toContain('已隐藏 32 条下联，点节点查看');
    fireEvent.click(toggle);
    expect(toggle.textContent).toBe('链路 · 全部');
    expect(container.textContent).not.toContain('已隐藏');
  });
});

