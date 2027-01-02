// The documents of the building: what is here, what they say about something, and adding one.
import { api, h, put } from "../shared/dom.js";
import { done, icon, popup, sign, toast } from "../shared/ui.js";

const $ = (id) => document.getElementById(id);
export const pageLink = (id, page, text = `Open page ${page}`) => h("a", { class: "doc-link", href: `/api/building/manuals/${id}/file#page=${page}`, target: "_blank", rel: "noopener" }, text);
const several = (list) => (list.length > 1 ? `${list.slice(0, -1).join(", ")} and ${list.at(-1)}` : list[0]);

async function loadManuals() {
  const x = await api("api/building/manuals"), n = x.manuals.length, again = () => loadManuals().catch((e) => toast(e.message));
  put($("manuals-now"), sign("book", n ? "right" : ""), h("h2", {}, n ? `${n} ${n === 1 ? "document" : "documents"}` : "No document yet"),
    h("p", { class: "quiet" }, "Answers quote them word for word, with the page. Work orders name the pages that fit. No language model reads them."),
    x.can_change && h("button", { type: "button", class: "pill solid", onclick: () => addBox(x, again) }, "Add a document"));
  const words = h("input", { "aria-label": "What do you want to know?", placeholder: "How do I clean the filter?", maxlength: 500, required: true }), out = h("div", { "aria-live": "polite" });
  put($("manuals-find"), h("h2", {}, "Look something up"), h("form", { class: "field", onsubmit: async (e) => {
    e.preventDefault();
    try { put(out, result((await api("api/building/manuals/search", { method: "POST", json: { question: words.value } })).found)); } catch (err) { toast(err.message); }
  } }, words, h("button", { class: "pill dark" }, icon("search"), "Search")), out);
  put($("manuals-list"), x.manuals.map((m) => h("article", { class: "card column" }, h("h2", {}, m.title),
    h("p", { class: "quiet" }, `${m.pages} pages. ${m.readable < m.pages ? `The app finds no text on ${m.pages - m.readable} of them. ` : ""}${m.about.length ? `About: ${several(m.about)}. ` : ""}${m.tenants ? "Tenants' answers may quote it." : "Only for the dashboard."} ${m.home_id ? `For ${x.homes[m.home_id]}.` : "For every home."}`),
    h("div", { class: "buttons" }, h("a", { class: "pill", href: `/api/building/manuals/${m.id}/file`, target: "_blank", rel: "noopener" }, "Open"),
      x.can_change && h("button", { type: "button", class: "pill", onclick: () => removeBox(m, again) }, "Remove")))));
}

const result = (f) => (!f ? h("p", { class: "quiet" }, "Nothing in these documents fits.") : h("div", { class: "column passage" },
  h("p", {}, f.good ? "" : h("b", {}, "Not a clear answer. This comes closest: "), f.heading && h("b", {}, `${f.heading}. `), `“${f.text}”`),
  h("p", { class: "quiet" }, `${f.title}, page ${f.page}. `, pageLink(f.manual_id, f.page), f.more.length > 0 && [" Also look at page ", f.more.map((p, i) => [i ? " or " : "", pageLink(f.manual_id, p, String(p))]), "."])));

function addBox(x, again) {
  const file = h("input", { type: "file", accept: "application/pdf,.pdf", required: true, "aria-label": "PDF file" }), title = h("input", { maxlength: 120, required: true, "aria-label": "Name", placeholder: "Air conditioner, user manual" });
  const about = x.about.map((name) => h("label", { class: "choice" }, h("input", { type: "checkbox", name: "about", value: name }), name));
  const home = h("select", { "aria-label": "For which home" }, h("option", { value: "" }, "Every home"), Object.entries(x.homes).map(([id, label]) => h("option", { value: id }, label)));
  const tenants = h("input", { type: "checkbox" }), says = h("p", { class: "quiet", "aria-live": "polite" }), save = h("button", { class: "pill solid", style: "justify-self:start" }, "Add");
  file.addEventListener("change", () => { if (!title.value && file.files[0]) title.value = file.files[0].name.replace(/\.pdf$/i, "").replace(/[_-]+/g, " ").slice(0, 120); });
  const form = h("form", { class: "column doc-form", onsubmit: async (e) => {
    e.preventDefault(); save.disabled = true; says.textContent = "Reading the document. This can take a minute.";
    const q = new URLSearchParams({ title: title.value, tenants: tenants.checked });
    new FormData(form).getAll("about").forEach((a) => q.append("about", a));
    if (home.value) q.set("home_id", home.value);
    try { await api(`api/building/manuals?${q}`, { method: "POST", body: file.files[0], headers: { "content-type": "application/pdf" } }); el.close(); again(); done("The document was added."); } catch (err) { says.textContent = err.message; save.disabled = false; }
  } }, h("label", {}, "PDF", file), h("label", {}, "Name", title), h("label", {}, "For", home),
    about.length > 0 && h("fieldset", { class: "choices" }, h("legend", {}, "What is it about?"), about),
    h("label", { class: "choice" }, tenants, "Tenants' answers may quote it"), h("p", { class: "quiet" }, "Leave this off for repair manuals: a tenant should not be told to open equipment."), says, save);
  const el = popup("Add a document", form);
}
function removeBox(m, again) {
  const el = popup(`Remove “${m.title}”?`, h("div", { class: "column" }, h("p", {}, "The file and its text are deleted. Answers will not quote it any more."),
    h("button", { type: "button", class: "pill danger solid", style: "justify-self:start", onclick: async () => { try { await api(`api/building/manuals/${m.id}`, { method: "DELETE" }); el.close(); again(); done(`${m.title} was removed.`); } catch (e) { toast(e.message); } } }, "Remove")));
}
export const MANUALS = ["Manuals", "book", "What the documents of this building say, with the page to look it up.", loadManuals];
