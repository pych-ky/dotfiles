#!/usr/bin/env python3
"""個人リポジトリの作業ブランチ名とコミット件名を検査する。"""

import argparse
import re

BRANCH = r"(feature|bugfix|hotfix|release|chore)/[a-z0-9]+(?:(?:-|(?<=[0-9])\.(?=[0-9]))[a-z0-9]+)*"
SUBJECT = r"(feat|fix|docs|refactor|perf|test|build|ci|style|chore|revert)(\([^()\r\n]+\))?!?: \S[^\r\n]*"

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("branch", "commit"))
    parser.add_argument("name")
    args = parser.parse_args()
    pattern = BRANCH if args.kind == "branch" else SUBJECT
    if not re.fullmatch(pattern, args.name):
        parser.error(f"{args.kind}: expected {pattern}")
