#!/usr/bin/env bash
# アプリに許可する macOS の権限の一覧と、実際の許可との照合

set -euo pipefail

settings_url=x-apple.systempreferences:com.apple.settings.PrivacySecurity.extension
services=()
apps=()
bundle_ids=()
expected=$'\n'
pane_to_open=

# 許可済みのアプリの取得にはフルディスクアクセスが必要
granted="$(
  sqlite3 -readonly '/Library/Application Support/com.apple.TCC/TCC.db' \
    "SELECT service || ' ' || client FROM access WHERE auth_value = 2" 2>/dev/null
)" || {
  printf 'skipped: app permissions (allow Full Disk Access for the terminal, then run scripts/setup-privacy-permissions.sh)\n'
  open "$settings_url?Privacy_AllFiles"
  exit 0
}
granted=$'\n'"$granted"$'\n'

# 見出しは TCC のサービス名、設定画面の識別子、画面の表記
while IFS= read -r line; do
  case "$line" in
  '') continue ;;
  kTCCService*)
    services+=("$line")
    service="${line%% *}"
    continue
    ;;
  esac

  app="${line/#\~/$HOME}"
  expected+="$service $app"$'\n'
  for known_app in ${apps[@]+"${apps[@]}"}; do
    [[ "$known_app" != "$app" ]] || continue 2
  done

  apps+=("$app")
  if [[ -d "$app" ]]; then
    bundle_ids+=("$(plutil -extract CFBundleIdentifier raw "$app/Contents/Info.plist")")
  else
    bundle_ids+=('')
    printf 'skipped: app permissions: %s (application is missing)\n' "${app##*/}"
  fi
done <<'PERMISSIONS'
kTCCServiceSystemPolicyAllFiles Privacy_AllFiles フルディスクアクセス
/Applications/ChatGPT.app
/Applications/Claude.app
/Applications/CuaDriver.app
/Applications/Gemini.app
/Applications/Ghostty.app
/Applications/Muse.app
/Applications/Orca.app
/Applications/WezTerm.app
~/.codex/computer-use/Codex Computer Use.app

kTCCServiceAccessibility Privacy_Accessibility システムとアプリの保護の上書き
/Applications/Aqua Voice.app
/Applications/ChatGPT.app
/Applications/Claude.app
/Applications/CuaDriver.app
/Applications/Gemini.app
/Applications/Granola.app
/Applications/Karabiner-Elements.app/Contents/Helpers/Karabiner-Core-Service.app
/Applications/Muse.app
/Applications/Orca.app
/Applications/Orca.app/Contents/Resources/Orca Computer Use.app
/Applications/Raycast.app
/Applications/Rectangle.app
/Applications/zoom.us.app
/Library/Application Support/Logitech.localized/LogiOptionsPlus/logioptionsplus_agent.app
~/.codex/computer-use/Codex Computer Use.app
~/.codex/skydive/Skydive.app

kTCCServiceScreenCapture Privacy_ScreenCapture 画面収録とシステムオーディオ録音
/Applications/Aqua Voice.app
/Applications/ChatGPT.app
/Applications/CuaDriver.app
/Applications/Gemini.app
/Applications/Granola.app
/Applications/Muse.app
/Applications/Orca.app
/Applications/zoom.us.app
~/.codex/computer-use/Codex Computer Use.app
~/.codex/skydive/Skydive.app

kTCCServiceListenEvent Privacy_ListenEvent 入力監視
/Applications/Karabiner-EventViewer.app
/Library/Application Support/Logitech.localized/LogiOptionsPlus/logioptionsplus_agent.app
PERMISSIONS

for service_entry in "${services[@]}"; do
  read -r service pane label <<<"$service_entry"
  for index in "${!apps[@]}"; do
    [[ -n "${bundle_ids[index]}" ]] || continue

    app="${apps[index]}"
    action=
    if [[ "$granted" == *$'\n'"$service ${bundle_ids[index]}"$'\n'* ]]; then
      [[ "$expected" == *$'\n'"$service $app"$'\n'* ]] || action=remove
    else
      [[ "$expected" != *$'\n'"$service $app"$'\n'* ]] || action=add
    fi
    [[ -n "$action" ]] || continue

    printf 'skipped: %s app permission: %s: %s\n' "$action" "$label" "$app"
    pane_to_open="${pane_to_open:-$pane}"
  done
done

# 許可の変更は本人の操作に限られるため、差がある最初の画面を開く
if [[ -n "$pane_to_open" ]]; then
  open "$settings_url?$pane_to_open"
  if [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
    printf 'info: fix the permissions in System Settings, then rerun this script\n'
  fi
elif [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
  printf 'ok: App permissions\n'
fi
