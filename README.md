# parity

An API client that checks every response against the API's own contract.
Point it at an OpenAPI spec or a GraphQL endpoint, send real requests, and
each response is checked live against what the schema promised for it.
The whole API is drawn as a 3D map: a node turns green when the reality
matched the contract and red when it didn't.

**Live demo:** _link added once the Render service is up_ (read-only, no
sign-in: Swagger Petstore over OpenAPI and Countries over GraphQL).

![The Petstore demo: matched calls in green, and a violation found in the live public API, where item 15 of GET /pet/findByStatus?status=sold is missing the required photoUrls field](docs/demo.jpg)

*Above: the public Swagger Petstore, checked live. `GET /pet/findByStatus?status=sold`
returned a pet without `photoUrls`, a field its own schema marks as required.*

## What it checks

API clients let you browse a schema and send requests, but never compare
the two. parity does, on every request:

**REST (OpenAPI 3.0 and 3.1)**
- The status code must be declared: the exact code, its range (`4XX`), or
  `default`. An undeclared status is a violation.
- The body is validated with JSON Schema against the schema declared for
  *that* status and *that* media type, so a 404 is checked against its
  error schema and a 201 is never checked against the 200 schema.
- OpenAPI 3.0 `nullable: true` (which JSON Schema ignores) is honored; 3.1
  `type: [..., "null"]` works as JSON Schema.
- A `Content-Type` the operation doesn't declare is a violation; a declared
  non-JSON body (XML, say) is reported as unverified rather than as bad JSON.

**GraphQL**
- The response is walked along the request's own selection set, at every
  depth: non-null fields must not be null, lists must be lists, built-in
  scalars and enum values must be valid, objects must be objects.
- Aliases, fragments, `@skip`/`@include` and `__typename` (for interfaces
  and unions) are followed.
- GraphQL errors are part of the protocol: a partial response whose nulls
  sit only where the schema allows them still matches, with the errors
  reported.

Each check ends as `matched`, `violated`, `unverified_no_schema` (nothing
checkable, e.g. a non-JSON body) or `unverified_no_match` (the request
matched no operation, or went to a host other than the workspace's own).

## How it works

1. **Load a schema.** An OpenAPI URL (JSON or YAML) or a GraphQL endpoint
   (introspected). Each operation or root field becomes a node.
2. **Send a request.** Build it by hand or paste a `curl` command; GraphQL
   fields come with a starter query that validates against the schema. The
   backend sends it through its SSRF-safe proxy to the real API.
3. **Check it.** The response is matched to its node (method + path
   template for REST, operation + first field for GraphQL, and always the
   workspace's own host) and checked against the contract.
4. **Keep the record.** Signed-in users get a per-node history: has this
   endpoint ever broken its own contract?

## How the proxy keeps it safe

Every outbound call (schema fetches and proxied requests) goes through one
guard in `backend/app/proxy/ssrf_guard.py`:

- **Resolve, then pin.** The hostname is resolved once; if *any* address
  is not globally routable (private, loopback, link-local, CGNAT, reserved),
  multicast, 6to4 or NAT64, the call is refused. The connection then goes
  to the checked IP, with the original hostname kept for `Host` and TLS
  SNI, so DNS rebinding cannot swap the target after the check.
- **One redirect, re-checked.** A redirect is followed at most once and its
  target goes through the same check; credentials and the body are dropped
  when it changes host.
- **Bounded.** A wall-clock timeout (a slow-drip response cannot stretch
  it), a cap on response size counted as bytes arrive, and a cap on request
  body size.
- **Secrets stay secret.** Per-workspace credentials are encrypted at rest
  (Fernet) and never returned; sensitive headers are redacted before
  history is stored.
- **Abuse limits.** Sending is rate limited per user or visitor, and in
  the demo also across all visitors together. Mutating routes require a
  CSRF token.
- **The demo is narrower still.** Anonymous visitors can only send GET
  (REST) or POST (GraphQL) to the demo APIs' own origins (redirects are
  not followed), cannot create workspaces or store credentials, and
  nothing they send is stored.

## Run it locally

Needs Python 3.11+, Node 20.19+ (or 22), and Docker (or any local Postgres).

```bash
cd backend
docker compose up -d                       # Postgres on 127.0.0.1:5441
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
export DATABASE_URL="postgresql+psycopg://parity:parity@127.0.0.1:5441/parity"
.venv/bin/alembic upgrade head
PARITY_DEMO=1 .venv/bin/uvicorn app.main:app --port 8123
```

```bash
cd frontend
npm install
npm run dev                                # http://localhost:5173
```

`PARITY_DEMO=1` runs the read-only demo with no other settings. For your
own workspaces, set up GitHub sign-in instead ([docs/github-oauth.md](docs/github-oauth.md));
every setting is listed in [`backend/.env.example`](backend/.env.example).

### Configuration

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Postgres URL; `postgres://` and `postgresql://` URLs are accepted |
| `PARITY_DEMO` | `1` for the public read-only demo |
| `PARITY_ENV` | `production` for secure cross-site cookies (requires `SESSION_SECRET_KEY`) |
| `SESSION_SECRET_KEY` | Signs the session cookie |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `GITHUB_CALLBACK_URL` | GitHub sign-in (optional in demo mode, all or none) |
| `FERNET_KEY` | Encrypts stored credentials (required with GitHub sign-in) |
| `FRONTEND_ORIGIN` | The frontend's exact origin, for CORS |
| `VITE_API_BASE_URL` | Frontend build only: the backend origin for a split-origin deploy |

## Tests

```bash
cd backend && .venv/bin/python -m pytest -q   # needs DATABASE_URL pointing at a disposable Postgres
cd frontend && npm test
```

The backend suite (236 tests) covers the contract checks case by case, the
SSRF guard against hostile targets, CSRF, rate limits (per visitor and
demo-wide), demo restrictions and boot checks. CI runs both suites and the
frontend build on every pull request and every push to `main`.

## Deploy

[`render.yaml`](render.yaml) deploys the demo on Render's free plans: a
Postgres database, the backend and the static frontend. After the first
deploy, set the two URLs Render assigned; see [docs/deploy.md](docs/deploy.md).

## Limits

- No schema, no check: contracts are not inferred from traffic.
- GraphQL checks cover the executed operation's first root field (the node
  the request matched); subscriptions are not supported.
- Only JSON bodies are validated; other declared media types are reported
  as unverified. External `$ref`s (other files or URLs) are not followed.
- OpenAPI 3.0 keywords other than `nullable` are validated as JSON Schema
  2020-12 (for example, boolean `exclusiveMinimum` is not translated).
- HTTP request/response only: no WebSockets, webhooks or gRPC.
- Workspaces are single-user; there is no team sharing.
- On a split-origin deploy, browsers that block third-party cookies
  (Safari by default) won't keep a GitHub session; the anonymous demo is
  unaffected.

## Project layout

```
backend/
  app/
    main.py            app setup, boot checks, middleware
    demo.py            the public read-only demo
    demo_specs/        bundled Petstore and Countries schemas
    auth/              session user, CSRF, GitHub OAuth
    routes/            HTTP routes: auth, workspaces, requests, curl parsing
    schema/            OpenAPI and GraphQL ingestion, starter queries
    drift/             contract checks (rest.py, graphql.py)
    proxy/             SSRF guard, outbound client, curl parser
    matching.py        request-to-node matching
    edges.py, graphql_edges.py   graph edges for the 3D map
    models.py, db.py, schemas.py, crypto.py, redact.py, ratelimit.py, body_limit.py
  alembic/             database migrations
  tests/
frontend/
  src/
    App.tsx, api.ts    app shell and backend client
    components/        request builder, detail, history and credential panels
    scene/             the 3D graph (React Three Fiber) and its force layout
    lib/               node labels, sizes, status colors
docs/                  deploy and GitHub sign-in guides
render.yaml            Render blueprint for the demo
```

## Stack

FastAPI, SQLAlchemy 2 + Alembic, Postgres, httpx, `openapi-spec-validator`
and `jsonschema`, `graphql-core`, `cryptography` (Fernet), slowapi. Vite,
React, TypeScript, React Three Fiber / three.js, d3-force-3d.

## Security

See [SECURITY.md](SECURITY.md) to report a problem.

## License

MIT, see [LICENSE](LICENSE).
