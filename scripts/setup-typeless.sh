#!/usr/bin/env bash
# Typeless 共通設定の反映

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
managed_settings="$repo_dir/macos/typeless.json"
settings_file="$HOME/Library/Application Support/Typeless/app-settings.json"

# shellcheck source=lib/setup-common.sh
source "$repo_dir/lib/setup-common.sh"

merge=". * \$repo[0]"
matches="$(setup_filter_settings "$settings_file" '{}' ". == ($merge)" "$managed_settings")"
if [[ "$matches" != true ]]; then
  if pgrep -xq Typeless; then
    printf 'error: quit Typeless, then run scripts/setup-typeless.sh again\n' >&2
    exit 1
  fi

  mkdir -p "$(dirname "$settings_file")"
  temporary_settings="$(mktemp "$settings_file.XXXXXX")"
  trap 'rm -f -- "$temporary_settings"' EXIT

  setup_filter_settings "$settings_file" '{}' "$merge" "$managed_settings" -e >"$temporary_settings"

  mv -- "$temporary_settings" "$settings_file"
  printf 'changed: updated Typeless settings: %s\n' "$settings_file"
fi

if [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
  printf 'ok: Typeless settings\n'
fi
