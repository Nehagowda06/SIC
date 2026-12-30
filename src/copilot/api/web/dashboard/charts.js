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

// One large graph for one quantity, with a line for each room. `lines` holds {label, channel, colour, data}.
// Readings that failed a check are not drawn as values: they are ticks at the bottom, in the colour of their room.
export function lineChart(lines, window_s, band = null) {
  const narrow = innerWidth < 700, parts = narrow ? 2 : 5;
  const W = narrow ? 420 : 1000, H = narrow ? 230 : 260, L = 52, R = 14, T = 12, B = 44, first = lines[0].channel, two = !first.unit;   // no unit: two states
  const good = lines.map((l) => usable(l.data)), all = good.flat().map((p) => p.v);
  if (!all.length) return h("p", { class: "quiet" }, "No usable readings in this time.");
  let lo = Math.min(...all), hi = Math.max(...all);
  for (const v of [first.alarm?.trigger, ...(band ?? [])]) if (Number.isFinite(v)) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
  const least = 10 ** -first.decimals * 12;
  if (hi - lo < least && !two) { const mid = (hi + lo) / 2; lo = mid - least / 2; hi = mid + least / 2; }
  if (two) { lo = 0; hi = 1; }
  const step = two ? 1 : [1, 2, 5, 10].map((n) => n * 10 ** Math.floor(Math.log10((hi - lo) / 4))).find((n) => (hi - lo) / n <= 5);
  lo = Math.floor(lo / step + 1e-9) * step; hi = Math.ceil(hi / step - 1e-9) * step;
  const x = (t) => L + (1 + t / window_s) * (W - L - R), y = (v) => H - B - ((v - lo) / (hi - lo)) * (H - T - B);

  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, "aria-hidden": "true" });
  if (band) svg.append(s("rect", { class: "band", x: L, width: W - L - R, y: y(band[1]), height: y(band[0]) - y(band[1]) }));
  for (let n = 0; n <= Math.round((hi - lo) / step); n++) {
    const v = lo + n * step;
    svg.append(s("line", { class: "grid", x1: L, x2: W - R, y1: y(v), y2: y(v) }),
      s("text", { x: L - 8, y: y(v) + 4, "text-anchor": "end" }, two ? ["Low", "High"][n] : v.toFixed(Math.max(0, -Math.floor(Math.log10(step) + 1e-9)))));
  }
  for (let n = 0; n <= parts; n++) {
    const t = -window_s * (1 - n / parts);
    svg.append(s("text", { x: x(t), y: H - 6, "text-anchor": n === 0 ? "start" : n === parts ? "end" : "middle" }, n === parts ? "Now" : ago(-t)));
  }
  if (first.alarm) svg.append(s("line", { x1: L, x2: W - R, y1: y(first.alarm.trigger), y2: y(first.alarm.trigger), stroke: "var(--hazard)", "stroke-width": 1.5, "stroke-dasharray": "6 4" }));
  lines.forEach((l, i) => {
    const rows = l.data?.points ?? [], gap = Math.max(12, (3 * window_s) / Math.max(rows.length, 1));
    let d = "", last = null;
    for (const p of good[i]) {
      const on = last && p.t - last.t <= gap;
      d += `${on ? (two ? `H${x(p.t).toFixed(1)}V` : "L") : "M"}${on && two ? "" : `${x(p.t).toFixed(1)} `}${y(p.v).toFixed(1)}`;
      last = p;
    }
    svg.append(s("path", { d, fill: "none", stroke: l.colour, "stroke-width": 2, "stroke-linejoin": "round" }));
    const failed = rows.filter((p) => p.v === null || p.q === "invalid").map((p) => `M${x(p.t).toFixed(1)} ${H - B + 6}v10`).join("");
    if (failed) svg.append(s("path", { d: failed, stroke: l.colour, "stroke-width": 2 }));
  });
  const cross = s("line", { y1: T, y2: H - B, stroke: "var(--ink)", visibility: "hidden" });
  svg.append(cross);

  const box = h("div", { class: "graph", tabindex: 0, role: "img", "aria-label": `${first.label}. ${lines.map((l) => l.label).join(", ")}. Use the arrow keys to read values.` }, svg);
  let tip = null, at = 0;
  const show = (t) => {
    at = Math.max(-window_s, Math.min(0, t));
    tip ??= box.appendChild(h("div", { class: "tip" }));
    tip.replaceChildren(h("b", {}, ago(-at)), ...lines.map((l) => {
      const p = (l.data?.points ?? []).reduce((best, q) => (!best || Math.abs(q.t - at) < Math.abs(best.t - at) ? q : best), null);
      const known = p && Math.abs(p.t - at) <= window_s / 40;
      return h("div", {}, h("i", { style: `background:${l.colour}` }), `${l.label}: `, !known || p.v === null ? "no reading" : `${two ? ["low", "high"][p.v] : withUnit(p.v, first.decimals, shortUnit(first))}${p.q === "invalid" ? ", not used" : ""}`);
    }));
    tip.style.left = `${Math.max(14, Math.min(86, (x(at) / W) * 100))}%`;
    cross.setAttribute("x1", x(at)); cross.setAttribute("x2", x(at)); cross.setAttribute("visibility", "visible");
  };
  const hide = () => { tip?.remove(); tip = null; cross.setAttribute("visibility", "hidden"); };
  box.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect();
    show((((e.clientX - r.left) / r.width) * W - L) / (W - L - R) * window_s - window_s);
  });
  box.addEventListener("pointerleave", hide);
  box.addEventListener("focus", () => box.matches(":focus-visible") && show(0));
  box.addEventListener("blur", hide);
  box.addEventListener("keydown", (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (move) { e.preventDefault(); show(at + (move * window_s) / 60); }
  });
  return box;
}

// When each unit ran: one row for each, on the same time axis as the graphs above it.
export function runChart(units, window_s) {
  const narrow = innerWidth < 700, W = narrow ? 420 : 1000, L = 52, R = 14, row = narrow ? 44 : 40, H = units.length * row + 30, parts = narrow ? 2 : 5;
  const x = (ago_s) => L + (1 - Math.min(ago_s, window_s) / window_s) * (W - L - R);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": units.map((u) => `${u.label}: ${u.runs.some(([, to]) => to < window_s) ? "ran" : "did not run"}`).join(". ") });
  units.forEach((u, i) => {
    const y = i * row;
    svg.append(s("text", { x: L, y: y + 13 }, u.label), s("rect", { x: L, y: y + 19, width: W - L - R, height: 10, rx: 3, fill: "var(--inset)" }));
    for (const [from, to] of u.runs) if (to < window_s) svg.append(s("rect", { x: x(from), y: y + 19, width: Math.max(2, x(to) - x(from)), height: 10, rx: 3, fill: u.colour }, s("title", {}, `${u.label}: from ${ago(from)} to ${to ? ago(to) : "now"}`)));
  });
  for (let n = 0; n <= parts; n++) svg.append(s("text", { x: x(window_s * (1 - n / parts)), y: H - 6, "text-anchor": n === 0 ? "start" : n === parts ? "end" : "middle" }, n === parts ? "Now" : ago(window_s * (1 - n / parts))));
  return h("div", { class: "graph" }, svg);
}

// "× its clean-air baseline" is right in a sentence and too long beside a number.
export const shortUnit = (channel) => (channel.unit.startsWith("×") ? "×" : channel.unit);
