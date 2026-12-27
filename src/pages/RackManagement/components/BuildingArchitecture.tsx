import { createRoofFan } from './roofFan';
import React, { useEffect, useLayoutEffect, useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import { useGLTF } from '@react-three/drei';
import * as THREE from 'three';
import { mergeGeometries } from 'three/addons/utils/BufferGeometryUtils.js';
import { RoundedBoxGeometry } from 'three/addons/geometries/RoundedBoxGeometry.js';

type Vector = [number, number, number];
type Finish = 'cladding' | 'metal' | 'glass' | 'light' | 'landscape';
type Batch = { finish: Finish; geometry: THREE.BufferGeometry };
type Footprint = { width: number; depth: number };

const finishProps = {
  cladding: { roughness: 0.57, metalness: 0.09 },
  metal: { roughness: 0.35, metalness: 0.46 },
  glass: { roughness: 0.17, metalness: 0.46, envMapIntensity: 0.53 },
  landscape: { roughness: 0.9, metalness: 0 },
};
const pearl = '#e7e7df', silver = '#9cabb6', graphite = '#273846', inset = '#101f2c';
const copper = '#c58a52', blue = '#00bcdf', white = '#faffff';

/** Collapse stationary details by finish. Per-vertex tint keeps the building export self-contained. */
class Parts {
  private groups = new Map<Finish, THREE.BufferGeometry[]>();

  add(finish: Finish, color: string, shape: THREE.BufferGeometry, upperTint?: string) {
    const g = shape.index ? shape.toNonIndexed() : shape;
    g.deleteAttribute('uv');
    if (g.hasAttribute('color')) {
      if (!this.groups.has(finish)) this.groups.set(finish, []);
      this.groups.get(finish)!.push(g);
      return;
    }
    const p = g.getAttribute('position');
    const colors = new THREE.BufferAttribute(new Float32Array(p.count * 3), 3);
    const bottom = new THREE.Color(color);
    const top = new THREE.Color(upperTint ?? color);
    const c = new THREE.Color();
    g.computeBoundingBox();
    const {min, max} = g.boundingBox!;
    for (let i = 0; i < p.count; i++) {
      c.copy(bottom).lerp(top, (p.getY(i) - min.y) / Math.max(0.0001, max.y - min.y));
      colors.setXYZ(i, c.r, c.g, c.b);
    }
    g.setAttribute('color', colors);
    if (!this.groups.has(finish)) this.groups.set(finish, []);
    this.groups.get(finish)!.push(g);
  }

  box(finish: Finish, color: string, size: Vector, pos: Vector, radius = 0, upperTint?: string) {
    const g = radius ? new RoundedBoxGeometry(...size, 1, radius) : new THREE.BoxGeometry(...size);
    this.add(finish, color, g.translate(...pos), upperTint);
  }

  build(): Batch[] {
    return Array.from(this.groups, ([finish, geos]) => ({finish, geometry: mergeGeometries(geos, false)}));
  }
}

function Details({ batches, faded = false, glassOpacity = 0.9 }: {batches: Batch[]; faded?: boolean; glassOpacity?: number}) {
  useEffect(() => () => batches.forEach(b => b.geometry.dispose()), [batches]);
  return <>{batches.map(({geometry, finish}) => {
    const isGlass = finish === 'glass';
    const opacity = faded ? 0.13 : isGlass ? glassOpacity : 1;
    return (
      <mesh key={finish} name={finish} geometry={geometry} castShadow={!faded && !isGlass && finish !== 'light'} receiveShadow>
        {finish === 'light'
          ? <meshBasicMaterial vertexColors toneMapped={false} transparent={faded} opacity={opacity} depthWrite={!faded} />
          : <meshStandardMaterial {...finishProps[finish]} vertexColors transparent={opacity < 1} opacity={opacity} depthWrite={opacity === 1} />}
      </mesh>
    );
  })}</>;
}

function Wordmark({ position, width }: { position: Vector; width: number }) {
  const map = useMemo(() => {
    const canvas = document.createElement('canvas');
    canvas.width = 1024;
    canvas.height = 168;
    const ctx = canvas.getContext('2d')!;
    ctx.fillStyle = '#32daff';
    for (let i = 0; i < 3; i++) {
      const x = 15 + 49 * i;
      const y = 67 - i * 22;
      ctx.beginPath();
      ctx.moveTo(x, 144); ctx.lineTo(x, y);
      ctx.lineTo(x + 35, y - 15); ctx.lineTo(x + 35, 129);
      ctx.closePath(); ctx.fill();
    }
    ctx.fillStyle = '#effaff';
    ctx.font = 'bold 150px Arial, sans-serif';
    for (const [i, glyph] of [...'NEXORA'].entries()) ctx.fillText(glyph, 205 + i * 139, 139);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    texture.anisotropy = 8;
    return texture;
  }, []);
  useEffect(() => () => map.dispose(), [map]);
  return (
    <mesh name="Fascia" position={position}>
      <planeGeometry args={[width, width * 168 / 1024]} />
      <meshBasicMaterial map={map} transparent toneMapped={false} depthWrite={false} />
    </mesh>
  );
}

// All four elevations share the same window section. Local +Z points outdoors.
function facade(w: number, d: number, ground: boolean) {
  const p = new Parts();
  for (let face = 0; face < 4; face++) {
    const span = face % 2 ? d : w;
    const edge = (face % 2 ? w : d) / 2;
    const angle = face * Math.PI / 2;
    const panel = (finish: Finish, color: string, size: Vector, x: number, y: number, z: number, top?: string) => {
      const geo = new THREE.BoxGeometry(...size).translate(x, y, edge + z).rotateY(angle);
      p.add(finish, color, geo, top);
    };
    if (face % 2 === 1) {
      // Keep the downpipe outside the projecting floor bands. Two wall clamps per storey.
      const offset = (face === 1 ? 1 : -1) * (span / 2 - .47);
      p.add('metal', '#94a3ac', new THREE.CylinderGeometry(.057, .057, 3.2, 10)
        .translate(offset, 1.6, edge + .468).rotateY(angle));
      for (const y of [.56, 2.42]) panel('metal', graphite, [.144, .05, .52], offset, y, .279);
    }
    if (ground && face === 0) {
      panel('cladding', '#758796', [3.44, .08, 1.39], 0, -.047, .72);
      panel('metal', '#384858', [2.42, .018, .74], 0, .004, .67);
      for (let j = -5; j <= 5; j++) panel('metal', '#687787', [2.4, .009, .018], 0, .017, .67 + j * .062);
      for (const side of [-1, 1]) {
        const x = side * 1.39;
        p.add('metal', graphite, new THREE.CylinderGeometry(.072, .081, .83, 12).translate(x, .31, edge + 1.98));
        p.add('metal', silver, new THREE.CylinderGeometry(.075, .075, .09, 12).translate(x, .603, edge + 1.98));
        p.add('metal', graphite, new THREE.CylinderGeometry(.134, .134, .06, 12).translate(x, -.084, edge + 1.98));
      }
    }
    const count = 2 * Math.max(4, Math.round(span / 2.35));
    const bay = (span - 0.32) / count;
    const end = span / 2 - 0.16;
    // Recessed base, warm white folded fascia, dark thermal break and drip edge.
    if (ground && (face === 0 || face === 2)) {
      for (const side of [-1, 1]) {
        const length = span / 2 - 1.36;
        panel('metal', graphite, [length + 0.13, 0.29, 0.26], side * (length / 2 + 1.425), 0.16, 0);
        panel('cladding', pearl, [length + 0.25, 0.17, 0.44], side * (length / 2 + 1.485), 0.36, 0.04);
      }
    } else {
      panel('metal', graphite, [span + 0.26, 0.29, 0.26], 0, 0.16, 0);
      panel('cladding', pearl, [span + 0.5, 0.17, 0.44], 0, 0.36, 0.04);
    }
    panel('metal', inset, [span + 0.46, 0.19, 0.43], 0, 2.704, 0.02);
    panel('cladding', pearl, [span + 0.74, 0.32, 0.55], 0, 2.958, 0.094);
    panel('metal', '#62788b', [span + .68, .04, .075], 0, 2.815, .342);
    panel('metal', '#f2f3ec', [span + .72, .045, .055], 0, 3.09, .356);
    panel('light', '#73e6f6', [span - 0.32, 0.027, 0.026], 0, 2.709, 0.239);
    for (let i = 0; i < count; i++) {
      const x = -end + (i + 0.5) * bay;
      // Opaque rear envelope and return bays suggest plant space without inferring room use.
      const fromRear = face === 1 ? count - 1 - i : i;
      const service = face === 2 || (face % 2 === 1 && fromRear < Math.ceil(count * .42));
      const louvred = service && (face === 2
        ? Math.abs(x) > bay && (i % 5 === 2 || i % 5 === 3)
        : fromRear === 1 || fromRear === 2);
      const nameBay = ground && face === 0 && i < Math.min(3, count / 2 - 1);
      const entry = ground && face === 0 && Math.abs(x) < bay;
      const jamb = x - bay / 2;
      panel('metal', graphite, [0.066, 2.21, 0.16], jamb, 1.53, -0.025);
      if (ground && face === 2 && Math.abs(x) < bay) {
        const sign = Math.sign(x);
        panel('metal', inset, [bay, 2.62, .12], x, 1.3, .024);
        panel('metal', '#485b68', [bay - .046, 2.36, .06], x, 1.195, .112, '#778891');
        panel('metal', silver, [.054, 2.42, .078], sign * bay, 1.21, .15);
        panel('metal', graphite, [bay - .1, .21, .034], x, .155, .149);
        panel('metal', silver, [.045, .45, .07], sign * .119, 1.07, .172);
        for (const y of [.36, 1.94]) panel('metal', silver, [.06, .118, .05], sign * (bay - .048), y, .194);
        panel('metal', graphite, [bay + .21, .086, .79], x + sign * .105, 2.486, .426);
        panel('light', '#fff0ca', [.39, .029, .105], x, 2.429, .37);
        panel('cladding', '#98a7ad', [bay + .45, .078, 1.32], x + sign * .225, -.047, .68);
        panel('metal', graphite, [.118, .91, .118], sign * (bay + .258), .425, 1.114);
        for (const y of [.52, .72]) panel('cladding', '#e7b450', [.124, .091, .124], sign * (bay + .258), y, 1.114);
      } else if (entry) {
        // Recessed double doors, pull rails, safety frit and transom behind the canopy.
        panel('glass', '#173143', [bay - .05, 2.58, .05], x, 1.31, .025, '#93c7d0');
        panel('metal', silver, [.042, 2.59, .065], jamb, 1.31, .09);
        panel('metal', graphite, [bay, .12, .21], x, 2.35, .048);
        panel('metal', silver, [bay, .068, .25], x, .025, .055);
        panel('metal', '#48677c', [bay - .052, .23, .025], x, .19, .062);
        panel('light', '#c8e7e8', [bay - .058, .038, .016], x, 1.26, .068);
        const grip = Math.sign(x) * .136;
        panel('metal', '#cbd8da', [.033, .75, .036], grip, 1.05, .17);
        for (const y of [.74, 1.36]) panel('metal', silver, [.035, .035, .115], grip, y, .11);
        if (x > 0) {
          panel('metal', graphite, [.15, .28, .074], bay, 1.23, .11);
          panel('light', '#75dfdd', [.088, .018, .01], bay, 1.29, .15);
        }
      } else if (nameBay || louvred) {
        panel('metal', inset, [bay, 2.2, 0.18], x, 1.53, -0.04, graphite);
        if (louvred) {
          for (let j = 0; j < 12; j++)
            panel('metal', '#536676', [bay - 0.09, 0.065, 0.14], x, 0.58 + j * 0.173, 0.07);
        }
      } else {
        if (service) {
          panel('metal', graphite, [bay, 2.2, .118], x, 1.53, -.009);
          for (const [y, height] of [[1.17, 1.415], [2.245, .676]]) {
            panel('cladding', '#aabac4', [bay - .036, height, .095], x, y, .081, '#d1d9db');
          }
          continue;
        }
        // Recessed office roller shades with bottom rails behind the glazing.
        const shade = [.17, .44, .69, .28][(Math.floor(i / 2) + face + Number(ground)) % 4];
        panel('cladding', '#92a4a9', [bay - .078, shade, .026], x, 2.219 - shade / 2, -.129, '#cdd6d5');
        panel('metal', silver, [bay - .061, .027, .055], x, 2.21 - shade, -.13);
        const sky = ['#79acbd', '#608fa5', '#86b3c5', '#6f9eb4'][(Math.floor(i / 3) + face) % 4];
        panel('metal', '#183548', [bay - .045, .22, .062], x, .555, -.013, '#365669');
        panel('metal', '#8ca7b5', [bay - .035, .034, .13], x, .683, .008);
        panel('glass', '#102c40', [bay - .029, 2.18, .038], x, 1.53, -.068, sky);
        if (!ground && face === 0 && i < count - 3) {
          panel('metal', '#8eabb8', [bay, .044, .37], x, 2.24, .18);
          panel('metal', graphite, [.035, .105, .322], jamb, 2.183, .161);
        }
        panel('metal', '#214154', [bay, 0.043, 0.105], x, 2.24, -0.035);
        panel('metal', silver, [0.038, 2.18, 0.087], jamb, 1.53, 0.047);
      }
      // Champagne vertical sun screens wrap one corner, leaving a clear central entrance.
      if ((face === 0 && i >= count - 3) || (face === 1 && i < 2)) {
        for (let k = 0; k < 4; k++) {
          const blade = new THREE.BoxGeometry(0.065, 2.156, 0.275).rotateY(-0.38)
            .translate(jamb + (k + 0.5) * bay / 4, 1.53, edge + 0.102).rotateY(angle);
          p.add('metal', '#875333', blade, '#e4aa6e');
        }
      }
      if (i % 2 === 0 && i > 0) panel('metal', silver, [0.018, 0.32, 0.012], jamb, 2.958, 0.371);
    }
    for (const sign of [-1,1]) {
      panel('cladding', pearl, [0.23, 2.34, 0.38], sign * (end + 0.07), 1.54, 0.004);
      panel('metal', graphite, [0.055, 2.18, 0.24], sign * (end - 0.056), 1.53, 0.031);
    }
  }
  return p.build();
}

export const CurtainWall = React.memo(function CurtainWall({
  width, depth, ground, faded, analysis,
}: Footprint & {ground: boolean; faded: boolean; analysis: boolean}) {
  const parts = useMemo(() => facade(width, depth, ground), [width, depth, ground]);
  const bay = (width - 0.32) / (2 * Math.max(4, Math.round(width / 2.35)));
  return (
    <group name="OVERVIEW_CURTAIN_WALL">
      <Details batches={parts} faded={faded} glassOpacity={analysis ? 0.24 : 0.91} />
      {ground && !faded && <Wordmark position={[-width / 2 + 0.16 + 1.5 * bay, 1.62, depth / 2 + 0.073]} width={bay * 2.43} />}
    </group>
  );
});

export const RoofDeck = React.memo(function RoofDeck({ width: w, depth: d }: Footprint) {
  const batches = useMemo(() => {
    const p = new Parts();
    p.box('cladding', pearl, [w+0.78, 0.18, d+0.78], [0, -0.048, 0], 0.05);
    p.box('metal', graphite, [w+0.38, 0.072, d+0.38], [0, 0.066, 0]);
    p.box('cladding', '#99a6ab', [w, 0.032, d], [0, 0.093, 0]);
    for (const s of [-1,1]) {
      for (const [offset, y, thickness, color] of [[0.08, 0.224, 0.235, pearl], [0.08, 0.358, 0.045, graphite]] as const) {
        p.box('cladding', color, [w+0.32, thickness, 0.176], [0,y,s*(d/2+offset)]);
        p.box('cladding', color, [0.176, thickness, d], [s*(w/2+offset),y,0]);
      }
    }
    // Match the three capped fan cowls on building_rooftop_hvac.glb.
    for (const x of [-1.65, 0, 1.65]) p.add('metal', graphite, createRoofFan().scale(1.29, 1.29, 1.29).translate(x, 1.704, -1.45));
    for (let i = 0; i < 4; i++) {
      const x = -1.83 + i * 1.21;
      for (let j = 0; j < 9; j++) p.box('metal', '#516370', [1.06, .032, .036], [x, .49 + j * .091, -.031]);
    }
    // Paired insulated lines and saddles along the service aisle.
    if (d > 8 && w > 9) {
      for (const x of [-1, 1]) {
        const run = w / 2 - 3.85;
        for (const z of [-2.47, -2.74]) {
          p.add('metal', '#8395a0', new THREE.CylinderGeometry(.067, .067, run, 10)
            .rotateZ(Math.PI / 2).translate(x * (2.68 + run / 2), .287, z));
          p.add('metal', silver, new THREE.CylinderGeometry(.075, .075, .216, 10)
            .translate(x * (2.68 + run), .218, z));
        }
        for (let at = .32; at < run; at += 1.5) {
          p.box('metal', graphite, [.095, .12, .55], [x * (2.68 + at), .166, -2.604]);
        }
      }
    }
    // Raised service paths around the mechanical island and the two solar fields.
    for (let i = 0; i < Math.floor(w - 1); i++) {
      const x = i - (Math.floor(w-1)-1)/2;
      for (const s of [-1,1]) p.box('cladding', '#d3d5cf', [0.977, 0.04, 0.55], [x, 0.126, s*d*0.384]);
    }
    for (let i = 0; i < Math.floor(d * 0.69); i++) p.box('cladding', '#d0d4d1', [0.72, 0.04, 0.968], [0, 0.126, i-(Math.floor(d*0.69)-1)/2]);
    for (const s of [-1,1]) {
      const panelW = (w / 2 - 1.67) / 4;
      for (let i = 0; i < 4; i++) {
        const cx = s * (0.74 + (i + 0.5) * panelW);
        const cz = d * 0.21;
        const plate = (color: string, size: Vector, pos: Vector) => {
          p.add('metal', color, new THREE.BoxGeometry(...size).translate(...pos).rotateX(0.182).translate(cx, 0.395, cz));
        };
        for (const z of [-.72, .72]) {
          const high = .395 - .036 - Math.tan(.182) * z;
          const height = high - .111;
          p.box('metal', graphite, [panelW * .82, height, .082], [cx, .111 + height / 2, cz + z]);
        }
        plate(silver, [panelW - 0.04, 0.071, 2.02], [0,0,0]);
        plate('#153551', [panelW - 0.098, 0.022, 1.96], [0,0.042,0]);
        for (let k = 1; k < 6; k++) plate('#5686aa', [panelW - 0.1, 0.006, 0.009], [0,0.054,(k-3)*0.326]);
        for (let k = 1; k < 4; k++) plate('#5487a6', [0.01, 0.006, 1.95], [(k-2)*(panelW-0.098)*0.25,0.054,0]);
      }
    }
    for (const side of [-1,1]) {
      const length = w/2-3.65;
      p.box('metal', silver, [length, 0.44, 0.8], [side*(2.54+length/2), 0.358, -1.45], 0.04);
      for (let i = 0; i < length; i++)
        p.box('metal', graphite, [0.04, 0.464, 0.825], [side*(2.75+i), 0.361, -1.45]);
      p.box('metal', graphite, [1.02, 0.14, 1.36], [side*(w/2-1.17), 0.18, -1.45]);
      p.box('cladding', pearl, [1.07, 0.53, 1.32], [side*(w/2-1.17), 0.491, -1.45], 0.043);
      for (let k = 0; k < 8; k++)
        p.box('metal', graphite, [0.84, 0.021, 0.072], [side*(w/2-1.17), 0.763, -1.94+0.14*k]);
    }
    return p.build();
  }, [w, d]);
  return <group name="Roof"><Details batches={batches} /></group>;
});

// Interior seen with the two near elevations removed. Leave a clear line of sight to each row.
export const SectionWalls = React.memo(function SectionWalls({width, depth, faded}: Footprint & {faded: boolean}) {
  const parts = useMemo(() => {
    const p = new Parts();
    for (const back of [true, false]) {
      const span = back ? width : depth;
      const edge = (back ? depth : width) / 2;
      const xyz = (x: number, y: number, z: number): Vector => back ? [x,y,z] : [z,y,x];
      const panel = (finish: Finish, color: string, w: number, h: number, d: number, x: number, y: number, t: number, top?: string) =>
        p.box(finish, color, xyz(w,h,d), xyz(x,y,t-edge), 0, top);
      const n = Math.round(span / 1.37);
      const step = (span - 0.28) / n;
      // Back wall owns the shared (-width/2, -depth/2) corner so walls/trims butt without overlapping.
      const backTrim = back ? 0 : 0.095;
      panel('metal', graphite, span - backTrim, 2.46, 0.19, backTrim / 2, 1.32, 0);
      panel('cladding', pearl, back ? span + 0.2 : span - 0.302, 0.12, 0.42, back ? 0 : 0.151, 2.59, 0.092);
      panel('metal', inset, back ? span : span - 0.345, 0.11, 0.41, back ? 0 : 0.1725, 2.46, 0.14);
      panel('light', '#6be6ff', back ? span - 0.45 : span - 0.56, 0.032, 0.018, back ? 0 : 0.18, 2.45, 0.35);
      panel('metal', silver, back ? span : span - 0.245, 0.11, 0.15, back ? 0 : 0.1225, 0.27, 0.17);
      for (let i = 0; i < n; i++) {
        const x = (i - (n-1)/2) * step;
        const vent = back ? i === n-2 || i === n-3 : i <= 1;
        const sign = back && i > 0 && i <= 3;
        panel('cladding', sign || vent ? inset : '#a4b6c2', step-0.018, 2.04, 0.086, x, 1.36, 0.133, sign || vent ? graphite : pearl);
        if (vent) {
          for (let j = 0; j < 16; j++) panel('metal', '#526979', step-0.132, 0.053, 0.127, x, 0.52+j*0.113, 0.195);
        } else if (!sign) {
          panel('metal', graphite, step-0.09, 1.02, 0.045, x, 1.71, 0.181);
          panel('glass', '#183952', step-0.17, 0.93, 0.032, x, 1.71, 0.207, '#5197a7');
          panel('metal', silver, step-0.078, 0.06, 0.124, x, 1.17, 0.21);
        }
        if (i % 3 === 0 && !sign) {
          panel('cladding', '#d5dde1', 0.16, 2.25, 0.29, x-step/2, 1.32, 0.22);
          panel('light', white, 0.031, 1.92, 0.015, x-step/2, 1.35, 0.37);
        }
      }
      // Supply and return rails cleared past pilasters, seated on wall-anchored bay saddles.
      const pipeLen = Math.max(0.4, span - 1.15);
      const pipeOffset = 0.16;
      for (const [y,tint] of [[0.51, blue], [0.664, copper]] as const) {
        const pipe = new THREE.CylinderGeometry(0.048,0.048,pipeLen,10);
        if (back) pipe.rotateZ(Math.PI / 2); else pipe.rotateX(Math.PI / 2);
        p.add('metal', tint, pipe.translate(...xyz(pipeOffset,y,0.47-edge)));
      }
      for (let i = 0; i < n; i++) panel('metal', graphite, 0.073, 0.33, 0.33, (i-(n-1)/2)*step, 0.592, 0.34);
      // Cut edge, trimmed cleanly at both corners so perpendicular slabs and handrails butt flush.
      p.box('cladding', pearl, xyz(back ? span+0.3 : span-0.26, 0.36, 0.33), xyz(back ? 0 : -0.035, 0.012, edge));
      p.box('metal', graphite, xyz(back ? span+0.3 : span-0.29, 0.19, 0.08), xyz(back ? 0 : -0.05, -0.009, edge+0.16));
      p.box('glass', '#327991', xyz(back ? span-0.09 : span-0.15, 0.28, 0.052), xyz(back ? 0 : -0.015, 0.331, edge), 0, '#b7eff9');
      p.box('metal', graphite, xyz(back ? span+0.04 : span-0.09, 0.05, 0.09), xyz(0, 0.49, edge));
      p.box('light', '#23d4fc', xyz(back ? span-0.18 : span-0.25, 0.034, 0.024), xyz(back ? 0 : -0.04, 0.036, edge+0.197));
      for (let i = 0; i <= (back ? n : n - 1); i++)
        p.box('metal', silver, xyz(0.057,0.38,0.104), xyz((i-n/2)*step,0.311,edge));
    }
    return p.build();
  }, [width, depth]);
  const step = (width-0.28)/Math.round(width/1.37);
  return (
    <group name="CUTAWAY_WALLS">
      <Details batches={parts} faded={faded} glassOpacity={0.68} />
      {!faded && <Wordmark position={[-width/2+0.14+2.5*step,1.594,-depth/2+0.213]} width={step*2.38} />}
    </group>
  );
});

export const FloorInlays = React.memo(function FloorInlays({width:w, depth:d}: Footprint) {
  const parts = useMemo(() => {
    const p = new Parts();
    for (const s of [-1,1]) {
      const x = s*(w/2-0.116), z = s*(d/2-0.116);
      p.box('metal', graphite, [0.154,0.01,d-0.31], [x,0.056,0]);
      p.box('metal', graphite, [w-0.08,0.01,0.154], [0,0.056,z]);
      p.box('light', '#48c9e7', [w-0.8,0.012,0.026], [0,0.061,z]);
      p.box('light', '#48c9e7', [0.026,0.012,d-0.8], [x,0.061,0]);
      for (const side of [-1,1]) {
        p.box('metal', '#e4a442', [0.46,0.02,0.083], [side*(w/2-0.32),0.068,z]);
        p.box('metal', '#e4a442', [0.083,0.02,0.43], [x,0.068,side*(d/2-0.374)]);
      }
      // Perforated cooling tiles set into the service lane.
      if (w >= 4 && d >= 3) {
        const count = Math.min(10, Math.floor((w-1.4)/0.58));
        for (let i = 0; i < count; i++) {
          const cx = (i-(count-1)/2)*0.58, cz = z-s*0.23;
          p.box('metal', silver, [0.557,0.012,0.24], [cx,0.056,cz]);
          for (let j = 0; j < 4; j++) p.box('metal', graphite, [0.486,0.009,0.022], [cx,0.062,cz-0.073+j*0.05]);
        }
      }
    }
    return p.build();
  }, [w,d]);
  return <group name="RaisedFloorTrim"><Details batches={parts}/></group>;
});

// ---------------------------------------------------------------------------
// Realistic botanical landscaping powered by Blender-rigged GLB 2.0 assets
// with embedded wind_sway animations (for Blender/GLB viewers) and synced
// per-instance GPU vertex wind sway on InstancedMesh (2 draw calls/species).
// ---------------------------------------------------------------------------

const CAMPUS_TREE_URLS = {
  oak: '/assets/campus-trees/campus_oak.glb?v=5',
  ash: '/assets/campus-trees/campus_ash.glb?v=5',
  pine: '/assets/campus-trees/campus_pine.glb?v=5',
  bush: '/assets/campus-trees/campus_bush.glb?v=5',
} as const;

type TreeSpecies = keyof typeof CAMPUS_TREE_URLS;
type TreeInstanceSpec = { x: number; y: number; z: number; scale: number; rotY: number; tint: string };

const SPECIES_WIND_SPEC: Record<TreeSpecies, { height: number; swayAmp: number; leafFlutter: number }> = {
  oak: { height: 6.4, swayAmp: 0.24, leafFlutter: 0.032 },
  ash: { height: 5.6, swayAmp: 0.26, leafFlutter: 0.038 },
  pine: { height: 6.2, swayAmp: 0.2, leafFlutter: 0.022 },
  bush: { height: 0.92, swayAmp: 0.038, leafFlutter: 0.016 },
};

const WIND_PERIOD_RAD_PER_SEC = (Math.PI * 2) / 5.0; // Matches 120f @ 24fps Blender loop
const WIND_STEP_INTERVAL_S = 1 / 30;

function applyWindSwayShader(
  mat: THREE.Material,
  sharedTime: { value: number },
  spec: { height: number; swayAmp: number; leafFlutter: number },
  isLeaf: boolean,
  cacheTag: string,
) {
  mat.customProgramCacheKey = () => `campus-wind-${cacheTag}-${isLeaf ? 'leaf' : 'bark'}`;
  mat.onBeforeCompile = (shader) => {
    shader.uniforms.uWindTime = sharedTime;
    shader.uniforms.uTreeHeight = { value: spec.height };
    shader.uniforms.uSwayAmp = { value: spec.swayAmp };
    shader.uniforms.uLeafFlutter = { value: isLeaf ? spec.leafFlutter : 0.0 };
    shader.uniforms.uWindFreq = { value: WIND_PERIOD_RAD_PER_SEC };
    shader.vertexShader = shader.vertexShader
      .replace(
        '#include <common>',
        `#include <common>
uniform float uWindTime;
uniform float uTreeHeight;
uniform float uSwayAmp;
uniform float uLeafFlutter;
uniform float uWindFreq;`,
      )
      .replace(
        '#include <begin_vertex>',
        `#include <begin_vertex>
float windPhase = 0.0;
#ifdef USE_INSTANCING
  windPhase = dot(instanceMatrix[3].xyz, vec3(0.73, 0.31, 0.59));
#endif
float hNorm = clamp(transformed.y / max(0.1, uTreeHeight), 0.0, 1.0);
float flex = smoothstep(0.06, 1.0, hNorm);
flex = flex * flex;
float wt = uWindTime * uWindFreq + windPhase;
float gustX = sin(wt) + 0.32 * sin(2.0 * wt + 0.6);
float gustZ = 0.72 * cos(wt + 0.4) + 0.25 * sin(3.0 * wt);
transformed.x += gustX * uSwayAmp * flex;
transformed.z += gustZ * uSwayAmp * 0.78 * flex;
if (uLeafFlutter > 0.0) {
  float cluster = sin(wt * 3.1 + transformed.x * 2.4 + transformed.z * 2.1 + transformed.y * 1.5);
  float flutter = cos(wt * 2.3 + transformed.z * 3.2 - transformed.x * 1.9);
  float leafWeight = smoothstep(0.1, 0.9, hNorm);
  transformed.x += cluster * uLeafFlutter * leafWeight;
  transformed.y += flutter * uLeafFlutter * 0.45 * leafWeight;
  transformed.z += flutter * uLeafFlutter * 0.7 * leafWeight;
}`,
      );
  };
  mat.needsUpdate = true;
}

function makeMulberryRand(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function makeGroundBedTextures() {
  const mkCanvas = (w: number, h: number) => {
    const c = document.createElement('canvas');
    c.width = w;
    c.height = h;
    return c;
  };
  const mulchCanvas = mkCanvas(128, 128);
  const mctx = mulchCanvas.getContext('2d')!;
  const mrand = makeMulberryRand(404);
  mctx.fillStyle = '#40362d';
  mctx.fillRect(0, 0, 128, 128);
  for (let i = 0; i < 380; i++) {
    const v = 50 + Math.floor(mrand() * 44);
    mctx.fillStyle = `rgb(${v + 16}, ${v + 8}, ${v})`;
    mctx.save();
    mctx.translate(mrand() * 128, mrand() * 128);
    mctx.rotate(mrand() * Math.PI);
    mctx.fillRect(-3, -1.2, 6 + mrand() * 3.5, 2.2 + mrand() * 1.2);
    mctx.restore();
  }
  const mulchTex = new THREE.CanvasTexture(mulchCanvas);
  mulchTex.colorSpace = THREE.SRGBColorSpace;
  mulchTex.wrapS = THREE.RepeatWrapping;
  mulchTex.wrapT = THREE.RepeatWrapping;
  mulchTex.repeat.set(2, 2);

  const aoCanvas = mkCanvas(128, 128);
  const actx = aoCanvas.getContext('2d')!;
  const aoGrad = actx.createRadialGradient(64, 64, 6, 64, 64, 62);
  aoGrad.addColorStop(0, 'rgba(18, 34, 24, 0.42)');
  aoGrad.addColorStop(0.5, 'rgba(22, 38, 28, 0.18)');
  aoGrad.addColorStop(1, 'rgba(22, 38, 28, 0)');
  actx.fillStyle = aoGrad;
  actx.fillRect(0, 0, 128, 128);
  const aoTex = new THREE.CanvasTexture(aoCanvas);
  aoTex.colorSpace = THREE.SRGBColorSpace;
  return { mulchTex, aoTex };
}

class PlantingGlbBoundary extends React.Component<{ children: React.ReactNode }, { hasError: boolean }> {
  state = { hasError: false };
  static getDerivedStateFromError() { return { hasError: true }; }
  componentDidCatch(error: Error) { console.error('[Planting] GLB load failed', error); }
  render() { return this.state.hasError ? null : this.props.children; }
}

const SpeciesInstances: React.FC<{ species: TreeSpecies; instances: TreeInstanceSpec[]; windTime: { value: number } }> = ({ species, instances, windTime }) => {
  const { scene } = useGLTF(CAMPUS_TREE_URLS[species]);
  const barkRef = useRef<THREE.InstancedMesh>(null);
  const leafRef = useRef<THREE.InstancedMesh>(null);

  const { barkGeo, barkMat, barkDepthMat, leafGeo, leafMat, leafDepthMat } = useMemo(() => {
    let bGeo: THREE.BufferGeometry | null = null;
    let srcBMat: THREE.Material | null = null;
    let lGeo: THREE.BufferGeometry | null = null;
    let srcLMat: THREE.Material | null = null;
    scene.traverse((obj) => {
      const m = obj as THREE.Mesh;
      if (!m.isMesh) return;
      if (m.name.includes('_bark')) {
        bGeo = m.geometry;
        srcBMat = m.material as THREE.Material;
      } else if (m.name.includes('_leaves')) {
        lGeo = m.geometry;
        srcLMat = m.material as THREE.Material;
      }
    });
    const spec = SPECIES_WIND_SPEC[species];
    const bMat = srcBMat ? (srcBMat as THREE.Material).clone() : null;
    const lMat = srcLMat ? (srcLMat as THREE.Material).clone() : null;
    let bDepth: THREE.MeshDepthMaterial | null = null;
    let lDepth: THREE.MeshDepthMaterial | null = null;
    if (bMat) {
      applyWindSwayShader(bMat, windTime, spec, false, species);
      bDepth = new THREE.MeshDepthMaterial({ depthPacking: THREE.RGBADepthPacking });
      applyWindSwayShader(bDepth, windTime, spec, false, `${species}-depth`);
    }
    if (lMat) {
      const std = lMat as THREE.MeshStandardMaterial;
      const alphaCut = std.alphaTest > 0 ? std.alphaTest : 0.45;
      std.alphaTest = alphaCut;
      applyWindSwayShader(lMat, windTime, spec, true, species);
      lDepth = new THREE.MeshDepthMaterial({
        depthPacking: THREE.RGBADepthPacking,
        map: std.map ?? undefined,
        alphaTest: alphaCut,
        side: THREE.DoubleSide,
      });
      applyWindSwayShader(lDepth, windTime, spec, true, `${species}-depth`);
    }
    return { barkGeo: bGeo, barkMat: bMat, barkDepthMat: bDepth, leafGeo: lGeo, leafMat: lMat, leafDepthMat: lDepth };
  }, [scene, species, windTime]);

  useEffect(() => () => {
    barkMat?.dispose();
    leafMat?.dispose();
    barkDepthMat?.dispose();
    leafDepthMat?.dispose();
  }, [barkMat, leafMat, barkDepthMat, leafDepthMat]);

  useLayoutEffect(() => {
    if (!instances.length) return;
    const dummy = new THREE.Object3D();
    const color = new THREE.Color();
    instances.forEach((it, idx) => {
      dummy.position.set(it.x, it.y, it.z);
      dummy.rotation.set(0, it.rotY, 0);
      dummy.scale.set(it.scale, it.scale * (0.96 + (idx % 3) * 0.04), it.scale);
      dummy.updateMatrix();
      barkRef.current?.setMatrixAt(idx, dummy.matrix);
      leafRef.current?.setMatrixAt(idx, dummy.matrix);
      if (leafRef.current) {
        color.set(it.tint);
        leafRef.current.setColorAt(idx, color);
      }
    });
    if (barkRef.current) barkRef.current.instanceMatrix.needsUpdate = true;
    if (leafRef.current) {
      leafRef.current.instanceMatrix.needsUpdate = true;
      if (leafRef.current.instanceColor) leafRef.current.instanceColor.needsUpdate = true;
    }
  }, [instances]);

  if (!instances.length || !barkGeo || !barkMat || !leafGeo || !leafMat) return null;
  return (
    <>
      <instancedMesh ref={barkRef} name={`${species}_bark`} args={[barkGeo, barkMat, instances.length]} customDepthMaterial={barkDepthMat ?? undefined} castShadow receiveShadow />
      <instancedMesh ref={leafRef} name={`${species}_leaves`} args={[leafGeo, leafMat, instances.length]} customDepthMaterial={leafDepthMat ?? undefined} castShadow receiveShadow />
    </>
  );
};

function addSoftGroundDisc(geos: THREE.BufferGeometry[], x: number, y: number, z: number, radius: number) {
  const d = new THREE.PlaneGeometry(radius * 2, radius * 2);
  d.rotateX(-Math.PI / 2);
  d.translate(x, y, z);
  geos.push(d.toNonIndexed());
}

export const Planting = React.memo(function Planting({ width, depth }: Footprint) {
  const textures = useMemo(() => (typeof document === 'undefined' ? null : makeGroundBedTextures()), []);
  const windTime = useMemo(() => ({ value: 0 }), []);
  const { invalidate } = useThree();
  const reducedMotionRef = useRef(false);

  useEffect(() => {
    if (typeof window === 'undefined') return;
    const mq = typeof window.matchMedia === 'function' ? window.matchMedia('(prefers-reduced-motion: reduce)') : null;
    const sync = () => { reducedMotionRef.current = Boolean(mq?.matches); };
    sync();
    mq?.addEventListener?.('change', sync);
    // frameloop="demand" only runs useFrame when invalidated; drive ~30fps wind ticks via interval.
    const timer = window.setInterval(() => {
      if (reducedMotionRef.current) return;
      if (typeof document !== 'undefined' && document.hidden) return;
      invalidate();
    }, Math.round(WIND_STEP_INTERVAL_S * 1000));
    return () => {
      window.clearInterval(timer);
      mq?.removeEventListener?.('change', sync);
    };
  }, [invalidate]);

  useFrame((_state, delta) => {
    if (reducedMotionRef.current) return;
    if (typeof document !== 'undefined' && document.hidden) return;
    windTime.value += Math.min(delta, 0.1);
  });

  const layout = useMemo(() => {
    const p = new Parts();
    const mulchGeos: THREE.BufferGeometry[] = [];
    const aoGeos: THREE.BufferGeometry[] = [];
    const groups: Record<TreeSpecies, TreeInstanceSpec[]> = { oak: [], ash: [], pine: [], bush: [] };
    const rand = makeMulberryRand(821);
    const leafTints = ['#ffffff', '#f3f8ea', '#e8f2dc', '#f6faf0', '#ddebd2'];
    const pickTint = () => leafTints[Math.floor(rand() * leafTints.length)];

    const lawnY = 0.024;
    const wellSoilY = 0.172;
    const planterSoilY = 0.188;

    let idx = 0;
    // Back greenbelt: positioned clear of back wall & parapet even at max canopy sway/scale
    for (let x = -width / 2 - 3.6; x <= width / 2 + 1.2; x += 2.95) {
      const tx = x + (rand() - 0.5) * 0.32;
      const tz = -depth / 2 - 4.55 + (rand() - 0.5) * 0.3;
      const species: TreeSpecies = idx % 2 === 0 ? 'oak' : 'ash';
      groups[species].push({ x: tx, y: lawnY, z: tz, scale: 0.90 + rand() * 0.18, rotY: rand() * Math.PI * 2, tint: pickTint() });
      addSoftGroundDisc(aoGeos, tx, lawnY + 0.008, tz, 1.75);
      if (rand() > 0.22) {
        groups.bush.push({ x: tx + 1.05, y: lawnY, z: -depth / 2 - 3.45, scale: 1.12 + rand() * 0.3, rotY: rand() * Math.PI * 2, tint: pickTint() });
      }
      idx++;
    }

    // West greenbelt: shifted clear of OUTDOOR_UTILITY_YARD concrete pad
    for (let z = -depth / 2 - 1.2; z <= depth / 2 + 0.8; z += 2.85) {
      const tx = -width / 2 - 4.35 + (rand() - 0.5) * 0.22;
      const tz = z + (rand() - 0.5) * 0.25;
      const species: TreeSpecies = idx % 3 === 1 ? 'pine' : idx % 2 === 0 ? 'oak' : 'ash';
      groups[species].push({ x: tx, y: lawnY, z: tz, scale: species === 'pine' ? 0.92 + rand() * 0.14 : 0.86 + rand() * 0.16, rotY: rand() * Math.PI * 2, tint: pickTint() });
      addSoftGroundDisc(aoGeos, tx, lawnY + 0.008, tz, species === 'pine' ? 1.15 : 1.65);
      groups.bush.push({ x: -width / 2 - 3.45, y: lawnY, z: tz + 0.9, scale: 1.04 + rand() * 0.24, rotY: rand() * Math.PI * 2, tint: pickTint() });
      idx++;
    }

    for (const sign of [-1, 1]) {
      const tx = sign * (width / 2 + 2.35);
      const tz = depth / 2 + 1.72;
      // Airy architectural ash specimen framing the entrance tree wells, clear of facade and side curb
      groups.ash.push({ x: tx, y: wellSoilY - 0.015, z: tz, scale: 0.72, rotY: sign > 0 ? 0.7 : 2.5, tint: '#f7fbf2' });
      addSoftGroundDisc(aoGeos, tx, wellSoilY + 0.014, tz, 0.85);

      // Clean chamfered tree-well curb + dark mulch bed
      p.box('cladding', pearl, [1.34, 0.2, 1.34], [tx, 0.056, tz], 0.032);
      const mulchWell = new THREE.BoxGeometry(1.16, 0.034, 1.16);
      mulchWell.translate(tx, 0.168, tz);
      mulchGeos.push(mulchWell.toNonIndexed());

      // Entrance bollards (restrained daylight warm glow)
      for (const z of [1.82, 2.62]) {
        p.add('metal', graphite, new THREE.CylinderGeometry(0.068, 0.076, 0.66, 14).translate(sign * 1.42, 0.33, depth / 2 + z));
        p.add('light', '#e8d6a8', new THREE.CylinderGeometry(0.071, 0.071, 0.055, 14).translate(sign * 1.42, 0.56, depth / 2 + z));
      }

      // Open front street belt (only tall pine & dense leafy shrubs framing outer left/right corners)
      const outerX = sign * (width / 2 + 2.4);
      groups.pine.push({ x: outerX + sign * 1.75, y: lawnY, z: depth / 2 + 7.0, scale: 0.86, rotY: rand() * Math.PI * 2, tint: '#f4f9ef' });
      addSoftGroundDisc(aoGeos, outerX + sign * 1.75, lawnY + 0.008, depth / 2 + 7.0, 1.0);
      groups.bush.push({ x: outerX, y: lawnY, z: depth / 2 + 7.0, scale: 1.25, rotY: rand() * Math.PI * 2, tint: pickTint() });
      groups.bush.push({ x: outerX + sign * 0.85, y: lawnY, z: depth / 2 + 7.0, scale: 1.05, rotY: rand() * Math.PI * 2, tint: pickTint() });

      // Front planter bed: dark mulch + dense natural leafy shrubs (trimmed clear of monument sign)
      const bedW = Math.max(2.2, width / 2 - 1.8);
      const bedCenterX = sign * (1.85 + bedW / 2);
      const mulchBed = new THREE.BoxGeometry(bedW - 0.18, 0.032, 0.82);
      mulchBed.translate(bedCenterX, 0.186, depth / 2 + 1.85);
      mulchGeos.push(mulchBed.toNonIndexed());
      addSoftGroundDisc(aoGeos, bedCenterX, 0.008, depth / 2 + 2.38, bedW * 0.3);

      for (let x = 2.08; x < width / 2 - 0.08; x += 0.46 + rand() * 0.12) {
        const px = sign * x;
        const nearSign = sign < 0 && Math.abs(px + 2.5) < 0.72;
        if (nearSign) continue;
        groups.bush.push({
          x: px,
          y: planterSoilY,
          z: depth / 2 + 1.78 + (rand() - 0.5) * 0.18,
          scale: 0.78 + rand() * 0.24,
          rotY: rand() * Math.PI * 2,
          tint: pickTint(),
        });
      }
    }

    return {
      batches: p.build(),
      groups,
      mulch: mulchGeos.length ? mergeGeometries(mulchGeos, false) : null,
      ao: aoGeos.length ? mergeGeometries(aoGeos, false) : null,
    };
  }, [width, depth]);

  useEffect(() => () => {
    layout.mulch?.dispose();
    layout.ao?.dispose();
  }, [layout]);

  useEffect(() => () => {
    textures?.mulchTex.dispose();
    textures?.aoTex.dispose();
  }, [textures]);

  return (
    <group name="Planting" position={[0, 0.046, 0]}>
      <Details batches={layout.batches} />
      {layout.mulch && (
        <mesh name="landscape_mulch" geometry={layout.mulch} receiveShadow>
          <meshStandardMaterial map={textures?.mulchTex} roughness={0.96} metalness={0} />
        </mesh>
      )}
      {layout.ao && textures?.aoTex && (
        <mesh name="landscape_contact_ao" geometry={layout.ao} raycast={() => {}}>
          <meshBasicMaterial map={textures.aoTex} transparent opacity={0.62} depthWrite={false} polygonOffset polygonOffsetFactor={-1} />
        </mesh>
      )}
      <PlantingGlbBoundary>
        <React.Suspense fallback={null}>
          {(Object.keys(CAMPUS_TREE_URLS) as TreeSpecies[]).map((sp) => (
            <SpeciesInstances key={sp} species={sp} instances={layout.groups[sp]} windTime={windTime} />
          ))}
        </React.Suspense>
      </PlantingGlbBoundary>
    </group>
  );
});

Object.values(CAMPUS_TREE_URLS).forEach((url) => {
  try { useGLTF.preload(url); } catch { /* ignore in non-DOM test envs */ }
});
