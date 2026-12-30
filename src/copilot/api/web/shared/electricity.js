// What an electricity meter shows, for the home's own screen and for the engineer: the last 24 hours, the forecast, and what never goes off.
import { h, s } from "./dom.js";
import { sign } from "./ui.js";

const kwh = (x) => (x === null ? "Not known" : `${x.toFixed(1)} kWh`);
const clock = (hour) => `${((hour % 24) + 24) % 24}:00`;
const day = (date) => new Date(`${date}T12:00`).toLocaleDateString([], { weekday: "short" });

// One bar for each hour. The forecast is drawn as empty bars, so it cannot be taken for a measurement.
function bars(m) {
  const all = [...m.last_24.map((v) => [v, false]), ...(m.forecast?.hours ?? []).map((v) => [v, true])];
  const top = Math.max(0.1, ...all.map(([v]) => v ?? 0)), W = 480, H = 110, w = W / all.length;
  const hour = (i) => m.now_hour - 24 + i;
  const rest = `Highest hour: ${top.toFixed(2)} kWh`, out = h("output", {}, rest);
  const say = (i) => { const [v, next] = all[i]; out.textContent = `${clock(hour(i))} to ${clock(hour(i) + 1)}: ${v === null ? "not known" : `${next ? "about " : ""}${v.toFixed(2)} kWh${next ? ", forecast" : ""}`}`; };
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img", "aria-label": `Electricity for each hour. Last 24 hours: ${kwh(m.last_24.some((v) => v !== null) ? m.last_24.reduce((a, v) => a + (v ?? 0), 0) : null)}.${m.forecast ? ` Next 24 hours: about ${kwh(m.forecast.kwh)}.` : ""}` },
    all.map(([v, next], i) => { const tall = v === null ? 0 : Math.max(1.5, (v / top) * (H - 6)); return s("rect", { class: next ? "next" : "was", x: i * w + 1, y: H - tall, width: w - 2, height: tall, rx: 1.5 }); }),
    m.forecast && s("line", { class: "now", x1: 24 * w, x2: 24 * w, y1: 0, y2: H }));
  const box = h("div", { class: "hours", tabindex: 0 }, svg, h("div", { class: "ends" }, h("span", {}, "24 hours ago"), m.forecast && h("span", {}, "Now"), h("span", {}, m.forecast ? "In 24 hours" : "Now")),
    h("div", { class: "key" }, h("span", { class: "was" }, "Measured"), m.forecast && h("span", { class: "next" }, "Forecast"), out));
  let at = 23;
  svg.addEventListener("pointermove", (e) => { const r = svg.getBoundingClientRect(); say(Math.max(0, Math.min(all.length - 1, Math.floor(((e.clientX - r.left) / r.width) * all.length)))); });
  svg.addEventListener("pointerleave", () => { out.textContent = rest; });
  box.addEventListener("keydown", (e) => { const by = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (!by) return; e.preventDefault(); at = Math.max(0, Math.min(all.length - 1, at + by)); say(at); });
  return box;
}

export function electricity(m) {
  const missing = m.now_hour - m.today_hours, f = m.forecast, x = m.extra, week = m.days.filter((d) => d.kwh !== null);
  return [
    m.origin === "replay" && h("p", { class: "quiet" }, `A recording, not a meter of this building. ${m.recording ?? ""}`),
    !m.answers && h("p", {}, "The meter does not answer right now."),
    h("div", { class: "amounts" },
      h("div", {}, h("span", {}, "Today, up to the last full hour"), h("b", {}, m.today_kwh === null ? m.now_hour ? "Not known" : "The first hour is not over" : kwh(m.today_kwh)), missing > 0 && h("small", {}, `${missing} ${missing === 1 ? "hour is" : "hours are"} missing`)),
      h("div", {}, h("span", {}, "Next 24 hours, forecast"), h("b", {}, f ? `About ${kwh(f.kwh)}` : "Not yet"), h("small", {}, f ? `Probably ${f.low.toFixed(1)} to ${f.high.toFixed(1)} kWh, most around ${clock(f.most_at)}` : `It needs ${m.needs_days} known days of the last 28. So far there are ${Math.floor(m.known_days)}.`))),
    bars(m),
    x && h("div", { class: "extra" }, sign("plug", "warm"), h("div", {}, h("b", {}, "Something seems to stay on"),
      h("p", {}, `For ${x.days} days, about ${x.extra_w} W more than before has been on even in the quietest hours. That is about ${x.kwh_a_day} kWh a day.`),
      h("p", {}, "It may be waste, or something new that is needed. The meter cannot say what it is."))),
    week.length > 0 && h("div", {}, h("h3", {}, "The last 7 days"), h("dl", { class: "week" }, week.map((d) => h("div", {}, h("dt", {}, day(d.date)), h("dd", {}, d.kwh.toFixed(1), d.known < 24 && h("small", {}, ` in ${d.known} h`))))), h("p", { class: "quiet" }, "In kWh.")),
    h("p", { class: "quiet" }, "The forecast comes from this meter's own last four weeks. It knows no weather and no plans."),
  ];
}
