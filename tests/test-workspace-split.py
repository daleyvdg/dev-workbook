#!/usr/bin/env python3
"""Tests for scripts/workspace_split.py and `dev-workbook split` — split candidates, read-only.

    python3 tests/test-workspace-split.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "hooks"))

import workspace_split as ws_split  # noqa: E402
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


def cli(*args: str, vault: Path | None = None, env: dict | None = None) -> subprocess.CompletedProcess:
    cmd = [PY, CLI, *args]
    if vault is not None:
        cmd += ["--vault", str(vault)]
    return subprocess.run(cmd, capture_output=True, text=True, env={**os.environ, "DEVWB_VAULT": "", **(env or {})})


def split(vault: Path, name: str, env: dict | None = None) -> dict:
    r = cli("split", "--workspace", f"Projects/{name}", vault=vault, env=env)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)


INDEX = """# Workspace Index

| Repo path | Workspace |
|---|---|
| `~/code/app` | [[Projects/RepoWs/Overview]] |

## Topic workspaces

| Workspace | About |
|---|---|
| [[Projects/Mixed/Overview]] | Mixed subjects |
| [[Projects/Other/Overview]] | Another subject |
| [[Projects/Sparse/Overview]] | Barely linked |
| [[Projects/Twins/Overview]] | Two triangles |
| [[Projects/Twins2/Overview]] | Two triangles, other names |
| [[Projects/Weak/Overview]] | A loosely attached group |
| [[Projects/Edge/Overview]] | Edge cases |
| [[Projects/Empty0/Overview]] | No notes |
| [[Projects/Lopsided/Overview]] | Two unequal halves |
"""


def make_workspace(vault: Path, name: str, notes: dict[str, str] | None = None, config: dict | None = None) -> Path:
    ws = vault / "Projects" / name
    write(ws / ".vault-config.json", json.dumps({"project": name.lower(), "topics": {}, **(config or {})}))
    write(ws / "Overview.md", f"# {name}\n\n## Current focus\n\nx\n")
    write(ws / "ProgressLog.md", f"# {name} progress\n\n- 2026-01-01: started\n")
    for rel, text in (notes or {}).items():
        write(ws / rel, text)
    return ws


def clique(names: list[str], extra: dict[str, str] | None = None) -> dict[str, str]:
    """Notes that each link to every other one in the list."""
    out = {}
    for n in names:
        links = " ".join(f"[[{o}]]" for o in names if o != n)
        out[n] = f"# {n}\n\n{links} {(extra or {}).get(n, '')}\n"
    return out


def paths_of(cand: dict) -> set[str]:
    return {nfc(n["path"]) for n in cand["notes"]}


def make_vault(root: Path) -> Path:
    v = root / "vault"
    write(v / "Projects" / "WorkspaceIndex.md", INDEX)
    for name in ("RepoWs", "Sparse", "Twins", "Twins2", "Weak", "Empty0"):
        make_workspace(v, name)
    # Group A: eight notes linking to each other; Dup also exists in Other, so [[Dup]] is ambiguous.
    group_a = [f"A{i}" for i in range(1, 8)] + ["Dup"]
    notes: dict[str, str] = {}
    a_extra = {
        "A1": "[[B1]]",                                           # the one link between the groups
        "A2": "[[Projects/Mixed/Overview]]",                      # the workspace's own Overview: excluded
        "A3": "[[Nowhere]] [[Dup]]",                              # broken, ambiguous (the clique reaches Dup by path)
        "A5": "[[Hub]]",                                          # an index-type note: excluded
        "A6": "[[2026-01-01]]",                                   # a log: excluded
    }
    for n, text in clique(group_a).items():
        notes[f"Notes/{n}.md"] = text.replace("[[Dup]]", "[[Notes/Dup]]") + a_extra.get(n, "") + "\n"
    # Group B: five notes, one in a subfolder, one with an accented name, one reached only by a path-form link.
    cafe_nfd = unicodedata.normalize("NFD", "Café")
    cafe_nfc = unicodedata.normalize("NFC", "Café")
    notes["Notes/B1.md"] = (f"---\ntitle: Bee One\ntype: research\n---\n# B1\n\n[[B2]] [[B3]] [[{cafe_nfc}]] "
                            "[[Research/B4]] [[Projects/Other/Cross]]\n")
    notes["Notes/B2.md"] = f"# B2\n\n[[B1]] [[B3]] [[{cafe_nfc}]] [[Inner]]\n"
    notes["Notes/B3.md"] = f"# B3\n\n[[B1]] [[B2]] [[{cafe_nfc}]]\n"
    notes[f"Notes/{cafe_nfd}.md"] = "# Cafe\n\n[[B1]] [[B2]] [[B3]]\n"
    notes["Research/B4.md"] = "# B4\n\n[[B1]]\n"
    notes["Notes/Alone.md"] = "# Alone\n\nnothing links here\n"
    # Left out of the graph: a hub, a log, a generated note; none of them may bridge the groups.
    notes["Notes/Hub.md"] = "---\ntype: map\n---\n# Hub\n\n[[A1]] [[B1]]\n"
    notes["Log/2026-01-01.md"] = "---\ntype: log\n---\n# Log\n\n[[A1]] [[B1]]\n"
    notes["Notes/Gen.md"] = "# Gen\n\n_Generated — do not edit._\n\n[[A1]] [[B1]]\n"
    notes["TopicIndex.md"] = "# Topics\n\n[[A1]] [[B1]]\n"
    make_workspace(v, "Mixed", notes, {"index_types": ["map"]})
    write(v / "Projects" / "Mixed" / "ProgressLog.md", "# P\n\n[[A1]] [[B1]]\n")
    write(v / "Projects" / "Mixed" / "Sub" / ".vault-config.json", json.dumps({"project": "sub", "topics": {}}))
    write(v / "Projects" / "Mixed" / "Sub" / "Inner.md", "# Inner\n\n[[A1]] [[B1]]\n")
    make_workspace(v, "Other", {"Cross.md": "# Cross\n\nx\n", "Dup.md": "# Dup\n\nx\n"})
    # Sparse: two linked pairs and two loose notes.
    for name, text in {"N1": "[[N2]]", "N2": "x", "N3": "[[N4]]", "N4": "x", "N5": "x", "N6": "x"}.items():
        write(v / "Projects" / "Sparse" / "Notes" / f"{name}.md", f"# {name}\n\n{text}\n")
    # Weak: a clique of eight and a clique of four joined by three links, so the smaller one's
    # cohesion is 6 / 9, between the two bars.
    big, small = [f"W{i}" for i in range(1, 9)], [f"V{i}" for i in range(1, 5)]
    bridges = {"V1": "[[W1]]", "V2": "[[W2]]", "V3": "[[W3]]"}
    for n, text in {**clique(big), **clique(small, bridges)}.items():
        write(v / "Projects" / "Weak" / "Notes" / f"{n}.md", text)
    # Edge: a dotted note name, a link in an HTML comment, an attachment, a log folder spelled in
    # lower case and one renamed in NFD, legacy and configured root notes, a path with a control
    # character, a symlinked folder, a drawing, and a link into an unmanaged folder.
    journal = unicodedata.normalize("NFD", "Journé")
    write(v / ".dev-workbook.json", json.dumps({"unmanaged": ["Profiles"]}))
    write(v / "Profiles" / "Style.md", "# Style\n")
    make_workspace(v, "Edge", {
        "Notes/E1.md": "# E1\n\n[[E2]] [[Release 2.1]] [[Sketch.excalidraw]] <!-- [[E3]] -->\n",
        "Notes/E2.md": "# E2\n\n[[E1]] [[Release 2.1]] [[diagram.pdf]] [[Profiles/Style]] [[Profiles/Style|again]]\n",
        "Notes/E4.md": "# E4\n\n![[Release 2.1]] ![[photo.png]]\n",
        "Notes/Zero​Width.md": "# Zero\n\n[[E1]] [[E2]]\n",
        **({} if WINDOWS else {"Notes/Back\\slash.md": "# Back\n\n[[E1]] [[E2]]\n"}),
        "Notes/Release 2.1.md": "# Release\n\nno links out\n",
        "Notes/E3.md": "# E3\n\nonly a comment links here\n",
        "Notes/Sketch.excalidraw.md": "# Sketch\n\n[[E1]]\n",
        **({} if WINDOWS else {"Notes/Bad\x01.md": "# Bad\n\n[[E1]] [[E2]]\n"}),
        "log/2026-01-02.md": "# Log\n\n[[E3]] [[E1]]\n",
        f"{journal}/2026-01-03.md": "# Log\n\n[[E3]] [[E2]]\n",
        "Progress Log.md": "# Old\n\n[[E3]] [[E1]]\n",
        "Brief.md": "# Brief\n\n[[E3]] [[E2]]\n",
    }, {"folders": {"log": "Journé"}, "root_notes": ["Brief.md"]})
    # Without symlinks there is no Mirror; the Edge counts are the same either way, as its copies are no nodes.
    if SYMLINKS:
        (v / "Projects" / "Edge" / "Mirror").symlink_to(v / "Projects" / "Edge" / "Notes")
    # Lopsided: two halves of four joined by one link. L (sorting first) is a triangle with a tail,
    # cohesion 5 / 6; M is a clique, cohesion 6 / 7: both pass, and the split is reported as M.
    make_workspace(v, "Lopsided")
    lop = {"L1": ["L2", "L3"], "L2": ["L3", "L4"], "L3": ["L4"], "L4": ["M1"]}
    lop.update({f"M{i}": [f"M{j}" for j in range(i + 1, 5)] for i in range(1, 5)})
    for n, outs in lop.items():
        write(v / "Projects" / "Lopsided" / "Notes" / f"{n}.md", f"# {n}\n\n" + " ".join(f"[[{o}]]" for o in outs) + "\n")
    return v


def twins(v: Path, name: str, names: list[str]) -> None:
    """Two triangles joined by two edges, the six notes named in this order."""
    a, b, c, d, e, f = names
    edges = [(a, b), (b, c), (a, c), (d, e), (e, f), (d, f), (c, d), (b, e)]
    for n in names:
        links = " ".join(f"[[{y}]]" for x, y in edges if x == n)
        write(v / "Projects" / name / "Notes" / f"{n}.md", f"# {n}\n\n{links}\n")


tmp = Path(tempfile.mkdtemp(prefix="dev-workbook-split."))
try:
    v = make_vault(tmp / "a")
    twins(v, "Twins", ["T1", "T2", "T3", "T4", "T5", "T6"])
    twins(v, "Twins2", ["Z6", "Z1", "Z5", "Z2", "Z4", "Z3"])
    before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in v.rglob("*") if p.is_file()}

    # -----------------------------------------------------------------------------------------
    section("A workspace with two groups")
    res = split(v, "Mixed")
    check(set(res) == {"workspace", "notes", "links", "runs", "threshold", "unconverged_runs", "candidates",
                       "weaker", "unlinked", "dropped", "skipped"}, "the result has the documented keys", str(sorted(res)))
    check(res["workspace"] == "Projects/Mixed" and res["runs"] == 50 and res["threshold"] == 0.9,
          "it names the workspace, the runs and the threshold")
    check(res["notes"] == 14, "nodes are the workspace's notes less root files, logs, hubs, generated notes "
          "and a nested workspace's notes", str(res["notes"]))
    check(res["links"] == 36, "links are the deduplicated edges between nodes", str(res["links"]))
    check(res["dropped"] == {"excluded": 3, "other_workspace": 2, "ambiguous": 1, "broken": 1},
          "links that add no edge are counted by reason", str(res["dropped"]))
    check(len(res["candidates"]) == 1, "exactly one candidate", str(len(res["candidates"])))
    cand = res["candidates"][0]
    want = {f"Projects/Mixed/Notes/{n}.md" for n in ("B1", "B2", "B3", "Café")} | {"Projects/Mixed/Research/B4.md"}
    check(paths_of(cand) == want, "its notes are the smaller group", str(sorted(paths_of(cand))))
    check(cand["cohesion"] >= 0.8 and cand["internal_links"] == 7 and cand["external_links"] == 1,
          "cohesion is internal / (internal + external)", str(cand))
    check(cand["outside_links"] == 2, "outside_links counts its links to other workspaces", str(cand["outside_links"]))
    by_path = {nfc(n["path"]): n for n in cand["notes"]}
    b4 = by_path["Projects/Mixed/Research/B4.md"]
    check(b4["to"] == "Research/B4.md" and b4["title"] == "B4" and b4["type"] == "research",
          "a note in a subfolder: path, to, title and type", str(b4))
    check(by_path["Projects/Mixed/Notes/B1.md"]["title"] == "Bee One"
          and by_path["Projects/Mixed/Notes/B1.md"]["type"] == "research",
          "title is the frontmatter title, else the stem")
    check(all((v / n["path"]).is_file() for n in cand["notes"]), "every path names a note on disk")
    check(all(n["to"] == n["path"].split("/", 2)[2] for n in cand["notes"]), "`to` is the path less Projects/<Name>/")
    check(res["unlinked"] == {"count": 1, "paths": ["Projects/Mixed/Notes/Alone.md"]},
          "the unlinked count and paths", str(res["unlinked"]))
    check(res["unconverged_runs"] == 0, "the fixtures settle in every run", str(res["unconverged_runs"]))
    check("Projects/Mixed/Notes/A1.md" not in paths_of(cand), "the larger group is not a candidate")

    check(res["weaker"] == [], "a clear split leaves `weaker` empty", str(res["weaker"]))

    # -----------------------------------------------------------------------------------------
    section("Weaker groups")
    wk = split(v, "Weak")
    check(wk["candidates"] == [] and len(wk["weaker"]) == 1, "a loosely attached group is `weaker`, not a candidate",
          str((wk["candidates"], wk["weaker"])))
    w = wk["weaker"][0]
    check(w["cohesion"] == 0.66, "cohesion is rounded down (6 / 9 shows 0.66), so it never rounds up to a bar",
          str(w["cohesion"]))
    check(paths_of(w) == {f"Projects/Weak/Notes/V{i}.md" for i in range(1, 5)} and 0.6 <= w["cohesion"] < 0.8
          and list(w) == list(cand), "it has the same fields as a candidate and a cohesion between the bars", str(w))
    check(split(v, "Sparse")["weaker"] == [], "a sparse workspace has none")

    # -----------------------------------------------------------------------------------------
    section("Resolution")
    check(any("Café" in nfc(n["path"]) for n in cand["notes"]),
          "an accented name linked in the other Unicode form resolves")
    check("Projects/Mixed/Research/B4.md" in paths_of(cand), "a path-form link [[Research/B4]] resolves")

    # -----------------------------------------------------------------------------------------
    section("Sparse and symmetric workspaces")
    sp = split(v, "Sparse")
    check(sp["candidates"] == [] and sp["notes"] == 6 and sp["links"] == 2 and sp["unlinked"]["count"] == 2
          and sp["unlinked"]["paths"] == ["Projects/Sparse/Notes/N5.md", "Projects/Sparse/Notes/N6.md"],
          "a sparse workspace has no candidates, and says how many notes are unlinked", str(sp))
    t1, t2 = split(v, "Twins"), split(v, "Twins2")
    check(t1["candidates"] == [] and t2["candidates"] == [] and t1["links"] == t2["links"] == 8
          and t1["unconverged_runs"] == t2["unconverged_runs"] == 0,
          "two triangles joined by two edges give no candidate, whatever the notes are named", f"{t1} {t2}")
    check([paths_of(w) for w in t1["weaker"]] == [{f"Projects/Twins/Notes/T{i}.md" for i in (1, 2, 3)}]
          and [paths_of(w) for w in t2["weaker"]] == [{f"Projects/Twins2/Notes/Z{i}.md" for i in (6, 1, 5)}],
          "two halves that mirror each other are reported once, as the half holding the first note",
          f"{t1['weaker']} {t2['weaker']}")
    edges = [(0, 1), (1, 2), (0, 2), (3, 4), (4, 5), (3, 5), (2, 3), (1, 4)]
    base, _, _ = ws_split.consensus(6, edges)
    check(sorted(map(sorted, base)) == [[0, 1, 2], [3, 4, 5]], "the consensus keeps each triangle together", str(base))
    same = True
    for perm in ([5, 4, 3, 2, 1, 0], [3, 0, 4, 1, 5, 2], [1, 2, 0, 4, 5, 3]):
        moved = sorted((min(perm[a], perm[b]), max(perm[a], perm[b])) for a, b in edges)
        got, _, _ = ws_split.consensus(6, moved)
        back = {frozenset(perm.index(x) for x in g) for g in got}
        same = same and back == {frozenset(g) for g in base}
    check(same, "the consensus groups do not depend on the order of the nodes", str(base))

    # -----------------------------------------------------------------------------------------
    section("Edge cases")
    ed = split(v, "Edge")
    check(ed["notes"] == 6 and ed["links"] == 5, "logs in a lower-case or renamed NFD folder, legacy and configured "
          "root notes, paths the tools cannot take and a symlinked folder's copies are not nodes", str(ed))
    # Windows cannot hold the control-character or backslash name, so only the zero-width one is there.
    check(ed["skipped"] == (1 if WINDOWS else 3), "paths with a control character, a zero-width character or a backslash are counted "
          "as skipped", str(ed["skipped"]))
    check(ed["dropped"] == {"excluded": 0, "other_workspace": 1, "ambiguous": 0, "broken": 0},
          "a symlinked folder makes no link ambiguous, an attachment is not counted, an unmanaged note is "
          "outside the workspace, and a note linked twice from one note counts once", str(ed["dropped"]))
    check(ed["unlinked"]["paths"] == ["Projects/Edge/Notes/E3.md"], "a link inside an HTML comment adds no edge",
          str(ed["unlinked"]))
    g = ws_split.build(v, v / "Projects" / "Edge")
    check(sum(1 for e in g["edges"] if any(x.endswith("Release 2.1") for x in e)) == 3,
          "links and embeds to a dotted note name ([[Release 2.1]], ![[Release 2.1]]) are edges",
          str(sorted(g["edges"])))
    lp = split(v, "Lopsided")
    check([paths_of(c) for c in lp["candidates"]] == [{f"Projects/Lopsided/Notes/M{i}.md" for i in range(1, 5)}]
          and lp["weaker"] == [], "of two mirror halves that both pass, the more cohesive one is reported",
          str(lp["candidates"]))
    check(any("Sketch.excalidraw" in x for e in g["edges"] for x in e), "a drawing is a node with edges")
    em = split(v, "Empty0")
    check(em["notes"] == 0 and em["links"] == 0 and em["candidates"] == em["weaker"] == []
          and em["unlinked"]["count"] == 0, "a workspace with no notes gives an empty result", str(em))
    saved = ws_split.SWEEPS
    ws_split.SWEEPS = 1
    _, stuck, ran = ws_split.consensus(4, [(0, 1), (1, 2), (2, 3), (0, 3)])
    ws_split.SWEEPS = saved
    check(stuck > 0 and ran == ws_split.RUNS, "a run cut off at the sweep cap is counted as unconverged", str(stuck))
    saved = ws_split.BUDGET
    ws_split.BUDGET = -1.0
    _, _, ran = ws_split.consensus(6, edges)
    ws_split.BUDGET = saved
    check(ran == 1, "runs stop early when the time budget is spent, and say how many ran", str(ran))
    _, _, ran = ws_split.consensus(6, edges, deadline=0.0)
    check(ran == 1, "a deadline set by the caller, who has already spent time reading the vault, is kept", str(ran))
    r = cli("split", "--workspace", "Projects/Mixed", vault=tmp / "no-such-vault")
    check(r.returncode == 2 and r.stderr.startswith("dev-workbook split:") and "no-such-vault" not in r.stderr,
          "a missing vault is one `dev-workbook split:` line without its path, exit 2", r.stderr)

    # -----------------------------------------------------------------------------------------
    section("Determinism and read-only")
    outs = {cli("split", "--workspace", "Projects/Mixed", vault=v, env={"PYTHONHASHSEED": s}).stdout
            for s in ("1", "2", "777")}
    check(len(outs) == 1 and json.loads(next(iter(outs)))["candidates"], "stdout is identical under different PYTHONHASHSEED")
    check({p: (p.read_bytes(), p.stat().st_mtime_ns) for p in v.rglob("*") if p.is_file()} == before,
          "a split writes nothing")
    r = cli("split", "--help", vault=v)
    check(r.returncode == 0 and "workspace" in r.stdout, "dev-workbook split --help exits 0", r.stderr)
    r = cli("--help")
    check("dev-workbook split" in r.stdout, "the CLI usage text lists split")

    # -----------------------------------------------------------------------------------------
    section("Refusals")
    outside = tmp / "outside"
    write(outside / ".vault-config.json", json.dumps({"project": "o"}))
    if SYMLINKS:
        (v / "Projects" / "Linked").symlink_to(outside)
    (v / "Elsewhere").mkdir()
    write(v / "Elsewhere" / ".vault-config.json", json.dumps({"project": "e"}))
    (v / "Projects" / "Empty").mkdir()
    make_workspace(v, "Unlisted")
    cases = {
        "a repo workspace": "Projects/RepoWs",
        "a workspace with no index row": "Projects/Unlisted",
        "a path outside Projects": "Elsewhere",
        "a missing folder": "Projects/Nope",
        "a symlink": "Projects/Linked",
        "a folder without a config": "Projects/Empty",
        "a nested workspace": "Projects/Mixed/Sub",
    }
    for label, arg in cases.items():
        if label == "a symlink" and not SYMLINKS:
            skip(f"refuses {label}")
            continue
        r = cli("split", "--workspace", arg, vault=v)
        lines = r.stderr.strip().splitlines()
        check(r.returncode == 1 and r.stdout == "" and len(lines) == 1 and lines[0].startswith("dev-workbook split:"),
              f"refuses {label}", f"{r.returncode} {r.stdout!r} {r.stderr!r}")
    idx = v / "Projects" / "WorkspaceIndex.md"
    idx.write_text(idx.read_text() + "| [[Projects/NoProject/Overview]] | Config without project |\n")
    make_workspace(v, "NoProject")
    write(v / "Projects" / "NoProject" / ".vault-config.json", json.dumps({"topics": {}}))
    r = cli("split", "--workspace", "Projects/NoProject", vault=v)
    lines = r.stderr.strip().splitlines()
    check(r.returncode == 1 and r.stdout == "" and len(lines) == 1 and lines[0].startswith("dev-workbook split: failed:")
          and str(v) not in r.stderr, "a config without `project` fails with one `failed:` line, exit 1", f"{r.returncode} {r.stderr!r}")
    r = cli("split", vault=v)
    check(r.returncode == 2 and r.stdout == "", "a missing --workspace is a usage error", f"{r.returncode} {r.stderr!r}")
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
