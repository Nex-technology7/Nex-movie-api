import { h, icon, api, data, session, toast, copy, num, pct, ms, ago, dt, dateOnly, badge, statusClass, loading, errorBox, empty, modal } from "./util.js";
import { lineChart, barList, donut, PALETTE } from "./charts.js";
import { codeBlock, pretty, snippets, tabbedCode, urlFor } from "./code.js";
import { nav, footer, appShell, pageHeader, kpi, table, signOut } from "./shell.js";

const ITEMS = [["Account"], ["#/dashboard", "Overview", "home"], ["#/dashboard/keys", "API keys", "key"], ["#/dashboard/playground", "Playground", "terminal"], ["#/docs", "API documentation", "book"],
  ["Insights"], ["#/dashboard/analytics", "Request analytics", "chart"], ["#/dashboard/activity", "Recent activity", "activity"], ["#/dashboard/settings", "Settings", "cog"]];
const PAGES = { "": overview, keys, playground, analytics, activity, settings };

export async function dashboard(root, sub, query) {
  const fn = PAGES[sub] || overview, here = sub ? "#/dashboard/" + sub : "#/dashboard";
  const body = h("div", {}, loading());
  root.replaceChildren(nav("dashboard"), appShell("dashboard", ITEMS, here, body), footer());
  try { body.replaceChildren(...[await fn(query)].flat().filter(Boolean)); } catch (e) { body.replaceChildren(errorBox(e)); }
}

// ------------------------------------------------------------------ overview
async function overview() {
  const [a, keys] = await Promise.all([data("/api/console/analytics?days=30"), data("/api/console/keys")]);
  const active = keys.filter(k => k.status === "active");
  return [pageHeader("Overview", `Welcome, ${session.me.user.displayName || session.me.user.email || "developer"}. Usage is free and unlimited.`, h("a", { class: "btn primary", href: "#/dashboard/keys" }, icon("plus", 16), "New API key")),
    !active.length && h("div", { class: "notice" }, h("b", {}, "Create your first API key. "), "Open ", h("a", { href: "#/dashboard/keys" }, "API keys"), ", name it, and copy the secret: it is shown once."),
    h("div", { class: "grid g4" }, kpi("Total requests", num(a.requests), "last 30 days"), kpi("Successful", num(a.successful), a.requests ? pct(1 - (a.errorRate || 0)) : "—"), kpi("Failed", num(a.failed), "status 4xx / 5xx"), kpi("Avg response time", ms(a.avgDurationMs), "p95 " + ms(a.p95DurationMs))),
    h("div", { class: "card mt" }, h("h3", {}, "Requests per day"), a.requests ? lineChart(a.daily.map(d => d.date), [{ name: "Requests", color: "#6d3df2", values: a.daily.map(d => d.requests) }, { name: "Failed", color: "#c2284a", values: a.daily.map(d => d.errors) }]) : empty("No requests yet", "Make a call with your key and it will show up here.")),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "Most-used endpoints"), a.byRoute.length ? barList(a.byRoute.slice(0, 6).map(r => ({ label: r.route.replace("/api/v1", ""), value: r.count }))) : empty("No data yet")),
      h("div", { class: "card" }, h("h3", {}, "Recent requests"), await recent(6)))];
}
async function recent(n, extra = "") {
  const rows = await data(`/api/console/logs?limit=${n}${extra}`);
  return table(["Time", "Endpoint", "Status", "Time"], rows.map(r => [ago(r.ts), h("span", { class: "mono" }, r.route.replace("/api/v1", "")), badge(r.status, statusClass(r.status)), ms(r.durationMs)]), { empty: "No requests yet." });
}

// ------------------------------------------------------------------ keys
function secretModal(k, title) {
  const box = h("div", { class: "secret" }, h("span", { class: "grow" }, k.key), h("button", { class: "btn sm", type: "button", onclick: () => copy(k.key, "API key copied") }, icon("copy", 14), "Copy"));
  modal(title, h("div", {}, h("div", { class: "notice warn" }, "This is the only time the full key is shown. Store it somewhere safe: it cannot be retrieved later, only regenerated."), box), close => [h("button", { class: "btn primary", onclick: () => { close(); } }, "I saved it")]);
}
async function keys() {
  const list = h("div", { class: "grid" });
  const refresh = async () => {
    const ks = await data("/api/console/keys");
    list.replaceChildren(...(ks.length ? ks.map(keyCard) : [empty("No API keys yet", "Create one to start calling the API.")]));
  };
  function keyCard(k) {
    const rev = k.status !== "active";
    return h("div", { class: "card keycard" + (rev ? " revoked" : "") }, h("div", {},
      h("div", { class: "row" }, h("strong", {}, k.label), badge(rev ? "Revoked" : (k.expiresAt && k.expiresAt < Date.now() / 1000 ? "Expired" : "Active"), rev ? "bad" : "good"), h("span", { class: "mono faint" }, k.prefix + "…")),
      h("div", { class: "keymeta" }, h("span", {}, "Created ", dateOnly(k.createdAt)), h("span", {}, "Last used ", ago(k.lastUsedAt)), k.expiresAt && h("span", {}, "Expires ", dateOnly(k.expiresAt)),
        h("span", {}, num(k.usage.requests), " requests · ", num(k.usage.failed), " failed"))),
      h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => keyStats(k) }, icon("chart", 14), "Stats"),
        !rev && h("button", { class: "btn sm", onclick: async () => { if (!confirm("Regenerate this key? The current secret stops working immediately.")) return; try { secretModal(await data(`/api/console/keys/${k.id}/rotate`, { method: "POST" }), "New key generated"); await refresh(); } catch (e) { toast(e.message, "err"); } } }, icon("refresh", 14), "Regenerate"),
        !rev && h("button", { class: "btn sm danger", onclick: async () => { if (!confirm("Revoke this key? Requests using it fail immediately.")) return; try { await api(`/api/console/keys/${k.id}/revoke`, { method: "POST" }); toast("Key revoked"); await refresh(); } catch (e) { toast(e.message, "err"); } } }, "Revoke"),
        rev && h("button", { class: "btn sm danger", onclick: async () => { if (!confirm("Delete this revoked key and its record?")) return; try { await api(`/api/console/keys/${k.id}`, { method: "DELETE" }); await refresh(); } catch (e) { toast(e.message, "err"); } } }, icon("trash", 14), "Delete")));
  }
  async function keyStats(k) {
    const body = h("div", {}, loading()); modal(`Usage: ${k.label}`, body);
    try {
      const s = await data(`/api/console/keys/${k.id}/stats?days=30`);
      body.replaceChildren(h("div", { class: "grid g3" }, kpi("Requests", num(s.requests), "30 days"), kpi("Failed", num(s.failed)), kpi("Avg time", ms(s.avgDurationMs))),
        h("div", { class: "mt" }, s.byRoute.length ? barList(s.byRoute.slice(0, 5).map(r => ({ label: r.route.replace("/api/v1", ""), value: r.count }))) : h("p", { class: "muted" }, "No requests with this key in the last 30 days.")));
    } catch (e) { body.replaceChildren(errorBox(e)); }
  }
  const create = () => {
    const label = h("input", { id: "kl", maxlength: 60, placeholder: "e.g. Mobile app", required: true }), exp = h("select", { id: "ke" }, h("option", { value: "" }, "Never expires"), h("option", { value: "30" }, "30 days"), h("option", { value: "90" }, "90 days"), h("option", { value: "365" }, "1 year"));
    modal("Create API key", h("div", {}, h("div", { class: "field" }, h("label", { for: "kl" }, "Name"), label), h("div", { class: "field" }, h("label", { for: "ke" }, "Expiry"), exp)), close => [h("button", { class: "btn", onclick: close }, "Cancel"),
      h("button", { class: "btn primary", onclick: async () => { if (!label.value.trim()) return label.focus(); try { const k = await data("/api/console/keys", { method: "POST", body: { label: label.value, expiresInDays: exp.value ? +exp.value : null } }); close(); secretModal(k, "Your new API key"); await refresh(); } catch (e) { toast(e.message, "err"); } } }, "Create key")]);
  };
  await refresh();
  return [pageHeader("API keys", "Create as many named keys as you need. Secrets are stored only as hashes.", h("button", { class: "btn primary", onclick: create }, icon("plus", 16), "Create key")), list,
    h("div", { class: "card mt" }, h("h3", {}, "Using a key"), codeBlock(`curl "${location.origin}/api/v1/trending" \\\n  -H "X-API-Key: YOUR_API_KEY"\n\n# or\ncurl "${location.origin}/api/v1/trending" \\\n  -H "Authorization: Bearer YOUR_API_KEY"`))];
}

// ------------------------------------------------------------------ playground
async function playground(query) {
  const [cat, ks] = await Promise.all([data("/api/docs/catalog"), data("/api/console/keys")]);
  const active = ks.filter(k => k.status === "active");
  const want = query.get("ep"), eps = cat.endpoints;
  let ep = eps.find(e => e.path === want) || eps.find(e => e.path === "/api/v1/search");
  const epSel = h("select", { id: "ep", "aria-label": "Endpoint" }, cat.categories.filter(c => c.id !== "account").concat(cat.categories.filter(c => c.id === "account")).map(c => h("optgroup", { label: c.name }, eps.filter(e => e.categories[0] === c.id).map(e => h("option", { value: e.path, selected: e.path === ep.path }, e.path.replace("/api/v1", ""))))));
  const keySel = h("select", { id: "key" }, active.map(k => h("option", { value: k.id }, `${k.label} (${k.prefix}…)`)), h("option", { value: "__paste" }, "Paste a key manually…"));
  const pasted = h("input", { id: "pk", type: "password", placeholder: "nma_live_…", autocomplete: "off" }), pasteField = h("div", { class: "field" }, h("label", { for: "pk" }, "API key (used only in your browser for this request)"), pasted);
  pasteField.hidden = true;
  const fields = h("div", {}), out = h("div", {}), codeHost = h("div", {}), meta = h("div", { class: "meta" });
  let values = {}, last = null;
  const sync = () => { pasteField.hidden = keySel.value !== "__paste"; };
  const buildForm = () => {
    values = Object.fromEntries(ep.params.map(p => [p.name, p.example ?? ""]));
    fields.replaceChildren(...(ep.params.length ? ep.params.map(p => {
      const inp = p.enum ? h("select", { id: "p_" + p.name }, ["", ...p.enum].map(v => h("option", { value: v, selected: String(v) === String(p.example) }, v || "(default)"))) : h("input", { id: "p_" + p.name, value: p.example ?? "", placeholder: p.default != null ? "default: " + p.default : "", inputmode: p.type === "integer" ? "numeric" : null });
      inp.addEventListener("input", () => { values[p.name] = inp.value; code(); });
      return h("div", { class: "field" }, h("label", { for: "p_" + p.name }, p.name, p.required && h("span", { class: "req" }, "required")), inp, h("div", { class: "hint" }, p.description));
    }) : [h("p", { class: "muted" }, "This endpoint takes no parameters.")]));
    code();
  };
  const cur = () => Object.fromEntries(Object.entries(values).filter(([, v]) => v !== "" && v != null));
  const code = () => codeHost.replaceChildren(tabbedCode(snippets(cat.baseUrl, ep.path, cur())));
  const run = async () => {
    const q = cur(); out.replaceChildren(loading()); meta.replaceChildren();
    const t0 = performance.now(); let r;
    try {
      if (keySel.value === "__paste") {
        if (!pasted.value.trim()) throw new Error("Paste an API key first.");
        const res = await fetch(urlFor("", ep.path, q), { headers: { "X-API-Key": pasted.value.trim() } });
        let body = null, text = null; try { body = await res.json(); } catch (e) { text = "(non-JSON response)"; }
        r = { status: res.status, durationMs: Math.round(performance.now() - t0), body, text, url: urlFor("", ep.path, q) };
      } else r = await data("/api/console/playground", { method: "POST", body: { keyId: keySel.value, path: ep.path, query: q } });
    } catch (e) { out.replaceChildren(errorBox(e)); return; }
    last = r; const txt = r.body != null ? pretty(r.body) : (r.text || "");
    meta.replaceChildren(badge("HTTP " + r.status, statusClass(r.status)), badge(r.durationMs + " ms"), h("button", { class: "btn sm", onclick: () => copy(location.origin + r.url, "Request URL copied") }, icon("copy", 13), "Copy URL"), h("button", { class: "btn sm", onclick: () => copy(txt, "Response copied") }, icon("copy", 13), "Copy response"));
    out.replaceChildren(codeBlock(txt.length > 150000 ? txt.slice(0, 150000) + "\n… (truncated for display)" : txt, { lang: "json" }));
  };
  epSel.addEventListener("change", () => { ep = eps.find(e => e.path === epSel.value); buildForm(); }); keySel.addEventListener("change", sync);
  buildForm(); sync();
  return [pageHeader("API playground", "Send real requests with one of your keys and inspect the response."),
    !active.length && h("div", { class: "notice warn" }, "You have no active key. ", h("a", { href: "#/dashboard/keys" }, "Create one"), " or paste a key below."),
    h("div", { class: "pg-layout" }, h("div", { class: "card" }, h("div", { class: "field" }, h("label", { for: "ep" }, "Endpoint"), h("div", { class: "row" }, h("span", { class: "badge good" }, "GET"), h("div", { class: "grow" }, epSel)), h("div", { class: "hint" }, "Every endpoint is GET.")),
      h("div", { class: "field" }, h("label", { for: "key" }, "API key"), keySel, h("div", { class: "hint" }, "Saved keys are used server-side: their secret is never needed here.")), pasteField, fields,
      h("button", { class: "btn primary", type: "button", onclick: run }, icon("play", 15), "Send request")),
      h("div", {}, h("div", { class: "card" }, h("h3", {}, "Response"), meta, out.children.length ? out : h("div", {}, out, empty("No response yet", "Choose an endpoint and press Send request."))), h("div", { class: "card mt" }, h("h3", {}, "Code examples"), codeHost)))];
}

// ------------------------------------------------------------------ analytics & activity
async function analytics() {
  const days = 30, a = await data(`/api/console/analytics?days=${days}`);
  const cats = Object.entries(a.byCategory).sort((x, y) => y[1] - x[1]);
  return [pageHeader("Request analytics", `Last ${a.windowDays} days · logs are kept ${a.retentionDays} days.`, h("a", { class: "btn", href: "/api/console/usage/export.csv" }, icon("download", 15), "Export CSV")),
    a.sampled && h("div", { class: "notice" }, "Breakdowns use your most recent 20,000 requests; totals are exact."),
    h("div", { class: "grid g4" }, kpi("Requests", num(a.requests)), kpi("Success rate", a.requests ? pct(1 - (a.errorRate || 0)) : "—"), kpi("Avg response", ms(a.avgDurationMs)), kpi("p95 response", ms(a.p95DurationMs))),
    h("div", { class: "card mt" }, h("h3", {}, "Requests per day"), a.requests ? lineChart(a.daily.map(d => d.date), [{ name: "Requests", color: "#6d3df2", values: a.daily.map(d => d.requests) }, { name: "Failed", color: "#c2284a", values: a.daily.map(d => d.errors) }]) : empty("No requests in this period")),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "By category"), cats.length ? donut(cats.map(([l, v], i) => ({ label: l, value: v, color: PALETTE[i % PALETTE.length] }))) : empty("No data")),
      h("div", { class: "card" }, h("h3", {}, "Status codes"), Object.keys(a.byStatus).length ? barList(Object.entries(a.byStatus).sort().map(([s, n]) => ({ label: s, value: n, err: +s >= 400 }))) : empty("No data"))),
    h("div", { class: "card mt" }, h("h3", {}, "Endpoints"), table(["Endpoint", "Requests", "Failed", "Avg time"], a.byRoute.map(r => [h("span", { class: "mono" }, r.route.replace("/api/v1", "")), num(r.count), num(r.errors), ms(r.avgMs)]), { empty: "No requests yet." }))];
}
async function activity() {
  const st = { off: 0, status: "" }, host = h("div", {}), per = 25;
  const sel = h("select", { "aria-label": "Filter by status", onchange: () => { st.status = sel.value; st.off = 0; paint(); } }, h("option", { value: "" }, "All statuses"), ...[200, 400, 401, 404, 422, 429, 502].map(s => h("option", { value: s }, s)));
  async function paint() {
    host.replaceChildren(loading());
    try {
      const j = await api(`/api/console/logs?limit=${per}&offset=${st.off}` + (st.status ? `&status=${st.status}` : "")), rows = j.data, pg = j.meta.pagination;
      host.replaceChildren(table(["Time", "Method", "Endpoint", "Status", "Duration", "Key", "Via"], rows.map(r => [dt(r.ts), r.method, h("span", { class: "mono" }, r.route.replace("/api/v1", "")), badge(r.status, statusClass(r.status)), ms(r.durationMs), h("span", { class: "mono" }, r.keyPrefix), r.via || "api"]), { empty: "No matching requests." }),
        h("div", { class: "pg" }, h("span", {}, `${Math.min(st.off + 1, pg.total)}–${st.off + rows.length} of ${num(pg.total)}`), h("button", { class: "btn sm", disabled: st.off === 0, onclick: () => { st.off = Math.max(0, st.off - per); paint(); } }, "Previous"), h("button", { class: "btn sm", disabled: st.off + per >= pg.total, onclick: () => { st.off += per; paint(); } }, "Next")));
    } catch (e) { host.replaceChildren(errorBox(e)); }
  }
  paint(); return [pageHeader("Recent activity", "Every request made with your keys.", sel), host];
}

// ------------------------------------------------------------------ settings
async function settings() {
  const u = session.me.user, name = h("input", { id: "dn", value: u.displayName || "", maxlength: 60 });
  const cur = h("input", { id: "cp", type: "password", autocomplete: "current-password" }), np = h("input", { id: "np", type: "password", autocomplete: "new-password", minlength: 10 });
  return [pageHeader("Settings", "Profile and security."),
    h("div", { class: "card" }, h("h3", {}, "Profile"), h("dl", { class: "kv" }, h("dt", {}, "Email"), h("dd", {}, u.email || "—"), h("dt", {}, "Member since"), h("dd", {}, dateOnly(u.createdAt)), h("dt", {}, "GitHub"), h("dd", {}, u.identities.length ? u.identities.map(i => "@" + i.login).join(", ") : "Not linked")),
      h("div", { class: "field mt" }, h("label", { for: "dn" }, "Display name"), name), h("button", { class: "btn primary", onclick: async () => { try { await api("/api/console/profile", { method: "PATCH", body: { displayName: name.value } }); toast("Profile saved"); session.me.user.displayName = name.value; } catch (e) { toast(e.message, "err"); } } }, "Save profile")),
    h("div", { class: "card mt" }, h("h3", {}, session.me.hasPassword ? "Change password" : "Set a password"), session.me.hasPassword && h("div", { class: "field" }, h("label", { for: "cp" }, "Current password"), cur), h("div", { class: "field" }, h("label", { for: "np" }, "New password"), np, h("div", { class: "hint" }, "At least 10 characters. Other devices are signed out.")),
      h("button", { class: "btn primary", onclick: async () => { try { await api("/api/console/change-password", { method: "POST", body: { current: cur.value || null, password: np.value } }); toast("Password updated"); cur.value = np.value = ""; } catch (e) { toast(e.message + (e.details ? " " + e.details.join(" ") : ""), "err"); } } }, "Update password")),
    h("div", { class: "card mt" }, h("h3", {}, "Sessions & data"), h("div", { class: "row" }, h("button", { class: "btn", onclick: async () => { await api("/auth/logout-all", { method: "POST" }); location.hash = "#/signin"; location.reload(); } }, "Sign out everywhere"),
      h("a", { class: "btn", href: "/api/console/account/export", download: "nex-account.json" }, icon("download", 15), "Export my data"),
      h("button", { class: "btn danger", onclick: async () => { if (prompt('Type DELETE to permanently delete your account, keys and logs.') !== "DELETE") return; try { await api("/api/console/account", { method: "DELETE", body: { confirm: "DELETE" } }); location.hash = "#/"; location.reload(); } catch (e) { toast(e.message, "err"); } } }, icon("trash", 15), "Delete account")))];
}
