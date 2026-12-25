import * as THREE from 'three';
import { BatchBuilder, box, cyl, rounded } from './geometry.mjs';

function kit() {
  const b = new BatchBuilder();
  return {
    b,
    stone: b.mat('Porcelain', '#e6e7e3', 0.08, 0.46),
    steel: b.mat('Satin_aluminium', '#a5b6c1', 0.58, 0.29),
    frame: b.mat('Anodised_frame', '#344657', 0.46, 0.33),
    dark: b.mat('Shadow_gap', '#101d2a', 0.15, 0.63),
    bronze: b.mat('Champagne', '#cc9052', 0.52, 0.32),
    cyan: b.mat('Cerulean', '#009ec4', 0.27, 0.24, {emissive: [0, 0.16, 0.24]}),
  };
}

// Axial fan with pitched paddles, retaining spokes and rolled lip.
function impeller({ b, frame, steel, dark }, x, z) {
  b.add(frame, cyl(0.423, 0.456, 0.14, 32, x, 1.195, z));
  b.add(dark, cyl(0.395, 0.399, 0.02, 32, x, 1.265, z));
  for (let i = 0; i < 9; i++) {
    const blade = box(0.122, 0.013, 0.264).rotateZ(0.31).rotateY(0.32).translate(0, 0, 0.224);
    b.add(frame, blade.rotateY(i * 2 * Math.PI / 9).translate(x, 1.309, z));
  }
  b.add(steel, cyl(0.09, 0.112, 0.088, 16, x, 1.324, z));
  b.add(frame, cyl(0.049, 0.049, 0.012, 12, x, 1.369, z));
  for (const r of [0.21, 0.31, 0.404]) {
    b.add(steel, new THREE.TorusGeometry(r, r > 0.4 ? 0.018 : 0.007, 4, 28).rotateX(Math.PI/2).translate(x, 1.355, z));
  }
  for (let i = 0; i < 3; i++) b.add(steel, box(0.82, 0.014, 0.012).rotateY(Math.PI * i / 3).translate(x, 1.36, z));
}

function rooftop() {
  const k = kit();
  const { b, stone, steel, frame, dark, bronze, cyan } = k;
  b.add(steel, rounded(5.4, 0.12, 2.8, 0, 0.06, 0, 0.035));
  for (const z of [-0.8, 0.8]) b.add(frame, box(5, 0.11, 0.14, 0, 0.175, z));

  // Air handler with return grille, panelled weather cap and accessible service door.
  b.add(stone, rounded(2.02, 1.252, 1.99, -1.5, 0.856, 0, 0.046));
  b.add(frame, box(2.064, 0.04, 2.034, -1.5, 1.495, 0));
  b.add(steel, rounded(2.1, 0.05, 2.08, -1.5, 1.535, 0, 0.02));
  for (let i = 0; i < 8; i++) b.add(stone, box(0.028, 0.02, 1.97, -2.41+i*0.26, 1.56, 0));
  for (const s of [-1,1]) {
    b.add(dark, box(1.22, 0.92, 0.025, -1.766, 0.85, s));
    for (let i = 0; i < 11; i++)
      b.add(frame, box(1.21, 0.042, 0.086).rotateX(s*0.46).translate(-1.766, 0.442+0.081*i, s*1.023));
    b.add(frame, box(0.5, 1.13, 0.03, -0.833, 0.856, s));
    b.add(steel, box(0.47, 1.098, 0.024, -0.833, 0.856, s*1.023));
    b.add(dark, box(0.04, 0.24, 0.052, -0.988, 0.84, s*1.045));
    b.add(cyan, box(0.25, 0.066, 0.03, -0.81, 1.256, s*1.04));
  }
  for (const x of [0.62, 1.94]) {
    b.add(frame, rounded(1.16, 0.83, 2.04, x, 0.645, 0, 0.044));
    for (const s of [-1, 1]) {
      b.add(stone, box(1.18, 0.824, 0.078, x, 0.65, s*1.008));
      b.add(steel, box(0.04, 0.74, 1.96, x+s*0.58, 0.68, 0));
      for (let i = 0; i < 12; i++)
        b.add(frame, box(0.052, 0.038, 1.89, x+s*0.6, 0.356+0.058*i, 0));
      b.add(frame, box(0.92, 0.6, 0.04, x, 0.672, s*1.046));
      for (let i = 0; i < 8; i++) b.add(steel, box(0.92, 0.024, 0.038, x, 0.42+0.072*i, s*1.07));
      impeller(k, x, s*0.52);
    }
    b.add(stone, rounded(1.236, 0.097, 2.168, x, 1.094, 0, 0.024));
  }
  // Exposed pipework and flanged takeoffs.
  for (const s of [-1,1]) {
    const z = s * 1.252;
    b.add(s < 0 ? cyan : bronze, cyl(0.048, 0.048, 3.92, 10, 0.28, 0.43, z, 0, Math.PI/2));
    for (const x of [-1.68, 0.38, 0.86, 1.7, 2.18]) {
      b.add(steel, cyl(0.073, 0.073, 0.082, 10, x, 0.43, z, 0, Math.PI/2));
      b.add(steel, cyl(0.044, 0.044, 0.284, 10, x, 0.43, s*1.12, Math.PI/2));
    }
  }
  return b.toGlb();
}

function entrance() {
  const {b, stone, steel, frame, dark, bronze} = kit();
  const glass = b.mat('Low_E_lobby_glass', '#216181', 0.39, 0.12, {alpha: 0.8, alphaBlend: true});
  const light = b.mat('Warm_linear_lighting', '#fff6db', 0, 0.3, {emissive: [1, 0.73, 0.42]});
  b.add(stone, rounded(3.4, 0.072, 1.35, 0, 0.036, 0.22, 0.02));
  b.add(steel, box(3.16, 0.044, 0.92, 0, 0.094, 0.007));
  b.add(dark, box(2.92, 2.12, 0.052, 0, 1.172, -0.414));
  for (const s of [-1, 1]) {
    b.add(stone, rounded(0.222, 2.221, 0.473, s*1.481, 1.2222, -0.164, 0.019));
    b.add(bronze, box(0.085, 2.06, 0.316, s*1.325, 1.146, -0.163));
    b.add(light, box(0.019, 1.87, 0.016, s*1.325, 1.146, 0));
    b.add(glass, box(1.272, 1.89, 0.06, s*0.643, 1.061, -0.315));
    for (const x of [0.02, 0.82, 1.256]) b.add(steel, box(0.035, 1.89, 0.092, s*x, 1.061, -0.293));
    for (const y of [0.8, 1.33]) b.add(bronze, box(0.026, 0.026, 0.086, s*0.113, y, -0.24));
    b.add(bronze, cyl(0.02, 0.02, 0.68, 8, s*0.113, 1.07, -0.196));
    b.add(steel, box(1.27, 0.06, 0.018, s*0.652, 0.954, -0.282));
  }
  b.add(frame, rounded(3.36, 0.15, 1.252, 0, 2.108, 0.228, 0.028));
  b.add(light, box(3.204, 0.026, 0.025, 0, 2.107, 0.851));
  b.add(stone, rounded(3.4, 0.102, 1.318, 0, 2.229, 0.215, 0.025));
  for (let i = 0; i < 22; i++) {
    b.add(bronze, box(0.077, 0.046, 1.025, -1.47+i*0.14, 2.015, 0.234));
    b.add(steel, box(0.044, 0.038, 1.125, -1.47+i*0.14, 2.299, 0.218));
  }
  return b.toGlb();
}

function riser() {
  const { b, frame, steel, dark, bronze, cyan } = kit();
  const glass = b.mat('Inspection_glazing', '#aedfec', 0.12, 0.15, {alpha: 0.21, alphaBlend: true});
  for (const s of [-1,1]) {
    for (const z of [-0.45,0.45]) b.add(frame, box(0.08, 1, 0.08, s*0.45, 0.5, z));
    b.add(glass, box(0.82, 0.96, 0.012, 0, 0.5, s*0.45));
    b.add(glass, box(0.012, 0.96, 0.82, s*0.45, 0.5, 0));
    for (const y of [0.018, 0.5, 0.982]) {
      b.add(steel, box(0.825, 0.036, 0.062, 0, y, s*0.451));
      b.add(steel, box(0.062, 0.036, 0.825, s*0.451, y, 0));
      b.add(frame, box(0.66, 0.034, 0.046, 0, y, s*0.29));
    }
    b.add(dark, box(0.18, 1, 0.21, s*0.218, 0.5, 0));
    for (const dz of [-0.19,0.19]) {
      b.add(s < 0 ? bronze : cyan, cyl(0.062, 0.062, 1, 12, s*0.218, 0.5, dz));
      for (const y of [0.16,0.84]) b.add(steel, cyl(0.076, 0.076, 0.024, 12, s*0.218, y, dz));
    }
  }
  return b.toGlb();
}

export const buildingAssets = [
  ['building_entrance_canopy.glb', entrance],
  ['building_riser_shaft.glb', riser],
  ['building_rooftop_hvac.glb', rooftop],
];
