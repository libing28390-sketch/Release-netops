import { useEffect } from 'react';
import * as THREE from 'three';

let cachedWebGLAvailable: boolean | null = null;

/** Detect WebGL support in current browser context without leaking contexts. */
export function isWebGLAvailable(): boolean {
  if (cachedWebGLAvailable !== null) return cachedWebGLAvailable;
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl') || (canvas.getContext('experimental-webgl') as WebGLRenderingContext | null);
    const available = !!(window.WebGLRenderingContext && gl);
    gl?.getExtension('WEBGL_lose_context')?.loseContext();
    cachedWebGLAvailable = available;
    return available;
  } catch {
    cachedWebGLAvailable = false;
    return false;
  }
}

/** Get basic GPU renderer info if available. */
export function getGPUSummary(): { supported: boolean; renderer?: string; vendor?: string } {
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2') || canvas.getContext('webgl');
    if (!gl) return { supported: false };
    const debugInfo = gl.getExtension('WEBGL_debug_renderer_info');
    const vendor = debugInfo ? String(gl.getParameter(debugInfo.UNMASKED_VENDOR_WEBGL)) : undefined;
    const renderer = debugInfo ? String(gl.getParameter(debugInfo.UNMASKED_RENDERER_WEBGL)) : undefined;
    gl.getExtension('WEBGL_lose_context')?.loseContext();
    return { supported: true, vendor, renderer };
  } catch {
    return { supported: false };
  }
}

export type DisposableThree = { dispose: () => void } | null | undefined;

/** Safely dispose one or many Three.js geometries, materials, or textures. */
export function disposeThreeResources(...resources: (DisposableThree | readonly DisposableThree[])[]): void {
  for (const item of resources) {
    if (!item) continue;
    if (Array.isArray(item)) {
      for (const nested of item) {
        if (nested && typeof nested.dispose === 'function') nested.dispose();
      }
    } else if (typeof (item as { dispose?: () => void }).dispose === 'function') {
      (item as { dispose: () => void }).dispose();
    }
  }
}

/** Dispose all geometries and materials on a cloned/loaded THREE.Object3D subtree. */
export function disposeObject3D(root: THREE.Object3D | null | undefined): void {
  if (!root) return;
  root.traverse((obj) => {
    const mesh = obj as THREE.Mesh;
    mesh.geometry?.dispose?.();
    if (Array.isArray(mesh.material)) {
      mesh.material.forEach((m) => m?.dispose?.());
    } else {
      mesh.material?.dispose?.();
    }
  });
}

/** React hook that disposes memoized Three.js geometries/materials/textures on change/unmount. */
export function useDisposeThree(resources: readonly DisposableThree[]): void {
  useEffect(() => {
    return () => disposeThreeResources(resources);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, resources);
}

