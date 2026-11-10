import { h, icon, api, data, session, toast, copy, num, pct, ms, ago, dt, dateOnly, bytes, badge, statusClass, loading, errorBox, empty, modal } from "./util.js";
import { lineChart, barList, donut, PALETTE } from "./charts.js";
import { nav, footer, appShell, pageHeader, kpi, table } from "./shell.js";

const ITEMS = [["Console"], ["#/admin", "Overview", "home"], ["#/admin/users", "Users", "users"], ["#/admin/api", "API management", "activity"], ["#/admin/logs", "Request logs", "list"], ["#/admin/system", "System", "server"]];

export async function admin(root, sub, arg) {
  const here = sub ? "#/admin/" + sub : "#/admin", body = h("div", {}, loading());
  if (!session.me?.isAdmin) { root.replaceChildren(nav("admin"), h("div", { class: "wrap authwrap" }, h("div", { class: "card" }, h("h3", {}, "Administrator access required"), h("p", { class: "muted" }, "Your account does not have admin rights."), h("a", { class: "btn", href: "#/dashboard" }, "Back to dashboard"))), footer()); return; }
  root.replaceChildren(nav("admin"), appShell("admin", ITEMS, sub === "user" ? "#/admin/users" : here, body), footer());
  try { body.replaceChildren(...[await ({ "": overview, users, user: () => userDetail(arg), api: apiMgmt, logs, system }[sub] || overview)()].flat().filter(Boolean)); } catch (e) { body.replaceChildren(errorBox(e)); }
}
const userLabel = u => u.email || u.displayName || u.uid;

async function overview() {
  const o = await data("/api/admin/overview?days=30"), r = o.requests;
  const cats = Object.entries(o.byCategory).sort((a, b) => b[1] - a[1]);
  return [pageHeader("Overview", `Real figures from stored records · last ${o.windowDays} days · logs kept ${o.retentionDays} days`, badge("Upstream: " + o.upstream, o.upstream === "operational" ? "good" : o.upstream === "degraded" ? "bad" : "")),
    o.sampled && h("div", { class: "notice" }, `Charts and rankings use the latest ${num(o.sampleSize)} requests; counts are exact.`),
    h("div", { class: "grid g4" }, kpi("Registered users", num(o.users.total), `${num(o.users.suspended)} suspended`), kpi("Active users", num(o.users.active), `signed in or called the API, ${o.windowDays} d`), kpi("API keys", num(o.keys.total), `${num(o.keys.active)} active`), kpi("Total requests", num(r.total), "all retained logs")),
    h("div", { class: "grid g4 mt" }, kpi("Requests today", num(r.today), "since 00:00 UTC"), kpi("This week", num(r.week), "7 days"), kpi("This month", num(r.month), "30 days"), kpi("Error rate", pct(r.errorRate), `${num(r.failed)} failed · ${num(r.serverErrors)} server errors`)),
    h("div", { class: "grid g4 mt" }, kpi("Successful", num(r.successful)), kpi("Failed", num(r.failed)), kpi("Avg response", ms(o.latency.avgMs)), kpi("p95 response", ms(o.latency.p95Ms))),
    h("div", { class: "card mt" }, h("h3", {}, "Requests per day"), r.window ? lineChart(o.daily.map(d => d.date), [{ name: "Requests", color: "#6d3df2", values: o.daily.map(d => d.requests) }, { name: "Failed", color: "#c2284a", values: o.daily.map(d => d.errors) }]) : empty("No requests yet", "Charts fill in as people use the API.")),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "Most-used endpoints"), o.topEndpoints.length ? barList(o.topEndpoints.map(e => ({ label: e.route.replace("/api/v1", ""), value: e.count }))) : empty("No data yet")),
      h("div", { class: "card" }, h("h3", {}, "Most active users"), o.topUsers.length ? barList(o.topUsers.map(u => ({ label: u.label, value: u.requests }))) : empty("No data yet"))),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "Traffic by category"), cats.length ? donut(cats.map(([l, v], i) => ({ label: l, value: v, color: PALETTE[i % PALETTE.length] }))) : empty("No data yet")),
      h("div", { class: "card" }, h("h3", {}, "Status codes"), Object.keys(o.byStatus).length ? barList(Object.entries(o.byStatus).sort().map(([s, n]) => ({ label: s, value: n, err: +s >= 400 }))) : empty("No data yet"))),
    h("div", { class: "card mt" }, h("h3", {}, "Recent activity"), table(["Time", "User", "Endpoint", "Status", "Duration"], o.recent.slice(0, 10).map(x => [ago(x.ts), h("span", { class: "truncate" }, x.email || x.uid), h("span", { class: "mono" }, x.route.replace("/api/v1", "")), badge(x.status, statusClass(x.status)), ms(x.durationMs)]), { empty: "No activity yet." }))];
}

async function users() {
  const st = { q: "", status: "", off: 0 }, per = 20, host = h("div", {});
  const q = h("input", { type: "search", placeholder: "Search by email prefix or user id", "aria-label": "Search users", onkeydown: e => { if (e.key === "Enter") { st.q = q.value; st.off = 0; paint(); } } });
  const sel = h("select", { "aria-label": "Status", onchange: () => { st.status = sel.value; st.off = 0; paint(); } }, h("option", { value: "" }, "All statuses"), h("option", { value: "active" }, "Active"), h("option", { value: "suspended" }, "Suspended"));
  async function paint() {
    host.replaceChildren(loading());
    try {
      const j = await api(`/api/admin/users?limit=${per}&offset=${st.off}` + (st.q ? `&q=${encodeURIComponent(st.q)}` : "") + (st.status ? `&status=${st.status}` : "")), pg = j.meta.pagination;
      host.replaceChildren(table(["User", "Status", "Keys", "Registered", "Last active"], j.data.map(u => [h("a", { href: "#/admin/user/" + u.uid }, userLabel(u)), h("span", {}, badge(u.status, u.status === "active" ? "good" : "bad"), " ", u.isAdmin && badge("admin")), `${u.activeKeys}/${u.keys}`, dateOnly(u.createdAt), ago(u.lastActiveAt)]), { empty: "No users match." }),
        h("div", { class: "pg" }, h("span", {}, `${num(pg.total)} users`), h("button", { class: "btn sm", disabled: st.off === 0, onclick: () => { st.off = Math.max(0, st.off - per); paint(); } }, "Previous"), h("button", { class: "btn sm", disabled: st.off + per >= pg.total, onclick: () => { st.off += per; paint(); } }, "Next")));
    } catch (e) { host.replaceChildren(errorBox(e)); }
  }
  paint(); return [pageHeader("Users", "Search, review and manage accounts.", sel), h("div", { class: "field" }, q), host];
}

async function userDetail(uid) {
  const d = await data(`/api/admin/users/${encodeURIComponent(uid)}`), u = d.user, act = u.status === "active";
  const reload = () => admin(document.getElementById("app"), "user", uid);
  const act_ = (label, fn, danger) => h("button", { class: "btn sm" + (danger ? " danger" : ""), onclick: async () => { try { await fn(); await reload(); } catch (e) { toast(e.message, "err"); } } }, label);
  return [pageHeader(userLabel(u), `User ${u.uid}`, h("a", { class: "btn sm", href: "#/admin/users" }, "← All users"),
      act ? act_("Suspend", async () => { if (confirm("Suspend this account? Its keys stop working immediately.")) await api(`/api/admin/users/${uid}/suspend`, { method: "POST" }); else throw new Error("Cancelled"); }, true) : act_("Reactivate", () => api(`/api/admin/users/${uid}/reactivate`, { method: "POST" }))),
    h("div", { class: "grid g4" }, kpi("Requests (30 d)", num(d.stats.requests)), kpi("Failed", num(d.stats.failed)), kpi("Avg response", ms(d.stats.avgDurationMs)), kpi("Status", u.status)),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "Profile"), h("dl", { class: "kv" }, h("dt", {}, "Email"), h("dd", {}, u.email || "—", " ", u.emailVerified ? badge("verified", "good") : badge("unverified")), h("dt", {}, "Registered"), h("dd", {}, dt(u.createdAt)), h("dt", {}, "Last sign-in"), h("dd", {}, dt(u.lastLoginAt)),
        h("dt", {}, "Last API use"), h("dd", {}, dt(u.lastApiUseAt)), h("dt", {}, "Sign-in methods"), h("dd", {}, [u.hasPassword && "password", ...u.identities.map(i => "GitHub @" + i.login)].filter(Boolean).join(", ") || "—"), h("dt", {}, "Role"), h("dd", {}, u.isAdmin ? "Administrator" : "User")),
      h("div", { class: "row mt" }, !u.isAdmin && act_("Make admin", () => api(`/api/admin/users/${uid}/role`, { method: "POST", body: { role: "admin" } })), u.role === "admin" && act_("Remove admin", () => api(`/api/admin/users/${uid}/role`, { method: "POST", body: { role: "user" } })),
        u.hasPassword && h("button", { class: "btn sm", onclick: async () => { if (!confirm("Issue a temporary password and sign this user out everywhere?")) return; try { const r = await data(`/api/admin/users/${uid}/reset-password`, { method: "POST" }); modal("Temporary password", h("div", {}, h("p", {}, "Shown once. Give it to the user securely; they should change it under Settings."), h("div", { class: "secret" }, h("span", { class: "grow" }, r.temporaryPassword), h("button", { class: "btn sm", onclick: () => copy(r.temporaryPassword) }, "Copy")))); } catch (e) { toast(e.message, "err"); } } }, "Reset password"),
        act_("Delete user", async () => { const c = prompt("Type the user's email to confirm deletion (keys, logs and account are erased)."); if (c == null) throw new Error("Cancelled"); await api(`/api/admin/users/${uid}`, { method: "DELETE", body: { confirmEmail: c } }); location.hash = "#/admin/users"; }, true))),
      h("div", { class: "card" }, h("h3", {}, "Recent sign-in events"), table(["Time", "Event", "Device"], d.securityEvents.map(e => [ago(e.ts), e.type, [e.deviceCategory, e.browser].filter(Boolean).join(" · ")]), { empty: "No events." }))),
    h("div", { class: "card mt" }, h("h3", {}, "API keys"), table(["Name", "Prefix", "Status", "Created", "Last used", "Requests", ""], d.keys.map(k => [k.label, h("span", { class: "mono" }, k.prefix + "…"), badge(k.status, k.status === "active" ? "good" : "bad"), dateOnly(k.createdAt), ago(k.lastUsedAt), num(k.usage.total),
      k.status === "active" ? act_("Revoke", () => api(`/api/admin/users/${uid}/keys/${k.id}/revoke`, { method: "POST" }), true) : ""]), { empty: "No keys." })),
    h("div", { class: "card mt" }, h("h3", {}, "Request history"), table(["Time", "Endpoint", "Status", "Duration", "Key"], d.recent.map(r => [dt(r.ts), h("span", { class: "mono" }, r.route.replace("/api/v1", "")), badge(r.status, statusClass(r.status)), ms(r.durationMs), h("span", { class: "mono" }, r.keyPrefix)]), { empty: "No requests in this period." }))];
}

async function apiMgmt() {
  const [e, er, s] = await Promise.all([data("/api/admin/endpoints?days=7"), data("/api/admin/errors?days=7"), data("/api/admin/streams?days=7")]);
  const sb = (name, x) => h("div", { class: "card" }, h("h3", {}, name), h("dl", { class: "kv" }, h("dt", {}, "Requests"), h("dd", {}, num(x.requests)), h("dt", {}, "Success rate"), h("dd", {}, pct(x.successRate)), h("dt", {}, "Failed"), h("dd", {}, num(x.failed)), h("dt", {}, "Avg time"), h("dd", {}, ms(x.avgMs)), h("dt", {}, "Relayed data"), h("dd", {}, bytes(x.relayedBytes))));
  return [pageHeader("API management", "Endpoint performance, failures and media traffic · last 7 days"),
    e.failing.length ? h("div", { class: "notice bad" }, h("b", {}, "Failing endpoints: "), e.failing.map(f => `${f.route.replace("/api/v1", "")} (${pct(f.errorRate)})`).join(", ")) : h("div", { class: "notice good" }, "No endpoint has an error rate of 20% or more."),
    h("div", { class: "cols2" }, sb("Streaming requests", s.stream), sb("Download requests", s.download)),
    h("div", { class: "card mt" }, h("h3", {}, "Endpoint performance"), table(["Endpoint", "Category", "Requests", "Errors", "Error rate", "Avg", "p95"], e.endpoints.map(x => [h("span", { class: "mono" }, x.route.replace("/api/v1", "")), x.category, num(x.count), num(x.errors), badge(pct(x.errorRate), x.errorRate >= .2 ? "bad" : x.errorRate > 0 ? "warn" : "good"), ms(x.avgMs), ms(x.p95Ms)]), { empty: "No requests in this window." })),
    h("div", { class: "card mt" }, h("h3", {}, "Error groups"), table(["Endpoint", "Status", "Count", "Last seen", "Request id"], er.groups.map(g => [h("span", { class: "mono" }, g.route.replace("/api/v1", "")), badge(g.status, statusClass(g.status)), num(g.count), ago(g.lastAt), h("span", { class: "mono" }, g.requestId)]), { empty: "No failed requests in this window." }))];
}

async function logs() {
  const st = { off: 0, failed: false, category: "", uid: "" }, per = 30, host = h("div", {});
  const cat = h("select", { "aria-label": "Category", onchange: () => { st.category = cat.value; st.off = 0; paint(); } }, h("option", { value: "" }, "All categories"), ...["discovery", "search", "details", "recommendations", "qualities", "stream", "download", "subtitles", "system"].map(c => h("option", { value: c }, c)));
  const fl = h("select", { "aria-label": "Outcome", onchange: () => { st.failed = fl.value === "failed"; st.off = 0; paint(); } }, h("option", { value: "" }, "All outcomes"), h("option", { value: "failed" }, "Failed only"));
  async function paint() {
    host.replaceChildren(loading());
    try {
      const j = await api(`/api/admin/logs?limit=${per}&offset=${st.off}&days=7` + (st.failed ? "&failed=true" : "") + (st.category ? `&category=${st.category}` : "")), pg = j.meta.pagination;
      host.replaceChildren(table(["Time", "User", "Endpoint", "Status", "Duration", "IP (masked)", "Via"], j.data.map(r => [dt(r.ts), h("a", { class: "truncate", href: "#/admin/user/" + r.uid }, r.email || r.uid), h("span", { class: "mono" }, r.route.replace("/api/v1", "")), badge(r.status, statusClass(r.status)), ms(r.durationMs), h("span", { class: "mono" }, r.maskedIp), r.via]), { empty: "No matching requests." }),
        h("div", { class: "pg" }, h("span", {}, `${num(pg.total)} requests`), h("button", { class: "btn sm", disabled: st.off === 0, onclick: () => { st.off = Math.max(0, st.off - per); paint(); } }, "Previous"), h("button", { class: "btn sm", disabled: st.off + per >= pg.total, onclick: () => { st.off += per; paint(); } }, "Next")));
    } catch (e) { host.replaceChildren(errorBox(e)); }
  }
  paint(); return [pageHeader("Request logs", "Last 7 days · IP addresses are masked.", cat, fl), host];
}

async function system() {
  const [s, u] = await Promise.all([data("/api/admin/system"), data("/api/admin/upstream")]);
  const up = s.upstream, h2 = (t, ok) => badge(t, ok ? "good" : "bad");
  return [pageHeader("System", "Health of the API, database and upstream provider.", h("button", { class: "btn", onclick: () => admin(document.getElementById("app"), "system") }, icon("refresh", 15), "Refresh")),
    h("div", { class: "grid g4" }, kpi("API", h2(s.api.status, true), `v${s.api.version} · up ${Math.floor(s.api.uptimeSeconds / 3600)} h`), kpi("Database", h2(s.database.status, s.database.status === "connected"), `${s.database.backend}${s.database.latencyMs != null ? " · " + s.database.latencyMs + " ms" : ""}`),
      kpi("Upstream", h2(up.status, up.status === "operational"), `avg ${ms(up.avgLatencyMs)} · ${num(up.okCalls)} ok / ${num(up.failedCalls)} failed`), kpi("Cache", s.cache ? num(s.cache.items) + " items" : "—", s.cache ? `${num(s.cache.hits)} hits · ${num(s.cache.misses)} misses` : "")),
    h("div", { class: "card mt" }, h("h3", {}, "Provider mirror hosts"), table(["Host", "Reachable", "HTTP", "Latency", ""], u.mirrors.map(m => [h("span", { class: "mono" }, m.host), h2(m.reachable ? "reachable" : "unreachable", m.reachable), m.statusCode ?? "—", ms(m.latencyMs), m.selected ? badge("in use") : ""]), { empty: "No probe data." }), up.lastErrorCode && h("p", { class: "muted mt" }, `Last upstream error: ${up.lastErrorCode} (${ago(up.lastErrorAt)})`)),
    h("div", { class: "cols2 mt" }, h("div", { class: "card" }, h("h3", {}, "Recent system events"), table(["Time", "Level", "Event"], s.events.map(e => [ago(e.ts), badge(e.level, e.level === "error" ? "bad" : e.level === "warn" ? "warn" : ""), e.message]), { empty: "No events recorded." })),
      h("div", { class: "card" }, h("h3", {}, "Admin audit trail"), table(["Time", "Action", "Target"], s.audit.map(a => [ago(a.ts), a.action, h("span", { class: "mono" }, a.target || "")]), { empty: "No admin actions yet." }))),
    h("div", { class: "card mt" }, h("h3", {}, "Configuration"), h("dl", { class: "kv" }, h("dt", {}, "Environment"), h("dd", {}, s.api.environment), h("dt", {}, "GitHub sign-in"), h("dd", {}, s.app.githubSignIn ? "configured" : "not configured"), h("dt", {}, "Log retention"), h("dd", {}, s.app.logRetentionDays + " days"),
      h("dt", {}, "Abuse guard"), h("dd", {}, s.app.abuseBurstPerKeyPerMinute ? `${num(s.app.abuseBurstPerKeyPerMinute)} requests/min per key (flood protection, not a quota)` : "off")))];
}
