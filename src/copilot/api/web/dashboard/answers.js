import { ago, api, clockTime, h, withUnit } from "../shared/dom.js";
import { at } from "./here.js";
import { pageLink } from "./manuals.js";
import { CLAIM_SIGN, icon, sign } from "../shared/ui.js";

const QUALITY = { valid: "Good", degraded: "Usable with care", invalid: "Not used" };
const FLAG = {
  READ_FAILED: "Read failed", OUT_OF_RANGE: "Out of range", SPIKE: "Spike", STUCK: "Repeating the same value",
  DRIFT_CANDIDATE: "Slow shift", WARMING_UP: "Warming up", UNCALIBRATED: "Not calibrated", CLOCK_UNSYNCED: "Clock not set",
};
export const flagLabel = (f) => FLAG[f] ?? f;

const ORIGIN = { sim: "Prototype.", replay: "Prototype, from a recording.", live: "" };

export function answerView(a) {
  const meta = [
    a.trigger === "event" ? "Noticed without being asked." : "", ORIGIN[a.origin] ?? "", `Asked at ${clockTime(a.asked_utc)}.`,
    a.pending ? "A fuller answer is on its way." : "",
  ].filter(Boolean).join(" ");
  const held = a.blocked.length;
  return h("article", { class: "card answer", "data-ask": a.ask_id },
    h("h3", {}, a.question),
    h("p", { class: "meta" }, meta),
    a.urgent && h("p", { class: "urgent" }, a.urgent),
    ...(a.notices ?? []).map((x) => h("p", { class: "urgent" }, x)),
    h("ul", { class: "claims" }, a.claims.map((c) => claimView(a, c))),
    a.fallback_note && h("p", { class: "meta" }, `${a.fallback_note} This is the standard answer instead.`),
    held > 0 && h("p", { class: "meta" },
      `${held} ${held === 1 ? "statement was" : "statements were"} held back because the evidence did not support ${held === 1 ? "it" : "them"}.`));
}

const KIND = { unavailable: "Cannot be established", recommendation: "Suggestion" };

function claimView(a, c) {
  let panel = null;
  const button = h("button", { type: "button", "aria-expanded": "false" },
    sign(...CLAIM_SIGN[c.type]),
    h("span", {},
      KIND[c.type] && h("span", { class: "sr" }, `${KIND[c.type]}: `),
      c.text,
      c.note && h("small", {}, c.note),
      c.how_sure && h("small", {}, `How sure: ${c.how_sure}`),
      c.caveats.map((t) => h("small", {}, t))),
    icon("next"));
  const li = h("li", { class: "claim", "data-type": c.type }, button);
  button.addEventListener("click", async () => {
    if (panel) { panel.remove(); panel = null; button.setAttribute("aria-expanded", "false"); return; }
    button.setAttribute("aria-expanded", "true");
    panel = h("div", { class: "evidence" }, h("p", { class: "quiet" }, "Loading the evidence"));
    li.append(panel);
    try {
      const all = await Promise.all(c.evidence.map((e) => at(`api/evidence/${a.response_id}/${e}`)));
      panel?.replaceChildren(...all.map(evidenceView));
    } catch (err) {
      panel?.replaceChildren(h("p", {}, `The evidence could not be loaded. ${err.message}`));
    }
  });
  return li;
}

function evidenceView({ item, rows, total_rows }) {
  const facts = [];
  if (item.kind === "unavailable") facts.push(item.reason);
  if (item.text) facts.push(item.text);
  if (item.shown !== null && item.shown !== undefined) {
    const value = item.state_label ?? withUnit(item.shown, item.decimals, item.unit_label);
    const over = item.window_s ? ` over ${Math.round(item.window_s / 60)} min` : "";
    facts.push(item.metric === "trend" ? `Change of ${item.shown > 0 ? "+" : ""}${value}${over}.` : `${value}${over}.`);
    if (item.accuracy) facts.push(`Could be off by ${withUnit(item.accuracy, item.decimals, item.unit_label)}.`);
    facts.push(`Quality: ${QUALITY[item.quality].toLowerCase()}.`);
    if (item.age_s !== undefined) facts.push(`Read ${ago(item.age_s)} when you asked.`);
    if (item.window_s) facts.push(`${item.n_used} readings used, ${item.n_excluded} left out.`);
  }
  return h("div", {},
    h("h4", {}, item.label),
    h("p", {}, facts.join(" ")),
    item.document_id && h("p", {}, pageLink(item.document_id, item.page)),
    rows.length > 0 && h("div", { class: "scroll", tabindex: 0, role: "region", "aria-label": `Readings behind ${item.label}` },
      h("table", {},
        h("thead", {}, h("tr", {}, ["Row", "Channel", "Value", "Time", "Checks"].map((t) => h("th", { scope: "col" }, t)))),
        h("tbody", {}, rows.map((r) => h("tr", {},
          h("td", {}, r.id), h("td", {}, r.channel_id), h("td", {}, r.value ?? "None"),
          h("td", {}, r.clock_synced ? clockTime(r.ts_utc) : "Clock not set"),
          h("td", {}, Object.keys(r.flags).map(flagLabel).join(", ") || "Passed")))))),
    total_rows > rows.length && h("p", { class: "quiet" }, `Showing the newest ${rows.length} of ${total_rows} rows.`));
}
