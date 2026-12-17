#!/usr/bin/env python3
"""Tests for hooks/vault_lock.py — the one lock every vault writer takes.

    python3 tests/test-vault-lock.py

Holders are real processes; a barrier (the holder prints a line once it holds the lock) replaces any sleep.
"""

from __future__ import annotations

import atexit
import errno
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOOKS = ROOT / "hooks"
sys.path.insert(0, str(HOOKS))

TMP = Path(tempfile.mkdtemp(prefix="dev-workbook-lock-tests."))
atexit.register(shutil.rmtree, TMP, True)
HOME = TMP / "home"
HOME.mkdir()
os.environ["HOME"] = str(HOME)

import vault_lock  # noqa: E402
from _platform import SYMLINKS, WINDOWS, skip  # noqa: E402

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


HOLDER = """
import sys
sys.path.insert(0, {hooks!r})
import vault_lock
with vault_lock.locked(sys.argv[1], who=sys.argv[2]):
    print("held", flush=True)
    sys.stdin.readline()
"""

CHILD = """
import sys
sys.path.insert(0, {hooks!r})
import vault_lock
try:
    with vault_lock.locked(sys.argv[1], wait=0.3):
        print("got it")
except vault_lock.Busy as exc:
    print("busy:", exc)
"""


def hold(vault: Path, who: str = "test") -> subprocess.Popen:
    p = subprocess.Popen([sys.executable, "-c", HOLDER.format(hooks=str(HOOKS)), str(vault), who],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    assert p.stdout.readline().strip() == "held"        # the barrier
    return p


def release(p: subprocess.Popen) -> None:
    if p.poll() is None:
        p.stdin.write("\n")
        p.stdin.flush()
    p.wait(timeout=10)


def run_child(vault: Path, env: dict, pass_fds: tuple = ()) -> str:
    r = subprocess.run([sys.executable, "-c", CHILD.format(hooks=str(HOOKS)), str(vault)], env=env,
                       pass_fds=pass_fds, capture_output=True, text=True, timeout=30)
    return (r.stdout + r.stderr).strip()


v = TMP / "vault"
v.mkdir()
other = TMP / "other"
other.mkdir()

section("The path")
path, key = vault_lock.lock_path(v)
st = v.stat()
check(path == HOME / ".local/state/dev-workbook/locks" / f"vault-{st.st_dev}-{st.st_ino}.lock",
      "it is vault-<st_dev>-<st_ino>.lock under HOME's state dir", str(path))
if SYMLINKS:
    (TMP / "link").symlink_to(v)
    check(vault_lock.lock_path(TMP / "link")[0] == path, "a symlinked vault and its target agree")
else:
    skip("a symlinked vault and its target agree")
check(vault_lock.lock_path(v / ".")[0] == path, "so does another spelling of the path")
variant = Path(str(v).swapcase())
if variant.exists() and str(variant) != str(v) and os.path.samefile(variant, v):   # WindowsPath == ignores case
    check(vault_lock.lock_path(variant)[0] == path, "a case-variant spelling agrees")
else:
    print("  (no case-insensitive volume here: case-variant check skipped)")
saved = {k: os.environ.get(k) for k in ("TMPDIR", "XDG_STATE_HOME")}
os.environ["TMPDIR"] = str(TMP / "elsewhere")
os.environ["XDG_STATE_HOME"] = str(TMP / "state")
check(vault_lock.lock_path(v)[0] == path, "TMPDIR and XDG_STATE_HOME do not move it")
for k, val in saved.items():
    if val is None:
        os.environ.pop(k, None)
    else:
        os.environ[k] = val
check(vault_lock.lock_path(other)[0] != path, "another vault gets another file")
with vault_lock.locked(v):
    mode = os.stat(path).st_mode & 0o777
if WINDOWS:     # no POSIX permission bits: st_mode is always 0o666 for a writable file
    skip("the file is mode 0600", "Windows has no POSIX file modes")
else:
    check(mode == 0o600, "the file is mode 0600", oct(mode))
check(path.exists(), "and it is never deleted")

section("No home directory")
NOHOME = (
    "import os, pwd, sys\n"
    "sys.path.insert(0, sys.argv[1])\n"
    "def nobody(*_a): raise KeyError('no passwd entry')\n"
    "pwd.getpwuid = nobody\n"
    "import vault_lock\n"
    "from pathlib import Path\n"
    "if sys.argv[2] == 'locked':\n"
    "    try:\n"
    "        with vault_lock.locked(Path(sys.argv[3])): pass\n"
    "        print('locked')\n"
    "    except OSError: print('OSError')\n"
    "    except Exception as exc: print(type(exc).__name__)\n"
    "else:\n"
    "    sys.exit(vault_lock.main(['run', sys.argv[3], '--', 'true']))\n"
)
env_nohome = {k: val for k, val in os.environ.items() if k != "HOME"}
if WINDOWS:     # no pwd: Path.home() falls back to USERPROFILE, then HOMEDRIVE+HOMEPATH
    NOHOME = NOHOME.replace("import os, pwd, sys\n", "import os, sys\n").replace(
        "def nobody(*_a): raise KeyError('no passwd entry')\npwd.getpwuid = nobody\n", "")
    env_nohome = {k: val for k, val in env_nohome.items() if k.upper() not in ("USERPROFILE", "HOMEDRIVE", "HOMEPATH")}
r = subprocess.run([sys.executable, "-c", NOHOME, str(HOOKS), "locked", str(v)], env=env_nohome,
                   capture_output=True, text=True, timeout=30)
check(r.stdout.strip() == "OSError", "locked() raises OSError when the home directory cannot be found",
      f"{r.stdout!r} {r.stderr!r}")
r = subprocess.run([sys.executable, "-c", NOHOME, str(HOOKS), "run", str(v)], env=env_nohome,
                   capture_output=True, text=True, timeout=30)
check(r.returncode == 74, "run exits 74 when the home directory cannot be found", f"{r.returncode} {r.stderr!r}")
r = subprocess.run([sys.executable, "-c", NOHOME, str(HOOKS), "locked", str(v)], env=dict(env_nohome, HOME="relative/home"),
                   capture_output=True, text=True, timeout=30)
check(r.stdout.strip() == "OSError", "locked() raises OSError when HOME is not absolute", f"{r.stdout!r} {r.stderr!r}")

section("Holder identity")
with vault_lock.locked(v, who="line1\nline2\x00\x1b[31m" + "x" * 200):
    raw = path.read_bytes().decode()
    rec = json.loads(raw)
check(raw.count("\n") == 1 and raw.endswith("\n"), "the record is one line", repr(raw))
check(rec["pid"] == os.getpid() and isinstance(rec["start"], float), "with pid and start time", str(rec))
check(len(rec["who"]) <= 60 and not any(ord(c) < 32 for c in rec["who"]),
      "who has no control characters and at most 60 characters", repr(rec["who"]))
check(path.read_bytes() == b"", "the record is cleared when the lock is released", repr(path.read_bytes()))

section("Busy")
p = hold(v, "rename")
try:
    try:
        with vault_lock.locked(v, wait=0.2):
            check(False, "a lock held in another process makes a short wait raise Busy")
    except vault_lock.Busy as exc:
        msg = str(exc)
        check(f"held by pid {p.pid} (rename) since " in msg and msg.endswith("; retry") and msg.startswith("vault busy: "),
              "Busy names the live holder's pid, who and start time", msg)
    # a dead holder's record is not named
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()
    path.write_text(json.dumps({"pid": dead.pid, "start": time.time(), "who": "ghost"}) + "\n")
    try:
        with vault_lock.locked(v, wait=0.2):
            check(False, "still busy while the real holder lives")
    except vault_lock.Busy as exc:
        check(str(exc) == "vault busy: held by another process; retry", "a dead pid in the record is not named", str(exc))
    path.write_text("not json\n")
    try:
        with vault_lock.locked(v, wait=0.2):
            pass
    except vault_lock.Busy as exc:
        check(str(exc) == "vault busy: held by another process; retry", "an unreadable record is not named", str(exc))
finally:
    release(p)
with vault_lock.locked(v, wait=0.2):
    check(True, "after the holder releases, the lock is free")

section("Reentrancy")
with vault_lock.locked(v, wait=0.2) as outer:
    with vault_lock.locked(v, wait=0.2) as inner:
        check(inner is outer, "a nested lock in the same thread returns at once")
    check(path.read_bytes().strip() != b"", "and the outer hold survives the inner exit")
    box: list = []

    def other_thread() -> None:
        try:
            with vault_lock.locked(v, wait=0.2):
                box.append("got it")
        except vault_lock.Busy:
            box.append("busy")
    t = threading.Thread(target=other_thread)
    t.start()
    t.join(10)
    check(box == ["busy"], "another thread waits on the flock and gives up as Busy", str(box))
box.clear()
t = threading.Thread(target=other_thread)
t.start()
t.join(10)
check(box == ["got it"], "and gets it once the lock is free", str(box))

section("Inheritance by descriptor")
env0 = {k: val for k, val in os.environ.items() if k != vault_lock.HELD_ENV}
with vault_lock.locked(v, wait=0.2) as held:
    check(vault_lock.HELD_ENV not in os.environ, "the holder's own environment never carries the variable")
    env, fds = held.child_args(env0)
    if WINDOWS:     # no pass_fds: the hold passes as token:<hex>, matched against the record
        token_env = vault_lock.TOKEN_PREFIX + held.token
        check(bool(held.token) and env[vault_lock.HELD_ENV] == token_env and fds == (),
              "the helper builds env with the record's token and no descriptors")
        check(run_child(v, env) == "got it", "a child given the token skips the wait")
        env2, fds2 = vault_lock.child_args(v, env0)
        check(fds2 == () and env2[vault_lock.HELD_ENV] == token_env, "child_args(vault) finds the hold")
        wrong = dict(env0, **{vault_lock.HELD_ENV: vault_lock.TOKEN_PREFIX + "0" * 32})
        out = run_child(v, wrong)
        check(out.startswith("busy: vault busy"), "a token the record does not hold waits as normal", repr(out))
    else:
        check(env[vault_lock.HELD_ENV] == str(held.fd) and fds == (held.fd,), "the helper builds env and pass_fds")
        check(run_child(v, env, fds) == "got it", "a child given the descriptor skips the wait")
        env2, fds2 = vault_lock.child_args(v, env0)
        check(fds2 == (held.fd,) and env2[vault_lock.HELD_ENV] == str(held.fd), "child_args(vault) finds the hold")
        out = run_child(v, env)
        check(out.startswith("busy: vault busy"), "the variable without the descriptor waits as normal", f"{out!r} fd={held.fd}")
        stray = os.open(other / "stray", os.O_RDWR | os.O_CREAT, 0o600)
        try:
            wrong = dict(env0, **{vault_lock.HELD_ENV: str(stray)})
            check(run_child(v, wrong, (stray,)).startswith("busy: vault busy"),
                  "a descriptor for another file waits as normal")
        finally:
            os.close(stray)
    env3, fds3 = vault_lock.child_args(other, env0)
    check(fds3 == () and vault_lock.HELD_ENV not in env3, "another vault gets no descriptor")
check(vault_lock.child_args(v, env0)[1] == (), "outside the lock the helper passes nothing")
p = hold(v)
try:
    check(run_child(v, dict(env0, **{vault_lock.HELD_ENV: "9"})).startswith("busy:"),
          "a variable naming a closed descriptor does not skip the wait")
    if WINDOWS:
        check(run_child(v, env).startswith("busy:"), "a token from a released hold does not skip the wait")
finally:
    release(p)

section("The run entry")
script = HOOKS / "vault_lock.py"
probe = "import os,sys; fd=int(os.environ['DEVWB_VAULT_LOCK_HELD']); print(os.fstat(fd).st_size >= 0); sys.exit(3)"
run_name = "it runs the command with the variable and the descriptor, and returns its code"
if WINDOWS:     # no descriptor to pass: the variable carries a token instead
    probe = "import os,sys; print(os.environ['DEVWB_VAULT_LOCK_HELD'].startswith('token:')); sys.exit(3)"
    run_name = "it runs the command with the variable (a token), and returns its code"
r = subprocess.run([sys.executable, str(script), "run", str(v), "--wait", "2", "--who", "hook", "--",
                    sys.executable, "-c", probe],
                   capture_output=True, text=True, env=env0)
check(r.returncode == 3 and r.stdout.strip() == "True", run_name,
      f"{r.returncode} {r.stdout!r} {r.stderr!r}")
p = hold(v, "rename")
try:
    r = subprocess.run([sys.executable, str(script), "run", str(v), "--wait", "0.2", "--", "true"],
                       capture_output=True, text=True, env=env0)
    check(r.returncode == 75 and "vault busy" in r.stderr and f"pid {p.pid}" in r.stderr,
          "it exits 75 when busy, and says so on stderr", f"{r.returncode} {r.stderr!r}")
finally:
    release(p)
if WINDOWS:     # os.kill there is TerminateProcess with the signal number as exit code: no signal deaths
    skip("a command killed by a signal reads as the shell's 128+N", "Windows has no signal deaths")
else:
    r = subprocess.run([sys.executable, str(script), "run", str(v), "--wait", "2", "--",
                        sys.executable, "-c", "import os,signal; os.kill(os.getpid(), signal.SIGTERM)"],
                       capture_output=True, text=True, env=env0)
    check(r.returncode == 143, "a command killed by a signal reads as the shell's 128+N", str(r.returncode))
r = subprocess.run([sys.executable, str(script), "run", str(TMP / "nowhere"), "--", "true"],
                   capture_output=True, text=True, env=env0)
check(r.returncode == 2, "a missing vault exits 2", str(r.returncode))

section("Waits")
check(vault_lock.WAIT == 60.0 and vault_lock.wait_seconds() == 60.0, "the default wait is 60 s")
saved_wait = os.environ.get("DEVWB_LOCK_WAIT")
try:
    for raw, want in (("nan", 60.0), ("inf", 60.0), ("-inf", 60.0), ("junk", 60.0), ("-5", 0.0), ("2.5", 2.5)):
        os.environ["DEVWB_LOCK_WAIT"] = raw
        check(vault_lock.wait_seconds() == want, f"DEVWB_LOCK_WAIT={raw} waits {want} s", str(vault_lock.wait_seconds()))
finally:
    if saved_wait is None:
        os.environ.pop("DEVWB_LOCK_WAIT", None)
    else:
        os.environ["DEVWB_LOCK_WAIT"] = saved_wait
os.environ.pop("DEVWB_LOCK_WAIT", None)
check(vault_lock.effective_wait(30) == 30 and vault_lock.effective_wait(None) == 60.0, "without DEVWB_LOCK_WAIT a given wait is used as it is")
for bad_wait in (float("nan"), float("inf"), float("-inf"), -1.0):
    check(vault_lock.effective_wait(bad_wait) == 60.0, f"effective_wait({bad_wait}) falls back to the default", str(vault_lock.effective_wait(bad_wait)))
for raw in ("nan", "inf", "-inf", "-1", "junk", ""):
    check(vault_lock.parse_wait(raw, 7.0) == 7.0, f"parse_wait({raw!r}) falls back to the caller's default")
check(vault_lock.parse_wait("2.5", 7.0) == 2.5 and vault_lock.parse_wait("0", 7.0) == 0.0, "parse_wait keeps a finite, non-negative value")
saved_wait = os.environ.pop("DEVWB_LOCK_WAIT", None)
p = hold(v)
try:
    for raw in ("nan", "inf", "-1"):
        t0 = time.monotonic()
        r = subprocess.run([sys.executable, str(script), "run", str(v), "--wait", raw, "--", "true"],
                           capture_output=True, text=True, env=dict(env0, DEVWB_LOCK_WAIT="0.3"))
        check(r.returncode == 75 and time.monotonic() - t0 < 20, f"run --wait {raw} uses the default and gives up", f"{r.returncode} {r.stderr!r}")
finally:
    release(p)
    if saved_wait is not None:
        os.environ["DEVWB_LOCK_WAIT"] = saved_wait
os.environ["DEVWB_LOCK_WAIT"] = "2"
try:
    check(vault_lock.effective_wait(30) == 2 and vault_lock.effective_wait(1) == 1 and vault_lock.effective_wait(None) == 2,
          "DEVWB_LOCK_WAIT caps every given wait")
finally:
    os.environ.pop("DEVWB_LOCK_WAIT", None)
real = vault_lock._flock


def broken(*_a, **_k):
    raise OSError(errno.EIO, "I/O error")


vault_lock._flock = broken
if WINDOWS:     # no flock there: the seam is msvcrt.locking, which _try_lock calls instead
    import types
    real_msvcrt = vault_lock.msvcrt
    vault_lock.msvcrt = types.SimpleNamespace(LK_NBLCK=real_msvcrt.LK_NBLCK, LK_UNLCK=real_msvcrt.LK_UNLCK,
                                              locking=broken)
try:
    try:
        with vault_lock.locked(v, wait=0.2):
            check(False, "a flock error other than 'busy' propagates")
    except vault_lock.Busy:
        check(False, "a flock error other than 'busy' is not reported as busy")
    except OSError as exc:
        check(exc.errno == errno.EIO, "a flock error other than 'busy' propagates as the OSError")
finally:
    vault_lock._flock = real
    if WINDOWS:
        vault_lock.msvcrt = real_msvcrt

section("A killed holder")
p = hold(v)
if WINDOWS:     # no SIGKILL: Popen.kill is TerminateProcess
    p.kill()
else:
    os.kill(p.pid, signal.SIGKILL)
p.wait(timeout=10)
try:
    with vault_lock.locked(v, wait=5):
        check(True, "a killed holder frees the lock")
except vault_lock.Busy as exc:
    check(False, "a killed holder frees the lock", str(exc))

print(f"\n{PASS} passed" + (f", \033[31m{len(FAIL)} failed\033[0m" if FAIL else ""))
sys.exit(1 if FAIL else 0)
