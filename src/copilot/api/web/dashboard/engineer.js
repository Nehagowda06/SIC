// The Engineer pages: how the sensors, the answers and the checks really work.
import { ago, api, clockTime, h, put } from "../shared/dom.js";
import { at } from "./here.js";
import { icon, popup, sign } from "../shared/ui.js";
import { flagLabel } from "./answers.js";

const $ = (id) => document.getElementById(id);
const table = (heads, body) => h("table", {}, h("thead", {}, h("tr", {}, heads.map((t) => h("th", { scope: "col" }, t)))), h("tbody", {}, body));
const facts = (pairs) => h("dl", { class: "facts" }, pairs.filter(([, v]) => v !== null && v !== undefined && v !== "").flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, String(v))]));
const flat = (o) => Object.entries(o ?? {}).filter(([, v]) => v !== null).map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`).join(", ");

/* ---------------------------------------------------------------- sensors */
// The checks every reading goes through, in the words of a check-up.
const CHECKS = [["READ_FAILED", "Answers"], ["OUT_OF_RANGE", "Inside its range"], ["SPIKE", "No sudden jump"], ["STUCK", "Value changes", (c) => c.stuck_after_s],
  ["DRIFT_CANDIDATE", "No slow shift", (c) => c.drift], ["WARMING_UP", "Warmed up", (c) => c.warmup_s || c.burn_in_s], ["UNCALIBRATED", "Calibrated"], ["CLOCK_UNSYNCED", "Clock is set"]];

function verdict(x) {
  const newest = x.rows[0];
  if (!newest) return ["unknown", "", "No readings yet"];
  if (newest.age_s > x.config.stale_after_s) return ["unknown", "", `Stopped answering ${ago(newest.age_s)}`];
  const failed = Object.keys(newest.flags).map(flagLabel).join(", ");
  if (newest.quality === "invalid") return ["gas", "close", `Not used: ${failed.toLowerCase()}`];
  if (newest.quality === "degraded") return ["warm", "warning", `Usable with care: ${failed.toLowerCase()}`];
  return ["right", "check", "Passed every check"];
}
function checkList(x) {
  const newest = x.rows[0], silent = !newest || newest.age_s > x.config.stale_after_s;
  return h("ul", { class: "checks" }, CHECKS.map(([flag, label, applies]) => {
    const how = silent ? "unknown" : applies && !applies(x.config) ? "none" : flag in newest.flags ? "failed" : "passed";
    return h("li", {}, { unknown: sign("", "unknown"), none: sign("info"), failed: sign("close", "gas"), passed: sign("check", "right") }[how],
      h("span", {}, label, how !== "passed" && h("small", {}, { unknown: "Not known", none: "Not checked", failed: "Did not pass" }[how])));
  }));
}

// The live rows of the Sensors page. app.js keeps their values fresh, and what opens below them is filled in here.
export const sensorRows = new Map();
let known = null;
async function loadSensors() {
  const [s, inv] = await Promise.all([at("api/sensors"), at("api/inventory")]);
  known = s;
  $("session-facts").textContent = `Session ${s.session_id}. ${s.clock_ok ? "The clock is set." : "The clock is not set, so times may be wrong."}`;
  const passed = s.channels.filter((x) => verdict(x)[0] === "right").length, all = passed === s.channels.length;
  put($("check"), all ? sign("check", "right") : sign("sensor", "warm"),
    h("h2", {}, all ? "Every sensor passed" : `${passed} of ${s.channels.length} passed every check`),
    h("p", { class: "quiet" }, `Checked at ${clockTime(new Date())}. Open a sensor to see its checks, set-up and newest readings.`),
    h("button", { type: "button", class: "pill solid", onclick: () => loadSensors() }, "Check all"));
  put($("cannot"), inv.cannot.map((c) => h("div", {}, sign("", "unknown"), h("div", { class: "what" }, h("b", {}, c.label), h("small", {}, c.reason)))));
  fillSensors(sensorRows);
}
export function fillSensors(rows) {
  for (const x of known?.channels ?? []) {
    const row = rows.get(x.config.channel_id);
    if (row) put(row.more, details(x));
  }
}
function details(x) {
  const c = x.config, newest = x.rows[0], bad = x.rows.filter((r) => r.quality === "invalid").length;
  return [h("p", { class: "quiet" }, `${verdict(x)[2]}. ${x.model}, ${x.zone}. ${newest ? `${bad} of the last ${x.rows.length} readings not used.` : ""}`), checkList(x),
        facts([["Measures", c.measurand.replaceAll("_", " ")], ["Unit", c.unit], ["Driver", x.driver], ["Wiring", flat(x.bus) || "None, simulated"],
          ["Read every", `${x.interval_s} s, gives up after ${x.timeout_s} s`], ["Range", c.range.join(" to ")], ["Accuracy", c.accuracy === null ? "Not stated" : `± ${c.accuracy}`],
          ["Our own network", x.doubt ? `${x.doubt.low.toFixed(1)} to ${x.doubt.high.toFixed(1)} for a reading of ${x.doubt.value.toFixed(1)}. ${Math.round(x.doubt.wrong * 100)}% chance that the sensor is off by more than its accuracy` : "No judgement for this sensor"],
          ["Resolution", c.resolution], ["Too old after", `${c.stale_after_s} s`], ["Stuck after", c.stuck_after_s ? `${c.stuck_after_s} s without change` : "Not checked"],
          ["Drift check", c.drift ? flat(c.drift) : "Not set up"], ["Warm-up", c.warmup_s ? `${c.warmup_s} s` : "None"], ["First-use burn-in", c.burn_in_s ? (x.burn_in_done ? "Done" : `${c.burn_in_s / 3600} h needed, not recorded`) : "Not needed"],
          ["Calibration", x.calibration_values ? flat(x.calibration_values) : { none: "None", factory: "Factory", field: "Expected here, not recorded" }[c.calibration]],
          ["Alert threshold", c.alarm ? `${c.alarm.direction} ${c.alarm.trigger}, clears past ${c.alarm.clear}` : null],
          ["May be used to state", c.may_claim.map((m) => m.replaceAll("_", " ")).join(", ")]]),
        h("div", { class: "scroll", tabindex: 0, role: "region", "aria-label": `Latest readings of ${c.channel_id}` },
          table(["Row", "Age", "Value", "Raw", "Checks"], x.rows.map((r) => h("tr", {}, h("td", {}, r.id), h("td", {}, ago(r.age_s)), h("td", {}, r.value ?? "None"), h("td", {}, r.raw ?? "None"),
            h("td", {}, Object.entries(r.flags).map(([f, d]) => `${flagLabel(f)}: ${d}`).join(". ") || "Passed")))))];
}

/* ---------------------------------------------------------------- answers */
const RULE = {
  G1: "Not in the agreed format", G2: "Cites evidence that does not exist", G3: "Wrong kind of evidence", G4: "This sensor may not claim that",
  G5: "Number or unit does not match", G6: "Out of date, or a different time window", G7: "The reading failed its checks", G8: "Trend does not match",
  G9: "Wording replaced by ours", G10: "Action not allowed right now", G11: "Added: something that cannot be known",
  G12: "Not acceptable as a possible cause", G13: "Not sure about the reading",
};
const FROM = { monitor: "Resident", dashboard: "Dashboard", event: "Noticed by itself" };

async function loadAnswers() {
  const list = await at("api/answers");
  put($("log"), list.length ? list.map((a) => {
    const took = a.latency_ms < 1000 ? `${Math.round(a.latency_ms)} ms` : `${(a.latency_ms / 1000).toFixed(1)} s`;
    const maker = a.provider === "template" ? "Built-in answers" : `${a.model}${a.is_fallback ? ", not used" : ""}`;
    const inside = [sign(a.asked_from === "event" ? "bell" : a.question ? "ask" : "eye", a.held_back.length ? "warm" : ""),
      h("span", { class: "what" }, h("b", {}, a.question ?? "A resident's question"), h("small", {}, `${clockTime(a.asked_utc)}, ${FROM[a.asked_from].toLowerCase()}. ${maker}, ${took}. ${a.kept} shown, `
        + (a.held_back.length ? `held back by ${a.held_back.join(", ")}.` : "none held back.")))];
    return a.question ? h("button", { type: "button", onclick: () => showTrace(a.response_id) }, inside, icon("next")) : h("div", {}, inside, h("small", {}, "Private"));
  }) : h("p", { class: "quiet" }, "No questions yet. Ask one as Manager, on the page of a home."));
}

async function showTrace(id) {
  const t = await at(`api/answers/${id}`);
  const before = t.failed?.length ? ` Asked first: ${t.failed.join("; ")}` : "";
  const verdict = { accept: "Shown", accept_templated: "Shown in our words", reject: "Blocked" };
  popup(t.question, h("div", { class: "trace" },
    h("p", { class: "quiet" }, `${t.provider === "template" ? "Built-in answers, no model" : `Model: ${t.model}`}. ${t.attempts} ${t.attempts === 1 ? "try" : "tries"}. ${t.note ?? ""}${before}`),
    h("div", {}, h("h3", {}, "What the gate decided"), h("p", { class: "quiet" }, "Blocked wording is shown here only. It was never on a resident's screen."),
      t.decisions.map((d) => h("div", { class: `decision ${d.status}` }, h("b", {}, d.added_by_gate ? "Added by the gate" : verdict[d.status]),
        h("div", {}, d.status === "reject" ? h("q", {}, d.said ?? "The whole reply") : d.shown),
        d.status !== "accept" && !d.added_by_gate && h("small", {}, `${d.rule}, ${RULE[d.rule]}: ${d.detail}.`),
        d.evidence.length > 0 && h("small", {}, `Evidence: ${d.evidence.join(", ")}`)))),
    h("div", { class: "scroll" }, h("h3", {}, "The evidence pack"), table(["Handle", "About", "Kind", "Value", "Quality", "Readings"], t.evidence.map((e) => h("tr", {},
      h("td", {}, e.handle), h("td", {}, e.label), h("td", {}, e.metric ?? e.kind.replace("_", " ")), h("td", {}, e.shown ?? e.reason ?? e.text ?? ""),
      h("td", {}, [e.quality, ...(e.flags ?? []).map(flagLabel)].join(", ")), h("td", {}, e.n_used ? `${e.n_used} used, ${e.n_excluded} left out` : ""))))),
    h("details", {}, h("summary", {}, "The request a model gets"), h("pre", {}, `${t.system}\n\n${t.prompt}`)),
    h("details", {}, h("summary", {}, "The reply, exactly as it came"), h("pre", {}, t.raw_output))), { wide: true });
}

/* ---------------------------------------------------------------- compare */
$("compare-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const button = e.target.querySelector("button");
  button.disabled = true;
  put($("compare"), h("p", { class: "card quiet" }, "Asking the model twice. On a small device this can take a minute."));
  try {
    const r = await at("api/compare", { method: "POST", json: { question: $("compare-question").value } });
    const seconds = (ms) => `${(ms / 1000).toFixed(1)} s`;
    put($("compare"),
      r.canned && h("p", { class: "card" }, "These are prepared test replies, not a real model."),
      h("div", { class: "versus" },
        h("div", { class: "card unchecked" }, h("h2", {}, "The model on its own"), h("p", { class: "quiet" }, `Not checked. Residents never see this. ${seconds(r.direct.latency_ms)}`),
          h("ul", {}, r.direct.claims.map((c) => h("li", {}, c.text)))),
        h("div", { class: "card" }, h("h2", {}, "With evidence and the gate"), h("p", { class: "quiet" }, `What a resident would see. ${seconds(r.ours.latency_ms)}`),
          h("ul", {}, r.ours.claims.map((c) => h("li", {}, c.text, c.caveats.length > 0 && h("small", { class: "quiet" }, ` ${c.caveats.join(" ")}`)))),
          r.ours.note && h("p", { class: "quiet" }, `${r.ours.note} The built-in answer is shown instead.`))),
      r.ours.held_back.length > 0 && h("div", { class: "card" }, h("h2", {}, "What the gate stopped"),
        r.ours.held_back.map((d) => h("div", { class: "decision reject" }, h("b", {}, d.rule), h("div", {}, h("q", {}, d.said ?? "The whole reply")), h("small", {}, `${RULE[d.rule]}: ${d.detail}.`)))));
  } catch (err) {
    put($("compare"), h("p", { class: "card" }, err.message));
  } finally { button.disabled = false; }
});

/* ---------------------------------------------------------------- KPIs */
const GROUPS = { required: "Asked for in the problem statement", system: "The whole system", proposal: "Promised in our proposal", review: "Added in our design review", added: "Added after research" };
const SYSTEM = { A: "Model on raw readings", B: "Model on retrieved records", C1: "Model on our evidence pack", C2: "Our full system", T: "Built-in answers, no model" };
const pct = (x) => (x === null || x === undefined ? "None" : `${(100 * x).toFixed(x === 0 || x === 1 ? 0 : 1)}%`);

function detailView(d) {
  if (d.systems) {
    const faults = ["clean", "dropped", "aged", "spike", "stuck", "offset"];
    return h("div", { class: "scroll" }, table(["System", "Overall", "95% interval", "Out of", ...faults], Object.entries(d.systems).map(([s, v]) => h("tr", {},
      h("th", { scope: "row" }, SYSTEM[s]), h("td", {}, pct(v.rate)), h("td", {}, v.interval ? v.interval.map(pct).join(" to ") : "None"), h("td", {}, v.out_of), faults.map((f) => h("td", {}, pct(v.by_fault[f])))))));
  }
  return h("pre", {}, JSON.stringify(d, null, 1));
}

const MET = { true: ["check", "right", "Meets its goal"], false: ["warning", "warm", "Does not meet its goal"], null: ["info", "", "No goal, only reported"] };
async function loadKpis() {
  const { definitions, run } = await api("api/kpis"), all = Object.entries(definitions);
  const judged = all.map(([id]) => run?.kpis[id]).filter((v) => v?.shown && v.met !== null), met = judged.filter((v) => v.met).length;
  put($("kpi-run"), run
    ? [h("h2", {}, `${met} of ${judged.length} goals met`),
      h("p", {}, `Measured on ${new Date(run.created_utc).toLocaleDateString()} with ${run.origin === "live" ? "recordings of real sensors" : "simulated sensors"} and `
        + (run.provider === "template" ? "no language model." : run.provider === "own" ? "real answers of our own fine-tuned model." : `real answers of ${run.model}.`)),
      h("details", { class: "more" }, h("summary", {}, "Before you read the numbers"), h("ul", {}, run.caveats.map((c) => h("li", {}, c))))]
    : [h("h2", {}, "Nothing has been measured yet"), h("p", {}, "Run python -m eval.run on this computer, then open this page again.")]);
  put($("kpi-list"), Object.entries(GROUPS).map(([group, title]) => [h("h2", { class: "group" }, title),
    h("div", { class: "card" }, all.filter(([, k]) => k.group === group).map(([id, k]) => {
      const v = run?.kpis[id], [mark, kind, words] = MET[v?.shown ? v.met : null];
      return h("details", { class: "kpi" },
        h("summary", {}, v?.shown ? sign(mark, kind) : sign("", "unknown"), h("span", {}, h("b", {}, k.name), h("small", {}, k.question)),
          h("span", {}, h("span", { class: "value" }, v?.shown ?? "Not measured"), h("small", {}, v?.shown ? `Goal: ${k.target}` : v?.why_not ?? "")), icon("next")),
        h("div", { class: "how-kpi" }, h("p", {}, v?.shown && h("b", {}, `${words}. `), k.how), h("p", {}, h("b", {}, "See it yourself: "), k.try_it.replaceAll("*", "").replaceAll("`", "")), k.source && h("p", {}, "Source: ", h("a", { href: k.source.url, rel: "noreferrer" }, k.source.name)), v && detailView(v.detail)));
    }))]));
}

export const ENGINEER = {
  sensors: ["Sensors", "sensor", "Live values of the last 30 minutes. A tick under a line is a reading that failed a check and is not used.", loadSensors],
  answers: ["Answers", "list", "Residents' questions are counted here, but their wording stays private.", loadAnswers],
  compare: ["Answers", "list", "The same model gets the same readings twice: on its own, and with our evidence and checks.", null],
  kpis: ["KPIs", "chart", "How good is it, really? Open a line to see how it is worked out and every number behind it.", loadKpis],
};
