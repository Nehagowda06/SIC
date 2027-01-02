import { ago, api, clockTime, h, put, withUnit } from "../shared/dom.js";
import { barButtons, closePopups, done, icon, prototype, sign, toast } from "../shared/ui.js";
import { climatePlot, lineChart, runChart, shortUnit, sparkline, zoneColour } from "./charts.js";
import { answerView, flagLabel } from "./answers.js";
import { ENGINEER, fillSensors, sensorRows } from "./engineer.js";
import { BUILDING, drawHomes, drawModes, messagesChanged, modePill, setUp } from "./building.js";
import { loadLive, UPKEEP, setUpkeep } from "./upkeep.js";
import { WORK, setWork } from "./work.js";
import { MANUALS } from "./manuals.js";
import { PLANS } from "./plans.js";
import { CAMERAS } from "./cameras.js";
import { SOUNDS } from "./sounds.js";
import { at, choose, homeId, withHome } from "./here.js";
import { voice } from "../shared/voice.js";

const $ = (id) => document.getElementById(id);
let state = null, health = null, building = null, profile = null, overview = null, series = {}, lastEventAsk = null, streamUp = false, source = null;

/* ---------------------------------------------------------------- signing in */
async function start() {
  const s = await api("api/session");
  $("signin").hidden = s.signed_in;
  $("app").hidden = !s.signed_in;
  if (!s.signed_in) {
    $("demo-says").hidden = !s.demo_passcode;
    $("demo-says").textContent = `This is an open demo. The passcode is ${s.demo_passcode}`;
    $("where-passcode").hidden = $("to-monitor").hidden = Boolean(s.demo_passcode);
    source?.close();
    if (sessionStorage.getItem("signed-out")) done("You are signed out."); else toast("");
    sessionStorage.removeItem("signed-out");
    $("signin-error").textContent = s.passcode_set ? "" : "No passcode is set yet. Put COPILOT_PASSCODE in the .env file and restart.";
    $("passcode").focus();
    return;
  }
  building = await api("api/building");
  if (!building.homes.some((x) => x.home_id === homeId())) choose(building.homes[0].home_id);
  $("name").textContent = several() ? building.name : "Building dashboard";
  connect();
  route();
  setTimeout(() => refresh().catch(() => {}), 1200);
}
$("signin").querySelector("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await api("api/session", { method: "POST", json: { passcode: $("passcode").value } });
    $("passcode").value = "";
    await start();
    done("You are signed in.");
  } catch (err) { $("signin-error").textContent = err.message; }
});
$("signout").addEventListener("click", async () => {
  try { await api("api/session", { method: "DELETE" }); sessionStorage.setItem("signed-out", "1"); } catch { /* the page then still shows that you are signed in */ }
  location.reload();
});

/* ---------------------------------------------------------------- pages */
// A page: [name, icon, what it is for, what to load]. `menu` is the entry of the side menu it belongs to, and pages with
// the same `menu` that are about one home are tabs of each other. So the menu stays short.
const several = () => building.homes.length > 1;
const page = ([title, icon_, about, load], role, menu, tab = null) => ({ title, icon: icon_, about, load, role, menu, tab });
const PAGES = {
  homes: page(BUILDING.homes, "manager", "homes"),
  overview: page(["Home", "home", "", loadOverview], "manager", "homes", "Now"),
  alerts: page(["Home", "home", "What happened, when, and who has seen it.", loadAlerts], "manager", "homes", "Alerts and changes"),
  messages: page(BUILDING.messages, "manager", "messages"),
  modes: page(BUILDING.modes, "manager", "modes"),
  screens: page(BUILDING.screens, "manager", "screens"),
  faults: page(UPKEEP.faults, "engineer", "faults"),
  work: page(WORK, "engineer", "work"),
  health: page(UPKEEP.health, "engineer", "health"),
  sensors: page(ENGINEER.sensors, "engineer", "health", ""),
  trends: page(["Trends", "chart", "Every sensor of this home over time, and when its equipment ran. Point at a graph to read it.", loadGraphs], "engineer", "trends", ""),
  equipment: page(UPKEEP.equipment, "engineer", "equipment"),
  manuals: page(MANUALS, "engineer", "manuals"),
  plans: page(PLANS, "engineer", "plans"),
  cameras: page(CAMERAS, "engineer", "cameras"),
  sounds: page(SOUNDS, "engineer", "sounds"),
  answers: page(ENGINEER.answers, "engineer", "answers", "How answers were made"),
  compare: page(ENGINEER.compare, "engineer", "answers", "With and without our checks"),
  system: page(UPKEEP.system, "engineer", "system"),
};
const ROLES = { manager: "Manager", engineer: "Engineer" };
// With a single home the page about every home would only repeat it.
const shown = (id) => (!several() && id === "homes" ? "overview" : !several() && id === "health" ? "sensors" : id);
const menuOf = (role) => Object.entries(PAGES).filter(([id, p]) => p.role === role && p.menu === id);
function openHome(id, page = "overview") {
  if (id !== homeId()) {
    choose(id);
    forget();
    connect();
  }
  if (location.hash === `#${page}`) route(); else location.hash = page;
}
// What is on these pages belongs to another home, or to its other side.
function forget() {
  state = health = null;
  series = {}; lastEventAsk = null; attentionKey = roomsKey = "";
  graphsAt = 0;
  put($("graph-list"));
  rows.clear();
  put($("answers"));
}
setUp({ openHome, fail: (e) => showError(e) });
setUpkeep({ openHome, fail: (e) => showError(e) });
setWork({ fail: (e) => showError(e) });

function drawSide(id) {
  const menu = menuOf(PAGES[id].role);
  put($("side"), menu.map(([to, p]) => h("a", { href: `#${shown(to)}`, "aria-current": PAGES[id].menu === to ? "page" : null }, icon(p.icon), p.title,
    to === "messages" && newMessages() > 0 && h("i", { class: "badge" }, String(newMessages())))));
  put($("bar"), barButtons(menu.map(([to, p]) => [to, p.title, p.icon]), PAGES[id].menu, (to) => { location.hash = shown(to); }, { messages: newMessages() }));
  const here = $("bar").querySelector("[aria-current]");
  if (here) $("bar").scrollLeft = here.offsetLeft - ($("bar").clientWidth - here.offsetWidth) / 2;
}
const byName = () => [...building.homes].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
const newMessages = () => building.homes.reduce((n, x) => n + x.messages.new, 0);
const current = () => { const id = location.hash.slice(1); return id in PAGES ? shown(id) : shown("homes"); };

// The way back, which home this is, and what it runs on. Only on pages about one home.
function drawPath() {
  const id = current(), p = PAGES[id], home = building.homes.find((x) => x.home_id === homeId());
  if (p.tab === null) { put($("path")); return; }
  const key = JSON.stringify([id, home.home_id, home.mode]);
  if ($("path").dataset.key === key && $("path").childElementCount) return;
  $("path").dataset.key = key;
  put($("path"), several() && p.menu !== id && ["homes", "health"].includes(p.menu) && h("a", { class: "pill", href: `#${p.menu}` }, icon("back"), p.menu === "homes" ? "All homes" : "All sensors"),
    several() && h("label", { class: "which" }, h("span", { class: "sr" }, "Home"), h("select", { onchange: (e) => openHome(e.target.value, id) },
      byName().map((x) => h("option", { value: x.home_id, selected: x.home_id === home.home_id }, x.label)))),
    home.modes.length > 1 && h("a", { class: "mode-link", href: "#modes", title: "Change the mode" }, modePill(home), "Change"));
}

function route() {
  if (!building) return;                 // not signed in yet
  const id = current(), p = PAGES[id], one = p.tab !== null, home = building.homes.find((x) => x.home_id === homeId());
  closePopups();
  document.querySelectorAll("main > section").forEach((s) => { s.hidden = s.id !== `page-${id}`; });
  $("title").textContent = one && p.menu === "homes" ? home.label : p.title;
  $("subtitle").textContent = p.about;
  put($("modes"), Object.entries(ROLES).map(([role, label]) => h("button", { type: "button", "aria-pressed": String(role === p.role),
    onclick: () => { location.hash = shown(menuOf(role)[0][0]); } }, label)));
  const tabs = Object.entries(PAGES).filter(([, x]) => x.menu === p.menu && x.tab);
  $("page-tabs").hidden = !p.tab;
  put($("page-tabs"), p.tab && tabs.map(([to, x]) => h("button", { type: "button", "aria-pressed": String(to === id), onclick: () => { location.hash = to; } }, x.tab)));
  drawPath();
  drawSide(id);
  scrollTo(0, 0);
  if (state) draw();
  p.load?.().catch(showError);
}
addEventListener("hashchange", route);
$("signout").append(icon("leave"), "Sign out");

const notice = toast;
function showError(e) {
  if (e.status === 401) location.reload();     // signed out, or the server was restarted
  else notice(e.message);
}

/* ---------------------------------------------------------------- live data */
function connect() {
  source?.close();
  source = new EventSource(withHome("/api/stream"));
  source.addEventListener("state", (e) => {
    if (!streamUp) { streamUp = true; notice(""); }
    const before = health?.mode;
    ({ health, state, building } = JSON.parse(e.data));
    if (before && before !== health.mode) {        // somebody changed where this home's readings come from
      const now = { health, state };
      forget();
      ({ health, state } = now);
      route();
    }
    if (state) profile = state.range;
    draw();
  });
  source.onerror = () => {
    streamUp = false;
    health = { ...health, edge: "lost", gas_monitoring: "lost" };      // old data must not say that gas is being watched
    if (building) draw();
    notice("This page has lost contact with the system. What you see is old. Alerts on the device itself still work.", true);
    if (source.readyState === EventSource.CLOSED) setTimeout(() => start().catch(() => setTimeout(connect, 3000)), 3000);
  };
}

const WATCH = { lost: "Gas monitoring is not known", watching: "Gas monitoring is on", unavailable: "Gas monitoring is unavailable", not_installed: "No gas sensor installed" };

// For every home together, so a blind spot in one is seen from any page.
function gasWatch() {
  const at = health.gas_monitoring;
  if (!several() || at === "lost") return [at ?? "", WATCH[at] ?? WATCH.lost];
  const all = building.homes, blind = all.filter((x) => x.gas === "unavailable").length, none = all.filter((x) => x.gas === "not_installed").length;
  if (blind) return ["unavailable", `Gas monitoring is unavailable in ${blind} of ${all.length} homes`];
  return ["watching", none ? `Gas monitoring is on in ${all.length - none} of ${all.length} homes` : "Gas monitoring is on in every home"];
}

let postKey = null;
function draw() {
  const post = JSON.stringify(building.homes.map((x) => [x.home_id, x.messages]).sort());
  if (post !== postKey) {
    const first = postKey === null;
    postKey = post;
    if (!first) { if (!$("side").contains(document.activeElement)) drawSide(current()); messagesChanged(); }
  }
  drawHazards();
  const unreal = building.homes.filter((x) => x.origin && x.origin !== "live");
  $("origin").hidden = !unreal.length;
  $("origin").textContent = !unreal.length ? "" : unreal.length === building.homes.length && new Set(unreal.map((x) => x.origin + x.mode)).size === 1
    ? prototype(unreal[0].origin, unreal[0].mode) : `Prototype: ${unreal.map((x) => x.label).join(", ")}`;
  drawPath();
  drawModes(building);
  drawHomes(building);
  if (!health) return;
  const [gas, words] = gasWatch(), watch = $("watch");
  if (watch.textContent !== words) {
    watch.className = gas;
    put(watch, icon(gas === "watching" ? "shield" : "shield_off"), h("span", {}, words));
  }
  if (!state) {
    if (!several()) notice("There is no sensor data yet. Start the edge process, then this page fills in by itself.", true);
    return;
  }
  if (!$("page-trends").hidden && $("graph-list").dataset.key?.split(" ")[0] !== homeId() && !graphsAt) loadGraphs().catch(showError);
  if (!$("page-sensors").hidden) drawReadings();
  if (!$("page-overview").hidden) {
    drawAttention();
    drawRooms();
    put($("climate"), climatePlot(state, series, profile) ?? h("p", {}, "This plot needs a temperature and a humidity sensor in the same room."));
  }
  if (state.latest_event_ask && state.latest_event_ask !== lastEventAsk) {
    const first = lastEventAsk === null;
    lastEventAsk = state.latest_event_ask;
    if (!first || state.conditions.length) at(`api/ask/${lastEventAsk}`).then(addAnswer).catch(showError);
  }
  lastEventAsk ??= 0;
}

let hazardKey = "";
function drawHazards() {
  // From every home, whichever page is open.
  const gas = building.homes.flatMap((x) => x.alerts.map((a) => ({ ...a, home: x })));
  const smells = building.homes.filter((x) => x.smell);
  const key = JSON.stringify([gas.map((a) => [a.home.home_id, a.id, a.active, a.seen]), smells.map((x) => [x.home_id, x.smell.id])]);
  if (key === hazardKey) return;   // redrawing would make screen readers repeat it every second
  hazardKey = key;
  if (smells.length || gas.some((a) => a.active && !a.seen)) closePopups();
  const where = (x) => (several() ? `${x.label}${x.origin === "sim" ? ", prototype" : ""}. ` : ""), go = (x) => several() && h("button", { type: "button", class: "pill", onclick: () => openHome(x.home_id) }, `Open ${x.label}`);
  put($("hazard"), gas.map((a) => h("article", {},
    h("p", {}, where(a.home), a.active ? a.text : `Readings are quiet again after this alert: ${a.text}`),
    h("p", {}, a.active ? `Since ${clockTime(a.raised_utc)}.`
      : `${clockTime(a.raised_utc)} to ${clockTime(a.cleared_utc)}. This does not mean the room is safe.`),
    h("div", { class: "buttons" }, a.seen ? h("p", {}, "You have seen this alert.") : h("button", { type: "button", class: "pill", onclick: () => acknowledge(a.id, a.home.home_id) }, "I have seen this"), go(a.home)))),
  smells.map((x) => h("article", {}, h("p", {}, where(x), "Someone there reported a smell of gas or smoke."),
    h("p", {}, `At ${clockTime(x.smell.ts_utc)}. Their screen told them to leave. A sensor that is quiet does not prove them wrong.`),
    h("div", { class: "buttons" }, h("button", { type: "button", class: "pill", onclick: () => at(`api/messages/${x.smell.id}/state`, { method: "POST", json: { state: "seen" } }, x.home_id).then(() => done(`Noted that you have seen the report from ${x.label}.`)).catch(showError) }, "I have seen this"), go(x)))));
}
const acknowledge = (id, home) => at(`api/alerts/${id}/ack`, { method: "POST" }, home)
  .then(() => { done("Noted that you have seen this alert."); return location.hash === "#alerts" && loadAlerts(); }).catch(showError);

/* ---------------------------------------------------------------- Manager: overview */
const zoneLabel = (id) => state?.zones.find((z) => z.zone_id === id)?.label ?? id;
const sentence = (text) => `${text[0].toUpperCase()}${text.slice(1)}`;

const RANGE = { air_temperature: ["temp_min_c", "temp_max_c"], relative_humidity: ["rh_min_pct", "rh_max_pct"] };
function outsideRange(c) {
  const [low, high] = RANGE[c.quantity] ?? [];
  return low && c.value !== null && (c.value < profile[low] || c.value > profile[high]);
}

const reacting = () => state.alerts.some((a) => a.kind === "GAS_RESPONSE_ELEVATED" && a.state === "active");

const ATTENTION = { gas: ["warning", "gas"], unknown: ["", "unknown"], comfort: ["temperature", "warm"], air: ["air", "warm"], note: ["info", ""] };
let attentionKey = "";
function drawAttention() {
  const items = [];
  $("speak").hidden = health.voice !== "on";
  if (health.edge === "lost") items.push(["unknown", "This page has lost contact with the system", "What you see is old. Alerts on the device itself still work."]);
  else if (health.edge !== "running") items.push(["unknown", "The sensors have stopped", "Nothing is being measured, and gas is not being watched. Restart the edge process on the device."]);
  for (const a of state.alerts) {
    if (a.kind === "GAS_RESPONSE_ELEVATED") items.push(["gas", `${zoneLabel(a.zone_id)}: gas or smoke sensor ${a.state === "active" ? "is reacting" : "has reacted"}`,
      a.acked_utc ? "You have seen this alert." : "See the red notice above.", ["Open alerts", "#alerts"]]);
    else if (a.state === "active") items.push(["unknown", `${zoneLabel(a.zone_id)}: gas monitoring is unavailable`, `${sentence(a.reason)}. Nobody would be warned about gas there.`, ["Check sensors", "#sensors"]]);
  }
  for (const c of state.conditions) items.push(["comfort", `${zoneLabel(c.zone_id)}: ${c.label.toLowerCase().replace("your ", "the ")}`, `Since ${clockTime(c.started_utc)}.`, 
    !reacting() && ["Get advice", `What should I do in the ${zoneLabel(c.zone_id).toLowerCase()}?`]]);     // no advice during a gas alert
  const reported = new Set(state.conditions.map((c) => c.zone_id));
  for (const c of state.channels) {
    if (outsideRange(c) && !reported.has(c.zone_id)) items.push(["note", `${c.zone_label}: ${c.label.toLowerCase()} is outside the preferred range`, "It counts as a problem only if it lasts or moves further away."]);
  }
  for (const c of state.channels) {
    if (c.value === null && !c.hazard && !c.private) items.push(["unknown", `${c.zone_label}: ${c.label.toLowerCase()} is not known`, `${sentence(c.reason)}.`, ["Check sensors", "#sensors"]]);
    else if ("STUCK" in c.flags || "DRIFT_CANDIDATE" in c.flags) items.push(["unknown", `${c.zone_label}: check the ${c.label.toLowerCase()} sensor`,
      "STUCK" in c.flags ? "It keeps repeating the same value." : "Its readings have slowly moved away from where they started.", ["Check sensors", "#sensors"]]);
  }
  if (Object.values(state.climate).some((c) => c.doing === "held")) items.push(["gas", "No equipment is switched here for now", "Gas or smoke is suspected, by the sensor or by someone in the home."]);
  for (const [zone, c] of Object.entries(state.climate)) if (c.helps === false) items.push(["air", `${zoneLabel(zone)}: the ${c.label} runs, but the room does not follow`, "A window may be open, or it may need a service."]);
  for (const [zone, c] of Object.entries(state.climate)) if (c.doing === "failed") items.push(["air", `${zoneLabel(zone)}: the ${c.label} does not answer`, "The system keeps trying."]);
  if (health.hosted) items.push(["note", "Questions go to an online model", `Provider: ${health.provider}. On a free plan, people there may read them.`]);
  const key = JSON.stringify(items);
  if (key === attentionKey) return;
  attentionKey = key;
  put($("attention"), (items.length ? items : [["none", "Nothing needs attention", "That does not mean the rooms are safe."]]).map(([kind, title, more, act]) =>
    h("li", {}, sign(...(ATTENTION[kind] ?? ["check", "right"])), h("div", { class: "what" }, h("b", {}, title), h("small", {}, more)),
      act && h("button", { type: "button", class: "pill", onclick: () => { if (act[1][0] === "#") location.hash = act[1]; else ask(act[1]); } }, act[0]))));
}

// Every room in one table: how it is, what was asked for, and what the equipment does. Set only on the screen in the home.
let roomsKey = "";
const DOING = { cooling: "cooling", heating: "heating", idle: "resting", off: "off", held: "held", failed: "does not answer", changing: "changing", unknown: "not known" };
const SURE = { sure: "Quite sure", fairly: "Fairly sure", unsure: "Not sure" };
function drawRooms() {
  const of = (zone, quantity) => state.channels.find((c) => c.zone_id === zone && c.quantity === quantity);
  const cell = (c) => (!c ? h("td", { class: "quiet" }, "No sensor") : h("td", { class: c.value !== null && outsideRange(c) ? "outside" : "" },
    h("b", {}, c.value === null ? "Not known" : `${c.value.toFixed(c.decimals)}${c.quantity === "air_temperature" ? "°" : "%"}`), c.certainty && h("small", {}, SURE[c.certainty])));
  const gas = (zone) => { const c = state.channels.find((x) => x.zone_id === zone && x.hazard);
    const lost = state.alerts.some((a) => a.zone_id === zone && a.kind === "GAS_MONITORING_UNAVAILABLE" && a.state === "active"), on = state.alerts.some((a) => a.zone_id === zone && a.kind === "GAS_RESPONSE_ELEVATED" && a.state === "active");
    return !c ? "No sensor" : on ? "Reacting" : lost || health.edge !== "running" ? "Unavailable" : "Watching"; };
  const list = state.zones.map((z) => [z, of(z.zone_id, "air_temperature"), of(z.zone_id, "relative_humidity"), state.climate[z.zone_id], gas(z.zone_id)]);
  const key = JSON.stringify(list.map(([z, t, r, c, g]) => [z, t?.value, t?.certainty, r?.value, r?.certainty, c, g]));
  if (key === roomsKey) return;
  roomsKey = key;
  put($("rooms-now"), h("table", {}, h("thead", {}, h("tr", {}, ["Room", "Temperature", "Humidity", "Set to", "Gas"].map((x) => h("th", { scope: "col" }, x)))),
    h("tbody", {}, list.map(([z, t, r, c, g]) => h("tr", {}, h("th", { scope: "row" }, z.label), cell(t), cell(r),
      h("td", {}, c ? [h("b", {}, c.target_c === null ? "Not set" : `${c.target_c}°`), h("small", {}, `${sentence(c.label)}: ${DOING[c.doing]}${c.auto ? ", on Auto" : ""}`)] : h("span", { class: "quiet" }, "Nothing to set")),
      h("td", { class: g === "Reacting" ? "outside" : "" }, g))))),
    h("p", { class: "quiet" }, "Orange means outside the range that the people there like. Only they can change it."));
}

const minutes = (n) => (n < 90 ? `${n} min` : `${(n / 60).toFixed(1)} h`);
async function loadOverview() {
  overview = await at("api/overview");
  const share = (part, whole, good) => (whole ? [h("span", { class: `share${good ? " good" : ""}` }, h("i", { style: `width:${(100 * part) / whole}%` })), `${Math.round((100 * part) / whole)}%`] : "Not known");
  const cell = (c) => (c ? h("td", {}, share(c.outside, c.minutes)) : h("td", {}, "Not measured"));
  const a = overview.answers;
  put($("rooms"),
    h("h2", {}, "The last day"),
    h("p", { class: "quiet" }, "How much of the measured time each room was outside the preferred range."),
    h("table", {}, h("thead", {}, h("tr", {}, ["Room", "Temperature", "Humidity", "Measured for"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, overview.comfort.map((z) => h("tr", {}, h("th", { scope: "row" }, z.label), cell(z.air_temperature), cell(z.relative_humidity),
        h("td", {}, minutes(Math.max(z.air_temperature?.minutes ?? 0, z.relative_humidity?.minutes ?? 0))))))),
    h("table", {}, h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Sensor"), h("th", { scope: "col" }, "Usable readings, of those expected"))),
      h("tbody", {}, overview.data.map((d) => h("tr", {}, h("th", { scope: "row" }, d.label), h("td", {}, share(Math.min(d.usable, d.expected), d.expected, true)))))),
    h("p", { class: "quiet" }, `Answers given: ${a.total}. From residents, whose wording stays private: ${a.from_monitor}. Given without anyone asking: ${a.unprompted}. `
      + `Answers that said something cannot be known: ${a.unknown}. Unsupported statements held back: ${a.held_back}.`));
}

/* ---------------------------------------------------------------- Engineer: signals */
function stateLine(c) {
  if (c.private) return [c.reason ? `${sentence(c.reason)}.` : "It answers. Only the screen in this home shows the electricity it uses."];
  if (c.value === null) {
    const old = c.last_good !== null ? ` Last good reading: ${withUnit(c.last_good, c.decimals, shortUnit(c))}, ${ago(c.age_s)}.` : "";
    return [`${sentence(c.reason)}.${old}`];
  }
  const flags = Object.entries(c.flags).map(([f, detail]) => (f === "UNCALIBRATED" ? flagLabel(f) : `${flagLabel(f)}: ${detail}`));
  const alarm = c.alarm && `Alert when ${c.alarm.direction} ${c.alarm.trigger} (dashed line), quiet again past ${c.alarm.clear}.`;
  return [flags.length > 0 && h("b", {}, `${flags.join(". ")}. `), c.note, alarm && ` ${alarm}`].filter(Boolean);
}

const CHANNEL_ICON = { air_temperature: "temperature", relative_humidity: "humidity" };
// Rows are kept and updated in place, so a tooltip or keyboard focus survives the refresh.
const rows = sensorRows;
function drawReadings() {
  const zoneIndex = Object.fromEntries(state.zones.map((z, i) => [z.zone_id, i]));
  const order = [...state.channels].sort((a, b) => zoneIndex[a.zone_id] - zoneIndex[b.zone_id]);
  if (rows.size !== order.length || order.some((c) => !rows.has(c.channel_id))) {
    rows.clear();
    for (const c of order) {
      const row = { value: h("div", { class: "value" }), spark: h("div"), state: h("p", { class: "state" }) };
      row.more = h("div", { class: "inside" }, h("p", { class: "quiet" }, "Loading"));
      row.el = h("details", { class: "sensor" }, h("summary", { class: "reading" }, sign(CHANNEL_ICON[c.quantity] ?? (c.hazard ? "gas" : "reading")), h("div", { class: "what" }, h("b", {}, c.label), h("small", {}, c.channel_id)), row.spark, row.value, icon("next"), row.state), row.more);
      rows.set(c.channel_id, row);
    }
    put($("readings"), state.zones.map((z, i) => [
      h("h2", { class: "group" }, h("span", { class: "zone-key", style: `background:${zoneColour(i)}` }), z.label),
      h("div", { class: "card" }, order.filter((c) => c.zone_id === z.zone_id).map((c) => rows.get(c.channel_id).el))]));
    drawSparks();
    fillSensors(rows);
  }
  for (const c of order) {
    const row = rows.get(c.channel_id);
    row.value.className = c.value === null ? "none" : "value";
    if (c.value === null) put(row.value, h("span", {}, c.private ? "Private" : "Not known"));
    else put(row.value, c.state_label ?? c.value.toFixed(c.decimals), h("small", {}, c.state_label ? "" : ` ${shortUnit(c)}`));
    put(row.state, stateLine(c));
    row.state.hidden = !row.state.textContent;
  }
}
function drawSparks() {
  const zoneIndex = Object.fromEntries(state.zones.map((z, i) => [z.zone_id, i]));
  for (const c of state.channels) {
    const row = rows.get(c.channel_id);
    if (!row || !series[c.channel_id] || row.spark.matches(":hover, :focus")) continue;
    const next = sparkline(series[c.channel_id], c, zoneColour(zoneIndex[c.zone_id]));
    row.spark.replaceWith(next);
    row.spark = next;
  }
}
// Large graphs, one for each quantity, with every room of the home in it.
const SPANS = [[600, "10 minutes"], [3600, "1 hour"], [21600, "6 hours"]];
let span = 600, graphsAt = 0;
async function loadGraphs() {
  put($("graph-tabs"), SPANS.map(([s, label]) => h("button", { type: "button", "aria-pressed": String(s === span), onclick: () => { span = s; loadGraphs().catch(showError); } }, label)));
  if (!state) return;
  const home = homeId(), asked = span, channels = state.channels.filter((c) => c.quantity !== "electricity_used");      // a counter only climbs: see Equipment
  graphsAt = Date.now();
  const [ran, ...data] = await Promise.all([api("api/building/equipment"), ...channels.map((c) => at(`api/series?window_s=${asked}&channel_id=${encodeURIComponent(c.channel_id)}`))]);
  const units = ran.find((x) => x.home_id === home)?.equipment ?? [];
  if (home !== homeId() || asked !== span || $("graph-list").matches(":hover, :focus-within") && $("graph-list").dataset.key === `${home} ${asked}`) return;
  $("graph-list").dataset.key = `${home} ${asked}`;
  const zones = state.zones.map((z) => z.zone_id);
  put($("graph-list"), [...new Set(channels.map((c) => c.quantity))].map((quantity) => {
    const lines = channels.map((c, i) => ({ label: c.zone_label, channel: c, colour: zoneColour(zones.indexOf(c.zone_id)), data: data[i] })).filter((l) => l.channel.quantity === quantity);
    const c = lines[0].channel, failed = lines.reduce((n, l) => n + l.data.points.filter((p) => p.v === null || p.q === "invalid").length, 0);
    const band = profile && { air_temperature: [profile.temp_min_c, profile.temp_max_c], relative_humidity: [profile.rh_min_pct, profile.rh_max_pct] }[quantity];
    return h("div", { class: "card" }, h("h2", {}, c.label, c.unit && h("small", {}, `, ${c.unit}`)),
      h("ul", { class: "legend" }, lines.map(({ label, channel, colour }) => h("li", {}, h("i", { style: `background:${colour}` }), label, h("b", {}, channel.value === null ? "Not known" : channel.state_label ?? withUnit(channel.value, channel.decimals, shortUnit(channel)))))),
      lineChart(lines, asked, band),
      h("p", { class: "quiet" }, [band && "Green: the range the tenant likes.", c.alarm && `Dashed red line: a gas alert starts ${c.alarm.direction} ${c.alarm.trigger}.`,
        failed ? `${failed} ${failed === 1 ? "reading" : "readings"} failed a check and ${failed === 1 ? "is" : "are"} not used: the ticks at the bottom.` : "No reading failed a check."].filter(Boolean).join(" ")));
  }), units.length > 0 && h("div", { class: "card" }, h("h2", {}, "When the equipment ran"), runChart(units.map((q) => ({ label: `${q.zone_label}, ${q.label}`, colour: zoneColour(zones.indexOf(q.zone_id)), runs: q.runs })), asked)));
}
async function refresh() {
  if (!state || document.hidden || $("app").hidden) return;
  if (!$("page-overview").hidden) loadOverview().catch(showError);
  for (const c of state.channels) series[c.channel_id] = await at(`api/series?window_s=1800&channel_id=${encodeURIComponent(c.channel_id)}`);
  drawSparks();
}

/* ---------------------------------------------------------------- questions */
const SUGGESTIONS = ["How are the rooms?", "What is the CO₂ level?", "Is there a gas leak?", "Is the living room humidity changing?"];
put($("suggestions"), SUGGESTIONS.map((q) => h("button", { type: "button", class: "pill", onclick: () => ask(q) }, q)));
$("send").append(icon("send"));
const talk = voice({ button: $("speak"), note: $("speak-note"), path: () => withHome("api/voice"), ask: (q) => ask(q),
  check: (q) => { $("question").value = q; $("question").focus(); $("question").setSelectionRange(0, 0); } });
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
  talk.cancel();
  const q = $("question").value.trim();
  if (q) { ask(q); $("question").value = ""; }
});
const ask = (question) => at("api/ask", { method: "POST", json: { question, after: lastAsk } }).then(addAnswer).catch(showError);

let lastAsk = null;                      // so "And the bedroom?" is understood
function addAnswer(a) {
  if (a.trigger !== "event") lastAsk = a.ask_id;
  const view = answerView(a), old = document.querySelector(`[data-ask="${a.ask_id}"]`);
  if (old) old.replaceWith(view); else $("answers").prepend(view);
  while ($("answers").children.length > 6) $("answers").lastElementChild.remove();
  if (a.pending) setTimeout(() => at(`api/ask/${a.ask_id}`).then(addAnswer).catch(showError), 1000);
}

/* ---------------------------------------------------------------- Manager: other pages */
let shownAlerts = "alerts";
function drawAlertTabs() {
  put($("alert-tabs"), [["alerts", "Gas alerts"], ["events", "Changes in comfort"]].map(([id, label]) => h("button", { type: "button", "aria-pressed": String(id === shownAlerts),
    onclick: () => { shownAlerts = id; drawAlertTabs(); } }, label)));
  $("alert-list").hidden = shownAlerts !== "alerts";
  $("event-list").hidden = shownAlerts !== "events";
}
const ALERT_TITLE = { GAS_RESPONSE_ELEVATED: "Gas or smoke sensor response elevated", GAS_MONITORING_UNAVAILABLE: "Gas monitoring unavailable" };
async function loadAlerts() {
  const { alerts, events } = await at("api/alerts");
  const seen = (who, utc) => `${who} ${utc ? `saw it at ${clockTime(utc)}` : "have not confirmed seeing it"}.`;
  drawAlertTabs();
  put($("alert-list"), alerts.length ? alerts.map((a) => {
    const gas = a.kind === "GAS_RESPONSE_ELEVATED";
    return h("article", { class: `card entry ${gas ? "gas" : ""}` }, sign(gas ? "warning" : "", gas ? "gas" : "unknown"), h("div", {},
      h("p", { class: "title" }, ALERT_TITLE[a.kind]), h("p", {}, a.text),
      h("p", { class: "quiet" }, `${new Date(a.raised_utc).toLocaleString()}. `,
        a.state === "active" ? "Happening now. " : `Ended at ${clockTime(a.cleared_utc)}. `, `Why: ${a.reason}.`),
      gas && h("p", { class: "quiet" }, `${seen("Residents", a.seen.resident)} ${seen("Staff", a.seen.staff)}`),
      gas && !a.seen.staff && h("button", { type: "button", class: "pill solid", onclick: () => acknowledge(a.id) }, "I have seen this")));
  }) : h("p", { class: "card quiet" }, "No alerts so far. That does not mean the rooms are safe."));
  put($("event-list"), events.length ? h("div", { class: "card list" }, events.map((e) => h("div", {}, sign("temperature", e.ended_utc ? "" : "warm"),
    h("div", { class: "what" }, h("b", {}, e.label), h("small", {}, `${zoneLabel(e.zone_id)}, from ${clockTime(e.started_utc)}${e.ended_utc ? ` to ${clockTime(e.ended_utc)}` : ", still going"}.`)))))
    : h("p", { class: "card quiet" }, "No room has gone outside the preferred range yet."));
}

/* ---------------------------------------------------------------- start */
start().catch((e) => { $("signin").hidden = false; $("signin-error").textContent = e.message; });
setInterval(() => refresh().catch(() => {}), 10000);
setInterval(() => {        // the instrument panel is live
  if (building && !document.hidden && !$("app").hidden && !$("page-health").hidden) loadLive().catch(() => {});
}, 3000);
let turns = 0;
setInterval(() => {        // the lists of the Engineer keep up by themselves, but never under somebody's hand
  turns += 1;
  const id = building && !document.hidden && !$("app").hidden && current();
  if (id === "health" && turns % 4) return;       // counting an hour of readings is the most work: once a minute
  if ((id in UPKEEP || id === "work") && !document.querySelector("dialog[open]") && !$(`page-${id}`).matches(":focus-within")) PAGES[id].load().catch(() => {});
}, 15000);
setInterval(() => {        // 10 minutes: new lines every 6 s. 1 hour: every 36 s
  if (state && !document.hidden && !$("app").hidden && !$("page-trends").hidden && Date.now() - graphsAt >= span * 10) loadGraphs().catch(() => {});
}, 2000);
