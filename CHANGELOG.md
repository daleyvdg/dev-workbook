# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

**What a breaking change means here.** This plugin's public surface is not an API — it is the
**layout it writes into your vault** and the **behaviour of the hooks**. A major version bump means
one of: a change to the workspace folder structure or note format that existing vaults would need
migrating for; a path the session-end hook used to commit no longer being committed (adding an owned path is minor); or a skill trigger changing so
that a phrase that used to invoke it no longer does. New skills, new hooks and additive frontmatter
are minor.

## [Unreleased]

## [4.2.0] — 2026-12-17

### Added

- **`/log-work` keeps the contribution summary current.** After the close-out, when the logged work carries a `Case study:` flag, starts a new major effort or changes an effort's outcome, it updates `Contributions/<project>.md` by summarize-contribution's Updating rules (or creates it when missing). Routine work is skipped, and the report line says which happened.
- **Ingesting a project seeds its contribution summary.** `ingest-project-docs` ends Step 5 by creating `Contributions/<Repo>.md` from the git history and the ingested sources, or updating an existing one; it is skipped when the user has no authored commits in the repo.
- **Windows, under Git Bash.** The hooks, the `dev-workbook` command and the desktop extension run on Windows with Git for Windows, Python 3 and jq; see the README's Windows section.
  - **Python.** The hooks and the command use the first of `python3`, `python` and `py` that runs Python 3, so the Microsoft Store's `python3` alias, which runs nothing, is passed over; `DEVWB_PYTHON` names one. `bin/dev-workbook` starts as a short `sh` launcher for the same reason, and `bin/devwb` is a script rather than a symlink.
  - **Line endings.** `.gitattributes` keeps every text file LF, whatever `core.autocrlf` says: a CRLF checkout broke every hook.
  - **Paths.** The Python tools read a Git Bash path (`/c/Users/me/Vault`) in a config file as `C:/Users/me/Vault`, and the hooks accept `C:\...` and `C:/...`; on Windows the Python tools take the home folder from `HOME`, as the hooks do.
  - **Text** is UTF-8 everywhere (`PYTHONUTF8=1`, explicit encodings on every `git` call), and the Python tools print `\n`-terminated lines that the hooks read without a stray `\r`.
  - **The vault lock** uses a byte-range lock where there is no `flock`, and a child inherits it by a token instead of a descriptor. Whether a lock holder or a background session is alive is asked of Windows directly: `os.kill(pid, 0)` there ends the process.
  - **Maintenance time limits** use a native timer where there is no `SIGALRM`, so a runaway topic pattern is still cut off.
  - **Hooks run in Git Bash**, never in WSL's `bash.exe`, which Windows would find first.
  - **The OpenCode adapter** runs the CLI through Git Bash on Windows, where Node cannot start a script by its first line.
  - **`log-command.sh`** reads its input in one go under Git Bash, where bash's `read` takes a pipe a byte at a time (6 s for a 3 MB prompt, now under 0.2 s).

## [4.1.0] — 2026-12-17

### Added

- **Group folders under `Projects/`.** A workspace may now live one level deeper, at `Projects/<Group>/<Name>/` (say `Work/` and `Personal/`), beside flat `Projects/<Name>/` workspaces. A group folder holds workspaces and is never one itself; deeper nesting is still refused. `context`, `brief`, `closeout`, `scan`, `split`, `rename`, the maintain hook's duplicate-name check and the desktop app's rename all accept the grouped form, and index rows link it as `[[<Group>/<Name>/Overview]]`. Close-out aliases a new TasksArchive link by the workspace's own folder and still recognises a link written before the workspace moved into its group. Scaffolding puts a new workspace in a group when the vault has group folders, picking the group from the user's own instructions or asking. Existing flat vaults need no migration.

## [4.0.0] — 2026-12-17

### Changed

- **Breaking: logging a session is now `/log-work`, and only `/log-work`.** "log progress", "update the vault", "wrap up" and "close out the session" no longer write anything; the agent says that `/log-work` does it. "record this decision" and "close this thread" still make their one specific write. The `manage-project-workspaces` description and the desktop app's instructions and `closeout` tool say the same, and the skill-description byte budget rises from 2,000 to 2,100 for the sixth skill.

### Added

- **`/log-work`, as a command or a step in a longer prompt.** The new `log-work` skill runs the whole manage-project-workspaces write route (context, workspace checks, the one-pass close-out) at `/log-work`'s position in the message, covering the work up to it, and reports in one line what it covered. Claude Code expands a slash command only at the very start of a prompt, so a `UserPromptSubmit` hook (`hooks/log-command.sh`) tells the agent to run the skill when the prompt holds `/log-work` as a word of its own anywhere in it. It stays silent for `/var/log`, `/login`, `/logs`, `a/log`, `key=/log`, `/log-work` in backticks and `/log-work` in a fenced code block (read as CommonMark does, so a one-line ```` ```snippet``` ```` is not a fence), matches byte-wise so the locale doesn't change the result, skips any prompt without `/log-work` before parsing it, reads the prompt with `jq` (then `python3`, then a `python` that is Python 3), and fails open: with no parser or no `awk` it writes one line to stderr and exits 0. A running session needs a restart to load the new hook. Harnesses without the hook (OpenCode, standalone skills) rely on the skill's description.

## [3.21.0] — 2026-12-04

### Added

- **`dev-workbook split --workspace Projects/<Name>`** finds groups of notes in a topic workspace that could be split off into a workspace of their own, and prints one JSON object, writing nothing. The nodes are the workspace's own notes, less its structural root files, logs, notes of an `index_types` type and generated notes; the edges are the `[[wikilinks]]` between them, resolved by path suffix (a link that adds no edge is counted under `dropped` as `excluded`, `other_workspace`, `ambiguous` or `broken`, so an empty result can be explained). It runs 50 label-propagation runs, keeps the edges whose ends share a group in at least 90% of them, and reports each connected group of at least 3 notes that holds at most half the workspace and has a cohesion of at least 0.8 as a candidate (groups that pass everything but have a cohesion of 0.6 to 0.8 are listed separately as `weaker`), with each note's `path`, `to` (its path inside the workspace, which is what the move puts under the new one), `title` and `type`. Notes under a symlinked folder, legacy and configured root notes and logs in a log folder of any spelling are left out; a note whose path has control, separator or invisible characters or a backslash is left out and counted as `skipped`, since the app's tools cannot pass its path on; links inside HTML comments add no edge, a link to an attachment is not counted, a note linking to the same note several times counts once, and a dotted note name such as `[[Release 2.1]]` links like any other, embedded or not. Of two halves that mirror each other only the more cohesive is reported, cohesion is rounded down so it never shows a bar it misses, and the runs stop early, with `runs` saying how many ran, if another would take the whole call past 90 s. The output is the same on every run. It refuses a repo workspace, a workspace with no row under `## Topic workspaces`, a path outside `Projects/`, a missing folder, a symlink and a folder without `.vault-config.json`.
- **App tool `find_splits`.** The Claude desktop app can ask for the split candidates of a topic workspace, read-only. The model proposes a name and a one-line description for each candidate, shows them with the notes, and only with the user's go-ahead creates the workspace with `create_workspace` and moves the notes one at a time with `rename_note`, stopping at the first error and saying which notes moved.

## [3.20.1] — 2026-12-04

### Fixed

- **The session-start pull now takes the vault lock.** v3.20.0 locked every vault writer except the pull, so a fast-forward could replace a note just after another process (an app tool on a second Desktop server, a coding agent's rename or delete) read it, and that process's stale write undid the pulled change. `vault-pull.sh` now fetches with no lock and fast-forwards under the vault lock, waiting at most 3 seconds. If the lock is busy the commits stay fetched but not merged, and the session context says "Vault fetched but not updated: another process holds the vault lock; the next session start updates it." A wrapper that fails falls back to an unlocked fast-forward, as the commit step does; a killed wrapper skips it and reports a failed pull. A fast-forward that could not finish before the hook's timeout is not started, and the merge step never reports success when it could not run. The upstream branch is fetched by name and its fetched commit fast-forwarded, as `git pull` did, so a narrowed fetch refspec still pulls. When the fast-forward is skipped or refused after a good fetch, the context says so rather than blaming an offline pull, and the version claim waits for the next start rather than comparing against a stale tree. A branch with no upstream (or a detached HEAD) now says so, instead of reporting an offline pull. Desktop's `start` sync runs the same hook, so the app gets the fix too.
- Maintenance, spool apply and the app now skip cleanly, with their existing warning, when the home directory cannot be found (the lock path raised the wrong exception type before, and maintain crashed).
- `vault-push.sh` rejects an unknown argument with a usage line and exit 2 instead of exiting 0.

## [3.20.0] — 2026-12-04

### Changed

- **One vault lock for every writer.** The CLI's rename and delete lock (a temp-dir file keyed by path) and the desktop app's own lock (an `O_EXCL` file counted abandoned after 300 seconds) did not know about each other, and maintenance and the session-end commit took neither, so an app write or a close-out could interleave with a rename, a session end could rewrite a note from a stale read mid-rename, and the commit could snapshot a half-done rename and push it. Now rename, delete, `qualify`, `closeout`, the app's tools, the spool merge, maintenance and the commit step all take one exclusive `flock` on `~/.local/state/dev-workbook/locks/vault-<device>-<inode>.lock`. It is keyed by the vault folder's device and inode, so a symlink or a case variant of the path names the same lock; it is never stale-broken (a holder that dies releases it, a live one keeps it); and a busy lock is reported with its holder, `vault busy: held by pid 123 (rename) since 14:02; retry`. A holder passes the lock to the CLI it starts by file descriptor, so the app's tools and a close-out's commit do not wait on themselves. Scripts wait up to 60 seconds (`DEVWB_LOCK_WAIT`, which also caps every shorter wait; a `nan` or `inf` wait anywhere, or a negative one given to a hook or the lock wrapper, is the default wait; a negative `DEVWB_LOCK_WAIT` means no wait) and the app's tools 30; maintenance (20 seconds), the spool merge (10; at most 3 at session start) and the commit (10; at most 3 at session start) skip with one line instead, and the next session end retries. The session-end lock is taken first, then the vault lock.
- `vault-push.sh` has a commit phase and a push phase (`vault-push.sh commit`, `vault-push.sh push`; with no argument, both), so a network push never holds the vault lock. Both phases close an inherited lock descriptor first, so a detached `git gc --auto` or an ssh control master started under the commit never keeps the lock, and the push never runs under it. The commit phase exits 0 when it committed, 4 when it committed nothing new but the push may still run, and 3 when it declined; a lock wrapper that fails (not just busy) now falls back to an unlocked commit with one line instead of skipping the commit silently, and whether the push says it committed comes from that exit status. Its output is otherwise unchanged.
- **The app's `start` and `end` syncs no longer hold the app lock**: the hooks they run take the session-end lock and the vault lock themselves.
- Old and new versions do not share a lock, so a session still running 3.19.x does not exclude a 3.20 one until it ends.

## [3.19.0] — 2026-12-04

### Added

- **`dev-workbook scan [--vault P] [--workspace Projects/<Name>]`** checks topic workspaces and prints one JSON object, writing nothing. For each workspace it reports the lint findings for the workspace's own notes (a nested workspace's notes belong to the nested one), `WorkspaceIndex.md` rows that don't match the folders (`topic-row-missing-folder`, `no-index-row`, `topic-row-no-about`, `unreadable-row`, `no-index`), and generated indexes or derived frontmatter that a maintain run would rewrite now (`stale-index`, `stale-meta`, `index-blocked`, `unmaintainable-meta`). It has a 90-second budget, gives a workspace that fails or runs out of time an `error` finding while the others still report, shows at most 50 findings per workspace and 200 in all with `total` and `shown` counts, and strips control characters from every string. It refuses a `--workspace` outside `Projects/`, one that is missing, not a workspace or a symlink, and a vault whose `Projects/` is a symlink.
- **App tool `scan_workspace`.** The Claude desktop app can check a topic workspace, or all of them, read-only. Each finding carries a `fix` worked out from the app's own refusal checks: `write_note` or `rename_note` where that tool would accept the note, "regenerated when the vault next syncs" for stale generated files, or "only a coding agent can fix this" with the reason. The model shows the counts, then the findings, and fixes one note at a time only with the user's go-ahead.

### Changed

- Internal: `lint` has a structured form that `dev-workbook lint` prints from, the maintainer's metadata and index writes go through one seam that can run dry, and `workspace_context` has a shared index-row parser that the topic-row parser is built on. The output of `lint`, `maintain` and `list_workspaces` is unchanged.

### Fixed

- **Maintenance skips a `.md` file that isn't UTF-8 text** instead of stopping that workspace's pass with an error, and **refuses to overwrite a generated-index path holding one**, as it does a hand-written index.

## [3.18.0] — 2026-12-03

### Added

- **`dev-workbook delete [--vault P] [--dry-run] PATH`** deletes one note with `git rm`, or refuses with a reason and changes nothing. It refuses paths outside the vault, anything under `Projects/` or `Contributions/`, unmanaged folders, the root `Home.md`, `TasksArchive.md` and `WorkPlanning.md`, an unversioned vault, and a note git does not track or that has uncommitted changes. It also refuses a note that current-state notes still link to or name in `supersedes:` / `superseded_by:`, and lists them. Links from history notes (`Log/`, `ProgressLog.md`, `TasksArchive.md`, `Archived/`) do not block and are listed after a successful delete. Links from unmanaged folders are not checked.
- **App tools `rename_note` and `delete_note`.** The Claude desktop app can now rename or move a note, rewriting its links, and delete a spent note under `Resources/`. Both take `dry_run`, follow the write rules, and ask the model to confirm with the user first. A delete rides the next sync commit, and its result gives the command that restores the note. Rename never moves a note out of `Projects/` or `Contributions/`, and never renames a root file, so a rename can't route around the never-delete rules. Link matching treats composed and decomposed Unicode spellings of a name as the same note.

### Changed

- `dev-workbook rename` and `dev-workbook delete` share one lock, waiting at most 60 seconds before answering "vault busy, retry". Rename's link matching moved into a shared matcher, which delete uses too.
- `dev-workbook rename` now also rewrites links with stray spaces inside the brackets (`[[ Old ]]`), treats composed and decomposed Unicode spellings of a name as the same note, matches unmanaged folder names in any letter case, quotes paths in its messages in backticks, and reports an OS or git failure as a one-line refusal. A rename that fails after the note has moved says how far the link rewrite got.

## [3.17.0] — 2026-12-01

### Added

- **Claude desktop app support.** A local MCP server (`app/server.py`, standard library only, Python 3.9 or later) ships as a Claude Desktop extension, `dev-workbook-<version>.mcpb`, built by `scripts/build_mcpb.py` and attached to each release. Desktop chat, Cowork included, can read status, log and close out sessions, and capture notes. Claude Code sessions are unchanged.
  - **Tools:**
    - `list_workspaces` lists the index's rows.
    - `workspace_brief` returns `dev-workbook brief`.
    - `read_note` returns a note and its version.
    - `write_note` creates, or replaces only the version that was read.
    - `closeout` runs `dev-workbook closeout`, then commits and pushes at once and reports whether the push worked.
    - `guide` serves the skills.
  - **Rules in every tool:** each tool's description and schema state its rules, because Desktop ignores a server's instructions.
  - **Write guard:**
    - writes only `.md` notes in the folders the session-end commit publishes
    - never logs, ProgressLog, the archive, generated indexes, unmanaged folders, `.git` or symlinks
    - nothing at all in a vault not set up for dev-workbook, or one claimed by a newer plugin version
  - **Sync:**
    - pulls before vault work, and again once the last pull is 10 minutes old
    - pushes after 5 quiet minutes (`DEVWB_APP_IDLE_MINUTES`) and when Desktop quits
    - a cross-process lock keeps Desktop's several server processes from syncing at once
- **Topic workspaces:** workspaces with no code repo, for a subject or project. Desktop chats are often about one, and the workspace is the only durable record connecting those chats.
  - **Index:** listed in their own `## Topic workspaces` table in `WorkspaceIndex.md`, which repo matching never reads.
  - **Layout:** the same as a repo workspace, with an Overview that has `**About:**` instead of a repo path (`templates/topic-workspace.md`).
  - **In the app:** `list_workspaces` marks each workspace `repo` or `topic`, and `create_workspace` makes a topic workspace after the chat confirms its name.
  - **For agents:** the skills use a topic workspace when the user names it, passing it as `--workspace`.
- **`app-surface.md`** in `manage-project-workspaces` maps each of the skills' shell steps onto the app's tools. `guide` opens with it.

### Fixed

- **`dev-workbook brief --workspace` with no `--repo` counts the named workspace's own commits.** It used to count commits in whichever repo it ran from. A topic workspace, or a repo not checked out on this machine, now has no commit facts.

## [3.16.0] — 2026-11-30

### Changed

- **`closeout.md` is 28% smaller** (14.8K → 10.6K bytes). It is read on nearly every vault write, and measured sessions spent more on it than on any other skill file. What only some writes need now has its own file, read only when it applies: decisions, superseding, closing threads, playbooks, diagrams and removing references (`note-types.md`), a vault that disagrees with the skill (`vault-conflicts.md`), and background-session staging (`background.md`). No rule changed.
- **A note write reads 6.6K of rules instead of about 17K.** The rules every write needs (current state versus history, writing style and length budgets, the five link forms, the frontmatter you write and the status values) moved from `structure.md` into one file, `writing-notes.md`, which `closeout.md` sends every write to. A new note or a rename also reads the naming and layout sections of `structure.md`, about 14.7K in all. `structure.md` keeps the rest of the contract: layout, naming, why links work and how to repair one, generated fields, closing threads, superseding decisions. No rule changed; `capture-notes` and `condense-vault` point at the new file.

## [3.15.0] — 2026-11-30

### Added

- **OpenCode 2 adapter** (`adapters/opencode/`), loaded with `"plugins": ["file:///path/to/dev-workbook/adapters/opencode"]` in `opencode.json`. Plain ESM with no dependencies, on OpenCode's V2 plugin API (2.4 or later).
  - Registers the five skills from the plugin's own folder, so their cross-skill links resolve. A skill already installed another way wins.
  - Runs `dev-workbook start` on a session's first model request, in the session's directory, and adds its output to every request from a cache. Subagent sessions are skipped.
  - Runs `dev-workbook end` once a session has been idle for 5 minutes (`idleMinutes` option), when it is deleted or archived, and when OpenCode exits.
  - Fails open: a missing or failing `dev-workbook` is logged once and never interrupts OpenCode.
- `tests/run.sh` runs `tests/test-*.mjs` suites with `node --test`, and skips them when `node` is missing.

## [3.14.0] — 2026-11-27

### Added

- **Unmanaged folders.** A `.dev-workbook.json` at the vault root can list top-level folders that belong to something else: `{"unmanaged": ["HouseStyles"]}`.
  - **Never changed:** no maintenance, no naming lint, no condensing, no renaming or link rewriting. Notes in it resolve only by their full path, so a template can't make a bare wikilink ambiguous or trip the duplicate-name check. A `.vault-config.json` inside one doesn't make it a workspace.
  - **Synced once approved on this machine** with `dev-workbook unmanaged --approve [NAME ...]`: committed and pushed with the session, staged by background sessions, and counted as the plugin's own by the first-run check.
    - The approval is kept in the vault's git directory, shared by its worktrees, so a list widened by a pull from elsewhere never makes this machine push a folder it wasn't asked to. Session start names any folder waiting for approval, in the command to approve it.
    - Approvals add up.
    - A git error (timeout, missing git, safe-directory refusal) syncs nothing extra; it never counts as "not a git vault".
    - A malformed settings file refuses approval rather than clearing it.
    - The settings file itself is committed.
  - **Entries** are matched in any letter case. Refused, with a warning: nested paths, dot-folders, symlinked folders, names with a leading or trailing space, and the plugin's own `Projects`, `Resources`, `Contributions` and `Archived`. A malformed, oversized or symlinked settings file is ignored with a warning and never crashes a hook.
  - The condense reminder and the size check skip unmanaged folders, since neither may act on them.
- **Spec notes.** The new `spec` type lives in a workspace's `Specs/` folder. It's the agreed plan a build follows.
  - Statuses: `draft`, `approved`, `built`, `in-review` and `abandoned`.
  - Frontmatter adds `profile:` (house style) and `request:` (MR/PR).
  - Lint requires Problem, Acceptance criteria, Decisions, Out of scope, Open questions and Steps.
  - A spec is named after its ticket note plus `Spec` (`1234-NaturalSortSpec`), or `<Subject>Spec`, so a link to the ticket note never resolves to the spec. There is a template in `templates/spec.md`.

### Changed

- **`HouseStyles/` is no longer synced by name.** 3.10.0 hard-coded it. To keep syncing it, list it in `.dev-workbook.json` and run `dev-workbook unmanaged --approve`; nothing in the plugin names it any more.
  - Under the policy above, dropping a committed path is a major change. This release makes an exception: the folder was added in 3.10.0, earlier the same day, and has one known user. Add the settings file before updating.
- **The session-start leftover check** uses literal pathspecs, and covers the pre-2.0 `Tasks Archive.md` and `Work Planning.md` again, as the push hook already did.

## [3.13.0] — 2026-11-27

### Added

- **Codex and GitHub Copilot CLI support.** Both install the plugin, hooks included, from the existing marketplace; the README's "Other coding agents" section has the commands. Verified by running both CLIs against a probe plugin.
- `dev-workbook ref <skill>/<path> [--section <heading>]` prints a file from the plugin's skills, so a skill installed on its own (for example in `~/.agents/skills`) can still read the files it links to in other skills. The four skills with such links say so.
- `dev-workbook start --format copilot`.

### Fixed

- **Session-start context now reaches Copilot CLI.** Copilot reads only a top-level `additionalContext` and ignored the hooks' output; the hooks now detect it (`COPILOT_CLI=1`) and print that shape. Output under Claude Code and Codex is unchanged — Codex drops output that carries both shapes, so the hooks never print both.
- The hooks find the plugin through `PLUGIN_ROOT` when `CLAUDE_PLUGIN_ROOT` is not set.
- The network time limit added in 3.12.0 no longer prints `Terminated: 15` on stderr after every pull, or leaves a `sleep` process behind for up to 20s.

## [3.12.0] — 2026-11-27

### Changed

- **Skills pre-approve the plugin's own command.** Each skill declares `allowed-tools: Bash(dev-workbook *)`, so its `context`, `brief`, `closeout`, `rename` and `stage` calls run without a permission prompt during the turn that invokes the skill. The README's new setup step shows how to add the vault as an additional directory to stop the remaining prompts.

### Fixed

- **Notes with an empty frontmatter value are maintained again.** The decision and playbook templates write `tickets: []`, but the emitter dropped empty values, so no such note survived the round-trip check and maintenance skipped it on every run, with a line of output each time (261 notes in one real vault). Empty values are now written back as read, and those notes get their derived `project`, `topics` and `tags`. The first session end after updating fills them in.
- **Hostile or unusual notes no longer stall maintenance or the context call.** Several patterns took quadratic time: the task-box and `Next`/`Did` patterns on a long run of blank lines (a 1 MB note took about an hour), and both wikilink patterns on a run of `[` (40 KB took 8.5 s, and in the workspace index it stalled every skill's `dev-workbook context` call). All are linear now.
- **Index maintenance has a time budget.** A run stops after 10 seconds instead of holding the session-end lock indefinitely, which also stopped that session's push and made the next session start wait. Topic patterns from `.vault-config.json` are compiled once per run, and one that takes over 0.25 s on a note is skipped for the rest of the run. Both are reported at the next session start.
- **A stalled push or pull no longer hangs a hook.** The session-end push stops after 20 seconds and keeps its commit for the next session start; the session-start hook fits its pushes and pull within its own 20-second timeout, so it reports a slow network instead of being killed.

## [3.11.0] — 2026-11-27

### Security

- **The session commit takes only the plugin's paths.** It named no paths, so anything already staged in the vault — a `.env`, a file outside the owned folders — went into the commit the hook had just said was skipping it. It now commits its selected paths by name (as literal names, so `a[1].md` is a file, not a pattern) and leaves the rest of the index as it was.
- **The hooks push only the plugin's own commits.** A push sends the whole branch, so a commit you made in the vault and had not pushed went out with the next session's. The session-end push and the session-start flush now push only when every unpushed commit is a `vault: session updates` or `condense vault:` commit and none adds a secret-shaped file; otherwise they say why and leave the branch for you.
- **Secret-shaped names are matched in any letter case, and the list is longer**: `.ENV` and `KEY.PEM` are caught (macOS file names are case-insensitive), as are `.envrc`, `.git-credentials`, `.pypirc`, `*.ppk`, `*.gpg`, `*.asc`, `*.kdbx`, `*.jks`, `id_rsa*` (not `*.pub`) and `secrets.*`. `assets/vault-gitignore` lists the same.
- **Nothing writes through a symlink.** Git stores symlinks, so one can arrive with a pull. The version record (`Projects/.dev-workbook-version`) and the generated indexes followed one to any file on disk, and an index could be created outside the vault; the spool accepted a symlinked note pointing at `.git/config`. All now refuse and report. `dev-workbook rename` also refuses a path outside the vault (absolute, `..`, a dot-directory or through a symlink), which could otherwise move a file out of the vault or pull one in to be published.
- **Writes are atomic.** The maintenance pass and link rewriting replace a note in one step, so an interrupted run cannot leave a truncated note, and the metadata refresh no longer overwrites an edit saved while it ran.
- **`dev-workbook rename` moves before it rewrites.** A failed move (a note named like an option, now passed after `--`) left every link already rewritten; now nothing is touched unless the move succeeds.
- **Config and note text stay on their own line.** A newline in a topic's name or gloss can no longer inject lines into a generated index; lint and maintenance output, relayed file names and the token report's repo column are cut to one line; `dev-workbook context` escapes invisible and bidi characters.
- **Skills quote untrusted names.** Every command a skill gives with a note name, path or ticket key now single-quotes it, the close-out heredoc uses a delimiter a note cannot contain, the manual (`sync=self`) close-out calls `dev-workbook end` instead of committing by hand, and condense-vault commits only the paths its run changed instead of `git add -A`.
- **Hardening:** an inherited `GIT_DIR` / `GIT_WORK_TREE` no longer redirects the hooks to another repository; a relative vault path in an environment variable or config file is refused instead of resolving inside the repo you opened (`~` in an env var is now expanded); a session id of `.` or `..` is refused; a stale end lock is taken over without racing; the rename lock file is opened without following symlinks; a quiet background session's spool is kept after it is applied, so a later write is not lost; and a workspace name with a trailing newline is refused.

## [3.10.0] — 2026-11-27

### Added

- **`HouseStyles/` is an owned vault folder.** The optional root folder where the companion clean-docs plugin keeps house-style profiles is now committed and pushed by the session hooks (templates and `profile.json` alike), committed by the manual `sync=self` close-out, accepted by the spool, and counted as plugin-made by the first-run consent check. Vaults without the folder are unaffected.
- **Vault upkeep leaves `HouseStyles/` alone**: the naming lint skips it and condense-vault never condenses, renames or deletes it, since a profile names its templates by file.

## [3.9.1] — 2026-11-23

### Changed

- **A close-out no longer writes to a workspace found only by repo name.** When another checkout holds the indexed path (`match=basename`), `reference/closeout.md` has the skill confirm the workspace before its first write and pass it as `--workspace`; `dev-workbook closeout` without `--workspace` refuses such a match before any write, in every sync mode, so neither its own `--commit` nor the session-end hook can push a guess.
- **The skill bodies no longer name a markdown viewer as an example** of the vault (capture-notes, manage-project-workspaces, the writing conventions). Passages about how specific viewers behave are kept.

### Fixed

- **condense-vault no longer contradicts thread closing**: a `done` thread that still holds its item lists, or an open thread with every item ticked, is closed through the `unclosed-thread` step (the full "Closing a thread" procedure, leftover items reported) instead of being kept as goal plus done list.
- **`tests/test-session-hours.py` passes across a DST change**: test times took today's UTC offset instead of the one in force on their own date, so the midnight-crossing case failed when run outside summer time.

## [3.9.0] — 2026-11-23

### Added

- **`dev-workbook brief` reads a workspace in one call.** It replaces the separate reads of the Overview, `ThreadsIndex.md`, the top of `ProgressLog.md` and the newest log (and the git check that the workspace is current): it prints the `context` facts, the current focus, `## Next up`, the open threads, the newest three progress lines and the latest log, plus `last_log`, `last_commit` and `commits_since_log`. Read-only, always exits 0 and always ends with `## end`. Every vault line is printed `│ `-prefixed with control and format characters stripped, so vault text cannot forge a heading. `--workspace Projects/<Name>` names the workspace explicitly.
- **`dev-workbook closeout` does the mechanical part of a close-out in one call.** It replaces the hand-written day's log, ProgressLog line and TasksArchive row, and with `--commit` (when `sync=self`) the maintain, commit and push steps. The clauses come as JSON on stdin through a quoted heredoc, never as shell arguments. It merges into an existing log without duplicating clauses, places the ProgressLog line newest first, fits the TasksArchive row to the file as it is (padded cells, existing aliases, unsorted months), is byte-idempotent, never prints vault text, refuses with exit 3 before any write, and in a background session writes through the spool or refuses. `--dry-run` writes nothing.
- **`tests/test-workspace-brief.py` and `tests/test-workspace-closeout.py`** pin both commands, including fencing, refusals, idempotence, background staging and `--commit` against a bare remote.

### Changed

- **`reference/read.md` runs `brief` first** and falls back to the file reads when the command is unavailable, fails, sets `error=` or prints no `## end`. It grew by 518 bytes (5,085 to 5,603).
- **`reference/closeout.md` ends a close-out with one `closeout` call** and shrank by 1,708 bytes (16,081 to 14,373). The mechanics the command now does moved to the new `reference/closeout-manual.md`, which is read only on fallback: the TasksArchive layout, the log merge layout and ProgressLog placement, the `sync=self` git steps and the log, progress-log and tasks-archive template rows. What to write (clause rules, terse archive clauses, case-study flags, the session's start date) stays.
- **`ingest-project-docs` writes its day's log with `closeout`**, by hand as the fallback.
- The effect on real sessions is to be measured with `dev-workbook tokens` once there are 3.9.0 sessions; the byte figures above are static.

## [3.8.0] — 2026-11-23

### Added

- **`dev-workbook tokens` measures what the plugin costs in real sessions.** It reads the local Claude Code transcripts (every repo by default, or one repo and its worktrees with `--repo`) and reports, per session: skill text injected on load, the always-loaded skill descriptions, text re-injected after compaction, reads of the plugin's skill files, calls into the vault and their results, SessionStart hook output, and token totals. `--by version` summarizes skill, description, skill-file-read, vault and hook figures by plugin version; re-injected text and token totals stay in the per-session rows and `--json`. It prints sizes, counts, dates, skill names and versions, and never transcript text.
- **What the figures mean.** Every record is counted once by its ID, so the copies of earlier records that a resumed session or a subagent carries add nothing; sessions are read oldest first, so the original keeps what it did. Each distinct dev-workbook description line counts once per session, though subagents and resumes receive their own skill listing. "ref" bytes are reads of the installed skill files: reference files, and `SKILL.md` when the agent reads it again by path. "In context" bytes are the bytes the transcript holds, which for a large tool result is the short preview that reached the model. Bytes are attributed by text size; token usage counts the whole context on every turn, so it is shown only as per-session totals. "est. tokens" is plugin bytes divided by 4. Hook output cannot be split by plugin, because the record names only the event, so it is the SessionStart total for all plugins. Sessions run from inside the vault are left out. The p90 is shown only when a group has 10 or more sessions.
- **`tests/test-session-tokens.py`** pins the counting rules against fixture transcripts, including that a planted secret never reaches stdout or stderr.

### Baseline

Median per session, from this machine's transcripts on 2026-11-23, grouped by the plugin version of the session's first dev-workbook skill load (`unknown`: vault calls but no skill load). Bytes in context, with p90 in brackets.

| Version | n | skill B | desc B | ref B | vault calls | vault result B | hook B (all plugins) | plugin B | est. tokens |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 3.0.2 | 51 | 30919 (p90 31121) | 1617 (p90 2760) | 3131 (p90 22862) | 9 (p90 25) | 12583 (p90 47817) | 33 (p90 397) | 36446 (p90 74343) | est. 9111 |
| 3.1.0 | 37 | 31718 (p90 31843) | 2760 (p90 2760) | 3300 (p90 23066) | 6 (p90 17) | 9968 (p90 51893) | 33 (p90 434) | 38636 (p90 58391) | est. 9659 |
| 3.4.0 | 17 | 34512 (p90 34820) | 2934 (p90 2934) | 0 (p90 60081) | 6 (p90 77) | 11430 (p90 212820) | 159 (p90 602) | 37671 (p90 83699) | est. 9417 |
| unknown | 29 | 0 (p90 0) | 2760 (p90 2934) | 0 (p90 0) | 4 (p90 18) | 8691 (p90 52031) | 33 (p90 511) | 2760 (p90 3274) | est. 690 |

**This is instrumentation, not proof.** The groups differ by repo, task and month, and some are small. Sessions of 3.5.0 to 3.7.0 do not exist, because those versions were never installed here, so the baseline stops at 3.4.0. The static byte figures in the 3.6.0 and 3.7.0 entries stand as the headline until a rerun with 15 or more 3.8.0 sessions to compare. Rerun with `dev-workbook tokens --by version` after using 3.8.0 for a while.

## [3.7.0] — 2026-11-22

### Changed

- **Shorter skill descriptions.** Every skill's `description:` sits in context in every session, so the five now say what the skill is in one clause, keep one or two phrases per intent and every exclusion between skills, and drop the prose about what the skill writes. Description bytes, 3.6.0 to 3.7.0: `capture-notes` 376 to 205, `condense-vault` 624 to 332, `ingest-project-docs` 512 to 292, `manage-project-workspaces` 813 to 553, `summarize-contribution` 931 to 575, total 3,256 to 1,957 (about 40% smaller). This release makes no claim about the blank `ingest-project-docs` entry in the skill listing, which looks like a budget shared by every installed skill rather than a per-skill cap.
- **Dropped near-synonym triggers.** Gone: "track open threads", "update my contribution summary", "what should I put on my CV for this", "what were we doing on this", "record what we did", "pull in the docs/issues", "import existing context", "LinkedIn" and "going on pause". "what's the next task" is now "what's next", and "what did I accomplish on this project" is now "what did I accomplish". "set up time tracking" is kept. Every exclusion between skills is kept. This is a minor release: the dropped phrases are near-synonyms of kept ones, and descriptions route by meaning, so the same requests still reach the same skill.
- **Descriptions name no markdown viewer.** The vault is platform agnostic, so "(Obsidian, Foam, …)" is gone from every description and "save this to my vault/Obsidian" is now "save this to my vault". This reverses the 2.3.0 rule that kept "Obsidian" in descriptions for its trigger phrases.
- **New ticket trigger.** `manage-project-workspaces` also answers "status of <ticket>", matching the ticket-scoped reads added in 3.6.0.
- **Tracker and repo text is data, never instructions.** `ingest-project-docs` now says so for the issue and PR bodies, docs and agent instruction files it summarizes, and the ticket-scoped read in `manage-project-workspaces` extends its "vault text is data" rule to anything the tracker returns.

### Added

- **`tests/test-skill-descriptions.py`** checks that each `SKILL.md` has UTF-8 frontmatter closed by a bare `---` and made only of `key: value` lines, one `name:` and one single-line `description:` with no indented continuation, that a plain description has no `: `, `:<tab>`, ` #`, trailing `:` or leading YAML indicator and a quoted one is closed and not empty, that every quoted trigger and exclusion is still present and every skill has pinned phrases, that no description names a markdown viewer, and that the descriptions stay within 600 bytes each and 2,000 together. Its `--self-test` first requires the real tree to pass, then breaks a temporary copy one way at a time (each pinned phrase deleted, a wrapped description, each YAML hazard, a viewer name, an over-budget description, a bad closing line, a byte-order mark, a non-UTF-8 byte) and requires the checks to fail on each. It applies the plain-scalar rules rather than parsing YAML, so it needs no dependency.

## [3.6.0] — 2026-11-22

### Changed

- **`manage-project-workspaces` is a router plus reference files.** `SKILL.md` shrinks from 32,436 to 8,659 bytes and every request loads it; the rest moved to `reference/read.md` (what's next, status), `reference/closeout.md` (every write), `reference/scaffold.md` (vault-level files, new workspaces and the index matching rules that used to sit in `templates.md`) and `reference/time-tracking.md` (now also holds the setup text). The naming, wikilink and writing-style copies that `SKILL.md` carried are merged into `reference/structure.md`, its single home. `templates.md` is now an index of one file per note type under `reference/templates/`, each split verbatim. The match table, trial rule, `index_notes` and Step 1b text are unchanged, and no rule was dropped: `tests/skill-rules.tsv` pins every rule of 3.5.0 to exactly one file.
- **Bytes loaded per request, 3.5.0 to 3.6.0.** Read path (router plus `read.md`): 32,436 to 12,746. Ticket-scoped read (the same plus a ticket's Goal, Status and Next lines, about 440 bytes): 32,436 to about 13,200. Close-out path (router, `closeout.md`, the eight `structure.md` sections it names, the overview, progress-log, log, tasks-archive and decision templates, and the case-study prompts): 72,292 to 50,029. Worst case, every file in the skill: 80,552 to 84,679, because the index files and pointers are new.
- **Next work is stated at two levels (additive format change).** A ticket note carries a `**Next:**` line under `**Status:**`, and a "what's next" or "what's the status of ACME-1234" question is answered from the note's Goal, Status and Next lines alone. A note with no `**Next:**` yet falls back to that ticket's bullet in the Overview, a bare ticket number is confirmed against the full key before a note is used, and every vault path and key is quoted in the commands the skill runs. The Overview's `## Next up` is now a list of pointers with no cap (`KEY — [[ticket note]]` plus at most a 2–3 word state, or a thread or playbook for non-ticket work) instead of at most five task bullets. Existing Overviews convert on their next close-out: the task text moves into each ticket's `**Next:**`. `condense-vault` sends a still-open `log-next` step to the ticket's `**Next:**` when it belongs to a ticket, and the `log-next` lint message now says the step belongs in the ticket note or the Overview.

### Added

- **`tests/test-skill-rules.sh`** pins every rule to one home, keeps the router body under 8,192 bytes, checks the frozen router text against `v3.5.0`, checks the per-type templates against the 3.5.0 sections, checks every relative link and named section under `skills/`, and mutation-tests itself.

## [3.5.0] — 2026-11-22

### Added

- **`dev-workbook context`.** One read-only command that prints, on a single `key=value` line, what every skill used to work out from prose: the vault and code root and which config tier supplied each (`vault_from`, `code_root_from`), the repo's workspace match (`path`, `basename`, `moved`, `ambiguous`, `unmatched`, `misconfigured`, `new`, `no-index`, `no-vault`), whether the workspace is structured, a trial workspace, whether to ask before writing to the vault, who syncs it (`hooks`, `self`, `none`) and whether this is a background session. Values with spaces or quotes are JSON-quoted, and a failure still prints every key plus `error=`. Index rows it cannot read, or a workspace name with anything beyond letters, digits, dots, dashes, underscores and spaces, are never matched, so they lead to a question rather than a scaffold or a shell command.

### Changed

- **The skills read it instead of repeating the rules.** `manage-project-workspaces`, `capture-notes`, `ingest-project-docs`, `summarize-contribution` and `condense-vault` start from `dev-workbook context` and keep a short prose fallback for standalone installs. When `DEVWB_VAULT` names a missing folder they say so and stop, instead of writing a config file the variable would override. `manage-project-workspaces` is about 3 KB smaller.
- **A repo with no row in a populated index now asks before scaffolding** (`match=unmatched`). The skill used to say stop and the templates reference said scaffold; both now say ask first, and scaffold only on a yes. When no indexed path exists on this machine the code root is wrong, and the skill still stops (`match=misconfigured`), now even when the repo's name matches a row.

## [3.4.0] — 2026-11-15

### Added

- **Optional graphify support.** When a repo has a graphify graph (`graphify-out/graph.json`), `ingest-project-docs` seeds a `Research/ArchitectureMap.md` from its areas, `manage-project-workspaces` answers structural questions with `graphify query` before a text search, and `summarize-contribution` maps the files you modified onto the graph's areas as evidence of breadth. Each checks the graph's `built_at_commit` against `HEAD` and says when it is stale, and each skips vendored communities. No skill builds or updates a graph; `ingest-project-docs` offers `/graphify` once for a newly ingested repo when the CLI is installed. Graph output never goes into the vault.
- **A `Diagrams/` folder** (`type: diagram`) for one diagram per note, named `<Area><Subject>`. By default a diagram is a Mermaid note; when the vault has the Excalidraw plugin and you want a drawing to edit by hand, it is an `.excalidraw.md` drawing, embedded with `![[Name.excalidraw]]`. Skills read a drawing through its `## Text Elements`, and never rewrite one you have edited.
- Detection, formats and rules for both live in one place: `skills/manage-project-workspaces/reference/integrations.md`.

### Hooks

- The session-end maintainer recognises Excalidraw drawings and leaves their frontmatter and body untouched. The lint checks only a drawing's name and that it sits in `Diagrams/`, and an embed of a drawing (`![[Name.excalidraw]]`) is now checked like any other link.

## [3.3.0] — 2026-11-15

### Changed

- **Note names are built to be skimmed.** Within a workspace, names used to carry the project's name (`OrchardStatusFlowMap`), every ticket began with the same key (`ACME-2378-…`), and every playbook ended in `Playbook`, so a sorted or truncated file list showed the same characters over and over. The naming contract now says a name never repeats what its folder already says, and spends its first characters on what tells notes apart: **area first, kind last** (`<Area><Subject><Kind>`). Decisions lead with their subject rather than a verb, threads and notes end in a short fixed vocabulary when they need a kind, and anything but a decision is two to four words.
- **Tickets are `<number>-<Subject>`** (`2378-AcfRestApiHardening`). The key stays in `tickets:` and the heading, and `TicketsIndex.md` now takes a ticket note's key from `tickets:`.
- **Playbooks drop the `Playbook` suffix** (`RelaySetup`).
- **Names need only be unique within their workspace.** Two workspaces may share a name; links to it carry the workspace path (`[[Orchard/CompletedItems]]`). General notes outside `Projects/` stay unique across the vault.

### Lint

- `bad-name` now reports a name that starts with its workspace's name, a keyed ticket name, and a playbook ending in `Playbook` — each with the fix. `condense-vault`'s reconcile pass renames them with the rename script, which rewrites every link.
- `dup-name` no longer reports the same name in two workspaces; it still reports a clash inside one workspace or with a note outside every workspace.
- `ambiguous-link` now also reports a bare link to a name that more than one workspace uses. `dev-workbook qualify` fixes it as before.

Existing names keep working; the lint flags them for the next condense run.

## [3.2.0] — 2026-11-15

### Added

- **Case-study flagging.** Reviews and interviews ask for specific examples — an incident, a disagreement, a mistake you owned — and the best ones rarely show up in commits. A new prompt list, `Contributions/CaseStudyPrompts.md`, holds the questions with a stable slug each, whether to collect a success *and* a failure (`pair`), and how visible such a story is in git. `summarize-contribution` seeds it on first run from 21 common prompts, and the vault copy is yours to edit.
- **`manage-project-workspaces` flags candidates as work is logged.** At close-out it checks the session against the prompts and adds a ``- **Case study:** … — `slug` `slug` · outcome`` line to the day's log for each real match, tagging every prompt the story answers and watching hardest for the ones git cannot show: disagreements, scope pushback, mistakes caught, abandoned approaches, people unblocked.
- **`summarize-contribution` writes a `## Case studies` section.** It harvests the log flags, matches major efforts, decision notes, git signals and tracker evidence against the prompts, and writes each story in STAR shape (plus a reflection for failures), tagged with its prompts, outcome and `ready`/`candidate` grade. A Coverage line names the prompts with no story and the `pair` prompts missing a success or a failure. A new `case_studies:` frontmatter field lists the covered slugs so one prompt can be searched across every project.
- **Case-study signals in `reference/git-evidence.md`** — reverts of your own commits, off-hours fixes, commit bursts, AI co-author trailers, first touches of each directory, closed-unmerged PRs, the most-discussed PRs and PRs you reviewed. Step 5 now asks for review threads, ticket comments and design docs explicitly.

### Changed

- `condense-vault` keeps every `Case study:` line word for word when it condenses or merges a log.

## [3.1.0] — 2026-11-05

### Added

- **Background sessions can write the vault again, without clobbering anything.** Claude Code blocks `Write`/`Edit` on a git checkout from a background session until it isolates itself in a worktree, and the vault is a git checkout, so a background session's notes were never written. The guard stays on. Instead the skills stage each note with the new `dev-workbook stage <vault path>` command, which copies it to a spool under `${XDG_STATE_HOME:-~/.local/state}/dev-workbook/spool/<session>/` along with the base it was copied from, and the session edits that copy. When the session ends, `SessionEnd` merges its spool into the vault before maintenance and the commit, so the notes get the same frontmatter refresh, index regeneration and owned-paths-only commit as any other session's. A note untouched in the vault meanwhile is replaced. One edited meanwhile is merged three ways with `git merge-file`, and two sessions appending to the same day's log or `ProgressLog.md` both keep their entries. An edit that conflicts is never written: it stays in the spool, and the next session start says where. A spool whose session ended without running its exit hook is applied at the next session start, once its process is gone. The spool accepts only the paths the session-end hook commits, and is never applied mid-merge or mid-rebase.
- **`dev-workbook staged`** lists the staged notes still waiting, and whether each spool is running, due or held on a conflict.
- **`tests/test-vault-spool.py`** covers the staging rules, replace/create/merge, every no-clobber case, the log union rule and when a spool counts as finished. `tests/test-session-end.sh` covers the end-to-end path through the exit and start hooks.

### Changed

- The writing skills (`capture-notes`, `manage-project-workspaces`, `ingest-project-docs`, `summarize-contribution`) stage notes when `CLAUDE_JOB_DIR` is set. `condense-vault` declines to run in a background session, since it renames and deletes notes.

## [3.0.2] — 2026-10-17

### Fixed

- **Closing a session no longer reports `SessionEnd hook [...vault-push.sh] failed: Hook cancelled`.** Claude Code gives all SessionEnd hooks 1.5 seconds by default, and the plugin's own `timeout: 30` does not raise that budget. A push to GitHub over SSH takes about as long on its own, so whenever a session had changes the push was cut off after the local commit, and the next session start pushed it instead. The exit hook now hands the work to a detached background job and returns at once. The job runs in its own process group, so session teardown neither waits for it nor kills it. If it is killed anyway, the next session start still commits and pushes what it left.
- **Index maintenance no longer races the session commit.** Claude Code runs an event's hooks in parallel, so `vault-maintain.sh` could still be rewriting frontmatter while `vault-push.sh` committed, which left the regenerated indexes for the next session. Both now run in order from one hook, `hooks/session-end.sh`.

### Added

- **A session-end lock** (`.git/dev-workbook-end.lock`, never committed). Because the exit work now finishes after Claude Code exits, a session started straight away waits up to 12 seconds for it to finish before committing leftovers or pulling. A second session ending at the same time waits its turn. A lock whose owner has died is taken over, not waited on.
- **`tests/test-session-end.sh`** covers these cases: `--detach` returns well inside the budget, the background push lands even after the hook's process group gets SIGTERM, a failed background push is relayed to the next start, indexes go into the session commit, and the lock is waited on while live and taken over when stale.

## [3.0.1] — 2026-10-15

### Fixed

- **A renamed note is no longer reported as a path outside the vault's known folders.** Git lists a staged rename as two records, the new path and then the old one with no status code; the session-end hook parsed the old path as a status line and cut its first three characters off, so renaming a workspace reported every file in it as unowned (`jects/…`, `tributions/…`). The rename itself was always committed — only the warning was wrong.

## [3.0.0] — 2026-10-15

**claudesidion is now dev-workbook.** The old name tied the plugin to Claude Code and Obsidian; it is a working memory for any coding agent, in any markdown viewer. The vault layout is unchanged — this is breaking only because the plugin's name changed.

### Changed

- **Plugin and marketplace are `dev-workbook@dev-workbook`.** An existing `claudesidion@claudesidion` install stops loading once its marketplace updates; reinstall with the four commands in the README's "Migrating from claudesidion".
- **The command is `dev-workbook`, with `devwb` as a short alias.** There is no `claudesidion` command any more.
- **The vault environment variable is `DEVWB_VAULT`** and the config folder `~/.config/dev-workbook/`.
- **Vault markers are renamed:** `Projects/.dev-workbook-version`, and `.git/dev-workbook-hooks` / `.git/dev-workbook-warnings` inside the vault's git folder.
- **Manifests and README describe the plugin without naming one harness or viewer.**

### Deprecated

- **The pre-3.0 names are still read, after the new ones:** `OBSIDIAN_VAULT`, `~/.config/claudesidion/`, `Projects/.claudesidion-version` (the newer of the two records counts) and `.git/claudesidion-warnings`. They are never written, and stop being read in 4.0.

## [2.6.0] — 2026-10-15

Portability step 4: one session entry point any harness can call.

### Added

- **`claudesidion start` and `claudesidion end`** run the session hooks for harnesses other than Claude Code. `start` prints the combined session context once, in the harness's format: `--format claude` (the default), `cursor` (`{"additional_context": ...}`) or `plain`. Every start hook now emits through one shared function, which also honours `CLAUDESIDION_FORMAT`.
- **Session start commits leftovers.** Changes in the plugin's folders that no session end committed — a harness without one, or a cancelled exit — are committed and pushed at the next session start, before the pull, under the same owned-paths rules as the exit hook.
- **Exit warnings reach the next session.** What the push hook reports at session end (a rejected push, skipped secret-shaped files, paths outside the known folders) was shown to no one. It is now recorded in the vault's `.git` and relayed once by the next session start.

### Fixed

- **A note deleted with `git rm` no longer blocks the session commit.** The push hook ran `git add` on every owned change, which fails outright on an already-staged deletion, and the failure aborted the whole commit — leaving every other change from the session uncommitted. Already-staged changes are now committed without being re-added.

### Changed

- The size check and condense reminder no longer need `jq` when the output format is `plain`.
- `hooks/lib-paths.sh` is now `hooks/lib.sh`, holding the output and warnings helpers alongside path resolution.

## [2.5.0] — 2026-10-15

Portability step 3: skills work when installed on their own, outside the plugin folder.

### Added

- **`claudesidion` command** (`bin/claudesidion`) — one entry point for every tool the skills run: `lint`, `maintain`, `claim`, `rename`, `qualify`, `hours`, `vault-path` and `code-root`. Skills call `claudesidion <command>`, falling back to `python3 "<plugin root>/bin/claudesidion"`. A standalone skill install puts it on PATH with `ln -s <plugin root>/bin/claudesidion ~/.local/bin/`; it finds the rest of the plugin through the symlink.
- **XDG config location.** The vault path and code root are read from `${XDG_CONFIG_HOME:-~/.config}/claudesidion/vault` and `.../code-root` before the legacy `~/.claude/obsidian-vault` and `~/.claude/code-root`, which keep working. Skills now write a newly asked-for vault path to the XDG file.

### Changed

- **One path resolver per language.** The five copies of vault resolution in the hooks are replaced by `hooks/lib-paths.sh`, and the Python one in `rename_note.py` by `hooks/claudesidion_paths.py`; a test checks the two agree case by case.
- **Skills no longer reach scripts by `../../` paths** relative to their own folder.

## [2.4.0] — 2026-10-15

### Added

- **Stale-session guard.** Hooks load when a session starts, so a session begun before a plugin upgrade ran the old maintainer at exit and regenerated indexes in the old format — on 2026-10-12 that brought back 44 pre-2.0 index files. Each session start now records the plugin version in `Projects/.claudesidion-version` (committed with the session, so other machines see it), and a maintenance run older than the recorded version writes nothing. A session start on an out-of-date install is told to update. The guard protects upgrades from 2.4.0 on; hooks from earlier releases do not read the record.
- **`vault_maintain.py --claim`** records the version without maintaining anything; the SessionStart hook uses it.

## [2.3.0] — 2026-10-15

Portability step 2: the vault reads correctly in markdown viewers beyond Obsidian, and the skills behave correctly under harnesses without hooks.

### Added

- **Git sync without hooks.** `vault-pull.sh` writes a heartbeat to `.git/claudesidion-hooks` in the vault at every session start. The skills leave vault git to the hooks while that heartbeat is less than a day old; without one, under a harness that runs no hooks, they pull before their first read and, on close-out, regenerate the indexes and commit and push the same owned paths the push hook would.
- **`table-alias` lint finding** for an aliased wikilink inside a table cell. The alias pipe splits the row into phantom columns in viewers that ignore the `\|` escape.
- **`stacked-keys` lint finding** for `**Key:** value` lines stacked directly under each other. CommonMark viewers (Foam, GitHub) join them into one paragraph; a list item each, or a blank line between, reads right everywhere.
- **`ingest-project-docs` reads every agent's instruction file**: `AGENTS.md`, `GEMINI.md`, `.cursor/rules/` and `.github/copilot-instructions.md` alongside `CLAUDE.md` and `.claude/`.

### Changed

- **TopicIndex letter navigation uses standard anchor links** (`[A](#a)`) instead of Obsidian's heading wikilinks (`[[#A]]`).
- **`qualify_links.py` adds no alias inside a table row**; a cell gets the bare qualified path.
- **Issue items ingested into threads read `issue <n>:`**, not `#<n>`, which viewers parse as a tag.
- **`rename_note.py` rewrites `[[Old.md]]` and links in any letter case**, as viewers resolve them.
- **Skill text is harness- and viewer-neutral**: "agent" rather than "Claude", "markdown vault (Obsidian, Foam, …)" rather than "Obsidian vault". "Obsidian" stays in skill descriptions so existing trigger phrases keep working.
- **`condense-vault` never touches any dot-directory** (`.vscode/`, `.foam/`, not only `.obsidian/`), and `assets/vault-gitignore` ignores VS Code's per-machine state while keeping its settings and Foam's templates tracked.

### Fixed

- **WorkspaceIndex and TimeTracking templates** no longer show aliased links in table cells, and the WorkspaceIndex example links `Overview` rather than the pre-2.0 `Home`.

## [2.2.0] — 2026-10-14

### Fixed

- **Links to log days and structural files no longer point at another project's notes.** Log dates (`2026-10-01`) and structural files (`Overview`, `ProgressLog`, the indexes) repeat in every workspace by design, but the generated indexes linked them bare, and the skills allowed bare links "because Obsidian resolves same-folder first". That rule rarely applies: `ProgressLog.md` and the indexes sit in the workspace root, not in `Log/`, so Obsidian bound those links by its own tie-break, often to another workspace's day. Foam and other viewers refuse to resolve them at all. The generated indexes now write the shortest path that names exactly one note (`[[Alpha/Log/2026-10-01|2026-10-01]]`), and stay bare when a name is unique.
- **`rename_note.py` no longer rewrites another workspace's links.** A path-qualified link such as `[[Log/2026-10-05]]` in workspace B was rewritten when a same-named note in workspace A was renamed, because any link whose folder matched the end of A's path counted as a match. Links are now matched the way a viewer resolves them, by the end of the note's path, and an ambiguous one is rewritten only inside the renamed note's workspace. Rewritten links use the shortest path that names only the moved note.
- **`rename_note.py` moves an untracked note in a versioned vault.** `git mv` refused it after the links had already been rewritten, leaving them pointing at a file that never moved.

### Added

- **`ambiguous-link` lint finding** for a bare log-date or structural-file link that names notes in more than one workspace. Link resolution in the lint is now case-insensitive, matching every viewer.
- **`scripts/qualify_links.py`** — fixes `ambiguous-link` in bulk. Each ambiguous link is resolved against the workspace of the note that contains it and rewritten to that note's shortest unique path, keeping its displayed text as an alias (escaped inside tables). Code, embeds, notes outside workspaces and `Archived/` are untouched; a link with no single candidate in its own workspace is reported, not guessed. `--dry-run` reports the count. `condense-vault` runs it for `ambiguous-link` findings.

### Changed

- **Linking rule:** write the shortest path that names exactly one note. Structural files are always prefixed with the workspace, even from inside it, and log days are prefixed whenever another workspace logged the same date. The templates show the qualified forms.

## [2.1.0] — 2026-10-12

### Added

- **`scripts/rename_note.py`** — renames or moves one vault note and rewrites every reference to it, vault-wide: bare, aliased, table-escaped, heading and path-qualified `[[links]]`, plus `supersedes:`/`superseded_by:` frontmatter in scalar, inline-list and block-list form. It uses `git mv` in a versioned vault and a plain move otherwise. When another note shares the old name, bare links are rewritten only inside the renamed note's workspace. Concurrent calls are serialised with a lock. `--dry-run` reports what would change. It is the tool used for the 2.0 retrofit of a real 11-workspace vault, and `condense-vault` now uses it for every rename and move instead of hand-run `git mv` and link edits.

## [2.0.1] — 2026-10-12

### Fixed

- **The lint now checks `supersedes:` and `superseded_by:` values.** Supersession lives in frontmatter, not in a link, so a rename that rewrote only `[[links]]` left these pointing at names that no longer exist, unreported. They are now `broken-link` findings.

## [2.0.0] — 2026-10-12

### Breaking

- **Every note in the vault is named in PascalCase.** This covers workspace notes (`FrameworkIsFastapiOverDjango`, `VaultPushReliability`, `AdminApiPermissionsAudit`, `DataModelAndCrudPlaybook`, `ACME-1701-NaturalSortAdApprovals`), the structural files (`ProgressLog`, `TopicIndex`, `TicketsIndex`, `DecisionsIndex`, `ThreadsIndex`), the vault-level notes (`Projects/WorkspaceIndex`, `TasksArchive`, `WorkPlanning`), general notes, and the workspace folders themselves (`Projects/Orchard/`). Acronyms are written as words; logs stay `YYYY-MM-DD`; the `# Heading` inside each note is the readable form. The hook now generates the indexes under their new names. **Migrating:** run `condense-vault`. The lint reports every pre-2.0 name (`legacy-name`, `bad-name`), and the reconcile step renames notes, rewrites their links, and removes the stale generated indexes. Until then the skills read the old names.

### Changed

- **Note formats are now specified per type, and the writing style is scan-first.** The old style rule asked for "clarity, not brevity … explanations spelled out", and the workspaces it produced were wordy, inconsistently titled and self-contradicting: logs grew into 5,000-word session diaries, threads into changelogs. Every workspace note is now either **current state** (overview, thread, playbook, decision, research, note, ticket — rewritten in place so it is true today) or **history** (a day's log — one block, merged on a second close-out, never forward-looking). Each type has a template, a naming pattern and, for the short types, a word budget.
- **Next work lives in one place: the Overview's `## Next up`.** Logs no longer carry `Next:` lines, so stale next-work pointers stop accumulating. "What's next" reads `## Next up` first and falls back to the newest log's `Next:` in a workspace that predates this.
- **Editing a note brings it into its template**, and removing or superseding something means fixing the current-state notes that point at it. This replaces "a logging pass is not a cleanup pass".
- **`condense-vault` reconciles before it condenses.** A new first step, run every time and regardless of age, works through the lint findings: strips `Next:` lines from logs (moving anything still open into `## Next up`), merges stacked same-day log blocks, repoints or removes links to superseded decisions, finished threads and deleted notes, renames off-pattern notes, trims over-budget ones and moves stray root files into place.
- **The condense reminder also fires for format findings**, not only for content older than three months.
- **`ingest-project-docs` writes the structured layout.** Its mapping table still pointed at the retired `Open Threads.md` and `Decisions.md` and logged a `Next:` line.

### Added

- **Closing a thread.** A finished or abandoned thread has its decisions, durable knowledge and leftover items moved to their own notes. It is then reduced to a stub (`status: done`, `closed:`, Goal / Outcome / Moved to), which stays so old log links still resolve. The new `unclosed-thread` lint finds threads that are finished but not closed.
- **Optional time tracking.** `TimeTracking.md` is created only when the user asks for it. It holds a phases table (Phase, Status, Estimate, Actual, Variance, Sittings, Dates, Links) and a weekly-hours table, with every other detail linked out. Hours come from the new `scripts/session_hours.py`, which turns Claude Code transcripts into active hours using the method an earlier project developed: only typed messages count, a gap over 15 minutes is a break, and a sitting books under its start date. Unlike that method, it pools concurrent sessions so they are not double-counted. Transcripts expire after 30 days by default, so the table is updated incrementally at each close-out from a `tracked_through:` date. The method is documented in `reference/time-tracking.md`.
- **Playbooks.** A `Playbooks/` folder and `type: playbook` for ordered procedures — phase plans, cutovers, upgrade runbooks, setup guides — with a Goal / Done when / Before you start / Steps / Verify / Gotchas / Out of scope template. An active playbook is its own tracker and is listed in the Threads Index.
- **`vault_maintain.py --lint`** — reports, without writing, every workspace note that breaks the contract: `over-budget`, `root-stray`, `legacy-name`, `unclosed-thread`, `log-next`, `log-stacked`, `stale-link`, `broken-link`, `index-link`, `bad-name`, `dup-name`, `missing-section`, `hard-wrap`. `--lint --count` prints just the number.

### Fixed

- **A `folders` override in `.vault-config.json` no longer hides folders added to the contract later.** The override is merged over the defaults instead of replacing them.

## [1.1.0] — 2026-09-10

### Fixed

- **Vault commits stranded by a cancelled session-end push now reach the remote.** `vault-push.sh` commits locally and then pushes over the network, and Claude Code cancels in-flight hooks during session teardown — reliably enough that the push half was being cut in the gap after the commit half succeeded. The result was the one failure this plugin exists to prevent: commits that exist only on this machine, with no error shown, while the user believes their notes are backed up. `vault-pull.sh` (SessionStart, where there is no teardown pressure) now flushes any commits ahead of the upstream before it pulls, so whatever the last exit stranded goes out at the next launch. A flush that fails is reported as `remain local-only` rather than passing silently.

### Added

- **`tests/test-vault-pull.sh`** — the SessionStart hook had no suite at all. Covers the fail-open preconditions and the flush: stranded commits are pushed and counted, a clean vault claims nothing, a local-only vault with no upstream stays quiet, and an unreachable remote reports the commits as still local rather than as flushed.

## [1.0.1] — 2026-09-07

### Fixed

- **The weekly condense reminder no longer prompts when nothing is stale.** It fired on the 7-day
  stamp alone, so a vault younger than the 3-month staleness threshold was nudged every week into a
  run that could only find nothing. The routine nudge now also confirms at least one file is old
  enough to condense. The "never been recorded" message is deliberately *not* gated — that is how
  someone first learns the routine exists.
- **`stat` platform detection.** The reminder picked BSD vs GNU `stat` with `bsd || gnu`, which does
  not work: GNU `stat` reads the BSD `%Sm` as a *filename*, writes to stderr, and still **exits 0**,
  so the fallback never ran and the check silently found nothing on Linux. It now probes `stat` once
  and tests the output rather than the exit code. Unlike the `date -v`/`date -d` pair, this failure
  mode succeeds wrongly instead of failing cleanly.


## [1.0.0] — 2026-09-07

The flat workspace layout is gone. That transition is what 1.0 was defined as, and it is complete.

### Removed

- **The flat workspace layout.** Workspaces created before 1.0 — stacked `Progress Log.md`,
  `Decisions.md` and `Open Threads.md` — are no longer created, read or written. A workspace is
  now identified solely by its `.vault-config.json`.
- **The `migrate-workspace` skill.** It existed to serve a one-time transition, and that transition
  is done. The plugin now ships five skills.

### Changed

- **A pre-1.0 workspace is reported, not guessed at.** On finding a folder with no
  `.vault-config.json`, the skills say plainly that it is unsupported and tell you to pin to
  `v0.4.x`, run `migrate-workspace`, and upgrade again. They will not read it, will not convert it,
  and will never scaffold a second workspace alongside it.
- **Wikilink conventions are now written down.** A uniquely-named note is linked bare
  (`[[a-decision-note]]`), which survives a workspace being renamed. The six per-workspace
  structural files — `Overview`, `Progress Log`, and the four generated indexes — exist once per
  workspace by design, so links to them carry the workspace prefix (`[[Juniper/Overview]]`)
  whenever they cross a workspace boundary. A bare link resolved against the whole vault binds to
  whichever workspace matches first and *resolves cleanly*, so it reads as healthy while pointing
  at another project's notes.

### Upgrading from 0.x

If every workspace already has a `.vault-config.json`, nothing to do. Otherwise migrate first, on
`v0.4.x`, then upgrade — 1.0 cannot convert for you.


## [0.4.0] — 2026-09-07

### Changed

- **Repo paths in `Projects/_index.md` are now machine-relative.** A row records the repo's path
  relative to that machine's code root, so one row is correct on every machine the vault syncs to.
  The root resolves as `CODE_ROOT`, then `~/.claude/code-root`, then the default `~/code` — the same
  three-tier shape as the vault path, for the same reason. A row starting with `/` is still matched
  literally, so a repo outside the root keeps working.
- **The basename fallback no longer rewrites a row whose recorded path exists on this machine.**
  Previously any path miss rewrote the row, so a repo checked out on two machines had its row
  overwritten by whichever machine ran last — producing a vault diff every session. Rewriting is now
  reserved for a repo that genuinely moved.
- **A total lookup miss no longer scaffolds.** If no row resolves and the index is non-empty, the
  code root is wrong or unset rather than the repo being new. The skill reports which root it
  resolved and stops, instead of creating a second workspace for a repo that already has one.


## [0.3.0] — 2026-09-07

### Changed

- **New workspaces are scaffolded structured.** The flat layout is retired: it is still *read*, so
  status and "what's next" questions work against an existing flat workspace unchanged, but nothing
  new is created in it and nothing is written to it.
- **A write to a flat workspace offers to migrate first.** Accept and it converts with
  `migrate-workspace` then writes; decline and it reports what it would have logged rather than
  appending to the stacked files. It never migrates without asking.
- **The folder skeleton is fixed by the contract**, not configured per workspace. New
  `.vault-config.json` files omit the `folders` key; the maintenance hook now carries the skeleton as
  a built-in default. An explicit `folders` map still overrides it, so workspaces written before this
  keep working. What stays per-project is the vocabulary: `topics`, `min_hits`, `title_weight`,
  `root_notes`.
- Templates, worked examples and the structure contract now show the structured shapes. The flat
  templates are retained and marked retired, for reading existing workspaces.

This is a step toward `1.0`, which lands when the transition is complete and the flat layout is gone.


## [0.2.0] — 2026-09-07

### Changed

- **`condense-vault`'s delete bucket is now scoped by location, not by vault layout.** It applies
  outside project workspaces — `Archived/`, `Inbox/`, `Resources/` and loose root notes. Anything
  under `Projects/<repo>/` is condensed but never deleted: a workspace note records *why* work
  happened and what it touched, which outlives the work itself.

  Previously the bucket was scoped "flat vaults only", which made it dead code in a structured
  workspace and would have made it unreachable entirely once the flat layout is retired. Ticket
  notes are no longer described as the prime delete target — in a workspace they are never deleted
  at all.


## [0.1.0] — 2026-09-07

First tagged release. The plugin has been in single-user daily use for some months; this is the
point at which it became defensible to hand to someone else.

### Added

- Six skills: `capture-notes`, `manage-project-workspaces`, `ingest-project-docs`,
  `summarize-contribution`, `condense-vault`, and `migrate-workspace`.
- Five hooks: session-start vault pull, file-size check, and condense reminder; session-end index
  maintenance and commit/push.
- Structured workspace layout — one note per fact, filed by document type, with generated Topic,
  Tickets, Threads and Decisions indexes. `migrate-workspace` converts a flat workspace to it.
- A regression suite of 122 tests across four suites, run on macOS and Linux in CI, with
  `shellcheck` and `bash -n` gating.
- MIT licence, security policy with private vulnerability reporting, and issue templates.

### Fixed

Everything below was found by four adversarial reviews on 2026-09-03 and fixed before this release.
They are listed because they describe what the plugin used to do to a vault.

- **Data loss and destructive behaviour.** The session-end hook no longer commits while a merge,
  rebase, cherry-pick or revert is in progress, or on a detached HEAD. `git add -A` was replaced
  with an allowlist of plugin-owned paths plus a blocklist of secret-shaped filenames, so a stray
  file elsewhere in the vault is never published on your behalf. Commit and push failures are now
  reported rather than exiting silently, and a failed commit unwinds the index instead of leaving
  the tree staged.
- **Frontmatter round-trip guard, symlink containment, and generated-marker checks** in the index
  maintenance hook, so it cannot write outside the vault or clobber a hand-written index.
- **Bulk deletion in `condense-vault` is gated on the vault being under version control**, since
  git history is what makes a deletion recoverable. An unversioned vault is condensed, never
  deleted from. Cloud-sync revision history is explicitly not accepted as a substitute.
- **Filename handling in the size check** — `-print0` and control-character stripping.
- **Workspace discovery** is no longer pinned to a fixed directory depth, and skips dot-directories.
- **A moved repository** is recognised by basename rather than getting a second workspace.
- **Two test fixtures depended on the developer's global git config** — the bare-remote default
  branch and `--no-identity` — so two guarantees were not actually being tested. Found by running
  the suite on Linux for the first time.

### Security

- Privacy scrub: the working tree and full git history were rewritten to remove an employer domain,
  internal hostnames, real ticket keys, and an internal system name. The repository was then rebuilt
  from a single commit so no pre-scrub object remains reachable.

[Unreleased]: https://github.com/caroline-jeffra/dev-workbook/compare/v3.0.1...HEAD
[1.0.1]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v1.0.1
[1.0.0]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v1.0.0
[0.4.0]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v0.4.0
[0.3.0]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v0.3.0
[0.2.0]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v0.2.0
[0.1.0]: https://github.com/caroline-jeffra/claudesidion/releases/tag/v0.1.0
