#!/usr/bin/env python3
"""Antigravity CLI の作業場所と利用枠を表示する"""

import json
import math
import re
import subprocess
import sys
from pathlib import Path


def quota_bucket(value):
    """1枠分の残量を検証"""
    disabled = value.get("disabled", False)
    if type(disabled) is not bool:
        raise ValueError("invalid disabled flag")
    if disabled:
        return {"disabled": True}

    bucket = {}
    for field in ("remaining_fraction", "remaining_amount"):
        number = value.get(field)
        if number is None:
            continue
        if type(number) not in (int, float) or not math.isfinite(number) or number < 0:
            raise ValueError("invalid remaining quota")
        if field == "remaining_fraction" and number > 1:
            raise ValueError("invalid remaining fraction")
        bucket[field] = number
    if not bucket:
        raise ValueError("incomplete quota bucket")
    return bucket


def quota_snapshot(payload):
    """CLI が通知した利用枠から表示対象を取り出す"""
    quota = {}
    for bucket_id, value in payload["quota"].items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", bucket_id) or not isinstance(value, dict):
            continue
        # 他社製モデル枠（3p）は利用しないため表示から除く
        if bucket_id.startswith("3p-"):
            continue
        try:
            quota[bucket_id] = quota_bucket(value)
        except (OverflowError, TypeError, ValueError):
            continue
    return quota


def workspace_segments(payload):
    """作業ディレクトリと Git ブランチを表示用に整形"""
    workspace, vcs = payload.get("workspace"), payload.get("vcs")
    directory = workspace.get("current_dir") if isinstance(workspace, dict) else None
    directory = directory or payload.get("cwd")
    if not isinstance(directory, str) or not directory:
        return []
    home = str(Path.home())
    display = "~" + directory[len(home):] if directory == home or directory.startswith(home + "/") else directory
    segments = [f"\033[32m{''.join(filter(str.isprintable, display))}\033[0m"]
    if isinstance(vcs, dict) and vcs.get("type") == "git":
        try:
            result = subprocess.run(
                ["git", "-C", directory, "branch", "--show-current"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=1, check=False,
            )
            branch = "".join(filter(str.isprintable, result.stdout.rstrip()))
            if branch:
                segments.append(f"\033[35m{branch}\033[0m")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return segments


def show_statusline(payload, quota):
    """作業場所と有効な利用枠の残量を表示"""
    segments = workspace_segments(payload)
    for bucket_id, bucket in sorted(quota.items()):
        if bucket.get("disabled"):
            continue
        fraction = bucket.get("remaining_fraction")
        remaining = f"{fraction:.0%}" if fraction is not None else f'{bucket["remaining_amount"]:,}'
        label = bucket_id.capitalize().replace("-", " ").replace("_", " ")
        segments.append(f"\033[35m{label} {remaining} left\033[0m")
    if segments:
        print(" \033[2m·\033[0m ".join(segments))


def main():
    """CLI の通知を読み、作業場所と利用枠を表示する"""
    payload, quota = {}, {}
    try:
        payload = json.load(sys.stdin)
        quota = quota_snapshot(payload)
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        pass
    if isinstance(payload, dict):
        show_statusline(payload, quota)


if __name__ == "__main__":
    main()
