#!/usr/bin/env python3
"""対象リポジトリへのローカル環境固有記述の混入を検査する汎用エンジン"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import tomllib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Iterable

DEFAULT_SCOPES = frozenset({"content", "commit_msg", "text", "path"})
JUDGE_RULE_ID = "ai-judge"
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
ZERO_SHA_RE = re.compile(r"^0+$")
SCISSORS_RE = re.compile(r"^#\s*-+\s*>8\s*-+\s*$")
HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
SSH_SCP_RE = re.compile(r"^(?:[^@/\s]+@)?([A-Za-z0-9.-]+):(.+)$")
URL_SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://(?:[^@/\s]+@)?([^/\s]+)/(.*)$")
SHORTHAND_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
MAX_TEXT_FILE_BYTES = 512 * 1024
# 認証状態のファイルは、共通の判定が名前で除かない場合も開かない
SECRET_FILE_RE = re.compile(r"(?:^|/)\.claude\.json[^/]*$", re.IGNORECASE)


@dataclass(frozen=True)
class Rule:
    id: str
    regex: re.Pattern[str]
    reason: str
    scopes: frozenset[str] = DEFAULT_SCOPES
    when_repo_lacks: tuple[str, ...] = ()
    exclude_line_regexes: tuple[re.Pattern[str], ...] = ()


@dataclass(frozen=True)
class AllowEntry:
    path_regex: re.Pattern[str] | None
    rule_regex: re.Pattern[str] | None
    line_regex: re.Pattern[str] | None


@dataclass(frozen=True)
class SkillConfig:
    source_dirs: tuple[Path, ...] = ()
    repo_exclude_dirs: tuple[str, ...] = ()
    require_context: frozenset[str] = frozenset()
    reason: str = "対象リポジトリ外で定義されたスキル名が含まれています"


@dataclass(frozen=True)
class JudgeConfig:
    model: str
    prompt: str
    advice: str = ""
    max_chars: int = 8000
    daily_limit: int = 500


@dataclass(frozen=True)
class RulesConfig:
    rules_path: Path
    include_remotes: tuple[str, ...] = ()
    exclude_remotes: tuple[str, ...] = ()
    skills: SkillConfig = field(default_factory=SkillConfig)
    rules: tuple[Rule, ...] = ()
    allows: tuple[AllowEntry, ...] = ()
    judge: JudgeConfig | None = None
    post_tools: tuple[re.Pattern[str], ...] = ()
    script_tools: tuple[re.Pattern[str], ...] = ()
    script_destination: re.Pattern[str] | None = None
    tool_allow: tuple[tuple[re.Pattern[str], frozenset[str]], ...] = ()


@dataclass(frozen=True)
class Finding:
    location: str
    rule_id: str
    reason: str


class JudgeUnavailable(Exception):
    """AI による判定を実行できなかった理由"""


def default_rules_path() -> Path:
    """非公開側で配置するルール TOML のパス（LOCAL_CONTEXT_RULES_FILE で差し替え可）"""
    env_path = os.environ.get("LOCAL_CONTEXT_RULES_FILE")
    if env_path:
        return Path(env_path).expanduser()
    config_home = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(config_home) / "dotfiles" / "local-context-rules.toml"


def strip_pattern_lines(path: Path) -> list[str]:
    """1 行 1 パターンのファイルから空行・コメント行を除いて読み込み"""
    if not path.is_file():
        return []
    lines: list[str] = []
    for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
        item = raw.strip()
        if item and not item.startswith("#"):
            lines.append(item)
    return lines


def normalize_remote(value: str) -> str:
    """HTTPS・SSH・host/owner/repo・owner/repo 表記を host/owner/repo 形式（小文字）へ揃える"""
    text = value.strip()
    if not text:
        return ""
    trailing_slash = text.endswith("/")
    match = URL_SCHEME_RE.match(text)
    if match:
        host, rest = match.group(1), match.group(2)
    else:
        scp = SSH_SCP_RE.match(text)
        if scp:
            host, rest = scp.group(1), scp.group(2)
        else:
            first, sep, tail = text.partition("/")
            if sep and "." in first:
                host, rest = first, tail
            elif SHORTHAND_REPO_RE.match(text.rstrip("/")):
                host, rest = "github.com", text
            else:
                return text.lower()
    rest = rest.lstrip("/")
    if rest.lower().endswith(".git"):
        rest = rest[:-4]
    normalized = f"{host.lower()}/{rest.lower()}"
    if trailing_slash and not normalized.endswith("/"):
        normalized += "/"
    return normalized


def matches_remote_pattern(normalized_remote: str, pattern: str) -> bool:
    """正規化済みの remote がパターンに一致するか判定（末尾 / のパターンは前方一致）"""
    pat = normalize_remote(pattern)
    if not pat or not normalized_remote:
        return False
    if pat.endswith("/"):
        return normalized_remote.startswith(pat)
    return normalized_remote == pat or normalized_remote.startswith(pat + "/")


def compile_regex(pattern: str, *, case_sensitive: bool = False) -> re.Pattern[str]:
    """既定では大文字・小文字を区別せずに正規表現をコンパイル"""
    flags = 0 if case_sensitive else re.IGNORECASE
    return re.compile(pattern, flags)


def load_rules() -> RulesConfig | None:
    """ルール TOML の読み込み（なければ None）"""
    path = default_rules_path()
    if not path.is_file():
        return None
    data = tomllib.loads(path.read_text(encoding="utf-8"))

    remotes_cfg = data.get("remotes", {})
    include_remotes: list[str] = []
    for inc_file in remotes_cfg.get("include_files", []):
        include_remotes.extend(strip_pattern_lines(Path(inc_file).expanduser()))
    exclude_remotes = tuple(remotes_cfg.get("exclude", []))

    skills_cfg = data.get("skills", {})
    skills = SkillConfig(
        source_dirs=tuple(Path(p).expanduser() for p in skills_cfg.get("source_dirs", [])),
        repo_exclude_dirs=tuple(skills_cfg.get("repo_exclude_dirs", [])),
        require_context=frozenset(skills_cfg.get("require_context", [])),
        reason=str(skills_cfg.get("reason", "対象リポジトリ外で定義されたスキル名が含まれています")),
    )

    rules: list[Rule] = []
    for entry in data.get("rule", []):
        case_sensitive = bool(entry.get("case_sensitive", False))
        scopes = frozenset(entry.get("scope", DEFAULT_SCOPES))
        exclude_res = tuple(
            compile_regex(pat, case_sensitive=False)
            for pat in entry.get("exclude_line_regex", [])
        )
        rules.append(
            Rule(
                id=str(entry["id"]),
                regex=compile_regex(str(entry["pattern"]), case_sensitive=case_sensitive),
                reason=str(entry["reason"]),
                scopes=scopes,
                when_repo_lacks=tuple(entry.get("when_repo_lacks", [])),
                exclude_line_regexes=exclude_res,
            )
        )

    allows: list[AllowEntry] = []
    for entry in data.get("allow", []):
        allows.append(
            AllowEntry(
                path_regex=compile_regex(entry["path"]) if entry.get("path") else None,
                rule_regex=compile_regex(entry["rule"]) if entry.get("rule") else None,
                line_regex=compile_regex(entry["line_regex"]) if entry.get("line_regex") else None,
            )
        )

    judge_cfg = data.get("judge")
    judge = None
    if judge_cfg:
        judge = JudgeConfig(
            model=str(judge_cfg["model"]),
            prompt=str(judge_cfg["prompt"]),
            advice=str(judge_cfg.get("advice", "")),
            max_chars=int(judge_cfg.get("max_chars", JudgeConfig.max_chars)),
            daily_limit=int(judge_cfg.get("daily_limit", JudgeConfig.daily_limit)),
        )

    posts_cfg = data.get("posts", {})
    return RulesConfig(
        rules_path=path,
        include_remotes=tuple(include_remotes),
        exclude_remotes=exclude_remotes,
        skills=skills,
        rules=tuple(rules),
        allows=tuple(allows),
        judge=judge,
        post_tools=tuple(re.compile(pat) for pat in posts_cfg.get("mcp_tools", [])),
        script_tools=tuple(re.compile(pat) for pat in posts_cfg.get("script_tools", [])),
        script_destination=re.compile(dest) if (dest := posts_cfg.get("script_destination")) else None,
        tool_allow=tuple(
            (re.compile(entry["prefix"]), frozenset(name.lower() for name in entry["allow"]))
            for entry in data.get("mcp_allow", [])
        ),
    )


def read_text_file(path: Path) -> str | None:
    """認証情報ファイル・通常ファイル以外・大きすぎるファイルを除いて本文を読む"""
    # 認証情報の保管先は Bash 実行前ガードと同じ判定で除く
    source = Path(__file__).resolve().parents[1] / ".claude/hooks/pre-bash-guard.py"
    spec = importlib.util.spec_from_file_location("pre_bash_guard", source)
    guard = importlib.util.module_from_spec(spec)
    sys.dont_write_bytecode = True
    spec.loader.exec_module(guard)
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


def run_git(repo: Path | None, args: list[str], *, check: bool = False) -> subprocess.CompletedProcess[bytes]:
    """git コマンドの実行（repo を指定すると -C で移動）"""
    cmd = ["git"]
    if repo is not None:
        cmd.extend(["-C", str(repo)])
    cmd.extend(args)
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=check)


def git_toplevel(path: Path) -> Path | None:
    """パスを含む Git リポジトリのルート（なければ None）"""
    target = path if path.is_dir() else path.parent
    if not target.exists():
        return None
    proc = run_git(target, ["rev-parse", "--show-toplevel"])
    if proc.returncode != 0:
        return None
    out = proc.stdout.decode("utf-8", errors="replace").strip()
    return Path(out).resolve() if out else None


def repo_remotes(repo_root: Path) -> list[str]:
    """リポジトリの remote URL の一覧（重複なし）"""
    proc = run_git(repo_root, ["remote", "-v"])
    if proc.returncode != 0:
        return []
    urls: list[str] = []
    seen: set[str] = set()
    for line in proc.stdout.decode("utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] not in seen:
            seen.add(parts[1])
            urls.append(parts[1])
    return urls


def is_rules_source_repo(repo_root: Path | None, config: RulesConfig) -> bool:
    """ルール TOML を置いたリポジトリ自身か判定"""
    if repo_root is None:
        return False
    source = config.rules_path.resolve()
    source_repo = git_toplevel(source.parent)
    if source_repo is None:
        return False
    return repo_root.resolve() == source_repo


def is_target_remote(url: str, config: RulesConfig) -> bool:
    """remote が対象のパターンに一致し、除外のパターンに一致しないか判定"""
    normalized = normalize_remote(url)
    return (
        bool(normalized)
        and any(matches_remote_pattern(normalized, pat) for pat in config.include_remotes)
        and not any(matches_remote_pattern(normalized, pat) for pat in config.exclude_remotes)
    )


def resolve_target(
    config: RulesConfig,
    *,
    repo_root: Path | None = None,
    remote_url: str = "",
) -> bool:
    """対象リポジトリか判定（remote_url があればそれを、なければ repo_root の remote を使う）"""
    if is_rules_source_repo(repo_root, config):
        return False
    if remote_url:
        return is_target_remote(remote_url, config)
    return repo_root is not None and any(is_target_remote(url, config) for url in repo_remotes(repo_root))


def collect_skill_names(directory: Path) -> set[str]:
    """SKILL.md を持つ直下のフォルダ名の一覧"""
    if not directory.is_dir():
        return set()
    names: set[str] = set()
    try:
        entries = list(directory.iterdir())
    except OSError:
        return set()
    for child in entries:
        if child.name.startswith("."):
            continue
        if child.is_dir() and (child / "SKILL.md").is_file():
            names.add(child.name)
    return names


def build_dynamic_skill_rules(config: RulesConfig, repo_root: Path | None) -> list[Rule]:
    """手元の個人スキル名から、リポジトリ共有のスキルを除いた検出ルールを作成"""
    collected: set[str] = set()
    for src in config.skills.source_dirs:
        collected.update(collect_skill_names(src))
    if not collected:
        return []

    excluded: set[str] = set()
    if repo_root is not None:
        for rel_dir in config.skills.repo_exclude_dirs:
            excluded.update(collect_skill_names(repo_root / rel_dir))

    active = sorted(collected - excluded)
    if not active:
        return []

    normal = [name for name in active if name not in config.skills.require_context]
    contextual = [name for name in active if name in config.skills.require_context]
    rules: list[Rule] = []

    if normal:
        # 長い名前から順に並べて前方一致の取りこぼしを防ぐ
        joined = "|".join(re.escape(name) for name in sorted(normal, key=len, reverse=True))
        rules.append(
            Rule(
                id="dynamic-personal-skill",
                regex=re.compile(rf"(?<![A-Za-z0-9_-])(?:{joined})(?![A-Za-z0-9_-])"),
                reason=config.skills.reason,
                scopes=DEFAULT_SCOPES,
            )
        )

    if contextual:
        joined = "|".join(re.escape(name) for name in sorted(contextual, key=len, reverse=True))
        rules.append(
            Rule(
                id="dynamic-personal-skill-contextual",
                regex=re.compile(
                    rf"(?:(?<![A-Za-z0-9_/-])(?:/|\$|(?:job|me|synced):)|skill\s*[:=]\s*[\"'`]?)(?:{joined})(?![A-Za-z0-9_-])",
                    re.IGNORECASE,
                ),
                reason=config.skills.reason,
                scopes=frozenset({"content", "commit_msg", "text"}),
            )
        )

    return rules


def is_allowed(
    config: RulesConfig,
    *,
    rel_path: str,
    rule_id: str,
    line_text: str,
) -> bool:
    """許可リストのいずれかに一致するか判定"""
    for entry in config.allows:
        if entry.path_regex and not entry.path_regex.search(rel_path):
            continue
        if entry.rule_regex and not entry.rule_regex.search(rule_id):
            continue
        if entry.line_regex and not entry.line_regex.search(line_text):
            continue
        return True
    return False


def rule_applies(rule: Rule, *, scope: str, repo_root: Path | None) -> bool:
    """検査の種類と when_repo_lacks の条件から、ルールを適用するか判定"""
    if scope not in rule.scopes:
        return False
    if rule.when_repo_lacks:
        if repo_root is None:
            return False
        for rel in rule.when_repo_lacks:
            if (repo_root / rel).exists():
                return False
    return True


def scan_lines(
    config: RulesConfig,
    rules: Iterable[Rule],
    *,
    repo_root: Path | None,
    rel_path: str,
    scope: str,
    numbered_lines: Iterable[tuple[int, str]],
    location_prefix: str = "",
) -> list[Finding]:
    """各行を適用ルールと照合し、許可リストに一致しない検出を返す"""
    active_rules = [r for r in rules if rule_applies(r, scope=scope, repo_root=repo_root)]
    if not active_rules:
        return []

    findings: list[Finding] = []
    prefix = location_prefix or rel_path
    for line_no, text in numbered_lines:
        if not text:
            continue
        for rule in active_rules:
            if not rule.regex.search(text):
                continue
            if any(ex.search(text) for ex in rule.exclude_line_regexes):
                continue
            if is_allowed(config, rel_path=rel_path, rule_id=rule.id, line_text=text):
                continue
            loc = f"{prefix}:{line_no}" if line_no > 0 else prefix
            findings.append(Finding(location=loc, rule_id=rule.id, reason=rule.reason))
    return findings


def scan_paths(
    config: RulesConfig,
    rules: Iterable[Rule],
    *,
    repo_root: Path | None,
    paths: Iterable[str],
    location_prefix: str = "path",
) -> list[Finding]:
    """ファイルのパスを適用ルールと照合し、許可リストに一致しない検出を返す"""
    active_rules = [r for r in rules if rule_applies(r, scope="path", repo_root=repo_root)]
    if not active_rules:
        return []

    findings: list[Finding] = []
    for rel_path in paths:
        for rule in active_rules:
            if not rule.regex.search(rel_path):
                continue
            if any(ex.search(rel_path) for ex in rule.exclude_line_regexes):
                continue
            if is_allowed(config, rel_path=rel_path, rule_id=rule.id, line_text=rel_path):
                continue
            findings.append(Finding(location=f"{location_prefix}:{rel_path}", rule_id=rule.id, reason=rule.reason))
    return findings


def parse_unified_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    """unified=0 の diff（結合 diff 含む）からファイル別の追加・変更行と行番号を抽出"""
    result: dict[str, list[tuple[int, str]]] = {}
    current_path: str | None = None
    line_no = 0
    in_hunk = False
    prefix_cols = 1

    for raw in diff_text.splitlines():
        if raw.startswith("diff --git ") or raw.startswith("diff --cc "):
            current_path = None
            in_hunk = False
            prefix_cols = 1
            continue
        if raw.startswith("+++ "):
            # Git は空白を含むファイル名の後ろにタブを付ける
            target = raw[4:].removesuffix("\t")
            if target == "/dev/null":
                current_path = None
            else:
                if target.startswith("b/"):
                    target = target[2:]
                if target.startswith('"') and target.endswith('"'):
                    target = target[1:-1]
                current_path = target
            in_hunk = False
            continue
        if raw.startswith("@@ "):
            match = HUNK_HEADER_RE.match(raw)
            if match:
                line_no = int(match.group(1))
                in_hunk = True
                prefix_cols = 1
            continue
        if raw.startswith("@@@"):
            # 結合 diff（@@@ ... @@@）では @ の数 - 1 列が差分プレフィックス
            at_count = len(raw) - len(raw.lstrip("@"))
            prefix_cols = max(1, at_count - 1)
            header = raw[at_count:].split("@" * at_count, 1)[0]
            plus_matches = re.findall(r"\+(\d+)", header)
            line_no = int(plus_matches[-1]) if plus_matches else 0
            in_hunk = True
            continue
        if not in_hunk or current_path is None:
            continue
        if raw.startswith("\\"):
            continue
        if prefix_cols == 1:
            if raw.startswith("+") and not raw.startswith("+++ "):
                result.setdefault(current_path, []).append((line_no, raw[1:]))
                line_no += 1
            elif raw.startswith(" "):
                line_no += 1
        else:
            if len(raw) < prefix_cols:
                continue
            prefix = raw[:prefix_cols]
            body = raw[prefix_cols:]
            # どの親にもない行だけを追加とし、片方の親から引き継いだ行は検査しない
            if prefix == "+" * prefix_cols:
                result.setdefault(current_path, []).append((line_no, body))
                line_no += 1
            elif "-" not in prefix:
                line_no += 1
    return result


def parse_commit_message_lines(text: str) -> list[tuple[int, str]]:
    """コメント行と scissors 行以降を除いたコミットメッセージ行を返す"""
    lines: list[tuple[int, str]] = []
    for idx, line in enumerate(text.splitlines(), start=1):
        if SCISSORS_RE.match(line):
            break
        if line.startswith("#"):
            continue
        lines.append((idx, line))
    return lines


def all_rules_for_repo(config: RulesConfig, repo_root: Path | None) -> list[Rule]:
    """TOML のルールと動的なスキル名のルールの一覧"""
    return [*config.rules, *build_dynamic_skill_rules(config, repo_root)]


def judge_text(config: RulesConfig, rel_path: str, lines: Iterable[str]) -> str:
    """AI の判定に渡す文章（許可リストの行と文字のない行を除く）"""
    return "\n".join(
        line.rstrip()
        for line in lines
        if re.search(r"\w", line)
        and not is_allowed(config, rel_path=rel_path, rule_id=JUDGE_RULE_ID, line_text=line)
    )


def judge_content_text(config: RulesConfig, added_map: dict[str, list[tuple[int, str]]]) -> str:
    """追加行のうち AI の判定に渡す文章（文書の行とコードのコメント行をファイル別の見出しで並べる）"""
    parts: list[str] = []
    for rel_path, numbered in added_map.items():
        lines = [text for _line_no, text in numbered]
        if Path(rel_path).suffix.lower() not in PROSE_EXTS:
            lines = [line for line in lines if COMMENT_LINE_RE.match(line)]
        body = judge_text(config, rel_path, lines)
        if body:
            parts.append(f"## {rel_path}\n{body}")
    return "\n".join(parts)


def split_chunks(text: str, limit: int) -> list[str]:
    """行の途中で切らない、上限の字数ごとの分割（上限より長い行は上限で切る）"""
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for line in text.splitlines():
        for start in range(0, len(line), limit):
            piece = line[start : start + limit]
            if current and size + len(piece) + 1 > limit:
                chunks.append("\n".join(current))
                current, size = [], 0
            current.append(piece)
            size += len(piece) + 1
    if current:
        chunks.append("\n".join(current))
    return chunks


def prepare_judge_state() -> Path:
    """判定結果の控えと1日の回数を置くフォルダの用意（その日の最初に古い記録を削除）"""
    state = Path.home() / ".local/state/local-context-judge"
    state.mkdir(parents=True, exist_ok=True)
    counter = state / f"calls-{date.today().isoformat()}"
    if not counter.exists():
        cutoff = time.time() - JUDGE_CACHE_DAYS * 86400
        for old in state.iterdir():
            try:
                if old != counter and (old.name.startswith("calls-") or old.stat().st_mtime < cutoff):
                    old.unlink()
            except FileNotFoundError:
                # 並行する別の検査が先に消した
                pass
        counter.touch()
    return state


def judge_once(judge: JudgeConfig, state: Path, text: str, timeout: int) -> tuple[bool, str]:
    """1つの文章の判定結果 (違反か, 理由)（同じ文章は控えを使い、実行できなければ JudgeUnavailable）"""
    key = hashlib.sha256("\0".join((judge.model, judge.prompt, text)).encode()).hexdigest()
    cache_file = state / f"{key}.json"
    try:
        cached = json.loads(cache_file.read_text(encoding="utf-8"))
        return bool(cached["violation"]), str(cached["reason"])
    except (OSError, ValueError, KeyError):
        pass

    counter = state / f"calls-{date.today().isoformat()}"
    with counter.open("a") as handle:
        # 並列の判定がそろって上限を超えないよう、確認と加算を1件ずつ行う
        fcntl.flock(handle, fcntl.LOCK_EX)
        if os.fstat(handle.fileno()).st_size >= judge.daily_limit:
            raise JudgeUnavailable(f"1日の上限 {judge.daily_limit} 回に達しました")
        handle.write(".")

    # 入れ子のセッションのフックがコミット中のリポジトリに触れないよう、場所と Git の環境変数を外す
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    try:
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
            cwd=state,
            env=env,
        )
        outer = json.loads(proc.stdout)
        if outer.get("is_error"):
            raise JudgeUnavailable(str(outer.get("result") or "判定のコマンドがエラーを返しました")[:100])
        result = outer["structured_output"]
        violation, reason = result["violation"], str(result["reason"])[:JUDGE_REASON_MAX_CHARS]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        raise JudgeUnavailable(f"判定のコマンドを実行できないか、結果を読めませんでした: {type(exc).__name__}") from exc

    cache_file.write_text(json.dumps({"violation": violation, "reason": reason}, ensure_ascii=False), encoding="utf-8")
    return violation, reason


def judge_findings(config: RulesConfig, items: Iterable[tuple[str, str]], *, strict: bool) -> list[Finding]:
    """文字列では決められない書き方の AI による判定（実行できないとき strict なら検出に加え、そうでなければ警告だけ）"""
    judge = config.judge
    if judge is None or os.environ.get("LOCAL_CONTEXT_JUDGE") == "off":
        return []
    jobs = [(location, chunk) for location, text in items for chunk in split_chunks(text, judge.max_chars)]
    if not jobs:
        return []
    timeout = JUDGE_STRICT_TIMEOUT_SECONDS if strict else JUDGE_TIMEOUT_SECONDS

    def run_job(chunk: str) -> tuple[bool, str] | JudgeUnavailable:
        """並列に実行する1件の判定（実行できなければ例外を結果として返す）"""
        try:
            return judge_once(judge, prepare_judge_state(), chunk, timeout)
        except JudgeUnavailable as exc:
            return exc
        except OSError as exc:
            return JudgeUnavailable(f"判定の記録を保存できませんでした: {type(exc).__name__}")

    # 同じ文章は1回だけ判定
    chunks = list(dict.fromkeys(chunk for _location, chunk in jobs))
    with ThreadPoolExecutor(max_workers=JUDGE_WORKERS) as pool:
        results = dict(zip(chunks, pool.map(run_job, chunks)))

    findings: list[Finding] = []
    unavailable: tuple[str, str] | None = None
    for location, chunk in jobs:
        result = results[chunk]
        if isinstance(result, JudgeUnavailable):
            unavailable = unavailable or (location, str(result))
        elif result[0]:
            findings.append(Finding(location=location, rule_id=JUDGE_RULE_ID, reason=f"{result[1]} {judge.advice}".strip()))
    if unavailable and strict:
        findings.append(
            Finding(
                location=unavailable[0],
                rule_id=f"{JUDGE_RULE_ID}-unavailable",
                reason=f"AI による判定を実行できませんでした（{unavailable[1]}）。時間をおいてやり直すか、本人に確認してください",
            )
        )
    elif unavailable:
        print(
            f"local-context-guard: AI による判定を実行できなかったため省きました（{unavailable[1]}）。push のときにもう一度判定します。",
            file=sys.stderr,
        )
    return findings


def check_pre_commit(config: RulesConfig, repo_root: Path) -> list[Finding]:
    """ステージ済みのパスと追加行を検査"""
    rules = all_rules_for_repo(config, repo_root)
    findings: list[Finding] = []

    # マージの確定では、相手から引き継いだ内容を除き、どの親とも異なる部分だけを比べる
    mode, revs = ["--cached"], []
    if run_git(repo_root, ["rev-parse", "-q", "--verify", "MERGE_HEAD"]).returncode == 0:
        tree = run_git(repo_root, ["write-tree"], check=True).stdout.decode().strip()
        mode, revs = ["--cc"], [tree, "HEAD", "MERGE_HEAD"]

    names_proc = run_git(
        repo_root,
        ["-c", "core.quotePath=false", "diff", *mode, "--name-only", "--diff-filter=ACMR", "-z", *revs],
        check=True,
    )
    paths = [p.decode("utf-8", errors="replace") for p in names_proc.stdout.split(b"\0") if p]
    findings.extend(scan_paths(config, rules, repo_root=repo_root, paths=paths))

    diff_proc = run_git(
        repo_root,
        [
            "-c",
            "core.quotePath=false",
            "diff",
            *mode,
            "--unified=0",
            "--no-color",
            "--no-ext-diff",
            "--no-textconv",
            "--diff-filter=ACMR",
            *revs,
        ],
        check=True,
    )
    added_map = parse_unified_added_lines(diff_proc.stdout.decode("utf-8", errors="replace"))
    for rel_path, numbered in added_map.items():
        findings.extend(
            scan_lines(
                config,
                rules,
                repo_root=repo_root,
                rel_path=rel_path,
                scope="content",
                numbered_lines=numbered,
            )
        )
    if not findings:
        findings = judge_findings(config, [("pre-commit", judge_content_text(config, added_map))], strict=False)
    return findings


def check_commit_msg(config: RulesConfig, repo_root: Path, msg_file: Path) -> list[Finding]:
    """コミットメッセージを検査"""
    rules = all_rules_for_repo(config, repo_root)
    text = msg_file.read_text(encoding="utf-8", errors="replace")
    numbered = parse_commit_message_lines(text)
    findings = scan_lines(
        config,
        rules,
        repo_root=repo_root,
        rel_path="COMMIT_EDITMSG",
        scope="commit_msg",
        numbered_lines=numbered,
        location_prefix="commit-msg",
    )
    if not findings:
        message = judge_text(config, "COMMIT_EDITMSG", (line for _line_no, line in numbered))
        findings = judge_findings(config, [("commit-msg", message)], strict=False)
    return findings


def commit_is_merge(repo_root: Path, commit: str) -> bool:
    """マージコミットか判定"""
    proc = run_git(repo_root, ["rev-list", "--parents", "-n", "1", commit], check=True)
    parts = proc.stdout.decode("utf-8", errors="replace").strip().split()
    return len(parts) > 2


def check_pre_push(
    config: RulesConfig,
    repo_root: Path,
    remote_name: str,
    remote_url: str,
    stdin_text: str,
) -> list[Finding]:
    """push する各コミットのメッセージ・パス・追加行を検査"""
    rules = all_rules_for_repo(config, repo_root)
    findings: list[Finding] = []
    judge_items: list[tuple[str, str]] = []
    seen_commits: set[str] = set()

    for raw_line in stdin_text.splitlines():
        parts = raw_line.split()
        if len(parts) < 4:
            continue
        _local_ref, local_sha, _remote_ref, remote_sha = parts[:4]
        if ZERO_SHA_RE.match(local_sha):
            continue

        # 送信先に既にある履歴（取り込んだ main など）は検査しない
        excluded = [] if ZERO_SHA_RE.match(remote_sha) else [remote_sha]
        if remote_name and remote_url:
            actual_url_proc = run_git(repo_root, ["remote", "get-url", remote_name])
            actual_url = actual_url_proc.stdout.decode("utf-8", errors="replace").strip()
            if actual_url_proc.returncode == 0 and actual_url == remote_url:
                refs_proc = run_git(
                    repo_root,
                    ["for-each-ref", "--format=%(objectname)", f"refs/remotes/{remote_name}/"],
                    check=True,
                )
                excluded.extend(t for t in refs_proc.stdout.decode("utf-8", errors="replace").splitlines() if t)

        commits_proc = run_git(repo_root, ["rev-list", local_sha, "--not", *excluded], check=True)
        commits = [c for c in commits_proc.stdout.decode("utf-8", errors="replace").splitlines() if c]

        for commit in commits:
            if commit in seen_commits:
                continue
            seen_commits.add(commit)
            short_sha = commit[:12]

            msg_proc = run_git(
                repo_root,
                ["show", "-s", "--format=%B", "--no-color", "--no-show-signature", commit, "--"],
                check=True,
            )
            msg_lines = [
                (idx, line)
                for idx, line in enumerate(
                    msg_proc.stdout.decode("utf-8", errors="replace").splitlines(), start=1
                )
            ]
            findings.extend(
                scan_lines(
                    config,
                    rules,
                    repo_root=repo_root,
                    rel_path="COMMIT_MSG",
                    scope="commit_msg",
                    numbered_lines=msg_lines,
                    location_prefix=f"commit:{short_sha}:msg",
                )
            )
            judge_items.append(
                (f"commit:{short_sha}:msg", judge_text(config, "COMMIT_MSG", (line for _line_no, line in msg_lines)))
            )

            # マージコミットは結合 diff（--cc）だけを見て、取り込んだ既存履歴の誤検知を防ぐ
            if commit_is_merge(repo_root, commit):
                diff_args = [
                    "-c",
                    "core.quotePath=false",
                    "diff-tree",
                    "--cc",
                    "--unified=0",
                    "--no-commit-id",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    commit,
                ]
            else:
                diff_args = [
                    "-c",
                    "core.quotePath=false",
                    "diff-tree",
                    "--root",
                    "-p",
                    "--unified=0",
                    "--no-commit-id",
                    "--no-color",
                    "--no-ext-diff",
                    "--no-textconv",
                    "--diff-filter=ACMR",
                    commit,
                ]
            diff_proc = run_git(repo_root, diff_args, check=True)
            added_map = parse_unified_added_lines(diff_proc.stdout.decode("utf-8", errors="replace"))
            findings.extend(
                scan_paths(
                    config,
                    rules,
                    repo_root=repo_root,
                    paths=added_map.keys(),
                    location_prefix=f"commit:{short_sha}:path",
                )
            )
            for rel_path, numbered in added_map.items():
                findings.extend(
                    scan_lines(
                        config,
                        rules,
                        repo_root=repo_root,
                        rel_path=rel_path,
                        scope="content",
                        numbered_lines=numbered,
                        location_prefix=f"commit:{short_sha}:{rel_path}",
                    )
                )
            judge_items.append((f"commit:{short_sha}", judge_content_text(config, added_map)))
    if not findings:
        findings = judge_findings(config, judge_items, strict=True)
    return findings


def check_text(
    config: RulesConfig,
    text: str,
    *,
    repo_root: Path | None,
    label: str = "text",
) -> list[Finding]:
    """PR 本文・下書きなど任意の文章を検査"""
    rules = all_rules_for_repo(config, repo_root)
    numbered = [(idx, line) for idx, line in enumerate(text.splitlines(), start=1)]
    return scan_lines(
        config,
        rules,
        repo_root=repo_root,
        rel_path=label,
        scope="text",
        numbered_lines=numbered,
        location_prefix=label,
    )


def inspect_added_lines(repo_root: str | Path, added_by_path: dict[str, list[str]]) -> list[Finding]:
    """終了時差分検査から使う、作業差分のパスと追加行の検査"""
    config = load_rules()
    if config is None:
        return []
    root = Path(repo_root).resolve()
    if not resolve_target(config, repo_root=root):
        return []
    rules = all_rules_for_repo(config, root)
    findings = scan_paths(config, rules, repo_root=root, paths=added_by_path.keys())
    for rel_path, lines in added_by_path.items():
        numbered = [(0, line) for line in lines]
        findings.extend(
            scan_lines(
                config,
                rules,
                repo_root=root,
                rel_path=rel_path,
                scope="content",
                numbered_lines=numbered,
            )
        )
    return findings


def format_findings(findings: list[Finding], rules_path: Path) -> str:
    """検出結果を拒否メッセージに整形"""
    lines = ["local-context-guard: 対象リポジトリに含めない記述を検出しました。"]
    # 検出行に秘密値が含まれ得るため、本文は表示しない（AI の判定の理由に入る短い引用を除く）
    lines.extend(f"  - {item.location} [{item.rule_id}] {item.reason}" for item in findings)
    lines.append(f"判定ルールと許可リストは {rules_path} で管理されています。")
    return "\n".join(lines)


def resolve_repo_arg(repo_arg: str | None, cwd: Path) -> tuple[Path | None, str]:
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


def main(argv: list[str] | None = None) -> int:
    """git フックと下書き検査 CLI の入口"""
    parser = argparse.ArgumentParser(prog="deny-local-context")
    sub = parser.add_subparsers(dest="mode", required=True)

    sub.add_parser("pre-commit")

    p_cmsg = sub.add_parser("commit-msg")
    p_cmsg.add_argument("msg_file", type=Path)

    p_push = sub.add_parser("pre-push")
    p_push.add_argument("remote_name", nargs="?", default="")
    p_push.add_argument("remote_url", nargs="?", default="")

    p_text = sub.add_parser("text")
    p_text.add_argument("--repo", default=None, help="対象リポジトリのパスまたは owner/repo")
    p_text.add_argument("--label", default="text", help="出力に表示する対象ラベル")
    p_text.add_argument("--force", action="store_true", help="リポジトリ判定を省き常に検査する")
    p_text.add_argument("file", nargs="?", type=Path, default=None)

    args = parser.parse_args(argv)
    config = load_rules()
    if config is None:
        if args.mode == "text":
            print(f"local-context-guard: 設定ファイルがありません: {default_rules_path()}", file=sys.stderr)
            return 1
        return 0

    cwd = Path.cwd()
    findings: list[Finding] = []

    try:
        if args.mode == "pre-commit":
            repo_root = git_toplevel(cwd)
            if repo_root is None:
                return 0
            if not resolve_target(config, repo_root=repo_root):
                return 0
            findings = check_pre_commit(config, repo_root)

        elif args.mode == "commit-msg":
            repo_root = git_toplevel(cwd)
            if repo_root is None:
                return 0
            if not resolve_target(config, repo_root=repo_root):
                return 0
            findings = check_commit_msg(config, repo_root, args.msg_file)

        elif args.mode == "pre-push":
            repo_root = git_toplevel(cwd)
            if repo_root is None:
                return 0
            if not resolve_target(config, repo_root=repo_root, remote_url=args.remote_url):
                return 0
            stdin_text = sys.stdin.read()
            findings = check_pre_push(
                config,
                repo_root,
                args.remote_name,
                args.remote_url,
                stdin_text,
            )

        elif args.mode == "text":
            repo_root, remote_spec = resolve_repo_arg(args.repo, cwd)
            if not args.force and not resolve_target(config, repo_root=repo_root, remote_url=remote_spec):
                return 0
            content = sys.stdin.read() if args.file is None else read_text_file(args.file)
            if content is None:
                print(f"local-context-guard: 読み取れないファイルです: {args.file}", file=sys.stderr)
                return 1
            findings = check_text(config, content, repo_root=repo_root, label=args.label)
            if not findings:
                body = judge_text(config, args.label, content.splitlines())
                findings = judge_findings(config, [(args.label, body)], strict=True)

    except Exception as exc:
        print(f"local-context-guard: 検査中にエラーが発生しました: {exc}", file=sys.stderr)
        return 1

    if findings:
        print(format_findings(findings, config.rules_path), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
