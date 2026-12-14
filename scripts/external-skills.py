#!/usr/bin/env python3
"""Install pinned external skills and stage updates outside agent discovery paths."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

LOCK = Path(__file__).with_name("external-skills.lock.json")
HOME = Path.home()
AGENTS = HOME / ".agents/skills"
GITHUB = {
    "yomiyasu": ("nanaism/yomiyasu", "skills"),
    "pstack": ("cursor/plugins", "pstack/skills"),
    "find-skills": ("vercel-labs/skills", "skills"),
    "cua-driver": ("trycua/cua", "libs/cua-driver/rust/Skills"),
}


# Fingerprint a skill inventory with stable key ordering.
def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()


# Resolve the managed installation directory.
def location(name):
    if name == "orca-guides":
        return HOME / ".local/share/orca-guides"
    if name == "cua-driver":
        return HOME / ".cua-driver/skills" / name
    return AGENTS / name


# List the tool-specific links for a skill.
def links(name):
    if name == "orca-guides":
        return []
    roots = [HOME / ".claude/skills"]
    if shutil.which("agy"):
        roots.append(HOME / ".gemini/antigravity-cli/skills")
    if name == "cua-driver":
        roots.append(AGENTS)
        for parent in (".gemini/config", ".hermes", ".gemini/antigravity", ".gemini",
                       ".openclaw", ".config/opencode", ".prime/agent"):
            path = HOME / parent / "skills"
            if path.is_dir():
                roots.append(path)
    return [root / name for root in roots]


# Record content hashes and executable flags for a skill tree.
def files(root):
    if root.is_symlink() or not root.is_dir():
        raise ValueError(f"expected a directory: {root}")
    result = {}
    for path in root.rglob("*"):
        if path.name.startswith(".env") or path.name in {"credentials", "secrets", ".git"}:
            raise ValueError(f"unexpected path in skill: {path}")
        if path.is_symlink():
            raise ValueError(f"unexpected symlink: {path}")
        if path.is_dir():
            continue
        if not path.is_file():
            raise ValueError(f"unexpected file type: {path}")
        result[path.relative_to(root).as_posix()] = (
            hashlib.sha256(path.read_bytes()).hexdigest(), bool(path.stat().st_mode & 0o111)
        )
    if root.name.removeprefix("new-") != "orca-guides" and "SKILL.md" not in result:
        raise ValueError(f"missing SKILL.md: {root}")
    return result


# Check pinned files and identify missing installations or links.
def verify(entry, install=False):
    missing, missing_links = [], {}
    for name, expected in entry["skills"].items():
        root = location(name)
        if install and not root.exists() and not root.is_symlink():
            missing.append(name)
        elif digest(files(root)) != expected:
            raise ValueError(f"unreviewed changes in {root}")
        for link in links(name):
            if install and not link.exists() and not link.is_symlink():
                missing_links[link] = root
                continue
            if not link.is_symlink() or link.resolve() != root.resolve():
                raise ValueError(f"unexpected or missing link: {link}")
    return missing, missing_links


# Resolve the upstream revision for a skill group.
def upstream_commit(group):
    target = "HEAD"
    if group == "cua-driver":
        version = subprocess.check_output(["cua-driver", "--version"], text=True).split()[-1]
        target = f"refs/tags/cua-driver-rs-v{version}"
    url = f"https://github.com/{GITHUB[group][0]}.git"
    refs = subprocess.check_output(["git", "ls-remote", "--exit-code", url, target, target + "^{}"],
                                   text=True)
    # Annotated tags have a separate entry for the commit they point to.
    commits = {name: oid for oid, name in (line.split("\t") for line in refs.splitlines())}
    if target not in commits:
        raise ValueError(f"missing upstream ref: {target}")
    return commits.get(target + "^{}", commits[target])


# Retrieve the selected skill directories at a Git revision.
def github(group, names, ref, dest):
    repo, prefix = GITHUB[group]
    url = f"https://github.com/{repo}.git"

    # Read blobs directly, without checking out or executing upstream files.
    with tempfile.TemporaryDirectory() as tmp:
        # Run a Git operation for the temporary checkout.
        def git(*args, data=None):
            return subprocess.check_output(["git", "-C", tmp, *args], input=data)

        git("init", "--bare", "-q")
        git("fetch", "-q", "--depth=1", "--no-tags", "--filter=blob:none", url, ref)
        entries = git("ls-tree", "-rz", ref, "--", *(f"{prefix}/{name}" for name in names))
        blobs = {}
        for entry in entries.rstrip(b"\0").split(b"\0"):
            meta, path = entry.decode().split("\t", 1)
            mode, _, oid = meta.split()
            name, subpath = path.removeprefix(prefix + "/").split("/", 1)
            if group == "cua-driver" and subpath in ("WINDOWS.md", "LINUX.md"):
                continue
            if name not in names or mode not in ("100644", "100755") or any(
                    part in ("", ".", "..") for part in subpath.split("/")):
                raise ValueError(f"unsupported Git entry: {path!r}")
            blobs[dest / name / subpath] = (mode, oid)

        ids = sorted({oid for _, oid in blobs.values()})
        git("fetch", "-q", "--no-tags", "--no-write-fetch-head", "--stdin", url,
            data=("\n".join(ids) + "\n").encode())
        for out, (mode, oid) in blobs.items():
            out.parent.mkdir(parents=True, exist_ok=True)
            with out.open("xb") as stream:
                stream.write(git("cat-file", "blob", oid))
            out.chmod(0o755 if mode == "100755" else 0o644)


# Prepare local copies of the Orca guides.
def orca(names, dest):
    # Keep the local installer and its metadata out of every live skills directory.
    names = names.keys() - {"orca-guides"}
    guides = dest / "orca-guides"
    guides.mkdir()
    with tempfile.TemporaryDirectory() as tmp:
        args = [arg for name in names for arg in ("--skill", name)]
        subprocess.run(["orca", "skills", "install", "--local", "--agent", "codex", *args],
                       cwd=tmp, check=True, stdout=subprocess.DEVNULL)
        for name in names:
            folder = dest / name
            source = Path(tmp) / ".agents/skills" / name
            if set(files(source)) != {"SKILL.md"}:
                raise ValueError(f"unexpected Orca bundle: {name}")
            shutil.copytree(source, folder)
            topic = "computer-use" if name == "orca-computer-use" else name
            guide = subprocess.check_output(["orca", "skills", "get", topic, "--full"], text=True)
            guide = re.sub(r"^This guide covers .*?ORCA skills get orca-cli .*",
                           "Read the named section under Bundled references below.", guide, flags=re.M)
            guide = re.sub(r"`ORCA skills get (orca-cli|orchestration) --reference ([^`]+)`",
                           r"`\1.md` (section \2)", guide)
            guide = guide.replace("`ORCA skills get orchestration`", "`orchestration.md`")
            if not guide.strip() or "ORCA skills get " in guide:
                raise ValueError(f"unexpected Orca guide: {name}")
            (guides / f"{name}.md").write_text(guide)
    return subprocess.check_output(["orca", "--version"], text=True).strip()


# Retrieve a group from its configured distribution source.
def fetch(group, names, ref, dest):
    if group == "orca":
        return orca(names, dest)
    github(group, names, ref, dest)
    if group == "find-skills":
        # Keep discovery, without the upstream instructions for unattended installs.
        path = dest / group / "SKILL.md"
        text = path.read_text()
        text = text.replace("npx skills", "skills")
        text = re.sub(r"^- `skills (add|update).*?\n", "", text, flags=re.M)
        text, count = re.subn(r"3\. The install command.*?## Common Skill Categories",
                               "3. A link to the source for inspection\n\n"
                               "Use the installed CLI only for search. Review the complete "
                               "bundle outside skill directories before installation. "
                               "Use update-mac-apps for managed updates.\n\n"
                               "## Common Skill Categories", text, flags=re.S)
        if count != 1:
            raise ValueError("find-skills instructions changed, review the adaptation")
        path.write_text(text)
    return ref


# Record the revision and fingerprints of the selected skills.
def snapshot(path, names, ref):
    return {"revision": ref, "skills": {name: digest(files(path / name)) for name in names}}


# Save the updated revision and content pins.
def write_lock(lock):
    with tempfile.NamedTemporaryFile(dir=LOCK.parent, mode="w", delete=False) as output:
        json.dump(lock, output, indent=2)
        output.write("\n")
    os.replace(output.name, LOCK)


# Install verified files and recover the previous copies on failure.
def deploy(lock, group, src, new, missing, missing_links):
    old = lock[group]
    changed = [name for name, value in new["skills"].items()
               if name in missing or old["skills"][name] != value]
    # Keep backups outside the discovery paths until all links and files verify.
    state = HOME / ".local/state/external-skills"
    state.mkdir(parents=True, exist_ok=True)
    backup = Path(tempfile.mkdtemp(dir=state, prefix=group + "-"))
    created, moved = [], []
    try:
        for name in changed:
            location(name).parent.mkdir(parents=True, exist_ok=True)
            stage = backup / ("new-" + name)
            shutil.copytree(src / name, stage, symlinks=True)
            if digest(files(stage)) != new["skills"][name]:
                raise ValueError(f"candidate changed: {name}")
        if verify(old, install=True) != (missing, missing_links) or json.loads(LOCK.read_text()) != lock:
            raise ValueError("installation or lock changed during update")
        for name in changed:
            target = location(name)
            if name not in missing:
                target.rename(backup / name)
            moved.append(name)
            (backup / ("new-" + name)).rename(target)
        for link, root in missing_links.items():
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(root)
            created.append(link)
        verify(new)
        if new != old:
            write_lock({**lock, group: new})
    except BaseException:
        for link in reversed(created):
            link.unlink()
        for name in reversed(moved):
            target = location(name)
            if target.exists():
                target.rename(backup / ("new-" + name))
            if (backup / name).exists():
                (backup / name).rename(target)
        raise
    finally:
        if not any((backup / name).exists() for name in changed):
            shutil.rmtree(backup)
    if backup.exists():
        print("previous files:", backup)


# Apply the requested operation to one skill group.
def run(args, lock, group):
    old = lock[group]
    names = old["skills"]
    missing, missing_links = verify(old, args.command == "install")
    if args.command == "install" and (missing or missing_links):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            if missing:
                ref = fetch(group, names, old["revision"], path)
                if snapshot(path, names, ref)["skills"] != names:
                    raise ValueError("source differs from lock, review before installing")
            deploy(lock, group, path, old, missing, missing_links)
    elif args.command == "prepare":
        ref = upstream_commit(group) if group in GITHUB else None
        if ref == old["revision"]:
            print(group, "unchanged", ref)
            return
        path = Path(tempfile.mkdtemp(prefix="review-skills-"))
        ref = fetch(group, names, ref, path)
        new = snapshot(path, names, ref)
        if new["skills"] == names:
            shutil.rmtree(path)
            print(group, "unchanged", ref)
            return
        print(group, path, ref, digest([group, old, new]))
        for name in names:
            before, after = files(location(name)), files(path / name)
            for key in sorted(before.keys() | after.keys()):
                if before.get(key) != after.get(key):
                    print("changed", name, repr(key))
        return
    elif args.command == "apply":
        new = snapshot(args.path, names, args.revision)
        if digest([group, old, new]) != args.reviewed:
            raise ValueError("candidate or baseline differs from review")
        deploy(lock, group, args.path, new, missing, missing_links)
    if args.command == "install" and os.environ.get("DOTFILES_BOOTSTRAP") == "1":
        if missing or missing_links:
            print(f"changed: installed {group}")
    else:
        print(group, "ok", len(names.keys() - {"orca-guides"}))


# Select skill groups and report any failed operations.
def main():
    lock = json.loads(LOCK.read_text())
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("check", "install", "prepare"):
        commands.add_parser(command).add_argument("groups", nargs="*", choices=lock)
    apply = commands.add_parser("apply")
    apply.add_argument("groups", nargs=1, choices=lock)
    apply.add_argument("path", type=Path)
    apply.add_argument("revision")
    apply.add_argument("--reviewed", required=True)
    args = parser.parse_args()
    failed = False
    for group in args.groups or lock:
        try:
            run(args, lock, group)
        except (OSError, ValueError, subprocess.CalledProcessError) as e:
            print(f"error: {group}: {e}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
