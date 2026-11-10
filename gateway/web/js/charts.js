// Dependency-free SVG charts. Every chart is drawn from the series it is given (real data from the API); no placeholder values.
import { h, svg, num } from "./util.js";

const nice = max => { if (max <= 4) return 4; const p = Math.pow(10, Math.floor(Math.log10(max))); const m = max / p; return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 5 ? 5 : 10) * p; };

/** Area/line chart. series: [{name,color,values}], labels: x labels (dates). */
export function lineChart(labels, series, { height = 220 } = {}) {
  const W = 640, H = height, L = 40, R = 10, T = 12, B = 26, n = labels.length;
  const top = nice(Math.max(1, ...series.flatMap(s => s.values)));
  const x = i => L + (n <= 1 ? (W - L - R) / 2 : (i * (W - L - R)) / (n - 1)), y = v => T + (H - T - B) * (1 - v / top);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Requests over time" });
  const grid = svg("g", { class: "grid" });
  for (let i = 0; i <= 4; i++) {
    const v = (top / 4) * i, yy = y(v);
    grid.append(svg("line", { x1: L, x2: W - R, y1: yy, y2: yy }), Object.assign(svg("text", { x: L - 6, y: yy + 4, "text-anchor": "end" }), { textContent: num(Math.round(v)) }));
  }
  root.append(grid);
  const every = Math.max(1, Math.ceil(n / 7));
  labels.forEach((l, i) => { if (i % every === 0 || i === n - 1) root.append(Object.assign(svg("text", { x: x(i), y: H - 7, "text-anchor": i === 0 ? "start" : i === n - 1 ? "end" : "middle" }), { textContent: l.slice(5) })); });
  const defs = svg("defs");
  series.forEach((s, k) => {
    const pts = s.values.map((v, i) => [x(i), y(v)]);
    if (!pts.length) return;
    const line = pts.map((p, i) => (i ? "L" : "M") + p[0].toFixed(1) + " " + p[1].toFixed(1)).join(" ");
    if (k === 0) {
      const id = "ga" + Math.random().toString(36).slice(2, 7);
      defs.append(svg("linearGradient", { id, x1: 0, y1: 0, x2: 0, y2: 1 }, svg("stop", { offset: "0", "stop-color": s.color, "stop-opacity": ".28" }), svg("stop", { offset: "1", "stop-color": s.color, "stop-opacity": "0" })));
      root.append(defs, svg("path", { d: `${line} L${pts.at(-1)[0]} ${H - B} L${pts[0][0]} ${H - B} Z`, fill: `url(#${id})` }));
    }
    root.append(svg("path", { d: line, fill: "none", stroke: s.color, "stroke-width": 2.2, "stroke-linejoin": "round", "stroke-linecap": "round" }));
    pts.forEach((p, i) => { const c = svg("circle", { cx: p[0], cy: p[1], r: n > 45 ? 0 : 3, fill: s.color }); c.append(Object.assign(svg("title"), { textContent: `${labels[i]} · ${s.name}: ${num(s.values[i])}` })); root.append(c); });
  });
  return h("div", {}, h("div", { class: "legend" }, series.map(s => h("span", {}, h("i", { class: "dot", style: null }, ""), s.name)).map((el, i) => { el.firstChild.style.background = series[i].color; return el; })), root);
}

/** Horizontal bar list. rows: [{label, value, right?, err?}] */
export function barList(rows, { max } = {}) {
  const top = max || Math.max(1, ...rows.map(r => r.value));
  return h("div", { class: "bars" }, rows.map(r => {
    const f = h("div", { class: "fill" + (r.err ? " err" : "") });
    f.style.setProperty("--w", Math.max(2, (r.value / top) * 100) + "%");
    return h("div", { class: "bar" }, h("span", { class: "truncate", title: r.label }, r.label), h("div", { class: "track" }, f), h("span", { class: "mono right nowrap" }, r.right ?? num(r.value)));
  }));
}

/** Donut: parts [{label,value,color}] */
export function donut(parts) {
  const total = parts.reduce((a, p) => a + p.value, 0), R = 52, C = 2 * Math.PI * R;
  const root = svg("svg", { viewBox: "0 0 140 140", width: 140, height: 140, role: "img", "aria-label": "Share by category" });
  root.append(svg("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: "var(--p-100)", "stroke-width": 16 }));
  let off = 0;
  if (total) parts.forEach(p => { const len = (p.value / total) * C; root.append(svg("circle", { cx: 70, cy: 70, r: R, fill: "none", stroke: p.color, "stroke-width": 16, "stroke-dasharray": `${len} ${C - len}`, "stroke-dashoffset": -off, transform: "rotate(-90 70 70)" })); off += len; });
  return h("div", { class: "row" }, root, h("div", {}, parts.map(p => { const i = h("i", {}); i.style.cssText = ""; i.style.background = p.color; return h("div", { class: "legend" }, h("span", {}, Object.assign(i, { className: "dotkey" }), `${p.label} · ${num(p.value)}`)); })));
}
export const PALETTE = ["#6d3df2", "#a283ff", "#c3b0ff", "#4723ab", "#e08ab8", "#7ec6a8", "#f0b455", "#8e89a6"];
