// Cameras in shared places: on or off, what they see, and what changed there. Only pictures without people exist.
import { api, h, put } from "../shared/dom.js";
import { done, popup, sign, toast } from "../shared/ui.js";

const $ = (id) => document.getElementById(id), BASE = "api/building/cameras";
const when = (utc) => new Date(utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const clock = (s) => (s < 90 ? `${Math.round(s)} seconds` : `${Math.round(s / 60)} minutes`);
const fail = (e) => toast(e.message);
const STATE = { open: "Still so", gone: "Back to normal", normal: "Said to be normal" };
let all = null, timer = null;

const loadCameras = async () => { all = await api(BASE); draw(); };
async function again() {
  clearTimeout(timer);
  if ($("page-cameras").hidden) return;
  await loadCameras().catch(() => {});
  timer = setTimeout(again, 10000);
}
const start = async () => { await loadCameras(); clearTimeout(timer); timer = setTimeout(again, 10000); };

const at = (c) => `${BASE}/${c.home_id}/${c.camera_id}`;
const act = async (what, words) => { try { await what(); await loadCameras(); done(words); } catch (e) { fail(e); } };

function draw() {
  const x = all, on = x.cameras.filter((c) => c.on), open = on.reduce((n, c) => n + c.changes.filter((k) => k.state === "open").length, 0), blind = on.filter((c) => c.blind).length, looked = on.some((c) => c.looked_utc);
  put($("cameras-now"), sign("camera", open || blind ? "warm" : looked ? "right" : ""),
    h("h2", {}, blind ? `${blind === 1 ? "One camera" : `${blind} cameras`} cannot see` : open ? `${open === 1 ? "One place" : `${open} places`} changed` : looked ? "No change noticed" : on.length ? "Nothing compared yet" : x.cameras.length ? "All cameras are off" : "No camera here"),
    h("p", { class: "quiet" }, !x.cameras.length ? "A camera is an entry in the inventory file, and only shared places may have one." : !x.can_look ? "This computer cannot look at pictures yet: pip install -e \".[cameras]\", then python -m copilot.api.eyes get."
      : "They notice what stays changed in a shared place. They do not recognise or count people, and they are no alarm for fire, gas or burglars."));
  put($("camera-list"), x.cameras.map(card));
}

function says(c) {
  if (!c.on) return ["", "It is off, and takes no pictures."];
  if (c.blind) return ["warm", c.sight_words];
  if (c.sight === null) return ["", `It takes its first pictures. That needs ${clock(c.still_s)}.`];
  if (c.sight === "dark") return ["", "It is too dark to see anything, so it waits for light."];
  if (c.sight !== "fine") return ["", `${c.sight_words} It looks again before it reports that.`];
  if (c.somebody_since) return ["", `Somebody may be there, or something keeps moving, since ${when(c.somebody_since)}. It waits and keeps no picture.`];
  return c.changes.some((k) => k.state === "open") ? ["warm", "Something is different from the normal view."] : ["right", "It looks as usual."];
}

function card(c) {
  const [kind, text] = says(c), may = all.can_change, open = c.changes.filter((k) => k.state === "open"), past = c.changes.filter((k) => k.state !== "open");
  return h("article", { class: "card column camera" },
    h("div", { class: "camera-head" }, sign("camera", kind), h("div", {}, h("h2", {}, `${c.home}, ${c.where.toLowerCase()} ${c.label}`), h("p", {}, text),
      c.note && h("p", { class: "quiet" }, `Recording: ${c.note}`), c.on && c.looked_utc && h("p", { class: "quiet" }, `Last compared ${when(c.looked_utc)}. A change is reported after about ${clock(c.still_s * all.lasts)}.`)),
    may && all.can_look && h("label", { class: "camera-on" }, "On", h("input", { type: "checkbox", role: "switch", class: "switch", checked: c.on, "aria-label": `${c.where} camera on`, onchange: (e) => turn(c, e.currentTarget) }))),
    c.known > 0 && h("div", { class: "camera-views" }, h("figure", {}, h("img", { src: `/${at(c)}/view.jpg?${c.known}-${c.changes[0]?.id ?? 0}-${c.changes[0]?.state ?? ""}`, alt: "The normal view of this camera" }), h("figcaption", {}, `The normal view${c.known > 1 ? `. It knows ${c.known} pictures of it, in different light` : ""}`)),
      open.map((k) => change(c, k))),
    c.on && may && c.known > 0 && h("div", { class: "buttons" }, open.length > 0 && h("button", { type: "button", class: "pill solid", onclick: () => act(() => api(`${at(c)}/normal`, { method: "POST" }), "The view of now is the normal one") }, "This is normal now"),
      h("button", { type: "button", class: "pill", onclick: () => restart(c) }, "Start again")),
    past.length > 0 && h("details", {}, h("summary", {}, `Earlier changes (${past.length})`), h("div", { class: "camera-views" }, past.map((k) => change(c, k)))));
}

const change = (c, k) => h("figure", { class: k.state }, k.pictures ? h("div", { class: "camera-pair" }, ["before", "after"].map((w) => h("div", {}, h("img", { src: `/${at(c)}/${w}.jpg?change=${k.id}`, alt: w === "before" ? "The place before" : "The place after the change" }), h("small", {}, w === "before" ? "Before" : "After"))))
  : h("p", { class: "quiet" }, `The two pictures were deleted after ${all.keep_h} hours.`),
h("figcaption", {}, h("b", {}, `${STATE[k.state]}. `), k.words, h("small", {}, ` Noticed ${when(k.began_utc)}${k.ended_utc ? `, until ${when(k.ended_utc)}` : ""}`)));

function turn(c, box) {
  if (!box.checked) { act(() => api(at(c), { method: "PUT", json: { on: false } }), "The camera is off"); return; }
  box.checked = false;
  const el = popup("Turn this camera on?", h("div", { class: "column" },
    h("p", {}, "It takes a picture every few seconds. It only ever keeps one picture made out of twelve, and only when nobody seems to be in it. That check can fail, so do not point it at a place where people sit or sleep."),
    h("p", {}, c.recording ? "This one plays a recording." : "Everybody who passes must know about it. Put up a sign, and ask what the law requires where you are. The screens of the tenants say that this camera is on."),
    h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: () => { el.close(); act(() => api(at(c), { method: "PUT", json: { on: true } }), "The camera is on"); } }, "Turn it on")));
}
function restart(c) {
  const el = popup("Forget the normal view?", h("div", { class: "column" }, h("p", {}, "The pictures of the normal view are deleted, and the camera learns the view that it has now. Look at the place first: whatever stands there then counts as normal."),
    h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: () => { el.close(); act(() => api(`${at(c)}/again`, { method: "POST" }), "It learns the view again"); } }, "Start again")));
}

export const CAMERAS = ["Cameras", "camera", "What changed in the shared places of the building, seen by their cameras.", start];
