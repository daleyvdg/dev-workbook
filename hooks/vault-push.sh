#!/usr/bin/env bash
# Session-end step, run by session-end.sh: commit and push any pending vault changes once, at the
# end of the session. This is the counterpart to vault-pull.sh (SessionStart): the vault is pulled
# once at session start, written freely during the session, and flushed to the remote once here —
# the skills themselves never commit or push.
#
# Two phases, so a network push never holds the vault lock (vault_lock.py):
#
#   vault-push.sh          both: the commit phase under the vault lock, then the push phase
#   vault-push.sh commit   guards, selection, `git add`, commit. Exit 0: it committed, the push phase
#                          may run; exit 4: nothing new was committed, the push phase may still run
#                          (earlier commits may wait to be pushed); exit 3: it declined, do not push
#                          (a failed add or commit, a merge in progress, conflicts, a detached HEAD).
#                          Never exits 75.
#   vault-push.sh push     the push alone, with no lock held
#
# Both phases close an inherited vault-lock descriptor (DEVWB_VAULT_LOCK_HELD) and unset the variable
# before anything else, so a long-lived process they start (git gc --auto, fsmonitor, an ssh
# ControlPersist master) never keeps the flock, and the network push never runs under it. The holder
# (the `vault_lock.py run` wrapper below, closeout or the app) keeps holding its own copy.
#
# The commit phase waits DEVWB_COMMIT_LOCK_WAIT seconds (default 10; nan, inf, a negative or junk is
# the default) for the vault lock; if another writer still holds it, nothing new is committed this
# time (commits an earlier session left unpushed still go) and the next session end retries. Without
# Python, or when the lock wrapper itself fails (status 74, 126, 127, 1 or any other it cannot have
# got from the commit phase), the commit phase runs unlocked with one line saying so: every writer
# that takes the lock is Python, so a missing Python means none can be running, and a wrapper that
# fails must not turn into a silent no-commit. A signal death (status 128 and up) is not rerun: an
# unlocked rerun could interleave with the next lock holder.
#
# Fails open on every path: if anything is missing or goes wrong, exit 0 so a hook bug can never
# break the user's session teardown.

set -u

# Only the phases below exist; any other argument is a caller's mistake, not a case to fail open on.
case "${1-}" in
  ''|commit|push) ;;
  *) echo "usage: vault-push.sh [commit|push]" >&2; exit 2 ;;
esac

# Vault resolution is shared by every hook: env var, the dev-workbook config file, the legacy
# ~/.claude file, then the default. See lib.sh.
# shellcheck source=hooks/lib.sh
. "$(dirname "$0")/lib.sh" 2>/dev/null || exit 0
VAULT="$(resolve_vault)"

command -v git >/dev/null 2>&1 || exit 0

# Skip if the vault is not a git work tree (mirrors the skills' "skip if not a git repo").
git -C "$VAULT" rev-parse --is-inside-work-tree >/dev/null 2>&1 || exit 0

# --- Guards ------------------------------------------------------------------
# These are NOT fail-open cases. Fail-open covers a missing dependency (no git, no vault) —
# there, silence is correct. Here the vault is in a state where committing would destroy the
# user's in-progress work, so the hook declines and says why. Reporting is the whole point:
# a silent decline is indistinguishable from a silent commit.

# say <message> — one line to stdout, prefixed so it is attributable to this hook, and the same
# line in the warnings relay: session-end output reaches no one, so the next start reports it.
say() {
  local w
  printf 'dev-workbook: %s\n' "$1"
  [ -n "${DEVWB_NO_RELAY:-}" ] && return 0
  w="$(warnings_file "$VAULT")" && printf '%s\n' "$1" >> "$w" 2>/dev/null
  return 0
}

# push_if_safe <message on failure> — push the branch, unless push_blocker (lib.sh) finds an
# unpushed commit the plugin did not make, or one adding a secret-shaped file. Reports either.
push_if_safe() {
  local blocked err out rc
  blocked="$(push_blocker "$VAULT")"
  if [ -n "$blocked" ]; then
    say "vault not pushed: $blocked"
    return 0
  fi
  # Output goes through a file, not $(…): see net_git.
  out="$(mktemp "${TMPDIR:-/tmp}/dev-workbook-push.XXXXXX")" || out=""
  net_git "$PUSH_TIMEOUT" -C "$VAULT" push >"${out:-/dev/null}" 2>&1
  rc=$?
  err="$([ -n "$out" ] && cat "$out")"
  [ -n "$out" ] && rm -f "$out"
  [ "$rc" -eq 143 ] && err="push timed out after ${PUSH_TIMEOUT}s"
  if [ "$rc" -ne 0 ]; then
    case "$err" in
      *"rejected"*|*"fetch first"*|*"non-fast-forward"*)
        say "vault committed locally but the push was REJECTED — the remote has work you do not have."
        say "resolve with: git -C \"$VAULT\" pull --rebase   (your commit is safe locally until then)"
        ;;
      *)
        say "$1: ${err##*$'\n'}"
        ;;
    esac
  fi
  return 0
}

# --- Phases ------------------------------------------------------------------

# release_lock_fd (lib.sh) closes the inherited vault-lock descriptor at the start of both phases.

if [ "${1-}" = push ]; then
  release_lock_fd
  [ -n "$(git -C "$VAULT" remote 2>/dev/null)" ] || exit 0
  if [ -n "${DEVWB_COMMITTED:-}" ]; then
    push_if_safe "vault committed locally but the push failed"
  elif [ -n "$(git -C "$VAULT" log '@{upstream}..HEAD' --oneline 2>/dev/null)" ]; then
    # Nothing new locally, but an earlier push may have failed: flush the unpushed commits.
    push_if_safe "vault has unpushed commits from an earlier session and the retry failed"
  fi
  exit 0
fi

if [ -z "${1-}" ]; then
  unset DEVWB_COMMITTED
  commit_wait="$(wait_or_default "${DEVWB_COMMIT_LOCK_WAIT-}" 10)"
  run_locked "$VAULT" "$commit_wait" vault-push "${BASH:-bash}" "$0" commit
  rc=$?
  case "$rc" in
    0|3|4) ;;
    75)
      # Nothing new is committed, but commits an earlier session left unpushed still go: the push
      # phase needs no lock.
      say "vault changes are NOT committed this time: another process holds the vault lock. The next session end retries."
      rc=4 ;;
    12[89]|1[3-9][0-9]|2[0-9][0-9])
      # The commit phase (or the wrapper) was killed by a signal: a rerun without the lock could
      # interleave with the writer that takes the lock next, so stop here.
      say "vault changes are NOT committed this time: the commit step was stopped (status $rc). The next session end retries."
      exit 0 ;;
    *)
      # The wrapper failed (or Python is missing): run the commit phase unlocked, as without Python.
      say "the vault lock was unavailable (status $rc): committing without it."
      bash "$0" commit
      rc=$?
      ;;
  esac
  case "$rc" in
    0) export DEVWB_COMMITTED=1 ;;
    4) ;;
    *) exit 0 ;;                 # declined (3): the commit phase said why
  esac
  exec bash "$0" push
fi

[ "$1" = commit ] || exit 0

release_lock_fd

# An operation is in progress if git is holding any of these state files. Checked by
# `rev-parse --git-path` so this is correct inside a linked worktree or a submodule, where
# the state lives outside a literal .git directory.
in_progress=""
for state in MERGE_HEAD rebase-merge rebase-apply CHERRY_PICK_HEAD REVERT_HEAD; do
  p="$(git -C "$VAULT" rev-parse --git-path "$state" 2>/dev/null)" || continue
  [ -n "$p" ] || continue
  case "$p" in
    /*) ;;                     # already absolute
    *) p="$VAULT/$p" ;;        # --git-path may return a repo-relative path
  esac
  if [ -e "$p" ]; then
    case "$state" in
      MERGE_HEAD)                     in_progress="a merge" ;;
      rebase-merge|rebase-apply)      in_progress="a rebase" ;;
      CHERRY_PICK_HEAD)               in_progress="a cherry-pick" ;;
      REVERT_HEAD)                    in_progress="a revert" ;;
    esac
    break
  fi
done

if [ -n "$in_progress" ]; then
  say "vault has $in_progress in progress — not committing. Finish or abort it, then the next session will flush."
  exit 3
fi

# Unmerged paths, belt-and-braces. A conflicted merge is caught above by MERGE_HEAD, but a
# conflict can also be left behind after the state file is gone (e.g. a partly-resolved
# `git checkout --merge`), and committing one writes conflict markers into a note.
if [ -n "$(git -C "$VAULT" ls-files -u 2>/dev/null)" ]; then
  say "vault has unresolved conflicts — not committing. Resolve them, then the next session will flush."
  exit 3
fi

# Detached HEAD: a commit here is reachable from no branch, so the next checkout orphans it
# and gc eventually deletes it. The header says "never branch", so the only safe move is not
# to commit at all.
if ! git -C "$VAULT" symbolic-ref -q HEAD >/dev/null 2>&1; then
  say "vault is on a detached HEAD — not committing, since the commit would not be on any branch. Check out a branch to flush."
  exit 3
fi

# --- Work detection ----------------------------------------------------------

# Anything to do? Staged, unstaged, or untracked changes all count.
if [ -z "$(git -C "$VAULT" status --porcelain 2>/dev/null)" ]; then
  # Nothing new locally; an earlier push may have failed, which the push phase retries.
  exit 4
fi

# --- Selecting what to commit ------------------------------------------------
# Never `git add -A`. The vault is a directory on the user's disk, and anything sitting in it at
# session end is not necessarily something the plugin wrote or that the user wants published —
# a stray .env, a key, a scratch file. Two filters, both conservative:
#
#   1. Only paths the plugin's own conventions own (see is_owned_path). Anything else is
#      reported, not committed, so an unexpected file is surfaced rather than silently published.
#   2. Never anything matching a secret-shaped name, even inside an owned path. This list can
#      never be complete, which is why the vault also ships a .gitignore — but a partial guard
#      that catches the common cases beats none.
#
# core.quotepath=off is required throughout: without it git escapes non-ASCII bytes and quotes
# the whole path, so notes with em-dashes or arrows in their names never match.

# Paths deliberately not committed and not reported. Archived/ holds retired workspaces that are
# expendable by design; the plugin does not maintain them, so it neither publishes nor nags.
is_ignored_path() {
  case "$1" in
    Archived/*) return 0 ;;
    *) return 1 ;;
  esac
}

# is_owned_path and is_secret_path live in lib.sh, shared with the session-start flush.

load_unmanaged "$VAULT"

to_commit=()
skipped_unowned=()
skipped_secret=()

# Owned paths whose change is already fully staged (a blank worktree column, e.g. a `git rm`).
# They need no `git add` — which fails outright on a staged deletion, since the path is in
# neither the work tree nor the index — but they are still part of the commit.
staged_only=()

# classify <path> <worktree status> — route one concrete file path into one of the buckets.
classify() {
  local path="$1" wt="${2:-}"
  [ -n "$path" ] || return 0
  if is_ignored_path "$path"; then
    return 0
  elif is_secret_path "$path"; then
    skipped_secret+=("$path")
  elif is_owned_path "$path"; then
    if [ "$wt" = " " ]; then
      staged_only+=("$path")
    else
      to_commit+=("$path")
    fi
  else
    skipped_unowned+=("$path")
  fi
}

# -z gives NUL-delimited entries, immune to newlines in filenames. Status codes are the first
# two characters; the path follows after a space. A rename or copy is two entries, "R  new" and
# then the bare old path, which carries no status and must not be parsed as one. Either column
# can hold the R or C: the index column for a staged rename, the work-tree column for one git
# detects against an intent-to-add path. A rename's old side is a deletion that belongs in the
# same commit, so it is classified too — already staged (index-side) or still to add (work-tree).
#
# --untracked-files=all is essential: the default collapses a wholly-untracked directory into a
# single "?? dir/" entry, so a secret inside a new directory would never be inspected and the
# whole directory would be staged. Asking for every file means every file gets classified.
while IFS= read -r -d '' entry; do
  classify "${entry:3}" "${entry:1:1}"
  case "${entry:0:2}" in
    R?) IFS= read -r -d '' old; classify "$old" " " ;;
    ?R) IFS= read -r -d '' old; classify "$old" "D" ;;
    C?|?C) IFS= read -r -d '' _ ;;
  esac
done < <(git -C "$VAULT" -c core.quotepath=off status --porcelain -z --untracked-files=all 2>/dev/null)

# name_list <path>... — the paths for a report line: at most ten, each cut to 80 characters and
# quoted. These names are relayed into the next session's context, so a file name must not be a
# vehicle for a paragraph of text.
name_list() {
  local n=0 out="" p
  for p in "$@"; do
    n=$((n + 1))
    [ "$n" -le 10 ] || continue
    [ "${#p}" -le 80 ] || p="${p:0:77}..."
    out="${out:+$out, }\"$p\""
  done
  [ "$n" -le 10 ] || out="$out and $((n - 10)) more"
  printf '%s' "$out"
}

if [ "${#skipped_secret[@]}" -gt 0 ]; then
  say "not committing ${#skipped_secret[@]} file(s) that look like secrets: $(name_list "${skipped_secret[@]}")"
  say "if one of these belongs in the vault, add it to the vault's .gitignore or commit it yourself."
fi
if [ "${#skipped_unowned[@]}" -gt 0 ]; then
  say "not committing ${#skipped_unowned[@]} path(s) outside the vault's known folders: $(name_list "${skipped_unowned[@]}")"
fi

if [ "${#to_commit[@]}" -eq 0 ] && [ "${#staged_only[@]}" -eq 0 ]; then
  # Nothing the plugin owns changed. The push phase still flushes unpushed commits from an earlier session.
  exit 4
fi

# --- Commit and push ---------------------------------------------------------
# Single-line message, no body and no attribution trailer, on the current branch. Never branch.
#
# Failure here is reported, never swallowed. The whole point of this hook is that the user's notes
# reach the remote; a hook that fails silently leaves them believing work is backed up when it is
# not. That is the failure this plugin exists to prevent, so it is the one failure it must never
# reproduce.

date_stamp="$(date +%Y-%m-%d 2>/dev/null || echo session)"

# --literal-pathspecs throughout: a note named `a[1].md` or `:(glob)x` is a file name, not a pattern.
if [ "${#to_commit[@]}" -gt 0 ] && ! add_err="$(git -C "$VAULT" --literal-pathspecs add -- "${to_commit[@]}" 2>&1)"; then
  say "could not stage vault changes: ${add_err%%$'\n'*}"
  exit 3
fi

# The commit names its paths. A bare `git commit` takes the whole index, so anything already staged
# — a .env the user ran `git add` on, an unowned file — would be published by the very commit that
# just reported it was skipping them. With paths, it takes exactly the owned ones and leaves the
# rest of the index as it was.
if ! commit_err="$(git -C "$VAULT" --literal-pathspecs commit -m "vault: session updates ${date_stamp}" \
    -- ${to_commit[@]+"${to_commit[@]}"} ${staged_only[@]+"${staged_only[@]}"} 2>&1)"; then
  # Leaving the index staged is itself a change the user did not ask for: their next manual
  # `git commit` would sweep up whatever this hook staged. Unwind to the state we found.
  [ "${#to_commit[@]}" -eq 0 ] || git -C "$VAULT" --literal-pathspecs reset -q -- "${to_commit[@]}" >/dev/null 2>&1 || true

  case "$commit_err" in
    *"Author identity unknown"*|*"tell me who you are"*|*"empty ident"*)
      say "vault changes are NOT committed: git has no author identity configured."
      say "fix with: git -C \"$VAULT\" config user.name 'Your Name' && git -C \"$VAULT\" config user.email you@example.com"
      ;;
    *)
      say "vault changes are NOT committed: ${commit_err%%$'\n'*}"
      ;;
  esac
  exit 3
fi

# Committed. The push phase (`vault-push.sh push`) runs after this one releases the vault lock: a
# missing remote is a legitimate local-only vault, not a fault, and a rejected or failed push
# against a configured remote means the commit exists only on this machine, which the user needs
# to know about.
exit 0
