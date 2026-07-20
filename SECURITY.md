# Security Policy

## Supported version

Only the latest commit on `main` is supported during private testing.

## Reporting

Use GitHub private vulnerability reporting. Do not open public issues containing credentials, private endpoints, prompts, responses, exploit payloads or personal data.

## Security model

- Hermes remains bound to loopback and is reached only through a separate narrow bridge.
- The public bridge accepts a dedicated, revocable `BLINK_API_TOKEN`; the broad Hermes key stays on the bridge host.
- The Hermes upstream origin is constrained to loopback.
- Public methods and paths use an exact allowlist.
- Arbitrary upstream URLs, redirects, forwarding headers and approval values are rejected.
- Production ingress must use HTTPS and should remain private through a tailnet or equivalent access layer.
- Request and output sizes are bounded; streams use finite timeouts.

The bridge is not designed as a public multi-tenant relay. If exposed to the public internet, add independent rate limiting, abuse controls, monitoring and a separate threat review.
