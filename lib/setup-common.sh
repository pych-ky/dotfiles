#!/usr/bin/env bash
# セットアップスクリプトの共通関数

# git の対話認証を抑止
setup_run_noninteractive_git() {
  GIT_TERMINAL_PROMPT=0 GIT_ASKPASS=/usr/bin/false git "$@"
}

# 未取得の非公開リポジトリを clone（アクセス不可のスキップは 3）
setup_ensure_private_checkout() {
  local repository_dir="$1"
  local repository_url="https://github.com/pych-ky/${repository_dir##*/}.git"
  local label="$2"

  [[ ! -e "$repository_dir" ]] || return 0

  if ! setup_run_noninteractive_git ls-remote -- "$repository_url" HEAD >/dev/null 2>&1; then
    printf 'skipped: %s (private repository is inaccessible)\n' "$label"
    return 3
  fi

  setup_run_noninteractive_git clone --quiet --no-recurse-submodules -- \
    "$repository_url" "$repository_dir"
}

# 設定の比較・更新で、複数の JSON が連結されたファイルの一部だけを使わない
setup_filter_settings() {
  local target="$1" initial="$2" filter="$3" source="$4"
  shift 4

  if [[ -e "$target" && ! -f "$target" ]]; then
    printf 'error: expected a settings file: %s\n' "$target" >&2
    return 1
  fi
  [[ -f "$target" ]] || target=/dev/null
  jq -s --slurpfile repo "$source" "$@" "
    if (\$repo | length) != 1 or (\$repo[0] | type) != ($initial | type)
    then error(\"expected a single repository settings document\")
    elif length == 0 then $initial
    elif length == 1 and (.[0] | type) == ($initial | type) then .[0]
    else error(\"expected a single user settings document\") end
    | $filter" "$target"
}
