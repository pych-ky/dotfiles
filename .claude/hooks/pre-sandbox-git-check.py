#!/usr/bin/env python3
"""Claude Code のサンドボックス下で保護ファイルを壊し得る git 操作の実行形を検査"""

import importlib.util
import json
import os
import sys
from pathlib import Path

# 作業ツリー上の .zshrc・.claude/ 等の保護ファイルを書き換え得る git サブコマンド
TREE_WRITE_SUBCOMMANDS = {
    "am", "apply", "checkout", "cherry-pick", "merge", "pull",
    "rebase", "reset", "restore", "revert", "submodule", "switch",
}
STASH_READ_ACTIONS = {"list", "show"}
WORKTREE_WRITE_ACTIONS = {"add", "move", "prune", "remove", "repair"}
GIT_VALUE_OPTIONS = {
    "-C", "-c", "--config-env", "--exec-path", "--git-dir",
    "--list-cmds", "--namespace", "--super-prefix", "--work-tree",
}

CHAINED_REASON = (
    "sandbox-git-guard: ブランチ切替や作業ツリーを変更する git 操作を他コマンドと連結すると、"
    "サンドボックス除外が効かず .zshrc や .claude/ などの保護ファイルが古いまま残るか、"
    "不要なコマンドまでサンドボックス外で動きます。他のコマンドと分け、単独の git コマンドで実行してください"
    "（別フォルダでは git -C <dir> ... を単独で実行し、Bash ツール引数に dangerouslyDisableSandbox: true を指定してください）。"
)
PREFIXED_REASON = (
    "sandbox-git-guard: git -C やオプション・前置付きでブランチ切替や作業ツリー変更を行うと "
    "excludedCommands が効かず、.zshrc や .claude/ などの保護ファイルが古いまま残ります。"
    "Bash ツール引数に dangerouslyDisableSandbox: true を指定して再実行してください。"
)


def load_guard():
    """シェル構文のトークナイザを共通ガードから読み込む"""
    source = Path(__file__).resolve().with_name("pre-bash-guard.py")
    spec = importlib.util.spec_from_file_location("pre_bash_guard", source)
    guard = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(guard)
    return guard


def git_tree_write_info(guard, argv):
    """保護ファイルを書き換え得る git 操作なら (グローバルオプション・前置の有無) を返し、対象外なら None"""
    if not argv:
        return None
    start = guard.wrapped_command_index(argv)
    if start >= len(argv):
        return None
    if os.path.basename(argv[start]).casefold() != "git":
        return None

    args = argv[start + 1:]
    if "--help" in args or "-h" in args:
        return None

    index = 0
    has_global_opts = start > 0
    while index < len(args) and args[index].startswith("-"):
        option = args[index]
        if option == "--":
            return None
        has_global_opts = True
        if "=" in option:
            index += 1
        elif option in GIT_VALUE_OPTIONS:
            index += 2
        else:
            index += 1

    if index >= len(args):
        return None
    subcommand = args[index].casefold()
    rest = [arg for arg in args[index + 1:] if not arg.startswith("-")]
    if subcommand in TREE_WRITE_SUBCOMMANDS:
        return has_global_opts
    if subcommand == "stash":
        return has_global_opts if (not rest or rest[0].casefold() not in STASH_READ_ACTIONS) else None
    if subcommand == "worktree":
        return has_global_opts if (rest and rest[0].casefold() in WORKTREE_WRITE_ACTIONS) else None
    return None


def parse_commands(guard, text):
    """コマンド文字列から (単純コマンド情報リスト, 複合構文の有無) を返す"""
    commands = []
    compound = False
    argv, lives, redirect = [], [], None
    for token in guard.tokenize(guard.HEREDOC.sub(guard.strip_heredoc, text)) + ["\n"]:
        if isinstance(token, tuple):
            value, live = token
            if value.startswith("\0"):
                live = bytes.fromhex(value[1:]).decode("utf-8", "surrogatepass")
            lives.append(live)
            if redirect is None:
                argv.append(value)
            redirect = None
        elif "<" in token or ">" in token:
            redirect = token
        else:
            if token in {"(", ")", "|", "&", "&&", "||", ";", ";;"}:
                compound = True
            has_prefix = False
            while argv and (argv[0] in guard.KEYWORDS or guard.ASSIGNMENT.match(argv[0])):
                has_prefix = True
                del argv[0]
            for live in lives:
                for body in guard.substitutions(live):
                    sub_cmds, _ = parse_commands(guard, body)
                    if sub_cmds:
                        compound = True
                        commands.extend(sub_cmds)
            if argv:
                commands.append((argv, has_prefix))
            argv, lives, redirect = [], [], None
    return commands, compound or len(commands) > 1


def check_command(guard, command, unsandboxed):
    """拒否すべき理由があれば返し、問題なければ None"""
    commands, is_compound = parse_commands(guard, command)
    matches = []
    for argv, has_prefix in commands:
        info = git_tree_write_info(guard, argv)
        if info is not None:
            matches.append(info or has_prefix)
    if not matches:
        return None
    if is_compound:
        return CHAINED_REASON
    if matches[0] and not unsandboxed:
        return PREFIXED_REASON
    return None


def main():
    """Claude Code の Bash ツール入力を検査し、必要なら deny を返す"""
    try:
        event = json.load(sys.stdin)
        if event["tool_name"] != "Bash":
            return 0
        tool_input = event["tool_input"]
        reason = check_command(
            load_guard(),
            tool_input["command"],
            tool_input.get("dangerouslyDisableSandbox") is True,
        )
        if reason:
            json.dump({
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
    except Exception:
        print("pre-sandbox-git-check: 入力を安全に解析できませんでした。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
