// The black screen. On an OLED panel a black pixel is switched off, so this page lights as few as it can:
// thin lines, no pictures, no movement, one change a minute. It still says what a person needs to know.
import { h, put } from "./shared/dom.js";
import { icon } from "./shared/ui.js";
import { change, degrees, doing, switchOff, target } from "./climate.js";

const ROOM_KEY = "copilot.room";
const TEMP = "air_temperature", RH = "relative_humidity";
const GAS = { watching: ["shield", "Gas monitoring is on"], unavailable: ["shield_off", "Gas monitoring is not available"], not_installed: ["shield_off", "No gas sensor installed"] };

export class OffScreen {
  constructor(box, { onWake, onManager, onSmell, roomIcon, mood }) {
    Object.assign(this, { box, roomIcon, mood, on: false });
    this.zone = localStorage.getItem(ROOM_KEY);
    const p = this.parts = {};
    for (const id of ["time", "day", "origin", "room", "temp", "state", "damp", "gas", "rooms", "set", "note"]) p[id] = h(id === "rooms" ? "div" : "span", { class: `off-${id}` });
    const quiet = (act) => (e) => { e.stopPropagation(); act(); };
    const redraw = () => this.draw();
    this.less = h("button", { type: "button", "aria-label": "Cooler", onclick: quiet(() => change(this.room, -1, redraw)) }, "−");
    this.more = h("button", { type: "button", "aria-label": "Warmer", onclick: quiet(() => change(this.room, 1, redraw)) }, "+");
    this.stop = h("button", { type: "button", class: "off-stop", onclick: quiet(() => switchOff(this.room, redraw)) }, "Switch off");
    this.setTo = h("small", {}, "Set to");
    this.pill = h("div", { class: "off-pill" }, this.more, h("span", {}, p.set, this.setTo), this.less);
    this.side = h("div", { class: "off-side" }, this.pill, this.stop);
    const pill = (name, label, act, kind = "") => h("button", { type: "button", class: `off-button ${kind}`, onclick: quiet(act) }, icon(name), label);
    put(box, h("div", { class: "off-all" },
      h("div", { class: "off-top" }, p.time, p.origin, p.day),
      h("div", { class: "off-main" },
        h("div", {}, p.room, p.temp, p.state, p.damp, p.gas), this.side),
      p.rooms, p.note,
      h("div", { class: "off-bottom" }, pill("mail", "Tell the manager", onManager), pill("warning", "I smell gas or smoke", onSmell), pill("power", "Screen on", onWake, "main")),
      h("small", { class: "off-proto" }, "A prototype, not a certified gas alarm. No alert does not mean the room is safe.")));
    box.addEventListener("click", onWake);
  }

  show() { this.on = true; this.box.hidden = false; this._tick(); }
  hide() { this.on = false; this.box.hidden = true; clearTimeout(this.timer); }

  _tick() {
    const now = new Date(), minute = now.getHours() * 60 + now.getMinutes();
    // Move everything by a few pixels a minute, so no pixel ages faster than its neighbours.
    this.box.firstChild.style.transform = `translate(${((minute % 5) - 2) * 2}px, ${((Math.floor(minute / 5) % 5) - 2) * 2}px)`;
    this.box.classList.toggle("dim", Boolean(this.health?.clock_ok) && (now.getHours() >= 22 || now.getHours() < 6));
    this.draw();
    clearTimeout(this.timer);
    this.timer = setTimeout(() => this._tick(), 60000 - (Date.now() % 60000) + 50);
  }

  update(home, health, live) { Object.assign(this, { home, health, live }); if (this.on) this.draw(); }

  get room() {
    return this.home?.rooms.find((r) => r.zone_id === this.zone) ?? this.home?.rooms.find((r) => r.climate) ?? this.home?.rooms[0];
  }

  draw() {
    const p = this.parts, now = new Date(), known = Boolean(this.health?.clock_ok);
    say(p.time, known ? now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "");
    say(p.day, known ? now.toLocaleDateString([], { weekday: "long", day: "numeric", month: "long" }) : "");
    say(p.origin, { sim: "Simulated sensors", replay: "Replayed recording" }[this.home?.origin] ?? "");
    const room = this.room, live = this.live;
    this.side.hidden = !room?.climate;
    if (!room) { say(p.state, "The sensors have not started yet."); return; }
    const value = (q) => (live ? room.readings.find((r) => r.quantity === q)?.value ?? null : null);
    const t = value(TEMP), rh = value(RH), set = target(room);
    say(p.room, room.label);
    say(p.temp, t === null ? "Not known" : `${Math.round(t)}°`);
    p.temp.classList.toggle("unknown", t === null);
    say(p.state, live ? room.summary : "This screen cannot tell how your rooms are.");
    const mood = this.mood(room);
    if (p.state.dataset.mood !== mood) p.state.dataset.mood = mood;
    say(p.damp, rh === null ? "Humidity not known" : `Humidity ${Math.round(rh)}%`);
    const [name, words] = GAS[live ? this.health.gas_monitoring : "unavailable"];
    if (p.gas.dataset.state !== name) { p.gas.dataset.state = name; put(p.gas, icon(name), h("span")); }
    say(p.gas.lastChild, words);
    if (room.climate) {
      say(p.set, set === null ? "Off" : degrees(set));
      this.setTo.toggleAttribute("data-gone", set === null);
      this.stop.toggleAttribute("data-gone", set === null);
    }
    say(p.note, room.climate ? doing(room, live) : "The temperature of this room cannot be set from here.");
    const key = JSON.stringify([this.home.rooms.map((r) => [r.zone_id, r.label]), room.zone_id]);
    if (key !== this.key) {
      this.key = key;
      put(p.rooms, this.home.rooms.length > 1 && this.home.rooms.map((r) =>
        h("button", { type: "button", "aria-pressed": String(r === room), "aria-label": r.label, onclick: (e) => { e.stopPropagation(); this.choose(r.zone_id); } }, icon(this.roomIcon(r)))));
    }
  }
  choose(zone) { this.zone = zone; localStorage.setItem(ROOM_KEY, zone); this.draw(); }
}
// Writing the same words again would still make the browser paint.
function say(el, text) { if (el.textContent !== text) el.textContent = text; }
