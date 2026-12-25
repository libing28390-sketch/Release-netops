import * as THREE from 'three';
import { clearTextureCache, configureCrispCanvasTexture, createCachedCanvasTexture } from './utils/textures';

export { configureCrispCanvasTexture };

/**
 * Unified offline procedural PBR + Emissive textures for the 3D Data Center Hall.
 * Routed through utils/textures.ts bounded LRU cache so VRAM never leaks across room switches.
 */
export function disposeRoomTextureCaches(): void {
  clearTextureCache();
}

export function getRaisedFloorPbrTextures(themeMode: 'light' | 'dark' = 'light'): {map: THREE.CanvasTexture; roughnessMap: THREE.CanvasTexture;} {
  const isLight = themeMode === 'light';
  const map = createCachedCanvasTexture(`room_floor_map_${themeMode}`, 256, 256, (ctx, w, h) => {
    ctx.fillStyle = isLight ? '#e2e8f0' : '#182233';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = isLight ? '#eef2f7' : '#1e2b40';
    ctx.fillRect(4, 4, w - 8, h - 8);
    ctx.strokeStyle = isLight ? '#cbd5e1' : '#0f172a';
    ctx.lineWidth = 4;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.strokeStyle = isLight ? 'rgba(148,163,184,0.35)' : 'rgba(56,189,248,0.12)';
    ctx.lineWidth = 1;
    ctx.strokeRect(12, 12, w - 24, h - 24);
  }, { repeat: true, anisotropy: 8 });
  const roughnessMap = createCachedCanvasTexture(`room_floor_rough_${themeMode}`, 256, 256, (ctx, w, h) => {
    ctx.fillStyle = isLight ? '#999999' : '#777777';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#d4d4d4';
    ctx.lineWidth = 6;
    ctx.strokeRect(3, 3, w - 6, h - 6);
  }, { repeat: true, srgb: false, anisotropy: 4 });
  return { map, roughnessMap };
}

export function getPerforatedColdTileTexture(themeMode: 'light' | 'dark' = 'light'): THREE.CanvasTexture {
  const isLight = themeMode === 'light';
  return createCachedCanvasTexture(`room_perf_tile_${themeMode}`, 256, 256, (ctx, w, h) => {
    ctx.fillStyle = isLight ? '#cbd5e1' : '#1e293b';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = isLight ? '#64748b' : '#0b1322';
    for (let y = 18; y < h - 14; y += 16) {
      for (let x = 18; x < w - 14; x += 16) {
        ctx.fillRect(x, y, 8, 8);
      }
    }
    ctx.strokeStyle = isLight ? '#38bdf8' : '#0ea5e9';
    ctx.lineWidth = 4;
    ctx.strokeRect(4, 4, w - 8, h - 8);
  }, { repeat: true, anisotropy: 8 });
}

export function getWallPanelTexture(themeMode: 'light' | 'dark' = 'light'): THREE.CanvasTexture {
  const isLight = themeMode === 'light';
  return createCachedCanvasTexture(`room_wall_${themeMode}`, 256, 256, (ctx, w, h) => {
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, isLight ? '#f1f5f9' : '#1e293b');
    g.addColorStop(1, isLight ? '#dbe4ef' : '#0f172a');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = isLight ? 'rgba(100,116,139,0.28)' : 'rgba(148,163,184,0.14)';
    ctx.lineWidth = 2;
    ctx.strokeRect(4, 4, w - 8, h - 8);
    ctx.fillStyle = isLight ? '#cbd5e1' : '#0b1220';
    ctx.fillRect(0, h - 22, w, 22);
  }, { repeat: true, clampY: true, anisotropy: 4 });
}

export function getRackDoorTextures(): {populatedMap: THREE.CanvasTexture; populatedEmissive: THREE.CanvasTexture; emptyMap: THREE.CanvasTexture;} {
  const emptyMap = createCachedCanvasTexture('room_rack_door_empty', 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#0e1623';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#253244';
    ctx.fillRect(0, 0, 18, h);
    ctx.fillRect(w - 18, 0, 18, h);
    for (let u = 0; u < 42; u++) {
      const y = 14 + (u * (h - 28)) / 42;
      ctx.fillStyle = '#64748b';
      ctx.fillRect(6, y, 5, 3);
      ctx.fillRect(w - 11, y, 5, 3);
      ctx.fillStyle = 'rgba(148,163,184,0.08)';
      ctx.fillRect(20, y + 4, w - 40, 1.5);
    }
    ctx.strokeStyle = '#475569';
    ctx.lineWidth = 6;
    ctx.strokeRect(3, 3, w - 6, h - 6);
  });
  const populatedMap = createCachedCanvasTexture('room_rack_door_pop', 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#0f1726';
    ctx.fillRect(0, 0, w, h);
    for (let i = 0; i < 16; i++) {
      const y = 18 + i * 30;
      ctx.fillStyle = i % 3 === 0 ? '#1e293b' : '#162030';
      ctx.fillRect(18, y, w - 36, 24);
      ctx.strokeStyle = '#334155';
      ctx.strokeRect(18, y, w - 36, 24);
      ctx.fillStyle = '#090f19';
      for (let p = 0; p < 10; p++) ctx.fillRect(42 + p * 16, y + 6, 11, 12);
      ctx.fillStyle = i % 4 === 0 ? '#38bdf8' : '#10b981';
      ctx.fillRect(24, y + 9, 6, 6);
    }
    ctx.strokeStyle = '#475569';
    ctx.lineWidth = 6;
    ctx.strokeRect(3, 3, w - 6, h - 6);
  });
  const populatedEmissive = createCachedCanvasTexture('room_rack_door_emissive', 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);
    for (let i = 0; i < 16; i++) {
      const y = 18 + i * 30;
      ctx.fillStyle = i % 4 === 0 ? '#38bdf8' : '#22c55e';
      ctx.fillRect(24, y + 9, 6, 6);
      ctx.fillStyle = '#10b981';
      ctx.fillRect(w - 34, y + 10, 4, 4);
    }
  });
  return { populatedMap, populatedEmissive, emptyMap };
}

export function getRackFacadeTexture(variant: 'empty' | 'network' | 'chassis' | 'server'): THREE.CanvasTexture {
  if (variant === 'empty') return getRackDoorTextures().emptyMap;
  if (variant === 'network') return getRackDoorTextures().populatedMap;
  return createCachedCanvasTexture(`room_rack_facade_${variant}`, 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#0f1726';
    ctx.fillRect(0, 0, w, h);
    if (variant === 'chassis') {
      ctx.fillStyle = '#1e293b';
      ctx.fillRect(14, 14, w - 28, 70);
      ctx.fillStyle = '#ef4444';
      ctx.fillRect(18, 90, 62, 5);
      ctx.fillStyle = '#cbd5e1';
      ctx.font = 'bold 14px monospace';
      ctx.fillText('CORE CHASSIS', 92, 97);
      for (let s = 0; s < 8; s++) {
        const sx = 20 + s * 27;
        ctx.fillStyle = s === 3 || s === 4 ? '#94a3b8' : '#cbd5e1';
        ctx.fillRect(sx, 108, 23, 144);
        ctx.fillStyle = '#10b981';
        ctx.fillRect(sx + 8, 114, 6, 4);
        ctx.fillStyle = '#0f172a';
        for (let py = 126; py < 240; py += 14) ctx.fillRect(sx + 5, py, 13, 8);
      }
      for (let p = 0; p < 4; p++) {
        ctx.fillStyle = '#334155';
        ctx.fillRect(22 + p * 53, 420, 47, 66);
        ctx.fillStyle = p < 2 ? '#dc2626' : '#2563eb';
        ctx.fillRect(28 + p * 53, 472, 35, 5);
      }
    } else {
      for (let i = 0; i < 12; i++) {
        const y = 24 + i * 38;
        ctx.fillStyle = '#1f2b3d';
        ctx.fillRect(18, y, w - 36, 32);
        ctx.strokeStyle = '#475569';
        ctx.strokeRect(18, y, w - 36, 32);
        for (let d = 0; d < 8; d++) {
          ctx.fillStyle = '#0f172a';
          ctx.fillRect(26 + d * 24, y + 5, 20, 22);
          ctx.fillStyle = d % 3 === 0 ? '#10b981' : '#38bdf8';
          ctx.fillRect(28 + d * 24, y + 7, 3, 4);
        }
      }
    }
    ctx.strokeStyle = '#475569';
    ctx.lineWidth = 6;
    ctx.strokeRect(3, 3, w - 6, h - 6);
  });
}

export function getEquipmentFaceTexture(kind: 'crac' | 'pdf' | 'ups', label: string, metric: string): THREE.CanvasTexture {
  const accent = kind === 'crac' ? '#0ea5e9' : kind === 'pdf' ? '#f59e0b' : '#10b981';
  return createCachedCanvasTexture(`room_eq_${kind}_${label}_${metric}`, 256, 512, (ctx, w, h) => {
    const bg = ctx.createLinearGradient(0, 0, w, h);
    bg.addColorStop(0, kind === 'crac' ? '#cfd8e3' : '#1e293b');
    bg.addColorStop(1, kind === 'crac' ? '#9fb0c4' : '#0f172a');
    ctx.fillStyle = bg;
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#64748b';
    ctx.lineWidth = 6;
    ctx.strokeRect(3, 3, w - 6, h - 6);
    ctx.fillStyle = '#0b1220';
    ctx.fillRect(14, 14, w - 28, 64);
    ctx.fillStyle = accent;
    ctx.fillRect(14, 14, w - 28, 6);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 20px system-ui, sans-serif';
    ctx.fillText(label.slice(0, 16), 24, 48);
    ctx.fillStyle = accent;
    ctx.font = 'bold 16px monospace';
    ctx.fillText(metric.slice(0, 18), 24, 70);
    // Louver grille or breaker panel
    ctx.fillStyle = '#0f172a';
    for (let y = 104; y < h - 36; y += 16) ctx.fillRect(24, y, w - 48, 8);
  });
}

export function getEquipmentHmiTexture(kind: string, title: string, metric: string): THREE.CanvasTexture {
  const accent = kind === 'crac' ? '#0ea5e9' : kind === 'pdf' ? '#f59e0b' : kind === 'battery' ? '#fb923c' : kind === 'odf' ? '#eab308' : '#10b981';
  return createCachedCanvasTexture(`room_hmi_${kind}_${title}_${metric}`, 256, 112, (ctx, w, h) => {
    ctx.fillStyle = kind === 'odf' ? '#0b172a' : '#0b1320';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = accent;
    ctx.lineWidth = 4;
    ctx.strokeRect(3, 3, w - 6, h - 6);
    ctx.fillStyle = accent;
    ctx.font = 'bold 20px system-ui, sans-serif';
    ctx.fillText(title.slice(0, 18), 14, 38);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 20px monospace';
    ctx.fillText(metric.slice(0, 18), 14, 74);
    ctx.fillStyle = '#94a3b8';
    ctx.font = 'bold 12px system-ui, sans-serif';
    ctx.fillText(kind === 'odf' ? 'LC/UPC OPTICAL TRUNK' : 'FACILITY MODULE', 14, 98);
  });
}

export function getZoneFloorStencilTexture(
  label: string,
  sublabel: string,
  accentColor: string,
  themeMode: 'light' | 'dark',
): THREE.CanvasTexture {
  const isLight = themeMode === 'light';
  return createCachedCanvasTexture(`room_zone_${themeMode}_${label}_${sublabel}_${accentColor}`, 512, 96, (ctx, w, h) => {
    ctx.clearRect(0, 0, w, h);
    ctx.fillStyle = isLight ? 'rgba(255,255,255,0.88)' : 'rgba(15,23,42,0.84)';
    ctx.fillRect(8, 10, w - 16, h - 20);
    ctx.strokeStyle = accentColor;
    ctx.lineWidth = 4;
    ctx.strokeRect(8, 10, w - 16, h - 20);
    ctx.fillStyle = accentColor;
    ctx.fillRect(8, 10, 14, h - 20);
    ctx.fillStyle = isLight ? '#0f172a' : '#f8fafc';
    ctx.font = 'bold 34px system-ui, sans-serif';
    ctx.fillText(label, 36, 50);
    ctx.fillStyle = isLight ? '#475569' : accentColor;
    ctx.font = 'bold 20px monospace';
    ctx.fillText(sublabel, 36, 76);
  });
}

function radialTexture(key: string, size: number, stops: [number, string][]): THREE.CanvasTexture {
  return createCachedCanvasTexture(key, size, size, (ctx, w, h) => {
    const g = ctx.createRadialGradient(w / 2, h / 2, size * 0.05, w / 2, h / 2, size * 0.48);
    stops.forEach(([pos, col]) => g.addColorStop(pos, col));
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  });
}

export const getSoftContactShadowTexture = (): THREE.CanvasTexture =>
  radialTexture('room_contact_shadow', 128, [[0, 'rgba(0,0,0,0.48)'], [0.6, 'rgba(0,0,0,0.16)'], [1, 'rgba(0,0,0,0)']]);

export const getThermalPlumeTexture = (): THREE.CanvasTexture =>
  radialTexture('room_thermal_plume', 128, [[0, 'rgba(255,255,255,0.92)'], [0.4, 'rgba(255,255,255,0.45)'], [1, 'rgba(255,255,255,0)']]);

export const getFloorLightPoolTexture = (): THREE.CanvasTexture =>
  radialTexture('room_light_pool', 128, [[0, 'rgba(186,230,253,0.22)'], [0.5, 'rgba(56,189,248,0.08)'], [1, 'rgba(56,189,248,0)']]);

export function getAisleSignTexture(rowLabel: string): THREE.CanvasTexture {
  return createCachedCanvasTexture(`room_aisle_${rowLabel}`, 256, 64, (ctx, w, h) => {
    ctx.fillStyle = '#071322';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 3;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.fillStyle = '#e0f2fe';
    ctx.font = 'bold 24px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(rowLabel, w / 2, h / 2);
  });
}

export function getHallBannerTexture(title: string): THREE.CanvasTexture {
  return createCachedCanvasTexture(`room_hall_${title}`, 512, 80, (ctx, w, h) => {
    ctx.fillStyle = '#09111d';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#0ea5e9';
    ctx.fillRect(0, h - 6, w, 6);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 28px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(title, w / 2, h / 2 - 2);
  });
}

export function getRackRearDoorTextures(): { map: THREE.CanvasTexture; emissive: THREE.CanvasTexture } {
  const map = createCachedCanvasTexture('room_rear_door_map', 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#151e2b';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#334155';
    ctx.lineWidth = 5;
    ctx.strokeRect(3, 3, w - 6, h - 6);
    ctx.fillStyle = '#dc2626';
    ctx.fillRect(14, 24, 10, h - 48);
    ctx.fillStyle = '#2563eb';
    ctx.fillRect(w - 24, 24, 10, h - 48);
    ctx.fillStyle = '#0c1320';
    for (let y = 24; y < h - 24; y += 22) ctx.fillRect(36, y, w - 72, 14);
  });
  const emissive = createCachedCanvasTexture('room_rear_door_emissive', 256, 512, (ctx, w, h) => {
    ctx.fillStyle = '#000000';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#ef4444';
    ctx.fillRect(16, 40, 6, 18);
    ctx.fillStyle = '#3b82f6';
    ctx.fillRect(w - 22, 40, 6, 18);
  });
  return { map, emissive };
}

export function getNocWallMonitorTexture(
  rackCount: number,
  totalKw: number,
  cracCount: number,
  avgUtilPct: number,
): THREE.CanvasTexture {
  return createCachedCanvasTexture(`room_noc_${rackCount}_${totalKw}_${cracCount}_${avgUtilPct}`, 512, 192, (ctx, w, h) => {
    ctx.fillStyle = '#050b14';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#0ea5e9';
    ctx.lineWidth = 3;
    ctx.strokeRect(3, 3, w - 6, h - 6);
    ctx.fillStyle = '#38bdf8';
    ctx.font = 'bold 18px system-ui, sans-serif';
    ctx.fillText('DCIM NOC TELEMETRY', 18, 30);
    const metrics = [
      ['RACKS', String(rackCount), '#38bdf8'],
      ['LOAD', `${totalKw.toFixed(1)} kW`, '#f59e0b'],
      ['CRAC', String(cracCount), '#06b6d4'],
      ['UTIL', `${Math.round(avgUtilPct)}%`, '#22c55e'],
    ];
    metrics.forEach(([lbl, val, col], idx) => {
      const mx = 18 + idx * 120;
      ctx.fillStyle = '#0f172a';
      ctx.fillRect(mx, 48, 110, 120);
      ctx.fillStyle = '#94a3b8';
      ctx.font = 'bold 13px monospace';
      ctx.fillText(lbl, mx + 12, 74);
      ctx.fillStyle = col;
      ctx.font = 'bold 24px monospace';
      ctx.fillText(val, mx + 12, 126);
    });
  });
}

export function getExitSignTexture(): THREE.CanvasTexture {
  return createCachedCanvasTexture('room_exit_sign', 192, 64, (ctx, w, h) => {
    ctx.fillStyle = '#064e3b';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#34d399';
    ctx.lineWidth = 4;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.fillStyle = '#ecfdf5';
    ctx.font = 'bold 28px system-ui, sans-serif';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText('EXIT →', w / 2, h / 2);
  });
}

export function getStudioSkyGradientTexture(): THREE.CanvasTexture {
  return createCachedCanvasTexture('room_sky_dome', 32, 256, (ctx, w, h) => {
    const g = ctx.createLinearGradient(0, 0, 0, h);
    g.addColorStop(0, '#050914');
    g.addColorStop(0.45, '#0b1526');
    g.addColorStop(0.55, '#13233b');
    g.addColorStop(1, '#04070d');
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, w, h);
  });
}

export function getRackSmartHeaderTexture(rackName: string, usedU: number, totalU: number, watts: number): THREE.CanvasTexture {
  return createCachedCanvasTexture(`room_hdr_${rackName}_${usedU}_${totalU}_${watts}`, 512, 80, (ctx, w, h) => {
    ctx.fillStyle = '#0d1522';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = '#38bdf8';
    ctx.lineWidth = 3;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 24px system-ui, sans-serif';
    ctx.fillText(rackName, 16, 36);
    ctx.fillStyle = '#38bdf8';
    ctx.font = 'bold 16px monospace';
    ctx.fillText(`${usedU}/${totalU}U · ${(watts / 1000).toFixed(2)} kW`, 16, 64);
  });
}

export function getPduMeterTexture(feed: 'A' | 'B', kw: number): THREE.CanvasTexture {
  const amps = kw > 0 ? Math.max(0.1, (kw * 1000) / 2 / 220).toFixed(1) : '0.0';
  const accent = feed === 'A' ? '#ef4444' : '#3b82f6';
  return createCachedCanvasTexture(`room_pdu_${feed}_${amps}`, 96, 192, (ctx, w, h) => {
    ctx.fillStyle = '#090e18';
    ctx.fillRect(0, 0, w, h);
    ctx.strokeStyle = accent;
    ctx.lineWidth = 4;
    ctx.strokeRect(2, 2, w - 4, h - 4);
    ctx.fillStyle = accent;
    ctx.font = 'bold 20px monospace';
    ctx.textAlign = 'center';
    ctx.fillText(`PDU-${feed}`, w / 2, 42);
    ctx.fillStyle = '#f8fafc';
    ctx.font = 'bold 24px monospace';
    ctx.fillText(`${amps}A`, w / 2, 112);
    ctx.fillStyle = '#94a3b8';
    ctx.font = '14px monospace';
    ctx.fillText(`${kw.toFixed(1)}kW`, w / 2, 152);
  });
}

export function getCeilingGridTexture(): THREE.CanvasTexture {
  return createCachedCanvasTexture('room_ceiling_grid', 128, 128, (ctx, w, h) => {
    ctx.fillStyle = '#94a3b8';
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = '#e2e8f0';
    for (let gx = 0; gx < 2; gx++) {
      for (let gy = 0; gy < 2; gy++) {
        ctx.fillRect(gx * 64 + 3, gy * 64 + 3, 58, 58);
      }
    }
  }, { repeat: true, anisotropy: 4 });
}

