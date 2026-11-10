// Runs before first paint so there is no flash. Light is the default; the choice is remembered.
(function () {
  var t = "light";
  try { t = localStorage.getItem("nex-theme") || "light"; } catch (e) {}
  document.documentElement.setAttribute("data-theme", t === "dark" ? "dark" : "light");
})();
