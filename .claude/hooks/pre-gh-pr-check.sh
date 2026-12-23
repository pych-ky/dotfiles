#!/usr/bin/env bash
# gh pr・gh issue の投稿前チェックの起動

# 作業場所の mise 設定に依存せず Python を選択
python="$(mise -C "$HOME" which python3 2>/dev/null)" || python=python3

"$python" -I "$(dirname "${BASH_SOURCE[0]}")/pre-gh-pr-check.py" "$@" || exit 2
