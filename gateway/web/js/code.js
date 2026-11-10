// Code samples (cURL / Python / JavaScript) and safe JSON/code display (built with DOM nodes, never innerHTML).
import { h, icon, copy } from "./util.js";

export function codeBlock(text, { lang = "" } = {}) {
  const pre = h("pre", { class: "code" }, h("code", {}, lang === "json" ? hlJSON(text) : text));
  return h("div", { class: "codebox" }, h("button", { class: "copy", type: "button", "aria-label": "Copy code", onclick: () => copy(text, "Copied to clipboard") }, icon("copy", 13), "Copy"), pre);
}
function hlJSON(text) {
  const out = []; const re = /("(?:\\.|[^"\\])*")(\s*:)?|(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)|\b(true|false|null)\b|([^"\d\-tfn]+)/g; let m, last = 0;
  while ((m = re.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    if (m[1]) { out.push(h("span", { class: m[2] ? "k" : "s" }, m[1])); if (m[2]) out.push(m[2]); }
    else if (m[3]) out.push(h("span", { class: "n" }, m[3])); else if (m[4]) out.push(h("span", { class: "n" }, m[4])); else out.push(m[0]);
    last = re.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}
export const pretty = v => JSON.stringify(v, null, 2);

const qs = p => Object.entries(p).filter(([, v]) => v !== "" && v != null).map(([k, v]) => `${encodeURIComponent(k)}=${encodeURIComponent(v)}`).join("&");
export function urlFor(base, path, params) { const q = qs(params); return base + path + (q ? "?" + q : ""); }

/** Build the three snippets for one request. `key` is shown as a placeholder unless the caller passes a real one. */
export function snippets(base, path, params, key = "YOUR_API_KEY") {
  const url = urlFor(base, path, params), q = Object.entries(params).filter(([, v]) => v !== "" && v != null);
  const py = `import requests\n\nresp = requests.get(\n    "${base}${path}",\n    params={${q.map(([k, v]) => `"${k}": ${typeof v === "number" || /^\d+$/.test(String(v)) && k !== "subject_id" ? Number(v) : JSON.stringify(String(v))}`).join(", ")}},\n    headers={"X-API-Key": "${key}"},\n    timeout=30,\n)\nresp.raise_for_status()\nprint(resp.json()["data"])`;
  const js = `const params = new URLSearchParams(${JSON.stringify(Object.fromEntries(q.map(([k, v]) => [k, String(v)])))});\nconst res = await fetch(\`${base}${path}?\${params}\`, {\n  headers: { "X-API-Key": "${key}" },\n});\nif (!res.ok) throw new Error((await res.json()).error.message);\nconst { data } = await res.json();\nconsole.log(data);`;
  return { curl: `curl -s "${url}" \\\n  -H "X-API-Key: ${key}"`, python: py, javascript: js };
}
export function tabbedCode(sn, { initial = "curl", onchange } = {}) {
  const names = [["curl", "cURL"], ["python", "Python"], ["javascript", "JavaScript"]];
  const host = h("div", {}), tabs = h("div", { class: "tabs", role: "tablist" });
  const show = k => { [...tabs.children].forEach(b => b.classList.toggle("on", b.dataset.k === k)); host.replaceChildren(codeBlock(sn[k])); onchange && onchange(k); };
  names.forEach(([k, l]) => tabs.append(h("button", { type: "button", role: "tab", "data-k": k, onclick: () => show(k) }, l)));
  show(initial); return h("div", {}, h("div", { class: "row" }, tabs), h("div", { style: null }, host));
}
