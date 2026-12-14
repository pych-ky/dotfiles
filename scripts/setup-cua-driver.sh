#!/usr/bin/env bash
# Cua Driver の導入と各 AI ツールへの登録

set -euo pipefail

cua_app=/Applications/CuaDriver.app
cua_bin="$cua_app/Contents/MacOS/cua-driver"
cua_link="$HOME/.local/bin/cua-driver"
cua_requirement='=anchor apple generic and identifier "com.trycua.driver" and certificate leaf[subject.OU] = "YCK386LBJ7"'

if [[ ! -x "$cua_bin" || "$(readlink "$cua_link" 2>/dev/null || true)" != "$cua_bin" ]]; then
  installer="$(curl -fsSL https://cua.ai/driver/install.sh)"
  CUA_DRIVER_RS_TELEMETRY_ENABLED=false /bin/bash -s -- \
    --no-connect --no-modify-path --no-test <<<"$installer"
fi

# 権限を与えるアプリなので、設定前に配布元の署名を検証
/usr/bin/codesign --verify --deep --strict -R "$cua_requirement" "$cua_app"

telemetry_status="$("$cua_bin" telemetry status --json)"
if ! jq -e '.enabled == false and .source == "persisted" and .installation_id_present == false' <<<"$telemetry_status" >/dev/null; then
  "$cua_bin" telemetry disable
  "$cua_bin" telemetry reset-id
fi

# 既定の steady は移動ごとに 600ms 下限があるため、ネイティブ速度へ切り替える
if [[ "$("$cua_bin" config get cursor.motion.timing)" != native ]]; then
  "$cua_bin" config set cursor.motion.timing native
fi

cua_mcp="$HOME/.local/bin/start-cua-driver-mcp"

if command -v claude >/dev/null 2>&1; then
  claude_mcp="$(claude mcp get cua-driver 2>/dev/null || true)"
  if [[ "$claude_mcp" != *"Command: $cua_mcp"* ]]; then
    claude mcp remove cua-driver -s user >/dev/null 2>&1 || true
    claude mcp add -s user cua-driver -- "$cua_mcp"
  fi
fi

if command -v copilot >/dev/null 2>&1; then
  copilot_mcp="$(copilot mcp get cua-driver --json 2>/dev/null || true)"
  if ! jq -e --arg cmd "$cua_mcp" '.["cua-driver"].command == $cmd' <<<"$copilot_mcp" >/dev/null 2>&1; then
    copilot mcp remove cua-driver >/dev/null 2>&1 || true
    copilot mcp add cua-driver -- "$cua_mcp"
  fi
fi

python3 "$(dirname "${BASH_SOURCE[0]}")/external-skills.py" install cua-driver

permissions_status="$("$cua_bin" permissions status --json)"
if ! jq -e '.accessibility == true and .screen_recording == true' <<<"$permissions_status" >/dev/null; then
  if [[ ${DOTFILES_BOOTSTRAP:-0} == 1 ]]; then
    printf 'skipped: Cua Driver permissions (run ./scripts/setup-cua-driver.sh in a terminal)\n'
  elif [[ -t 0 && -t 1 ]]; then
    "$cua_bin" permissions grant
  else
    printf 'info: run ./scripts/setup-cua-driver.sh in a terminal to grant Accessibility and Screen Recording permissions\n'
  fi
fi

if [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
  printf 'ok: Cua Driver\n'
fi
