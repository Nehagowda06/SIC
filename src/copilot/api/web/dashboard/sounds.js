// Microphones beside machines: on or off, how far they have learned, and how a machine sounds now. No sound is ever stored.
import { api, h, put, s } from "../shared/dom.js";
import { done, popup, sign, toast } from "../shared/ui.js";

const $ = (id) => document.getElementById(id), BASE = "api/building/microphones";
const when = (utc) => new Date(utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const span = (sec) => (sec === 1 ? "second" : sec < 90 ? `${Math.round(sec)} seconds` : sec < 5400 ? `${Math.round(sec / 60)} minutes` : `${Math.round(sec / 3600)} hours`);
const STATE = { open: "Still so", gone: "Back to usual", normal: "Said to be normal" };
let all = null, timer = null;

const load = async () => { all = await api(BASE); draw(); };
async function again() {
  clearTimeout(timer);
  if ($("page-sounds").hidden) return;
  await load().catch(() => {});
  timer = setTimeout(again, 10000);
}
const start = async () => { await load(); clearTimeout(timer); timer = setTimeout(again, 10000); };

const at = (m) => `${BASE}/${m.home_id}/${m.microphone_id}`;
const act = async (what, words) => { try { await what(); await load(); done(words); } catch (e) { toast(e.message); } };
const isOpen = (m) => m.changes.some((k) => k.state === "open");

function draw() {
  const list = all.microphones, on = list.filter((m) => m.on), open = on.filter(isOpen).length, deaf = on.filter((m) => m.deaf).length, looked = on.some((m) => m.looked_utc);
  put($("sounds-now"), sign("mic", open || deaf ? "warm" : looked ? "right" : ""),
    h("h2", {}, deaf ? `${deaf === 1 ? "One microphone does" : `${deaf} microphones do`} not hear` : open ? `${open === 1 ? "One machine sounds" : `${open} machines sound`} different` : looked ? "No change heard" : on.length ? "Nothing compared yet" : list.length ? "All microphones are off" : "No microphone here"),
    h("p", { class: "quiet" }, !list.length ? "A microphone is an entry in the inventory file, and only a machine in a shared place may have one."
      : "They notice when a machine does not sound as usual. They cannot tell which part it is, no sound is stored, and they are no alarm."));
  put($("sound-list"), list.map(card));
}

function says(m) {
  if (!m.on) return ["", "It is off, and hears nothing."];
  if (m.deaf) return ["warm", m.hearing_words];
  if (!m.ready) return ["", `It learns how the machine usually sounds: ${m.learned} of ${all.known} recordings. That takes ${span(all.known * m.every_s)} of running.`];
  if (m.stands_since) return ["", `The machine seems to stand still since ${when(m.stands_since)}. It is only judged while it runs.`];
  if (isOpen(m)) return ["warm", m.changes[0].words];
  return m.looked_utc ? ["right", "It sounds as usual."] : ["", `It knows the usual sound, and now waits for ${all.together} new recordings. ${m.newest} are there.`];
}

function card(m) {
  const [kind, text] = says(m), may = all.can_change, past = m.changes.filter((k) => k.state !== "open");
  return h("article", { class: "card column camera" },
    h("div", { class: "camera-head" }, sign("mic", kind), h("div", {}, h("h2", {}, `${m.home}, ${m.where.toLowerCase()}: ${m.label}`), h("p", {}, text),
      m.note && h("p", { class: "quiet" }, `Recording: ${m.note}`), m.on && m.looked_utc && h("p", { class: "quiet" }, `Last compared ${when(m.looked_utc)}. It listens every ${span(m.every_s)}, and always judges the last ${all.together} recordings together.`)),
    may && m.can_listen && h("label", { class: "camera-on" }, "On", h("input", { type: "checkbox", role: "switch", class: "switch", checked: m.on, "aria-label": `Microphone at the ${m.label} on`, onchange: (e) => turn(m, e.currentTarget) }))),
    !m.can_listen && h("p", { class: "quiet" }, "This computer cannot listen yet: pip install -e \".[sounds]\"."),
    m.tones?.now && tones(m.tones, kind === "warm"),
    m.on && may && m.learned > 0 && h("div", { class: "buttons" }, isOpen(m) && h("button", { type: "button", class: "pill solid", onclick: () => act(() => api(`${at(m)}/normal`, { method: "POST" }), "It learns this sound as the usual one") }, "This is normal now"),
      h("button", { type: "button", class: "pill", onclick: () => restart(m) }, "Start again")),
    past.length > 0 && h("details", {}, h("summary", {}, `Earlier changes (${past.length})`), h("ul", {}, past.map((k) => h("li", {}, h("b", {}, `${STATE[k.state]}. `), k.words, h("small", {}, ` Noticed ${when(k.began_utc)}${k.ended_utc ? `, until ${when(k.ended_utc)}` : ""}`))))));
}

// The usual range of each tone, and the newest recordings on it. Low tones left, high ones right.
function tones(t, odd) {
  const W = 640, H = 190, L = 8, R = 8, T = 22, B = 24, every = [...t.low, ...t.high, ...t.now], lo = Math.min(...every) - 2, hi = Math.max(...every) + 2, n = t.hz.length;
  const x = (i) => L + (i / (n - 1)) * (W - L - R), y = (v) => T + (1 - (v - lo) / (hi - lo)) * (H - T - B), line = (v) => v.map((a, i) => `${x(i).toFixed(1)},${y(a).toFixed(1)}`);
  const marks = [200, 1000, 4000].map((hz) => [hz, x(t.hz.reduce((b, v, i) => (Math.abs(v - hz) < Math.abs(t.hz[b] - hz) ? i : b), 0))]);
  const off = t.now.reduce((b, v, i) => { const d = Math.max(v - t.high[i], t.low[i] - v); return d > b[1] ? [i, d] : b; }, [0, 0]);
  return h("figure", { class: "graph sound-tones" }, s("svg", { viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `How strong each tone is. ${off[1] > 0 ? `Furthest from the usual range: near ${t.hz[off[0]]} hertz, by ${off[1].toFixed(0)} decibels.` : "All tones are in the usual range."}` },
    marks.map(([hz, at_]) => [s("line", { class: "grid", x1: at_, x2: at_, y1: T, y2: H - B }), s("text", { x: at_, y: H - 6, "text-anchor": "middle" }, hz < 1000 ? `${hz} Hz` : `${hz / 1000} kHz`)]),
    s("polygon", { class: "band", points: [...line(t.high), ...line(t.low).reverse()].join(" ") }), s("polyline", { class: `tones-now ${odd ? "odd" : ""}`, points: line(t.now).join(" ") })),
  h("figcaption", { class: "quiet" }, h("span", { class: "key band-key" }), "Usual, nine in ten recordings ", h("span", { class: `key line-key ${odd ? "odd" : ""}` }), "Now. Low tones are on the left, high ones on the right, and stronger is higher."));
}

function turn(m, box) {
  if (!box.checked) { act(() => api(at(m), { method: "PUT", json: { on: false } }), "The microphone is off"); return; }
  box.checked = false;
  const el = popup("Turn this microphone on?", h("div", { class: "column" },
    h("p", {}, `${m.recording ? "This one plays a recording, a few seconds at a time." : `It listens for ${all.listen_s} seconds every ${span(m.every_s)}, and is closed in between.`} Of each piece only 64 numbers stay: how strong each tone was. The sound itself is thrown away at once.`),
    !m.recording && h("p", {}, "Hang it close to the machine, in a place where people do not talk. Everybody who comes there must know about it. Put up a sign, and ask what the law requires where you are. The screens of the tenants say that it is on."),
    h("p", {}, "The machine should be all right now, because this is what the app learns as usual."),
    h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: () => { el.close(); act(() => api(at(m), { method: "PUT", json: { on: true } }), "The microphone is on"); } }, "Turn it on")));
}
function restart(m) {
  const el = popup("Forget the usual sound?", h("div", { class: "column" }, h("p", {}, `It then learns again from ${all.known} recordings, and notices nothing until that is done. Do this after a repair with new parts, or when the microphone hangs elsewhere.`),
    h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: () => { el.close(); act(() => api(`${at(m)}/again`, { method: "POST" }), "It learns the sound again"); } }, "Start again")));
}

export const SOUNDS = ["Sounds", "mic", "How the machines in shared places sound, compared with their own usual sound.", start];
