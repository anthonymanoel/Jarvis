#!/usr/bin/env bash
set -uo pipefail

SKILL_ID="${ALEXA_SKILL_ID:-}"
SKILL_DIR="/alexa-skill"
SKILL_JSON="${SKILL_DIR}/skill-package/skill.json"
ASK_BIN="${SKILL_DIR}/node_modules/.bin/ask"
LAST_URL=""

echo "[jarvis-tunnel] Starting localhost.run tunnel -> 127.0.0.1:8787 (Skill ID: ${SKILL_ID})"

while true; do
  ssh -n -o StrictHostKeyChecking=no \
      -o UserKnownHostsFile=/dev/null \
      -o ServerAliveInterval=30 \
      -o ServerAliveCountMax=3 \
      -o ExitOnForwardFailure=yes \
      -R 80:127.0.0.1:8787 nokey@localhost.run 2>&1 | while IFS= read -r line; do
    echo "$line"
    NEW_URL=$(echo "$line" | grep -oE 'https://[a-zA-Z0-9.-]+\.lhr\.life' | head -n 1 || true)
    if [[ -n "$NEW_URL" && "$NEW_URL" != "$LAST_URL" ]]; then
      LAST_URL="$NEW_URL"
      echo "[jarvis-tunnel] Detected new tunnel URL: ${NEW_URL}"
      if [[ -n "$SKILL_ID" && -f "$SKILL_JSON" && -x "$ASK_BIN" ]]; then
        python3 -c "
import json
p = '${SKILL_JSON}'
d = json.load(open(p))
d['manifest']['apis']['custom']['endpoint']['uri'] = '${NEW_URL}/alexa'
d['manifest']['apis']['custom']['endpoint']['sslCertificateType'] = 'Wildcard'
json.dump(d, open(p, 'w'), indent=2, ensure_ascii=False)
"
        cd "$SKILL_DIR"
        "$ASK_BIN" smapi update-skill-manifest -s "$SKILL_ID" -g development --manifest "$(cat "$SKILL_JSON")" < /dev/null || true
        echo "[jarvis-tunnel] Auto-updated Alexa Skill endpoint -> ${NEW_URL}/alexa"
      fi
    fi
  done
  echo "[jarvis-tunnel] SSH tunnel disconnected, reconnecting in 3s..."
  sleep 3
done
