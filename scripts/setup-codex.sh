#!/usr/bin/env bash
# Codex アプリのモデルと会話の表示を設定する

set -euo pipefail

repo_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

python3.14 - "$repo_dir/etc/codex/config.toml" <<'PYTHON'
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tomllib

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

    # JSON-RPC 要求を送り、同じ id の応答だけを返す
    def request(request_id, method, params):
        # 応答がないまま待ち続けない
        signal.alarm(30)
        print(json.dumps({"id": request_id, "method": method, "params": params}), file=process.stdin, flush=True)
        reply = next((reply for reply in map(json.loads, process.stdout) if reply.get("id") == request_id), {})
        signal.alarm(0)
        if "result" not in reply:
            sys.exit(f"error: Codex {method} failed: {reply.get('error', {}).get('message', 'app-server closed')}")
        return reply["result"]

    with process:
        request(1, "initialize", {"clientInfo": {"name": "dotfiles-setup", "version": "1.0"}})
        print('{"method":"initialized"}', file=process.stdin, flush=True)
        if request(2, "config/batchWrite", {"edits": edits})["status"] != "ok":
            sys.exit(f"error: Codex settings are overridden: {home}")
    if os.environ.get("DOTFILES_BOOTSTRAP") != "1":
        print(f"ok: Codex settings: {home / 'config.toml'}")
PYTHON
