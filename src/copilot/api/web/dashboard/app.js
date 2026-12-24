import { ago, api, clockTime, h, put, withUnit } from "../shared/dom.js";
import { climatePlot, shortUnit, sparkline, zoneColour } from "./charts.js";
import { answerView, flagLabel } from "./answers.js";
import { ENGINEER } from "./engineer.js";

const $ = (id) => document.getElementById(id);
let state = null, health = null, profile = null, overview = null, series = {}, lastEventAsk = null, streamUp = false, source = null;

/* ---------------------------------------------------------------- signing in */
async function start() {
  const s = await api("api/session");
  $("signin").hidden = s.signed_in;
  $("app").hidden = !s.signed_in;
  if (!s.signed_in) {
    $("signin-error").textContent = s.passcode_set ? "" : "No passcode is set yet. Put COPILOT_PASSCODE in the .env file and restart.";
    $("passcode").focus();
    return;
  }
  profile = (await api("api/profile")).profile;
  connect();
  route();
  loadFaults().catch(showError);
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
const MODES = {
  manager: { label: "Manager", pages: { overview: ["Overview", loadOverview], alerts: ["Alerts", loadAlerts], measure: ["What it can measure", loadMeasure] } },
  engineer: { label: "Engineer", pages: { signals: ["Live signals", null], ...ENGINEER } },
};
const modeOf = (page) => Object.keys(MODES).find((m) => page in MODES[m].pages);
function route() {
  const wanted = location.hash.slice(1), page = modeOf(wanted) ? wanted : "overview", mode = modeOf(page);
  document.querySelectorAll("main > section").forEach((s) => { s.hidden = s.id !== `page-${page}`; });
  put($("modes"), Object.entries(MODES).map(([id, m]) => h("button", { type: "button", "aria-pressed": String(id === mode),
    onclick: () => { location.hash = Object.keys(m.pages)[0]; } }, m.label)));
  put(document.querySelector("nav"), Object.entries(MODES[mode].pages).map(([id, [label]]) =>
    h("a", { href: `#${id}`, "aria-current": id === page ? "page" : null }, label)));
  if (state) draw();
  MODES[mode].pages[page][1]?.().catch(showError);
}
addEventListener("hashchange", route);

let noticeTimer;
function notice(text, lasting = false) {
  clearTimeout(noticeTimer);
  $("notice").textContent = text;
  $("notice").hidden = !text;
  if (text && !lasting) noticeTimer = setTimeout(() => notice(""), 6000);
}
function showError(e) {
  if (e.status === 401) location.reload();     // signed out, or the server was restarted
  else notice(e.message);
}

/* ---------------------------------------------------------------- live data */
function connect() {
  source?.close();
  source = new EventSource("/api/stream");
  source.addEventListener("state", (e) => {
    if (!streamUp) { streamUp = true; notice(""); }
    ({ health, state } = JSON.parse(e.data));
    draw();
  });
  source.onerror = () => {
    streamUp = false;
    notice("This page has lost contact with the system. What you see is old. Alerts on the device itself still work.", true);
    if (source.readyState === EventSource.CLOSED) setTimeout(() => start().catch(() => setTimeout(connect, 3000)), 3000);
  };
}

const WATCH = { watching: "Gas monitoring is on", unavailable: "Gas monitoring is unavailable", not_installed: "No gas sensor installed" };
const ORIGIN = { sim: "Simulated sensors. None of these readings are real.", replay: "Replayed recording. These readings are not live." };

function draw() {
  $("watch").textContent = WATCH[health.gas_monitoring] ?? "";
  if (!state) {
    notice("There is no sensor data yet. Start the edge process, then this page fills in by itself.", true);
    return;
  }
  $("origin").hidden = !(state.origin in ORIGIN);
  $("origin").textContent = ORIGIN[state.origin] ?? "";
  $("faults").hidden = state.origin !== "sim";
  drawHazards();
  if (!$("page-signals").hidden) drawReadings();
  if (!$("page-overview").hidden) {
    drawAttention();
    put($("climate"), climatePlot(state, series, profile) ?? h("p", {}, "This plot needs a temperature and a humidity sensor in the same room."));
  }
  if (state.latest_event_ask && state.latest_event_ask !== lastEventAsk) {
    const first = lastEventAsk === null;
    lastEventAsk = state.latest_event_ask;
    if (!first || state.conditions.length) api(`api/ask/${lastEventAsk}`).then(addAnswer).catch(showError);
  }
  lastEventAsk ??= 0;
}

let hazardKey = "";
function drawHazards() {
  const gas = state.alerts.filter((a) => a.kind === "GAS_RESPONSE_ELEVATED");
  const key = gas.map((a) => `${a.id}${a.state}${a.acked_utc}`).join();
  if (key === hazardKey) return;   // redrawing would make screen readers repeat it every second
  hazardKey = key;
  put($("hazard"), gas.map((a) => h("article", {},
    h("p", {}, a.state === "active" ? a.text : `Readings are quiet again after this alert: ${a.text}`),
    h("p", {}, a.state === "active" ? `Since ${clockTime(a.raised_utc)}.`
      : `${clockTime(a.raised_utc)} to ${clockTime(a.cleared_utc)}. This does not mean the room is safe.`),
    a.acked_utc ? h("p", {}, "You have seen this alert.") : h("button", { onclick: () => acknowledge(a.id) }, "I have seen this"))));
}
const acknowledge = (id) => api(`api/alerts/${id}/ack`, { method: "POST" })
  .then(() => location.hash === "#alerts" && loadAlerts()).catch(showError);

/* ---------------------------------------------------------------- Manager: overview */
const zoneLabel = (id) => state?.zones.find((z) => z.zone_id === id)?.label ?? id;
const sentence = (text) => `${text[0].toUpperCase()}${text.slice(1)}`;

const RANGE = { air_temperature: ["temp_min_c", "temp_max_c"], relative_humidity: ["rh_min_pct", "rh_max_pct"] };
function outsideRange(c) {
  const [low, high] = RANGE[c.quantity] ?? [];
  return low && c.value !== null && (c.value < profile[low] || c.value > profile[high]);
}

let attentionKey = "";
function drawAttention() {
  const items = [];
  if (health.edge !== "running") items.push(["unknown", "The sensors have stopped", "Nothing is being measured, and gas is not being watched. Restart the edge process on the device."]);
  for (const a of state.alerts) {
    if (a.kind === "GAS_RESPONSE_ELEVATED") items.push(["gas", `${zoneLabel(a.zone_id)}: gas or smoke sensor is reacting`, "See the red notice above."]);
    else if (a.state === "active") items.push(["unknown", `${zoneLabel(a.zone_id)}: gas monitoring is unavailable`, `${sentence(a.reason)}. Nobody would be warned about gas there.`]);
  }
  for (const c of state.conditions) items.push(["comfort", `${zoneLabel(c.zone_id)}: ${c.label.toLowerCase().replace("your ", "the ")}`, `Since ${clockTime(c.started_utc)}.`]);
  const reported = new Set(state.conditions.map((c) => c.zone_id));
  for (const c of state.channels) {
    if (outsideRange(c) && !reported.has(c.zone_id)) items.push(["note", `${c.zone_label}: ${c.label.toLowerCase()} is outside the preferred range`, "It counts as a problem only if it lasts or moves further away."]);
  }
  for (const c of state.channels) {
    if (c.value === null && !c.hazard) items.push(["unknown", `${c.zone_label}: ${c.label.toLowerCase()} is not known`, `${sentence(c.reason)}.`]);
    else if ("STUCK" in c.flags || "DRIFT_CANDIDATE" in c.flags) items.push(["unknown", `${c.zone_label}: check the ${c.label.toLowerCase()} sensor`,
      "STUCK" in c.flags ? "It keeps repeating the same value." : "Its readings have slowly moved away from where they started."]);
  }
  if (health.hosted) items.push(["note", "Questions go to an online model", `Provider: ${health.provider}. On a free plan, people there may read them.`]);
  const key = JSON.stringify(items);
  if (key === attentionKey) return;
  attentionKey = key;
  put($("attention"), items.length ? items.map(([kind, title, more]) => h("li", { class: kind }, h("div", {}, h("b", {}, title), h("small", {}, more))))
    : h("li", { class: "note" }, h("div", {}, h("b", {}, "Nothing needs attention"), h("small", {}, "That does not mean the rooms are safe."))));
}

const minutes = (n) => (n < 90 ? `${n} min` : `${(n / 60).toFixed(1)} h`);
async function loadOverview() {
  overview = await api("api/overview");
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

// Rows are kept and updated in place, so a tooltip or keyboard focus survives the refresh.
const rows = new Map();
function drawReadings() {
  const zoneIndex = Object.fromEntries(state.zones.map((z, i) => [z.zone_id, i]));
  const order = [...state.channels].sort((a, b) => zoneIndex[a.zone_id] - zoneIndex[b.zone_id]);
  if (rows.size !== order.length || order.some((c) => !rows.has(c.channel_id))) {
    rows.clear();
    for (const c of order) {
      const row = { value: h("div", { class: "value" }), spark: h("div"), state: h("p", { class: "state" }) };
      const key = h("span", { class: "zone-key", style: `background:${zoneColour(zoneIndex[c.zone_id])}` });
      row.el = h("div", { class: "reading" }, h("div", { class: "what" }, h("b", {}, c.label), h("span", {}, key, c.zone_label)), row.spark, row.value, row.state);
      rows.set(c.channel_id, row);
    }
    put($("readings"), [...rows.values()].map((r) => r.el));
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
  for (const c of state.channels) series[c.channel_id] = await api(`api/series?window_s=1800&channel_id=${encodeURIComponent(c.channel_id)}`);
  drawSparks();
}
async function loadFaults() {
  const list = await api("api/dev/scenarios");
  put($("faults").querySelector(".buttons"), list.map((f) => h("button", { type: "button",
    onclick: () => api("api/dev/inject", { method: "POST", json: { scenario: f.id } }).then(() => notice(`Started: ${f.label}.`)).catch(showError) }, f.label)));
}

/* ---------------------------------------------------------------- questions */
const SUGGESTIONS = ["How are the rooms?", "What is the CO₂ level?", "Is there a gas leak?", "Is the living room humidity changing?"];
put($("suggestions"), SUGGESTIONS.map((q) => h("button", { type: "button", onclick: () => ask(q) }, q)));
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("question").value.trim();
  if (q) { ask(q); $("question").value = ""; }
});
const ask = (question) => api("api/ask", { method: "POST", json: { question } }).then(addAnswer).catch(showError);

function addAnswer(a) {
  const view = answerView(a), old = document.querySelector(`[data-ask="${a.ask_id}"]`);
  if (old) old.replaceWith(view); else $("answers").prepend(view);
  while ($("answers").children.length > 6) $("answers").lastElementChild.remove();
  if (a.pending) setTimeout(() => api(`api/ask/${a.ask_id}`).then(addAnswer).catch(showError), 1000);
}

/* ---------------------------------------------------------------- Manager: other pages */
const ALERT_TITLE = { GAS_RESPONSE_ELEVATED: "Gas or smoke sensor response elevated", GAS_MONITORING_UNAVAILABLE: "Gas monitoring unavailable" };
async function loadAlerts() {
  const { alerts, events } = await api("api/alerts");
  const seen = (who, utc) => `${who} ${utc ? `saw it at ${clockTime(utc)}` : "have not confirmed seeing it"}.`;
  put($("alert-list"), alerts.length ? alerts.map((a) => h("div", { class: `entry ${a.kind === "GAS_RESPONSE_ELEVATED" ? "gas" : ""}` },
    h("p", { class: "title" }, ALERT_TITLE[a.kind]), h("p", {}, a.text),
    h("p", { class: "quiet" }, `${new Date(a.raised_utc).toLocaleString()}. `,
      a.state === "active" ? "Happening now. " : `Ended at ${clockTime(a.cleared_utc)}. `, `Why: ${a.reason}.`),
    a.kind === "GAS_RESPONSE_ELEVATED" && h("p", { class: "quiet" }, `${seen("Residents", a.seen.resident)} ${seen("Staff", a.seen.staff)}`),
    a.kind === "GAS_RESPONSE_ELEVATED" && !a.seen.staff && h("button", { onclick: () => acknowledge(a.id) }, "I have seen this")))
    : h("p", { class: "quiet" }, "No alerts so far. That does not mean the rooms are safe."));
  put($("event-list"), events.length ? events.map((e) => h("div", { class: "entry" }, h("p", { class: "title" }, e.label),
    h("p", { class: "quiet" }, `${zoneLabel(e.zone_id)}, from ${clockTime(e.started_utc)}${e.ended_utc ? ` to ${clockTime(e.ended_utc)}` : ", still going"}.`)))
    : h("p", { class: "quiet" }, "No room has gone outside the preferred range yet."));
}

async function loadMeasure() {
  const inv = await api("api/inventory");
  const line = (d, c) => h("tr", {}, h("td", {}, c.measures), h("td", {}, d.zone), h("td", {}, d.model),
    h("td", {}, c.accuracy === null ? "Not stated" : c.unit === "%" ? `± ${c.accuracy}%` : `± ${c.accuracy} ${c.unit}`),
    h("td", {}, { none: "Not calibrated", factory: "Factory", field: "Calibrated here" }[c.calibration]));
  put($("can"), h("table", {}, h("thead", {}, h("tr", {}, ["Measures", "Room", "Sensor", "Could be off by", "Calibration"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, inv.devices.flatMap((d) => d.channels.map((c) => line(d, c))))));
  put($("cannot"), inv.cannot.map((c) => h("div", {}, h("dt", {}, c.label), h("dd", {}, c.reason))));
}

/* ---------------------------------------------------------------- start */
start().catch((e) => { $("signin").hidden = false; $("signin-error").textContent = e.message; });
setInterval(() => refresh().catch(() => {}), 10000);
