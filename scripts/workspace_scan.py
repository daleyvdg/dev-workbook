#!/usr/bin/env python3
"""Check topic workspaces' health and print one JSON object; writes nothing to the vault.

    workspace_scan.py [--vault PATH] [--workspace Projects/<Name>]

With no --workspace it scans every workspace in WorkspaceIndex.md's `## Topic workspaces` table;
with one it scans that workspace. For each scanned workspace it reports the lint findings for the
workspace's own notes (the same codes and details `dev-workbook lint` prints, as `path`, `code` and
`detail`), and the index findings about it. With --workspace there is no `(index)` group (the
findings about the index as a whole), and a workspace nested deeper than Projects/<Name>/ gets no
index findings, since the index lists only Projects/<Name> folders.

It refuses, with a one-line reason on stderr and exit 1, a --workspace outside Projects/, one that
is missing or not a workspace, a symlink, under an unmanaged folder or outside the vault, and a
vault whose Projects/ folder is a symlink.

Everything in the result comes from synced notes, so every string is cut to one line with control
characters removed.
"""

from __future__ import annotations

import argparse
import os
import json
import signal
import sys
import threading
import time
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vault_maintain as vm  # noqa: E402
import vault_settings  # noqa: E402
import workspace_context as wc  # noqa: E402
from dev_workbook_paths import resolve_vault  # noqa: E402

BUDGET = 90.0             # the whole scan, under the app's 120 s timeout for a CLI call
PER_WORKSPACE = 50        # findings shown for one workspace
TOTAL = 200               # findings shown in all
# Codes that come first: what the scan itself found about the workspace's upkeep, ahead of the
# note-format findings lint reports.
FIRST = {"stale-index", "stale-meta", "index-blocked", "unmaintainable-meta", "topic-row-missing-folder",
         "no-index-row", "topic-row-no-about", "unreadable-row", "no-index", "error"}
LINE_CAP = 400            # `dev-workbook lint` cuts each printed line to this many characters
POINTER = " (scripts/qualify_links.py does this)"


class Refusal(Exception):
    """The scan will not run, and says why in one line."""


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


def folded(s: str) -> str:
    # casefold can undo NFC (it expands some characters), so normalise again after it.
    return nfc(nfc(s).casefold())


def probe(test, path: Path) -> bool:
    """A filesystem test that answers False where Python 3.9 raises (a folder it may not read)."""
    try:
        return bool(test(path))
    except (OSError, ValueError):
        return False


def is_workspace(p: Path) -> bool:
    """A real folder holding a real .vault-config.json: a symlinked config could point anywhere."""
    cfg = p / ".vault-config.json"
    return (not probe(Path.is_symlink, p) and probe(Path.is_dir, p)
            and not probe(Path.is_symlink, cfg) and probe(Path.is_file, cfg))


def finding(path: str, code: str, detail: str) -> dict:
    """One finding, every string on one line. The rendered `path: code — detail` line is cut as
    lint cuts it, so a long detail is shortened, never the path or code. An `ambiguous-link` is cut
    with its pointer still on, as lint prints it, and the pointer (or what is left of it) comes off
    after."""
    line = vm.one_line(vm.render_finding(path, code, detail), LINE_CAP)
    if code == "ambiguous-link" and detail.endswith(POINTER):
        plain = len(vm.one_line(vm.render_finding(path, code, detail[:-len(POINTER)])))
        if len(line.rstrip("…")) > plain:
            line = line[:plain]           # the cut fell inside the pointer: the detail itself is whole
    prefix = len(path) + len(code) + len(": ") + len(" — ")
    shown = line[prefix:]
    if not shown and detail:              # a path so long the cut left no detail: keep some of it
        shown = vm.one_line(detail, 120)
    out = {"path": vm.one_line(path), "code": vm.one_line(code), "detail": shown}
    if out["path"] != path:
        out["path_changed"] = True
    return out


# --- which workspaces --------------------------------------------------------------------------

def projects_dir(vault: Path) -> Path:
    projects = vault / "Projects"
    if projects.is_symlink():
        raise Refusal("the vault's Projects/ folder is a symlink")
    return projects


def workspace_folders(projects: Path) -> tuple[dict[str, str], list[str]]:
    """Workspaces under Projects/ — its direct children, and the children of a group folder (one
    that is not a workspace itself) — by folded name relative to Projects/ (`Foo`, `Work/Foo`), as
    they are spelled on disk; and the ones shadowed by another whose name folds the same (`Foo`
    beside `foo`), which no index row can name apart. The first in sorted order wins, so every
    caller picks the same one."""
    found: dict[str, str] = {}
    shadowed: list[str] = []

    def entries(d: Path) -> list[Path]:
        try:
            return [p for p in sorted(d.iterdir()) if not p.name.startswith(".")]
        except OSError:
            return []

    def add(name: str) -> None:
        if folded(name) in found:
            shadowed.append(name)
        else:
            found[folded(name)] = name

    for p in entries(projects):
        if is_workspace(p):
            add(p.name)
        elif not probe(Path.is_symlink, p) and probe(Path.is_dir, p):
            for c in entries(p):
                if is_workspace(c):
                    add(f"{p.name}/{c.name}")
    return found, shadowed


def topic_rows(vault: Path) -> list[wc.IndexRow]:
    rel, text = wc.read_index(vault)
    if rel is None:
        return []
    return [r for r in wc.index_rows(text) if r.section == "topic" and r.workspace]


def check_workspace(vault: Path, arg: str) -> Path:
    """The workspace folder `arg` names, or a Refusal."""
    p = Path(arg)
    if not arg or p.anchor or any(part in ("", ".", "..") or part.startswith(".") or (os.name == "nt" and ":" in part) for part in p.parts):
        raise Refusal(f"not a path inside the vault: {arg!r}")
    if len(p.parts) < 2 or nfc(p.parts[0]) != "Projects":
        raise Refusal(f"{arg!r} is outside Projects/: only a workspace under Projects/ can be scanned")
    projects = projects_dir(vault)
    if any(folded(u) == folded(p.parts[0]) for u in vault_settings.unmanaged(vault)):
        raise Refusal(f"{arg!r} is under an unmanaged folder, which dev-workbook never changes")
    # Walk the on-disk spelling, part by part, and test each folder as it is spelled there: a name
    # that differs only in letter case or Unicode form is not this folder, and a symlink must be
    # caught under its own name, not the caller's.
    cur = projects
    for part in p.parts[1:]:
        try:
            on_disk: dict[str, str] = {}
            for c in sorted(cur.iterdir()):
                on_disk.setdefault(nfc(c.name), c.name)
        except OSError:
            on_disk = {}
        if nfc(part) not in on_disk:
            raise Refusal(f"no such workspace: {arg!r}")
        cur = cur / on_disk[nfc(part)]
        if probe(Path.is_symlink, cur):
            raise Refusal(f"{arg!r} goes through a symlink")
    try:
        if not cur.resolve().is_relative_to(vault.resolve()):
            raise Refusal(f"{arg!r} is outside the vault")
    except (OSError, RuntimeError):        # RuntimeError: a symlink loop, on Python 3.9
        raise Refusal(f"no such workspace: {arg!r}") from None
    if probe(Path.is_symlink, cur / ".vault-config.json"):
        raise Refusal(f"{arg!r} is not a workspace: its .vault-config.json is a symlink")
    if not is_workspace(cur):
        raise Refusal(f"{arg!r} is not a workspace: it has no .vault-config.json")
    return cur


# --- index findings ----------------------------------------------------------------------------

INDEX_GROUP = "(index)"   # findings about the index as a whole, not about one workspace


def folder_problem(projects: Path, name: str, folders: dict[str, str]) -> str | None:
    """Why a topic row's folder cannot be a workspace, or None when it can. The folder is the
    workspace folder `workspace_folders` picked for the name, else the first that matches it."""
    entry = None
    if folded(name) in folders:
        entry = projects / folders[folded(name)]
    else:
        entry = projects
        for part in name.split("/"):           # `Foo`, or a group and the folder in it
            try:
                entry = next((c for c in sorted(entry.iterdir()) if folded(c.name) == folded(part)), None)
            except OSError:
                entry = None
            if entry is None or probe(Path.is_symlink, entry):
                break
    if entry is None or (not probe(Path.is_symlink, entry) and not probe(Path.is_dir, entry)):
        return "its folder does not exist"
    if probe(Path.is_symlink, entry):
        return "its folder is a symlink"
    if probe(Path.is_symlink, entry / ".vault-config.json"):
        return "its .vault-config.json is a symlink"
    if not is_workspace(entry):
        return "its folder has no .vault-config.json"
    overview = entry / "Overview.md"
    if probe(Path.is_symlink, overview) or not probe(Path.is_file, overview):
        return "its folder has no Overview.md"
    return None


def index_findings(vault: Path, projects: Path) -> list[tuple[str, dict]]:
    """(workspace the finding is about, finding) for the WorkspaceIndex.md checks: each topic row
    against its folder, each workspace folder against the rows. The workspace is `(index)` for a
    finding about the index as a whole."""
    rel, text = wc.read_index(vault)
    if rel is None:
        return [(INDEX_GROUP, finding("Projects/", "no-index", "there is no Projects/WorkspaceIndex.md"))]
    rows = wc.index_rows(text)
    out: list[tuple[str, dict]] = []
    folders, shadowed = workspace_folders(projects)
    named = {folded(r.workspace.split("/", 1)[1]) for r in rows if r.workspace}

    def about(name: str) -> str:
        return "Projects/" + folders.get(folded(name), name)

    for r in rows:
        if r.unreadable:
            out.append((INDEX_GROUP, finding(rel, "unreadable-row", f"line {r.line}: the row names no workspace "
                                             "(it needs a [[Projects/<Name>/Overview]] link)")))
        if r.section != "topic" or not r.workspace:
            continue
        name = r.workspace.split("/", 1)[1]
        problem = folder_problem(projects, name, folders)
        if problem:
            out.append((about(name), finding(rel, "topic-row-missing-folder",
                                             f"line {r.line}: the row for Projects/{name} cannot be used: {problem}")))
        if len(r.cells) < 2 or not r.cells[1]:
            out.append((about(name), finding(rel, "topic-row-no-about",
                                             f"line {r.line}: the row for Projects/{name} has no About text")))
    for key, name in folders.items():
        if key not in named:
            out.append((about(name), finding(rel, "no-index-row",
                                             f"Projects/{name} is a workspace folder with no row in {rel}")))
    for name in shadowed:
        out.append(("Projects/" + name, finding(rel, "no-index-row", (
            f"Projects/{name} is a workspace folder no row can name: Projects/{folders[folded(name)]} "
            "has the same name apart from letter case or Unicode form, so rows name that one; "
            "this folder is not scanned"))))
    return out


# --- lint findings -----------------------------------------------------------------------------

def lint_workspace(vault: Path, ws: Path, names: vm.VaultNames, all_ws: list[Path]) -> list[dict]:
    """The lint findings for the workspace's own notes, then those about its folder. A note inside
    a workspace nested in this one belongs to the nested workspace."""
    cfg = vm.Config.load(ws / ".vault-config.json")
    nested = [w for w in all_ws if w != ws and w.is_relative_to(ws)]
    notes = [n for n in vm.collect(ws, cfg) if not any(n.path.is_relative_to(w) for w in nested)]
    found = vm.lint_findings(ws, cfg, notes, names, vault)
    found += vm.workspace_folder_findings(vault, [ws])
    return [finding(*f) for f in found]


# --- freshness findings ------------------------------------------------------------------------

INDEX_FILES = ("TopicIndex.md", "TicketsIndex.md", "ThreadsIndex.md", "DecisionsIndex.md")


def freshness(vault: Path, ws: Path, names: vm.VaultNames, all_ws: list[Path]) -> list[dict]:
    """What maintenance would rewrite or refuse in this workspace right now, found by running it dry."""
    nested = [w for w in all_ws if w != ws and w.is_relative_to(ws)]
    sink = vm.DryRun()
    vm.maintain(ws, names, vault, sink)
    out = []
    for path, kind, message in sink.events:
        rel = path.relative_to(vault).as_posix()
        if path.parent == ws and path.name in INDEX_FILES:
            if kind == "would-write":
                out.append(finding(rel, "stale-index", "out of date: regenerated at the next sync or session end"))
            elif kind in ("refused", "error"):
                out.append(finding(rel, "index-blocked", message.replace(f"vault-maintain: {ws.name}: ", "", 1)))
        elif not any(path.is_relative_to(w) for w in nested):
            if kind == "would-write":
                out.append(finding(rel, "stale-meta", "derived frontmatter is out of date: rewritten at the next sync "
                                   "or session end"))
            elif kind == "skipped":
                out.append(finding(rel, "unmaintainable-meta", "frontmatter uses YAML maintenance cannot rewrite "
                                   "safely (nested keys, block scalars or comments), so the note is left unmaintained"))
    return out


# --- the scan ----------------------------------------------------------------------------------

def timer_available() -> bool:
    """vault_maintain.time_limit works on the main thread: SIGALRM where there is one, a native
    timer on Windows."""
    return (hasattr(signal, "setitimer") or os.name == "nt") and threading.current_thread() is threading.main_thread()


def slice_for(remaining: float, left: int) -> float:
    """What one workspace may take: an even share of what is left, so a slow one cannot starve the
    rest, and what a quick one leaves over goes to those after it."""
    return remaining / left


def error(ws_rel: str, detail: str) -> dict:
    return finding(f"{ws_rel}/", "error", detail)


def order(findings: list[dict]) -> list[dict]:
    return sorted(findings, key=lambda f: f["code"] not in FIRST)      # stable


def limit(groups: list[dict]) -> tuple[list[dict], int, int]:
    """Order, cap and count: workspaces with upkeep findings first, each showing at most PER_WORKSPACE
    findings, the whole result at most TOTAL. `total` and `shown` say what was left out."""
    for g in groups:
        g["findings"] = order(g["findings"])
    groups = sorted(groups, key=lambda g: not any(f["code"] in FIRST for f in g["findings"]))
    room, total = TOTAL, 0
    for g in groups:
        g["total"] = len(g["findings"])
        total += g["total"]
        g["findings"] = g["findings"][:min(PER_WORKSPACE, room)]
        g["shown"] = len(g["findings"])
        room -= g["shown"]
    return groups, total, TOTAL - room


def scan(vault: Path, workspace: str | None = None) -> dict:
    projects = projects_dir(vault)
    if workspace is not None:
        targets = [check_workspace(vault, workspace)]
    else:
        folders, _shadowed = workspace_folders(projects)
        targets, seen = [], set()
        for row in topic_rows(vault):
            key = folded(row.workspace.split("/", 1)[1])
            if key in folders and key not in seen:
                seen.add(key)
                targets.append(projects / folders[key])
    notes: list[str] = []
    timed = timer_available()
    if not timed:
        notes.append("This scan has no time limit here: no interval timer is available, so a slow "
                     "vault can take as long as it takes.")
    deadline = time.monotonic() + BUDGET
    groups: list[dict] = []
    mine = vm.own_version()
    newer = vm.newer_recorded(vault, mine)
    if newer:
        notes.append(f"The vault records plugin version {newer}, newer than this one ({mine}), so generated "
                     "indexes and derived frontmatter are not checked: only a newer plugin may rewrite them.")

    def failure(exc: BaseException) -> str:
        # The vault's own path is the user's home layout: keep error text vault-relative.
        return f"{type(exc).__name__}: {exc}".replace(str(vault) + "/", "").replace(str(vault), "<vault>")

    def within(share: float):
        # A zero interval would switch the timer off rather than ring at once.
        return vm.time_limit(max(share, 0.01) if timed else 1e9)

    # The index checks are cheap and come first, inside the budget, so they cannot push the scan
    # past it; then the vault-wide name table, built once for every workspace.
    try:
        with within(deadline - time.monotonic()):
            index = index_findings(vault, projects)
    except vm.Overrun:
        index = [(INDEX_GROUP, error("Projects", "the index checks ran out of the time budget"))]
    except Exception as exc:                           # noqa: BLE001 - the workspaces must still report
        index = [(INDEX_GROUP, error("Projects", f"the index checks failed: {failure(exc)}"))]
    names = all_ws = None
    shared = ""                                        # why the name table could not be built
    try:
        with within(deadline - time.monotonic()):
            names, all_ws = vm.VaultNames.scan(vault), vm.find_workspaces(vault)
    except vm.Overrun:
        shared = f"not scanned: listing the vault's note names used up the scan's {BUDGET:g} s time budget"
    except Exception as exc:                           # noqa: BLE001
        shared = f"not scanned: listing the vault's note names failed: {failure(exc)}"
    for i, ws in enumerate(targets):
        rel = ws.relative_to(vault).as_posix()
        remaining = deadline - time.monotonic()
        if shared:
            groups.append({"workspace": rel, "findings": [error(rel, shared)]})
            continue
        if timed and remaining <= 0:
            groups.append({"workspace": rel, "findings": [error(
                rel, f"not scanned: the scan's {BUDGET:g} s time budget ran out before it reached this workspace")]})
            continue
        found = []                                     # what was found before a stop is kept
        try:
            with within(slice_for(remaining, len(targets) - i)):
                found += lint_workspace(vault, ws, names, all_ws)
                if not newer:
                    found += freshness(vault, ws, names, all_ws)
        except vm.Overrun:
            found.append(error(rel, "scan stopped: this workspace ran out of its share of the time budget"))
        except Exception as exc:                       # noqa: BLE001 - one workspace must not hide the rest
            found.append(error(rel, failure(exc)))
        groups.append({"workspace": rel, "findings": found})
    if workspace is not None:
        mine = folded(targets[0].name) if targets[0].parent == projects else None
        # The index findings about this workspace, plus those that say the index checks could not
        # run at all (no index, or the checks failed): without them a one-workspace scan looks clean.
        index = [(w, f) for w, f in index
                 if (mine and folded(w.split("/", 1)[-1]) == mine)
                 or (w == INDEX_GROUP and f["code"] in ("no-index", "error"))]
    by_name = {g["workspace"]: g for g in groups}
    for w, f in index:
        if w not in by_name:
            by_name[w] = {"workspace": w, "findings": []}
            groups.append(by_name[w])
        by_name[w]["findings"].append(f)
    groups, total, shown = limit(groups)
    for g in groups:                                   # folder names come from synced notes too
        g["workspace"] = vm.one_line(g["workspace"])
    scope = "all" if workspace is None else vm.one_line(targets[0].relative_to(vault).as_posix())
    out = {"vault": str(vault), "scope": scope,
           "total": total, "shown": shown, "workspaces": groups}
    if notes:
        out["note"] = " ".join(notes)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vault")
    ap.add_argument("--workspace")
    a = ap.parse_args(argv)
    vault = resolve_vault(a.vault)
    if vault is None or not vault.is_dir():
        print(f"workspace_scan: vault not found: {vault}", file=sys.stderr)
        return 2
    vault = Path(vault).resolve()
    try:
        result = scan(vault, a.workspace)
    except Refusal as exc:
        print(f"dev-workbook scan: {vm.one_line(exc, 300)}", file=sys.stderr)
        return 1
    except Exception as exc:                           # noqa: BLE001 - one line, never a traceback
        text = f"{type(exc).__name__}: {exc}".replace(str(vault) + "/", "").replace(str(vault), "<vault>")
        print(f"dev-workbook scan: failed: {vm.one_line(text, 300)}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
