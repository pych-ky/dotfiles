#!/usr/bin/env python3
"""Hermes のツール入力を共通ガードで静的検査"""

import importlib.util
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True


def load_hook(name):
    """共通フックの読み込み"""
    source = Path(__file__).resolve().parents[2] / f".claude/hooks/{name}.py"
    spec = importlib.util.spec_from_file_location(name.replace("-", "_"), source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def gh_pr_violation(command, workdir):
    """対象リポジトリへの PR の本文・タイトルの拒否理由"""
    try:
        check = load_hook("pre-gh-pr-check")
        if workdir and Path(workdir).is_absolute():
            return check.find_violation({"tool_name": "Bash", "tool_input": {"command": command}, "cwd": workdir}, antigravity=False)
        # 端末は前回の cd の移動先で動くが、フックの入力にはその場所がないため、宛先や本文ファイルを推測しない
        if "gh" in command and "pr" in command and check.parse_gh_pr_invocations(command, Path("/")) and check.load_engine().load_rules() is not None:
            return (
                "local-context-guard: Hermes では gh pr create / edit / comment を実行する作業場所を検査で確かめられません。"
                "workdir に実際の作業場所の絶対パスを指定して実行し直してください。"
            )
        return None
    except Exception as exc:
        # 検査できないまま PR の本文・コメントを送らないよう止める
        return (
            f"local-context-guard: 検査中にエラーが発生したため実行を止めました（{type(exc).__name__}: {exc}）。"
            "原因を直してから実行し直してください。"
        )


def tool_paths(tool, arguments):
    """ツールが本文を読み書きするパス"""
    if tool == "search_files":
        # ファイル名の検索は本文を読まない
        if arguments.get("target") in {"files", "find"}:
            return []
        return [arguments.get("path") or ".", arguments.get("file_glob")]
    if tool == "patch" and arguments.get("mode") == "patch":
        headers = re.findall(r"^\*\*\*\s*(?:Update|Add|Delete|Move)\s+File:\s*(.+)$", arguments["patch"], re.M)
        return [path.strip() for header in headers for path in header.split("->")]
    if tool in {"read_file", "write_file", "patch"}:
        return [arguments["path"]]
    return []


def main():
    """拒否を Hermes 形式で返し、入力・内部故障は終了コード 2 で停止"""
    try:
        event = json.load(sys.stdin)
        tool, arguments, cwd = event["tool_name"], event["tool_input"], event["cwd"]
        guard = load_hook("pre-bash-guard")
        try:
            if tool == "terminal":
                guard.scan(arguments["command"], arguments.get("workdir") or cwd)
                if reason := gh_pr_violation(arguments["command"], arguments.get("workdir")):
                    raise guard.Denied(reason)
            elif any(guard.credential_path(path, cwd) for path in tool_paths(tool, arguments)):
                raise guard.Denied("認証情報ファイルの直接読み取り・変更は許可していません。")
        except guard.Denied as error:
            json.dump({"action": "block", "message": str(error)}, sys.stdout, ensure_ascii=False)
            sys.stdout.write("\n")
    except Exception:
        print("pre-tool-guard: 入力を安全に解析できませんでした。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
