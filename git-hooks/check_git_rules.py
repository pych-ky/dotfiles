#!/usr/bin/env python3
"""コミット件名・ブランチ名・AI 名義の共著表記・ほかの持ち主の main への push を検査する Git フック"""

from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path

OWNER = "pych-ky"
DEFAULT_BRANCHES = frozenset({"main", "master"})
# Git が自動で付ける件名と、GitHub が自動で作るブランチ名は形式を検査しない
GENERATED_SUBJECT_RE = re.compile(r'Merge |Revert "|Reapply "|(?:fixup|squash|amend)! ')
GENERATED_BRANCH_RE = re.compile(r"dependabot/")
AI_COAUTHOR_RE = re.compile(
    r"^[ \t]*co-authored-by[ \t]*:[^\n]*"
    r"(?:\b(?:claude|codex|chatgpt|copilot|gemini|antigravity|cursor|devin|opencode)\b|@(?:anthropic|openai)\.com\b)",
    re.IGNORECASE | re.MULTILINE,
)
GITHUB_RE = re.compile(
    r"(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+/[\w.-]+?)(?:\.git)?/?",
    re.IGNORECASE | re.ASCII,
)
REMOTE_RE = re.compile(
    r"(?:[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/\s]+@)?[^/:\s]+(?::\d+)?/|(?:[^@/\s]+@)?[^/:\s]+:)(?P<owner>[^/\s]+)/[^\s]+"
)
URL_CREDENTIAL_RE = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]+@")
SCISSORS_RE = re.compile(r"^#\s*-+\s*>8\s*-+\s*$")


def load_patterns() -> tuple[str, str]:
    """AI が手で使う検査スクリプトと同じ形式の定義（ブランチ名, 件名）の読み込み"""
    sys.dont_write_bytecode = True
    sys.path.append(str(Path(__file__).resolve().parents[1] / ".config/agents"))
    module = importlib.import_module("check-git-name")
    return module.BRANCH, module.SUBJECT


def git(*args: str) -> str:
    """git コマンドの標準出力（失敗時は空文字列）"""
    proc = subprocess.run(["git", *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def remote_owner(url: str) -> str | None:
    """HTTPS・SSH 表記の接続先の持ち主（パスなど判定できない表記は None）"""
    match = REMOTE_RE.fullmatch(url.strip())
    return match["owner"].lower() if match else None


def remote_urls() -> set[str]:
    """取得先と送信先を合わせた URL の集合"""
    return {parts[1] for line in git("remote", "-v").splitlines() if len(parts := line.split()) >= 2}


def user_owned() -> bool:
    """すべての接続先の持ち主が本人と判定できたリポジトリか"""
    urls = remote_urls()
    return bool(urls) and all(remote_owner(url) == OWNER for url in urls)


def ai_coauthor_allowed() -> bool:
    """特例が有効で、すべての接続先が本人所有の非公開リポジトリか"""
    flag = Path.home() / ".local/state/dotfiles/allow-ai-coauthor"
    if not flag.is_file():
        return False
    repos = set()
    for url in remote_urls():
        match = GITHUB_RE.fullmatch(url)
        if not match or remote_owner(url) != OWNER:
            return False
        repos.add(match[1].lower())
    for repo in repos:
        try:
            result = subprocess.run(
                ["gh", "api", f"repos/{repo}", "--hostname", "github.com", "--jq", "[.full_name, .visibility] | @tsv"],
                capture_output=True, text=True, timeout=10,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode or result.stdout.strip().lower() != f"{repo}\tprivate":
            return False
    # GitHub への問い合わせ中にゴールドを検知した場合も終了する
    return bool(repos) and flag.is_file()


def authored_by_user() -> bool:
    """作成中のコミットの作者が、この端末の Git 設定の本人か"""
    author = re.search(r"<([^>]*)>", git("var", "GIT_AUTHOR_IDENT"))
    email = git("config", "get", "user.email")
    return bool(author and email) and author[1].lower() == email.lower()


def check_commit_msg(msg_file: Path) -> list[str]:
    """件名の形式（個人リポジトリ）と AI 名義の共著表記（本人が作者のコミット）の検査"""
    lines = []
    for line in msg_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if SCISSORS_RE.match(line):
            break
        if not line.startswith("#"):
            lines.append(line)
    subject = next((line for line in lines if line.strip()), "")
    errors = []
    _, subject_pattern = load_patterns()
    if (
        subject
        and not GENERATED_SUBJECT_RE.match(subject)
        and not re.fullmatch(subject_pattern, subject)
        and user_owned()
    ):
        errors.append(
            f"コミット件名が Conventional Commits の形式ではありません: {subject}\n"
            "  個人リポジトリの件名は「feat: 説明」のように種類で始めます"
            "（feat・fix・docs・refactor・perf・test・build・ci・style・chore・revert）。"
        )
    if AI_COAUTHOR_RE.search("\n".join(lines)) and authored_by_user() and not ai_coauthor_allowed():
        errors.append(
            "本人が作者のコミットに AI 名義の Co-authored-by があります。\n"
            "  本人所有の非公開リポジトリと確認でき、ゴールド獲得前の特例が有効な場合に限ります。それ以外は共著行を削除してください。"
        )
    return errors


def check_pre_push(url: str, refs: str) -> list[str]:
    """ほかの持ち主の main・master への push と、個人リポジトリへ push するブランチ名の検査"""
    owner = remote_owner(url)
    if owner is None:
        return []
    branch_pattern, _ = load_patterns()
    errors = []
    for line in refs.splitlines():
        parts = line.split()
        if len(parts) != 4 or not parts[2].startswith("refs/heads/"):
            continue
        branch = parts[2].removeprefix("refs/heads/")
        if owner != OWNER:
            if branch in DEFAULT_BRANCHES:
                # URL に含まれるトークンなどを表示しない
                shown_url = URL_CREDENTIAL_RE.sub(r"\1", url)
                errors.append(
                    f"ほかの持ち主のリポジトリの {branch} へは直接 push できません: {shown_url}\n"
                    "  作業ブランチを push して PR を作成してください。"
                )
        elif (
            branch not in DEFAULT_BRANCHES
            # 形式外のブランチを消す push は止めない
            and parts[1].strip("0")
            and not GENERATED_BRANCH_RE.match(branch)
            and not re.fullmatch(branch_pattern, branch)
            # ほかの持ち主の接続先も持つリポジトリ（フォークなど）は相手の命名に合わせる
            and user_owned()
        ):
            errors.append(
                f"ブランチ名が Conventional Branch の形式ではありません: {branch}\n"
                "  個人リポジトリの作業ブランチは feature/・bugfix/・hotfix/・release/・chore/ のいずれかで始め、"
                "英小文字・数字・ハイフンで書きます（例: feature/add-login）。\n"
                "  git branch -m <新しい名前> で直してから push してください。"
            )
    return errors


def main(argv: list[str]) -> int:
    """フック名と引数に応じた検査の実行"""
    hook, *args = argv
    if hook == "commit-msg":
        errors = check_commit_msg(Path(args[0]))
    else:
        errors = check_pre_push(args[1], sys.stdin.read())
    for error in errors:
        print(f"check-git-rules: {error}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
