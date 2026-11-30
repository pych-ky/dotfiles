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
    elif tool == "schedule":
        raise guard.Denied("Antigravity への依頼の自動実行は許可していません。")
    else:
        path_key = {
            "view_file": "AbsolutePath", "read_file": "Path", "grep_search": "SearchPath",
            "write_to_file": "TargetFile", "edit_file": "Path", "replace_file_content": "TargetFile",
            "multi_replace_file_content": "TargetFile",
        }[tool]
        target = args[path_key]
        if not isinstance(target, str) or not target:
            raise ValueError("missing path")
        if guard.credential_path(target, cwd):
            raise guard.Denied(guard.CREDENTIAL_REASON)
        if tool == "grep_search":
            directory = os.path.join(cwd, target)
            patterns = args.get("Includes", [])
            if not isinstance(patterns, list):
                raise ValueError("invalid search patterns")
            if any(guard.credential_path(pattern, directory) for pattern in patterns):
                raise guard.Denied(guard.CREDENTIAL_REASON)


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
            inspect_tool(guard, json.load(sys.stdin))
        except guard.Denied as error:
            result = {"decision": "deny", "reason": str(error)}
    except Exception:
        print("pre-tool-guard: 入力を安全に解析できませんでした。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
