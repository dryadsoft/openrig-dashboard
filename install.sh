#!/bin/sh
set -eu
umask 077
cd "$(dirname "$0")"
export PATH="$PATH:$HOME/.local/bin:$HOME/.npm-global/bin:/opt/homebrew/bin:/usr/local/bin"
for exe in herdr rig python3 tmux; do
  command -v "$exe" >/dev/null || { echo "$exe 명령을 찾지 못했습니다. 설치 후 다시 실행하세요." >&2; exit 1; }
done
exec python3 -X utf8 install.py
