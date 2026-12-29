// The pages about every home at once: which needs a person, what tenants wrote, their screens, all sensors.
import { ago, api, clockTime, h, put } from "../shared/dom.js";
import { icon, popup, sign, toast } from "../shared/ui.js";
import { flagLabel } from "./answers.js";
import { at } from "./here.js";

const $ = (id) => document.getElementById(id);
const when = (utc) => new Date(utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const since = (utc) => (utc ? ago((Date.now() - new Date(utc)) / 1000) : "never");
const post = (path, json, home) => at(path, { method: "POST", json }, home);
const plural = (n, one, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
let building = null, openHome = () => {}, fail = (e) => toast(e.message);
export function setUp(actions) { ({ openHome, fail } = actions); }

/* ---------------------------------------------------------------- homes */
// What is wrong in a home, worst first: [mark, kind of mark, words].
export function problems(home) {
  const out = [];
  if (home.alerts.some((a) => a.active) && home.edge === "running") out.push(["warning", "gas", "Gas or smoke sensor is reacting"]);
  if (home.smell) out.push(["warning", "gas", `Someone reported a smell of gas or smoke at ${clockTime(home.smell.ts_utc)}`]);
  if (home.alerts.some((a) => !a.active)) out.push(["warning", "gas", "The gas sensor reacted earlier. Confirm that you have seen it"]);
  if (home.edge === "never_started") return [...out, ["", "unknown", home.mode === "live" && home.modes.length > 1 ? "Set to real sensors, but none has answered yet" : "Its sensors have never been started"]];
  if (home.edge !== "running") return [...out, ["", "unknown", "Nothing is being measured, and gas is not being watched"]];
  if (home.gas === "unavailable") out.push(["", "unknown", "Gas monitoring is not available"]);
  const lost = home.sensors.total - home.sensors.answering;
  if (lost) out.push(["", "unknown", `${lost} of ${plural(home.sensors.total, "sensor")} not answering`]);
  for (const r of home.rooms) if (r.climate?.doing === "failed") out.push(["air", "warm", `${r.label}: the ${r.climate.label} does not answer`]);
  for (const r of home.rooms) if (r.climate?.helps === false) out.push(["tool", "warm", `${r.label}: the ${r.climate.label} runs, but does not help`]);
  if (home.messages.new) out.push(["mail", "blue", plural(home.messages.new, "new message")]);
  for (const r of home.rooms) if (r.conditions.length) out.push(["temperature", "warm", `${r.label}: ${r.summary[0].toLowerCase()}${r.summary.slice(1).replace("your ", "the ")}`]);
  return out;
}

const FILTERS = [["all", "All homes", () => true], ["attention", "Needs attention", (home) => problems(home).length > 0],
  ["messages", "Has open messages", (home) => home.messages.open > 0]];
let filter = "all", wanted = "";
const rows = new Map();

const CONDITION = { too_warm: "warmer than people prefer", too_cold: "colder than people prefer", too_humid: "more humid than people prefer", too_dry: "drier than people prefer", high_co2: "high in CO₂", hot_and_humid: "hot and humid" };
// The same trouble in several homes at once has its cause outside them, more often than not.
function sharedCause() {
  const where = new Map();
  for (const home of building.homes) for (const c of new Set(home.rooms.flatMap((r) => r.conditions))) where.set(c, [...(where.get(c) ?? []), home.label]);
  const [worst] = [...where].filter(([, homes]) => homes.length > 1).sort((a, b) => b[1].length - a[1].length);
  $("shared-cause").hidden = !worst;
  if (worst) put($("shared-cause"), h("div", { class: "card shared" }, sign("building", "warm"), h("span", { class: "what" },
    h("b", {}, `${worst[1].length} homes at once: ${CONDITION[worst[0]] ?? worst[0].replaceAll("_", " ")}`),
    h("small", {}, `${worst[1].join(", ")}. The cause may be outside the homes, such as the weather or something they share.`))));
}

export function drawHomes(data) {
  building = data;
  if ($("page-homes").hidden) return;
  sharedCause();
  put($("home-tabs"), FILTERS.map(([id, label, test]) => h("button", { type: "button", "aria-pressed": String(id === filter),
    onclick: () => { filter = id; drawHomes(building); } }, `${label} (${building.homes.filter(test).length})`)));
  const test = FILTERS.find(([id]) => id === filter)[2];
  const shown = building.homes.filter((home) => test(home) && `${home.label} ${home.floor ?? ""} ${home.rooms.map((r) => r.label).join(" ")}`.toLowerCase().includes(wanted));
  for (const home of shown) {
    const row = rows.get(home.home_id) ?? { el: h("button", { type: "button", class: "card home", onclick: () => openHome(home.home_id) }) };
    rows.set(home.home_id, row);
    const wrong = problems(home), key = JSON.stringify([wrong, home.rooms, home.gas, home.mode]);
    if (key === row.key) continue;
    row.key = key;
    put(row.el, wrong.length ? sign(wrong[0][0], wrong[0][1]) : sign("check", "right"),
      h("span", { class: "what" }, h("b", {}, home.label), h("small", {}, home.floor ?? ""), modePill(home)),
      h("span", { class: "wrong" }, wrong.length ? wrong.slice(0, 3).map(([, , text]) => h("span", {}, text)) : h("span", { class: "quiet" }, "Nothing needs attention"),
        wrong.length > 3 && h("small", {}, `and ${wrong.length - 3} more`)),
      h("span", { class: "chips" }, home.rooms.map(chip)), icon("next"));
  }
  const order = shown.map((home) => rows.get(home.home_id).el);
  if (!order.length) put($("home-list"), h("p", { class: "card quiet" }, wanted ? "No home matches that." : "No home here. That does not mean the rooms are safe."));
  else if (order.length !== $("home-list").children.length || order.some((el, i) => $("home-list").children[i] !== el)) put($("home-list"), order);
}
function chip(r) {
  const [t, rh] = ["air_temperature", "relative_humidity"].map((q) => r.readings.find((x) => x.quantity === q)?.value ?? null);
  const set = r.climate?.target_c;
  return h("span", { class: "chip" }, h("small", {}, r.label),
    h("b", {}, t === null ? "Not known" : `${t.toFixed(1)}°`, rh !== null && `  ${Math.round(rh)}%`),
    h("small", {}, !r.climate ? "" : set === null || set === undefined ? "Off" : `Set to ${set}°`));
}
$("home-search").addEventListener("input", (e) => { wanted = e.target.value.trim().toLowerCase(); if (building) drawHomes(building); });
$("home-search-icon").append(icon("search"));

/* ---------------------------------------------------------------- modes: where the readings come from */
// [name, icon, what it is, what to do with it]. Everything but "live" is simulated.
export const SOURCES = {
  demo: ["On-screen demo", "home", "Simulated sensors. Nothing to set up.", "Press + and − on the tenant's own screen."],
  kit: ["Virtual kit", "sensor", "A simulated Raspberry Pi with only the parts we own.", "Open the board in your browser and move its sensors."],
  full: ["Virtual full scale", "building", "A simulated Raspberry Pi with the best set of parts we would build.", "Open the board in your browser and move its sensors."],
  live: ["Real sensors", "plug", "A real Raspberry Pi with real parts.", "Wire it once. It then sends its readings here."] };
const GUIDE = "https://github.com/Nehagowda06/SIC/blob/feat/m0-foundation/deploy/README.md";
export const modePill = (x) => h("span", { class: `mode ${x.mode}` }, SOURCES[x.mode][0]);
const has = (x, mode) => x.mode === mode || x.modes.includes(mode);
const setMode = (mode, homes) => api("api/building/mode", { method: "PUT", json: { mode, homes } })
  .then(() => toast(`${homes.length === 1 ? building.homes.find((x) => x.home_id === homes[0]).label : "Every home"} now uses: ${SOURCES[mode][0]}.`)).catch(fail);
const byLabel = (homes) => [...homes].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
// The screen's own address. Without --demo it opens for signed-in staff only, and only on Demo.
const address = (x) => new URL(`../tenant/${x.home_id}/`, location.href).href;
const link = (href, name, text, kind = "") => h("a", { class: `pill ${kind}`, href, target: "_blank", rel: "noopener" }, icon(name), text);
const steps = (list) => h("ol", { class: "steps" }, list.map((x) => h("li", {}, x)));

// What to do next in the mode a home is in.
function nextStep(x) {
  const screen = link(address(x), "compare", "Open the tenant's screen", x.mode === "demo" ? "solid" : "");
  if (x.real_alert) return [h("p", { class: "status bad" }, "The real gas sensor is reacting, so this home stays on real sensors until the alert ends."), screen];
  if (x.mode === "demo") return [h("p", { class: "status good" }, "Ready."), steps(["Open the tenant's screen.", "Under Try it, change the temperature or start a gas alert.", "Watch this dashboard follow."]), screen];
  if (x.mode in x.boards) {
    const b = x.boards[x.mode];
    return [h("p", { class: `status ${b.sending ? "good" : "wait"}` }, b.sending ? "The board is connected. Its sensors change this home." : "Waiting for the board. It is not running yet."),
      !b.sending && steps(["Open the board (on a computer, not a phone).", "Press Fork to edit, then Run.", "Press Allow, so that it may reach this app.", "Click a sensor and move its slider."]),
      b.link && link(b.link, "sensor", `Open the ${SOURCES[x.mode][0].toLowerCase()} board`, "solid"), screen];
  }
  const on = x.edge !== "never_started" && x.sensors.answering;
  return [h("p", { class: `status ${on ? "good" : "wait"}` }, on ? `Connected. ${x.sensors.answering} of ${x.sensors.total} real sensors answer.` : "Waiting for a Raspberry Pi. No real sensor answers yet."),
    !on && steps(["Wire the sensors to the Raspberry Pi.", "Run the set-up on it.", "Give it this website's address and its token. Then it connects by itself."]),
    !on && link(GUIDE, "tool", "Open the step-by-step guide", "solid"), screen];
}

let modesKey = "";
async function loadModes() { modesKey = ""; if (building) drawModes(building); }
export function drawModes(data) {
  building = data;
  if ($("page-modes").hidden) return;
  const homes = byLabel(building.homes), key = JSON.stringify(homes.map((x) => [x.home_id, x.mode, x.modes, x.boards, x.edge, x.sensors, x.real_alert]));
  if (key === modesKey) return;
  modesKey = key;
  put($("mode-cards"), Object.entries(SOURCES).map(([id, [name, mark, what, how]]) => {
    const can = homes.filter((x) => has(x, id)), now = homes.filter((x) => x.mode === id), all = now.length === homes.length;
    return h("div", { class: `card mode-card ${now.length ? "on" : ""}` }, sign(mark, now.length ? "blue" : ""), h("h2", {}, name), h("p", {}, what), h("p", { class: "quiet" }, how),
      h("p", { class: "in-use" }, now.length ? `In use: ${all ? "every home" : now.map((x) => x.label).join(", ")}` : "Not in use"),
      h("button", { type: "button", class: `pill ${all ? "" : "solid"}`, disabled: all || !can.length, onclick: () => setMode(id, can.map((x) => x.home_id)) },
        !can.length ? "Not switched on here" : all ? "In use" : can.length === homes.length ? "Use for every home" : `Use for ${plural(can.length, "home")}`),
      !can.length && h("small", { class: "quiet" }, id === "live" ? "Add live: to a home in config/homes.yaml." : "Start the app with --boards."));
  }));
  put($("mode-list"), homes.map((x) => h("div", { class: "card" },
    h("div", { class: "row" }, h("h2", {}, x.label), h("div", { class: "segments", role: "group", "aria-label": `Mode of ${x.label}` },
      Object.entries(SOURCES).map(([id, [name]]) => h("button", { type: "button", disabled: !has(x, id), "aria-pressed": String(x.mode === id), onclick: () => x.mode !== id && setMode(id, [x.home_id]) }, name)))),
    h("div", { class: "next-step" }, nextStep(x)))));
}

/* ---------------------------------------------------------------- messages */
const STATES = [["new", "New"], ["seen", "Seen"], ["working", "Working on it"], ["done", "Done"]];
const KIND_ICON = { too_hot: "hot", too_cold: "cold", damp: "damp", broken: "tool", screen: "sensor", other: "ask", smell: "warning" };
let box = "open", messages = [], from = "all";

async function loadMessages() {
  messages = await api("api/building/messages");
  drawMessages();
  drawNoticeForm();
}
// Something changed in some home. Never redraw under a person who is typing.
export function messagesChanged() {
  if ($("page-messages").hidden || $("message-list").contains(document.activeElement) && /TEXTAREA|INPUT/.test(document.activeElement.tagName)) return;
  api("api/building/messages").then((m) => { messages = m; drawMessages(); }).catch(fail);
}
function drawMessages() {
  const open = messages.filter((m) => m.state !== "done"), homes = [...new Map(messages.map((m) => [m.home_id, m.home]))];
  put($("message-tabs"), [["open", `Open (${open.length})`], ["done", `Done (${messages.length - open.length})`]].map(([id, label]) =>
    h("button", { type: "button", "aria-pressed": String(id === box), onclick: () => { box = id; drawMessages(); } }, label)),
    homes.length > 1 && h("select", { class: "pill", "aria-label": "Show messages from", onchange: (e) => { from = e.target.value; drawMessages(); } },
      h("option", { value: "all" }, "From every home"), homes.map(([id, label]) => h("option", { value: id, selected: id === from }, label))));
  const kept = new Set([...document.querySelectorAll("details.message[open]")].map((d) => d.dataset.id));
  const list = (box === "open" ? open : messages.filter((m) => m.state === "done")).filter((m) => from === "all" || m.home_id === from);
  put($("message-list"), list.length ? list.map((m) => messageCard(m, kept)) : h("p", { class: "card quiet" }, box === "open" ? "No open messages." : "Nothing has been closed yet."));
}
const contextLine = (c) => `${c.room}: ${c.temperature_c === null ? "temperature not known" : `${c.temperature_c}°`}, ${c.humidity_pct === null ? "humidity not known" : `${Math.round(c.humidity_pct)}%`}`
  + `${c.set_c === null ? "" : `, set to ${c.set_c}°`}${c.gas === "elevated" ? ", gas sensor reacting" : ""}`;

function messageCard(m, kept) {
  const key = `${m.home_id}/${m.id}`, last = m.replies.filter((r) => !r.private).at(-1), waiting = last?.author === "resident";
  const change = (state) => post(`api/messages/${m.id}/state`, { state }, m.home_id).then(loadMessages).catch(fail);
  const text = h("textarea", { rows: 2, maxlength: 500, "aria-label": "Your answer", placeholder: "Write an answer" });
  const mine = h("input", { type: "checkbox", role: "switch", class: "switch" });
  const send = () => {
    if (!text.value.trim()) return;
    post(`api/messages/${m.id}/reply`, { text: text.value, private: mine.checked }, m.home_id).then(loadMessages).catch(fail);
  };
  const el = h("details", { class: `card message ${m.urgent ? "gas" : ""}`, "data-id": key, open: kept.has(key) },
    h("summary", {}, sign(KIND_ICON[m.kind] ?? "ask", m.urgent ? "gas" : m.state === "new" ? "blue" : ""),
      h("span", { class: "what" }, h("b", {}, `${m.home}${m.room ? `, ${m.room.toLowerCase()}` : ""}: ${m.label.toLowerCase()}`), h("small", {}, `${when(m.ts_utc)}. ${m.text || "No text."}`)),
      h("span", { class: `state ${m.state}` }, waiting ? "Tenant answered" : STATES.find(([id]) => id === m.state)[1]), icon("next")),
    h("div", { class: "inside" },
      m.kind === "smell" && h("p", {}, "This screen showed the fixed safety steps. Switching in this home stops for 30 minutes after a report, or until you mark it as done."),
      m.text && h("p", { class: "reply resident" }, h("small", {}, `The tenant, ${when(m.ts_utc)}`), m.text),
      m.replies.map((r) => h("p", { class: `reply ${r.private ? "private" : r.author}` }, h("small", {}, `${r.private ? "Note for staff only" : r.author === "staff" ? "You" : "The tenant"}, ${when(r.ts_utc)}`), r.text)),
      h("p", { class: "quiet" }, "When it was sent. ", m.context.map(contextLine).join(". "), "."),
      h("div", { class: "answer-form" }, text, h("div", { class: "buttons" }, h("button", { type: "button", class: "pill solid", onclick: send }, icon("send"), "Send"),
        h("label", { class: "staff-only" }, mine, "Note for staff only. The tenant never sees it"))),
      h("div", { class: "segments", role: "group", "aria-label": "State" }, STATES.slice(1).map(([id, label]) => h("button", { type: "button", "aria-pressed": String(id === m.state), onclick: () => change(id) }, label))),
      h("button", { type: "button", class: "pill", onclick: () => openHome(m.home_id) }, `Open ${m.home}`)));
  el.addEventListener("toggle", () => { if (el.open && m.state === "new") { m.state = "seen"; post(`api/messages/${m.id}/state`, { state: "seen" }, m.home_id).catch(fail); } });
  return el;
}

function drawNoticeForm() {
  const homes = building?.homes ?? [];
  if ($("notice-form").childElementCount || !homes.length) return;
  const text = h("textarea", { rows: 3, maxlength: 500, "aria-label": "Notice", placeholder: "The water is off on Friday from 9 to 11." });
  const chosen = new Set(homes.map((x) => x.home_id)), picks = h("div", { class: "buttons" });
  const button = h("button", { type: "button", class: "pill solid" }, icon("send"), h("span"));
  const paint = () => {
    const sorted = [...homes].sort((a, b) => a.label.localeCompare(b.label, undefined, { numeric: true }));
    put(picks, homes.length > 1 && [h("button", { type: "button", class: "pill", "aria-pressed": String(chosen.size === homes.length),
      onclick: () => { const all = chosen.size === homes.length; chosen.clear(); if (!all) homes.forEach((x) => chosen.add(x.home_id)); paint(); } }, "All homes"),
    sorted.map((x) => h("button", { type: "button", class: "pill", "aria-pressed": String(chosen.has(x.home_id)),
      onclick: () => { if (!chosen.delete(x.home_id)) chosen.add(x.home_id); paint(); } }, x.label))]);
    button.lastChild.textContent = `Send to ${plural(chosen.size, "home")}`;
    button.disabled = !chosen.size;
  };
  button.addEventListener("click", async () => {
    if (!text.value.trim()) return;
    try {
      const { sent_to } = await api("api/building/notices", { method: "POST", json: { text: text.value, homes: [...chosen] } });
      text.value = "";
      toast(`Sent to ${plural(sent_to, "home")}. It shows on their screens now.`);
    } catch (e) { fail(e); }
  });
  paint();
  put($("notice-form"), h("h2", {}, "Send a notice"), h("p", { class: "quiet" }, "It shows on the first page of each home's screen until someone there has read it."), text, picks, button);
}

/* ---------------------------------------------------------------- screens and tenants */
function tenantLinks(x) {
  const home = building?.homes.find((y) => y.home_id === x.home_id);
  return home && [link(address(home), "compare", "Open"), h("button", { type: "button", class: "pill", onclick: () => navigator.clipboard.writeText(address(home))
    .then(() => toast("Copied. Open it on any other device."), () => toast(address(home), true)) }, "Copy link")];
}
async function loadScreens() {
  const { needs_pairing, homes } = await api("api/building/monitors");
  put($("screen-list"), !needs_pairing && h("p", { class: "card quiet" }, "There is one home here, so any screen on this network shows it. With several homes in config/homes.yaml, each screen is connected with a code."),
    homes.map((x) => h("div", { class: "card" }, h("div", { class: "row" }, h("h2", {}, x.home),
      h("div", { class: "buttons" }, tenantLinks(x), needs_pairing && h("button", { type: "button", class: "pill solid", onclick: () => connectScreen(x) }, "Connect a screen"),
        h("button", { type: "button", class: "pill", onclick: () => newTenant(x) }, "New tenant"))),
    h("div", { class: "list" }, x.monitors.map((m) => h("div", {}, sign("compare"), h("span", { class: "what" }, h("b", {}, m.label), h("small", {}, `Connected ${when(m.paired_utc)}. Last seen ${since(m.seen_utc)}.`)),
      h("button", { type: "button", class: "pill", onclick: () => removeScreen(x, m) }, "Remove"))),
    !x.monitors.length && needs_pairing && h("div", {}, h("span", { class: "quiet" }, "No screen is connected."))),
    x.tenancy_started && h("p", { class: "quiet" }, `New tenant since ${when(x.tenancy_started)}.`))));
}
async function connectScreen(x) {
  try {
    const { code } = await at("api/pairing", { method: "POST" }, x.home_id);
    popup(`Connect a screen to ${x.home}`, h("div", { class: "pairing" },
      h("p", { class: "code" }, `${code.slice(0, 3)} ${code.slice(3)}`),
      h("p", {}, "Open the home monitor on the new screen and type this code. It works once, for ten minutes."),
      h("p", { class: "quiet" }, "Give it only to the people who live there: the screen shows their rooms and messages.")))
      .addEventListener("close", () => loadScreens().catch(fail));
  } catch (e) { fail(e); }
}
function removeScreen(x, m) {
  confirmBox(`Remove ${m.label} from ${x.home}?`, "It stops showing this home at once. It needs a new code to connect again.", "Remove", () => at(`api/monitors/${m.id}`, { method: "DELETE" }, x.home_id));
}
function confirmBox(title, text, label, act, extra = null, ready = () => true) {
  const go = h("button", { type: "button", class: "pill solid danger", disabled: !ready(), onclick: async () => { try { await act(); el.close(); await loadScreens(); } catch (e) { fail(e); } } }, label);
  const el = popup(title, h("div", { class: "column" }, h("p", {}, text), extra?.(() => { go.disabled = !ready(); }), h("div", { class: "buttons" }, h("button", { type: "button", class: "pill", onclick: () => el.close() }, "Cancel"), go)));
}
function newTenant(x) {
  const field = h("input", { class: "typed", "aria-label": `Type ${x.home} to confirm`, autocomplete: "off" });
  confirmBox(`A new tenant moves into ${x.home}`,
    "This deletes the last tenant's questions, answers, messages, photos, preferences and set temperatures, and disconnects their screens. It cannot be undone. Sensor readings and alerts stay, and the new tenant's screens do not show older ones.",
    "Delete and start fresh", async () => { await post("api/new-tenant", { confirm: field.value }, x.home_id); toast(`${x.home} is ready for a new tenant.`); },
    (check) => { field.addEventListener("input", check); return h("label", {}, `Type ${x.home} to confirm`, field); }, () => field.value === x.home);
}

/* ---------------------------------------------------------------- Engineer: every sensor */
function healthOf(s) {
  if (s.status === "silent") return [0, "", "unknown", "Not known. The edge process is not running"];
  if (["missing", "stale"].includes(s.status) || s.status === "invalid") return [1, "", "unknown", s.reason ? s.reason[0].toUpperCase() + s.reason.slice(1) : "Not answering"];
  if (s.needs_burn_in) return [2, "sensor", "warm", "Needs its first long warm-up"];
  const flags = Object.keys(s.flags).filter((f) => f !== "UNCALIBRATED");
  if (flags.length) return [3, "warning", "warm", flags.map(flagLabel).join(", ")];
  if (!s.calibrated) return [4, "sensor", "", "Works, not calibrated"];
  return [5, "check", "right", "Works"];
}
async function loadHealth() {
  const homes = await api("api/building/sensors");
  const all = homes.flatMap((x) => (x.sensors ?? []).map((s) => ({ ...s, ...x, sensors: null, health: healthOf(s) }))).sort((a, b) => a.health[0] - b.health[0]);
  const urgent = all.filter((s) => s.health[0] < 4), silent = homes.filter((x) => !x.sensors);
  put($("health-now"), urgent.length || silent.length ? sign("tool", "warm") : sign("check", "right"),
    h("h2", {}, urgent.length ? `${plural(urgent.length, "sensor")} of ${all.length} to look at` : `All ${all.length} sensors answer`),
    h("p", { class: "quiet" }, `${plural(homes.length, "home")}, checked at ${clockTime(new Date())}. ${silent.map((x) => `${x.home} has never been started.`).join(" ")}`),
    h("button", { type: "button", class: "pill solid", onclick: () => loadHealth().catch(fail) }, "Check all"));
  put($("health-list"), h("div", { class: "card scroll-x" }, h("table", {}, h("thead", {}, h("tr", {}, ["Home", "Sensor", "How it is", "Last service", ""].map((t) => h("th", { scope: "col" }, t)))),
    h("tbody", {}, all.map((s) => h("tr", {}, h("th", { scope: "row" }, s.home), h("td", {}, h("b", {}, s.channel_id), h("small", {}, `${s.model}, ${s.zone_label.toLowerCase()}`)),
      h("td", {}, h("span", { class: "how" }, sign(s.health[1], s.health[2]), s.health[3])), h("td", {}, s.serviced_utc ? when(s.serviced_utc) : "None noted"),
      h("td", {}, h("button", { type: "button", class: "pill", onclick: () => serviceBox(s) }, "Service log"))))))));
}
async function serviceBox(s) {
  try {
    const list = (await at("api/service", {}, s.home_id)).filter((x) => x.channel_id === s.channel_id);
    const text = h("textarea", { rows: 2, maxlength: 500, "aria-label": "What was done", placeholder: "Cleaned it and checked the wiring." });
    const el = popup(`${s.home}, ${s.channel_id}`, h("div", { class: "column" }, text,
      h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: async () => {
        if (!text.value.trim()) return;
        try { await post("api/service", { text: text.value, channel_id: s.channel_id }, s.home_id); el.close(); await loadHealth(); } catch (e) { fail(e); }
      } }, "Add to the log"),
      list.length ? h("ul", { class: "log" }, list.map((x) => h("li", {}, h("small", {}, when(x.ts_utc)), x.text))) : h("p", { class: "quiet" }, "Nothing has been noted for this sensor.")));
  } catch (e) { fail(e); }
}

export const BUILDING = {
  homes: ["Homes", "building", "The most urgent first. Open one to see its rooms.", async () => { if (building) drawHomes(building); }],
  messages: ["Messages", "mail", "What tenants wrote to you. Their questions to the assistant stay private and are not here.", loadMessages],
  modes: ["Modes", "sensor", "Four ways to run each home: three to try without any hardware, and one with real sensors.", loadModes],
  screens: ["Tenants", "compare", "The screens of each home, and what to do when somebody moves.", loadScreens],
};
export const HEALTH = ["Sensors", "sensor", "Every sensor in every home. The ones to look at come first.", loadHealth];
