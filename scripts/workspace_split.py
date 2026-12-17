#!/usr/bin/env python3
"""Find groups of notes in one topic workspace that could be split off, and print one JSON object.
Writes nothing to the vault.

    workspace_split.py [--vault PATH] --workspace Projects/<Name>

A topic workspace grows by chat, so unrelated subjects pile into one. Topic workspaces have no
topics map, so the [[wikilinks]] between notes are the only grouping signal. This reads the links
between the workspace's own notes as a graph, runs label propagation over it 50 times, keeps the
edges whose two ends land in the same group in at least 90% of the runs, and reports each connected
set of kept edges that is a small, tightly linked group as a candidate for a new workspace.

Nodes are the workspace's notes except its structural root files, logs, notes of an index type and
generated notes, and a note whose path has control, separator or invisible characters or a backslash
(counted as `skipped`: the app's tools cannot pass such a path on). An edge is a wikilink in a note's prose (code and HTML comments removed)
that names exactly one other node, resolved by path suffix as the vault's other link checks do. A
link that adds no edge is counted under `dropped`, so an empty result can be explained; a link to an
attachment (a name with a file suffix that names no note) is not a note link and is not counted.
A note's links to itself add nothing and are not counted, and a note that links to the same note
several times is counted once, as its edge is.

The runs stop early, and `runs` says how many ran, when another one would take the whole call past
BUDGET seconds.

It refuses, with a one-line reason on stderr and exit 1, a --workspace outside Projects/, one that is
missing or not a workspace, a symlink, one that is not a row under the index's `## Topic workspaces`.

Everything in the result comes from synced notes, so titles are cut to one line with control
characters removed.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "hooks"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import vault_maintain as vm  # noqa: E402
import workspace_scan as ws_scan  # noqa: E402
from dev_workbook_paths import resolve_vault  # noqa: E402

RUNS = 50                 # label-propagation runs
SWEEPS = 100              # most sweeps in one run
THRESHOLD = 0.9           # an edge is kept when its ends share a label in this share of the runs
MIN_SIZE = 3              # fewest notes in a candidate
MAX_SHARE = 0.5           # a candidate holds at most this share of the nodes
MIN_COHESION = 0.8
MIN_WEAK_COHESION = 0.6   # below MIN_COHESION but this high: reported as `weaker`, a less clear-cut split
UNLINKED_SHOWN = 10
BUDGET = 90.0             # seconds for the runs, under the app's 120 s timeout for a CLI call
CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f]")
COMMENT = re.compile(r"<!--.*?-->", re.S)
NOTE_SUFFIXES = (".md", vm.DRAWING_SUFFIX)
TITLE_CAP = 200


class Refusal(ws_scan.Refusal):
    """The split will not run, and says why in one line."""


def nfc(s: str) -> str:
    return ws_scan.nfc(s)


# --- which workspace ---------------------------------------------------------------------------

def check_topic(vault: Path, arg: str) -> Path:
    """The topic workspace folder `arg` names, or a Refusal."""
    ws = ws_scan.check_workspace(vault, arg)
    projects = ws_scan.projects_dir(vault)
    rows = {ws_scan.folded(r.workspace.split("/", 1)[1]) for r in ws_scan.topic_rows(vault)}
    if ws_scan.folded(ws.relative_to(projects).as_posix()) not in rows:
        raise Refusal(f"{arg!r} is not a topic workspace: it has no row under `## Topic workspaces` in "
                      "Projects/WorkspaceIndex.md, and only a topic workspace can be split")
    return ws


# --- the graph ---------------------------------------------------------------------------------

def suffix_index(paths: list[str]) -> dict[str, list[str]]:
    """Each trailing part of every note path (folded, no `.md`) -> the notes it names. A link
    target names the notes whose path equals it or ends with `/` + it."""
    index: dict[str, list[str]] = {}
    for p in paths:
        parts = ws_scan.folded(p).split("/")
        for i in range(len(parts)):
            index.setdefault("/".join(parts[i:]), []).append(p)
    return index


def through_link(vault: Path, rels: list[str]) -> set[str]:
    """The vault-relative paths among `rels` that sit under a symlinked folder: rglob follows those,
    so their notes would be listed twice and every link to them would look ambiguous."""
    seen: dict[str, bool] = {}

    def linked(d: str) -> bool:
        if not d:
            return False
        if d not in seen:
            seen[d] = linked(d.rpartition("/")[0]) or (vault / d).is_symlink()
        return seen[d]

    return {r for r in rels if linked(r.rpartition("/")[0])}


def targets(text: str) -> list[tuple[str, bool]]:
    """(target, maybe a file) for each wikilink in prose. Like `vault_maintain.link_targets`, but a
    target with a short dotted suffix (`[[Release 2.1]]`) is kept, since it may name a note; whether
    it does is settled by resolving it, for embeds (`![[Release 2.1]]`) as for links: one that names
    no note is an attachment and is not counted."""
    found = []
    for _embed, inner in vm.WIKILINK.findall(COMMENT.sub("", text)):
        target = re.split(r"\\?\||#", inner, maxsplit=1)[0].strip()
        if not target:
            continue
        suffix = Path(target).suffix.lower()
        is_file = bool(suffix) and suffix not in NOTE_SUFFIXES
        found.append((target[:-3] if target.lower().endswith(".md") else target, is_file))
    return found


def unpassable(rel: str) -> bool:
    """A path the app's tools cannot be handed as it is: control, separator or invisible characters
    (what `one_line` blanks out, which is how the scan decides it too), or a backslash, which the
    app's `note_path` reads as a folder separator."""
    return bool(CONTROL.search(rel)) or vm.one_line(rel) != rel or "\\" in rel


def is_node(n: vm.Note, ws: Path, cfg: vm.Config) -> bool:
    rel = n.path.relative_to(ws)
    if len(rel.parts) == 1 and (n.name in vm.ROOT_FILES or n.name in vm.LEGACY_ROOT
                                or n.path.name in cfg.root_notes):
        return False
    logs = {ws_scan.folded(cfg.folders.get("log", "Log")), ws_scan.folded("Log")}
    if n.doctype == "log" or any(ws_scan.folded(part) in logs for part in rel.parts[:-1]):
        return False
    if n.doctype in cfg.index_types:
        return False
    return vm.GENERATED_MARKER not in n.body


def build(vault: Path, ws: Path) -> dict:
    """The workspace's nodes and edges, and what was left out."""
    ws_rel = ws.relative_to(vault).as_posix()
    cfg = vm.Config.load(ws / ".vault-config.json")
    nested = [w.relative_to(vault).as_posix() + "/" for w in vm.find_workspaces(vault)
              if w != ws and w.is_relative_to(ws)]
    notes = [n for n in vm.collect(ws, cfg)
             if not any(n.path.relative_to(vault).as_posix().startswith(w) for w in nested)]
    linked = through_link(vault, [n.path.relative_to(vault).as_posix() for n in notes])
    notes = [n for n in notes if n.path.relative_to(vault).as_posix() not in linked]
    nodes = [n for n in notes if is_node(n, ws, cfg)]
    skipped = [n for n in nodes if unpassable(n.path.relative_to(vault).as_posix())]
    nodes = [n for n in nodes if n not in skipped]
    by_path = {n.path.relative_to(vault).with_suffix("").as_posix(): n for n in nodes}
    names = vm.VaultNames.scan(vault)
    every = sorted(names.paths)
    hidden = through_link(vault, every)
    index = suffix_index([p for p in every if p not in hidden])
    unmanaged = {ws_scan.folded(p) for p in names.unmanaged_paths}
    mine = ws_rel + "/"

    edges: set[tuple[str, str]] = set()
    dropped = {"excluded": 0, "other_workspace": 0, "ambiguous": 0, "broken": 0}
    outside: Counter = Counter()
    for src, n in by_path.items():
        seen: set[str] = set()                              # one count per note it names, as edges are
        for target, is_file in targets(vm.strip_code(n.body)):
            key = ws_scan.folded(target.strip("/"))
            hits = index.get(key, [])
            named = hits[0] if len(hits) == 1 else key
            if named in seen:
                continue
            seen.add(named)
            if len(hits) > 1:
                dropped["ambiguous"] += 1
            elif not hits and key in unmanaged:
                dropped["other_workspace"] += 1
                outside[src] += 1
            elif not hits and is_file:
                continue                                    # an attachment, not a note link
            elif not hits:
                dropped["broken"] += 1
            elif hits[0] in by_path:
                if hits[0] != src:
                    edges.add((min(src, hits[0]), max(src, hits[0])))
            elif hits[0].startswith(mine) and not any(hits[0].startswith(w) for w in nested):
                dropped["excluded"] += 1
            else:
                dropped["other_workspace"] += 1
                outside[src] += 1
    return {"workspace": ws_rel, "nodes": by_path, "edges": edges, "dropped": dropped, "outside": outside,
            "skipped": len(skipped)}


# --- consensus ---------------------------------------------------------------------------------

def propagate(adj: list[list[int]], seed: int) -> tuple[list[int], bool]:
    """One run of asynchronous label propagation: (a label per node, whether it settled)."""
    rng = random.Random(seed)
    label = list(range(len(adj)))
    for _ in range(SWEEPS):
        order = list(range(len(adj)))
        rng.shuffle(order)
        changed = False
        for v in order:
            if not adj[v]:
                continue
            counts = Counter(label[u] for u in adj[v])
            top = max(counts.values())
            tied = sorted(k for k, c in counts.items() if c == top)
            if label[v] in tied:
                continue
            label[v] = tied[0] if len(tied) == 1 else tied[rng.randrange(len(tied))]
            changed = True
        if not changed:
            return label, True
    return label, False


def consensus(size: int, edges: list[tuple[int, int]],
              deadline: float | None = None) -> tuple[list[list[int]], int, int]:
    """The groups (connected sets of consensus edges, each sorted, ordered by first member), how
    many runs hit the sweep cap, and how many runs ran: fewer than RUNS when another run, as long
    as the longest so far, would pass `deadline` (by default BUDGET seconds from now)."""
    adj: list[list[int]] = [[] for _ in range(size)]
    for a, b in edges:
        adj[a].append(b)
        adj[b].append(a)
    agree = [0] * len(edges)
    unconverged = runs = 0
    if deadline is None:
        deadline = time.monotonic() + BUDGET
    longest = 0.0
    for seed in range(RUNS):
        started = time.monotonic()
        if seed and started + longest > deadline:
            break
        runs += 1
        label, settled = propagate(adj, seed)
        longest = max(longest, time.monotonic() - started)
        unconverged += not settled
        for i, (a, b) in enumerate(edges):
            agree[i] += label[a] == label[b]
    parent = list(range(size))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for (a, b), n in zip(edges, agree):
        if n >= THRESHOLD * runs - 1e-9:
            ra, rb = find(a), find(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    groups: dict[int, list[int]] = {}
    for v in range(size):
        groups.setdefault(find(v), []).append(v)
    return [groups[k] for k in sorted(groups)], unconverged, runs


# --- the result --------------------------------------------------------------------------------

def split(vault: Path, workspace: str) -> dict:
    deadline = time.monotonic() + BUDGET                  # the whole call, reading the vault included
    ws = check_topic(vault, workspace)
    g = build(vault, ws)
    ws_rel = g["workspace"]
    paths = sorted(g["nodes"], key=lambda p: (nfc(p), p))         # the order every run starts from
    pos = {p: i for i, p in enumerate(paths)}
    edges = sorted((min(pos[a], pos[b]), max(pos[a], pos[b])) for a, b in g["edges"])
    groups, unconverged, runs = consensus(len(paths), edges, deadline)
    degree = Counter(v for e in edges for v in e)
    group_of = {v: i for i, members in enumerate(groups) for v in members}
    internal_of: Counter = Counter()
    external_of: Counter = Counter()
    for a, b in edges:
        if group_of[a] == group_of[b]:
            internal_of[group_of[a]] += 1
        else:
            external_of[group_of[a]] += 1
            external_of[group_of[b]] += 1
    everyone = frozenset(range(len(paths)))
    index_of = {frozenset(m): i for i, m in enumerate(groups)}

    def score(i: int) -> float:
        total = internal_of[i] + external_of[i]
        return internal_of[i] / total if total else 0.0

    candidates, weaker = [], []
    for i, members in enumerate(groups):
        if len(members) < MIN_SIZE or len(members) > MAX_SHARE * len(paths):
            continue
        cohesion = score(i)
        # Two halves that are each other's complement are one split: report the more cohesive
        # half (on a tie, the one holding the first note), not mirror images.
        other = index_of.get(everyone - set(members)) if 2 * len(members) == len(paths) else None
        if other is not None and (score(other), 0 in groups[other]) > (cohesion, 0 in members):
            continue
        internal, external = internal_of[i], external_of[i]
        if cohesion < MIN_WEAK_COHESION:
            continue
        rows = []
        for v in members:
            n = g["nodes"][paths[v]]
            title = n.meta.get("title")
            rows.append({"path": paths[v] + ".md",
                         "to": n.path.relative_to(ws).as_posix(),
                         "title": vm.one_line(title if isinstance(title, str) and title.strip() else n.name,
                                              TITLE_CAP),
                         "type": vm.one_line(n.doctype, 60)})
        group = {"notes": rows, "internal_links": internal, "external_links": external,
                 "outside_links": sum(g["outside"][paths[v]] for v in members),
                 # Rounded down, so a group under a bar never shows the bar's value.
                 "cohesion": math.floor(cohesion * 100 + 1e-9) / 100, "_key": cohesion}
        (candidates if cohesion >= MIN_COHESION else weaker).append(group)
    for found in (candidates, weaker):
        found.sort(key=lambda c: (-len(c["notes"]), -c["_key"], nfc(c["notes"][0]["path"])))
        for c in found:
            del c["_key"]
    lonely = [p for p in paths if degree[pos[p]] == 0]
    return {"workspace": vm.one_line(ws_rel), "notes": len(paths), "links": len(edges), "runs": runs,
            "threshold": THRESHOLD, "unconverged_runs": unconverged, "candidates": candidates,
            "weaker": weaker,
            "unlinked": {"count": len(lonely), "paths": [p + ".md" for p in lonely[:UNLINKED_SHOWN]]},
            "dropped": g["dropped"], "skipped": g["skipped"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--vault")
    ap.add_argument("--workspace", required=True)
    a = ap.parse_args(argv)
    raw = resolve_vault(a.vault)
    if raw is None or not Path(raw).is_dir():
        print("dev-workbook split: no vault found: pass --vault, or set DEVWB_VAULT or ~/.config/dev-workbook/vault",
              file=sys.stderr)
        return 2
    vault = Path(raw).resolve()
    try:
        result = split(vault, a.workspace)
    except ws_scan.Refusal as exc:
        print(f"dev-workbook split: {vm.one_line(exc, 300)}", file=sys.stderr)
        return 1
    except Exception as exc:                           # noqa: BLE001 - one line, never a traceback
        text = f"{type(exc).__name__}: {exc}"
        for spelling in sorted({str(vault), str(raw)}, key=len, reverse=True):
            text = text.replace(spelling + "/", "").replace(spelling, "<vault>")
        print(f"dev-workbook split: failed: {vm.one_line(text, 300)}", file=sys.stderr)
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
