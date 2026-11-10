import { h, icon, data, session, loading, errorBox } from "./util.js";
import { codeBlock, pretty, snippets, tabbedCode, urlFor } from "./code.js";
import { nav, footer } from "./shell.js";

let CAT = null;
const load = async () => (CAT ||= await data("/api/docs/catalog"));

function paramTable(ps) {
  if (!ps.length) return h("p", { class: "muted" }, "No parameters.");
  return h("div", { class: "tablewrap params" }, h("table", {}, h("thead", {}, h("tr", {}, ["Parameter", "Type", "Description", "Default"].map(c => h("th", {}, c)))),
    h("tbody", {}, ps.map(p => h("tr", {}, h("td", {}, h("span", { class: "inline-code" }, p.name), p.required && h("span", { class: "req" }, "required")),
      h("td", {}, p.type + (p.enum ? " · " + p.enum.join(" | ") : "")), h("td", {}, p.description), h("td", { class: "mono" }, p.default ?? "—"))))));
}
export function endpointCard(ep, base) {
  const sn = snippets(base, ep.path, ep.example);
  return h("article", { class: "card ep", id: ep.path }, h("h3", {}, h("span", { class: "method" }, ep.method), ep.path),
    h("p", {}, ep.summary), ep.notes && h("div", { class: "notice" }, ep.notes),
    h("div", { class: "row" }, h("span", { class: "badge" }, icon("key", 12), "Auth: " + ep.auth), h("span", { class: "badge good" }, "Free · unlimited"),
      h("a", { class: "btn sm", href: session.me ? "#/dashboard/playground?ep=" + encodeURIComponent(ep.path) : "#/signin" }, icon("terminal", 14), "Try it")),
    h("h4", {}, "Query parameters"), paramTable(ep.params),
    h("h4", {}, "Example request"), tabbedCode(sn),
    h("h4", {}, "Example response ", h("span", { class: "faint" }, "(abbreviated; values are illustrative)")), codeBlock(pretty(ep.response), { lang: "json" }),
    h("h4", {}, "Error codes"), h("div", { class: "row" }, ep.errors.map(c => h("span", { class: "inline-code" }, c))));
}

export async function docs(root, cat) {
  root.replaceChildren(nav("docs"), h("div", { class: "wrap" }, loading()));
  let c;
  try { c = await load(); } catch (e) { root.replaceChildren(nav("docs"), h("div", { class: "wrap" }, errorBox(e))); return; }
  const cur = c.categories.find(k => k.id === cat);
  const side = h("aside", { class: "side glass", "aria-label": "Documentation sections" }, h("div", { class: "sec" }, "Guide"),
    h("a", { href: "#/docs", class: !cur ? "on" : "" }, icon("book", 16), "Getting started"), h("div", { class: "sec" }, "Endpoints"),
    c.categories.map(k => h("a", { href: "#/docs/" + k.id, class: cur?.id === k.id ? "on" : "" }, icon("list", 16), k.name)));
  let main;
  if (cur) {
    const eps = c.endpoints.filter(e => e.categories.includes(cur.id));
    main = h("div", {}, h("header", {}, h("h2", {}, cur.name), h("p", { class: "muted" }, cur.description)), eps.map(e => endpointCard(e, c.baseUrl)));
  } else {
    main = h("div", {}, h("header", {}, h("h2", {}, "Getting started"), h("p", { class: "muted" }, "Base URL: ", h("span", { class: "inline-code" }, c.baseUrl))),
      h("div", { class: "card ep" }, h("h3", { style: null }, "Authentication"),
        h("p", {}, "Create a key in your dashboard, then send it in a header. Keys in the query string are rejected."),
        codeBlock(`# Header style\ncurl "${c.baseUrl}/api/v1/trending" -H "X-API-Key: YOUR_API_KEY"\n\n# Bearer style\ncurl "${c.baseUrl}/api/v1/trending" -H "Authorization: Bearer YOUR_API_KEY"`),
        h("p", { class: "muted" }, "Revoked keys stop working immediately. There are no plans, quotas or credits: every key can call every endpoint."),
        h("h4", {}, "Response envelope"), codeBlock(pretty({ success: true, data: "…", meta: { requestId: "9f3c2a71d0b44e1a", pagination: { page: 1, perPage: 24, hasMore: true } } }), { lang: "json" }),
        h("h4", {}, "Typical flow"), h("ol", {}, h("li", {}, h("span", { class: "inline-code" }, "/search"), " → pick a title (note subjectId and detailPath)"), h("li", {}, h("span", { class: "inline-code" }, "/movie/details"), " or ", h("span", { class: "inline-code" }, "/series/episodes")),
          h("li", {}, h("span", { class: "inline-code" }, "/movie/qualities"), " → see every resolution"), h("li", {}, h("span", { class: "inline-code" }, "/movie/stream"), " or ", h("span", { class: "inline-code" }, "/movie/download"), " with quality=720p"))),
      h("div", { class: "grid g2 mt" }, c.categories.map(k => h("a", { class: "cat", href: "#/docs/" + k.id }, h("b", {}, k.name), h("span", {}, k.description)))));
  }
  root.replaceChildren(nav("docs"), h("div", { class: "wrap docs" }, side, h("main", { class: "page" }, main)), footer());
}
