#!/usr/bin/env python3
"""Antigravity CLI の作業場所と利用枠を表示し、取得した利用枠を保存する"""

import fcntl
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

DESTINATION = Path.home() / "Library/Application Support/muse-collector/antigravity-quota.json"


def timestamp(value):
    """タイムゾーン付きのリセット時刻・観測時刻を UTC に統一"""
    # macOS 標準の Python 3.9 でも RFC 3339 の小数秒を読める桁数にそろえる
    value = re.sub(r"\.(\d+)(?=Z|[+-]\d\d:\d\d$)", lambda m: "." + m[1][:6].ljust(6, "0"), value)
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("missing timezone")
    return stamp.astimezone(timezone.utc)


def quota_bucket(value, observed_at):
    """1枠分の残量とリセット時刻を検証"""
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
    reset_time = value.get("reset_time")
    if reset_time not in (None, ""):
        bucket["reset_time"] = timestamp(reset_time).isoformat()
    elif value.get("reset_in_seconds") is not None:
        seconds = value["reset_in_seconds"]
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("invalid reset interval")
        bucket["reset_in_seconds"] = seconds
        bucket["reset_time"] = (observed_at + timedelta(seconds=seconds)).isoformat()
    return bucket


def quota_snapshot(payload, observed_at):
    """CLI が通知した利用枠から保存対象を取り出す"""
    quota = {}
    for bucket_id, value in payload["quota"].items():
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", bucket_id) or not isinstance(value, dict):
            continue
        # 他社製モデル枠（3p）は利用しないため表示・保存から除く
        if bucket_id.startswith("3p-"):
            continue
        try:
            quota[bucket_id] = quota_bucket(value, observed_at)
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


def same_quota(previous_quota, quota):
    """枠ごとの残量とリセット時刻が前回と一致するか判定"""
    fields = ("disabled", "remaining_fraction", "remaining_amount", "reset_time")
    return previous_quota.keys() == quota.keys() and all(
        isinstance(previous_quota[bucket_id], dict)
        and all(previous_quota[bucket_id].get(field) == bucket.get(field) for field in fields)
        for bucket_id, bucket in quota.items()
    )


def save_quota(quota, observed_at):
    """観測した利用枠を同時更新から保護して保存"""
    DESTINATION.parent.mkdir(parents=True, exist_ok=True)
    directory = os.open(DESTINATION.parent, os.O_RDONLY)
    try:
        # JSON を置き換えても同時実行間で同じロックを使う
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            previous = json.loads(DESTINATION.read_bytes())
            previous_time = timestamp(previous["observed_at"])
            previous_quota = previous["quota"]
            if not isinstance(previous_quota, dict):
                raise ValueError("invalid saved quota")
        except (FileNotFoundError, AttributeError, KeyError, TypeError, ValueError):
            previous_quota, previous_time = {}, None
        if previous_time and previous_time >= observed_at:
            return

        for bucket_id, bucket in quota.items():
            seconds = bucket.get("reset_in_seconds")
            if seconds is None:
                continue
            try:
                previous_bucket = previous_quota[bucket_id]
                previous_reset = timestamp(previous_bucket["reset_time"])
                previous_seconds = previous_bucket.get("reset_in_seconds")
            except (AttributeError, KeyError, TypeError, ValueError):
                previous_reset, previous_seconds = None, None
            # 同じ表示では期限を延ばさず、期限後に残量が変われば新しい期限を使う
            if previous_reset and (
                abs((previous_reset - timestamp(bucket["reset_time"])).total_seconds()) <= 1
                or previous_seconds == seconds and (
                    observed_at < previous_reset
                    or all(previous_bucket.get(key) == bucket.get(key) for key in ("remaining_fraction", "remaining_amount"))
                )
            ):
                bucket["reset_time"] = previous_reset.isoformat()

        observed_minute = observed_at.replace(second=0, microsecond=0)
        if (
            previous_time
            and previous_time.replace(second=0, microsecond=0) == observed_minute
            and same_quota(previous_quota, quota)
        ):
            return

        snapshot = {"observed_at": observed_at.isoformat(), "quota": quota}
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=DESTINATION.parent, delete=False) as output:
            temporary = Path(output.name)
            try:
                json.dump(snapshot, output, separators=(",", ":"))
                output.write("\n")
                output.close()
                temporary.replace(DESTINATION)
            finally:
                temporary.unlink(missing_ok=True)
    finally:
        os.close(directory)


def main():
    """CLI の通知を読み、表示と利用枠の保存を行う"""
    observed_at = datetime.now(timezone.utc)
    payload, quota = {}, {}
    try:
        payload = json.load(sys.stdin)
        quota = quota_snapshot(payload, observed_at)
        if quota:
            save_quota(quota, observed_at)
    except (AttributeError, KeyError, OSError, OverflowError, TypeError, ValueError):
        # 未取得・不完全な入力やロック競合では最後の有効な観測値を残す
        pass
    if isinstance(payload, dict):
        show_statusline(payload, quota)


if __name__ == "__main__":
    main()
