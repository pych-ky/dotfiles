#!/usr/bin/env python3
"""gh pr・gh issue と orca linear の投稿の実行前に本文・タイトルを検査する PreToolUse フック（--wrap は gh のラッパー用）"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

GH_POST_ACTIONS = {
    "pr": frozenset({"create", "new", "edit", "comment", "review", "close", "reopen", "merge"}),
    "issue": frozenset({"create", "new", "edit", "comment", "close", "reopen"}),
}
# 宛先のリポジトリによらず検査する Linear への投稿
ORCA_LINEAR_POST_ACTIONS = frozenset({"create", "save-issue", "attach", "comment add", "comment edit"})
ORCA_VALUE_OPTS = frozenset({"--environment", "--pairing-code", "--workspace"})
# 値の全体が変数の参照だけで、実行するまで内容が決まらないもの
FULL_VAR_RE = re.compile(r"^\s*\$\{?[A-Za-z_]\w*\}?\s*$")
# 投稿コマンドのオプションと、値の種類（ラベルの末尾にも使う）
OPTION_KINDS = {
    "-R": "repo", "--repo": "repo",
    "-t": "--title", "--title": "--title", "--subject": "--subject",
    "-b": "--body", "--body": "--body", "--description": "--description",
    "-F": "--body-file", "--body-file": "--body-file",
    "<<<": "stdin",
}
ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC_OP_RE = re.compile(r"(?<!<)<<(?!<)-?\s*(?:'([^']+)'|\"([^\"]+)\"|\\?([A-Za-z0-9_.-]+))")
PR_URL_RE = re.compile(r"https?://([^/]+/[^/]+/[^/]+)/(?:pull|issues)/\d+")


def load_module(name: str, source: Path) -> Any:
    """リポジトリ内の別のフックの読み込み"""
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    # dataclass の型解決にモジュールの登録が必要
    sys.modules[spec.name] = module
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def load_engine() -> Any:
    """リポジトリの git-hooks にある検出エンジンの読み込み"""
    return load_module("deny_local_context", Path(__file__).resolve().parents[2] / "git-hooks/deny_local_context.py")


def extract_heredocs(command: str) -> tuple[str, list[str]]:
    """コマンド文字列からヒアドキュメント本体を抽出し、残りのコマンド行と本文一覧を返す"""
    lines = command.splitlines()
    cmd_lines: list[str] = []
    bodies: list[str] = []
    idx = 0
    while idx < len(lines):
        line = lines[idx]
        cmd_lines.append(line)
        markers = [m.group(1) or m.group(2) or m.group(3) for m in HEREDOC_OP_RE.finditer(line)]
        idx += 1
        for marker in markers:
            buf: list[str] = []
            while idx < len(lines):
                if lines[idx].strip() == marker:
                    idx += 1
                    break
                buf.append(lines[idx])
                idx += 1
            if buf:
                bodies.append("\n".join(buf))
    return "\n".join(cmd_lines), bodies


def split_shell_commands(guard: Any, command_text: str) -> list[list[tuple[str, str]] | str]:
    """コマンド単位の語（引用を解除した値, シェルが展開する部分）の列と、サブシェルの区切りへ分割"""
    items: list[list[tuple[str, str]] | str] = []
    current: list[tuple[str, str]] = []
    for token in [*guard.tokenize(command_text.replace("\\\n", "")), "\n"]:
        if isinstance(token, tuple):
            current.append(token)
            # 外側の語に含まれるファイル名を先の操作と数えないよう、置換の中のコマンドを先に並べる
            for body in guard.substitutions(token[1]):
                items += ["(", *split_shell_commands(guard, body), ")"]
        elif "<" in token or ">" in token:
            current.append((token, ""))
        else:
            if current:
                items.append(current)
                current = []
            if token in {"(", ")"}:
                items.append(token)
    return items


def skip_orca_options(argv: list[str], pos: int) -> int:
    """orca のサブコマンド前に置かれたオプションを読み飛ばす"""
    while pos < len(argv) and argv[pos].startswith("-"):
        pos += 2 if argv[pos] in ORCA_VALUE_OPTS else 1
    return pos


def post_action(argv: list[str]) -> tuple[str, int, bool] | None:
    """投稿コマンドなら (ラベル, 引数の開始位置, 宛先によらず検査するか) を返す"""
    name = Path(argv[0]).name
    if name == "gh" and argv[1:2] and argv[1] in GH_POST_ACTIONS:
        # -R は pr・issue の直後にも置ける
        pos = 2
        while pos < len(argv) and argv[pos].startswith("-"):
            pos += 2 if argv[pos] in {"-R", "--repo"} else 1
        if pos < len(argv) and argv[pos] in GH_POST_ACTIONS[argv[1]]:
            return f"gh {argv[1]} {argv[pos]}", 2, False
    if name == "orca":
        pos = skip_orca_options(argv, 1)
        if pos < len(argv) and argv[pos] == "linear":
            sub_pos = skip_orca_options(argv, pos + 1)
            for size in (2, 1):
                if " ".join(argv[sub_pos : sub_pos + size]) in ORCA_LINEAR_POST_ACTIONS:
                    return "orca linear " + " ".join(argv[sub_pos : sub_pos + size]), pos + 1, True
    return None


def post_options(argv: list[str], start: int, action: str) -> list[tuple[str, str, int]]:
    """投稿コマンドの引数から (種類, 値, 値の位置) を順に抽出（種類は OPTION_KINDS の値と --comment・url）"""
    kinds = OPTION_KINDS
    # -c は close・reopen では本文、pr review では値のないフラグ
    if action.endswith((" close", " reopen")):
        kinds = kinds | {"-c": "--comment", "--comment": "--comment"}
    items: list[tuple[str, str, int]] = []
    idx = start
    while idx < len(argv):
        arg = argv[idx]
        val: str | None = None
        opt = arg
        val_idx = idx
        if arg.startswith("--") and "=" in arg:
            opt, val = arg.split("=", 1)
        elif len(arg) > 2 and arg[:2] in kinds:
            opt = arg[:2]
            val = arg[3:] if arg[2] == "=" else arg[2:]

        if kind := kinds.get(opt):
            if val is None and idx + 1 < len(argv):
                idx += 1
                val = argv[idx]
                val_idx = idx
            if val:
                items.append((kind, val, val_idx))
        elif match := PR_URL_RE.match(arg):
            items.append(("url", match.group(1), idx))
        idx += 1
    return items


def parse_gh_pr_invocations(
    command: str,
    initial_cwd: Path,
) -> list[tuple[Path, str, list[tuple[str, str]], list[tuple[str, Path, bool]], bool]]:
    """コマンド列から (cwd, repo_spec, [(label, text), ...], [(label, 本文ファイル, 実行前に読めないか), ...], 宛先によらず検査するか) を抽出"""
    cmd_text, heredoc_bodies = extract_heredocs(command)
    guard = load_module("pre_bash_guard", Path(__file__).resolve().with_name("pre-bash-guard.py"))

    cwd = initial_cwd
    cwd_stack: list[Path] = []
    seen_words: list[str] = []
    invocations: list[tuple[Path, str, list[tuple[str, str]], list[tuple[str, Path, bool]], bool]] = []

    for tokens in split_shell_commands(guard, cmd_text):
        if tokens == "(":
            cwd_stack.append(cwd)
            continue
        if tokens == ")":
            if cwd_stack:
                cwd = cwd_stack.pop()
            continue

        pos = 0
        while pos < len(tokens) and (
            ASSIGNMENT_RE.match(tokens[pos][0])
            or tokens[pos][0] in guard.KEYWORDS | {"command", "env", "nohup", "time"}
        ):
            pos += 1
        cmd_tokens = tokens[pos:]
        argv = [value for value, _ in cmd_tokens]
        earlier_words = list(seen_words)
        seen_words.extend(value for value, _ in tokens)
        if not argv:
            continue

        if argv[0] == "cd":
            dest = argv[1] if len(argv) > 1 and not argv[1].startswith("-") else "~"
            candidate = Path(dest).expanduser()
            if not candidate.is_absolute():
                candidate = cwd / candidate
            if candidate.is_dir():
                cwd = candidate.resolve()
            continue

        matched = post_action(argv)
        if not matched:
            continue

        action, idx, any_repo = matched
        repo_spec = ""
        url_repo = ""
        texts: list[tuple[str, str]] = []
        files: list[tuple[str, Path, bool]] = []
        used_heredoc = False
        stdin_text = False
        for kind, val, val_idx in post_options(argv, idx, action):
            label = f"{action} {kind}"
            live = cmd_tokens[val_idx][1]
            is_dynamic = bool(guard.substitutions(live) or (FULL_VAR_RE.match(val) and live.endswith(val)))
            if kind == "repo":
                repo_spec = val
            elif kind == "url":
                url_repo = val
            elif kind == "stdin":
                stdin_text = True
                if is_dynamic:
                    files.append((label, cwd, True))
                else:
                    texts.append((label, val))
            elif kind == "--body-file" and val == "-":
                used_heredoc = True
            elif kind == "--body-file":
                # 前のコマンドかヒアドキュメントの本文がパスに触れていれば、実行時には内容が変わり得る
                pattern = rf"(?<![\w.-]){re.escape(Path(val).name)}(?![\w.-])"
                earlier = heredoc_bodies + earlier_words
                touched = any(re.search(pattern, text) for text in earlier)
                files.append((f"{label}:{val}", cwd / Path(val).expanduser(), touched))
            elif kind != "--title" and "<<" in val and heredoc_bodies:
                texts.append((label, val))
                used_heredoc = True
            elif is_dynamic:
                files.append((label, cwd, True))
            else:
                texts.append((label, val))

        if used_heredoc and heredoc_bodies:
            for h_idx, body in enumerate(heredoc_bodies, start=1):
                texts.append((f"{action} heredoc#{h_idx}", body))
        elif used_heredoc and not stdin_text:
            # パイプやリダイレクトで渡す本文は、実行前に読めない
            files.append((f"{action} --body-file:-", cwd, True))

        if texts or files:
            # gh は -R より PR・Issue の URL の宛先を優先する
            invocations.append((cwd, url_repo or repo_spec, texts, files, any_repo))

    return invocations


def extract_event_command(payload: dict[str, Any], *, antigravity: bool) -> tuple[str, Path] | None:
    """フック入力からシェルコマンドと実行場所を取り出す"""
    if antigravity:
        tool_call = payload.get("toolCall") or {}
        if tool_call.get("name") != "run_command":
            return None
        args = tool_call.get("args") or {}
        # Cwd を省くと最初のワークスペースで実行される
        base = payload.get("cwd") or (payload.get("workspacePaths") or [os.getcwd()])[0]
        return str(args.get("CommandLine") or ""), Path(base, args.get("Cwd") or "")
    if payload.get("tool_name") != "Bash":
        return None
    return str((payload.get("tool_input") or {}).get("command") or ""), Path(payload.get("cwd") or os.getcwd())


def find_violation(payload: dict[str, Any], *, antigravity: bool) -> str | None:
    """対象リポジトリへの PR・Issue の本文・タイトルに含めない記述があれば拒否理由を返す"""
    extracted = extract_event_command(payload, antigravity=antigravity)
    if not extracted:
        return None
    command, initial_cwd = extracted
    # gh も orca も含まない大多数のコマンドはエンジンを読み込まずに通す
    if "gh" not in command and "orca" not in command:
        return None
    return check_invocations(parse_gh_pr_invocations(command, initial_cwd))


def check_invocations(
    invocations: list[tuple[Path, str, list[tuple[str, str]], list[tuple[str, Path, bool]], bool]],
) -> str | None:
    """検査対象あての投稿の本文・タイトルに含めない記述があれば拒否理由を返す"""
    if not invocations:
        return None

    engine = load_engine()
    config = engine.load_rules()
    if config is None:
        return None
    findings: list[Any] = []
    judge_items: list[tuple[str, str]] = []
    for cwd, repo_spec, texts, files, any_repo in invocations:
        repo_root = None
        if not any_repo:
            repo_root, remote_spec = engine.resolve_repo_arg(repo_spec or None, cwd)
            if not engine.resolve_target(config, repo_root=repo_root, remote_url=remote_spec):
                continue
        # 本文ファイルは送信先が対象と分かってから読む
        for label, path, touched in files:
            content = None if touched else engine.read_text_file(path)
            if content is None:
                # 同じ入力で作成・更新するファイルや、変数・コマンドの出力・標準入力で渡す内容は、実行前に検査できない
                return (
                    f"local-context-guard: {label} の内容を実行前に検査できません。"
                    "本文はファイルに先に用意して実際のパスを指定し、タイトルは文字列をそのまま指定して、別に実行してください。"
                    "close・reopen のコメントは、先に gh pr comment・gh issue comment の --body-file で投稿してください。"
                )
            texts.append((label, content))
        for label, content in texts:
            findings.extend(engine.check_text(config, content, repo_root=repo_root, label=label))
            judge_items.append((label, engine.judge_text(config, label, content.splitlines())))
    if not findings:
        findings = engine.judge_findings(config, judge_items, strict=True)
    return engine.format_findings(findings, config.rules_path) if findings else None


def emit_decision(reason: str | None, *, agent: str) -> None:
    """判定の出力（Antigravity は毎回、ほかのエージェントは拒否するときだけ）"""
    if agent == "--antigravity":
        decision = {"decision": "deny", "reason": reason} if reason else {"decision": "allow"}
        print(json.dumps(decision, ensure_ascii=False))
    elif reason:
        decision = {"permissionDecision": "deny", "permissionDecisionReason": reason}
        # Copilot CLI は判定を最上位から読む
        if agent != "--copilot":
            decision = {"hookSpecificOutput": {"hookEventName": "PreToolUse", **decision}}
        print(json.dumps(decision, ensure_ascii=False))


def run_wrapped(real: str, args: list[str]) -> int:
    """投稿の本文・タイトルを検査してから gh の実体を実行"""
    argv = ["gh", *args]
    stdin_data: bytes | None = None
    if matched := post_action(argv):
        action, start, any_repo = matched
        cwd = Path.cwd()
        repos = {"repo": "", "url": ""}
        texts: list[tuple[str, str]] = []
        files: list[tuple[str, Path, bool]] = []
        for kind, val, _ in post_options(argv, start, action):
            label = f"{action} {kind}"
            if kind in repos:
                repos[kind] = val
            elif kind != "--body-file":
                texts.append((label, val))
            elif val != "-":
                files.append((f"{label}:{val}", cwd / Path(val).expanduser(), False))
            elif stdin_data is None:
                # 標準入力の本文は検査のために読み、実体へ同じ内容を渡し直す
                stdin_data = sys.stdin.buffer.read()
                texts.append((f"{label}:-", stdin_data.decode("utf-8", "replace")))
        # gh は -R より PR・Issue の URL の宛先を優先する
        invocation = (cwd, repos["url"] or repos["repo"], texts, files, any_repo)
        if (texts or files) and (reason := check_invocations([invocation])):
            print(reason, file=sys.stderr)
            return 1
    if stdin_data is None:
        os.execv(real, [real, *args])
    return subprocess.run([real, *args], input=stdin_data).returncode


def main() -> int:
    """標準入力のフック JSON を検査し、各エージェントの形式で判定を返す"""
    if sys.argv[1:2] == ["--wrap"]:
        try:
            return run_wrapped(sys.argv[2], sys.argv[3:])
        except Exception as exc:
            print(
                f"local-context-guard: 検査中にエラーが発生したため gh を実行しませんでした（{type(exc).__name__}: {exc}）。",
                file=sys.stderr,
            )
            return 1
    agent = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        reason = find_violation(json.load(sys.stdin), antigravity=agent == "--antigravity")
    except Exception as exc:
        # 検査できないまま PR の本文・コメントを送らないよう止める
        reason = (
            f"local-context-guard: 検査中にエラーが発生したため実行を止めました（{type(exc).__name__}: {exc}）。"
            "原因を直してから実行し直してください。"
        )
    emit_decision(reason, agent=agent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
