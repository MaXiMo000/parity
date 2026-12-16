# Security

## Reporting a problem

Please report vulnerabilities privately through GitHub:
[open a private security advisory](https://github.com/MaXiMo000/parity/security/advisories/new).
Don't open a public issue for a security problem.

## Protections

- **Outbound requests:** every schema fetch and proxied request resolves
  the target, refuses any non-public address, and connects to the checked
  IP (no DNS rebinding). Redirects are re-checked, and credentials are
  dropped when a redirect changes host. Responses are time- and
  size-bounded.
- **Accounts and data:** GitHub sign-in with per-user workspaces (another
  user's workspace is indistinguishable from a missing one), CSRF tokens on
  every mutating route, rate limits, and request body size caps.
- **Secrets:** stored credentials are encrypted at rest and never returned
  by the API; sensitive headers are redacted before history is stored.
- **Public demo:** anonymous visitors are read-only, can only reach the two
  demo APIs, and nothing they send is stored.
