// Plans of the building: add a building model or a picture, check it, say which rooms are ours, and put it to use.
import { api, h, put, s } from "../shared/dom.js";
import { done, icon, popup, sign, toast } from "../shared/ui.js";

const $ = (id) => document.getElementById(id), BASE = "api/building/plans";
const n = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
const list = (words) => (words.length > 1 ? `${words.slice(0, -1).join(", ")} and ${words.at(-1)}` : words[0] ?? "");
const fail = (e) => toast(e.message);
let all = null, open = null, floor = 0, picked = null, draft = null;

const loadPlans = async () => { all = await api(BASE); draw(); if (open) await show(open.id).catch(() => close()); };
const again = () => loadPlans().catch(fail);
function close() { open = draft = picked = null; put($("plan-open")); draw(); }

function draw() {
  const x = all, used = x.plans.filter((p) => p.state === "used").length;
  put($("plans-now"), sign("building", used ? "right" : ""), h("h2", {}, used ? `${n(used, "plan")} in use` : x.plans.length ? "No plan in use" : "No plan yet"),
    h("p", { class: "quiet" }, x.can_read || !x.can_change ? "A plan gives rooms their real shape in the 3D view, and goes into the building model. Nothing changes before you press Use this plan."
      : "This computer cannot read plans. The extra part for it is not installed: pip install -e \".[plans]\"."),
    x.can_change && x.can_read && h("button", { type: "button", class: "pill solid", onclick: addBox }, "Add a plan"));
  put($("plan-list"), x.plans.map((p) => h("article", { class: "card plan-card" },
    h("div", {}, h("h2", {}, p.name, " ", h("span", { class: "state" }, p.state === "used" ? "In use" : "Draft")),
      h("p", { class: "quiet" }, `${p.source === "ifc" ? "Building model" : "Picture"}. ${p.rooms ? `${n(p.floors, "floor")}, ${n(p.rooms, "room")}, ${n(p.things, "piece", "pieces")} of equipment. ${n(p.links, "room")} linked to ours.` : "No rooms drawn yet."}`)),
    h("div", { class: "buttons" }, open?.id === p.id ? h("button", { type: "button", class: "pill", onclick: close }, "Close") : h("button", { type: "button", class: "pill dark", onclick: () => show(p.id, true).catch(fail) }, "Open"),
      x.can_change && h("button", { type: "button", class: "pill", onclick: () => removeBox(p) }, "Remove")))));
}

async function show(id, fresh = false) {
  open = await api(`${BASE}/${id}`);
  if (fresh) { floor = 0; picked = null; }
  floor = Math.min(floor, Math.max(0, open.plan.floors.length - 1));
  draft = open.picture ? { rooms: open.asked?.rooms.map((r) => ({ ...r })) ?? [], line: open.asked?.line ?? null, metres: open.asked?.metres ?? "" } : null;
  draw(); page();
  if (fresh) $("plan-open").scrollIntoView({ block: "start" });
}

const mine = () => new Map(open.links.map((l) => [l.room_id, l]));
const ours = (l) => (l ? `${all.homes[l.home_id]?.label ?? l.home_id}, ${all.homes[l.home_id]?.zones[l.zone_id] ?? l.zone_id}` : null);

function page() {
  const { plan } = open, may = all.can_change, editing = open.picture && open.state === "draft" && may;
  put($("plan-open"),
    editing && editor(),
    plan.floors.length > 0 && h("div", { class: "card column" },
      h("h2", {}, open.name), plan.made_with && h("p", { class: "quiet" }, `Made with ${plan.made_with}.`),
      plan.notes.length > 0 && h("div", {}, h("b", {}, "Check this first"), h("ul", { class: "plan-notes" }, plan.notes.map((t) => h("li", {}, t)))),
      plan.floors.length > 1 && h("div", { class: "tabs", role: "group", "aria-label": "Floor" }, plan.floors.map((f, i) => h("button", { type: "button", "aria-pressed": String(i === floor), onclick: () => { floor = i; picked = null; page(); } }, f.name))),
      h("div", { class: "plan-view" }, drawing(plan.floors[floor]), aboutRoom(plan.floors[floor]))),
    plan.floors.some((f) => f.rooms.some((r) => r.shape.length)) && links(may && open.state === "draft"),
    may && plan.floors.length > 0 && h("div", { class: "card column" }, open.state === "used"
      ? [h("p", {}, "This plan is in use. To change it, stop using it first. The 3D view then goes back to its own sketch."), h("button", { type: "button", class: "pill", style: "justify-self:start", onclick: () => use(false) }, "Stop using it")]
      : [h("p", {}, "Tenants then see their linked rooms in this shape. Rooms, equipment and floors go into the building model. No sensor, limit or switch changes."), h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: () => use(true) }, "Use this plan")]));
}

const use = async (on) => { try { await api(`${BASE}/${open.id}/use`, { method: "PUT", json: { on } }); await loadPlans(); done(on ? "The plan is in use" : "The plan is not used any more"); } catch (e) { fail(e); } };

/* ------------------------------------------------------------------ the drawing */
const path = (r) => r.shape.flat().map((ring) => `M${ring.map((p) => p.join(" ")).join("L")}Z`).join("");
const bounds = (f) => { const p = f.rooms.flatMap((r) => r.shape.flatMap((part) => part[0])), xs = p.map((q) => q[0]), ys = p.map((q) => q[1]); const low = (v) => v.reduce((a, b) => Math.min(a, b), Infinity), high = (v) => v.reduce((a, b) => Math.max(a, b), -Infinity); return p.length ? [low(xs), low(ys), high(xs), high(ys)] : null; };
const middle = (r) => { const p = r.shape[0][0]; let area = 0, x = 0, y = 0; p.forEach(([ax, ay], i) => { const [bx, by] = p[(i + 1) % p.length], c = ax * by - bx * ay; area += c; x += (ax + bx) * c; y += (ay + by) * c; }); return area ? [x / (3 * area), y / (3 * area)] : p[0]; };

function drawing(f) {
  const b = bounds(f);
  if (!b) return h("p", { class: "quiet" }, "No room is drawn on this floor.");
  const linked = mine(), pad = 0.5, wide = b[2] - b[0] + 2 * pad, high = b[3] - b[1] + 2 * pad, size = Math.max(wide, high * 1.4) / 62;
  const shown = [...f.rooms].filter((r) => r.shape.length).sort((p, q) => q.area_m2 - p.area_m2);      // small rooms on top, so each can be picked
  const pick = (r) => { picked = r.room_id; page(); };
  return h("div", { class: "plan-drawing" }, s("svg", { viewBox: `${b[0] - pad} ${b[1] - pad} ${wide} ${high}`, role: "group", "aria-label": `${f.name}, seen from above` },
    shown.map((r) => s("path", { d: path(r), class: `room${linked.has(r.room_id) ? " ours" : ""}${r.room_id === picked ? " picked" : ""}`, tabindex: 0, role: "button", "aria-pressed": String(r.room_id === picked), "aria-label": `${r.name || "Room without a name"}, ${r.area_m2} square metres`,
      onclick: () => pick(r), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(r); } } })),
    f.openings.map((o) => s("line", { x1: o.line[0], y1: o.line[1], x2: o.line[2], y2: o.line[3], class: o.kind })),
    f.things.filter((t) => t.x !== null && t.x >= b[0] - 2 && t.x <= b[2] + 2 && t.y >= b[1] - 2 && t.y <= b[3] + 2).map((t) => s("circle", { cx: t.x, cy: t.y, r: size * 0.22, class: `thing${t.room_id && t.room_id === picked ? " picked" : ""}` }, s("title", {}, `${t.kind}: ${t.name}`))),
    shown.filter((r) => r.name && r.area_m2 > size * size * 4).map((r) => { const [x, y] = middle(r), name = r.name.replace(/, [^,]*$/, ""); return s("text", { transform: `translate(${x} ${y}) scale(${size / 16})`, style: "font-size:16px" }, name.length > 18 ? `${name.slice(0, 17)}…` : name); })),
  h("p", { class: "plan-key quiet" }, h("i", { class: "ours" }), "One of our rooms", h("i"), "Not linked, so nothing is measured there", f.things.length > 0 && [h("i", { class: "thing" }), "Equipment"]));
}

function aboutRoom(f) {
  const r = f.rooms.find((x) => x.room_id === picked), name = (id) => f.rooms.find((x) => x.room_id === id)?.name || "a room without a name";
  const nowhere = f.rooms.filter((x) => !x.shape.length);
  if (!r) return h("div", { class: "column" }, h("p", { class: "quiet" }, "Pick a room to see what is in it."), nowhere.length > 0 && h("p", {}, `Named but not drawn: ${list(nowhere.slice(0, 8).map((x) => x.name || "no name"))}${nowhere.length > 8 ? ", and more" : ""}.`));
  const kinds = new Map();
  for (const t of f.things) if (t.room_id === r.room_id) kinds.set(t.kind, (kinds.get(t.kind) ?? 0) + 1);
  const rows = [["Size", `${r.area_m2} m²${r.stated_m2 ? `. The file says ${Math.round(r.stated_m2 * 100) / 100} m²` : ""}`], ["Our room", ours(mine().get(r.room_id)) ?? "None"],
    ["Equipment", kinds.size ? list([...kinds].map(([k, c]) => `${c} × ${k}`)) : "None in the plan"], ["Next to", r.next_to.length ? list([...new Set(r.next_to.map(name))]) : "No other room found"]];
  return h("div", { class: "column" }, h("h3", {}, r.name || "Room without a name"), h("dl", { class: "facts" }, rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)])));
}

/* ------------------------------------------------------------------ which rooms are ours */
function links(may) {
  const drawn = open.plan.floors.map((f) => [f.name, f.rooms.filter((r) => r.shape.length).sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true }))]).filter(([, r]) => r.length);
  const boxes = [], now = new Map(open.links.map((l) => [`${l.home_id} ${l.zone_id}`, l.room_id]));
  const homes = Object.entries(all.homes).map(([id, home]) => h("fieldset", { class: "plan-links" }, h("legend", {}, home.label), Object.entries(home.zones).map(([zone, label]) => {
    const chosen = now.get(`${id} ${zone}`), box = h("select", { disabled: !may }, h("option", { value: "" }, "Not in this plan"),
      drawn.map(([name, rooms]) => h("optgroup", { label: name }, rooms.map((r) => h("option", { value: r.room_id, selected: r.room_id === chosen }, `${r.name || "No name"}, ${r.area_m2} m²`)))));
    boxes.push([id, zone, box]);
    return h("label", {}, label, box);
  })));
  return h("details", { class: "card more", open: true }, h("summary", {}, "Which of these rooms are ours?"), h("div", { class: "column" },
    h("p", { class: "quiet" }, "Each of our rooms can be linked to one room in the plan. In the 3D view, a room without a link stands beside them."), h("div", { class: "plan-homes" }, homes),
    may && h("button", { type: "button", class: "pill dark", style: "justify-self:start", onclick: async () => {
      const chosen = boxes.filter(([, , b]) => b.value).map(([home_id, zone_id, b]) => ({ home_id, zone_id, room_id: b.value }));
      try { await api(`${BASE}/${open.id}/links`, { method: "PUT", json: { links: chosen } }); await loadPlans(); done("Saved. The rooms are linked"); } catch (e) { fail(e); }
    } }, "Save the links")));
}

/* ------------------------------------------------------------------ rooms in a picture */
function editor() {
  const { wide, high } = open.picture, d = draft, tool = d.tool ?? (d.line ? "tap" : "line");
  const marks = s("g"), old = s("g"), svg = s("svg", { viewBox: `0 0 ${wide} ${high}`, class: `plan-picture ${tool}`, role: "img", "aria-label": "The picture of the floor plan" },
    s("image", { href: `/${BASE}/${open.id}/picture`, width: wide, height: high }), old, marks);
  const made = open.plan.floors[0]?.rooms ?? [];
  if (open.asked) {                        // what the app made of it, over the picture
    const [a, b, c, e] = open.asked.line, k = Math.hypot(c - a, e - b) / open.asked.metres;
    put(old, made.filter((r) => r.shape.length).map((r) => s("path", { d: path(r), transform: `scale(${k})`, class: "found" })));
  }
  const at = (e) => { const p = new DOMPoint(e.clientX, e.clientY).matrixTransform(svg.getScreenCTM().inverse()); return [Math.max(0, Math.min(wide, p.x)), Math.max(0, Math.min(high, p.y))].map((v) => Math.round(v * 10) / 10); };
  const paint = (extra = null) => put(marks, d.line && s("line", { x1: d.line[0], y1: d.line[1], x2: d.line[2], y2: d.line[3], class: "length" }),
    d.rooms.map((r, i) => { const [x, y] = r.tap ?? [(r.box[0] + r.box[2]) / 2, (r.box[1] + r.box[3]) / 2]; return [r.box && s("rect", { x: Math.min(r.box[0], r.box[2]), y: Math.min(r.box[1], r.box[3]), width: Math.abs(r.box[2] - r.box[0]), height: Math.abs(r.box[3] - r.box[1]), class: "box" }), s("circle", { cx: x, cy: y, r: 13 }), s("text", { x, y: y + 5 }, String(i + 1))]; }), extra);
  let from = null;
  svg.addEventListener("pointerdown", (e) => { from = at(e); svg.setPointerCapture(e.pointerId); e.preventDefault(); });
  svg.addEventListener("pointermove", (e) => {
    if (!from || tool === "tap") return;
    const [x, y] = at(e);
    paint(tool === "line" ? s("line", { x1: from[0], y1: from[1], x2: x, y2: y, class: "length" }) : s("rect", { x: Math.min(from[0], x), y: Math.min(from[1], y), width: Math.abs(x - from[0]), height: Math.abs(y - from[1]), class: "box" }));
  });
  svg.addEventListener("pointerup", (e) => {
    if (!from) return;
    const a = from, b = at(e); from = null;
    if (tool === "line" && Math.hypot(b[0] - a[0], b[1] - a[1]) > 20) d.line = [...a, ...b];
    else if (tool === "box" && Math.abs(b[0] - a[0]) > 8 && Math.abs(b[1] - a[1]) > 8) d.rooms.push({ name: `Room ${d.rooms.length + 1}`, box: [...a, ...b] });
    else if (tool === "tap") d.rooms.push({ name: `Room ${d.rooms.length + 1}`, tap: b });
    page();
  });
  paint();
  const pick = (id, label) => h("button", { type: "button", "aria-pressed": String(tool === id), onclick: () => { d.tool = id; page(); } }, label);
  const metres = h("input", { type: "number", min: 0.2, max: 500, step: "any", value: d.metres, inputmode: "decimal", "aria-label": "Length of the line in metres", oninput: () => { d.metres = metres.value; } });
  const go = h("button", { type: "button", class: "pill solid", style: "justify-self:start", onclick: async () => {
    if (!d.line || !(Number(d.metres) > 0)) { toast("Draw a line first, and say how long it is"); return; }
    if (!d.rooms.length) { toast("Tap in each room first"); return; }
    go.disabled = true;
    try { await api(`${BASE}/${open.id}/rooms`, { method: "PUT", json: { line: d.line, metres: Number(d.metres), rooms: d.rooms } }); await loadPlans(); done("The rooms are drawn. Compare them with the picture"); } catch (e) { fail(e); go.disabled = false; }
  } }, made.length ? "Draw the rooms again" : "Draw the rooms");
  const says = { line: "Drag along something whose length you know, for example a wall with a number beside it.", tap: "Tap once in the middle of each room. The app looks for its walls.", box: "Drag from one corner of a room to the other. Use this where a tapped room came out wrong." }[tool];
  return h("div", { class: "card column" }, h("h2", {}, "Show the rooms"),
    h("div", { class: "tabs", role: "group", "aria-label": "What to draw" }, pick("line", "1. A known length"), pick("tap", "2. Tap the rooms"), pick("box", "Draw a room as a box")), h("p", {}, says),
    h("div", { class: "plan-view" }, svg, h("div", { class: "column" },
      h("label", { class: "plan-length" }, "The blue line is", metres, "metres long"),
      h("ol", { class: "plan-rooms" }, d.rooms.map((r, i) => h("li", {}, h("input", { value: r.name, maxlength: 80, "aria-label": `Name of room ${i + 1}`, oninput: (e) => { r.name = e.target.value.trim() || `Room ${i + 1}`; } }), h("button", { type: "button", class: "circle", "aria-label": `Remove room ${i + 1}`, onclick: () => { d.rooms.splice(i, 1); page(); } }, icon("close"))))),
      go, h("p", { class: "quiet" }, "In our test on plans the app had never seen, 6 of 10 tapped rooms came out right. So compare each one with the picture."))));
}

/* ------------------------------------------------------------------ adding and removing */
function addBox() {
  const file = h("input", { type: "file", accept: ".ifc,image/png,image/jpeg,image/webp", required: true, "aria-label": "File" }), name = h("input", { maxlength: 120, required: true, "aria-label": "Name", placeholder: "Ground floor" });
  const says = h("p", { class: "quiet", "aria-live": "polite" }), save = h("button", { class: "pill solid", style: "justify-self:start" }, "Add");
  file.addEventListener("change", () => { if (!name.value && file.files[0]) name.value = file.files[0].name.replace(/\.\w+$/, "").replace(/[_-]+/g, " ").slice(0, 120); });
  const el = popup("Add a plan", h("form", { class: "column doc-form", onsubmit: async (e) => {
    e.preventDefault(); save.disabled = true; says.textContent = "Reading the plan. A large building model can take some minutes.";
    try { const { id } = await api(`${BASE}?${new URLSearchParams({ name: name.value })}`, { method: "POST", body: file.files[0], headers: { "content-type": "application/octet-stream" } }); el.close(); all = await api(BASE); await show(id, true); done("The plan was added"); } catch (err) { says.textContent = err.message; save.disabled = false; }
  } }, h("label", {}, "Building model (IFC), or a picture of a floor plan", file), h("label", {}, "Name", name),
  h("p", { class: "quiet" }, "A building model brings its rooms, sizes and equipment. In a picture you show the rooms yourself. The file stays on this computer."), says, save));
}
function removeBox(p) {
  const el = popup(`Remove “${p.name}”?`, h("div", { class: "column" }, h("p", {}, p.state === "used" ? "This plan is in use. The 3D view goes back to its own sketch, and the plan and its links are deleted." : "The plan and its links are deleted."),
    h("button", { type: "button", class: "pill danger solid", style: "justify-self:start", onclick: async () => { try { await api(`${BASE}/${p.id}`, { method: "DELETE" }); if (open?.id === p.id) { open = null; put($("plan-open")); } el.close(); again(); done(`${p.name} was removed`); } catch (e) { fail(e); } } }, "Remove")));
}
export const PLANS = ["Plans", "building", "Building models and floor plans: rooms, sizes and equipment, and which rooms are ours.", loadPlans];
