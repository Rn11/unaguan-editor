#!/usr/bin/env bash
# Schickt eine Nachricht an den Discord-Webhook (Secret DISCORD_WEBHOOK_URL)
# und erwähnt Max. Aufruf: discord_notify.sh "<Text>"
set -euo pipefail
: "${DISCORD_WEBHOOK_URL:?Secret DISCORD_WEBHOOK_URL fehlt}"
USER_ID="181300763320909824"
payload=$(jq -n --arg c "<@${USER_ID}> $1" --arg u "$USER_ID" \
  '{content: $c, allowed_mentions: {users: [$u]}}')
curl -fsS -X POST -H "Content-Type: application/json" -d "$payload" "$DISCORD_WEBHOOK_URL"
echo "Discord-Nachricht gesendet"
