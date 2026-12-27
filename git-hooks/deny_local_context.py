#!/usr/bin/env python3
"""対象リポジトリへのローカル環境固有記述の混入を検査する汎用エンジン"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import importlib
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Iterable

DEFAULT_SCOPES = frozenset({"content", "commit_msg", "text", "path"})
JUDGE_RULE_ID = "ai-judge"
JUDGE_STATE = Path.home() / ".local/state/local-context-judge"
# コミットは push のときにもう一度判定するため、長く待たせない
JUDGE_TIMEOUT_SECONDS = 45
# 投稿のフックの制限時間（120秒）より先に終わらせ、判定できないまま通過するのを防ぐ
JUDGE_STRICT_TIMEOUT_SECONDS = 110
JUDGE_WORKERS = 4
JUDGE_CACHE_DAYS = 30
JUDGE_REASON_MAX_CHARS = 200
JUDGE_SCHEMA = json.dumps(
    {
        "type": "object",
        "properties": {"violation": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["violation", "reason"],
        "additionalProperties": False,
    }
)
PROSE_EXTS = frozenset({".adoc", ".md", ".mdx", ".rst", ".txt"})
COMMENT_LINE_RE = re.compile(r"^\s*(?:#|//|/\*|\*|--|<!--)\s*\S")
SCISSORS_RE = re.compile(r"^#\s*-+\s*>8\s*-+\s*$")
# 結合 diff（@@@ ... @@@）では @ の数 - 1 列が差分プレフィックス
HUNK_HEADER_RE = re.compile(r"^(@@+)(?: -\d+(?:,\d+)?)+ \+(\d+)(?:,\d+)? \1")
PATCH_OPTIONS = ("--unified=0", "--no-prefix", "--no-color", "--no-ext-diff", "--no-textconv", "--diff-filter=ACMR")
SSH_SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([A-Za-z0-9.-]+):(.+)$")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/\s]+@)?([^/\s]+)/(.*)$")
SHORTHAND_REPO_RE = re.compile(r"^[A-Za-z0-9_-]+/[A-Za-z0-9_.-]+/*$")
MAX_TEXT_FILE_BYTES = 512 * 1024
# 認証状態のファイルは、共通の判定が名前で除かない場合も開かない
SECRET_FILE_RE = re.compile(r"(?:^|/)\.claude\.json[^/]*$", re.IGNORECASE)


@dataclass(frozen=True)
class Rule:
    id: str
    regex: re.Pattern[str]
    reason: str
    scopes: frozenset[str] = DEFAULT_SCOPES
    when_repo_lacks: Iterable[str] = ()
    exclude_line_regexes: Iterable[re.Pattern[str]] = ()


@dataclass(frozen=True)
class SkillConfig:
    source_dirs: list[str]
    repo_exclude_dirs: list[str]
    require_context: list[str]
    reason: str


@dataclass(frozen=True)
class JudgeConfig:
    model: str
    prompt: str
    advice: str
    max_chars: int
    daily_limit: int


@dataclass(frozen=True)
class RulesConfig:
    rules_path: Path
    include_remotes: list[str]
    exclude_remotes: list[str]
    skills: SkillConfig
    rules: list[Rule]
    # パス・ルール ID・行の順の正規表現
    allows: list[list[re.Pattern[str]]]
    judge: JudgeConfig
    post_tools: list[re.Pattern[str]]
    script_tools: list[re.Pattern[str]]
    script_destination: re.Pattern[str]
    tool_allow: list[tuple[re.Pattern[str], set[str]]]


@dataclass(frozen=True)
class Finding:
    location: str
    rule_id: str
    reason: str


def default_rules_path() -> Path:
    """非公開側で配置するルール TOML のパス（LOCAL_CONTEXT_RULES_FILE で差し替え可）"""
    return Path(os.environ.get("LOCAL_CONTEXT_RULES_FILE") or Path.home() / ".config/dotfiles/local-context-rules.toml")


def pattern_lines(path: Path) -> list[str]:
    """1 行 1 パターンのファイルから空行・コメント行を除いて読み込み"""
    lines = (raw.strip() for raw in path.read_text(encoding="utf-8").splitlines())
    return [line for line in lines if line and not line.startswith("#")]


def normalize_remote(value: str) -> str:
    """HTTPS・SSH・host/owner/repo・owner/repo 表記を host/owner/repo 形式（小文字）へ揃える"""
    text = value.strip()
    if match := URL_SCHEME_RE.match(text) or SSH_SCP_RE.match(text):
        host, rest = match.groups()
    elif SHORTHAND_REPO_RE.match(text):
        host, rest = "github.com", text
    else:
        host, _, rest = text.partition("/")
        if "." not in host or not rest:
            return text.lower()
    return f"{host}/{rest.lstrip('/')}".lower().removesuffix(".git")


def load_rules() -> RulesConfig | None:
    """ルール TOML の読み込み（なければ None）"""
    path = default_rules_path()
    if not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    remotes, posts = data["remotes"], data["posts"]
    return RulesConfig(
        rules_path=path,
        include_remotes=[
            normalize_remote(line) for file in remotes["include_files"] for line in pattern_lines(Path(file).expanduser())
        ],
        exclude_remotes=[normalize_remote(pattern) for pattern in remotes["exclude"]],
        skills=SkillConfig(**data["skills"]),
        rules=[
            Rule(
                id=entry["id"],
                regex=re.compile(entry["pattern"], 0 if entry.get("case_sensitive") else re.IGNORECASE),
                reason=entry["reason"],
                scopes=frozenset(entry.get("scope", DEFAULT_SCOPES)),
                when_repo_lacks=entry.get("when_repo_lacks", ()),
                exclude_line_regexes=[re.compile(pat, re.IGNORECASE) for pat in entry.get("exclude_line_regex", ())],
            )
            for entry in data["rule"]
        ],
        allows=[
            [re.compile(entry.get(key, ""), re.IGNORECASE) for key in ("path", "rule", "line_regex")]
            for entry in data.get("allow", ())
        ],
        judge=JudgeConfig(**data["judge"]),
        post_tools=[re.compile(pat) for pat in posts["mcp_tools"]],
        script_tools=[re.compile(pat) for pat in posts["script_tools"]],
        script_destination=re.compile(posts["script_destination"]),
        tool_allow=[
            (re.compile(entry["prefix"]), {name.lower() for name in entry["allow"]}) for entry in data.get("mcp_allow", ())
        ],
    )


def read_text_file(path: Path) -> str | None:
    """認証情報ファイル・通常ファイル以外・大きすぎるファイルを除いて本文を読む"""
    # 認証情報の保管先は Bash 実行前ガードと同じ判定で除く
    sys.dont_write_bytecode = True
    sys.path.append(str(Path(__file__).resolve().parents[1] / ".claude/hooks"))
    guard = importlib.import_module("pre-bash-guard")
    if guard.credential_path(str(path), os.getcwd()) or any(
        SECRET_FILE_RE.search(spelling) for spelling in (str(path), os.path.realpath(path))
    ):
        return None
    try:
        if not path.is_file() or path.stat().st_size > MAX_TEXT_FILE_BYTES:
            return None
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def git(repo: Path, *args: str, check: bool = True) -> str:
    """git コマンドの標準出力（check=False なら失敗時は空文字列）"""
    command = ["git", "-C", str(repo), "-c", "core.quotePath=false", *args]
    return subprocess.run(command, capture_output=True, check=check).stdout.decode("utf-8", errors="replace")


def git_toplevel(path: Path) -> Path | None:
    """パスを含む Git リポジトリのルート（なければ None）"""
    root = git(path if path.is_dir() else path.parent, "rev-parse", "--show-toplevel", check=False).strip()
    return Path(root).resolve() if root else None


def repo_remotes(repo_root: Path) -> set[str]:
    """リポジトリの remote URL の一覧"""
    return {line.split()[1] for line in git(repo_root, "remote", "-v", check=False).splitlines()}


def is_target_remote(url: str, config: RulesConfig) -> bool:
    """remote が対象のパターンに一致し、除外のパターンに一致しないか判定"""
    remote = normalize_remote(url)

    def matches(patterns: list[str]) -> bool:
        """リポジトリ名の一致か、持ち主・ホストの前方一致"""
        return any(remote == pattern or remote.startswith(pattern.rstrip("/") + "/") for pattern in patterns)

    return matches(config.include_remotes) and not matches(config.exclude_remotes)


def resolve_target(config: RulesConfig, *, repo_root: Path | None = None, remote_url: str = "") -> bool:
    """対象リポジトリか判定（remote_url があればそれを、なければ repo_root の remote を使う）"""
    urls = [remote_url] if remote_url else repo_remotes(repo_root) if repo_root else []
    return any(is_target_remote(url, config) for url in urls)


def collect_skill_names(directories: Iterable[Path]) -> set[str]:
    """SKILL.md を持つ直下のフォルダ名の一覧"""
    return {file.parent.name for directory in directories for file in directory.glob("[!.]*/SKILL.md")}


def rules_for_repo(config: RulesConfig, repo_root: Path | None) -> list[Rule]:
    """リポジトリに当てはまる TOML のルールと、手元の個人スキル名からリポジトリ共有のスキルを除いたルールの一覧"""
    rules = [
        rule
        for rule in config.rules
        if not rule.when_repo_lacks
        or (repo_root and not any((repo_root / rel).exists() for rel in rule.when_repo_lacks))
    ]
    skills = config.skills
    names = collect_skill_names(Path(directory).expanduser() for directory in skills.source_dirs)
    if repo_root:
        names -= collect_skill_names(repo_root / directory for directory in skills.repo_exclude_dirs)
    contextual = names & set(skills.require_context)
    for rule_id, group, prefix, scopes in (
        ("dynamic-personal-skill", names - contextual, r"(?<![A-Za-z0-9_-])", DEFAULT_SCOPES),
        (
            "dynamic-personal-skill-contextual",
            contextual,
            r"(?i)(?:(?<![A-Za-z0-9_/-])(?:/|\$|(?:job|me|synced):)|skill\s*[:=]\s*[\"'`]?)",
            DEFAULT_SCOPES - {"path"},
        ),
    ):
        if group:
            joined = "|".join(map(re.escape, group))
            regex = re.compile(rf"{prefix}(?:{joined})(?![A-Za-z0-9_-])")
            rules.append(Rule(rule_id, regex, skills.reason, scopes))
    return rules


def is_allowed(config: RulesConfig, rel_path: str, rule_id: str, line_text: str) -> bool:
    """許可リストのいずれかに一致するか判定"""
    return any(
        all(regex.search(value) for regex, value in zip(entry, (rel_path, rule_id, line_text))) for entry in config.allows
    )


def scan(config: RulesConfig, rules: list[Rule], scope: str, items: Iterable[tuple[str, str, str]]) -> list[Finding]:
    """(表示する場所, パス, 文字列) を適用ルールと照合し、許可リストに一致しない検出を返す"""
    active_rules = [rule for rule in rules if scope in rule.scopes]
    return [
        Finding(location, rule.id, rule.reason)
        for location, rel_path, text in items
        for rule in active_rules
        if rule.regex.search(text)
        and not any(regex.search(text) for regex in rule.exclude_line_regexes)
        and not is_allowed(config, rel_path, rule.id, text)
    ]


def scan_changes(
    config: RulesConfig,
    rules: list[Rule],
    paths: Iterable[str],
    added: dict[str, list[tuple[int, str]]],
    prefix: str = "",
) -> list[Finding]:
    """変更したパスと追加行の検査"""
    return [
        *scan(config, rules, "path", ((f"{prefix}path:{path}", path, path) for path in paths)),
        *scan(
            config,
            rules,
            "content",
            ((f"{prefix}{path}:{number}", path, line) for path, lines in added.items() for number, line in lines),
        ),
    ]


def parse_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    """unified=0 の diff（結合 diff 含む）からファイル別の追加・変更行と行番号を抽出"""
    result: dict[str, list[tuple[int, str]]] = {}
    path = ""
    line_no = columns = 0
    for raw in diff_text.splitlines():
        if raw.startswith("diff --"):
            columns = 0
        elif match := HUNK_HEADER_RE.match(raw):
            columns, line_no = len(match[1]) - 1, int(match[2])
        elif not columns:
            if raw.startswith("+++ "):
                # Git は空白を含むファイル名の後ろにタブを付ける
                path = raw[4:].removesuffix("\t").strip('"')
        # どの親にもない行だけを追加とし、片方の親から引き継いだ行は検査しない
        elif raw.startswith("+" * columns):
            result.setdefault(path, []).append((line_no, raw[columns:]))
            line_no += 1
        elif not raw[:columns].strip("+ "):
            line_no += 1
    return result


def judge_text(config: RulesConfig, rel_path: str, lines: Iterable[str]) -> str:
    """AI の判定に渡す文章（許可リストの行と文字のない行を除く）"""
    return "\n".join(
        line.rstrip() for line in lines if re.search(r"\w", line) and not is_allowed(config, rel_path, JUDGE_RULE_ID, line)
    )


def judge_content_text(config: RulesConfig, added: dict[str, list[tuple[int, str]]]) -> str:
    """追加行のうち AI の判定に渡す文章（文書の行とコードのコメント行をファイル別の見出しで並べる）"""
    parts: list[str] = []
    for rel_path, numbered in added.items():
        prose = Path(rel_path).suffix.lower() in PROSE_EXTS
        body = judge_text(config, rel_path, (line for _, line in numbered if prose or COMMENT_LINE_RE.match(line)))
        if body:
            parts.append(f"## {rel_path}\n{body}")
    return "\n".join(parts)


def split_chunks(text: str, limit: int) -> list[str]:
    """行の途中で切らない、上限の字数ごとの分割（上限より長い行は上限で切る）"""
    chunks: list[str] = []
    for line in text.splitlines():
        for start in range(0, len(line), limit):
            piece = line[start : start + limit]
            if chunks and len(chunks[-1]) + len(piece) + 2 <= limit:
                chunks[-1] += "\n" + piece
            else:
                chunks.append(piece)
    return chunks


def judge_once(judge: JudgeConfig, text: str, timeout: int) -> tuple[bool | None, str]:
    """1つの文章の判定結果 (違反か, 理由)（同じ文章は控えを使い、実行できなければ違反かを None にする）"""
    key = hashlib.sha256("\0".join((judge.model, judge.prompt, text)).encode()).hexdigest()
    cache_file = JUDGE_STATE / f"{key}.json"
    with contextlib.suppress(OSError, ValueError, KeyError):
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        return cached["violation"], cached["reason"]

    # 入れ子のセッションのフックがコミット中のリポジトリに触れないよう、場所と Git の環境変数を外す
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
        with (JUDGE_STATE / f"calls-{date.today().isoformat()}").open("a") as counter:
            if counter.tell() >= judge.daily_limit:
                return None, f"1日の上限 {judge.daily_limit} 回に達しました"
            counter.write(".")
        proc = subprocess.run(
            [
                "claude", "-p", "次の文章を判定してください。",
                "--model", judge.model,
                "--system-prompt", judge.prompt,
                "--tools", "",
                "--setting-sources", "",
                "--strict-mcp-config",
                "--no-session-persistence",
                "--disable-slash-commands",
                "--output-format", "json",
                "--json-schema", JUDGE_SCHEMA,
            ],
            input=text,
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=JUDGE_STATE,
            env=env,
        )
        outer = json.loads(proc.stdout)
        if outer.get("is_error"):
            return None, str(outer.get("result") or "判定のコマンドがエラーを返しました")[:100]
        result = outer["structured_output"]
        violation, reason = result["violation"], result["reason"][:JUDGE_REASON_MAX_CHARS]
        cache_file.write_text(json.dumps({"violation": violation, "reason": reason}, ensure_ascii=False), encoding="utf-8")
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        return None, f"判定のコマンドを実行できないか、結果を読み書きできませんでした: {type(exc).__name__}"
    return violation, reason


def judge_findings(config: RulesConfig, items: Iterable[tuple[str, str]], *, strict: bool) -> list[Finding]:
    """文字列では決められない書き方の AI による判定（実行できないとき strict なら検出に加え、そうでなければ警告だけ）"""
    judge = config.judge
    jobs = [(location, chunk) for location, text in items for chunk in split_chunks(text, judge.max_chars)]
    if not jobs or os.environ.get("LOCAL_CONTEXT_JUDGE") == "off":
        return []
    # 記録を保存できない場所では、判定ごとに実行できない理由を返す
    with contextlib.suppress(OSError):
        JUDGE_STATE.mkdir(parents=True, exist_ok=True)
        for old in JUDGE_STATE.iterdir():
            if old.stat().st_mtime < time.time() - JUDGE_CACHE_DAYS * 86400:
                old.unlink()

    timeout = JUDGE_STRICT_TIMEOUT_SECONDS if strict else JUDGE_TIMEOUT_SECONDS
    # 同じ文章は1回だけ判定
    chunks = list(dict.fromkeys(chunk for _, chunk in jobs))
    with ThreadPoolExecutor(JUDGE_WORKERS) as pool:
        results = dict(zip(chunks, pool.map(lambda chunk: judge_once(judge, chunk, timeout), chunks)))

    findings = [
        Finding(location, JUDGE_RULE_ID, f"{results[chunk][1]} {judge.advice}") for location, chunk in jobs if results[chunk][0]
    ]
    unavailable = [(location, results[chunk][1]) for location, chunk in jobs if results[chunk][0] is None]
    if unavailable and strict:
        location, reason = unavailable[0]
        findings.append(
            Finding(
                location,
                f"{JUDGE_RULE_ID}-unavailable",
                f"AI による判定を実行できませんでした（{reason}）。時間をおいてやり直すか、本人に確認してください",
            )
        )
    elif unavailable:
        print(
            f"local-context-guard: AI による判定を実行できなかったため省きました（{unavailable[0][1]}）。push のときにもう一度判定します。",
            file=sys.stderr,
        )
    return findings


def check_pre_commit(config: RulesConfig, repo_root: Path) -> list[Finding]:
    """ステージ済みのパスと追加行を検査"""
    # マージの確定では、相手から引き継いだ内容を除き、どの親とも異なる部分だけを比べる
    diff = ["diff", "--cached"]
    if git(repo_root, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False):
        diff = ["diff", "--cc", git(repo_root, "write-tree").strip(), "HEAD", "MERGE_HEAD"]
    paths = git(repo_root, *diff, "--name-only", "--diff-filter=ACMR", "-z").split("\0")
    added = parse_added_lines(git(repo_root, *diff, *PATCH_OPTIONS))
    return scan_changes(config, rules_for_repo(config, repo_root), filter(None, paths), added) or judge_findings(
        config, [("pre-commit", judge_content_text(config, added))], strict=False
    )


def check_commit_msg(config: RulesConfig, repo_root: Path, msg_file: Path) -> list[Finding]:
    """コメント行と scissors 行以降を除いたコミットメッセージを検査"""
    name = "COMMIT_EDITMSG"
    items: list[tuple[str, str, str]] = []
    for number, line in enumerate(msg_file.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
        if SCISSORS_RE.match(line):
            break
        if not line.startswith("#"):
            items.append((f"commit-msg:{number}", name, line))
    return scan(config, rules_for_repo(config, repo_root), "commit_msg", items) or judge_findings(
        config, [("commit-msg", judge_text(config, name, (line for _, _, line in items)))], strict=False
    )


def check_pre_push(
    config: RulesConfig, repo_root: Path, remote_name: str, remote_url: str, stdin_text: str
) -> list[Finding]:
    """push する各コミットのメッセージ・パス・追加行を検査"""
    # 送信先に既にある履歴（取り込んだ main など）は検査しない
    same_remote = git(repo_root, "remote", "get-url", remote_name, check=False).strip() == remote_url
    tracked = [f"--remotes={remote_name}"] if same_remote else []
    commits: dict[str, None] = {}
    for line in stdin_text.splitlines():
        _, local_sha, _, remote_sha = line.split()
        if local_sha.strip("0"):
            known = [remote_sha] if remote_sha.strip("0") else []
            commits |= dict.fromkeys(git(repo_root, "rev-list", local_sha, "--not", *known, *tracked).splitlines())

    rules = rules_for_repo(config, repo_root)
    findings: list[Finding] = []
    judge_items: list[tuple[str, str]] = []
    for commit in commits:
        location = f"commit:{commit[:12]}"
        message = git(repo_root, "show", "-s", "--format=%B", "--no-color", "--no-show-signature", commit, "--").splitlines()
        # マージコミットは結合 diff だけを見て、取り込んだ既存履歴の誤検知を防ぐ
        added = parse_added_lines(git(repo_root, "diff-tree", "--root", "--cc", "--no-commit-id", *PATCH_OPTIONS, commit))
        name = "COMMIT_MSG"
        items = ((f"{location}:msg:{number}", name, line) for number, line in enumerate(message, start=1))
        findings += scan(config, rules, "commit_msg", items)
        findings += scan_changes(config, rules, added, added, prefix=f"{location}:")
        judge_items.append((f"{location}:msg", judge_text(config, name, message)))
        judge_items.append((location, judge_content_text(config, added)))
    return findings or judge_findings(config, judge_items, strict=True)


def check_texts(config: RulesConfig, texts: list[tuple[str, str, Path | None]]) -> list[Finding]:
    """PR 本文・下書きなど任意の文章 (ラベル, 本文, 対象リポジトリ) を検査"""
    findings = [
        finding
        for label, content, repo_root in texts
        for finding in scan(
            config,
            rules_for_repo(config, repo_root),
            "text",
            ((f"{label}:{number}", label, line) for number, line in enumerate(content.splitlines(), start=1)),
        )
    ]
    return findings or judge_findings(
        config, [(label, judge_text(config, label, content.splitlines())) for label, content, _ in texts], strict=True
    )


def inspect_added_lines(repo_root: str, added_by_path: dict[str, list[str]]) -> list[Finding]:
    """終了時差分検査から使う、作業差分のパスと追加行の検査"""
    config = load_rules()
    root = Path(repo_root)
    if config is None or not resolve_target(config, repo_root=root):
        return []
    rules = rules_for_repo(config, root)
    return [
        *scan(config, rules, "path", ((path, path, path) for path in added_by_path)),
        *scan(config, rules, "content", ((path, path, line) for path, lines in added_by_path.items() for line in lines)),
    ]


def format_findings(findings: list[Finding], rules_path: Path) -> str:
    """検出結果を拒否メッセージに整形"""
    lines = ["local-context-guard: 対象リポジトリに含めない記述を検出しました。"]
    # 検出行に秘密値が含まれ得るため、本文は表示しない（AI の判定の理由に入る短い引用を除く）
    lines.extend(f"  - {item.location} [{item.rule_id}] {item.reason}" for item in findings)
    lines.append(f"判定ルールと許可リストは {rules_path} で管理されています。")
    return "\n".join(lines)


def resolve_repo_arg(repo_arg: str, cwd: Path) -> tuple[Path | None, str]:
    """--repo のローカルパスまたは owner/repo 指定を、リポジトリのルートと remote の指定に分ける"""
    cwd_root = git_toplevel(cwd)
    if not repo_arg:
        return cwd_root, ""
    candidate = Path(repo_arg).expanduser()
    if candidate.exists():
        return git_toplevel(candidate), ""
    # 作業フォルダの remote と同じ指定なら、ファイルの有無によるルールにも作業フォルダを使う
    target = normalize_remote(repo_arg)
    if cwd_root and any(normalize_remote(url) == target for url in repo_remotes(cwd_root)):
        return cwd_root, repo_arg
    return None, repo_arg


def main() -> int:
    """git フックと下書き検査 CLI の入口"""
    parser = argparse.ArgumentParser(prog="deny-local-context")
    sub = parser.add_subparsers(dest="mode", required=True)

    sub.add_parser("pre-commit")
    sub.add_parser("commit-msg").add_argument("msg_file", type=Path)
    p_push = sub.add_parser("pre-push")
    p_push.add_argument("remote_name")
    p_push.add_argument("remote_url")

    p_text = sub.add_parser("text")
    p_text.add_argument("--repo", default="", help="対象リポジトリのパスまたは owner/repo")
    p_text.add_argument("--label", default="text", help="出力に表示する対象ラベル")
    p_text.add_argument("--force", action="store_true", help="リポジトリ判定を省き常に検査する")
    p_text.add_argument("file", nargs="?", type=Path)

    args = parser.parse_args()
    config = load_rules()
    if config is None:
        if args.mode == "text":
            print(f"local-context-guard: 設定ファイルがありません: {default_rules_path()}", file=sys.stderr)
            return 1
        return 0

    try:
        if args.mode == "text":
            repo_root, remote_url = resolve_repo_arg(args.repo, Path.cwd())
            if not args.force and not resolve_target(config, repo_root=repo_root, remote_url=remote_url):
                return 0
            content = read_text_file(args.file) if args.file else sys.stdin.read()
            if content is None:
                print(f"local-context-guard: 読み取れないファイルです: {args.file}", file=sys.stderr)
                return 1
            findings = check_texts(config, [(args.label, content, repo_root)])
        else:
            repo_root = git_toplevel(Path.cwd())
            remote_url = args.remote_url if args.mode == "pre-push" else ""
            if repo_root is None or not resolve_target(config, repo_root=repo_root, remote_url=remote_url):
                return 0
            if args.mode == "pre-commit":
                findings = check_pre_commit(config, repo_root)
            elif args.mode == "commit-msg":
                findings = check_commit_msg(config, repo_root, args.msg_file)
            else:
                findings = check_pre_push(config, repo_root, args.remote_name, remote_url, sys.stdin.read())
    except Exception as exc:
        print(f"local-context-guard: 検査中にエラーが発生しました: {exc}", file=sys.stderr)
        return 1

    if findings:
        print(format_findings(findings, config.rules_path), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
