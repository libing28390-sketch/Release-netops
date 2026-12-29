import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  downloadTopologySvgBlob,
  getTopologyExportCanvasSize,
  getTopologyExportPixelRatio,
  prepareTopologySvgExport,
  renderTopologySvgToPngDataUrl,
  TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS,
} from './topologyExport';

const svgNamespace = 'http://www.w3.org/2000/svg';
const identity = { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 };
const translatedWorld = { a: 2, b: 0, c: 0, d: 2, e: 20, f: 40 };

const appendImage = (parent: Element, href: string) => {
  const image = document.createElementNS(svgNamespace, 'image');
  image.setAttribute('href', href);
  parent.appendChild(image);
  return image;
};

afterEach(() => { vi.unstubAllGlobals(); });

describe('prepareTopologySvgExport', () => {
  it('crops to world graphics, removes the zoom and grid, and keeps the current SVG visibility', async () => {
    const svg = document.createElementNS(svgNamespace, 'svg');
    svg.setAttribute('width', '800');
    svg.setAttribute('height', '600');
    const background = document.createElementNS(svgNamespace, 'rect');
    background.setAttribute('class', 'topology-canvas-background');
    svg.appendChild(background);
    const world = document.createElementNS(svgNamespace, 'g');
    world.setAttribute('class', 'topology-world');
    world.setAttribute('transform', 'translate(20 40) scale(2)');
    Object.defineProperty(world, 'getCTM', { value: () => translatedWorld });
    svg.appendChild(world);
    const grid = document.createElementNS(svgNamespace, 'rect');
    grid.setAttribute('class', 'topology-grid-background');
    Object.defineProperty(grid, 'getBBox', { value: () => ({ x: -2000, y: -2000, width: 4000, height: 4000 }) });
    world.appendChild(grid);
    const content = document.createElementNS(svgNamespace, 'g');
    Object.defineProperty(content, 'getBBox', { value: () => ({ x: 100, y: 200, width: 400, height: 300 }) });
    Object.defineProperty(content, 'getCTM', { value: () => translatedWorld });
    const hiddenLabel = document.createElementNS(svgNamespace, 'g');
    hiddenLabel.setAttribute('class', 'topology-port-label-group');
    hiddenLabel.setAttribute('display', 'none');
    content.appendChild(hiddenLabel);
    world.appendChild(content);
    const result = await prepareTopologySvgExport(svg);
    expect(result).not.toBeNull();
    expect(result?.width).toBe(544);
    expect(result?.height).toBe(444);
    const exportedSvg = new DOMParser().parseFromString(result!.source, 'image/svg+xml');
    const exportedWorld = exportedSvg.querySelector('.topology-world');
    expect(exportedSvg.documentElement.getAttribute('viewBox')).toBe('28 128 544 444');
    expect(exportedWorld?.hasAttribute('transform')).toBe(false);
    expect(exportedWorld?.querySelector('.topology-grid-background')).toBeNull();
    expect(exportedSvg.querySelector('.topology-port-label-group')?.getAttribute('display')).toBe('none');
    expect(exportedSvg.querySelector('.topology-canvas-background')?.getAttribute('x')).toBe('28');
    expect(exportedSvg.querySelector('.topology-canvas-background')?.getAttribute('y')).toBe('128');
    expect(exportedSvg.querySelector('.topology-canvas-background')?.getAttribute('width')).toBe('544');
    expect(exportedSvg.querySelector('.topology-canvas-background')?.getAttribute('height')).toBe('444');
  });
  it('inlines and deduplicates same-origin image assets while leaving external and data URLs alone', async () => {
    const svg = document.createElementNS(svgNamespace, 'svg');
    svg.setAttribute('width', '800');
    svg.setAttribute('height', '600');
    const world = document.createElementNS(svgNamespace, 'g');
    world.setAttribute('class', 'topology-world');
    Object.defineProperty(world, 'getCTM', { value: () => identity });
    svg.appendChild(world);
    const content = document.createElementNS(svgNamespace, 'g');
    Object.defineProperty(content, 'getBBox', { value: () => ({ x: 10, y: 20, width: 80, height: 60 }) });
    Object.defineProperty(content, 'getCTM', { value: () => identity });
    const localAsset = new URL('/assets/router.svg', window.location.href).href;
    appendImage(content, localAsset);
    appendImage(content, localAsset);
    appendImage(content, 'https://cdn.example.test/external.svg');
    appendImage(content, 'data:image/svg+xml;base64,PHN2Zy8+');
    world.appendChild(content);
    const fetchMock = vi.fn(async () => ({ ok: true, blob: async () => ({ type: 'image/svg+xml', arrayBuffer: async () => new TextEncoder().encode('<svg/>').buffer, }), }));
    vi.stubGlobal('fetch', fetchMock);
    const result = await prepareTopologySvgExport(svg);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const exportedSvg = new DOMParser().parseFromString(result!.source, 'image/svg+xml');
    const exportedImages = Array.from(exportedSvg.querySelectorAll('image'));
    expect(exportedImages[0].getAttribute('href')).toBe('data:image/svg+xml;base64,PHN2Zy8+');
    expect(exportedImages[1].getAttribute('href')).toBe('data:image/svg+xml;base64,PHN2Zy8+');
    expect(exportedImages[2].getAttribute('href')).toBe('https://cdn.example.test/external.svg');
    expect(exportedImages[3].getAttribute('href')).toBe('data:image/svg+xml;base64,PHN2Zy8+');
  });
  it('falls back to the current viewport when there are no measurable graphics', async () => {
    const svg = document.createElementNS(svgNamespace, 'svg');
    svg.setAttribute('width', '800');
    svg.setAttribute('height', '600');
    const world = document.createElementNS(svgNamespace, 'g');
    world.setAttribute('class', 'topology-world');
    world.setAttribute('transform', 'translate(8 12)');
    Object.defineProperty(world, 'getCTM', { value: () => identity });
    const empty = document.createElementNS(svgNamespace, 'g');
    Object.defineProperty(empty, 'getBBox', { value: () => ({ x: 0, y: 0, width: 0, height: 0 }) });
    world.appendChild(empty);
    svg.appendChild(world);
    const result = await prepareTopologySvgExport(svg);
    const exportedSvg = new DOMParser().parseFromString(result!.source, 'image/svg+xml');
    expect(result).toMatchObject({ width: 800, height: 600 });
    expect(exportedSvg.documentElement.getAttribute('viewBox')).toBeNull();
    expect(exportedSvg.querySelector('.topology-world')?.getAttribute('transform')).toBe('translate(8 12)');
  });
});

describe('getTopologyExportPixelRatio', () => {
  it('preserves crisp output for ordinary viewport-sized images', () => { expect(getTopologyExportPixelRatio(1200, 800)).toBeCloseTo(4096 / 1200); });
  it('reduces huge cropped exports to fit the browser canvas limits', () => {
    const width = 50_000;
    const height = 40_000;
    const ratio = getTopologyExportPixelRatio(width, height);
    expect(width * ratio).toBeLessThanOrEqual(32_767);
    expect(height * ratio).toBeLessThanOrEqual(32_767);
    expect(width * height * ratio ** 2).toBeLessThanOrEqual(16_000_000);
  });
});

describe('topology export canvas, legend, and Blob URL lifecycle', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('replaces transparent canvas background with white and appends legend only on cloned SVG', async () => {
    const svg = document.createElementNS(svgNamespace, 'svg');
    svg.setAttribute('width', '800');
    svg.setAttribute('height', '600');
    const background = document.createElementNS(svgNamespace, 'rect');
    background.setAttribute('class', 'topology-canvas-background');
    background.setAttribute('fill', 'transparent');
    svg.appendChild(background);
    const world = document.createElementNS(svgNamespace, 'g');
    world.setAttribute('class', 'topology-world');
    Object.defineProperty(world, 'getCTM', { value: () => identity });
    const content = document.createElementNS(svgNamespace, 'g');
    Object.defineProperty(content, 'getBBox', { value: () => ({ x: 0, y: 0, width: 300, height: 200 }) });
    Object.defineProperty(content, 'getCTM', { value: () => identity });
    world.appendChild(content);
    svg.appendChild(world);

    const result = await prepareTopologySvgExport(svg, {
      legend: { title: 'Bandwidth', tiers: [{ label: '1G', color: '#22c55e' }] },
    });
    expect(result).not.toBeNull();
    expect(background.getAttribute('fill')).toBe('transparent');
    expect(svg.querySelector('.topology-export-overlay')).toBeNull();
    const exportedSvg = new DOMParser().parseFromString(result!.source, 'image/svg+xml');
    expect(exportedSvg.querySelector('.topology-canvas-background')?.getAttribute('fill')).toBe('#ffffff');
    expect(exportedSvg.querySelector('.topology-export-overlay')).not.toBeNull();
  });

  it('bounds 10k-node and ultra-wide canvas export dimensions safely below 32767px and 16M pixels', () => {
    const huge = getTopologyExportCanvasSize(50_000, 40_000);
    expect(huge.width).toBeLessThanOrEqual(32_767);
    expect(huge.height).toBeLessThanOrEqual(32_767);
    expect(huge.width * huge.height).toBeLessThanOrEqual(16_000_000);

    const ultraWide = getTopologyExportCanvasSize(100_000, 500);
    expect(ultraWide.width).toBeLessThanOrEqual(32_767);
    expect(ultraWide.height).toBeGreaterThanOrEqual(1);
    expect(ultraWide.width * ultraWide.height).toBeLessThanOrEqual(16_000_000);
  });

  it('defers Blob URL revocation instead of immediate 0ms revoke even if click throws', () => {
    vi.useFakeTimers();
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-svg');
    const revokeUrl = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    downloadTopologySvgBlob('<svg/>', 'topo.svg');
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    vi.advanceTimersByTime(0);
    expect(revokeUrl).not.toHaveBeenCalled();
    vi.advanceTimersByTime(TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS);
    expect(revokeUrl).toHaveBeenCalledWith('blob:mock-svg');

    revokeUrl.mockClear();
    clickSpy.mockImplementation(() => { throw new Error('download blocked'); });
    expect(() => downloadTopologySvgBlob('<svg/>', 'topo.svg')).toThrow('download blocked');
    vi.advanceTimersByTime(TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS);
    expect(revokeUrl).toHaveBeenCalledWith('blob:mock-svg');
  });

  it('zeroes temporary canvas dimensions and revokes Blob URL in finally on both success and failure', async () => {
    const createUrl = vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:mock-png-svg');
    const revokeUrl = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const createdCanvases: HTMLCanvasElement[] = [];
    const origCreateElement = document.createElement.bind(document);
    let failDraw = false;
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => {
      const el = origCreateElement(tagName);
      if (tagName.toLowerCase() === 'canvas') {
        const canvas = el as HTMLCanvasElement;
        createdCanvases.push(canvas);
        vi.spyOn(canvas, 'getContext').mockReturnValue({
          fillStyle: '',
          fillRect: vi.fn(),
          drawImage: vi.fn(() => {
            if (failDraw) throw new Error('canvas_draw_failed');
          }),
        } as unknown as CanvasRenderingContext2D);
        vi.spyOn(canvas, 'toDataURL').mockReturnValue('data:image/png;base64,AAAA');
      }
      return el;
    }) as typeof document.createElement);

    class MockImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_value: string) {
        queueMicrotask(() => this.onload?.());
      }
    }
    vi.stubGlobal('Image', MockImage);

    const dataUrl = await renderTopologySvgToPngDataUrl('<svg/>', 50_000, 40_000);
    expect(dataUrl).toBe('data:image/png;base64,AAAA');
    expect(createUrl).toHaveBeenCalledTimes(1);
    expect(revokeUrl).toHaveBeenCalledWith('blob:mock-png-svg');
    expect(createdCanvases[0].width).toBe(0);
    expect(createdCanvases[0].height).toBe(0);

    failDraw = true;
    revokeUrl.mockClear();
    await expect(renderTopologySvgToPngDataUrl('<svg/>', 2000, 1000)).rejects.toThrow('canvas_draw_failed');
    expect(revokeUrl).toHaveBeenCalledWith('blob:mock-png-svg');
    expect(createdCanvases[1].width).toBe(0);
    expect(createdCanvases[1].height).toBe(0);
  });
});

