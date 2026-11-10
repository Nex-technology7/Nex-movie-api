import { h, icon, api, data, session, toast } from "./util.js";
import { nav, footer } from "./shell.js";

const ERR = { github_not_configured: "GitHub sign-in is not configured on this deployment. Use email and password.", database_not_configured: "This deployment has no database yet, so accounts are unavailable.",
  state_mismatch: "Sign-in could not be verified. Please try again.", state_invalid: "That sign-in attempt expired. Please try again.", access_denied: "Sign-in was cancelled.", account_suspended: "This account is suspended.", too_many_attempts: "Too many attempts. Wait a moment." };

export async function authPage(root, mode, query) {
  const reg = mode === "register";
  let st = null; try { st = await data("/api/status"); } catch (e) { /* offline */ }
  const msg = h("div", { role: "alert" }), btn = h("button", { class: "btn primary lg", type: "submit", style: null }, reg ? "Create account" : "Sign in");
  if (query.get("error")) msg.replaceChildren(h("div", { class: "notice bad" }, ERR[query.get("error")] || "Sign-in failed."));
  if (st && !st.features.database) msg.replaceChildren(h("div", { class: "notice warn" }, st.setup));
  const email = h("input", { id: "email", type: "email", autocomplete: "email", required: true, maxlength: 254, placeholder: "you@example.com" });
  const pass = h("input", { id: "pw", type: "password", autocomplete: reg ? "new-password" : "current-password", required: true, maxlength: 200, minlength: reg ? 10 : null });
  const name = h("input", { id: "nm", type: "text", autocomplete: "name", maxlength: 60, placeholder: "Optional" });
  const form = h("form", { onsubmit: async ev => {
    ev.preventDefault(); btn.disabled = true; msg.replaceChildren();
    try { await api(reg ? "/auth/register" : "/auth/login", { method: "POST", body: reg ? { email: email.value, password: pass.value, name: name.value || null } : { email: email.value, password: pass.value } }); location.hash = "#/dashboard"; location.reload(); }
    catch (e) { msg.replaceChildren(h("div", { class: "notice bad" }, e.message + (e.details?.length ? " " + e.details.join(" ") : ""))); btn.disabled = false; }
  } },
    reg && h("div", { class: "field" }, h("label", { for: "nm" }, "Name"), name), h("div", { class: "field" }, h("label", { for: "email" }, "Email"), email),
    h("div", { class: "field" }, h("label", { for: "pw" }, "Password"), pass, reg && h("div", { class: "hint" }, "At least 10 characters. No email verification is needed.")), btn);
  const gh = st?.features.githubSignIn && h("div", {}, h("a", { class: "btn lg", href: "/auth/github/login", style: null }, icon("terminal", 17), "Continue with GitHub"), h("div", { class: "divider" }, "or"));
  root.replaceChildren(nav(""), h("div", { class: "wrap authwrap" }, h("div", { class: "authcard glass" },
    h("h2", {}, reg ? "Create your free account" : "Welcome back"), h("p", { class: "muted" }, reg ? "Free forever. Unlimited API usage. No card needed." : "Sign in to manage your API keys."),
    msg, gh, form, h("p", { class: "muted", style: null }, reg ? "Already registered? " : "New here? ", h("a", { href: reg ? "#/signin" : "#/register" }, reg ? "Sign in" : "Create an account")),
    !reg && h("p", { class: "hint" }, "Forgot your password? There is no e-mail reset: sign in with GitHub, or ask the site administrator for a temporary password."))), footer());
}
