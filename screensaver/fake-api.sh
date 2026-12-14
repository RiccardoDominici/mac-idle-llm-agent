#!/bin/bash
# Stand-in for `idle-agent` used by `IdleAgent --selftest-api`: one behaviour per command.
[ "${1:-}" = "api" ] || { echo "usage: fake-api.sh api COMMAND" >&2; exit 2; }
case "${2:-}" in
  echo)    cat ;;
  refuse)  echo '{"error": "The context window must be at least 1024 tokens.", "field": "model.context_window"}'; exit 1 ;;
  old)     echo "idle-agent: error: argument COMMAND: invalid choice: 'api'" >&2; exit 2 ;;
  garbage) echo "Traceback (most recent call last):" ;;
  hang)    sleep 600 ;;
  flood)   printf '{"text": "'; head -c 300000 /dev/zero | tr '\0' 'x'; printf '"}\n' ;;
  *)       echo '{"error": "unknown command"}'; exit 1 ;;
esac
