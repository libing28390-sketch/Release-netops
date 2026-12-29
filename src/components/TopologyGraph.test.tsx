import React from 'react';
import { act, cleanup, fireEvent, render } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TopologyGraph, {
  TOPOLOGY_CANVAS_EDGE_THRESHOLD,
  TOPOLOGY_SHARED_ICON_DEFS_THRESHOLD,
  TOPOLOGY_ZOOM_SETTLE_DEBOUNCE_MS,
  clipSegmentToRect,
  computeRoutePoints,
  measureTopologyHostnameBox,
} from './TopologyGraph';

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


it('creates only visible port labels and preserves nodes through auto, hidden and visible modes', () => {
  const devices = [makeDevice(0), makeDevice(1), makeDevice(2)];
  const links = [makeLink(0, 1), makeLink(0, 2)];
  const page = (selectedLinkKey: string | null) => (
    <TopologyGraph devices={devices} links={links} selectedLinkKey={selectedLinkKey} canvasEdgeThreshold={1} />
  );
  const { container, rerender } = render(page(null));
  const initial = container.querySelector('.topology-node');
  const labels = () => container.querySelectorAll('.topology-port-label-group');
  expect(labels()).toHaveLength(0);
  rerender(page('link-0-1'));
  expect(labels()).toHaveLength(1);
  expect(labels()[0].querySelectorAll('.topology-port-endpoint-label')).toHaveLength(2);
  const toggle = container.querySelector('button[title^="切换端口标签"]')!;
  fireEvent.click(toggle);
  expect(labels()).toHaveLength(0);
  fireEvent.click(toggle);
  expect(labels()).toHaveLength(2);
  fireEvent.click(toggle);
  rerender(page(null));
  expect(labels()).toHaveLength(0);
  expect(container.querySelector('.topology-node')).toBe(initial);
});

describe('TopologyGraph PR01 performance & correctness helpers', () => {
  it('clips segments via Liang-Barsky including both-ends-offscreen crossings and preserves dash phase u0', () => {
    // Fully inside
    expect(clipSegmentToRect(10, 20, 80, 90, 0, 0, 100, 100)).toEqual([10, 20, 80, 90, 0, 1]);
    // Both endpoints outside, crossing viewport diagonally through center
    const diag = clipSegmentToRect(-100, -100, 200, 200, 0, 0, 100, 100);
    expect(diag).not.toBeNull();
    expect(diag![0]).toBeCloseTo(0);
    expect(diag![1]).toBeCloseTo(0);
    expect(diag![2]).toBeCloseTo(100);
    expect(diag![3]).toBeCloseTo(100);
    expect(diag![4]).toBeCloseTo(1 / 3);
    expect(diag![5]).toBeCloseTo(2 / 3);
    // Both endpoints outside, crossing horizontally
    const horiz = clipSegmentToRect(-50, 40, 150, 40, 0, 0, 100, 100);
    expect(horiz).toEqual([0, 40, 100, 40, 0.25, 0.75]);
    // Both endpoints outside, crossing vertically
    const vert = clipSegmentToRect(50, -100, 50, 300, 0, 0, 100, 100);
    expect(vert).toEqual([50, 0, 50, 100, 0.25, 0.5]);
    // Completely outside (diagonal missing corner & parallel outside)
    expect(clipSegmentToRect(-100, 50, -10, 200, 0, 0, 100, 100)).toBeNull();
    expect(clipSegmentToRect(0, -10, 100, -10, 0, 0, 100, 100)).toBeNull();
    // Degenerate zero-length point inside vs outside
    expect(clipSegmentToRect(50, 50, 50, 50, 0, 0, 100, 100)).toEqual([50, 50, 50, 50, 0, 1]);
    expect(clipSegmentToRect(150, 50, 150, 50, 0, 0, 100, 100)).toBeNull();
  });

  it('measures single-line, multi-line, and CJK hostnames deterministically without DOM getBBox', () => {
    expect(measureTopologyHostnameBox(undefined, null)).toEqual({ x: -24, y: -6, width: 48, height: 14 });
    const ascii = measureTopologyHostnameBox(['SW-CORE-01'], null);
    const cjk = measureTopologyHostnameBox(['核心交换机一二三四五'], null);
    const multi = measureTopologyHostnameBox(['SW-ACCESS-FLOOR1-', 'RACK02-01'], null);
    expect(ascii.width).toBeGreaterThan(0);
    expect(cjk.width).toBeGreaterThan(ascii.width);
    expect(multi.height).toBeGreaterThan(ascii.height + 10);
    expect(multi.x).toBeCloseTo(-multi.width / 2);
    // Verify Canvas 2D measureText path when ctx is available
    const mockCtx = {
      font: '',
      measureText: vi.fn((text: string) => ({ width: text.length * 8 })),
    } as unknown as CanvasRenderingContext2D;
    const measured = measureTopologyHostnameBox(['ABCDE'], { ctx: mockCtx, lineHeight: 16 });
    expect(measured.width).toBe(40);
    expect(measured.height).toBe(16);
  });

  it('mounts lazy selection rings/fallback/leaders, flattens labels, renders direct <image> (no <use> shadow DOM), and avoids 1-line <tspan>', () => {
    const devices = Array.from({ length: 12 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 11 }, (_, i) => makeLink(i % 2, i + 1));
    const sharedIcon = 'data:image/svg+xml;base64,PHN2Zy8+';
    const topologyIcons = {
      catalog: null,
      reload: vi.fn().mockResolvedValue(undefined),
      iconUrl: () => sharedIcon,
      customIconUrl: () => undefined,
    };
    const { container, rerender } = render(
      <TopologyGraph devices={devices} links={links} language="zh" topologyIcons={topologyIcons} selectedNodeId={null} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    // DOM diet checks (Tier 1 + Tier 2a, direct <image> avoids +20k Shadow DOM nodes in Chromium)
    expect(svg.querySelectorAll('g.topology-node')).toHaveLength(12);
    expect(svg.querySelectorAll('.topology-selection-ring')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-device-icon-hit')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-device-icon-fallback')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-device-glyph')).toHaveLength(0);
    expect(svg.querySelectorAll('g.topology-device-label')).toHaveLength(0);
    expect(svg.querySelectorAll('use.topology-device-icon')).toHaveLength(0);
    expect(svg.querySelectorAll('image.topology-device-icon')).toHaveLength(12);
    expect(svg.querySelectorAll('text.topology-device-label-text tspan')).toHaveLength(0);
    expect(svg.querySelector('image.topology-device-icon')?.getAttribute('pointer-events')).toBe('all');

    // Selecting dev-0 lazily mounts rings ONLY for dev-0 + its direct neighbors
    rerender(
      <TopologyGraph devices={devices} links={links} language="zh" topologyIcons={topologyIcons} selectedNodeId="dev-0" />,
    );
    const ringsOnSelect = svg.querySelectorAll('.topology-selection-ring');
    expect(ringsOnSelect.length).toBeGreaterThan(1);
    expect(ringsOnSelect.length).toBeLessThan(12);
    const selectedEl = svg.querySelector('g.topology-node.topology-node-selected');
    expect(selectedEl?.firstElementChild?.classList.contains('topology-selection-ring')).toBe(true);

    // Clearing selection removes all selection rings cleanly
    rerender(
      <TopologyGraph devices={devices} links={links} language="zh" topologyIcons={topologyIcons} selectedNodeId={null} />,
    );
    expect(svg.querySelectorAll('.topology-selection-ring')).toHaveLength(0);
  });

  it('toggles preview pointer-events/will-change during >=1000-node wheel zoom, uses shared <defs><image> + <use>, and cleans up on debounced settle & unmount', () => {
    vi.useFakeTimers();
    try {
      const devices = Array.from({ length: TOPOLOGY_SHARED_ICON_DEFS_THRESHOLD }, (_, i) => makeDevice(i, i < 20 ? 'distribution' : 'access'));
      const links = Array.from({ length: 980 }, (_, i) => makeLink(i % 20, i + 20));
      const sharedIcon = 'data:image/svg+xml;base64,PHN2Zy8+';
      const topologyIcons = {
        catalog: null,
        reload: vi.fn().mockResolvedValue(undefined),
        iconUrl: () => sharedIcon,
        customIconUrl: () => undefined,
      };
      const { container, unmount } = render(
        <TopologyGraph devices={devices} links={links} language="en" topologyIcons={topologyIcons} />,
      );
      const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
      const motion = container.querySelector('.topology-motion-layer') as HTMLDivElement;
      const world = svg.querySelector('.topology-world') as SVGGElement;
      const initialWorldT = world.getAttribute('transform');

      // >=1000 nodes uses shared <defs><image> + <use> (fast Blink raster/zoom at 10k)
      expect(svg.querySelectorAll('defs image')).toHaveLength(1);
      expect(svg.querySelectorAll('use.topology-device-icon')).toHaveLength(TOPOLOGY_SHARED_ICON_DEFS_THRESHOLD);
      expect(svg.querySelectorAll('g.topology-node > image.topology-device-icon')).toHaveLength(0);

      // Idle: no permanent will-change and pointer-events active
      expect(motion.style.willChange).not.toBe('transform');
      expect(svg.style.pointerEvents).not.toBe('none');

      // First wheel enters compositor preview
      fireEvent.wheel(svg, { deltaY: -40, clientX: 600, clientY: 380 });
      expect(svg.style.pointerEvents).toBe('none');
      expect(motion.style.willChange).toBe('transform');
      expect(motion.style.transform).toContain('translate3d(');

      // Mid-gesture wheel past d3.zoom's 150ms wheeldelay must NOT settle prematurely
      act(() => { vi.advanceTimersByTime(160); });
      fireEvent.wheel(svg, { deltaY: -40, clientX: 600, clientY: 380 });
      expect(svg.style.pointerEvents).toBe('none');
      expect(motion.style.willChange).toBe('transform');

      // After TOPOLOGY_ZOOM_SETTLE_DEBOUNCE_MS, preview settles and restores pointer-events & will-change
      act(() => { vi.advanceTimersByTime(TOPOLOGY_ZOOM_SETTLE_DEBOUNCE_MS + 30); });
      expect(svg.style.pointerEvents).toBe('');
      expect(motion.style.willChange).toBe('');
      expect(motion.style.transform).toBe('');
      expect(world.getAttribute('transform')).not.toBe(initialWorldT);

      // Start another preview and unmount mid-gesture -> clean restore with no timer leak
      fireEvent.wheel(svg, { deltaY: -40, clientX: 600, clientY: 380 });
      expect(svg.style.pointerEvents).toBe('none');
      unmount();
      act(() => { vi.advanceTimersByTime(500); });
    } finally {
      vi.useRealTimers();
    }
  });

  it('preserves delegated drag, node DOM reuse on mouseup settlement, and undo/redo parity in Canvas mode', async () => {
    const nodeCount = TOPOLOGY_CANVAS_EDGE_THRESHOLD + 6;
    const devices = Array.from({ length: nodeCount }, (_, i) => makeDevice(i, i < 4 ? 'core' : 'access'));
    const links = Array.from({ length: nodeCount - 1 }, (_, i) => makeLink(i % 4, i + 1));
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const targetNode = svg.querySelector('g.topology-node') as SVGGElement;
    const initialTransform = targetNode.getAttribute('transform');

    // Drag via delegated nodeLayer drag handler (dispatched on a child inside g.topology-node)
    const makeMouseEvent = (type: string, init: MouseEventInit) => {
      const ev = new MouseEvent(type, { bubbles: true, cancelable: true, ...init });
      Object.defineProperty(ev, 'view', { configurable: true, value: window });
      return ev;
    };
    const childHit = targetNode.querySelector('.topology-device-label-bg') || targetNode;
    childHit.dispatchEvent(makeMouseEvent('mousedown', { button: 0, buttons: 1, clientX: 100, clientY: 100 }));
    window.dispatchEvent(makeMouseEvent('mousemove', { button: 0, buttons: 1, clientX: 164, clientY: 148 }));
    window.dispatchEvent(makeMouseEvent('mouseup', { button: 0, buttons: 0, clientX: 164, clientY: 148 }));

    const movedTransform = targetNode.getAttribute('transform');
    expect(movedTransform).not.toBe(initialTransform);
    // Node DOM element was reused in-place on mouseup (no full SVG teardown)
    expect(svg.querySelector('g.topology-node')).toBe(targetNode);

    // Ctrl+Z undoes move in-place (reusing exact DOM node without full SVG teardown!), Ctrl+Y redoes in-place
    const defsBeforeUndo = svg.querySelector('defs');
    fireEvent.keyDown(window, { ctrlKey: true, code: 'KeyZ' });
    expect(svg.querySelector('defs')).toBe(defsBeforeUndo);
    expect(svg.querySelector('g.topology-node')).toBe(targetNode);
    expect(targetNode.getAttribute('transform')).toBe(initialTransform);
    fireEvent.keyDown(window, { ctrlKey: true, code: 'KeyY' });
    expect(svg.querySelector('defs')).toBe(defsBeforeUndo);
    expect(svg.querySelector('g.topology-node')).toBe(targetNode);
    expect(targetNode.getAttribute('transform')).toBe(movedTransform);
    // Flush d3-drag's 0ms click-suppression timer before subsequent tests
    await new Promise((resolve) => setTimeout(resolve, 10));
  });

  it('patches status/telemetry/anomaly and linkColorMode in-place without destroying SVG DOM (PR02)', () => {
    const devices = Array.from({ length: 12 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 11 }, (_, i) => makeLink(i % 2, i + 1));
    const { container, rerender } = render(
      <TopologyGraph devices={devices} links={links} language="zh" />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const initialDefs = svg.querySelector('defs');
    const initialNodes = Array.from(svg.querySelectorAll('g.topology-node'));
    const firstDot = initialNodes[0].querySelector('.node-status-dot') as SVGCircleElement;
    expect(firstDot.getAttribute('fill')).toBe('#10b981');

    // Update 1 device status + collection anomaly
    const updatedDevices = devices.map((d, i) => (
      i === 0 ? { ...d, status: 'offline', topology_collection_status: 'failed' } : d
    ));
    rerender(<TopologyGraph devices={updatedDevices} links={[...links]} language="zh" />);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.querySelector('g.topology-node')).toBe(initialNodes[0]);
    expect(firstDot.getAttribute('fill')).toBe('#ef4444');
    expect(initialNodes[0].querySelector('.node-collection-anomaly-badge')).not.toBeNull();

    // Switch linkColorMode to load in-place without destroying SVG nodes
    const select = container.querySelector('select') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'load' } });
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.querySelector('g.topology-node')).toBe(initialNodes[0]);
  });

  it('keeps clicked device detail card open when hovering a link, and closes on Esc or empty-canvas click (PR03)', () => {
    const devices = Array.from({ length: 6 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 5 }, (_, i) => makeLink(i % 2, i + 1));
    const onClearSelection = vi.fn();
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" onClearSelection={onClearSelection} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const firstNode = svg.querySelector('g.topology-node') as SVGGElement;
    const firstLinkHit = svg.querySelector('path.link-hit') as SVGPathElement;

    // Click node -> detail card opens
    fireEvent.click(firstNode);
    expect(container.querySelector('aside[aria-label="设备详情"]')).not.toBeNull();

    // Hovering a link must NOT close the clicked device detail card
    fireEvent.pointerEnter(firstLinkHit);
    fireEvent.pointerMove(firstLinkHit);
    expect(container.querySelector('aside[aria-label="设备详情"]')).not.toBeNull();

    // Esc closes device detail card & clears selection
    fireEvent.keyDown(window, { key: 'Escape', code: 'Escape' });
    expect(container.querySelector('aside[aria-label="设备详情"]')).toBeNull();
    expect(onClearSelection).toHaveBeenCalledTimes(1);

    // Click node again, then click empty canvas -> closes device detail card
    fireEvent.click(firstNode);
    expect(container.querySelector('aside[aria-label="设备详情"]')).not.toBeNull();
    const downEv = new MouseEvent('mousedown', { bubbles: true, cancelable: true, button: 0, clientX: 5, clientY: 5 });
    Object.defineProperty(downEv, 'view', { configurable: true, value: window });
    svg.dispatchEvent(downEv);
    fireEvent.click(svg, { button: 0, clientX: 5, clientY: 5 });
    expect(container.querySelector('aside[aria-label="设备详情"]')).toBeNull();
  });

  it('separates opposite-direction parallel links (A->B and B->A) and fills Canvas export background white (PR04)', () => {
    const nodeA = { id: 'dev-a', x: 100, y: 100 };
    const nodeB = { id: 'dev-b', x: 300, y: 100 };
    const forward = computeRoutePoints(nodeA, nodeB, -12, 'straight');
    const reverse = computeRoutePoints(nodeB, nodeA, 12, 'straight');
    // Forward y must differ from reverse y by 24px (not collapse to identical y!)
    expect(Math.abs(forward[0][1] - reverse[0][1])).toBeCloseTo(24);

    // Canvas-mode SVG export sets .topology-canvas-background fill to #ffffff and restores transparent on cleanup
    const nodeCount = TOPOLOGY_CANVAS_EDGE_THRESHOLD + 4;
    const devices = Array.from({ length: nodeCount }, (_, i) => makeDevice(i, i < 4 ? 'core' : 'access'));
    const links = Array.from({ length: nodeCount - 1 }, (_, i) => makeLink(i % 4, i + 1));
    const { container } = render(<TopologyGraph devices={devices} links={links} language="zh" />);
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void };
    const bg = svg.querySelector('rect.topology-canvas-background') as SVGRectElement;
    expect(bg.getAttribute('fill')).toBe('transparent');
    const cleanupExport = svg.__injectTopologyExportEdges!();
    expect(bg.getAttribute('fill')).toBe('#ffffff');
    cleanupExport();
    expect(bg.getAttribute('fill')).toBe('transparent');
  });

  it('caps ultra-long uppercase hostnames via topologyLabelLayout wrapTopologyLabelLines and preserves full site name on wide frames (PR04)', () => {
    const longHost = 'CORE_DATACENTER_BUILDING01_FLOOR03_RACK12_SWITCH_VERY_LONG_HOSTNAME_9999';
    const devices = [
      { ...makeDevice(0, 'core'), hostname: longHost, site: 'Shanghai-Pudong-Primary-Datacenter-Hall-A', site_id: 'site-sh' },
      { ...makeDevice(1, 'access'), hostname: 'SW-ACCESS-01', site: 'Shanghai-Pudong-Primary-Datacenter-Hall-A', site_id: 'site-sh' },
    ];
    const links = [makeLink(0, 1)];
    const { container } = render(<TopologyGraph devices={devices} links={links} language="zh" />);
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const firstLabel = svg.querySelector('g.topology-node text.topology-device-label-text')!;
    const tspans = Array.from(firstLabel.querySelectorAll('tspan'));
    expect(tspans.length).toBeLessThanOrEqual(3);
    const siteSummaryText = svg.querySelector('.topology-site-summary text')?.textContent || '';
    // No 18-char fixed slicing ("Shanghai-Pudong-Pr...") on a wide 680+px frame
    expect(siteSummaryText).toContain('Shanghai-Pudong-Primary-Datacenter-Hall-A');
  });
});

describe('TopologyGraph TOPO-PR05 LOD, visuals, semantics & P1 overlay hooks', () => {
  it('keeps smartDetailMode=false 100% baseline-identical and switches cleanly when enabled/disabled', () => {
    const devices = [
      { ...makeDevice(0, 'core'), open_alert_count: 0 },
      { ...makeDevice(1, 'access'), status: 'offline', open_alert_count: 3, critical_open_alerts: 1, topology_collection_status: 'failed' },
      { ...makeDevice(2, 'access'), open_alert_count: 0 },
    ];
    const links = [makeLink(0, 1), makeLink(0, 2)];
    const { container, rerender } = render(
      <TopologyGraph devices={devices} links={links} language="zh" />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const initialDefs = svg.querySelector('defs');
    expect(svg.getAttribute('data-smart-detail')).toBe('false');
    expect(svg.getAttribute('data-lod-tier')).toBe('off');
    expect(container.querySelector('[data-testid="topology-lod-badge"]')).toBeNull();
    expect(svg.querySelectorAll('.topology-site-anomaly-badge')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-node-near-detail')).toHaveLength(0);

    // Enabling smartDetailMode activates LOD without rebuilding SVG defs
    rerender(<TopologyGraph devices={devices} links={links} language="zh" smartDetailMode={true} />);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.getAttribute('data-smart-detail')).toBe('true');
    expect(['overview', 'mid', 'near', 'fine']).toContain(svg.getAttribute('data-lod-tier'));
    expect(container.querySelector('[data-testid="topology-lod-badge"]')).not.toBeNull();
    expect(svg.querySelectorAll('.topology-site-anomaly-badge')).toHaveLength(1);

    // Turning smartDetailMode back off restores baseline cleanly
    rerender(<TopologyGraph devices={devices} links={links} language="zh" smartDetailMode={false} />);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.getAttribute('data-smart-detail')).toBe('false');
    expect(svg.getAttribute('data-lod-tier')).toBe('off');
    expect(container.querySelector('[data-testid="topology-lod-badge"]')).toBeNull();
    expect(svg.querySelectorAll('.topology-site-anomaly-badge')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-node-near-detail')).toHaveLength(0);
  });

  it('survives 30 rapid cross-tier zoom oscillations in smartDetailMode without losing selection, coordinates, or detail card', () => {
    const devices = Array.from({ length: 6 }, (_, i) => makeDevice(i, i < 2 ? 'core' : 'access'));
    const links = Array.from({ length: 5 }, (_, i) => makeLink(i % 2, i + 1));
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" smartDetailMode={true} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const nodes = Array.from(svg.querySelectorAll<SVGGElement>('g.topology-node'));
    const initialCoords = nodes.map((n) => n.getAttribute('transform'));
    const zoomInBtn = container.querySelector('button[aria-label="放大"]') as HTMLButtonElement;
    const zoomOutBtn = container.querySelector('button[aria-label="缩小"]') as HTMLButtonElement;

    // Select node 0 and open device detail card
    fireEvent.click(nodes[0]);
    expect(nodes[0].classList.contains('topology-node-selected')).toBe(true);
    expect(nodes[0].classList.contains('topology-lod-override')).toBe(true);
    expect(container.querySelector('aside[aria-label="设备详情"]')).not.toBeNull();

    // Perform 30 rapid cross-tier zoom-in / zoom-out cycles
    const seenTiers = new Set<string>();
    for (let cycle = 0; cycle < 30; cycle += 1) {
      const btn = cycle % 2 === 0 ? zoomInBtn : zoomOutBtn;
      for (let step = 0; step < 6; step += 1) {
        fireEvent.click(btn);
      }
      seenTiers.add(svg.getAttribute('data-lod-tier') || '');
    }
    expect(seenTiers.size).toBeGreaterThanOrEqual(2);

    // Selection, node coordinates, LOD override, and open detail card remain 100% intact
    const afterNodes = Array.from(svg.querySelectorAll<SVGGElement>('g.topology-node'));
    expect(afterNodes[0]).toBe(nodes[0]);
    expect(afterNodes[0].classList.contains('topology-node-selected')).toBe(true);
    expect(afterNodes[0].classList.contains('topology-lod-override')).toBe(true);
    expect(afterNodes.map((n) => n.getAttribute('transform'))).toEqual(initialCoords);
    expect(container.querySelector('aside[aria-label="设备详情"]')).not.toBeNull();
  });

  it('separates operational status, collection anomaly diamond, open alert count pill, and enforces local icon fallback on error', () => {
    const devices = [
      {
        ...makeDevice(0, 'core'),
        status: 'online',
        open_alert_count: 5,
        critical_open_alerts: 2,
        topology_collection_status: 'failed',
      },
      { ...makeDevice(1, 'access'), status: 'offline', open_alert_count: 0 },
    ];
    const links = [makeLink(0, 1)];
    const topologyIcons = {
      catalog: null,
      reload: vi.fn().mockResolvedValue(undefined),
      iconUrl: (d: { id: string }) => (d.id === 'dev-0' ? '/api/topology/icons/broken-custom.svg' : 'https://external.invalid/evil.svg'),
      customIconUrl: () => undefined,
    };
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" topologyIcons={topologyIcons} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const node0 = svg.querySelectorAll<SVGGElement>('g.topology-node')[0];
    const node1 = svg.querySelectorAll<SVGGElement>('g.topology-node')[1];

    // 3 distinct channels on node 0: status dot circle, collection diamond polygon, alert pill rect
    const statusDot = node0.querySelector('circle.node-status-dot');
    const anomalyDiamond = node0.querySelector('.node-collection-anomaly-badge polygon');
    const alertPill = node0.querySelector('.node-alert-count-badge rect');
    expect(statusDot).not.toBeNull();
    expect(anomalyDiamond).not.toBeNull();
    expect(alertPill).not.toBeNull();
    expect(node0.querySelector('.node-alert-count-badge text')?.textContent).toBe('5');
    // Healthy alert count = 0 mounts zero alert badge on node 1
    expect(node1.querySelector('.node-alert-count-badge')).toBeNull();

    // External URL on node 1 was blocked immediately and replaced with local icon
    const img1 = node1.querySelector('image.topology-device-icon') as SVGImageElement;
    expect(img1.getAttribute('href')).not.toContain('external.invalid');

    // Firing error on node 0 custom icon triggers local fallback chain
    const img0 = node0.querySelector('image.topology-device-icon') as SVGImageElement;
    const beforeHref = img0.getAttribute('href');
    fireEvent.error(img0);
    const afterStep1 = img0.getAttribute('href');
    expect(afterStep1).not.toBe(beforeHref);
    expect(afterStep1).toBeTruthy();
    fireEvent.error(img0);
    expect(img0.getAttribute('href')?.startsWith('data:image/svg+xml')).toBe(true);
  });

  it('renders distinct dash, color, and midpoint marker for down vs inferred vs aggregate vs unknown/0%/high load links', () => {
    const devices = Array.from({ length: 5 }, (_, i) => makeDevice(i, i === 0 ? 'core' : 'access'));
    const links = [
      {
        ...makeLink(0, 1),
        link_key: 'l-down',
        operational_state: 'down' as const,
        evidence_status: 'bidirectional_confirmed' as const,
      },
      {
        ...makeLink(0, 2),
        link_key: 'l-inferred',
        inferred: true,
        operational_state: 'up' as const,
        evidence_status: 'single_sided_evidence' as const,
      },
      {
        ...makeLink(0, 3),
        link_key: 'l-zero',
        operational_state: 'up' as const,
        evidence_status: 'bidirectional_confirmed' as const,
        source_interface_snapshot: { maxUtilizationPct: 0 },
      },
      {
        ...makeLink(0, 4),
        link_key: 'l-agg-unknown',
        operational_state: 'up' as const,
        evidence_status: 'bidirectional_confirmed' as const,
        link_kind: 'aggregation' as const,
        source_aggregation_name: 'Eth-Trunk1',
        member_count: 2,
      },
    ];
    const { container } = render(
      <TopologyGraph devices={devices} links={links} language="zh" smartDetailMode={true} />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const select = container.querySelector('select') as HTMLSelectElement;
    fireEvent.change(select, { target: { value: 'load' } });

    const paths = Array.from(svg.querySelectorAll<SVGPathElement>('path.link-visible'));
    const downPath = paths.find((p) => p.getAttribute('data-link-semantic') === 'down')!;
    const inferredPath = paths.find((p) => p.getAttribute('data-link-semantic') === 'inferred')!;
    const zeroPath = paths.find((p) => p.getAttribute('data-load-state') === 'zero')!;
    const unknownAggPath = paths.find((p) => p.getAttribute('data-link-semantic') === 'aggregation')!;

    expect(downPath.getAttribute('stroke-dasharray')).toBe('2,4');
    expect(inferredPath.getAttribute('stroke-dasharray')).toBe('6,5');
    expect(downPath.getAttribute('stroke-dasharray')).not.toBe(inferredPath.getAttribute('stroke-dasharray'));
    expect(svg.querySelectorAll('.topology-link-down-badge')).toHaveLength(1);
    expect(svg.querySelectorAll('.topology-link-aggregate-track')).toHaveLength(1);
    expect(zeroPath.getAttribute('stroke')).toBe('#16a34a');
    expect(unknownAggPath.getAttribute('stroke')).toBe('#64748b');
    expect(unknownAggPath.getAttribute('data-load-state')).toBe('unknown');
    expect(svg.querySelector('.topology-link-semantic-legend')).not.toBeNull();
  });

  it('triggers onDeviceContextMenu on both right-click (preventDefault) and keyboard ContextMenu / Shift+F10', () => {
    const devices = [makeDevice(0, 'core'), makeDevice(1, 'access')];
    const links = [makeLink(0, 1)];
    const onDeviceContextMenu = vi.fn();
    const { container } = render(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        selectedNodeId="dev-0"
        onDeviceContextMenu={onDeviceContextMenu}
      />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const firstNode = svg.querySelector('g.topology-node') as SVGGElement;

    // 1. Right-click with preventDefault()
    const ctxEvent = new MouseEvent('contextmenu', { bubbles: true, cancelable: true, clientX: 320, clientY: 210 });
    const notCancelled = firstNode.dispatchEvent(ctxEvent);
    expect(notCancelled).toBe(false);
    expect(ctxEvent.defaultPrevented).toBe(true);
    expect(onDeviceContextMenu).toHaveBeenCalledTimes(1);
    expect(onDeviceContextMenu).toHaveBeenLastCalledWith(
      expect.objectContaining({ id: 'dev-0' }),
      { x: 320, y: 210 },
    );

    // 2. Keyboard ContextMenu key on selected node
    fireEvent.keyDown(window, { key: 'ContextMenu' });
    expect(onDeviceContextMenu).toHaveBeenCalledTimes(2);
    expect(onDeviceContextMenu.mock.calls[1][0].id).toBe('dev-0');

    // 3. Keyboard Shift+F10 on selected node
    fireEvent.keyDown(window, { key: 'F10', shiftKey: true });
    expect(onDeviceContextMenu).toHaveBeenCalledTimes(3);
    expect(onDeviceContextMenu.mock.calls[2][0].id).toBe('dev-0');
  });

  it('applies and cleanly clears impactHighlight and pathHighlight overlays without rebuilding SVG DOM', () => {
    const devices = Array.from({ length: 6 }, (_, i) => makeDevice(i, i === 0 ? 'core' : 'access'));
    const links = Array.from({ length: 5 }, (_, i) => makeLink(0, i + 1));
    const { container, rerender } = render(
      <TopologyGraph devices={devices} links={links} language="zh" />,
    );
    const svg = container.querySelector('svg.topology-graph-svg') as SVGSVGElement;
    const initialDefs = svg.querySelector('defs');
    const initialNodes = Array.from(svg.querySelectorAll('g.topology-node'));

    // Apply impactHighlight with all 5 categories
    rerender(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        impactHighlight={{
          targetIds: ['dev-0'],
          directAdjacentIds: ['dev-1'],
          potentialImpactIds: ['dev-2'],
          alternatePathIds: ['dev-3'],
          insufficientEvidenceIds: ['dev-4'],
          affectedEdgeKeys: ['link-0-1', 'link-0-2'],
        }}
      />,
    );
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.getAttribute('data-impact-active')).toBe('true');
    expect(svg.querySelectorAll('.topology-impact-ring')).toHaveLength(5);
    expect(initialNodes[0].getAttribute('data-impact-category')).toBe('target');
    expect(initialNodes[1].getAttribute('data-impact-category')).toBe('direct_adjacent');
    expect(initialNodes[2].getAttribute('data-impact-category')).toBe('potential_impact');
    expect(initialNodes[3].getAttribute('data-impact-category')).toBe('alternate_path');
    expect(initialNodes[4].getAttribute('data-impact-category')).toBe('insufficient_evidence');
    expect(svg.querySelectorAll('path.link-visible.topology-link-impact-affected')).toHaveLength(2);

    // Clear impactHighlight -> zero leftover rings/attrs/classes
    rerender(<TopologyGraph devices={devices} links={links} language="zh" impactHighlight={null} />);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.hasAttribute('data-impact-active')).toBe(false);
    expect(svg.querySelectorAll('.topology-impact-ring')).toHaveLength(0);
    expect(svg.querySelectorAll('[data-impact-category]')).toHaveLength(0);
    expect(svg.querySelectorAll('path.link-visible.topology-link-impact-affected')).toHaveLength(0);

    // Apply pathHighlight (incomplete path with stopReason)
    rerender(
      <TopologyGraph
        devices={devices}
        links={links}
        language="zh"
        pathHighlight={{
          hopDeviceIds: ['dev-1', 'dev-0', 'dev-2'],
          hopEdgeKeys: ['link-0-1', 'link-0-2'],
          complete: false,
          stopReason: 'Missing ARP entry',
        }}
      />,
    );
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.getAttribute('data-path-active')).toBe('true');
    expect(svg.querySelectorAll('.topology-path-ring')).toHaveLength(3);
    expect(svg.querySelectorAll('.topology-path-hop-badge')).toHaveLength(3);
    expect(initialNodes[1].getAttribute('data-path-hop')).toBe('1');
    expect(initialNodes[0].getAttribute('data-path-hop')).toBe('2');
    expect(initialNodes[2].getAttribute('data-path-hop')).toBe('3');
    expect(initialNodes[2].getAttribute('data-path-incomplete')).toBe('true');
    expect(svg.querySelectorAll('path.link-visible.topology-link-path-hop')).toHaveLength(2);

    // Clear pathHighlight -> restores original graph cleanly
    rerender(<TopologyGraph devices={devices} links={links} language="zh" pathHighlight={null} />);
    expect(svg.querySelector('defs')).toBe(initialDefs);
    expect(svg.hasAttribute('data-path-active')).toBe(false);
    expect(svg.querySelectorAll('.topology-path-ring')).toHaveLength(0);
    expect(svg.querySelectorAll('.topology-path-hop-badge')).toHaveLength(0);
    expect(svg.querySelectorAll('[data-path-hop]')).toHaveLength(0);
    expect(svg.querySelectorAll('path.link-visible.topology-link-path-hop')).toHaveLength(0);
  });
});
