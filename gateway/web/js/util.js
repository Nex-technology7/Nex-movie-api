// DOM helpers (no innerHTML with data: XSS-safe by construction), API client, toasts, formatting, icons.
export const $ = (s, r = document) => r.querySelector(s);
export function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === false || v == null) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "value") el.value = v;
    else if (k === "checked" || k === "disabled" || k === "selected") el[k] = !!v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const c of kids.flat(Infinity)) { if (c == null || c === false) continue; el.append(c.nodeType ? c : document.createTextNode(String(c))); }
}
export const svgNS = "http://www.w3.org/2000/svg";
export function svg(tag, attrs, ...kids) {
  const el = document.createElementNS(svgNS, tag);
  for (const [k, v] of Object.entries(attrs || {})) if (v != null) el.setAttribute(k, v);
  for (const c of kids.flat()) if (c) el.append(c);
  return el;
}
const ICONS = {
  search: "M11 19a8 8 0 1 1 5.3-14M21 21l-4.3-4.3", film: "M4 4h16v16H4zM8 4v16M16 4v16M4 9h4M4 15h4M16 9h4M16 15h4", tv: "M3 7h18v12H3zM8 3l4 4 4-4",
  info: "M12 8h.01M11 12h1v5h1M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18", trend: "M3 17l6-6 4 4 8-8M15 7h6v6", play: "M8 5v14l11-7z",
  download: "M12 3v12M7 10l5 5 5-5M5 21h14", layers: "M12 3l9 5-9 5-9-5zM3 13l9 5 9-5", cc: "M4 5h16v14H4zM10 10a2.5 2.5 0 1 0 0 4M17 10a2.5 2.5 0 1 0 0 4",
  key: "M15 8a4 4 0 1 1-3.5 6L4 21.5V18h3v-3h3l1.5-1.5", infinity: "M7 8a4 4 0 1 0 0 8c4 0 6-8 10-8a4 4 0 1 1 0 8c-4 0-6-8-10-8", users: "M16 20v-1a4 4 0 0 0-4-4H7a4 4 0 0 0-4 4v1M9.5 11a3.5 3.5 0 1 0 0-7 3.5 3.5 0 0 0 0 7M21 20v-1a4 4 0 0 0-3-3.9M16 4.1a3.5 3.5 0 0 1 0 6.8",
  chart: "M4 20V10M10 20V4M16 20v-8M22 20H2", home: "M3 11l9-8 9 8M5 10v10h14V10", cog: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6M19 12l2-1-2-4-2 1-2-2 1-2-4-2-1 2h-2L8 2 4 4l1 2-2 2 1 2-2 1 2 4 2-1 2 2-1 2 4 2 1-2h2l1 2 4-2-1-2 2-2z",
  terminal: "M4 5h16v14H4zM8 10l3 2-3 2M13 15h4", book: "M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3zM5 17a3 3 0 0 1 3-3h11", copy: "M9 9h11v11H9zM5 15V4h11", check: "M5 12l5 5L20 7",
  sun: "M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10M12 1v2M12 21v2M4.2 4.2l1.4 1.4M18.4 18.4l1.4 1.4M1 12h2M21 12h2M4.2 19.8l1.4-1.4M18.4 5.6l1.4-1.4", moon: "M20 14.5A8 8 0 1 1 9.5 4 6.5 6.5 0 0 0 20 14.5",
  menu: "M4 6h16M4 12h16M4 18h16", x: "M6 6l12 12M18 6L6 18", plus: "M12 5v14M5 12h14", trash: "M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13", refresh: "M20 11a8 8 0 1 0-2.3 5.7M20 4v7h-7",
  shield: "M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z", server: "M4 4h16v6H4zM4 14h16v6H4zM8 7h.01M8 17h.01", activity: "M3 12h4l3-8 4 16 3-8h4", logout: "M9 4H5v16h4M16 8l4 4-4 4M20 12H9", list: "M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01",
};
export function icon(name, size = 18) {
  return svg("svg", { viewBox: "0 0 24 24", width: size, height: size, fill: "none", stroke: "currentColor", "stroke-width": "1.8", "stroke-linecap": "round", "stroke-linejoin": "round", class: "icon", "aria-hidden": "true" }, svg("path", { d: ICONS[name] || ICONS.info }));
}
export function logo(small) {
  return h("a", { class: "logo", href: "#/", "aria-label": "Nex Movie API home" }, h("img", { src: "/favicon.svg", width: 28, height: 28, alt: "" }), h("span", {}, "Nex", h("b", {}, " Movie API")));
}

// ---------------------------------------------------------------- API client
export const session = { me: null, csrf: null };
export async function api(path, { method = "GET", body, raw = false } = {}) {
  const headers = {};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET" && session.csrf) headers["X-CSRF-Token"] = session.csrf;
  let res;
  try { res = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), credentials: "same-origin" }); }
  catch (e) { throw Object.assign(new Error("Network error. Check your connection."), { code: "network" }); }
  if (raw) return res;
  let j = null;
  try { j = await res.json(); } catch (e) { /* non-JSON */ }
  if (!res.ok || (j && j.success === false)) throw Object.assign(new Error((j && j.error && j.error.message) || `Request failed (${res.status})`), { status: res.status, code: j && j.error && j.error.code, details: j && j.error && j.error.details });
  return j;
}
export const data = async (p, o) => (await api(p, o)).data;

// ---------------------------------------------------------------- feedback & formatting
export function toast(msg, kind = "ok") {
  let box = $("#toasts"); if (!box) { box = h("div", { id: "toasts", role: "status", "aria-live": "polite" }); document.body.append(box); }
  const t = h("div", { class: "toast " + kind }, msg); box.append(t); setTimeout(() => t.remove(), 3800);
}
export async function copy(text, label = "Copied") {
  try { await navigator.clipboard.writeText(text); toast(label); }
  catch (e) { const ta = h("textarea", { class: "sr" }, text); document.body.append(ta); ta.select(); try { document.execCommand("copy"); toast(label); } catch (_) { toast("Copy failed", "err"); } ta.remove(); }
}
export const num = n => (n == null ? "—" : Number(n).toLocaleString());
export const pct = n => (n == null ? "—" : (n * 100).toFixed(n < 0.01 && n > 0 ? 2 : 1) + "%");
export const ms = n => (n == null ? "—" : (n >= 1000 ? (n / 1000).toFixed(2) + " s" : Math.round(n) + " ms"));
export function ago(ts) {
  if (!ts) return "never";
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 60) return "just now"; if (s < 3600) return Math.floor(s / 60) + " min ago"; if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}
export const dt = ts => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "—");
export const dateOnly = ts => (ts ? new Date(ts * 1000).toLocaleDateString([], { dateStyle: "medium" }) : "—");
export function bytes(n) { if (!n) return "0 B"; const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0; while (n >= 1024 && i < 4) { n /= 1024; i++; } return n.toFixed(i ? 1 : 0) + " " + u[i]; }
export const statusClass = s => (s >= 500 ? "bad" : s >= 400 ? "warn" : "good");
export const badge = (text, kind = "") => h("span", { class: "badge " + kind }, text);
export function setTheme(t) { document.documentElement.setAttribute("data-theme", t); try { localStorage.setItem("nex-theme", t); } catch (e) {} }
export const theme = () => document.documentElement.getAttribute("data-theme");
export function themeButton() {
  const b = h("button", { class: "icon-btn", type: "button", "aria-label": "Toggle theme", title: "Toggle light / dark theme" });
  const paint = () => { b.replaceChildren(icon(theme() === "dark" ? "sun" : "moon")); };
  b.addEventListener("click", () => { setTheme(theme() === "dark" ? "light" : "dark"); paint(); });
  paint(); return b;
}
export function empty(title, text) { return h("div", { class: "empty" }, h("strong", {}, title), text && h("p", {}, text)); }
export function loading() { return h("div", { class: "loading", role: "status" }, h("span", { class: "spinner" }), "Loading…"); }
export function errorBox(e) { return h("div", { class: "notice bad", role: "alert" }, e.message || String(e)); }
export function modal(title, body, actions) {
  const close = () => { ov.remove(); document.removeEventListener("keydown", esc); };
  const esc = ev => ev.key === "Escape" && close();
  const ov = h("div", { class: "overlay", onclick: ev => ev.target === ov && close() },
    h("div", { class: "modal glass", role: "dialog", "aria-modal": "true", "aria-label": title }, h("h3", {}, title), body, h("div", { class: "row end" }, ...(actions ? actions(close) : [h("button", { class: "btn", onclick: close }, "Close")]))));
  document.addEventListener("keydown", esc); document.body.append(ov); return close;
}
