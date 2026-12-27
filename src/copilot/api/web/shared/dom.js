// Build elements without innerHTML: every label and answer is treated as plain text.
export function h(tag, attrs = {}, ...children) {
  return fill(document.createElement(tag), attrs, children);
}
export function s(tag, attrs = {}, ...children) {
  return fill(document.createElementNS("http://www.w3.org/2000/svg", tag), attrs, children);
}
function fill(el, attrs, children) {
  for (const [k, v] of Object.entries(attrs)) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  el.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return el;
}

// Replace what is inside an element. False, null and undefined are left out.
export function put(el, ...children) {
  el.replaceChildren(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
}

// In the online demo each tenant's screen has its own address, such as /tenant/flat-101/.
const ROOT = location.pathname.match(/^\/tenant\/[^/]+/)?.[0] ?? "";

export async function api(path, options = {}) {
  if (options.json !== undefined) {
    options = { ...options, body: JSON.stringify(options.json), headers: { "content-type": "application/json" } };
  }
  const res = await fetch(`${ROOT}/${path}`, options);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    const error = new Error(typeof body.detail === "string" ? body.detail : `The request failed (${res.status}).`);
    throw Object.assign(error, { status: res.status });
  }
  return body;
}

export function ago(seconds) {
  if (seconds < 90) return `${Math.max(0, Math.round(seconds))} s ago`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min ago`;
  return `${Math.round(seconds / 3600)} h ago`;
}

export function clockTime(utc) {
  return new Date(utc).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

export function withUnit(value, decimals, unit) {
  const n = value.toFixed(decimals);
  return unit === "%" ? `${n}%` : `${n} ${unit}`.trim();
}
