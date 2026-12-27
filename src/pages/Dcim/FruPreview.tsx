import React, { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import catalog from './fruPreviewCatalog.json';

function disposeModel(root: THREE.Object3D) {
  const materials = new Set<THREE.Material>();
  root.traverse((node) => {
    if (!(node instanceof THREE.Mesh)) return;
    node.geometry.dispose();
    for (const mat of [node.material].flat()) materials.add(mat);
  });
  for (const mat of materials) {
    const texture = (mat as THREE.MeshStandardMaterial).map;
    const image = texture?.image;
    if (typeof ImageBitmap !== 'undefined' && image instanceof ImageBitmap) image.close();
    texture?.dispose();
    mat.dispose();
  }
}

function createViewer(el: HTMLDivElement) {
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
  const scene = new THREE.Scene();
  const room = new RoomEnvironment();
  const pmrem = new THREE.PMREMGenerator(renderer);
  const lighting = pmrem.fromScene(room);
  room.dispose();
  pmrem.dispose();
  scene.environment = lighting.texture;
  const light = new THREE.DirectionalLight(0xfff9f0, 2);
  light.position.set(-3, 4, 4);
  scene.add(light);
  const camera = new THREE.OrthographicCamera(-1, 1, 1, -1, 0.01, 100);
  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enablePan = false;
  controls.minZoom = 0.35;
  controls.maxZoom = 12;
  const draw = () => renderer.render(scene, camera);
  controls.addEventListener('change', draw);
  el.appendChild(renderer.domElement);
  const resize = new ResizeObserver(() => {
    const w = el.clientWidth, h = el.clientHeight;
    if (!w || !h) return;
    renderer.setSize(w, h);
    camera.top = Math.max(0.68, 0.68 * h / w);
    camera.bottom = -camera.top;
    camera.right = camera.top * w / h;
    camera.left = -camera.right;
    camera.updateProjectionMatrix();
    draw();
  });
  resize.observe(el);
  let model: THREE.Group | undefined;
  function aim(side: number) {
    camera.position.set(side ? 0 : 1.4, side ? 0 : 1.35, side ? side * 5 : 5);
    camera.zoom = 1;
    camera.updateProjectionMatrix();
    controls.update();
    draw();
  }
  function clear() {
    if (!model) return;
    scene.remove(model);
    disposeModel(model);
    model = undefined;
  }
  return {
    aim, clear,
    show(part: THREE.Group) {
      const bounds = new THREE.Box3().setFromObject(part);
      const size = bounds.getSize(new THREE.Vector3());
      part.position.sub(bounds.getCenter(new THREE.Vector3()));
      model = new THREE.Group();
      model.add(part);
      model.scale.setScalar(1 / Math.max(size.x, size.y, size.z * 0.68));
      scene.add(model);
      aim(0);
    },
    dispose() {
      resize.disconnect();
      controls.removeEventListener('change', draw);
      controls.dispose();
      clear();
      lighting.dispose();
      renderer.dispose();
      renderer.domElement.remove();
    },
  };
}

export default function FruPreview({ zh }: { zh: boolean }) {
  const container = useRef<HTMLDivElement>(null);
  const viewer = useRef<ReturnType<typeof createViewer> | null>(null);
  const [part, setPart] = useState(catalog.find(p => p.key === 'fru_std_ups_power_module') ?? catalog[0]);
  const [index, setIndex] = useState(0);
  const [retry, setRetry] = useState(0);
  const [status, setStatus] = useState<'loading' | 'ready' | 'failed' | 'unsupported'>('loading');
  const variant = part.variants[index];
  const label = (cn: string, en: string) => zh ? cn : en;
  useEffect(() => {
    if (!container.current) return;
    try {
      viewer.current = createViewer(container.current);
    } catch {
      setStatus('unsupported');
    }
    return () => { viewer.current?.dispose(); viewer.current = null; };
  }, []);
  useEffect(() => {
    const active = viewer.current;
    if (!active) return;
    const controller = new AbortController();
    const { signal } = controller;
    active.clear();
    setStatus('loading');
    fetch(`/assets/fru-preview/${variant.file}?v=${variant.version}`, { signal })
      .then(response => {
        if (!response.ok) throw new Error(String(response.status));
        return response.arrayBuffer();
      })
      .then(bytes => new GLTFLoader().parseAsync(bytes, ''))
      .then(({ scene }) => {
        if (signal.aborted) { disposeModel(scene); return; }
        active.show(scene);
        setStatus('ready');
      })
      .catch(() => { if (!signal.aborted) setStatus('failed'); });
    return () => controller.abort();
  }, [variant, retry]);
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap gap-2">
        <select aria-label={label('部件', 'Part')} className="min-w-0 flex-1 rounded-lg border p-2" value={part.key}
          onChange={e => { setPart(catalog.find(p => p.key === e.target.value)!); setIndex(0); }}>
          {catalog.map(p => <option key={p.key} value={p.key}>{zh ? p.zh : p.en}</option>)}
        </select>
        <select aria-label={label('参考规格', 'Reference size')} value={index} onChange={e => setIndex(Number(e.target.value))} className="max-w-full rounded-lg border p-2">
          {part.variants.map((v, i) => <option key={v.file} value={i}>{v.mm.join(' × ')} mm</option>)}
        </select>
      </div>
      <div className="relative overflow-hidden rounded-xl bg-[radial-gradient(ellipse_at_center,#354b61,#0c1726)] text-white">
        <div ref={container} className="h-[clamp(240px,46vh,520px)]" />
        {status !== 'ready' && <div role="status" className="absolute inset-0 flex items-center justify-center gap-3 text-sm">
          {status === 'unsupported' ? label('当前环境不支持 WebGL 预览', 'WebGL preview unavailable') :
            status === 'loading' ? label('加载模型…', 'Loading model…') :
              <>{label('模型加载失败', 'Model unavailable')}<button type="button" className="underline" onClick={() => setRetry(v => v + 1)}>{label('重试', 'Retry')}</button></>}
        </div>}
        <div className="absolute bottom-3 right-3 flex gap-1">
          {[1, -1, 0].map((side, i) => <button key={side} type="button" className="rounded-md bg-white/10 px-3 py-1 text-xs hover:bg-white/20"
            onClick={() => viewer.current?.aim(side)}>{(zh ? ['正面', '背面', '复位'] : ['Front', 'Rear', 'Reset'])[i]}</button>)}
        </div>
      </div>
      <div className="break-words text-xs leading-5">
        <div>{part.key} · {variant.estimated ? label('示意尺寸', 'Illustrative dimensions') : label('插槽宽 × 高 × 深', 'Slot W × H × D')}</div>
        {part.kind === 'sample' ? label('独立示意，暂无匹配宿主', 'Standalone example with no matching host') :
          <details><summary className="cursor-pointer">{part.kind === 'default' ? label('默认插槽', 'Default slots') : label('可选插槽', 'Optional slots')} · {variant.hosts.length} {label('种宿主', 'hosts')}</summary>{variant.hosts.join(' · ')}</details>}
      </div>
    </div>
  );
}

