// Small parts both screens use. The icons are our own drawings on a 24 by 24 grid.
import { h, s } from "./dom.js";

const ICONS = {
  home: "M4 11l8-7 8 7v8a1.5 1.5 0 0 1-1.5 1.5H15v-6H9v6H5.500A1.500 1.500 0 0 1 4 19z",
  rooms: "M4 4h7v9H4z M14 4h6v5h-6z M14 12h6v8h-6z M4 16h7v4H4z",
  ask: "M12 3.500l1.900 5.100 5.100 1.900-5.100 1.900L12 17.500l-1.900-5.100L5 10.500l5.100-1.900z M18.500 16l.8 2.200 2.200.8-2.200.8-.8 2.200-.8-2.200-2.200-.8 2.200-.8z",
  menu: "M4 7h.01 M8.500 7H20 M4 12h.01 M8.500 12H20 M4 17h.01 M8.500 17H20",
  bell: "M6 16.500V11a6 6 0 0 1 12 0v5.500l1.500 1.500h-15z M10 20.500a2.200 2.200 0 0 0 4 0",
  shield: "M12 3l7.500 2.800v5.700c0 4.500-3 7.800-7.500 9.500-4.500-1.700-7.500-5-7.500-9.500V5.800z M8.800 12l2.300 2.300 4.200-4.300",
  shield_off: "M12 3l7.500 2.800v5.700c0 4.500-3 7.800-7.500 9.500-4.500-1.700-7.500-5-7.500-9.500V5.800z M9.500 9.500l5 5 M14.500 9.500l-5 5",
  warning: "M12 4l9 15.500H3z M12 10v4.500 M12 17h.01",
  temperature: "M14 13.500V5.500a2 2 0 0 0-4 0v8a4 4 0 1 0 4 0z M12 9v7.500",
  humidity: "M12 3.500s6 6.300 6 10.700a6 6 0 0 1-12 0c0-4.400 6-10.700 6-10.700z",
  gas: "M4 9.500c2-2 4-2 6 0s4 2 6 0 M8 14.500c2-2 4-2 6 0s4 2 6 0 M4 19.500c2-2 4-2 6 0s4 2 6 0 M8 4.800h.01 M14 5h.01",
  reading: "M3 12h4l2.500-6.500 4.500 13 2.500-6.500H21",
  hot: "M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8z M12 2.500v2 M12 19.500v2 M2.500 12h2 M19.500 12h2 M5.300 5.300l1.400 1.400 M17.300 17.300l1.400 1.400 M5.300 18.700l1.400-1.400 M17.300 6.700l1.400-1.400",
  cold: "M12 3v18 M4.200 7.500l15.600 9 M19.800 7.500l-15.600 9 M9.500 4.500L12 7l2.500-2.500 M9.500 19.500L12 17l2.500 2.500",
  stuffy: "M7 18h10a4 4 0 0 0 .5-8 5.500 5.500 0 0 0-10.600-.8A4.500 4.500 0 0 0 7 18z",
  damp: "M8 4s3.500 3.800 3.500 6.500a3.500 3.500 0 0 1-7 0C4.500 7.800 8 4 8 4z M16.500 11s3 3.300 3 5.700a3 3 0 0 1-6 0c0-2.400 3-5.700 3-5.700z",
  dry: "M12 3.500s6 6.300 6 10.700a6 6 0 0 1-12 0c0-4.400 6-10.700 6-10.700z M4 4l16 16",
  living: "M5 11V8a2.500 2.500 0 0 1 2.500-2.500h9A2.500 2.500 0 0 1 19 8v3 M3.500 12.500a1.700 1.700 0 0 1 3.400 0V14h10.200v-1.500a1.700 1.700 0 0 1 3.400 0V18h-17z M6 18v2 M18 18v2",
  bedroom: "M3.500 19v-6.500h17V19 M3.500 16.500h17 M5.500 12.500V7.500A1.500 1.500 0 0 1 7 6h10a1.500 1.500 0 0 1 1.500 1.500v5 M8.500 12.500V10h7v2.500",
  kitchen: "M5 10h14v7a2.500 2.500 0 0 1-2.500 2.500h-9A2.500 2.500 0 0 1 5 17z M3 12h2 M19 12h2 M7 7.500h10 M12 5v2.500",
  office: "M4 5h16v10.500H4z M9 19.500h6 M12 15.500v4",
  bathroom: "M3.500 12h17v2.500a4.500 4.500 0 0 1-4.500 4.500H8a4.500 4.500 0 0 1-4.500-4.500z M6 12V6a2 2 0 0 1 4 0",
  other: "M6 20V5.500A1.500 1.500 0 0 1 7.500 4h9A1.500 1.500 0 0 1 18 5.500V20 M4 20h16 M14.500 12h.01",
  back: "M14.500 5l-7 7 7 7",
  next: "M9.500 5l7 7-7 7",
  close: "M6 6l12 12 M18 6L6 18",
  send: "M12 19V5 M6 11l6-6 6 6",
  camera: "M4 8h3.500l1.500-2.500h6L16.500 8H20v11H4z M12 10a3.300 3.300 0 1 0 0 6.600 3.300 3.300 0 0 0 0-6.600z",
  reset: "M19.500 12a7.500 7.500 0 1 1-2.300-5.400 M19.500 4v4h-4",
  idea: "M9 17.500h6 M10 20.500h4 M8.500 14.500a6 6 0 1 1 7 0l-.5 3h-6z",
  question: "M9 9.200a3 3 0 1 1 4.300 2.700c-.9.500-1.300 1-1.300 2.100 M12 17.500h.01",
  eye: "M2.500 12S6 5.500 12 5.500 21.500 12 21.500 12 18 18.500 12 18.500 2.500 12 2.500 12z M12 9.500a2.500 2.500 0 1 0 0 5 2.500 2.500 0 0 0 0-5z",
  range: "M4 8h9 M17 8h3 M15 6v4 M4 16h3 M11 16h9 M9 14v4",
  plug: "M9 3.500V8 M15 3.500V8 M6.500 8h11v3a5.500 5.500 0 0 1-11 0z M12 16.500v4",
  info: "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17z M12 11v5 M12 8h.01",
  sensor: "M7 7h10v10H7z M10 3.500V7 M14 3.500V7 M10 17v3.500 M14 17v3.500 M3.500 10H7 M3.500 14H7 M17 10h3.500 M17 14h3.500",
  list: "M5 4h14v16H5z M8.500 9h7 M8.500 13h7 M8.500 17h4",
  book: "M12 6.500C10 5 7 4.500 3.500 5v13.500c3.500-.5 6.500 0 8.500 1.500 2-1.500 5-2 8.500-1.500V5C17 4.500 14 5 12 6.500z M12 6.500V20",
  compare: "M4 5h6.500v14H4z M13.500 5H20v14h-6.500z",
  chart: "M5 20V11 M12 20V4 M19 20v-6",
  play: "M12 3.500a8.500 8.500 0 1 0 0 17 8.500 8.500 0 0 0 0-17z M10.300 8.800v6.400l5-3.200z",
  check: "M5 12.500l4.500 4.500L19 7.500",
  power: "M12 3.500v8 M7.200 6.800a7.500 7.500 0 1 0 9.600 0",
  mail: "M3.500 6h17v12.500h-17z M4 6.500l8 6.500 8-6.500",
  tool: "M14.500 6.500a4 4 0 0 1 5-1l-2.500 2.500 1 1.500 1.500.5 1.500-1.500a4 4 0 0 1-5.500 4.500L8.500 20a2.100 2.100 0 0 1-3-3l7-7a4 4 0 0 1 2-3.500z",
  air: "M3.500 5h17v7h-17z M7 9h10 M8 15.500v2.500 M12 15.500v4 M16 15.500v2.500",
  building: "M5 20V4.500h9V20 M14 9.500h5V20 M3.500 20h17 M8 8h3 M8 11.500h3 M8 15h3 M16.500 13h.01 M16.500 16.500h.01",
  search: "M10.500 4a6.500 6.500 0 1 0 0 13 6.500 6.500 0 0 0 0-13z M15.500 15.500L20 20",
  mic: "M12 3.500a2.800 2.800 0 0 0-2.800 2.800v5a2.800 2.800 0 0 0 5.600 0v-5A2.800 2.800 0 0 0 12 3.500z M6 11.500a6 6 0 0 0 12 0 M12 17.500v3",
  stop: "M7.500 7.500h9v9h-9z",
  leave: "M14 4H6v16h8 M10.500 12H21 M17.500 8.500L21 12l-3.500 3.500",
};
export function icon(name, attrs = {}) {
  return s("svg", { viewBox: "0 0 24 24", class: "icon", "aria-hidden": "true", ...attrs }, s("path", { d: ICONS[name] ?? ICONS.info }));
}

export const sign = (name, kind = "") => h("span", { class: `sign ${kind}` }, kind === "unknown" ? null : icon(name));
// How each kind of statement is marked in an answer.
export const CLAIM_SIGN = { measurement: ["reading"], derived: ["reading"], trend: ["chart"], unavailable: ["", "unknown"], visual: ["eye"], document: ["book"],
  hypothesis: ["question", "maybe"], recommendation: ["idea", "blue"] };

// An alert must never sit behind a small window.
// The label of everything that does not come from real sensors: the word Prototype, and the mode that makes the readings.
const MODE = { demo: "On-screen demo", kit: "Virtual kit", full: "Virtual full scale" };
export const prototype = (origin, mode) => (!origin || origin === "live" ? "" : `Prototype${origin === "replay" ? ": recording" : MODE[mode] ? `: ${MODE[mode]}` : ""}`);

export const closePopups = () => document.querySelectorAll("dialog[open]").forEach((d) => d.close());

// The floating bar, and the same list as a side menu: [[id, label, icon], ...]
// `news` maps an id to how many new things wait there.
export const barButtons = (items, current, pick, news = {}) => items.map(([id, label, name]) =>
  h("button", { type: "button", "aria-current": id === current ? "page" : null, onclick: () => pick(id) }, icon(name), label,
    news[id] > 0 && h("i", { class: "badge", "aria-label": `${news[id]} new` }, String(news[id]))));

let timer;
// A small pop-up. `done` says that an action was completed, `toast` says anything else, such as why it was not.
export function toast(text, lasting = false, mark = null) {
  const el = document.getElementById("toast");
  clearTimeout(timer);
  el.replaceChildren(...[mark && icon(mark), text].filter(Boolean));
  el.hidden = !text;
  // An open window lies above the page, so there the pop-up has to go into the same layer.
  if (el.matches(":popover-open")) el.hidePopover();
  if (text && document.querySelector("dialog[open]")) { el.popover = "manual"; el.showPopover(); } else el.removeAttribute("popover");
  if (text && !lasting) timer = setTimeout(() => { el.hidden = true; }, 5000);
}

export const done = (text) => toast(text, false, "check");

// A small window over the page, so people keep the place they came from.
export function popup(title, content, { wide = false } = {}) {
  const el = h("dialog", { class: wide ? "wide" : null, "aria-label": title },
    h("div", { class: "popup-top" }, h("h2", {}, title), h("button", { class: "circle", "aria-label": "Close", onclick: () => el.close() }, icon("close"))), content);
  el.addEventListener("click", (e) => { if (e.target === el) el.close(); });
  el.addEventListener("close", () => el.remove());
  document.body.append(el);
  el.showModal();
  return el;
}
