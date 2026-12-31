#!/usr/bin/env bash
# 裏で動かすアプリを起動し直す LaunchAgent の登録

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
label=io.github.pych-ky.background-apps
source_plist="$repo_dir/macos/$label.plist"
plist="$HOME/Library/LaunchAgents/$label.plist"

if ! cmp -s "$source_plist" "$plist" || ! launchctl print "gui/$UID/$label" >/dev/null 2>&1; then
  mkdir -p "${plist%/*}"
  cp "$source_plist" "$plist"
  launchctl bootout "gui/$UID/$label" 2>/dev/null || true
  launchctl bootstrap "gui/$UID" "$plist"
  printf 'changed: registered LaunchAgent %s\n' "$label"
fi

if [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
  printf 'ok: Background apps\n'
fi
