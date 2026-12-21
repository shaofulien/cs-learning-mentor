#!/usr/bin/env bash
set -euo pipefail

# Setup helper for shao-mentor.duckdns.org + Caddy HTTPS reverse proxy.
# Usage:
#   ./deploy/setup_duckdns_and_caddy.sh <DUCKDNS_TOKEN> [SUBDOMAIN]
# Note: First create the subdomain (default: shao-mentor) at https://www.duckdns.org
# Notice DuckDNS supports comma-separated domains (`domains=shao-agy-bot,shao-mentor`)
# so you can keep multiple subdomains synced using the same token without conflicts.

TOKEN="${1:-}"
SUBDOMAIN="${2:-shao-mentor}"
PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"

if [[ -z "$TOKEN" ]]; then
  echo "Usage: $0 <DUCKDNS_TOKEN> [subdomain=shao-mentor]"
  exit 1
fi

echo "==> 1. Updating DuckDNS A record for ${SUBDOMAIN}.duckdns.org..."
RESP="$(curl -fsS "https://www.duckdns.org/update?domains=${SUBDOMAIN}&token=${TOKEN}&ip=&verbose=true")"
echo "$RESP"
if [[ "$RESP" != OK* ]]; then
  echo "ERROR: DuckDNS update failed. Confirm '${SUBDOMAIN}' is created in your DuckDNS account."
  exit 1
fi

echo "==> 2. Installing periodic 5-minute systemd user timer for DuckDNS IP sync..."
mkdir -p "$HOME/.config/systemd/user" "$HOME/.config/cs-learning-mentor"
cat > "$HOME/.config/cs-learning-mentor/duckdns.env" <<EOF
DUCKDNS_DOMAINS=${SUBDOMAIN}
DUCKDNS_TOKEN=${TOKEN}
EOF
chmod 600 "$HOME/.config/cs-learning-mentor/duckdns.env"

cat > "$HOME/.config/systemd/user/cs-mentor-duckdns.service" <<'EOF'
[Unit]
Description=Update DuckDNS IP for shao-mentor.duckdns.org
After=network-online.target

[Service]
Type=oneshot
EnvironmentFile=%h/.config/cs-learning-mentor/duckdns.env
ExecStart=/usr/bin/curl -fsS "https://www.duckdns.org/update?domains=${DUCKDNS_DOMAINS}&token=${DUCKDNS_TOKEN}&ip="
EOF

cat > "$HOME/.config/systemd/user/cs-mentor-duckdns.timer" <<'EOF'
[Unit]
Description=Run DuckDNS IP update every 5 minutes for shao-mentor

[Timer]
OnBootSec=1min
OnUnitActiveSec=5min
Unit=cs-mentor-duckdns.service

[Install]
WantedBy=timers.target
EOF

systemctl --user daemon-reload
systemctl --user enable --now cs-mentor-duckdns.timer

echo "==> 3. Installing Caddy site config (requires sudo)..."
CADDY_SRC="${PROJECT_DIR}/deploy/shao-mentor.caddy"
CADDY_DST="/etc/caddy/sites-enabled/${SUBDOMAIN}.caddy"
if [[ "$SUBDOMAIN" != "shao-mentor" ]]; then
  sed "s/shao-mentor\.duckdns\.org/${SUBDOMAIN}.duckdns.org/g" "$CADDY_SRC" | sudo tee "$CADDY_DST" >/dev/null
else
  sudo cp "$CADDY_SRC" "$CADDY_DST"
fi

sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy

echo "✅ Done! Visit https://${SUBDOMAIN}.duckdns.org"
