#!/usr/bin/env bash
# SessionStart hook: pull the vault to latest once per session (startup|resume),
# so the whole session works from the latest remote state: a fetch with no lock, then a fast-forward
# under the vault lock (vault_lock.py), skipped with one line if the lock stays busy. Paired with vault-push.sh (SessionEnd),
# which commits and pushes once at the end: the skills themselves never pull, commit, or push.
#
# Fails open on every path: if anything is missing or goes wrong, exit 0 with no output so a
# hook bug can never delay or break the session.

set -u

# Vault resolution is shared by every hook: env var, the dev-workbook config file, the legacy
# ~/.claude file, then the default. See lib.sh.
# shellcheck source=hooks/lib.sh
# The merge phase (below) exits 3 rather than 0 on a fail-open path, so the hook never reports a
# fast-forward that did not run.
phase="${1-}"
. "$(dirname "$0")/lib.sh" 2>/dev/null || { [ "$phase" = merge ] && exit 3; exit 0; }
VAULT="$(resolve_vault)"

stranded=""

# claim_version — record this plugin's version in the vault (Projects/.dev-workbook-version) so
# that a session started before an upgrade, on this machine or another, finds a newer version
# recorded when it exits and leaves the indexes alone. Prints a notice when this session is the
# stale one. Needs Python; without it the guard is simply not armed.
claim_version() {
  local py script
  script="${CLAUDE_PLUGIN_ROOT:-${PLUGIN_ROOT:-$(dirname "$0")/..}}/hooks/vault_maintain.py"
  [ -f "$script" ] || return 0
  py="$(devwb_python)" || return 0
  "$py" "$script" --claim "$VAULT" 2>/dev/null
  return 0
}

# Need git; if absent, stay silent.
command -v git >/dev/null 2>&1 || { [ "$phase" = merge ] && exit 3; exit 0; }

# The merge phase, run only by this hook itself through run_locked (see the pull below): close the
# inherited lock descriptor before git runs, so a detached `git gc --auto` cannot keep the flock.
# Its argument is the fetched commit (a full hash), so the fast-forward does not depend on a
# remote-tracking ref the fetch may not have updated (a narrowed refspec, a URL remote).
# Exits 0 when the vault fast-forwarded or was already up to date, 3 when git refused or failed.
if [ "$phase" = merge ]; then
  release_lock_fd
  case "${2-}" in
    ''|*[!0-9a-f]*) exit 3 ;;
  esac
  git -C "$VAULT" merge --ff-only "$2" >/dev/null 2>&1 && exit 0
  exit 3
fi

# Skip if the vault is not a git work tree (mirrors the skills' "skip if not a git repo"). A local
# vault still gets its version claimed: a stale session on this machine is the same hazard.
if ! git -C "$VAULT" rev-parse --is-inside-work-tree >/dev/null 2>&1; then
  [ -d "$VAULT" ] && claim_version >/dev/null
  exit 0
fi

# Heartbeat: tells the skills the sync hooks are installed and ran this session, so they leave
# git to the hooks. Without a fresh one — a harness with no hooks — the skills sync themselves.
# It lives inside .git, so it is never committed or synced to another machine.
git_dir="$(git -C "$VAULT" rev-parse --absolute-git-dir 2>/dev/null)" \
  && date +%Y-%m-%dT%H:%M:%S > "$git_dir/dev-workbook-hooks" 2>/dev/null

# --- Wait for a session end still running in the background --------------------
# session-end.sh commits and pushes detached, so a quick relaunch can get here first. Hold the
# same lock for the rest of this hook: committing leftovers or pulling under a running commit
# would collide on git's index lock. The wait is bounded below this hook's own timeout; if it
# runs out, carry on as before rather than delay the session.
locked=""
acquire_end_lock "$VAULT" 12 && locked=1

# left — seconds for the next network step: what remains of this hook's 20-second timeout, less a
# margin, so a stalled connection ends in this hook's own message rather than a killed hook.
left() {
  local n=$((18 - SECONDS))
  [ "$n" -gt 2 ] && echo "$n" || echo 2
}

# lock_wait — seconds this hook may wait for the vault lock: at most 3, and never past the same
# 19-second mark, so a held lock cannot push the hook past its timeout.
lock_wait() {
  local n=$((19 - SECONDS))
  [ "$n" -gt 3 ] && n=3
  [ "$n" -lt 0 ] && n=0
  echo "$n"
}

# merge_wait — seconds to wait for the vault lock before the fast-forward: lock_wait, less the
# MERGE_SECS the fast-forward itself is given before the 19-second mark. Prints nothing when that
# time is already gone: a fast-forward cannot be cut short safely (a killed checkout leaves the
# working tree half-updated), so it is skipped rather than started late.
# MERGE_SECS is assumed, not enforced: a checkout that downloads (a Git LFS smudge filter) or runs a
# slow post-merge hook can take longer, holding the lock until it ends.
MERGE_SECS=3
merge_wait() {
  local n=$(( ${DEVWB_PULL_DEADLINE:-19} - SECONDS - MERGE_SECS ))
  [ "$n" -lt 0 ] && return 0
  [ "$n" -gt 3 ] && n=3
  echo "$n"
}

# --- Relay what the last session's exit had to say -----------------------------
# Session-end output reaches no one, so vault-push.sh records its warnings and they are reported
# here, once. Control characters are stripped: the text ends up in the agent's context.
# A session that ended under the pre-3.0 name wrote claudesidion-warnings; relay that too.
relayed=""
if wf="$(warnings_file "$VAULT")"; then
  for f in "$wf" "${wf%/*}/claudesidion-warnings"; do
    [ -s "$f" ] || continue
    relayed="${relayed:+$relayed }$(tr '\n' ' ' < "$f" | tr -d '\000-\037')"
    rm -f "$f"
  done
  [ -n "$relayed" ] && relayed="The last session's exit hook reported: $relayed"
fi

# --- Commit what a previous session left uncommitted ----------------------------
# A harness with no session-end event (or a cancelled one) leaves the session's writes
# uncommitted. Commit them now, before pulling, through the same owned-paths-only rules as the
# exit hook. Its messages are reported directly rather than relayed to the next session.
leftover=""
load_unmanaged "$VAULT"
if [ -n "$(git --literal-pathspecs -C "$VAULT" status --porcelain -- "${OWNED_ROOTS[@]}" ${UNMANAGED_DIRS[@]+"${UNMANAGED_DIRS[@]}"} 2>/dev/null)" ]; then
  before="$(git -C "$VAULT" rev-parse HEAD 2>/dev/null)"
  # The commit phase may wait up to lw seconds for the vault lock before the push starts, so the
  # push gets what is left after that wait, not what is left now.
  lw="$(lock_wait)"
  push_secs=$(( $(left) - lw ))
  [ "$push_secs" -gt 2 ] || push_secs=2
  said="$(DEVWB_PUSH_TIMEOUT="$push_secs" DEVWB_COMMIT_LOCK_WAIT="$lw" DEVWB_NO_RELAY=1 bash "$(dirname "$0")/vault-push.sh" </dev/null 2>/dev/null \
    | sed 's/^dev-workbook: //' | tr '\n' ' ' | tr -d '\000-\037')"
  if [ "$(git -C "$VAULT" rev-parse HEAD 2>/dev/null)" != "$before" ]; then
    leftover="Committed vault changes that were not yet committed (left by an earlier session, or made outside one)."
  fi
  leftover="${leftover}${said:+ ${said% }}"
  leftover="${leftover# }"
fi

# --- Flush stranded commits ---------------------------------------------------
# The SessionEnd push hook commits locally, then pushes over the network. Session teardown can
# cancel it in the gap between the two, leaving commits that exist only on this machine — the
# exact "user believes work is backed up when it is not" failure this plugin exists to prevent.
# SessionStart has no teardown pressure, so a flush here reliably recovers whatever the last exit
# stranded. Push before the pull below: these commits are already on the branch, so sending them
# first keeps the subsequent --ff-only honest instead of racing a remote that moved on.
#
# Only the plugin's own commits are flushed (push_blocker, lib.sh): a commit the user made and
# has not pushed, or one adding a secret-shaped file, stops the push and is reported instead.
if [ -n "$(git -C "$VAULT" log '@{upstream}..HEAD' --oneline 2>/dev/null)" ]; then
  n="$(git -C "$VAULT" rev-list --count '@{upstream}..HEAD' 2>/dev/null || echo some)"
  blocked="$(push_blocker "$VAULT" | tr -d '\000-\037')"
  if [ -n "$blocked" ]; then
    stranded="Vault has ${n} unpushed commit(s) and was not pushed: ${blocked}"
  elif net_git "$(left)" -C "$VAULT" push >/dev/null 2>&1; then
    stranded="Pushed ${n} vault commit(s) stranded by a previous session's cancelled exit hook."
  else
    stranded="Vault has ${n} unpushed commit(s) from a previous session and the retry failed; they remain local-only."
  fi
fi

# The pull is split so the network never holds the vault lock: fetch with no lock, then fast-forward
# under it. A fast-forward rewrites working-tree files, and another process's write could otherwise
# read a note just before it is replaced and write its stale copy back. Lock order: the session-end
# lock above, then the vault lock.
branch="$(git -C "$VAULT" symbolic-ref -q --short HEAD 2>/dev/null)"
remote=""
merge_ref=""
if [ -n "$branch" ]; then
  remote="$(git -C "$VAULT" config --get "branch.${branch}.remote" 2>/dev/null)"
  merge_ref="$(git -C "$VAULT" config --get "branch.${branch}.merge" 2>/dev/null)"
fi
behind=""
failed="Vault pull failed (offline, no remote, or non-fast-forward); working from local state."
if [ -z "$remote" ] || [ -z "$merge_ref" ]; then
  # A detached HEAD or a branch with no upstream: found before any network step.
  status="Vault pull skipped: the vault branch has no upstream; working from local state."
elif ! net_git "$(left)" -C "$VAULT" fetch "$remote" "$merge_ref" >/dev/null 2>&1 \
  || ! target="$(git -C "$VAULT" rev-parse -q --verify 'FETCH_HEAD^{commit}' 2>/dev/null)"; then
  # The upstream branch is fetched by name, as `git pull` did, and its commit read from FETCH_HEAD.
  status="$failed"
else
  # The merge phase exits 0 (fast-forwarded or up to date) or 3 (git refused), so any other status is
  # the wrapper's: 75 busy, a signal (128 and up) skips the merge, and anything else (74 without
  # Python, 126, 127, 1, 2) means no lock was taken, so the phase runs unlocked as vault-push.sh does:
  # every writer that takes the lock is Python.
  mw="$(merge_wait)"
  if [ -z "$mw" ]; then
    rc=124      # out of time: the fast-forward is not started
  else
    run_locked "$VAULT" "$mw" vault-pull "${BASH:-bash}" "$0" merge "$target"
    rc=$?
    case "$rc" in
      0|3|75|12[89]|1[3-9][0-9]|2[0-9][0-9]) ;;
      *) bash "$0" merge "$target"; rc=$? ;;
    esac
  fi
  case "$rc" in
    0)
      short="$(git -C "$VAULT" rev-parse --short HEAD 2>/dev/null || echo unknown)"
      status="Vault pulled to latest (${short})."
      ;;
    75)
      status="Vault fetched but not updated: another process holds the vault lock; the next session start updates it."
      ;;
    124)
      status="Vault fetched but not updated: the session start ran out of time before the fast-forward; the next session start updates it."
      ;;
    *)
      status="Vault fetched but the fast-forward was refused or stopped (local changes or a diverged branch); working from local state."
      ;;
  esac
  # The working tree is behind what was fetched: the version record other machines wrote is not in it
  # yet, so the claim below would compare against a stale one (and write it); skip it this time.
  [ "$rc" = 0 ] || behind=1
fi

# --- Merge in notes from background sessions that have ended ---------------------
# A background session cannot write the vault directly (see vault_spool.py), so it spools its
# notes; its own exit hook normally applies them. This catches a session whose exit hook never
# ran or ended without naming itself. After the pull, so the merge is against the latest notes;
# this session's exit commits the result.
spooled=""
if [ -n "$locked" ]; then
  spooled="$(apply_spool "$VAULT" "" "$(lock_wait)" | tr '\n' ' ' | tr -d '\000-\037')"
  spooled="${spooled% }"
fi

# After the pull, so a list another machine widened is seen: folders .dev-workbook.json lists but
# this machine has not approved are never committed or pushed here until the user approves them.
pending=""
names="$(unmanaged_names "$VAULT" --pending | tr '\n' ',' | tr -d '\000-\037')"
names="${names%,}"
if [ -n "$names" ]; then
  pending="Vault .dev-workbook.json lists folders this machine does not sync yet: ${names//,/, }. Check that you want them pushed from here, then run \`dev-workbook unmanaged --approve ${names//,/ }\` (quote a name with spaces)."
fi

# After the pull, so the comparison is against the version other machines recorded.
stale=""
[ -n "$behind" ] || stale="$(claim_version)"
[ -n "$locked" ] && release_end_lock "$VAULT"

emit_context "${relayed:+$relayed }${leftover:+$leftover }${stranded:+$stranded }${status}${spooled:+ $spooled}${stale:+ $stale}${pending:+ $pending}"

exit 0
