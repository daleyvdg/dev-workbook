#!/usr/bin/env python3
"""Tests for scripts/rename_note.py — renaming a vault note without breaking references.

    python3 tests/test-rename-note.py
"""

from __future__ import annotations

import atexit
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import rename_note as rn  # noqa: E402
from _platform import SYMLINKS, skip  # noqa: E402

_HOME = tempfile.mkdtemp(prefix="dev-workbook-home.")   # a private home: the vault lock file lives under it
os.environ["HOME"] = _HOME
atexit.register(shutil.rmtree, _HOME, True)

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


def git(v: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(v), *args], check=True, capture_output=True)


def build(root: Path, versioned: bool = True) -> Path:
    v = root / "vault"
    a = v / "Projects" / "Alpha"
    write(a / "Decisions" / "use-old-host.md",
          "---\ntype: decision\nstatus: superseded\nsuperseded_by: UseNewHost\n---\n\n# Use old host\n")
    write(a / "Decisions" / "UseNewHost.md",
          "---\ntype: decision\nstatus: active\nsupersedes: use-old-host\n---\n\n# Use new host\n")
    write(a / "Decisions" / "UseNewerHost.md",
          "---\ntype: decision\nstatus: active\nsupersedes: [use-old-host, other-thing]\n---\n\n# Newer\n")
    write(a / "Decisions" / "BlockList.md",
          "---\ntype: decision\nsupersedes:\n  - use-old-host\n  - use-old-host-two\n---\n\n# Block\n")
    write(a / "Log" / "2026-10-01.md",
          "# 2026-10-01\n\n- [[use-old-host]], [[use-old-host|the old one]], [[use-old-host#Why]]\n"
          "- [[Projects/Alpha/Decisions/use-old-host]] and [[Alpha/use-old-host]]\n"
          "- not this: [[use-old-host-two]] or [[Beta/use-old-host]]\n"
          "- forms: [[Use-Old-Host]] [[use-old-host.md|md]] [[Decisions/USE-OLD-HOST.MD]]\n"
          "| a | [[use-old-host\\|cell]] |\n")
    write(a / "Threads" / "shared-name.md", "# Alpha's shared\n")
    write(a / "Overview.md", "# Alpha\n\n- [[shared-name]]\n")
    write(v / "Projects" / "Beta" / "Threads" / "shared-name.md", "# Beta's shared\n")
    write(v / "Projects" / "Beta" / "Overview.md", "# Beta\n\n- [[shared-name]] and [[Alpha/Threads/shared-name]]\n")
    write(v / "Resources" / "Elsewhere.md", "See [[use-old-host]].\n")
    write(v / "Archived" / "old" / "Note.md", "History: [[use-old-host]].\n")
    if versioned:
        git(v, "init", "-q")
        git(v, "config", "user.email", "t@example.invalid")
        git(v, "config", "user.name", "T")
        git(v, "add", "-A")
        git(v, "commit", "-qm", "seed")
    return v


tmp = Path(tempfile.mkdtemp(prefix="dev-workbook-rn-tests."))
try:
    section("Every link form is rewritten")
    v = build(tmp / "a")
    links, files = rn.rename(v, "Projects/Alpha/Decisions/use-old-host.md",
                             "Projects/Alpha/Decisions/UseOldHost.md")
    log = (v / "Projects/Alpha/Log/2026-10-01.md").read_text()
    check("[[UseOldHost]]," in log, "bare link")
    check("[[UseOldHost|the old one]]" in log, "aliased link")
    check("[[UseOldHost#Why]]" in log, "heading link")
    check("[[UseOldHost\\|cell]]" in log, "escaped alias inside a table")
    check(log.split("- forms:")[0].count("[[UseOldHost]]") == 3,
          "path-qualified links to the note become bare", log)
    check("- forms: [[UseOldHost]] [[UseOldHost|md]] [[UseOldHost]]\n" in log,
          "case variants and a .md suffix are rewritten", log)
    check("[[use-old-host-two]]" in log, "a longer name sharing the prefix is untouched")
    check("[[Beta/use-old-host]]" in log, "a path into another workspace is untouched")
    check("[[UseOldHost]]" in (v / "Resources/Elsewhere.md").read_text(),
          "a unique name is rewritten outside the workspace too")
    check("[[use-old-host]]" in (v / "Archived/old/Note.md").read_text(), "Archived/ is never edited")

    section("Supersession frontmatter follows the rename")
    check("supersedes: UseOldHost" in (v / "Projects/Alpha/Decisions/UseNewHost.md").read_text(),
          "scalar supersedes:")
    newer = (v / "Projects/Alpha/Decisions/UseNewerHost.md").read_text()
    check("supersedes: [UseOldHost, other-thing]" in newer, "inline list supersedes:", newer)
    block = (v / "Projects/Alpha/Decisions/BlockList.md").read_text()
    check("  - UseOldHost\n  - use-old-host-two" in block, "block list, without touching a longer name", block)

    section("The file moves, through git in a versioned vault")
    check((v / "Projects/Alpha/Decisions/UseOldHost.md").is_file()
          and not (v / "Projects/Alpha/Decisions/use-old-host.md").exists(), "file renamed")
    st = subprocess.run(["git", "-C", str(v), "status", "--short"], capture_output=True, text=True).stdout
    check("R  Projects/Alpha/Decisions/use-old-host.md -> Projects/Alpha/Decisions/UseOldHost.md" in st,
          "staged as a git rename", st)

    section("A name shared with another workspace is rewritten only at home")
    rn.rename(v, "Projects/Alpha/Threads/shared-name.md", "Projects/Alpha/Threads/AlphaSharedName.md")
    check("[[AlphaSharedName]]" in (v / "Projects/Alpha/Overview.md").read_text(),
          "bare link inside the renamed note's workspace")
    beta = (v / "Projects/Beta/Overview.md").read_text()
    check("[[shared-name]]" in beta, "bare link in another workspace keeps meaning its own note", beta)
    check("[[AlphaSharedName]]" in beta, "path-qualified link from another workspace is rewritten", beta)

    section("A path-qualified link into another workspace's same-named folder is left alone")
    write(v / "Projects/Alpha/Log/2026-10-05.md", "# Alpha day\n")
    write(v / "Projects/Beta/Log/2026-10-05.md", "# Beta day\n")
    write(v / "Projects/Beta/ProgressLog.md", "- [[Log/2026-10-05]] and [[2026-10-05]]\n")
    write(v / "Projects/Alpha/ProgressLog.md", "- [[Log/2026-10-05]]\n")
    rn.rename(v, "Projects/Alpha/Log/2026-10-05.md", "Projects/Alpha/Log/2026-10-06.md")
    beta_log = (v / "Projects/Beta/ProgressLog.md").read_text()
    check(beta_log == "- [[Log/2026-10-05]] and [[2026-10-05]]\n",
          "Beta's [[Log/...]] still means Beta's own log", beta_log)
    check("[[2026-10-06]]" in (v / "Projects/Alpha/ProgressLog.md").read_text(),
          "Alpha's own link follows the rename, bare once the date is unique")
    rn.rename(v, "Projects/Alpha/Log/2026-10-06.md", "Projects/Alpha/Log/2026-10-05.md")
    check("[[Alpha/Log/2026-10-05]]" in (v / "Projects/Alpha/ProgressLog.md").read_text(),
          "a rename onto a shared name writes the shortest unique path")

    section("Moving between folders")
    rn.rename(v, "Projects/Alpha/Decisions/UseNewHost.md", "Projects/Alpha/Playbooks/NewHostPlaybook.md")
    check((v / "Projects/Alpha/Playbooks/NewHostPlaybook.md").is_file(), "target folder is created")
    check("superseded_by: NewHostPlaybook" in (v / "Projects/Alpha/Decisions/UseOldHost.md").read_text(),
          "superseded_by follows a move too")

    section("Refusals change nothing")
    before = {p: p.read_bytes() for p in v.rglob("*.md")}
    for old, new, why in [
        ("Projects/Alpha/Decisions/Nope.md", "Projects/Alpha/Decisions/X.md", "missing source"),
        ("Projects/Alpha/Decisions/UseOldHost.md", "Projects/Alpha/Decisions/UseNewerHost.md", "existing target"),
        ("Projects/Alpha/Decisions/UseOldHost.md", "Projects/Alpha/Decisions/UseOldHost.txt", "non-markdown target"),
    ]:
        try:
            rn.rename(v, old, new)
            check(False, f"{why}: refused")
        except ValueError:
            check(True, f"{why}: refused")
    check(before == {p: p.read_bytes() for p in v.rglob("*.md")}, "no file changed by a refused rename")

    section("Paths that leave the vault are refused")
    outside = tmp / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("key\n")
    if SYMLINKS:
        (v / "Projects/Alpha/Shared").symlink_to(outside)
    before = {p: p.read_bytes() for p in v.rglob("*.md")}
    for old_p, new_p, why in [
        ("Projects/Alpha/Decisions/UseOldHost.md", "../outside/Stolen.md", "a .. target"),
        ("Projects/Alpha/Decisions/UseOldHost.md", str(outside / "Abs.md"), "an absolute target"),
        ("Projects/Alpha/Decisions/UseOldHost.md", "Projects/Alpha/Shared/In.md", "a target through a symlink"),
        ("Projects/Alpha/Shared/secret.txt", "Resources/Pulled.md", "a source through a symlink"),
        ("../outside/secret.txt", "Resources/Pulled.md", "a .. source"),
        ("Projects/Alpha/Decisions/UseOldHost.md", ".git/Hidden.md", "a dot-directory target"),
    ]:
        if "symlink" in why and not SYMLINKS:
            skip(f"{why}: refused")
            continue
        try:
            rn.rename(v, old_p, new_p)
            check(False, f"{why}: refused")
        except ValueError:
            check(True, f"{why}: refused")
    check(before == {p: p.read_bytes() for p in v.rglob("*.md")} and sorted(x.name for x in outside.iterdir()) == ["secret.txt"],
          "nothing moved in or out, and no link rewritten")
    if SYMLINKS:
        (v / "Projects/Alpha/Shared").unlink()

    section("A failed move rewrites no link")
    write(v / "-n.md", "# dash\n")
    write(v / "Resources/LinksDash.md", "see [[-n]]\n")
    git(v, "add", "-A")
    git(v, "commit", "-qm", "dash")
    rn.rename(v, "-n.md", "Resources/Dashed.md")
    check((v / "Resources/Dashed.md").is_file() and "[[Dashed]]" in (v / "Resources/LinksDash.md").read_text(),
          "a note named like an option is moved by git mv --")
    write(v / "Resources/Blocker.md", "# b\n")
    import unittest.mock as um
    before = {p: p.read_bytes() for p in v.rglob("*.md")}
    real_run = rn.subprocess.run

    def failing_mv(cmd, *a, **k):
        if "mv" in cmd:
            return rn.subprocess.CompletedProcess(cmd, 1, "", "fatal: boom")
        return real_run(cmd, *a, **k)

    with um.patch.object(rn.subprocess, "run", side_effect=failing_mv):
        try:
            rn.rename(v, "Resources/Dashed.md", "Resources/Dashed2.md")
        except Exception:
            pass
    check(before == {p: p.read_bytes() for p in v.rglob("*.md")}, "a refused git mv leaves every link as it was")

    section("Dry run")
    before = {p: p.read_bytes() for p in v.rglob("*.md")}
    links, files = rn.rename(v, "Projects/Alpha/Decisions/UseOldHost.md",
                             "Projects/Alpha/Decisions/UseOriginalHost.md", dry_run=True)
    check(links > 0 and before == {p: p.read_bytes() for p in v.rglob("*.md")}
          and (v / "Projects/Alpha/Decisions/UseOldHost.md").exists(),
          "reports counts and writes nothing", f"{links} links")

    section("Unversioned vault")
    u = build(tmp / "u", versioned=False)
    rn.rename(u, "Projects/Alpha/Decisions/use-old-host.md", "Projects/Alpha/Decisions/UseOldHost.md")
    check((u / "Projects/Alpha/Decisions/UseOldHost.md").is_file()
          and "[[UseOldHost]]" in (u / "Resources/Elsewhere.md").read_text(),
          "plain move plus link rewrite without git")

    section("CLI")
    rc = rn.main(["--vault", str(u), "Projects/Alpha/Decisions/Missing.md", "Projects/Alpha/Decisions/X.md"])
    check(rc == 1, "a refused rename exits 1", str(rc))
    rc = rn.main(["--vault", str(tmp / "nowhere"), "a.md", "b.md"])
    check(rc == 2, "a missing vault exits 2", str(rc))
finally:
    shutil.rmtree(tmp, ignore_errors=True)

section("unmanaged folders are left alone")
u2 = build(Path(tempfile.mkdtemp(prefix="dev-workbook-rn-unmanaged.")))
write(u2 / "HouseStyles" / "Acme" / "PullRequest.md", "Template: [[use-old-host]]\n")
write(u2 / ".dev-workbook.json", '{"unmanaged": ["HouseStyles"]}')
git(u2, "add", "-A")
git(u2, "commit", "-qm", "unmanaged")
rc = rn.main(["--vault", str(u2), "Projects/Alpha/Decisions/use-old-host.md", "Projects/Alpha/Decisions/UseOldHost.md"])
check(rc == 0, "the rename itself succeeds", f"rc={rc}")
check((u2 / "HouseStyles" / "Acme" / "PullRequest.md").read_text() == "Template: [[use-old-host]]\n",
      "a link inside a folder listed as unmanaged is not rewritten")
check("[[UseOldHost]]" in (u2 / "Resources" / "Elsewhere.md").read_text(), "links elsewhere still are")

section("referrers: what still points at a note")
r_tmp = Path(tempfile.mkdtemp(prefix="dev-workbook-rn-refs."))
try:
    OLD = "Projects/Alpha/Decisions/use-old-host.md"
    v = build(r_tmp / "a")
    blocking, history = rn.referrers(v, OLD, conservative=False)
    check("Resources/Elsewhere.md" in blocking, "a bare link from a current note blocks", str(blocking))
    check("Projects/Alpha/Decisions/UseNewHost.md" in blocking
          and "Projects/Alpha/Decisions/UseNewerHost.md" in blocking
          and "Projects/Alpha/Decisions/BlockList.md" in blocking,
          "supersedes: scalar, inline and block list all block", str(blocking))
    check(history == ["Archived/old/Note.md", "Projects/Alpha/Log/2026-10-01.md"],
          "Log/ and Archived/ referrers are history, not blocking", str(history))
    check(blocking == sorted(blocking), "the lists are sorted")
    check(OLD not in blocking + history, "a note's own links to itself do not count")

    log_text = (v / "Projects/Alpha/Log/2026-10-01.md").read_text()
    for form in ("[[use-old-host|the old one]]", "[[Projects/Alpha/Decisions/use-old-host]]",
                 "[[use-old-host.md|md]]", "[[use-old-host\\|cell]]"):
        write(v / "Resources/Probe.md", f"x {form}\n")
        b, _h = rn.referrers(v, OLD)
        check("Resources/Probe.md" in b, f"link form {form} is found")
    write(v / "Resources/Probe.md", "x [[use-old-host-two]] [[Beta/use-old-host]]\n")
    check("Resources/Probe.md" not in rn.referrers(v, OLD)[0], "a longer name and another workspace's path are not")
    write(v / "Resources/Probe.md", "```\n[[use-old-host]]\n```\n")
    check("Resources/Probe.md" in rn.referrers(v, OLD)[0], "a link inside a code fence still counts")
    (v / "Resources/Probe.md").unlink()

    for hist in ("Projects/Alpha/ProgressLog.md", "TasksArchive.md"):
        write(v / hist, "- [[use-old-host]]\n")
        b, h = rn.referrers(v, OLD)
        check(hist in h and hist not in b, f"{hist} is history")
    write(v / "Projects/Alpha/Threads/ProgressLog.md", "[[use-old-host]]\n")
    check("Projects/Alpha/Threads/ProgressLog.md" in rn.referrers(v, OLD)[0],
          "a ProgressLog.md deeper than the workspace root is a current note")

    write(v / "HouseStyles/T.md", "[[use-old-host]]\n")
    write(v / ".dev-workbook.json", '{"unmanaged": ["HouseStyles"]}')
    write(v / ".hidden/H.md", "[[use-old-host]]\n")
    check(not any(x.startswith(("HouseStyles", ".hidden")) for x in sum(rn.referrers(v, OLD), [])),
          "unmanaged folders and dot-directories are not scanned")
    if SYMLINKS:
        (v / "Resources/Link.md").symlink_to(v / "Resources/Elsewhere.md")
        check("Resources/Link.md" not in sum(rn.referrers(v, OLD), []), "a symlinked note is not scanned")
    else:
        skip("a symlinked note is not scanned")

    section("referrers: an ambiguous link counts only when conservative")
    SH = "Projects/Alpha/Threads/shared-name.md"
    write(v / "Projects/Beta/Overview.md", "# Beta\n\n- [[shared-name]]\n")
    strict = rn.referrers(v, SH, conservative=False)
    loose = rn.referrers(v, SH, conservative=True)
    check("Projects/Beta/Overview.md" not in strict[0], "Beta's bare [[shared-name]] is not Alpha's note", str(strict))
    check("Projects/Beta/Overview.md" in loose[0], "but may mean it, so a conservative scan reports it", str(loose))
    check("Projects/Alpha/Overview.md" in strict[0] and "Projects/Alpha/Overview.md" in loose[0],
          "a link from inside the workspace counts either way")

    section("referrers: a note that is not UTF-8 fails closed")
    (v / "Resources/Bad.md").write_bytes(b"\xff\xfe not utf-8 [[use-old-host]]")
    try:
        rn.referrers(v, OLD)
        check(False, "non-UTF-8 note refused")
    except ValueError as exc:
        check("Resources/Bad.md" in str(exc), "non-UTF-8 note refused, naming the file", str(exc))
    (v / "Resources/Bad.md").unlink()

    section("referrers and rename: Unicode forms")
    import unicodedata
    nfd, nfc_ = unicodedata.normalize("NFD", "Café"), unicodedata.normalize("NFC", "Café")
    uv = r_tmp / "u"
    write(uv / f"Resources/{nfd}.md", "# cafe\n")
    write(uv / "Resources/Menu.md", f"See [[{nfc_}]].\n")
    write(uv / "Resources/Old.md", f"---\nsuperseded_by: {nfc_}\n---\n\n# Old\n")
    b, _h = rn.referrers(uv, f"Resources/{nfd}.md")
    check(b == ["Resources/Menu.md", "Resources/Old.md"],
          "a composed link and supersession value name a decomposed file", str(b))
    rn.rename(uv, f"Resources/{nfd}.md", "Resources/Cafe2.md")
    check("[[Cafe2]]" in (uv / "Resources/Menu.md").read_text()
          and "superseded_by: Cafe2" in (uv / "Resources/Old.md").read_text(),
          "and a rename rewrites both", (uv / "Resources/Menu.md").read_text())

    section("Links with whitespace inside the brackets")
    wv = r_tmp / "ws"
    write(wv / "Resources/Foo.md", "# foo\n")
    write(wv / "Resources/Ws.md", "A [[Foo ]], [[ Foo]], [[ Foo |x]], [[Foo \\|cell]], [[ Resources/Foo #h]], [[Foo]].\n")
    b, _h = rn.referrers(wv, "Resources/Foo.md")
    check(b == ["Resources/Ws.md"], "a link with a space after [[ or before ]] is found", str(b))
    rn.rename(wv, "Resources/Foo.md", "Resources/Bar.md")
    out = (wv / "Resources/Ws.md").read_text()
    check("Foo" not in out and out.count("[[Bar") == 6 and "|x]]" in out and "\\|cell]]" in out and "#h]]" in out,
          "a rename rewrites them, keeping the text around the link", out)

    section("referrers: supersedes: written with CRLF or another letter case")
    cv = r_tmp / "crlf"
    write(cv / "Resources/Foo.md", "# foo\n")
    (cv / "Resources").mkdir(exist_ok=True)
    (cv / "Resources/Crlf.md").write_bytes(b"---\r\nsupersedes: Foo\r\n---\r\n# crlf\r\n")
    (cv / "Resources/Case.md").write_bytes(b"---\nsupersedes: [other, FOO]\n---\n# case\n")
    b, _h = rn.referrers(cv, "Resources/Foo.md")
    check(b == ["Resources/Case.md", "Resources/Crlf.md"], "detection sees CRLF frontmatter and any letter case", str(b))
    mm = rn.Matcher(cv, "Resources/Foo.md")
    check(mm.supersedes_in("---\r\nsupersedes: Foo\r\n---\r\n# x\r\n") and mm.supersedes_in("---\nsupersedes: foo\n---\n"),
          "supersedes_in itself handles raw CRLF text and any letter case")
    rn.rename(cv, "Resources/Foo.md", "Resources/Baz.md")
    check((cv / "Resources/Case.md").read_text().count("FOO") == 1,
          "but a rename's rewrite is unchanged: a differently-cased name is left alone")

    section("Matcher.named_by: the index gives the same answers as a scan")
    mv = r_tmp / "named"
    for rel in ("A/x.md", "B/x.md", "A/B/x.md", "A/y.md", "Z.md", "Café/x.md", "a b/X Y.md"):
        write(mv / rel, "#\n")
    m = rn.Matcher(mv, "A/x.md")
    for target in ("x", "X", "A/x", "b/x", "A/B/x", "B/x", "y", "zz", "Z", "Café/x", "cafe\u0301/x", "x y", "a b/x y", "/x", ""):
        t = rn.nfc(target).lower()
        scan = [q for q in m.paths if q.lower() == t or q.lower().endswith("/" + t)]
        check(sorted(m.named_by(target)) == sorted(scan), f"named_by({target!r}) matches the scan", str(m.named_by(target)))
    check(m.shared is True and rn.Matcher(mv, "Z.md").shared is False, "shared still says whether another note has the name")

    section("notes(): unmanaged folder names compare without regard to letter case")
    uv2 = r_tmp / "um"
    write(uv2 / "HouseStyles/T.md", "# t\n")
    write(uv2 / "Resources/R.md", "# r\n")
    real_unmanaged = rn.vault_settings.unmanaged
    try:
        rn.vault_settings.unmanaged = lambda _v: ("housestyles",)
        names = sorted(r.as_posix() for _p, r in rn.notes(uv2))
    finally:
        rn.vault_settings.unmanaged = real_unmanaged
    check(names == ["Resources/R.md"], "a folder spelled differently from the setting is still skipped", str(names))

    section("main: an OS or subprocess failure is a one-line refusal")
    ev = build(r_tmp / "oserr")
    run = subprocess.run([sys.executable, str(Path(rn.__file__)), "--vault", str(ev), OLD, OLD.replace("use-old-host", "x")],
                         capture_output=True, text=True, env={**os.environ, "PATH": ""})
    check(run.returncode == 1 and run.stderr.startswith("rename_note: ") and run.stderr.count("\n") == 1
          and "Traceback" not in run.stderr, "no git on PATH: exit 1, one line, no traceback", run.stderr)

    section("a note typed in another Unicode form than on disk")
    sv = r_tmp / "self"
    write(sv / f"Resources/{nfd}.md", f"# cafe\n\nSee [[{nfc_}#Notes]].\n")
    # Only a normalisation-insensitive filesystem (macOS) opens the note by the other spelling;
    # elsewhere the two spellings are two different files and there is nothing to test.
    if (sv / f"Resources/{nfc_}.md").exists():
        check(rn.referrers(sv, f"Resources/{nfc_}.md") == ([], []), "its own link does not block its delete")
        rn.rename(sv, f"Resources/{nfc_}.md", "Resources/Bistro.md")
        left = sorted(p.name for p in (sv / "Resources").iterdir())
        check(left == ["Bistro.md"] and "[[Bistro#Notes]]" in (sv / "Resources/Bistro.md").read_text(),
              "a rename rewrites its self-link at the new path and leaves no copy behind", str(left))
    else:
        print("  skip a normalisation-sensitive filesystem has no second spelling to open the note by")

    section("a rename that fails after the move says so")
    fv = r_tmp / "fail"
    write(fv / "Resources/Gone.md", "# gone\n")
    write(fv / "Resources/A.md", "[[Gone]]\n")
    write(fv / "Resources/B.md", "[[Gone]]\n")
    real_write, calls = rn.write_atomic, []

    def flaky(path, text):
        calls.append(path)
        if len(calls) == 2:
            raise PermissionError("denied")
        real_write(path, text)

    rn.write_atomic = flaky
    try:
        rn.rename(fv, "Resources/Gone.md", "Resources/Here.md")
        check(False, "a partial rename raises")
    except ValueError as exc:
        check("stopped after 1 of 2" in str(exc) and "still link to the old name" in str(exc)
              and (fv / "Resources/Here.md").is_file(),
              "a partial rename names the move and how far the rewrite got", str(exc))
    finally:
        rn.write_atomic = real_write

    section("referrers: parity with a rename")
    for name in ("use-old-host", "shared-name"):
        src = {"use-old-host": OLD, "shared-name": SH}[name]
        pv = build(r_tmp / ("p-" + name))
        pb, ph = rn.referrers(pv, src, conservative=False)
        expected = {x for x in pb + ph if not x.startswith("Archived/")}
        snap = {p.relative_to(pv).as_posix(): p.read_bytes() for p in pv.rglob("*.md")}
        _links, files = rn.rename(pv, src, src.replace(name, "Renamed"), dry_run=True)
        rn.rename(pv, src, src.replace(name, "Renamed"))
        changed = {k for k, val in snap.items() if k != src and (pv / k).read_bytes() != val}
        check(changed == expected and files == len(expected),
              f"{name}: the files a rename changes are the non-Archived referrers",
              f"changed={sorted(changed)} expected={sorted(expected)} dry={files}")
finally:
    shutil.rmtree(r_tmp, ignore_errors=True)

print()
if not FAIL:
    print(f"\033[32m{PASS} passed\033[0m")
    sys.exit(0)
print(f"\033[31m{len(FAIL)} failed\033[0m, {PASS} passed")
for n in FAIL:
    print(f"  - {n}")
sys.exit(1)
