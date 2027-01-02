// The Engineer pages about every home at once: what to fix, every sensor, the equipment, and the system itself.
import { ago, api, clockTime, h, put, withUnit } from "../shared/dom.js";
import { done, icon, popup, sign, toast } from "../shared/ui.js";
import { electricity } from "../shared/electricity.js";
import { flagLabel } from "./answers.js";
import { at } from "./here.js";

const $ = (id) => document.getElementById(id);
const when = (utc) => new Date(utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const post = (path, json, home) => at(path, { method: "POST", json }, home);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const first = (text) => text[0].toUpperCase() + text.slice(1);
const share = (x) => `${(100 * x).toFixed(x === 1 ? 0 : 1)}%`;
const time = (s) => (s < 90 ? `${Math.round(s)} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${(s / 3600).toFixed(1)} h` : `${Math.round(s / 86400)} days`);
const table = (heads, body) => h("div", { class: "card scroll-x" }, h("table", { class: "points" }, h("thead", {}, h("tr", {}, heads.map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, body)));
const facts = (pairs) => h("dl", { class: "facts" }, pairs.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
let openHome = () => {}, fail = (e) => toast(e.message);
export function setUpkeep(actions) { ({ openHome, fail } = actions); }
const homeLink = (x, page = "sensors") => h("button", { type: "button", class: "link", title: `Open ${x.home}`, onclick: () => openHome(x.home_id, page) }, x.home);

// Tabs that filter a list. `kinds` is [key, label, test].
function tabs(box, kinds, chosen, items, choose) {
  put(box, kinds.map(([key, label, test]) => h("button", { type: "button", "aria-pressed": String(key === chosen), onclick: () => choose(key) }, `${label} ${items.filter(test).length}`)));
}

/* ---------------------------------------------------------------- faults */
const LEVEL = { 1: ["People are less protected", "gas", "warning"], 2: ["Not working", "warm", "tool"], 3: ["In doubt", "warm", "question"], 4: ["To do later", "", "list"] };
const FAULTS = [["all", "All", () => true], ...Object.entries(LEVEL).map(([n, [label]]) => [n, label, (f) => f.level === Number(n)])];
let level = "all";
const opened = new Set();
async function loadFaults() {
  const homes = await api("api/building/faults"), all = homes.flatMap((x) => x.faults.map((f) => ({ ...f, ...x, faults: null }))).sort((a, b) => a.level - b.level);
  const draw = () => {
    const now = all.filter((f) => f.level < 4);
    put($("faults-now"), now.length ? sign("tool", now[0].level === 1 ? "gas" : "warm") : sign("check", "right"),
      h("h2", {}, now.length ? `${plural(now.length, "fault")} to look at` : "No faults found"),
      h("p", { class: "quiet" }, `${plural(homes.length, "home")}, checked at ${clockTime(new Date())}. The most serious come first.`),
      h("button", { type: "button", class: "pill solid", onclick: () => loadFaults().then(() => done("Every home was checked again.")).catch(fail) }, "Check again"));
    tabs($("fault-tabs"), FAULTS, level, all, (key) => { level = key; draw(); });
    const list = all.filter(FAULTS.find(([key]) => key === level)[2]);
    put($("fault-list"), list.length ? h("div", { class: "card" }, list.map(faultRow)) : h("p", { class: "card quiet" }, "Nothing of this kind."));
  };
  draw();
}
function faultRow(f) {
  const [label, kind, mark] = LEVEL[f.level], key = `${f.home_id} ${f.kind} ${f.where}`;
  const el = h("details", { class: "fault", open: opened.has(key) }, h("summary", {}, sign(mark, kind),
    h("span", { class: "what" }, h("b", {}, f.title), h("small", {}, `${f.home}. ${f.where}${f.since_s === null ? "" : `, for ${time(f.since_s)}`}.`)), h("span", { class: `level l${f.level}` }, label), icon("next")),
  h("div", { class: "inside" }, h("p", {}, f.detail && h("b", {}, `${f.detail} `), f.means),
    h("div", {}, h("h3", {}, "Usual causes"), h("ul", {}, f.causes.map((c) => h("li", {}, c)))),
    h("div", {}, h("h3", {}, "Check in this order"), h("ol", {}, f.steps.map((c) => h("li", {}, c)))),
    h("div", { class: "buttons" }, f.level < 4 && h("a", { class: "pill", href: "#work" }, "What the app found"), f.channel_id && h("button", { type: "button", class: "pill solid", onclick: () => openHome(f.home_id, "sensors") }, "Open the sensor"),
      !["edge_stopped", "clock_wrong", "model_failing", "power_stays_on", "view_changed", "camera_blind", "sounds_different", "microphone_deaf"].includes(f.kind) && h("button", { type: "button", class: "pill", onclick: () => openHome(f.home_id, "trends") }, "See the trend"),
      (f.kind.startsWith("equipment") || f.kind === "power_stays_on") && h("a", { class: "pill", href: "#equipment" }, "Equipment"), ["view_changed", "camera_blind"].includes(f.kind) && h("a", { class: "pill", href: "#cameras" }, "Cameras"), ["sounds_different", "microphone_deaf"].includes(f.kind) && h("a", { class: "pill", href: "#sounds" }, "Sounds"), f.kind === "model_failing" && h("button", { type: "button", class: "pill", onclick: () => openHome(f.home_id, "answers") }, "Open the answers"),
      f.board && h("a", { class: "pill", href: f.board, target: "_blank", rel: "noopener" }, "Open the virtual board"),
      f.channel_id && h("button", { type: "button", class: "pill", onclick: () => serviceBox({ ...f, label: f.where }, () => {}) }, "Service log"))));
  el.addEventListener("toggle", () => opened[el.open ? "add" : "delete"](key));
  return el;
}

/* ---------------------------------------------------------------- every sensor */
function healthOf(s) {
  if (s.status === "silent") return [0, "", "unknown", "Not known. The edge process is not running"];
  if (["missing", "stale", "invalid"].includes(s.status)) return [1, "", "unknown", s.reason ? first(s.reason) : "Not answering"];
  if (s.needs_burn_in) return [2, "sensor", "warm", "Needs its first long warm-up"];
  const flags = Object.keys(s.flags).filter((f) => f !== "UNCALIBRATED");
  if (flags.length) return [3, "warning", "warm", flags.map(flagLabel).join(", ")];
  if (s.certainty === "unsure") return [3, "question", "warm", "Our network doubts it"];
  if (!s.calibrated) return [4, "sensor", "", "Works, not calibrated"];
  return [5, "check", "right", "Works"];
}
const CLIMATE = ["air_temperature", "relative_humidity"];
const POINTS = [["all", "All", () => true], ["fix", "To look at", (s) => s.health[0] < 4], ["safety", "Safety", (s) => s.hazard], ["climate", "Climate", (s) => CLIMATE.includes(s.quantity)],
  ["other", "Air and other", (s) => !s.hazard && !CLIMATE.includes(s.quantity)]];
let points = "all";
const reading = (s) => (s.private ? "Shown in the home only" : s.value === null ? "Not known" : s.state_label ?? withUnit(s.value, s.decimals, s.unit.startsWith("×") ? "×" : s.unit));
async function loadHealth() {
  loadLive().catch(fail);
  const homes = await api("api/building/sensors");
  const all = homes.flatMap((x) => (x.sensors ?? []).map((s) => ({ ...s, ...x, sensors: null, health: healthOf(s) }))).sort((a, b) => a.health[0] - b.health[0]);
  const urgent = all.filter((s) => s.health[0] < 4), silent = homes.filter((x) => !x.sensors), again = () => loadHealth().catch(fail);
  const draw = () => {
    put($("health-now"), urgent.length || silent.length ? sign("tool", "warm") : sign("check", "right"),
      h("h2", {}, urgent.length ? `${plural(urgent.length, "sensor")} of ${all.length} to look at` : `All ${all.length} sensors answer`),
      h("p", { class: "quiet" }, `${plural(homes.length, "home")}, checked at ${clockTime(new Date())}. ${silent.map((x) => `${x.home} has never been started.`).join(" ")}`),
      h("button", { type: "button", class: "pill solid", onclick: () => loadHealth().then(() => done("Every sensor was checked again.")).catch(fail) }, "Check all"));
    tabs($("health-tabs"), POINTS, points, all, (key) => { points = key; draw(); });
    put($("health-list"), table(["Home", "Sensor", "Now", "How it is", "Used, last hour", "Last service", ""], all.filter(POINTS.find(([key]) => key === points)[2]).map((s) => h("tr", {},
      h("th", { scope: "row" }, homeLink(s)), h("td", {}, h("b", {}, s.channel_id), h("small", {}, `${s.model}, ${s.zone_label.toLowerCase()}`)), h("td", { class: "number" }, reading(s)),
      h("td", {}, h("span", { class: "how" }, sign(s.health[1], s.health[2]), s.health[3])),
      h("td", { class: "number" }, s.used === null ? "None" : share(s.used), h("small", {}, Object.entries(s.failed).map(([f, n]) => `${n} × ${flagLabel(f).toLowerCase()}`).join(", "))),
      h("td", {}, s.serviced_utc ? when(s.serviced_utc) : "None noted"), h("td", {}, h("button", { type: "button", class: "pill", onclick: () => serviceBox(s, again) }, "Service log"))))));
  };
  draw();
}

// The newest value of everything, room by room, as on an instrument panel: short names, the number as the sensor gives it, and its unit.
const SHORT = { air_temperature: "Temp", relative_humidity: "RH", co2: "CO₂", pm25: "PM2.5", voc_index: "VOC index", illuminance: "Light", air_pressure: "Pressure", motion_detected: "Motion",
  sound_relative: "Noise", sound_level_db: "Noise", gas_response_ratio: "Gas", gas_threshold_output: "Gas, digital", electricity_used: "Energy" };
function gauge(name, number, unit, foot, kind = "", title = null) {
  return h("div", { class: `gauge ${kind}`, title }, h("dt", {}, name), h("dd", {}, h("b", {}, number), unit && h("span", {}, ` ${unit}`)), h("small", {}, foot));
}
function sensorGauge(x) {
  const flags = Object.keys(x.flags).filter((f) => f !== "UNCALIBRATED").map(flagLabel), lost = x.value === null;
  const number = lost ? "– –" : x.value.toFixed(x.decimals), unit = lost || x.state_label ? "" : x.unit.startsWith("×") ? "Rs/R0" : x.unit;
  const foot = lost ? (x.status === "silent" ? "No signal" : x.reason ? first(x.reason) : "No reading")
    : [x.state_label ?? (x.accuracy !== null && `± ${x.accuracy}`), ago(x.age_s), ...flags, x.certainty === "unsure" && "doubted"].filter(Boolean).join(", ");
  return gauge(SHORT[x.quantity] ?? x.label, number, unit, foot, lost ? "lost" : flags.length || x.certainty === "unsure" ? "doubt" : "", x.channel_id);
}
export async function loadLive() {
  const homes = await api("api/building/readings");
  put($("live-list"), homes.flatMap((x) => (x.rooms ?? []).map((r) => h("section", { class: "card panel" }, h("h3", {}, r.zone_label, h("small", {}, x.home)),
    h("dl", {}, r.sensors.map(sensorGauge),
      r.dew_point !== null && gauge("Dew point", r.dew_point.toFixed(1), "°C", "calculated"),
      r.set_c !== null && gauge("Set point", r.set_c.toFixed(1), "°C", "target"))))));
}
async function serviceBox(s, then) {
  try {
    const list = (await at("api/service", {}, s.home_id)).filter((x) => x.channel_id === s.channel_id);
    const text = h("textarea", { rows: 2, maxlength: 500, "aria-label": "What was done", placeholder: "Cleaned it and checked the wiring." });
    const el = popup(`${s.home}, ${s.channel_id}`, h("div", { class: "column" }, text,
      h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: async () => {
        if (!text.value.trim()) return;
        try { await post("api/service", { text: text.value, channel_id: s.channel_id }, s.home_id); el.close(); done("Added to the service log."); then(); } catch (e) { fail(e); }
      } }, "Add to the log"),
      list.length ? h("ul", { class: "log" }, list.map((x) => h("li", {}, h("small", {}, when(x.ts_utc)), x.text))) : h("p", { class: "quiet" }, "Nothing has been noted for this sensor.")));
  } catch (e) { fail(e); }
}

/* ---------------------------------------------------------------- equipment */
const DOING = { cooling: ["Cooling", "blue"], heating: ["Heating", "warm"], on: ["On", "blue"], idle: ["Resting", ""], off: ["Off", ""], held: ["Held", "warm"], failed: ["Does not answer", "gas"], changing: ["Changing", ""], unknown: ["Not known", "unknown"] };
const degrees = (x) => (x === null || x === undefined ? "" : `${Number(x).toFixed(1)} °C`);
// How far the room moves in the first half hour of a run, against the first good runs that we know.
const STRENGTH = { quiet: ["", "unknown", "No runs to go by lately"], unfit: ["", "unknown", "Cannot be judged in this room"], same: ["check", "right", "No loss seen"] };
function strengthNow(x, needs) {
  if (x.state === "weaker") return ["warning", "warm", `${Math.round(100 * x.lost)}% weaker`];
  return x.state === "learning" ? ["", "unknown", `Learning, ${x.learned} of ${needs} starts`] : STRENGTH[x.state];
}
function strength(s) {
  if (!s) return "";
  const list = s.states.length ? s.states : [{ state: "learning", learned: 0 }];
  return list.map((x) => { const [mark, kind, text] = strengthNow(x, s.needs); return h("span", { class: "how" }, sign(mark, kind), h("span", {}, list.length > 1 ? `${DOING[x.doing][0]}: ${text}` : text, s.note && h("small", {}, "From a recording"))); });
}
const month = (m) => new Date(`${m}-15T12:00`).toLocaleDateString([], { month: "long", year: "numeric" });
const strengthBox = (s) => [h("h3", {}, "Is it getting weaker?"),
  h("p", {}, `A run counts when the equipment had rested for an hour and then ran for half an hour. The first ${s.needs} such runs say what is usual. Six newer ones are compared with them. This cannot tell how long it will still work.`),
  s.note && h("p", { class: "quiet" }, s.note),
  s.months.length ? h("div", { class: "scroll" }, h("table", { class: "points" }, h("thead", {}, h("tr", {}, ["Month", "What", "Runs that count", "Room moved in half an hour"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, s.months.toReversed().map((m) => h("tr", {}, h("td", {}, month(m.month)), h("td", {}, DOING[m.doing][0]), h("td", { class: "number" }, String(m.starts)), h("td", { class: "number" }, degrees(m.moved_c))))))) : h("p", { class: "quiet" }, "No run counted so far.")];
async function loadEquipment() {
  const [homes, central, power] = await Promise.all([api("api/building/equipment"), api("api/building/air-units"), api("api/building/electricity")]);
  drawMeters(power.flatMap((x) => (x.meters ?? []).map((m) => ({ ...m, home: x.home }))));
  drawAirUnits(central.flatMap((x) => (x.units ?? []).map((u) => ({ ...u, home_id: x.home_id, home: x.home }))));
  const all = homes.flatMap((x) => (x.equipment ?? []).map((q) => ({ ...q, ...x, equipment: null })));
  const busy = all.filter((q) => ["cooling", "heating", "on"].includes(q.doing)).length, bad = all.filter((q) => q.doing === "failed" || q.reason && /not changing/.test(q.reason));
  put($("equipment-now"), sign("air", bad.length ? "warm" : "blue"), h("h2", {}, bad.length ? `${plural(bad.length, "unit")} with a problem` : `${busy} of ${plural(all.length, "unit")} running`),
    h("p", { class: "quiet" }, "The edge process switches these, for what a person set or for Auto. Nothing can be switched from this page."),
    h("button", { type: "button", class: "pill solid", onclick: () => loadEquipment().catch(fail) }, "Check again"));
  put($("equipment-list"), all.length ? table(["Home", "Equipment", "Now", "Set to", "Room", "Ran, last 24 h", "Starts", "Strength", "Set by", ""], all.map((q) => h("tr", {}, h("th", { scope: "row" }, homeLink(q, "trends")),
    h("td", {}, h("b", {}, first(q.label)), h("small", {}, `${q.zone_label}. ${q.driver.startsWith("sim") ? "Prototype" : q.driver}`)),
    h("td", {}, h("span", { class: "how" }, sign(q.doing === "failed" ? "close" : "power", DOING[q.doing][1]), h("span", {}, DOING[q.doing][0], h("small", {}, q.reason ?? "")))),
    h("td", { class: "number" }, q.limits ? (q.target === null ? "Off" : degrees(q.target)) : ""), h("td", { class: "number" }, q.limits ? degrees(q.temp) || "Not known" : ""),
    h("td", { class: "number" }, q.ran_s ? time(q.ran_s) : "Not at all", h("small", {}, q.ran_s > 860 ? share(q.ran_s / 86400) : "")), h("td", { class: "number" }, String(q.starts)), h("td", {}, strength(q.strength)), h("td", {}, q.auto ? "Auto" : "By hand"),
    h("td", {}, h("button", { type: "button", class: "pill", onclick: () => equipmentBox(q) }, "History"))))) : h("p", { class: "card quiet" }, "No home has equipment that can be set from here."));
}
function drawMeters(meters) {
  put($("meters"), meters.length > 0 && h("h2", {}, "Electricity"), meters.map((m) => h("div", { class: "card" },
    h("div", { class: "how" }, sign(m.answers ? "plug" : "", m.answers ? (m.extra ? "warm" : "right") : "unknown"), h("h3", {}, `${m.home}: ${m.label[0].toLowerCase()}${m.label.slice(1)}`)),
    m.private ? h("p", {}, `${m.answers ? "The meter answers." : "The meter does not answer."} ${m.private}`) : electricity(m),
    m.extra && h("a", { class: "pill", href: "#work" }, "What the app found"))));
}
const POINT = { supply: "Supply air", supply_set: "Supply air target", outdoor: "Outdoor air", mixed: "Mixed air", return: "Return air", fan: "Fan", cooling: "Cooling valve", heating: "Heating valve", damper: "Outdoor air damper", occupied: "In use" };
const pointNow = (p) => (p.value === null ? "Not known" : p.unit === "degC" ? degrees(p.value) : p.unit === "pct" ? `${Math.round(p.value)}%` : p.value >= 0.5 ? "On" : "Off");
function drawAirUnits(units) {
  put($("air-units"), units.length > 0 && h("h2", {}, "Central air units"), units.map((u) => h("div", { class: "card" },
    h("div", { class: "how" }, sign(u.broken.length ? "warning" : "air", u.broken.length ? "warm" : u.judged ? "right" : "unknown"), h("h3", {}, `${u.home}: ${u.label}`)),
    h("p", {}, u.broken.length ? `${plural(u.broken.length, "rule")} broken.` : u.judged ? "No rule was broken in the time that was looked at. That does not prove that the unit is fine." : "It has not run steadily for long enough to be judged."),
    u.origin === "replay" && h("p", { class: "quiet" }, `A recording, not a unit of this building${u.speed !== 1 ? `. It plays ${u.speed} times faster` : ""}.`),
    u.broken.length > 0 && h("ul", {}, u.broken.map((b) => h("li", {}, b))),
    facts(u.points.map((p) => [POINT[p.point], pointNow(p)])),
    h("p", { class: "quiet" }, u.learned ? "It is compared with its own good days." : "Its good days have not been recorded, so only larger faults are seen."),
    u.broken.length > 0 && h("a", { class: "pill", href: "#work" }, "What the app found"))));
}
const equipmentBox = (q) => popup(`${q.home}, ${q.zone_label.toLowerCase()}: ${q.label}`, h("div", { class: "column" },
  facts([["Driver", q.driver], ["Wiring", Object.entries(q.wiring).map(([k, v]) => `${k} ${v}`).join(", ") || "None, prototype"], ...(q.limits ? [["Can be set", `${q.limits[0]} to ${q.limits[1]} °C`], ["Rest between starts", time(q.rest_s)], ["Must help within", time(q.helps_within_s)]] : []),
    ...(q.ahead ? [["Plans ahead", q.ahead.error_c === undefined ? "Yes, prototype only. There is no plan now" : `Yes, prototype only. It learned this room from ${q.ahead.days} days, and is usually ${q.ahead.error_c} °C off over a day`]] : [])]),
  q.strength && strengthBox(q.strength), h("h3", {}, "What it did, newest first"), q.log.length ? h("div", { class: "scroll" }, h("table", { class: "points" }, h("thead", {}, h("tr", {}, ["When", "What", "Set to", "Room", "Why"].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, q.log.map((r) => h("tr", {}, h("td", {}, when(r.ts_utc)), h("td", {}, DOING[r.doing][0]), h("td", { class: "number" }, degrees(r.target_c)), h("td", { class: "number" }, degrees(r.temp_c)), h("td", {}, r.reason ?? (r.target_c == null ? "Switched by hand" : "Keeps the temperature that was set by hand"))))))) : h("p", { class: "quiet" }, "Nothing in the last day.")), { wide: true });

/* ---------------------------------------------------------------- AI */
const seconds = (ms) => (ms === null ? "None" : ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`);
export async function drawAi(RULE) {
  const a = await at("api/ai"), tile = (value, label) => h("div", { class: "card tile" }, h("b", {}, value), h("span", {}, label));
  put($("ai-now"), h("p", { class: "quiet" }, `Models, in the order they are asked: ${[...a.models.map((m) => `${m.name}${m.hosted ? " (online)" : ""}`), "built-in answers"].join(", ")}. The numbers are for the last ${plural(a.answers, "answer")} of this home.`),
    h("div", { class: "tiles" }, tile(`${a.by_model} of ${a.answers}`, "written by a model"), tile(String(a.fallback), "times a model gave nothing we could show"),
      tile(a.by_model ? share(a.first_try / a.by_model) : "None", "in the right format at the first try"), tile(seconds(a.median_ms), `usual time of a model. Slowest: ${seconds(a.slowest_ms)}`),
      tile(String(a.blocked), "statements stopped by the checks"), tile(String(a.reworded), "statements shown in our words")),
    Object.keys(a.rules).length > 0 && h("details", { class: "card more" }, h("summary", {}, "Which checks stepped in"), h("div", { class: "scroll" }, h("table", { class: "points" }, h("thead", {}, h("tr", {}, ["Check", "What it means", "Stopped", "Reworded"].map((t) => h("th", { scope: "col" }, t)))),
      h("tbody", {}, Object.entries(a.rules).map(([r, n]) => h("tr", {}, h("th", { scope: "row" }, r), h("td", {}, RULE[r]), h("td", { class: "number" }, n.reject), h("td", { class: "number" }, n.accept_templated))))))),
    a.worded.orders > 0 && h("div", { class: "card" }, h("h2", {}, "Findings of work orders, put into sentences"),
      h("p", {}, `A model worded ${a.worded.by_model} of ${plural(a.worded.orders, "work order")}. Usual time: ${seconds(a.worded.median_ms)}. Where too little passed the checks, the page Work shows our own words.`),
      a.worded.stopped.length > 0 && h("details", { class: "more" }, h("summary", {}, `Sentences that the checks stopped: ${a.worded.stopped.length}`), h("p", { class: "quiet" }, "This is unchecked text of a model. Nobody else sees it."),
        h("ul", { class: "found" }, a.worded.stopped.map((d) => h("li", {}, `“${d.text}”`, h("small", {}, ` ${d.rule}: ${d.detail}.`)))))));
}

/* ---------------------------------------------------------------- system */
const ORIGIN = { sim: "Prototype", live: "Real sensors", replay: "Replayed" }, MODE = { demo: "On-screen demo", kit: "Virtual kit", full: "Virtual full scale", live: "Real sensors" };
const size = (b) => (b < 1e6 ? `${Math.round(b / 1e3)} kB` : `${(b / 1e6).toFixed(1)} MB`);
async function loadSystem() {
  const x = await api("api/building/system"), sum = (k) => x.homes.reduce((n, v) => n + v[k], 0), up = x.homes.filter((v) => v.edge === "running").length;
  const screens = x.homes.flatMap((v) => v.screens), awake = screens.filter((v) => v.seen_utc && Date.now() - new Date(v.seen_utc) < 180000).length, failed = sum("failed_checks");
  const stage = (ok, title, value, about) => h("li", { class: "card" }, sign(ok ? "check" : "warning", ok ? "right" : "warm"), h("b", {}, title), h("strong", {}, value), h("small", {}, about));
  put($("system-path"), stage(sum("answering") === sum("sensors") && up === x.homes.length, "Sensors", `${sum("answering")} of ${sum("sensors")}`, "answer now"), stage(up === x.homes.length, "Edge processes", `${up} of ${x.homes.length}`, "run. They measure and raise the gas alarm, and need nothing after this step"),
    stage(sum("readings") > 0 && failed / sum("readings") < 0.05, "Quality checks", `${failed} of ${sum("readings")}`, "readings of the last minute failed"), stage(true, "Web server", time(x.app.up_s), "since it started. It asks the model and checks each answer"),
    stage(true, "Screens", `${awake} of ${screens.length}`, "connected screens were seen in the last 3 minutes"));
  put($("system-homes"), table(["Home", "Readings from", "Edge process", "Sensors", "Gas", "Readings a minute", "Clock", "Stored", "Set-up"], x.homes.map((v) => h("tr", {}, h("th", { scope: "row" }, homeLink(v)),
    h("td", {}, MODE[v.mode], h("small", {}, v.board_age_s === null ? ORIGIN[v.origin] ?? "" : `The board spoke ${ago(v.board_age_s)}`)),
    h("td", {}, h("span", { class: "how" }, v.edge === "running" ? sign("check", "right") : sign("", "unknown"), h("span", {}, { running: "Runs", silent: "Silent", never_started: "Never started" }[v.edge], h("small", {}, v.heartbeat_age_s === null ? "" : `Heartbeat ${ago(v.heartbeat_age_s)}`)))),
    h("td", { class: "number" }, `${v.answering} of ${v.sensors}`), h("td", {}, { watching: "Watched", unavailable: "Not watched", not_installed: "No sensor" }[v.gas]), h("td", { class: "number" }, String(v.readings), h("small", {}, v.failed_checks ? `${v.failed_checks} failed a check` : "")),
    h("td", {}, v.clock_ok === null ? "Not known" : v.clock_ok ? "Set" : "Not set"), h("td", { class: "number" }, size(v.size_bytes), h("small", {}, v.stored ? `${v.stored.toLocaleString()} readings` : "")),
    h("td", {}, v.inventory ?? "None", h("small", {}, v.settings ? `Alarm on: ${v.settings.outputs.join(", ").replaceAll("_", " ")}` : ""))))));
  const pct = (n) => `${Math.round(100 * n)}%`;
  put($("system-parts"), h("div", { class: "card" }, h("h2", {}, "Links"), facts([["Link to the virtual boards", x.boards ? `${x.boards.connected ? "Connected" : "Not connected"}, ${x.boards.server}` : "Off"], ["Room history, one week", x.history === null ? "Off. Only this computer's own files are used" : x.history ? "Saving" : "Does not answer"],
    ["Open to anyone with the link", x.app.demo ? "Yes, this is the demo" : "No"], ["Runs on", `${x.app.machine}, Python ${x.app.python}`]])),
  h("div", { class: "card" }, h("h2", {}, "Settings in force"), facts([["\"Fairly sure\" from", `${pct(x.rules.fairly_from)} chance that the sensor is wrong`], ["\"Not sure\" from", `${pct(x.rules.unsure_from)}`], ["Auto stops relying on it from", pct(x.rules.auto_until)],
    ["Emergency number", [...new Set(x.homes.map((v) => v.settings?.emergency_number).filter(Boolean))].join(", ") || "Not known"], ["Limits of each sensor", "Open it on the page Sensors"]])),
  h("div", { class: "card" }, h("h2", {}, "Building model"), h("p", {}, "Homes, rooms, sensors and equipment, and how they belong together, with the plans in use, in the open format Brick. Other building software can read it."),
    h("a", { class: "pill", href: "/api/building/model.ttl", download: "building.ttl" }, "Download")));
}

export const UPKEEP = {
  faults: ["Faults", "tool", "What to fix, the most serious first. Open one for its usual causes and what to check.", loadFaults],
  health: ["Sensors", "sensor", "The live value, unit and accuracy of every measuring point. Open a home for its live values, checks and wiring.", loadHealth],
  equipment: ["Equipment", "air", "Everything that cools, heats or moves air: what it does, why, and how hard it worked.", loadEquipment],
  system: ["System", "list", "The way of a reading from the sensor to the screen, and the parts that carry it.", loadSystem],
};
