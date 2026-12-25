import * as THREE from 'three';
import { BatchBuilder, box, cyl, rounded, U_M } from './geometry.mjs';

// Shop drawings in mm, front at +Z. Every finish is a single draw call.
const shadow = ['MAT_RECESS', '#10171f', 0.15, 0.68];
const carbon = ['MAT_CARBON', '#27313d', 0.38, 0.4];
const graphite = ['MAT_GRAPHITE', '#404f60', 0.42, 0.38];
const alloy = ['MAT_ALLOY', '#8899a8', 0.55, 0.33];
const steel = ['MAT_BRUSHED_STEEL', '#c4d0da', 0.68, 0.28];
const chalk = ['MAT_POWDER_COAT', '#e5ecee', 0.16, 0.41];
const blue = ['MAT_COLD_BLUE', '#129bd7', 0.25, 0.3];
const teal = ['MAT_TEAL', '#05afa3', 0.18, 0.34];
const orange = ['MAT_ORANGE', '#ff792f', 0.2, 0.38];
const yellow = ['MAT_AMBER', '#ffbf35', 0.15, 0.39];
const red = ['MAT_VERMILION', '#d43537', 0.24, 0.31];
const screen = ['MAT_DISPLAY', '#082639', 0.14, 0.18, { emissive: [0.003, 0.022, 0.05] }];
const ice = ['MAT_DIFFUSER', '#6dddf4', 0.12, 0.27, { emissive: [0.05, 0.4, 0.61] }];
const sides = [-1, 1];
const halfPi = Math.PI / 2;

function workshop() {
  const builder = new BatchBuilder();
  const part = (finish, shape) => builder.add(builder.mat(...finish), shape.scale(0.001, 0.001, 0.001));
  const panel = (finish, w, h, d, x, y, z, bevel = 0) =>
    part(finish, bevel ? rounded(w, h, d, x, y, z, bevel) : box(w, h, d, x, y, z));
  const disc = (finish, radius, depth, x, y, z, segments = 16) =>
    part(finish, cyl(radius, radius, depth, segments, x, y, z, halfPi));
  const cable = (finish, radius, ...points) => {
    const curve = new THREE.CubicBezierCurve3(...points.map(p => new THREE.Vector3(...p)));
    part(finish, new THREE.TubeGeometry(curve, 10, radius, 5, false));
  };
  return { part, panel, disc, cable, finish: () => builder.toGlb() };
}

// Recessed rotor, pitched blades and a stamped guard. y is the top of the grille.
function extractor({ part, panel }, x, y, z, radius) {
  const ring = (r, thickness, level, material) => part(material,
    new THREE.RingGeometry(r - thickness, r, 24).rotateX(-halfPi).translate(x, level, z));
  part(shadow, cyl(radius, radius * 1.07, 10, 24, x, y - 12, z));
  for (let i = 0; i < 7; i++) {
    const blade = new THREE.PlaneGeometry(radius * 0.69, radius * 0.31)
      .rotateX(-halfPi + 0.075).rotateY(-0.45).translate(radius * 0.54, y - 4.2, 0);
    part(graphite, blade.rotateY(i * Math.PI * 2 / 7).translate(x, 0, z));
  }
  part(alloy, cyl(radius * 0.21, radius * 0.24, 6, 16, x, y - 4, z));
  for (const factor of [0.43, 0.71, 1]) ring(radius * factor, radius * 0.028, y - 0.8, alloy);
  panel(steel, radius * 2, 1.5, radius * 0.03, x, y - 0.75, z);
  panel(steel, radius * 0.03, 1.5, radius * 2, x, y - 1.1, z);
  ring(radius * 1.07, radius * 0.075, y - 5.6, carbon);
}

function buildRack42U() {
  const rack = workshop();
  const { part, panel } = rack;
  const pitch = U_M * 1000;
  const h = 42 * pitch;
  // Keep both faces clear. The viewer mounts its own animated doors and U rulers.
  panel(carbon, 600, 51, 1000, 0, -25.5, 0, 5);
  panel(shadow, 580, 15, 980, 0, -58.5, 0, 3);
  panel(carbon, 600, 41, 996, 0, h + 20.5, 0, 6);
  panel(shadow, 518, 22, 5, 0, h + 20, 496.5, 2);
  panel(ice, 436, 4, 2, 0, h + 20, 499);
  for (const side of sides) {
    panel(shadow, 10, h, 936, side * 282, h / 2, 0);
    for (const y of [h / 4, 3 * h / 4]) {
      panel(graphite, 10, h / 2 - 9, 924, side * 292, y, 0, 4);
      panel(carbon, 3, h / 2 - 61, 873, side * 296.5, y, 0, 1.4);
      for (const z of [-270, 270]) {
        panel(shadow, 5, 46, 104, side * 297, y + h / 4 - 95, z, 2);
        panel(alloy, 2, 11, 76, side * 299, y + h / 4 - 84, z);
      }
    }
    // Three EIA-310 cage nut holes per U, flush to each rail.
    for (const face of sides) {
      const x = 232.5 * side;
      panel(carbon, 32, h, 31, 284 * side, h / 2, face * 483.5, 4);
      panel(alloy, 22, h, 6, x, h / 2, 417 * face);
      panel(graphite, 5, h, 31, 246 * side, h / 2, 404.5 * face);
      for (let u = 0; u < 42; u++) {
        for (const offset of [6.35, pitch / 2, pitch - 6.35]) {
          part(shadow, new THREE.PlaneGeometry(9.5, 9.5)
            .rotateY(face < 0 ? Math.PI : 0).translate(x, pitch * u + offset, 420.45 * face));
        }
        if (u % 5 === 0) panel(blue, 18, 2, 1, x, pitch * u + 1, 420.5 * face);
      }
      for (const y of [150, h / 2, h - 150]) {
        panel(graphite, 32, 35, 70, side * 262, y, face * 405);
        panel(alloy, 11, 54, 12, side * 281, y, face * 494);
      }
      const cx = 247 * side, cz = face * 422;
      panel(alloy, 48, 16, 48, cx, -72, cz);
      part(shadow, cyl(25, 25, 25, 16, cx, -82, cz, 0, halfPi));
      part(steel, cyl(10, 10, 30, 10, cx, -82, cz, 0, halfPi));
      part(alloy, cyl(10, 10, 36, 10, cx, -84, cz * 0.84));
      part(shadow, cyl(20, 22, 10, 12, cx, -103, cz * 0.84));
      extractor(rack, side * 115, h + 56, face * 107, 86);
    }
    // Split brush strips at the edges of the roof.
    panel(graphite, 434, 9, 98, 0, h + 45, 343 * side, 4);
    for (const row of sides) panel(shadow, 406, 6, 33, 0, h + 50, 343 * side + row * 19);

    // Side-mounted zero-U power bars with independent A/B feed colors.
    const px = side * 254;
    const feed = side < 0 ? red : blue;
    panel(graphite, 43, h - 200, 46, px, h / 2, -323, 4);
    panel(feed, 6, h - 240, 3, px + side * 16, h / 2, -347);
    panel(shadow, 34, 86, 8, px, h / 2, -350);
    panel(screen, 28, 48, 2, px, h / 2, -355);
    for (const bank of sides) {
      for (let i = 0; i < 12; i++) {
        const y = h / 2 + bank * (96 + 61 * i);
        panel(shadow, 24, 30, 6, px - side * 3, y, -348);
        panel(alloy, 12, 3, 2, px - side * 3, y + 8, -352);
      }
    }
  }
  return rack.finish();
}

// A removable back, recessed foot, folded side panels and a roof gland plate.
function enclosure(w, h, d, paint, open = false) {
  const model = workshop();
  const { panel } = model;
  panel(shadow, w - 38, 70, d - 45, 0, 35, 0, 7);
  panel(carbon, w, 30, d, 0, 85, 0, 5);
  panel(paint, w, 32, d, 0, h - 32, 0, 7);
  panel(graphite, w - 68, h - 148, 22, 0, h / 2 + 26, -d / 2 + 11);
  if (!open) panel(shadow, w - 68, h - 148, d - 80, 0, h / 2 + 26, -18);
  for (const side of sides) {
    panel(paint, 32, h - 148, d, side * (w / 2 - 18), h / 2 + 26, 0, 6);
    for (const z of [-d / 2 + 50, d / 2 - 50]) {
      panel(shadow, 2, h - 162, 5, side * (w / 2 - 1), h / 2 + 26, z);
    }
    for (const y of [164, h - 112]) {
      for (let i = -2; i <= 2; i++) {
        panel(shadow, 2, 7, d * 0.52, side * (w / 2 - 1), y + i * 17, 0);
      }
    }
  }
  return model;
}

function glandPlate({ panel, part }, height, z) {
  panel(graphite, 415, 11, 146, 0, height - 10.5, z, 3);
  for (const x of [-146, -49, 49, 146]) {
    part(shadow, cyl(33, 36, 5, 16, x, height - 2.5, z));
  }
}

function louvers({ panel, part }, x, y, z, width, height, count, finish = graphite) {
  panel(shadow, width, height, 12, x, y, z, 4);
  const pitch = (height - 18) / count;
  for (let i = 0; i < count; i++) {
    part(finish, box(width - 18, 0.56 * pitch, 10).rotateX(-0.46)
      .translate(x, y + (i + 0.5 - count / 2) * pitch, z + 9));
  }
}

// Dark cover glass, engraved power symbol, a jog wheel and unlit soft keys.
function controls({ panel, disc, part }, x, y, z) {
  panel(shadow, 284, 157, 17, x, y, z, 7);
  panel(screen, 197, 124, 5, x - 25, y, z + 10, 2);
  disc(alloy, 18, 10, x + 104, y - 33, z + 11);
  disc(graphite, 13, 4, x + 104, y - 33, z + 17);
  part(steel, new THREE.RingGeometry(10, 13, 16, 2.15, 5.12).translate(x + 104, y + 33, z + 9));
  panel(steel, 3, 13, 1, x + 104, y + 42, z + 9);
  for (let i = 0; i < 3; i++) panel(alloy, 14, 4, 2, x - 100 + 25 * i, y - 69, z + 9);
}

function buildRoomCrac() {
  const m = enclosure(1200, 2100, 900, chalk);
  const { panel } = m;
  panel(graphite, 1160, 4, 844, 0, 2086, 0, 1.5);
  for (const side of sides) {
    const x = 282 * side;
    extractor(m, x, 2100, 0, 218);
    panel(chalk, 557, 1936, 30, x, 1075, 398, 9);
    louvers(m, x, 623, 418, 470, 894, 23);
    louvers(m, x, 1662, 418, 470, 552, 14);
    panel(blue, 555, 36, 13, x, 1998, 417, 4);
    panel(shadow, 28, 163, 22, side * 43, 1223, 419, 6);
    panel(steel, 14, 130, 18, side * 43, 1223, 429, 5);
    for (const y of [317, 1080, 1852]) {
      panel(alloy, 25, 92, 22, 557 * side, y, 421, 5);
    }
  }
  controls(m, 316, 1223, 421);
  return m.finish();
}

function buildRoomPdu() {
  const m = enclosure(800, 1900, 800, graphite);
  const { panel, disc } = m;
  glandPlate(m, 1900, -185);
  panel(carbon, 714, 1734, 25, 0, 976, 349, 9);
  panel(yellow, 714, 20, 10, 0, 1798, 365, 3);
  controls(m, -105, 1578, 370);
  disc(yellow, 63, 11, 183, 1578, 366);
  disc(shadow, 41, 20, 183, 1578, 380);
  panel(red, 23, 87, 18, 183, 1578, 391, 5);
  for (const x of [-163, 127]) {
    panel(shadow, 254, 958, 13, x, 860, 368, 6);
    for (let i = 0; i < 6; i++) {
      const y = 477 + i * 153;
      panel(alloy, 202, 121, 7, x, y, 377);
      for (let p = -2; p <= 2; p++) {
        const pole = x + p * 39;
        panel(chalk, 36, 115, 9, pole, y, 384);
        panel(graphite, 27, 44, 7, pole, y - 10, 391);
        panel(shadow, 19, 11, 8, pole, y - 6, 396);
      }
      panel(blue, 178, 6, 5, x, y + 34, 389);
    }
  }
  panel(shadow, 43, 215, 13, 306, 944, 366, 6);
  panel(steel, 22, 179, 19, 306, 944, 380, 8);
  louvers(m, 0, 240, 370, 572, 135, 5);
  return m.finish();
}

function buildRoomUps() {
  const m = enclosure(800, 1800, 1000, carbon);
  const { panel, disc } = m;
  glandPlate(m, 1800, -295);
  panel(graphite, 722, 1628, 28, 0, 926, 448, 9);
  panel(carbon, 695, 345, 15, 0, 1559, 469, 7);
  panel(orange, 693, 17, 12, 0, 1368, 467, 5);
  controls(m, -117, 1559, 481);
  for (const x of [110, 170, 230]) {
    disc(alloy, 16, 10, x, 1559, 479);
    disc(shadow, 11, 6, x, 1559, 486);
  }
  for (const y of [347, 748, 1149]) {
    louvers(m, 0, y, 471, 662, 380, 14, graphite);
    for (const side of sides) panel(carbon, 13, 380, 12, 165 * side, y, 487);
  }
  return m.finish();
}

function buildRoomBattery() {
  const m = enclosure(800, 1800, 800, graphite, true);
  const { panel, cable, disc } = m;
  glandPlate(m, 1800, -213);
  panel(carbon, 721, 236, 716, 0, 1626, -15, 8);
  panel(orange, 700, 23, 14, 0, 1725, 347, 4);
  louvers(m, -89, 1612, 350, 467, 140, 7);
  disc(yellow, 64, 29, 240, 1612, 356);
  disc(red, 46, 19, 240, 1612, 380);
  panel(shadow, 23, 72, 12, 240, 1612, 394, 4);
  for (let row = 0; row < 4; row++) {
    const y = 264 + row * 346;
    panel(alloy, 732, 18, 738, 0, y - 141, 0);
    for (const x of [-228, 0, 228]) {
      panel(carbon, 212, 234, 671, x, y - 15, -30, 10);
      panel(graphite, 216, 43, 676, x, y + 101, -30, 6);
      panel(alloy, 121, 42, 6, x, y + 20, 308);
      panel(shadow, 132, 30, 10, x, y - 56, 309);
      panel(steel, 97, 10, 16, x, y - 54, 318);
      for (const side of sides) {
        panel(side < 0 ? shadow : red, 52, 38, 68, x + side * 66, y + 136, 261, 6);
      }
      if (x < 228) {
        cable(orange, 8, [x + 66, y + 138, 291], [x + 66, y + 150, 395],
          [x + 162, y + 150, 395], [x + 162, y + 138, 291]);
      }
    }
  }
  return m.finish();
}

function buildRoomOdf() {
  const m = enclosure(600, 2000, 800, chalk, true);
  const { panel, cable } = m;
  const violet = ['MAT_ODF_FIBER', '#545bcb', 0.18, 0.35];
  glandPlate(m, 2000, -171);
  panel(carbon, 532, 1824, 573, 0, 1024, -85, 10);
  panel(violet, 528, 31, 152, 0, 1912, 273, 7);
  for (const side of sides) {
    panel(alloy, 38, 1740, 114, side * 236, 995, 253, 5);
    panel(yellow, 8, 1710, 8, side * 236, 995, 320);
  }
  for (let index = 0; index < 10; index++) {
    const y = 265 + 166 * index;
    panel(chalk, 425, 116, 113, 0, y, 258, 5);
    panel(carbon, 390, 49, 9, 0, y + 21, 319);
    panel(alloy, 120, 10, 8, 0, y - 26, 318);
    for (const side of sides) {
      for (let i = 0; i < 6; i++) {
        const x = side * (19 + 30 * i);
        panel(i % 3 === 2 ? teal : blue, 23, 32, 27, x, y + 21, 332);
        panel(shadow, 12, 21, 5, x, y + 21, 346);
      }
      panel(violet, 52, 23, 52, 237 * side, y, 327, 4);
      cable(yellow, 4, [side * 79, y + 21, 347], [side * 79, y - 91, 406],
        [side * 237, y - 119, 384], [side * 237, y, 342]);
    }
  }
  return m.finish();
}

function buildRoomColumn() {
  const { panel, part, finish } = workshop();
  const concrete = ['MAT_CONCRETE', '#bbc7cf', 0.04, 0.79];
  panel(concrete, 446, 2730, 446, 0, 1525, 0, 19);
  panel(graphite, 500, 129, 500, 0, 2935.5, 0, 10);
  panel(alloy, 465, 32, 465, 0, 2855, 0, 4);
  panel(graphite, 500, 123, 500, 0, 61.5, 0, 8);
  panel(shadow, 483, 371, 483, 0, 308, 0, 18);
  panel(alloy, 491, 18, 491, 0, 502, 0, 6);
  for (let side = 0; side < 4; side++) {
    for (let i = -2; i <= 2; i++) {
      part(yellow, box(40, 114, 3).rotateZ(-0.47).translate(84 * i, 317, 242)
        .rotateY(halfPi * side));
    }
    for (const x of [-175, 175]) {
      part(steel, cyl(9, 9, 4, 6, x, 440, 243, halfPi).rotateY(halfPi * side));
    }
  }
  return finish();
}

function buildRoomDoor() {
  const { panel, part, disc, finish } = workshop();
  const glass = ['MAT_DOOR_GLASS', '#6ab6c9', 0.12, 0.11,
    { alpha: 0.4, alphaBlend: true, doubleSided: true }];
  panel(carbon, 1000, 68, 200, 0, 2166, 0, 5);
  for (const side of sides) panel(carbon, 68, 2132, 170, side * 466, 1066, 0, 5);
  panel(steel, 864, 12, 170, 0, 6, 0, 3);

  // Cut through both faces so the smoked vision lite looks into the adjoining room.
  const leaf = new THREE.Shape();
  leaf.moveTo(-430, 14).lineTo(-430, 2128).lineTo(430, 2128).lineTo(430, 14).closePath();
  const opening = new THREE.Path();
  opening.moveTo(47, 1160).lineTo(273, 1160).lineTo(273, 1820).lineTo(47, 1820).closePath();
  leaf.holes.push(opening);
  part(graphite, new THREE.ExtrudeGeometry(leaf, { depth: 54, bevelThickness: 2,
    bevelSize: 1, bevelSegments: 1 }).translate(0, 0, -27));
  part(glass, new THREE.PlaneGeometry(188, 623).translate(160, 1490, 0));
  for (const x of [56, 264]) panel(shadow, 22, 663, 72, x, 1490, 0, 4);
  for (const y of [1169, 1811]) panel(shadow, 187, 22, 72, 160, y, 0, 4);
  for (const y of [225, 1025, 1990]) part(alloy, cyl(13, 13, 100, 10, -429, y, 42));
  for (const side of sides) {
    panel(alloy, 834, 211, 6, 0, 144, 31 * side, 2);
    for (const x of [-316, 316]) panel(carbon, 68, 97, 46, x, 978, 52 * side, 8);
    panel(steel, 663, 43, 29, 0, 978, 83 * side, 12);
    panel(shadow, 62, 131, 13, 466, 1222, 91.5 * side, 6);
    for (const x of [455, 477]) {
      for (const y of [1190, 1211, 1232]) disc(alloy, 5, 3, x, y, 98.5 * side, 8);
    }
    panel(teal, 41, 7, 3, 466, 1264, 98.5 * side);
  }
  return finish();
}

function buildRoomWall() {
  const { panel, finish } = workshop();
  panel(graphite, 2000, 125, 200, 0, 62.5, 0, 5);
  panel(alloy, 2000, 66, 200, 0, 2967, 0, 5);
  panel(alloy, 2000, 2809, 158, 0, 1529.5, 0);
  for (const face of sides) {
    for (const x of [-500, 500]) {
      panel(chalk, 992, 812, 22, x, 540, 83 * face, 4);
      panel(chalk, 992, 1922, 22, x, 1966, 83 * face, 4);
    }
    panel(graphite, 2000, 57, 20, 0, 975, face * 88, 5);
    panel(steel, 2000, 9, 8, 0, 982, face * 96, 3);
  }
  return finish();
}

function buildRoomFire() {
  const claret = ['MAT_FIRE_CAB', '#a82335', 0.31, 0.4];
  const brass = ['MAT_FIRE_VALVE', '#e4ae57', 0.63, 0.3];
  const m = enclosure(800, 1900, 600, claret, true);
  const { panel, part, disc } = m;
  panel(carbon, 612, 16, 382, 0, 1892, 0, 7);
  panel(claret, 732, 133, 553, 0, 1785, -8, 7);
  // Stenciled paired cylinder pictogram.
  for (const side of sides) {
    panel(chalk, 26, 57, 4, side * 21, 1779, 270, 1);
    panel(chalk, 11, 12, 4, side * 21, 1813, 270);
  }
  panel(chalk, 206, 9, 4, -194, 1785, 270);
  panel(chalk, 206, 9, 4, 194, 1785, 270);
  part(steel, cyl(23, 23, 601, 16, 0, 1637, 10, 0, halfPi));
  for (const x of [-175, 175]) {
    const profile = [[101, 100], [120, 113], [136, 159], [136, 1282], [129, 1324],
      [108, 1356], [84, 1375], [50, 1388], [38, 1398], [38, 1422]];
    part(red, new THREE.LatheGeometry(profile.map(p => new THREE.Vector2(...p)), 28).translate(x, 0, 10));
    part(carbon, cyl(138, 138, 82, 24, x, 144, 10));
    for (const y of [465, 1125]) {
      part(steel, cyl(139, 139, 32, 28, x, y, 10));
      panel(alloy, 49, 40, 9, x, y, 150);
    }
    part(brass, cyl(41, 41, 85, 10, x, 1455, 10));
    part(alloy, cyl(19, 19, 165, 12, x, 1568, 10));
    part(brass, cyl(36, 36, 53, 8, x, 1637, 10));
    disc(brass, 17, 114, x, 1455, 77);
    disc(shadow, 51, 24, x, 1455, 134, 24);
    disc(chalk, 43, 3, x, 1455, 147, 24);
    for (let tick = -4; tick <= 4; tick++) {
      part(graphite, box(3, 7, 2, 0, 34, 0).rotateZ(0.46 * tick).translate(x, 1455, 149));
    }
    disc(carbon, 6, 4, x, 1455, 149, 10);
  }
  return m.finish();
}

function buildRoomConsole() {
  const { part, panel, cable, finish } = workshop();
  panel(graphite, 1400, 43, 800, 0, 750, 0, 15);
  panel(alloy, 1388, 9, 788, 0, 776, 0, 4);
  panel(carbon, 1130, 139, 81, 0, 621, -251, 8);
  for (const side of sides) {
    const x = 604 * side;
    panel(carbon, 111, 36, 707, x, 18, 0, 15);
    panel(alloy, 76, 688, 125, x, 383, -50, 10);
    panel(carbon, 87, 366, 139, x, 220, -50, 9);
    panel(carbon, 80, 36, 657, x, 712, 0, 7);
    const mx = 306 * side;
    panel(carbon, 242, 13, 165, mx, 787, -177, 6);
    panel(graphite, 51, 249, 42, mx, 916, -225, 6);
    panel(carbon, 132, 98, 68, mx, 1023, -178, 8);
    cable(shadow, 6, [mx + 44, 1011, -179], [mx + 84, 908, -349],
      [mx, 824, -218], [mx, 778, -291]);
    // Slight inward angle on the two displays. Static circuit traces on cover glass.
    const monitor = (material, geo) => part(material, geo.rotateY(-0.15 * side).translate(mx, 1028, -136));
    monitor(carbon, rounded(603, 344, 26, 0, 0, 0, 11));
    monitor(screen, box(581, 317, 4, 0, 3, 14));
    for (let i = 0; i < 3; i++) {
      const offset = (i - 1) * 57;
      const x0 = 76 * (i - 1) * side;
      monitor(blue, box(442, 3, 2, 0, offset, 16));
      monitor(ice, box(15, 15, 3, x0, offset, 17));
      monitor(blue, box(3, 57, 2, x0, offset - 28.5, 16.2));
    }
  }
  panel(carbon, 813, 5, 280, 0, 783, 162, 2);
  panel(shadow, 471, 14, 163, -67, 792, 142, 5);
  for (let i = 0; i < 5; i++) {
    for (let j = -7; j <= 7; j++) {
      panel(graphite, 24, 8, 20, -67 + 29 * j, 802, 91 + 26 * i);
    }
  }
  panel(shadow, 77, 41, 121, 278, 806, 136, 19);
  panel(alloy, 7, 6, 27, 278, 826, 114, 2);
  return finish();
}

function buildRoomHotspot() {
  const { part, finish } = workshop();
  const rose = ['MAT_HOT_RING', '#de4073', 0.14, 0.29, { emissive: [0.28, 0.015, 0.074] }];
  part(carbon, cyl(250, 250, 36, 32, 0, 18, 0));
  part(chalk, cyl(192, 246, 90, 32, 0, 81, 0));
  part(shadow, cyl(151, 151, 122, 32, 0, 187, 0));
  for (let i = 0; i < 4; i++) {
    part(alloy, cyl(175 - i * 5, 184 - i * 5, 11, 32, 0, 136 + i * 28, 0));
  }
  for (let i = 0; i < 8; i++) {
    part(chalk, box(16, 122, 33, 0, 185, 162).rotateY(i * Math.PI / 4));
  }
  part(chalk, cyl(163, 186, 41, 32, 0, 254, 0));
  part(rose, cyl(151, 158, 19, 32, 0, 284, 0));
  part(chalk, cyl(131, 160, 47, 32, 0, 317, 0));
  part(carbon, cyl(101, 124, 21, 32, 0, 351, 0));
  part(rose, cyl(94, 95, 9, 32, 0, 366, 0));
  part(chalk, cyl(65, 96, 30, 32, 0, 385, 0));
  return finish();
}

function buildRoomAsset() {
  const m = enclosure(600, 800, 600, graphite);
  const { panel, disc } = m;
  panel(carbon, 527, 638, 34, 0, 426, 253, 11);
  panel(teal, 504, 26, 8, 0, 704, 273, 2);
  louvers(m, 0, 300, 277, 445, 285, 11);
  panel(shadow, 284, 107, 14, -59, 562, 276, 6);
  panel(steel, 231, 29, 21, -59, 562, 289, 8);
  disc(alloy, 26, 13, 169, 562, 276);
  panel(shadow, 6, 24, 4, 169, 562, 283);
  for (const side of sides) {
    panel(carbon, 486, 11, 97, 0, 789.5, 176 * side, 5);
    panel(alloy, 292, 9, 42, 0, 795.5, 176 * side, 4);
  }
  return m.finish();
}

export const facilityAssets = [
  ['rack_42u_600x1000.glb', buildRack42U],
  ['room_crac.glb', buildRoomCrac],
  ['room_pdu.glb', buildRoomPdu],
  ['room_ups.glb', buildRoomUps],
  ['room_battery.glb', buildRoomBattery],
  ['room_odf.glb', buildRoomOdf],
  ['room_column.glb', buildRoomColumn],
  ['room_door.glb', buildRoomDoor],
  ['room_wall.glb', buildRoomWall],
  ['room_fire.glb', buildRoomFire],
  ['room_console.glb', buildRoomConsole],
  ['room_hotspot.glb', buildRoomHotspot],
  ['room_asset.glb', buildRoomAsset],
];
