# GitHub OAuth setup (sign-in)
GitHub is the only sign-in provider. The flow is the standard OAuth **authorization-code** flow, run entirely on the server.

1. GitHub → **Settings → Developer settings → OAuth Apps → New OAuth App**.
2. Fill in:
   - **Application name:** Nex Movie API
   - **Homepage URL:** your public base URL, e.g. `https://nex-movie-api.onrender.com` (or your custom domain)
   - **Authorization callback URL:** `<base URL>/auth/github/callback` — exactly, e.g. `https://nex-movie-api.onrender.com/auth/github/callback`
3. Create the app, then **Generate a new client secret**. Copy it immediately.
4. Set on your host (Render → Environment): `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` (secret; server-side only, never in the frontend), and the **first administrator**:
   `ADMIN_GITHUB_IDS=<your numeric GitHub id>`. Find it with `curl https://api.github.com/users/<your-login>` → `"id"`. (`ADMIN_GITHUB_LOGINS` also works but logins can be renamed and re-claimed by someone else; the numeric id cannot.)
5. Base URL: on Render it is taken automatically from `RENDER_EXTERNAL_URL`. For a custom domain (or any other host) set `PUBLIC_BASE_URL` to it — it must match the homepage/callback you registered.
6. Redeploy, open the site → **Sign in** → **Continue with GitHub**. The account whose id is in `ADMIN_GITHUB_IDS` sees the Admin menu.

**Local development:** GitHub allows one callback URL per OAuth App, so create a second app with callback `http://localhost:8000/auth/github/callback`, and run with `PUBLIC_BASE_URL=http://localhost:8000`, `APP_ENV=development`, `SQLITE_PATH=./dev.db`.

**Scopes requested:** `read:user user:email` — public profile and verified emails only; no repository access. The access token is used for two read calls and discarded (never stored).
**Bootstrap alternative:** after someone has signed in once, `python scripts/grant_admin.py <github-login-or-id>` stores the admin role in the database (use `--revoke` to remove).
**Account linking:** Settings → *Link another GitHub account* adds a second GitHub identity to the same user. Accounts are never merged automatically and an identity can belong to only one user.
**Troubleshooting:** `redirect_uri_mismatch` → callback URL differs from `PUBLIC_BASE_URL` + `/auth/github/callback`. "Sign-in is not available" → one of `DATABASE_URL`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, base URL is missing (the page says which).
