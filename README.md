# Hermes Blink Bridge

A narrow, self-hosted bridge between Even Realities G2 clients and a user-owned Hermes Agent API.

This repository contains the backend only. The standalone G2 client lives in `s0xn1ck/hermes-blink-app`.

Hermes Blink Bridge is an independent, unofficial project. It is not affiliated with or endorsed by Even Realities or Nous Research.

## One backend, two clients

| Client | Public bridge surface | Purpose |
|---|---|---|
| Even App `Settings -> Add Agent` | `POST /` | Native voice-to-text and concise synchronous answers |
| Hermes Blink app | `/health`, `/api/sessions`, `/v1/runs/...` | Sessions, streaming, stop and one-time approvals |

Both surfaces map to the same loopback-only Hermes API. The broad Hermes API credential remains on the bridge host. Phones receive only a separate disposable `BLINK_API_TOKEN`.

## Security boundary

- Hermes upstream must be plain HTTP on a loopback address.
- Upstream redirects are disabled.
- Proxy methods and normalized paths use an exact allowlist.
- Request bodies are capped at 64 KiB.
- Native Add Agent input is capped at 8 KiB and output at 400 characters.
- Approval values are restricted to `once` and `deny`.
- Streaming connections have bounded connect/read/write timeouts.
- Errors do not return upstream bodies.
- The process binds to `127.0.0.1:8765`; production ingress must use private HTTPS.

## Setup

Requirements: Python 3.12 and `uv`.

```bash
uv venv --python 3.12 private_gateway/.venv
uv pip install --python private_gateway/.venv/bin/python -r private_gateway/requirements.txt
mkdir -p "$HOME/.config/hermes-blink"
cp private_gateway/gateway.env.example "$HOME/.config/hermes-blink/gateway.env"
chmod 600 "$HOME/.config/hermes-blink/gateway.env"
```

Replace the placeholder credentials, then run:

```bash
private_gateway/run.sh
```

For private Tailscale ingress:

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8765
```

Do not use Tailscale Funnel unless you intentionally want public internet exposure and have added independent abuse controls.

## Test

```bash
uv venv --python 3.12 private_gateway/.venv
uv pip install --python private_gateway/.venv/bin/python -r private_gateway/requirements-dev.txt
private_gateway/.venv/bin/pytest -q private_gateway/tests
private_gateway/.venv/bin/ruff check private_gateway
private_gateway/.venv/bin/bandit -q -r private_gateway -x private_gateway/tests,private_gateway/.venv
private_gateway/.venv/bin/pip-audit --local
```

See [`deployment.md`](deployment.md) and [`SECURITY.md`](SECURITY.md).
