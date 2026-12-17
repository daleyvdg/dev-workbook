#!/usr/bin/env bash
# Shared harness helpers. Sourced by each tests/test-*.sh.
#
# Every test runs against a throwaway vault under a temp dir. Nothing here may touch the user's
# real vault — build_vault always creates a fresh directory, and no helper accepts a path outside
# $TEST_TMP.

set -u

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
HOOKS="$REPO_ROOT/hooks"

PASS=0
FAIL=0
FAILED_NAMES=()


TEST_TMP="$(mktemp -d "${TMPDIR:-/tmp}/dev-workbook-tests.XXXXXX")"
trap 'rm -rf "$TEST_TMP"' EXIT

# ---------------------------------------------------------------------------
# Assertions
# ---------------------------------------------------------------------------

ok() { PASS=$((PASS + 1)); printf '  \033[32mok\033[0m   %s\n' "$1"; }

# skip <name> <why> — a case this platform cannot run; counted neither way.
skip() { printf '  \033[33mskip\033[0m %s (%s)\n' "$1" "$2"; }

# on_windows — true under Git Bash, MSYS2 or Cygwin.
on_windows() { case "$(uname -s)" in MINGW*|MSYS*|CYGWIN*) return 0 ;; esac; return 1; }

# tool_link <tool path> <link> — put a tool into a PATH folder of its own. A symlink, except under
# Git Bash, where `ln -s` copies and a copied bash.exe or awk.exe cannot load the MSYS runtime from
# beside its original: there a script that runs the original by its full path.
tool_link() {
  if on_windows; then
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$1" > "$2" && chmod +x "$2"
  else
    ln -sf "$1" "$2"
  fi
}

# tools_only <dir> <tool...> — set TOOLS_PATH to a PATH holding the named tools and whatever else
# is put in <dir>, but no Python, and TOOLS_BASH to the bash to run under it. Under Git Bash a
# folder of wrapper scripts can hang under `env -i`, and Git's own tool folders hold no Python, so
# there they follow the folder instead.
# shellcheck disable=SC2034  # TOOLS_PATH and TOOLS_BASH are read by the calling test
tools_only() {
  local dir="$1" c p; shift
  mkdir -p "$dir"
  if on_windows; then
    TOOLS_PATH="$dir:/usr/bin:/mingw64/bin"
    TOOLS_BASH="$BASH"
    return
  fi
  for c in "$@"; do
    p="$(command -v "$c" 2>/dev/null)" && [ -x "$p" ] && ln -sf "$p" "$dir/$c"
  done
  TOOLS_PATH="$dir"
  TOOLS_BASH="$dir/bash"
}

# OS_ENV — what `env -i` must keep for a native Windows program to run at all (git.exe cannot
# start its own helpers without SYSTEMROOT); empty elsewhere. Use: env -i "${OS_ENV[@]}" ...
OS_ENV=()
if on_windows; then
  for _var in SYSTEMROOT WINDIR TEMP TMP; do
    [ -n "${!_var-}" ] && OS_ENV+=("$_var=${!_var}")
  done
  unset _var
fi

# native_path <path> — the path as the OS spells it, for writing into a file a Windows program
# reads (a Python hook script, say): Git Bash converts paths in arguments and the environment, but
# not in a file's contents. Elsewhere the path as it is.
native_path() { if on_windows; then cygpath -m "$1"; else printf '%s\n' "$1"; fi; }

# os_pid <pid> — the pid the OS knows a shell process by. Under Git Bash $$ is an MSYS pid, and
# Windows (and Python there) knows the process by another number, /proc/<pid>/winpid.
os_pid() { if [ -r "/proc/$1/winpid" ]; then cat "/proc/$1/winpid"; else printf '%s\n' "$1"; fi; }

nope() {
  FAIL=$((FAIL + 1))
  FAILED_NAMES+=("$1")
  printf '  \033[31mFAIL\033[0m %s\n' "$1"
  [ $# -gt 1 ] && printf '       %s\n' "$2"
  return 0
}

assert_eq() { # want, got, name
  if [ "$1" = "$2" ]; then ok "$3"; else nope "$3" "want [$1], got [$2]"; fi
}

assert_contains() { # haystack, needle, name
  case "$1" in
    *"$2"*) ok "$3" ;;
    *) nope "$3" "expected to contain [$2], got [$(printf '%s' "$1" | head -c 200)]" ;;
  esac
}

assert_not_contains() { # haystack, needle, name
  case "$1" in
    *"$2"*) nope "$3" "expected NOT to contain [$2]" ;;
    *) ok "$3" ;;
  esac
}

assert_empty() { # value, name
  if [ -z "$1" ]; then ok "$2"; else nope "$2" "expected empty, got [$(printf '%s' "$1" | head -c 200)]"; fi
}

assert_file_exists() { # path, name
  if [ -e "$1" ]; then ok "$2"; else nope "$2" "missing: $1"; fi
}

assert_file_absent() { # path, name
  if [ -e "$1" ]; then nope "$2" "should not exist: $1"; else ok "$2"; fi
}

# ---------------------------------------------------------------------------
# Vault fixtures
# ---------------------------------------------------------------------------

# build_vault <name> [--no-git] [--no-identity] [--no-remote] [--empty]
# Echoes the vault path. Default: a git repo with an identity, a bare remote, and one commit.
build_vault() {
  local name="$1"; shift
  local do_git=1 identity=1 remote=1 seed=1
  while [ $# -gt 0 ]; do
    case "$1" in
      --no-git) do_git=0 ;;
      --no-identity) identity=0 ;;
      --no-remote) remote=0 ;;
      --empty) seed=0 ;;
    esac
    shift
  done

  local v="$TEST_TMP/$name"
  mkdir -p "$v/Projects"
  printf '# Notes\n' > "$v/Projects/Note.md"

  if [ "$do_git" -eq 1 ]; then
    git -C "$v" init -q
    git -C "$v" symbolic-ref HEAD refs/heads/main
    if [ "$identity" -eq 1 ]; then
      git -C "$v" config user.email "test@example.invalid"
      git -C "$v" config user.name "Test"
    else
      # --no-identity must mean git can find NO identity, not merely none set on this repo.
      # Otherwise git falls back to the global config (CI runners and most developer machines
      # have one), the commit succeeds, and the test asserts against the wrong failure. Empty
      # strings are what git itself treats as unset for this purpose.
      git -C "$v" config user.email ""
      git -C "$v" config user.name ""
    fi
    # Never let a developer's global hooks or signing config perturb a fixture.
    git -C "$v" config commit.gpgsign false
    git -C "$v" config core.hooksPath /dev/null

    if [ "$seed" -eq 1 ] && [ "$identity" -eq 1 ]; then
      git -C "$v" add -A >/dev/null 2>&1
      git -C "$v" commit -qm "seed" >/dev/null 2>&1
    fi
    if [ "$remote" -eq 1 ]; then
      local r="$TEST_TMP/$name.remote.git"
      git init -q --bare "$r"
      # `git init --bare` names the initial branch from init.defaultBranch, which is unset on a
      # stock Linux box (so: master) and commonly `main` on a developer's machine. The fixture
      # above pins the working repo to `main`, so without this the bare HEAD dangles at
      # refs/heads/master, `git clone` of this remote checks nothing out, and any test that
      # clones it silently tests nothing. Pin both ends instead of inheriting global config.
      git --git-dir="$r" symbolic-ref HEAD refs/heads/main
      git -C "$v" remote add origin "$r"
      if [ "$seed" -eq 1 ] && [ "$identity" -eq 1 ]; then
        git -C "$v" push -q -u origin main >/dev/null 2>&1
      fi
    fi
  fi

  printf '%s' "$v"
}

# run_hook <hook-name> <vault-path> [stdin-payload]
# Captures combined output; sets HOOK_RC. Always isolates HOME so the config-file tier
# cannot pick up the developer's real ~/.claude/obsidian-vault.
run_hook() {
  local hook="$1" vault="$2" payload="${3-}"
  local fake_home="$TEST_TMP/home.$$"
  mkdir -p "$fake_home"
  HOOK_OUT="$(printf '%s' "$payload" \
    | env -u COPILOT_CLI HOME="$fake_home" DEVWB_VAULT="$vault" bash "$HOOKS/$hook" 2>&1)"
  HOOK_RC=$?
  return 0
}

# run_hook_no_vault <hook-name> — no env var, no config file, isolated HOME.
run_hook_no_vault() {
  local hook="$1"
  local fake_home="$TEST_TMP/home.novault.$$"
  mkdir -p "$fake_home"
  # shellcheck disable=SC2034  # consumed by the sourcing suite
  HOOK_OUT="$(printf '' | env -u DEVWB_VAULT HOME="$fake_home" bash "$HOOKS/$hook" 2>&1)"
  # shellcheck disable=SC2034  # consumed by the sourcing suite
  HOOK_RC=$?
  return 0
}

# hold_vault_lock <vault> — hold the vault lock (hooks/vault_lock.py) in a background process, under
# the isolated HOME the hooks run with, until release_vault_lock. Returns once the holder says it
# holds it (the barrier), so no test sleeps to wait for it.
# The handshake is two plain files, not FIFOs: under Git Bash a FIFO is MSYS's own, and a Windows
# python.exe cannot read one as its stdin.
hold_vault_lock() {
  local out="$TEST_TMP/hold.out.$$" release="$TEST_TMP/hold.release.$$" line="" tries=200
  mkdir -p "$TEST_TMP/home.$$"
  rm -f "$out" "$release"
  HOME="$TEST_TMP/home.$$" python3 -c '
import os, sys, time
sys.path.insert(0, sys.argv[1])
import vault_lock
from pathlib import Path
with vault_lock.locked(Path(sys.argv[2]), who="rename"):
    with open(sys.argv[3], "w", newline="\n") as fh:
        fh.write("held\n")
    while not os.path.exists(sys.argv[4]):
        time.sleep(0.02)
' "$HOOKS" "$1" "$out" "$release" </dev/null &
  HOLDER_PID=$!
  while [ "$tries" -gt 0 ]; do
    [ -s "$out" ] && { read -r line <"$out"; break; }
    kill -0 "$HOLDER_PID" 2>/dev/null || break
    tries=$((tries - 1))
    sleep 0.05
  done
  [ "$line" = held ] || nope 'hold_vault_lock: the holder did not take the lock' "$line"
}

release_vault_lock() {
  : > "$TEST_TMP/hold.release.$$"
  wait "$HOLDER_PID" 2>/dev/null
  rm -f "$TEST_TMP/hold.out.$$" "$TEST_TMP/hold.release.$$"
}

# Convenience git queries against a fixture vault.
gitq()      { git -C "$1" "${@:2}" 2>/dev/null; }
head_msg()  { git -C "$1" log -1 --format=%s 2>/dev/null; }
commit_ct() { git -C "$1" rev-list --count HEAD 2>/dev/null || echo 0; }
staged_ct() { git -C "$1" diff --cached --name-only 2>/dev/null | grep -c . | tr -d ' '; }
tracked()   { git -C "$1" ls-files 2>/dev/null; }

section() { printf '\n\033[1m%s\033[0m\n' "$1"; }

finish() {
  printf '\n'
  if [ "$FAIL" -eq 0 ]; then
    printf '\033[32m%d passed\033[0m\n' "$PASS"
    exit 0
  fi
  printf '\033[31m%d failed\033[0m, %d passed\n' "$FAIL" "$PASS"
  for n in "${FAILED_NAMES[@]}"; do printf '  - %s\n' "$n"; done
  exit 1
}
