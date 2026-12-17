---
name: log-work
allowed-tools: Bash(dev-workbook *)
description: Writes the session's progress to the vault when the user types /log-work, alone or as a step in a longer prompt ("do A, then /log-work, then B").
---

# Logging the session

`/log-work` is the one way to log a session. It runs the whole write route of [manage-project-workspaces](../manage-project-workspaces/SKILL.md): find the workspace, check it, update the notes the work touched, and make the one-pass close-out.

**Links into another skill** (`../<skill>/…`) don't open when this skill is installed on its own: run `dev-workbook ref <skill>/<path>` instead, with `--section <heading>` for one `##` section.

## Where `/log-work` sits

`/log-work` can stand alone or sit inside a longer prompt ("do task A, then /log-work, then task B"). Claude Code expands a slash command only at the very start of a prompt, so a `/log-work` further in is plain text: the `UserPromptSubmit` hook points it out, and this skill's description carries it where the hook is not installed.

- **Run it at its position in the message.** Do the work asked before `/log-work` first, then log, then carry on with what follows. The log covers the work up to that point, not what comes after.
- **Do not run it** when the user is only talking about the `/log-work` command (explaining it, quoting it, asking how it works).
- **Do not run it twice** for one `/log-work`: if this skill is already loaded for it, the hook's reminder needs no second run.

## Steps

1. Read [manage-project-workspaces](../manage-project-workspaces/SKILL.md) (`dev-workbook ref manage-project-workspaces/SKILL.md` when installed alone) and follow its **Write** route in full: run `dev-workbook context`, locate the workspace (Step 1), check it is structured (Step 1b), read [scaffold.md](../manage-project-workspaces/reference/scaffold.md) first if the workspace or a vault-level file is missing, then read [closeout.md](../manage-project-workspaces/reference/closeout.md) and follow it.
2. Do the whole write in one pass, ending with the single `dev-workbook closeout` call. The skill-level rules about vault I/O, sync and background sessions apply unchanged.
3. **Refresh the contribution summary** after the close-out, when the work being logged is career-relevant: it carries a `Case study:` flag, starts a new major effort, or changes an existing effort's outcome or judgement calls. Read [summarize-contribution](../summarize-contribution/SKILL.md) (`dev-workbook ref summarize-contribution/SKILL.md` when installed alone) and update `Contributions/<project>.md` by its **Updating** rules — the pre-write pass, integrate never staple, the confidentiality filter — scoped to this log, its decisions and its flags. Skip its Step 5 question unless an outcome the summary needs is missing. If the file does not exist yet, create it with that skill's full workflow. Routine work (a typo fix, a dependency bump with no story) gets no refresh.
4. Report in one line what the log covered and what happened to the summary ("logged the work up to /log-work: the parser fix and its tests; contribution summary updated — new case study `detective-bug`" or "…; contribution summary skipped — routine work"), so a wrong scope is visible.

A second `/log-work` the same day merges into that day's log; it does not stack entries.
