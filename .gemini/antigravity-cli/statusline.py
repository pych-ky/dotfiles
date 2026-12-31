#!/usr/bin/env python3
"""Antigravity CLI の通知を共通ステータスライン用に変換する"""

import json
import re
import subprocess
import sys
from pathlib import Path


def quota_segments(quota):
    """有効な利用枠の残量を表示用に整形"""
    limits, extra = {}, []
    periods = {"gemini-5h": "five_hour", "gemini-weekly": "seven_day"}
    for bucket_id, bucket in sorted(quota.items()):
        fraction, amount = bucket.get("remaining_fraction"), bucket.get("remaining_amount")
        # 他社製モデル枠（3p）は利用しないため表示から除く
        if bucket_id.startswith("3p-") or bucket.get("disabled") or (fraction is None and amount is None):
            continue
        remaining = f"{fraction:.0%}" if fraction is not None else f"{amount:,}"
        if bucket_id in periods:
            limits[periods[bucket_id]] = {"remaining": remaining}
        else:
            label = bucket_id.capitalize().replace("-", " ").replace("_", " ")
            extra.append(f"{label} {remaining} left")
    return limits, extra


def main():
    """CLI の通知を共通の表示処理に渡す"""
    payload = json.load(sys.stdin)
    model = payload.get("model") or {}
    name = model.get("display_name") or model.get("id") or ""
    effort = model.get("effort")
    # 起動直後はモデル名にだけ推論レベルが含まれる
    if match := re.fullmatch(r"(.+) \((low|medium|high|xhigh|max)\)", name, re.IGNORECASE):
        name = match[1]
        effort = effort or match[2].lower()
    limits, extra = quota_segments(payload.get("quota") or {})
    data = {
        "model": {"display_name": name},
        "effort": {"level": effort},
        "cycle_mode": payload.get("cycle_mode"),
        "workspace": payload.get("workspace"),
        "cwd": payload.get("cwd"),
        "context_window": payload.get("context_window"),
        "rate_limits": limits,
        "terminal_width": payload.get("terminal_width"),
    }
    subprocess.run(
        [Path.home() / ".claude/hooks/statusline.sh", "antigravity", *extra],
        input=json.dumps(data), text=True, check=True,
    )


if __name__ == "__main__":
    main()
