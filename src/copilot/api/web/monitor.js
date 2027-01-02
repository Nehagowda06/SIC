import { api, clockTime, h, put, s } from "./shared/dom.js";
import { barButtons, CLAIM_SIGN, closePopups, done, icon, prototype, sign, toast } from "./shared/ui.js";
import { AIR, HomeScene, airOf } from "./home3d.js";
import { setRows, switchRows } from "./climate.js";
import { managerPage } from "./messages.js";
import { OffScreen } from "./offscreen.js";
import { voice } from "./shared/voice.js";
import { demoControls } from "./demo.js";
import { electricity } from "./shared/electricity.js";
import { dayPlan } from "./shared/ahead.js";

const $ = (id) => document.getElementById(id);
const IDLE_MS = 120000;        // then the screen goes dark and back to the start, so the next person does not see your question
let home = null, health = null, scene = null, lost = false, night = false;
let past = null, pastAt = 0, back = null;          // the time to look back on, when it was read, and the step being looked at
let span = 3600;                                   // how far back, in seconds
let tab = "home", view = "home", page = null, noticed = null, dismissed = "", lastEvent = null, openAsk = null, plansKey = "";

const TEMP = "air_temperature", RH = "relative_humidity";
const live = () => !lost && health?.edge === "running";
const reading = (room, q) => room.readings.find((r) => r.quantity === q);
const known = (room, q) => (live() ? reading(room, q)?.value ?? null : null);
const here = () => home?.rooms.find((r) => r.zone_id === view);
const inRoom = (question) => (here() ? `${question} in the ${here().label.toLowerCase()}` : question);
const show = (room, q, v) => `${v.toFixed(reading(room, q)?.decimals ?? 0)}${q === TEMP ? "°" : "%"}`;

// Rebuild a part of the page only when what it says has changed. Rebuilding every second would
// take a button away from under a finger.
const drawn = new Map();
function redraw(id, state, build) {
  const key = JSON.stringify(state);
  if (drawn.get(id) === key) return;
  drawn.set(id, key);
  put($(id), build());
}

/* ------------------------------------------------------------------ moving around */
const TABS = [["home", "Home", "home"], ["rooms", "Rooms", "rooms"], ["ask", "Ask", "ask"], ["menu", "Menu", "menu"]];

function open(id, zone = view) {
  if (tab === "menu" && id !== "menu") page = null;
  tab = id;
  if (id === "home") zone = "home";
  if (zone !== view) { view = zone; scene?.show(view); }
  document.body.dataset.tab = tab;
  for (const [t] of TABS) $(`tab-${t}`).hidden = t !== tab;
  $("title").textContent = tab === "rooms" && here() ? here().label : { home: "My home", rooms: "Rooms", ask: "Ask", menu: "Menu" }[tab];
  drawn.delete("bar");
  drawBar();
  document.querySelector(".pane").scrollTop = 0;
  scrollTo(0, 0);
  if (tab === "menu") drawMenu();
  drawPlaces();
  draw();
}
function drawBar() {
  redraw("bar", [tab, home?.unread], () => barButtons(TABS, tab, (t) => {
    if (t === "menu") page = null;
    open(t, t === "rooms" && tab === "rooms" ? "home" : view);
  }, { menu: home?.unread ?? 0 }));
}
function drawPlaces() {
  if (!home) return;
  const all = [["home", "Whole home"], ...home.rooms.map((r) => [r.zone_id, r.label])];
  $("places").replaceChildren(...all.map(([id, label]) =>
    h("button", { type: "button", "aria-pressed": String(id === view), onclick: () => open(id === "home" ? "home" : "rooms", id) }, label)));
}

/* ------------------------------------------------------------------ drawing */
function valuesNow() {
  return Object.fromEntries(home.rooms.map((r) => [r.zone_id, {
    temperature: known(r, TEMP), humidity: known(r, RH), gas: !lost && r.gas === "elevated" }]));
}
function valuesThen(step) {
  return Object.fromEntries(home.rooms.map((r) => {
    const p = past.rooms[r.zone_id] ?? {};
    return [r.zone_id, { temperature: p[TEMP]?.[step] ?? null, humidity: p[RH]?.[step] ?? null }];
  }));
}

function draw() {
  if (!home) return;
  if (dark.on) {                         // only the black screen is on show, so nothing else is worked out
    dark.update(home, health, live());
    drawHazard();
    return;
  }
  $("origin").hidden = home.origin === "live" || !home.origin;
  $("origin").textContent = prototype(home.origin, health.mode);
  const time = new Date(), hour = time.getHours(), late = Boolean(health.clock_ok) && (hour >= 20 || hour < 6);
  document.body.dataset.part = !health.clock_ok ? "day" : hour < 11 ? "morning" : hour < 17 ? "day" : "evening";
  $("clock").textContent = health.clock_ok ? time.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "";
  const key = JSON.stringify([home.rooms.map((r) => [r.zone_id, r.label, r.plan]), late]);
  if (key !== plansKey) {
    plansKey = key;
    night = late;
    document.body.classList.toggle("night", night);
    scene?.build(home.rooms, night);
    drawPlaces();
  }
  const values = back === null ? valuesNow() : valuesThen(back);
  scene?.set(values, home.range);
  drawLabels(values);
  drawHour();
  drawNow();
  drawTiles();
  drawSet();
  drawDemo();
  drawBar();
  if (tab === "rooms") drawRoom();
  drawWatch();
  drawHazard();
}

const words = (r, v) => [v.temperature === null ? null : show(r, TEMP, v.temperature), v.humidity === null ? null : show(r, RH, v.humidity)]
  .filter(Boolean).join("  ") || "Not known";

const tags = new Map();
function drawLabels(values) {
  for (const r of home.rooms) {
    if (!tags.has(r.zone_id)) {
      const text = h("span");
      const el = h("button", { type: "button", onclick: () => pick(r.zone_id) }, h("b", {}, r.label), text);
      tags.set(r.zone_id, { el, text });
      $("labels").append(el);
    }
    const { el, text } = tags.get(r.zone_id);
    text.textContent = words(r, values[r.zone_id]);
    el.setAttribute("aria-pressed", String(view === r.zone_id));
  }
}
const pick = (id) => (view === id ? open("home") : open("rooms", id));
function placeLabels() {
  const w = $("scene").clientWidth;
  for (const [id, { el }] of tags) {
    const p = scene?.place(id);
    el.hidden = !p;
    if (!p) continue;
    const half = el.offsetWidth / 2, up = scene.flat ? el.offsetHeight / 2 : el.offsetHeight + 4;
    const x = Math.max(half + 4, Math.min(w - half - 4, p.x)), y = Math.max(4, p.y - up);
    el.style.transform = `translate(${(x - half).toFixed(1)}px, ${y.toFixed(1)}px)`;
  }
}

/* ------------------------------------------------------------------ the card for right now */
const CONDITION = { too_warm: ["hot", "warm"], hot_and_humid: ["hot", "warm"], too_cold: ["cold", "cold"], too_humid: ["damp", "blue"], too_dry: ["dry", "blue"] };

function drawNow() {
  const troubled = home.rooms.filter((r) => r.conditions.length), unknown = home.rooms.filter((r) => r.readings.some((x) => x.value === null));
  const doubted = home.rooms.filter((r) => unsure(r).length);
  if (!troubled.length) noticed = null;          // it has passed
  const said = noticed && [noticed.ask_id, noticed.pending];
  const what = !live() ? "off" : JSON.stringify([home.notice, home.unread, said, troubled.map((r) => [r.zone_id, r.conditions]), unknown.map((r) => r.zone_id), doubted.map((r) => [r.zone_id, r.maybe])]);
  redraw("now", [what, what === dismissed], () => {
    if (what === "off") return null;
    if (what === dismissed) return null;
    const card = (mark, title, text, ...more) => h("div", { class: "now" },
      h("div", { class: "top" }, mark, h("h2", { style: "flex:1;align-self:center" }, title),
        h("button", { type: "button", class: "circle", "aria-label": "Hide this card", onclick: () => { dismissed = what; draw(); } }, icon("close"))),
      h("p", {}, text), ...more);
    const button = (label, act) => h("button", { type: "button", class: "pill dark", onclick: act }, icon("ask"), label);
    if (home.notice) {
      return card(sign("mail", "blue"), "From the building manager", home.notice.text,
        h("button", { type: "button", class: "pill dark", onclick: () => api("api/home/messages/read", { method: "POST" }).then(() => done("Marked as read."), () => toast("That was not saved. Please try again.")) }, icon("check"), "I have read this"));
    }
    if (home.unread) {
      return card(sign("mail", "blue"), "The manager answered you", "Your message has a new answer.",
        h("button", { type: "button", class: "pill dark", onclick: () => toManager() }, icon("mail"), "Read the answer"));
    }
    if (noticed) {
      const idea = noticed.claims.find((c) => c.type === "recommendation");
      return card(sign("bell", "warm"), "I noticed something", stop(noticed.question),
        idea && h("p", {}, `You could try this: ${lower(idea.text)}`), button("See why", () => { open("ask"); showAnswer(noticed, true); }));
    }
    if (troubled.length) {
      const [name, kind] = CONDITION[troubled[0].conditions[0]] ?? ["info", "blue"];
      const many = troubled.length > 1, alike = many && troubled.every((r) => r.summary === troubled[0].summary);
      return card(sign(name, kind), many ? `${troubled.length} rooms need a look` : troubled[0].label,
        alike ? `All of them: ${lower(troubled[0].summary)}` : many ? troubled.map((r) => `${r.label}: ${lower(r.summary)}`).join(" ") : troubled[0].summary,
        button("What can I do?", () => ask(many ? "What should I do?" : `What should I do in the ${troubled[0].label.toLowerCase()}?`)));
    }
    if (unknown.length) {
      return card(sign("", "unknown"), "Some readings are missing", unknown.map((r) => `${r.label}: ${lower(missing(r))}`).join(" "));
    }
    const matters = doubted.filter((r) => r.maybe.length);
    if (matters.length) {
      return card(sign("", "unknown"), "I am not sure right now", matters.map((r) => `${r.label}: the ${unsure(r).join(" and the ")} may be wrong.`).join(" "),
        button("How is my home?", () => ask("How is my home?")));
    }
    return card(sign("check", "right"), "Within your preferred range",
      `This is about temperature and humidity only.${doubted.length ? " I am not sure about every reading." : ""}`,
      button("How is my home?", () => ask("How is my home?")));
  });
}
const stop = (text) => (/[.?!]$/.test(text) ? text : `${text}.`);
const lower = (text) => text[0].toLowerCase() + text.slice(1);
const unsure = (r) => r.readings.filter((x) => x.certainty === "unsure" && x.value !== null).map((x) => x.label.toLowerCase());
const missing = (r) => `No reading for ${r.readings.filter((x) => x.value === null).map((x) => x.label.toLowerCase()).join(" or ")}.`;

/* ------------------------------------------------------------------ room cards */
const GAS = { watching: "The gas sensor here is on.", unavailable: "The gas sensor here is not working right now.",
  elevated: "The gas sensor here is reacting.", none: "There is no gas sensor in this room." };
const KINDS = new Set(["living", "bedroom", "kitchen", "office", "bathroom"]);
const roomIcon = (r) => (KINDS.has(r.plan?.kind) ? r.plan.kind : "other");
function mood(r) {
  if (!lost && r.gas === "elevated") return "gas";
  const air = airOf(known(r, TEMP), home.range);
  return air ? { [AIR.warm]: "warm", [AIR.cold]: "cold", [AIR.right]: "right" }[air.colour] : "unknown";
}

const tiles = new Map();
function drawTiles() {
  redraw("rooms", home.rooms.map((r) => [r.zone_id, r.label, roomIcon(r)]), () => home.rooms.map((r) => {
    const mark = h("span"), numbers = h("span", { class: "numbers" }), text = h("small");
    tiles.set(r.zone_id, { mark, numbers, text });
    return h("button", { type: "button", class: "card tile", onclick: () => open("rooms", r.zone_id) },
      h("span", { class: "top" }, h("b", {}, r.label), mark), numbers, text);
  }));
  for (const r of home.rooms) {
    const t = tiles.get(r.zone_id), kind = mood(r);
    if (t.kind !== kind) { t.kind = kind; put(t.mark, sign(roomIcon(r), kind)); }
    t.numbers.textContent = words(r, { temperature: known(r, TEMP), humidity: known(r, RH) });
    t.text.textContent = live() ? r.summary : "I cannot tell how this room is right now.";
  }
}

/* ------------------------------------------------------------------ the set temperature */
let homeRows = null;
// `rooms` as they are now, and `rooms.current()` as they are when a button is pressed later.
const settable = (rooms) => Object.assign([...rooms], { current: () => home.rooms });
const rowsFor = (rooms) => setRows(settable(rooms), live, () => draw());
function drawSet() {
  const can = home.rooms.filter((r) => r.climate);
  redraw("set", can.map((r) => [r.zone_id, r.label]), () => {
    homeRows = can.length ? rowsFor(can) : null;
    return homeRows && [h("h2", { class: "group" }, "Set the temperature"), h("div", { class: "card list" }, homeRows.el)];
  });
  homeRows?.update();
  for (const rows of answerRows) rows.update();
}
let answerRows = [];

// Only while the manager has this home on Demo. On Live there are real sensors, and nothing to pretend.
let demo = null, demoLimits = null;
function drawDemo() {
  $("demo").hidden = !home.demo;
  if (!home.demo) return;
  if (!demo) {
    demoLimits ??= api("api/home/demo").then((limits) => {
      const now = (q) => home.demo?.[q] ?? known(home.rooms[0], q);
      demo = demoControls({ limits, now, send: (change) => api("api/home/demo", { method: "POST", json: change }) });
      put($("demo"), h("h2", {}, "Try it: change this home"), h("p", {}, "The manager sees what you change here."), demo.el);
    }).catch(() => { demoLimits = null; });
    return;
  }
  demo.update();
}

/* ------------------------------------------------------------------ one room */
const ICON = { [TEMP]: "temperature", [RH]: "humidity" };
let parts = {};

function drawRoom() {
  const room = here();
  redraw("tab-rooms", [view, home.rooms.map((r) => [r.zone_id, r.label, Boolean(r.climate), r.switches.map((w) => w.switch_id), r.readings.map((x) => x.quantity)])], () => (room ? roomPage(room) : roomList()));
  for (const r of room ? [room] : home.rooms) {
    const state = live() ? r.summary : "I cannot tell how this room is right now.";
    if (!room) {
      const p = parts[r.zone_id];
      if (p.kind !== mood(r)) { p.kind = mood(r); put(p.mark, sign(roomIcon(r), p.kind)); }
      p.numbers.textContent = words(r, { temperature: known(r, TEMP), humidity: known(r, RH) });
      p.text.textContent = state;
      continue;
    }
    parts.summary.textContent = state;
    parts.set?.update();
    parts.switches?.update();
    parts.gas.textContent = live() ? GAS[r.gas] : "I cannot tell if gas is being watched.";
    for (const x of r.readings) {
      const v = known(r, x.quantity), el = parts[x.quantity];
      el.textContent = v === null ? "Not known" : x.state ?? (x.quantity === TEMP || x.quantity === RH ? show(r, x.quantity, v) : `${v} ${x.unit}`.trim());
      el.classList.toggle("unknown", v === null);
      const said = v === null ? "" : x.how_sure ?? "";
      if (parts.sure[x.quantity].textContent !== said) parts.sure[x.quantity].textContent = said;
      parts.sure[x.quantity].className = `sure ${x.certainty ?? ""}`;
    }
  }
}
function roomList() {
  parts = {};
  return h("div", { class: "card list" }, home.rooms.map((r) => {
    const p = parts[r.zone_id] = { mark: h("span"), numbers: h("b"), text: h("small") };
    return h("button", { type: "button", onclick: () => open("rooms", r.zone_id) },
      p.mark, h("span", { class: "what" }, h("b", {}, r.label), p.text), p.numbers, icon("next"));
  }));
}
function roomPage(room) {
  parts = { summary: h("p"), gas: h("p"), traces: {}, sure: {}, set: room.climate ? rowsFor([room]) : null,
    switches: room.switches.length ? switchRows(settable([room]), live) : null };
  queueMicrotask(drawTraces);
  return [
    h("div", { class: "card" }, parts.summary),
    parts.set || parts.switches ? h("div", { class: "card list" }, parts.set?.el, parts.switches?.el)
      : h("div", { class: "card" }, h("div", { class: "page-top" }, sign("air"), h("p", {}, "Nothing in this room can be set from this screen."))),
    room.readings.map((x) => {
      const value = parts[x.quantity] = h("span", { class: "value" });
      const trace = x.quantity === TEMP || x.quantity === RH ? parts.traces[x.quantity] = h("div") : null;
      const sure = parts.sure[x.quantity] = h("small");
      return h("div", { class: "card measure" }, h("div", { class: "top" }, sign(ICON[x.quantity] ?? "reading"), h("h2", {}, x.label), value), sure, trace);
    }),
    h("div", { class: "card" }, h("div", { class: "page-top" }, sign("gas"), parts.gas)),
    h("div", { class: "card" }, h("h2", {}, `How does the ${room.label.toLowerCase()} feel?`), feelButtons()),
    h("button", { type: "button", class: "pill", style: "justify-self:start;background:var(--card)", onclick: () => toManager({ zone_id: room.zone_id }) }, icon("mail"), "Tell the manager about this room"),
  ];
}
function drawTraces() {
  const room = here();
  if (!room || !past || !parts.traces) return;
  for (const [q, box] of Object.entries(parts.traces)) {
    const range = q === TEMP ? [home.range.temp_min_c, home.range.temp_max_c] : [home.range.rh_min_pct, home.range.rh_max_pct];
    put(box, trace(past.rooms[room.zone_id]?.[q] ?? [], past.step_s, range, q === TEMP ? "°" : "%", (v) => show(room, q, v)));
  }
}

// The time chosen as one line. A gap stays a gap. The shaded band is the range the person likes.
function trace(points, step, [from, to], unit, text) {
  const seen = points.filter((v) => v !== null);
  if (seen.length < 2) return h("small", {}, `${SPANS[span][0]} appears here once there are enough readings.`);
  const W = 300, H = 80, pad = Math.max(1, (to - from) * 0.25);
  const lo = Math.min(from, ...seen) - pad, hi = Math.max(to, ...seen) + pad;
  const x = (i) => (i / (points.length - 1)) * W, y = (v) => H - ((v - lo) / (hi - lo)) * H;
  let d = "", pen = false;
  points.forEach((v, i) => { if (v === null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`; pen = true; });
  const cross = s("line", { class: "cross", y1: 0, y2: H, visibility: "hidden" });
  const svg = s("svg", { viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", role: "img",
    "aria-label": `${SPANS[span][0]}, from ${text(Math.min(...seen))} to ${text(Math.max(...seen))}.` },
    s("rect", { class: "band", x: 0, width: W, y: y(to), height: y(from) - y(to) }), s("path", { class: "line", d }), cross);
  const rest = `Shaded: the range you like, ${from}${unit} to ${to}${unit}`;
  const out = h("output", {}, rest);
  const box = h("div", { class: "trace" }, svg, h("div", { class: "ends" }, h("span", {}, SPANS[span][1]), h("span", {}, "Now")), out);
  out.classList.add("rest");
  svg.addEventListener("pointermove", (e) => {
    const r = svg.getBoundingClientRect(), i = Math.max(0, Math.min(points.length - 1, Math.round(((e.clientX - r.left) / r.width) * (points.length - 1))));
    cross.setAttribute("x1", x(i)); cross.setAttribute("x2", x(i)); cross.setAttribute("visibility", "visible");
    out.classList.remove("rest");
    out.textContent = `${points[i] === null ? "Not known" : text(points[i])}, ${ago((points.length - 1 - i) * step).toLowerCase()}`;
  });
  svg.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); out.classList.add("rest"); out.textContent = rest; });
  return box;
}

/* ------------------------------------------------------------------ status and alerts */
function drawWatch() {
  const state = live() ? health.gas_monitoring : "unavailable";
  $("watch").className = state;
  redraw("watch", state, () => [icon(state === "watching" ? "shield" : "shield_off"),
    h("span", {}, { watching: "Gas monitoring is on", unavailable: "Gas monitoring is not available", not_installed: "No gas sensor installed" }[state])]);
  $("lost").hidden = live();
  const text = lost
    ? "This screen has lost contact with the system. I cannot show how your rooms are."
    : "The sensors have stopped. Nothing is being measured, and gas is not being watched.";
  if ($("lost").textContent !== text) $("lost").textContent = text;
  $("photo").hidden = health.photos === "off";
  $("speak").hidden = health.voice !== "on";
  $("online").hidden = !health.hosted;
}

const sentences = (text) => text.split(/(?<=\.)\s+(?=[A-Z])/);
const stepList = (steps) => h("ol", { class: "steps" }, steps.map((x) => h("li", {}, x)));
// The fixed safety text, word for word, with what to do set out as steps.
function urgent(text) {
  const all = sentences(text), first = Math.max(0, all.findIndex((x) => /^(Do not|If anyone)/.test(x)));
  return h("div", { class: "urgent" }, first > 0 && h("p", {}, all.slice(0, first).join(" ")), stepList(all.slice(first)));
}

function drawHazard() {
  const alert = home.alerts.find((a) => a.active && !a.seen) ?? home.alerts.find((a) => !a.active && !a.seen);
  const a = alert ?? home.alerts.find((x) => x.active && x.seen);
  $("hazard").hidden = !a;
  if (!a || !$("hazard").firstChild) drawn.delete("hazard");       // a red screen without its words is never allowed
  if (!a) return;
  if (dark.on) { wake(); return; }         // it draws again, with the page behind it back on
  const before = drawn.get("hazard");
  redraw("hazard", a, () => {              // redrawing every second would make a screen reader start again
    const [title, ...steps] = sentences(a.text);
    if (steps[0]?.startsWith("Gas type")) steps.shift();
    return [
      sign("warning"),
      h("h1", {}, a.active ? `${title} Gas type unknown.` : "The gas sensor has gone quiet again"),
      a.active && stepList(steps),
      h("p", {}, a.active ? `Started at ${clockTime(a.raised_utc)}.`
        : `It reacted from ${clockTime(a.raised_utc)} to ${clockTime(a.cleared_utc)}. This does not mean the room is safe. ${a.text}`),
      a.seen ? h("p", {}, "You have seen this. The sensor is still reacting.")
        : h("button", { type: "button", class: "pill", onclick: () => api(`api/home/alerts/${a.id}/ack`, { method: "POST" }).then(() => done("Noted that you have seen this alert."), () => toast("That was not saved. Please try again.")) }, "I have seen this"),
    ];
  });
  if (drawn.get("hazard") !== before) { closePopups(); $("hazard").querySelector("button")?.focus(); }
}

/* ------------------------------------------------------------------ live data */
let stopListening = () => {};
function connect() {
  stopListening();
  const calm = dark.on, source = new EventSource(calm ? "api/home/stream?calm=true" : "api/home/stream");
  let heard = Date.now();
  source.addEventListener("beat", () => { heard = Date.now(); if (lost) { lost = false; draw(); } });
  source.addEventListener("state", (e) => {
    heard = Date.now();
    const data = JSON.parse(e.data);
    // Demo and Live are two different sets of rooms, so the page starts again when the manager changes it.
    if (health?.mode && data.health.mode !== health.mode) { location.reload(); return; }
    health = data.health;
    if (!data.state) { starting(); return; }
    lost = false;
    home = data.state;
    draw();
    if (home.latest_event_ask !== lastEvent) {
      const first = lastEvent === null;
      lastEvent = home.latest_event_ask;
      if (!first && lastEvent) notice(lastEvent);
    }
    lastEvent ??= 0;
  });
  // The stream sends something every second (every 10 seconds to the black screen), so silence
  // means the link is gone even without an error.
  const check = setInterval(async () => {
    if (Date.now() - heard < (calm ? 25000 : 6000)) return;
    if (!lost) { lost = true; draw(); }
    if (source.readyState !== EventSource.CLOSED) return;
    stopListening();
    if (await connected()) connect();
  }, calm ? 5000 : 1000);
  stopListening = () => { clearInterval(check); source.close(); };
}

/* ------------------------------------------------------------------ whose screen this is */
// With several homes, a screen shows the one it was connected to. Without that it shows nothing.
async function connected() {
  let session;
  try { session = await api("api/session"); } catch { return true; }       // no contact: try the stream again
  $("pair").hidden = Boolean(session.home);
  if (session.home) return true;
  if (dark.on) wake(false);
  stopListening();
  $("code").focus();
  return false;
}
$("pair").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const { home: name } = await api("api/pair", { method: "POST", json: { code: $("code").value } });
    $("code").value = "";
    $("pair-says").textContent = "";
    $("pair").hidden = true;
    done(`This screen now shows ${name}.`);
    connect();
  } catch (err) { $("pair-says").textContent = err.status === 422 ? "The code has six digits." : err.message; }
});
function starting() {
  $("lost").hidden = false;
  $("lost").textContent = health.mode === "kit" || health.mode === "full"
    ? "This home shows its virtual board, and the board has not sent anything yet. Open the board in its own window and press play."
    : health.mode === "live" && health.modes.length > 1
    ? "This home uses real sensors, and none has answered yet. This screen fills in by itself when one does."
    : "The sensors have not started yet. This screen fills in by itself when they do.";
}
// Something changed without anybody asking. It waits on the first page, and never takes the screen
// away from a person who is reading something else.
async function notice(id) {
  try {
    const a = await api(`api/home/ask/${id}`);
    if (lastEvent !== id) return;
    const first = noticed?.ask_id !== id;
    noticed = a;
    draw();
    if (first && tab !== "home") toast(`I noticed something. ${stop(a.question)}`);
    if (a.pending) setTimeout(() => notice(id), 1500);
  } catch { /* the room card says the same */ }
}

/* ------------------------------------------------------------------ the map */
$("recentre").append(icon("reset"));
$("recentre").addEventListener("click", () => scene?.show(view));
$("plan").addEventListener("click", () => {
  scene.flat = !scene.flat;
  $("plan").textContent = scene.flat ? "3D" : "2D";
  $("plan").setAttribute("aria-label", scene.flat ? "Show in 3D" : "Show as a floor plan");
  scene.show(view);
});

/* ------------------------------------------------------------------ look back */
const NOW = 59;
// The average of the rooms on show: one room, or the whole home. The last point is this moment.
function warmth(step) {
  const all = step === NOW ? valuesNow() : valuesThen(step);
  const seen = home.rooms.filter((r) => !here() || r === here()).map((r) => all[r.zone_id].temperature).filter((t) => t !== null);
  return seen.length ? seen.reduce((a, b) => a + b, 0) / seen.length : null;
}
// Green in the middle of the range the person likes, full blue or orange 3 degrees past its edge.
function tint(t) {
  if (t === null) return "var(--inset)";
  const { temp_min_c: low, temp_max_c: high } = home.range, off = t - (low + high) / 2;
  const share = Math.min(1, Math.abs(off) / ((high - low) / 2 + 3));
  return `color-mix(in srgb, var(--${off > 0 ? "warm" : "cold"}) ${Math.round(share * 100)}%, var(--right))`;
}
function ago(seconds) {
  const min = Math.round(seconds / 60), hours = Math.round(min / 60), days = Math.round(min / 1440);
  return !min ? "Now" : min < 60 ? `${min} min ago` : min < 2880 ? `${hours} hour${hours > 1 ? "s" : ""} ago` : `${days} days ago`;
}
const SPANS = { 3600: ["The last hour", "1 hour ago"], 86400: ["The last day", "1 day ago"], 604800: ["The last week", "1 week ago"] };
function drawHour() {
  if (live() && back === null && Date.now() - pastAt > 60000) {
    pastAt = Date.now();
    const asked = span;
    api(`api/home/history?window_s=${asked}`).then((d) => {
      if (asked !== span) return;        // another time was chosen meanwhile
      if (back === null) past = d;
      $("span").hidden = d.longest_s <= 3600;
      drawHour();
      drawTraces();
    }).catch(() => {});
  }
  if (!past) return;
  const hour = Array.from({ length: NOW + 1 }, (_, n) => warmth(n));
  const first = Math.max(0, Math.min(NOW - 1, hour.findIndex((t) => t !== null)));
  $("back").style.setProperty("--hour", `linear-gradient(90deg, ${hour.slice(first).map(tint).join(", ")})`);
  // Right after a start there is no whole hour yet. The bar then covers the time we do know.
  $("back").min = first;
  const at = back ?? NOW, t = hour[at], degrees = t === null ? "not known" : show(here() ?? home.rooms[0], TEMP, t);
  $("back").value = at;
  $("when").textContent = `${ago((NOW - at) * past.step_s)}, ${degrees}`;
  $("back").setAttribute("aria-valuetext", $("when").textContent);
}
$("span").addEventListener("change", () => {
  span = Number($("span").value);
  back = past = null;
  pastAt = 0;
  draw();
});
$("back").addEventListener("input", () => {
  const step = Number($("back").value);
  back = past && step !== NOW ? step : null;
  draw();
});

/* ------------------------------------------------------------------ asking */
const FEEL = [["Too hot", "I feel too hot", "hot"], ["Too cold", "I feel too cold", "cold"], ["Stuffy", "It feels stuffy", "stuffy"],
  ["Damp", "The air feels damp", "damp"], ["Dry", "The air feels too dry", "dry"]];
const ASK = ["How is my home?", "What should I do?", "Is it getting warmer?", "Is there a gas leak?", "What is the CO₂ level?"];
const feelButtons = () => h("div", { class: "feel" }, FEEL.map(([label, q, name]) =>
  h("button", { type: "button", onclick: () => ask(inRoom(q)) }, sign(name), label)));
document.querySelector("#tab-home .feel").replaceWith(feelButtons());
$("questions").replaceChildren(...ASK.map((q) => h("button", { type: "button", class: "pill", onclick: () => ask(q) }, q)));
$("photo").append(icon("camera"));
$("send").append(icon("send"));
$("smell").append(icon("warning"), "I smell gas or smoke");
const talk = voice({ button: $("speak"), note: $("speak-note"), path: () => "api/home/voice", ask: (q) => ask(q),
  check: (q) => { $("question").value = q; $("question").focus(); $("question").setSelectionRange(0, 0); } });
$("smell").addEventListener("click", () => { talk.cancel(); ask("I smell gas or smoke"); });
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
  talk.cancel();
  const q = $("question").value.trim();
  if (q) { $("question").value = ""; ask(q); }
});

async function ask(question, snapshot_id = null) {
  const after = openAsk;                 // so "And the bedroom?" is understood
  if (tab !== "ask") open("ask");
  try {
    showAnswer(await api("api/home/ask", { method: "POST", json: { question, snapshot_id, after } }), true, true);
  } catch {
    sorry(question, "I could not answer that just now. Please try again in a moment.");
  }
}
function sorry(question, text) {
  openAsk = null;
  answerPage([h("h2", { class: "asked" }, question), h("div", { class: "card" }, h("p", {}, text)), clear()]);
}
function answerPage(content, urgent = false) {
  $("hello").hidden = true;
  $("answer").hidden = false;
  $("questions").hidden = $("more").hidden = urgent;
  document.body.toggleAttribute("data-urgent", urgent);
  put($("answer"), content);
}
function forget() {
  openAsk = null;
  answerRows = [];
  document.body.removeAttribute("data-urgent");
  $("answer").replaceChildren();
  $("answer").hidden = true;
  $("hello").hidden = $("questions").hidden = $("more").hidden = false;
}
const clear = () => h("button", { type: "button", class: "pill", style: "justify-self:start", onclick: forget }, "Clear this answer");

const claim = (c) => h("li", {}, sign(...CLAIM_SIGN[c.type]),
  h("span", { class: "words" }, c.text), c.how_sure && h("small", { class: `sure ${c.certainty}` }, c.how_sure), c.note && h("small", {}, c.note), c.caveats.length > 0 && h("small", {}, c.caveats.join(" ")),
  h("details", {}, h("summary", {}, "How do you know?"), c.basis.join(" ")));

// Words about cooling or heating come with the buttons for it, because an answer cannot press them.
const ABOUT_SETTING = /\b(set|turn|switch|lower|raise|cooler|warmer|air condition\w*|heat\w*|cool\w*)\b/i;
function setHere(a, ideas) {
  const can = home?.rooms.filter((r) => r.climate) ?? [];
  answerRows = [];
  if (a.urgent || a.gas_alert_active || !can.length || !(ideas.some((c) => ABOUT_SETTING.test(c.text)) || /\b(set|turn|switch|make|lower|raise)\b/i.test(a.question))) return null;
  answerRows = [rowsFor(can)];
  return h("div", { class: "card" }, h("h3", { class: "quiet" }, a.offers.length ? "Or set it yourself" : "Set the temperature"), h("div", { class: "list", style: "padding:0" }, answerRows[0].el));
}

// What the copilot offers to do. Nothing happens before somebody presses Yes, and the server checks it again then.
const refused = new Set();
function offers(a) {
  if (a.urgent || home?.alerts.some((x) => x.active)) return null;
  const left = a.offers.filter((o) => !refused.has(`${a.ask_id} ${o.key}`));
  if (!left.length && !a.allowed.length) return null;
  return h("div", { class: "card", "aria-live": "polite" },
    a.allowed.map((text) => h("p", { class: "page-top" }, sign("check", "right"), text)),
    left.map((o) => {
      const says = h("small", {}, o.why), box = h("div", { class: "offer" }, h("h3", {}, o.ask), says);
      const yes = h("button", { type: "button", class: "pill dark", onclick: async () => {
        yes.disabled = no.disabled = true;
        try {
          const { done: says_ } = await api(`api/home/ask/${a.ask_id}/allow`, { method: "POST", json: { key: o.key } });
          box.replaceChildren(h("p", { class: "page-top" }, sign("check", "right"), says_));
          done(says_);
        } catch (e) { yes.disabled = no.disabled = false; says.textContent = e.message; }
      } }, icon("check"), "Yes, do it");
      const no = h("button", { type: "button", class: "pill", onclick: () => {
        refused.add(`${a.ask_id} ${o.key}`);
        box.replaceChildren(h("p", { class: "quiet" }, "All right. Nothing was changed."));
        done("All right. Nothing was changed.");
      } }, "No");
      box.append(h("div", { class: "yes-no" }, yes, no));
      return box;
    }));
}

function showAnswer(a, asked = false, fresh = false) {
  if (fresh && a.allowed.length && !a.urgent) done(a.allowed.join(" "));      // with Auto on, it was done without asking
  if (!asked && openAsk !== a.ask_id) return;        // closed before the fuller answer came
  openAsk = a.ask_id;
  const own = a.trigger !== "event", ideas = a.claims.filter((c) => c.type === "recommendation"), facts = a.claims.filter((c) => c.type !== "recommendation");
  const advice = ideas.length > 0 && (!own || /should i|can i|feel/i.test(a.question));    // then the answer comes before the reasons
  const part = (title, list) => list.length > 0 && h("div", { class: "card answer-card" }, ideas.length > 0 && h("h3", {}, title), h("ul", { class: "said" }, list.map(claim)));
  answerPage([
    h("h2", { class: own ? "asked" : "asked event" }, own ? a.question : `I noticed something. ${stop(a.question)}`),
    a.urgent && urgent(a.urgent),
    ...(a.notices ?? []).map((x) => h("p", { class: "notice-box" }, x)),
    a.urgent && a.manager_told && h("p", { class: "quiet" }, "The building manager can see this report. Do not wait for a reply."),
    ...(advice ? [part("What you can do", ideas), part("What I know", facts)] : [part("What I know", facts), part("What you can do", ideas)]),
    offers(a),
    setHere(a, ideas),
    a.pending && h("p", { class: "quiet" }, "Working on a fuller answer."),
    clear(),
  ], Boolean(a.urgent));
  if (asked) { $("answer").focus({ preventScroll: true }); $("answer").scrollIntoView({ block: "start" }); }
  if (a.pending) setTimeout(() => openAsk === a.ask_id && api(`api/home/ask/${a.ask_id}`).then((x) => showAnswer(x)).catch(() => {}), 1000);
}

/* ------------------------------------------------------------------ photos */
$("photo").addEventListener("click", () => {
  if (health.photos !== "ask_first") { $("photo-file").click(); return; }
  $("service").textContent = health.provider;
  $("consent").showModal();
});
$("consent").addEventListener("click", (e) => {
  if (!e.target.value) return;
  $("consent").close();
  if (e.target.value === "yes") $("photo-file").click();
});
$("photo-file").addEventListener("change", async () => {
  const file = $("photo-file").files[0];
  $("photo-file").value = "";
  if (!file) return;
  try {
    const { snapshot_id } = await api("api/snapshots?agreed=true", { method: "POST", body: file });
    await ask("What do you see in this photo, and how is my home?", snapshot_id);
  } catch (e) {
    sorry("Ask about a photo", `The photo was not used. ${e.message}`);
  }
});

/* ------------------------------------------------------------------ menu */
const NAMES = { ac: "Air conditioner" };
const equipmentName = (e) => NAMES[e] ?? e[0].toUpperCase() + e.slice(1).replaceAll("_", " ");
let toWrite = {};
function toManager(start = {}) { toWrite = start; page = "manager"; if (tab === "menu") drawMenu(); else open("menu"); }
const writePage = () => { const start = toWrite; toWrite = {}; return managerPage({ rooms: home?.rooms ?? [], start }); };
const PAGES = { manager: ["mail", "Tell the manager", writePage], range: ["range", "The range I like", rangePage], auto: ["power", "Ask me, or Auto", autoPage], have: ["plug", "What I have at home", havePage], electricity: ["chart", "Electricity", electricityPage],
  limits: ["question", "What cannot be known", limitsPage], about: ["info", "About this screen", aboutPage] };

async function drawMenu() {
  const wanted = page, box = $("tab-menu");
  try {
    if (!wanted) {
      const { profile: p, auto } = await api("api/profile");
      const now = { manager: home?.unread ? "There is something new to read" : "Ask for help, or report a problem", range: `${p.temp_min_c}° to ${p.temp_max_c}°, ${p.rh_min_pct}% to ${p.rh_max_pct}% humidity`,
        auto: auto ? "Auto is on. I keep each room in your range" : "I ask you each time",
        have: p.equipment.map(equipmentName).join(", ") || "Nothing chosen", electricity: "What you used, what is likely next, and what stays on", limits: "What no sensor here can measure, and where the building has cameras or microphones, if any", about: "What this screen does and does not do" };
      if (tab !== "menu" || page) return;
      put(box, h("div", { class: "card list" }, Object.entries(PAGES).filter(([id]) => id !== "electricity" || home?.electricity).map(([id, [name, title]]) =>
        h("button", { type: "button", onclick: () => { page = id; drawMenu(); } }, sign(name), h("span", { class: "what" }, h("b", {}, title), h("small", {}, now[id])), icon("next")))));
      return;
    }
    const [, title, build] = PAGES[wanted], content = await build();
    if (page !== wanted) return;
    put(box, h("div", { class: "page-top" },
      h("button", { type: "button", class: "circle", "aria-label": "Back to the menu", onclick: () => { page = null; drawMenu(); } }, icon("back")), h("h2", {}, title)), content);
    box.querySelector("button").focus({ preventScroll: true });
  } catch {
    put(box, h("div", { class: "card" }, h("p", {}, "This page could not be loaded. Please try again in a moment.")));
  }
}

const save = (p, says) => api("api/profile", { method: "PUT", json: p }).then(() => done(says), () => toast("That was not saved. Please try again."));

async function rangePage() {
  const { profile: p } = await api("api/profile");
  const outs = {};
  // "From" can never pass "to", so there is nothing to get wrong and nothing to save.
  const step = (name, label, unit, by, low, high) => {
    outs[name] = h("output", {}, `${p[name]}${unit}`);
    const move = (d) => () => {
      const next = p[name] + d;
      if (next < low() || next > high()) return;
      p[name] = next;
      outs[name].textContent = `${next}${unit}`;
      save(p, `Saved. ${name.startsWith("temp") ? "Temperature" : name.startsWith("rh") ? "Humidity" : "CO₂"} ${label.toLowerCase()} ${next}${unit}.`);
    };
    return h("div", { class: "step" }, h("span", { class: "what" }, h("b", {}, label)),
      h("button", { type: "button", class: "circle", "aria-label": `${label}: less`, onclick: move(-by) }, "−"), outs[name],
      h("button", { type: "button", class: "circle", "aria-label": `${label}: more`, onclick: move(by) }, "+"));
  };
  return [
    h("h3", { class: "group" }, "Temperature"),
    h("div", { class: "card list" }, step("temp_min_c", "From", "°", 1, () => 5, () => p.temp_max_c - 1), step("temp_max_c", "To", "°", 1, () => p.temp_min_c + 1, () => 40)),
    h("h3", { class: "group" }, "Humidity"),
    h("div", { class: "card list" }, step("rh_min_pct", "From", "%", 5, () => 0, () => p.rh_max_pct - 5), step("rh_max_pct", "To", "%", 5, () => p.rh_min_pct + 5, () => 100)),
    home?.rooms.some((r) => r.readings.some((x) => x.quantity === "co2")) && [
      h("h3", { class: "group" }, "Carbon dioxide (CO₂)"),
      h("div", { class: "card list" }, step("co2_max_ppm", "Up to", " ppm", 100, () => 600, () => 2000))],
    h("button", { type: "button", class: "pill", style: "justify-self:start;background:var(--card)", onclick: () => { page = "auto"; drawMenu(); } }, icon("power"), "Keep this range by itself"),
    h("p", { class: "quiet" }, "This is your own choice, not a health standard. I use it to say if a room is too warm, too cold, too damp or too dry for you."),
  ];
}
async function autoPage() {
  const [{ profile: p, auto }, plans] = await Promise.all([api("api/profile"), api("api/home/ahead")]);
  const can = home?.rooms.filter((r) => r.climate || r.switches.length) ?? [];
  const names = [...new Set(can.flatMap((r) => [r.climate?.label, ...r.switches.map((w) => w.label)]).filter(Boolean))];
  const choice = (on, title, text) => h("label", {}, h("span", { class: "what" }, h("b", {}, title), h("small", {}, text)),
    h("input", { type: "radio", name: "auto", checked: auto === on, onchange: async () => {
      try { await api("api/home/auto", { method: "PUT", json: { on } }); done(on ? "Auto is on. I keep your range without asking." : "Auto is off. I will ask you each time."); }
      catch { toast("That was not saved. Please try again."); drawMenu(); }
    } }));
  return [
    h("div", { class: "card list" },
      choice(false, "Ask me", "I suggest something, and nothing happens before you say yes."),
      choice(true, "Auto", `I keep each room at ${p.temp_min_c}° to ${p.temp_max_c}° and ${p.rh_min_pct}% to ${p.rh_max_pct}% humidity, without asking for permission.`)),
    h("button", { type: "button", class: "pill", style: "justify-self:start;background:var(--card)", onclick: () => { page = "range"; drawMenu(); } }, icon("range"), "Change the range"),
    h("div", { class: "card" }, h("h3", {}, "What Auto does"), h("ul", { class: "plain" },
      h("li", {}, names.length ? `It uses what is connected here: ${names.join(", ")}.` : "Nothing in this home can be set from here, so Auto has nothing to use."),
      h("li", {}, "If you ask me for something inside your range, or say how you feel, I do it at once. For a temperature outside your range, or to switch something off, I still ask."),
      h("li", {}, "It waits when a sensor may be wrong, unless your room is outside your range in any case."),
      h("li", {}, "What you set by hand counts more, for two hours in that room."),
      h("li", {}, "It switches nothing while gas or smoke is suspected."),
      plans.length > 0 && h("li", {}, `It plans the next day for the ${plans.map((x) => x.label).join(" and the ")}, and does not plan to leave your range for a lower price.`),
      h("li", {}, "You can turn it off here at any time."))),
    auto && plans.map((x) => h("div", { class: "card" }, dayPlan(x))),
  ];
}
async function electricityPage() {
  const { meters } = await api("api/home/electricity");
  return [meters.map((m) => h("div", { class: "card" }, electricity(m))),
    h("p", { class: "quiet" }, "Only this screen shows these numbers, because they tell when somebody is at home. The manager sees no more than that the meter works.")];
}
async function havePage() {
  const { profile: p, equipment_choices } = await api("api/profile");
  return [
    h("p", { class: "quiet" }, "I only suggest things you have."),
    h("div", { class: "card list" }, equipment_choices.map((e) => h("label", {}, h("span", { class: "what" }, h("b", {}, equipmentName(e))),
      h("input", { type: "checkbox", role: "switch", class: "switch", checked: p.equipment.includes(e), onchange: (ev) => {
        p.equipment = ev.currentTarget.checked ? [...p.equipment, e] : p.equipment.filter((x) => x !== e);
        save(p, `Saved. ${equipmentName(e)}: ${ev.currentTarget.checked ? "you have it" : "you do not have it"}.`);
      } })))),
  ];
}
async function limitsPage() {
  const [list, cameras, mics] = await Promise.all([api("api/home/limits"), api("api/home/cameras"), api("api/home/microphones")]);
  return [h("p", { class: "quiet" }, "If you ask about one of these, I will say that I do not know."),
    h("div", { class: "card list" }, list.map((x) => h("div", {}, sign("", "unknown"), h("span", { class: "what" }, h("b", {}, x.label), h("small", {}, x.reason))))),
    cameras.length > 0 && h("div", { class: "card" }, h("h3", {}, "Cameras in this building"), cameras.map((c) => h("p", {}, `${c.where}: ${c.on ? "on" : "off"}.${c.recording ? " It plays a recording." : ""}`)),
      h("p", { class: "quiet" }, "They are only in shared places, never in a home. They notice when a place stays changed. They do not recognise people, and pictures are kept only when nobody seems to be in them.")),
    mics.length > 0 && h("div", { class: "card" }, h("h3", {}, "Microphones in this building"), mics.map((m) => h("p", {}, `${m.where}, beside the ${m.machine}: ${m.on ? "on" : "off"}.${m.recording ? " It plays a recording." : ""}`)),
      h("p", { class: "quiet" }, "They are only beside machines in shared places, never in a home. They notice when a machine sounds different. No sound is stored, and nobody can hear what was said there."))];
}
function aboutPage() {
  return h("div", { class: "card" },
    h("p", {}, "I watch the temperature, the humidity and the gas sensors in your rooms, and I answer questions from what they measured."),
    h("p", {}, "I am a prototype to support decisions, not a certified gas alarm. No alert does not mean the room is safe. If you smell gas, leave first."),
    h("p", {}, "I change the temperature or a fan only when you say yes, or by myself when you have turned on Auto. While gas or smoke is suspected, nothing here switches anything."),
    h("p", {}, "After two minutes this screen goes dark to save energy. Touch it to bring it back."),
    h("p", {}, health?.hosted ? `Answers are written with ${health.provider}, an online service outside your home. Do not type private things.`
      : "Your questions stay on this system. The manager can see how many there were, not what they said."),
    h("p", {}, "The manager can see what you send with Tell the manager, reports of a gas or smoke smell, your sensors' readings and the temperature you set."));
}

/* ------------------------------------------------------------------ start */
const dark = new OffScreen($("off"), { roomIcon, mood, onWake: () => wake(), onManager: () => { wake(); toManager({ zone_id: dark.room?.zone_id }); },
  onSmell: () => { wake(); ask("I smell gas or smoke"); } });

function sleep() {
  forget();
  page = null;
  $("question").value = "";
  closePopups();
  back = null;
  open("home");
  scene?.rest(true);
  document.body.toggleAttribute("data-off", true);
  dark.show();
  draw();
  if (home) connect();                 // to the calm stream, which speaks only when something changed
}
function wake(listen = true) {
  dark.hide();
  document.body.removeAttribute("data-off");
  scene?.rest(false);
  awake();
  draw();
  if (listen) connect();
}
$("sleep").append(icon("power"));
$("sleep").addEventListener("click", sleep);

let idle;
function awake() {
  clearTimeout(idle);
  idle = setTimeout(() => {
    // Safety steps stay until a person closes them, and so does a screen that waits for its code.
    if (dark.on || !$("hazard").hidden || !$("pair").hidden || document.body.hasAttribute("data-urgent")) { awake(); return; }
    sleep();
  }, IDLE_MS);
}
for (const e of ["pointerdown", "keydown", "input"]) addEventListener(e, awake, { passive: true });
awake();
for (const [name, colour] of Object.entries(AIR)) document.documentElement.style.setProperty(`--${name}`, `#${colour.toString(16).padStart(6, "0")}`);
try {
  scene = new HomeScene($("scene"), { onPick: pick, onMove: placeLabels });
} catch {
  $("flat").hidden = false;           // no WebGL: the cards already say everything the picture does
  for (const id of ["labels", "map-buttons", "time", "key"]) $(id).hidden = true;
}
open("home");
if (await connected()) {
  connect();
  if (location.hash === "#off") sleep();         // for a wall screen that should start dark
}
