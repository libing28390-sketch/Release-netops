/**
 * The modular demo has its own 1.1 coordinate contract. Dimensions below are
 * millimetres, Z is up, +Y faces the aisle, and the front lip is at Y = 0.
 * Build the same parts for the individual FRUs and the assembled example.
 */
import * as THREE from 'three';
import { BatchBuilder, box, cyl, rounded, U_M } from './geometry.mjs';

const slotTypes = ['48ge', '48ge', '24sfp', 'blank', '48ge', '24sfp', 'blank', '48ge'];
const mm = n => n / 1000;
const pad = (n, count = 2) => String(n).padStart(count, '0');
const origin = 'BOTTOM_FRONT_CENTER';
const height = U_M * 7000;

class ModularAsset {
  constructor(key, model) {
    this.meta = {
      asset_key: `generic_modular_${key}`, vendor: 'generic', exact_model: `Nexora Modular ${model} Demo`,
      coordinate_system: 'X=left_right,Y=front_back,Z=vertical', front_direction: '+Y',
      schema_version: '1.1', unit: 'meter', lod: 'LOD0', asset_kind: 'device',
      source_export: 'nexora_modular_switch_glb_demo',
    };
    this.nodes = [];
    this.templates = new Map();
    const b = this.builder = new BatchBuilder();
    this.m = {
      case: b.mat('MAT_CHASSIS', '#637383', 0.53, 0.4),
      face: b.mat('MAT_FRONT_PANEL', '#2e3e50', 0.45, 0.31),
      steel: b.mat('MAT_BRUSHED_STEEL', '#bdcad1', 0.67, 0.27),
      port: b.mat('MAT_PORT', '#8f9fad', 0.56, 0.36),
      black: b.mat('MAT_SOCKET_BLACK', '#090f16', 0.05, 0.6),
      label: b.mat('MAT_LABEL', '#e6f2f4', 0.1, 0.41),
      green: b.mat('MAT_LED_GREEN', '#55e0b0', 0.1, 0.2, { emissive: [0.03, 0.42, 0.19] }),
      amber: b.mat('MAT_LED_AMBER', '#ffb638', 0.1, 0.2, { emissive: [0.56, 0.17, 0.01] }),
      copper: b.mat('MAT_CONTACT', '#edb76e', 0.6, 0.25),
      latch: b.mat('MAT_RELEASE', '#1cacc9', 0.26, 0.31),
    };
  }

  part(x0 = 0, y0 = 0, z0 = 0) {
    const position = (x, y, z) => [mm(x0 + x), mm(y0 + y), mm(z0 + z)];
    return {
      m: this.m,
      detail: (mat, geometry) => {
        this.builder.add(mat, geometry.translate(x0, y0, z0).scale(0.001, 0.001, 0.001));
      },
      anchor: (name, x, y, z, extra) => {
        this.nodes.push({ name, translation: position(x, y, z), extras: { component_type: 'semantic_anchor', ...extra } });
      },
      // Share port/LED geometry while keeping every named node addressable.
      mesh: (name, type, mat, geometry, xyz = [0, 0, 0], extra = {}, key = name) => {
        const extras = { component_type: type, source_name: name, ...extra };
        const translation = position(...xyz);
        if (this.templates.has(key)) {
          this.nodes.push({ name, translation, extras, template: this.templates.get(key) });
        } else {
          this.templates.set(key, name);
          const shape = typeof geometry === 'function' ? geometry() : geometry;
          this.builder.addNode(name, mat, shape.scale(0.001, 0.001, 0.001), translation, extras);
        }
      },
    };
  }

  build() {
    const meta = this.meta;
    return this.builder.toGlb({ beforeSerialize: json => {
      const rootIndex = json.scenes[0].nodes[0];
      const root = json.nodes[rootIndex];
      const meshes = new Map(json.nodes.map(n => [n.name, n.mesh]));
      for (const { template, ...node } of this.nodes) {
        if (template) node.mesh = meshes.get(template);
        root.children.push(json.nodes.push(node) - 1);
      }
      root.name = 'ASSET_ROOT';
      root.extras = { component_type: 'asset_root', asset_origin: origin };
      const bounds = new THREE.Box3();
      const counts = {};
      const anchors = {};
      let ports = 0;
      for (const node of json.nodes) {
        node.extras = { ...meta, component_type: 'detail', ...node.extras };
        const type = node.extras.component_type;
        if (node === root) continue;
        counts[type] = (counts[type] ?? 0) + 1;
        if (type === 'semantic_anchor') {
          anchors[node.name] = node.translation;
          if (node.extras.anchor_type === 'port_connection') ports++;
          continue;
        }
        const pos = json.accessors[json.meshes[node.mesh].primitives[0].attributes.POSITION];
        const offset = new THREE.Vector3().fromArray(node.translation ?? [0, 0, 0]);
        for (const point of [pos.min, pos.max]) bounds.expandByPoint(new THREE.Vector3().fromArray(point).add(offset));
      }
      const normalized_bounds_m = { min: bounds.min.toArray(), max: bounds.max.toArray() };
      json.asset.extras = { ...meta, production_baseline: false, normalization: { origin, target_axes: 'X=right,Y=front,Z=vertical' } };
      json.scenes[0].extras = { ...meta, origin, normalized_bounds_m };
      json.extras = {
        rackvision_schema_version: meta.schema_version, rackvision_coordinate_system: meta.coordinate_system,
        rackvision_front_direction: meta.front_direction, rackvision_asset_key: meta.asset_key,
        rackvision_asset_kind: meta.asset_kind,
        normalization: {
          geometry: { normalized_bounds_m },
          nodes: { root_index: rootIndex, semantic_counts: counts, anchor_positions: anchors, port_anchor_count: ports },
        },
      };
    } });
  }
}

// Screen printing, vent slots and contact strips are deliberately planar.
function mark(w, h, x, y, z, rear = false) {
  return new THREE.PlaneGeometry(w, h).rotateX(rear ? Math.PI / 2 : -Math.PI / 2).translate(x, y, z);
}

function fastener({ detail, m }, x, y, z, r, rear = false) {
  const sign = rear ? -1 : 1;
  detail(m.steel, cyl(r, r, 0.8, 10, x, y, z));
  detail(m.black, mark(r * 1.3, r * 0.27, x, y + sign * 0.65, z, rear));
}

// A hollow metal cage. The backplate sits behind the cable connection anchor,
// with an open entrance and a recessed tongue instead of a solid plug.
function portCage(w, h, iw, ih) {
  const outer = new THREE.Shape();
  outer.moveTo(-w / 2, -h / 2).lineTo(w / 2, -h / 2).lineTo(w / 2, h / 2).lineTo(-w / 2, h / 2).closePath();
  const inner = new THREE.Path();
  inner.moveTo(-iw, -ih).lineTo(-iw, ih).lineTo(iw, ih).lineTo(iw, -ih).closePath();
  outer.holes.push(inner);
  return new THREE.ExtrudeGeometry(outer, {
    depth: 5.5, bevelSegments: 1, bevelThickness: 0.12, bevelSize: 0.12,
  }).rotateX(-Math.PI / 2).translate(0, -2.75, 0);
}

function port(p, slot, index, media, x, y, z) {
  const { mesh, detail, anchor, m } = p;
  const mgmt = media === 'mgmt';
  const optical = media === 'sfp';
  const [w, h] = mgmt ? [14, 10] : optical ? [6.825, 10.036] : [5.525, 9.071];
  const kind = mgmt ? 'MGMT' : optical ? 'SFP' : 'GE';
  const prefix = slot ? slot + '_' : '';
  const source = mgmt ? prefix : prefix + (slot ? `linecard_${optical ? '24sfp' : '48ge'}_` : '');
  const id = pad(index, 3);
  const connection_anchor = `PORT_ANCHOR_FRONT_${prefix}${id}`;
  const common = { port_index: index, port_media_type: media, port_slot: slot, connection_face: 'front', connection_anchor };
  const standaloneMgmt = mgmt && !slot;
  const source_name = mgmt ? `${source}mgmt_port_${index}` : `${source}${kind}_${pad(index)}`;
  const name = standaloneMgmt ? source_name : `${prefix}PORT_${kind}_${id}`;
  const rim = mgmt ? 0.85 : 0.5;
  const iw = w / 2 - rim, ih = h / 2 - rim;
  mesh(name, 'port_cage', optical ? m.steel : m.port, () => portCage(w, h, iw, ih), [x, y, z],
    { ...common, source_name, port_group: prefix + (mgmt ? 'MANAGEMENT' : 'SERVICE') }, media);
  anchor(connection_anchor, x, y, z, { ...common, anchor_type: 'port_connection' });
  detail(m.black, mark(w, h, x, y - 2.6, z));
  detail(m.copper, mark(iw * 1.5, 0.6, x, y - 1.2, z + 0.67 * ih));
  if (optical) {
    mesh(`${prefix}PORT_LED_${id}`, 'port_led', m.green, box(1.09, 0.55, 1.05),
      [x + 2.32, y + 3.1, z + 4.65], { ...common, led_channel: 'port', source_name: source + 'LED_' + pad(index) }, 'sfp-led');
  } else {
    detail(m.face, mark(iw, 1.1, x, y - 0.6, z - ih + 0.52));
  }
}

function linecard(p, type, slot = null) {
  const { mesh, detail, m } = p;
  const blank = type === 'blank';
  const optical = type === '24sfp';
  const prefix = slot ? slot + (blank ? '_blank_' : `_linecard_${type}_`) : '';
  const front = blank ? -2 : -10;
  const depth = blank ? 349 : 359;
  const body = blank ? 'blank' : 'linecard';
  const accent = optical ? m.copper : m.latch;
  mesh(prefix + body + '_body', blank ? 'blank_panel' : 'linecard_body', m.case,
    rounded(26.5, 335, 183, 0, 167.5 - depth, 96.5, 1.5));
  mesh(prefix + body + '_face', blank ? 'blank_panel' : 'linecard_face', blank ? m.face : m.case,
    rounded(32.5, front + depth - 335, 193, 0, (front - depth + 335) / 2, 96.5, 1.35));
  if (!slot) {
    for (const side of [-1, 1]) {
      detail(m.face, box(0.8, 284, 4, side * 13.4, 171 - depth, 11));
      detail(m.face, box(0.8, 284, 4, side * 13.4, 171 - depth, 182));
      for (let i = 0; i < 30; i++) {
        detail(m.black, new THREE.PlaneGeometry(46, 2).rotateY(side * Math.PI / 2)
          .translate(13.65 * side, 42 - depth + i * 4.5, 96));
      }
    }
  }
  if (blank) {
    detail(m.black, rounded(22, 1, 140, 0, -1.6, 96.5, 0.4));
    for (let i = 0; i < 32; i++) detail(m.case, box(19, 1.1, 1.6, 0, -0.8, 34.5 + 4 * i));
    for (const z of [12, 181]) fastener(p, 0, -1.8, z, 2.6);
    detail(m.steel, box(12, 2, 1, 0, -1, 22));
    return;
  }
  // Pivot arms clear the entire port field, including the top and bottom rows.
  for (const top of [false, true]) {
    const z = top ? 182 : 11;
    mesh(prefix + (top ? 'ejector_top' : 'ejector_bottom'), 'ejector', m.face,
      rounded(27.5, 9.5, 11, 0, -6.25, z, 1.9));
    fastener(p, -9, -1.25, z, 2.4);
    detail(accent, rounded(12, 1.6, 7, 4, -1.15, z, 0.7));
    for (let i = 0; i < 3; i++) detail(m.face, box(0.7, 0.55, 4, 2 + 2 * i, -0.275, z));
    detail(accent, box(23, 0.6, 1.5, 0, -9.8, top ? 171 : 22));
  }
  if (optical) {
    for (let i = 0; i < 4; i++) {
      detail(m.black, mark(21, 1.7, 0, -9.5, 27 + 3.2 * i));
      detail(m.black, mark(21, 1.7, 0, -9.5, 166 - 3.2 * i));
    }
  }
  const cols = optical ? 3 : 4;
  const rows = optical ? 8 : 12;
  for (let row = 0; row < rows; row++) {
    const z = 96.5 + ((rows - 1) / 2 - row) * (optical ? 13.0468 : 11.33875);
    for (let col = 0; col < cols; col++) {
      const x = (col - (cols - 1) / 2) * (optical ? 8.0535 : 6.63);
      port(p, slot, row * cols + col + 1, optical ? 'sfp' : 'copper', x, -7, z);
    }
  }
}

function supervisor(p, slot = null) {
  const { mesh, detail, m } = p;
  const prefix = slot ? slot + '_' : '';
  mesh(prefix + 'supervisor_body', 'supervisor_module', m.case, rounded(98, 300, 48, 0, -172, 27, 2));
  mesh(prefix + 'supervisor_face', 'supervisor_module', m.face, rounded(102, 14, 54, 0, -15, 27, 1.9));
  detail(m.black, rounded(78, 1.4, 9, 0, -7.6, 11, 0.5));
  for (let i = 0; i < 5; i++) {
    const x = (i - 2) * 15;
    mesh(prefix + 'status_led_' + (i + 1), 'status_led', i === 4 ? m.amber : m.green,
      cyl(1.65, 2.1, 1.6, 12, x, -6.3, 11), undefined, { led_channel: 'system' });
    detail(m.label, mark(4.2, 0.6, x, -7.65, 18));
  }
  for (let i = 0; i < 4; i++) port(p, slot, i + 1, 'mgmt', (i - 1.5) * 20, -5, 31);
  for (const side of [-1, 1]) {
    detail(m.port, rounded(6, 9, 38, side * 45, -4.5, 27, 1.6));
    fastener(p, side * 37, -7.8, 46, 2);
  }
  detail(m.latch, box(56, 1, 2, 0, -7.6, 46));
  if (!slot) {
    for (let i = 0; i < 22; i++) {
      detail(m.face, new THREE.PlaneGeometry(49, 1.8).translate(0, -285 + i * 5, 51.45));
    }
  }
}

// -Y exhaust: contoured impeller, recessed hub and concentric wire guard.
function blower(p, name, hub, x, y, z, radius) {
  const { mesh, detail, m } = p;
  const role = hub ? 'fan_tray' : 'power_module';
  mesh(name, role, m.black, cyl(radius, radius, 1.3, 32, x, y - 0.4, z));
  const blade = new THREE.Shape();
  blade.moveTo(0, 0.18).quadraticCurveTo(-0.38, 0.56, -0.18, 0.89)
    .lineTo(0.24, 0.84).quadraticCurveTo(-0.08, 0.66, 0.1, 0.19).closePath();
  const vane = new THREE.ShapeGeometry(blade, 3).scale(radius, radius, 1).rotateX(Math.PI / 2);
  for (let i = 0; i < 7; i++) {
    detail(m.case, vane.clone().rotateY(i * Math.PI * 2 / 7).translate(x, y - 1.3, z));
  }
  const spindle = cyl(radius * 0.24, radius * 0.25, 3.5, 16, x, y - 2.45, z);
  if (hub) mesh(hub, role, m.face, spindle);
  else detail(m.face, spindle);
  for (const scale of [0.48, 0.74, 0.98]) {
    detail(m.port, new THREE.TorusGeometry(radius * scale, 0.52, 4, 24)
      .rotateX(Math.PI / 2).translate(x, y - 3.2, z));
  }
  for (const sign of [-1, 1]) {
    detail(m.port, box(1.2, 1.3, radius * 2.25).rotateY(sign * Math.PI / 4).translate(x, y - 3.6, z));
  }
  detail(m.steel, cyl(radius * 0.2, radius * 0.16, 1, 12, x, y - 4.6, z));
  for (const dx of [-1, 1]) {
    for (const dz of [-1, 1]) fastener(p, x + dx * radius, y - 0.2, z + dz * radius, 1.25, true);
  }
}

function fanTray(p, installed = false) {
  const { mesh, detail, m } = p;
  const depth = installed ? 80 : 99.5;
  const prefix = installed ? 'FANTRAY_' : '';
  mesh(prefix + 'fan_tray_body', 'fan_tray', m.case, rounded(356, depth, 61, 0, depth / 2 - 100, 32, 2));
  mesh(prefix + 'fan_face', 'fan_tray', m.face, rounded(360, 12, 64, 0, -106, 32, 2));
  for (let i = 1; i <= 5; i++) {
    const x = (i - 3) * 70;
    blower(p, prefix + 'fan_' + i, prefix + 'fan_hub_' + i, x, -112, 32, 23.5);
    if (!installed) {
      for (let j = 0; j < 14; j++) detail(m.black, mark(43, 1.9, x, 0, 9 + j * 3.5));
    }
  }
  for (const sign of [-1, 1]) {
    const x = sign * 172.8;
    for (const z of [13, 51]) detail(m.port, box(5, 9, 6, x, -115.5, z));
    detail(m.latch, rounded(5, 4.6, 44, x, -119.7, 32, 1.2));
  }
}

function power(p, slot = null) {
  const { mesh, detail, m } = p;
  const prefix = slot ? slot + '_' : '';
  // In the assembled example the PSU stops at the shared supervisor midplane.
  const depth = slot ? 112 : 280;
  mesh(prefix + 'psu_body', 'power_module', m.case, rounded(92, depth, 54, 0, depth / 2 - 280, 28, 1.5));
  mesh(prefix + 'psu_rear_face', 'power_module', m.face, rounded(94, 14, 56, 0, -287, 28, 1.6));
  blower(p, prefix + 'psu_fan', null, 20, -294, 28, 18.5);
  mesh(prefix + 'power_inlet', 'power_module', m.black, rounded(24, 6, 17, -21, -296.5, 37, 1.4));
  for (const dx of [-1, 0, 1]) detail(m.steel, box(1.1, 1.5, 4, -21 + 6 * dx, -299.6, dx ? 35 : 40));
  detail(m.black, rounded(17, 3, 7, -24, -295, 13, 1));
  mesh(prefix + 'psu_led', 'status_led', m.green, cyl(1.9, 1.7, 2, 12, -28, -296.2, 13),
    undefined, { led_channel: 'power' });
  detail(m.label, mark(5, 1, -21, -296.9, 13, true));
  for (const z of [10, 46]) detail(m.port, box(4, 7, 4, -41, -296, z));
  detail(m.latch, rounded(5, 4, 40, -41, -300, 28, 1.1));
  for (let i = 0; i < 5; i++) detail(m.black, mark(6, 2, -8, -294.5, 8 + 3.5 * i, true));
  if (!slot) {
    for (let i = 0; i < 26; i++) {
      detail(m.face, new THREE.PlaneGeometry(58, 2).translate(0, -150 + 4 * i, 55.45));
    }
  }
}

function chassis(asset, installed) {
  // The assembled unit extends 6 mm farther into the aisle at the ejectors.
  const p = asset.part(0, installed ? -6 : 0, 0);
  const { mesh, detail, anchor, m } = p;
  const mid = height / 2;
  const slotMid = mid + 35;
  mesh('chassis_top', 'chassis_body', m.case, rounded(440, 420, 9.5, 0, -228, height - 5.25, 2.5));
  mesh('chassis_bottom', 'chassis_body', m.face, rounded(440, 420, 10, 0, -228, 5, 2.5));
  mesh('rear_brace', 'chassis_body', m.face, rounded(420, 10, 291, 0, -433, mid, 1.5));
  // Flush top intake banks with folded dividers and fasteners.
  for (const x of [-140, -70, 0, 70, 140]) {
    for (let i = 0; i < 24; i++) {
      detail(m.black, new THREE.PlaneGeometry(54, 2.6).translate(x, -411 + i * 5.8, height));
    }
  }
  for (const side of [-1, 1]) {
    const label = side === -1 ? 'left' : 'right';
    mesh('chassis_' + label, 'chassis_body', m.case, rounded(12, 420, height - 20, side * 214, -228, mid, 2));
    mesh('rack_ear_' + label, 'mounting_ear', m.port, rounded(31.3, 12, height, side * 230.65, -12, mid, 2));
    mesh('service_' + label + '_rail', 'slot_guide', m.face, rounded(14, 18, 211, side * 185, -9, slotMid, 1.5));
    detail(m.black, rounded(22, 10, height - 20, side * 202, -15, mid, 2));
    detail(m.latch, box(2, 1, 168, side * 202, -9.7, mid));
    for (const z of [37, height - 37]) {
      detail(m.port, rounded(15, 10, 29, side * 202, -6, z, 2));
      fastener(p, side * 202, -0.85, z, 3.5);
    }
    for (let i = 0; i < 18; i++) {
      const z = 14 + (height - 28) * i / 17;
      const name = `mount_hole_${side}_${mm(z - mid).toFixed(3)}`;
      mesh(name, 'detail', m.black, () => cyl(3.6, 3.25, 1.5, 12), [side * 233.3, -5.9, z], {}, 'mount-hole');
    }
    for (const z of [52, mid, height - 52]) {
      for (let i = 0; i < 22; i++) {
        detail(m.face, new THREE.PlaneGeometry(48, 3.1).rotateY(side * Math.PI / 2)
          .translate(side * 220.55, -396 + i * 6, z));
      }
    }
    for (const z of [24, height - 24]) {
      detail(m.port, rounded(2, 178, 5, side * 219.5, -132, z, 0.85));
    }
    for (const y of [-47, -230, -415]) {
      detail(m.face, new THREE.CircleGeometry(3, 10).translate(204 * side, y, height));
    }
  }
  mesh('service_top_rail', 'slot_guide', m.face, rounded(382, 17, 14, 0, -9.5, 303, 1.3));
  mesh('service_bottom_rail', 'slot_guide', m.face, rounded(382, 18, 8, 0, -9, 82, 1.3));
  detail(m.black, box(358, 1.2, 202, 0, -412.6, slotMid));
  detail(m.case, box(412, 10, 67, 0, -27, 44));
  for (const x of [-152, 152]) {
    for (let i = 0; i < 12; i++) detail(m.black, mark(54, 2.3, x, -21.5, 23 + 4 * i));
  }
  for (let i = 0; i < slotTypes.length; i++) {
    const x = (i - 3.5) * 44.5;
    const number = pad(i + 1);
    const id = 'SLOT' + number;
    anchor(id + '_ANCHOR', x, -413, slotMid,
      { anchor_type: 'slot_insert', slot_id: id, source_name: `SLOT_${number}_ANCHOR` });
    for (const side of [-1, 1]) {
      const name = `slot_${number}_guide_${side === -1 ? 'left' : 'right'}`;
      mesh(name, 'slot_guide', m.face, box(3.5, 326, 205, x + side * 18.5, -181, slotMid));
      detail(m.port, box(2.9, 9, 199, x + side * 18.5, -14, slotMid));
      if (!installed) {
        for (const z of [slotMid - 83, slotMid + 83]) detail(m.steel, box(6, 317, 2, x + side * 15, -183, z));
      }
    }
    // Seven-segment equipment labels are oriented toward the +Y observer.
    const segments = [[0, 4], [-2, 2], [-2, -2], [0, -4], [2, -2], [2, 2], [0, 0]];
    for (const seg of ['12', '01643', '01236', '5612', '05623', '056234', '012', '0123456'][i]) {
      const [dx, dz] = segments[Number(seg)];
      detail(m.label, mark(dx ? 0.85 : 4.3, dx ? 4.3 : 0.85, x + dx, -0.5, 303 + dz));
    }
    if (installed) {
      const type = slotTypes[i];
      linecard(asset.part(x, type === 'blank' ? -10 : 0, slotMid - 96.5), type, id);
    } else {
      for (const z of [slotMid - 48, slotMid + 48]) {
        detail(m.copper, box(12, 4, 56, x, -410, z));
        detail(m.black, box(6, 4, 49, x, -409, z));
      }
    }
  }
  for (let i = 1; i <= 2; i++) {
    const x = i === 1 ? -60 : 60;
    mesh(`SUP_${i}_BAY`, 'supervisor_bay', m.black, rounded(106, 10, 56, x, -17, 49, 1.5));
    if (installed) supervisor(asset.part(x, -2, 23), 'SUP' + i);
  }
  for (let i = 1; i <= 3; i++) {
    const x = (i - 2) * 115;
    mesh(`PSU_${i}_BAY`, 'power_bay', m.black, rounded(100, 12, 60, x, -444, 45, 1.5));
    if (installed) power(asset.part(x, -164, 17), 'PSU' + i);
  }
  mesh('FAN_TRAY_BAY', 'fan_bay', m.black, rounded(380, 10, 70, 0, -443, height - 55, 2));
  if (installed) fanTray(asset.part(0, -344, height - 87), true);
  for (let i = 0; i < 46; i++) {
    for (const z of [118, 178]) detail(m.black, mark(3.4, 40, (i - 22.5) * 8, -438.6, z, true));
  }
}

const models = [
  ['core_switch_chassis_8slot', 'switch_chassis_8slot', 'Core Switch Chassis 8-Slot', asset => chassis(asset, false)],
  ['core_switch_assembled_demo', 'switch_assembled_demo', 'Core Switch Assembled', asset => chassis(asset, true)],
  ['module_linecard_48ge', 'linecard_48ge', '48GE Line Card', asset => linecard(asset.part(), '48ge')],
  ['module_linecard_24sfp', 'linecard_24sfp', '24SFP Line Card', asset => linecard(asset.part(), '24sfp')],
  ['module_blank_panel', 'blank_panel', 'Blank Panel', asset => linecard(asset.part(), 'blank')],
  ['module_supervisor', 'supervisor', 'Supervisor Module', asset => supervisor(asset.part())],
  ['module_psu_ac', 'psu_ac', 'AC PSU', asset => power(asset.part())],
  ['module_fan_tray', 'fan_tray', 'Fan Tray', asset => fanTray(asset.part())],
];
export const modularAssets = models.map(([filename, key, title, draw]) => [
  `modular_demo/${filename}.glb`,
  () => {
    const asset = new ModularAsset(key, title);
    draw(asset);
    return asset.build();
  },
]);
