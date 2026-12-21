#!/usr/bin/env python3
"""gh pr create / edit / comment の実行前に本文・タイトルを検査する PreToolUse フック"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shlex
import sys
from pathlib import Path
from typing import Any

GH_PR_ACTIONS = frozenset({"create", "edit", "comment"})
ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
HEREDOC_OP_RE = re.compile(r"(?<!<)<<(?!<)-?\s*(?:'([^']+)'|\"([^\"]+)\"|([A-Za-z0-9_.-]+))")
PR_URL_RE = re.compile(r"https?://([^/]+/[^/]+/[^/]+)/pull/\d+")
MIDWORD_HASH_RE = re.compile(r"(?<=\S)#")


def load_engine() -> Any:
    """リポジトリの git-hooks にある検出エンジンの読み込み"""
    source = Path(__file__).resolve().parents[2] / "git-hooks/deny_local_context.py"
    spec = importlib.util.spec_from_file_location("deny_local_context", source)
    module = importlib.util.module_from_spec(spec)
    # dataclass の型解決にモジュールの登録が必要
    sys.modules[spec.name] = module
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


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


def split_shell_commands(command_text: str) -> list[list[str]]:
    """シェル演算子でコマンド単位にトークン列を分割"""
    # bash と同じく語の途中の # はコメントの開始にしない（PR コメントの URL など）
    text = MIDWORD_HASH_RE.sub("\0", command_text.replace("\\\n", ""))
    lex = shlex.shlex(text, posix=True, punctuation_chars=";&|\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    tokens = [tok.replace("\0", "#") for tok in lex]

    commands: list[list[str]] = []
    current: list[str] = []
    for tok in tokens:
        # 隣り合う演算子と改行（&&\n、\n\n など）は1つのトークンになる
        if tok and all(ch in ";&|\n" for ch in tok):
            if current:
                commands.append(current)
                current = []
        else:
            current.append(tok)
    if current:
        commands.append(current)
    return commands


def parse_gh_pr_invocations(
    command: str,
    initial_cwd: Path,
) -> list[tuple[Path, str, list[tuple[str, str]], list[tuple[str, Path, bool]]]]:
    """コマンド列から (cwd, repo_spec, [(label, text), ...], [(label, 本文ファイル, 同じ入力で触れるか), ...]) を抽出"""
    cmd_text, heredoc_bodies = extract_heredocs(command)
    try:
        cmd_list = split_shell_commands(cmd_text)
    except ValueError:
        return []

    cwd = initial_cwd
    invocations: list[tuple[Path, str, list[tuple[str, str]], list[tuple[str, Path, bool]]]] = []

    for cmd_idx, tokens in enumerate(cmd_list):
        pos = 0
        while pos < len(tokens) and (ASSIGNMENT_RE.match(tokens[pos]) or tokens[pos] in {"env", "command"}):
            pos += 1
        argv = tokens[pos:]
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

        if Path(argv[0]).name != "gh":
            continue
        if len(argv) < 3 or argv[1] != "pr" or argv[2] not in GH_PR_ACTIONS:
            continue

        action = argv[2]
        repo_spec = ""
        url_repo = ""
        texts: list[tuple[str, str]] = []
        files: list[tuple[str, Path, bool]] = []
        used_heredoc = False
        idx = 3
        while idx < len(argv):
            arg = argv[idx]
            val: str | None = None
            opt = arg
            if arg.startswith("--") and "=" in arg:
                opt, val = arg.split("=", 1)
            elif len(arg) > 2 and arg[:2] in {"-R", "-t", "-b", "-F"} and arg[2] == "=":
                opt, val = arg[:2], arg[3:]

            if opt in {"-R", "--repo"}:
                if val is None and idx + 1 < len(argv):
                    idx += 1
                    val = argv[idx]
                if val:
                    repo_spec = val
            elif opt in {"-t", "--title"}:
                if val is None and idx + 1 < len(argv):
                    idx += 1
                    val = argv[idx]
                if val:
                    texts.append((f"gh pr {action} --title", val))
            elif opt in {"-b", "--body"}:
                if val is None and idx + 1 < len(argv):
                    idx += 1
                    val = argv[idx]
                if val:
                    texts.append((f"gh pr {action} --body", val))
                    if "<<" in val and heredoc_bodies:
                        used_heredoc = True
            elif opt in {"-F", "--body-file"}:
                if val is None and idx + 1 < len(argv):
                    idx += 1
                    val = argv[idx]
                if val == "-":
                    used_heredoc = True
                elif val:
                    # 前のコマンドかヒアドキュメントの本文がパスに触れていれば、実行時には内容が変わり得る
                    pattern = rf"(?<![\w.-]){re.escape(Path(val).name)}(?![\w.-])"
                    earlier = heredoc_bodies + [tok for prev in cmd_list[:cmd_idx] for tok in prev]
                    touched = any(re.search(pattern, text) for text in earlier)
                    files.append((f"gh pr {action} --body-file:{val}", cwd / Path(val).expanduser(), touched))
            elif arg == "<<<" and idx + 1 < len(argv):
                idx += 1
                texts.append((f"gh pr {action} stdin", argv[idx]))
            elif match := PR_URL_RE.match(arg):
                url_repo = match.group(1)
            idx += 1

        if used_heredoc and heredoc_bodies:
            for h_idx, body in enumerate(heredoc_bodies, start=1):
                texts.append((f"gh pr {action} heredoc#{h_idx}", body))

        if texts or files:
            # gh は -R より PR の URL の宛先を優先する
            invocations.append((cwd, url_repo or repo_spec, texts, files))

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
    """対象リポジトリへの PR の本文・タイトルに含めない記述があれば拒否理由を返す"""
    extracted = extract_event_command(payload, antigravity=antigravity)
    if not extracted:
        return None
    command, initial_cwd = extracted
    # gh pr を含まない大多数のコマンドはエンジンを読み込まずに通す
    if "gh" not in command or "pr" not in command:
        return None
    invocations = parse_gh_pr_invocations(command, initial_cwd)
    if not invocations:
        return None

    engine = load_engine()
    config = engine.load_rules()
    if config is None:
        return None
    findings: list[Any] = []
    for cwd, repo_spec, texts, files in invocations:
        repo_root, remote_spec = engine.resolve_repo_arg(repo_spec or None, cwd)
        if not engine.resolve_target(config, repo_root=repo_root, remote_url=remote_spec):
            continue
        # 本文ファイルは送信先が対象と分かってから読む
        for label, path, touched in files:
            content = None if touched else engine.read_text_file(path)
            if content is None:
                # 同じ入力で作成・更新するファイルや変数で渡したパスは、実行時の内容を検査できない
                return (
                    f"local-context-guard: {label} の本文を実行前に検査できません。"
                    "本文ファイルを先に用意し、実際のパスを指定して別に実行してください。"
                )
            texts.append((label, content))
        for label, content in texts:
            findings.extend(engine.check_text(config, content, repo_root=repo_root, label=label))
    return engine.format_findings(findings, config.rules_path) if findings else None


def emit_decision(reason: str | None, *, antigravity: bool) -> None:
    """判定の出力（Antigravity は毎回、ほかのエージェントは拒否するときだけ）"""
    if antigravity:
        decision = {"decision": "deny", "reason": reason} if reason else {"decision": "allow"}
        print(json.dumps(decision, ensure_ascii=False))
    elif reason:
        print(json.dumps({"hookSpecificOutput": {
            "hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": reason,
        }}, ensure_ascii=False))


def main() -> int:
    """標準入力のフック JSON を検査し、各エージェントの形式で判定を返す"""
    antigravity = sys.argv[1:] == ["--antigravity"]
    try:
        reason = find_violation(json.load(sys.stdin), antigravity=antigravity)
    except Exception as exc:
        # 検査できないまま PR の本文・コメントを送らないよう止める
        reason = (
            f"local-context-guard: 検査中にエラーが発生したため実行を止めました（{type(exc).__name__}: {exc}）。"
            "原因を直してから実行し直してください。"
        )
    emit_decision(reason, antigravity=antigravity)
    return 0


if __name__ == "__main__":
    sys.exit(main())
