#!/usr/bin/env bash
# Copilot CLI ステータスライン

set -euo pipefail

# モデル未確定時は表示しない
# 推論レベルは display_name にのみ含まれる
payload="$(jq -e 'select(.model.id) | {
  workspace,
  model: {id: .model.id, display_name: (.model.display_name // .model.id | split(" · ")[0])},
  effort: {level: ((.model.display_name // "" | capture(" · (?<level>[a-z]+)( · |$)").level) // "default")},
  context_window: {used_percentage: (.context_window.current_context_used_percentage // .context_window.used_percentage)},
  fast_mode: (.model.id | endswith("-fast"))
}')" || exit 0

"$HOME/.claude/hooks/statusline.sh" copilot <<<"$payload"
