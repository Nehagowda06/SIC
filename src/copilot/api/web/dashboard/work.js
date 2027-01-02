// Work orders: what the app found out about a fault by itself, and what a person decides about it.
import { api, clockTime, h, put } from "../shared/dom.js";
import { done, icon, popup, sign, toast } from "../shared/ui.js";
import { at } from "./here.js";
import { pageLink } from "./manuals.js";

const $ = (id) => document.getElementById(id);
const when = (utc) => new Date(utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const LEVEL = { 1: "People are less protected", 2: "Not working", 3: "In doubt", 4: "To do later" };
const STATE = { proposed: "Waits for a yes", approved: "Approved", declined: "Declined", gone: "Gone by itself", done: "Done" };
const SURE = { likely: "Most likely cause", possible: "Possible cause", open: "The evidence does not favour one cause" };
const WHO = { sensor: "The sensor", equipment: "The equipment", air: "The air unit", power: "The electricity meter", wear: "Its strength over the months", camera: "The camera", sound: "The microphone", building: "The rest of the building", memory: "Earlier repairs" };
const stateOf = (o) => (o.result === "fixed" ? "Repaired" : o.result === "still_there" ? "Did not help" : o.state === "done" ? "Done, being checked" : STATE[o.state]);
const KINDS = [["proposed", "Needs your yes", (o) => o.state === "proposed"], ["approved", "To do", (o) => o.state === "approved"],
  ["checked", "Being checked", (o) => o.state === "done" && !o.result], ["past", "Finished", (o) => ["declined", "gone"].includes(o.state) || Boolean(o.result)]];
let kind = "proposed", fail = (e) => toast(e.message);
export function setWork(actions) { ({ fail } = actions); }
const opened = new Set();

export async function loadWork() {
  const x = await api("api/building/work"), all = x.homes.flatMap((v) => v.orders.map((o) => ({ ...o, ...v, orders: null })));
  const again = () => loadWork().catch(fail), wait = all.filter(KINDS[0][2]).length;
  const draw = () => {
    put($("work-now"), wait ? sign("tool", "warm") : sign("check", "right"), h("h2", {}, wait ? `${wait} work ${wait === 1 ? "order needs" : "orders need"} your yes` : "Nothing waits for you"),
      h("p", { class: "quiet" }, `The app looks into every fault that lasts, by fixed rules. A language model on this machine may only put the result into sentences, and each one is checked. It repairs and switches nothing itself. ${recordOf(x.record)}`),
      h("button", { type: "button", class: "pill solid", onclick: () => { again(); done("The list is up to date."); } }, "Look again"));
    put($("work-tabs"), KINDS.map(([key, label, test]) => h("button", { type: "button", "aria-pressed": String(key === kind), onclick: () => { kind = key; draw(); } }, `${label} ${all.filter(test).length}`)));
    const list = all.filter(KINDS.find(([key]) => key === kind)[2]).sort((a, b) => (kind === "past" ? b.updated_utc.localeCompare(a.updated_utc) : a.due_utc.localeCompare(b.due_utc)));
    put($("work-list"), list.length ? h("div", { class: "card" }, list.map((o) => row(o, again, x.check_after_s))) : h("p", { class: "card quiet" }, "Nothing here."));
  };
  draw();
}
function recordOf(r) {
  if (!r.finished) return "No repair has been finished yet, so it is not known how often its first cause is right.";
  const [right, of] = Object.values(r.first_cause).reduce(([a, b], v) => [a + v.right, b + v.of], [0, 0]);
  return `${r.fixed} of ${r.finished} finished repairs worked. Its first cause was right in ${right} of the ${of} where the cause was found.`;
}
const SAID = { approve: "Approved. Somebody can do the work now.", decline: "Declined.", done: "Saved. The app will look again to see if it helped." };
function row(o, again, check) {
  const key = `${o.home_id} ${o.id}`, late = ["proposed", "approved"].includes(o.state) && new Date(o.due_utc) < Date.now();
  const say = async (path, json) => { try { await at(`api/work/${o.id}/${path}`, { method: "POST", json }, o.home_id); done(SAID[path]); again(); } catch (e) { fail(e); again(); } };
  const el = h("details", { class: "fault", open: opened.has(key) }, h("summary", {}, sign("tool", o.level === 1 ? "gas" : o.level === 4 ? "" : "warm"),
    h("span", { class: "what" }, h("b", {}, o.title), h("small", {}, `${o.home}${o.simulated ? " (prototype)" : ""}. ${o.where_}. ${o.found ? `${SURE[o.found.verdict]}${o.found.verdict === "open" ? "" : `: ${o.found.causes[0].label.toLowerCase()}`}.` : ""}`)),
    h("span", { class: `level l${late ? 1 : o.level}` }, kind === "past" || kind === "checked" ? stateOf(o) : late ? "Late" : LEVEL[o.level]), icon("next")),
  h("div", { class: "inside" }, o.words && h("p", { class: "in-short" }, o.words.sentences.map((s) => s.text).join(" "), h("small", {}, o.words.by_model ? ` Worded by a model (${o.words.provider}), and checked against the findings below.` : " Built-in wording.")), h("p", {}, h("b", {}, "First thing to do: "), o.task, ` Look at it before ${when(o.due_utc)}.`),
    o.found && h("div", {}, h("h3", {}, "What the app found"), o.found.findings.length ? h("ul", { class: "found" }, o.found.findings.map((f) => h("li", {}, f.text, h("small", {}, ` ${WHO[f.by]}${f.readings ? `, readings ${f.readings[0]} to ${f.readings[1]} of ${f.channel_id}` : f.channel_id ? `, ${f.channel_id}` : ""}.`)))) : h("p", { class: "quiet" }, "Nothing that speaks for one cause.")),
    o.found && h("div", {}, h("h3", {}, "Causes, best supported first"), h("ol", {}, o.found.causes.map((c) => h("li", {}, c.label, h("small", {}, ` ${c.points} ${Math.abs(c.points) === 1 ? "point" : "points"}.`)))),
      h("p", { class: "quiet" }, "Points come from rules that we wrote. They are not a probability.")),
    o.found?.manuals?.length > 0 && h("div", {}, h("h3", {}, "What the documents say"), h("ul", { class: "found" }, o.found.manuals.map((m) => h("li", {}, `“${m.text}”`, h("small", {}, ` ${m.title}, page ${m.page}. Looked up for: ${m.cause.toLowerCase()}. `, pageLink(m.manual_id, m.page)))))),
    h("div", {}, h("h3", {}, "What happened"), h("ul", { class: "log" }, o.log.map((l) => h("li", {}, h("small", {}, `${when(l.ts_utc)}, ${l.by_ === "app" ? "the app" : "staff"}`), l.text)))),
    o.gas && h("p", {}, h("b", {}, "Gas or smoke is suspected in this home. Nobody should go there to repair something now.")),
    h("div", { class: "buttons" }, o.state === "proposed" && h("button", { type: "button", class: "pill solid", disabled: o.gas, onclick: () => say("approve", {}) }, "Approve"),
      o.state === "approved" && h("button", { type: "button", class: "pill solid", onclick: () => doneBox(o, say, check) }, "It is done"),
      ["proposed", "approved"].includes(o.state) && h("button", { type: "button", class: "pill", onclick: () => say("decline", { note: "" }) }, "Decline"))));
  el.addEventListener("toggle", () => opened[el.open ? "add" : "delete"](key));
  return el;
}
// What it really was is what the app learns from, so "I do not know" is always a choice.
function doneBox(o, say, check) {
  const note = h("textarea", { rows: 2, maxlength: 500, "aria-label": "What was done", placeholder: "Replaced the plug." });
  const choice = (value, label) => h("label", { class: "choice" }, h("input", { type: "radio", name: "cause", value, checked: value === "" }), label);
  const form = h("form", { class: "column", onsubmit: (e) => { e.preventDefault(); const cause = new FormData(form).get("cause") || null; el.close(); say("done", { cause, note: note.value }); } },
    h("fieldset", { class: "choices" }, h("legend", {}, "What was the cause?"), Object.entries(o.causes).map(([k, label]) => choice(k, label)), choice("", "Something else, or not known")),
    note, h("p", { class: "quiet" }, `The app looks again after ${Math.round(check / 60)} minutes and writes down whether it helped. Only then does it learn from this.`),
    h("button", { class: "pill solid", style: "justify-self:start" }, "Save"));
  const el = popup(`${o.home}: ${o.title}`, form);
}
export const WORK = ["Work", "check", "What the app found out about each fault, and what a person should do. Nothing starts without your yes.", loadWork];
