import { ago, api, clockTime, h, put, withUnit } from "../shared/dom.js";
import { barButtons, closePopups, icon, sign, toast } from "../shared/ui.js";
import { climatePlot, shortUnit, sparkline, zoneColour } from "./charts.js";
import { answerView, flagLabel } from "./answers.js";
import { ENGINEER } from "./engineer.js";
import { BUILDING, HEALTH, SOURCES, commonMode, drawHomes, drawModes, messagesChanged, modeSwitch, setMode, setUp } from "./building.js";
import { at, choose, homeId, withHome } from "./here.js";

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
    toast("");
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
  } catch (err) { $("signin-error").textContent = err.message; }
});
$("signout").addEventListener("click", async () => {
  await api("api/session", { method: "DELETE" }).catch(() => {});
  location.reload();
});

/* ---------------------------------------------------------------- modes and pages */
// Each page: name, icon, what it is for, and what to load when it opens. The first list is about every home,
// the second about the one that is chosen.
const several = () => building.homes.length > 1;
const MODES = {
  manager: { label: "Manager", all: BUILDING, pages: {
    overview: ["Overview", "home", "", loadOverview],
    alerts: ["Alerts", "bell", "What happened, when, and who has seen it.", loadAlerts],
    measure: ["Limits", "question", "What this building's sensors can tell you, and what they cannot.", loadMeasure] } },
  engineer: { label: "Engineer", all: { health: HEALTH }, pages: {
    signals: ["Signals", "reading", "The last 30 minutes. Ticks under a line are readings that failed a check and are not used.", null], ...ENGINEER } },
};
const { kpis, ...oneHome } = ENGINEER;
MODES.engineer.pages = { signals: MODES.engineer.pages.signals, ...oneHome };
MODES.engineer.all.kpis = kpis;

const pagesOf = (mode) => ({ ...MODES[mode].all, ...MODES[mode].pages });
const allowed = (page) => (page === "homes" ? several() : page !== "modes" || building.homes.some((x) => x.modes.length > 1 || x.mode === "demo"));
const modeOf = (page) => Object.keys(MODES).find((m) => page in pagesOf(m) && allowed(page));
const firstPage = (mode) => Object.keys(pagesOf(mode)).find((p) => (mode === "manager" && !several() ? p === "overview" : allowed(p)));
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
  series = {}; lastEventAsk = null; attentionKey = statusKey = settingsKey = "";
  rows.clear();
  put($("answers"));
}
setUp({ openHome, fail: (e) => showError(e) });

function drawSide(page, mode) {
  const link = ([id, [label, name]]) => h("a", { href: `#${id}`, "aria-current": id === page ? "page" : null }, icon(name), label,
    id === "messages" && newMessages() > 0 && h("i", { class: "badge" }, String(newMessages())));
  const all = Object.entries(MODES[mode].all).filter(([id]) => allowed(id));
  put($("side"), several() && h("p", { class: "group" }, "Every home"), all.map(link), several()
    ? h("label", { class: "which" }, h("span", { class: "sr" }, "Home"), h("select", { onchange: (e) => openHome(e.target.value, page in MODES[mode].pages ? page : Object.keys(MODES[mode].pages)[0]) },
      byName().map((x) => h("option", { value: x.home_id, selected: x.home_id === homeId() }, x.label)))) : null,
  Object.entries(MODES[mode].pages).map(link));
}
const byName = () => [...building.homes].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
const newMessages = () => building.homes.reduce((n, x) => n + x.messages.new, 0);

function route() {
  if (!building) return;                 // not signed in yet
  const wanted = location.hash.slice(1), page = modeOf(wanted) ? wanted : firstPage("manager"), mode = modeOf(page);
  const pages = Object.entries(pagesOf(mode)).filter(([id]) => allowed(id)), [title, , about, load] = pagesOf(mode)[page], one = page in MODES[mode].pages;
  closePopups();
  document.querySelectorAll("main > section").forEach((s) => { s.hidden = s.id !== `page-${page}`; });
  $("title").textContent = one && several() ? `${building.homes.find((x) => x.home_id === homeId()).label}, ${title.toLowerCase()}` : title;
  $("subtitle").textContent = about;
  put($("modes"), Object.entries(MODES).map(([id, m]) => h("button", { type: "button", "aria-pressed": String(id === mode),
    onclick: () => { location.hash = firstPage(id); } }, m.label)));
  document.body.dataset.about = one ? "home" : "all";
  drawSide(page, mode);
  put($("bar"), barButtons(pages.map(([id, [label, name]]) => [id, id === "modes" ? "Sources" : label, name]), page, (id) => { location.hash = id; }, { messages: newMessages() }));
  scrollTo(0, 0);
  if (state) draw();
  load?.().catch(showError);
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
const ORIGIN = { sim: "Simulated sensors. None of these readings are real.", replay: "Replayed recording. These readings are not live." };

// For every home together, so a blind spot in one is seen from any page.
function gasWatch() {
  const at = health.gas_monitoring;
  if (!several() || at === "lost") return [at ?? "", WATCH[at] ?? WATCH.lost];
  const all = building.homes, blind = all.filter((x) => x.gas === "unavailable").length, none = all.filter((x) => x.gas === "not_installed").length;
  if (blind) return ["unavailable", `Gas monitoring is unavailable in ${blind} of ${all.length} homes`];
  return ["watching", none ? `Gas monitoring is on in ${all.length - none} of ${all.length} homes` : "Gas monitoring is on in every home"];
}

let sourceKey = "";
function drawSource() {                            // Where the readings come from, for every home. One by one is on its own page.
  const can = building.homes.filter((x) => x.modes.length > 1), key = JSON.stringify(can.map((x) => x.mode).sort());
  $("source").hidden = !can.length;
  if (key === sourceKey) return;
  sourceKey = key;
  const mode = commonMode(can);
  put($("source"), modeSwitch(mode, (next) => setMode(next, can.map((x) => x.home_id)), can[0].modes),
    mode === null && h("p", { class: "quiet" }, Object.keys(SOURCES).map((m) => [can.filter((x) => x.mode === m).length, SOURCES[m][0]]).filter(([n]) => n).map(([n, name]) => `${n} on ${name}`).join(", ")));
}

let postKey = null;
function draw() {
  const post = JSON.stringify(building.homes.map((x) => [x.home_id, x.messages]).sort());
  if (post !== postKey) {
    const first = postKey === null, page = document.querySelector("#side a[aria-current]")?.hash.slice(1);
    postKey = post;
    if (!first) { if (page && !$("side").contains(document.activeElement)) drawSide(page, modeOf(page)); messagesChanged(); }
  }
  drawHazards();
  const unreal = building.homes.filter((x) => x.origin in ORIGIN);
  $("origin").hidden = !unreal.length;
  $("origin").textContent = !unreal.length ? "" : unreal.length === building.homes.length && new Set(unreal.map((x) => x.origin)).size === 1
    ? ORIGIN[unreal[0].origin] : `Simulated or replayed, not real: ${unreal.map((x) => x.label).join(", ")}.`;
  drawSource();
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
  if (!$("page-signals").hidden) drawReadings();
  if (!$("page-overview").hidden) {
    drawStatus();
    drawAttention();
    drawSettings();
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
  const where = (x) => (several() ? `${x.label}${x.origin === "sim" ? ", simulated" : ""}. ` : ""), go = (x) => several() && h("button", { type: "button", class: "pill", onclick: () => openHome(x.home_id) }, `Open ${x.label}`);
  put($("hazard"), gas.map((a) => h("article", {},
    h("p", {}, where(a.home), a.active ? a.text : `Readings are quiet again after this alert: ${a.text}`),
    h("p", {}, a.active ? `Since ${clockTime(a.raised_utc)}.`
      : `${clockTime(a.raised_utc)} to ${clockTime(a.cleared_utc)}. This does not mean the room is safe.`),
    h("div", { class: "buttons" }, a.seen ? h("p", {}, "You have seen this alert.") : h("button", { type: "button", class: "pill", onclick: () => acknowledge(a.id, a.home.home_id) }, "I have seen this"), go(a.home)))),
  smells.map((x) => h("article", {}, h("p", {}, where(x), "Someone there reported a smell of gas or smoke."),
    h("p", {}, `At ${clockTime(x.smell.ts_utc)}. Their screen told them to leave. A sensor that is quiet does not prove them wrong.`),
    h("div", { class: "buttons" }, h("button", { type: "button", class: "pill", onclick: () => at(`api/messages/${x.smell.id}/state`, { method: "POST", json: { state: "seen" } }, x.home_id).catch(showError) }, "I have seen this"), go(x)))));
}
const acknowledge = (id, home) => at(`api/alerts/${id}/ack`, { method: "POST" }, home)
  .then(() => location.hash === "#alerts" && loadAlerts()).catch(showError);

/* ---------------------------------------------------------------- Manager: overview */
const zoneLabel = (id) => state?.zones.find((z) => z.zone_id === id)?.label ?? id;
const sentence = (text) => `${text[0].toUpperCase()}${text.slice(1)}`;

const RANGE = { air_temperature: ["temp_min_c", "temp_max_c"], relative_humidity: ["rh_min_pct", "rh_max_pct"] };
function outsideRange(c) {
  const [low, high] = RANGE[c.quantity] ?? [];
  return low && c.value !== null && (c.value < profile[low] || c.value > profile[high]);
}

// Four cards that say how things stand. Each one opens the page behind it.
const reacting = () => state.alerts.some((a) => a.kind === "GAS_RESPONSE_ELEVATED" && a.state === "active");
let statusKey = "";
function drawStatus() {
  const running = health.edge === "running", unknown = state.channels.filter((c) => c.value === null).length;
  const outside = new Set([...state.conditions, ...state.channels.filter(outsideRange)].map((c) => c.zone_id)).size;
  const active = state.alerts.filter((a) => a.state === "active").length;
  const gasNow = !running ? health.edge === "lost" ? ["Not known", "This page has lost contact.", "unknown"] : null : reacting() ? ["Reacting", "See the red notice above.", "gas"] : null;
  const gas = { watching: ["On", "It can still miss something.", "right"], unavailable: ["Not available", "Nobody would be warned.", "unknown"], not_installed: ["Not installed", "Gas is not watched here.", "unknown"] };
  const watch = gasNow ?? (running ? gas[health.gas_monitoring] : null) ?? gas.unavailable;
  const cards = [
    ["Rooms", !running ? "Not known" : outside ? `${outside} of ${state.zones.length} outside` : "In range", "Against what people prefer", "rooms", !running ? "unknown" : outside ? "warm" : "right", () => $("climate").scrollIntoView({ block: "center" })],
    ["Sensors", health.edge === "lost" ? "Not known" : !running ? "Stopped" : unknown ? `${unknown} of ${state.channels.length} not known` : `${state.channels.length} answering`, "Open the sensor check", "sensor", !running || unknown ? "unknown" : "right", () => { location.hash = "sensors"; }],
    ["Gas monitoring", ...watch.slice(0, 2), "gas", watch[2], () => { location.hash = reacting() ? "alerts" : "measure"; }],
    ["Alerts", health.edge === "lost" ? "Not known" : active ? `${active} active` : "None active", active ? "See what happened" : "That does not mean safe", "bell", health.edge === "lost" ? "unknown" : active ? "gas" : "", () => { location.hash = "alerts"; }],
  ];
  const key = JSON.stringify(cards);
  if (key === statusKey) return;
  statusKey = key;
  put($("status"), cards.map(([name, value, more, mark, kind, act]) =>
    h("button", { type: "button", class: "card", onclick: act }, h("span", {}, name), sign(mark, kind), h("b", {}, value), h("small", {}, more))));
}

const ATTENTION = { gas: ["warning", "gas"], unknown: ["", "unknown"], comfort: ["temperature", "warm"], air: ["air", "warm"], note: ["info", ""] };
let attentionKey = "";
function drawAttention() {
  const items = [];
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
    if (c.value === null && !c.hazard) items.push(["unknown", `${c.zone_label}: ${c.label.toLowerCase()} is not known`, `${sentence(c.reason)}.`, ["Check sensors", "#sensors"]]);
    else if ("STUCK" in c.flags || "DRIFT_CANDIDATE" in c.flags) items.push(["unknown", `${c.zone_label}: check the ${c.label.toLowerCase()} sensor`,
      "STUCK" in c.flags ? "It keeps repeating the same value." : "Its readings have slowly moved away from where they started.", ["Check sensors", "#sensors"]]);
  }
  if (Object.values(state.climate).some((c) => c.doing === "held")) items.push(["gas", "No equipment is switched here for now", "Gas or smoke is suspected, by the sensor or by someone in the home."]);
  for (const [zone, c] of Object.entries(state.climate)) if (c.doing === "failed") items.push(["air", `${zoneLabel(zone)}: the ${c.label} does not answer`, "The system keeps trying."]);
  if (health.hosted) items.push(["note", "Questions go to an online model", `Provider: ${health.provider}. On a free plan, people there may read them.`]);
  const key = JSON.stringify(items);
  if (key === attentionKey) return;
  attentionKey = key;
  put($("attention"), (items.length ? items : [["none", "Nothing needs attention", "That does not mean the rooms are safe."]]).map(([kind, title, more, act]) =>
    h("li", {}, sign(...(ATTENTION[kind] ?? ["check", "right"])), h("div", { class: "what" }, h("b", {}, title), h("small", {}, more)),
      act && h("button", { type: "button", class: "pill", onclick: () => { if (act[1][0] === "#") location.hash = act[1]; else ask(act[1]); } }, act[0]))));
}

// What people asked for, and what the equipment does with it. It can only be changed on the screen in the home.
let settingsKey = "";
const DOING = { cooling: "Cooling", heating: "Heating", idle: "Resting", off: "Off", held: "Held", failed: "Does not answer", changing: "Changing", unknown: "Not known" };
function drawSettings() {
  const key = JSON.stringify(state.climate);
  if (key === settingsKey) return;
  settingsKey = key;
  const list = Object.entries(state.climate);
  $("settings").hidden = !list.length;
  put($("settings"), h("h2", {}, "Set temperatures"), h("p", { class: "quiet" }, "People set these on their own screen, or turn on Auto there."),
    h("table", {}, h("tbody", {}, list.map(([zone, c]) => h("tr", {}, h("th", { scope: "row" }, zoneLabel(zone)), h("td", {}, `${c.target_c === null ? "Not set" : `${c.target_c}°`}${c.auto ? ", Auto" : ""}`), h("td", {}, `${sentence(c.label)}: ${DOING[c.doing].toLowerCase()}`), h("td", {}, c.reason ?? ""))))));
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
const rows = new Map();
function drawReadings() {
  const zoneIndex = Object.fromEntries(state.zones.map((z, i) => [z.zone_id, i]));
  const order = [...state.channels].sort((a, b) => zoneIndex[a.zone_id] - zoneIndex[b.zone_id]);
  if (rows.size !== order.length || order.some((c) => !rows.has(c.channel_id))) {
    rows.clear();
    for (const c of order) {
      const row = { value: h("div", { class: "value" }), spark: h("div"), state: h("p", { class: "state" }) };
      row.el = h("div", { class: "reading" }, sign(CHANNEL_ICON[c.quantity] ?? (c.hazard ? "gas" : "reading")), h("div", { class: "what" }, h("b", {}, c.label)), row.spark, row.value, row.state);
      rows.set(c.channel_id, row);
    }
    put($("readings"), state.zones.map((z, i) => [
      h("h2", { class: "group" }, h("span", { class: "zone-key", style: `background:${zoneColour(i)}` }), z.label),
      h("div", { class: "card" }, order.filter((c) => c.zone_id === z.zone_id).map((c) => rows.get(c.channel_id).el))]));
    drawSparks();
  }
  for (const c of order) {
    const row = rows.get(c.channel_id);
    row.value.className = c.value === null ? "none" : "value";
    if (c.value === null) put(row.value, h("span", {}, "Not known"));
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
async function refresh() {
  if (!state || document.hidden || $("app").hidden) return;
  if (!$("page-overview").hidden) loadOverview().catch(showError);
  for (const c of state.channels) series[c.channel_id] = await at(`api/series?window_s=1800&channel_id=${encodeURIComponent(c.channel_id)}`);
  drawSparks();
}

/* ---------------------------------------------------------------- questions */
const SUGGESTIONS = ["How are the rooms?", "What is the CO₂ level?", "Is there a gas leak?", "Is the living room humidity changing?"];
put($("suggestions"), SUGGESTIONS.map((q) => h("button", { type: "button", class: "pill", onclick: () => ask(q) }, q)));
$("ask").querySelector("button").append(icon("send"));
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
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

async function loadMeasure() {
  const inv = await at("api/inventory");
  const CALIBRATED = { none: "Not calibrated", factory: "Calibrated in the factory", field: "Calibrated here" };
  const off = (c) => (c.accuracy === null ? "Its accuracy is not stated" : `Could be off by ${c.unit === "%" ? `${c.accuracy}%` : `${c.accuracy} ${c.unit}`}`);
  put($("can"), inv.devices.flatMap((d) => d.channels.map((c) => h("div", {}, sign("check", "right"),
    h("div", { class: "what" }, h("b", {}, `${sentence(c.measures)}, ${d.zone.toLowerCase()}`), h("small", {}, `${off(c)}. ${CALIBRATED[c.calibration]}. Sensor: ${d.model}.`))))));
  put($("cannot"), inv.cannot.map((c) => h("div", {}, sign("", "unknown"), h("div", { class: "what" }, h("b", {}, c.label), h("small", {}, c.reason)))));
}

/* ---------------------------------------------------------------- start */
start().catch((e) => { $("signin").hidden = false; $("signin-error").textContent = e.message; });
setInterval(() => refresh().catch(() => {}), 10000);
