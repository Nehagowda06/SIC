// The home in 3D, drawn like the map view of a smart home app: see-through walls, solid white
// tops, wooden floors, and the air made visible.
//   colour of the air   how the temperature compares with the preferred range
//   drops in the air    one for each percent of humidity
//   hatched floor       not known
// One sensor cannot tell where in a room it is warmer, so a room's air always has a
// single colour. A gradient would be invented data.
import * as T from "./vendor/three.js";

const WALL = 2.1, THICK = 0.1, CAP = 0.07, FOV = 30;
const SIDES = {
  north: { out: [0, -1] }, south: { out: [0, 1] }, west: { out: [-1, 0] }, east: { out: [1, 0] },
};
const THEME = {
  day: { wall: 0xffffff, back: 0.62, front: 0.16, cap: 0xffffff, wood: 0xecdfca, soft: 0xdfe4ec, tile: 0xb9c6d6, thing: 0xfbf7ef, dark: 0xe3d8c6, glass: 0x9fd0f2, drop: 0x2a6fb5,
         sky: 0xffffff, ground: 0xdfe3e8, sky_i: 2.3, sun: 0xfff6e8, sun_i: 1.5, shadow: 0.1, unknown: "#8d95a1", unknown_bg: "#e8eaee" },
  night: { wall: 0xaebccb, back: 0.34, front: 0.1, cap: 0xd5dde6, wood: 0x82786a, soft: 0x6c7480, tile: 0x5b6879, thing: 0x9a968e, dark: 0x6f695f, glass: 0x4f7fa8, drop: 0xd4ecff,
           sky: 0xc3d3e2, ground: 0x1c232c, sky_i: 1.5, sun: 0xcfe0f2, sun_i: 0.8, shadow: 0.35, unknown: "#9aa2ad", unknown_bg: "#454c56" },
};
const FLOOR = { living: "wood", kitchen: "wood", office: "wood", bedroom: "soft", bathroom: "tile", other: "wood" };
export const AIR = { cold: 0x2b7bd1, right: 0x3fa37c, warm: 0xe5791b, gas: 0xc4231d };

// How strongly to colour the air: faint when just past the limit, full at 5 degrees past it.
export function airOf(t, range) {
  if (t === null || t === undefined) return null;
  if (t > range.temp_max_c) return { colour: AIR.warm, strength: Math.min(1, 0.35 + (t - range.temp_max_c) / 5) };
  if (t < range.temp_min_c) return { colour: AIR.cold, strength: Math.min(1, 0.35 + (range.temp_min_c - t) / 5) };
  return { colour: AIR.right, strength: 0.3 };
}

export class HomeScene {
  constructor(box, { onPick, onMove }) {
    this.box = box;
    this.onPick = onPick;
    this.onMove = onMove;
    this.renderer = new T.WebGLRenderer({ antialias: true, alpha: true, powerPreference: "low-power" });   // throws without WebGL
    this.renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
    this.renderer.shadowMap.enabled = true;
    this.renderer.shadowMap.autoUpdate = false;
    box.prepend(this.renderer.domElement);
    this.scene = new T.Scene();
    this.camera = new T.PerspectiveCamera(FOV, 1, 0.1, 200);
    this.controls = new T.OrbitControls(this.camera, this.renderer.domElement);
    Object.assign(this.controls, { enablePan: false, minPolarAngle: 0.02, maxPolarAngle: 1.3, rotateSpeed: 0.6 });
    this.controls.addEventListener("change", () => this.draw());
    this.controls.addEventListener("start", () => { this.flight = null; });
    this.rooms = new Map();
    this.view = "home";
    this.flat = false;                // seen from straight above, like a floor plan
    this.calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
    this._pointer();
    this._size = new ResizeObserver(() => this._resize());
    this._size.observe(box);
    this._loop = this._loop.bind(this);
    this._last = 0;
    requestAnimationFrame(this._loop);
  }

  // ------------------------------------------------------------------ building

  build(rooms, night) {
    this.theme = THEME[night ? "night" : "day"];
    this.scene.traverse((o) => { o.geometry?.dispose(); o.material?.map?.dispose(); o.material?.dispose?.(); });
    this.scene.clear();
    this.rooms.clear();
    const plans = layout(rooms);
    this.extent = extentOf(plans.map((r) => r.plan));
    const t = this.theme, [cx, cz] = this.extent.centre;
    this.scene.add(new T.HemisphereLight(t.sky, t.ground, t.sky_i));
    const sun = new T.DirectionalLight(t.sun, t.sun_i), far = this.extent.radius;
    sun.position.set(cx - far * 0.7, far * 2.2, cz + far * 0.9);
    sun.target.position.set(cx, 0, cz);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    Object.assign(sun.shadow.camera, { left: -far * 1.3, right: far * 1.3, top: far * 1.3, bottom: -far * 1.3, near: 0.1, far: far * 6 });
    sun.shadow.bias = -0.002;
    const table = new T.Mesh(new T.CircleGeometry(far * 3, 48), new T.ShadowMaterial({ opacity: t.shadow }));
    table.rotation.x = -Math.PI / 2;
    table.position.set(cx, -0.13, cz);
    table.receiveShadow = true;
    this.scene.add(sun, sun.target, table);
    const openings = plans.flatMap((r) => (r.plan.openings ?? []).map((o) => ({ ...o, ...onWall(r.plan, o) })));
    for (const room of plans) this._room(room, plans, openings);
    this.renderer.shadowMap.needsUpdate = true;
    this._resize();
    this.show(this.view, true);
  }

  _room({ zone_id, plan }, all, openings) {
    if (plan.outline) { this._drawn(zone_id, plan); return; }
    const t = this.theme, g = new T.Group(), { x, y, width: w, depth: d } = plan;
    const solid = (c) => new T.MeshLambertMaterial({ color: c });
    const colour = t[FLOOR[plan.kind] ?? "wood"];
    const floor = new T.Mesh(new T.BoxGeometry(w, 0.12, d), new T.MeshLambertMaterial({ color: colour, map: planks(w, d) }));
    floor.position.set(x + w / 2, -0.06, y + d / 2);
    floor.receiveShadow = true;
    floor.userData.zone = zone_id;
    g.add(floor);

    const walls = [];
    for (const [side, { out }] of Object.entries(SIDES)) {
      const along = out[0] === 0, at = side === "north" ? y : side === "south" ? y + d : side === "west" ? x : x + w;
      const from = along ? x : y, length = along ? w : d;
      const inner = all.some((r) => r.zone_id !== zone_id && touches(plan, r.plan, side));
      const holes = openings.filter((o) => o.along === along && Math.abs(o.line - at) < 0.06)
        .map((o) => ({ ...o, a: Math.max(from, o.a), b: Math.min(from + length, o.b) })).filter((o) => o.b - o.a > 0.1)
        .sort((p, q) => p.a - q.a);
      const inset = at - (out[0] + out[1]) * THICK / 2;
      const clear = (c, opacity) => new T.MeshLambertMaterial({ color: c, transparent: true, opacity, depthWrite: false });
      const paint = clear(t.wall, t.back), glass = clear(t.glass, 0.5), cap = solid(t.cap);
      const piece = (a, b, y0, y1, material, thick = THICK) => {
        if (b - a < 0.01 || y1 - y0 < 0.01) return;
        const m = new T.Mesh(new T.BoxGeometry(along ? b - a : thick, y1 - y0, along ? thick : b - a), material);
        m.position.set(along ? (a + b) / 2 : inset, (y0 + y1) / 2, along ? inset : (a + b) / 2);
        m.renderOrder = material === cap ? 4 : 1;
        g.add(m);
      };
      let cursor = from;
      for (const o of holes) {
        piece(cursor, o.a, 0, WALL, paint);
        if (o.kind === "window") {
          piece(o.a, o.b, 0, 0.75, paint);
          piece(o.a, o.b, 0.75, 1.75, glass, 0.04);
          piece(o.a, o.b, 1.75, WALL, paint);
        } else {
          piece(o.a, o.b, 1.85, WALL, paint);
        }
        cursor = o.b;
      }
      piece(cursor, from + length, 0, WALL, paint);
      piece(from, from + length, WALL, WALL + CAP, cap);
      walls.push({ out, paint });
    }

    const things = furniture(plan, solid(t.thing), solid(t.dark));
    things.traverse((m) => { if (m.isMesh) { m.castShadow = true; m.receiveShadow = true; m.userData.zone = zone_id; } });
    g.add(things);

    // The air: a tinted glass box with drops in it.
    const size = [w - THICK * 2.2, WALL - 0.1, d - THICK * 2.2];
    const airGeometry = new T.BoxGeometry(...size);
    const air = new T.Mesh(airGeometry, new T.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false }));
    air.position.set(x + w / 2, size[1] / 2 + 0.01, y + d / 2);
    air.renderOrder = 2;
    air.userData.zone = zone_id;
    const drops = this._drops(size, zone_id);
    drops.position.copy(air.position);
    g.add(air, drops);

    const hatch = new T.Mesh(new T.PlaneGeometry(w - THICK * 2, d - THICK * 2), new T.MeshBasicMaterial({ map: hatching(t, w, d) }));
    hatch.rotation.x = -Math.PI / 2;
    hatch.position.set(x + w / 2, 0.012, y + d / 2);
    hatch.visible = false;
    g.add(hatch);

    this.scene.add(g);
    this.rooms.set(zone_id, { g, plan, floor, colour, air, drops, hatch, walls, centre: new T.Vector3(x + w / 2, 0, y + d / 2) });
  }

  // A room with the shape that a plan of the building gives it.
  _drawn(zone_id, plan) {
    const t = this.theme, g = new T.Group(), { x, y, width: w, depth: d } = plan, cx = x + w / 2, cz = y + d / 2;
    const solid = (c) => new T.MeshLambertMaterial({ color: c });
    const colour = t[FLOOR[plan.kind] ?? "wood"];
    // The shape is drawn upright around its middle, then laid down.
    const shape = new T.Shape(plan.outline[0].map(([a, b]) => new T.Vector2(a - cx, cz - b)));
    shape.holes = plan.outline.slice(1).map((ring) => new T.Path(ring.map(([a, b]) => new T.Vector2(a - cx, cz - b))));
    const flat = (geometry, material, height) => {
      const m = new T.Mesh(geometry, material);
      m.rotation.x = -Math.PI / 2;
      m.position.set(cx, height, cz);
      g.add(m);
      return m;
    };
    const board = planks(1, 1), hatched = hatching(t, 1, 1);          // these faces count their pattern in metres
    const floor = flat(new T.ExtrudeGeometry(shape, { depth: 0.12, bevelEnabled: false }), new T.MeshLambertMaterial({ color: colour, map: board }), -0.12);
    floor.receiveShadow = true;
    floor.userData.zone = zone_id;
    const walls = [], cap = solid(t.cap), glass = new T.MeshLambertMaterial({ color: t.glass, transparent: true, opacity: 0.5, depthWrite: false });
    for (const ring of plan.outline) {
      const round = ring.reduce((sum, [a, b], i) => { const [c, e] = ring[(i + 1) % ring.length]; return sum + a * e - c * b; }, 0) > 0 ? 1 : -1;
      ring.forEach(([ax, ay], i) => {
        const [bx, by] = ring[(i + 1) % ring.length], long = Math.hypot(bx - ax, by - ay);
        if (long < 0.02) return;
        const ux = (bx - ax) / long, uy = (by - ay) / long, out = [uy * round * (ring === plan.outline[0] ? 1 : -1), -ux * round * (ring === plan.outline[0] ? 1 : -1)];
        const paint = new T.MeshLambertMaterial({ color: t.wall, transparent: true, opacity: t.back, depthWrite: false });
        const piece = (a, b, y0, y1, material, thick = THICK) => {
          if (b - a < 0.01 || y1 - y0 < 0.01) return;
          const m = new T.Mesh(new T.BoxGeometry(b - a, y1 - y0, thick), material), middle = (a + b) / 2;
          m.position.set(ax + ux * middle - out[0] * THICK / 2, (y0 + y1) / 2, ay + uy * middle - out[1] * THICK / 2);
          m.rotation.y = -Math.atan2(uy, ux);
          m.renderOrder = material === cap ? 4 : 1;
          g.add(m);
        };
        let cursor = 0;
        for (const o of onEdge(plan.lines, ax, ay, ux, uy, long)) {
          if (o.a < cursor) continue;
          piece(cursor, o.a, 0, WALL, paint);
          if (o.kind === "window") {
            piece(o.a, o.b, 0, 0.75, paint);
            piece(o.a, o.b, 0.75, 1.75, glass, 0.04);
            piece(o.a, o.b, 1.75, WALL, paint);
          } else piece(o.a, o.b, 1.85, WALL, paint);
          cursor = o.b;
        }
        piece(cursor, long, 0, WALL, paint);
        piece(0, long, WALL, WALL + CAP, cap);
        walls.push({ out, paint, at: [(ax + bx) / 2, (ay + by) / 2] });
      });
    }
    // Furniture is only a hint of what the room is for, so it is left out where it could stand in a wall.
    if (Math.abs(T.ShapeUtils.area(shape.getPoints())) > 0.9 * w * d && plan.outline.length === 1) {
      const things = furniture(plan, solid(t.thing), solid(t.dark));
      things.traverse((m) => { if (m.isMesh) { m.castShadow = true; m.receiveShadow = true; m.userData.zone = zone_id; } });
      g.add(things);
    }
    const high = WALL - 0.1;
    const air = flat(new T.ExtrudeGeometry(shape, { depth: high, bevelEnabled: false }), new T.MeshBasicMaterial({ transparent: true, opacity: 0, depthWrite: false }), 0.01);
    air.renderOrder = 2;
    air.userData.zone = zone_id;
    const drops = this._drops([w, high, d], zone_id, (a, b) => inside(plan.outline, a + cx, b + cz));
    drops.position.set(cx, high / 2 + 0.01, cz);
    const hatch = flat(new T.ShapeGeometry(shape), new T.MeshBasicMaterial({ map: hatched }), 0.012);
    hatch.visible = false;
    g.add(drops);
    this.scene.add(g);
    this.rooms.set(zone_id, { g, plan, floor, colour, air, drops, hatch, walls, centre: new T.Vector3(...middleOf(plan)) });
  }

  _drops([w, h, d], seed, fits = () => true) {
    let n = [...seed].reduce((a, c) => (a * 31 + c.charCodeAt(0)) >>> 0, 7);
    const random = () => ((n = (n * 1664525 + 1013904223) >>> 0) / 2 ** 32);
    const at = new Float32Array(300);
    for (let i = 0; i < 100; i++) {
      let p;
      for (let n = 0; n < 60 && (!p || !fits(p[0], p[2])); n++) p = [(random() - 0.5) * w * 0.94, (random() - 0.5) * h * 0.92, (random() - 0.5) * d * 0.94];
      at.set(p, i * 3);
    }
    const geometry = new T.BufferGeometry();
    geometry.setAttribute("position", new T.BufferAttribute(at, 3));
    geometry.setDrawRange(0, 0);
    const points = new T.Points(geometry, new T.PointsMaterial({
      color: this.theme.drop, size: 0.085, map: dot(), transparent: true, alphaTest: 0.3, depthWrite: false }));
    points.userData.home = at.slice();
    points.renderOrder = 3;
    return points;
  }

  // ------------------------------------------------------------------ data

  // values: {zone_id: {temperature, humidity, gas}}, with null for anything not known.
  set(values, range) {
    for (const [id, r] of this.rooms) {
      const v = values[id] ?? {}, air = v.gas ? { colour: AIR.gas, strength: 1 } : airOf(v.temperature, range);
      r.hatch.visible = !air;
      r.air.material.opacity = air ? 0.1 + air.strength * 0.3 : 0;
      if (air) r.air.material.color.setHex(air.colour);
      r.floor.material.color.setHex(r.colour);
      if (air) r.floor.material.color.lerp(new T.Color(air.colour), 0.12 + air.strength * 0.4);
      r.drops.geometry.setDrawRange(0, v.humidity === null || v.humidity === undefined ? 0 : Math.round(Math.max(0, Math.min(100, v.humidity))));
    }
    this.draw();
  }

  // ------------------------------------------------------------------ camera

  show(view, now = false) {
    if (view !== "home" && !this.rooms.has(view)) view = "home";
    this.view = view;
    const room = this.rooms.get(view);
    for (const [id, r] of this.rooms) r.g.visible = !room || id === view;
    this.renderer.shadowMap.needsUpdate = true;
    const { centre, radius } = room ? extentOf([room.plan]) : this.extent;
    const target = new T.Vector3(centre[0], this.flat ? 0 : 0.6, centre[1]);
    const half = (FOV / 2) * Math.PI / 180, across = Math.atan(Math.tan(half) * this.camera.aspect);
    const polar = this.flat ? 0.03 : 0.86, azimuth = this.flat ? 0 : 0.42;
    const distance = this._fit(room ? [room.plan] : [...this.rooms.values()].map((r) => r.plan), target, polar, azimuth,
      radius / Math.sin(Math.min(half, across)));
    const position = new T.Vector3().setFromSphericalCoords(distance, polar, azimuth).add(target);
    this.controls.minDistance = distance * 0.55;
    this.controls.maxDistance = distance * 1.25;
    this.flight = now || this.calm ? null
      : { t0: performance.now(), p0: this.camera.position.clone(), q0: this.controls.target.clone(), p1: position, q1: target };
    if (!this.flight) {
      this.camera.position.copy(position);
      this.controls.target.copy(target);
      this.controls.update();
    }
    this.draw();
  }

  // The distance at which every corner of these rooms just fits, leaving space for the labels.
  _fit(plans, target, polar, azimuth, distance) {
    const probe = this.camera.clone();
    const corners = plans.flatMap((p) => [0, 1].flatMap((i) => [0, 1].flatMap((j) => [0, WALL].map((y) =>
      new T.Vector3(p.x + i * p.width, y, p.y + j * p.depth)))));
    for (let n = 0; n < 5; n++) {
      probe.position.setFromSphericalCoords(distance, polar, azimuth).add(target);
      probe.lookAt(target);
      probe.updateMatrixWorld();
      const worst = Math.max(...corners.map((c) => { const p = c.clone().project(probe); return Math.max(Math.abs(p.x) / 0.94, Math.abs(p.y) / 0.84); }));
      distance *= worst;
    }
    return distance;
  }

  draw() { this.dirty = true; }

  // While the screen is black nothing is drawn at all, so the graphics chip can rest.
  rest(on) {
    if (on === Boolean(this.resting)) return;
    this.resting = on;
    if (!on) { this.dirty = true; requestAnimationFrame(this._loop); }
  }

  _loop(now) {
    if (this.resting) return;
    requestAnimationFrame(this._loop);
    if (document.hidden || !this.box.clientWidth) return;
    if (this.flight) {
      const f = this.flight, k = Math.min(1, (now - f.t0) / 700), e = 1 - (1 - k) ** 3;
      this.camera.position.lerpVectors(f.p0, f.p1, e);
      this.controls.target.lerpVectors(f.q0, f.q1, e);
      if (k === 1) this.flight = null;
      this.controls.update();
      this.dirty = true;
    }
    if (!this.calm && now - this._last > 60) {       // about 16 frames a second is plenty for drifting drops
      this._last = now;
      for (const r of this.rooms.values()) if (r.g.visible) drift(r.drops, now / 1000);
      this.dirty = true;
    }
    if (!this.dirty) return;
    this.dirty = false;
    const c = this.camera.position;
    for (const r of this.rooms.values()) {
      for (const w of r.walls) {                     // the walls nearest the viewer are almost clear
        const [mx, mz] = w.at ?? [r.centre.x, r.centre.z], facing = w.out[0] * (c.x - mx) + w.out[1] * (c.z - mz) > 0;
        w.paint.opacity = facing ? this.theme.front : this.theme.back;
      }
    }
    this.renderer.render(this.scene, this.camera);
    this.onMove?.();
  }

  // Where to put a room's label, in pixels from the corner of the box.
  place(zone_id) {
    const r = this.rooms.get(zone_id);
    if (!r || !r.g.visible) return null;
    const p = r.centre.clone().setY(this.flat ? 0 : WALL).project(this.camera);
    return { x: (p.x + 1) / 2 * this.box.clientWidth, y: (1 - p.y) / 2 * this.box.clientHeight };
  }

  _resize() {
    const { clientWidth: w, clientHeight: h } = this.box;
    if (!w || !h) return;
    this.renderer.setSize(w, h);
    this.camera.aspect = w / h;
    this.camera.updateProjectionMatrix();
    if (this.extent) this.show(this.view, true);
  }

  _pointer() {
    const el = this.renderer.domElement, ray = new T.Raycaster();
    let down = null;
    el.addEventListener("pointerdown", (e) => { down = [e.clientX, e.clientY]; });
    el.addEventListener("pointerup", (e) => {
      if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 8) return;
      const r = el.getBoundingClientRect();
      ray.setFromCamera(new T.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, 1 - ((e.clientY - r.top) / r.height) * 2), this.camera);
      const hit = ray.intersectObjects(this.scene.children, true).find((h) => h.object.userData.zone && h.object.parent.visible);
      if (hit) this.onPick(hit.object.userData.zone);
    });
  }
}

// ---------------------------------------------------------------------- shapes

// Rooms without a plan in inventory.yaml, or that a plan of the building does not show, are set side by side.
function layout(rooms) {
  let next = Math.max(0, ...rooms.filter((r) => r.plan && !r.plan.beside).map((r) => r.plan.x + r.plan.width + 0.6));
  return rooms.map((r) => {
    if (r.plan && !r.plan.beside) return r;
    const plan = { width: 4, depth: 4, kind: "other", openings: [], ...r.plan, x: next, y: 0 };
    next += plan.width + 0.6;
    return { ...r, plan };
  });
}

// Doors and windows on one side of a room: [{a, b, kind}], in metres from its start.
function onEdge(lines, ax, ay, ux, uy, long) {
  return (lines ?? []).map(({ kind, line: [x0, y0, x1, y1] }) => {
    const mx = (x0 + x1) / 2 - ax, my = (y0 + y1) / 2 - ay, half = Math.abs((x1 - x0) * ux + (y1 - y0) * uy) / 2, at = mx * ux + my * uy;
    return { kind, a: Math.max(0.02, at - half), b: Math.min(long - 0.02, at + half), off: Math.abs(mx * uy - my * ux) };
  }).filter((o) => o.off < 0.45 && o.b - o.a > 0.3).sort((p, q) => p.a - q.a);
}

function inside(rings, x, y) {
  let odd = false;
  for (const ring of rings) ring.forEach(([ax, ay], i) => {
    const [bx, by] = ring[(i + 1) % ring.length];
    if ((ay > y) !== (by > y) && x < ax + ((y - ay) / (by - ay)) * (bx - ax)) odd = !odd;
  });
  return odd;
}

// Where the label of a room goes: the point inside it that is farthest from its walls.
function middleOf({ x, y, width, depth, outline }) {
  let best = [x + width / 2, 0, y + depth / 2], far = -1;
  for (let i = 1; i < 24; i++) for (let j = 1; j < 24; j++) {
    const px = x + (width * i) / 24, py = y + (depth * j) / 24;
    if (!inside(outline, px, py)) continue;
    const d = Math.min(...outline.flatMap((ring) => ring.map(([ax, ay], k) => {
      const [bx, by] = ring[(k + 1) % ring.length], l = (bx - ax) ** 2 + (by - ay) ** 2, s = l ? Math.max(0, Math.min(1, ((px - ax) * (bx - ax) + (py - ay) * (by - ay)) / l)) : 0;
      return Math.hypot(px - ax - s * (bx - ax), py - ay - s * (by - ay));
    })));
    if (d > far + 0.01) { far = d; best = [px, 0, py]; }
  }
  return best;
}

function extentOf(plans) {
  const x0 = Math.min(...plans.map((p) => p.x)), x1 = Math.max(...plans.map((p) => p.x + p.width));
  const y0 = Math.min(...plans.map((p) => p.y)), y1 = Math.max(...plans.map((p) => p.y + p.depth));
  return { centre: [(x0 + x1) / 2, (y0 + y1) / 2], radius: Math.hypot(x1 - x0, y1 - y0, WALL) / 2 };
}

function onWall(p, o) {
  const along = o.wall === "north" || o.wall === "south", length = along ? p.width : p.depth;
  const middle = (along ? p.x : p.y) + o.at * length;
  const line = { north: p.y, south: p.y + p.depth, west: p.x, east: p.x + p.width }[o.wall];
  return { along, line, a: middle - o.width / 2, b: middle + o.width / 2 };
}

function touches(a, b, side) {
  const near = (p, q) => Math.abs(p - q) < 0.06;
  const beside = a.y < b.y + b.depth - 0.1 && b.y < a.y + a.depth - 0.1, stacked = a.x < b.x + b.width - 0.1 && b.x < a.x + a.width - 0.1;
  return { north: stacked && near(a.y, b.y + b.depth), south: stacked && near(a.y + a.depth, b.y),
    west: beside && near(a.x, b.x + b.width), east: beside && near(a.x + a.width, b.x) }[side];
}

function furniture(p, main, dark) {
  const g = new T.Group();
  const box = (x, y, z, w, h, d, m = main) => {
    const b = new T.Mesh(new T.BoxGeometry(w, h, d), m);
    b.position.set(x, y + h / 2, z);
    g.add(b);
  };
  const round = (x, y, z, r0, r1, h, m = main) => {
    const c = new T.Mesh(new T.CylinderGeometry(r0, r1, h, 20), m);
    c.position.set(x, y + h / 2, z);
    g.add(c);
  };
  // Drawn around the middle of the room, and shrunk to fit a small one.
  if (p.kind === "living") {
    box(0, 0.01, 0.1, 2.6, 0.02, 1.9, dark);
    box(0, 0, -1.15, 2.1, 0.42, 0.85); box(0, 0.42, -1.48, 2.1, 0.42, 0.2); box(-0.98, 0.42, -1.1, 0.16, 0.2, 0.75); box(0.98, 0.42, -1.1, 0.16, 0.2, 0.75);
    box(0, 0.3, 0.15, 1.1, 0.06, 0.6); box(-0.45, 0, 0.15, 0.06, 0.3, 0.5, dark); box(0.45, 0, 0.15, 0.06, 0.3, 0.5, dark);
    round(1.75, 0, -1.4, 0.2, 0.15, 0.35, dark);
    const leaves = new T.Mesh(new T.SphereGeometry(0.42, 14, 10), main);
    leaves.position.set(1.75, 0.8, -1.4);
    g.add(leaves);
  } else if (p.kind === "bedroom") {
    box(0, 0, -0.55, 1.7, 0.4, 2.1); box(0, 0, -1.65, 1.8, 0.95, 0.1, dark); box(0, 0.4, 0.05, 1.74, 0.08, 1.0, dark);
    box(-0.42, 0.4, -1.25, 0.62, 0.14, 0.4); box(0.42, 0.4, -1.25, 0.62, 0.14, 0.4);
    box(1.2, 0, -1.4, 0.42, 0.45, 0.4, dark); round(1.2, 0.45, -1.4, 0.1, 0.17, 0.28);
  } else if (p.kind === "kitchen") {
    box(0, 0, -1.55, 3, 0.9, 0.6); box(0.7, 0.9, -1.55, 0.6, 0.03, 0.5, dark);
    round(0, 0.7, 0.5, 0.6, 0.6, 0.05); round(0, 0, 0.5, 0.06, 0.25, 0.7, dark);
  } else if (p.kind === "office") {
    box(0, 0.7, -1, 1.7, 0.05, 0.8); box(-0.8, 0, -1, 0.06, 0.7, 0.7, dark); box(0.8, 0, -1, 0.06, 0.7, 0.7, dark);
    box(0, 0.8, -1.2, 0.7, 0.42, 0.04, dark); box(0, 0.42, -0.2, 0.5, 0.07, 0.5); box(0, 0.5, 0.05, 0.5, 0.5, 0.06);
  } else if (p.kind === "bathroom") {
    box(0, 0, -1.1, 1.7, 0.55, 0.8); round(1, 0, 0.6, 0.22, 0.18, 0.8);
  }
  const fit = Math.min(1, (p.width - 0.5) / 4.1, (p.depth - 0.4) / 3.5);
  g.scale.setScalar(fit);
  g.position.set(p.x + p.width / 2, 0, p.y + p.depth / 2);
  return g;
}

function drift(points, t) {
  const at = points.geometry.attributes.position, home = points.userData.home, n = points.geometry.drawRange.count;
  for (let i = 0; i < n; i++) {
    at.array[i * 3] = home[i * 3] + Math.sin(t * 0.23 + i) * 0.07;
    at.array[i * 3 + 1] = home[i * 3 + 1] + Math.sin(t * 0.31 + i * 1.7) * 0.09;
  }
  at.needsUpdate = true;
}

function canvas(size, paint) {
  const c = document.createElement("canvas");
  c.width = c.height = size;
  paint(c.getContext("2d"), size);
  const texture = new T.CanvasTexture(c);
  texture.colorSpace = T.SRGBColorSpace;
  return texture;
}
// A wooden floor in greys: the material's colour does the rest.
function planks(w, d) {
  const texture = canvas(256, (c, s) => {
    const shades = [250, 243, 247, 239, 245, 251, 241, 248], high = s / shades.length;
    shades.forEach((v, i) => {
      c.fillStyle = `rgb(${v},${v},${v})`;
      c.fillRect(0, i * high, s, high);
      c.fillStyle = "rgba(0,0,0,.07)";
      c.fillRect(0, i * high, s, 1.5);
      c.fillRect((i * 97) % s, i * high, 1.5, high);
    });
  });
  texture.wrapS = texture.wrapT = T.RepeatWrapping;
  texture.repeat.set(w / 2.2, d / 1.6);
  return texture;
}
const dot = () => canvas(32, (c, s) => { c.fillStyle = "#fff"; c.beginPath(); c.arc(s / 2, s / 2, s / 2 - 1, 0, 7); c.fill(); });
function hatching(theme, w, d) {
  const texture = canvas(64, (c, s) => {
    c.fillStyle = theme.unknown_bg;
    c.fillRect(0, 0, s, s);
    c.strokeStyle = theme.unknown;
    c.lineWidth = 9;
    for (const o of [-s, 0, s]) { c.beginPath(); c.moveTo(o - 8, s + 8); c.lineTo(o + s + 8, -8); c.stroke(); }
  });
  texture.wrapS = texture.wrapT = T.RepeatWrapping;
  texture.repeat.set(w / 0.42, d / 0.42);
  return texture;
}
