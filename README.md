# Developer's Workbook

Working memory for coding agents, kept in a plain markdown vault. Skills and session hooks give every repo a durable workspace — what's next, what was decided, what is unfinished — plus notes, imported project context and career-facing contribution summaries.

It runs under Claude Code today, and the vault reads in any wikilink-aware markdown viewer ([Obsidian](https://obsidian.md), [Foam](https://foambubble.github.io/foam/), …). The command is `dev-workbook`, with `devwb` as a short alias. **Formerly `claudesidion`** — see [Migrating from claudesidion](#migrating-from-claudesidion).

## Skills

| Skill | What it does |
|-------|--------------|
| **capture-notes** | Saves general knowledge (ideas, facts, references) as well-formed notes with frontmatter, tags, and wikilinks, in the right folder (`Notes/`, `Resources/`, `Inbox/`). |
| **manage-project-workspaces** | Maintains a per-repo workspace (`Projects/<repo>/`, or `Projects/<group>/<repo>/` to sort them into groups such as Work and Personal) as the source of truth for "what's next" / "where did we leave off", checked before any issue tracker. One note per fact, filed by type into `Log/`, `Decisions/`, `Threads/`, `Tickets/`, `Research/` and `Notes/`, with generated indexes on top. At close-out it flags work that matches a case-study prompt with a `Case study:` line in the day's log, so disagreements, mistakes and abandoned approaches that never reach git are caught while they happen. |
| **log-work** | Logs the session when you type `/log-work`, alone or as a step in a longer prompt ("do A, then /log-work, then B"): the one-pass close-out of the day's log, ticket notes, Overview `## Next up`, threads and `TasksArchive.md`, covering the work up to `/log-work`. |
| **ingest-project-docs** | Bootstraps a repo's workspace from context that already exists: open issues/milestones/PRs (GitHub `gh` / GitLab `glab`), in-repo docs (README, `docs/`, agent instruction files such as `CLAUDE.md` and `AGENTS.md`), and scratch files. |
| **summarize-contribution** | Writes or updates a career-facing summary of your contribution to a project, one file per project in `Contributions/`. Evidence comes from git history (identity discovery, authored vs. shipped vs. integrated), the project workspace, and any tracker you have CLI access to. Structured around the project's major efforts, with liftable text for CV, LinkedIn, 360 reviews, and blog topics, plus **case studies** in STAR shape matched to the "tell me about a time…" prompts in `Contributions/CaseStudyPrompts.md` — a list you own, seeded with 21 common review and interview questions. Updates integrate into the existing text rather than appending. |
| **condense-vault** | Weekly cleanup: first **reconciles** project workspaces against their note formats whatever their age — strips stale "Next" pointers and stacked entries from logs, repoints or removes links to superseded and deleted notes, renames off-pattern notes, trims over-length ones. Then condenses stale content (untouched >3 months) down to bullet points. Outside the project workspaces — in `Archived/`, `Inbox/`, `Resources/` and loose root notes — it also deletes records of finished work. **Project workspaces are condensed but never deleted from**; a workspace note records why work happened, which outlives the work itself. Deletes only when the vault is a git repository, since git history is what makes a deletion recoverable; an unversioned vault gets condensed instead. |

## Prerequisites

- **macOS, Linux or Windows.** The hooks are bash scripts. On Windows they run in the Git Bash that comes with [Git for Windows](https://gitforwindows.org), which Claude Code uses for hooks anyway; see [Windows](#windows) below.
- **`git`** — for vault version control. Optional: without it the sync hooks do nothing and `condense-vault` condenses rather than deletes.
- **`jq`** — used by the hooks to read hook input.
- **`python3`** — required by the `SessionEnd` maintenance hook. Without it that hook exits silently and indexes are simply not refreshed. Any Python 3 on PATH as `python3`, `python` or `py` will do; `DEVWB_PYTHON` names one explicitly.
- **[graphify](https://github.com/Graphify-Labs/graphify)** and the **[Excalidraw](https://github.com/zsviczian/obsidian-excalidraw-plugin) Obsidian plugin** are optional. When a repo has a graphify graph, the skills use it to map the repo's areas, answer structural questions and show which parts of a system you changed; with Excalidraw in the vault, diagrams can be editable drawings. Without them nothing changes. See [`integrations.md`](skills/manage-project-workspaces/reference/integrations.md).
- **A viewer** is optional. The vault is plain markdown on disk with `[[wikilinks]]`; [Obsidian](https://obsidian.md) and [Foam](https://foambubble.github.io/foam/) (VS Code) both read it, and links are written so either resolves them the same way.

## Setup

### 1. Point at your vault

Skills and hooks resolve the vault path in this order:

1. the `DEVWB_VAULT` environment variable, then the pre-3.0 `OBSIDIAN_VAULT`,
2. the config file `~/.config/dev-workbook/vault` (under `$XDG_CONFIG_HOME` if you set it) — one
   line containing the vault's path. Surrounding whitespace is trimmed, and a leading `~/` or
   `$HOME/` is expanded. The pre-3.0 `~/.config/claudesidion/vault` is read next,
3. the legacy config file `~/.claude/obsidian-vault`, read the same way — existing setups keep
   working,
4. the default `~/ObsidianVault`.

**The config file is the recommended way to set it**, because shell-profile exports don't reach
hook shells or non-interactive sessions:

```bash
mkdir -p ~/.config/dev-workbook
echo "$HOME/path/to/your/vault" > ~/.config/dev-workbook/vault
```

The vault can have any name, anywhere on disk (create it first if you don't have one — an empty
folder Obsidian opens works fine). If none of these locations yields an existing directory, the
skills ask where your vault is and write the answer to the config file for you; the hooks stay
silent until it's set.

`dev-workbook context` prints the result of this lookup (plus the repo's workspace) on one line; the skills run it first instead of repeating these rules.

### 1b. Point at your code (optional)

The workspace index records where each repo lives **relative to a code root**, so one entry is correct on every machine you sync the vault to. The root resolves like the vault path: the `CODE_ROOT` environment variable, then `~/.config/dev-workbook/code-root` (one line), then the pre-3.0 `~/.config/claudesidion/code-root`, then the legacy `~/.claude/code-root`, then the default `~/code`.

```bash
echo "$HOME/code" > ~/.config/dev-workbook/code-root
```

Skip this if your repos are already in `~/code`. A repo living outside the root is recorded with its absolute path instead, so the root never becomes a hard constraint.

Why it exists: an absolute path like `/Users/ada/code/app` is only correct on one machine, and a vault that syncs between two of them ends up with rows that flip back and forth. Storing the machine-specific part once, in config, keeps the vault machine-independent — and keeps your directory layout out of your notes.

### Windows

Windows runs the same hooks and commands under Git Bash. Set up once:

```powershell
winget install -e --id Git.Git
winget install -e --id Python.Python.3.13
winget install -e --id jqlang.jq
```

Then, in Git Bash, point at your vault as in step 1 (`$HOME/...` is fine: it is written as `/c/Users/...`, which the Python tools read as `C:/Users/...`; a `C:\...` path works too):

```bash
mkdir -p ~/.config/dev-workbook
echo "$HOME/path/to/your/vault" > ~/.config/dev-workbook/vault
```

What is different on Windows, and handled for you:

- **`python3` is often the Microsoft Store alias**, which is on PATH but runs nothing. The hooks and the `dev-workbook` command try `python3`, `python` and `py` in turn and use the first that actually runs Python 3.
- **Line endings.** Git for Windows checks files out with CRLF by default, which breaks bash scripts. The repo's `.gitattributes` keeps them LF whatever `core.autocrlf` says.
- **Text is UTF-8** (`PYTHONUTF8=1`), not the ANSI code page, so notes with emoji or non-Latin titles read and write the same as elsewhere.
- **The vault lock** is a byte-range lock instead of `flock`, and a child process inherits it by a token instead of a descriptor; it still drops when its holder dies.
- **The session-end push** runs in the background as elsewhere. If Windows ends it with the session, the next session start commits and pushes what it left, as it does after any interrupted push.
- **Symlinks.** Without Developer Mode, Windows does not let ordinary users create symlinks, and Git checks a symlink out as a small text file. The `ln -s` install below therefore needs Developer Mode; the marketplace install does not.

### 2. Install the plugin

**As a plugin marketplace** (recommended):

```
/plugin marketplace add caroline-jeffra/dev-workbook
/plugin install dev-workbook
```

This is the only path that installs the **hooks** as well as the skills.

**Or clone and symlink the skills** into your user skills directory:

```bash
git clone https://github.com/caroline-jeffra/dev-workbook.git ~/code/dev-workbook
mkdir -p ~/.claude/skills
for s in ~/code/dev-workbook/skills/*/; do
  ln -s "$s" ~/.claude/skills/
done
mkdir -p ~/.local/bin && ln -s ~/code/dev-workbook/bin/dev-workbook ~/code/dev-workbook/bin/devwb ~/.local/bin/
```

The last line puts the `dev-workbook` command, and its short alias `devwb`, on your PATH. Skills run the plugin's tools (lint, rename, delete, maintain, hours) through it, and a skill installed outside the plugin has no other way to find them. `dev-workbook --help` lists its commands.

> [!warning]
> **The symlink path installs no hooks.** You get the skills, but not the vault git sync, the
> file-size check, the condense reminder, or the index maintenance — every hook described under
> "Keeping the vault current across a session" is absent. Without the hooks' heartbeat the skills
> fall back to pulling, committing and pushing the vault themselves, but only when you type `/log-work`,
> and indexes refresh only then too. Use the marketplace install unless you specifically
> want skills-only.

### 3. Fewer permission prompts (optional)

The vault usually sits outside the repo you're working in, so Claude Code asks before reading or editing it. Each skill pre-approves the plugin's own `dev-workbook` command (`allowed-tools: Bash(dev-workbook *)`), so its context, brief and close-out calls run without a prompt — but only for the turn in which the skill was invoked. That command writes to the vault (close-out, rename, stage), which is the skill's job; nothing else is pre-approved.

To stop the remaining prompts, make the vault a working directory in your own settings — a plugin cannot do this for you. In `~/.claude/settings.json`, using your vault's absolute path:

```json
{
  "permissions": {
    "additionalDirectories": ["/Users/you/Vault"],
    "allow": ["Bash(dev-workbook *)"]
  }
}
```

With the vault an additional directory, reading it needs no approval and editing it follows your permission mode, as in the repo itself. The `allow` rule extends the `dev-workbook` grant to the whole session, so a later turn that writes a close-out does not prompt either. Leave either out if you would rather be asked. `/add-dir <vault path>` does the first for one session only.

### Other coding agents

**Codex and GitHub Copilot CLI install the whole plugin, hooks included,** from the same marketplace:

| Harness | Install | Notes |
| --- | --- | --- |
| Codex | `codex plugin marketplace add caroline-jeffra/dev-workbook`, then `codex plugin add dev-workbook@dev-workbook` | Codex asks you to trust each hook before it runs, and again after an update changes one. |
| Copilot CLI | `copilot plugin marketplace add caroline-jeffra/dev-workbook`, then `copilot plugin install dev-workbook@dev-workbook` | The hooks detect Copilot (`COPILOT_CLI=1`) and print the session context in the shape it reads. |

**OpenCode 2 loads the plugin's adapter** from a clone of this repo. Add it to `~/.config/opencode/opencode.json`, with the path to your clone:

```json
{ "plugins": ["file:///path/to/dev-workbook/adapters/opencode"] }
```

- **Skills:** the six skills are registered from the clone, so their links into each other work. A copy you installed in `~/.agents/skills` takes precedence.
- **Session start:** the vault is pulled on a session's first model request, in the session's own directory, and the session context is added to every request. Subagent sessions are skipped.
- **Session end:** OpenCode has no session-end event, so the vault is committed and pushed once a session has been idle for 5 minutes, when it is deleted or archived, and when OpenCode exits. A killed terminal skips that, and the next session start commits what was left. To change the delay, use the object form of the entry: `{"package": "file:///…/adapters/opencode", "options": {"idleMinutes": 10}}`.
- **Requirements:** OpenCode 2.4 or later (earlier versions use a different plugin API) and `python3`. Put `dev-workbook` on your PATH as in the symlink install above, so the skills' own commands find it.

**Any other harness that reads Agent Skills** can use the skills on their own: symlink each `skills/*` folder into `~/.agents/skills` (read by Codex, Copilot CLI, Cursor and OpenCode) and put `dev-workbook` on your PATH, as in the symlink install above. A skill installed alone can't follow its links into the other skills; it reads them with `dev-workbook ref` instead.

The session hooks are Claude Code's `hooks/hooks.json`; a harness that does not run them gets the same behaviour from two commands:

| Command | Run it at | What it does |
| --- | --- | --- |
| `dev-workbook start --format <claude\|copilot\|cursor\|plain>` | session start | Relays what the last session's exit reported, commits changes an earlier session left uncommitted, flushes stranded commits, pulls, then runs the size check and the condense reminder. Prints the session context once, in the harness's format. |
| `dev-workbook end` | session end, if the harness has one | Refreshes indexes, commits the plugin's folders, pushes. |
| `dev-workbook context [--vault P] [--repo PATH]` | what the skills run first | Prints one `key=value` line: the resolved vault and code root, which workspace the current repo maps to, whether to ask before writing, who syncs the vault and whether this is a background session. Read-only. |
| `dev-workbook brief [--vault P] [--repo PATH] [--workspace Projects/[<Group>/]<Name>]` | a read of the workspace ("what's next") | Prints the `context` facts for the repo's workspace, then its current focus, next up, open threads, newest progress lines and latest log, each vault line prefixed `│ `, plus how many commits the repo has made since the last log. Read-only. |
| `dev-workbook closeout [--vault P] [--repo PATH] [--workspace Projects/[<Group>/]<Name>] [--commit] [--dry-run]` | closing out a session | Reads the clauses as JSON on stdin and writes the day's log, the ProgressLog line and the TasksArchive row, fitted to the files as they are. Prints one line per file and never vault text. With `--commit` and `sync=self` it also refreshes the indexes, commits the plugin's folders and pushes. |
| `dev-workbook ref <skill>/<path> [--section <heading>]` | a link into another skill that doesn't open | Prints that file from the plugin's skills, or one `##` section of it. Read-only. |

A harness with no session-end event still works: the next `start` commits what the last session left. Whatever `end` reports is also relayed by the next `start`, since few harnesses show session-end output.

### The Claude desktop app

**Claude Desktop reaches the vault through an extension**, `dev-workbook-<version>.mcpb`, attached to each [release](https://github.com/caroline-jeffra/dev-workbook/releases). Double-click it, or drag it into Claude Desktop. Desktop chat, which now includes what Cowork did, can then work in any workspace you name, a repo's or a topic's (see [Workspace layout](#workspace-layout)):

- **read status:** "what's next on dev-workbook", "where did we leave off on the kitchen renovation"
- **log a session:** type `/log-work` as text, which runs the close-out
- **capture a note**

The extension is a local server that runs on your computer, using the vault set in `~/.config/dev-workbook/vault` (step 1 above).

| Tool | Does |
| --- | --- |
| `list_workspaces` | The workspaces in `WorkspaceIndex.md`, each marked `repo` or `topic`. The app has no repo, so you name the workspace |
| `create_workspace` | A new topic workspace, after the chat confirms its name with you. Repo workspaces are still created from a coding agent |
| `workspace_brief` | The same read as `dev-workbook brief` |
| `read_note`, `write_note` | Read a note, then rewrite it. A write is refused if the note changed after it was read, and it can't touch logs, generated indexes, unmanaged folders, `.git` or anything outside the folders the session-end commit publishes |
| `rename_note` | Renames or moves a note and rewrites every link to it, like `dev-workbook rename`. It confirms with you first (a `dry_run` shows the effect) and follows the write rules: no logs, generated indexes, unmanaged folders, workspace Overview or root files, and never out of `Projects/` or `Contributions/` |
| `delete_note` | Deletes one spent note under `Resources/` with `git rm`, after a `dry_run` and your confirmation. It refuses while a current note links to it. The deletion rides the next sync commit, and the result gives the command that restores the note |
| `scan_workspace` | Checks a topic workspace, or all of them, and writes nothing: its note-format problems (the same ones `dev-workbook lint` finds), `WorkspaceIndex.md` rows that don't match folders, and generated indexes or frontmatter that are out of date, with counts and a suggested `fix` for each. Fixing is up to you: the chat fixes a finding only when you agree, one note at a time, with `write_note`, `rename_note` or `delete_note`. Repo workspaces are checked with `dev-workbook lint` in a coding agent |
| `find_splits` | Finds groups of notes in a topic workspace that link mostly to each other and could be split off into a workspace of their own, and writes nothing. For each candidate the chat proposes a name and a one-line description and shows you both with the notes; only with your go-ahead does it create the workspace with `create_workspace` and move the notes one at a time with `rename_note` (a `dry_run` first). Logs, `ProgressLog.md` and the Overview stay. Near-misses (cohesion 0.6 to 0.8) come back separately as `weaker` and are shown as less clear-cut |
| `closeout` | The same as `dev-workbook closeout`, then a commit and push straight away. It reports whether the push worked |
| `guide` | The skills' text, opening with how their shell steps map onto these tools |

- **Sync is automatic:**
  - the vault is pulled before the first vault call, and again once the last pull is 10 minutes old
  - any other write is pushed after 5 quiet minutes (set `DEVWB_APP_IDLE_MINUTES`), or when Desktop quits
  - if Desktop is killed first, the next session start on that computer commits what was left
- **Not in the app:** setting up a repo workspace, ingesting a repo's docs, condensing the vault, contribution summaries, and renaming or deleting notes. Use a coding agent for those.
- **Requirements:** Python 3.9 or later — `python3` on macOS or Linux (macOS's own `/usr/bin/python3` is enough), `python` on Windows — and a vault already set up by the plugin.
- **Updates:** the extension does not update itself. Install the new `.mcpb` from each release. An older extension refuses to write to a vault a newer plugin version has claimed.

To build it from a clone: `python3 scripts/build_mcpb.py` writes `dist/dev-workbook-<version>.mcpb`.

### Getting updates

Claude Code does **not** auto-pull marketplace plugins — the marketplace is cached as a git clone and
stays put until you refresh it. After new commits land here, on each machine run:

```
/plugin marketplace update dev-workbook
/reload-plugins
```

`/plugin marketplace update` fetches the latest commits (`/plugin update` alone does not `git fetch`
first and will report "already at latest"); `/reload-plugins` applies them to the current session
without a restart.

Updates are **gated on the version number**, not on new commits: the `version` field in
`plugin.json` is what the marketplace compares against, so you receive a change once that field is
bumped and a release is cut, rather than on every push to `main`.

## Migrating from claudesidion

3.0.0 renamed the plugin from `claudesidion` to `dev-workbook`. **Your vault needs no changes**, but an existing install has to be replaced: once the marketplace updates, the old `claudesidion@claudesidion` entry stops loading.

```
/plugin uninstall claudesidion@claudesidion
/plugin marketplace remove claudesidion
/plugin marketplace add caroline-jeffra/dev-workbook
/plugin install dev-workbook@dev-workbook
```

| Old | New | Old still read? |
| --- | --- | --- |
| `claudesidion` command | `dev-workbook`, alias `devwb` | No — re-create any symlink on your PATH |
| `OBSIDIAN_VAULT` | `DEVWB_VAULT` | Yes, after the new one |
| `~/.config/claudesidion/` | `~/.config/dev-workbook/` | Yes, after the new one |
| `Projects/.claudesidion-version` | `Projects/.dev-workbook-version` | Yes — the newer of the two counts |

Moving your config is optional: `mv ~/.config/claudesidion ~/.config/dev-workbook`. The old names stop being read in 4.0.

## Versioning

This project follows [semantic versioning](https://semver.org). Releases are tagged `vX.Y.Z` and
described in [CHANGELOG.md](CHANGELOG.md).

The public surface being versioned is **not an API** — it is the layout the plugin writes into your
vault and the behaviour of its hooks. So a **major** bump means one of: the workspace structure or
note format changed in a way existing vaults need migrating for; the set of paths the session-end
hook commits changed; or a skill trigger changed so a phrase that used to invoke it no longer does.
New skills, new hooks and additive frontmatter are **minor**.

While the version is `0.x`, **expect breaking changes to the vault layout** between minor versions.
The workspace layout in particular is young; 1.0's removal of the flat layout is the first such
change, and there may be others.

Each release is tagged `vX.Y.Z` in git, and the `version` field in `plugin.json` is bumped to match.
Since updates are version-gated, a commit that does not bump the version does not reach installed
users — which means the changelog and the tag describe exactly what any given update contains.

If an update still isn't reflected after the above, the marketplace cache can be cleared with
`rm -rf ~/.claude/plugins/cache` followed by reinstalling.

### Cutting a release

1. The pull request's last commit is the version bump, `chore(release): X.Y.Z`: `version` in `.claude-plugin/plugin.json`, and the CHANGELOG's `[Unreleased]` entries moved under `## [X.Y.Z] — <date>`.
2. Once it is merged (with rebase, so there is no merge commit), pull `main` and find the pull request's last commit with `git log --oneline`: the newest commit only if nothing else has landed since. Tag that commit, annotated so `git describe` sees it, and push the tag: `git tag -a vX.Y.Z -m vX.Y.Z <sha> && git push origin vX.Y.Z`.
3. Build the Claude desktop app extension from the tag in a fresh worktree, so it holds exactly the tagged, tracked files and nothing ignored or newer: `git worktree add /tmp/devwb-X.Y.Z vX.Y.Z && python3 /tmp/devwb-X.Y.Z/scripts/build_mcpb.py --out "$PWD/dist" && git worktree remove /tmp/devwb-X.Y.Z`. It writes `dist/dev-workbook-X.Y.Z.mcpb`. Check that file itself: `unzip -t dist/dev-workbook-X.Y.Z.mcpb` reports no errors, and `unzip -p dist/dev-workbook-X.Y.Z.mcpb manifest.json` shows `"version": "X.Y.Z"` and the app's tools. (`tests/test-build-mcpb.py` tests the build script, not this file.)
4. Write the CHANGELOG section to a notes file, `awk '/^## \[X\.Y\.Z\]/{f=1;next} /^## \[/{f=0} f' CHANGELOG.md > /tmp/notes-X.Y.Z.md`, and create the release with **the extension attached**: `gh release create vX.Y.Z --title vX.Y.Z --notes-file /tmp/notes-X.Y.Z.md dist/dev-workbook-X.Y.Z.mcpb`. Every release carries its `.mcpb`, since Desktop users install it from the release page. If it didn't go up, attach it with `gh release upload vX.Y.Z dist/dev-workbook-X.Y.Z.mcpb`, and confirm the asset's size on the release matches the local file.

## Usage

Once installed and your vault path is set, the skills activate from natural requests in any repo:

- "make a note …" / "capture this" → **capture-notes**
- "what's next" / "where did we leave off" / "record this decision" → **manage-project-workspaces**
- `/log-work`, alone or as a step in a longer prompt ("do A, then /log-work, then B") → **log-work**
- "ingest this project" / "bootstrap the workspace" → **ingest-project-docs**
- "summarize my contribution" / "write a CV summary for this project" / "what should I put on my CV" / "find me case studies" → **summarize-contribution**
- "condense the vault" / "run the vault cleanup" → **condense-vault**

The vault links *out* to Jira/GitHub/GitLab; it never pushes changes back to them.

### Writing style

Everything written to the vault is **scan-first**: written for someone looking for one fact, not reading start to finish.

- **Answer first** — the first line under any heading is the point.
- **Bullets and `Key: value` pairs over paragraphs**; outcome, not process.
- **One fact, one place** — link the specific note that owns a fact instead of restating it.
- **No stale pointers** — references to finished, superseded or deleted things are removed, not annotated.
- **One continuous line per block** — viewers soft-wrap; hard-wrapped prose reads badly there.

### Note formats

Every workspace note is either **current state** (rewritten in place so it is true today) or **history** (a day's log, append-only and never forward-looking). Next work is stated at two levels: a ticket's own next step lives on the `**Next:**` line of its note, and the `## Next up` section of the workspace's `Overview.md` lists which tickets and threads are next, as pointers.

Each type has a template, a naming pattern and — for the short types — a word budget: logs and decisions 150, overview 200, tickets 250, threads 300. Research opens with a TL;DR; playbooks follow a fixed Goal / Done when / Steps / Verify / Gotchas shape. The full contract is in [`structure.md`](skills/manage-project-workspaces/reference/structure.md) and the templates in [`templates.md`](skills/manage-project-workspaces/reference/templates.md), which links one file per note type.

**Every note is named in PascalCase, area first and kind last**, so a sorted or truncated file list stays skimmable: `FrameworkIsFastapiOverDjango`, `GoPublicAudit`, `1701-NaturalSortAdApprovals`, `ProgressLog`, and workspace folders like `Projects/Orchard/`. A name never repeats what its folder says — no project name, no `Playbook` suffix, no ticket key. Names are unique within a workspace, acronyms are written as words, logs stay `YYYY-MM-DD`, and the `# Heading` inside each note is the readable form.

**A finished thread is closed, not left behind.** Its decisions, knowledge and leftover items move to their own notes, and the thread shrinks to a Goal / Outcome / Moved-to stub.

**Time tracking is optional, per project, and only on request.** `TimeTracking.md` is a phases table (estimate vs actual hours, variance, sittings, dates, links) plus a weekly-hours table. `dev-workbook hours` measures active hours from Claude Code transcripts; see [`time-tracking.md`](skills/manage-project-workspaces/reference/time-tracking.md).

`dev-workbook tokens` measures what the plugin costs in context per session (skill text, descriptions, reference and vault reads, hook output), grouped by plugin version, from your local transcripts; it prints sizes and counts only, never transcript text.

`dev-workbook lint` reports every note that breaks the contract, without changing anything; `condense-vault` works through the findings. Renames go through `dev-workbook rename`, which moves a note and rewrites every link and supersession reference to it; `dev-workbook delete [--dry-run] PATH` deletes one note with `git rm`, or refuses and says why: never under `Projects/` or `Contributions/`, never a folder listed as unmanaged or the root `Home.md`, `TasksArchive.md` and `WorkPlanning.md`, never in a vault without git history, and never a note that is untracked or has uncommitted changes, since its content would not be recoverable. It also refuses while a current note still links to it (by `[[link]]` or `supersedes:` / `superseded_by:`) and lists those notes; links from history notes (a workspace's `Log/` and `ProgressLog.md`, `TasksArchive.md`, `Archived/`) do not block, and the result lists them as left pointing at a deleted note. Links from folders listed as unmanaged are not checked, and neither are Markdown links such as `[x](Resources/foo.md)` or `.canvas` files: a delete does not count them and a rename does not rewrite them, so look for those by hand. The deletion is staged and committed by the next sync; `git log --diff-filter=D -- <path>` finds it and `git checkout <sha>^ -- <path>` restores the note. `dev-workbook qualify` rewrites ambiguous links to log days and structural files with their workspace path. `dev-workbook scan [--vault P] [--workspace Projects/<Name>]` checks the topic workspaces listed in `WorkspaceIndex.md` (or the one workspace named) and prints one JSON object, writing nothing: the lint findings for each workspace's own notes, `WorkspaceIndex.md` rows that don't match the folders (`topic-row-missing-folder`, `no-index-row`, `topic-row-no-about`, `unreadable-row`, `no-index`), and generated indexes or derived frontmatter that maintenance would rewrite now (`stale-index`, `stale-meta`, `index-blocked`, `unmaintainable-meta`). It has a 90-second budget, shows at most 50 findings per workspace and 200 in all with counts of what was left out, and refuses a `--workspace` outside `Projects/`, a symlink, or a vault whose `Projects/` is a symlink. `dev-workbook split --workspace Projects/<Name>` finds groups of at least 3 notes in a topic workspace that link mostly to each other (50 label-propagation runs over the wikilinks between its notes, keeping the links that fall in the same group in at least 90% of them), prints them as split candidates (plus `weaker`, groups with a cohesion of 0.6 to 0.8) in one JSON object, and writes nothing; it refuses a repo workspace, a path outside `Projects/` and a symlink.

### Workspace layout

A project workspace is **one note per fact**, filed by document type into `Log/`, `Decisions/`, `Threads/`, `Playbooks/`, `Tickets/`, `Research/`, `Notes/` and `Diagrams/`, with an optional `TimeTracking.md`, with `type:`/`status:` frontmatter and generated Topic, Tickets, Decisions and Threads indexes on top. A `.vault-config.json` in the workspace folder marks it as a workspace.

**A workspace doesn't need a code repo.** A topic workspace is for a subject or project you keep coming back to, often from the Claude desktop app, where it's the only record connecting separate chats. It has the same layout, an Overview with `**About:**` instead of a repo path, and a row in the index's own `## Topic workspaces` table, which repo matching never reads. Create one from the app (`create_workspace`) or by asking an agent. Use it by naming it: agents pass it to `brief` and `closeout` as `--workspace`.

The folder skeleton is **fixed** — every workspace uses the same folder names and document types, so the skills can rely on them. What varies per project is the vocabulary in `.vault-config.json`: the `topics` map and the index tuning (`min_hits`, `title_weight`, `root_notes`).

> [!note]
> **2.0 renamed every note to PascalCase.** A 1.x vault keeps working, because the skills still read the old names. Run `condense-vault` once to rename notes, folders and links, and to remove the stale generated `Topic Index.md`-style files.

> [!warning]
> **1.0 dropped the old flat layout.** Workspaces created before 1.0 — stacked `Progress Log.md`, `Decisions.md` and `Open Threads.md` — are no longer read or written. If you have one, pin the plugin to `v0.4.x`, run its `migrate-workspace` skill to convert it, then upgrade again. This version will tell you rather than guessing, and will never scaffold a second workspace alongside one it cannot read.

### Unmanaged folders

A top-level vault folder that belongs to something else — another plugin's data, a tool's files, your own — can be **synced but never changed**. List it in `.dev-workbook.json` at the vault root:

```json
{"unmanaged": ["HouseStyles"]}
```

- **Never changed.** Every listed folder: no maintenance, no naming lint, no condensing, no renaming or link rewriting. Its notes resolve only by their full path (`[[HouseStyles/Acme/PullRequest]]`), so a template never makes a bare link ambiguous.
- **Synced once you approve it on this machine.** Run `dev-workbook unmanaged --approve HouseStyles` (or `--approve` alone for every listed folder). From then on the folder is committed and pushed with the session, staged by background sessions, and counted as the plugin's own by the first-run check.
  - The approval is kept in the vault's git directory (shared by its worktrees), so it never travels. Approvals add up; a malformed settings file refuses approval instead of clearing it.
  - If git can't read the vault (a timeout, git missing, a safe-directory refusal), nothing extra is synced that session.
  - The settings file does travel, so another machine (or anyone who can push to the vault's remote) can add a folder to the list. That folder is never pushed from here until you approve it; the session start says it's waiting.
  - A vault that isn't a git repository pushes nothing, so there every listed folder counts as approved.
- **Entries:** one folder name at the vault root, in any letter case (letters, digits, space, `_`, `-`; no leading or trailing space). `Projects`, `Resources`, `Contributions`, `Archived` and symlinked folders can't be listed; a bad entry is reported and ignored.
- `dev-workbook unmanaged` lists each folder and whether this machine syncs it.

### Vault version control

> [!important]
> **This plugin commits and pushes your vault on your behalf.** If your vault is a git repository
> with a remote, work you do in a session is committed and pushed to that remote when the session
> ends, without a further prompt. That is the point of the plugin — but it means anything written
> into an owned folder leaves your machine. Read this section before installing if your vault holds
> anything you would not want pushed, and note the path-allowlist and secret-filename refusals below
> that bound what gets committed.

If your vault is itself a git repository, the plugin syncs it **at the session boundaries, not on
every write**: a `SessionStart` hook pulls it (`git pull --ff-only`) once as the session begins, and a
`SessionEnd` hook commits the session's work as one commit and pushes it. The skills themselves never
touch vault git while the hooks are running — each session start writes a heartbeat to
`.git/dev-workbook-hooks`, and a skill that finds it fresh just writes files. Under a harness with no
hooks (no heartbeat, or one over a day old), the skills pull before their first read and commit and
push the same owned paths when you type `/log-work`.

**What gets committed, and what does not.** The push hook does *not* `git add -A`. It commits only
paths the plugin's conventions own — `Projects/`, `Resources/`, `Contributions/`, any folder you
list as [unmanaged](#unmanaged-folders), and the root `Home.md`, `TasksArchive.md`, `WorkPlanning.md`
and `.dev-workbook.json` — so a stray file elsewhere in the vault is never published on your behalf. Two further refusals, each reported on stdout rather than done silently:

- **Secret-shaped filenames** (`.env`, `.envrc`, `*.pem`, `*.key`, `*.ppk`, `*.gpg`, `id_rsa*`, `.npmrc`, `.git-credentials`, `secrets.*`, and similar, in any letter case) are never
  committed, even inside an owned folder. That blocklist cannot be complete, so copy
  [`assets/vault-gitignore`](assets/vault-gitignore) to your vault root as its `.gitignore`.
- **Anything outside those folders** is left uncommitted and named in the hook's output, so you can
  decide what to do with it. `Archived/` is the deliberate exception: it holds retired material the
  plugin does not maintain, so changes there are neither committed nor mentioned.

**Only the plugin's paths go into its commit.** The commit names its paths, so anything you had already staged in the vault — a file outside the owned folders, a `.env` you ran `git add` on — stays staged and out of the plugin's commit.

**What gets pushed.** A push sends the whole branch, so the hooks push only when every unpushed commit is the plugin's own (its session commit, or condense-vault's) and none of them adds a secret-shaped file. If you committed something in the vault yourself and have not pushed it, the hooks leave the branch unpushed and say so; push it yourself once you have checked it, and the hooks carry on from there.

**Symlinks are never written through.** Git stores symlinks, so one can arrive with a pull. The maintenance pass, the version record, the background-session spool and `dev-workbook rename` and `dev-workbook delete` all refuse to write through a symlink or move a note out of the vault, and report it instead.

**When the hook declines entirely.** If the vault has a merge, rebase, cherry-pick or revert in
progress, has unresolved conflicts, or is on a detached HEAD, the hook commits nothing and says why.
Committing in those states would conclude an operation you were in the middle of, or write to a
commit that no branch can reach.

The session commit message is a single short line with no body and no attribution trailer, made on the
current branch (no branching). If the vault is not under version control, both hooks do nothing (they
never run `git init` for you), and a failed pull or push (no remote, offline, auth, conflicts) leaves
the local state and any commit in place rather than erroring.

The one exception is `condense-vault`, which makes its own commit: that run deletes files in bulk, so
it gets a dedicated, recoverable commit rather than being folded into the generic session commit. It too commits only the paths the run changed, by name, and pushes under the same rule as the hooks.

### The TasksArchive

`TasksArchive.md` at the vault root is a human-friendly, day-by-day summary — **one line per working
day**, newest month first, with a per-month list of the projects touched. It is the quick-reference to
scan before a personal update meeting, months after the fact; the per-repo `ProgressLog.md` files
remain the detailed record beneath it.

Rows are **terse by design** — two columns (`Date` and `Tasks`), and one short clause per project
touched that day, three to four words each, at a very high level. A ticket number appears only where
it is the shortest identifier. Links stay out of the table cells: an unescaped wikilink alias pipe
breaks the row into phantom columns, and the links crowd out the few words the cell should carry, so
the per-month `Month's Projects` line carries them instead.

The file is created as part of initial setup on first use against a vault, and appended to at session
close.

### Keeping the vault current across a session

The plugin bundles hooks for the vault's git sync, its start-of-session health checks, and its index
maintenance. No hook writes *progress* — ProgressLog entries, decisions and threads are written only
when you type `/log-work` (see "When progress gets logged" below). One hook does
write to the vault, though: the `SessionEnd` maintenance hook rewrites derived frontmatter and
regenerates index notes, described below.

- **On session start** (`SessionStart`) — if the vault is versioned, it's pulled (`git pull --ff-only`)
  once as the session begins (and on resume), so the whole session starts from the latest remote
  state. This is the only pull — the skills no longer pull per write.
- **On session start, file-size check** (`SessionStart`) — GitHub warns on files over 50 MB per file
  (and hard-rejects at 100 MB). The hook scans the vault for files within 5% of the warning cap
  (≥ 47.5 MB) and surfaces them so they can be dealt with before a push degrades or fails. The
  remedy is per file and always confirmed with you first: split oversized markdown at a natural
  boundary (per year/month or per topic, updating wikilinks), extract embedded base64 images or
  pasted data dumps into attachment files, or move genuinely binary files to Git LFS.
- **On session start, condense reminder** (`SessionStart`) — the `condense-vault` skill stamps
  `.condense-last-run` in the vault on every run; when that stamp is missing or more than 7 days
  old **and** there is work for it — something stale to condense, or workspace notes that break
  their format — this hook reminds the agent to offer the weekly condense run (it only offers — the
  run never starts unprompted).
- **On every prompt, `/log-work`** (`UserPromptSubmit`) — if the prompt holds `/log-work` as a word of its own, the hook adds a line to the agent's context to run the `log-work` skill at that point; it writes nothing and stays silent otherwise. It reads the prompt with `jq`, falling back to `python3` or `python`; with none of them it prints one line to stderr and does nothing. A session that was running before the update needs a restart to load it.
- **Background sessions write through a spool** — Claude Code blocks `Write`/`Edit` on a git checkout from a background session, and the vault is one. Instead of switching that protection off, the skills stage each note with `dev-workbook stage <vault path>` and edit the copy it prints, outside the vault. When the session ends, `SessionEnd` merges the staged notes in before maintenance and the commit: a note untouched meanwhile is replaced, one edited meanwhile is merged three ways (appends to the same day's log keep both sides), and an edit that conflicts is never written — it stays staged and the next session start says where. A spool whose session ended without its exit hook running is applied at the next session start. Only the paths the session-end hook commits are accepted. `dev-workbook staged` lists what is waiting.
- **One lock for every vault writer** — rename, delete, qualify, close-out, the desktop app's write tools, the spool merge, maintenance and the session-end commit all take the same exclusive lock on the vault, a `flock` file at `~/.local/state/dev-workbook/locks/vault-<device>-<inode>.lock`. It is keyed by the vault folder itself, so a symlink or a differently-cased spelling of the path names the same lock, and the OS drops it when a holder dies, so nothing goes stale. Scripts and the app wait up to 60 seconds (30 for the app's tools; `DEVWB_LOCK_WAIT` sets the wait, and caps every shorter one) and then fail with `vault busy: held by pid 123 (rename) since 14:02; retry`. Hooks wait less and skip instead: maintenance (20 seconds), the spool merge and the commit (10 at session end, at most 3 at session start), and say so in one line; the next session end does the work. The lock order is the session-end lock, then the vault lock. The network steps never hold the vault lock: the session-start pull fetches with no lock and then fast-forwards under it (waiting at most 3 seconds; if it is busy the fetched commits wait for the next session start, and the session context says so), and the push holds none. Plain Edit and Write by a coding agent cannot be locked.
- **On session end, index maintenance** (`SessionEnd`) — for each workspace that opts in with a
  `.vault-config.json`, this hook fills in derived frontmatter (`project`, `topics`, `tags`) and
  regenerates the Topic, Tickets, Threads and Decisions indexes. It runs *before* the push, so
  regenerated indexes land in the same commit as the notes that changed them. It never deletes or
  moves a file and never edits a note body. Generated indexes carry a `_Generated —` marker and an
  index without that marker is left alone, so a hand-written one is never clobbered; hand-written
  `topics:` are likewise respected. Requires `python3` — without it the hook exits silently. A run stops after 10 seconds (a typical one takes well under one), and a topic pattern that takes over a quarter of a second on one note is skipped for the rest of the run; either is reported at the next session start.

  **Sessions started before an upgrade leave the vault alone.** Hooks load when a session starts,
  so a session still open from before an upgrade would otherwise regenerate indexes in the old
  format when it exits. Each session start records the plugin version in
  `Projects/.dev-workbook-version`, which the session commit syncs to your other machines, and a
  maintenance hook older than that record does nothing. A session start on an out-of-date install
  says so.

- **On session end** (`SessionEnd`) — if the vault is versioned and the plugin's own folders have
  pending changes, they're committed as one commit and pushed. This is the counterpart to the
  session-start pull, and it's the only place the vault is pushed; if an earlier push failed, it also
  retries any unpushed commits. It commits a selected path list rather than everything in the vault,
  and refuses outright while a merge or rebase is in progress or HEAD is detached — see
  "Vault version control" above. Maintenance, commit and push run in a detached background job,
  because Claude Code allows exit hooks only 1.5 seconds and a push alone can take longer; a
  session started before that job finishes waits for it, for up to 12 seconds. A push is stopped after 20 seconds, so a stalled connection cannot keep that job running; the commit stays local and the next session start pushes it. The session-start pull fits its own pushes and pull inside its 20-second hook timeout the same way. Anything it reports reaches the next
  session start.

### When progress gets logged

Nothing is written to the vault until you type `/log-work`, or ask for one specific write. **This is a breaking change in 4.0.0:** "log progress", "update the vault", "wrap up" and "close out the session" no longer write anything. The agent says that `/log-work` does it.

- **You type `/log-work`** — alone, or inside a longer prompt ("do task A, then /log-work, then task B"). The `log-work` skill runs at `/log-work`'s position in the message and covers the work up to that point. Claude Code expands a slash command only at the start of a prompt, so a `UserPromptSubmit` hook points out a `/log-work` anywhere else in it; other harnesses rely on the skill's description. `/log-work` in backticks or a fenced code block, and paths such as `/var/log` or `--dir=/log`, do not count; a one-line ```` ```snippet``` ```` is inline code, not a fence. The log's one-line report says what it covered.
- **You ask for one specific write** — "record this decision" or "close this thread" makes that one write and no close-out.

On `/log-work` it does the whole write in one pass: the day's log (merged into one block if the day already has one), each touched ticket's `**Status:**` and `**Next:**`, the Overview's `## Next up` pointers, any thread, playbook and decision updates, and the day's row in `TasksArchive.md`. Nothing is written mid-session while you work, and no hook nags for it — earlier versions reminded on every `Stop` (i.e. every turn), which interrupted the coding work it was meant to record. Reading the vault is unrestricted.

Vault reads and writes are also kept out of the transcript: notes are extracted with targeted
`grep`/`sed` rather than read whole, writes are silent, and the agent reports what it wrote in a line
instead of echoing the note — so vault I/O doesn't bury your actual work, even in verbose mode.

All hooks **fail open** — if the vault path is unset, it's not a git repo, or anything goes wrong,
they exit silently and never block or error a turn. They activate automatically once the plugin is
installed via the marketplace; no configuration beyond the vault path is needed.

## Support and bug reports

This is a personal project, maintained in spare time. Issues are read, but there is **no
response-time commitment and no guarantee that any given bug gets fixed**. Bug reports are still
genuinely useful — the plugin was built by one person against one vault, so most of what is wrong
with it is only visible from a vault laid out differently.

- **Found a bug?** [Open an issue](https://github.com/caroline-jeffra/dev-workbook/issues/new/choose).
  The template asks for the commit SHA, how you installed it, and any hook output; those three
  usually settle it.
- **Security problem** — data loss, a secret getting committed, anything written outside your vault?
  Report it privately via the **Security** tab, not a public issue. See [SECURITY.md](SECURITY.md).
- **Pull requests** are welcome but may sit for a while. For anything beyond a small fix, open an
  issue first so the design is agreed before you spend the time.

Two things worth knowing before reporting: the marketplace installs from the branch rather than a
tag, so please give the **commit SHA** as well as the version, and the **symlink install path
installs no hooks**, which accounts for a good share of "the hooks never run" reports.
