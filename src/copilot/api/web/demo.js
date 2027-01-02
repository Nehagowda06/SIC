// Change the conditions in a home on Demo. Only its own screen can: the dashboard just watches.
import { h } from "./shared/dom.js";
import { done, icon, toast } from "./shared/ui.js";

const KINDS = [["air_temperature", "Temperature", "°"], ["relative_humidity", "Humidity", "%"]];

// `limits` come from config/demo.yaml. `now(quantity)` is what the rooms show, `send(change)` does it.
export function demoControls({ limits, now, send }) {
  const wish = {}, timers = {};
  const act = async (change, says) => {
    try { await send(change); done(says); } catch (e) { toast(e.message); }
  };
  const rows = KINDS.map(([quantity, label, unit]) => {
    const { min, max, step } = limits[quantity], value = h("output");
    const move = (by) => {
      const from = wish[quantity] ?? now(quantity) ?? (min + max) / 2;
      wish[quantity] = Math.min(max, Math.max(min, (Math.round(from / step) + by) * step));
      update();
      clearTimeout(timers[quantity]);
      timers[quantity] = setTimeout(() => act({ [quantity]: wish[quantity] }, `${label} goes to ${Math.round(wish[quantity])}${unit}.`), 500);     // several quick presses are one change
      clearTimeout(timers[`${quantity} done`]);
      timers[`${quantity} done`] = setTimeout(() => { delete wish[quantity]; update(); }, 25000);     // by then the room is there
    };
    const show = () => { const v = wish[quantity] ?? now(quantity); value.textContent = v === null || v === undefined ? "–" : `${Math.round(v)}${unit}`; };
    const el = h("div", { class: "demo-step" }, h("b", {}, label),
      h("button", { type: "button", class: "circle", "aria-label": `${label}: lower`, onclick: () => move(-1) }, "−"), value,
      h("button", { type: "button", class: "circle", "aria-label": `${label}: higher`, onclick: () => move(1) }, "+"));
    return { el, show };
  });
  const update = () => rows.forEach((r) => r.show());
  update();
  const button = (name, label, change, says) => h("button", { type: "button", class: "pill", onclick: () => act(change, says) }, icon(name), label);
  return { update, el: [rows.map((r) => r.el), h("div", { class: "buttons" },
    button("warning", "Start a gas alert", { event: "gas" }, "The gas sensor reacts in a few seconds."),
    button("sensor", "Stop the humidity sensor", { event: "sensor" }, "The humidity sensor fails for a minute."),
    button("reset", "Back to normal", { reset: true }, "The rooms go back to their own values."))] };
}
