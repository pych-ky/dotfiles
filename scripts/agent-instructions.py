#!/usr/bin/env python3
"""Check the merged instructions and prepare Antigravity's always-on rule files."""

import hashlib
import os
from pathlib import Path
import re
import sys

REPO = Path(__file__).resolve().parents[1]
AGENTS = Path.home() / ".config/agents"
RULES = Path.home() / ".gemini/config/rules"
FILE_LIMIT = 24000
# Keep this fixed. Swap out a rule when a new one does not fit.
LIMIT = 28259


# Size each section to show where to cut.
def sections(body):
    rows, name, size = [], "(title)", 0
    for line in body.splitlines(keepends=True):
        if line.startswith((b"## ", b"### ")):
            rows.append((size, name))
            name, size = line.decode().strip(), 0
        size += len(line)
    rows.append((size, name))
    return "".join(f"{size:>8,}  {name}\n" for size, name in rows if size)


# Map the lowercase names of the reference files next to an instruction source to their paths.
def references(directory):
    return {path.name.lower(): path for path in directory.glob("*.md") if path.name != "AGENTS.md"}


# Stop on oversized instructions, repeated rules, and reference files that agents cannot find.
def check(body):
    errors = []
    seen = {}
    for number, line in enumerate(body.splitlines(), 1):
        if line.startswith(b"- "):
            first = seen.setdefault(line, number)
            if first != number:
                errors.append(f"duplicate rule at merged lines {first} and {number}")
    text = body.decode()
    public = references(REPO / ".config/agents")
    # The private instructions are linked from their own repository.
    local = (AGENTS / "AGENTS.local.md").resolve().parent
    private = {} if local == AGENTS.resolve() else references(local)
    for name in sorted(public.keys() & private.keys()):
        errors.append(f"reference file name is used by both public and private instructions: {name}")
    known = public | private
    cited = {name.lower() for name in re.findall(r"~/\.config/agents/([\w.-]+\.md)", text)}
    for name in sorted(cited - known.keys() - {"agents.md"}):
        errors.append(f"cited reference file does not exist: ~/.config/agents/{name}")
    for name in sorted(known.keys() - cited):
        errors.append(f"reference file is not cited in the instructions: {known[name]}")
    if re.search(r"@\S*\.config/agents/", text):
        errors.append("a reference file is cited with a leading @, which loads it at startup. Remove the @.")
    size = len(body)
    if size > LIMIT:
        sys.stderr.write(sections(body))
        errors.append(
            f"merged instructions ({size:,} bytes) exceed the limit of {LIMIT:,} bytes by {size - LIMIT:,}. "
            "Remove a rule or move it to a reference file or a repository's AGENTS.md."
        )
    if errors:
        sys.exit("\n".join(f"error: {error}" for error in errors))
    print(f"info: agent instructions: {size:,} / {LIMIT:,} bytes ({LIMIT - size:,} left)")


# List the lines missing from the installed copy so that agents recheck where each rule belongs.
def report_added(body):
    try:
        installed = set((AGENTS / "AGENTS.md").read_bytes().splitlines())
    except FileNotFoundError:
        return
    added = [line.decode() for line in body.splitlines() if line.strip() and line not in installed]
    if added:
        print(f"review: {len(added)} new or changed lines in the always-loaded instructions:")
        print("\n".join(f"  {line}" for line in added))
        print(
            "review: keep a line here only if it applies to every task, forbids an irreversible operation, "
            "or points to a reference file. Move other rules to a reference file."
        )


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
    report_added(body)
    check(body)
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
