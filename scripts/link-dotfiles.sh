#!/usr/bin/env bash
# dotfiles の配置・退避

set -euo pipefail

script="$(readlink -f "${BASH_SOURCE[0]}")"
repo_dir="${script%/*/*}"
backup_root="$HOME/.dotfiles-backup"
backup_dir=
backup_label=backup
dry_run=0
only=
backup_diffs=()

# shellcheck source=lib/setup-common.sh
source "$repo_dir/lib/setup-common.sh"

# 使い方を表示
usage() {
  cat <<'EOF'
使い方: ./scripts/link-dotfiles.sh [--claude-settings-only | --agent-instructions-only | --opencode-only] [--dry-run] [-h | --help]

$HOME 配下へリンク・コピーし、置き換える実体は ~/.dotfiles-backup/<timestamp>/ へ退避。

オプション:
  --claude-settings-only     Claude のユーザー設定・managed 設定だけ反映
  --agent-instructions-only  エージェントの規約だけ反映
  --opencode-only            OpenCode だけ反映
  --dry-run                  変更せず実行内容を表示
  -h, --help                 ヘルプを表示して終了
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

# 退避先とリポジトリ版との差異を表示
report_backups() {
  if [[ ${DOTFILES_BOOTSTRAP:-0} == 1 ]] && ((dry_run == 0 && ${#backup_diffs[@]} > 0)); then
    printf 'warning: review files with local changes (%d) in ~/%s\n' \
      "${#backup_diffs[@]}" "${backup_dir#"$HOME"/}" >&2
    return
  fi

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

  if [[ "$source" != /* ]]; then
    source="$repo_dir/$source"
    if [[ ! -r "$source" || ("$mode" == copy && ! -f "$source") ]]; then
      printf 'error: cannot read dotfiles source: %s\n' "$source" >&2
      return 1
    fi
  fi
  if [[ "$mode" == link ]]; then
    is_correct_symlink "$target" "$source" && return 0
  elif [[ -f "$target" && ! -L "$target" ]] && cmp -s "$source" "$target"; then
    return 0
  fi

  run mkdir -p "${target%/*}" || return
  if [[ -L "$target" && "$mode" != generated ]]; then
    run rm "$target" || return
  elif [[ -e "$target" && ! -L "$target" ]]; then
    if [[ -z "$backup_dir" ]]; then
      backup_dir="$backup_root/$(date +%Y%m%d%H%M%S)"
      run mkdir -m 700 "$backup_dir" || return
    fi
    backup="$backup_dir/${target#"$HOME"/}"
    run mkdir -p "${backup%/*}" || return
    if [[ "$mode" == generated ]]; then
      run cp -p "$target" "$backup" || return
    else
      diff -rq "$target" "$source" >/dev/null 2>&1 ||
        backup_diffs+=("$target ($backup_label: $backup)")
      run mv "$target" "$backup" || return
    fi
  fi

  if [[ "$mode" == generated ]]; then
    # 旧リンクの参照先には書き込まず、生成済みのファイルで置き換える
    run mv -f "$source" "$target" || return
    ((dry_run)) || printf 'changed: generated %s\n' "$target"
  elif [[ "$mode" == copy ]]; then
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

  if [[ ! -f "$source" ]]; then
    printf 'error: expected a Codex base config file: %s\n' "$source" >&2
    return 1
  fi
  is_correct_symlink "$target" "$source" && return 0
  if [[ -e "$target" || -L "$target" ]]; then
    printf 'error: existing file or symlink: %s\n' "$target" >&2
    printf '       move or remove it before installing the Codex base config symlink\n' >&2
    return 1
  fi

  run sudo mkdir -p "${target%/*}" || return
  run sudo ln -s "$source" "$target" || return
  ((dry_run)) || printf 'changed: linked %s -> %s\n' "$target" "$source"
}

# 配置先の Cua Driver の起動設定を含めて Orca 用プロファイルを生成・配置
# Codex はモデルの保存時にプロファイル単体で Cua Driver の起動方法を検証する
install_orca_codex_profile() {
  local home="$1" profile status=0
  profile="$(mktemp)" || return
  python3.14 - "$repo_dir" "$HOME/$home" >"$profile" <<'PYTHON' || status=$?
import json
from pathlib import Path
import sys
import tomllib

repo, home = map(Path, sys.argv[1:])


# 指定した設定ファイルから Cua Driver の設定を取得
def cua_driver(path):
    if not path.is_file():
        return {}
    try:
        config = tomllib.loads(path.read_text())
    except (OSError, tomllib.TOMLDecodeError) as error:
        sys.exit(f"error: {path}: {error}")
    return config.get("mcp_servers", {}).get("cua-driver", {})


server = cua_driver(repo / "etc/codex/config.toml") | cua_driver(home / "config.toml")
command = server["command"]
args = server.get("args", [])
print((repo / ".codex/orca.config.toml").read_text())
print("[mcp_servers.cua-driver]")
print(f'command = {json.dumps(command, ensure_ascii=False)}')
if "args" in server:
    print(f'args = {json.dumps(args, ensure_ascii=False)}')

# 起動方法が同じ場合だけ、このプロファイルに保存された承認設定を引き継ぐ
current = cua_driver(home / "orca.config.toml")
if (
    "url" not in current
    and current.get("command", command) == command
    and current.get("args", args) == args
):
    for name, tool in current.get("tools", {}).items():
        if "approval_mode" in tool:
            key = name if name.isascii() and name.isidentifier() else json.dumps(name, ensure_ascii=False)
            print(f"\n[mcp_servers.cua-driver.tools.{key}]")
            print(f'approval_mode = {json.dumps(tool["approval_mode"])}')
PYTHON
  if ((status == 0)); then
    install_file copy "$profile" "$home/orca.config.toml" || status=$?
  fi
  rm -f -- "$profile"
  return "$status"
}

# JSON の更新結果を一時ファイルから配置し、失敗時は一時ファイルを片付ける
update_user_settings() {
  local target="$1" label="$2" initial="$3" merge="$4"
  local matches temporary_settings
  shift 4

  matches="$(setup_filter_settings "$target" "$initial" ". == ($merge)" "$@")" || return
  [[ "$matches" != true ]] || return 0
  if ((dry_run)); then
    printf 'info: would configure %s: %s\n' "$label" "$target"
    return 0
  fi

  mkdir -p "${target%/*}" || return
  temporary_settings="$(mktemp "$target.XXXXXX")" || return
  if ! setup_filter_settings "$target" "$initial" "$merge" "$@" -e >"$temporary_settings" ||
    ! mv -- "$temporary_settings" "$target"; then
    rm -f -- "$temporary_settings"
    return 1
  fi
  printf 'changed: configured %s: %s\n' "$label" "$target"
}

# Claude のユーザー設定へ Playwright MCP の設定を反映
configure_claude_browser() {
  update_user_settings "$HOME/.claude/settings.json" "Playwright MCP settings" '{}' \
    ".env += (\$repo[0].env | with_entries(select(.key | startswith(\"PLAYWRIGHT_MCP_\"))))" \
    "$repo_dir/etc/claude-code/settings.json"
}

# エージェントが保存した項目を保ち、管理する設定だけを反映
# Copilot が書き込むプラグイン登録を公開リポジトリへ入れないため、リンクにしない
configure_agent_settings() {
  local source="$repo_dir/$1" user_settings="$HOME/$1" label="$2"
  local initial='{}' merge="(. * \$repo[0])"
  local inputs=("$source")
  case "$1" in
  .codex/keybindings.json)
    initial='[]'
    merge="reduce \$repo[0][] as \$binding (.;
      if any(.[]; .key == \$binding.key and .command != \$binding.command)
      then error(\"conflicting shortcut: \(\$binding.key)\")
      else map(select(.command != \$binding.command)) + [\$binding] end)"
    ;;
  .copilot/settings.json)
    # 削除したフックイベントが実環境に残らないよう hooks はリポジトリ側で置き換える
    merge="(. * \$repo[0]) | .hooks = \$repo[0].hooks"
    ;;
  .gemini/antigravity-cli/settings.json)
    # サンドボックスでは絶対パスを使い、端末側の許可・拒否ルールも残す
    # ブラウザ・画面を操作する MCP の許可だけは、自動判定のフックが落ちたときに素通りするため残さない
    inputs+=(--rawfile paths "${source%/*}/denied-paths")
    merge="(.permissions.allow // []) as \$allow | . * \$repo[0]
    | .permissions.allow = (.permissions.allow + \$allow
      | map(select(test(\"^mcp\\\\((\\\\*|playwright-|cua-driver)\") | not)) | unique)
    | .permissions.deny |= ((. // []) + [
      \$paths | split(\"\\n\")[] | select(length > 0) as \$path |
      (\"read_file\", \"write_file\") + \"(\(\$ENV.HOME)/\(\$path))\"
    ] | unique)"
    ;;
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

  update_user_settings "$user_settings" "$label" "$initial" "$merge" "${inputs[@]}" || failed_items+=("$label")
}

# OpenCode の設定と実行ガードを配置
install_opencode() {
  local config=.config/opencode cli=/opt/homebrew/bin/opencode
  # 常駐サーバーは CLI の環境変数を引き継がない
  if [[ -x "$cli" ]]; then
    if [[ "$("$cli" service get env OPENCODE_DISABLE_PROJECT_CONFIG)" != 1 ]]; then
      run "$cli" service set env OPENCODE_DISABLE_PROJECT_CONFIG 1 || return
    fi
    if [[ "$("$cli" service get env SHELL)" != "$HOME/$config/plugins/dotfiles/bash" ]]; then
      run "$cli" service set env SHELL "$HOME/$config/plugins/dotfiles/bash" || return
    fi
  fi
  # 自動接続は認証やアプリの起動が不要なドキュメント検索に限る
  install_file link "$HOME/.config/agents/AGENTS.md" "$config/AGENTS.md" &&
    install_file link "$config/plugins/dotfiles" "$config/plugins/dotfiles" &&
    install_file link "$config/plugins/effort" "$config/plugins/effort" &&
    install_file link ".local/bin/opencode" ".local/bin/opencode" &&
    install_file link ".local/bin/delegate-opencode" ".local/bin/delegate-opencode" &&
    update_user_settings "$HOME/$config/opencode.json" "OpenCode" '{}' "
      . * \$repo[0]
      | .shell = (\$ENV.HOME + \"/.config/opencode/plugins/dotfiles/bash\")
      | .mcp.servers += (\$shared[0].mcpServers | with_entries(
          .value |= (if .serverUrl then {type:\"remote\", url:.serverUrl}
            else {type:\"local\", command:([.command] + (.args // [])), environment:(.env // {})}
            end)
          | .value.disabled = (.key != \"microsoft-docs\")
        ))" "$repo_dir/$config/opencode.json" --slurpfile shared "$repo_dir/.gemini/config/mcp_config.json"
}

# Antigravity の追加分は生成時に照合したファイルだけを更新・削除する
install_antigravity_rules() {
  local dir="$1" rules=".gemini/config/rules" file
  for file in "$dir"/dotfiles-agents-*.md; do
    [[ -f "$file" ]] || continue
    install_file generated "$file" "$rules/${file##*/}" || return
  done
  while IFS= read -r file; do
    run rm "$HOME/$rules/$file" || return
  done <"$dir/obsolete"
}

# Antigravity は24,000バイトを超えるルールファイルの末尾を切り捨てるため、結合した規約を必要な数に分ける
install_agent_instructions() {
  local split_dir status=0
  local agents="$HOME/.config/agents"
  local sources=("$repo_dir/.config/agents/AGENTS.md")
  # リンク切れのときは追記を落とさず、awk の読み取りエラーで止める
  local extra="$agents/AGENTS.local.md"
  [[ ! -e "$extra" && ! -L "$extra" ]] || sources+=("$extra")
  split_dir="$(mktemp -d)" || return
  # 追記の表題を共通規約の節にする
  LC_ALL=C awk '
    FNR == 1 && NR > 1 { print ""; sub(/^# /, "## ") }
    { print }
  ' "${sources[@]}" >"$split_dir/combined.md" &&
    python3.14 "$repo_dir/scripts/agent-instructions.py" "$split_dir" &&
    chmod 600 "$split_dir/"*.md &&
    install_file generated "$split_dir/combined.md" ".config/agents/AGENTS.md" &&
    install_file generated "$split_dir/AGENTS.md" ".gemini/AGENTS.md" &&
    install_file generated "$split_dir/GEMINI.md" ".gemini/GEMINI.md" &&
    install_antigravity_rules "$split_dir" || status=$?
  rm -rf -- "$split_dir"
  ((status == 0)) || return "$status"

  # 規約から引用する参照ファイルを規約と同じ場所に置く
  local reference
  for reference in "$repo_dir"/.config/agents/*.md; do
    [[ "${reference##*/}" == AGENTS.md ]] ||
      install_file link ".config/agents/${reference##*/}" ".config/agents/${reference##*/}" || return
  done

  install_file link "scripts/link-dotfiles.sh" ".local/bin/link-dotfiles" &&
    install_file link ".config/agents/check-git-name.py" ".config/agents/check-git-name.py" &&
    install_file link ".claude/CLAUDE.global.md" ".claude/CLAUDE.md" &&
    install_file link "$agents/AGENTS.md" ".hermes/SOUL.md" &&
    install_file link "$agents/AGENTS.md" ".copilot/copilot-instructions.md" &&
    install_file link "$agents/AGENTS.md" ".codex/AGENTS.md"
}

# dotfiles が配置した後に変更されていない managed 設定だけ更新
install_claude_managed_config() {
  local source="$repo_dir/etc/claude-code/settings.json"
  local target="/Library/Application Support/ClaudeCode/managed-settings.json"
  # 組織配布やほかの変更を上書きしないよう、配置した内容のハッシュを残す
  local hash_record="$backup_root/.claude-managed-settings.sha256"
  local source_hash
  local target_hash

  # --claude-settings-only で更新するときも、新しいフックを設定より先に配置する
  local hook
  for hook in .claude/hooks/pre-sandbox-git-check.{py,sh}; do
    install_file link "$hook" "$hook" || return
  done

  source_hash="$(shasum -a 256 "$source" | awk '{print $1}')" || return
  if [[ -e "$target" || -L "$target" ]]; then
    if [[ -L "$target" ]] ||
      ! target_hash="$(shasum -a 256 "$target" 2>/dev/null | awk '{print $1}')" ||
      [[ "$target_hash" != "$(cat "$hash_record" 2>/dev/null)" ]]; then
      printf 'skipped: Claude managed settings (unmanaged or locally modified): %s\n' "$target"
      return 0
    fi
    [[ "$source_hash" != "$target_hash" ]] || return 0
  fi

  jq -se 'length == 1 and (.[0].env | type == "object")' "$source" >/dev/null || return 1
  run sudo mkdir -p "${target%/*}" || return
  run sudo install -m 0644 "$source" "$target" || return
  if ((dry_run)); then
    printf 'info: would record Claude managed settings SHA-256: %s\n' "$hash_record"
  else
    printf '%s\n' "$source_hash" >"$hash_record" || return
    printf 'changed: copied %s <- %s\n' "$target" "$source"
  fi
}

# コマンドのガードを登録したエージェントの設定に、投稿の検査も登録されているか確認
check_post_guards() {
  local file hook status=0
  while IFS= read -r file; do
    for hook in pre-gh-pr-check pre-mcp-post-check; do
      grep -q "$hook" "$repo_dir/$file" && continue
      printf 'error: %s registers a command guard without %s\n' "$file" "$hook" >&2
      status=1
    done
  done < <(git -C "$repo_dir" grep --untracked -lE 'pre-(bash|tool)-guard' -- '*.json' '*.toml' '*.yaml' '*.yml' '.config/opencode/plugins/*/server.js')
  return "$status"
}

# dotfiles を配置・退避
main() {
  while (($#)); do
    case "$1" in
    --dry-run)
      dry_run=1
      backup_label='planned backup'
      ;;
    --claude-settings-only | --agent-instructions-only | --opencode-only)
      if [[ -n "$only" && "$only" != "$1" ]]; then
        usage >&2
        return 2
      fi
      only="$1"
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
  ((dry_run)) || (umask 077 && mkdir -p "$backup_root")

  if [[ "$only" == --agent-instructions-only ]]; then
    install_agent_instructions
    return
  fi
  if [[ "$only" == --claude-settings-only ]]; then
    configure_claude_browser
    install_claude_managed_config
    if ((dry_run)); then
      printf 'ok: Claude Code settings (dry-run; no files changed)\n'
    else
      printf 'ok: Claude Code settings\n'
    fi
    return 0
  fi

  check_post_guards || return 1

  if [[ "$only" == --opencode-only ]]; then
    install_opencode
    return
  fi

  local files=(
    ## シェル

    ".bash_profile"
    ".bashrc"
    ".shell/functions/claude.sh"
    ".shell/functions/codex.sh"
    ".shell/functions/ghq.sh"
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

    ".claude/hooks/approval-language-check.py"
    ".claude/hooks/approval-language-check.sh"
    ".claude/hooks/pre-bash-guard.py"
    ".claude/hooks/pre-bash-guard.sh"
    ".claude/hooks/pre-gh-pr-check.py"
    ".claude/hooks/pre-gh-pr-check.sh"
    ".claude/hooks/pre-mcp-post-check.py"
    ".claude/hooks/pre-mcp-post-check.sh"
    ".claude/hooks/statusline.sh"
    ".claude/hooks/stop-diff-check.py"
    ".claude/hooks/stop-diff-check.sh"
    ".claude/hooks/stop-language-check.py"
    ".claude/hooks/stop-language-check.sh"
    ".copilot/statusline.sh"
    ".gemini/antigravity-cli/action-judge.py"
    ".gemini/antigravity-cli/context-budget-guard.py"
    ".gemini/antigravity-cli/pre-tool-guard.py"
    ".gemini/antigravity-cli/statusline.py"
    ".gemini/config/rules/orca.md"
    ".hermes/hooks/pre-tool-guard.py"
    ".hermes/hooks/pre-tool-guard.sh"
    ".hermes/prefill-messages.json"
    ".local/bin/check-local-context"
    ".local/bin/gh"
    ".local/bin/start-cua-driver-mcp"
    ".local/bin/start-playwright-extension-mcp"
  )

  local file
  local failed_items=()

  for file in "${files[@]}"; do
    install_and_record link "$file"
  done
  install_agent_instructions || failed_items+=("Agent instructions")
  install_opencode || failed_items+=("OpenCode")

  configure_claude_browser || failed_items+=("Claude browser settings")
  install_claude_managed_config || failed_items+=("Claude managed settings")
  configure_agent_settings ".codex/keybindings.json" "Codex shortcuts"
  configure_agent_settings ".copilot/settings.json" "Copilot settings"
  configure_agent_settings ".gemini/antigravity-cli/settings.json" "Antigravity settings"
  configure_agent_settings ".gemini/config/hooks.json" "Antigravity hooks"
  configure_agent_settings ".gemini/config/mcp_config.json" "Antigravity MCP"

  # アプリがリンク先の変更を検知しないためコピー
  local computer_use_approvals="Library/Group Containers/2DC432GLL2.com.openai.sky.CUAService/Library/Application Support/Software/ComputerUseAppApprovals.json"
  install_and_record copy "macos/computer-use-app-approvals.json" "$computer_use_approvals"

  # Browser Use はリンク非対応、CLI・Orca プロファイルはアプリがモデル切替を保存するためコピー
  for file in .codex/browser/config.toml .codex/cli.config.toml; do
    install_and_record copy "$file"
  done
  local orca_dir="Library/Application Support/orca" orca_home
  local orca_homes=(".codex" "$orca_dir/codex-runtime-home/home")
  # Orca に Codex のアカウントを登録すると、アカウントごとのホームのプロファイルが使われる
  for orca_home in "$HOME/$orca_dir"/codex-accounts/*/home; do
    [[ -d "$orca_home" ]] || continue
    orca_homes+=("${orca_home#"$HOME"/}")
  done
  for orca_home in "${orca_homes[@]}"; do
    install_orca_codex_profile "$orca_home" || failed_items+=("$orca_home/orca.config.toml")
  done

  # アプリの保存でリンクが外れるためコピー
  install_and_record copy ".orca/keybindings.json"

  link_codex_system_config || failed_items+=("/etc/codex/config.toml")

  report_backups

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
