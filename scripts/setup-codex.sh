#!/usr/bin/env bash
# Codex アプリのモデルと会話の表示を設定する

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3.14 - "$repo_dir/etc/codex/config.toml" <<'PYTHON'
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
import sys
from threading import Thread
import tomllib

if os.environ.get("DOTFILES_BOOTSTRAP") == "1":
    # 一括セットアップでは発生箇所の一覧を省き、原因を1行で表示
    def report_error(error_type, error, traceback):
        message = " ".join(str(error).splitlines()) or error_type.__name__
        print(f"error: {message}", file=sys.stderr)

    sys.excepthook = report_error

managed = tomllib.loads(Path(sys.argv[1]).read_text())
settings = {
    "model": managed["model"],
    "model_reasoning_effort": managed["model_reasoning_effort"],
    "desktop.conversationDetailMode": "STEPS_PROSE",
}
edits = [{"keyPath": key, "value": value, "mergeStrategy": "replace"} for key, value in settings.items()]
homes = [Path.home() / ".codex"]
orca_dir = Path.home() / "Library/Application Support/orca"
for candidate in [orca_dir / "codex-runtime-home/home", *sorted((orca_dir / "codex-accounts").glob("*/home"))]:
    if candidate.is_dir():
        homes.append(candidate)

for home in homes:
    process = subprocess.Popen(
        ["codex", "app-server", "--stdio"],
        env={**os.environ, "CODEX_HOME": str(home)},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    replies = Queue()

    # JSON の解析エラーも呼び出し元で報告できるよう、応答を行単位で渡す
    def read_replies(stdout=process.stdout, output=replies):
        for line in stdout:
            output.put(line)
        output.put(None)

    Thread(target=read_replies, daemon=True).start()

    # JSON-RPC 要求を送り、同じ id の応答だけを返す
    def request(request_id, method, params):
        process.stdin.write(json.dumps({"id": request_id, "method": method, "params": params}) + "\n")
        process.stdin.flush()
        while True:
            try:
                line = replies.get(timeout=30)
            except Empty:
                raise RuntimeError(f"Codex {method} timed out") from None
            if line is None:
                raise RuntimeError("Codex app-server closed before responding")
            reply = json.loads(line)
            if reply.get("id") != request_id:
                continue
            if "error" in reply:
                raise RuntimeError(f"Codex {method} failed: {reply['error']['message']}")
            return reply["result"]

    try:
        request(1, "initialize", {"clientInfo": {"name": "dotfiles-setup", "version": "1.0"}})
        process.stdin.write('{"method":"initialized"}\n')
        process.stdin.flush()
        result = request(2, "config/batchWrite", {"edits": edits})
        if result["status"] != "ok":
            raise RuntimeError(f"Codex settings are overridden: {home}")
        if os.environ.get("DOTFILES_BOOTSTRAP") != "1":
            print(f"ok: Codex settings: {home / 'config.toml'}")
    finally:
        process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
PYTHON
