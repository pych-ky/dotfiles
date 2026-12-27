#!/usr/bin/env python3
"""承認画面に出るコマンドの説明を日本語にそろえる Claude Code 用フック"""

from __future__ import annotations

import json
import re
import sys
import tempfile
from pathlib import Path

JAPANESE = re.compile(r"[ぁ-んァ-ヶ一-龠]")
CONTEXT = (
    "Bash の description は日本語で短く書く。"
    "目的・対象・影響と、該当する削除・送信先・権限拡大・取り消せない点を入れる。"
)
REASON = (
    "承認画面の説明を日本語にそろえるための自動の差し戻しです。本人が操作を断ったわけではありません。"
    "コマンドは変えず、description だけを日本語（目的・対象・影響）に直して、もう一度だけ実行してください。"
)


def first_time(payload: dict) -> bool:
    """本人の依頼1件につき最初の1回か（依頼を識別できなければ False）"""
    session, prompt = payload.get("session_id"), payload.get("prompt_id")
    if not session or not prompt:
        return False
    records = Path(tempfile.gettempdir()) / "approval-language-check"
    records.mkdir(mode=0o700, exist_ok=True)
    try:
        (records / f"{session}-{prompt}").touch(exist_ok=False)
    except FileExistsError:
        return False
    return True


def main() -> int:
    """委任先の起動時は書き方を伝え、承認の直前は日本語のない説明を差し戻す"""
    payload = json.load(sys.stdin)
    event = payload["hook_event_name"]
    if event == "SubagentStart":
        output = {"additionalContext": CONTEXT}
    # Bash の matcher は Monitor にも一致する
    elif (
        payload["tool_name"] == "Bash"
        and not JAPANESE.search(payload["tool_input"].get("description") or "")
        and first_time(payload)
    ):
        output = {"decision": {"behavior": "deny", "message": REASON}}
    else:
        return 0
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, **output}}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
