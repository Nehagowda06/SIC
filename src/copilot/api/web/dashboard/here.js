// Which home the pages are about. Every request for one home goes through `at`, so none can forget it.
import { api } from "../shared/dom.js";

const KEY = "copilot.home";
let id = localStorage.getItem(KEY);

export const homeId = () => id;
export function choose(next) { id = next; localStorage.setItem(KEY, next); }
export const withHome = (path, home = id) => `${path}${path.includes("?") ? "&" : "?"}home=${encodeURIComponent(home)}`;
export const at = (path, options, home = id) => api(withHome(path, home), options);
