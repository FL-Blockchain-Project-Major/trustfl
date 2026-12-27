# Google OIDC Setup Runbook

## 1. Google Cloud Console Configuration
1. Open **APIs & Services -> Credentials** in your Google Cloud project.
2. Create or edit an **OAuth 2.0 Client ID** (Web application).
3. Add the exact authorized redirect URI:
   - Local development: `http://localhost:8000/auth/oidc/callback`
   - Production: `https://<your-api-domain>/auth/oidc/callback`

## 2. Required Environment Variables
Set these on the API service (never commit secrets to Git):
- `OIDC_CLIENT_ID` — Google OAuth 2.0 Client ID
- `OIDC_CLIENT_SECRET` — Google OAuth 2.0 Client Secret
- `OIDC_REDIRECT_URI` — Exact callback URL registered in Google Console
- `OIDC_SESSION_SECRET` — Random 32+ byte secret for HMAC-signing OIDC cookies
- `OIDC_ADMIN_EMAILS` — Comma-separated list of admin email addresses
- `OIDC_READ_EMAILS` — Comma-separated list of read-only viewer email addresses

## 3. Dashboard sign-in ("Sign in with Google")
The API runs the Google flow; the dashboard only starts it and then asks the API whether the session is valid.

On the API service:
- `OIDC_POST_LOGIN_URL` — Where the API sends the browser after a successful login, for example `http://localhost:3000/rounds`. It is a fixed, operator-set absolute `http(s)` URL; a value that is not one is ignored (the callback then returns JSON). It is never taken from the request.

On the dashboard service (runtime variable, no rebuild needed):
- `OIDC_LOGIN_URL` — Browser-reachable API login URL, for example `http://localhost:8000/auth/oidc/login`. When empty, the "Sign in with Google" button is hidden.
- `INTERNAL_API_URL` — Already set in Compose; the dashboard uses it to call `GET /auth/oidc/session` server-to-server.

`docker-compose.yml` passes all of these through from your shell, so set them in `~/trustfl-secrets/trustfl.env` and run `bash scripts/up.sh` (or `docker compose up -d api dashboard` after sourcing the file).

How it behaves:
- Google users are admitted by the same email lists: `OIDC_ADMIN_EMAILS` and `OIDC_READ_EMAILS`. Anyone else gets a 403 from the API.
- The dashboard serves Google users through its read-only proxy (read key, `GET` only). Roles are enforced by the API for direct API calls.
- Sign-out: every page except `/login` has a "Sign out" button in the top bar. It calls `DELETE /api/dashboard/session`, which revokes the session at the API and clears the cookies, then returns to `/login`. It does not sign you out of your Google account.
- The session cookie is host-only. The dashboard and API must be reachable under the same hostname, for example `localhost` on two ports, or one domain with path routing behind a reverse proxy. Separate subdomains need a parent-domain cookie, which is not implemented.
- The key-based login (`DASHBOARD_ACCESS_KEY`) keeps working next to it.

## 4. Quick check
1. Open the dashboard `/login`; the Google button should be visible.
2. Sign in with an email from `OIDC_ADMIN_EMAILS`; you should land on `/rounds` with data.
3. An email in neither list should see `Email is not authorized for TrustFL`.
