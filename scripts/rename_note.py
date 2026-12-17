#!/usr/bin/env python3
"""Rename or move one vault note and rewrite every reference to it, vault-wide.

Used by `condense-vault` to fix `bad-name`, `legacy-name`, `dup-name` and `root-stray` findings.
Renaming a note by hand leaves every [[link]] to it broken, and a rename that rewrites only links
leaves `supersedes:` frontmatter pointing at a name that no longer exists. This does both.

    rename_note.py [--vault PATH] [--dry-run] "<old vault-relative path>" "<new vault-relative path>"

What it rewrites, in every note outside `Archived/`, dot-directories and folders listed as
unmanaged in the vault's .dev-workbook.json:

  * `[[Old]]`, `[[Old|alias]]`, `[[Old\\|alias]]` (inside a table), `[[Old#heading]]`, and the
    path-qualified forms `[[Folder/Old` that point at the renamed note — in any letter case and
    with or without a `.md` suffix, since viewers resolve `[[old.md]]` to the same note.
  * `supersedes:` / `superseded_by:` frontmatter naming the note — scalar, inline list or block list.

Two rules keep it from rewriting links that meant a different note:

  * A link is rewritten only when it names the renamed note: its target is the end of that note's
    path (`[[Old]]`, `[[Log/Old]]`, `[[Alpha/Log/Old]]`), or its path is the note's folder or
    workspace (`[[Alpha/Old]]`).
  * If that target also names another note, the link is rewritten only inside the renamed note's
    own workspace (`Projects/<name>/`); elsewhere it may mean the other one.

Every rewritten link uses the shortest path that names the moved note and no other — bare when the
new name is unique, `[[Alpha/Log/2026-10-01]]` when it is not.

The file is moved with `git mv` when git tracks it, a plain move otherwise. Concurrent callers
are serialised with the vault lock (hooks/vault_lock.py, shared with every vault writer), so parallel runs never interleave read-modify-write on one note.
Fails closed: a missing source or an existing target changes nothing, and neither does a path that
leaves the vault (absolute, `..`, a dot-directory, or through a symlink) — git stores symlinks, so
one can arrive with a pull and must not turn a rename into a move out of, or into, the vault. The
note is moved before any link is rewritten, so a failed move leaves every note as it was.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))

import vault_lock  # noqa: E402
import vault_settings  # noqa: E402
from dev_workbook_paths import resolve_vault  # noqa: E402
from vault_maintain import shortest_ref, suffix_counts, write_atomic  # noqa: E402

SUPERSESSION_KEYS = ("supersedes", "superseded_by")


def quote(text: str, limit: int = 200) -> str:
    """Text from the vault as one safe token: control and format characters escaped, backticked."""
    out = []
    for ch in text[:limit]:
        if ch == "`" or not ch.isprintable():
            code = ord(ch)
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}" if code < 0x10000 else f"\\U{code:08x}")
        else:
            out.append(ch)
    return "`" + "".join(out) + ("…" if len(text) > limit else "") + "`"


def is_versioned(vault: Path) -> bool:
    r = subprocess.run(["git", "-C", str(vault), "rev-parse", "--is-inside-work-tree"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0 and r.stdout.strip() == "true"


def is_tracked(vault: Path, rel: str) -> bool:
    """`git mv` refuses an untracked file — after the links are already rewritten — so check first."""
    r = subprocess.run(["git", "-C", str(vault), "ls-files", "--error-unmatch", "--", rel],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode == 0


def notes(vault: Path, archived: bool = False):
    """Every note whose links a rename may rewrite — never one in a folder listed as unmanaged.
    `archived` adds Archived/, which a rename never edits but a delete must know links into."""
    skip = () if archived else ("Archived",)
    unmanaged = {u.casefold() for u in vault_settings.unmanaged(vault)}
    for p in vault.rglob("*.md"):
        rel = p.relative_to(vault)
        if any(part.startswith(".") for part in rel.parts) or rel.parts[0] in skip \
                or rel.parts[0].casefold() in unmanaged:
            continue
        if p.is_symlink():
            continue
        yield p, rel


def workspace_of(rel: Path, vault: Path | None = None) -> Path | None:
    """`Projects/<name>` for a note inside a workspace, or `Projects/<group>/<name>` when `<name>`
    sits in a group folder (one that is not a workspace itself); None outside Projects/."""
    if rel.parts[0] != "Projects" or len(rel.parts) <= 2:
        return None
    if vault is not None and len(rel.parts) > 3 \
            and not (vault / Path(*rel.parts[:2]) / ".vault-config.json").is_file() \
            and (vault / Path(*rel.parts[:3]) / ".vault-config.json").is_file():
        return Path(*rel.parts[:3])
    return Path(*rel.parts[:2])


def nfc(s: str) -> str:
    """Names compared in one Unicode form: macOS may store `é` decomposed while a link types it
    composed, and a viewer treats the two as the same note."""
    return unicodedata.normalize("NFC", s)


def name_forms(name: str) -> list[str]:
    """The spellings of a name a link or a supersession value may use, longest first."""
    return sorted({nfc(name), unicodedata.normalize("NFD", name)}, key=len, reverse=True)


def rewrite_supersession(text: str, old: str, new: str, flags: int = 0) -> str:
    """Rewrite the old name inside supersedes/superseded_by values, in any YAML list shape."""
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if not m:
        return text
    lines, key = m.group(1).split("\n"), None
    token = re.compile(r"(?<![\w-])" + re.escape(old) + r"(?![\w-])", flags)
    for i, line in enumerate(lines):
        km = re.match(r"^([A-Za-z_][\w-]*):(.*)$", line)
        if km:
            key = km.group(1)
            if key in SUPERSESSION_KEYS:
                lines[i] = f"{key}:" + token.sub(new, km.group(2))
        elif key in SUPERSESSION_KEYS and re.match(r"^\s*-\s", line):
            lines[i] = token.sub(new, line)
    return "---\n" + "\n".join(lines) + "\n---\n" + text[m.end():]


def in_vault(vault: Path, rel: str) -> Path:
    """vault/rel, or ValueError when rel could leave the vault: absolute, `..`, a dot-directory,
    or any existing part of it a symlink. `anchor`, not `is_absolute()`: on Windows `/etc/hosts` and
    `C:x` are not absolute, yet joining either to the vault leaves it."""
    p = Path(rel)
    if not rel or p.anchor or any(part in ("", ".", "..") or part.startswith(".") or (os.name == "nt" and ":" in part)
                                  for part in p.parts):
        raise ValueError(f"not a path inside the vault: {quote(rel)}")
    cur = vault
    for part in p.parts:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"refusing a path through a symlink: {quote(rel)}")
    try:
        cur.resolve().relative_to(vault.resolve())
    except (OSError, ValueError):
        raise ValueError(f"not a path inside the vault: {quote(rel)}") from None
    return cur


class Matcher:
    """Which `[[links]]` and supersession values name one note — rename's rewrite and delete's
    referrer scan ask the same question, so they cannot disagree about what a link means."""

    def __init__(self, vault: Path, old: str):
        self.rel = rel = Path(old)
        self.name = rel.stem
        self.ws = workspace_of(rel, vault)
        # By name, not rglob(name): a name holding `[`, `*` or `?` is a glob pattern to rglob.
        self.forms = name_forms(self.name)
        # Every note the vault's links can resolve to — Archived/ included, since links still reach it.
        walked = [r for r in (p.relative_to(vault) for p in vault.rglob("*.md"))
                  if not any(x.startswith(".") for x in r.parts)]
        self.shared = any(r != rel and nfc(r.name) == nfc(rel.name) for r in walked)
        self.paths = {nfc(r.with_suffix("").as_posix()) for r in walked}
        # Indexed by lower-cased last path component: a link names a note by the end of its path.
        self._by_last: dict[str, list[str]] = {}
        for path in self.paths:
            self._by_last.setdefault(path.lower().rsplit("/", 1)[-1], []).append(path)
        self.old_rel = nfc(rel.with_suffix("").as_posix())
        # Path prefixes that can only mean this note: its own folder, and its workspace root.
        folders = [nfc(rel.parent.as_posix())] + ([nfc(self.ws.as_posix())] if self.ws else [])
        self.prefixes = set()
        for f in folders:
            if f and f != ".":
                self.prefixes.add((f + "/").lower())
                self.prefixes.add((f.replace("Projects/", "", 1) + "/").lower())
        self.link = re.compile(
            r"\[\[[ \t]*((?:[^\[\]|#\n]*/)?)(?:" + "|".join(map(re.escape, self.forms))
            + r")(?:\.md)?[ \t]*(?=\]\]|\||\\\||#)",
            re.IGNORECASE,
        )

    def named_by(self, target: str) -> list[str]:
        t = nfc(target).lower()
        return [p for p in self._by_last.get(t.rsplit("/", 1)[-1], ())
                if p.lower() == t or p.lower().endswith("/" + t)]

    def in_workspace(self, rel: Path) -> bool:
        return self.ws is not None and rel.is_relative_to(self.ws)

    def names(self, pre: str, in_ws: bool, conservative: bool = False) -> bool:
        """Does a link written with path prefix `pre`, in a note that is (`in_ws`) or is not in the
        note's workspace, mean this note? Conservative: an ambiguous link counts too."""
        pre = nfc(pre)
        if pre.lower() in self.prefixes:
            return True
        # Resolve the link the way a viewer does: by the end of the note's path. A
        # `[[Log/x]]` written in another workspace means that workspace's log, not this one.
        hits = self.named_by(pre + nfc(self.name))
        if self.old_rel not in hits:
            return False
        return conservative or len(hits) == 1 or in_ws

    def supersession_applies(self, in_ws: bool, conservative: bool = False) -> bool:
        return conservative or not self.shared or in_ws

    def links_in(self, text: str, in_ws: bool, conservative: bool = False) -> bool:
        return any(self.names(m.group(1), in_ws, conservative) for m in self.link.finditer(text))

    def supersedes_in(self, text: str) -> bool:
        # Detection only, so conservative: CRLF frontmatter and any letter case count.
        text = text.replace("\r\n", "\n")
        return any(rewrite_supersession(text, form, "\0", re.IGNORECASE) != text for form in self.forms)


def is_history(rel: Path) -> bool:
    """Notes that record what happened rather than what is true now: a link from one to a deleted
    note is left pointing at it, not a reason to keep the note."""
    parts = [p.casefold() for p in rel.parts]
    if parts[0] in ("archived", ) or parts == ["tasksarchive.md"]:
        return True
    return parts[0] == "projects" and len(parts) >= 3 and (
        parts[2] == "log" or (len(parts) == 3 and parts[2] == "progresslog.md"))


def referrers(vault: Path, old: str, conservative: bool = True) -> tuple[list[str], list[str]]:
    """(blocking, history): sorted vault-relative paths of the notes that link to `old` or name it
    in `supersedes:` / `superseded_by:`. Blocking are current-state notes, history are the rest
    (is_history). Never scans unmanaged folders, dot-directories, symlinks or the note itself.
    Raises ValueError naming a note that is not valid UTF-8."""
    m = Matcher(vault, old)
    blocking: list[str] = []
    history: list[str] = []
    for p, r in notes(vault, archived=True):
        if nfc(r.as_posix()) == nfc(m.rel.as_posix()):
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            raise ValueError(f"cannot scan {quote(r.as_posix())}: it is not valid UTF-8") from None
        in_ws = m.in_workspace(r)
        if m.links_in(text, in_ws, conservative) or (
                m.supersession_applies(in_ws, conservative) and m.supersedes_in(text)):
            (history if is_history(r) else blocking).append(r.as_posix())
    return sorted(blocking), sorted(history)


def rename(vault: Path, old: str, new: str, dry_run: bool = False) -> tuple[int, int]:
    """Returns (links rewritten, files changed). Raises ValueError on a refused rename."""
    src, dst = in_vault(vault, old), in_vault(vault, new)
    if not src.is_file():
        raise ValueError(f"no such note: {quote(old)}")
    if src.suffix != ".md":
        raise ValueError(f"only a .md note can be renamed: {quote(old)}")
    if dst.exists():
        raise ValueError(f"target already exists: {quote(new)}")
    if dst.suffix != ".md":
        raise ValueError(f"target must be a .md file: {quote(new)}")

    m = Matcher(vault, old)
    new_name = dst.stem
    new_rel = Path(new).with_suffix("").as_posix()
    new_ref = shortest_ref(new_rel, suffix_counts((m.paths - {m.old_rel}) | {new_rel}))

    links = files = 0
    pending: list[tuple[Path, str]] = []
    for p, r in notes(vault):
        in_ws = m.in_workspace(r)
        text = p.read_text(encoding="utf-8")

        def sub(match: re.Match) -> str:
            nonlocal links
            if not m.names(match.group(1), in_ws):
                return match.group(0)
            links += 1
            return "[[" + new_ref

        out = m.link.sub(sub, text)
        if m.supersession_applies(in_ws):
            for form in m.forms:
                out = rewrite_supersession(out, form, new_name)
        if out != text:
            files += 1
            pending.append((p, out))

    if dry_run:
        return links, files
    # Move first: if it fails, no note has been touched. The renamed note's own rewrite (a link to
    # itself) then goes to its new path.
    dst.parent.mkdir(parents=True, exist_ok=True)
    if is_versioned(vault) and is_tracked(vault, old):
        r = subprocess.run(["git", "-C", str(vault), "mv", "--", old, new], capture_output=True, text=True, encoding="utf-8", errors="replace")
        if r.returncode != 0:
            raise ValueError(f"git mv failed: {r.stderr.strip().splitlines()[-1] if r.stderr.strip() else r.returncode}")
    else:
        src.rename(dst)
    # The note's own path as a scan spells it: on disk it may be in another Unicode form than typed.
    src_key = nfc(Path(old).as_posix())
    done = 0
    try:
        for p, out in pending:
            write_atomic(dst if nfc(p.relative_to(vault).as_posix()) == src_key else p, out)
            done += 1
    except OSError as exc:
        raise ValueError(f"moved {quote(old)} to {quote(new)}, but rewriting links stopped after {done} of "
                         f"{len(pending)} file(s) ({exc}); the rest still link to the old name") from None
    return links, files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vault")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("old")
    ap.add_argument("new")
    a = ap.parse_args(argv)

    vault = resolve_vault(a.vault)
    if vault is None or not vault.is_dir():
        print(f"rename_note: vault not found: {vault}", file=sys.stderr)
        return 2
    vault = vault.resolve()
    try:
        with vault_lock.locked(vault, who="rename"):
            links, files = rename(vault, a.old, a.new, a.dry_run)
    except (ValueError, vault_lock.Busy, OSError, subprocess.SubprocessError) as exc:
        print(f"rename_note: {' '.join(str(exc).split())}", file=sys.stderr)
        return 1
    verb = "would rewrite" if a.dry_run else "rewrote"
    print(f"{quote(a.old)} -> {quote(a.new)}: {verb} {links} link(s) in {files} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
