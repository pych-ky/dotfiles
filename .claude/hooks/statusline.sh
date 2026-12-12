#!/usr/bin/env bash
# Claude Code ステータスライン

set -euo pipefail

# 表示用 JSON フィールドの読み込み
read_input_json() {
  local field

  for field in cwd model_name effort context_used five_hour_limit weekly_limit fast_mode; do
    # 入力が尽きた後も空値を設定
    IFS= read -r -d '' "input_$field" || true
  done < <(
    jq -j '
      # 表示用の割合を切り上げ、上限を100にする
      def percent:
        if (type == "number" and . >= 0) or (type == "string" and test("^[0-9]+([.][0-9]+)?$"))
        then [tonumber | ceil, 100] | min
        else null end;

      # コンテキストの使用率を取得し、未指定ならトークン数から求める
      def context_used:
        (.used_percentage | percent) //
        (if (.total_input_tokens | tostring | test("^[0-9]+$")) and
            (.context_window_size | tostring | test("^[1-9][0-9]*$"))
         then (.total_input_tokens | tonumber) * 100 / (.context_window_size | tonumber) | percent
         else 0 end);

      .workspace.current_dir,
      (.model | .display_name // .id),
      .effort.level,
      (.context_window | context_used),
      (.rate_limits.five_hour.used_percentage | percent),
      (.rate_limits.seven_day.used_percentage | percent),
      (.fast_mode | tostring)
      | (. // "" | tostring) + "\u0000"
    ' 2>/dev/null <<<"$1"
  )
}

# Codex の status_line と同じ表示項目を列挙
read_status_items() {
  awk -F'"' '/^[[:space:]]*status_line[[:space:]]*=/,/^[[:space:]]*]/ {
    sub(/#.*/, "")
    for (i = 2; i < NF; i += 2) print $i
  }' /etc/codex/config.toml
}

# ホームを ~ に省略した表示
format_directory_display() {
  local dir="$1"

  if [[ "$dir" == "$HOME" || "$dir" == "$HOME"/* ]]; then
    printf '~%s' "${dir#"$HOME"}"
  else
    printf '%s' "$dir"
  fi
}

# 指定色の項目を区切り付きで status_line に追加
append_segment() {
  [[ -n "$2" ]] || return 0

  [[ -z "$status_line" ]] || status_line+=$'\033[2m · \033[0m'
  status_line+=$'\033['"$1m$2"$'\033[0m'
}

# ステータスラインの出力
main() {
  local input caller="${1:-claude}"
  input="$(cat)"

  if [[ "$caller" == claude && -x "$HOME/.orca/agent-hooks/claude-statusline.sh" ]]; then
    "$HOME/.orca/agent-hooks/claude-statusline.sh" <<<"$input" >/dev/null 2>&1 || true
  fi

  local input_cwd input_model_name input_effort input_context_used
  local input_five_hour_limit input_weekly_limit input_fast_mode
  read_input_json "$input"

  local cwd="${input_cwd:-$PWD}"

  local reasoning="$input_effort"
  case "$reasoning" in
  '' | none) reasoning=default ;;
  esac

  local fast_mode=''
  case "$input_fast_mode" in
  true) fast_mode='Fast on' ;;
  false) fast_mode='Fast off' ;;
  esac

  local status_line='' item
  while IFS= read -r item; do
    case "$item" in
    model-with-reasoning) append_segment 36 "$input_model_name $reasoning" ;;
    current-dir) append_segment 32 "$(format_directory_display "$cwd")" ;;
    git-branch) append_segment 35 "$(git -C "$cwd" branch --show-current 2>/dev/null)" ;;
    context-used) append_segment 32 "Context ${input_context_used:-0}% used" ;;
    five-hour-limit) append_segment 35 "${input_five_hour_limit:+5h limit $input_five_hour_limit% used}" ;;
    weekly-limit) append_segment 35 "${input_weekly_limit:+Weekly limit $input_weekly_limit% used}" ;;
    fast-mode) append_segment 36 "$fast_mode" ;;
    esac
  done < <(read_status_items)

  if [[ "$caller" == claude ]] &&
    jq -e 'type=="object" and length>0' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/remote-settings.json" >/dev/null 2>&1; then
    append_segment 2 org
  fi

  printf '%s\n' "$status_line"
}

main "$@"
