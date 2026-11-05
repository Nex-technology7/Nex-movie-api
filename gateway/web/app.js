// Nex Movie API developer console. No inline scripts/styles (strict CSP). All data comes from real backend routes.
const $ = (s, r = document) => r.querySelector(s);
const S = { status: null, user: null, me: null, csrf: null, apiKey: "" };

function h(tag, a = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(a || {})) {
    if (k === "class") e.className = v;
    else if (k.startsWith("on")) e.addEventListener(k.slice(2), v);
    else if (v === true) e.setAttribute(k, "");
    else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const c of kids.flat(9)) if (c != null && c !== false) e.append(c.nodeType ? c : document.createTextNode(String(c)));
  return e;
}
const toast = (m) => { const t = $("#toast"); t.textContent = m; t.classList.add("show"); setTimeout(() => t.classList.remove("show"), 2600); };
const when = (t) => (t ? new Date(t * 1000).toLocaleString() : "—");
const num = (n) => (n == null ? "—" : Number(n).toLocaleString());
const copy = async (text) => { try { await navigator.clipboard.writeText(text); toast("Copied"); } catch { toast("Copy failed — select and copy manually"); } };

async function api(path, opts = {}) {
  const headers = { ...(opts.headers || {}) };
  const method = (opts.method || "GET").toUpperCase();
  if (method !== "GET" && S.csrf) headers["X-CSRF-Token"] = S.csrf;   // cookie session + CSRF header
  if (opts.body) headers["Content-Type"] = "application/json";
  const res = await fetch(path, { ...opts, method, headers, credentials: "same-origin", body: opts.body ? JSON.stringify(opts.body) : undefined });
  if (opts.raw) return res;
  let j; try { j = await res.json(); } catch { throw new Error("Unexpected server response (" + res.status + ")"); }
  if (!j.success) { const e = new Error(j.error?.message || "Request failed"); e.code = j.error?.code; e.status = res.status; e.details = Array.isArray(j.error?.details) ? j.error.details.filter((x) => typeof x === "string") : null; throw e; }
  return j;
}
const state = (kind, msg) => h("div", { class: kind }, msg);
async function load(el, fn) {
  el.replaceChildren(state("load", "Loading…"));
  try { const n = await fn(); el.replaceChildren(...[].concat(n)); } catch (e) { el.replaceChildren(state("err", e.message)); }
}

// ---------- auth (GitHub OAuth, server-side session cookie) ----------
async function init() {
  try { S.status = (await (await fetch("/api/status")).json()).data; } catch { S.status = { features: {}, setup: "The API is unreachable." }; }
  if (S.status.features.database) {
    try { S.me = (await api("/api/console/me")).data; S.user = S.me.user; S.csrf = S.me.csrf; } catch { S.user = null; S.me = null; S.csrf = null; }
  }
  route();
}
const signIn = () => { location.href = "/auth/github/login"; };
const signOut = async () => { try { await api("/auth/logout", { method: "POST" }); } catch {} S.user = S.me = S.csrf = null; location.hash = "#/"; location.reload(); };
const SIGNIN_ERRORS = { github_not_configured: "GitHub sign-in is not configured on this deployment.", database_not_configured: "No database is configured, so accounts are unavailable.", too_many_attempts: "Too many attempts. Wait a minute and retry.",
  access_denied: "Sign-in was cancelled.", state_mismatch: "Sign-in could not be verified. Please try again.", state_invalid: "That sign-in link expired. Please try again.", github_error: "GitHub could not verify your account. Try again.",
  account_suspended: "This account is suspended.", identity_in_use: "That GitHub account already belongs to another user.", too_many_identities: "You have linked the maximum number of GitHub accounts.", not_signed_in: "Sign in first." };

// ---------- layout ----------
const themeBtn = () => { const b = h("button", { class: "iconbtn", "aria-label": "Switch theme", title: "Switch light / dark theme", onclick: () => { const t = window.NexTheme.toggle(); b.textContent = t === "dark" ? "☀" : "☾"; toast("Theme: " + t); } }, window.NexTheme?.get() === "dark" ? "☀" : "☾"); return b; };
const NAV = [["overview", "Overview"], ["keys", "API Keys"], ["logs", "Logs"], ["usage", "Usage"], ["explorer", "API Explorer"], ["plans", "Plans & Billing"], ["docs", "Documentation"], ["settings", "Settings"]];
const ADMIN = [["admin/users", "Users"], ["admin/transactions", "Payments"], ["admin/integrations", "Integrations"], ["admin/plans", "Plan settings"], ["admin/analytics", "Analytics"], ["admin/audit", "Audit log"]];
function shell(page, content) {
  const cur = location.hash.slice(2) || "";
  const link = ([p, l]) => h("a", { href: "#/" + p, "aria-current": cur === p || cur.startsWith(p + "/") ? "page" : null }, l);
  const side = h("aside", { class: "side", id: "side" }, h("a", { class: "brand", href: "#/" }, h("span", { class: "logo" }, "▶"), "Nex Movie API"),
    h("nav", { "aria-label": "Console" }, NAV.map(link), S.me?.isAdmin ? [h("h4", {}, "Admin"), ADMIN.map(link)] : null),
    h("h4", {}, "Account"), h("div", { class: "who" }, S.me?.user?.email || S.me?.user?.displayName || ""), h("div", { class: "row", style: null }, themeBtn(), h("a", { href: "#/", onclick: (e) => { e.preventDefault(); signOut(); } }, "Sign out")));
  return h("div", { class: "shell" }, side, h("main", { class: "main", id: "main" },
    h("button", { class: "btn ghost sm menu", "aria-label": "Toggle navigation", onclick: () => $("#side").classList.toggle("open") }, "☰ Menu"), content));
}
function publicShell(content) {
  return h("div", {}, h("header", { class: "top" }, h("a", { class: "brand", href: "#/" }, h("span", { class: "logo" }, "▶"), "Nex Movie API"),
    h("nav", {}, h("a", { href: "#/docs" }, "Documentation"), h("a", { href: "#/pricing" }, "Plans"), themeBtn(),
      S.user ? h("a", { class: "btn sm", href: "#/overview" }, "Console") : h("a", { class: "btn sm", href: "#/signin" }, "Sign in"))), h("main", { id: "main" }, content));
}
const pageHead = (t, sub, ...actions) => h("div", { class: "head" }, h("div", {}, h("h1", { class: "ph" }, t), sub && h("div", { class: "muted" }, sub)), h("div", { class: "row" }, actions));
const meter = (used, limit) => h("div", { class: "meter" }, (() => { const b = h("b"); b.style.width = Math.min(100, limit ? (used / limit) * 100 : 0) + "%"; return b; })());
const table = (cols, rows) => h("div", { class: "tw" }, h("table", {}, h("thead", {}, h("tr", {}, cols.map((c) => h("th", {}, c)))), h("tbody", {}, rows.map((r) => h("tr", {}, r.map((c) => h("td", {}, c)))))));
function modal(title, body, actions) {
  const m = h("div", { class: "modal", role: "dialog", "aria-modal": "true", "aria-label": title }, h("div", {}, h("h2", {}, title), body, h("div", { class: "row", style: null }, actions(() => m.remove()))));
  m.addEventListener("keydown", (e) => e.key === "Escape" && m.remove()); document.body.append(m); (m.querySelector("input,button") || m).focus(); return m;
}

// ---------- public pages ----------
function snippets(base, key = "YOUR_API_KEY", path = "/api/v1/search?q=avatar&type=movies") {
  return { curl: `curl -H "X-API-Key: ${key}" "${base}${path}"`,
    python: `import requests\nr = requests.get("${base}${path}",\n    headers={"X-API-Key": "${key}"}, timeout=30)\nprint(r.status_code, r.json())`,
    js: `const r = await fetch("${base}${path}", {\n  headers: { "X-API-Key": "${key}" },\n});\nconsole.log(r.status, await r.json());` };
}
function codeTabs(sn) {
  const out = h("pre", {}, sn.curl); const wrap = h("div", {});
  const tabs = h("div", { class: "tabs", role: "tablist" }, [["curl", "cURL"], ["python", "Python"], ["js", "JavaScript"]].map(([k, l], i) =>
    h("button", { role: "tab", "aria-selected": i === 0, onclick: (e) => { tabs.querySelectorAll("button").forEach((b) => b.setAttribute("aria-selected", "false")); e.target.setAttribute("aria-selected", "true"); out.textContent = sn[k]; } }, l)));
  wrap.append(tabs, out); return wrap;
}
async function landing() {
  const el = h("div", { class: "wrap" });
  load(el, async () => {
    const [st, pl] = await Promise.all([api("/api/status"), api("/api/plans")]);
    return [h("div", { class: "grid g3" }, ...[["API", st.data.api], ["Upstream", st.data.upstream], ["Accounts", st.data.features.signIn ? "available" : "not configured"]].map(([k, v]) => h("div", { class: "card" }, h("div", { class: "muted" }, k), h("div", { class: "big" }, v)))),
      h("h2", { style: null }, "Plans"), planGrid(pl.data)];
  });
  return publicShell([h("section", { class: "hero" }, h("h1", {}, "Movies & series. Streaming, downloads, one API."), h("p", {}, "Search, details, streaming and downloads for movies and TV series with selectable quality (360p–4K where the provider offers it) — built on the open-source moviebox-api library. One API key, every request tracked."),
    h("div", { class: "row" }, h("a", { class: "btn", href: "#/signin" }, "Get an API key"), h("a", { class: "btn ghost", href: "#/docs" }, "Read the docs")), codeTabs(snippets(location.origin))), el]);
}
function planGrid(plans, current) {
  return h("div", { class: "grid g4" }, plans.map((p) => h("div", { class: "card" + (p.id === current ? " hl" : "") }, h("h3", {}, p.name, p.id === current ? h("span", { class: "pill on" }, "current") : null),
    h("div", { class: "big" }, p.priceMonthly ? `${p.currency} ${p.priceMonthly}` : "Free", h("span", { class: "muted", }, p.priceMonthly ? " /mo" : "")),
    h("p", { class: "muted" }, p.description), h("ul", {}, h("li", {}, num(p.monthlyQuota) + " requests / month"), h("li", {}, p.requestsPerMinute + " requests / minute"), h("li", {}, p.concurrency + " concurrent"), h("li", {}, "Up to " + (p.maxResolution || 480) + "p quality"), h("li", {}, [p.entitlements?.stream && "Streaming", p.entitlements?.download && "Downloads"].filter(Boolean).join(" + ") || "No streaming/downloads"), p.features.map((f) => h("li", {}, f))))));
}
const afterLogin = async () => { await init(); location.hash = "#/overview"; };
const field = (id, label, type, extra = {}) => [h("label", { for: id }, label), h("input", { id, type, autocomplete: extra.ac || "off", required: true, maxlength: 200, ...extra.attrs })];
function authForm(title, fields, submit, onsubmit, foot) {
  const msg = h("div", { class: "field-err", role: "alert" });
  const btn = h("button", { class: "btn", type: "submit" }, submit);
  const f = h("form", { novalidate: false, onsubmit: async (e) => { e.preventDefault(); msg.textContent = ""; btn.disabled = true; btn.textContent = "Please wait…"; try { await onsubmit(Object.fromEntries(fields.map(([id]) => [id, f.querySelector("#" + id).value])), msg); } catch (er) { msg.className = "field-err"; msg.textContent = er.message + (er.details ? " " + er.details.join(" ") : ""); } finally { btn.disabled = false; btn.textContent = submit; } } },
    fields.map(([id, label, type, extra]) => field(id, label, type, extra)), msg, btn, foot);
  return f;
}
const apiErr = (path, body) => api(path, { method: "POST", body });
function signinPage(mode = "login") {
  const err = new URLSearchParams((location.hash.split("?")[1] || "")).get("error");
  const f = S.status?.features || {}, reg = mode === "register";
  const gh = f.signIn ? h("button", { class: "btn", onclick: signIn }, "Continue with GitHub") : h("div", { class: "err" }, "GitHub sign-in is not available yet. ", S.status?.setup || "");
  let emailPart = null;
  if (f.emailAuth && f.database) {
    emailPart = [h("div", { class: "divider" }, "or use email"),
      reg ? authForm("Create account", [["email", "Email", "email", { ac: "email" }], ["password", "Password (10+ characters)", "password", { ac: "new-password", attrs: { minlength: 10 } }]], "Create account",
        async (v, msg) => { await apiErr("/auth/register", { email: v.email, password: v.password }); msg.className = "ok-note"; msg.textContent = "Check your inbox for a verification link (valid 24 hours)."; },
        h("p", { class: "field-hint" }, "Already registered? ", h("a", { href: "#/signin" }, "Sign in")))
      : authForm("Sign in", [["email", "Email", "email", { ac: "email" }], ["password", "Password", "password", { ac: "current-password" }]], "Sign in with email",
        async (v) => { await apiErr("/auth/login", v); await afterLogin(); },
        h("p", { class: "field-hint" }, h("a", { href: "#/forgot" }, "Forgot password?"), " · ", h("a", { href: "#/register" }, "Create an account")))];
  } else if (f.database) emailPart = h("p", { class: "field-hint" }, "Email sign-up is unavailable on this deployment (outgoing email is not enabled).");
  return publicShell(h("div", { class: "authcard" }, h("h1", { style: null }, reg ? "Create account" : "Sign in"),
    h("p", { class: "muted" }, "GitHub sign-in requests only your public profile and verified emails (read:user, user:email); never your repositories."),
    err && h("div", { class: "err" }, SIGNIN_ERRORS[err] || "Sign-in failed. Please try again."), gh, emailPart));
}
function forgotPage() {
  return publicShell(h("div", { class: "authcard" }, h("h1", {}, "Reset password"), h("p", { class: "muted" }, "Enter your account email. If it matches an account we will send a reset link (valid 1 hour)."),
    authForm("Reset", [["email", "Email", "email", { ac: "email" }]], "Send reset link", async (v, msg) => { await apiErr("/auth/forgot-password", v); msg.className = "ok-note"; msg.textContent = "If that address has an account, a reset link is on its way."; }, h("p", { class: "field-hint" }, h("a", { href: "#/signin" }, "Back to sign in")))));
}
function tokenPage(kind, token) {
  const box = h("div", { class: "authcard" });
  if (kind === "verify") {
    box.append(h("h1", {}, "Verifying…"), state("load", "Checking your link…"));
    apiErr("/auth/verify-email", { token }).then(() => box.replaceChildren(h("h1", {}, "Email verified"), h("p", { class: "ok-note" }, "Your email address is confirmed."), h("a", { class: "btn", href: "#/signin" }, "Sign in")))
      .catch((e) => box.replaceChildren(h("h1", {}, "Link problem"), h("div", { class: "err" }, e.message), h("a", { class: "btn ghost", href: "#/signin" }, "Back to sign in")));
  } else {
    box.append(h("h1", {}, "Choose a new password"), authForm("Reset", [["password", "New password (10+ characters)", "password", { ac: "new-password", attrs: { minlength: 10 } }]], "Set password",
      async (v, msg) => { await apiErr("/auth/reset-password", { token, password: v.password }); box.replaceChildren(h("h1", {}, "Password updated"), h("p", { class: "muted" }, "All other sessions were signed out."), h("a", { class: "btn", href: "#/signin" }, "Sign in")); }));
  }
  return publicShell(box);
}
function streamGuide() {
  const B = location.origin, K = "YOUR_API_KEY";
  const ex = (curl, py, js) => codeTabs({ curl, python: py, js });
  const pre = (t) => h("pre", {}, t);
  return h("div", {}, h("h2", {}, "Streaming, downloads & quality"),
    h("p", { class: "muted" }, "Every URL returned comes from the upstream provider for that exact title; nothing is fabricated. Qualities appear only if the provider offers them (360p, 480p, 720p HD, 1080p Full HD, 1440p 2K, 2160p 4K), and your plan caps the highest quality you may request."),
    h("div", { class: "card" }, h("h3", {}, "1 · Find the title and read its ids"), ex(
      `curl -H "X-API-Key: ${K}" "${B}/api/v1/movie/search?q=avatar"`,
      `import requests\nH={"X-API-Key":"${K}"}\nhit=requests.get("${B}/api/v1/movie/search",params={"q":"avatar"},headers=H).json()["data"][0]\nsid,title=hit["subjectId"],hit["title"]`,
      `const H={"X-API-Key":"${K}"};\nconst hit=(await (await fetch("${B}/api/v1/movie/search?q=avatar",{headers:H})).json()).data[0];\nconst {subjectId,title}=hit;`)),
    h("div", { class: "card" }, h("h3", {}, "2 · (Series) list seasons and episodes"), ex(
      `curl -H "X-API-Key: ${K}" "${B}/api/v1/series/episodes?detail_path=DETAIL_PATH&subject_id=SUBJECT_ID"`,
      `eps=requests.get("${B}/api/v1/series/episodes",params={"detail_path":dp,"subject_id":sid},headers=H).json()["data"]\nprint(eps["seasons"][0]["episodes"][:3])`,
      `const eps=(await (await fetch(\`${B}/api/v1/series/episodes?detail_path=\${dp}&subject_id=\${subjectId}\`,{headers:H})).json()).data;`)),
    h("div", { class: "card" }, h("h3", {}, "3 · Ask which qualities exist"), ex(
      `curl -H "X-API-Key: ${K}" "${B}/api/v1/movie/qualities?subject_id=SUBJECT_ID&title=Avatar"\n# series: add &season=1&episode=2 to /api/v1/series/qualities`,
      `q=requests.get("${B}/api/v1/series/qualities",params={"subject_id":sid,"title":title,"season":1,"episode":2},headers=H).json()["data"]\nprint([x["quality"] for x in q["qualities"] if x["allowedByPlan"]])`,
      `const q=(await (await fetch(\`${B}/api/v1/series/qualities?subject_id=\${subjectId}&title=\${encodeURIComponent(title)}&season=1&episode=2\`,{headers:H})).json()).data;`),
      pre('{ "success": true, "data": { "title": "Avatar", "planMaxQuality": "720p", "qualities": [\n  { "quality": "1080p", "resolution": 1080, "name": "Full HD", "allowedByPlan": false, "downloadable": true, "download": { "format": "mkv", "sizeBytes": 3000000000, "size": "2.79 GB" } },\n  { "quality": "720p", "resolution": 720, "name": "HD", "allowedByPlan": true, "stream": { "format": "m3u8", "codec": "h264", "bitrateKbpsEstimate": 1333 }, "download": { "format": "mp4", "size": "1.12 GB" } } ],\n  "subtitles": [ { "language": "en", "name": "English" } ] } }')),
    h("div", { class: "card" }, h("h3", {}, "4 · Stream: get a playable URL (quality=best|720p|1080p|…)"), ex(
      `curl -H "X-API-Key: ${K}" "${B}/api/v1/movie/stream?subject_id=SUBJECT_ID&title=Avatar&quality=720p"\n# series\ncurl -H "X-API-Key: ${K}" "${B}/api/v1/series/stream?subject_id=SUBJECT_ID&title=Show&season=1&episode=2&quality=best"`,
      `s=requests.get("${B}/api/v1/movie/stream",params={"subject_id":sid,"title":title,"quality":"720p"},headers=H).json()["data"]\nprint(s["url"],s["quality"],s["subtitles"])`,
      `const s=(await (await fetch(\`${B}/api/v1/movie/stream?subject_id=\${subjectId}&title=\${encodeURIComponent(title)}&quality=720p\`,{headers:H})).json()).data;\nvideo.src=s.url; // HTML5 <video>; for format "m3u8" use hls.js / native HLS\ns.subtitles.forEach(t=>{const e=document.createElement("track");e.src=t.url;e.srclang=t.language;e.label=t.name;video.append(e)});`),
      pre('{ "success": true, "data": { "quality": "720p", "resolution": 720, "format": "mp4", "mime": "video/mp4", "size": "1.12 GB", "url": "https://…", "delivery": "direct",\n  "autoSelected": false, "expiresAt": null, "expiryNote": "The provider did not state an expiry…", "subtitles": [ { "language": "en", "name": "English", "format": "srt", "url": "https://…" } ] } }'),
      h("p", { class: "muted" }, "mode=json (default) returns the direct provider URL; mode=redirect answers 302 to it (zero bandwidth on this server); mode=proxy streams through this server with HTTP Range support but is OFF unless an admin enables it and your plan includes it.")),
    h("div", { class: "card" }, h("h3", {}, "5 · Download (resumable)"), ex(
      `curl -H "X-API-Key: ${K}" "${B}/api/v1/movie/download?subject_id=SUBJECT_ID&title=Avatar&quality=720p"\n# then fetch the returned url, resuming if interrupted:\ncurl -L -C - -o "Avatar (2009) 720p.mp4" "RETURNED_URL"`,
      `d=requests.get("${B}/api/v1/movie/download",params={"subject_id":sid,"title":title,"quality":"720p"},headers=H).json()["data"]\nprint(d["fileName"],d["size"],d["url"])`,
      `const d=(await (await fetch(\`${B}/api/v1/movie/download?subject_id=\${subjectId}&title=\${encodeURIComponent(title)}&quality=720p\`,{headers:H})).json()).data;\nlocation.href=d.url;`)),
    h("div", { class: "card" }, h("h3", {}, "Media errors"), table(["Status", "Code", "Meaning"], [[404, "quality_unavailable", "That resolution is not offered; details.available lists what is"], [403, "quality_restricted", "Your plan's max quality is lower; details.allowed lists what you may use"],
      [403, "plan_restricted", "Plan lacks stream/download/proxy"], [403, "media_restricted", "Provider restricts the title (region/licence); never bypassed"], [404, "media_unavailable", "Provider returned no files"], [422, "season_episode_required", "Series calls need season and episode"],
      [410, "source_expired", "Provider URL expired (proxy mode); request a fresh one"], [429, "proxy_quota_exceeded / proxy_concurrency_limited", "Proxy bandwidth or concurrency cap"]]),
      pre('{ "success": false, "error": { "code": "quality_unavailable", "message": "2160p is not available for this title.", "details": { "available": ["1080p","720p","480p"] } }, "meta": { "requestId": "…" } }')));
}
async function docsPage() {
  const el = h("div", { class: "wrap" });
  load(el, async () => {
    const spec = await (await fetch("/openapi.json")).json();
    const eps = Object.entries(spec.paths).map(([p, v]) => h("div", { class: "card" }, h("h3", {}, h("code", {}, "GET " + p)), h("p", { class: "muted" }, v.get.summary),
      v.get.parameters?.length ? table(["Param", "Required", "Type"], v.get.parameters.map((x) => [h("code", {}, x.name), x.required ? "yes" : "no", x.schema?.type || (x.schema?.enum ? "enum: " + x.schema.enum.join("|") : "")])) : null,
      codeTabs(snippets(location.origin, "YOUR_API_KEY", p.replace(/\{.*?\}/g, "x")))));
    return [h("h1", {}, "Documentation"), h("p", { class: "muted" }, "Base URL: ", h("code", {}, location.origin + "/api/v1"), " · Auth: ", h("code", {}, "X-API-Key"), " header only (query-string keys are rejected). Keys look like nma_live_… or nma_test_…."),
      h("h2", {}, "Response envelope"), h("pre", {}, '{ "success": true, "data": …, "meta": { "requestId": "…", "pagination": {…} } }\n{ "success": false, "error": { "code": "rate_limited", "message": "…" }, "meta": { "requestId": "…" } }'),
      h("h2", {}, "Limits & headers"), h("p", {}, "Quota is per account (shared by all keys). Every response carries ", h("code", {}, "X-RateLimit-Limit/Remaining/Reset"), " and ", h("code", {}, "X-Quota-Limit/Remaining/Reset"),
        ". 429 responses include ", h("code", {}, "Retry-After"), ". Every admitted request counts toward quota except upstream failures (502/504), which are refunded. ", h("code", {}, "GET /api/v1/usage"), " is free."),
      h("h2", {}, "Error codes"), table(["Status", "Code", "Meaning"], [[401, "missing_api_key / invalid_api_key / api_key_expired", "Key absent, wrong, revoked or expired"], [403, "account_inactive", "Owner suspended"], [422, "validation_error / invalid_identifier", "Bad input"],
        [429, "rate_limited / quota_exceeded / concurrency_limited", "Limit reached; see Retry-After"], [502, "upstream_unavailable / upstream_schema_changed", "Provider failed or changed format"], [504, "upstream_timeout", "Provider timed out"]]),
      streamGuide(), h("h2", {}, "Endpoints"), h("div", { class: "grid" }, eps),
      h("h2", {}, "Not available"), h("p", {}, "Server-side saving of media files (background download jobs), DRM/paywall circumvention, and key management by API key are intentionally not offered. Frame rate and audio-track details are not supplied by the provider, so they are never returned; bitrate is an estimate (size ÷ duration) and only present for provider stream files."),
      h("h2", {}, "Versioning & changelog"), h("p", {}, "Routes live under ", h("code", {}, "/api/v1"), ". Breaking changes ship as /api/v2. 2.0.0 adds movie/series streaming, downloads and quality selection."),
      h("p", { class: "muted" }, "You are responsible for having the right to access or download any content you retrieve. This API does not bypass DRM, paywalls or access controls.")];
  });
  return S.user ? shell("docs", el) : publicShell(el);
}

// ---------- console pages ----------
async function overview() {
  const el = h("div", {});
  load(el, async () => {
    const me = (await api("/api/console/me")).data; S.me = me;
    const [us, lg] = await Promise.all([api("/api/console/usage?days=30"), api("/api/console/logs?limit=8")]);
    const u = us.data, q = me.quota;
    return [pageHead("Overview", "Signed in as " + me.user.email, h("a", { class: "btn", href: "#/keys" }, "Create API key")),
      h("div", { class: "grid g4" }, h("div", { class: "card" }, h("div", { class: "muted" }, "Plan"), h("div", { class: "big" }, me.plan.name), me.plan.expired && h("span", { class: "pill" }, "assigned plan expired")),
        h("div", { class: "card" }, h("div", { class: "muted" }, "Quota this month"), h("div", { class: "big" }, num(q.used) + " / " + num(q.limit)), meter(q.used, q.limit), h("div", { class: "muted" }, num(q.remaining) + " left · resets " + when(q.resetsAt))),
        h("div", { class: "card" }, h("div", { class: "muted" }, "Avg latency · error rate"), h("div", { class: "big" }, (u.avgDurationMs ?? "—") + " ms"), h("div", { class: "muted" }, u.errorRate == null ? "no data yet" : (u.errorRate * 100).toFixed(1) + "% errors")),
        h("div", { class: "card" }, h("div", { class: "muted" }, "Service health"), h("div", { class: "big" }, me.upstream), h("div", { class: "muted" }, me.activeKeys + " active keys"))),
      h("h2", {}, "Recent activity"), lg.data.length ? logTable(lg.data) : state("empty", "No requests yet. Create a key and call the API.")];
  });
  return shell("overview", el);
}
const logTable = (rows) => table(["Time", "Route", "Status", "ms", "Key", "IP (masked)"], rows.map((r) => [when(r.ts), h("code", {}, r.route), h("span", { class: "pill" + (r.status < 400 ? "" : " on") }, r.status), r.durationMs, h("code", {}, r.keyPrefix), r.maskedIp]));

async function keysPage() {
  const el = h("div", {});
  const refresh = () => load(el, async () => {
    const ks = (await api("/api/console/keys")).data;
    return [pageHead("API Keys", "Keys share your account quota. Plaintext is shown once.", h("button", { class: "btn", onclick: create }, "Create key")),
      ks.length ? table(["Label", "Key", "Mode", "Status", "Created", "Last used", "Expires", ""], ks.map((k) => [k.label, h("code", {}, k.prefix + "…"), h("span", { class: "pill" }, k.mode || "live"), h("span", { class: "pill" + (k.status === "active" ? " on" : "") }, k.status), when(k.createdAt), when(k.lastUsedAt), k.expiresAt ? when(k.expiresAt) : "never",
        h("div", { class: "row" }, k.status === "active" && h("button", { class: "btn ghost sm", onclick: () => act(`/api/console/keys/${k.id}/rotate`, "POST", true) }, "Rotate"), k.status === "active" && h("button", { class: "btn ghost sm", onclick: () => act(`/api/console/keys/${k.id}/revoke`, "POST") }, "Revoke"),
          h("button", { class: "btn danger sm", onclick: () => confirmAct(`Delete key “${k.label}”?`, `/api/console/keys/${k.id}`, "DELETE") }, "Delete"))])) : state("empty", "No keys yet.")];
  });
  const reveal = (key) => modal("Your new API key", h("div", {}, h("p", {}, "Copy it now — you won't see it again."), h("pre", { class: "mono" }, key)), (close) => [h("button", { class: "btn", onclick: () => copy(key) }, "Copy"), h("button", { class: "btn ghost", onclick: () => { S.apiKey = key; toast("Loaded into API Explorer (memory only)"); } }, "Use in Explorer"), h("button", { class: "btn ghost", onclick: () => { close(); refresh(); } }, "Done")]);
  async function act(url, method, showKey) { try { const r = await api(url, { method }); if (showKey) reveal(r.data.key); else { toast("Done"); refresh(); } } catch (e) { toast(e.message); } }
  const confirmAct = (msg, url, method) => modal("Confirm", h("p", {}, msg), (close) => [h("button", { class: "btn", onclick: async () => { close(); await act(url, method); } }, "Confirm"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]);
  function create() {
    const label = h("input", { id: "kl", maxlength: 60, required: true, placeholder: "Production server" }), mode = h("select", { id: "km" }, h("option", { value: "live" }, "live"), h("option", { value: "test" }, "test")), exp = h("select", { id: "ke" }, [["", "Never"], ["30", "30 days"], ["90", "90 days"], ["365", "1 year"]].map(([v, l]) => h("option", { value: v }, l)));
    modal("Create API key", h("div", {}, h("label", { for: "kl" }, "Label"), label, h("label", { for: "km" }, "Mode"), mode, h("label", { for: "ke" }, "Expires"), exp, h("p", { class: "muted" }, "Test keys behave like live keys and share your quota; the mode only labels traffic in logs.")), (close) => [h("button", { class: "btn", onclick: async () => {
      if (!label.value.trim()) return toast("Label is required");
      try { const r = await api("/api/console/keys", { method: "POST", body: { label: label.value.trim(), mode: mode.value, expiresInDays: exp.value ? +exp.value : null } }); close(); reveal(r.data.key); } catch (e) { toast(e.message); } } }, "Create"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]);
  }
  refresh(); return shell("keys", el);
}
async function usagePage() {
  const el = h("div", {}); let days = 30, status = "";
  const draw = () => load(el, async () => {
    const u = (await api(`/api/console/usage?days=${days}` + (status ? `&status=${status}` : ""))).data, max = Math.max(1, ...u.daily.map((d) => d.requests));
    const bars = h("div", { class: "bars", role: "img", "aria-label": "Requests per day" }, u.daily.map((d) => { const i = h("i", { title: `${d.date}: ${d.requests}` }); i.style.height = (d.requests / max) * 100 + "%"; return i; }));
    const kv = (o) => Object.keys(o).length ? table(["Item", "Requests"], Object.entries(o).sort((a, b) => b[1] - a[1]).map(([k, v]) => [h("code", {}, k), v])) : state("empty", "No data");
    return [pageHead("Usage", `${u.sampledRequests} requests in window · retention ${u.retentionDays} days` + (u.proxiedBytes ? ` · proxied ${(u.proxiedBytes / 1048576).toFixed(1)} MB` : "") + (u.truncated ? " · showing most recent 5,000" : ""),
      h("button", { class: "btn ghost", onclick: exportCsv }, "Export CSV")),
      h("div", { class: "row" }, h("select", { "aria-label": "Window", onchange: (e) => { days = +e.target.value; draw(); } }, [7, 14, 30].map((d) => h("option", { value: d, selected: d === days }, d + " days"))),
        h("select", { "aria-label": "Status filter", onchange: (e) => { status = e.target.value; draw(); } }, [["", "All statuses"], ["200", "200"], ["429", "429"], ["502", "502"]].map(([v, l]) => h("option", { value: v, selected: v === status }, l)))),
      u.daily.length ? bars : state("empty", "No requests in this window."), h("div", { class: "grid g3" }, h("div", {}, h("h3", {}, "By type"), kv(u.byCategory || {})), h("div", {}, h("h3", {}, "By endpoint"), kv(u.byRoute)), h("div", {}, h("h3", {}, "By status"), kv(u.byStatus)), h("div", {}, h("h3", {}, "By key"), kv(u.byKey)))];
  });
  async function exportCsv() { const r = await api(`/api/console/usage/export.csv?days=${days}`, { raw: true }); if (!r.ok) return toast("Export failed"); const a = h("a", { href: URL.createObjectURL(await r.blob()), download: "usage.csv" }); a.click(); }
  draw(); return shell("usage", el);
}
async function logsPage() {
  const el = h("div", {}); let off = 0; const lim = 25;
  const draw = () => load(el, async () => {
    const r = await api(`/api/console/logs?limit=${lim}&offset=${off}`);
    return [pageHead("Logs", "Safe request metadata only — no keys, headers or bodies are stored."), r.data.length ? logTable(r.data) : state("empty", "No requests."),
      h("div", { class: "row" }, h("button", { class: "btn ghost sm", disabled: off === 0, onclick: () => { off = Math.max(0, off - lim); draw(); } }, "Previous"), h("button", { class: "btn ghost sm", disabled: r.data.length < lim, onclick: () => { off += lim; draw(); } }, "Next"))];
  });
  draw(); return shell("logs", el);
}
async function explorerPage() {
  const el = h("div", {});
  load(el, async () => {
    const spec = await (await fetch("/openapi.json")).json(); const paths = Object.keys(spec.paths);
    const sel = h("select", { id: "ep" }, paths.map((p) => h("option", { value: p }, p))), params = h("div", {}), key = h("input", { id: "xk", type: "password", autocomplete: "off", placeholder: "nma_live_…", value: S.apiKey }), out = h("pre", {}, "Response appears here."), meta = h("div", { class: "muted" }), code = h("div", {});
    const inputs = {};
    const build = () => { params.replaceChildren(); for (const k in inputs) delete inputs[k];
      for (const p of spec.paths[sel.value].get.parameters || []) { const i = p.schema?.enum ? h("select", {}, h("option", { value: "" }, "(default)"), p.schema.enum.map((v) => h("option", { value: v }, v))) : h("input", { placeholder: p.schema?.default ?? "" }); inputs[p.name] = i; params.append(h("label", {}, p.name + (p.required ? " *" : "")), i); } };
    const qs = () => { const u = new URLSearchParams(); for (const [k, i] of Object.entries(inputs)) if (i.value) u.set(k, i.value); const s = u.toString(); return sel.value + (s ? "?" + s : ""); };
    sel.addEventListener("change", build); build();
    async function send() {
      S.apiKey = key.value; if (!key.value) return toast("Paste an API key first (kept in memory only)");
      const t0 = performance.now(); out.textContent = "…";
      try { const r = await fetch(qs(), { headers: { "X-API-Key": key.value } }); const j = await r.json();
        meta.textContent = `${r.status} · ${Math.round(performance.now() - t0)} ms · quota remaining ${r.headers.get("X-Quota-Remaining") ?? "—"}`; out.textContent = JSON.stringify(j, null, 2).slice(0, 60000); }
      catch (e) { out.textContent = "Network error"; }
      code.replaceChildren(codeTabs(snippets(location.origin, "YOUR_API_KEY", qs())));
    }
    return [pageHead("API Explorer", "Calls the real API with your key. The key stays in this tab's memory."), h("div", { class: "card" }, h("label", { for: "ep" }, "Endpoint"), sel, params, h("label", { for: "xk" }, "API key"), key, h("div", { class: "row" }, h("button", { class: "btn", onclick: send }, "Send request"))), meta, out, code];
  });
  return shell("explorer", el);
}
async function plansPage() {
  const el = h("div", {});
  const draw = () => load(el, async () => {
    const [pl, bl, me] = await Promise.all([api("/api/plans"), api("/api/console/billing"), api("/api/console/me")]);
    const b = bl.data, cur = me.data.plan.id, pay = b.paymentsConfigured;
    const buy = async (id) => { try { const r = await api("/api/console/billing/checkout", { method: "POST", body: { planId: id } }); location.href = r.data.link; } catch (e) { toast(e.message); } };
    const grid = h("div", { class: "grid g4" }, pl.data.map((p) => h("div", { class: "card" + (p.id === cur ? " hl" : "") }, h("h3", {}, p.name + " ", p.id === cur ? h("span", { class: "pill on" }, "current") : null),
      h("div", { class: "big" }, p.priceMonthly ? `${p.currency} ${p.priceMonthly}` : "Free"), h("div", { class: "muted" }, p.priceMonthly ? `per ${p.periodDays || 30} days · one-time, no auto-renew` : ""),
      h("ul", {}, h("li", {}, num(p.monthlyQuota) + " requests / month"), h("li", {}, p.requestsPerMinute + " / minute · " + p.concurrency + " concurrent"), h("li", {}, "Up to " + (p.maxResolution || 480) + "p"), h("li", {}, [p.entitlements?.stream && "Streaming", p.entitlements?.download && "Downloads", p.entitlements?.files && "File metadata"].filter(Boolean).join(" · ") || "Search & details only")),
      p.priceMonthly ? (pay ? h("button", { class: "btn" + (p.id === cur ? " ghost" : ""), onclick: () => buy(p.id) }, p.id === cur ? "Renew" : "Upgrade") : null) : (cur !== "free" && b.planSource !== "manual" ? h("button", { class: "btn ghost", onclick: async () => { try { await api("/api/console/billing/downgrade", { method: "POST" }); toast("Downgraded to Free"); draw(); } catch (e) { toast(e.message); } } }, "Downgrade to Free") : null))));
    return [pageHead("Plans & Billing", `Current plan: ${b.plan}` + (b.planExpiresAt ? ` · ${b.planExpired ? "expired" : "active until"} ${when(b.planExpiresAt)}` : "") + ` · source: ${b.planSource}`),
      !pay && state("empty", "Online checkout is not available on this deployment. Contact the administrator to change your plan."), grid,
      pay && h("div", { class: "card" }, h("h3", {}, "How billing works"), h("p", { class: "muted" }, b.notice + " Your plan is granted only after the payment provider confirms the payment to our server — returning from the checkout page alone changes nothing. Prices are set by the service owner. Downgrading is immediate and not refunded."), b.planSource === "manual" && h("p", {}, "Your plan was assigned by an administrator.")),
      pay && h("h2", {}, "Payment history"), pay && (b.transactions.length ? table(["Date", "Plan", "Amount", "Status", "Reference"], b.transactions.map((t) => [when(t.createdAt), t.planId, `${t.currency} ${t.amount}`, h("span", { class: "pill" + (t.status === "successful" ? " on" : "") }, t.status), h("code", {}, t.txRef)])) : state("empty", "No payments yet."))];
  });
  draw(); return shell("plans", el);
}
async function billingResult(ref, tid) {
  const el = h("div", {});
  const check = async (n = 0) => {
    try {
      const r = (await api("/api/console/billing/verify", { method: "POST", body: { txRef: ref, transactionId: tid || undefined } })).data;
      if (r.status === "pending" && n < 6) { el.replaceChildren(state("load", "Waiting for the payment provider to confirm… (" + (n + 1) + "/7)")); return setTimeout(() => check(n + 1), 4000); }
      const msg = { successful: "Payment confirmed — your plan is active.", pending: "Still pending. If you were charged, your plan will activate automatically once the provider confirms.", failed: "The payment did not complete. You were not charged for a plan.", needs_review: "We could not automatically confirm this payment. An administrator will review it; your reference is below.", refunded: "This payment was refunded." }[r.status] || "Status: " + r.status;
      el.replaceChildren(pageHead("Payment result"), h("div", { class: r.status === "successful" ? "card hl" : "card" }, h("h3", {}, msg), h("p", { class: "muted" }, "Reference: ", h("code", {}, ref))), h("a", { class: "btn", href: "#/plans" }, "Back to billing"));
      if (r.status === "successful") S.me = (await api("/api/console/me")).data;
    } catch (e) { el.replaceChildren(state("err", e.message)); }
  };
  el.replaceChildren(state("load", "Verifying your payment with the provider…")); check();
  return shell("plans", el);
}
async function settingsPage() {
  const el = h("div", {});
  load(el, async () => {
    const [me, ev] = await Promise.all([api("/api/console/me"), api("/api/console/security-events")]);
    const u = me.data.user, ids = u.identities || [];
    return [pageHead("Settings"), h("div", { class: "card" }, h("h3", {}, "Profile"), h("p", {}, u.displayName, " · ", u.email || "no verified email"), !u.email && h("p", { class: "muted" }, "Add a verified email to your GitHub account to enable receipts and checkout."),
        h("p", { class: "muted" }, "Sign-in is handled by GitHub; this app never sees a password.")),
      h("div", { class: "card" }, h("h3", {}, "Linked GitHub accounts"), table(["Login", ""], ids.map((i) => [h("code", {}, i.login), ids.length > 1 ? h("button", { class: "btn ghost sm", onclick: async () => { try { await api("/api/console/identities/" + i.id, { method: "DELETE" }); toast("Unlinked"); route(); } catch (e) { toast(e.message); } } }, "Unlink") : h("span", { class: "muted" }, "only sign-in method")])),
        h("p", {}, h("a", { class: "btn ghost sm", href: "/auth/github/link" }, "Link another GitHub account")), h("p", { class: "muted" }, "Accounts are never merged automatically; a GitHub account can belong to only one user.")),
      h("div", { class: "card" }, h("h3", {}, me.data.hasPassword ? "Change password" : "Set a password (optional)"), h("p", { class: "muted" }, "Signs out every other session."),
        authForm("pw", [...(me.data.hasPassword ? [["current", "Current password", "password", { ac: "current-password" }]] : []), ["password", "New password (10+ characters)", "password", { ac: "new-password", attrs: { minlength: 10 } }]], "Update password",
          async (v, msg) => { await apiErr("/api/console/change-password", { current: v.current || null, password: v.password }); msg.className = "ok-note"; msg.textContent = "Password updated."; await init(); })),
      h("div", { class: "card" }, h("h3", {}, "Sessions"), h("p", { class: "muted" }, "Sign out of every browser and device."), h("div", { class: "row" }, h("button", { class: "btn ghost", onclick: signOut }, "Sign out"),
        h("button", { class: "btn ghost", onclick: async () => { try { await api("/auth/logout-all", { method: "POST" }); } catch {} S.user = S.me = S.csrf = null; location.hash = "#/"; location.reload(); } }, "Sign out everywhere"))),
      h("h3", {}, "Recent sign-ins"), ev.data.length ? table(["Time", "Event", "IP (masked)", "Device", "Browser"], ev.data.map((e) => [when(e.ts), e.type, e.maskedIp, e.deviceCategory, e.browser])) : state("empty", "None"),
      h("div", { class: "card" }, h("h3", {}, "Your data"), h("p", { class: "muted" }, "Export includes profile, key metadata (never keys), plan history, subscription, payments, security events and recent request logs. Deleting your account removes these records and your sign-in; payment records are kept for accounting with your email removed, and the audit log retains only an opaque ID."),
        h("div", { class: "row" }, h("button", { class: "btn ghost", onclick: async () => { const r = await api("/api/console/account/export"); const a = h("a", { href: URL.createObjectURL(new Blob([JSON.stringify(r.data, null, 2)], { type: "application/json" })), download: "account-export.json" }); a.click(); } }, "Export data"),
          h("button", { class: "btn danger", onclick: () => { const i = h("input", { placeholder: "DELETE" }); modal("Delete account", h("div", {}, h("p", {}, "This is permanent. Type DELETE to confirm."), i), (close) => [h("button", { class: "btn", onclick: async () => { if (i.value !== "DELETE") return toast("Type DELETE"); try { await api("/api/console/account", { method: "DELETE", body: { confirm: "DELETE" } }); close(); S.user = S.me = S.csrf = null; location.hash = "#/"; location.reload(); } catch (e) { toast(e.message); } } }, "Delete forever"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]); } }, "Delete account")))];
  });
  return shell("settings", el);
}

// ---------- admin ----------
async function adminUsers() {
  const el = h("div", {}); let q = "", status = "", off = 0; const lim = 20;
  const draw = () => load(el, async () => {
    const r = await api(`/api/admin/users?limit=${lim}&offset=${off}` + (q ? `&q=${encodeURIComponent(q)}` : "") + (status ? `&status=${status}` : ""));
    return [pageHead("Users", `${r.meta.pagination.total} total`),
      h("div", { class: "row" }, h("input", { id: "uq", "aria-label": "Search email prefix", placeholder: "Search by email prefix", value: q, onkeydown: (e) => { if (e.key === "Enter") { q = e.target.value.trim(); off = 0; draw(); } } }),
        h("select", { "aria-label": "Status", onchange: (e) => { status = e.target.value; off = 0; draw(); } }, [["", "All"], ["active", "Active"], ["suspended", "Suspended"]].map(([v, l]) => h("option", { value: v, selected: v === status }, l)))),
      r.data.length ? table(["Email", "Plan", "Status", "Used (mo)", "Last login", "IP", "Device"], r.data.map((u) => [h("a", { href: "#/admin/user/" + u.uid }, u.email || u.uid), u.planId, h("span", { class: "pill" + (u.status === "active" ? "" : " on") }, u.status), num(u.usedThisMonth), when(u.lastLoginAt), u.lastMaskedIp, u.lastDeviceCategory])) : state("empty", "No users match."),
      h("div", { class: "row" }, h("button", { class: "btn ghost sm", disabled: off === 0, onclick: () => { off = Math.max(0, off - lim); draw(); } }, "Previous"), h("button", { class: "btn ghost sm", disabled: off + lim >= r.meta.pagination.total, onclick: () => { off += lim; draw(); } }, "Next"))];
  });
  draw(); return shell("admin/users", el);
}
async function adminUser(uid) {
  const el = h("div", {});
  const draw = () => load(el, async () => {
    const d = (await api("/api/admin/users/" + uid)).data, u = d.user;
    const post = async (a) => { try { await api(`/api/admin/users/${uid}/${a}`, { method: "POST" }); toast("Done"); draw(); } catch (e) { toast(e.message); } };
    const confirm = (msg, fn) => modal("Confirm action", h("p", {}, msg), (close) => [h("button", { class: "btn", onclick: () => { close(); fn(); } }, "Confirm"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]);
    const planSel = h("select", { id: "ap" }, ["free", "starter", "pro", "business"].map((p) => h("option", { value: p, selected: p === u.planId }, p))), exp = h("input", { id: "ax", type: "date" }), qo = h("input", { id: "aq", type: "number", min: 1, placeholder: "plan default", value: u.quotaOverride || "" });
    return [h("a", { href: "#/admin/users" }, "← Users"), pageHead(u.email || uid, u.displayName),
      h("div", { class: "grid g3" }, h("div", { class: "card" }, h("div", { class: "muted" }, "Status"), h("div", { class: "big" }, u.status), h("div", { class: "muted" }, "Joined " + when(u.createdAt))),
        h("div", { class: "card" }, h("div", { class: "muted" }, "Quota"), h("div", { class: "big" }, num(d.quota.used) + " / " + num(d.quota.limit)), meter(d.quota.used, d.quota.limit)),
        h("div", { class: "card" }, h("div", { class: "muted" }, "Active keys"), h("div", { class: "big" }, d.activeKeyCount), h("div", { class: "muted" }, "Last login " + when(u.lastLoginAt)))),
      h("div", { class: "card" }, h("h3", {}, "Network & device (approximate)"), h("p", {}, "IP: ", h("code", {}, u.lastMaskedIp || "—"), " · Device: ", u.lastDeviceCategory || "—", " · Browser: ", u.lastBrowser || "—"), h("p", { class: "muted" }, "MAC address: " + d.macAddress)),
      h("div", { class: "card" }, h("h3", {}, "Actions"), h("div", { class: "row" },
        u.status === "active" ? h("button", { class: "btn ghost", onclick: () => confirm("Suspend this account and sign it out?", () => post("suspend")) }, "Suspend") : h("button", { class: "btn ghost", onclick: () => post("reactivate") }, "Reactivate"),
        d.isAdminUser !== undefined && h("button", { class: "btn ghost", onclick: () => confirm(u.role === "admin" ? "Remove administrator role?" : "Grant administrator role? They get full admin access.", async () => { try { await api(`/api/admin/users/${uid}/role`, { method: "POST", body: { role: u.role === "admin" ? "user" : "admin" } }); toast("Role updated"); draw(); } catch (e) { toast(e.message); } }) }, u.role === "admin" ? "Remove admin role" : "Make admin"),
        h("button", { class: "btn ghost", onclick: () => confirm("Revoke ALL API keys?", () => post("revoke-keys")) }, "Revoke all keys"), h("button", { class: "btn ghost", onclick: () => confirm("Invalidate all sessions?", () => post("revoke-sessions")) }, "Invalidate sessions"),
        h("button", { class: "btn danger", onclick: () => { const i = h("input", { placeholder: u.email }); modal("Delete user", h("div", {}, h("p", {}, "Type the user's email to confirm."), i), (close) => [h("button", { class: "btn", onclick: async () => { try { await api("/api/admin/users/" + uid, { method: "DELETE", body: { confirmEmail: i.value } }); close(); location.hash = "#/admin/users"; } catch (e) { toast(e.message); } } }, "Delete"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]); } }, "Delete"))),
      h("div", { class: "card" }, h("h3", {}, "Assign plan"), h("label", { for: "ap" }, "Plan"), planSel, h("label", { for: "ax" }, "Expires (optional)"), exp, h("label", { for: "aq" }, "Monthly quota override (optional)"), qo,
        h("p", {}, h("button", { class: "btn", onclick: async () => { try { await api(`/api/admin/users/${uid}/plan`, { method: "PUT", body: { planId: planSel.value, expiresAt: exp.value ? new Date(exp.value + "T23:59:59Z").getTime() / 1000 : null, quotaOverride: qo.value ? +qo.value : null } }); toast("Plan updated"); draw(); } catch (e) { toast(e.message); } } }, "Save plan"))),
      h("h3", {}, "Plan history"), d.planHistory.length ? table(["Time", "From", "To", "By"], d.planHistory.map((p) => [when(p.ts), p.from, p.to, h("code", {}, p.by)])) : state("empty", "None"),
      h("h3", {}, "API keys (metadata)"), d.keys.length ? table(["Label", "Prefix", "Status", "Last used"], d.keys.map((k) => [k.label, h("code", {}, k.prefix + "…"), k.status, when(k.lastUsedAt)])) : state("empty", "None"),
      h("h3", {}, "Recent requests"), d.recentRequests.length ? logTable(d.recentRequests) : state("empty", "None"),
      h("h3", {}, "Security events"), d.securityEvents.length ? table(["Time", "Event", "IP", "Device"], d.securityEvents.map((e) => [when(e.ts), e.type, e.maskedIp, e.deviceCategory])) : state("empty", "None")];
  });
  draw(); return shell("admin/users", el);
}
async function adminPlans() {
  const el = h("div", {});
  load(el, async () => {
    const pl = (await api("/api/admin/plans")).data;
    return [pageHead("Plan settings", "Exactly four plans. Values are configurable starting points."), h("div", { class: "grid g4" }, pl.map((p) => {
      const f = {}; const field = (k, l, t = "number") => { f[k] = h("input", { type: t, value: p[k] }); return [h("label", {}, l), f[k]]; };
      return h("div", { class: "card" }, h("h3", {}, p.name), field("name", "Name", "text"), field("priceMonthly", "Price / month"), field("currency", "Currency", "text"), field("periodDays", "Period (days)"), field("maxResolution", "Max quality (p, e.g. 720)"), field("monthlyQuota", "Monthly quota"), field("requestsPerMinute", "Requests / minute"), field("concurrency", "Concurrency"),
        h("label", {}, "Features (one per line)"), (f.features = h("textarea", { rows: 3 }, p.features.join("\n"))), ...["files", "stream", "download", "proxy"].flatMap((k) => [h("label", {}, k + " entitlement"), (f[k] = h("select", {}, h("option", { value: "true", selected: !!p.entitlements?.[k] }, "Included"), h("option", { value: "false", selected: !p.entitlements?.[k] }, "Not included")))]), h("label", {}, "Available"), (f.available = h("select", {}, h("option", { value: "true", selected: p.available }, "Yes"), h("option", { value: "false", selected: !p.available }, "No"))),
        h("p", {}, h("button", { class: "btn sm", onclick: async () => { try { await api("/api/admin/plans/" + p.id, { method: "PUT", body: { name: f.name.value, priceMonthly: +f.priceMonthly.value, currency: f.currency.value, periodDays: +f.periodDays.value, maxResolution: +f.maxResolution.value, entitlements: Object.fromEntries(["files", "stream", "download", "proxy"].map((k) => [k, f[k].value === "true"])), monthlyQuota: +f.monthlyQuota.value, requestsPerMinute: +f.requestsPerMinute.value, concurrency: +f.concurrency.value, features: f.features.value.split("\n").map((s) => s.trim()).filter(Boolean), available: f.available.value === "true" } }); toast("Saved"); } catch (e) { toast(e.message); } } }, "Save")));
    }))];
  });
  return shell("admin/plans", el);
}
async function adminAnalytics() {
  const el = h("div", {});
  load(el, async () => {
    const a = (await api("/api/admin/analytics?hours=24")).data;
    return [pageHead("Analytics", "Last 24 hours · real data"), h("div", { class: "grid g4" }, ...[["Users", a.users], ["Suspended", a.suspendedUsers], ["Requests", a.requests], ["Server errors", a.serverErrors], ["Client errors", a.clientErrors], ["Error rate", a.errorRate == null ? "—" : (a.errorRate * 100).toFixed(1) + "%"], ["Active keys", a.activeKeys], ["Upstream", a.upstream.status], ["Payments", a.payments.configured ? "configured" : "not configured"], ["Paid txns", a.payments.successful], ["Needs review", a.payments.needsReview], ["Pending txns", a.payments.pending]].map(([k, v]) => h("div", { class: "card" }, h("div", { class: "muted" }, k), h("div", { class: "big" }, v)))),
      h("h3", {}, "Requests by type"), table(["Type", "Requests", "Errors"], Object.entries(a.byCategory).map(([k, v]) => [k, v.requests, v.errors])),
      h("h3", {}, "Plan distribution"), table(["Plan", "Users"], Object.entries(a.planDistribution))];
  });
  return shell("admin/analytics", el);
}
async function adminTransactions() {
  const el = h("div", {}); let status = "", off = 0; const lim = 20;
  const draw = () => load(el, async () => {
    const r = await api(`/api/admin/transactions?limit=${lim}&offset=${off}` + (status ? `&status=${status}` : ""));
    const act = async (ref, path, body) => { try { await api(`/api/admin/transactions/${ref}/${path}`, { method: "POST", body }); toast("Done"); draw(); } catch (e) { toast(e.message); } };
    return [pageHead("Payments", `${r.meta.pagination.total} transactions. Refunds are issued in the Flutterwave dashboard, then recorded here.`),
      h("select", { "aria-label": "Status", onchange: (e) => { status = e.target.value; off = 0; draw(); } }, [["", "All"], ["pending", "pending"], ["successful", "successful"], ["needs_review", "needs review"], ["failed", "failed"], ["refunded", "refunded"]].map(([v, l]) => h("option", { value: v, selected: v === status }, l))),
      r.data.length ? table(["Date", "User", "Plan", "Amount", "Status", "Reason", ""], r.data.map((t) => [when(t.createdAt), h("a", { href: "#/admin/user/" + t.uid }, t.email || t.uid), t.planId, `${t.currency} ${t.amount}`, h("span", { class: "pill" + (t.status === "successful" ? " on" : "") }, t.status), t.failureReason || "",
        h("div", { class: "row" }, ["pending", "failed", "needs_review"].includes(t.status) && h("button", { class: "btn ghost sm", onclick: () => act(t.txRef, "reverify") }, "Re-verify"), t.status === "successful" && h("button", { class: "btn danger sm", onclick: () => { const i = h("input", { placeholder: "Reason (e.g. refunded in dashboard)" }); modal("Record refund", h("div", {}, h("p", {}, "Removes the entitlement this payment granted."), i), (close) => [h("button", { class: "btn", onclick: () => { close(); act(t.txRef, "record-refund", { reason: i.value }); } }, "Record refund"), h("button", { class: "btn ghost", onclick: close }, "Cancel")]); } }, "Record refund"))])) : state("empty", "No transactions."),
      h("div", { class: "row" }, h("button", { class: "btn ghost sm", disabled: off === 0, onclick: () => { off = Math.max(0, off - lim); draw(); } }, "Previous"), h("button", { class: "btn ghost sm", disabled: off + lim >= r.meta.pagination.total, onclick: () => { off += lim; draw(); } }, "Next"))];
  });
  draw(); return shell("admin/transactions", el);
}
async function adminIntegrations() {
  const el = h("div", {});
  const draw = () => load(el, async () => {
    const r = (await api("/api/admin/integrations")).data, core = r.core, feats = (await api("/api/admin/features")).data;
    const act = async (fn, okMsg) => { try { const x = await fn(); toast(okMsg || "Done"); draw(); return x; } catch (e) { toast(e.message); } };
    const badge = (on, a, b) => h("span", { class: "pill" + (on ? " on" : "") }, on ? a : b);
    const card = (g) => {
      const inputs = {};
      const fields = g.fields.map((f) => { const i = h("input", { type: f.secret ? "password" : "text", autocomplete: "off", placeholder: f.set ? (f.secret ? "•••••• saved — leave blank to keep" : f.value || "") : (f.required ? "required" : "optional"), disabled: f.source === "env" }); inputs[f.name] = i;
        return [h("label", {}, f.name + (f.required ? " *" : ""), " ", f.set ? h("span", { class: "pill" }, f.source === "env" ? "from environment" : "saved") : h("span", { class: "pill" }, "not set")), i]; });
      return h("div", { class: "card" }, h("div", { class: "row" }, h("h3", {}, g.label), badge(g.configured, "configured", "not configured"), badge(g.enabled, "enabled", "disabled"), badge(g.active, "ACTIVE", "inactive")),
        h("p", { class: "muted" }, g.description), g.lastTest && h("p", { class: g.lastTest.ok === false ? "" : "muted" }, (g.lastTest.ok === true ? "✓ " : g.lastTest.ok === false ? "✗ " : "? ") + g.lastTest.message + " (" + when(g.lastTest.at) + ")"),
        !g.configured && h("div", { class: "empty" }, h("b", {}, "Setup: "), g.setup), fields,
        !g.canSaveSecrets && g.fields.some((f) => f.secret && f.source !== "env") && h("p", { class: "muted" }, "Saving secrets here needs SETTINGS_ENCRYPTION_KEY. Otherwise set them as environment variables."),
        h("div", { class: "row" }, h("button", { class: "btn sm", onclick: () => act(() => api("/api/admin/integrations/" + g.key, { method: "PUT", body: { values: Object.fromEntries(Object.entries(inputs).map(([k, i]) => [k, i.value])) } }), "Saved — re-test and enable to activate") }, "Save"),
          h("button", { class: "btn ghost sm", onclick: () => act(async () => { const x = await api("/api/admin/integrations/" + g.key + "/test", { method: "POST" }); toast(x.data.message); }, "") }, "Test connection"),
          g.enabled ? h("button", { class: "btn ghost sm", onclick: () => act(() => api("/api/admin/integrations/" + g.key + "/enable", { method: "POST", body: { enabled: false } }), "Disabled") }, "Disable")
                    : h("button", { class: "btn sm", onclick: () => act(() => api("/api/admin/integrations/" + g.key + "/enable", { method: "POST", body: { enabled: true } }), "Enabled") }, "Validate & enable"),
          g.key === "email" && g.active && h("button", { class: "btn ghost sm", onclick: () => act(() => api("/api/admin/integrations/email/send-test", { method: "POST" }), "Test email sent") }, "Send test email")));
    };
    return [pageHead("Integrations", "Everything here is optional and off by default. Secrets are write-only and never shown again."),
      h("div", { class: "card" }, h("h3", {}, "Core configuration"), table(["Item", "Status"], [["Database", core.database], ["GitHub sign-in", core.github], ["Administrators from environment", core.adminsConfiguredInEnv ? "configured" : "none (use ADMIN_GITHUB_IDS)"], ["Public base URL", core.publicBaseUrl || "not set (set PUBLIC_BASE_URL)"]])),
      h("div", { class: "grid" }, r.integrations.map(card)),
      h("h2", {}, "Features"), h("div", { class: "grid" }, feats.map((f) => h("div", { class: "card" }, h("div", { class: "row" }, h("h3", {}, "Media proxy"), badge(f.enabled, "enabled", "disabled")), h("p", { class: "muted" }, f.description),
        h("p", { class: "muted" }, `Limits: ${(f.limits.perRequestBytes / 1073741824).toFixed(1)} GB per request · ${(f.limits.dailyBytesPerAccount / 1073741824).toFixed(1)} GB per account per day · ${f.limits.concurrentPerAccount} concurrent stream(s) (environment variables PROXY_*).`),
        h("button", { class: "btn sm" + (f.enabled ? " ghost" : ""), onclick: () => act(() => api("/api/admin/features/" + f.key, { method: "PUT", body: { enabled: !f.enabled } }), f.enabled ? "Proxy disabled" : "Proxy enabled") }, f.enabled ? "Disable" : "Enable"))))];
  });
  draw(); return shell("admin/integrations", el);
}
async function adminAudit() {
  const el = h("div", {});
  load(el, async () => { const r = (await api("/api/admin/audit?limit=100")).data; return [pageHead("Audit log"), r.length ? table(["Time", "Actor", "Action", "Target", "Metadata"], r.map((x) => [when(x.ts), h("code", {}, x.actor), x.action, h("code", {}, x.target || ""), h("code", {}, JSON.stringify(x.meta))])) : state("empty", "No audit events yet.")]; });
  return shell("admin/audit", el);
}

// ---------- router ----------
const PUBLIC = { "": landing, signin: () => signinPage("login"), register: () => signinPage("register"), forgot: forgotPage, docs: docsPage, pricing: async () => publicShell(await (async () => { const el = h("div", { class: "wrap" }); load(el, async () => [h("h1", {}, "Plans"), planGrid((await api("/api/plans")).data)]); return el; })()) };
const PRIVATE = { overview, keys: keysPage, usage: usagePage, logs: logsPage, explorer: explorerPage, plans: plansPage, settings: settingsPage, "admin/users": adminUsers, "admin/plans": adminPlans, "admin/transactions": adminTransactions, "admin/integrations": adminIntegrations, "admin/analytics": adminAnalytics, "admin/audit": adminAudit };
async function route() {
  const path = location.hash.replace(/^#\//, "").replace(/\/$/, "");
  const app = $("#app"); let page;
  const isAdmin = path.startsWith("admin");
  if (path === "docs" || path in PUBLIC && path !== "docs") page = await PUBLIC[path]();
  else if (path.startsWith("verify-email/")) page = tokenPage("verify", path.split("/")[1]);
  else if (path.startsWith("reset-password/")) page = tokenPage("reset", path.split("/")[1]);
  else if (path.startsWith("billing-result/")) { if (!S.user) { location.hash = "#/signin"; return; } const [, ref, tid] = path.split("/"); page = await billingResult(ref, tid); }
  else if (PRIVATE[path] || path.startsWith("admin/user/")) {
    if (!S.user) { location.hash = "#/signin"; return; }
    if (isAdmin && !S.me?.isAdmin) page = shell("", state("err", "Administrator access required."));
    else page = path.startsWith("admin/user/") ? await adminUser(path.split("/")[2]) : await PRIVATE[path]();
  } else page = publicShell(state("empty", "Page not found."));
  app.replaceChildren(page); document.title = (path || "Home") + " — Nex Movie API"; const hd = $(".ph") || $("h1"); if (hd) { hd.setAttribute("tabindex", "-1"); hd.focus({ preventScroll: true }); }
}
addEventListener("hashchange", route);
init();
