// What Auto plans for the next day: the temperature it expects, and when the equipment should run. Expected, never measured.
import { h, s } from "./dom.js";

const WAYS = { heat: ["warm", "Warms"], cool: ["cool", "Cools"] };

export function dayPlan({ label, zone_label, plan: p }) {
  const title = h("h3", {}, `The plan for the ${label}, ${zone_label}`);
  if (!p) return [title, h("p", {}, "There is no plan right now. Auto keeps your range as usual."), h("p", { class: "quiet" }, "A plan comes within a minute after Auto was turned on. There is none while gas is suspected, or while you have set this room by hand.")];
  const n = p.temp.length, W = 480, H = 130, FLOOR = 24, w = W / n, at = (i) => new Date(Date.parse(p.start) + i * p.step_s * 1000);
  const clock = (i) => at(i).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const line = [p.now, ...p.temp], all = [...line, p.low, p.high];
  const low = Math.min(...all) - .5, high = Math.max(...all) + .5, y = (t) => (H - FLOOR) * (1 - (t - low) / (high - low));
  const runs = p.heat.map((v, i) => [v, p.cool[i]]), usual = Math.min(...p.price), dearest = Math.max(...p.price);
  const say = (i) => { const [a, b] = runs[i], ran = Math.round(Math.max(a, b) * p.step_s / 60);
    return `${clock(i)} to ${clock(i + 1)}: about ${p.temp[i].toFixed(1)}°, ${ran < 2 ? "off" : `${b > a ? "cools" : "warms"} for ${ran} min`}, electricity ${p.price[i].toFixed(2)} a kWh`; };
  const minutes = Math.round(runs.reduce((a, [x, y]) => a + Math.max(x, y), 0) * p.step_s / 60);
  const rest = `It should run for about ${minutes < 90 ? `${minutes} min` : `${(minutes / 60).toFixed(1)} hours`} in this time.`, out = h("output", {}, rest);
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `Planned for the next ${Math.round(n * p.step_s / 3600)} hours: ${Math.min(...p.temp).toFixed(1)} to ${Math.max(...p.temp).toFixed(1)} degrees. ${rest}` },
    p.price.map((v, i) => dearest > usual * 1.05 && v === dearest && s("rect", { class: "dear", x: i * w, y: 0, width: w + .5, height: H })),
    s("rect", { class: "range", x: 0, y: y(p.high), width: W, height: y(p.low) - y(p.high) }),
    runs.map(([a, b], i) => Math.max(a, b) >= .05 && s("rect", { class: b > a ? "cools" : "warms", x: i * w + .5, y: H - Math.max(a, b) * (FLOOR - 4), width: w - 1, height: Math.max(a, b) * (FLOOR - 4) })),
    s("polyline", { class: "line", points: line.map((t, i) => `${i * w},${y(t)}`).join(" ") }));
  const box = h("div", { class: "hours ahead", tabindex: 0 }, svg, h("div", { class: "ends" }, h("span", {}, "Now"), h("span", {}, clock(n / 2)), h("span", {}, clock(n))),
    h("div", { class: "key" }, h("span", { class: "line" }, "Expected temperature"), h("span", { class: "range" }, `Your range, ${p.low}° to ${p.high}°`),
      Object.entries(WAYS).map(([k, [, text]]) => p[k].some((v) => v >= .05) && h("span", { class: k === "heat" ? "warms" : "cools" }, `${text} the room`)),
      dearest > usual * 1.05 && h("span", { class: "dear" }, "Electricity costs most")), out);
  let i = 0;
  svg.addEventListener("pointermove", (e) => { const r = svg.getBoundingClientRect(); out.textContent = say(Math.max(0, Math.min(n - 1, Math.floor(((e.clientX - r.left) / r.width) * n)))); });
  svg.addEventListener("pointerleave", () => { out.textContent = rest; });
  box.addEventListener("keydown", (e) => { const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!by) return; e.preventDefault(); i = Math.max(0, Math.min(n - 1, i + by)); out.textContent = say(i); });
  return [title, box,
    h("p", { class: "quiet" }, "Simulated: this room, its weather and the prices are made up. Only pretend equipment plans ahead."),
    h("p", { class: "quiet" }, "These are expectations, not measurements. The plan is made again every half hour.")];
}
