// Shared chrome: top navigation, footer, and the sidebar layouts for the dashboard and admin console.
import { h, icon, logo, themeButton, session, data, toast, api } from "./util.js";

export function nav(active) {
  const links = h("nav", { class: "links", id: "navlinks", "aria-label": "Main" },
    h("a", { href: "#/docs", class: active === "docs" ? "active" : "" }, "Docs"),
    h("a", { href: "#/", onclick: () => { setTimeout(() => document.getElementById("features")?.scrollIntoView(), 30); } }, "Features"),
    h("a", { href: "/api/status", target: "_blank", rel: "noopener" }, "API status"),
    session.me && h("a", { href: "#/dashboard", class: active === "dashboard" ? "active" : "" }, "Dashboard"),
    session.me?.isAdmin && h("a", { href: "#/admin", class: active === "admin" ? "active" : "" }, "Admin"));
  const burger = h("button", { class: "icon-btn burger", type: "button", "aria-label": "Menu", "aria-expanded": "false", onclick: () => { const o = links.classList.toggle("open"); burger.setAttribute("aria-expanded", o); } }, icon("menu"));
  links.addEventListener("click", e => e.target.closest("a") && links.classList.remove("open"));
  return h("header", { class: "nav" }, h("div", { class: "wrap" }, h("div", { class: "bar glass" }, logo(), links,
    h("div", { class: "right-tools" }, themeButton(),
      session.me ? h("button", { class: "btn sm hide-sm", type: "button", onclick: signOut }, icon("logout", 15), "Sign out") : h("a", { class: "btn sm hide-sm", href: "#/signin" }, "Sign in"),
      session.me ? h("a", { class: "btn primary sm", href: "#/dashboard" }, "Dashboard") : h("a", { class: "btn primary sm", href: "#/register" }, "Get started"), burger))));
}
export async function signOut() {
  try { await api("/auth/logout", { method: "POST" }); } catch (e) { /* cookie cleared anyway */ }
  session.me = null; session.csrf = null; location.hash = "#/"; location.reload();
}
export function footer(stats) {
  return h("footer", { class: "site" }, h("div", { class: "wrap cols" },
    h("div", {}, logo(), h("p", { class: "muted" }, "A free, unlimited movie & TV data API."), h("p", { class: "faint" }, "© ", new Date().getFullYear(), " Nex Innovation")),
    h("div", {}, h("h4", {}, "Product"), h("a", { href: "#/docs" }, "Documentation"), h("a", { href: "#/register" }, "Get an API key"), h("a", { href: "/openapi.json" }, "OpenAPI schema")),
    h("div", {}, h("h4", {}, "Status"), h("a", { href: "/api/status", target: "_blank", rel: "noopener" }, "API status"), h("a", { href: "/health", target: "_blank", rel: "noopener" }, "Health check"),
      h("span", { class: "faint" }, stats?.version ? "Version " + stats.version : "")),
    h("div", {}, h("h4", {}, "Nex Innovation"), h("a", { href: "#/docs/account" }, "Provider & usage endpoints"), h("a", { href: "#/signin" }, "Sign in"))));
}

/** Sidebar shell used by dashboard and admin. items: [[href,label,icon]] or ["Section"] */
export function appShell(kind, items, current, content) {
  const side = h("aside", { class: "side glass", "aria-label": kind + " navigation" }, items.map(it => it.length === 1 ? h("div", { class: "sec" }, it[0]) :
    h("a", { href: it[0], class: current === it[0] ? "on" : "", "aria-current": current === it[0] ? "page" : null }, icon(it[2], 17), it[1])));
  return h("div", { class: "wrap shell" }, side, h("main", { class: "page" }, content));
}
export function pageHeader(title, sub, ...actions) { return h("header", {}, h("div", {}, h("h2", {}, title), sub && h("p", {}, sub)), h("div", { class: "row" }, ...actions)); }
export function kpi(label, value, sub) { return h("div", { class: "card kpi" }, h("div", { class: "l" }, label), h("div", { class: "v" }, value), sub && h("div", { class: "s" }, sub)); }
export function table(head, rows, { empty = "Nothing to show yet." } = {}) {
  if (!rows.length) return h("div", { class: "tablewrap" }, h("div", { class: "empty" }, empty));
  return h("div", { class: "tablewrap" }, h("table", {}, h("thead", {}, h("tr", {}, head.map(c => h("th", {}, c)))), h("tbody", {}, rows.map(r => h("tr", {}, r.map(c => h("td", {}, c)))))));
}
export { data, toast };
