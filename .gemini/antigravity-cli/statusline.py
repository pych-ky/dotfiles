#!/usr/bin/env python3
"""Antigravity CLI の作業場所と利用枠を表示する"""

import json
import subprocess
import sys
from pathlib import Path


def workspace_segments(payload):
    """作業ディレクトリと Git ブランチを表示用に整形"""
    directory = (payload.get("workspace") or {}).get("current_dir") or payload.get("cwd")
    if not directory:
        return []
    home = str(Path.home())
    display = "~" + directory[len(home):] if directory == home or directory.startswith(home + "/") else directory
    segments = [f"\033[32m{display}\033[0m"]
    branch = subprocess.run(
        ["git", "-C", directory, "branch", "--show-current"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    ).stdout.strip()
    if branch:
        segments.append(f"\033[35m{branch}\033[0m")
    return segments


def quota_segments(quota):
    """有効な利用枠の残量を表示用に整形"""
    segments = []
    for bucket_id, bucket in sorted(quota.items()):
        fraction, amount = bucket.get("remaining_fraction"), bucket.get("remaining_amount")
        # 他社製モデル枠（3p）は利用しないため表示から除く
        if bucket_id.startswith("3p-") or bucket.get("disabled") or (fraction is None and amount is None):
            continue
        remaining = f"{fraction:.0%}" if fraction is not None else f"{amount:,}"
        label = bucket_id.capitalize().replace("-", " ").replace("_", " ")
        segments.append(f"\033[35m{label} {remaining} left\033[0m")
    return segments


def main():
    """CLI の通知を読み、作業場所と利用枠を表示する"""
    payload = json.load(sys.stdin)
    if segments := workspace_segments(payload) + quota_segments(payload.get("quota") or {}):
        print(" \033[2m·\033[0m ".join(segments))


if __name__ == "__main__":
    main()
