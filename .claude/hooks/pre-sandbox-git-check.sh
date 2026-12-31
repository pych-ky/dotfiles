#!/usr/bin/env bash
# サンドボックス下で保護ファイルを壊し得る git 操作の実行形チェックを起動

# 作業場所の mise 設定に依存せず Python を選択
python="$(mise -C "$HOME" which python3 2>/dev/null)" || python=python3

"$python" -I "$(dirname "${BASH_SOURCE[0]}")/pre-sandbox-git-check.py" || exit 2
