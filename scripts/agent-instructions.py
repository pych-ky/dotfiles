#!/usr/bin/env python3
"""Check the merged instructions and prepare Antigravity's always-on rule files."""

import hashlib
import os
from pathlib import Path
import re
import sys
import tomllib

REPO = Path(__file__).resolve().parents[1]
RULES = Path.home() / ".gemini/config/rules"
FILE_LIMIT = 24000


# Enforce the local budget and flag long or repeated instructions.
def check_size(body):
    config = REPO / "etc/codex/config.toml"
    limit = tomllib.loads(config.read_text())["project_doc_max_bytes"]
    # Keep 16 KiB for project and thread instructions in the combined Codex warning.
    budget = limit - 16 * 1024
    lines = body.splitlines()
    size = f"{len(lines)} lines, {len(body)} bytes"
    if len(body) > budget:
        sys.exit(
            f"error: merged instructions ({size}) exceed the local budget of {budget} bytes. "
            "Consolidate rules without dropping requirements."
        )
    if len(lines) >= 200 or len(body) >= 32 * 1024:
        print(
            f"warning: merged instructions ({size}). Review repeated rules and optional examples. "
            "Antigravity's shared 20,000-token budget is not checked here.",
            file=sys.stderr,
        )
    seen = {}
    for number, line in enumerate(lines, 1):
        if line.startswith(b"- "):
            first = seen.setdefault(line, number)
            if first != number:
                print(f"warning: possible duplicate rule at merged lines {first} and {number}", file=sys.stderr)


# Mark extra rules as always active and fingerprint them to detect local edits.
def modular(body):
    digest = hashlib.sha256(body).hexdigest().encode()
    return b"---\ntrigger: always_on\n# dotfiles: " + digest + b"\n---\n" + body


# Split at Markdown boundaries, allowing for the headers on extra rules.
def split(body):
    if re.search(rb"@\[[^\n\]]*\]\(", body):
        sys.exit("error: Antigravity expands includes before checking the file size. Inline the rule.")
    parts = []
    extra_limit = FILE_LIMIT - len(modular(b""))
    while body:
        limit = FILE_LIMIT if len(parts) < 2 else extra_limit
        end = len(body)
        if end > limit:
            # Prefer a section boundary unless a smaller unit avoids an extra file.
            next_limit = FILE_LIMIT if not parts else extra_limit
            end = 0
            for pattern in (rb"^## ", rb"^### ", rb"^(?:- |\d+\. |\n(?![ \t]))"):
                cuts = (m.start() for m in re.finditer(pattern, body, re.M) if m.start() <= limit)
                end = max(end, max(cuts, default=0))
                if len(body) - end <= next_limit:
                    break
            if not end:
                sys.exit(f"error: cannot split a rule within {limit} bytes. Add a heading or list item.")
        parts.append(body[:end])
        body = body[end:]
    return parts


# Check all replacements and removals before installing any instructions.
def obsolete_rules(names):
    # glob suppresses directory read errors and can miss case collisions on macOS.
    try:
        existing = [
            path for path in RULES.iterdir()
            if re.fullmatch(r"dotfiles-agents-[0-9]{3}\.md", path.name.lower())
        ]
    except FileNotFoundError:
        existing = []
    except OSError as error:
        sys.exit(f"error: cannot list Antigravity rules: {error}")
    if not existing and not names:
        return ""
    if RULES.resolve().is_relative_to(REPO):
        sys.exit(f"error: cannot generate agent instructions in the repository: {RULES}")
    parent = next(p for p in (RULES, *RULES.parents) if p.exists() or p.is_symlink())
    if not parent.is_dir() or not os.access(parent, os.W_OK | os.X_OK):
        sys.exit(f"error: cannot install Antigravity rules under {parent}")
    for path in existing:
        if path.name != path.name.lower() or path.is_symlink() or not path.is_file():
            sys.exit(f"error: expected a generated file: {path}")
        data = path.read_bytes()
        if data != modular(data.partition(b"\n---\n")[2]):
            sys.exit(f"error: unrecognized or modified dotfiles rule: {path}")
    return "".join(f"{p.name}\n" for p in existing if p.name not in names)


# Stage the rule files and verify that they preserve the full text.
def prepare(directory):
    body = (directory / "combined.md").read_bytes()
    check_size(body)
    parts = split(body)
    while len(parts) < 2:
        parts.append(b"")
    extra = [f"dotfiles-agents-{i:03}.md" for i in range(3, len(parts) + 1)]
    (directory / "obsolete").write_text(obsolete_rules(extra))
    names = ["AGENTS.md", "GEMINI.md", *extra]
    for i, (name, part) in enumerate(zip(names, parts)):
        (directory / name).write_bytes(part if i < 2 else modular(part))
    files = [(directory / name).read_bytes() for name in names]
    restored = b"".join(files[:2] + [data.partition(b"\n---\n")[2] for data in files[2:]])
    if restored != body or any(len(data) > FILE_LIMIT for data in files):
        sys.exit("error: Antigravity files do not reproduce the merged instructions within size limits")


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
