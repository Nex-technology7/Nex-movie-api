// Hash router + bootstrap. Routes: #/ · #/docs[/category] · #/signin · #/register · #/dashboard[/page] · #/admin[/page[/id]]
import { $, api, session, h, errorBox } from "./util.js";
import { landing } from "./landing.js";
import { docs } from "./docs.js";
import { authPage } from "./auth.js";
import { dashboard } from "./dashboard.js";
import { admin } from "./admin.js";
import { nav, footer } from "./shell.js";

const root = $("#app");
const ALIAS = { overview: "dashboard", settings: "dashboard/settings", login: "signin", keys: "dashboard/keys" };

async function boot() {
  try { const j = await api("/api/console/me"); session.me = j.data; session.csrf = j.data.csrf; } catch (e) { session.me = null; }
  window.addEventListener("hashchange", route);
  await route();
}
async function route() {
  const raw = location.hash.replace(/^#\/?/, ""), [pathPart, qs = ""] = raw.split("?"), query = new URLSearchParams(qs);
  let parts = pathPart.split("/").filter(Boolean);
  if (parts[0] && ALIAS[parts[0]]) parts = ALIAS[parts[0]].split("/").concat(parts.slice(1));
  window.scrollTo(0, 0);
  try {
    switch (parts[0]) {
      case "docs": return await docs(root, parts[1]);
      case "signin": case "register":
        if (session.me) { location.hash = "#/dashboard"; return; }
        return await authPage(root, parts[0], query);
      case "dashboard": if (!session.me) { location.hash = "#/signin"; return; } return await dashboard(root, parts[1] || "", query);
      case "admin": if (!session.me) { location.hash = "#/signin"; return; } return await admin(root, parts[1] || "", parts[2]);
      default: return await landing(root);
    }
  } catch (e) { root.replaceChildren(nav(""), h("div", { class: "wrap" }, errorBox(e)), footer()); }
}
boot();
