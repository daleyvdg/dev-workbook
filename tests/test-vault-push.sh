#!/usr/bin/env bash
# Regression tests for hooks/vault-push.sh (SessionEnd).
#
# These assert the behaviour the hook SHOULD have. Cases marked [T1.x] correspond to
# Pre-Release Plan tier-1 items and are EXPECTED TO FAIL until that item is fixed —
# they document the bug. Run with EXPECT_TIER1_FAILURES=0 once tier 1 is done.

. "$(dirname "$0")/lib.sh"

printf '\033[1mvault-push.sh\033[0m\n'

# ---------------------------------------------------------------------------
section 'Fail-open on missing preconditions (should already pass)'
# ---------------------------------------------------------------------------

run_hook_no_vault vault-push.sh
assert_eq 0 "$HOOK_RC" 'no vault configured: exit 0'
assert_empty "$HOOK_OUT" 'no vault configured: silent'

run_hook vault-push.sh "$TEST_TMP/does-not-exist"
assert_eq 0 "$HOOK_RC" 'vault path absent: exit 0'
assert_empty "$HOOK_OUT" 'vault path absent: silent'

v="$(build_vault plain --no-git)"
run_hook vault-push.sh "$v"
assert_eq 0 "$HOOK_RC" 'vault not a git repo: exit 0'
assert_empty "$HOOK_OUT" 'vault not a git repo: silent'

v="$(build_vault clean)"
before="$(commit_ct "$v")"
run_hook vault-push.sh "$v"
assert_eq 0 "$HOOK_RC" 'clean vault: exit 0'
assert_eq "$before" "$(commit_ct "$v")" 'clean vault: no empty commit'

v="$(build_vault garbage)"
run_hook vault-push.sh "$v" '{"not":"what it expects"'
assert_eq 0 "$HOOK_RC" 'garbage stdin: exit 0'

# ---------------------------------------------------------------------------
section 'Happy path'
# ---------------------------------------------------------------------------

v="$(build_vault happy)"
printf '# new\n' > "$v/Projects/added.md"
run_hook vault-push.sh "$v"
assert_eq 0 "$HOOK_RC" 'normal write: exit 0'
assert_contains "$(tracked "$v")" 'Projects/added.md' 'normal write: file committed'
assert_eq "" "$(gitq "$v" status --porcelain)" 'normal write: tree left clean'

# A note the user deleted with `git rm` is already staged and gone from the work tree. `git add`
# on it fails outright, which used to abort the whole commit and leave every change uncommitted.
v="$(build_vault push-staged-delete)"
printf '# old\n' > "$v/Projects/Old Index.md"
gitq "$v" add -A && gitq "$v" commit -qm 'add old' && gitq "$v" push -q
gitq "$v" rm -q "Projects/Old Index.md"
printf '# also edited\n' >> "$v/Projects/Note.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'Old Index.md' 'staged deletion: committed'
assert_eq "" "$(gitq "$v" status --porcelain)" 'staged deletion: other edits committed with it'
assert_not_contains "$HOOK_OUT" 'could not stage' 'staged deletion: no staging error'

v="$(build_vault push-staged-only)"
gitq "$v" rm -q "Projects/Note.md"
run_hook vault-push.sh "$v"
assert_eq "" "$(gitq "$v" status --porcelain)" 'only a staged deletion: still committed'

# With -z, git reports a staged rename as two records, "R  new" then the bare old path. Parsing
# the old path as a status line cut its first three characters off, so every rename was reported
# as a path outside the known folders ("jects/Old/Note.md").
v="$(build_vault push-staged-rename)"
gitq "$v" mv Projects Resources
run_hook vault-push.sh "$v"
assert_eq "" "$(gitq "$v" status --porcelain)" 'staged rename: committed'
assert_not_contains "$HOOK_OUT" 'outside the vault' 'staged rename: old path not reported as unowned'

# Session-end output reaches no one, so what the hook reports is also recorded for the next start.
v="$(build_vault push-relay)"
printf 'x\n' > "$v/stray.txt"
run_hook vault-push.sh "$v"
assert_contains "$(cat "$v/.git/dev-workbook-warnings" 2>/dev/null)" 'stray.txt' \
  'a reported problem is recorded for the next session start'

v="$(build_vault push-version)"
printf '2.3.0\n' > "$v/Projects/.dev-workbook-version"
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/.dev-workbook-version' \
  'the plugin version record is committed, so other machines see it'

# ---------------------------------------------------------------------------
section '[T1.1] Must not commit files the plugin did not write'
# ---------------------------------------------------------------------------

v="$(build_vault secrets)"
printf 'AWS_SECRET=hunter2\n' > "$v/.env"
printf '# note\n' > "$v/Projects/legit.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" '.env' '[T1.1] .env not committed'
assert_contains "$(tracked "$v")" 'Projects/legit.md' '[T1.1] legitimate note still committed'

v="$(build_vault keys)"
mkdir -p "$v/Projects"
printf -- '-----BEGIN PRIVATE KEY-----\n' > "$v/id_rsa"
printf 'x\n' > "$v/server.pem"
printf 'y\n' > "$v/api.key"
printf '# note\n' > "$v/Projects/legit.md"
run_hook vault-push.sh "$v"
t="$(tracked "$v")"
assert_not_contains "$t" 'id_rsa'    '[T1.1] id_rsa not committed'
assert_not_contains "$t" 'server.pem' '[T1.1] .pem not committed'
assert_not_contains "$t" 'api.key'   '[T1.1] .key not committed'

v="$(build_vault outside)"
printf 'scratch\n' > "$v/random-root-file.txt"
printf '# note\n' > "$v/Projects/legit.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'random-root-file.txt' \
  '[T1.1] unexpected root file outside known subtrees not committed'

# Non-ASCII filenames: without core.quotepath=off git quotes and escapes the whole path,
# so every note with an em-dash or arrow in its name silently fails to match the allowlist.
v="$(build_vault nonascii)"
printf '# a\n' > "$v/Projects/Kestrel ↔ Osprey role differences.md"
printf '# b\n' > "$v/Projects/ACME-1656 review — billing joins.md"
run_hook vault-push.sh "$v"
t="$(gitq "$v" -c core.quotepath=off ls-files)"
assert_contains "$t" 'Osprey' '[T1.1] non-ASCII filename (arrow) committed'
assert_contains "$t" 'billing joins' '[T1.1] non-ASCII filename (em-dash) committed'

# A filename containing a newline must not split the loop or leak a partial path.
v="$(build_vault newlinename)"
printf '# odd\n' > "$v/Projects/we$(printf '\n')ird.md" 2>/dev/null || true
run_hook vault-push.sh "$v"
assert_eq 0 "$HOOK_RC" '[T1.1] newline in filename: exit 0, no loop break'

# Secret inside an owned subtree is still refused — the blocklist matches on basename.
v="$(build_vault nestedsecret)"
mkdir -p "$v/Projects/app"
printf 'TOKEN=abc\n' > "$v/Projects/app/.env"
printf '# note\n' > "$v/Projects/app/notes.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" '.env' '[T1.1] secret nested in an owned path still refused'
assert_contains "$(tracked "$v")" 'Projects/app/notes.md' '[T1.1] sibling note in same dir still committed'
assert_contains "$HOOK_OUT" 'secret' '[T1.1] secret refusal is reported'

# Anything already staged outside the owned set stays out of the session commit: a bare `git
# commit` took the whole index, publishing the very files the hook said it was skipping.
v="$(build_vault prestaged)"
printf 'TOKEN=1\n' > "$v/.env"
printf 'private\n' > "$v/private.txt"
gitq "$v" add -f .env private.txt
printf '# edited\n' >> "$v/Projects/Note.md"
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/Note.md' '[T1.1] pre-staged: owned edit committed'
assert_not_contains "$(gitq "$v" show --name-only --format= HEAD)" '.env' '[T1.1] pre-staged .env: not committed'
assert_not_contains "$(gitq "$v" show --name-only --format= HEAD)" 'private.txt' '[T1.1] pre-staged unowned: not committed'
assert_contains "$(gitq "$v" diff --cached --name-only)" 'private.txt' '[T1.1] pre-staged unowned: left staged as found'

# Secret names are matched case-insensitively and cover the common key and credential files.
v="$(build_vault secretcase)"
mkdir -p "$v/Projects/X"
for f in SERVER.PEM .ENV .Env.local .envrc .git-credentials id_rsa.bak key.gpg x.ppk secrets.json; do
  printf 'x\n' > "$v/Projects/X/$f"
done
printf 'ssh-ed25519 AAAA\n' > "$v/Projects/X/id_ed25519.pub"
run_hook vault-push.sh "$v"
for f in SERVER.PEM .ENV .Env.local .envrc .git-credentials id_rsa.bak key.gpg x.ppk secrets.json; do
  assert_not_contains "$(tracked "$v")" "Projects/X/$f" "[T1.1] secret name refused: $f"
done
assert_contains "$(tracked "$v")" 'Projects/X/id_ed25519.pub' '[T1.1] a public key is not a secret'

# A note whose name is a glob is committed as itself.
v="$(build_vault globname)"
printf '# a\n' > "$v/Projects/a[1].md"
printf '# b\n' > "$v/Projects/a1.md"
gitq "$v" add Projects/a1.md && gitq "$v" commit -qm base && gitq "$v" push -q
printf 'more\n' >> "$v/Projects/a1.md"
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/a[1].md' '[T1.1] glob-named note committed'
assert_eq "" "$(gitq "$v" status --porcelain)" '[T1.1] glob-named note: tree clean'

# A user's own unpushed commit is not published by the session push.
v="$(build_vault foreigncommit)"
printf 'mine\n' >> "$v/Projects/Note.md"
gitq "$v" commit -qam "wip: private"
printf '# new\n' > "$v/Projects/New.md"
run_hook vault-push.sh "$v"
assert_eq 2 "$(git -C "$v" rev-list --count '@{upstream}..HEAD')" '[T1.1] foreign commit: nothing pushed'
assert_contains "$HOOK_OUT" 'did not make' '[T1.1] foreign commit: reported'

# A work-tree rename (git add -N) carries its old path in a second record; it is not a status line.
v="$(build_vault wtrename)"
printf 'same body\n' > "$v/Projects/xxHome.md"
gitq "$v" add Projects/xxHome.md && gitq "$v" commit -qm base && gitq "$v" push -q
mv "$v/Projects/xxHome.md" "$v/Projects/Moved.md"
gitq "$v" add -N Projects/Moved.md
run_hook vault-push.sh "$v"
assert_not_contains "$HOOK_OUT" 'ome.md' '[T1.1] work-tree rename: old path not misparsed'
assert_contains "$(tracked "$v")" 'Projects/Moved.md' '[T1.1] work-tree rename: new side committed'
assert_not_contains "$(tracked "$v")" 'xxHome.md' '[T1.1] work-tree rename: old side removed'

# Inherited GIT_DIR must not redirect the hook to another repository.
v="$(build_vault gitdir)"
other="$(build_vault gitdir-other)"
printf '# n\n' > "$v/Projects/N.md"
GIT_DIR="$other/.git" run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/N.md' '[T1.1] GIT_DIR inherited: the vault is still the one committed'

# A folder .dev-workbook.json lists as unmanaged is owned: everything in it is committed, and so is
# the settings file itself. A folder nothing lists is not.
v="$(build_vault unmanaged)"
mkdir -p "$v/HouseStyles/Acme" "$v/Unlisted"
printf '# PR\n' > "$v/HouseStyles/Acme/PullRequest.md"
printf '{"schema": 1}\n' > "$v/HouseStyles/Acme/profile.json"
printf '# stray\n' > "$v/Unlisted/Note.md"
printf '{"unmanaged": ["HouseStyles"]}\n' > "$v/.dev-workbook.json"
"$REPO_ROOT/bin/dev-workbook" unmanaged --vault "$v" --approve >/dev/null
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'HouseStyles/Acme/PullRequest.md' '[T1.1] unmanaged folder: note committed'
assert_contains "$(tracked "$v")" 'HouseStyles/Acme/profile.json' '[T1.1] unmanaged folder: any file committed'
assert_contains "$(tracked "$v")" '.dev-workbook.json' '[T1.1] .dev-workbook.json committed'
assert_not_contains "$HOOK_OUT" 'HouseStyles' '[T1.1] an unmanaged folder is not reported as unowned'
assert_not_contains "$(tracked "$v")" 'Unlisted/Note.md' '[T1.1] a folder nothing lists is not committed'

# Listed but not approved on this machine (as when a pull added it): never committed or pushed here,
# though the settings file itself is.
v="$(build_vault unapproved)"
mkdir -p "$v/Private" "$v/Spaced Out"
printf '# mine\n' > "$v/Private/Diary.md"
printf '# x\n' > "$v/Spaced Out/Note.md"
printf '{"unmanaged": ["Private"]}\n' > "$v/.dev-workbook.json"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'Private/Diary.md' '[T1.1] a listed but unapproved folder is not committed'
assert_contains "$(tracked "$v")" '.dev-workbook.json' '[T1.1] the settings file is committed regardless'

# A folder name with a space, once approved, is committed like any other.
printf '{"unmanaged": ["Spaced Out"]}\n' > "$v/.dev-workbook.json"
"$REPO_ROOT/bin/dev-workbook" unmanaged --vault "$v" --approve >/dev/null
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Spaced Out/Note.md' '[T1.1] an approved folder with a space in its name is committed'
assert_not_contains "$(tracked "$v")" 'Private/Diary.md' '[T1.1] a folder dropped from the list is not committed'

# Without the settings file, the same folder is just another folder the plugin doesn't own.
v="$(build_vault unlisted)"
mkdir -p "$v/HouseStyles/Acme"
printf '# PR\n' > "$v/HouseStyles/Acme/PullRequest.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'HouseStyles/Acme/PullRequest.md' '[T1.1] without .dev-workbook.json, HouseStyles/ is not committed'

# Archived/ is expendable: neither committed nor mentioned.
v="$(build_vault archived)"
mkdir -p "$v/Archived/old"
printf 'retired\n' > "$v/Archived/old/dead.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'Archived/' '[T1.1] Archived/ not committed'
assert_empty "$HOOK_OUT" '[T1.1] Archived/ change is silent (expendable by design)'

# ---------------------------------------------------------------------------
section '[T1.2] Must not commit mid-merge / mid-rebase'
# ---------------------------------------------------------------------------

v="$(build_vault conflict)"
printf 'base\n' > "$v/Projects/f.md"; gitq "$v" add -A; gitq "$v" commit -qm base
gitq "$v" checkout -q -b other
printf 'other\n' > "$v/Projects/f.md"; gitq "$v" commit -qam other
gitq "$v" checkout -q main
printf 'main\n' > "$v/Projects/f.md"; gitq "$v" commit -qam main
gitq "$v" merge other >/dev/null 2>&1   # conflicts on purpose
assert_file_exists "$v/.git/MERGE_HEAD" '[T1.2] fixture is genuinely mid-merge'
before="$(commit_ct "$v")"
run_hook vault-push.sh "$v"
assert_eq "$before" "$(commit_ct "$v")" '[T1.2] mid-merge: no commit made'
assert_file_exists "$v/.git/MERGE_HEAD" '[T1.2] mid-merge: MERGE_HEAD preserved (abort still possible)'
assert_not_contains "$(gitq "$v" show HEAD:Projects/f.md)" '<<<<<<<' \
  '[T1.2] mid-merge: conflict markers not committed'
assert_contains "$HOOK_OUT" 'merge' '[T1.2] mid-merge: says why it declined'

# A CLEAN merge in progress has no unmerged paths at all — MERGE_HEAD is the only signal.
# Without the state-file check the hook would silently conclude someone else's merge.
v="$(build_vault cleanmerge)"
printf 'a\n' > "$v/Projects/f.md"; gitq "$v" add -A; gitq "$v" commit -qm base
gitq "$v" checkout -q -b other
printf 'b\n' > "$v/Projects/g.md"; gitq "$v" add -A; gitq "$v" commit -qm o
gitq "$v" checkout -q main
printf 'c\n' > "$v/Projects/h.md"; gitq "$v" add -A; gitq "$v" commit -qm m
gitq "$v" merge --no-commit --no-ff other >/dev/null 2>&1
assert_eq 0 "$(gitq "$v" ls-files -u | grep -c . | tr -d ' ')" \
  '[T1.2] clean-merge fixture has no unmerged paths (status codes alone would miss it)'
before="$(commit_ct "$v")"
run_hook vault-push.sh "$v"
assert_eq "$before" "$(commit_ct "$v")" '[T1.2] clean merge in progress: no commit made'
assert_contains "$HOOK_OUT" 'merge' '[T1.2] clean merge in progress: says why'

v="$(build_vault cherry)"
printf 'x\n' > "$v/Projects/f.md"; gitq "$v" add -A; gitq "$v" commit -qm base
gitq "$v" checkout -q -b side
printf 'y\n' > "$v/Projects/f.md"; gitq "$v" commit -qam side
gitq "$v" checkout -q main
printf 'z\n' > "$v/Projects/f.md"; gitq "$v" commit -qam main
gitq "$v" cherry-pick side >/dev/null 2>&1
before="$(commit_ct "$v")"
run_hook vault-push.sh "$v"
assert_eq "$before" "$(commit_ct "$v")" '[T1.2] mid-cherry-pick: no commit made'

# ---------------------------------------------------------------------------
section '[T1.3] Must not commit on detached HEAD'
# ---------------------------------------------------------------------------

v="$(build_vault detached)"
printf 'second\n' > "$v/Projects/Note.md"; gitq "$v" commit -qam second
gitq "$v" checkout -q HEAD~1
printf '# written while detached\n' > "$v/Projects/orphan.md"
run_hook vault-push.sh "$v"
assert_empty "$(gitq "$v" symbolic-ref -q HEAD)" '[T1.3] fixture is genuinely detached'
assert_not_contains "$(tracked "$v")" 'orphan.md' \
  '[T1.3] detached HEAD: nothing committed to a dangling commit'
assert_contains "$HOOK_OUT" 'detached' '[T1.3] detached HEAD: says why it declined'

# ---------------------------------------------------------------------------
section '[T1.7] Failed commit must not leave the tree staged'
# ---------------------------------------------------------------------------

v="$(build_vault noidentity --no-identity --empty)"
printf '# note\n' > "$v/Projects/Note.md"
run_hook vault-push.sh "$v"
assert_eq 0 "$HOOK_RC" '[T1.7] no git identity: still exits 0'
assert_eq 0 "$(staged_ct "$v")" '[T1.7] no git identity: index left unstaged'
assert_contains "$HOOK_OUT" 'identity' '[T1.7] no git identity: says what went wrong'

# ---------------------------------------------------------------------------
section '[T1.8] Push failures must be surfaced'
# ---------------------------------------------------------------------------

v="$(build_vault noremote --no-remote)"
printf '# note\n' > "$v/Projects/added.md"
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/added.md' '[T1.8] no remote: commit still made locally'
assert_eq 0 "$HOOK_RC" '[T1.8] no remote: exit 0'

v="$(build_vault diverged)"
# Remote moves ahead of us, so our push is rejected non-fast-forward.
clone="$TEST_TMP/diverged.clone"
git clone -q "$TEST_TMP/diverged.remote.git" "$clone"
git -C "$clone" config user.email t@e.invalid; git -C "$clone" config user.name T
git -C "$clone" config commit.gpgsign false; git -C "$clone" config core.hooksPath /dev/null
# The clone must actually have the seed commit checked out, or "the remote moves ahead" below
# is a no-op and the push under test succeeds instead of being rejected.
[ -e "$clone/Projects/Note.md" ] || nope '[T1.8] diverged fixture: clone checked out' "clone is empty"
printf 'theirs\n' > "$clone/Projects/theirs.md"
git -C "$clone" add -A; git -C "$clone" commit -qm theirs; git -C "$clone" push -q
printf '# ours\n' > "$v/Projects/ours.md"
run_hook vault-push.sh "$v"
assert_contains "$HOOK_OUT" 'push' '[T1.8] diverged remote: push failure surfaced'

# A stalled push is stopped, not waited out: it would otherwise hold the end lock and freeze every
# session start meanwhile. The commit stays local for the next session start to push.
v="$(build_vault slow-push)"
r="$(git -C "$v" remote get-url origin)"
printf '#!/bin/sh\nsleep 6\n' > "$r/hooks/pre-receive"; chmod +x "$r/hooks/pre-receive"
printf '# slow\n' > "$v/Projects/slow.md"
start=$SECONDS
DEVWB_PUSH_TIMEOUT=1 run_hook vault-push.sh "$v"
assert_eq 1 "$([ $((SECONDS - start)) -le 3 ] && echo 1 || echo 0)" '[T1.8] a stalled push is stopped at its timeout'
assert_contains "$HOOK_OUT" 'timed out after 1s' '[T1.8] and the timeout is reported'
assert_contains "$(tracked "$v")" 'Projects/slow.md' '[T1.8] and the commit is kept locally'

# net_git on its own: a fetch from a remote that never answers ends at the deadline.
v="$(build_vault net-git)"
git -C "$v" config protocol.ext.allow always
git -C "$v" remote set-url origin 'ext::sleep 30'
start=$SECONDS
( . "$HOOKS/lib.sh"; net_git 1 -C "$v" fetch -q ) >/dev/null 2>&1
rc=$?
assert_eq 1 "$([ $((SECONDS - start)) -le 3 ] && echo 1 || echo 0)" 'net_git: a hung fetch is stopped at its deadline'
assert_eq 1 "$([ "$rc" -ne 0 ] && echo 1 || echo 0)" 'net_git: and reports failure'

# ---------------------------------------------------------------------------
section 'The vault lock: the commit phase takes it, the push phase does not'
# ---------------------------------------------------------------------------

v="$(build_vault locked)"
printf '# new\n' > "$v/Projects/locked.md"
before="$(commit_ct "$v")"
hold_vault_lock "$v"
DEVWB_COMMIT_LOCK_WAIT=0.3 run_hook vault-push.sh "$v"
release_vault_lock
assert_eq 0 "$HOOK_RC" 'lock held elsewhere: exit 0'
assert_eq "$before" "$(commit_ct "$v")" 'lock held elsewhere: nothing committed'
assert_contains "$HOOK_OUT" 'another process holds the vault lock' 'lock held elsewhere: one line says why'
assert_eq 1 "$(printf '%s\n' "$HOOK_OUT" | grep -c .)" 'lock held elsewhere: and only one line'
assert_contains "$(cat "$v/.git/dev-workbook-warnings" 2>/dev/null)" 'vault lock' 'lock held elsewhere: the line is relayed to the next start'
assert_eq "$(gitq "$v" rev-parse origin/main)" "$(gitq "$v" rev-parse HEAD)" 'lock held elsewhere: nothing pushed either'
# A busy lock still lets an earlier session's unpushed commit go: the push needs no lock.
v2="$(build_vault locked-stranded)"
printf '# old\n' > "$v2/Projects/old.md"
gitq "$v2" add Projects/old.md
gitq "$v2" commit -qm 'vault: session updates'
printf '# new\n' > "$v2/Projects/new.md"
hold_vault_lock "$v2"
DEVWB_COMMIT_LOCK_WAIT=0.3 run_hook vault-push.sh "$v2"
release_vault_lock
assert_not_contains "$(tracked "$v2")" 'Projects/new.md' 'lock held elsewhere: the new change is not committed'
assert_eq "$(gitq "$v2" rev-parse origin/main)" "$(gitq "$v2" rev-parse HEAD)" 'lock held elsewhere: an earlier unpushed commit is still pushed'
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/locked.md' 'the next unlocked run commits'
assert_eq "$(gitq "$v" rev-parse origin/main)" "$(gitq "$v" rev-parse HEAD)" 'and pushes'

# The commit phase alone: 0 committed, 4 nothing new but the push may run, 3 declined; never 75.
v="$(build_vault phase-commit)"
printf '# new\n' > "$v/Projects/phase.md"
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" commit >/dev/null 2>&1
assert_eq 0 "$?" 'the commit phase: exit 0 after committing'
assert_contains "$(tracked "$v")" 'Projects/phase.md' 'the commit phase: it committed'
assert_eq 1 "$(git -C "$v" rev-list --count '@{upstream}..HEAD')" 'the commit phase: and pushed nothing'
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" push >/dev/null 2>&1
assert_eq 0 "$(git -C "$v" rev-list --count '@{upstream}..HEAD')" 'the push phase: pushes it'
v="$(build_vault phase-clean)"
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" commit >/dev/null 2>&1
assert_eq 4 "$?" 'the commit phase: exit 4 on a clean tree (nothing new, the push may run)'
v="$(build_vault phase-declined)"
gitq "$v" checkout -q --detach
printf '# new\n' > "$v/Projects/phase.md"
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" commit >/dev/null 2>&1
assert_eq 3 "$?" 'the commit phase: exit 3 when it declines (a detached HEAD)'
v="$(build_vault phase-held)"
printf '# new\n' > "$v/Projects/phase.md"
hold_vault_lock "$v"
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" commit >/dev/null 2>&1
rc=$?
release_vault_lock
assert_eq 0 "$rc" 'the commit phase run directly does not take the lock itself, and never exits 75'

# An unknown argument is rejected, and nothing is committed.
v="$(build_vault bogus-arg)"
printf '# new\n' > "$v/Projects/bogus.md"
before="$(commit_ct "$v")"
err="$(HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" bash "$HOOKS/vault-push.sh" bogus 2>&1 >/dev/null)"
assert_eq 2 "$?" 'an unknown argument: exit 2'
assert_eq 'usage: vault-push.sh [commit|push]' "$err" 'an unknown argument: the usage line on stderr'
assert_eq "$before" "$(commit_ct "$v")" 'an unknown argument: nothing committed'

# A push stranded by an earlier session is still retried on a clean tree.
v="$(build_vault retry)"
printf 'again\n' >> "$v/Projects/Note.md"; gitq "$v" commit -qam 'vault: session updates 2026-01-01'
run_hook vault-push.sh "$v"
assert_eq "$(gitq "$v" rev-parse origin/main)" "$(gitq "$v" rev-parse HEAD)" 'a clean tree still pushes earlier unpushed commits'

# Without Python on PATH the commit still happens, unlocked.
nopy="$TEST_TMP/nopy-bin"
tools_only "$nopy" bash sh env git cat date sed tr head mkdir rm mktemp sleep kill find grep dirname pkill wc printf uname basename awk cut sort
v="$(build_vault nopython)"
printf '# new\n' > "$v/Projects/nopy.md"
HOOK_OUT="$(env -i ${OS_ENV[@]+"${OS_ENV[@]}"} PATH="$TOOLS_PATH" HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" "$TOOLS_BASH" "$HOOKS/vault-push.sh" 2>&1)"
assert_contains "$(tracked "$v")" 'Projects/nopy.md' 'with Python off PATH the commit still happens'
assert_eq "$(gitq "$v" rev-parse origin/main)" "$(gitq "$v" rev-parse HEAD)" 'and the push'

# --- the lock descriptor does not leak ------------------------------------------------------
lockfile_of() { HOME="$TEST_TMP/home.$$" python3 -c '
import sys; sys.path.insert(0, sys.argv[1])
import vault_lock; from pathlib import Path
print(vault_lock.lock_path(Path(sys.argv[2]))[0])' "$HOOKS" "$1"; }
lock_free() { HOME="$TEST_TMP/home.$$" python3 -c '
import sys; sys.path.insert(0, sys.argv[1])
import vault_lock; from pathlib import Path
try:
    with vault_lock.locked(Path(sys.argv[2]), wait=0.2): pass
except vault_lock.Busy: sys.exit(1)' "$HOOKS" "$1"; }

v="$(build_vault leak-commit)"
mkdir -p "$TEST_TMP/leak-hooks"
printf '#!/bin/sh\nsleep 20 >/dev/null 2>&1 </dev/null &\necho $! > "%s/leak.pid"\n' "$TEST_TMP" > "$TEST_TMP/leak-hooks/post-commit"
chmod +x "$TEST_TMP/leak-hooks/post-commit"
gitq "$v" config core.hooksPath "$TEST_TMP/leak-hooks"
printf '# new\n' > "$v/Projects/leak.md"
run_hook vault-push.sh "$v"
assert_contains "$(tracked "$v")" 'Projects/leak.md' 'leak: the commit happened'
for _ in 1 2 3 4 5 6 7 8 9 10; do [ -s "$TEST_TMP/leak.pid" ] && break; sleep 0.1; done
lock_free "$v"
assert_eq 0 "$?" 'a detached process started under the commit phase does not keep the lock'
kill "$(cat "$TEST_TMP/leak.pid" 2>/dev/null)" 2>/dev/null

v="$(build_vault leak-push)"
mkdir -p "$TEST_TMP/leak-push-hooks"
printf '#!/bin/sh\n{ [ -e /dev/fd/9 ] && echo fd-open || echo fd-closed; echo "env=${DEVWB_VAULT_LOCK_HELD-unset}"; } > "%s/leak-push.out"\n' "$TEST_TMP" > "$TEST_TMP/leak-push-hooks/pre-push"
chmod +x "$TEST_TMP/leak-push-hooks/pre-push"
gitq "$v" config core.hooksPath "$TEST_TMP/leak-push-hooks"
printf 'x\n' >> "$v/Projects/Note.md"; gitq "$v" commit -qam 'vault: session updates 2026-01-01'
lf="$(lockfile_of "$v")"
HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" DEVWB_VAULT_LOCK_HELD=9 bash "$HOOKS/vault-push.sh" push 9>>"$lf" >/dev/null 2>&1
assert_eq 'fd-closed
env=unset' "$(cat "$TEST_TMP/leak-push.out" 2>/dev/null)" 'the push phase runs without the lock descriptor and variable'
assert_eq 0 "$(git -C "$v" rev-list --count '@{upstream}..HEAD')" 'leak: and it pushed'

# Under an inherited lock the no-argument run still commits (run_locked sees the lock).
v="$(build_vault inherited2)"
printf '# new\n' > "$v/Projects/inh.md"
lf="$(lockfile_of "$v")"
HOME="$TEST_TMP/home.$$" python3 - "$HOOKS" "$v" "$HOOKS/vault-push.sh" <<'PY' >/dev/null 2>&1
import os, subprocess, sys
sys.path.insert(0, sys.argv[1])
import vault_lock
from pathlib import Path
with vault_lock.locked(Path(sys.argv[2]), who="app") as held:
    env, fds = held.child_args({**os.environ, "DEVWB_VAULT": sys.argv[2]})
    subprocess.run(["bash", sys.argv[3]], env=env, pass_fds=fds, timeout=60)
PY
assert_contains "$(tracked "$v")" 'Projects/inh.md' 'under a holder that passed its descriptor, the no-argument run commits'
assert_eq 0 "$(git -C "$v" rev-list --count '@{upstream}..HEAD')" 'and pushes'

# --- a failed wrapper is not a silent no-commit ----------------------------------------------
shim="$TEST_TMP/shim-bin"
tools_only "$shim" bash sh env git cat date sed tr head mkdir rm mktemp sleep kill find grep dirname wc printf uname basename awk cut sort
shim_run() { # <name> <python3 shim body>
  v="$(build_vault "$1")"
  printf '# new\n' > "$v/Projects/shim.md"
  # The shim passes the hooks' "is this Python 3?" probe, so the status under test is the lock
  # wrapper's own, not a python3 the hooks pass over.
  printf '#!/bin/sh\ncase "$*" in *version_info*) exit 0 ;; esac\n%s\n' "$2" > "$shim/python3"; chmod +x "$shim/python3"
  HOOK_OUT="$(env -i ${OS_ENV[@]+"${OS_ENV[@]}"} PATH="$TOOLS_PATH" HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" "$TOOLS_BASH" "$HOOKS/vault-push.sh" 2>&1)"
}
for spec in 'import-crash|exit 1' 'status-74|exit 74' 'status-126|exit 126' 'status-127|exit 127'; do
  shim_run "wrapper-${spec%%|*}" "${spec#*|}"
  assert_contains "$(tracked "$v")" 'Projects/shim.md' "wrapper ${spec%%|*}: falls back to an unlocked commit"
  assert_eq 1 "$(printf '%s\n' "$HOOK_OUT" | grep -c 'lock could not be taken\|lock was unavailable')" "wrapper ${spec%%|*}: one line says the lock was unavailable"
  assert_eq "$(gitq "$v" rev-parse origin/main)" "$(gitq "$v" rev-parse HEAD)" "wrapper ${spec%%|*}: and pushes"
done
# python failing at import for real
v="$(build_vault wrapper-import)"
printf '# new\n' > "$v/Projects/shim.md"
printf '#!/bin/sh\nexec /usr/bin/false\n' > "$shim/python3"
HOOK_OUT="$(env -i ${OS_ENV[@]+"${OS_ENV[@]}"} PATH="$TOOLS_PATH" HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" "$TOOLS_BASH" "$HOOKS/vault-push.sh" 2>&1)"
assert_contains "$(tracked "$v")" 'Projects/shim.md' 'python failing at start: the commit still happens'
# no Python at all: the commit runs unlocked, and one line says so
v="$(build_vault wrapper-no-python)"
printf '# new\n' > "$v/Projects/shim.md"
rm -f "$shim/python3" "$shim/python"
HOOK_OUT="$(env -i ${OS_ENV[@]+"${OS_ENV[@]}"} PATH="$TOOLS_PATH" HOME="$TEST_TMP/home.$$" DEVWB_VAULT="$v" "$TOOLS_BASH" "$HOOKS/vault-push.sh" 2>&1)"
assert_contains "$(tracked "$v")" 'Projects/shim.md' 'no python: the commit still happens'
assert_eq 1 "$(printf '%s\n' "$HOOK_OUT" | grep -c 'lock was unavailable')" 'no python: one line says the lock was unavailable'
# a commit step killed by a signal is not rerun without the lock
shim_run wrapper-signal 'exit 143'
assert_not_contains "$(tracked "$v")" 'Projects/shim.md' 'a signal-killed commit step: no unlocked rerun'
assert_eq 1 "$(printf '%s\n' "$HOOK_OUT" | grep -c 'commit step was stopped')" 'a signal-killed commit step: one line says so'
# a declined commit phase under a working wrapper does not push
v="$(build_vault wrapper-declined)"
gitq "$v" checkout -q --detach
printf '# new\n' > "$v/Projects/d.md"
run_hook vault-push.sh "$v"
assert_not_contains "$(tracked "$v")" 'Projects/d.md' 'a declined commit phase commits nothing'
assert_not_contains "$HOOK_OUT" 'lock' 'and is not reported as a lock problem'

# --- the push phase's message comes from the commit phase's own status -----------------------
v="$(build_vault msg-committed)"
printf '# new\n' > "$v/Projects/m.md"
mkdir -p "$TEST_TMP/msg-hooks"
printf '#!/bin/sh\nexit 1\n' > "$TEST_TMP/msg-hooks/pre-push"; chmod +x "$TEST_TMP/msg-hooks/pre-push"
gitq "$v" config core.hooksPath "$TEST_TMP/msg-hooks"
run_hook vault-push.sh "$v"
assert_contains "$HOOK_OUT" 'committed locally but the push failed' 'a run that committed says so when the push fails'
v="$(build_vault msg-other)"
gitq "$v" config core.hooksPath "$TEST_TMP/msg-hooks"
# another commit lands while the commit phase waits for the lock; this run commits nothing
hold_vault_lock "$v"
( printf 'other\n' >> "$v/Projects/Note.md"; gitq "$v" commit -qam 'vault: session updates 2026-01-01'; : > "$TEST_TMP/hold.release.$$" ) &
DEVWB_COMMIT_LOCK_WAIT=5 run_hook vault-push.sh "$v"
wait
release_vault_lock
assert_not_contains "$HOOK_OUT" 'committed locally but the push failed' 'a commit that landed while waiting is not reported as this run'"'"'s'
assert_contains "$HOOK_OUT" 'unpushed commits from an earlier session' 'it is reported as an earlier session'"'"'s'

# --- wait values -----------------------------------------------------------------------------
. "$HOOKS/lib.sh"
for raw in nan inf -1 -inf junk ''; do
  assert_eq 10 "$(wait_or_default "$raw" 10)" "DEVWB_COMMIT_LOCK_WAIT='$raw' falls back to 10"
done
assert_eq 0.3 "$(wait_or_default 0.3 10)" 'a finite wait is kept'
assert_eq 3 "$(wait_or_default 3 10)" 'an integer wait is kept'

finish
