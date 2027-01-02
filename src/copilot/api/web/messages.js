// Writing to the building manager, and what the manager wrote back.
import { api, h, put } from "./shared/dom.js";
import { done, icon, sign, toast } from "./shared/ui.js";

const STATE = { new: "Sent", seen: "The manager has seen it", working: "Being worked on", done: "Done" };
const when = (utc) => new Date(utc).toLocaleString([], { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
const KIND_ICON = { too_hot: "hot", too_cold: "cold", damp: "damp", broken: "tool", screen: "sensor", other: "ask", smell: "warning" };

export async function managerPage({ rooms, start = {} }) {
  const box = h("div", { class: "manager" }), draft = { kind: start.kind ?? null, zone_id: start.zone_id ?? null, text: "" };
  let data;
  const load = async () => {
    data = await api("api/home/messages");
    api("api/home/messages/read", { method: "POST" }).catch(() => {});
    draw();
  };
  const choice = (list, name) => {
    const el = h("div", { class: "buttons choice", role: "group" });
    const paint = () => put(el, list.map(([id, label, mark]) => h("button", { type: "button", class: "pill", "aria-pressed": String(draft[name] === id),
      onclick: () => { draft[name] = id; paint(); } }, mark && icon(mark), label)));
    paint();
    return el;
  };
  const form = () => {
    const text = h("textarea", { rows: 2, maxlength: 500, placeholder: "Say more, if you like", "aria-label": "Your message", oninput: (e) => { draft.text = e.target.value; } });
    text.value = draft.text;
    const send = async () => {
      if (!draft.kind) { toast("First choose what it is about."); return; }
      try {
        await api("api/home/messages", { method: "POST", json: draft });
        Object.assign(draft, { kind: null, zone_id: null, text: "" });
        done("Sent to the manager.");
        await load();
      } catch (e) { toast(e.status === 429 ? e.message : "The message was not sent. Please try again."); }
    };
    return h("div", { class: "card write" }, h("h3", {}, "What is it about?"),
      choice(data.kinds.map((k) => [k.id, k.label, KIND_ICON[k.id]]), "kind"),
      rooms.length > 1 && [h("h3", {}, "Where?"), choice([[null, "Whole home"], ...rooms.map((r) => [r.zone_id, r.label])], "zone_id")],
      text, h("p", { class: "quiet" }, "The manager will see this message and how warm and humid your rooms are right now."),
      h("button", { type: "button", class: "pill solid", onclick: send }, icon("send"), "Send to the manager"));
  };
  const message = (m) => {
    const field = h("input", { maxlength: 500, placeholder: "Answer", "aria-label": "Answer to the manager" });
    const answer = async (e) => {
      e.preventDefault();
      if (!field.value.trim()) return;
      try { await api(`api/home/messages/${m.id}/reply`, { method: "POST", json: { text: field.value } }); done("Your answer was sent to the manager."); await load(); } catch { toast("The answer was not sent. Please try again."); }
    };
    return h("div", { class: "card message" },
      h("div", { class: "top" }, sign(KIND_ICON[m.kind] ?? "ask", m.urgent ? "gas" : ""), h("span", { class: "what" }, h("b", {}, [m.label, m.room].filter(Boolean).join(", ")), h("small", {}, when(m.ts_utc))),
        h("span", { class: `state ${m.state}` }, STATE[m.state])),
      m.text && h("p", {}, m.text),
      m.replies.map((r) => h("p", { class: `reply ${r.author}` }, h("small", {}, r.author === "staff" ? "The manager" : "You"), r.text)),
      m.replies.length > 0 && h("form", { class: "field", onsubmit: answer }, field, h("button", { class: "circle solid", "aria-label": "Send the answer" }, icon("send"))));
  };
  const draw = () => put(box,
    h("p", { class: "warn" }, icon("warning"), "If you smell gas or smoke, leave first. Do not write here."),
    form(),
    data.notices.length > 0 && [h("h3", { class: "group" }, "From the manager"),
      h("div", { class: "card list" }, data.notices.slice(0, 5).map((n) => h("div", {}, sign("mail", "blue"), h("span", { class: "what" }, n.text, h("small", {}, when(n.ts_utc))))))],
    data.messages.length > 0 && [h("h3", { class: "group" }, "Your messages"), data.messages.map(message)]);
  await load();
  return box;
}
