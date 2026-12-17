#!/usr/bin/env python3
"""Delete one vault note with `git rm`, or refuse with a reason and change nothing.

    delete_note.py [--vault PATH] [--dry-run] "<vault-relative path>"

Deleting by hand leaves every [[link]] to the note broken and, in a careless hand, loses work. The
vault's own rules for what may be deleted lived only in skill text; this enforces them. It refuses:

  * a path that leaves the vault (absolute, `..`, a dot-directory, or through a symlink);
  * anything but an existing `.md` note;
  * anything under `Projects/` or `Contributions/`, a folder listed as unmanaged in the vault's
    .dev-workbook.json, and the root `Home.md`, `TasksArchive.md` and `WorkPlanning.md` — compared
    in any letter case, since the usual filesystems ignore it;
  * a vault that is not a git repository with a commit, and a note git does not track or that has
    changes not yet committed: the deleted text must be in a commit, which is the recycle bin;
  * a note that current-state notes still reference, by `[[link]]` or `supersedes:` /
    `superseded_by:`, resolved the way `rename_note.py` resolves them plus ambiguous links that may
    mean it. Fix those first; each referring note is listed. A link inside a code fence counts.

References from history notes (a workspace's `Log/` and `ProgressLog.md`, `TasksArchive.md`,
`Archived/`) do not block; a successful delete lists them as links left pointing at a deleted note.
Links from folders listed as unmanaged are not checked; nor are Markdown links like
`[x](Resources/foo.md)` or `.canvas` files, which neither this nor a rename counts or rewrites.

The deletion is staged, not committed: the session-end sync commits everything pending, under its
own message. Recover with `git log --diff-filter=D -- <path>` and `git checkout <sha>^ -- <path>`.
The scan and the `git rm` run under one hold of the vault lock (hooks/vault_lock.py), which every vault
writer shares; it waits at most 60 seconds (DEVWB_LOCK_WAIT overrides that).
"""

from __future__ import annotations

import argparse
import shlex
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vault_lock  # noqa: E402
import vault_settings  # noqa: E402
from dev_workbook_paths import resolve_vault  # noqa: E402
from rename_note import in_vault, is_versioned, quote, referrers  # noqa: E402

NEVER_UNDER = ("projects", "contributions")
NEVER_AT_ROOT = ("home.md", "tasksarchive.md", "workplanning.md")
SHOW = 20


def listed(paths: list[str]) -> str:
    shown = ", ".join(quote(p) for p in paths[:SHOW])
    return shown + (f", and {len(paths) - SHOW} more" if len(paths) > SHOW else "")


def git(vault: Path, *args: str) -> subprocess.CompletedProcess:
    # Literal pathspecs: a note's name may hold glob characters, which git would expand.
    return subprocess.run(["git", "--literal-pathspecs", "-C", str(vault), *args],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def check_location(vault: Path, rel: str) -> None:
    parts = [p.casefold() for p in Path(rel).parts]
    if parts[0] in NEVER_UNDER:
        raise ValueError(f"{quote(rel)} is in {Path(rel).parts[0]}/, whose notes are never deleted")
    if parts[0] in {u.casefold() for u in vault_settings.unmanaged(vault)}:
        raise ValueError(f"{quote(rel)} is in an unmanaged folder, which dev-workbook never changes")
    if len(parts) == 1 and parts[0] in NEVER_AT_ROOT:
        raise ValueError(f"{quote(rel)} is a root note that is never deleted")


def check_recoverable(vault: Path, rel: str) -> None:
    """The note's text must be in a commit: tracked, with nothing staged or edited on top."""
    if not is_versioned(vault):
        raise ValueError("the vault is not a git repository, so a deleted note could not be recovered")
    if git(vault, "rev-parse", "--verify", "-q", "HEAD").returncode != 0:
        raise ValueError("the vault has no commits yet, so a deleted note could not be recovered")
    if git(vault, "symbolic-ref", "-q", "HEAD").returncode != 0:
        raise ValueError("the vault is on a detached HEAD, where a commit may be lost: check out a branch first")
    gd = git(vault, "rev-parse", "--git-dir").stdout.strip()
    if gd:
        gitdir = Path(gd) if Path(gd).is_absolute() else vault / gd
        for marker, state in (("MERGE_HEAD", "a merge"), ("rebase-merge", "a rebase"), ("rebase-apply", "a rebase"),
                              ("CHERRY_PICK_HEAD", "a cherry-pick"), ("REVERT_HEAD", "a revert")):
            if (gitdir / marker).exists():
                raise ValueError(f"the vault has {state} in progress: finish or abort it first")
    if git(vault, "ls-files", "--error-unmatch", "--", rel).returncode != 0:
        raise ValueError(f"{quote(rel)} is not tracked by git, so it could not be recovered")
    flag = git(vault, "ls-files", "-v", "--", rel).stdout[:1]
    changed = git(vault, "status", "--porcelain", "--untracked-files=no", "--", rel).stdout.strip()
    if changed or flag != "H":
        why = "has uncommitted changes" if changed else "is marked assume-unchanged or skip-worktree"
        raise ValueError(f"{quote(rel)} {why}, so its content would not be recoverable: commit or discard them first")


def title_of(text: str) -> str | None:
    for line in text.split("\n"):
        if line.startswith("# "):
            return line[2:].strip() or None
    return None


def delete(vault: Path, rel: str, dry_run: bool = False) -> tuple[str | None, list[str]]:
    """(the note's title, history notes left linking to it). Raises ValueError on a refusal."""
    path = in_vault(vault, rel)
    if path.suffix != ".md":
        raise ValueError(f"only a .md note can be deleted: {quote(rel)}")
    check_location(vault, rel)
    if not path.is_file():
        raise ValueError(f"no such note: {quote(rel)}")
    check_recoverable(vault, rel)
    blocking, history = referrers(vault, rel)
    if blocking:
        raise ValueError(f"{quote(rel)} is still referenced by {len(blocking)} current note(s): "
                         f"{listed(blocking)}. Fix those links first, then delete it.")
    title = title_of(path.read_text(encoding="utf-8", errors="replace"))
    if not dry_run:
        r = git(vault, "rm", "--quiet", "--", rel)
        if r.returncode != 0:
            last = r.stderr.strip().splitlines()[-1] if r.stderr.strip() else str(r.returncode)
            raise ValueError(f"git rm failed, nothing was deleted (safe to retry): {last}")
    return title, history


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vault")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("path")
    a = ap.parse_args(argv)

    vault = resolve_vault(a.vault)
    if vault is None or not vault.is_dir():
        print(f"delete_note: vault not found: {vault}", file=sys.stderr)
        return 2
    vault = vault.resolve()
    try:
        with vault_lock.locked(vault, who="delete"):
            title, history = delete(vault, a.path, a.dry_run)
    except (ValueError, vault_lock.Busy, OSError, subprocess.SubprocessError) as exc:
        print(f"delete_note: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    left = (f"{len(history)} history note(s) link to it and would be left pointing at a deleted note: {listed(history)}"
            if a.dry_run else
            f"left pointing at the deleted note, in {len(history)} history note(s): {listed(history)}") if history else None
    if a.dry_run:
        print(f"{quote(a.path)}: would delete it (title {quote(title or Path(a.path).stem)}; no current note links to it)")
    else:
        print(f"{quote(a.path)}: deleted, staged with git rm; the next vault sync commits it")
        print(f"recover: git log --diff-filter=D -- {shlex.quote(a.path)}  then  "
              f"git checkout <sha>^ -- {shlex.quote(a.path)}")
    if left:
        print(left)
    return 0


if __name__ == "__main__":
    sys.exit(main())
