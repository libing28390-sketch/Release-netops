import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearTextureCache, DEFAULT_TEXTURE_CACHE_LIMIT, getNameplateTexture, getRackRailTexture, getRealisticFaceplateSilkscreenTexture, getTextureCacheStats, setTextureCacheLimit } from './textures';

function createMockCanvasContext(): CanvasRenderingContext2D {
  const gradientStub = { addColorStop: vi.fn() };
  const base: Record<string, unknown> = { createLinearGradient: vi.fn(() => gradientStub), createRadialGradient: vi.fn(() => gradientStub), };
  return new Proxy(base, {
    get(target, prop) {
      if (typeof prop === 'string' && prop in target) {
        return target[prop];
      }
      return vi.fn();
    },
    set(target, prop, value) {
      if (typeof prop === 'string') {
        target[prop] = value;
      }
      return true;
    },
  }) as unknown as CanvasRenderingContext2D;
}

describe('Rack3D texture cache (F-06)', () => {
  beforeEach(() => {
    clearTextureCache();
    setTextureCacheLimit(DEFAULT_TEXTURE_CACHE_LIMIT);
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation( () => createMockCanvasContext() as unknown as RenderingContext,);
  });
  afterEach(() => { clearTextureCache(); setTextureCacheLimit(DEFAULT_TEXTURE_CACHE_LIMIT); vi.restoreAllMocks(); });
  it('prints only the CMDB designation on the transparent GLB label area', () => {
    const ctx = createMockCanvasContext();
    ctx.fillText = vi.fn();
    ctx.fillRect = vi.fn();
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(ctx);
    const ink = getRealisticFaceplateSilkscreenTexture('h3c', 'S6800', 'leaf-01');
    expect(ctx.fillText).toHaveBeenCalledTimes(1);
    expect(vi.mocked(ctx.fillText).mock.calls[0][0]).toBe('H3C  S6800');
    expect(ctx.fillRect).not.toHaveBeenCalled();
    expect(getRealisticFaceplateSilkscreenTexture('h3c', 'S6800', 'leaf-02')).toBe(ink);
  });
  it('uses the device name when no model is available', () => {
    const ctx = createMockCanvasContext();
    ctx.fillText = vi.fn();
    vi.mocked(HTMLCanvasElement.prototype.getContext).mockReturnValue(ctx);
    getRealisticFaceplateSilkscreenTexture('', '', 'UPS-01');
    expect(vi.mocked(ctx.fillText).mock.calls[0][0]).toBe('UPS-01');
  });
  it('reuses the cached texture instance for identical keys without growing cache size', () => {
    const first = getNameplateTexture('RACK-A01');
    const second = getNameplateTexture('RACK-A01');
    const railFirst = getRackRailTexture(42);
    const railSecond = getRackRailTexture(42);
    expect(second).toBe(first);
    expect(railSecond).toBe(railFirst);
    expect(getTextureCacheStats()).toEqual({ size: 2, maxEntries: DEFAULT_TEXTURE_CACHE_LIMIT, evictions: 0, });
  });
  it('evicts the least-recently-used texture and calls dispose() when exceeding maxEntries', () => {
    setTextureCacheLimit(2);
    const texA = getNameplateTexture('RACK-A');
    const texB = getNameplateTexture('RACK-B');
    const disposeA = vi.spyOn(texA, 'dispose');
    const disposeB = vi.spyOn(texB, 'dispose');
    // Touch RACK-A so RACK-B becomes the least-recently-used entry.
    expect(getNameplateTexture('RACK-A')).toBe(texA);
    const texC = getNameplateTexture('RACK-C');
    const disposeC = vi.spyOn(texC, 'dispose');
    expect(disposeB).toHaveBeenCalledTimes(1);
    expect(disposeA).not.toHaveBeenCalled();
    expect(disposeC).not.toHaveBeenCalled();
    expect(getTextureCacheStats()).toEqual({ size: 2, maxEntries: 2, evictions: 1, });
    // RACK-A is still cached while RACK-B must be regenerated.
    expect(getNameplateTexture('RACK-A')).toBe(texA);
    const rebuiltB = getNameplateTexture('RACK-B');
    expect(rebuiltB).not.toBe(texB);
    expect(disposeC).toHaveBeenCalledTimes(1);
  });
  it('disposes all remaining textures and resets size on clearTextureCache()', () => {
    const texA = getNameplateTexture('RACK-1');
    const texB = getRackRailTexture(42);
    const disposeA = vi.spyOn(texA, 'dispose');
    const disposeB = vi.spyOn(texB, 'dispose');
    clearTextureCache();
    expect(disposeA).toHaveBeenCalledTimes(1);
    expect(disposeB).toHaveBeenCalledTimes(1);
    expect(getTextureCacheStats().size).toBe(0);
    expect(getTextureCacheStats().evictions).toBe(0);
  });
});

