#!/usr/bin/env bash
# 裏で動かすアプリのうち、終了しているものだけを起動（LaunchAgent から定期実行）

set -uo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

while IFS= read -r name; do
  app="/Applications/$name.app"
  [[ -d "$app" ]] || continue
  ! pgrep -U "$UID" -f "^$app/Contents/MacOS/" >/dev/null || continue

  if [[ "$name" == Disbar ]]; then
    # 引数なしの起動では設定の窓が開き、Dock にも出る
    open -gn "$app" --args --background
  else
    open -g "$app"
  fi
done <"$repo_dir/macos/background-apps.txt"
