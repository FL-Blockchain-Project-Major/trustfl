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

Optional on the Dashboard:
- `NEXT_PUBLIC_OIDC_ENABLED=true` — Enables the "Sign in with Google" button on `/login`
