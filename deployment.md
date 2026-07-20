# Private deployment

This gateway is designed for a user-owned Hermes API and private HTTPS ingress. It is not a public multi-tenant relay.

## 1. Hermes API

Keep Hermes bound to loopback, normally:

```text
http://127.0.0.1:8642
```

Enable API authentication and retain the broad `API_SERVER_KEY` only on the gateway host.

## 2. Gateway environment

```bash
mkdir -p "$HOME/.config/hermes-blink"
cp private_gateway/gateway.env.example "$HOME/.config/hermes-blink/gateway.env"
chmod 600 "$HOME/.config/hermes-blink/gateway.env"
```

Replace both placeholder tokens. `BLINK_API_TOKEN` should be random, disposable and distinct from `API_SERVER_KEY`.

## 3. Python environment

```bash
uv venv --python 3.12 private_gateway/.venv
uv pip install --python private_gateway/.venv/bin/python -r private_gateway/requirements.txt
```

Run locally:

```bash
private_gateway/run.sh
```

The process binds only to `127.0.0.1:8765`.

## 4. Private HTTPS ingress

Tailscale Serve example:

```bash
tailscale serve --bg --https=8443 http://127.0.0.1:8765
```

Use the resulting private `https://<device>.<tailnet>.ts.net:8443` URL in both:

- Even App `Settings -> Add Agent`
- Hermes Blink setup

The phone must be connected to the same tailnet. Do not use Tailscale Funnel unless you deliberately want public internet exposure and add an independent rate limit and abuse review.

## 5. Native Add Agent

```text
Name: Hermes
URL: https://<private-gateway-origin>
Token: <BLINK_API_TOKEN>
```

The native client calls `POST /`.

## 6. Hermes Blink package

For a fixed-origin package:

```bash
npm ci
npm test -- --run
npm run build
HERMES_BLINK_API_ORIGIN=https://<private-gateway-origin> npm run pack:user
```

The `.ehpk` is generated locally and ignored by git. Inspect the exact artifact before uploading it to Even Hub.

## 7. Verification

With the token loaded into your shell without printing it:

```bash
curl --fail -H "Authorization: Bearer $BLINK_API_TOKEN" https://<private-gateway-origin>/health
```

Expected upstream identity:

```json
{"status":"ok","platform":"hermes-agent"}
```

Test both clients against the same origin and token. The native surface should answer a short voice request; Hermes Blink should list sessions and stream a run.
