const INVALID_FILENAME_CHARS = /[<>:"/\\|?*\u0000-\u001f]/g;
const TOPOLOGY_EXPORT_TARGET_LONG_EDGE = 4096;
const TOPOLOGY_EXPORT_MIN_PIXEL_RATIO = 3;
const TOPOLOGY_EXPORT_MAX_PIXEL_RATIO = 5;
const TOPOLOGY_EXPORT_MAX_PIXELS = 16_000_000;
const TOPOLOGY_EXPORT_MAX_CANVAS_DIMENSION = 32_767;
const TOPOLOGY_EXPORT_CONTENT_PADDING = 72;
export const TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS = 1_000;
const SVG_NAMESPACE = 'http://www.w3.org/2000/svg';
const XLINK_NAMESPACE = 'http://www.w3.org/1999/xlink';

export interface TopologyExportLegendConfig {
  title: string;
  tiers: ReadonlyArray<{ label: string; color: string }>;
}

export interface PrepareTopologySvgExportOptions {
  legend?: TopologyExportLegendConfig;
}

export const sanitizeTopologyFilenamePart = (value: unknown): string => {
  const normalized = String(value ?? '') .trim() .replace(INVALID_FILENAME_CHARS, '-') .replace(/\s+/g, '_') .replace(/[. ]+$/g, '');
  return normalized || 'all-sites';
};

export const getTopologyExportTimestamp = (date = new Date()): string => {
  const pad = (value: number) => String(value).padStart(2, '0');
  return `${date.getFullYear()}${pad(date.getMonth() + 1)}${pad(date.getDate())}_${pad(date.getHours())}${pad(date.getMinutes())}${pad(date.getSeconds())}`;
};

export const buildTopologyExportFilename = (siteLabel: unknown, extension: string): string => {
  const safeExtension = String(extension || 'png').replace(/[^a-z0-9]/gi, '') || 'png';
  return `${sanitizeTopologyFilenamePart(siteLabel)}-拓扑图-${getTopologyExportTimestamp()}.${safeExtension}`;
};

type Matrix2D = { a: number; b: number; c: number; d: number; e: number; f: number };
type ExportBounds = { minX: number; minY: number; maxX: number; maxY: number };

const invertMatrix = (matrix: Matrix2D): Matrix2D | null => {
  const determinant = matrix.a * matrix.d - matrix.b * matrix.c;
  if (!Number.isFinite(determinant) || Math.abs(determinant) < Number.EPSILON) return null;
  return {
    a: matrix.d / determinant,
    b: -matrix.b / determinant,
    c: -matrix.c / determinant,
    d: matrix.a / determinant,
    e: (matrix.c * matrix.f - matrix.d * matrix.e) / determinant,
    f: (matrix.b * matrix.e - matrix.a * matrix.f) / determinant,
  };
};

const multiplyMatrices = (left: Matrix2D, right: Matrix2D): Matrix2D => ({
  a: left.a * right.a + left.c * right.b,
  b: left.b * right.a + left.d * right.b,
  c: left.a * right.c + left.c * right.d,
  d: left.b * right.c + left.d * right.d,
  e: left.a * right.e + left.c * right.f + left.e,
  f: left.b * right.e + left.d * right.f + left.f,
});

const includeTransformedBounds = (
  union: ExportBounds | null,
  box: DOMRect | SVGRect,
  matrix: Matrix2D,
): ExportBounds | null => {
  const corners = [
    { x: box.x, y: box.y },
    { x: box.x + box.width, y: box.y },
    { x: box.x, y: box.y + box.height },
    { x: box.x + box.width, y: box.y + box.height },
  ].map((point) => ({x: matrix.a * point.x + matrix.c * point.y + matrix.e, y: matrix.b * point.x + matrix.d * point.y + matrix.f,}));
  const points = corners.filter((point) => Number.isFinite(point.x) && Number.isFinite(point.y));
  if (points.length !== 4) return union;
  const minX = Math.min(...points.map((point) => point.x));
  const minY = Math.min(...points.map((point) => point.y));
  const maxX = Math.max(...points.map((point) => point.x));
  const maxY = Math.max(...points.map((point) => point.y));
  if (maxX <= minX || maxY <= minY) return union;
  if (!union) return { minX, minY, maxX, maxY };
  return { minX: Math.min(union.minX, minX), minY: Math.min(union.minY, minY), maxX: Math.max(union.maxX, maxX), maxY: Math.max(union.maxY, maxY), };
};

const IDENTITY_MATRIX: Matrix2D = { a: 1, b: 0, c: 0, d: 1, e: 0, f: 0 };

const getWorldBounds = (world: SVGGElement): ExportBounds | null => {
  let bounds: ExportBounds | null = null;
  try {
    const hasCtm = typeof world.getCTM === 'function';
    const worldMatrix = hasCtm ? (world.getCTM() as Matrix2D | null) : IDENTITY_MATRIX;
    if (!worldMatrix) return null;
    const inverseWorldMatrix = invertMatrix(worldMatrix);
    if (!inverseWorldMatrix) return null;
    Array.from(world.children).forEach((child) => {
      if (child.classList.contains('topology-grid-background')) return;
      const graphic = child as SVGGraphicsElement;
      if (typeof graphic.getBBox !== 'function') return;
      const box = graphic.getBBox();
      if (!Number.isFinite(box.x) || !Number.isFinite(box.y)
        || !Number.isFinite(box.width) || !Number.isFinite(box.height)
        || box.width <= 0 || box.height <= 0) return;
      const childMatrix = hasCtm && typeof graphic.getCTM === 'function'
        ? (graphic.getCTM() as Matrix2D | null)
        : IDENTITY_MATRIX;
      if (!childMatrix) return;
      bounds = includeTransformedBounds(bounds, box, multiplyMatrices(inverseWorldMatrix, childMatrix));
    });
  } catch {
    return null;
  }
  return bounds;
};

const appendExportLegend = (
  exportSvg: SVGSVGElement,
  legend: TopologyExportLegendConfig,
  minX: number,
  minY: number,
  width: number,
  height: number,
): void => {
  if (exportSvg.querySelector('.topology-link-color-legend')) return;
  const doc = exportSvg.ownerDocument || document;
  const makeSvg = (tag: string, attrs: Record<string, string>, text?: string) => {
    const el = doc.createElementNS(SVG_NAMESPACE, tag);
    Object.entries(attrs).forEach(([k, v]) => el.setAttribute(k, v));
    if (text != null) el.textContent = text;
    return el;
  };
  const overlay = makeSvg('g', { class: 'topology-export-overlay', 'pointer-events': 'none' });
  const legendGroup = makeSvg('g', { transform: `translate(${minX + 16}, ${minY + Math.max(16, height - 50)})` });
  const boxWidth = Math.max(120, Math.min(Math.max(390, 76 + legend.tiers.length * 61), Math.max(120, width - 32)));
  legendGroup.appendChild(makeSvg('rect', {
    x: '0',
    y: '0',
    width: String(boxWidth),
    height: '34',
    rx: '10',
    fill: '#ffffff',
    'fill-opacity': '0.94',
    stroke: '#cbd5e1',
    'stroke-opacity': '0.9',
  }));
  legendGroup.appendChild(makeSvg('text', {
    x: '12',
    y: '21',
    fill: '#475569',
    'font-family': 'Segoe UI, Microsoft YaHei, sans-serif',
    'font-size': '10',
    'font-weight': '700',
  }, legend.title));
  legend.tiers.forEach((tier, i) => {
    const x = 76 + i * 61;
    if (x > width - 50) return;
    legendGroup.appendChild(makeSvg('line', {
      x1: String(x),
      y1: '17',
      x2: String(x + 18),
      y2: '17',
      stroke: tier.color,
      'stroke-width': tier.label === 'Unknown' || tier.label === '未知' ? '2' : '3',
      'stroke-linecap': 'round',
    }));
    legendGroup.appendChild(makeSvg('text', {
      x: String(x + 23),
      y: '21',
      fill: '#475569',
      'font-family': 'Segoe UI, Microsoft YaHei, sans-serif',
      'font-size': '9',
      'font-weight': '600',
    }, tier.label));
  });
  overlay.appendChild(legendGroup);
  exportSvg.appendChild(overlay);
};

const blobAsDataUrl = async (blob: Blob): Promise<string> => {
  const bytes = new Uint8Array(await blob.arrayBuffer());
  let binary = '';
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  const extensionMimeType = blob.type || 'application/octet-stream';
  return `data:${extensionMimeType};base64,${btoa(binary)}`;
};

const inlineLocalImages = async (svg: SVGSVGElement): Promise<void> => {
  if (typeof window === 'undefined' || typeof fetch === 'undefined') return;
  const urlCache = new Map<string, Promise<string | null>>();
  const images = Array.from(svg.querySelectorAll('image'));
  await Promise.all(images.map(async (image) => {
    const originalUrl = image.getAttribute('href') || image.getAttributeNS(XLINK_NAMESPACE, 'href');
    if (!originalUrl || originalUrl.startsWith('data:') || originalUrl.startsWith('blob:')) return;
    let resolvedUrl: URL;
    try {
      resolvedUrl = new URL(originalUrl, document.baseURI);
    } catch {
      return;
    }
    if (!['http:', 'https:'].includes(resolvedUrl.protocol) || resolvedUrl.origin !== window.location.origin) return;
    let dataUrlRequest = urlCache.get(resolvedUrl.href);
    if (!dataUrlRequest) {
      dataUrlRequest = fetch(resolvedUrl.href, { credentials: 'same-origin' }) .then((response) => response.ok ? response.blob() : null)
        .then((blob) => blob ? blobAsDataUrl(blob) : null)
        .catch(() => null);
      urlCache.set(resolvedUrl.href, dataUrlRequest);
    }
    const dataUrl = await dataUrlRequest;
    if (!dataUrl) return;
    image.setAttribute('href', dataUrl);
    if (image.hasAttributeNS(XLINK_NAMESPACE, 'href')) {
      image.setAttributeNS(XLINK_NAMESPACE, 'xlink:href', dataUrl);
    }
  }));
};

/** Crop a cloned topology SVG to its visible world content and inline local device icons. */
export const prepareTopologySvgExport = async (
  svg: SVGSVGElement,
  options?: PrepareTopologySvgExportOptions,
): Promise<{ source: string; width: number; height: number } | null> => {
  const exportSvg = svg.cloneNode(true) as SVGSVGElement;
  const world = svg.querySelector<SVGGElement>('.topology-world');
  let minX = 0;
  let minY = 0;
  let width = Math.max(1, Number(svg.clientWidth) || Number(svg.getAttribute('width')) || 1);
  let height = Math.max(1, Number(svg.clientHeight) || Number(svg.getAttribute('height')) || 1);
  const background = exportSvg.querySelector<SVGRectElement>('.topology-canvas-background');
  if (world) {
    const bounds = getWorldBounds(world);
    if (bounds) {
      minX = Math.floor(bounds.minX - TOPOLOGY_EXPORT_CONTENT_PADDING);
      minY = Math.floor(bounds.minY - TOPOLOGY_EXPORT_CONTENT_PADDING);
      width = Math.ceil(bounds.maxX + TOPOLOGY_EXPORT_CONTENT_PADDING - minX);
      height = Math.ceil(bounds.maxY + TOPOLOGY_EXPORT_CONTENT_PADDING - minY);
      const exportWorld = exportSvg.querySelector<SVGGElement>('.topology-world');
      exportWorld?.removeAttribute('transform');
      exportWorld?.querySelectorAll('.topology-grid-background').forEach((element) => element.remove());
      background?.setAttribute('x', String(minX));
      background?.setAttribute('y', String(minY));
      background?.setAttribute('width', String(width));
      background?.setAttribute('height', String(height));
      exportSvg.setAttribute('viewBox', `${minX} ${minY} ${width} ${height}`);
      exportSvg.setAttribute('width', String(width));
      exportSvg.setAttribute('height', String(height));
    }
  }
  if (background && String(background.getAttribute('fill') || '').trim().toLowerCase() === 'transparent') {
    background.setAttribute('fill', '#ffffff');
  }
  if (options?.legend) {
    appendExportLegend(exportSvg, options.legend, minX, minY, width, height);
  }
  await inlineLocalImages(exportSvg);
  const source = new XMLSerializer().serializeToString(exportSvg);
  let serialized = source;
  if (!serialized.match(/^<svg[^>]+xmlns="http:\/\/www\.w3\.org\/2000\/svg"/)) {
    serialized = serialized.replace(/^<svg/, `<svg xmlns="${SVG_NAMESPACE}"`);
  }
  if (!serialized.match(/^<svg[^>]+xmlns:xlink="http:\/\/www\.w3\.org\/1999\/xlink"/)) {
    serialized = serialized.replace(/^<svg/, `<svg xmlns:xlink="${XLINK_NAMESPACE}"`);
  }
  return { source: serialized, width, height };
};

/**
 * Keep topology exports sharp enough for 4K viewing while bounding the bitmap
 * size so a very large graph does not exhaust the browser canvas memory.
 */
export const getTopologyExportPixelRatio = (width: number, height: number): number => {
  const sourceWidth = Math.max(1, Number(width) || 1);
  const sourceHeight = Math.max(1, Number(height) || 1);
  const sourcePixels = sourceWidth * sourceHeight;
  const targetRatio = TOPOLOGY_EXPORT_TARGET_LONG_EDGE / Math.max(sourceWidth, sourceHeight);
  const preferredRatio = Math.min( TOPOLOGY_EXPORT_MAX_PIXEL_RATIO, Math.max(TOPOLOGY_EXPORT_MIN_PIXEL_RATIO, targetRatio), );
  const memorySafeRatio = Math.sqrt(TOPOLOGY_EXPORT_MAX_PIXELS / sourcePixels);
  const longEdge = Math.max(sourceWidth, sourceHeight);
  const dimensionSafeRatio = TOPOLOGY_EXPORT_MAX_CANVAS_DIMENSION / longEdge;
  const safeRatio = Math.min(preferredRatio, memorySafeRatio, dimensionSafeRatio);
  const minimumRatio = sourcePixels <= TOPOLOGY_EXPORT_MAX_PIXELS && longEdge <= TOPOLOGY_EXPORT_MAX_CANVAS_DIMENSION ? 1 : Number.EPSILON;
  return Math.max(minimumRatio, safeRatio);
};

export const getTopologyExportCanvasSize = (
  width: number,
  height: number,
): { width: number; height: number; pixelRatio: number } => {
  const sourceWidth = Math.max(1, Number(width) || 1);
  const sourceHeight = Math.max(1, Number(height) || 1);
  const pixelRatio = getTopologyExportPixelRatio(sourceWidth, sourceHeight);
  const canvasWidth = Math.max(1, Math.min(TOPOLOGY_EXPORT_MAX_CANVAS_DIMENSION, Math.floor(sourceWidth * pixelRatio)));
  const canvasHeight = Math.max(1, Math.min(TOPOLOGY_EXPORT_MAX_CANVAS_DIMENSION, Math.floor(sourceHeight * pixelRatio)));
  return { width: canvasWidth, height: canvasHeight, pixelRatio };
};

export const scheduleBlobUrlRevoke = (
  url: string,
  delayMs = TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS,
): void => {
  if (!url || typeof URL === 'undefined' || typeof URL.revokeObjectURL !== 'function') return;
  const safeDelay = Math.max(100, Number.isFinite(delayMs) ? delayMs : TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS);
  if (typeof window !== 'undefined' && typeof window.setTimeout === 'function') {
    window.setTimeout(() => {
      try { URL.revokeObjectURL(url); } catch { /* ignore */ }
    }, safeDelay);
  } else {
    try { URL.revokeObjectURL(url); } catch { /* ignore */ }
  }
};

export const releaseTemporaryCanvas = (canvas: HTMLCanvasElement | null | undefined): void => {
  if (!canvas) return;
  try {
    canvas.width = 0;
    canvas.height = 0;
  } catch { /* ignore */ }
};

export const triggerTopologyFileDownload = (href: string, filename: string): void => {
  const anchor = document.createElement('a');
  anchor.download = filename;
  anchor.href = href;
  document.body.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
  }
};

export const downloadTopologySvgBlob = (
  source: string,
  filename: string,
  revokeDelayMs = TOPOLOGY_EXPORT_BLOB_REVOKE_DELAY_MS,
): void => {
  const url = URL.createObjectURL(new Blob([source], { type: 'image/svg+xml;charset=utf-8' }));
  try {
    triggerTopologyFileDownload(url, filename);
  } finally {
    scheduleBlobUrlRevoke(url, revokeDelayMs);
  }
};

export const renderTopologySvgToPngDataUrl = async (
  source: string,
  width: number,
  height: number,
  options?: { backgroundColor?: string; signal?: AbortSignal },
): Promise<string> => {
  if (options?.signal?.aborted) {
    throw new DOMException('Topology export aborted', 'AbortError');
  }
  const blobUrl = URL.createObjectURL(new Blob([source], { type: 'image/svg+xml;charset=utf-8' }));
  let canvas: HTMLCanvasElement | null = null;
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const image = new Image();
      const onAbort = () => {
        image.onload = null;
        image.onerror = null;
        reject(new DOMException('Topology export aborted', 'AbortError'));
      };
      if (options?.signal) {
        if (options.signal.aborted) {
          onAbort();
          return;
        }
        options.signal.addEventListener('abort', onAbort, { once: true });
      }
      const cleanupListeners = () => {
        options?.signal?.removeEventListener('abort', onAbort);
        image.onload = null;
        image.onerror = null;
      };
      image.onload = () => {
        cleanupListeners();
        resolve(image);
      };
      image.onerror = () => {
        cleanupListeners();
        reject(new Error('Failed to decode topology SVG for PNG export'));
      };
      image.src = blobUrl;
    });
    const { width: canvasWidth, height: canvasHeight } = getTopologyExportCanvasSize(width, height);
    canvas = document.createElement('canvas');
    canvas.width = canvasWidth;
    canvas.height = canvasHeight;
    const ctx = canvas.getContext('2d');
    if (!ctx) {
      throw new Error('Failed to acquire 2D canvas context for topology export');
    }
    ctx.fillStyle = options?.backgroundColor || '#ffffff';
    ctx.fillRect(0, 0, canvasWidth, canvasHeight);
    ctx.drawImage(img, 0, 0, canvasWidth, canvasHeight);
    return canvas.toDataURL('image/png');
  } finally {
    releaseTemporaryCanvas(canvas);
    try { URL.revokeObjectURL(blobUrl); } catch { /* ignore */ }
  }
};

