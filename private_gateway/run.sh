#!/bin/zsh
set -euo pipefail
ENV_FILE="$HOME/.config/hermes-blink/gateway.env"
SCRIPT_DIR=${0:A:h}
PROJECT_ROOT=${SCRIPT_DIR:h}
if [[ ! -f "$ENV_FILE" ]]; then
  print -u2 "Missing $ENV_FILE"
  exit 1
fi
set -a
source "$ENV_FILE"
set +a
exec "$SCRIPT_DIR/.venv/bin/uvicorn" \
  private_gateway.gateway:app \
  --app-dir "$PROJECT_ROOT" \
  --host 127.0.0.1 \
  --port 8765 \
  --no-access-log
