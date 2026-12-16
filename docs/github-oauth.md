# GitHub sign-in for local development

Signing in needs a GitHub OAuth App registered under your own account.

## 1. Register the app

1. Go to <https://github.com/settings/developers> → **OAuth Apps** → **New OAuth App**.
2. **Application name**: `parity (dev)` (anything you like — it's only shown on GitHub's consent screen).
3. **Homepage URL**: `http://localhost:5173`
4. **Authorization callback URL**: `http://localhost:8123/api/auth/github/callback`
   — this must match `GITHUB_CALLBACK_URL` below *exactly*, including the port.
5. Click **Register application**.
6. Copy the **Client ID**.
7. Click **Generate a new client secret**, copy it immediately (GitHub only shows it once).

## 2. Set the environment variables

Before starting the backend, export these (or add them to however you already set `DATABASE_URL`):

```bash
export GITHUB_CLIENT_ID="<client id from step 1>"
export GITHUB_CLIENT_SECRET="<client secret from step 1>"
export GITHUB_CALLBACK_URL="http://localhost:8123/api/auth/github/callback"
export SESSION_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
export FRONTEND_ORIGIN="http://localhost:5173"
```

`SESSION_SECRET_KEY` signs the session cookie; generate a random one (the
command above does) and never use the built-in development default
outside local dev.

## 3. Run it and sign in

```bash
cd backend && docker compose up -d
DATABASE_URL="postgresql+psycopg://parity:parity@127.0.0.1:5441/parity" .venv/bin/alembic upgrade head
DATABASE_URL="postgresql+psycopg://parity:parity@127.0.0.1:5441/parity" .venv/bin/uvicorn app.main:app --port 8123

cd frontend && npm run dev
```

Open `http://localhost:5173`, click **Sign in with GitHub**, approve the
consent screen, and you land back in the app with your GitHub username in
the top bar.

## Generating a FERNET_KEY (encrypted credential storage)

```bash
export FERNET_KEY="$(python3 -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())')"
```

It is required at boot (except in demo mode without GitHub sign-in); there
is no default. Rotating it makes every credential stored under the old key
unreadable, so generate it once and keep it.
