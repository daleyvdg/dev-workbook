#!/usr/bin/env python3
"""Tests for scripts/workspace_scan.py and `dev-workbook scan` — topic workspace health, read-only.

    python3 tests/test-workspace-scan.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import workspace_scan as ws_scan  # noqa: E402
from _platform import SYMLINKS, WINDOWS, skip  # noqa: E402

CLI = str(ROOT / "bin" / "dev-workbook")
PY = os.environ.get("DEVWB_TEST_PYTHON", sys.executable)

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


def section(t: str) -> None:
    print(f"\n\033[1m{t}\033[0m")


def write(p: Path, text: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def cli(*args: str, vault: Path | None = None) -> subprocess.CompletedProcess:
    cmd = [PY, CLI, *args]
    if vault is not None:
        cmd += ["--vault", str(vault)]
    env = {**os.environ, "DEVWB_VAULT": ""}
    return subprocess.run(cmd, capture_output=True, text=True, env=env)


def scan(vault: Path, *args: str) -> dict:
    r = cli("scan", *args, vault=vault)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def config(project: str) -> str:
    return json.dumps({"project": project, "topics": {}})


INDEX = """# Workspace Index

| Repo path | Workspace |
|---|---|
| `~/code/app` | [[Projects/RepoWs/Overview]] |

## Topic workspaces

| Workspace | About |
|---|---|
| [[Projects/Kitchen/Overview]] | Kitchen renovation |
| [[Projects/Talks/Overview]] | Conference talks |
"""


def make_workspace(vault: Path, name: str, notes: dict[str, str] | None = None) -> Path:
    ws = vault / "Projects" / name
    write(ws / ".vault-config.json", config(name.lower()))
    write(ws / "Overview.md", f"# {name}\n\n## Current focus\n\nx\n")
    write(ws / "ProgressLog.md", f"# {name} progress\n\n- 2026-01-01: started\n")
    for rel, text in (notes or {}).items():
        write(ws / rel, text)
    return ws


def settle(vault: Path) -> None:
    """Run maintenance so the vault has no stale indexes or frontmatter."""
    subprocess.run([PY, CLI, "maintain", "--vault", str(vault)], capture_output=True, check=True)


def make_vault(root: Path, index: str = INDEX, settled: bool = True) -> Path:
    v = root / "vault"
    write(v / "Projects" / "WorkspaceIndex.md", index)
    make_workspace(v, "RepoWs")
    make_workspace(v, "Kitchen", {
        "Notes/bad_name.md": "# Bad\n\nbody\n",
        "Notes/LinksOut.md": "# Links\n\nSee [[Overview]] and [[ProgressLog]].\n",
    })
    make_workspace(v, "Talks", {"Notes/Fine.md": "# Fine\n\nbody\n"})
    if settled:
        settle(v)
    return v


def lines_for(vault: Path, prefix: str) -> list[str]:
    r = cli("lint", vault=vault)
    return [l for l in r.stdout.splitlines() if l.startswith(prefix)]


def rendered(findings: list[dict]) -> list[str]:
    return [f"{f['path']}: {f['code']} — {f['detail']}" for f in findings]


def group(result: dict, name: str) -> dict:
    return next(g for g in result["workspaces"] if g["workspace"] == name)


tmp = Path(tempfile.mkdtemp(prefix="dev-workbook-scan."))
try:
    # -----------------------------------------------------------------------------------------
    section("Scanning topic workspaces")
    v = make_vault(tmp / "a")
    before = {p: p.read_bytes() for p in v.rglob("*") if p.is_file()}
    res = scan(v)
    names = [g["workspace"] for g in res["workspaces"]]
    check(names == ["Projects/Kitchen", "Projects/Talks"], "no --workspace scans every topic row, not repo rows", str(names))
    kitchen = group(res, "Projects/Kitchen")
    codes = {f["code"] for f in kitchen["findings"]}
    check("bad-name" in codes and "ambiguous-link" in codes, "lint findings are reported", str(kitchen["findings"]))
    one = scan(v, "--workspace", "Projects/Talks")
    check([g["workspace"] for g in one["workspaces"]] == ["Projects/Talks"], "--workspace scans that workspace only")
    check({p: p.read_bytes() for p in v.rglob("*") if p.is_file()} == before, "a scan writes nothing")
    r = cli("scan", "--help", vault=v)
    check(r.returncode == 0 and "workspace" in r.stdout, "dev-workbook scan --help exits 0", r.stderr)

    # -----------------------------------------------------------------------------------------
    section("Parity with dev-workbook lint")
    lint_lines = lines_for(v, "Projects/Kitchen/")
    mine = rendered([f for f in kitchen["findings"] if f["code"] not in ws_scan.FIRST])
    pointer = " (scripts/qualify_links.py does this)"
    check(mine == [l.replace(pointer, "") for l in lint_lines] and bool(mine),
          "the scan's findings equal lint's lines for the workspace, less the ambiguous-link pointer",
          f"{mine}\n{lint_lines}")
    check(all(pointer not in l for l in mine), "no finding points at qualify_links.py")
    long_detail = "[[" + "x" * 500 + "]]"
    make_workspace(v, "Talks", {"Notes/Long.md": f"# Long\n\n{long_detail}\n"})
    settle(v)
    talks = group(scan(v), "Projects/Talks")["findings"]
    expected = [l for l in lines_for(v, "Projects/Talks/")]
    check(rendered(talks) == expected and any(len(l) == 400 for l in expected),
          "a long line is cut exactly as lint cuts it", str([len(l) for l in expected]))

    # -----------------------------------------------------------------------------------------
    section("Nested workspaces")
    make_workspace(v, "Kitchen")
    inner = v / "Projects" / "Kitchen" / "Sub"
    write(inner / ".vault-config.json", config("sub"))
    write(inner / "Notes" / "inner_bad.md", "# Inner\n\nbody\n")
    outer = group(scan(v), "Projects/Kitchen")["findings"]
    check(not any("inner_bad" in f["path"] for f in outer), "a nested workspace's notes are not the outer's")
    nested = scan(v, "--workspace", "Projects/Kitchen/Sub")
    check(any("inner_bad" in f["path"] for f in nested["workspaces"][0]["findings"]),
          "they are reported under the nested workspace")

    # -----------------------------------------------------------------------------------------
    section("Refusals")
    outside = tmp / "outside"
    write(outside / ".vault-config.json", config("o"))
    if SYMLINKS:
        (v / "Projects" / "Linked").symlink_to(outside)
    (v / "Elsewhere").mkdir()
    write(v / "Elsewhere" / ".vault-config.json", config("e"))
    (v / "Projects" / "Empty").mkdir()
    cases = {
        "outside Projects": "Elsewhere",
        "a missing workspace": "Projects/Nope",
        "an unstructured folder": "Projects/Empty",
        "a symlinked workspace": "Projects/Linked",
        "a path that leaves the vault": "Projects/../Elsewhere",
        "an absolute path": str(outside),
    }
    for label, arg in cases.items():
        if label == "a symlinked workspace" and not SYMLINKS:
            skip(f"refuses {label}")
            continue
        r = cli("scan", "--workspace", arg, vault=v)
        check(r.returncode == 1 and r.stdout == "" and len(r.stderr.strip().splitlines()) == 1,
              f"refuses {label}", f"{r.returncode} {r.stdout!r} {r.stderr!r}")
    # `Projects` can never be listed as unmanaged, so the refusal is a guard: force it.
    real_unmanaged = ws_scan.vault_settings.unmanaged
    ws_scan.vault_settings.unmanaged = lambda _v: ("projects",)
    try:
        ws_scan.check_workspace(v.resolve(), "Projects/Talks")
        refused = ""
    except ws_scan.Refusal as exc:
        refused = str(exc)
    finally:
        ws_scan.vault_settings.unmanaged = real_unmanaged
    check("unmanaged" in refused, "refuses a workspace under an unmanaged folder", refused)
    if SYMLINKS:
        v2 = make_vault(tmp / "b")
        moved = tmp / "b" / "realprojects"
        (v2 / "Projects").rename(moved)
        (v2 / "Projects").symlink_to(moved)
        for args in ((), ("--workspace", "Projects/Kitchen")):
            r = cli("scan", *args, vault=v2)
            check(r.returncode == 1 and "symlink" in r.stderr, f"refuses a symlinked Projects/ ({' '.join(args) or 'all'})",
                  r.stderr)
    else:
        for args in ((), ("--workspace", "Projects/Kitchen")):
            skip(f"refuses a symlinked Projects/ ({' '.join(args) or 'all'})")

    # -----------------------------------------------------------------------------------------
    section("Guards")
    v3 = make_vault(tmp / "c")
    write(v3 / "Projects" / "Kitchen" / ".vault-config.json", "{not json")
    res = scan(v3)
    kit = group(res, "Projects/Kitchen")["findings"]
    check([f["code"] for f in kit] == ["error"], "a broken .vault-config.json yields an error finding", str(kit))
    check(group(res, "Projects/Talks")["total"] == 0 and group(res, "Projects/Talks")["findings"] == [],
          "the other workspaces still report")

    v4 = make_vault(tmp / "d")
    make_workspace(v4, "Third")
    write(v4 / "Projects" / "WorkspaceIndex.md", INDEX + "| [[Projects/Third/Overview]] | Third |\n")
    real_lint, real_budget, real_slice = ws_scan.lint_workspace, ws_scan.BUDGET, ws_scan.slice_for

    def slow(vault, ws, names, all_ws):
        if ws.name == "Kitchen":
            if WINDOWS:     # the native timer interrupts running Python, not a blocking sleep: spin
                end = time.monotonic() + 10
                while time.monotonic() < end:
                    pass
            else:
                time.sleep(10)
        return real_lint(vault, ws, names, all_ws)

    ws_scan.lint_workspace, ws_scan.BUDGET = slow, 0.5
    ws_scan.slice_for = lambda remaining, left: remaining      # the running workspace takes it all
    try:
        t0 = time.monotonic()
        res = ws_scan.scan(v4.resolve())
        took = time.monotonic() - t0
    finally:
        ws_scan.lint_workspace, ws_scan.BUDGET, ws_scan.slice_for = real_lint, real_budget, real_slice
    by = {g["workspace"]: g["findings"] for g in res["workspaces"]}
    check(took < 5 and [f["code"] for f in by["Projects/Kitchen"]] == ["error"]
          and "ran out" in by["Projects/Kitchen"][0]["detail"],
          "a forced overrun yields an error for the running workspace", str(by["Projects/Kitchen"]))
    check(all([f["code"] for f in by[w]] == ["error"] and "not scanned" in by[w][0]["detail"]
              for w in ("Projects/Talks", "Projects/Third")),
          "and an error for every workspace not reached", str(by))

    # Caps, ordering and counts.
    v5 = tmp / "e" / "vault"
    rows = ""
    for n in range(5):
        make_workspace(v5, f"Ws{n}", {f"Notes/bad_{i}.md": "# B\n\nx\n" for i in range(60)})
        rows += f"| [[Projects/Ws{n}/Overview]] | About {n} |\n"
    write(v5 / "Projects" / "WorkspaceIndex.md", "# I\n\n## Topic workspaces\n\n| W | A |\n|---|---|\n" + rows)
    settle(v5)
    write(v5 / "Projects" / "Ws4" / ".vault-config.json", "{broken")
    res = scan(v5)
    shown = [g["shown"] for g in res["workspaces"]]
    check(res["workspaces"][0]["workspace"] == "Projects/Ws4" and res["workspaces"][0]["findings"][0]["code"] == "error",
          "workspaces with upkeep findings come first", str([g["workspace"] for g in res["workspaces"]]))
    check(all(g["shown"] <= 50 for g in res["workspaces"]) and res["shown"] == sum(shown) == 200 and shown == [1, 50, 50, 50, 49],
          "each workspace shows at most 50 and the total follows", str(shown))
    check(res["total"] == 1 + 4 * 60 and all(g["total"] == len(g["findings"]) or g["total"] > g["shown"] for g in res["workspaces"]),
          "total counts what was left out", str((res["total"], shown)))
    big = tmp / "f" / "vault"
    rows = ""
    for n in range(5):
        make_workspace(big, f"Ws{n}", {f"Notes/bad_{i}.md": "# B\n\nx\n" for i in range(60)})
        rows += f"| [[Projects/Ws{n}/Overview]] | About {n} |\n"
    write(big / "Projects" / "WorkspaceIndex.md", "# I\n\n## Topic workspaces\n\n| W | A |\n|---|---|\n" + rows)
    settle(big)
    res = scan(big)
    check(res["shown"] == 200 and res["total"] == 300 and [g["shown"] for g in res["workspaces"]] == [50, 50, 50, 50, 0],
          "the whole result shows at most 200", str((res["shown"], res["total"], [g["shown"] for g in res["workspaces"]])))

    # Output is data: control characters never reach the result, and the path says it was changed.
    v6 = make_vault(tmp / "g")
    if not WINDOWS:     # Windows forbids control characters in file names
        write(v6 / "Projects" / "Talks" / "Notes" / "Bad\x07\nName.md", "# B\n\nx\n")
        r = cli("scan", "--workspace", "Projects/Talks", vault=v6)
        res = json.loads(r.stdout)
        hit = [f for f in res["workspaces"][0]["findings"] if "Name.md" in f["path"]]
        check(bool(hit) and all(c.isprintable() for f in hit for c in f["path"] + f["detail"]) and hit[0].get("path_changed") is True,
              "a note named with control characters comes out on one line, marked as changed", str(hit))
    else:
        skip("a note named with control characters comes out on one line, marked as changed",
             "Windows forbids control characters in file names")
    check(all("path_changed" not in f for g in scan(v6)["workspaces"] for f in g["findings"] if "Name.md" not in f["path"]),
          "other paths are not marked")

    # Nothing changes: not the files, not git's view of them.
    v7 = make_vault(tmp / "h")
    for args in (("init", "-q"), ("add", "-A"), ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x")):
        subprocess.run(["git", "-C", str(v7), *args], check=True, capture_output=True)
    snap = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in v7.rglob("*") if p.is_file() and ".git" not in p.parts}
    status = subprocess.run(["git", "-C", str(v7), "status", "--porcelain"], capture_output=True, text=True).stdout
    scan(v7)
    after = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in v7.rglob("*") if p.is_file() and ".git" not in p.parts}
    status2 = subprocess.run(["git", "-C", str(v7), "status", "--porcelain"], capture_output=True, text=True).stdout
    check(snap == after and status == status2 == "", "the vault tree and git status are unchanged after a scan")

    # Size: a 1,500-note vault scans every topic without touching the budget.
    v8 = tmp / "i" / "vault"
    rows = ""
    for n in range(4):
        make_workspace(v8, f"Big{n}", {f"Notes/Note{n}x{i}.md": f"# Note {i}\n\nSee [[Note{n}x{(i + 1) % 375}]].\n" for i in range(375)})
        rows += f"| [[Projects/Big{n}/Overview]] | About {n} |\n"
    write(v8 / "Projects" / "WorkspaceIndex.md", "# I\n\n## Topic workspaces\n\n| W | A |\n|---|---|\n" + rows)
    t0 = time.monotonic()
    res = scan(v8)
    took = time.monotonic() - t0
    check(len(res["workspaces"]) == 4 and not any(f["code"] == "error" for g in res["workspaces"] for f in g["findings"])
          and took < ws_scan.BUDGET / 3, "a 1,500-note vault scans all topics inside the budget", f"{took:.1f}s")

    # -----------------------------------------------------------------------------------------
    section("Index checks")

    INDEX_CODES = {"topic-row-missing-folder", "no-index-row", "topic-row-no-about", "unreadable-row", "no-index"}

    def index_codes(res: dict) -> list[tuple[str, str]]:
        return sorted((g["workspace"], f["code"]) for g in res["workspaces"] for f in g["findings"]
                      if f["code"] in INDEX_CODES)

    v9 = make_vault(tmp / "j")
    check(index_codes(scan(v9)) == [], "a consistent index has no index findings", str(index_codes(scan(v9))))
    # Without symlinks the Linked row is left out: it would only be one more "no folder" row.
    rows = ("Gone", "Linked", "NoConf", "NoOverview") if SYMLINKS else ("Gone", "NoConf", "NoOverview")
    write(v9 / "Projects" / "WorkspaceIndex.md", INDEX + "".join(
        f"| [[Projects/{n}/Overview]] | about |\n" for n in rows))
    (tmp / "j" / "elsewhere").mkdir()
    if SYMLINKS:
        (v9 / "Projects" / "Linked").symlink_to(tmp / "j" / "elsewhere")
    (v9 / "Projects" / "NoConf").mkdir()
    write(v9 / "Projects" / "NoConf" / "Overview.md", "# x\n")
    make_workspace(v9, "NoOverview")
    (v9 / "Projects" / "NoOverview" / "Overview.md").unlink()
    res = scan(v9)
    missing = {g["workspace"]: f["detail"] for g in res["workspaces"]
               for f in g["findings"] if f["code"] == "topic-row-missing-folder"}
    if SYMLINKS:
        check(set(missing) == {"Projects/Gone", "Projects/Linked", "Projects/NoConf", "Projects/NoOverview"},
              "topic-row-missing-folder: no folder, a symlinked folder, no config, no Overview", str(missing))
    else:
        check(set(missing) == {"Projects/Gone", "Projects/NoConf", "Projects/NoOverview"},
              "topic-row-missing-folder: no folder, no config, no Overview", str(missing))
        skip("topic-row-missing-folder: a symlinked folder")
    check(all("line " in d for d in missing.values()), "and each quotes the row's line number")

    v10 = make_vault(tmp / "k")
    make_workspace(v10, "Spare")
    make_workspace(v10, "Cafe\u0301")                                     # NFD on disk
    make_workspace(v10, "Shouty")
    write(v10 / "Projects" / "WorkspaceIndex.md", INDEX + "| [[Projects/shouty/Overview]] | about |\n"
          + "| [[Projects/Caf\u00e9/Overview]] | about |\n")
    codes = index_codes(scan(v10))
    check(codes == [("Projects/Spare", "no-index-row")],
          "no-index-row: a workspace no row names, but not one a differently cased or NFD row names", str(codes))
    write(v10 / "Projects" / "WorkspaceIndex.md", INDEX.replace("| Kitchen renovation |", "| Kitchen renovation |\n| [[Projects/RepoWs/Overview]] |  |")
          .replace("| Conference talks |", "|"))
    res = scan(v10)
    kinds = sorted(c for _w, c in index_codes(res))
    check("topic-row-no-about" in kinds, "topic-row-no-about for an empty About cell", str(kinds))

    v11 = make_vault(tmp / "l", INDEX.replace("[[Projects/RepoWs/Overview]] |\n", "[[Projects/RepoWs/Overview]] |\n"
                                              "| `~/code/x` | no link |\n")
                     + "\n## Notes\n\n| a | b |\n|--|--|\n| nothing here | x |\n")
    res = scan(v11)
    bad = [f for g in res["workspaces"] for f in g["findings"] if f["code"] == "unreadable-row"]
    check(len(bad) == 1 and "line 6:" in bad[0]["detail"], "unreadable-row quotes the row's line number", str(bad))
    check(not any("line 19:" in f["detail"] for f in bad),
          "a legend table in another section is not read as workspace rows", str(bad))

    v12 = make_vault(tmp / "m")
    (v12 / "Projects" / "WorkspaceIndex.md").unlink()
    res = scan(v12)
    nos = [f for g in res["workspaces"] for f in g["findings"] if f["code"] == "no-index"]
    check(len(nos) == 1 and not [1 for g in res["workspaces"] for f in g["findings"] if f["code"] == "no-index-row"],
          "no-index once for a vault without an index, not one finding per workspace", str(res))
    write(v12 / "Projects" / "_index.md", INDEX)
    check(index_codes(scan(v12)) == [], "the legacy index name is read")
    v13 = make_vault(tmp / "n", "# Workspace Index\n\n| Repo path | Workspace |\n|---|---|\n| `a` | [[Projects/RepoWs/Overview]] |\n"
                     "| `b` | [[Projects/Kitchen/Overview]] |\n| `c` | [[Projects/Talks/Overview]] |\n")
    res = scan(v13)
    check(res["workspaces"] == [] and res["total"] == 0, "an index without a topic section means no topic workspaces", str(res))

    v14 = make_vault(tmp / "o")
    make_workspace(v14, "Spare")
    write(v14 / "Projects" / "WorkspaceIndex.md", INDEX + "| [[Projects/Gone/Overview]] |  |\n| nothing |\n")
    one = scan(v14, "--workspace", "Projects/Spare")
    check(index_codes(one) == [("Projects/Spare", "no-index-row")], "--workspace limits index findings to that workspace",
          str(index_codes(one)))
    allres = scan(v14)
    check(len(index_codes(allres)) > 2, "while the full scan reports the others", str(index_codes(allres)))

    # -----------------------------------------------------------------------------------------
    section("Freshness")

    def fresh_codes(res: dict, ws: str) -> list[tuple[str, str]]:
        return sorted((f["path"], f["code"]) for g in res["workspaces"] if g["workspace"] == ws
                      for f in g["findings"] if f["code"].startswith(("stale-", "index-", "unmaintainable")))

    v15 = make_vault(tmp / "p", settled=False)
    write(v15 / "Projects" / "Talks" / "Notes" / "Odd.md", "---\ntype: note\nnested:\n  a: 1\n---\n\n# Odd\n")
    write(v15 / "Projects" / "Talks" / "ThreadsIndex.md", "mine\n")
    if SYMLINKS:
        (v15 / "Projects" / "Talks" / "TicketsIndex.md").symlink_to(tmp / "p" / "nowhere")
    snap = {p: p.read_bytes() for p in v15.rglob("*") if p.is_file()}
    res = scan(v15)
    talks = fresh_codes(res, "Projects/Talks")
    check(("Projects/Talks/Notes/Fine.md", "stale-meta") in talks and ("Projects/Talks/TopicIndex.md", "stale-index") in talks,
          "stale-meta and stale-index", str(talks))
    if SYMLINKS:
        check(("Projects/Talks/ThreadsIndex.md", "index-blocked") in talks
              and ("Projects/Talks/TicketsIndex.md", "index-blocked") in talks,
              "index-blocked for a hand-written index and a symlinked one", str(talks))
    else:
        check(("Projects/Talks/ThreadsIndex.md", "index-blocked") in talks,
              "index-blocked for a hand-written index", str(talks))
        skip("index-blocked for a symlinked index")
    check(("Projects/Talks/Notes/Odd.md", "unmaintainable-meta") in talks, "unmaintainable-meta", str(talks))
    check({p: p.read_bytes() for p in v15.rglob("*") if p.is_file()} == snap, "files are unchanged after the scan")
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        v16 = make_vault(tmp / "q", settled=False)
        os.chmod(v16 / "Projects" / "Talks", 0o555)
        try:
            blocked = fresh_codes(scan(v16), "Projects/Talks")
        finally:
            os.chmod(v16 / "Projects" / "Talks", 0o755)
        check(("Projects/Talks/TopicIndex.md", "index-blocked") in blocked, "index-blocked for an index it cannot write",
              str(blocked))

    v17 = make_vault(tmp / "r")
    subprocess.run([PY, CLI, "maintain", "--vault", str(v17)], capture_output=True, check=True)
    res = scan(v17)
    check(all(not fresh_codes(res, g["workspace"]) for g in res["workspaces"]) and "note" not in res,
          "a workspace maintenance has just refreshed reports no freshness findings",
          str([fresh_codes(res, g["workspace"]) for g in res["workspaces"]]))

    v18 = make_vault(tmp / "s")
    write(v18 / "Projects" / ".dev-workbook-version", "99.0.0\n")
    res = scan(v18)
    check(all(not fresh_codes(res, g["workspace"]) for g in res["workspaces"]) and "99.0.0" in res.get("note", ""),
          "a vault recording a newer plugin version has no freshness findings and says why", str(res.get("note")))

    # -----------------------------------------------------------------------------------------
    section("Edge cases")
    import unicodedata
    import vault_maintain as vm

    # A symlink spelled in another Unicode form than the argument is still caught by its own name.
    if SYMLINKS:
        v19 = make_vault(tmp / "t")
        nfd = unicodedata.normalize("NFD", "Café")
        (v19 / "Projects" / nfd).symlink_to(v19 / "Projects" / "Talks")
        r = cli("scan", "--workspace", "Projects/" + unicodedata.normalize("NFC", "Café"), vault=v19)
        check(r.returncode == 1 and "symlink" in r.stderr, "a symlink spelled differently from the argument is refused",
              r.stderr + r.stdout[:200])
    else:
        skip("a symlink spelled differently from the argument is refused")

    # A symlinked .vault-config.json is not a workspace's config: it could point anywhere.
    if SYMLINKS:
        v20 = make_vault(tmp / "u", INDEX + "| [[Projects/Evil/Overview]] | evil |\n")
        evil = v20 / "Projects" / "Evil"
        write(evil / "Overview.md", "# Evil\n")
        write(tmp / "u" / "outside.json", config("evil"))
        (evil / ".vault-config.json").symlink_to(tmp / "u" / "outside.json")
        r = cli("scan", "--workspace", "Projects/Evil", vault=v20)
        check(r.returncode == 1 and "symlink" in r.stderr, "--workspace refuses a workspace whose config is a symlink", r.stderr)
        res = scan(v20)
        missing = [f["detail"] for g in res["workspaces"] for f in g["findings"] if f["code"] == "topic-row-missing-folder"]
        check(any("Projects/Evil" in d and ".vault-config.json is a symlink" in d for d in missing)
              and "Projects/Evil" not in [g["workspace"] for g in res["workspaces"] if any(f["code"] == "bad-name" for f in g["findings"])],
              "a topic row whose folder's config is a symlink is reported, and the folder is not scanned", str(missing))
    else:
        skip("--workspace refuses a workspace whose config is a symlink")
        skip("a topic row whose folder's config is a symlink is reported, and the folder is not scanned")

    # A folder the scan may not read gives findings, not a traceback.
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        v21 = make_vault(tmp / "v")
        locked = v21 / "Projects" / "Talks"
        os.chmod(locked, 0o000)
        try:
            r_all = cli("scan", vault=v21)
            r_one = cli("scan", "--workspace", "Projects/Talks", vault=v21)
        finally:
            os.chmod(locked, 0o755)
        ok = r_all.returncode == 0 and "Traceback" not in r_all.stderr
        res = json.loads(r_all.stdout) if ok else {}
        check(ok and any(f["code"] == "topic-row-missing-folder" and "Projects/Talks" in f["detail"]
                         for g in res.get("workspaces", []) for f in g["findings"]),
              "an unreadable workspace folder is reported as unusable, and the scan still prints JSON",
              r_all.stderr[-300:] + r_all.stdout[:300])
        check(r_one.returncode == 1 and "Traceback" not in r_one.stderr and len(r_one.stderr.strip().splitlines()) == 1,
              "--workspace on an unreadable folder is refused in one line", r_one.stderr[-300:])

    # A note that is not UTF-8 text is skipped, not the end of its workspace's scan.
    v22 = make_vault(tmp / "w")
    (v22 / "Projects" / "Talks" / "Notes" / "Binary.md").write_bytes(b"\xff\xfe\x00junk\x80")
    res = scan(v22)
    talks = group(res, "Projects/Talks")["findings"]
    check(not any(f["code"] == "error" for f in talks), "a non-UTF-8 note does not turn its workspace into an error",
          str(talks))
    r = cli("maintain", vault=v22)
    check(r.returncode == 0 and "Traceback" not in r.stderr, "and maintain skips it too", r.stderr[-300:])

    # The dry write mirrors a real one: a read-only index can still be replaced, a folder cannot.
    v23 = make_vault(tmp / "x")
    topic = v23 / "Projects" / "Talks" / "TopicIndex.md"
    topic.write_text(topic.read_text() + "\nstale\n")
    os.chmod(topic, 0o444)
    threads = v23 / "Projects" / "Talks" / "ThreadsIndex.md"
    threads.unlink()
    threads.mkdir()
    try:
        talks = fresh_codes(scan(v23), "Projects/Talks")
    finally:
        os.chmod(topic, 0o644)
    check(("Projects/Talks/TopicIndex.md", "stale-index") in talks
          and ("Projects/Talks/TopicIndex.md", "index-blocked") not in talks,
          "a read-only generated index is stale, not blocked: the folder takes the new file", str(talks))
    check(("Projects/Talks/ThreadsIndex.md", "index-blocked") in talks, "a folder at an index's path is blocked", str(talks))

    # Two workspace folders whose names fold the same, where the filesystem allows them.
    v24 = make_vault(tmp / "y")
    try:
        make_workspace(v24, "talks")
        distinct = len([c for c in (v24 / "Projects").iterdir() if c.name.lower() == "talks"]) == 2
    except OSError:
        distinct = False
    if distinct:
        res = scan(v24)
        codes = [(g["workspace"], f["code"], f["detail"]) for g in res["workspaces"] for f in g["findings"]
                 if f["code"] in ("no-index-row", "topic-row-missing-folder")]
        check(any(w == "Projects/talks" and c == "no-index-row" and "no row can name" in d for w, c, d in codes)
              and not any(c == "topic-row-missing-folder" for _w, c, _d in codes),
              "a case-variant workspace folder is reported, and the row's folder is the one scanned", str(codes))

    # The vault-wide name table is built once, and when it fails every workspace says why.
    v25 = make_vault(tmp / "z")
    real_scan, calls = vm.VaultNames.scan, []

    def counting(vault):
        calls.append(vault)
        return real_scan(vault)

    vm.VaultNames.scan = counting
    try:
        ws_scan.scan(v25.resolve())
    finally:
        vm.VaultNames.scan = real_scan
    check(len(calls) == 1, "the vault-wide name table is built once per scan", str(len(calls)))

    def failing(vault):
        raise OSError(f"cannot list {vault}/Projects")

    vm.VaultNames.scan = failing
    try:
        res = ws_scan.scan(v25.resolve())
    finally:
        vm.VaultNames.scan = real_scan
    errs = {g["workspace"]: [f["detail"] for f in g["findings"] if f["code"] == "error"] for g in res["workspaces"]
            if g["workspace"] != "(index)"}
    check(set(errs) >= {"Projects/Kitchen", "Projects/Talks"}
          and all(d and "note names failed" in d[0] for w, d in errs.items() if w in ("Projects/Kitchen", "Projects/Talks")),
          "a failed name table gives each workspace an error saying so", str(errs))
    check(not any(str(v25.resolve()) in d for ds in errs.values() for d in ds),
          "error text never carries the vault's absolute path", str(errs))

    # The index checks run inside the budget, and their failure does not hide the workspaces.
    real_index = ws_scan.index_findings
    ws_scan.index_findings = lambda vault, projects: 1 / 0
    try:
        res = ws_scan.scan(v25.resolve())
    finally:
        ws_scan.index_findings = real_index
    idx = [f for g in res["workspaces"] if g["workspace"] == "(index)" for f in g["findings"]]
    check(any(f["code"] == "error" and "index checks failed" in f["detail"] for f in idx)
          and any(g["workspace"] == "Projects/Kitchen" for g in res["workspaces"]),
          "a failed index check is one error, and the workspaces still report", str(idx))

    # An ambiguous-link detail is cut as lint cuts it, then the pointer comes off.
    path = "Projects/Kitchen/Notes/N.md"
    for n in (20, 330, 360, 500):
        detail = "x" * n + ws_scan.POINTER
        lint_line = vm.one_line(vm.render_finding(path, "ambiguous-link", detail), ws_scan.LINE_CAP)
        mine = rendered([ws_scan.finding(path, "ambiguous-link", detail)])[0]
        expect = lint_line.replace(ws_scan.POINTER, "")
        check(len(mine) <= ws_scan.LINE_CAP and "(scripts" not in mine and "qualify_links" not in mine
              and (mine == expect or lint_line.startswith(mine.rstrip("…")))
              and mine.rstrip("…").endswith("x"),
              f"an ambiguous-link detail of {n} characters is capped as lint caps it, pointer removed", mine[-60:])

    # A one-workspace scan still says when there is no index to check against.
    v26 = make_vault(tmp / "aa")
    (v26 / "Projects" / "WorkspaceIndex.md").unlink()
    res = scan(v26, "--workspace", "Projects/Talks")
    check(any(f["code"] == "no-index" for g in res["workspaces"] for f in g["findings"]),
          "--workspace still reports a missing index", str(res["workspaces"]))

    # A folder name with a newline comes out on one line in every field.
    if not WINDOWS:     # Windows forbids control characters in file names
        v27 = make_vault(tmp / "ab")
        make_workspace(v27, "Odd\nName")
        res = scan(v27, "--workspace", "Projects/Odd\nName")
        check("\n" not in res["scope"] and all("\n" not in g["workspace"] for g in res["workspaces"]),
              "workspace names and scope are one line", json.dumps([res["scope"]] + [g["workspace"] for g in res["workspaces"]]))
    else:
        skip("workspace names and scope are one line", "Windows forbids control characters in file names")

    # Findings made before a workspace's scan stops are kept.
    real_fresh = ws_scan.freshness
    ws_scan.freshness = lambda *a: 1 / 0
    try:
        res = ws_scan.scan(v25.resolve())
    finally:
        ws_scan.freshness = real_fresh
    kit = {f["code"] for f in group(res, "Projects/Kitchen")["findings"]}
    check("error" in kit and "bad-name" in kit, "a failure in the freshness check keeps the lint findings", str(kit))

    # A cut that falls before the pointer keeps the detail's own last characters.
    own = "y" * 330 + " ("
    detail = own + "z" * 100 + ws_scan.POINTER
    lint_line = vm.one_line(vm.render_finding(path, "ambiguous-link", detail), ws_scan.LINE_CAP)
    mine = rendered([ws_scan.finding(path, "ambiguous-link", detail)])[0]
    check(mine == lint_line, "a cut before the pointer is lint's cut exactly", mine[-40:] + " | " + lint_line[-40:])

    # A path so long the cut leaves no room still shows some detail.
    long = ws_scan.finding("Projects/" + "a" * 400 + ".md", "missing-field", "no type field")
    check(long["detail"] == "no type field", "a very long path still keeps the detail", repr(long["detail"]))

    # The fold is canonical: casefold can leave text that is not NFC.
    for ch in ("\u01f0", "\u0390", "\u1e96"):
        f = ws_scan.folded(ch)
        check(f == unicodedata.normalize("NFC", f), f"the fold of U+{ord(ch):04X} is NFC", repr(f))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

print()
if not FAIL:
    print(f"\033[32m{PASS} passed\033[0m")
    sys.exit(0)
print(f"\033[31m{len(FAIL)} failed\033[0m, {PASS} passed")
for n in FAIL:
    print(f"  - {n}")
sys.exit(1)
