import { ago, h, s, withUnit } from "../shared/dom.js";

// Four colours that hold up together. More rooms than that share one grey, because their names are always written beside them.
export const zoneColour = (index) => (index < 4 ? `var(--zone-${index + 1})` : "var(--ink-2)");

// Each room is drawn as a box as large as its sensors' possible error, not as a
// point, because that is what the reading actually tells us.
export function climatePlot(state, series, profile) {
  const W = 640, H = 400, L = 46, R = 14, T = 14, B = 44;
  const rooms = state.zones.map((z, i) => {
    const find = (q) => state.channels.find((c) => c.zone_id === z.zone_id && c.quantity === q);
    return { ...z, i, t: find("air_temperature"), h: find("relative_humidity") };
  }).filter((r) => r.t && r.h);
  if (!rooms.length || !profile) return null;

  const shown = rooms.filter((r) => r.t.value !== null && r.h.value !== null);
  const trails = shown.map((r) => trail(series[r.t.channel_id], series[r.h.channel_id]));
  const ts = [profile.temp_min_c - 3, profile.temp_max_c + 3, ...trails.flat().map((p) => p[0])];
  const hs = [profile.rh_min_pct - 12, profile.rh_max_pct + 12, ...trails.flat().map((p) => p[1])];
  shown.forEach((r) => {
    ts.push(r.t.value - 1.5, r.t.value + 1.5);
    hs.push(r.h.value - 6, r.h.value + 6);
  });
  const x0 = Math.floor(Math.min(...ts) / 2) * 2, x1 = Math.ceil(Math.max(...ts) / 2) * 2;
  const y0 = Math.max(0, Math.floor(Math.min(...hs) / 10) * 10), y1 = Math.min(100, Math.ceil(Math.max(...hs) / 10) * 10);
  const x = (v) => L + ((v - x0) / (x1 - x0)) * (W - L - R);
  const y = (v) => H - B - ((v - y0) / (y1 - y0)) * (H - T - B);

  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": describe(rooms) });
  for (let v = x0; v <= x1; v += 2) {
    svg.append(s("line", { class: "grid", x1: x(v), x2: x(v), y1: T, y2: H - B }),
      s("text", { x: x(v), y: H - B + 18, "text-anchor": "middle" }, v));
  }
  for (let v = y0; v <= y1; v += 10) {
    svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }),
      s("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, v));
  }
  svg.append(
    s("text", { x: W - R, y: H - 6, "text-anchor": "end" }, "Temperature, °C"),
    s("text", { x: L - 8, y: H - 6, "text-anchor": "start" }, "Humidity, % (upwards)"),
    s("rect", { class: "band", x: x(profile.temp_min_c), y: y(profile.rh_max_pct), rx: 2,
      width: x(profile.temp_max_c) - x(profile.temp_min_c), height: y(profile.rh_min_pct) - y(profile.rh_max_pct) }),
    s("text", { class: "band-label", x: x(profile.temp_min_c) + 8, y: y(profile.rh_max_pct) + 18 }, "Preferred range"));

  const labels = [];
  shown.forEach((r, n) => {
    const colour = zoneColour(r.i);
    if (trails[n].length > 1) {
      svg.append(s("polyline", { points: trails[n].map(([a, b]) => `${x(a).toFixed(1)},${y(b).toFixed(1)}`).join(" "),
        fill: "none", stroke: colour, "stroke-width": 2, "stroke-opacity": .4, "stroke-linejoin": "round" }));
    }
    const dt = r.t.accuracy ?? 0, dh = r.h.accuracy ?? 0;
    const bx = x(r.t.value - dt), bw = x(r.t.value + dt) - bx, by = y(r.h.value + dh), bh = y(r.h.value - dh) - by;
    const doubtful = r.t.status !== "valid" || r.h.status !== "valid";
    svg.append(
      s("rect", { x: bx, y: by, width: Math.max(bw, 8), height: Math.max(bh, 8), rx: 2, fill: colour, "fill-opacity": .22,
        stroke: colour, "stroke-width": 2, "stroke-dasharray": doubtful ? "5 4" : null },
        s("title", {}, `${r.label}: ${r.t.value} °C ± ${dt}, ${r.h.value}% ± ${dh}`)),
      s("circle", { cx: x(r.t.value), cy: y(r.h.value), r: 3.5, fill: colour }));
    // Put the name to the right of its box, or to the left when there is no space.
    const width = r.label.length * 8.2;
    const right = bx + bw + 8 + width < W - R;
    let ly = by + bh / 2 + 5;
    const lx = right ? bx + bw + 8 : bx - 8;
    while (labels.some((l) => Math.abs(l.y - ly) < 18 && Math.abs(l.x - lx) < 130)) ly += 18;
    labels.push({ x: lx, y: ly });
    svg.append(s("text", { class: "strong", x: lx, y: ly, "text-anchor": right ? "start" : "end" }, r.label));
  });

  const absent = rooms.filter((r) => !shown.includes(r))
    .map((r) => `${r.label} is not shown: ${(r.t.value === null ? r.t : r.h).reason}.`);
  return [svg, h("figcaption", {},
    "Each box shows how far off a room's reading could be. The faint line is where it has been in the last 30 minutes. ",
    absent.join(" "))];
}

function trail(temp, hum) {
  const a = usable(temp), b = usable(hum);
  if (!a.length || !b.length) return [];
  const smooth = (rows, t) => {   // average the readings within 20 s, so sensor noise does not scribble
    const near = rows.filter((p) => Math.abs(p.t - t) <= 20);
    return near.length ? near.reduce((n, p) => n + p.v, 0) / near.length : null;
  };
  const out = [], start = Math.max(a[0].t, b[0].t), steps = 60;
  for (let i = 0; i <= steps; i++) {
    const t = start * (1 - i / steps);
    const p = [smooth(a, t), smooth(b, t)];
    if (p[0] !== null && p[1] !== null) out.push(p);
  }
  return out;
}
const usable = (d) => (d?.points ?? []).filter((p) => p.v !== null && p.q !== "invalid");

function describe(rooms) {
  return "Temperature against humidity. " + rooms.map((r) =>
    r.t.value === null || r.h.value === null ? `${r.label}: not available.` : `${r.label}: ${r.t.value} °C, ${r.h.value}% humidity.`).join(" ");
}

// One small line for one channel. Unusable readings become ticks under the line.
export function sparkline(data, channel, colour) {
  const box = h("div", { class: "spark", tabindex: 0, role: "img",
    "aria-label": `${channel.label}, last 30 minutes. Use the arrow keys to read values.` });
  const W = 300, H = 44, points = data?.points ?? [];
  const good = usable(data);
  if (good.length < 2) return h("div", { class: "spark" });
  const start = Math.min(-60, points[0].t);
  let lo = Math.min(...good.map((p) => p.v)), hi = Math.max(...good.map((p) => p.v));
  if (channel.alarm) { lo = Math.min(lo, channel.alarm.trigger); hi = Math.max(hi, channel.alarm.trigger); }
  const least = 10 ** -channel.decimals * 12;   // do not blow up noise to fill the height
  if (hi - lo < least) { const mid = (hi + lo) / 2; lo = mid - least / 2; hi = mid + least / 2; }
  const x = (t) => (1 - t / start) * W, y = (v) => 4 + (1 - (v - lo) / (hi - lo)) * (H - 12);

  let d = "", last = null;
  const gap = Math.max(12, (3 * -start) / points.length);
  for (const p of good) {
    d += `${last !== null && p.t - last <= gap ? "L" : "M"}${x(p.t).toFixed(1)} ${y(p.v).toFixed(1)}`;
    last = p.t;
  }
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none" });
  const keep = { "vector-effect": "non-scaling-stroke" };
  if (channel.alarm) {
    svg.append(s("line", { ...keep, x1: 0, x2: W, y1: y(channel.alarm.trigger), y2: y(channel.alarm.trigger),
      stroke: "var(--hazard)", "stroke-dasharray": "4 4" }));
  }
  svg.append(s("path", { ...keep, d, fill: "none", stroke: colour, "stroke-width": 2, "stroke-linejoin": "round" }));
  for (const p of points) {
    if (p.v === null || p.q === "invalid") {
      svg.append(s("line", { ...keep, x1: x(p.t), x2: x(p.t), y1: H - 5, y2: H, stroke: "#7d8591", "stroke-width": 1.5 }));
    }
  }
  const cross = s("line", { ...keep, y1: 0, y2: H, stroke: "var(--ink)", visibility: "hidden" });
  svg.append(cross);
  box.append(svg);

  let tip = null, index = points.length - 1;
  const show = (i) => {
    index = Math.max(0, Math.min(points.length - 1, i));
    const p = points[index];
    tip ??= box.appendChild(h("div", { class: "tip" }));
    const value = p.v === null ? "No reading" : withUnit(p.v, channel.decimals, shortUnit(channel));
    tip.replaceChildren(h("b", {}, value), p.q === "invalid" && p.v !== null ? `Not used, ${ago(-p.t)}` : ago(-p.t));
    tip.style.left = `${Math.max(12, Math.min(88, (1 - p.t / start) * 100))}%`;
    cross.setAttribute("x1", x(p.t)); cross.setAttribute("x2", x(p.t)); cross.setAttribute("visibility", "visible");
  };
  const hide = () => { tip?.remove(); tip = null; cross.setAttribute("visibility", "hidden"); };
  box.addEventListener("pointermove", (e) => {
    const r = box.getBoundingClientRect(), t = start * (1 - (e.clientX - r.left) / r.width);
    show(points.reduce((best, p, i) => (Math.abs(p.t - t) < Math.abs(points[best].t - t) ? i : best), 0));
  });
  box.addEventListener("pointerleave", hide);
  box.addEventListener("focus", () => box.matches(":focus-visible") && show(points.length - 1));
  box.addEventListener("blur", hide);
  box.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (step) { e.preventDefault(); show(index + step); }
  });
  return box;
}

// "× its clean-air baseline" is right in a sentence and too long beside a number.
export const shortUnit = (channel) => (channel.unit.startsWith("×") ? "×" : channel.unit);
