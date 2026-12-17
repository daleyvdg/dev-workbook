#!/usr/bin/env python3
"""Tests for grouped workspaces: `Projects/<Group>/<Name>/` beside the flat `Projects/<Name>/`.

A group folder (say `Work/` or `Personal/`) holds workspaces and is never one itself. Every command
that names a workspace — context, brief, closeout, scan, rename and the maintain hook — must
accept the grouped form, and still refuse anything deeper. Run directly:

    python3 tests/test-workspace-groups.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "hooks"), str(ROOT / "scripts")]

import dev_workbook_paths as paths  # noqa: E402
import rename_note  # noqa: E402
import vault_maintain as vm  # noqa: E402

BIN = str(ROOT / "bin" / "dev-workbook")
PASS = 0
FAIL: list[str] = []


def check(cond: bool, name: str, detail: str = "") -> None:
    global PASS
    if cond:
        PASS += 1
        print(f"  \033[32mok\033[0m   {name}")
    else:
        FAIL.append(name)
        print(f"  \033[31mFAIL\033[0m {name}")
        if detail:
            print(f"       {detail}")


def section(title: str) -> None:
    print(f"\n\033[1m{title}\033[0m")


TMP = Path(tempfile.mkdtemp(prefix="dev-workbook-groups."))
for var in ("DEVWB_VAULT", "OBSIDIAN_VAULT", "CODE_ROOT", "CLAUDE_JOB_DIR"):
    os.environ.pop(var, None)
os.environ["HOME"] = str(TMP / "home")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "xdg")
GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@t"}


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def cli(*args: str, stdin: str | None = None, code_root: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, **({"CODE_ROOT": str(code_root)} if code_root else {})}
    return subprocess.run([sys.executable, BIN, *args], input=stdin, capture_output=True, text=True, env=env)


def context(vault: Path, repo: Path) -> dict[str, str]:
    r = cli("context", "--vault", str(vault), "--repo", str(repo), code_root=CODE)
    return dict(tok.split("=", 1) for tok in r.stdout.split())


def git_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=path, env=GIT_ENV, check=True)
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "init"], cwd=path, env=GIT_ENV, check=True)
    return path


def workspace(v: Path, rel: str, project: str) -> None:
    write(v / "Projects" / rel / ".vault-config.json", json.dumps({"project": project, "topics": {}}))
    write(v / "Projects" / rel / "Overview.md", f"---\ntype: overview\nstatus: active\n---\n\n# {project}\n")


CODE = TMP / "code"
work_repo = git_repo(CODE / "work-app")
home_repo = git_repo(CODE / "home-app")
flat_repo = git_repo(CODE / "flat-app")

V = TMP / "vault"
write(V / "Projects" / ".dev-workbook-version", "4.0.0\n")
write(V / "Projects" / "WorkspaceIndex.md", (
    "# Project Workspaces\n\n| Repo path | Workspace |\n|---|---|\n"
    "| work-app | [[Work/WorkApp/Overview]] |\n"
    "| home-app | [[Projects/Personal/HomeApp/Overview]] |\n"
    "| flat-app | [[FlatApp/Overview]] |\n"))
write(V / "TasksArchive.md", "# Tasks archive\n")
workspace(V, "Work/WorkApp", "work-app")
workspace(V, "Personal/HomeApp", "home-app")
workspace(V, "FlatApp", "flat-app")

# ---------------------------------------------------------------------------
section("Names")
# ---------------------------------------------------------------------------

check(paths.safe_workspace_name("Alpha"), "a flat name is safe")
check(paths.safe_workspace_name("Work/Alpha"), "a group and a name is safe")
check(not paths.safe_workspace_name("Work/Team/Alpha"), "three levels are refused")
check(not paths.safe_workspace_name("Work/../Alpha"), "a `..` is refused")
check(not paths.safe_workspace_name("Work/"), "an empty segment is refused")
found = [d.relative_to(V / "Projects").as_posix() for d in paths.workspace_dirs(V)]
check(found == ["FlatApp", "Personal/HomeApp", "Work/WorkApp"], "workspace_dirs finds flat and grouped", str(found))

# ---------------------------------------------------------------------------
section("context")
# ---------------------------------------------------------------------------

r = context(V, work_repo)
check(r["match"] == "path" and r["workspace"] == "Projects/Work/WorkApp" and r["structured"] == "yes",
      "a grouped row matches by path", str(r))
r = context(V, home_repo)
check(r["workspace"] == "Projects/Personal/HomeApp", "a `Projects/`-prefixed grouped link is read", str(r))
check(context(V, flat_repo)["workspace"] == "Projects/FlatApp", "flat rows still match")
moved = git_repo(TMP / "elsewhere" / "work-app")
r = context(V, moved)
check(r["match"] == "basename" and r["workspace"] == "Projects/Work/WorkApp", "basename matching uses the leaf", str(r))

# ---------------------------------------------------------------------------
section("brief")
# ---------------------------------------------------------------------------

r = cli("brief", "--vault", str(V), "--workspace", "Projects/Work/WorkApp")
check(r.returncode == 0 and "workspace=Projects/Work/WorkApp" in r.stdout, "brief takes a grouped --workspace",
      r.stdout + r.stderr)
r = cli("brief", "--vault", str(V), "--workspace", "Projects/Work")
check("not a structured workspace" in r.stdout + r.stderr, "a group folder is not a workspace", r.stdout + r.stderr)
r = cli("brief", "--vault", str(V), "--workspace", "Projects/Work/Team/WorkApp")
check("must be Projects/<name>" in r.stdout + r.stderr, "three levels are refused", r.stdout + r.stderr)

# ---------------------------------------------------------------------------
section("closeout")
# ---------------------------------------------------------------------------

# A link written before the workspace moved into its group still counts as its link.
write(V / "TasksArchive.md", "# Tasks archive\n\n# 2026\n\n## Dec 2026\n\n### Month's Projects\n"
      "[[WorkApp/Overview|work-app]]\n\n| Date | Tasks |\n| ---- | ----- |\n| 1    | started |\n")
payload = {"date": "2026-12-17", "headline": "grouped close-out", "did": ["did a thing"], "archive": "work-app grouped"}
r = cli("closeout", "--vault", str(V), "--workspace", "Projects/Work/WorkApp", stdin=json.dumps(payload))
check(r.returncode == 0, "closeout writes to a grouped workspace", r.stdout + r.stderr)
check((V / "Projects/Work/WorkApp/Log/2026-12-17.md").is_file(), "the day's log lands inside the group")
progress = (V / "Projects/Work/WorkApp/ProgressLog.md").read_text()
check("[[Work/WorkApp/Log/2026-12-17|2026-12-17]]" in progress, "the ProgressLog line links the grouped log", progress)
check("Progress log — WorkApp" in progress, "a new ProgressLog is titled by the workspace's own name", progress)
archive = (V / "TasksArchive.md").read_text()
check(archive.count("/Overview") == 1, "the pre-group link is kept, not doubled", archive)
r = cli("closeout", "--vault", str(V), "--workspace", "Projects/Personal/HomeApp",
        stdin=json.dumps({**payload, "archive": "home-app grouped"}))
archive = (V / "TasksArchive.md").read_text()
check(r.returncode == 0 and "[[Personal/HomeApp/Overview|HomeApp]]" in archive,
      "a new archive link is aliased by the leaf, not the group", archive)

# ---------------------------------------------------------------------------
section("scan")
# ---------------------------------------------------------------------------

workspace(V, "Work/Unlisted", "unlisted")
r = cli("scan", "--vault", str(V))
res = json.loads(r.stdout)
missing = [f["detail"] for g in res["workspaces"] for f in g["findings"] if f["code"] == "no-index-row"]
check(any("Projects/Work/Unlisted" in d for d in missing), "a grouped workspace with no row is reported", str(missing))
check(not any("WorkApp" in d or "HomeApp" in d for d in missing), "grouped workspaces with rows are not", str(missing))
r = cli("scan", "--vault", str(V), "--workspace", "Projects/Work/WorkApp")
check(r.returncode == 0, "scan takes a grouped --workspace", r.stderr)

# ---------------------------------------------------------------------------
section("rename and maintain")
# ---------------------------------------------------------------------------

check(rename_note.workspace_of(Path("Projects/Work/WorkApp/Threads/X.md"), V) == Path("Projects/Work/WorkApp"),
      "rename_note puts a grouped note in its workspace")
check(rename_note.workspace_of(Path("Projects/FlatApp/Threads/X.md"), V) == Path("Projects/FlatApp"),
      "rename_note keeps flat workspaces")
names = vm.VaultNames.scan(V)
check(vm.workspace_of("Projects/Work/WorkApp/Threads/X.md", names.grouped) == "Work/WorkApp",
      "maintain puts a grouped note in its workspace")
check(vm.workspace_of("Projects/FlatApp/Threads/X.md", names.grouped) == "FlatApp", "maintain keeps flat workspaces")
# One name in two workspaces of one group is allowed, as it is for two flat ones.
write(V / "Projects/Work/WorkApp/Threads/Shared.md", "---\ntype: thread\nstatus: open\n---\n\n# Shared\n")
write(V / "Projects/Work/Unlisted/Threads/Shared.md", "---\ntype: thread\nstatus: open\n---\n\n# Shared\n")
r = cli("lint", "--vault", str(V))
check("dup-name" not in r.stdout, "the same note name in two workspaces of one group is no dup-name", r.stdout)
check("Projects/Work/: " not in r.stdout and "Projects/Work/ " not in r.stdout, "a group folder is not linted as a workspace",
      r.stdout)

print(f"\n{PASS} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
