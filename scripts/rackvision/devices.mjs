import * as THREE from 'three';
import { BatchBuilder, box, cyl, rounded, U_M } from './geometry.mjs';

// All dimensions below use millimetres. Cabinet rails sit at ±420 on Z.
const mm = value => value / 1000;
const U = U_M * 1000;
const sides = [-1, 1];
const halfPi = Math.PI / 2;

const finishes = {
  graphite: ['#495565', '#283748', '#51d6db'],
  black: ['#343f4a', '#192331', '#5eaadc'],
  h3c: ['#a1acb5', '#d6dfe6', '#d82c37'],
  cisco: ['#455263', '#233142', '#00bddd'],
  huawei: ['#a3adba', '#374452', '#db3045'],
  ruijie: ['#53647b', '#263855', '#407ff9'],
  zte: ['#556576', '#263b51', '#00aadb'],
};

class Device extends BatchBuilder {
  constructor([body, face, accent]) {
    super();
    this.body = this.mat('MAT_CHASSIS_BODY', body, 0.46, 0.44);
    this.face = this.mat('MAT_FACEPLATE', face, 0.39, 0.33);
    this.ear = this.mat('MAT_RACK_EAR', '#718194', 0.64, 0.35);
    this.trim = this.mat('MAT_PORT_SHIELD', '#c1ccd5', 0.57, 0.28);
    this.dark = this.mat('MAT_CAVITY_DARK', '#080f16', 0.08, 0.83);
    this.resin = this.mat('MAT_MOULDED_POLYMER', '#293441', 0.16, 0.46);
    this.accent = this.mat('MAT_BRAND_ACCENT', accent, 0.26, 0.31);
    this.gold = this.mat('MAT_CONTACT_GOLD', '#f0b457', 0.54, 0.28);
    this.print = this.mat('MAT_PAD_PRINT', '#e7eef1', 0.08, 0.6);
  }

  part(mat, w, h, depth, x, y, z, bevel = 0) {
    this.add(mat, bevel
      ? rounded(mm(w), mm(h), mm(depth), mm(x), mm(y), mm(z), mm(bevel))
      : box(mm(w), mm(h), mm(depth), mm(x), mm(y), mm(z)));
  }

  // Printed markings and louvre gaps need only the outward-facing triangles.
  mark(mat, w, h, x, y, z, angle = 0) {
    const geo = new THREE.PlaneGeometry(mm(w), mm(h)).rotateZ(angle);
    if (z < 0) geo.rotateY(Math.PI);
    this.add(mat, geo.translate(mm(x), mm(y), mm(z)));
  }

  bolt(x, y, z, radius = 3) {
    this.add(this.trim, cyl(mm(radius), mm(radius), 0.0016, 8, mm(x), mm(y), mm(z), halfPi));
    this.mark(this.dark, 1.35 * radius, 0.28 * radius, x, y, z + Math.sign(z), 0.65);
  }

  // Keep live lenses independent of all static batches. The viewer clones
  // only these materials for per-device link, alarm and sensor animation.
  lens(channel, x, y, z, w, h, depth = 2.2) {
    const port = typeof channel === 'number';
    const name = port ? 'PORT_LED_' + channel : 'STATUS_LED_' + channel;
    const mat = this.mat('MAT_' + (port ? 'LED_PORT_' + channel : name), '#203141', 0.12, 0.21);
    this.addNode(name, mat, box(mm(w), mm(h), mm(depth)), [x, y, z].map(mm), port
      ? { component_type: 'port_led', port_index: channel, connection_face: 'front' }
      : { component_type: 'status_led' });
  }

  // One blank enamel label per asset. The viewer prints the CMDB model
  // onto its exact face instead of covering the ports with a full-size decal.
  finish(x, y, z, height) {
    const width = height * 12;
    this.part(this.dark, width, height, 1, x, y, z + 0.25, 0.35);
    this.mark(this.accent, height * 0.4, height * 0.68, x - width / 2 + height * 0.42, y, z + 0.9);
    return this.toGlb({ beforeSerialize(json) {
      json.scenes[0].extras = { rackvisionSilkscreen: [x, y, z + 1, width, height].map(mm) };
    } });
  }
}

// Small engraved channel numbers survive export without web fonts or images.
const digits = ['012345', '12', '01643', '01623', '5612', '05623', '056432', '012', '0123456', '015623'];
const strokes = [[0, 1], [0.5, 0.5], [0.5, -0.5], [0, -1], [-0.5, -0.5], [-0.5, 0.5], [0, 0]];
function number(b, material, value, x, y, z, size = 1.3) {
  const text = String(value);
  for (let i = 0; i < text.length; i++) {
    for (const segment of digits[text[i]]) {
      const [dx, dy] = strokes[segment];
      b.mark(material, (dx ? 0.2 : 0.93) * size, (dx ? 0.93 : 0.2) * size,
        x + ((i - (text.length - 1) / 2) * 1.6 + dx) * size, y + dy * size, z);
    }
  }
}

// A folded steel sleeve with a raised rim and a tapered inner throat. Four
// faces per band, with hard creases. Much cheaper than four solid bars per port.
function jack(b, kind, x, y, w, h, z, sign = 1, compact = false) {
  const vertices = [];
  const indices = [];
  const band = (insetA, za, insetB, zb) => {
    const corner = (idx, inset, depth) => [
      mm(x + (idx === 1 || idx === 2 ? 1 : -1) * (w / 2 - inset)),
      mm(y + (idx >= 2 ? 1 : -1) * (h / 2 - inset)), mm(z + depth),
    ];
    for (let i = 0; i < 4; i++) {
      const j = (i + 1) % 4;
      const n = vertices.length / 3;
      vertices.push(...corner(i, insetA, za), ...corner(j, insetA, za),
        ...corner(j, insetB, zb), ...corner(i, insetB, zb));
      indices.push(n, n + 1, n + 2, n, n + 2, n + 3);
    }
  };
  band(0, -0.5, 0.1, 1.8);
  band(0.1, 1.8, 0.72, 1.8);
  band(0.72, 1.8, 1.15, -0.1);
  const rim = new THREE.BufferGeometry();
  rim.setAttribute('position', new THREE.Float32BufferAttribute(vertices, 3));
  rim.setIndex(indices);
  rim.computeVertexNormals();
  b.add(b.trim, rim);
  b.mark(b.dark, w - 1.5, h - 1.5, x, y, z);
  if (kind === 'rj45') {
    b.mark(b.resin, w * 0.4, h * 0.23, x, y - sign * h * 0.28, z + 0.08);
    for (let p = 0; p < 8; p++) {
      b.mark(b.gold, 0.48, h * 0.21, x + (p - 3.5) * (w - 3) / 9, y + sign * h * 0.23, z + 0.09);
    }
  } else {
    b.mark(b.resin, w - 3, 1.3, x, y - sign * h * 0.17, z + 0.1);
    if (!compact) b.mark(kind === 'qsfp' ? b.gold : b.ear, w * 0.54, 0.42, x, y - sign * h * 0.17, z + 0.2);
  }
}

function grille(b, x, y, z, w, h, count, tilt = 0) {
  const pitch = w / count;
  for (let i = 0; i < count; i++) {
    b.mark(b.dark, pitch * 0.62, h, x + (i + 0.5) * pitch - w / 2, y, z, tilt);
  }
}

function fan(b, x, y, z, radius) {
  const disk = (mat, r, d, inner = 0) => {
    const shape = inner
      ? new THREE.RingGeometry(mm(inner), mm(r), 16)
      : new THREE.CircleGeometry(mm(r), 16);
    b.add(mat, shape.rotateY(Math.PI).translate(mm(x), mm(y), mm(z - d)));
  };
  disk(b.dark, radius, 0);
  for (let i = 0; i < 7; i++) {
    const a = i * Math.PI * 2 / 7;
    const blade = new THREE.PlaneGeometry(mm(radius * 0.59), mm(radius * 0.32))
      .rotateX(0.2).rotateZ(0.45).translate(mm(radius * 0.55), 0, 0)
      .rotateZ(a).rotateY(Math.PI);
    b.add(b.resin, blade.translate(mm(x), mm(y), mm(z - 1.4)));
  }
  disk(b.ear, radius * 0.27, 2.7);
  disk(b.ear, radius * 0.92, 2.6, radius * 0.84);
  disk(b.trim, radius * 0.63, 2.6, radius * 0.58);
  for (const s of sides) b.mark(b.ear, radius * 2, radius * 0.075, x, y, z - 2.9, s * Math.PI / 4);
}

function shell(b, h, units, bezelDepth = 14, gripZ = 438) {
  // Two-piece enclosure. Pressed lid, rolled front lip, rail returns and
  // side intakes stay inside the nominal U height, even with the lid fitted.
  b.part(b.body, 440, h - 2, 840, 0, -1, 0, 1.6);
  b.part(b.ear, 438, 1.5, 837, 0, h / 2 - 1.25, -0.5, 0.6);
  b.part(b.body, 428, 1.5, 805, 0, h / 2 - 0.75, -1, 0.5);
  b.part(b.face, 442, h - 1.1, bezelDepth, 0, 0, 420 + bezelDepth / 2, 1.7);
  for (const s of sides) {
    b.part(b.ear, 21.3, h - 1, 5, s * 230.65, 0, 422.5, 0.85);
    b.part(b.ear, 2.4, h - 4, 64, s * 220.5, 0, 388);
    const screwYs = units === 1 ? [-13, 13] : Array.from({ length: units }, (_, u) => (u - (units - 1) / 2) * U);
    for (const sy of screwYs) b.bolt(s * 233.65, sy, 425.7, 3.45);
    const gripHeight = Math.min(105, h * 0.63);
    b.part(b.resin, 5.2, gripHeight, 5, s * 225.4, 0, gripZ - 2.5, 1.2);
    for (const t of sides) b.part(b.ear, 4, 4, gripZ - 428, s * 225.4, t * (gripHeight / 2 - 2), (gripZ + 422) / 2);
    for (let i = 0; i < 30; i++) {
      const vent = new THREE.PlaneGeometry(0.0041, mm(Math.min(h * 0.58, 66))).rotateY(s * halfPi);
      b.add(b.dark, vent.translate(s * 0.2201, 0, mm(-340 + 8 * i)));
    }
    for (const z of [-370, 0, 370]) {
      b.add(b.trim, new THREE.CircleGeometry(0.0019, 8).rotateX(-halfPi).translate(s * 0.216, mm(h / 2 - 0.35), mm(z)));
    }
  }
}

function rearBay(b, h, fans) {
  b.part(b.face, 440, h - 2, 8, 0, 0, -424, 1.3);
  for (const s of sides) {
    const x = s * 155;
    b.part(b.ear, 98, h - 8, 8, x, 0, -430, 1.4);
    b.part(b.dark, 30, 19, 5, x - 22, 0, -435, 1.2);
    for (const contact of [-1, 0, 1]) b.part(b.trim, 2, 4, 1.5, x - 22 + contact * 7, contact ? -3 : 3, -438);
    fan(b, x + 20, 1.5, -434.1, 12);
    const tab = s < 0 ? b.accent : b.resin;
    for (const t of sides) b.part(tab, 3, 4, 10, x + t * 17, -12, -439);
    b.part(tab, 37, 5, 4, x, -12, -445, 1.3);
    b.bolt(x + 42, 9, -434.5, 2.1);
  }
  const pitch = 185 / fans;
  for (let i = 0; i < fans; i++) {
    const x = (i - (fans - 1) / 2) * pitch;
    b.part(b.ear, pitch - 3, h - 8, 6, x, 0, -430, 1);
    fan(b, x, 2, -433.2, Math.min((pitch - 6) / 2, (h - 17) / 2));
    b.part(b.accent, pitch * 0.65, 3, 7, x, -h / 2 + 7, -435);
  }
}

function frontControls(b, topRow) {
  if (topRow) {
    for (const [channel, x] of [['SYS', -207.5], ['PWR', -192.1], ['FAN', -176.6]]) {
      b.mark(b.dark, 5, 4.8, x, 12.8, 434.68);
      b.lens(channel, x, 12.8, 435.8, 3.4, 3.4, 2.4);
    }
  } else {
    b.part(b.accent, 4, 35, 2.6, -214, 0, 434.5, 0.7);
    for (const [channel, y] of [['PWR', 11], ['SYS', 0], ['ALM', -11]]) {
      b.mark(b.dark, 6.8, 5.2, -204, y, 434.62);
      b.lens(channel, -204, y, 435.8, 4.8, 3.6, 2.6);
    }
    for (const s of sides) jack(b, 'rj45', -186, s * 6, 14, 11.6, 434.9, s);
  }
}

// Port centres and live LED offsets follow the deployed v2 harness. The
// adjoining end cages in a dense six-pair bank share an 8 mm boundary.
function opticalSwitch(finish, fans, vents, angle, uplinks = 8, qsfpOffset = 4) {
  const b = new Device(finish);
  shell(b, U - 0.9, 1);
  rearBay(b, U - 0.9, fans);
  frontControls(b, true);
  const strip = b.mat('MAT_LABEL_STRIP', '#303e4b', 0.25, 0.57);
  b.part(strip, 432, 5, 1, 0, -2, 434.2);
  for (let group = 0; group < vents; group++) {
    const pitch = 332 / vents;
    grille(b, -119 + (group + 0.5) * pitch, 14.5, 434.72, pitch - 7, 7, Math.floor(pitch / 4), angle);
  }
  for (let bank = 0; bank < 5; bank++) {
    const wide = bank === 4;
    const count = wide ? uplinks / 2 : 6;
    const left = wide ? (uplinks === 8 ? 134 : 138) : -208 + bank * 84;
    const span = wide ? (uplinks === 8 ? 74 : 68) : 76;
    const pad = wide ? 10 : 3.9;
    for (const s of sides) {
      b.mark(b.resin, span + 2 * pad, 8.3, left + span / 2, -2 + s * 6.4, 434.8);
    }
    b.mark(b.accent, span + 2 * pad, 1.1, left + span / 2, -18.5, 434.7);
    for (let col = 0; col < count; col++) {
      const x = left + col * span / (count - 1);
      const pinched = (bank > 0 && col === 0) || (bank < 3 && col === 5);
      const w = wide ? 18.2 : pinched ? 7.8 : 11.4;
      for (let row = 0; row < 2; row++) {
        const s = row === 0 ? 1 : -1;
        const port = bank * 12 + col * 2 + row + 1;
        jack(b, wide ? 'qsfp' : 'sfp', x, -2 + s * 6.4, w, 7.4, 435, s);
        const offset = wide ? qsfpOffset : 2.8;
        b.lens(port, x - s * offset, -2 + s * 1.9, 435.8, wide ? 3.8 : 3, 1.8);
        if (!row) number(b, b.print, port, x, -2, 434.94, 0.89);
      }
    }
  }
  return b.finish(-145, 14.4, 434, 3.8);
}

// Each row is [first port, columns, first X, last X, connector type].
const copper48 = [-168, -88, -8, 72].map((x, i) => [i * 12 + 1, 6, x, x + 68, 'rj45']);
const campus48 = [...copper48, [49, 4, 158, 208, 'sfp']];
const generic48 = [
  ...[-164, -74, 16, 106].map((x, i) => [i * 12 + 1, 6, x, x + 72, 'rj45']),
  [49, 2, 188, 205, 'sfp'],
];
const generic24 = [[1, 6, -55, 25, 'rj45'], [13, 6, 45, 125, 'rj45'], [25, 2, 165, 192, 'sfp']];
const fiber = [[1, 6, -140, -55, 'sfp'], [13, 6, -30, 55, 'sfp'], [25, 4, 100, 185, 'qsfp']];
const catalyst24 = [[1, 6, -62, 16, 'rj45'], [13, 6, 34, 112, 'rj45'], [25, 4, 142, 206, 'sfp']];
const firewall = [[1, 2, -145, -125, 'rj45'], [5, 6, -85, -5, 'rj45'], [17, 4, 25, 82, 'sfp']];
const wireless = [[0, 6, -52, 24, 'rj45'], [12, 6, 36, 112, 'rj45'], [24, 2, 145, 175, 'sfp']];

function accessSwitch(finish, banks, fans, intake) {
  const b = new Device(finish);
  const catalyst = finish === finishes.cisco;
  shell(b, U - 0.9, 1, 14, catalyst ? 438.1 : 438);
  rearBay(b, U - 0.9, fans);
  frontControls(b, false);
  if (intake) {
    const [x, w, angle] = intake;
    b.part(b.ear, w + 6, 29, 2.3, x, 0, 434.9, 1);
    grille(b, x, 0, 436.2, w - 8, 22, Math.round(w / 4.3), angle);
    for (const s of sides) b.bolt(x + s * (w / 2 - 1), 0, 436.5, 2);
  }
  if (catalyst) b.add(b.accent, cyl(0.0024, 0.0027, 0.002, 10, -0.194, 0.014, 0.435, halfPi));
  for (const [first, cols, left, right, kind] of banks) {
    const pitch = (right - left) / (cols - 1);
    const width = Math.min(kind === 'qsfp' ? 18.5 : 13.2, pitch - 1.8);
    const height = kind === 'qsfp' ? 10.5 : 9.6;
    const bankWidth = right - left + width;
    const xMid = (left + right) / 2;
    b.part(b.resin, bankWidth, 30.8, 1.6, xMid, 0, 433.95);
    b.mark(kind === 'rj45' ? b.ear : b.accent, bankWidth, 1.35, xMid, -17.6, 434.8);
    for (let col = 0; col < cols; col++) {
      const x = left + col * pitch;
      for (let row = 0; row < 2; row++) {
        const s = row === 0 ? 1 : -1;
        const port = first + col * 2 + row;
        jack(b, kind, x, s * 7.2, width, height, 435, s);
        b.lens(port, x, s * (9.6 + height / 2), 435.8, 3.4, 2);
        if (!row) number(b, b.print, port, x, 0, 434.94, 1.35);
      }
    }
  }
  return b.finish(-144, 18.2, 434, 4.5);
}

function patchPanel() {
  const b = new Device(finishes.graphite);
  b.part(b.face, 482.6, U - 1, 12, 0, 0, 424, 1.5);
  b.part(b.body, 442, 12, 8, 0, -12, 340, 1);
  for (const s of sides) {
    b.part(b.body, 6, 10, 90, s * 218, -12, 382);
    for (const t of sides) b.bolt(s * 233, t * 13, 430.8, 3.6);
  }
  // Invert RackGlbDevice's nominal scale for RackCableLayer's 12 x 2
  // endpoints. The viewer fits a 43.45 mm panel into a 42.45 mm U gap.
  const fieldWidth = 478.6 - 66;
  const portWidth = 20.5;
  const pitch = (fieldWidth - portWidth) / 11;
  const rowY = 6.8 * (U - 1) / (U - 2);
  for (let col = 0; col < 12; col++) {
    const x = -fieldWidth / 2 + col * pitch;
    b.part(b.resin, 33, 27.6, 2, x + 5.5, 0, 430.7, 0.6);
    for (let row = 0; row < 2; row++) {
      const s = row === 0 ? 1 : -1;
      const y = s * rowY;
      jack(b, 'rj45', x, y, portWidth, 11.7, 432.2, s);
      b.part(b.print, 9.6, 8, 1.6, x + 16, y, 431.9);
      number(b, b.dark, row * 12 + col + 1, x + 16, y, 432.9, 1.7);
      b.part(b.ear, 15, 11, 27, x, y, 405);
      b.part(row ? b.accent : b.print, 13, 5, 8, x, y, 391);
    }
    b.mark(b.dark, 5.5, 3, x, -12, 344.1);
  }
  return b.finish(-152, 17.2, 430, 5);
}

function server(units) {
  const b = new Device(units === 1 ? finishes.graphite : finishes.black);
  const h = U * units - 0.9;
  shell(b, h, units);
  rearBay(b, h, 6);
  const large = units === 2;
  const height = large ? 22 : 29;
  const front = large ? 439 : 438.5;
  const cols = large ? 4 : 8;
  for (let row = 0; row < (large ? 3 : 1); row++) {
    const y = large ? 26 - row * 26 : 0;
    for (let col = 0; col < cols; col++) {
      // Reserve a window for the fixed status strip between the top two sleds.
      const controlBay = large && row < 2 && col === 0;
      const width = large ? (controlBay ? 60 : 97) : 41;
      const x = large ? -155 + col * 103 + (controlBay ? 18.5 : 0) : -145 + col * 44;
      const gripX = x + width / 2 - 6;
      b.part(b.ear, width, height, 3, x, y, 434.5, 1.3);
      b.part(b.resin, width - 3, height - 3, 2, x, y, 436, 0.8);
      grille(b, x - 5, y, 437.2, width - 18, height - 9, large ? 17 : 6, 0.21);
      b.part(b.accent, 6.3, height - 6, 3, gripX, y, front - 1.65, 1.1);
      number(b, b.dark, row * cols + col + 1, gripX, y, front, 1.15);
    }
  }
  if (large) {
    b.part(b.resin, 48, 48, 1.6, -192, 13, 433.8, 0.6);
    for (const y of [0, 25]) grille(b, -192, y, 434.86, 40, 10, 10, 0.15);
  } else {
    grille(b, 199, 0, 434.7, 28, 30, 7);
  }
  frontControls(b, large);
  return b.finish(-122, h / 2 - 3.7, 434, 5);
}
function core(finish, vanes, tilt, tall = false) {
  const b = new Device(finish);
  const units = tall ? 10 : 8;
  const h = U * units - 2;
  const slots = tall
    ? ['rj45', 'sfp', 'mpu', 'mpu', 'sfp', 'sfp', 'qsfp']
    : ['mpu', 'mpu', 'sfp', 'sfp', 'qsfp', 'qsfp'];
  const shelf = h * 0.14;
  const shelfY = -h / 2 + shelf / 2 + 10;
  const pitch = (h - shelf - 42) / slots.length;
  const card = pitch - 5;
  shell(b, h, units, 14, 447);
  b.part(b.accent, 269, 4, 3, 73.5, h / 2 - 9, 434.5, 1);
  for (let i = 0; i < slots.length; i++) {
    const kind = slots[i];
    const y = h / 2 - 20 - (i + 0.5) * pitch;
    b.part(b.dark, 425, card + 4, 2, 0, y, 434.7);
    b.part(kind === 'mpu' ? b.ear : b.body, 418, card, 4, 0, y, 436, 1.4);
    for (const s of sides) {
      b.part(b.resin, 13, card - 3, 6, s * 203, y, 439, 1.25);
      b.part(b.accent, 9, card * 0.65, 8, s * 203, y + 2, 443, 1.55);
      b.bolt(s * 192, y, 438.7, 3);
    }
    number(b, b.print, i + 1, -180, y - 5, 438.2, 2.4);
    const channel = kind === 'mpu' ? (i === 0 ? 'SYS' : 'PWR') : 'FAN';
    b.lens(channel, -180, y + card * 0.18, 439, 4, 4, 4);
    if (kind === 'mpu') {
      for (let p = 0; p < 4; p++) {
        const x = -145 + p * 24;
        jack(b, p < 2 ? 'rj45' : 'sfp', x, y, 16, 12, 438.4);
        b.mark(b.print, 10, 1.2, x, y + 10, 438.2);
      }
      b.part(b.resin, 201, card * 0.72, 2.5, 64, y, 438.25, 1);
      grille(b, 64, y, 439.7, 186, card * 0.58, vanes, tilt);
    } else {
      const wide = kind === 'qsfp';
      for (let c = 0; c < (wide ? 18 : 24); c++) {
        const x = wide ? -165 + (c / 17) * 340 : -166 + Math.floor(c / 6) * 88 + (c % 6) * 13.2;
        for (const s of sides) jack(b, kind, x, y + s * card * 0.22, wide ? 16 : 11, card * 0.31, 438.5, s, true);
      }
    }
  }

  for (let i = 0; i < 4; i++) {
    const x = -156 + i * 104;
    b.part(b.ear, 98, shelf, 8, x, shelfY, 437, 2);
    b.part(b.resin, 55, shelf * 0.73, 3, x - 15, shelfY, 441, 1);
    grille(b, x - 15, shelfY, 442.7, 48, shelf * 0.58, 11, tilt);
    b.part(b.accent, 10, shelf * 0.7, 6, x + 32, shelfY, 447, 2);
    for (const s of sides) b.part(b.resin, 9, 5, 6, x + 32, shelfY + s * (shelf * 0.35 - 3), 443);
  }
  b.part(b.face, 440, h - 4, 10, 0, 0, -425, 1);
  for (const s of sides) {
    const y = s * h * 0.22;
    for (let col = 0; col < 4; col++) {
      const x = -150 + col * 100;
      b.part(b.ear, 92, h * 0.38, 9, x, y, -432, 1.9);
      fan(b, x, y, -436.8, 36);
      b.part(b.accent, 64, 6, 5, x, y - h * 0.15, -438, 1.2);
      for (const t of sides) b.bolt(x + t * 35, y + h * 0.15, -437.5, 3);
    }
  }
  return b.finish(-143, h / 2 - 9, 434, 10);
}

function ups(units) {
  const b = new Device(['#404853', '#1d2835', '#55ccdf']);
  const h = U * units - 1.5;
  const glass = b.mat('MAT_UPS_LCD_GLASS', '#0e293b', 0.29, 0.15, { emissive: [0.002, 0.02, 0.04] });
  const ink = b.mat('MAT_UPS_LCD_INK', '#9fe5f8', 0.04, 0.18, { emissive: [0.15, 0.52, 0.67] });
  const breaker = b.mat('MAT_UPS_BREAKER', '#e74135', 0.15, 0.32);
  shell(b, h, units, 18, 442);

  b.part(b.resin, 247, h - 14, 6, -88, 0, 438, 2.2);
  for (const s of sides) {
    grille(b, -88, s * h * 0.2, 441.2, 227, h * 0.32, 38, s * (units === 2 ? 0.45 : 0.26));
    b.bolt(-206, s * (h / 2 - 15), 441.7, 2.3);
  }
  b.part(b.dark, 148, h * 0.8, 5, 125, 0, 438.5, 2.2);
  b.part(glass, 95, h * 0.42, 2, 115, h * 0.06, 441, 0.8);
  // A schematic AC symbol, independent of telemetry. No fabricated readings.
  const trace = [];
  for (let j = 0; j <= 24; j++) {
    trace.push(new THREE.Vector3(mm(79 + j * 3), mm(h * (0.06 + 0.1 * Math.sin(j * Math.PI / 6))), 0.4424));
  }
  b.add(ink, new THREE.TubeGeometry(new THREE.CatmullRomCurve3(trace), 32, 0.0006, 4));
  for (let i = 0; i < 5; i++) {
    b.part(i === 4 ? b.accent : b.ear, 14, 8, 6, 77 + i * 20, -h * 0.26, 441, 2);
  }
  for (const [i, channel] of ['PWR', 'SYS', 'FAN', 'ALM'].entries()) {
    b.lens(channel, 181, h * (0.24 - i * 0.14), 441, 6, 4, 4);
  }

  b.part(b.face, 440, h - 4, 10, 0, 0, -425, 1.7);
  for (let col = 0; col < 5; col++) {
    for (const s of sides) {
      const x = col === 4 ? 10 + 20 * s : -175 + col * 36;
      const y = col === 4 ? 0 : s * h * 0.2;
      b.part(b.ear, col === 4 ? 32 : 26, 22, 5, x, y, -431, 1.3);
      b.part(b.dark, col === 4 ? 28 : 22, 18, 4, x, y, -434, 1.5);
      for (const t of [-1, 0, 1]) b.mark(b.ear, 2, 5, x + t * 6, y + (t ? -2 : 2), -436.2);
    }
  }
  b.part(breaker, 24, 28, 12, 75, 0, -432, 1.7);
  b.part(b.ear, 75, 24, 7, 145, h * 0.22, -432, 1.4);
  b.part(b.dark, 16, 11, 4, 128, h * 0.22, -435, 0.6);
  fan(b, 155, -h * 0.18, -430.5, Math.min(28, h * 0.24));
  return b.finish(-164, h / 2 - 4, 438, 5);
}

const { graphite, black, h3c, cisco, huawei, ruijie, zte } = finishes;
export const deviceAssets = [
  ['h3c_s6800_family.glb', () => opticalSwitch(h3c, 5, 4, 0, 8, 4.2)],
  ['h3c_s6850_family.glb', () => opticalSwitch([h3c[0], '#dfe5ea', h3c[2]], 5, 6, 0.27, 8, 4.2)],
  ['h3c_s6805_family.glb', () => opticalSwitch([h3c[0], '#96a5b7', h3c[2]], 5, 3, -0.25, 8, 4.2)],
  ['h3c_s5130s_ei_family.glb', () => accessSwitch(h3c, campus48, 3)],
  ['h3c_s5560x_ei_family.glb', () => accessSwitch(h3c, campus48.map(([p, n, a, z]) => [p, n, a, z, 'sfp']), 3)],
  ['h3c_s10500x_chassis_8u.glb', () => core(h3c, 38, 0.1)],
  ['cisco_catalyst_9300_24p.glb', () => accessSwitch(cisco, catalyst24, 3, [-125, 78, 0.22])],
  ['cisco_catalyst_9300_48p.glb', () => accessSwitch(cisco, [...copper48, [49, 4, 158, 206, 'sfp']], 3)],
  ['cisco_nexus_93180yc_fx3.glb', () => opticalSwitch(cisco, 4, 4, -0.3, 6)],
  ['cisco_catalyst_9407r_chassis_10u.glb', () => core(cisco, 34, 0.22, true)],
  ['huawei_s5755_h_family.glb', () => accessSwitch(huawei, campus48, 4)],
  ['huawei_s6730_h_v2_family.glb', () => opticalSwitch([huawei[0], '#c8d3df', huawei[2]], 4, 5, 0.23)],
  ['huawei_ce6800_family.glb', () => opticalSwitch(huawei, 4, 8, 0)],
  ['huawei_ce12800_chassis_8u.glb', () => core(huawei, 29, -0.16)],
  ['ruijie_campus_family.glb', () => accessSwitch(ruijie, campus48, 4)],
  ['ruijie_s6510_dc_1u.glb', () => opticalSwitch(ruijie, 4, 3, 0.4)],
  ['ruijie_dc_family.glb', () => core(ruijie, 32, 0)],
  ['zte_zxr10_9904_s.glb', () => core(zte, 41, 0.2)],
  ['generic_ups_2u.glb', () => ups(2)],
  ['generic_ups_3u.glb', () => ups(3)],
  ['generic_switch_1u_48p.glb', () => accessSwitch(graphite, generic48, 4)],
  ['generic_switch_1u_24p.glb', () => accessSwitch(black, generic24, 3, [-115, 72, -0.24])],
  ['generic_switch_1u_sfp.glb', () => accessSwitch(black, fiber, 4)],
  ['generic_switch_dc_1u.glb', () => opticalSwitch(graphite, 5, 5, -0.15, 8, 4.2)],
  ['generic_firewall_1u.glb', () => accessSwitch(['#382f35', '#252735', '#ef4748'], firewall, 4, [156, 89, 0.29])],
  ['generic_wireless_ac_1u.glb', () => accessSwitch(graphite, wireless, 3, [-112, 87, 0.42])],
  ['generic_patch_panel_cat6_24p.glb', patchPanel],
  ['generic_server_1u.glb', () => server(1)],
  ['generic_server_2u.glb', () => server(2)],
];
