import * as THREE from 'three';
import type { DeviceHealthStatus } from '../../types';

export const DEFAULT_TEXTURE_CACHE_LIMIT = 128;

const textureCache = new Map<string, THREE.CanvasTexture>();
let textureCacheLimit = DEFAULT_TEXTURE_CACHE_LIMIT;
let textureCacheEvictions = 0;

function disposeTextureSafely(texture: THREE.CanvasTexture | undefined): void {
  if (texture && typeof texture.dispose === 'function') texture.dispose();
}

function evictOverflowTextures(): void {
  while (textureCache.size > textureCacheLimit) {
    const oldestKey = textureCache.keys().next().value;
    if (oldestKey === undefined) break;
    const evicted = textureCache.get(oldestKey);
    textureCache.delete(oldestKey);
    disposeTextureSafely(evicted);
    textureCacheEvictions += 1;
  }
}

export function getCachedTexture(key: string): THREE.CanvasTexture | undefined {
  const existing = textureCache.get(key);
  if (!existing) return undefined;
  textureCache.delete(key);
  textureCache.set(key, existing);
  return existing;
}

export function setCachedTexture(key: string, texture: THREE.CanvasTexture): THREE.CanvasTexture {
  const existing = textureCache.get(key);
  if (existing && existing !== texture) disposeTextureSafely(existing);
  textureCache.delete(key);
  textureCache.set(key, texture);
  evictOverflowTextures();
  return texture;
}

export function clearTextureCache(): void {
  for (const texture of textureCache.values()) disposeTextureSafely(texture);
  textureCache.clear();
  textureCacheEvictions = 0;
}

export function getTextureCacheStats(): { size: number; maxEntries: number; evictions: number } {
  return { size: textureCache.size, maxEntries: textureCacheLimit, evictions: textureCacheEvictions };
}

export function setTextureCacheLimit(maxEntries: number): void {
  textureCacheLimit = Number.isFinite(maxEntries) ? Math.max(1, Math.floor(maxEntries)) : DEFAULT_TEXTURE_CACHE_LIMIT;
  evictOverflowTextures();
}

export interface CanvasTextureOptions { repeat?: boolean; clampY?: boolean; srgb?: boolean; anisotropy?: number; repeatX?: number; repeatY?: number;}

export function configureCrispCanvasTexture(
  tex: THREE.CanvasTexture,
  options?: CanvasTextureOptions,
): THREE.CanvasTexture {
  const { repeat = false, clampY = false, srgb = true, anisotropy = 8, repeatX, repeatY } = options ?? {};
  if (repeat) {
    tex.wrapS = THREE.RepeatWrapping;
    tex.wrapT = clampY ? THREE.ClampToEdgeWrapping : THREE.RepeatWrapping;
  }
  if (repeatX !== undefined || repeatY !== undefined) {
    tex.repeat.set(repeatX ?? 1, repeatY ?? 1);
  }
  tex.generateMipmaps = true;
  tex.minFilter = THREE.LinearMipmapLinearFilter;
  tex.magFilter = THREE.LinearFilter;
  tex.anisotropy = anisotropy;
  if (srgb) tex.colorSpace = THREE.SRGBColorSpace;
  tex.needsUpdate = true;
  return tex;
}

/** Unified VRAM-bounded LRU CanvasTexture factory shared across single-rack and room 3D scenes. */
export function createCachedCanvasTexture(
  key: string,
  width: number,
  height: number,
  draw: (ctx: CanvasRenderingContext2D, w: number, h: number) => void,
  options?: CanvasTextureOptions,
): THREE.CanvasTexture {
  const cached = getCachedTexture(key);
  if (cached) return cached;
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d');
  if (ctx) draw(ctx, width, height);
  const tex = configureCrispCanvasTexture(new THREE.CanvasTexture(canvas), options);
  return setCachedTexture(key, tex);
}

function fillMetalPanel(ctx: CanvasRenderingContext2D, w: number, h: number, top: string, mid: string, bot: string) {
  const g = ctx.createLinearGradient(0, 0, 0, h);
  g.addColorStop(0, top);
  g.addColorStop(0.5, mid);
  g.addColorStop(1, bot);
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, w, h);
  ctx.strokeStyle = 'rgba(255,255,255,0.08)';
  ctx.lineWidth = 2;
  ctx.strokeRect(1, 1, w - 2, h - 2);
}

function drawLed(ctx: CanvasRenderingContext2D, x: number, y: number, color: string, active: boolean, r = 4) {
  ctx.fillStyle = active ? color : '#263445';
  ctx.beginPath();
  ctx.arc(x, y, r, 0, Math.PI * 2);
  ctx.fill();
  ctx.strokeStyle = active ? 'rgba(255,255,255,0.4)' : '#334155';
  ctx.lineWidth = 1;
  ctx.stroke();
}

function drawPortCage(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  active: boolean,
  ledY: number,
) {
  ctx.fillStyle = '#08101a';
  ctx.fillRect(x, y, w, h);
  ctx.strokeStyle = active ? '#38bdf8' : '#475569';
  ctx.lineWidth = active ? 1.4 : 1;
  ctx.strokeRect(x, y, w, h);
  ctx.fillStyle = '#142030';
  ctx.fillRect(x + 2, y + 3, Math.max(2, w - 4), Math.max(2, h - 6));
  drawLed(ctx, x + w / 2, ledY, active ? '#22c55e' : '#1e3a3a', active, Math.max(2, Math.min(3.5, w * 0.14)));
}

function drawFanGrid(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, fans: number) {
  const gap = 8;
  const fw = (w - gap * (fans - 1)) / fans;
  for (let i = 0; i < fans; i++) {
    const fx = x + i * (fw + gap);
    ctx.fillStyle = '#0c121c';
    ctx.fillRect(fx, y, fw, h);
    ctx.strokeStyle = '#334155';
    ctx.strokeRect(fx, y, fw, h);
    const cx = fx + fw / 2;
    const cy = y + h / 2;
    const r = Math.min(fw, h) * 0.36;
    ctx.strokeStyle = '#475569';
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(cx, cy, r * 0.45, 0, Math.PI * 2);
    ctx.stroke();
  }
}

export function getRackRailTexture(totalU = 42): THREE.CanvasTexture {
  const h = Math.min(2048, Math.max(512, totalU * 48));
  return createCachedCanvasTexture(`rack_rail_${totalU}`, 128, h, (ctx, w, ch) => {
    fillMetalPanel(ctx, w, ch, '#222b38', '#1a222d', '#151c26');
    const uH = ch / totalU;
    ctx.font = `bold ${Math.max(11, Math.min(20, Math.floor(uH * 0.44)))}px monospace`;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    for (let i = 0; i < totalU; i++) {
      const uNum = totalU - i;
      const y0 = i * uH;
      ctx.fillStyle = i % 2 === 0 ? 'rgba(255,255,255,0.03)' : 'rgba(0,0,0,0.08)';
      ctx.fillRect(0, y0, w, uH);
      ctx.strokeStyle = 'rgba(148,163,184,0.22)';
      ctx.beginPath();
      ctx.moveTo(0, y0);
      ctx.lineTo(w, y0);
      ctx.stroke();
      ctx.fillStyle = '#090e16';
      for (let hole = 0; hole < 3; hole++) {
        ctx.fillRect(14, y0 + uH * (0.2 + hole * 0.28), 12, Math.max(4, uH * 0.14));
      }
      ctx.fillStyle = uNum % 5 === 0 ? '#38bdf8' : '#cbd5e1';
      ctx.fillText(String(uNum), 80, y0 + uH * 0.5);
    }
  });
}

export function getNameplateTexture(name: string): THREE.CanvasTexture {
  return createCachedCanvasTexture(`nameplate_${name}`, 512, 96, (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#101826', '#0b1220', '#090f1a');
    ctx.fillStyle = '#0ea5e9';
    ctx.fillRect(0, 0, w, 5);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 34px system-ui, -apple-system, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(name || 'RACK', w / 2, h / 2 + 2);
  });
}

export function getHoneycombDoorTexture(): THREE.CanvasTexture {
  return createCachedCanvasTexture('honeycomb_door', 128, 128, (ctx, w, h) => {
    ctx.fillStyle = '#0c111a';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#04060a';
    const step = 16;
    for (let y = 0; y < h; y += step) {
      for (let x = 0; x < w; x += step) {
        const ox = (Math.floor(y / step) % 2) * (step / 2);
        ctx.beginPath();
        ctx.arc(x + ox, y + 6, 5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }, { repeat: true, repeatX: 6, repeatY: 16 });
}

export function getSwitchFrontTexture(
  deviceName = 'SWITCH',
  vendor = 'Huawei',
  model = 'CE6885',
  heightU = 1,
  connectedPortNumbers: number[] = [],
  healthStatus: DeviceHealthStatus = 'unknown',
): THREE.CanvasTexture {
  const portsKey = connectedPortNumbers.slice().sort((a, b) => a - b).join('_');
  const key = `switch_front_${deviceName}_${vendor}_${model}_${heightU}_${healthStatus}_${portsKey}`;
  const activeSet = new Set(connectedPortNumbers);
  return createCachedCanvasTexture(key, 1024, Math.min(512, Math.max(128, heightU * 128)), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#283344', '#1d2635', '#151d2a');
    ctx.fillStyle = '#e2e8f0';
    ctx.font = 'bold 18px system-ui, sans-serif';
    ctx.fillText(`${vendor} ${model}`.trim().slice(0, 26), 24, 30);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '13px monospace';
    ctx.fillText(deviceName.slice(0, 28), 24, 52);
    const statusColor = healthStatus === 'healthy' ? '#22c55e' : healthStatus === 'offline' ? '#ef4444' : '#f59e0b';
    drawLed(ctx, 30, h - 24, statusColor, true, 5);
    drawLed(ctx, 48, h - 24, '#38bdf8', true, 4);
    const cols = 24;
    const rows = 2;
    const startX = 240;
    const cellW = 24;
    const cellH = Math.min(24, (h - 40) / rows);
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const portNum = c * 2 + r + 1;
        const px = startX + c * (cellW + 3) + Math.floor(c / 6) * 10;
        const py = 26 + r * (cellH + 14);
        drawPortCage(ctx, px, py, cellW, cellH, activeSet.has(portNum), py + (r === 0 ? -7 : cellH + 7));
      }
    }
    // 4 uplink QSFP cages on the right
    for (let q = 0; q < 4; q++) {
      const qx = w - 120 + (q % 2) * 48;
      const qy = 26 + Math.floor(q / 2) * 40;
      drawPortCage(ctx, qx, qy, 40, 26, activeSet.has(49 + q), qy - 6);
    }
  });
}

export function getSwitchRearTexture(vendor = 'Huawei', model = 'CE6885', heightU = 1): THREE.CanvasTexture {
  return createCachedCanvasTexture(`switch_rear_${vendor}_${model}_${heightU}`, 1024, Math.max(128, heightU * 128), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#1e2736', '#151c28', '#101620');
    drawFanGrid(ctx, 28, 20, w * 0.52, h - 40, 4);
    for (let p = 0; p < 2; p++) {
      const px = w * 0.6 + p * 185;
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(px, 20, 170, h - 40);
      ctx.strokeStyle = p === 0 ? '#ef4444' : '#3b82f6';
      ctx.strokeRect(px, 20, 170, h - 40);
      drawLed(ctx, px + 18, 36, '#22c55e', true, 4);
      ctx.fillStyle = '#cbd5e1';
      ctx.font = 'bold 13px monospace';
      ctx.fillText(`PSU ${p + 1}`, px + 34, 41);
    }
  });
}

export function getServerFrontTexture(
  deviceName = 'SERVER',
  vendor = 'Dell',
  model = 'R760',
  heightU = 2,
): THREE.CanvasTexture {
  return createCachedCanvasTexture(`server_front_${deviceName}_${vendor}_${model}_${heightU}`, 1024, Math.min(512, Math.max(160, heightU * 128)), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#222b38', '#18202c', '#121822');
    const bays = heightU >= 2 ? 12 : 8;
    const rows = heightU >= 2 ? 2 : 1;
    const cols = Math.ceil(bays / rows);
    const padX = 96;
    const bw = (w - padX * 2 - (cols - 1) * 8) / cols;
    const bh = (h - 46 - (rows - 1) * 8) / rows;
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const bx = padX + c * (bw + 8);
        const by = 24 + r * (bh + 8);
        ctx.fillStyle = '#0d1420';
        ctx.fillRect(bx, by, bw, bh);
        ctx.strokeStyle = '#334155';
        ctx.strokeRect(bx, by, bw, bh);
        ctx.fillStyle = '#1e293b';
        ctx.fillRect(bx + 6, by + 6, bw - 26, bh - 12);
        drawLed(ctx, bx + bw - 10, by + 12, '#22c55e', true, 3);
        drawLed(ctx, bx + bw - 10, by + 24, '#38bdf8', (r + c) % 3 === 0, 2.5);
      }
    }
    ctx.fillStyle = '#e2e8f0';
    ctx.font = 'bold 14px system-ui, sans-serif';
    ctx.fillText(`${vendor} ${model}`.trim().slice(0, 18), 16, h / 2);
    drawLed(ctx, w - 34, h / 2, '#22c55e', true, 5);
  });
}

export function getServerRearTexture(vendor = 'Dell', model = 'R760', heightU = 2): THREE.CanvasTexture {
  return createCachedCanvasTexture(`server_rear_${vendor}_${model}_${heightU}`, 1024, Math.min(512, Math.max(160, heightU * 128)), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#1d2635', '#151c27', '#0f141e');
    // PCIe slots + I/O + dual PSU
    for (let s = 0; s < 4; s++) {
      ctx.fillStyle = '#0b111c';
      ctx.fillRect(28 + s * 145, 22, 132, h - 44);
      ctx.strokeStyle = '#475569';
      ctx.strokeRect(28 + s * 145, 22, 132, h - 44);
    }
    for (let p = 0; p < 2; p++) {
      const px = w - 280 + p * 130;
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(px, 22, 118, h - 44);
      ctx.strokeStyle = p === 0 ? '#ef4444' : '#3b82f6';
      ctx.strokeRect(px, 22, 118, h - 44);
      drawLed(ctx, px + 16, 38, '#22c55e', true, 4);
    }
  });
}

export function getGenericFrontTexture(
  deviceName = 'APPLIANCE',
  role = 'device',
  vendor = 'Generic',
  model = '',
  heightU = 1,
): THREE.CanvasTexture {
  return createCachedCanvasTexture(`generic_front_${deviceName}_${role}_${vendor}_${model}_${heightU}`, 1024, Math.max(128, heightU * 128), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#263142', '#1c2534', '#141b26');
    ctx.fillStyle = '#38bdf8';
    ctx.fillRect(16, 16, 6, h - 32);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 20px system-ui, sans-serif';
    ctx.fillText(deviceName.slice(0, 32), 36, h * 0.44);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px monospace';
    ctx.fillText(`${vendor} ${model} · ${role.toUpperCase()}`.trim().slice(0, 48), 36, h * 0.72);
    drawLed(ctx, w - 36, h / 2, '#22c55e', true, 5);
  });
}

export function getGenericRearTexture(vendor = 'Generic', heightU = 1): THREE.CanvasTexture {
  return createCachedCanvasTexture(`generic_rear_${vendor}_${heightU}`, 1024, Math.max(128, heightU * 128), (ctx, w, h) => {
    fillMetalPanel(ctx, w, h, '#1d2533', '#151c27', '#0f151f');
    drawFanGrid(ctx, 28, 20, w * 0.55, h - 40, 3);
    ctx.fillStyle = '#0f172a';
    ctx.fillRect(w - 220, 20, 190, h - 40);
    ctx.strokeStyle = '#475569';
    ctx.strokeRect(w - 220, 20, 190, h - 40);
  });
}

/** Transparent ink for the 12:1 enamel strip authored in the device GLB. */
export function getRealisticFaceplateSilkscreenTexture(
  vendor: string,
  model: string,
  name: string,
): THREE.CanvasTexture {
  const brand = vendor.trim().toUpperCase();
  const designation = model.trim() || name.trim();
  const label = [brand, designation].filter(Boolean).join('  ');
  return createCachedCanvasTexture(`rack_silk_${label}`, 576, 48, (ctx, w, h) => {
    ctx.textBaseline = 'middle';
    ctx.font = '600 30px system-ui, sans-serif';
    ctx.fillStyle = '#f2f6fa';
    ctx.fillText(label, h, h / 2, w - h * 1.4);
  });
}
