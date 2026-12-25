// Setting a room's temperature. A person does this. An answer never can.
import { api, h } from "./shared/dom.js";
import { toast } from "./shared/ui.js";

const wish = new Map();          // room -> what was just pressed, until the system confirms it

export const target = (room) => (wish.has(room.zone_id) ? wish.get(room.zone_id).target : room.climate?.target_c ?? null);
export const degrees = (v) => `${Number.isInteger(v) ? v : v.toFixed(1)}°`;

// `by` is +1 or -1. From "off", the first press starts at the temperature the room has now.
export function change(room, by, changed) {
  const { min_c, max_c, step_c } = room.climate, now = target(room);
  const from = now ?? room.readings.find((r) => r.quantity === "air_temperature")?.value ?? (min_c + max_c) / 2;
  const next = Math.min(max_c, Math.max(min_c, (Math.round(from / step_c) + by) * step_c));
  send(room, next, changed);
}
export const switchOff = (room, changed) => send(room, null, changed);

function send(room, value, changed) {
  clearTimeout(wish.get(room.zone_id)?.timer);
  const mine = { target: value };
  wish.set(room.zone_id, mine);
  changed();
  mine.timer = setTimeout(async () => {       // several quick presses become one order
    try {
      const climate = await api(`api/home/climate/${encodeURIComponent(room.zone_id)}`, { method: "PUT", json: { target_c: value } });
      if (wish.get(room.zone_id) !== mine) return;
      room.climate = climate;
    } catch {
      if (wish.get(room.zone_id) !== mine) return;
      toast("The temperature was not changed. Please try again.");
    }
    wish.delete(room.zone_id);
    changed();
  }, 500);
}

// What the equipment is doing, in one plain sentence.
export function doing(room, live) {
  const c = room.climate;
  if (!c) return "Nothing here can be set from this screen.";
  const name = c.label[0].toUpperCase() + c.label.slice(1);
  if (!live || c.doing === "unknown") return `I cannot tell what the ${c.label} is doing.`;
  if (wish.has(room.zone_id)) return `Telling the ${c.label}.`;
  return { cooling: `${name} is cooling.`, heating: `${name} is heating.`, off: `${name} is off.`, held: c.reason,
    idle: c.reason ?? `${name} is on, and resting.`, failed: `${name} does not answer. I keep trying.`, changing: `Telling the ${c.label}.` }[c.doing];
}

// One row for each room that can be set. `update` refreshes the words without touching the buttons.
export function setRows(rooms, live, changed) {
  const rows = rooms.filter((r) => r.climate).map(({ zone_id, label }) => {
    const find = () => rooms.current().find((r) => r.zone_id === zone_id);
    const value = h("output"), text = h("small");
    const off = h("button", { type: "button", class: "off", onclick: () => switchOff(find(), changed) }, "Switch off");
    const el = h("div", { class: "step" }, h("span", { class: "what" }, h("b", {}, label), text, off),
      h("button", { type: "button", class: "circle", "aria-label": `${label}: cooler`, onclick: () => change(find(), -1, changed) }, "−"), value,
      h("button", { type: "button", class: "circle", "aria-label": `${label}: warmer`, onclick: () => change(find(), 1, changed) }, "+"));
    const update = () => {
      const room = find(), t = room && target(room);
      if (!room?.climate) return;
      value.textContent = t === null ? "Off" : degrees(t);
      text.textContent = doing(room, live());
      off.hidden = t === null;
    };
    update();
    return { el, update };
  });
  return { el: rows.map((r) => r.el), update: () => rows.forEach((r) => r.update()) };
}
