#!/usr/bin/env python3
"""最終応答が英語中心なら日本語で書き直させる Stop フック"""

from __future__ import annotations

import json
import re
import sys

# コードブロック・インラインコード・URL は英語のまま書けるため判定から外す
CODE_OR_URL = re.compile(r"```.*?```|`[^`\n]*`|https?://\S+", re.S)
HIRAGANA = re.compile(r"[ぁ-ゟ]")
ENGLISH_FUNCTION_WORD = re.compile(
    r"\b(?:the|a|an|and|or|but|is|are|was|were|be|been|to|of|in|on|for|with|"
    r"that|this|it|i|you|we|not|have|has|will|can)\b",
    re.IGNORECASE,
)
ENGLISH_WORD = re.compile(r"\b[A-Za-z]+\b")
REASON = (
    "最終メッセージが英語で書かれています。報告や説明を日本語で書き直し、最終メッセージとしてもう一度出してください。"
    "yomiyasu で推敲した日本語の文があれば、英語に訳さずそのまま出してください。"
    "依頼された英語の文面やログだけはコードブロックに入れて英語のまま残し、前後の説明は日本語で書いてください。"
)


def main() -> int:
    """標準入力のフック JSON の最終メッセージが英語中心なら書き直しの判定を出力"""
    payload = json.load(sys.stdin)
    text = CODE_OR_URL.sub(" ", payload.get("last_assistant_message") or "")
    english = len(ENGLISH_FUNCTION_WORD.findall(text))
    if (
        english >= 1
        and len(HIRAGANA.findall(text)) < english * 4
        and len(ENGLISH_WORD.findall(text)) >= 4
    ):
        print(json.dumps({"decision": "block", "reason": REASON}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
