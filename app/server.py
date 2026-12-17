#!/usr/bin/env python3
"""dev-workbook for the Claude desktop app: a local MCP server over stdio.

Claude Desktop starts this as a child process and speaks JSON-RPC 2.0 to it, one message per line
on stdin and stdout. Desktop chat has no plugin skills or session hooks, so the server carries what
they would: tools for the mechanical vault operations, each wrapping the `dev-workbook` CLI from the
plugin folder it ships in, and the skills' text through `guide`.

The model may ignore the server's `instructions` (the desktop app did when probed), so every tool's
description and schema carry the rules it needs.

Standard library only, and it runs on Python 3.9: Desktop launches the system python3.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path, PurePosixPath
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "scripts")]

import dev_workbook_paths as paths  # noqa: E402
import vault_lock  # noqa: E402
import vault_maintain  # noqa: E402
import vault_settings  # noqa: E402
import vault_spool  # noqa: E402
from rename_note import quote  # noqa: E402
import workspace_closeout  # noqa: E402
import workspace_context  # noqa: E402

CLI = ROOT / "bin" / "dev-workbook"
CLI_TIMEOUT = 120
PROTOCOL = "2025-11-25"


def plugin_version() -> str:
    try:
        return json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))["version"]
    except (OSError, ValueError, KeyError):
        return "0.0.0"


INSTRUCTIONS = (
    "dev-workbook keeps the user's development work in a markdown vault: a workspace per repo "
    "(Overview with Next up, a dated log, tickets, threads, decisions) plus notes. Use these tools "
    "when the user asks what's next, where they left off, or to capture a note, and log or close out "
    "a session only when the user types /log-work. Before the first read or write, call `guide` with no "
    "arguments: it says which skill text to follow and how each step maps onto these tools. Never "
    "run git: syncing the vault is automatic."
)


class ToolError(Exception):
    """A refusal or failure the model should see as the tool's result, not a protocol error."""


def cli(*args: str, stdin: str | None = None, on_timeout: str = "",
        lock: "VaultLock | None" = None) -> subprocess.CompletedProcess:
    """Run the plugin's own CLI with the interpreter running this server (DEVWB_APP_CLI, an
    executable, replaces it: the tests' stub). `on_timeout` is added to the error when it times out.
    Inside `with VaultLock(v) as lock`, pass `lock`: the CLI inherits the lock's descriptor, so the
    writers it runs (rename, delete, closeout and the hooks under it) take no second wait for it."""
    override = os.environ.get("DEVWB_APP_CLI", "").strip()
    argv = [override] if override else [sys.executable, str(CLI)]
    # No input: the null device, never the server's own stdin. That is the app's JSON-RPC pipe, and on
    # Windows a child that inherits it cannot even start while the main thread is reading it, so an
    # idle push from the timer thread would wait for the next request.
    extra: dict = {} if stdin is not None else {"stdin": subprocess.DEVNULL}
    if lock is not None:
        extra["env"], extra["pass_fds"] = lock.held.child_args()
    try:
        return subprocess.run([*argv, *args], input=stdin, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT, cwd=str(ROOT), **extra)
    except subprocess.TimeoutExpired:
        raise ToolError(f"dev-workbook {args[0]} timed out after {CLI_TIMEOUT}s{on_timeout}") from None
    except (OSError, ValueError) as e:      # ValueError: a NUL byte or other bad argument
        raise ToolError(f"could not run dev-workbook: {e}") from None


# ---------------------------------------------------------------- guide


APP_SURFACE = ROOT / "skills" / "manage-project-workspaces" / "reference" / "app-surface.md"


def skill_files() -> list[str]:
    skills = ROOT / "skills"
    return sorted(p.relative_to(skills).as_posix() for p in skills.glob("*/**/*.md") if p.is_file())


def guide(args: dict) -> str:
    path = args.get("path")
    if not path:
        try:
            surface = APP_SURFACE.read_text(encoding="utf-8")
        except OSError:
            surface = ""
        return surface + "\n## Skill files `guide` can return\n\n" + "\n".join(skill_files()) + "\n"
    extra = ["--section", str(args["section"])] if args.get("section") else []
    r = cli("ref", str(path), *extra)
    if r.returncode != 0:
        raise ToolError(r.stderr.strip() or f"no skill file {quote(str(path))}")
    return r.stdout


# ---------------------------------------------------------------- reading


def vault() -> Path:
    """The vault, or a "not available here" refusal (a cloud session, or no vault configured)."""
    v = Path(os.path.abspath(paths.resolve_vault(None)))
    if not v.is_dir():
        raise ToolError(f"dev-workbook is not available here: no vault at {v}. Set it in "
                        "~/.config/dev-workbook/vault on the computer this app runs on.")
    return v


def version_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def note_path(v: Path, rel: object) -> tuple[str, Path]:
    """(normalised vault-relative path, file path) of a note the tools may touch; ToolError if not."""
    if not isinstance(rel, str) or not rel.strip():
        raise ToolError("`path` must be a vault-relative path, e.g. 'Projects/Alpha/Overview.md'")
    p = PurePosixPath(rel.strip().replace("\\", "/"))
    if p.is_absolute() or any(part in ("", ".", "..") for part in p.parts):
        raise ToolError(f"{quote(rel)} is not a vault-relative path (no leading /, no . or ..)")
    if p.parts[0].casefold() == ".git":
        raise ToolError("the vault's .git folder is off limits")
    if p.suffix != ".md":
        raise ToolError(f"{quote(rel)} is not a note: only .md files")
    target = vault_spool.inside(v, str(p))
    if target is None:
        raise ToolError(f"{quote(rel)} goes through a symlink or outside the vault")
    return str(p), target


def overview_status(v: Path, workspace: str) -> str | None:
    target = vault_spool.inside(v, f"{workspace}/Overview.md")
    try:
        lines = target.read_text(encoding="utf-8").splitlines() if target else []
    except OSError:
        return None
    if not lines or lines[0].strip() != "---":
        return None
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if line.startswith("status:"):
            return line.split(":", 1)[1].strip() or None
    return None


def list_workspaces(_args: dict) -> dict:
    v = vault()
    _rel, text = workspace_context.read_index(v)
    main, trial, _notes, unread = workspace_context.parse_index(text)
    rows = [{"workspace": r.workspace, "kind": "repo", "repo": r.path, "status": overview_status(v, r.workspace)}
            for r in main]
    rows += [{"workspace": r.workspace, "kind": "repo", "repo": r.path, "status": overview_status(v, r.workspace),
              "trial": True} for r in trial]
    rows += [{"workspace": ws, "kind": "topic", "about": about, "status": overview_status(v, ws)}
             for ws, about in workspace_context.parse_topics(text)]
    out = {"vault": str(v), "server_version": plugin_version(), "workspaces": rows}
    if unread:
        out["warning"] = "the index has rows this server could not read; ask the user before assuming a workspace is missing"
    return out


def workspace_brief(args: dict) -> str:
    v = vault()
    ws = args.get("workspace")
    if not isinstance(ws, str) or not ws:
        raise ToolError("`workspace` is required, e.g. 'Projects/Alpha' (from list_workspaces)")
    r = cli("brief", "--vault", str(v), "--workspace", ws)
    first = r.stdout.split("\n", 1)[0]
    err = first_line_value(first, "error")
    if r.returncode != 0 or (err and err != "-"):
        raise ToolError(f"no brief for {quote(ws)}: {err or r.stderr.strip()}")
    return r.stdout


def first_line_value(line: str, key: str) -> str | None:
    """One value from a CLI key=value line, where a value with spaces is JSON-quoted."""
    try:
        for tok in shlex.split(line):
            k, _, val = tok.partition("=")
            if k == key:
                return val
    except ValueError:
        return None
    return None


def read_note(args: dict) -> dict:
    v = vault()
    rel, target = note_path(v, args.get("path"))
    try:
        data = target.read_bytes()
    except FileNotFoundError:
        raise ToolError(f"no note {quote(rel)}") from None
    except OSError as e:
        raise ToolError(f"could not read {quote(rel)}: {e.strerror}") from None
    return {"path": rel, "version": version_of(data), "text": data.decode("utf-8", errors="replace")}


# ---------------------------------------------------------------- writing

# Rewritten by the session-end maintenance; an edit would be lost.
GENERATED = {"topicindex.md", "ticketsindex.md", "threadsindex.md", "decisionsindex.md"}
LOCK_WAIT = 30


class VaultLock:
    """The shared vault lock (hooks/vault_lock.py): Desktop starts more than one server, and each
    takes it around its writes, as do the CLI scripts and the hooks. A busy lock is refused after
    LOCK_WAIT seconds with the holder named. The syncs do not take it: the hooks they run take the
    session-end lock first and the vault lock inside it, and that order is the only one."""

    def __init__(self, v: Path):
        self.v = v
        self._cm = None
        self.held = None

    def __enter__(self) -> "VaultLock":
        cm = vault_lock.locked(self.v, LOCK_WAIT, who="app")
        try:
            self.held = cm.__enter__()
        except vault_lock.Busy as e:
            raise ToolError(str(e)) from None
        except OSError as e:
            raise ToolError(f"could not take the vault lock: {e.strerror or e}") from None
        self._cm = cm
        return self

    def __exit__(self, *exc: object) -> None:
        cm, self._cm, self.held = self._cm, None, None
        if cm is not None:
            cm.__exit__(*exc)


def writable(v: Path) -> None:
    """Refuse writes to a vault dev-workbook may not write, or one a newer plugin version manages."""
    if workspace_context.consent_for(v) != "ok":
        raise ToolError("this vault hasn't been set up for dev-workbook yet; set it up from a coding "
                        "agent session (Claude Code), then try again")
    newer = vault_maintain.newer_recorded(v, plugin_version())
    if newer:
        raise ToolError(f"the vault is managed by dev-workbook {newer}, newer than this extension "
                        f"({plugin_version()}); update the extension before writing")


def write_target(v: Path, rel: object) -> tuple[str, Path]:
    norm, target = note_path(v, rel)
    parts = PurePosixPath(norm).parts
    folded = [p.casefold() for p in parts]
    if folded[0] in {u.casefold() for u in vault_settings.unmanaged(v)}:
        raise ToolError(f"{quote(norm)} is in an unmanaged folder, which dev-workbook never changes")
    if folded[-1] in GENERATED:
        raise ToolError(f"{quote(norm)} is generated by the vault maintenance; edits would be lost")
    in_workspace = folded[0] == "projects" and len(folded) >= 3
    if (in_workspace and (folded[2] == "log" or (len(folded) == 3 and folded[2] == "progresslog.md"))) \
            or folded == ["tasksarchive.md"]:
        raise ToolError(f"{quote(norm)} is written only by the closeout tool: pass the day's log there")
    if vault_spool.check_path(norm, v) is None:
        raise ToolError(f"{quote(norm)} is outside the folders the vault sync publishes "
                        f"({', '.join(vault_spool.OWNED_DIRS)}, or {', '.join(vault_spool.OWNED_FILES)})")
    return norm, target


def write_note(args: dict) -> dict:
    v = vault()
    norm, target = write_target(v, args.get("path"))
    content = args.get("content")
    if not isinstance(content, str):
        raise ToolError("`content` must be the note's whole new text, as a string")
    if "version" not in args:
        raise ToolError("`version` is required: the version read_note returned, or null to create a new note")
    expected = args["version"]
    writable(v)
    with VaultLock(v):
        try:
            current = target.read_bytes()
        except FileNotFoundError:
            current = None
        if expected is None and current is not None:
            raise ToolError(f"{quote(norm)} already exists: read_note it and pass its version to replace it")
        if expected is not None:
            if current is None:
                raise ToolError(f"{quote(norm)} no longer exists: create it with version null")
            if version_of(current) != expected:
                raise ToolError(f"{quote(norm)} has changed since you read it: read_note it again and redo the edit")
        data = content.encode("utf-8")
        vault_spool.write_atomic(target, data)
    return {"path": norm, "version": version_of(data), "created": current is None, "sync": SYNC.wrote(v, norm)}


TOPIC_NAME = re.compile(r"[A-Z][A-Za-z0-9]{1,59}")
TOPIC_SECTION = "## Topic workspaces\n\n| Workspace | About |\n|---|---|\n"
TOPIC_OVERVIEW = """---
type: overview
status: active
---

# {title}

**About:** {about}

**Current focus:** just started

## Next up

## What this is

{about}

## Map

- [[{name}/ProgressLog|ProgressLog]] · [[{name}/TopicIndex|TopicIndex]] · [[{name}/DecisionsIndex|DecisionsIndex]] · [[{name}/ThreadsIndex|ThreadsIndex]]
"""


def kebab(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", name).lower()


def words(name: str) -> str:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)
    return spaced[:1] + spaced[1:].lower()


def with_topic_row(index: str, name: str, about: str) -> str:
    """The index with `name` added to its `## Topic workspaces` table, made if missing."""
    row = f"| [[{name}/Overview]] | {about} |"
    lines = index.split("\n")
    span = workspace_context.topic_span(lines)
    if span is None:
        body = index.rstrip("\n")
        return body + "\n\n" + TOPIC_SECTION + row + "\n"
    rows = [i for i in range(span[0] + 1, span[1]) if lines[i].lstrip().startswith("|")]
    if not rows:
        lines[span[0]:span[0] + 1] = TOPIC_SECTION.rstrip("\n").split("\n") + [row]
    else:
        lines.insert(rows[-1] + 1, row)
    return "\n".join(lines)


def create_workspace(args: dict) -> dict:
    v = vault()
    name, about = args.get("name"), args.get("about")
    if not isinstance(name, str) or not TOPIC_NAME.fullmatch(name):
        raise ToolError("`name` must be PascalCase letters and digits, e.g. 'HomeRenovation' (acronyms as words: 'ApiDesign')")
    if not isinstance(about, str) or not about.strip() or "\n" in about or "|" in about:
        raise ToolError("`about` must be one line, without `|`: what the workspace is for")
    about = about.strip()
    writable(v)
    rel, index = workspace_context.read_index(v)
    if rel is None:
        raise ToolError("the vault has no WorkspaceIndex yet; set it up from a coding agent session first")
    target = vault_spool.inside(v, f"Projects/{name}")
    if target is None:
        raise ToolError(f"Projects/{name} goes through a symlink")
    with VaultLock(v):
        _rel, index = workspace_context.read_index(v)
        main, trial, _n, _u = workspace_context.parse_index(index)
        taken = {w.split("/", 1)[1].casefold() for w in [r.workspace for r in main + trial]
                 + [t for t, _a in workspace_context.parse_topics(index)]}
        taken |= {p.name.casefold() for p in (v / "Projects").iterdir() if p.is_dir()}
        if name.casefold() in taken:
            raise ToolError(f"a workspace named {name} already exists: pick it from list_workspaces, or choose another name")
        target.mkdir()
        vault_spool.write_atomic(target / ".vault-config.json", (json.dumps({
            "project": kebab(name), "generated_types": ["index", "log-index"],
            "index_types": ["index", "log-index", "overview", "meta", "glossary", "summary"],
            "min_hits": 3, "title_weight": 4, "topics": {}}, indent=2) + "\n").encode())
        vault_spool.write_atomic(target / "Overview.md",
                                 TOPIC_OVERVIEW.format(title=words(name), about=about, name=name).encode())
        vault_spool.write_atomic(target / "ProgressLog.md",
                                 workspace_closeout.PROGRESS_NEW.format(project=words(name)).encode())
        vault_spool.write_atomic(v / rel, with_topic_row(index, name, about).encode())
    return {"workspace": f"Projects/{name}", "kind": "topic",
            "sync": SYNC.wrote(v, *(f"Projects/{name}/{f}" for f in ("Overview.md", "ProgressLog.md")), rel)}


def case_split(v: Path, rel: str) -> str | None:
    """The first existing folder on the way to `rel` that it spells differently (letter case or
    Unicode form) from the disk, or None. A case-insensitive filesystem puts the note in the existing
    folder, but git records the new spelling, and another machine checks out two folders."""
    import unicodedata
    def key(s: str) -> str:
        return unicodedata.normalize("NFC", s).casefold()
    cur, parts = v, PurePosixPath(rel).parts[:-1]
    for i, part in enumerate(parts):
        try:
            names = [p.name for p in cur.iterdir() if p.is_dir()]
        except OSError:
            return None
        if part in names:
            cur = cur / part
            continue
        same = [n for n in names if key(n) == key(part)]
        return "/".join((*parts[:i], same[0])) if same else None
    return None


def workspace_exists(v: Path, name: str) -> bool:
    """Projects/<name> (or Projects/<group>/<name>) is a workspace, spelled as it is on disk: a
    rename into 'projects/alpha' must not split one workspace into two case spellings."""
    cur = v / "Projects"
    try:
        for part in name.split("/"):
            if part not in {p.name for p in cur.iterdir()}:
                return False
            cur = cur / part
        return (cur / ".vault-config.json").is_file()
    except OSError:
        return False


def rename_source_check(src: str) -> None:
    """The rules rename_note applies to the note being renamed; ToolError if it may not be."""
    sparts = PurePosixPath(src).parts
    if len(sparts) == 3 and sparts[0].casefold() == "projects" and sparts[2].casefold() == "overview.md":
        raise ToolError(f"{quote(src)} is a workspace's Overview: it is never renamed")
    if len(sparts) == 1:
        raise ToolError(f"{quote(src)} is a vault root file: root files are never renamed "
                        "or created by a rename")


def rename_note(args: dict) -> dict:
    v = vault()
    old, new = write_target(v, args.get("path")), write_target(v, args.get("new_path"))
    (src, _), (dst, _) = old, new
    sparts, dparts = PurePosixPath(src).parts, PurePosixPath(dst).parts
    rename_source_check(src)
    if len(dparts) == 1:
        raise ToolError(f"{quote(dst)} is a vault root file: root files are never renamed "
                        "or created by a rename")
    if sparts[0].casefold() in ("projects", "contributions") and sparts[0].casefold() != dparts[0].casefold():
        raise ToolError(f"{quote(src)} would leave {sparts[0]}/: a rename never moves a workspace or contribution note "
                        "to another top-level folder (that would bypass the rule that they are never deleted)")
    if dparts[0].casefold() == "projects" and len(dparts) < 3:
        raise ToolError(f"{quote(dst)} is not inside a workspace: a note under Projects/ goes in "
                        "Projects/<Workspace>/")
    if dparts[0].casefold() == "projects" and not workspace_exists(v, dparts[1]) \
            and not (len(dparts) > 3 and workspace_exists(v, f"{dparts[1]}/{dparts[2]}")):
        raise ToolError(f"{quote(dst)} is in {quote('Projects/' + dparts[1])}, which is not an existing workspace "
                        "(check list_workspaces for the exact name)")
    dry = args.get("dry_run") is True
    writable(v)
    split = case_split(v, dst)
    if split:
        raise ToolError(f"{quote(dst)} spells an existing folder differently from {quote(split)}: use its "
                        "exact spelling, or git would track two folders")
    flags = ["--dry-run"] if dry else []
    try:
        with VaultLock(v) as lock:
            r = cli("rename", "--vault", str(v), *flags, src, dst, lock=lock,
                    on_timeout="; the note may have moved with its links not all rewritten: call rename_note "
                               "again with dry_run to check")
    except ToolError:
        if not dry:
            SYNC.wrote(v)       # whatever moved before the timeout still syncs
        raise
    if r.returncode != 0:
        if not dry:
            SYNC.wrote(v)       # a rename that failed after the move left changes to sync
        raise ToolError((r.stderr or r.stdout).strip() or f"rename failed (exit {r.returncode})")
    out = {"from": src, "to": dst, "said": r.stdout.strip()}
    if not dry:
        SYNC.written.discard(src)
        out["sync"] = SYNC.wrote(v, dst)
    return out


def fold(name: str) -> str:
    import unicodedata
    # casefold can undo NFC (it expands some characters), so normalise again after it.
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", name).casefold())


def scan_target(v: Path, arg: object) -> str:
    """The topic workspace `arg` names, as 'Projects/<Name>' spelled as the folder is on disk."""
    if not isinstance(arg, str) or not arg.strip():
        raise ToolError("`workspace` must be 'Projects/<Name>', a topic workspace from list_workspaces")
    parts = PurePosixPath(arg.strip().replace("\\", "/")).parts
    if len(parts) != 2 or parts[0].casefold() != "projects":
        raise ToolError(f"{quote(arg)} is not 'Projects/<Name>': pass a topic workspace from list_workspaces")
    key = fold(parts[1])
    _rel, text = workspace_context.read_index(v)
    main, trial, _notes, _unread = workspace_context.parse_index(text)
    topics = [w for w, _about in workspace_context.parse_topics(text)]
    if any(fold(w.split("/", 1)[1]) == key for w in topics):
        try:
            disk = sorted(p.name for p in (v / "Projects").iterdir() if fold(p.name) == key and p.is_dir())
        except OSError:
            disk = []
        # Of folders whose names fold the same, the scan's workspace is the first holding a real
        # config: a stale plain folder beside it must not be the one named.
        real = [d for d in disk if not (v / "Projects" / d / ".vault-config.json").is_symlink()
                and (v / "Projects" / d / ".vault-config.json").is_file()]
        disk = real or disk
        if not disk:
            raise ToolError(f"{quote(arg)} is listed as a topic workspace but has no folder: scan with no "
                            "`workspace` to see what the index and folders disagree on")
        return "Projects/" + (parts[1] if parts[1] in disk else disk[0])
    if any(fold(r.workspace.split("/", 1)[1]) == key for r in (*main, *trial)):
        raise ToolError(f"{quote(arg)} is a repo workspace: the app scans only topic workspaces. Run "
                        "`dev-workbook lint` in a coding agent to check it")
    raise ToolError(f"{quote(arg)} is not a topic workspace in list_workspaces")


ONLY_AGENT = "only a coding agent can fix this"
REGENERATED = ("regenerated when the vault next syncs after a write, or at a coding-agent session end")
RENAMES = {"legacy-name", "root-stray", "bad-name", "dup-name"}      # a name is what is wrong
REGENERATE = {"stale-index", "stale-meta"}


def refusal(check: Callable[[], object]) -> str | None:
    try:
        check()
    except ToolError as e:
        return str(e)
    return None


def fix_hint(v: Path, f: dict, vault_problem: str | None = None) -> str:
    """How to fix one finding with the app's tools, or why only a coding agent can. Every refusal
    comes from the check the tool itself runs, so a hint never promises a tool that would refuse."""
    path, code = str(f.get("path", "")), str(f.get("code", ""))
    if f.get("path_changed"):
        return f"{ONLY_AGENT}: the path has control characters the tools cannot pass on"
    if code in REGENERATE:
        return REGENERATED
    if code == "error":
        return f"{ONLY_AGENT}: the scan could not check this workspace; run `dev-workbook scan` there to see why"
    if code == "no-index":
        no = refusal(lambda: write_target(v, "Projects/WorkspaceIndex.md")) or vault_problem
        return (f"{ONLY_AGENT}: {no}" if no else "write_note: create Projects/WorkspaceIndex.md (version null) with "
                "a `## Topic workspaces` table listing the topic workspaces, if the user agrees")
    if code == "index-blocked":
        return (f"{ONLY_AGENT}: the file at this index's path was not generated by the maintenance (hand-written, "
                "a symlink or a folder), or its folder cannot be written; move or rename it so the index can generate")
    if path.endswith("/"):
        return f"{ONLY_AGENT}: {quote(path)} is a folder, not a note"
    no = refusal(lambda: write_target(v, path)) or vault_problem
    if no:
        return f"{ONLY_AGENT}: {no}"
    if code in RENAMES:
        if "delete it" in str(f.get("detail", "")):
            parts = PurePosixPath(path).parts
            if len(parts) < 2 or parts[0] != "Resources":         # delete_note's own test
                return (f"{ONLY_AGENT}: {quote(path)} is not under Resources/, so the app cannot delete it")
            return (f"delete_note: delete {path} (dry_run first), if the user agrees; delete_note refuses a "
                    "note with uncommitted changes or one other notes still link to, and says why")
        no = refusal(lambda: rename_source_check(path))
        return f"{ONLY_AGENT}: {no}" if no else f"rename_note: rename {path} (dry_run first), if the user agrees"
    if code == "topic-row-missing-folder":
        return ("either the folder or the row is wrong; ask the user which. A missing Overview.md: write_note can "
                f"recreate it. A missing or symlinked folder or config: {ONLY_AGENT}. A row for a workspace that is "
                f"gone: read_note {path}, then remove or correct the row with write_note")
    if code == "no-index-row":
        return (f"write_note: read_note {path}, then add a row for the folder (under `## Topic workspaces` if it "
                "has no code repo), if the user agrees")
    if code in ("topic-row-no-about", "unreadable-row"):
        return f"write_note: read_note {path}, then correct the row, if the user agrees"
    return f"write_note: read_note {path}, then fix it, if the user agrees"


def with_fixes(v: Path, result: dict) -> dict:
    problem = refusal(lambda: writable(v))
    for g in result.get("workspaces", []):
        for f in g.get("findings", []):
            f["fix"] = fix_hint(v, f, problem)
    return result


def scan_workspace(args: dict) -> dict:
    v = vault()
    flags = ["--workspace", scan_target(v, args["workspace"])] if args.get("workspace") not in (None, "") else []
    # Read-only, and it never marks the vault as written. It runs under this server's `busy` (the
    # caller), so this server's own sync cannot run mid-scan, but not under the cross-process
    # vault lock: a scan can take 90 s, and another server's write waits only LOCK_WAIT for that
    # lock. A write or sync elsewhere mid-scan at worst shows a passing stale-index or stale-meta.
    r = cli("scan", "--vault", str(v), *flags)
    if r.returncode != 0:
        raise ToolError((r.stderr or r.stdout).strip() or f"scan failed (exit {r.returncode})")
    try:
        result = json.loads(r.stdout)
    except ValueError:
        raise ToolError("the scan printed something that is not JSON") from None
    return with_fixes(v, result) if isinstance(result, dict) else result


def find_splits(args: dict) -> dict:
    v = vault()
    target = scan_target(v, args.get("workspace"))
    # Read-only like scan_workspace: no vault lock, and nothing marked as written.
    r = cli("split", "--vault", str(v), "--workspace", target)
    if r.returncode != 0:
        raise ToolError((r.stderr or r.stdout).strip() or f"split failed (exit {r.returncode})")
    try:
        return json.loads(r.stdout)
    except ValueError:
        raise ToolError("the split detector printed something that is not JSON") from None


def committed(v: Path, rel: str) -> bool:
    """git tracks the note and it has no staged or unstaged changes."""
    return git_out(v, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", rel) is not None \
        and git_out(v, "--literal-pathspecs", "status", "--porcelain", "--untracked-files=no", "--", rel) == ""


def delete_note(args: dict) -> dict:
    v = vault()
    norm, _target = note_path(v, args.get("path"))
    parts = PurePosixPath(norm).parts
    if parts[0] != "Resources" or len(parts) < 2:
        raise ToolError(f"{quote(norm)} is not under Resources/: the app deletes only Resources/ notes. Workspace "
                        "and contribution notes are never deleted; to remove other notes, use a coding agent")
    dry = args.get("dry_run") is True
    writable(v)
    # Uncommitted because of this server's own unsynced writes: the note itself, or links a rename
    # rewrote in it. A sync commits them; hand edits it sweeps in would be committed by the idle sync anyway.
    if norm in SYNC.written or (SYNC.pending and not committed(v, norm)):
        if dry:
            return {"path": norm, "said": f"would sync the vault first ({quote(norm)} has changes from this session "
                                          "that are not committed yet), then try to delete it. The delete can still be refused after the sync, for instance while other notes link to it"}
        state = SYNC.end_now(v)         # outside VaultLock: the hooks the sync runs take it
        if not committed(v, norm):
            raise ToolError(f"{quote(norm)} is not committed yet, so it cannot be deleted: {state}")
    try:
        with VaultLock(v) as lock:
            r = cli("delete", "--vault", str(v), *(["--dry-run"] if dry else []), norm, lock=lock,
                    on_timeout=f"; the deletion may be staged: undo it with "
                               f"`git restore --staged --worktree -- {shlex.quote(norm)}` in the vault")
    except ToolError:
        if not dry:
            SYNC.wrote(v)       # a timed-out delete may have staged the deletion: it syncs like any write
        raise
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip() or f"delete failed (exit {r.returncode})"
        if "uncommitted changes" in err:
            err += " (a note edited by hand, or written in another session, is refused until it is synced)"
        raise ToolError(err)
    out = {"path": norm, "said": r.stdout.strip()}
    if not dry:
        out["sync"] = SYNC.wrote(v)
    return out


REQUEST_SCHEMA = {
    "type": "object",
    "properties": {
        "date": {"type": "string", "description": "YYYY-MM-DD: the day the session STARTED."},
        "headline": {"type": "string", "description": "The day in at most 12 words."},
        "did": {"type": "array", "items": {"type": "string"}, "description": "What was done, one clause each."},
        "decided": {"type": "array", "items": {"type": "string"}},
        "learned": {"type": "array", "items": {"type": "string"}},
        "case_study": {"type": "array", "items": {"type": "string"},
                       "description": "'<what happened> — `slug` · success|failure|mixed'; usually empty."},
        "links": {"type": "array", "items": {"type": "string"}, "description": "[[wikilinks]] to notes the day touched."},
        "archive": {"type": "string", "description": "The TasksArchive clause: 3–4 words per project, no links."},
        "project": {"type": "string", "description": "The project's alias, only on its first archive entry."},
    },
    "required": ["date", "headline"],
}


def closeout(args: dict) -> str:
    v = vault()
    ws, request = args.get("workspace"), args.get("request")
    if not isinstance(ws, str) or not ws:
        raise ToolError("`workspace` is required, e.g. 'Projects/Alpha' (from list_workspaces)")
    if not isinstance(request, dict):
        raise ToolError("`request` must be an object with at least `date` and `headline`")
    writable(v)
    with VaultLock(v) as lock:
        r = cli("closeout", "--vault", str(v), "--workspace", ws, stdin=json.dumps(request), lock=lock)
    if r.returncode != 0:
        raise ToolError(f"closeout wrote nothing: {(r.stderr or r.stdout).strip()}")
    # Pushed now, not after the idle wait: a quitting app may not give the server time.
    return {"written": r.stdout.strip().splitlines(), "sync": SYNC.end_now(v)}


# ---------------------------------------------------------------- sync


def minutes(name: str, default: float) -> float:
    try:
        return max(float(os.environ.get(name, "")), 0.0) * 60
    except ValueError:
        return default * 60


def git_out(v: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(v), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def push_state(v: Path, said: str) -> str:
    """What the vault's git says after an `end`: 'pushed', or why not."""
    reason = said.strip().splitlines()[0] if said.strip() else ""
    if workspace_context.sync_mode(v) == "none":
        return "not synced: the vault is not a git repository"
    dirty = git_out(v, "status", "--porcelain", "--", *vault_spool.OWNED_DIRS, *vault_spool.OWNED_FILES)
    if dirty is None or dirty:
        return f"not pushed: changes are not committed{': ' + reason if reason else ''}"
    ahead = git_out(v, "rev-list", "--count", "@{u}..HEAD")
    if ahead is None:
        return "committed, not pushed: the vault's branch has no remote"
    if ahead != "0":
        return f"not pushed: {reason or 'commits are waiting for the next push'}"
    return "pushed"


# Session-start text written for a coding agent, and what the app should say instead.
APP_WORDING = (
    ("offer to run the condense-vault skill; do not start it unprompted.",
     "tell them to run it from a coding agent (the condense-vault skill): the Claude app can't run it."),
)


def for_app(text: str) -> str:
    for agent, app in APP_WORDING:
        text = text.replace(agent, app)
    return text


class Sync:
    """Session hooks for a surface without them: pull before vault work, push after writes.

    Desktop keeps the server alive for the whole app session, so the pull repeats once it is
    PULL minutes old; a write schedules `end` after IDLE quiet minutes (any call resets that), and
    stdin closing or SIGTERM (the app quitting) runs a pending `end`. Everything that touches the
    vault runs one call at a time (`busy`); the syncs' hooks take the cross-process vault lock themselves.
    """

    def __init__(self) -> None:
        import threading
        self.busy = threading.RLock()
        self.pulled: float | None = None
        self.pending = False
        self.timer: threading.Timer | None = None
        self.notes: list[str] = []
        self.written: set[str] = set()      # notes this server wrote since the last sync
        self.idle = minutes("DEVWB_APP_IDLE_MINUTES", 5)
        self.stale = minutes("DEVWB_APP_PULL_MINUTES", 10)

    def run(self, v: Path, *args: str) -> tuple[bool, str]:
        try:
            r = cli(*args)      # no vault lock here: the hooks take it inside the session-end lock
        except ToolError as e:
            return False, str(e)
        return r.returncode == 0, (r.stdout + ("\n" + r.stderr if r.returncode else "")).strip()

    def before_call(self, v: Path) -> None:
        import time
        if self.pending:
            self.schedule(v)
        if self.pulled is not None and time.monotonic() - self.pulled < self.stale:
            return
        first = self.pulled is None
        ok, said = self.run(v, "start", "--format", "plain")
        self.pulled = time.monotonic()
        if said and (first or not ok):
            self.notes.append(("Vault sync: " if ok else "Vault pull failed: ") + for_app(said))

    def wrote(self, v: Path, *rels: str) -> str:
        self.pending = True
        self.written.update(rels)
        self.schedule(v)
        return f"pending: pushed after {self.idle / 60:g} quiet minutes, or when the app quits"

    def schedule(self, v: Path) -> None:
        import threading
        if self.timer:
            self.timer.cancel()
        self.timer = threading.Timer(self.idle, self.idle_end, args=(v,))
        self.timer.daemon = True
        self.timer.start()

    def idle_end(self, v: Path) -> None:
        with self.busy:
            if self.pending:
                self.end_now(v)

    def end_now(self, v: Path) -> str:
        with self.busy:
            if self.timer:
                self.timer.cancel()
                self.timer = None
            self.pending = False
            ok, said = self.run(v, "end")
            state = push_state(v, said)
            if not ok and state == "pushed":
                state = f"pushed, with a warning: {said}"
            if "changes are not committed" in state:
                self.pending = True     # retried on the next call (before_call reschedules) or at quit
            else:
                self.written.clear()
            if state != "pushed":
                self.notes.append(f"Vault sync: {state}")
            return state

    def shutdown(self) -> None:
        with self.busy:
            if not self.pending:
                return
            try:
                v = vault()
            except ToolError:
                return
            self.end_now(v)

    def take_notes(self) -> list[str]:
        notes, self.notes = self.notes, []
        return notes


SYNC = Sync()


# ---------------------------------------------------------------- registry

Tool = Callable[[dict], object]
TOOLS: dict[str, tuple[Tool, str, dict, list[str]]] = {
    "guide": (guide,
              "Return dev-workbook's instructions. With no arguments: how the skills map onto these "
              "tools, and the list of skill files. With `path` (e.g. "
              "'manage-project-workspaces/SKILL.md'): that file; add `section` for one `## ` section "
              "by heading prefix. Read-only.",
              {"path": {"type": "string", "description": "A skill file, relative to the skills folder."},
               "section": {"type": "string", "description": "A `## ` heading prefix to return only that section."}},
              []),
    "list_workspaces": (list_workspaces,
                        "List the vault's project workspaces from its WorkspaceIndex: each one's "
                        "`workspace` (pass it to the other tools), repo path and status. The index is "
                        "the only way to choose a workspace: never pick one by browsing folders. Read-only.",
                        {}, []),
    "workspace_brief": (workspace_brief,
                        "Everything a status read needs for one workspace, in one call: current focus, "
                        "Next up, open threads, recent progress, the latest log and how current it is. "
                        "Use it for 'what's next' and 'where did we leave off'. Summarise it for the "
                        "user; don't paste it. Read-only.",
                        {"workspace": {"type": "string", "description": "'Projects/<Name>', from list_workspaces."}},
                        ["workspace"]),
    "read_note": (read_note,
                  "Read one vault note. Returns its `text` and `version`; pass that `version` to "
                  "write_note to change the note. Summarise notes for the user; don't paste them. Read-only.",
                  {"path": {"type": "string", "description": "Vault-relative, ending in .md, e.g. 'Projects/Alpha/Overview.md'."}},
                  ["path"]),
    "write_note": (write_note,
                   "Create or rewrite one vault note with its whole new text. To create, pass "
                   "`version: null` (refused if the note exists). To change a note, read_note it first "
                   "and pass the `version` it returned; if the note changed since, the write is refused "
                   "and you read it again. Current-state notes (Overview, tickets, threads) are rewritten "
                   "in place so they are true today. Never write a log, ProgressLog.md or TasksArchive.md "
                   "here (use closeout), nor a generated index. Only under Projects/, Resources/ or "
                   "Contributions/. Syncing is automatic.",
                   {"path": {"type": "string", "description": "Vault-relative, ending in .md."},
                    "content": {"type": "string", "description": "The note's complete new text."},
                    "version": {"type": ["string", "null"],
                                "description": "From read_note, or null to create a new note."}},
                   ["path", "content", "version"]),
    "rename_note": (rename_note,
                    "Rename or move one vault note and rewrite every [[link]] and supersedes: to it, "
                    "vault-wide. The user must have asked for it: use dry_run first to show what it "
                    "would rewrite, confirm with the user, then run it for real. Same folders as "
                    "write_note; never a log, ProgressLog.md, TasksArchive.md, a generated index or "
                    "a workspace's Overview or a root file, and never out of Projects/ or Contributions/; a new Projects/<Name>/ path "
                    "needs an existing workspace. Syncing is automatic.",
                    {"path": {"type": "string", "description": "The note's current vault-relative path, ending in .md."},
                     "new_path": {"type": "string", "description": "Its new vault-relative path, ending in .md."},
                     "dry_run": {"type": "boolean", "description": "true: change nothing, say what would be rewritten."}},
                    ["path", "new_path"]),
    "delete_note": (delete_note,
                    "Delete one note under Resources/, only when the user asked and it is genuinely "
                    "spent: condense it instead when unsure. One note per call. Run it with dry_run "
                    "first and show the user the title and what links to it, confirm, then run it for "
                    "real. Refused while any current note still links to it (fix those links with "
                    "write_note first) or when it has uncommitted changes. Only [[wikilinks]] and supersedes: "
                    "count: Markdown links like [x](Resources/foo.md) and .canvas files are not checked, so "
                    "ask the user whether any exist. The deletion is recoverable "
                    "from the vault's git history; the result gives the command. Syncing is automatic.",
                    {"path": {"type": "string", "description": "Vault-relative path under Resources/, ending in .md."},
                     "dry_run": {"type": "boolean", "description": "true: change nothing, say what would happen."}},
                    ["path"]),
    "scan_workspace": (scan_workspace,
                       "Check a topic workspace's health. Run it when the user asks to check or tidy a topic "
                       "workspace (or all of them): it reports note-format findings, index rows that don't "
                       "match folders, and stale generated indexes, with counts. Show the user the counts, then "
                       "the findings; fix a finding only with the user's go-ahead, one note at a time, using the "
                       "tool its `fix` names. Read-only; it writes nothing. Topic workspaces only: for a repo "
                       "workspace the user runs `dev-workbook lint` in a coding agent.",
                       {"workspace": {"type": "string", "description": "'Projects/<Name>' of a topic workspace from "
                                      "list_workspaces; omit to scan every topic workspace."}},
                       []),
    "find_splits": (find_splits,
                    "Find groups of notes in a topic workspace that link mostly to each other and could be "
                    "split off into a workspace of their own. Run it when the user says a workspace has "
                    "grown too big or mixes subjects. It returns `candidates`, each with its `notes` (`path`, "
                    "`to`, `title`, `type`), `internal_links`, `external_links`, `outside_links` and "
                    "`cohesion`; `notes`, `links`, `unlinked`, `dropped` and `skipped` say what was considered, so an "
                    "empty result can be explained. `weaker` lists groups that pass every test except cohesion (0.6 to 0.8): present them after the candidates as less clear-cut, showing each one's cohesion, and treat them the same way only if the user asks for one. Read-only; it moves nothing. For each candidate, propose "
                    "a PascalCase `name` and a one-line `about` (no `|`) from its notes' titles, and show the "
                    "user both with the notes; when a candidate's `outside_links` exceed its `internal_links`, "
                    "say it may belong with another workspace instead. Only with the user's go-ahead, call "
                    "create_workspace with that name and about (on a name clash, propose another), then "
                    "rename_note each note from `path` to `Projects/<Name>/<to>`, with dry_run first. Stop at "
                    "the first error and tell the user which notes moved and which did not (running "
                    "find_splits again shows what is left). Logs, ProgressLog and the Overview stay. Topic "
                    "workspaces only.",
                    {"workspace": {"type": "string", "description": "'Projects/<Name>' of a topic workspace from "
                                   "list_workspaces."}},
                    ["workspace"]),
    "create_workspace": (create_workspace,
                         "Create a topic workspace: one for a subject or project with no code repo, so "
                         "chats about it share one durable record (Overview, Next up, log, notes). Only "
                         "when the user asks for a new workspace and none in list_workspaces fits; confirm "
                         "the name with the user first. Repo workspaces are created from a coding agent.",
                         {"name": {"type": "string", "description": "PascalCase, e.g. 'HomeRenovation'."},
                          "about": {"type": "string", "description": "One line: what the workspace is for."}},
                         ["name", "about"]),
    "closeout": (closeout,
                 "Close out a session in one call: writes the day's log, its "
                 "ProgressLog line and the TasksArchive row, merging into anything already written for "
                 "that date. Call it last, after rewriting the touched tickets' Status/Next, Overview's "
                 "Next up and threads with write_note. Only when the user types /log-work.",
                 {"workspace": {"type": "string", "description": "'Projects/<Name>', from list_workspaces."},
                  "request": REQUEST_SCHEMA},
                 ["workspace", "request"]),
}


def tool_list() -> list[dict]:
    return [{"name": name, "description": desc,
             "inputSchema": {"type": "object", "properties": props, "required": required}}
            for name, (_fn, desc, props, required) in TOOLS.items()]


VAULTLESS = {"guide"}


def call_tool(name: str, args: dict) -> dict:
    entry = TOOLS.get(name)
    with SYNC.busy:
        try:
            if entry is None:
                raise ToolError(f"unknown tool {quote(name)}")
            if name not in VAULTLESS:
                SYNC.before_call(vault())
            out = entry[0](args if isinstance(args, dict) else {})
            body, err = (out if isinstance(out, str) else json.dumps(out, indent=1)), False
        except ToolError as e:
            body, err = str(e), True
        except Exception as e:                 # a bug must not take the server down mid-chat
            body, err = f"dev-workbook server error: {type(e).__name__}: {e}", True
        notes = SYNC.take_notes()
    return {"content": [{"type": "text", "text": body}] + [{"type": "text", "text": n} for n in notes],
            "isError": err}


# ---------------------------------------------------------------- protocol


def handle(msg: dict) -> dict | None:
    method, mid, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if mid is None:                            # a notification: never answered
        return None
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion") or PROTOCOL,
                  "capabilities": {"tools": {}},
                  "serverInfo": {"name": "dev-workbook", "version": plugin_version()},
                  "instructions": INSTRUCTIONS}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": tool_list()}
    elif method == "tools/call":
        result = call_tool(str(params.get("name")), params.get("arguments") or {})
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"unknown method {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def send(msg: dict) -> None:
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


def serve() -> None:
    import signal

    paths.lf_stdio()
    def stop(_sig: int, _frame: object) -> None:
        raise SystemExit(0)

    for name in ("SIGTERM", "SIGHUP"):           # Windows has no SIGHUP
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), stop)
    try:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if isinstance(msg, dict):
                out = handle(msg)
                if out is not None:
                    send(out)
    finally:
        SYNC.shutdown()        # stdin closed or a signal: the app is quitting


if __name__ == "__main__":
    serve()
