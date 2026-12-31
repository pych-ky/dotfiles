#!/usr/bin/env bash
# Claude Code ステータスライン

set -euo pipefail

# 表示用 JSON フィールドの読み込み
read_input_json() {
  local field

  for field in cwd model_name effort permissions context_used five_hour_limit weekly_limit fast_mode width; do
    # 入力が尽きた後も空値を設定
    IFS= read -r -d '' "input_$field" || true
  done < <(
    jq -j '
      # 表示用の割合を切り上げ、上限を100にする
      def percent: if . == null then null else [ceil, 100] | min end;
      def remaining:
        if .used_percentage != null then "\(100 - (.used_percentage | percent))%"
        else .remaining end;

      (.workspace.current_dir // .cwd),
      (.model | .display_name // .id),
      .effort.level,
      .cycle_mode,
      (.context_window.used_percentage | percent),
      (.rate_limits.five_hour | remaining),
      (.rate_limits.seven_day | remaining),
      (.fast_mode | tostring),
      .terminal_width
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

  # 日本語のフォルダ名などは1文字を2列として見積もる
  local wide="${2//[[:ascii:]]/}"
  local size=$((${#2} + ${#wide}))
  if [[ -n "$status_line" ]]; then
    if ((width > 0 && line_width + 3 + size > width)); then
      status_line+=$'\n'
      line_width=0
    else
      status_line+=$'\033[2m · \033[0m'
      line_width=$((line_width + 3))
    fi
  fi
  status_line+=$'\033['"$1m$2"$'\033[0m'
  line_width=$((line_width + size))
}

# ステータスラインの出力
main() {
  local input caller="${1:-claude}"
  input="$(cat)"

  if [[ "$caller" == claude && -x "$HOME/.orca/agent-hooks/claude-statusline.sh" ]]; then
    "$HOME/.orca/agent-hooks/claude-statusline.sh" <<<"$input" >/dev/null 2>&1 || true
  fi

  local input_cwd input_model_name input_effort input_permissions input_context_used
  local input_five_hour_limit input_weekly_limit input_fast_mode input_width
  read_input_json "$input"

  local cwd="${input_cwd:-$PWD}"

  local reasoning="$input_effort"
  case "$reasoning" in
  '' | none) reasoning=default ;;
  esac

  local fast_mode=''
  case "$input_fast_mode" in
  true) fast_mode=Fast ;;
  false) fast_mode=Standard ;;
  esac

  local status_line='' item width="${input_width:-${COLUMNS:-0}}" line_width=0
  [[ "$width" =~ ^[0-9]+$ ]] || width=0
  # 入力欄の左右の余白
  width=$((width - 4))
  local purple='38;2;200;169;238' pink='38;2;233;144;169'
  while IFS= read -r item; do
    case "$item" in
    model-with-reasoning) append_segment '38;2;246;226;183' "${input_model_name:+$input_model_name $reasoning}" ;;
    permissions) append_segment "$purple" "$input_permissions" ;;
    current-dir) append_segment '38;2;171;223;167' "$(format_directory_display "$cwd")" ;;
    git-branch) append_segment '38;2;143;179;239' "$(git -C "$cwd" branch --show-current 2>/dev/null)" ;;
    context-used) append_segment '38;2;242;181;144' "Context ${input_context_used:-0}% used" ;;
    five-hour-limit) append_segment "$pink" "${input_five_hour_limit:+5h $input_five_hour_limit left}" ;;
    weekly-limit) append_segment "$pink" "${input_weekly_limit:+weekly $input_weekly_limit left}" ;;
    fast-mode) append_segment "$purple" "$fast_mode" ;;
    esac
  done < <(read_status_items)

  for item in "${@:2}"; do
    append_segment "$pink" "$item"
  done

  if [[ "$caller" == claude ]] &&
    jq -e 'type=="object" and length>0' "${CLAUDE_CONFIG_DIR:-$HOME/.claude}/remote-settings.json" >/dev/null 2>&1; then
    append_segment 2 org
  fi

  printf '%s\n' "$status_line"
}

main "$@"
