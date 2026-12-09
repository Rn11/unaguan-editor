#!/usr/bin/env bash
# Schickt eine Nachricht an den Discord-Webhook (Secret DISCORD_WEBHOOK_URL)
# und erwähnt den Kumpel (abschaltbar mit DISCORD_MENTION=0).
# Aufruf: discord_notify.sh "<Text>"  oder  discord_notify.sh --file <Datei>
set -euo pipefail
: "${DISCORD_WEBHOOK_URL:?Secret DISCORD_WEBHOOK_URL fehlt}"
USER_ID="181300763320909824"
if [[ "${1:-}" == "--file" ]]; then text=$(cat "$2"); else text="$1"; fi
if [[ "${DISCORD_MENTION:-1}" == "0" ]]; then
  payload=$(jq -n --arg c "$text" '{content: $c, allowed_mentions: {parse: []}}')
else
  payload=$(jq -n --arg c "<@${USER_ID}> $text" --arg u "$USER_ID" \
    '{content: $c, allowed_mentions: {users: [$u]}}')
fi
curl -fsS -X POST -H "Content-Type: application/json" -d "$payload" "$DISCORD_WEBHOOK_URL"
echo "Discord-Nachricht gesendet"
