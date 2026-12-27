#!/usr/bin/env python3
"""Antigravity のツール入力を共通ガードで検査する"""

import importlib.util
import json
import os
import sys
from pathlib import Path


def inspect_tool(guard, event):
    """ツールの入力に共通ガードを適用"""
    call = event["toolCall"]
    tool, args = call["name"], call["args"]
    cwd = event.get("cwd") or (event.get("workspacePaths") or [os.getcwd()])[0]
    if tool == "run_command":
        guard.scan(args["CommandLine"], os.path.join(cwd, args.get("Cwd") or ""))
    elif tool == "manage_task":
        if args["Action"] == "send_input":
            guard.scan(args["Input"], cwd)
    else:
        target = args["Path"]
        if not isinstance(target, str) or not target:
            raise ValueError("missing path")
        if guard.credential_path(target, cwd):
            raise guard.Denied(guard.CREDENTIAL_REASON)


def approval_reason(event):
    """承認画面に出すコマンドの説明（制御文字と改行は空白にし、長い説明は切り詰める）"""
    call = event["toolCall"]
    summary = call["args"].get("toolSummary")
    if call["name"] != "run_command" or not isinstance(summary, str):
        return ""
    return " ".join("".join(char if char.isprintable() else " " for char in summary).split())[:300]


def main():
    """拒否理由を Antigravity に返し、入力やガードの異常時は終了コード 2 で停止"""
    try:
        source = Path(__file__).resolve().parents[2] / ".claude/hooks/pre-bash-guard.py"
        spec = importlib.util.spec_from_file_location("pre_bash_guard", source)
        guard = importlib.util.module_from_spec(spec)
        sys.dont_write_bytecode = True
        spec.loader.exec_module(guard)
        result = {"decision": "allow"}
        try:
            event = json.load(sys.stdin)
            inspect_tool(guard, event)
            # ask は許可済みの操作では確認を増やさず、確認が出るときだけ理由を表示する
            if reason := approval_reason(event):
                result = {"decision": "ask", "reason": reason}
        except guard.Denied as error:
            result = {"decision": "deny", "reason": str(error)}
    except Exception:
        print("pre-tool-guard: 入力を安全に解析できませんでした。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
