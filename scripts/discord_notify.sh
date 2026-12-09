#!/usr/bin/env bash
# Schickt eine Nachricht an den Discord-Webhook (Secret DISCORD_WEBHOOK_URL)
# und erwähnt IMMER den Kumpel (Max, 2026-12-09: in jeder Nachricht pingen).
# Aufruf: discord_notify.sh "<Text>"  oder  discord_notify.sh --file <Datei>
set -euo pipefail
: "${DISCORD_WEBHOOK_URL:?Secret DISCORD_WEBHOOK_URL fehlt}"
USER_ID="181300763320909824"
if [[ "${1:-}" == "--file" ]]; then text=$(cat "$2"); else text="$1"; fi
payload=$(jq -n --arg c "<@${USER_ID}> $text" --arg u "$USER_ID" \
  '{content: $c, allowed_mentions: {users: [$u]}}')
curl -fsS -X POST -H "Content-Type: application/json" -d "$payload" "$DISCORD_WEBHOOK_URL"
echo "Discord-Nachricht gesendet"
