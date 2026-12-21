#!/usr/bin/env python3
"""Antigravity CLI のキャッシュ読み取り量がしきい値を超えたら絞り込みを促す"""

import json
import os
import sys
from pathlib import Path

WARN_THRESHOLD = 200_000
LIMIT_THRESHOLD = 280_000
RESET_THRESHOLD = 150_000
MAX_SCAN_BYTES = 2 * 1024 * 1024

MESSAGES = {
    WARN_THRESHOLD: (
        "コンテキストの読み直しが20万トークンに達しました（直近 {tokens:,}）。"
        "以降の長い検索結果・ログ・大きいファイルは全文を読まず件数と該当箇所の前後だけに絞り、"
        "広い調査は読取専用サブエージェントへ分けてください。結論前には例外条件など判断に必要な箇所を原文と照合してください。"
    ),
    LIMIT_THRESHOLD: (
        "コンテキストの読み直しが30万トークンの目安に近づいています（直近 {tokens:,}）。"
        "新規のファイル丸読みや広い調査は控え、最小限の差分確認にとどめるか、"
        "目的・受け入れ条件・対象外・採否・変更箇所・未確認点を整理して新しいチャットへの切り替えを提案してください。"
    ),
}


def latest_input_tokens(transcript_path):
    """transcript.jsonl の末尾から直近の PLANNER_RESPONSE の (cache_read_tokens, 合計入力) を取得"""
    try:
        with transcript_path.open("rb") as handle:
            start = max(0, handle.seek(0, os.SEEK_END) - MAX_SCAN_BYTES)
            handle.seek(start)
            lines = handle.read().split(b"\n")
    except OSError:
        return 0, 0
    # 途中から読んだ先頭行は欠けている可能性があるため除く
    for raw in reversed(lines[1:] if start else lines):
        if b'"PLANNER_RESPONSE"' not in raw or b'"cache_read_tokens"' not in raw:
            continue
        try:
            event = json.loads(raw)
        except ValueError:
            continue
        if event.get("type") == "PLANNER_RESPONSE":
            cached = event["cache_read_tokens"]
            return cached, cached + event["input_tokens"]
    return 0, 0


def load_highest_bucket(state_path, conversation_id):
    """会話ごとの通知済み最大しきい値を読み込む"""
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    return data["highestBucket"] if data["conversationId"] == conversation_id else 0


def save_highest_bucket(state_path, conversation_id, bucket):
    """通知済みしきい値を一時ファイル経由で安全に保存"""
    try:
        state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = state_path.with_suffix(".tmp")
        # scratch はエージェントも書き込めるため、置かれたリンクの先を上書きしない
        fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"conversationId": conversation_id, "highestBucket": bucket}, handle)
        os.replace(tmp_path, state_path)
        return True
    except OSError:
        return False


def evaluate(payload):
    """PreInvocation 入力から、しきい値到達時の1回限りのシステム通知を生成"""
    transcript = payload.get("transcriptPath")
    artifact_dir = payload.get("artifactDirectoryPath")
    conversation_id = payload.get("conversationId")
    if not (transcript and artifact_dir and conversation_id):
        return {}

    cached_tokens, total_input = latest_input_tokens(Path(transcript))
    state_path = Path(artifact_dir) / "scratch" / ".context-budget-state.json"
    highest = load_highest_bucket(state_path, conversation_id)

    # キャッシュミス単体で cache_read_tokens が下がっただけではリセットしない
    if total_input < RESET_THRESHOLD:
        if highest > 0:
            save_highest_bucket(state_path, conversation_id, 0)
        return {}

    if cached_tokens >= LIMIT_THRESHOLD:
        bucket = LIMIT_THRESHOLD
    elif cached_tokens >= WARN_THRESHOLD:
        bucket = WARN_THRESHOLD
    else:
        return {}

    if bucket <= highest:
        return {}
    # 状態保存に失敗した場合は毎回の重複注入を防ぐため通知しない
    if not save_highest_bucket(state_path, conversation_id, bucket):
        return {}

    message = MESSAGES[bucket].format(tokens=cached_tokens)
    return {"injectSteps": [{"systemMessage": {"systemMessage": message}}]}


def main():
    """標準入力のフック JSON を検査し、エラー時はエージェント実行を妨げず空応答を返す"""
    try:
        result = evaluate(json.load(sys.stdin))
    except Exception:
        result = {}
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
