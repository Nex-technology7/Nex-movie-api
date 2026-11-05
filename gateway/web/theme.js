/* Loaded synchronously from <head> (no inline scripts: strict CSP) so the theme is applied before first paint. */
(function () {
  var KEY = "nex-theme", root = document.documentElement;
  function stored() { try { return localStorage.getItem(KEY); } catch (e) { return null; } }
  function system() { return window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light"; }
  function apply(t) { root.setAttribute("data-theme", t); var m = document.querySelector('meta[name="theme-color"]'); if (m) m.setAttribute("content", t === "dark" ? "#0b0b0d" : "#f5f5f7"); }
  window.NexTheme = {
    get: function () { return root.getAttribute("data-theme") || system(); },
    mode: function () { return stored() || "system"; },
    set: function (t) { try { if (t === "system") localStorage.removeItem(KEY); else localStorage.setItem(KEY, t); } catch (e) {} apply(t === "system" ? system() : t); },
    toggle: function () { var n = this.get() === "dark" ? "light" : "dark"; this.set(n); return n; }
  };
  apply(stored() || system());
  if (window.matchMedia) matchMedia("(prefers-color-scheme: dark)").addEventListener("change", function () { if (!stored()) apply(system()); });
})();
