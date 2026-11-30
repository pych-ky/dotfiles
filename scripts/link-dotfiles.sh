#!/usr/bin/env bash
# dotfiles の配置・退避

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backup_root="$HOME/.dotfiles-backup"
backup_dir="$backup_root/$(date +%Y%m%d%H%M%S)"
backup_label=backup
dry_run=0
claude_settings_only=0
backup_diffs=()

# 使い方を表示
usage() {
  cat <<'EOF'
使い方: ./scripts/link-dotfiles.sh [--claude-settings-only] [--dry-run] [-h | --help]

$HOME 配下へリンク・コピーし、置き換える実体は ~/.dotfiles-backup/<timestamp>/ へ退避。

オプション:
  --claude-settings-only  Claude のユーザー設定・managed 設定だけ反映
  --dry-run               変更せず実行内容を表示
  -h, --help              ヘルプを表示して終了
EOF
}

# コマンドを実行（dry-run は表示のみ）
run() {
  if ((dry_run)); then
    printf 'info: would run:'
    printf ' %q' "$@"
    printf '\n'
  else
    "$@"
  fi
}

# 指定先へのリンクか判定
is_correct_symlink() {
  [[ -L "$1" && "$(readlink "$1")" == "$2" ]]
}

# 既存の実体を退避してリンク・コピーし、リポジトリ版と異なる退避を記録
install_file() {
  local mode="$1"
  local source="$2"
  local target="$HOME/$3"
  local backup

  [[ "$source" == /* ]] || source="$repo_dir/$source"
  if [[ "$mode" == copy ]]; then
    [[ -f "$target" && ! -L "$target" ]] && cmp -s "$source" "$target" && return 0
  else
    is_correct_symlink "$target" "$source" && return 0
  fi

  run mkdir -p "$(dirname "$target")" || return
  if [[ -L "$target" ]]; then
    run rm "$target" || return
  elif [[ -e "$target" ]]; then
    backup="$backup_dir/${target#"$HOME"/}"
    diff -rq "$target" "$source" >/dev/null 2>&1 ||
      backup_diffs+=("$target ($backup_label: $backup)")
    run mkdir -p "$(dirname "$backup")" || return
    run mv "$target" "$backup" || return
  fi

  if [[ "$mode" == copy ]]; then
    run cp -p "$source" "$target" || return
    ((dry_run)) || printf 'changed: copied %s <- %s\n' "$target" "$source"
  else
    run ln -s "$source" "$target" || return
    ((dry_run)) || printf 'changed: linked %s -> %s\n' "$target" "$source"
  fi
}

# ファイルの配置に失敗した場合は配置先を記録
install_and_record() {
  local target="${3:-$2}"
  install_file "$1" "$2" "$target" || failed_items+=("$target")
}

# Codex の基本設定を /etc/codex/config.toml へリンク
link_codex_system_config() {
  local source="$repo_dir/etc/codex/config.toml"
  local target=/etc/codex/config.toml

  is_correct_symlink "$target" "$source" && return 0
  if [[ -e "$target" || -L "$target" ]]; then
    printf 'error: existing file or symlink: %s\n' "$target" >&2
    printf '       move or remove it before installing the Codex base config symlink\n' >&2
    return 1
  fi

  run sudo mkdir -p "$(dirname "$target")" || return
  run sudo ln -s "$source" "$target" || return
  ((dry_run)) || printf 'changed: linked %s -> %s\n' "$target" "$source"
}

# JSON の更新結果を一時ファイルから配置し、失敗時は一時ファイルを片付ける
update_user_settings() {
  local target="$1" input_file="$1" temporary_settings
  shift

  mkdir -p "$(dirname "$target")" || return
  [[ -f "$input_file" ]] || input_file=/dev/null
  temporary_settings="$(mktemp "$target.XXXXXX")" || return
  if ! jq -s "$@" "$input_file" >"$temporary_settings" ||
    ! mv -- "$temporary_settings" "$target"; then
    rm -f -- "$temporary_settings"
    return 1
  fi
}

# Claude のユーザー設定へ Playwright MCP の設定を反映
configure_claude_browser() {
  local user_settings="$HOME/.claude/settings.json"
  local playwright_env

  playwright_env="$(jq -c '.env | with_entries(select(.key | startswith("PLAYWRIGHT_MCP_")))' \
    "$repo_dir/etc/claude-code/settings.json")" || return
  if [[ -f "$user_settings" ]] && jq -e --argjson playwright "$playwright_env" \
    '.env as $env | all($playwright | to_entries[]; $env[.key] == .value)' \
    "$user_settings" >/dev/null; then
    return 0
  fi
  if ((dry_run)); then
    printf 'info: would configure Playwright MCP settings: %s\n' "$user_settings"
    return 0
  fi

  update_user_settings "$user_settings" --argjson playwright "$playwright_env" \
    "(.[0] // {}) | .env += \$playwright" || return
  printf 'changed: configured Playwright MCP settings: %s\n' "$user_settings"
}

# エージェントが保存した項目を保ち、管理する設定だけを反映
# Copilot が書き込むプラグイン登録を公開リポジトリへ入れないため、リンクにしない
configure_agent_settings() {
  local source="$repo_dir/$1" user_settings="$HOME/$1" label="$2"
  local matches merge="(. * \$repo[0])"
  case "$1" in
  .gemini/config/mcp_config.json)
    # 別の接続先に利用者の認証設定や環境変数を引き継がない
    merge="reduce (\$repo[0].mcpServers | to_entries[]) as \$server (.;
      .mcpServers[\$server.key] |= (
        if (.command != null and .command != \$server.value.command)
          or any(.serverUrl, .url; . != null and . != \$server.value.serverUrl)
        then error(\"conflicting MCP connection: \(\$server.key)\")
        else (. // {}) * \$server.value end))"
    ;;
  esac

  if [[ -e "$user_settings" && ! -f "$user_settings" ]]; then
    printf 'error: expected a settings file: %s\n' "$user_settings" >&2
    return 1
  fi
  if [[ -s "$user_settings" ]]; then
    matches="$(jq --slurpfile repo "$source" ". == ($merge)" "$user_settings")" || return
    [[ "$matches" != true || -L "$user_settings" ]] || return 0
  fi
  if ((dry_run)); then
    printf 'info: would configure %s: %s\n' "$label" "$user_settings"
    return 0
  fi

  update_user_settings "$user_settings" --slurpfile repo "$source" \
    "(.[0] // {}) | $merge" || return
  printf 'changed: configured %s: %s\n' "$label" "$user_settings"
}

# Antigravity は24,000バイトを超えるルールファイルの末尾を切り捨てるため、共通規約を節の境目で2つに分けてコピー
install_antigravity_rules() {
  local split_dir status=0
  if ((dry_run)); then
    # 読み取り専用の環境でも dry-run を終えられるよう、比べずに配置先だけを表示
    split_dir="$(mktemp -d 2>/dev/null)" || {
      printf 'info: cannot compare Antigravity rules without a temporary directory: %s, %s\n' "$HOME/.gemini/AGENTS.md" "$HOME/.gemini/GEMINI.md"
      return 0
    }
  else
    split_dir="$(mktemp -d)" || return
  fi
  # 24,000バイト以内に収まる最後の「## 」見出しの前で分ける
  LC_ALL=C awk -v limit=24000 -v first="$split_dir/AGENTS.md" -v second="$split_dir/GEMINI.md" '
    { line[NR] = $0 }
    /^## / && bytes <= limit { split_at = NR }
    { bytes += length($0) + 1 }
    END {
      if (bytes <= limit) split_at = NR + 1
      printf "" > second
      for (i = 1; i <= NR; i++) {
        if (i < split_at) print line[i] > first
        else { print line[i] > second; rest += length(line[i]) + 1 }
      }
      if (rest > limit) {
        print "error: .config/agents/AGENTS.md cannot be split into Antigravity rule files" > "/dev/stderr"
        exit 1
      }
    }' "$repo_dir/.config/agents/AGENTS.md" &&
    install_file copy "$split_dir/AGENTS.md" ".gemini/AGENTS.md" &&
    install_file copy "$split_dir/GEMINI.md" ".gemini/GEMINI.md" || status=$?
  rm -rf -- "$split_dir"
  return "$status"
}

# dotfiles が配置した後に変更されていない managed 設定だけ更新
install_claude_managed_config() {
  local source="$repo_dir/etc/claude-code/settings.json"
  local target="/Library/Application Support/ClaudeCode/managed-settings.json"
  # 組織配布やほかの変更を上書きしないよう、配置した内容のハッシュを残す
  local hash_record="$backup_root/.claude-managed-settings.sha256"
  local source_hash
  local target_hash

  source_hash="$(shasum -a 256 "$source" | awk '{print $1}')" || return
  if [[ -e "$target" || -L "$target" ]]; then
    if [[ -L "$target" ]] ||
      ! target_hash="$(shasum -a 256 "$target" 2>/dev/null | awk '{print $1}')" ||
      [[ "$target_hash" != "$(cat "$hash_record" 2>/dev/null)" ]]; then
      printf 'skipped: Claude managed settings were not installed by dotfiles or have changed: %s\n' "$target"
      return 0
    fi
    [[ "$source_hash" != "$target_hash" ]] || return 0
  fi

  run sudo mkdir -p "$(dirname "$target")" || return
  run sudo install -m 0644 "$source" "$target" || return
  if ((dry_run)); then
    printf 'info: would record Claude managed settings SHA-256: %s\n' "$hash_record"
  else
    printf '%s\n' "$source_hash" >"$hash_record" || return
    printf 'changed: copied %s <- %s\n' "$target" "$source"
  fi
}

# dotfiles を配置・退避
main() {
  while (($#)); do
    case "$1" in
    --dry-run)
      dry_run=1
      backup_label='planned backup'
      ;;
    --claude-settings-only)
      claude_settings_only=1
      ;;
    -h | --help)
      usage
      return 0
      ;;
    *)
      usage >&2
      return 2
      ;;
    esac
    shift
  done

  # sudo 付きで実行すると HOME に root 所有のファイルができる
  if ((EUID == 0)); then
    printf 'error: do not run scripts/link-dotfiles.sh with sudo or as root\n' >&2
    return 1
  fi
  ((dry_run)) || mkdir -p "$backup_root"

  if ((claude_settings_only)); then
    configure_claude_browser
    install_claude_managed_config
    if ((dry_run)); then
      printf 'ok: Claude Code settings (dry-run; no files changed)\n'
    else
      printf 'ok: Claude Code settings\n'
    fi
    return 0
  fi

  local files=(
    ## シェル

    ".aws/load-active-profile.sh"
    ".bash_profile"
    ".bashrc"
    ".shell/functions/aws.sh"
    ".shell/functions/claude.sh"
    ".shell/functions/codex.sh"
    ".shell/functions/ghq.sh"
    ".shell/functions/git-worktree.sh"
    ".zprofile"
    ".zshenv"
    ".zshrc"

    ## ターミナル

    ".config/ghostty/config.ghostty"
    ".config/starship.toml"
    ".wezterm.lua"

    ## 開発ツール

    ".config/gh/config.yml"
    ".config/git/ignore"
    ".config/mise/config.toml"
    ".homebrew/brew.env"

    ## キー入力

    # Karabiner の変更検知のためディレクトリごとリンク
    ".config/karabiner"

    ## AI エージェント

    ".claude/CLAUDE.md"
    ".claude/hooks/pre-bash-guard.py"
    ".claude/hooks/pre-bash-guard.sh"
    ".claude/hooks/statusline.sh"
    ".claude/hooks/stop-diff-check.py"
    ".claude/hooks/stop-diff-check.sh"
    ".config/agents/AGENTS.md"
    ".copilot/statusline.sh"
    ".gemini/antigravity-cli/pre-tool-guard.py"
    ".gemini/antigravity-cli/statusline.py"
    ".gemini/config/rules/orca.md"
    ".hermes/hooks/pre-tool-guard.py"
    ".hermes/hooks/pre-tool-guard.sh"
    ".hermes/prefill-messages.json"
  )

  local file
  local failed_items=()

  for file in "${files[@]}"; do
    install_and_record link "$file"
  done
  install_and_record link ".config/agents/AGENTS.md" ".hermes/SOUL.md"
  install_and_record link ".config/agents/AGENTS.md" ".copilot/copilot-instructions.md"
  install_antigravity_rules || failed_items+=("Antigravity rules")

  configure_claude_browser || failed_items+=("Claude browser settings")
  install_claude_managed_config || failed_items+=("Claude managed settings")
  configure_agent_settings ".copilot/settings.json" "Copilot settings" || failed_items+=("Copilot settings")
  configure_agent_settings ".gemini/antigravity-cli/settings.json" "Antigravity settings" || failed_items+=("Antigravity settings")
  configure_agent_settings ".gemini/config/hooks.json" "Antigravity hooks" || failed_items+=("Antigravity hooks")
  configure_agent_settings ".gemini/config/mcp_config.json" "Antigravity MCP" || failed_items+=("Antigravity MCP")

  # アプリがリンク先の変更を検知しないためコピー
  local computer_use_approvals="Library/Group Containers/2DC432GLL2.com.openai.sky.CUAService/Library/Application Support/Software/ComputerUseAppApprovals.json"
  install_and_record copy "macos/computer-use-app-approvals.json" "$computer_use_approvals"

  # Browser Use はリンク非対応、CLI・Orca プロファイルはアプリがモデル切替を保存するためコピー
  for file in .codex/browser/config.toml .codex/cli.config.toml .codex/orca.config.toml; do
    install_and_record copy "$file"
  done
  local orca_codex_profile="Library/Application Support/orca/codex-runtime-home/home/orca.config.toml"
  install_and_record copy ".codex/orca.config.toml" "$orca_codex_profile"

  # アプリの保存でリンクが外れるためコピー
  install_and_record copy ".orca/keybindings.json"

  install_and_record link ".config/agents/AGENTS.md" ".codex/AGENTS.md"
  link_codex_system_config || failed_items+=("/etc/codex/config.toml")

  if [[ -d "$backup_dir" ]]; then
    printf 'info: backup directory: %s\n' "$backup_dir"
  fi

  if ((${#backup_diffs[@]} > 0)); then
    if ((dry_run)); then
      printf 'warning: files to replace differ from the repository version:\n' >&2
    else
      printf 'warning: replaced files differed from the repository version:\n' >&2
    fi
    printf '  %s\n' "${backup_diffs[@]}" >&2
    printf '         review the differences and merge intended changes into the corresponding repository files\n' >&2
  fi

  if ((${#failed_items[@]} > 0)); then
    printf 'error: dotfiles setup failed for:\n' >&2
    printf '  %s\n' "${failed_items[@]}" >&2
    return 1
  fi

  if ((dry_run)); then
    printf 'ok: Dotfiles (dry-run; no files changed)\n'
  elif [[ ${DOTFILES_BOOTSTRAP:-0} != 1 ]]; then
    printf 'ok: Dotfiles\n'
    printf 'info: restart Codex to apply configuration changes; see README.md > Codex の設定\n'
  fi
}

main "$@"
