# Hermes Blink Bridge

[![CI](https://github.com/s0xn1ck/hermes-blink-bridge/actions/workflows/ci.yml/badge.svg)](https://github.com/s0xn1ck/hermes-blink-bridge/actions/workflows/ci.yml)

A narrow, self-hosted gateway between Even Realities G2 clients and a user-owned Hermes Agent API. The standalone client is [Hermes Blink App](https://github.com/s0xn1ck/hermes-blink-app).

> **Status: alpha.** The bridge is locally exercised and CI-verified. Keep it behind private HTTPS until hardware testing and abuse controls are complete.

Hermes Blink Bridge is independent and is not affiliated with or endorsed by Even Realities or Nous Research.

## One bridge, two clients

```mermaid
flowchart LR
    subgraph Phone[Even phone app]
        NATIVE[Settings / Add Agent]
        BLINK[Hermes Blink App]
    end

    NATIVE -->|POST /| BRIDGE[Hermes Blink Bridge]
    BLINK -->|Sessions, Runs, SSE, Stop, Approval| BRIDGE
    BRIDGE -->|Loopback only| HERMES[Hermes Agent API]
```

| Client | Bridge surface | Purpose |
|---|---|---|
| Even native Add Agent | `POST /` | OpenAI-style input, bounded synchronous answer |
| Hermes Blink App | `/health`, `/api/sessions`, `/v1/audio/transcriptions`, `/v1/runs/*` | Voice transcription, sessions, streaming, stop and approvals |

Both clients can use the same disposable `BLINK_API_TOKEN`. The broader Hermes `API_SERVER_KEY` remains on the bridge host.

## Trust boundaries

```mermaid
flowchart TB
    INTERNET[Public internet] -. blocked by default .-> PRIVATE[Private HTTPS ingress]
    PHONE[Phone / G2] -->|Disposable token| PRIVATE
    PRIVATE --> BRIDGE[Bridge on 127.0.0.1:8765]
    BRIDGE -->|Server-only key| HERMES[Hermes on loopback]

    subgraph Untrusted
        PHONE
        INTERNET
    end

    subgraph LocalHost[User-owned host]
        BRIDGE
        HERMES
    end
```

The bridge is an adapter, not an arbitrary OpenAI proxy. It does not accept upstream URLs, provider credentials or unrestricted methods from the phone.

## Request flow

```mermaid
sequenceDiagram
    participant C as G2 Client
    participant B as Blink Bridge
    participant H as Hermes API
    C->>B: Bearer-authenticated request
    B->>B: Validate token, route, method and body
    B->>H: Forward through exact allowlist
    H-->>B: Run state or SSE events
    B-->>C: Bounded normalized response
```

## Security controls

- Loopback bind on `127.0.0.1:8765`
- Exact route and method allowlist
- Upstream redirects disabled
- 64 KiB request-body ceiling
- Native Add Agent input ceiling of 8 KiB
- Native display output ceiling of 400 characters
- Approval values restricted to `once` and `deny`
- Bounded connect, read, write and pool timeouts
- No upstream response bodies in public errors
- Dedicated disposable phone token
- Broad Hermes credential never leaves the host

## Configuration

Requirements: Python 3.12 and `uv`.

```bash
uv venv --python 3.12 private_gateway/.venv
uv pip install --python private_gateway/.venv/bin/python \
  -r private_gateway/requirements.txt
mkdir -p "$HOME/.config/hermes-blink"
cp private_gateway/gateway.env.example \
  "$HOME/.config/hermes-blink/gateway.env"
chmod 600 "$HOME/.config/hermes-blink/gateway.env"
```

Set the placeholders in `gateway.env`:

| Variable | Purpose |
|---|---|
| `BLINK_API_TOKEN` | Random disposable credential used by the phone clients |
| `API_SERVER_KEY` | Existing Hermes API credential, server-side only |
| `HERMES_API_BASE_URL` | Loopback Hermes API origin |
| `EVEN_G2_WAIT_SECONDS` | Native Add Agent synchronous wait budget |
| `EVEN_G2_POLL_SECONDS` | Native Add Agent status polling interval |

Run:

```bash
private_gateway/run.sh
```

Private Tailscale ingress example:

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8765
```

Do not use Tailscale Funnel or public ingress until independent rate limiting, revocation and abuse controls are deployed.

## Validation

```bash
uv venv --python 3.12 private_gateway/.venv
uv pip install --python private_gateway/.venv/bin/python \
  -r private_gateway/requirements-dev.txt
private_gateway/.venv/bin/pytest -q private_gateway/tests
private_gateway/.venv/bin/ruff check private_gateway
private_gateway/.venv/bin/bandit -q -r private_gateway \
  -x private_gateway/tests,private_gateway/.venv
private_gateway/.venv/bin/pip-audit --local
```

See [deployment.md](deployment.md) and [SECURITY.md](SECURITY.md).

## License

MIT
