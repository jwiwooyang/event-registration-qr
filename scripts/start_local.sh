#!/usr/bin/env bash
# Run the app on this computer and put it on the internet through an ngrok tunnel.
# See docs/DEPLOY_LAPTOP.md. Needs: .env (with NGROK_DOMAIN), .venv, and ngrok signed in.
# Stop everything with Ctrl+C.
set -euo pipefail
cd "$(dirname "$0")/.."

say() { printf '%s\n' "$*"; }
die() { say "Error: $*" >&2; exit 1; }
env_value() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d "\"'" || true; }

[ -f .env ] || die "no .env file. Copy .env.example to .env and fill it in (see docs/DEPLOY_LAPTOP.md)."
[ -x .venv/bin/gunicorn ] || die "no .venv. Run: python3 -m venv .venv && .venv/bin/pip install -r requirements-lock.txt"
command -v ngrok >/dev/null || die "ngrok is not installed. Run: brew install ngrok  (then: ngrok config add-authtoken YOUR_TOKEN)"

PORT="$(env_value PORT)"; PORT="${PORT:-8000}"
DOMAIN="$(env_value NGROK_DOMAIN)"
[ -n "$DOMAIN" ] || die "set NGROK_DOMAIN=your-name.ngrok-free.app in .env (your free static domain from the ngrok dashboard)."
PUBLIC="$(env_value PUBLIC_URL)"
[ "$PUBLIC" = "https://$DOMAIN" ] || say "Warning: PUBLIC_URL in .env is '$PUBLIC' but should be 'https://$DOMAIN', or email links will be wrong."

.venv/bin/gunicorn app:app --bind "127.0.0.1:$PORT" &
APP_PID=$!
trap 'kill "$APP_PID" 2>/dev/null || true' EXIT INT TERM

for _ in $(seq 1 30); do
  curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null 2>&1 && break
  kill -0 "$APP_PID" 2>/dev/null || die "the app stopped on start-up. Run .venv/bin/flask --app app doctor to see why."
  sleep 0.5
done
curl -fsS "http://127.0.0.1:$PORT/healthz" >/dev/null || die "the app did not answer on port $PORT."
say "App is running. Public address: https://$DOMAIN"

# Keep this Mac awake while the script runs (macOS only).
if command -v caffeinate >/dev/null; then caffeinate -dimsu -w $$ & fi

ngrok http --url="$DOMAIN" "$PORT"
