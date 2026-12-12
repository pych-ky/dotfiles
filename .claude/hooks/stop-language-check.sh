#!/usr/bin/env bash
# 最終応答の言語検査の起動

# 作業場所の mise 設定に依存せず Python を選択
python="$(mise -C "$HOME" which python3 2>/dev/null)" || python=python3

"$python" -I "$(dirname "${BASH_SOURCE[0]}")/stop-language-check.py" || exit 0
