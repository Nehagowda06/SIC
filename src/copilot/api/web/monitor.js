import { api, clockTime, h, put } from "./shared/dom.js";
import { AIR, HomeScene } from "./home3d.js";

const $ = (id) => document.getElementById(id);
const IDLE_MS = 120000;        // then the screen goes back to the start, so the next person does not see your question
let home = null, health = null, scene = null, lost = false, view = "home", past = null, back = null;
let lastEvent = null, openAsk = null, plansKey = "", night = null;

/* ------------------------------------------------------------------ drawing */
const TEMP = "air_temperature", RH = "relative_humidity";
const reading = (room, q) => room.readings.find((r) => r.quantity === q);
const known = (room, q) => (lost || health?.edge !== "running" ? null : reading(room, q)?.value ?? null);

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
  $("origin").hidden = home.origin === "live" || !home.origin;
  $("origin").textContent = { sim: "Simulated sensors. None of these readings are real.",
    replay: "Replayed recording. These readings are not live." }[home.origin] ?? "";
  const hour = new Date().getHours(), dark = health.clock_ok && (hour >= 20 || hour < 6);
  const key = JSON.stringify([home.rooms.map((r) => [r.zone_id, r.label, r.plan]), dark]);
  if (key !== plansKey) {
    plansKey = key;
    night = dark;
    document.body.classList.toggle("night", night);
    scene?.build(home.rooms, night);
    drawViews();
  }
  const values = back === null ? valuesNow() : valuesThen(back);
  scene?.set(values, home.range);
  drawLabels(values);
  drawRooms();
  drawWatch();
  drawHazard();
}

const show = (room, q, v) => `${v.toFixed(reading(room, q)?.decimals ?? 0)}${q === TEMP ? "°" : "%"}`;
const words = (r, v) => [v.temperature === null ? null : show(r, TEMP, v.temperature), v.humidity === null ? null : show(r, RH, v.humidity)]
  .filter(Boolean).join("  ") || "Not known";

const tags = new Map();
function drawLabels(values) {
  for (const r of home.rooms) {
    if (!tags.has(r.zone_id)) {
      const text = h("span");
      const el = h("button", { type: "button", onclick: () => go(view === r.zone_id ? "home" : r.zone_id) }, h("b", {}, r.label), text);
      tags.set(r.zone_id, { el, text });
      $("labels").append(el);
    }
    tags.get(r.zone_id).text.textContent = words(r, values[r.zone_id]);
  }
}
function placeLabels() {
  const w = $("scene").clientWidth;
  for (const [id, { el }] of tags) {
    const p = scene?.place(id);
    el.hidden = !p;
    if (!p) continue;
    const half = el.offsetWidth / 2, up = view === "above" ? el.offsetHeight / 2 : el.offsetHeight + 4;
    const x = Math.max(half + 4, Math.min(w - half - 4, p.x)), y = Math.max(4, p.y - up);
    el.style.transform = `translate(${(x - half).toFixed(1)}px, ${y.toFixed(1)}px)`;
  }
}

function drawViews() {
  const all = [["home", "Whole home"], ["above", "From above"], ...home.rooms.map((r) => [r.zone_id, r.label])];
  $("views").replaceChildren(...all.map(([id, label]) =>
    h("button", { type: "button", "aria-pressed": String(id === view), onclick: () => go(id) }, label)));
}
function go(id) {
  view = id;
  scene?.show(id);
  drawViews();
  drawRooms();
}

const GAS = { watching: "The gas sensor here is on.", unavailable: "The gas sensor here is not working right now.",
  elevated: "The gas sensor here is reacting.", none: "There is no gas sensor in this room." };

function drawRooms() {
  const chosen = home.rooms.filter((r) => view === "home" || view === "above" || r.zone_id === view);
  const brief = chosen.length > 2;
  const number = (r, q, label) => {
    const x = reading(r, q);
    if (!x) return null;
    const v = known(r, q);
    return v === null
      ? h("p", { class: "number unknown" }, h("span"), h("small", {}, `${label} not known`))
      : h("p", { class: "number" }, show(r, q, v), h("small", {}, label));
  };
  const others = (r) => r.readings.filter((x) => x.quantity !== TEMP && x.quantity !== RH)
    .map((x) => (x.value === null ? `${x.label}: not known.` : `${x.label}: ${x.state ?? `${x.value} ${x.unit}`.trim()}.`));
  const next = chosen.map((r) => h("div", { class: `room${brief ? " brief" : ""}` },
    h("h1", {}, r.label),
    h("div", { class: "numbers" }, number(r, TEMP, "Temperature"), number(r, RH, "Humidity")),
    h("p", {}, lost ? "I cannot tell how this room is right now." : r.summary),
    chosen.length === 1 && h("p", { class: "more" }, [...others(r), lost ? "" : GAS[r.gas]].join(" "))));
  $("rooms").replaceChildren(...next);
  $("feel-title").textContent = home.rooms.some((r) => r.zone_id === view)
    ? `How does the ${chosen[0].label.toLowerCase()} feel?` : "How does it feel?";
}

function drawWatch() {
  const state = lost || health.edge !== "running" ? "unavailable" : health.gas_monitoring;
  $("watch").className = state;
  $("watch").textContent = { watching: "Gas monitoring is on", unavailable: "Gas monitoring is not available", not_installed: "No gas sensor installed" }[state];
  const stopped = !lost && health.edge !== "running";
  $("lost").hidden = !(lost || stopped);
  $("lost").textContent = lost
    ? "This screen has lost contact with the system. I cannot show how your rooms are."
    : "The sensors have stopped. Nothing is being measured, and gas is not being watched.";
  $("photo").hidden = health.photos === "off";
}

let hazardKey = "";
function drawHazard() {
  const alert = home.alerts.find((a) => a.active && !a.seen) ?? home.alerts.find((a) => !a.active && !a.seen);
  const seen = home.alerts.find((a) => a.active && a.seen);
  const key = JSON.stringify([alert, seen?.id]);
  if (key === hazardKey) return;          // redrawing would make a screen reader start again every second
  hazardKey = key;
  $("hazard").hidden = !alert && !seen;
  const a = alert ?? seen;
  if (!a) return;
  const [title, ...steps] = a.text.split(/(?<=\.)\s+(?=[A-Z])/);
  if (steps[0]?.startsWith("Gas type")) steps.shift();
  put($("hazard"),
   
    h("h1", {}, a.active ? `${title} Gas type unknown.` : "The gas sensor has gone quiet again"),
    h("ol", { hidden: !a.active }, steps.map((x) => h("li", {}, x))),
    h("p", {}, a.active ? `Started at ${clockTime(a.raised_utc)}.`
      : `It reacted from ${clockTime(a.raised_utc)} to ${clockTime(a.cleared_utc)}. This does not mean the room is safe. ${a.text}`),
    a.seen ? h("p", {}, "You have seen this. The sensor is still reacting.")
      : h("button", { onclick: () => api(`api/home/alerts/${a.id}/ack`, { method: "POST" }).catch(() => {}) }, "I have seen this"));
  $("hazard").querySelector("button")?.focus();
}

/* ------------------------------------------------------------------ live data */
function connect() {
  const source = new EventSource("api/home/stream");
  let heard = Date.now();
  source.addEventListener("state", (e) => {
    heard = Date.now();
    const data = JSON.parse(e.data);
    health = data.health;
    if (!data.state) { starting(); return; }
    lost = false;
    home = data.state;
    draw();
    if (home.latest_event_ask !== lastEvent) {
      const first = lastEvent === null;
      lastEvent = home.latest_event_ask;
      if (!first && lastEvent) api(`api/home/ask/${lastEvent}`).then((a) => showAnswer(a)).catch(() => {});
    }
    lastEvent ??= 0;
  });
  // The stream sends something every second, so silence means the link is gone even without an error.
  const check = setInterval(() => {
    if (Date.now() - heard < 6000) return;
    lost = true;
    draw();
    if (source.readyState === EventSource.CLOSED) { clearInterval(check); connect(); }
  }, 1000);
}
function starting() {
  $("lost").hidden = false;
  $("lost").textContent = "The sensors have not started yet. This screen fills in by itself when they do.";
}

/* ------------------------------------------------------------------ looking back */
$("back").addEventListener("input", async () => {
  const step = Number($("back").value);
  if (step === 59) { back = null; past = null; $("when").textContent = "Now"; draw(); return; }
  $("when").textContent = `${59 - step} min ago`;
  try {
    past ??= await api("api/home/history?window_s=3600");
    if (Number($("back").value) !== step) return;
    back = step;
    draw();
  } catch { now(); }
});
function now() { $("back").value = 59; back = null; past = null; $("when").textContent = "Now"; draw(); }

/* ------------------------------------------------------------------ asking */
const FEEL = [["Too hot", "I feel too hot"], ["Too cold", "I feel too cold"], ["Stuffy", "It feels stuffy"], ["Damp", "The air feels damp"], ["Dry", "The air feels too dry"]];
const ASK = ["How is my home?", "What should I do?", "Is it getting warmer?", "Is there a gas leak?", "What is the CO₂ level?"];
const here = () => home?.rooms.find((r) => r.zone_id === view);
$("feel").replaceChildren(...FEEL.map(([label, q]) => h("button", { type: "button", onclick: () => ask(here() ? `${q} in the ${here().label.toLowerCase()}` : q) }, label)));
$("questions").replaceChildren(...ASK.map((q) => h("button", { type: "button", onclick: () => ask(q) }, q)));
$("smell").addEventListener("click", () => ask("I smell gas or smoke"));
$("ask").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("question").value.trim();
  if (q) { $("question").value = ""; ask(q); }
});

async function ask(question, snapshot_id = null) {
  try {
    showAnswer(await api("api/home/ask", { method: "POST", json: { question, snapshot_id } }), true);
  } catch {
    showPanel("answer");
    put($("answer"), h("h1", {}, "I could not answer that just now"), h("p", {}, "Please try again in a moment."), done());
  }
}

function showPanel(name) {
  $("talk").hidden = name !== "talk";
  $("rooms").hidden = name !== "talk";
  document.querySelector(".panel").scrollTop = 0;
  $("answer").hidden = name !== "answer";
  $("preferences").hidden = name !== "preferences";
}
const done = () => h("button", { type: "button", onclick: () => { openAsk = null; showPanel("talk"); } }, "Done");

function showAnswer(a, asked = false) {
  if (!asked && a.trigger !== "event" && openAsk !== a.ask_id) return;   // closed before the fuller answer came
  if (!asked && a.trigger === "event" && !$("preferences").hidden) return;
  openAsk = a.ask_id;
  showPanel("answer");
  put($("answer"), 
    h("h1", {}, a.trigger === "event" ? `I noticed something. ${a.question}` : a.question),
    a.urgent && h("p", { class: "urgent" }, a.urgent),
    h("ul", {}, a.claims.map((c) => h("li", { class: c.type },
      h("span", {}, c.text), c.note && h("small", {}, c.note), c.caveats.length > 0 && h("small", {}, c.caveats.join(" ")),
      h("details", {}, h("summary", {}, "How do you know?"), c.basis.join(" "))))),
    a.pending && h("p", { class: "quiet" }, "Working on a fuller answer."),
    done());
  if (asked) $("answer").focus({ preventScroll: true });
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
    showPanel("answer");
    put($("answer"), h("h1", {}, "The photo was not used"), h("p", {}, e.message), done());
  }
});

/* ------------------------------------------------------------------ preferences */
$("open-preferences").addEventListener("click", async () => {
  const { profile: p, equipment_choices } = await api("api/profile");
  const step = (name, label, unit, by) => {
    const out = h("output", {}, `${p[name]}${unit}`);
    const move = (d) => () => { p[name] = Math.max(0, Math.min(100, p[name] + d)); out.textContent = `${p[name]}${unit}`; };
    return h("div", { class: "step" }, label,
      h("button", { type: "button", "aria-label": `${label}: less`, onclick: move(-by) }, "−"), out,
      h("button", { type: "button", "aria-label": `${label}: more`, onclick: move(by) }, "+"));
  };
  const NAMES = { ac: "Air conditioner" };
  const message = h("p", { role: "status" });
  put($("preferences"), 
    h("div", {}, h("h2", {}, "Temperature I like"), step("temp_min_c", "From", "°", 1), step("temp_max_c", "To", "°", 1)),
    h("div", {}, h("h2", {}, "Humidity I like"), step("rh_min_pct", "From", "%", 5), step("rh_max_pct", "To", "%", 5)),
    h("div", {}, h("h2", {}, "What I have at home"), h("div", { class: "buttons" }, equipment_choices.map((e) =>
      h("button", { type: "button", "aria-pressed": String(p.equipment.includes(e)), onclick: (ev) => {
        p.equipment = p.equipment.includes(e) ? p.equipment.filter((x) => x !== e) : [...p.equipment, e];
        ev.currentTarget.setAttribute("aria-pressed", String(p.equipment.includes(e)));
      } }, NAMES[e] ?? e[0].toUpperCase() + e.slice(1).replace("_", " "))))),
    message,
    h("div", { class: "buttons" }, h("button", { class: "primary" }, "Save"), h("button", { type: "button", onclick: () => showPanel("talk") }, "Cancel")));
  $("preferences").onsubmit = async (e) => {
    e.preventDefault();
    try { await api("api/profile", { method: "PUT", json: p }); showPanel("talk"); }
    catch { message.textContent = "Not saved. Each “From” must be lower than its “To”, and temperatures between 5° and 40°."; }
  };
  showPanel("preferences");
});

/* ------------------------------------------------------------------ start */
let idle;
function awake() {
  clearTimeout(idle);
  idle = setTimeout(() => { openAsk = null; showPanel("talk"); $("question").value = ""; now(); if (home) go("home"); }, IDLE_MS);
}
for (const e of ["pointerdown", "keydown", "input"]) addEventListener(e, awake, { passive: true });
awake();
for (const [name, colour] of Object.entries(AIR)) document.documentElement.style.setProperty(`--${name}`, `#${colour.toString(16).padStart(6, "0")}`);
try {
  scene = new HomeScene($("scene"), { onPick: (id) => go(view === id ? "home" : id), onMove: placeLabels });
} catch {
  $("flat").hidden = false;           // no WebGL: the panel already says everything the picture does
  $("labels").hidden = true;
  $("time").hidden = true;
}
connect();
