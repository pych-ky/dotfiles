#!/usr/bin/env python3
"""MCP ツールの実行前に、使えるツールの一覧と投稿の本文を検査する PreToolUse フック"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

# 空白か日本語を含む値だけを文章とみなし、ID や選択肢の値を除く
PROSE_RE = re.compile(r"[\s\u3040-\u30ff\u4e00-\u9fff]")
JAPANESE_RE = re.compile(r"[\u3040-\u30ff\u4e00-\u9fff]")
# 宛先のリポジトリを owner/repo の形で受け取る入力の名前
REPO_KEYS = frozenset({"repo_full_name", "repository_full_name"})


def load_gh_check() -> Any:
    """エンジンの読み込みと判定の出力を共用する、gh の投稿検査の読み込み"""
    source = Path(__file__).resolve().with_name("pre-gh-pr-check.py")
    spec = importlib.util.spec_from_file_location("pre_gh_pr_check", source)
    module = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(module)
    return module


def collect_texts(value: Any) -> list[str]:
    """ツール入力に含まれる文章の値の一覧"""
    if isinstance(value, str):
        # 入力を JSON の文字列のまま渡すエージェントがある
        if value.lstrip()[:1] in {"{", "["}:
            try:
                return collect_texts(json.loads(value))
            except ValueError:
                pass
        return [value] if PROSE_RE.search(value.strip()) else []
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for item in value for text in collect_texts(item)]
    return []


def extract_call(payload: dict[str, Any], *, antigravity: bool) -> tuple[str, Any]:
    """フック入力からツール名と入力を取り出す"""
    if not antigravity:
        return str(payload.get("tool_name") or ""), payload.get("tool_input")
    tool_call = payload.get("toolCall") or {}
    name, args = str(tool_call.get("name") or ""), tool_call.get("args") or {}
    # 遅延読み込みの MCP ツールは共通の呼び出し口を通るので、直接呼ぶときと同じ名前に直す
    if name == "call_mcp_tool":
        return f"mcp_{args.get('ServerName')}_{args.get('ToolName')}", args.get("Arguments")
    return name, args


def find_violation(payload: dict[str, Any], engine: Any, *, antigravity: bool) -> str | None:
    """使えるツールの一覧にない MCP ツールか、検査対象の MCP ツールの入力に含めない記述があれば拒否理由を返す"""
    tool, tool_input = extract_call(payload, antigravity=antigravity)
    config = engine.load_rules()
    if config is None:
        return None
    # 使えるツールを名前で許可している接続は、一覧にないツールを止める
    for prefix, allowed in config.tool_allow:
        if (match := prefix.match(tool)) and tool[match.end() :].lower() not in allowed:
            return (
                f"local-context-guard: {tool} は、この接続で使えるツールの一覧にないため実行できません。"
                f"一覧は {config.rules_path} で管理されています。"
            )
    script = not any(pattern.search(tool) for pattern in config.post_tools)
    if script and not any(pattern.search(tool) for pattern in config.script_tools):
        return None
    # 宛先のリポジトリが分かる投稿は、対象リポジトリあてだけを検査する
    repos = [value for key, value in tool_input.items() if key in REPO_KEYS] if isinstance(tool_input, dict) else []
    if repos and not any(engine.resolve_target(config, remote_url=str(repo)) for repo in repos):
        return None
    text = "\n".join(collect_texts(tool_input))
    if script:
        # ブラウザ・画面を操作するツールは、入力に検査対象の宛先が書かれているときだけ、日本語を含む行を検査する
        raw = json.dumps(tool_input, ensure_ascii=False)
        if not (config.script_destination and config.script_destination.search(raw)):
            return None
        text = "\n".join(line for line in text.splitlines() if JAPANESE_RE.search(line))
    findings = engine.check_text(config, text, repo_root=None, label=tool)
    if not findings:
        body = engine.judge_text(config, tool, text.splitlines())
        findings = engine.judge_findings(config, [(tool, body)], strict=True)
    return engine.format_findings(findings, config.rules_path) if findings else None


def main() -> int:
    """標準入力のフック JSON を検査し、各エージェントの形式で判定を返す"""
    agent = sys.argv[1] if len(sys.argv) > 1 else ""
    gh_check = load_gh_check()
    try:
        reason = find_violation(json.load(sys.stdin), gh_check.load_engine(), antigravity=agent == "--antigravity")
    except Exception as exc:
        # 検査できないまま MCP 経由で投稿しないよう止める
        reason = (
            f"local-context-guard: 検査中にエラーが発生したため実行を止めました（{type(exc).__name__}: {exc}）。"
            "原因を直してから実行し直してください。"
        )
    gh_check.emit_decision(reason, agent=agent)
    return 0


if __name__ == "__main__":
    sys.exit(main())
