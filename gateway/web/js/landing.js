import { h, icon, data, num, session } from "./util.js";
import { codeBlock, tabbedCode, pretty } from "./code.js";
import { nav, footer } from "./shell.js";

const FEATURES = [
  ["search", "Movie search API", "Keyword search across movies with pagination and autocomplete suggestions."],
  ["tv", "TV series API", "Series search, seasons, episodes and per-episode resolutions."],
  ["info", "Movie details", "Descriptions, genres, ratings, cast and artwork as supplied by the provider."],
  ["trend", "Trending & popular", "Homepage, hot titles, trending lists and popular searches."],
  ["play", "Streaming metadata", "Playable stream URLs, resolved fresh on every request."],
  ["download", "Download metadata", "Direct download files, resumable through an optional range-aware relay."],
  ["layers", "Quality selection", "360p to 2160p, detected per title. Pick one or ask for best/worst."],
  ["cc", "Subtitles", "Caption files and languages for movies and individual episodes."],
  ["key", "API-key authentication", "X-API-Key or Bearer. Multiple named keys, instant revocation."],
  ["infinity", "Free & unlimited", "No plans, quotas or credits. Every account gets every endpoint."],
];
const SAMPLE_PATH = "/api/v1/search", SAMPLE_PARAMS = { q: "avatar", type: "movies", per_page: 2 };
const SAMPLE_RESP = { success: true, data: [{ subjectId: "2518237873669820192", title: "Example Movie", releaseDate: "2024-05-01", genre: ["Action", "Adventure"], imdbRatingValue: 7.8, detailPath: "example-movie-AbCdEf1234" }], meta: { requestId: "9f3c2a71d0b44e1a", pagination: { page: 1, perPage: 2, hasMore: true, totalCount: 120 } } };

export async function landing(root) {
  const base = location.origin;
  const sn = {
    curl: `curl -s "${base}${SAMPLE_PATH}?q=avatar&type=movies&per_page=2" \\\n  -H "X-API-Key: YOUR_API_KEY"`,
    python: `import requests\n\nr = requests.get("${base}${SAMPLE_PATH}",\n    params={"q": "avatar", "type": "movies", "per_page": 2},\n    headers={"X-API-Key": "YOUR_API_KEY"})\nprint(r.json()["data"])`,
    javascript: `const res = await fetch("${base}${SAMPLE_PATH}?q=avatar&type=movies&per_page=2", {\n  headers: { "X-API-Key": "YOUR_API_KEY" },\n});\nconsole.log((await res.json()).data);`,
  };
  const statsBox = h("div", { class: "stats" });
  const cats = h("div", { class: "cats" });
  root.replaceChildren(nav("home"),
    h("main", {}, h("div", { class: "wrap" }, h("section", { class: "hero" },
      h("div", {}, h("span", { class: "eyebrow glass" }, icon("infinity", 15), "Free API keys · unlimited requests"),
        h("h1", {}, "Movie & TV data, ", h("em", {}, "one clean API.")),
        h("p", { class: "lead" }, "Search titles, read details, list episodes, then fetch stream and download links with the quality you choose, plus subtitles. Sign up, create a key, and start building."),
        h("div", { class: "cta" }, h("a", { class: "btn primary lg", href: session.me ? "#/dashboard" : "#/register" }, "Get started"), h("a", { class: "btn lg", href: "#/docs" }, icon("book", 17), "Explore API")),
        h("div", { class: "trust" }, h("span", {}, icon("shield", 16), "Hashed API keys"), h("span", {}, icon("layers", 16), "360p → 2160p"), h("span", {}, icon("cc", 16), "Subtitles"))),
      h("div", { class: "preview glass" }, h("div", { class: "head" }, h("span", { class: "badge good" }, "GET"), h("span", { class: "mono muted truncate" }, SAMPLE_PATH), h("span", { class: "faint", style: null }, "example")),
        h("div", { class: "body" }, tabbedCode(sn), codeBlock(pretty(SAMPLE_RESP), { lang: "json" }))))),
    h("section", { class: "section", id: "features" }, h("div", { class: "wrap" }, h("header", {}, h("h2", {}, "Everything a movie app needs"), h("p", {}, "Discovery, details, media and subtitles behind one consistent, documented interface.")),
      h("div", { class: "features" }, FEATURES.map(([i, t, d]) => h("div", { class: "card feature" }, h("div", { class: "ic" }, icon(i, 19)), h("h3", {}, t), h("p", {}, d)))))),
    h("section", { class: "section" }, h("div", { class: "wrap split" }, h("div", {}, h("h2", {}, "A response you can rely on"), h("p", { class: "muted" }, "Every endpoint returns the same envelope. Provider data is passed through as-is: if the provider has no stream for a title, you get a clear error, never an invented URL."),
      h("ul", { class: "muted" }, h("li", {}, "Quality, format and size for every file the provider lists"), h("li", {}, "Fresh links on every call; temporary URLs are never cached"), h("li", {}, "Optional relay with HTTP Range for seekable playback and resumable downloads"))),
      h("div", { class: "card" }, h("h3", {}, "Errors are explicit"), codeBlock(pretty({ success: false, error: { code: "quality_unavailable", message: "2160p is not available for this title.", details: { available: ["1080p", "720p", "480p"] } }, meta: { requestId: "9f3c2a71d0b44e1a" } }), { lang: "json" })))),
    h("section", { class: "section" }, h("div", { class: "wrap" }, h("header", {}, h("h2", {}, "How it works"), h("p", {}, "From zero to your first response in about a minute.")),
      h("div", { class: "steps" },
        h("div", { class: "card step" }, h("h3", {}, "Create an account"), h("p", { class: "muted" }, "Register with an email and password, or sign in with GitHub. No payment details, ever.")),
        h("div", { class: "card step" }, h("h3", {}, "Generate an API key"), h("p", { class: "muted" }, "Name your keys, copy them once, revoke or regenerate whenever you like.")),
        h("div", { class: "card step" }, h("h3", {}, "Call the API"), h("p", { class: "muted" }, "Send X-API-Key or a Bearer token. Test requests live in the built-in playground."))))),
    h("section", { class: "section" }, h("div", { class: "wrap" }, h("header", {}, h("h2", {}, "Live platform numbers"), h("p", {}, "Read from the running service, not hand-typed.")), statsBox)),
    h("section", { class: "section" }, h("div", { class: "wrap" }, h("header", {}, h("h2", {}, "Documentation at a glance"), h("p", {}, "Every endpoint documented here exists in the running API.")), cats)),
    h("section", { class: "section" }, h("div", { class: "wrap" }, h("div", { class: "card glass row between", style: null }, h("div", {}, h("h2", {}, "Ready when you are"), h("p", { class: "muted", style: null }, "Free forever, with no usage limits to plan around.")),
      h("a", { class: "btn primary lg", href: session.me ? "#/dashboard" : "#/register" }, "Create your API key"))))),
    footer());
  // real data, filled in asynchronously
  const [stats, cat] = await Promise.allSettled([data("/api/public/stats"), data("/api/docs/catalog")]);
  const s = stats.value;
  const cells = [["Registered developers", s?.users], ["API requests served", s?.requests], ["Requests, last 24 h", s?.requestsLast24h], ["Documented endpoints", s?.endpoints]];
  statsBox.replaceChildren(...cells.map(([l, v]) => h("div", { class: "card stat" }, h("div", { class: "v" }, v == null ? "—" : num(v)), h("div", { class: "l" }, l))));
  if (s) statsBox.after(h("p", { class: "faint" }, "Upstream provider: ", s.upstream, s.requests != null ? ` · request counts cover the last ${s.retentionDays} days of logs` : ""));
  if (cat.value) {
    const c = cat.value;
    cats.replaceChildren(...c.categories.map(k => { const n = c.endpoints.filter(e => e.categories.includes(k.id)).length; return h("a", { class: "cat", href: "#/docs/" + k.id }, h("b", {}, k.name), h("span", {}, `${n} endpoint${n === 1 ? "" : "s"} · ${k.description}`)); }));
  }
}
