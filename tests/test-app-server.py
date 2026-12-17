#!/usr/bin/env python3
"""Tests for app/server.py — the MCP server that brings dev-workbook to the Claude desktop app.

Each case starts the server as Claude Desktop does — a child process speaking newline-delimited
JSON-RPC on stdin/stdout — against a temp vault, with HOME, XDG_* and DEVWB_VAULT controlled so the
real machine never leaks in. DEVWB_TEST_PYTHON picks the interpreter (Desktop runs the system
python3, 3.9 on macOS). Run directly:

    python3 tests/test-app-server.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from _platform import SYMLINKS, WINDOWS, skip  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SERVER = ROOT / "app" / "server.py"
PY = os.environ.get("DEVWB_TEST_PYTHON") or sys.executable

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
            print(f"       {detail[:600]}")


def section(title: str) -> None:
    print(f"\n\033[1m{title}\033[0m")


TMP = Path(tempfile.mkdtemp(prefix="dev-workbook-app."))
HOME = TMP / "home"
HOME.mkdir()
BASE_ENV = {k: v for k, v in os.environ.items()
            if k not in ("DEVWB_VAULT", "OBSIDIAN_VAULT", "CODE_ROOT", "CLAUDE_JOB_DIR", "CLAUDE_PLUGIN_ROOT")}
BASE_ENV.update(HOME=str(HOME), XDG_CONFIG_HOME=str(TMP / "xdg"), XDG_STATE_HOME=str(TMP / "state"),
                GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")


def req(mid: int | None, method: str, params: dict | None = None) -> dict:
    msg: dict = {"jsonrpc": "2.0", "method": method}
    if mid is not None:
        msg["id"] = mid
    if params is not None:
        msg["params"] = params
    return msg


def call(mid: int, tool: str, **args: object) -> dict:
    return req(mid, "tools/call", {"name": tool, "arguments": args})


INIT = req(0, "initialize", {"protocolVersion": "2025-11-25", "clientInfo": {"name": "test", "version": "0"}})


def session(msgs: list[dict], env: dict | None = None, timeout: float = 60) -> dict:
    """Run one server over a whole conversation; return {id: response} (and '_stderr')."""
    proc = subprocess.run([PY, str(SERVER)], input="".join(json.dumps(m) + "\n" for m in msgs),
                          capture_output=True, text=True, env={**BASE_ENV, **(env or {})}, timeout=timeout)
    out: dict = {"_stderr": proc.stderr, "_rc": proc.returncode}
    for line in proc.stdout.splitlines():
        msg = json.loads(line)
        out[msg.get("id")] = msg
    return out


def text(resp: dict) -> str:
    return resp["result"]["content"][0]["text"]


def payload(resp: dict) -> dict:
    return json.loads(text(resp))


# ---------------------------------------------------------------- protocol

section("protocol")
r = session([INIT, req(None, "notifications/initialized"), req(1, "tools/list"), req(2, "ping"),
             req(3, "no/such"), call(4, "no_such_tool")])
init = r[0]["result"]
check(init["protocolVersion"] == "2025-11-25", "initialize echoes the client's protocol version", str(init))
check(init["serverInfo"]["name"] == "dev-workbook" and init["serverInfo"]["version"]
      == json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text())["version"],
      "serverInfo names dev-workbook at the plugin's version", str(init["serverInfo"]))
check("tools" in init["capabilities"] and "guide" in init.get("instructions", ""),
      "it offers tools, and its instructions name the guide tool")
tools = {t["name"]: t for t in r[1]["result"]["tools"]}
check("guide" in tools and all(t["description"] and t["inputSchema"]["type"] == "object" for t in tools.values()),
      "tools/list describes every tool with an object schema", str(list(tools)))
check("/log-work" in init.get("instructions", "") and "log progress" not in init.get("instructions", ""),
      "its instructions log a session only on /log-work", init.get("instructions", ""))
check("/log-work" in tools["closeout"]["description"] and "log progress" not in tools["closeout"]["description"],
      "the closeout tool is called only on /log-work", tools["closeout"]["description"])
check(r[2]["result"] == {}, "ping answers")
check(r[3]["error"]["code"] == -32601, "an unknown method is a JSON-RPC error", str(r[3]))
check(r[4]["result"]["isError"] is True and "no_such_tool" in text(r[4]), "an unknown tool is a tool error")
check(None not in r, "notifications get no reply")

proc = subprocess.run([PY, str(SERVER)], input="{bad json\n" + json.dumps(req(1, "ping")) + "\n",
                      capture_output=True, text=True, env=BASE_ENV, timeout=30)
check('"id": 1' in proc.stdout and proc.returncode == 0, "a malformed line is skipped, never a crash", proc.stderr)

# ---------------------------------------------------------------- guide

section("guide")
r = session([INIT, call(1, "guide", path="manage-project-workspaces/SKILL.md"),
             call(2, "guide", path="manage-project-workspaces/reference/closeout.md", section="When to log"),
             call(3, "guide", path="../README.md"), call(4, "guide", path="nope/SKILL.md"),
             call(5, "guide")])
check(text(r[1]).startswith("---") and "Managing project workspaces" in text(r[1]), "guide returns a skill file")
check(text(r[2]).startswith("## When to log progress") and "## Step 4" not in text(r[2]),
      "guide returns one ## section", text(r[2])[:200])
check(r[3]["result"]["isError"] and r[4]["result"]["isError"], "guide refuses paths outside skills/ and missing files")
check("manage-project-workspaces/SKILL.md" in text(r[5]), "guide with no path lists what it can serve", text(r[5])[:300])
app_ref = (ROOT / "skills" / "manage-project-workspaces" / "reference" / "app-surface.md").read_text()
check(text(r[5]).startswith(app_ref), "guide with no path opens with the app-surface reference", text(r[5])[:200])
for tool in ("list_workspaces", "workspace_brief", "read_note", "write_note", "closeout", "guide"):
    check(f"`{tool}`" in app_ref, f"the app-surface reference maps a skill step onto {tool}")
check(all(t in tools for t in ("list_workspaces", "workspace_brief", "read_note", "write_note", "closeout")),
      "every tool the reference names exists")

# ---------------------------------------------------------------- vaults

OVERVIEW = """---
type: overview
status: active
---

# Alpha

**Current focus:** ship the thing.

## Next up

- ALPHA-1 — [[Alpha1]] in review

## What this is

A test workspace.
"""


def make_vault(name: str) -> Path:
    v = TMP / name
    ws = v / "Projects" / "Alpha"
    (ws / "Log").mkdir(parents=True)
    (v / "Projects" / ".dev-workbook-version").write_text("3.8.0\n")
    (v / "Projects" / "WorkspaceIndex.md").write_text(
        "# Project Workspaces\n\n| Repo path | Workspace |\n|---|---|\n"
        "| alpha | [[Alpha/Overview]] |\n| `beta/x` | [[Projects/Beta/Overview\\|Beta]] |\n"
        "| _(none yet)_ | [[Gamma/Overview]] |\n")
    (ws / ".vault-config.json").write_text("{}")
    (ws / "Overview.md").write_text(OVERVIEW)
    (ws / "ProgressLog.md").write_text("# Progress log\n\n- **[[Alpha/Log/2026-11-20|2026-11-20]]** — newest\n")
    (ws / "Log" / "2026-11-20.md").write_text("---\ntype: log\ndate: 2026-11-20\n---\n\n# 2026-11-20\n\n- **Did:** newest work\n")
    (v / "Resources").mkdir()
    (v / "Resources" / "Note.md").write_bytes(b"# Note\n\nbody\n")     # bytes: Windows text mode would write \r\n
    return v


def vault_env(v: Path) -> dict:
    return {"DEVWB_VAULT": str(v)}


# ---------------------------------------------------------------- read tools

section("read tools")
v = make_vault("read")
(v / "secret.txt").write_text("x")
if SYMLINKS:
    (v / "Resources" / "Link.md").symlink_to(v / "Resources" / "Note.md")
(TMP / "outside.md").write_text("outside")
r = session([INIT, call(1, "list_workspaces"), call(2, "workspace_brief", workspace="Projects/Alpha"),
             call(3, "read_note", path="Resources/Note.md"), call(4, "read_note", path="Resources/Note.md"),
             call(5, "read_note", path="Resources/Link.md"), call(6, "read_note", path="../outside.md"),
             call(7, "read_note", path="secret.txt"), call(8, "read_note", path="/etc/hosts.md"),
             call(9, "workspace_brief", workspace="Projects/Nope"), call(10, "read_note", path="Resources/Gone.md")],
            env=vault_env(v))
ws = payload(r[1])
rows = {w["workspace"]: w for w in ws["workspaces"]}
check(set(rows) == {"Projects/Alpha", "Projects/Beta"}, "list_workspaces lists the index rows, not placeholders", str(ws))
check(rows["Projects/Alpha"]["repo"] == "alpha" and rows["Projects/Alpha"]["status"] == "active"
      and rows["Projects/Beta"]["status"] is None, "each row has its repo path and the Overview's status", str(rows))
check(ws["server_version"] and ws["vault"] == str(v), "it reports the server version and the vault")
brief = text(r[2])
check("ship the thing" in brief and "ALPHA-1" in brief and "newest work" in brief,
      "workspace_brief returns the brief: focus, Next up, latest log", brief[:400])
n = payload(r[3])
check(n["text"] == "# Note\n\nbody\n" and len(n["version"]) == 64 and n["version"] == payload(r[4])["version"],
      "read_note returns the text and a stable version", str(n))
if SYMLINKS:
    check(all(r[i]["result"]["isError"] for i in (5, 6, 7, 8)),
          "read_note refuses a symlink, an escaping path, a non-.md file and an absolute path")
else:
    skip("read_note refuses a symlink, an escaping path, a non-.md file and an absolute path")
    check(all(r[i]["result"]["isError"] for i in (6, 7, 8)),
          "read_note refuses an escaping path, a non-.md file and an absolute path")
check(r[9]["result"]["isError"] and r[10]["result"]["isError"], "a missing workspace or note is a tool error")
r = session([INIT, call(1, "list_workspaces")], env={"DEVWB_VAULT": str(TMP / "no-such-vault")})
check(r[1]["result"]["isError"] and "not available here" in text(r[1]), "no vault: every tool says it is not available here",
      text(r[1]))

# ---------------------------------------------------------------- write tools

section("write_note")
v = make_vault("write")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
(v / ".dev-workbook.json").write_text('{"unmanaged": ["HouseStyles"]}')
(v / "HouseStyles").mkdir()
if SYMLINKS:
    (v / "Resources" / "Linked.md").symlink_to(TMP / "outside.md")
note = v / "Projects" / "Alpha" / "Overview.md"
old = payload(session([INIT, call(1, "read_note", path="Projects/Alpha/Overview.md")], env=vault_env(v))[1])["version"]
r = session([INIT,
             call(1, "write_note", path="Resources/Idea.md", content="# Idea\n", version=None),
             call(2, "write_note", path="Resources/Idea.md", content="# Again\n", version=None),
             call(3, "write_note", path="Projects/Alpha/Overview.md", content=OVERVIEW.replace("ship the thing", "ship it"), version=old),
             call(4, "write_note", path="Projects/Alpha/Overview.md", content="# stale\n", version=old),
             call(5, "write_note", path="Projects/Alpha/topicindex.md", content="x", version=None),
             call(6, "write_note", path="Projects/Alpha/Log/2026-12-01.md", content="x", version=None),
             call(7, "write_note", path="Projects/Alpha/ProgressLog.md", content="x", version=None),
             call(8, "write_note", path="TasksArchive.md", content="x", version=None),
             call(9, "write_note", path="HouseStyles/Style.md", content="x", version=None),
             call(10, "write_note", path="Elsewhere/Note.md", content="x", version=None),
             call(11, "write_note", path="Resources/Linked.md", content="x", version=None),
             call(12, "write_note", path=".git/config.md", content="x", version=None),
             call(13, "write_note", path="Resources/Idea.md", content="x"),
             call(14, "write_note", path="Resources/Idea.md", content=7, version=None),
             call(15, "write_note", path="Resources/Log/Captain.md", content="# Captain's log\n", version=None)],
            env=vault_env(v))
w = payload(r[1])
check(w["created"] is True and (v / "Resources" / "Idea.md").read_text() == "# Idea\n" and len(w["version"]) == 64,
      "version null creates a note and returns its new version", str(w))
check(r[2]["result"]["isError"] and "exists" in text(r[2]) and (v / "Resources" / "Idea.md").read_text() == "# Idea\n",
      "a create over an existing note is refused")
check(not r[3]["result"]["isError"] and "ship it" in note.read_text() and payload(r[3])["created"] is False,
      "a matching version replaces the note", text(r[3]))
check(r[4]["result"]["isError"] and "changed since" in text(r[4]) and "ship it" in note.read_text(),
      "a stale version is refused and the note kept", text(r[4]))
for i, what in ((5, "a generated index, in any case"), (6, "a log note (closeout owns it)"),
                (7, "ProgressLog.md"), (8, "TasksArchive.md"), (9, "an unmanaged folder"),
                (10, "a folder the session-end commit doesn't publish"), (11, "a symlink"), (12, ".git"),
                (13, "a missing version (it must be given, null to create)"), (14, "non-string content")):
    if i == 11 and not SYMLINKS:        # no link was made: call 11 just creates Resources/Linked.md
        skip(f"refused: {what}")
        continue
    check(r[i]["result"]["isError"], f"refused: {what}", text(r[i]))
check(not r[15]["result"]["isError"], "a Log folder outside a workspace is an ordinary folder", text(r[15]))
check(not (v / "Elsewhere").exists() and not list(v.rglob(".devwb-*")), "a refusal writes nothing, and no temp file is left")

v = make_vault("newer")
(v / "Projects" / ".dev-workbook-version").write_text("99.0.0\n")
r = session([INIT, call(1, "write_note", path="Resources/N.md", content="x", version=None)], env=vault_env(v))
check(r[1]["result"]["isError"] and "99.0.0" in text(r[1]) and not (v / "Resources" / "N.md").exists(),
      "a vault claimed by a newer plugin refuses writes", text(r[1]))
v = TMP / "unconsented"                     # someone's own notes, never set up for dev-workbook
(v / "Notes").mkdir(parents=True)
(v / "Notes" / "Mine.md").write_text("# mine\n")
r = session([INIT, call(1, "write_note", path="Resources/N.md", content="x", version=None)], env=vault_env(v))
check(r[1]["result"]["isError"] and not (v / "Resources" / "N.md").exists(),
      "a vault never set up for dev-workbook refuses writes", text(r[1]))

section("closeout")
v = make_vault("closeout")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
req_ok = {"date": "2026-12-01", "headline": "Built the app server", "did": ["wrote tools"], "archive": "app server built"}
r = session([INIT, req(None, "notifications/initialized"), req(1, "tools/list"),
             call(2, "closeout", workspace="Projects/Alpha", request=req_ok),
             call(3, "closeout", workspace="Projects/Alpha", request={"headline": "no date"})], env=vault_env(v))
schema = {t["name"]: t for t in r[1]["result"]["tools"]}["closeout"]["inputSchema"]
props = schema["properties"]["request"]["properties"]
check({"date", "headline", "did", "decided", "learned", "case_study", "links", "archive", "project"} <= set(props)
      and schema["properties"]["request"]["required"] == ["date", "headline"],
      "closeout's schema carries the whole request", str(schema)[:300])
log = v / "Projects" / "Alpha" / "Log" / "2026-12-01.md"
check(not r[2]["result"]["isError"] and log.is_file() and "wrote tools" in log.read_text()
      and "2026-12-01" in (v / "Projects" / "Alpha" / "ProgressLog.md").read_text()
      and "app server built" in (v / "TasksArchive.md").read_text(),
      "closeout writes the log, the ProgressLog line and the archive row", text(r[2]))
check(r[3]["result"]["isError"] and "date" in text(r[3]), "a bad request is refused with the reason", text(r[3]))

# ---------------------------------------------------------------- sync

import threading  # noqa: E402
import time  # noqa: E402



def stub_cli(stub: Path) -> Path:
    """What DEVWB_APP_CLI names for a #!/bin/bash stub: the stub itself, except on Windows, which
    cannot run a #! script. There it is LF-only, calls this Python (python3 is the Store stub) and
    runs through a .cmd wrapper with Git Bash."""
    if not WINDOWS:
        return stub
    sys.path.insert(0, str(ROOT / "hooks"))
    from dev_workbook_paths import bash_exe
    py = Path(sys.executable).as_posix()
    stub.write_bytes(stub.read_bytes().replace(b"\r\n", b"\n").replace(b"python3 ", f"'{py}' ".encode()))
    wrapper = stub.with_name(stub.name + ".cmd")
    wrapper.write_bytes(f'@"{bash_exe()}" "{stub}" %*\r\n'.encode())
    return wrapper


STUB = TMP / "stub-cli"
STUB.write_text(f"""#!/bin/bash
# Records start/end (with timestamps) to $STUB_LOG and delegates everything else to the real CLI.
case "$1" in
  start|end)
    printf '%s %s %s begin\\n' "$1" "$$" "$(python3 -c 'import time;print(time.time())')" >> "$STUB_LOG"
    [ "${{STUB_MODE:-ok}}" = slow ] && sleep 0.5
    [ "${{STUB_MODE:-ok}}" = fail ] && {{ echo "stub $1 failed" >&2; exit 1; }}
    printf '%s %s %s done\\n' "$1" "$$" "$(python3 -c 'import time;print(time.time())')" >> "$STUB_LOG"
    [ "$1" = start ] && echo "${{STUB_START:-pulled the vault}}"
    exit 0 ;;
  *) exec python3 "{ROOT / 'bin' / 'dev-workbook'}" "$@" ;;
esac
""")
STUB.chmod(0o755)
STUB = stub_cli(STUB)


class Client:
    """One live server, driven a message at a time."""

    def __init__(self, env: dict):
        self.p = subprocess.Popen([PY, str(SERVER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True, env={**BASE_ENV, **env})
        self.ask(INIT)

    def ask(self, msg: dict) -> dict:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        return json.loads(self.p.stdout.readline())

    def close(self, timeout: float = 30) -> int:
        self.p.stdin.close()
        return self.p.wait(timeout)


def events(log: Path) -> list[tuple[str, str, float, str]]:
    if not log.exists():
        return []
    return [(a, pid, float(t), what) for a, pid, t, what in (l.split() for l in log.read_text().splitlines())]


def ends(log: Path) -> int:
    return sum(1 for a, _p, _t, w in events(log) if a == "end" and w == "done")


def starts(log: Path) -> int:
    return sum(1 for a, _p, _t, w in events(log) if a == "start" and w == "done")


def sync_env(name: str, **extra: str) -> tuple[Path, dict]:
    v = make_vault(name)
    log = TMP / f"{name}.log"
    env = {**vault_env(v), "DEVWB_APP_CLI": str(STUB), "STUB_LOG": str(log), "DEVWB_APP_IDLE_MINUTES": "0.01",
           "DEVWB_APP_PULL_MINUTES": "0.02", **extra}
    return v, {**env, "_log": str(log)}


section("sync")
v, env = sync_env("sync-start")
log = Path(env.pop("_log"))
c = Client(env)
c.ask(call(1, "guide"))
check(starts(log) == 0, "guide needs no vault, so it does not pull")
first = c.ask(call(2, "read_note", path="Resources/Note.md"))
c.ask(call(3, "read_note", path="Resources/Note.md"))
check(starts(log) == 1, "the first vault call pulls, once")
check(any("pulled the vault" in part["text"] for part in first["result"]["content"][1:]),
      "what the pull printed is relayed with the result", str(first["result"]["content"]))
time.sleep(1.5)
c.ask(call(4, "read_note", path="Resources/Note.md"))
check(starts(log) == 2, "a call after the pull went stale pulls again")
c.close()
check(ends(log) == 0, "quitting with nothing written does not run end")

REMINDER = ("The weekly vault condense run is due (last run: 2026-11-22). Mention this to the user and offer to run "
            "the condense-vault skill; do not start it unprompted.")
v, env = sync_env("sync-condense", STUB_START=REMINDER)
env.pop("_log")
c = Client(env)
relayed = " ".join(p["text"] for p in c.ask(call(1, "read_note", path="Resources/Note.md"))["result"]["content"][1:])
check("condense run is due" in relayed and "run it from a coding agent" in relayed and "offer to run" not in relayed,
      "the condense reminder tells the app to send the user to a coding agent", relayed)
hook = (ROOT / "hooks" / "vault-condense-reminder.sh").read_text()
check(REMINDER.split("Mention this to the user and ")[1] in hook,
      "the reminder wording the server rewrites is still what the hook prints")
c.close()

v, env = sync_env("sync-idle", DEVWB_APP_IDLE_MINUTES="0.02")
log = Path(env.pop("_log"))
c = Client(env)
w = c.ask(call(1, "write_note", path="Resources/A.md", content="a\n", version=None))
check(payload(w)["sync"].startswith("pending"), "a write reports its sync as pending", text(w))
time.sleep(0.6)
c.ask(call(2, "read_note", path="Resources/A.md"))          # new work resets the timer
time.sleep(0.8)
check(ends(log) == 0, "new work resets the idle timer")
time.sleep(1.5)
check(ends(log) == 1, "end runs once the idle period passes")
c.close()
check(ends(log) == 1, "and quitting then has nothing left to push")

v, env = sync_env("sync-eof", DEVWB_APP_IDLE_MINUTES="10")
log = Path(env.pop("_log"))
c = Client(env)
c.ask(call(1, "write_note", path="Resources/A.md", content="a\n", version=None))
rc = c.close()
check(ends(log) == 1 and rc == 0, "stdin closing (the app quitting) runs the pending end")

if WINDOWS:     # terminate() is TerminateProcess there: no signal reaches the server to handle
    skip("SIGTERM runs the pending end", "Windows has no SIGTERM to send")
else:
    v, env = sync_env("sync-term", DEVWB_APP_IDLE_MINUTES="10")
    log = Path(env.pop("_log"))
    c = Client(env)
    c.ask(call(1, "write_note", path="Resources/A.md", content="a\n", version=None))
    c.p.terminate()
    c.p.wait(30)
    check(ends(log) == 1, "SIGTERM runs the pending end")


v, env = sync_env("sync-fail", STUB_MODE="fail")
log = Path(env.pop("_log"))
c = Client(env)
r1 = c.ask(call(1, "read_note", path="Resources/Note.md"))
check(not r1["result"]["isError"] and any("stub start failed" in p["text"] for p in r1["result"]["content"][1:]),
      "a failing pull is reported, and the tool still works", str(r1["result"]["content"]))
check(c.close() == 0, "a failing end never crashes the server")
v, env = sync_env("sync-missing", DEVWB_APP_CLI=str(TMP / "no-such-cli"))
env.pop("_log")
c = Client(env)
r1 = c.ask(call(1, "read_note", path="Resources/Note.md"))
check(not r1["result"]["isError"], "a missing CLI never blocks a read", str(r1))
check(c.close() == 0, "nor crashes the server")

section("topic workspaces")
v = make_vault("topics")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
idx = v / "Projects" / "WorkspaceIndex.md"
r = session([INIT,
             call(1, "create_workspace", name="HomeRenovation", about="Kitchen and bathroom work"),
             call(2, "list_workspaces"),
             call(3, "workspace_brief", workspace="Projects/HomeRenovation"),
             call(4, "write_note", path="Projects/HomeRenovation/Notes/Tiles.md", content="# Tiles\n", version=None),
             call(5, "closeout", workspace="Projects/HomeRenovation",
                  request={"date": "2026-12-01", "headline": "picked tiles", "archive": "tiles picked"}),
             call(6, "create_workspace", name="ConferenceTalk", about="Talk prep for 2027"),
             call(7, "create_workspace", name="homerenovation", about="again"),
             call(8, "create_workspace", name="Alpha", about="clashes with a repo workspace"),
             call(9, "create_workspace", name="home renovation", about="spaces"),
             call(10, "create_workspace", name="../Escape", about="escape"),
             call(11, "create_workspace", name="Pipes", about="a | b"),
             call(12, "create_workspace", name="Lines", about="one\ntwo"),
             call(13, "create_workspace", name="NoAbout")], env=vault_env(v))
ws = v / "Projects" / "HomeRenovation"
c1 = payload(r[1])
check(not r[1]["result"]["isError"] and c1["workspace"] == "Projects/HomeRenovation" and (ws / ".vault-config.json").is_file()
      and json.loads((ws / ".vault-config.json").read_text())["project"] == "home-renovation",
      "create_workspace makes a structured workspace", text(r[1]))
ov = (ws / "Overview.md").read_text()
check("type: overview" in ov and "**About:** Kitchen and bathroom work" in ov and "## Next up" in ov
      and "Repo path" not in ov, "its Overview is the topic form: About, no repo path", ov)
it = idx.read_text()
check("## Topic workspaces" in it and "| [[HomeRenovation/Overview]] | Kitchen and bathroom work |" in it
      and it.index("| alpha |") < it.index("## Topic workspaces"), "the index gains the section and the row", it)
kinds = {w["workspace"]: w for w in payload(r[2])["workspaces"]}
check(kinds["Projects/Alpha"]["kind"] == "repo" and kinds["Projects/HomeRenovation"]["kind"] == "topic"
      and kinds["Projects/HomeRenovation"]["about"] == "Kitchen and bathroom work",
      "list_workspaces marks each workspace repo or topic", str(kinds))
check(not r[3]["result"]["isError"] and "last_commit=-" in text(r[3]), "a topic workspace has a brief, with no commit facts",
      text(r[3])[:300])
check(not r[4]["result"]["isError"], "notes can be written into it", text(r[4]))
check(not r[5]["result"]["isError"] and (ws / "Log" / "2026-12-01.md").is_file()
      and "[[HomeRenovation/Overview" in (v / "TasksArchive.md").read_text(), "and it can be closed out", text(r[5]))
check(not r[6]["result"]["isError"] and idx.read_text().count("## Topic workspaces") == 1
      and "| [[ConferenceTalk/Overview]] | Talk prep for 2027 |" in idx.read_text(),
      "a second topic joins the same section", idx.read_text())
for i, what in ((7, "a name taken in another case"), (8, "a name a repo workspace has"), (9, "a name with spaces"),
                (10, "a path"), (11, "an about with a pipe"), (12, "an about over two lines"), (13, "no about")):
    check(r[i]["result"]["isError"], f"create_workspace refuses {what}", text(r[i]))
check(not (v / "Projects" / "homerenovation").exists() or (v / "Projects" / "homerenovation").samefile(ws),
      "a refused create writes nothing")
check((v / "Projects" / "ConferenceTalk" / "ProgressLog.md").is_file(), "it starts with an empty ProgressLog")
tmpl = (ROOT / "skills" / "manage-project-workspaces" / "reference" / "templates" / "topic-workspace.md").read_text()
tmpl_ov = tmpl.split("```markdown\n")[2].split("```")[0]


def shape(md: str) -> list[str]:
    """Headings, bold labels and the Map line's link targets: what the template fixes."""
    import re
    return [ln.split(":**")[0] if ln.startswith("**") else re.sub(r"<[^>]+>|[A-Z][A-Za-z]+(?=/)", "W", ln)
            for ln in md.splitlines() if ln.startswith(("#", "**", "- [[", "type:", "status:"))
            and not ln.startswith("# ")]


check(shape(ov) == shape(tmpl_ov), "the created Overview follows the topic template", f"{shape(ov)}\n{shape(tmpl_ov)}")
for cmd in ("maintain", "lint"):     # as the session end leaves it: indexes made, then linted
    lint = subprocess.run([PY, str(ROOT / "bin" / "dev-workbook"), cmd, "--vault", str(v)], capture_output=True,
                          text=True, env={**BASE_ENV, **vault_env(v)})
check(lint.returncode == 0 and "ConferenceTalk" not in lint.stdout, "a created workspace, never closed out, passes the vault lint", lint.stdout[:400])
ctx = subprocess.run([PY, str(ROOT / "bin" / "dev-workbook"), "context", "--vault", str(v), "--repo", str(TMP)],
                     capture_output=True, text=True, env={**BASE_ENV, **vault_env(v)})
check("HomeRenovation" not in ctx.stdout, "repo matching never offers a topic workspace", ctx.stdout)

section("rename_note")
v = make_vault("rename")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
(v / ".dev-workbook.json").write_text('{"unmanaged": ["HouseStyles"]}')
(v / "HouseStyles").mkdir()
(v / "Home.md").write_text("# Home\n")
(v / "Contributions").mkdir()
(v / "Contributions" / "C.md").write_text("# C\n")
(v / "Resources" / "Ref.md").write_text("See [[Note]] and [[Note|the note]].\n")
(v / "Projects" / "Alpha" / "Notes").mkdir()
(v / "Projects" / "Alpha" / "Notes" / "Tile.md").write_text("# Tile\n")
(v / "Projects" / "Beta").mkdir()               # a folder with no .vault-config.json: not a workspace
(v / "Projects" / "Alpha" / "topicindex.md").write_text("# generated\n")
def tree(v: Path) -> dict:
    """Every file's bytes, but the version claim the session hooks refresh on their own."""
    return {p: p.read_bytes() for p in v.rglob("*") if p.is_file() and p.name != ".dev-workbook-version"}


before = tree(v)
r = session([INIT,
             call(1, "rename_note", path="Resources/Note.md", new_path="Resources/Renamed.md", dry_run=True),
             call(2, "rename_note", path="Projects/Alpha/Log/2026-11-20.md", new_path="Resources/X.md"),
             call(3, "rename_note", path="Resources/Note.md", new_path="Projects/Alpha/Log/2026-12-01.md"),
             call(4, "rename_note", path="Projects/Alpha/Overview.md", new_path="Projects/Alpha/Notes/Over.md"),
             call(5, "rename_note", path="Resources/Note.md", new_path="Projects/Alpha/topicindex.md"),
             call(6, "rename_note", path="Resources/Note.md", new_path="HouseStyles/Note.md"),
             call(7, "rename_note", path="Resources/Note.md", new_path="Projects/Nowhere/Note.md"),
             call(8, "rename_note", path="Resources/Note.md", new_path="Projects/alpha/Note.md"),
             call(9, "rename_note", path="Resources/Note.md", new_path="Projects/Beta/Note.md"),
             call(10, "rename_note", path="Projects/Alpha/Notes/Tile.md", new_path="Resources/Tile.md"),
             call(11, "rename_note", path="Resources/Note.md", new_path="Resources/Note.txt"),
             call(12, "rename_note", path="Projects/Alpha/ProgressLog.md", new_path="Resources/P.md"),
             call(13, "rename_note", path="Resources/Note.md", new_path="../Out.md"),
             call(14, "rename_note", path="Resources/Note.md"),
             call(15, "rename_note", path="Resources/Missing.md", new_path="Resources/Other.md"),
             call(16, "rename_note", path="Resources/Note.md", new_path="Resources/Ref.md"),
             call(17, "rename_note", path="Contributions/C.md", new_path="Resources/C.md"),
             call(18, "rename_note", path="Home.md", new_path="Resources/H.md"),
             call(19, "rename_note", path="Resources/Note.md", new_path="Home.md"),
             call(20, "rename_note", path="Resources/Note.md", new_path="projects/Nowhere/Note.md"),
             call(21, "rename_note", path="Projects/Alpha/Notes/Tile.md", new_path="Projects/Tile.md"),
             call(22, "rename_note", path="Resources/Note.md", new_path="Projects/Alpha/notes/Note.md")], env=vault_env(v))
dry = payload(r[1])
check("sync" not in dry and dry["from"] == "Resources/Note.md" and dry["to"] == "Resources/Renamed.md"
      and "would rewrite 2 link(s)" in dry["said"], "a dry run reports what it would rewrite, with no sync", str(dry))
check(before == tree(v), "and writes nothing")
for i, what, says in ((2, "a Log note as the source", "closeout tool"), (3, "a Log note as the destination", "closeout tool"),
                      (4, "a workspace's Overview", "never renamed"),
                      (5, "a generated index as the destination", "generated"),
                      (6, "an unmanaged folder", "unmanaged folder"),
                      (7, "a destination workspace that does not exist", "not an existing workspace"),
                      (8, "a destination workspace in the wrong case", "not an existing workspace"),
                      (9, "a Projects folder with no .vault-config.json", "not an existing workspace"),
                      (10, "a move out of Projects/", "would leave Projects/"),
                      (11, "a non-markdown destination", "only .md files"),
                      (12, "ProgressLog.md as the source", "closeout tool"),
                      (13, "a path leaving the vault", "not a vault-relative path"),
                      (14, "a missing new_path", "`path` must be a vault-relative path"),
                      (15, "a missing note", "no such note"), (16, "an existing destination", "target already exists")):
    check(r[i]["result"]["isError"] and says in text(r[i]), f"rename_note refuses {what}, saying why", text(r[i]))
for i, what, says in ((10, "a move out of Projects/", "top-level folder"),
                      (17, "a contribution moved to Resources/", "top-level folder"),
                      (18, "a root file as the source", "root file"),
                      (19, "a root file as the destination", "root file"),
                      (20, "a lower-case projects/ destination", "outside the folders"),
                      (21, "a destination at the top of Projects/, in no workspace", "not inside a workspace"),
                      (22, "a folder spelled in another letter case than on disk", "spells an existing folder")):
    check(r[i]["result"]["isError"] and says in text(r[i]), f"rename_note refuses {what}, saying why", text(r[i]))
check(before == tree(v), "no refusal changed a file")

r = session([INIT, call(1, "rename_note", path="Resources/Note.md", new_path="Projects/Alpha/Notes/Note.md"),
             call(2, "rename_note", path="Projects/Alpha/Notes/Tile.md", new_path="Projects/Alpha/Notes/Tiles.md")],
            env={**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
mv = payload(r[1])
check(mv["sync"].startswith("pending") and (v / "Projects/Alpha/Notes/Note.md").is_file()
      and not (v / "Resources/Note.md").exists()
      and (v / "Resources/Ref.md").read_text() == "See [[Note]] and [[Note|the note]].\n",
      "a rename moves the note and reports the sync as pending (a unique name keeps its links valid)", text(r[1]))
check(not r[2]["result"]["isError"] and (v / "Projects/Alpha/Notes/Tiles.md").is_file(), "a note moves within a workspace", text(r[2]))
(v / "Resources" / "Spent.md").write_text("# Spent\n")
(v / "Resources" / "UsesSpent.md").write_text("See [[Spent]].\n")
r = session([INIT, call(1, "rename_note", path="Resources/Spent.md", new_path="Resources/Used.md")],
            env={**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
check((v / "Resources/UsesSpent.md").read_text() == "See [[Used]].\n" and "rewrote 1 link(s)" in payload(r[1])["said"],
      "a rename rewrites the links to the note", text(r[1]))

FAILSTUB = TMP / "fail-cli"
FAILSTUB.write_text("#!/bin/bash\ncase \"$1\" in start|end) exit 0 ;; *) echo \"rename_note: boom from the cli\" >&2; exit 1 ;; esac\n")
FAILSTUB.chmod(0o755)
FAILSTUB = stub_cli(FAILSTUB)
r = session([INIT, call(1, "rename_note", path="Resources/Used.md", new_path="Resources/Used2.md")],
            env={**vault_env(v), "DEVWB_APP_CLI": str(FAILSTUB)})
check(r[1]["result"]["isError"] and "boom from the cli" in text(r[1]) and (v / "Resources/Used.md").exists(),
      "a CLI failure comes back as the tool error, with its own words", text(r[1]))
r = session([INIT, call(1, "rename_note", path="Resources/Used.md", new_path="Resources/Used3.md")],
            env=vault_env(TMP / "unconsented"))
check(r[1]["result"]["isError"] and (v / "Resources/Used.md").exists(),
      "a vault never set up for dev-workbook refuses renames", text(r[1]))
v9 = make_vault("rename-newer")
(v9 / "Projects" / ".dev-workbook-version").write_text("99.0.0\n")
r = session([INIT, call(1, "rename_note", path="Resources/Note.md", new_path="Resources/N2.md")], env=vault_env(v9))
check(r[1]["result"]["isError"] and "99.0.0" in text(r[1]) and (v9 / "Resources/Note.md").exists(),
      "a vault claimed by a newer plugin refuses renames", text(r[1]))

section("scan_workspace")
v = make_vault("scan")
(v / "Projects" / "WorkspaceIndex.md").write_text(
    (v / "Projects" / "WorkspaceIndex.md").read_text()
    + "\n## Topic workspaces\n\n| Workspace | About |\n|---|---|\n| [[Projects/Kitchen/Overview]] | Kitchen |\n"
    "| [[Projects/Talks/Overview]] | Talks |\n")
for name, extra in (("Kitchen", {"Notes/bad_name.md": "# Bad\n\nx\n"}), ("Talks", {})):
    wsd = v / "Projects" / name
    (wsd / "Notes").mkdir(parents=True)
    (wsd / ".vault-config.json").write_text(json.dumps({"project": name.lower(), "topics": {}}))
    (wsd / "Overview.md").write_text(f"# {name}\n")
    (wsd / "ProgressLog.md").write_text(f"# {name} progress\n")
    for rel, body in extra.items():
        (wsd / rel).write_text(body)
before = tree(v)
ARGS_STUB = TMP / "args-stub"
ARGS_STUB.write_text(f"""#!/bin/bash
case "$1" in
  start|end) exit 0 ;;
  scan) echo "$@" >> "$ARGS_LOG" ;;
esac
exec python3 "{ROOT / 'bin' / 'dev-workbook'}" "$@"
""")
ARGS_STUB.chmod(0o755)
ARGS_STUB = stub_cli(ARGS_STUB)
FAIL_STUB = TMP / "fail-stub"
FAIL_STUB.write_text("#!/bin/bash\ncase \"$1\" in start|end) exit 0 ;; *) echo 'scan exploded' >&2; exit 1 ;; esac\n")
FAIL_STUB.chmod(0o755)
FAIL_STUB = stub_cli(FAIL_STUB)
args_log = TMP / "args.log"
senv = {**vault_env(v), "DEVWB_APP_CLI": str(ARGS_STUB), "ARGS_LOG": str(args_log)}
r = session([INIT, call(1, "scan_workspace", workspace="Projects/Kitchen"), call(2, "scan_workspace"),
             call(3, "scan_workspace", workspace="projects/kitchen"),
             call(4, "scan_workspace", workspace="Projects/Alpha"), call(5, "scan_workspace", workspace="Projects/Nope"),
             call(6, "scan_workspace", workspace="Projects/Kitchen/Notes")], env=senv)
one = payload(r[1])
check(not r[1]["result"]["isError"] and [g["workspace"] for g in one["workspaces"]] == ["Projects/Kitchen"]
      and one["workspaces"][0]["total"] >= 1 and "shown" in one and "total" in one,
      "one topic workspace returns grouped findings and counts", text(r[1])[:400])
allr = payload(r[2])
check(sorted(g["workspace"] for g in allr["workspaces"]) == ["Projects/Kitchen", "Projects/Talks"],
      "no argument scans every topic workspace", text(r[2])[:400])
calls = args_log.read_text().splitlines()
check(any(c.endswith("--workspace Projects/Kitchen") for c in calls) and not any("projects/kitchen" in c for c in calls),
      "a wrong-case topic name reaches the CLI in its on-disk spelling", str(calls))
check(not r[3]["result"]["isError"], "and is accepted", text(r[3])[:200])
check(r[4]["result"]["isError"] and "dev-workbook lint" in text(r[4]) and "coding agent" in text(r[4]),
      "a repo workspace is refused with a pointer to lint", text(r[4]))
check(r[5]["result"]["isError"] and r[6]["result"]["isError"], "an unknown workspace and a deeper path are refused",
      text(r[5]) + text(r[6]))
check(tree(v) == before, "the scan writes nothing")
v2, env2 = sync_env("scan-sync")
(v2 / "Projects" / "WorkspaceIndex.md").write_text(
    (v2 / "Projects" / "WorkspaceIndex.md").read_text() + "\n## Topic workspaces\n\n| Workspace | About |\n|---|---|\n"
    "| [[Projects/Alpha/Overview]] | Alpha |\n")
slog = Path(env2.pop("_log"))
c = Client(env2)
res = c.ask(call(1, "scan_workspace"))
time.sleep(1.5)
check(not res["result"]["isError"] and ends(slog) == 0, "the call does not set pending sync", text(res)[:300])
c.close()
check(ends(slog) == 0, "and quitting runs no end")
r = session([INIT, call(1, "scan_workspace", workspace="Projects/Kitchen")],
            env={**vault_env(v), "DEVWB_APP_CLI": str(FAIL_STUB)})
check(r[1]["result"]["isError"] and "scan exploded" in text(r[1]), "a CLI failure passes through as the tool error", text(r[1]))

section("find_splits")
v = make_vault("splits")
(v / "Projects" / "WorkspaceIndex.md").write_text(
    (v / "Projects" / "WorkspaceIndex.md").read_text()
    + "\n## Topic workspaces\n\n| Workspace | About |\n|---|---|\n| [[Projects/Kitchen/Overview]] | Kitchen |\n")
wsd = v / "Projects" / "Kitchen"
(wsd / "Notes").mkdir(parents=True)
(wsd / ".vault-config.json").write_text(json.dumps({"project": "kitchen", "topics": {}}))
(wsd / "Overview.md").write_text("# Kitchen\n")
(wsd / "ProgressLog.md").write_text("# Kitchen progress\n")
for n in ("Tiles", "Grout", "Sink"):
    (wsd / "Notes" / f"{n}.md").write_text(f"# {n}\n\n" + " ".join(f"[[{o}]]" for o in ("Tiles", "Grout", "Sink") if o != n) + "\n")
before = tree(v)
SPLIT_STUB = TMP / "split-stub"
SPLIT_STUB.write_text(f"""#!/bin/bash
case "$1" in
  start|end) exit 0 ;;
  split) echo "$@" >> "$ARGS_LOG" ;;
esac
exec python3 "{ROOT / 'bin' / 'dev-workbook'}" "$@"
""")
SPLIT_STUB.chmod(0o755)
SPLIT_STUB = stub_cli(SPLIT_STUB)
split_log = TMP / "split.log"
penv = {**vault_env(v), "DEVWB_APP_CLI": str(SPLIT_STUB), "ARGS_LOG": str(split_log)}
r = session([INIT, req(1, "tools/list"), call(2, "find_splits", workspace="projects/kitchen"),
             call(3, "find_splits", workspace="Projects/Alpha"), call(4, "find_splits", workspace="Projects/Nope"),
             call(5, "find_splits"), call(6, "find_splits", workspace="Projects/Kitchen/Notes")], env=penv)
fs = {t["name"]: t for t in r[1]["result"]["tools"]}.get("find_splits")
check(fs is not None and fs["inputSchema"]["required"] == ["workspace"]
      and "workspace" in fs["inputSchema"]["properties"], "find_splits is listed with `workspace` required", str(fs))
check("create_workspace" in fs["description"] and "rename_note" in fs["description"] and "PascalCase" in fs["description"]
      and "outside_links" in fs["description"], "its description tells the model how to propose and move")
check("weaker" in fs["description"] and "less clear-cut" in fs["description"] and "cohesion" in fs["description"],
      "and to present `weaker` groups as less clear-cut, with their cohesion")
out = payload(r[2])
check(not r[2]["result"]["isError"] and out["workspace"] == "Projects/Kitchen" and out["notes"] == 3
      and "candidates" in out, "it returns the CLI's JSON", text(r[2])[:300])
calls = split_log.read_text().splitlines()
check(calls == [f"split --vault {v} --workspace Projects/Kitchen"],
      "the CLI gets split --vault <v> --workspace Projects/<Name>, in the on-disk spelling", str(calls))
check(r[3]["result"]["isError"] and "repo workspace" in text(r[3]), "a repo workspace is refused", text(r[3]))
check(all(r[i]["result"]["isError"] for i in (4, 5, 6)), "an unknown workspace, none and a deeper path are refused",
      text(r[4]) + text(r[5]) + text(r[6]))
check(len(calls) == 1, "refusals never reach the CLI", str(calls))
check(tree(v) == before, "the vault tree is unchanged")
r = session([INIT, call(1, "find_splits", workspace="Projects/Kitchen")],
            env={**vault_env(v), "DEVWB_APP_CLI": str(FAIL_STUB)})
check(r[1]["result"]["isError"] and "scan exploded" in text(r[1]), "a CLI failure passes through as the tool error", text(r[1]))
v2, env2 = sync_env("split-sync")
(v2 / "Projects" / "WorkspaceIndex.md").write_text(
    (v2 / "Projects" / "WorkspaceIndex.md").read_text() + "\n## Topic workspaces\n\n| Workspace | About |\n|---|---|\n"
    "| [[Projects/Alpha/Overview]] | Alpha |\n")
(v2 / "Projects" / "Alpha" / ".vault-config.json").write_text(json.dumps({"project": "alpha", "topics": {}}))
slog = Path(env2.pop("_log"))
c = Client(env2)
res = c.ask(call(1, "find_splits", workspace="Projects/Alpha"))
time.sleep(1.5)
check(not res["result"]["isError"] and ends(slog) == 0, "the call does not set pending sync", text(res)[:300])
c.close()
check(ends(slog) == 0, "and quitting runs no end")
sys.path.insert(0, str(ROOT / "app"))
import server as srv  # noqa: E402


class NoSplitLock:
    def __init__(self, _v):
        raise AssertionError("find_splits took the cross-process VaultLock")


real_lock, real_vault, real_cli = srv.VaultLock, srv.vault, srv.cli
srv.VaultLock, srv.vault = NoSplitLock, (lambda: v)
srv.cli = lambda *a, **k: subprocess.CompletedProcess(a, 0, '{"candidates": []}', "")
try:
    got = srv.find_splits({"workspace": "Projects/Kitchen"})
    lock_free = got == {"candidates": []}
except AssertionError as e:
    lock_free, got = False, str(e)
finally:
    srv.VaultLock, srv.vault, srv.cli = real_lock, real_vault, real_cli
check(lock_free, "find_splits takes no cross-process vault lock", str(got))

section("scan fix hints")

hv = make_vault("hints")
(hv / ".dev-workbook.json").write_text('{"unmanaged": ["HouseStyles"]}')
(hv / "HouseStyles").mkdir()
(hv / "Home.md").write_text("# Home\n")
NOTE = "Projects/Kitchen/Notes/Tile.md"


def hint(vault: Path, path: str, code: str, detail: str = "x", **extra: object) -> str:
    f = {"path": path, "code": code, "detail": detail, **extra}
    return srv.fix_hint(vault, f, srv.refusal(lambda: srv.writable(vault)))


import re  # noqa: E402
import unicodedata  # noqa: E402
src = (ROOT / "hooks" / "vault_maintain.py").read_text()
lint_src = src[src.index("def lint_findings"):src.index("def parse_version")]
lint_codes = set(re.findall(r'report\(n, "([a-z-]+)"', lint_src)) | {"bad-name", "legacy-name"}
scan_codes = {"stale-index", "stale-meta", "index-blocked", "unmaintainable-meta", "topic-row-missing-folder",
              "no-index-row", "topic-row-no-about", "unreadable-row", "no-index", "error"}
check(len(lint_codes) >= 16, "the lint codes are read from the maintainer", str(lint_codes))
gaps = [c for c in sorted(lint_codes | scan_codes) if not hint(hv, NOTE, c)]
check(not gaps, "every lint and scan code maps to a hint", str(gaps))
check(hint(hv, NOTE, "hard-wrap").startswith("write_note:"), "a content finding in a writable note gets write_note")
check(hint(hv, "Projects/Kitchen/Stray.md", "root-stray").startswith("rename_note:"), "a stray note in a workspace root gets rename_note")
check(hint(hv, "Projects/Kitchen/Tickets Index.md", "legacy-name", "pre-2.0 name — rename to TicketsIndex.md and update links")
      .startswith("rename_note:"), "a legacy-named note in a workspace root gets rename_note")
check(hint(hv, "Projects/Kitchen/Tickets Index.md", "legacy-name", "pre-2.0 generated index — delete it; it is regenerated")
      .startswith(srv.ONLY_AGENT), "a legacy generated index to delete is for a coding agent: the app deletes only Resources/")
h = hint(hv, "Resources/Old Copy.md", "dup-name", "a second copy — delete it")
check(h.startswith("delete_note:") and "uncommitted" in h and "link" in h,
      "a Resources/ note to delete gets delete_note, with the refusals it can still meet", h)
check(srv.fold("\u01f0") == unicodedata.normalize("NFC", srv.fold("\u01f0")), "the app's fold is NFC after casefold")
h = hint(hv, "Projects/Kitchen/TopicIndex.md", "index-blocked")
check(h.startswith(srv.ONLY_AGENT) and "not generated" in h and "edits would be lost" not in h,
      "index-blocked says the file is not generated, not that edits would be lost", h)
h = hint(hv, "Projects/", "no-index")
check(h.startswith("write_note:") and "WorkspaceIndex.md" in h, "no-index offers to create the index", h)
h = hint(hv, "Projects/WorkspaceIndex.md", "topic-row-missing-folder")
check("Overview.md" in h and srv.ONLY_AGENT in h and "remove or correct the row" in h,
      "a missing-folder finding says the folder or the row may be what is wrong", h)
check("add a row" in hint(hv, "Projects/WorkspaceIndex.md", "no-index-row"), "no-index-row says to add a row")


class NoLock:
    def __init__(self, _v):
        raise AssertionError("scan_workspace took the cross-process VaultLock")


real_lock, real_vault, real_cli = srv.VaultLock, srv.vault, srv.cli
ran = []
srv.VaultLock, srv.vault = NoLock, (lambda: v)
srv.cli = lambda *a, **k: ran.append(a) or subprocess.CompletedProcess(a, 0, '{"workspaces": []}', "")
try:
    out = srv.scan_workspace({})
    lock_free = ran and out == {"workspaces": []}
except AssertionError as e:
    lock_free = False
    out = str(e)
finally:
    srv.VaultLock, srv.vault, srv.cli = real_lock, real_vault, real_cli
check(bool(lock_free), "a scan does not take the cross-process vault lock, so it never holds up another server's writes",
      str(out))
for what, path, code in (("a vault-root file", "Home.md", "bad-name"),
                         ("an Overview", "Projects/Kitchen/Overview.md", "dup-name"),
                         ("a generated index", "Projects/Kitchen/TopicIndex.md", "index-blocked"),
                         ("a generated index (content code)", "Projects/Kitchen/ThreadsIndex.md", "hard-wrap"),
                         ("a log", "Projects/Kitchen/Log/2026-01-01.md", "log-stacked"),
                         ("ProgressLog.md", "Projects/Kitchen/ProgressLog.md", "hard-wrap"),
                         ("TasksArchive.md", "TasksArchive.md", "hard-wrap"),
                         ("an unmanaged-folder note", "HouseStyles/Style.md", "hard-wrap"),
                         ("a workspace folder", "Projects/Bad_Name/", "bad-name"),
                         ("a note outside the synced folders", "Elsewhere/N.md", "hard-wrap")):
    h = hint(hv, path, code)
    check(h.startswith(srv.ONLY_AGENT) and len(h) > len(srv.ONLY_AGENT) + 5, f"{what} gets the coding-agent hint with a reason", h)
check(hint(hv, "Projects/Kitchen/Notes/Tile.md", "bad-name", path_changed=True).startswith(srv.ONLY_AGENT),
      "a path the scan had to clean gets the coding-agent hint")
check(hint(hv, NOTE, "stale-index") == srv.REGENERATED and "next syncs after a write" in srv.REGENERATED
      and "session end" in srv.REGENERATED, "freshness findings say they are regenerated")
check(hint(hv, NOTE, "a-new-code").startswith("write_note:") and hint(hv, "Projects/Kitchen/Log/2026-01-01.md", "a-new-code")
      .startswith(srv.ONLY_AGENT), "an unknown code gets write_note only where write_note would accept the path")

unconsented = TMP / "unconsented"
(unconsented / "Projects" / "Kitchen" / "Notes").mkdir(parents=True)
(unconsented / "Stray.md").write_text("# s\n")
newer = make_vault("hints-newer")
(newer / "Projects" / ".dev-workbook-version").write_text("99.0.0\n")
for what, vv in (("an unconsented vault", unconsented), ("a vault managed by a newer version", newer)):
    hs = [hint(vv, NOTE, c) for c in ("hard-wrap", "bad-name", "root-stray", "a-new-code")]
    check(all(h.startswith(srv.ONLY_AGENT) for h in hs), f"every write hint becomes the coding-agent hint in {what}", str(hs))
check(hint(newer, NOTE, "stale-meta") == srv.REGENERATED, "freshness hints stay as they are there")

# End to end: the tool attaches a fix to each finding.
r = session([INIT, call(1, "scan_workspace", workspace="Projects/Kitchen")], env=senv)
fx = {f["code"]: f["fix"] for g in payload(r[1])["workspaces"] for f in g["findings"]}
check(fx.get("bad-name", "").startswith("rename_note:"), "scan_workspace attaches a fix to each finding", str(fx))

section("delete_note")


def git_vault(name: str) -> tuple[Path, Path]:
    """A committed vault with a bare remote, as the real sync sees it."""
    gv = make_vault(name)
    (gv / "TasksArchive.md").write_text("# Tasks Archive\n")
    (gv / "Home.md").write_text("# Home\n")
    (gv / "Resources.md").write_text("# a root note named like the folder\n")
    (gv / "Resources" / "Spent.md").write_text("---\ntype: note\n---\n\n# A spent note\n")
    (gv / "Resources" / "Linked.md").write_text("# Linked\n")
    (gv / "Resources" / "Ref.md").write_text("See [[Linked]].\n")
    (gv / "Contributions").mkdir()
    (gv / "Contributions" / "C.md").write_text("# C\n")
    remote_ = TMP / f"{name}-remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote_)], check=True)
    for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "init"],
                ["remote", "add", "origin", str(remote_)], ["push", "-qu", "origin", "main"]):
        subprocess.run(["git", "-C", str(gv), *cmd], check=True, env={**os.environ, **BASE_ENV})
    return gv, remote_


def gitq(gv: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(gv), *args], capture_output=True, text=True, env={**os.environ, **BASE_ENV}).stdout


v, remote = git_vault("del-ok")
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
r1 = c.ask(call(1, "delete_note", path="Resources/Spent.md", dry_run=True))
check(not r1["result"]["isError"] and "sync" not in payload(r1) and "would delete" in payload(r1)["said"]
      and "`A spent note`" in payload(r1)["said"] and (v / "Resources/Spent.md").is_file(),
      "a dry run names the title, deletes nothing and has no sync", text(r1))
r2 = c.ask(call(2, "delete_note", path="Resources/Spent.md"))
d = payload(r2)
check(not r2["result"]["isError"] and not (v / "Resources/Spent.md").exists()
      and "D  Resources/Spent.md" in gitq(v, "status", "--porcelain")
      and "git log --diff-filter=D -- Resources/Spent.md" in d["said"] and "git checkout <sha>^" in d["said"]
      and d["sync"].startswith("pending"),
      "a delete is staged, reports the recovery command and a pending sync", text(r2))
c.close()
check("Resources/Spent.md" in gitq(v, "log", "--diff-filter=D", "--name-only", "--format=%s"),
      "the next sync commits the deletion", gitq(v, "log", "--stat", "-3"))
sha = gitq(v, "log", "--diff-filter=D", "--format=%H", "--", "Resources/Spent.md").split()[0]
subprocess.run(["git", "-C", str(v), "checkout", sha + "^", "--", "Resources/Spent.md"], check=True)
check((v / "Resources/Spent.md").read_text().startswith("---\ntype: note"), "and the note comes back with the printed recovery commands")

v, remote = git_vault("del-new")
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
c.ask(call(1, "write_note", path="Resources/Temp.md", content="# Temp\n", version=None))
r2 = c.ask(call(2, "delete_note", path="Resources/Temp.md"))
check(not r2["result"]["isError"] and not (v / "Resources/Temp.md").exists(),
      "a note written earlier in the chat can be deleted: the pending sync runs first", text(r2))
c.close()
log_ = gitq(v, "log", "--name-status", "--format=%s", "--", "Resources/Temp.md")
check("A\tResources/Temp.md" in log_ and "D\tResources/Temp.md" in log_, "the sync commits its creation, then its deletion", log_)

v, remote = git_vault("del-after-rename")
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
r1 = c.ask(call(1, "rename_note", path="Resources/Linked.md", new_path="Resources/Linked2.md"))
r2 = c.ask(call(2, "delete_note", path="Resources/Ref.md"))
check(not r1["result"]["isError"] and not r2["result"]["isError"] and not (v / "Resources/Ref.md").exists(),
      "a note whose links a rename just rewrote can be deleted: the pending sync runs first", text(r1) + text(r2))
c.close()

v, env = sync_env("del-dry")
log = Path(env.pop("_log"))
subprocess.run(["git", "-C", str(v), "init", "-q", "-b", "main"], check=True)
c = Client({**env, "DEVWB_APP_IDLE_MINUTES": "10"})
c.ask(call(1, "write_note", path="Resources/Temp.md", content="# Temp\n", version=None))
r2 = c.ask(call(2, "delete_note", path="Resources/Temp.md", dry_run=True))
check(not r2["result"]["isError"] and "would sync" in payload(r2)["said"] and "sync" not in payload(r2)
      and ends(log) == 0 and (v / "Resources/Temp.md").is_file(),
      "a dry run on an app-written note says it would sync first, and does not", text(r2))
r3 = c.ask(call(3, "delete_note", path="Resources/Temp.md"))
check(r3["result"]["isError"] and "not committed" in text(r3) and "changes are not committed" in text(r3)
      and ends(log) == 1 and (v / "Resources/Temp.md").is_file(),
      "when the sync leaves the note uncommitted, the delete refuses with the sync's reason", text(r3))
c.close()

v, remote = git_vault("del-dry-ref")
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
c.ask(call(1, "write_note", path="Resources/Temp.md", content="# Temp\n", version=None))
c.ask(call(2, "write_note", path="Resources/Pointer.md", content="See [[Temp]].\n", version=None))
r3 = c.ask(call(3, "delete_note", path="Resources/Temp.md", dry_run=True))
check(not r3["result"]["isError"] and "sync" not in payload(r3) and (v / "Resources/Temp.md").is_file()
      and "D" not in "".join(ln[:2] for ln in gitq(v, "status", "--porcelain").splitlines()),
      "a dry run on an app-written note that has a referrer changes nothing, syncs nothing", text(r3))
r4 = c.ask(call(4, "delete_note", path="Resources/Temp.md"))
check(r4["result"]["isError"] and "`Resources/Pointer.md`" in text(r4) and (v / "Resources/Temp.md").is_file(),
      "and the real delete, once synced, is refused with the referrer listed", text(r4))
c.close()

v, remote = git_vault("del-bad-arg")
r = session([INIT, call(1, "workspace_brief", workspace="Projects/Al\0pha"),
             call(2, "delete_note", path="Resources/Nul\0.md"),
             call(3, "delete_note", path="Resources/Odd\nName.md")], env=vault_env(v))
check(r[1]["result"]["isError"] and "could not run dev-workbook" in text(r[1]),
      "a NUL byte in an argument the CLI would receive is a tool refusal, not a server error", text(r[1]))
check(r[2]["result"]["isError"] and "server error" not in text(r[2]), "a NUL byte in a note path is a tool refusal", text(r[2]))
check(r[3]["result"]["isError"] and "\n" not in text(r[3]).strip() and "\\x0a" in text(r[3]),
      "a refusal echoing a path with a newline shows it escaped, on one line", text(r[3]))

v, remote = git_vault("del-refuse")
many = [call(1, "delete_note", path="Resources/Spent.md"),
        call(2, "delete_note", path="Resources/Fresh.md"),
        call(3, "delete_note", path="Projects/Alpha/Overview.md"),
        call(4, "delete_note", path="resources/Linked.md"),
        call(5, "delete_note", path="Resources.md"),
        call(6, "delete_note", path="Contributions/C.md"),
        call(7, "delete_note", path="Home.md"),
        call(8, "delete_note", path="Resources/Linked.md"),
        call(9, "delete_note", path="Resources/Nope.md"),
        call(10, "delete_note", path="Resources/Linked.txt"),
        call(11, "delete_note", path="../Out.md"),
        call(12, "delete_note")]
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
c.ask(call(0, "read_note", path="Resources/Note.md"))     # the session-start sync commits leftovers: let it run first
(v / "Resources" / "Spent.md").write_text("# edited by hand\n")
(v / "Resources" / "Fresh.md").write_text("# from another session\n")
r = {i + 1: c.ask(m) for i, m in enumerate(many)}
c.close()
check(r[1]["result"]["isError"] and "uncommitted changes" in text(r[1]) and "by hand" in text(r[1]),
      "a hand-modified note is refused as uncommitted, the cause named", text(r[1]))
check(r[2]["result"]["isError"] and "not tracked" in text(r[2]), "a note another session left untracked is refused", text(r[2]))
for i, what in ((3, "a workspace note"), (4, "resources/ in the wrong case"), (5, "a root Resources.md"),
                (6, "a contribution"), (7, "Home.md")):
    check(r[i]["result"]["isError"] and "Resources/" in text(r[i]), f"delete_note refuses {what}, saying why", text(r[i]))
check(r[8]["result"]["isError"] and "`Resources/Ref.md`" in text(r[8]) and (v / "Resources/Linked.md").is_file(),
      "a note a current note links to is refused, with the referrer listed", text(r[8]))
for i, what in ((9, "a missing note"), (10, "a non-markdown path"), (11, "a path leaving the vault"), (12, "no path")):
    check(r[i]["result"]["isError"], f"delete_note refuses {what}", text(r[i]))
check(not any("D" in ln[:2] for ln in gitq(v, "status", "--porcelain").splitlines()),
      "no refusal staged a deletion", gitq(v, "status", "--porcelain"))

v = make_vault("del-nogit")
r = session([INIT, call(1, "delete_note", path="Resources/Note.md")], env=vault_env(v))
check(r[1]["result"]["isError"] and "not a git repository" in text(r[1]) and (v / "Resources/Note.md").is_file(),
      "a vault that is not a git repository refuses deletes", text(r[1]))
v9 = make_vault("del-newer")
(v9 / "Projects" / ".dev-workbook-version").write_text("99.0.0\n")
r = session([INIT, call(1, "delete_note", path="Resources/Note.md")], env=vault_env(v9))
check(r[1]["result"]["isError"] and "99.0.0" in text(r[1]) and (v9 / "Resources/Note.md").exists(),
      "a vault claimed by a newer plugin refuses deletes", text(r[1]))
r = session([INIT, call(1, "delete_note", path="Resources/Note.md")], env=vault_env(TMP / "unconsented"))
check(r[1]["result"]["isError"], "a vault never set up for dev-workbook refuses deletes", text(r[1]))
tools_now = {t["name"]: t for t in session([INIT, req(1, "tools/list")])[1]["result"]["tools"]}
check({"rename_note", "delete_note"} <= set(tools_now)
      and all("confirm" in tools_now[t]["description"] for t in ("rename_note", "delete_note"))
      and all("dry_run" in tools_now[t]["inputSchema"]["properties"] for t in ("rename_note", "delete_note")),
      "both tools are listed, with a dry_run option and the confirm-first rule in their descriptions")

section("vault lock")
HOLD = """
import sys
sys.path.insert(0, sys.argv[1])
import vault_lock
from pathlib import Path
with vault_lock.locked(Path(sys.argv[2]), who="rename"):
    print("held", flush=True)
    sys.stdin.readline()
"""


def hold(vault_: Path) -> subprocess.Popen:
    h = subprocess.Popen([PY, "-c", HOLD, str(ROOT / "hooks"), str(vault_.resolve())], stdin=subprocess.PIPE,
                         stdout=subprocess.PIPE, text=True, env=BASE_ENV)
    assert h.stdout.readline().strip() == "held"        # the barrier: it holds the lock now
    return h


def release(h: subprocess.Popen) -> None:
    h.communicate("\n", timeout=30)


v = make_vault("lock")
(v / "Projects/Alpha/.vault-config.json").write_text('{"project": "alpha", "topics": {}}')
h = hold(v)
try:
    r = session([INIT, call(1, "write_note", path="Resources/Locked.md", content="x\n", version=None)],
                env={**vault_env(v), "DEVWB_LOCK_WAIT": "0.4"})
    check(r[1]["result"]["isError"] and f"vault busy: held by pid {h.pid} (rename)" in text(r[1])
          and not (v / "Resources" / "Locked.md").exists(),
          "write_note refuses after its wait while another process holds the vault lock, naming the holder", text(r[1]))
finally:
    release(h)

h = hold(v)
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
c.ask(call(1, "read_note", path="Resources/Note.md"))          # the first call pulls, before the lock matters
c.p.stdin.write(json.dumps(call(2, "write_note", path="Resources/Waited.md", content="x\n", version=None)) + "\n")
c.p.stdin.flush()
release(h)                                                      # the write is waiting for it or has not started: either way it goes through
r2 = json.loads(c.p.stdout.readline())
check(not r2["result"]["isError"] and (v / "Resources" / "Waited.md").exists(),
      "write_note waits for the lock another process holds, then writes", text(r2))
c.close()

# A sync does not take the vault lock: its hooks do, inside the session-end lock. In-process, with the
# real CLI, under the test's own HOME.
saved_env = dict(os.environ)
os.environ.update({"HOME": str(HOME), "XDG_STATE_HOME": str(TMP / "state"), "DEVWB_VAULT": str(v),
                   "DEVWB_LOCK_WAIT": "0.4"})
try:
    (v / "Projects/Alpha/TopicIndex.md").unlink(missing_ok=True)      # an earlier close-out maintained it
    h = hold(v)
    try:
        t0 = time.monotonic()
        ok, said = srv.SYNC.run(v, "end")
        waited = time.monotonic() - t0
    finally:
        release(h)
    check(ok and "index maintenance: skipped, vault busy: held by pid" in said and not (v / "Projects/Alpha/TopicIndex.md").exists()
          and waited < 20, "a sync runs while another process holds the vault lock, and its maintain skips with the warning",
          f"{ok} {said!r} {waited:.1f}s")
    ok, said = srv.SYNC.run(v, "end")
    check(ok and (v / "Projects/Alpha/TopicIndex.md").exists(), "and the next one maintains", f"{ok} {said!r}")
finally:
    os.environ.clear()
    os.environ.update(saved_env)

# The CLI the tools run inherits the app's lock: with a 1 s cap, a tool that waited on its own parent would fail.
v = make_vault("lock-inherit")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
r = session([INIT,
             call(1, "rename_note", path="Resources/Note.md", new_path="Resources/Renamed.md"),
             call(2, "closeout", workspace="Projects/Alpha",
                  request={"date": "2026-12-01", "headline": "inherits", "archive": "lock inherited"})],
            env={**vault_env(v), "DEVWB_LOCK_WAIT": "1"}, timeout=120)
check(not r[1]["result"]["isError"] and (v / "Resources" / "Renamed.md").exists() and not (v / "Resources" / "Note.md").exists(),
      "rename_note completes under the app's lock through the real CLI", text(r[1]))
check(not r[2]["result"]["isError"] and (v / "Projects/Alpha/Log/2026-12-01.md").is_file(),
      "closeout completes under the app's lock through the real CLI", text(r[2]))
v = make_vault("lock-inherit-delete")
for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "init"]):
    subprocess.run(["git", "-C", str(v), *cmd], check=True, env={**os.environ, **BASE_ENV})
r = session([INIT, call(1, "delete_note", path="Resources/Note.md")], env={**vault_env(v), "DEVWB_LOCK_WAIT": "1"}, timeout=120)
check(not r[1]["result"]["isError"] and not (v / "Resources" / "Note.md").exists(),
      "delete_note completes under the app's lock through the real CLI", text(r[1]))
lockdir = HOME / ".local" / "state" / "dev-workbook" / "locks"
check(any(lockdir.glob("vault-*.lock")), "the lock file is the shared one under HOME's state dir")
check(not list((TMP / "state").rglob("app-*.lock")) and not list((HOME / ".local").rglob("app-*.lock")),
      "no app-*.lock file is created")

section("closeout pushes at once (real hooks, bare remote)")
v = make_vault("push")
(v / "TasksArchive.md").write_text("# Tasks Archive\n")
remote = TMP / "push-remote.git"
subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
for cmd in (["init", "-q", "-b", "main"], ["add", "-A"], ["commit", "-qm", "init"],
            ["remote", "add", "origin", str(remote)], ["push", "-qu", "origin", "main"]):
    subprocess.run(["git", "-C", str(v), *cmd], check=True, env={**os.environ, **BASE_ENV})
c = Client({**vault_env(v), "DEVWB_APP_IDLE_MINUTES": "10"})
r1 = c.ask(call(1, "closeout", workspace="Projects/Alpha",
                request={"date": "2026-12-01", "headline": "pushed at once", "archive": "push tested"}))
local = subprocess.run(["git", "-C", str(v), "rev-parse", "HEAD"], capture_output=True, text=True).stdout
pushed = subprocess.run(["git", "-C", str(remote), "rev-parse", "main"], capture_output=True, text=True).stdout
check(not r1["result"]["isError"] and payload(r1)["sync"] == "pushed" and local == pushed and local,
      "closeout commits and pushes before it answers, and says so", text(r1))
c.close()

v2 = make_vault("nogit")
(v2 / "TasksArchive.md").write_text("# Tasks Archive\n")
c = Client({**vault_env(v2), "DEVWB_APP_IDLE_MINUTES": "10"})
r1 = c.ask(call(1, "closeout", workspace="Projects/Alpha", request={"date": "2026-12-01", "headline": "no git"}))
check(payload(r1)["sync"].startswith("not synced"), "a vault without git says it is not synced", text(r1))
c.close()

print(f"\n{PASS} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)
