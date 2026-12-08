#!/usr/bin/env bash
# Checks that the Groq key exposed in commit c74b312 (docs/release/INCIDENT_EXPOSED_KEY.md) is revoked.
# Run only after the owner confirms revocation. The key is read from git history into memory and is never
# printed or written to disk. One request to the models list (no model is called; no cost).
# Exit 0 = revoked (HTTP 401/403); exit 1 = STILL WORKS (HTTP 200) or unexpected answer.
set -euo pipefail
cd "$(dirname "$0")/.."
KEY="$(git show c74b3126ba147605cfd1fcca6ce1d62e178d5db7:backend/qroq.api | grep -oE 'gsk_[A-Za-z0-9]{20,}' | head -1)"
[ -n "$KEY" ] || { echo "could not find the key in commit c74b312"; exit 2; }
CODE="$(curl -s -o /dev/null -w '%{http_code}' --max-time 20 -H "Authorization: Bearer $KEY" https://api.groq.com/openai/v1/models)"
unset KEY
case "$CODE" in
  401|403) echo "Revoked: the old key is refused (HTTP $CODE)."; exit 0 ;;
  200) echo "NOT REVOKED: the old key still works (HTTP 200). Revoke it in the Groq console now."; exit 1 ;;
  *) echo "Unexpected answer HTTP $CODE (network or provider issue); try again later."; exit 1 ;;
esac
