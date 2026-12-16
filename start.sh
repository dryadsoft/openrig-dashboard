#!/bin/sh
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.local/bin:$HOME/.npm-global/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if [ -f "$HOME/.config/openrig-dashboard/paths" ]; then
    while IFS= read -r dir; do
        case "$dir" in /*) PATH="$dir:$PATH";; esac
    done < "$HOME/.config/openrig-dashboard/paths"
fi
case "${1:-}" in
    open) exec "${HERDR_BIN_PATH:-herdr}" plugin pane open --plugin local.openrig --entrypoint dashboard ;;
    manage) exec python3 -X utf8 dashboard.py manage ;;
    dashboard) exec python3 -X utf8 dashboard.py ;;
    *) exit 2 ;;
esac
