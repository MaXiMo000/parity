# Deploying parity

`render.yaml` deploys the public, read-only demo on Render's free plans:

- `parity-db`: managed Postgres.
- `parity-backend`: the FastAPI service, with `PARITY_DEMO=1`. Its build
  runs `alembic upgrade head`, and on boot it creates the demo user and the
  two demo workspaces (Swagger Petstore over OpenAPI, Countries over
  GraphQL) from the specs bundled in `backend/app/demo_specs/`.
- `parity-frontend`: the Vite build as a static site.

The demo needs no GitHub app, no stored secrets of yours, and no cookies:
visitors are anonymous, can only send GET (REST) or POST (GraphQL) requests
to the two APIs' own origins, and nothing they send is stored.

## 1. Deploy the blueprint

In the Render dashboard: **New +** → **Blueprint**, pointed at this repo.
`SESSION_SECRET_KEY` is generated for you.

## 2. Set the two URLs Render assigned

Each service gets its `onrender.com` URL on the first deploy. Set these in
each service's **Environment** tab (no trailing slash), then redeploy both:

| Service | Variable | Value |
|---|---|---|
| `parity-backend` | `FRONTEND_ORIGIN` | `https://<parity-frontend URL>`, matched exactly for CORS |
| `parity-frontend` | `VITE_API_BASE_URL` | `https://<parity-backend URL>`, baked into the build |

`VITE_API_BASE_URL` is read at build time, so the frontend needs a fresh
build after it changes, not just a restart.

## 3. Check it

1. Open the `parity-frontend` URL: the Petstore graph loads with a
   "Live demo · read-only" badge. A CORS error in the console means
   `FRONTEND_ORIGIN` does not exactly match the frontend URL.
2. Click a node and press **Send**: the response comes back with a
   `matched`, `violated` or `unverified` verdict.
3. Switch to "Countries" and send a field's starter query.

## Optional: GitHub sign-in on the same instance

Signed-in users get their own workspaces, history and encrypted
credentials. Register a GitHub OAuth App (see `github-oauth.md`) with the
callback `https://<parity-backend URL>/api/auth/github/callback`, then set
on `parity-backend`:

| Variable | Value |
|---|---|
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | from the OAuth app |
| `GITHUB_CALLBACK_URL` | the callback URL above |
| `FERNET_KEY` | `python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'` |

In demo mode these are all-or-nothing: setting some but not all of them
stops the backend at boot. The demo UI has no sign-in button; sign in at
`https://<parity-backend URL>/api/auth/github/login`. Rotating `FERNET_KEY`
makes every stored credential unreadable, so generate it once and keep it.

The session cookie is cross-site on a split-origin deploy (`SameSite=None`),
and browsers that block third-party cookies (Safari by default) will not
keep a GitHub session. Serving frontend and backend under one site (a
custom domain for both) avoids that; the anonymous demo is unaffected.

## Free-tier notes

- The free web service sleeps when idle, so the first request after a
  while is a slow cold start.
- Render expires free Postgres databases after a limited period. The demo
  keeps no data of its own: point `DATABASE_URL` at a new database and
  redeploy, and it recreates its workspaces at boot.
