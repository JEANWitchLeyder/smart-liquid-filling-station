// Adapted from the supplied station.js. Build one template per canvas.
// Clones share its geometry and materials. Only their transforms change.
import * as T from 'three';
import {RoundedBoxGeometry} from 'three/addons/geometries/RoundedBoxGeometry.js';

export function buildStation() {
  const group = new T.Group(),
    bottle = new T.Group();
  group.add(bottle);
  let parent = group;
  function mat(color, metalness = 0.75, roughness = 0.25, opacity = 1) {
    return new T.MeshStandardMaterial({
      color,
      metalness,
      roughness,
      transparent: opacity < 1,
      opacity,
      depthWrite: opacity === 1,
    });
  }
  const silver = mat(0xc6c9ce),
    steel = mat(0x70747d),
    black = mat(0x1c1d21, 0.35),
    red = mat(0xf22c21, 0.35),
    glass = mat(0xd0efff, 0.15, 0.12, 0.22),
    blue = mat(0x229acc, 0.12, 0.15, 0.88),
    white = mat(0xf5f5f7, 0.35);
  function add(g, m, x, y, z) {
    let o = new T.Mesh(g, m);
    o.position.set(x, y, z);
    parent.add(o);
    o.castShadow = !m.transparent;
    o.receiveShadow = true;
    return o;
  }
  function box(x, y, z, w, h, d, m, b = 0.04) {
    return add(new RoundedBoxGeometry(w, h, d, 2, b), m, x, y, z);
  }
  function cyl(x, y, z, rad, h, m) {
    return add(new T.CylinderGeometry(rad, rad, h, 48), m, x, y, z);
  }
  function pipe(points, rad, m) {
    add(new T.TubeGeometry(new T.CatmullRomCurve3(points.map((a) => new T.Vector3(...a))), 48, rad, 12), m, 0, 0, 0);
  }
  box(0, -2.65, 0, 4.25, 0.6, 2.7, black, 0.16);
  box(0, -2.32, 0, 4.22, 0.11, 2.66, silver);
  box(0, -2.57, 1.36, 2.1, 0.35, 0.04, steel);
  box(0, -2.57, 1.39, 1.9, 0.26, 0.04, black);
  for (let i = 0; i < 12; i++) {
    box(-0.8 + i * 0.14, -2.57, 1.42, 0.07, 0.11, 0.02, steel);
    box(-0.8 + i * 0.14, -2.57, 1.44, 0.07, 0.11, 0.02, red).name = 'led' + i;
  }
  for (let s of [-1, 1]) {
    for (let t of [-1, 1]) {
      cyl(s * 1.62, -3, t * 0.87, 0.23, 0.18, steel);
      cyl(s * 1.86, -2.25, t * 1.12, 0.07, 0.04, steel);
    }
    cyl(s * 1.69, 0.4, -0.72, 0.105, 5.45, silver);
    cyl(s * 1.69, -2.07, -0.72, 0.22, 0.35, steel);
    cyl(s * 1.69, 2.99, -0.72, 0.2, 0.18, black);
    box(s * 1.67, 2.65, -0.73, 0.56, 0.54, 0.7, steel);
    box(s * 1.66, 2.65, -0.35, 0.19, 0.19, 0.07, black);
  }
  box(0, 2.65, -0.75, 3.46, 0.38, 0.48, silver);
  box(0, 2.63, -0.12, 1.55, 0.74, 1.18, black, 0.12);
  box(0, 2.61, 0.49, 1.36, 0.51, 0.05, steel);
  box(0, 2.61, 0.53, 0.83, 0.28, 0.05, black);
  for (let i = -1; i < 2; i++) box(i * 0.18, 2.61, 0.57, 0.08, 0.16, 0.04, red).name = 'pump' + i;
  pipe(
    [
      [-1.65, 0.3, -0.65],
      [-1.95, 1.6, -0.6],
      [-1.42, 2.06, -0.5],
      [-0.54, 1.94, 0.12],
      [0, 2, 0.25],
    ],
    0.08,
    black,
  );
  for (const [y, rad, h, m] of [
    [2.06, 0.37, 0.42, silver],
    [1.85, 0.31, 0.14, red],
    [1.61, 0.23, 0.34, steel],
    [1.34, 0.11, 0.25, silver],
    [-2.13, 1.24, 0.22, steel],
    [-1.99, 1.18, 0.07, red],
    [-1.91, 1.25, 0.12, silver],
  ])
    cyl(0, y, 0.24, rad, h, m);
  parent = bottle;
  const profile = [
    [0, -1.83],
    [0.68, -1.83],
    [0.79, -1.74],
    [0.8, -1.6],
    [0.8, 0.08],
    [0.77, 0.22],
    [0.65, 0.34],
    [0.39, 0.49],
    [0.32, 0.59],
    [0.32, 0.89],
    [0.37, 0.91],
    [0.37, 0.98],
    [0.29, 0.98],
    [0.29, 0.61],
  ];
  add(
    new T.LatheGeometry(
      profile.map((a) => new T.Vector2(...a)),
      64,
    ),
    glass,
    0,
    0,
    0.24,
  );
  for (let y of [-1.69, -1.57, 0.07, 0.72, 0.82, 0.94]) {
    let o = add(new T.TorusGeometry(y > 0.5 ? 0.34 : 0.79, 0.026, 10, 60), glass, 0, y, 0.24);
    o.rotation.x = Math.PI / 2;
  }
  const water = cyl(0, -1.7, 0.24, 0.762, 1, blue);
  water.name = 'water';
  water.renderOrder = 1;
  for (let i = 0; i < 9; i++) box(0.02, -1.51 + i * 0.19, 1.05, i % 2 ? 0.11 : 0.23, 0.018, 0.018, white);
  parent = group;
  const jet = cyl(0, 0, 0.24, 0.048, 1, blue);
  jet.name = 'jet';
  jet.renderOrder = 1;
  box(1.68, -0.24, -0.58, 0.72, 1.75, 0.98, white, 0.12);
  parent = group;
  box(1.68, -0.24, -0.06, 0.56, 1.48, 0.09, black);
  for (let i = 0; i < 3; i++)
    cyl(1.68, 0.17 - i * 0.4, 0.03, 0.12, 0.16, i === 0 ? red : steel).rotation.x = Math.PI / 2;
  box(-1.68, -0.53, -0.67, 0.6, 1.47, 0.7, black);
  for (let i = 0; i < 8; i++) box(-1.68, -0.9 + i * 0.12, -0.28, 0.46, 0.045, 0.08, steel);

  // Rear supply tank with feed and return fittings, and short roller transfer bed.
  cyl(-1.25, 0.7, -1.04, 0.52, 1.98, glass);
  cyl(-1.25, 0.7, -1.04, 0.45, 1.82, steel);
  for (const y of [-0.28, 1.68]) cyl(-1.25, y, -1.04, 0.54, 0.12, silver);
  pipe(
    [
      [-1.25, 1.69, -1.04],
      [-1.27, 1.86, -1.05],
      [-1.9, 1.8, -0.87],
      [-1.68, 0.23, -0.71],
    ],
    0.055,
    silver,
  );
  for (const sign of [-1, 1]) {
    for (let j = 0; j < 4; j++) {
      const roller = cyl(sign * (1.37 + j * 0.19), -1.96, 0.24, 0.09, 1.4, steel);
      roller.rotation.x = Math.PI / 2;
    }
    for (const z of [-0.48, 0.96]) box(sign * 1.67, -2.06, z, 0.82, 0.25, 0.075, black);
  }
  bottle.name = 'bottle';
  return group;
}

export function disposeStation(group) {
  const resources = new Set();
  group.traverse((o) => {
    if (o.isMesh) {
      resources.add(o.geometry);
      resources.add(o.material);
    }
  });
  resources.forEach((item) => item.dispose());
}
