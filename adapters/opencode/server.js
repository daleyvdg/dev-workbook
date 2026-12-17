// dev-workbook for OpenCode 2 (plugin API V2): the vault sync and session-start context the Claude
// Code hooks give, plus the six skills. Load it by pointing OpenCode at this folder:
//
//     "plugins": ["file:///path/to/dev-workbook/adapters/opencode"]
//
// Plain ESM with Node built-ins only: no build step, no dependencies. `Plugin.define` is the
// identity function, so a plain default export is the same plugin.
//
// What OpenCode 2.4 does, checked by running it (2026-11-30), and why the code looks like this:
// - There is no session-start signal: a root session's `session.created` arrives before a plugin's
//   event stream connects. So the `context` hook, which runs before every model request, starts a
//   session on its first call and reuses the result after.
// - Subagent sessions also run `context`. They have a `parentID` and are skipped, as Claude Code
//   gives subagents no SessionStart context.
// - The server is often a long-lived background service whose working directory is not the repo,
//   so `start` runs in the session's own directory.
// - There is no session-end signal either. `end` runs once a root session has been idle for
//   `idleMinutes` (default 5), when a session is deleted or archived, and when the plugin is
//   cleaned up (OpenCode awaits the cleanup before exiting). `end` holds a lock and does nothing
//   on a clean vault, so running it more often than needed is harmless; a killed terminal skips
//   it, and the next `start` commits what was left.
//
// Fails open like the hooks: a missing `dev-workbook`, a non-zero exit or a timeout is logged
// once and never thrown into OpenCode.

import { execFile } from "node:child_process";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..");
const RUN_TIMEOUT_MS = 60_000;
const END_EVENTS = ["session.execution.succeeded", "session.execution.failed", "session.execution.interrupted"];
const GONE_EVENTS = ["session.deleted", "session.archived"];

// The plugin's own CLI first: it is the same release as this file. PATH is the fallback for a
// copy of the adapter that lives outside the plugin.
function cli() {
  const own = path.join(ROOT, "bin", "dev-workbook");
  return existsSync(own) ? own : "dev-workbook";
}

// Windows runs neither a shebang script nor a polyglot launcher directly: run the CLI with Git
// Bash, found on PATH (never WSL's bash.exe in System32) or beside git.exe (Git/cmd -> Git/bin).
function windowsBash() {
  const dirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  for (const dir of dirs) {
    const candidate = path.join(dir, "bash.exe");
    if (!/[\\/]system32([\\/]|$)/i.test(dir) && existsSync(candidate)) return candidate;
  }
  for (const dir of dirs) {
    if (existsSync(path.join(dir, "git.exe"))) {
      const candidate = path.join(dir, "..", "bin", "bash.exe");
      if (existsSync(candidate)) return candidate;
    }
  }
  return "bash";
}

// [file, args] for execFile.
function command(args) {
  const target = cli();
  if (process.platform !== "win32") return [target, args];
  return target === "dev-workbook"
    ? [windowsBash(), ["-c", 'exec dev-workbook "$@"', "dev-workbook", ...args]]
    : [windowsBash(), [target, ...args]];
}

const warned = new Set();
function warn(key, message) {
  if (warned.has(key)) return;
  warned.add(key);
  console.warn(`[dev-workbook] ${message}`);
}

// Resolves with stdout, or "" on any failure. Never rejects.
function run(args, cwd) {
  return new Promise((resolve) => {
    try {
      const [file, argv] = command(args);
      execFile(file, argv, { cwd, timeout: RUN_TIMEOUT_MS, maxBuffer: 1 << 20 }, (error, stdout) => {
        if (error) {
          // 127: under Windows' bash -c, the shell's own "command not found".
          const missing = error.code === "ENOENT" || (process.platform === "win32" && error.code === 127);
          const why = missing ? "not found on PATH" : error.killed ? "timed out" : `exited ${error.code}`;
          warn(`${args[0]}:${why}`, `dev-workbook ${args[0]} ${why}; continuing without it`);
          resolve("");
        } else resolve(String(stdout));
      });
    } catch (error) {
      warn(`${args[0]}:spawn`, `dev-workbook ${args[0]} could not run: ${error}`);
      resolve("");
    }
  });
}

/** The plugin's skills as OpenCode skill records, read from skills/<name>/SKILL.md. */
export function readSkills(root = ROOT) {
  const dir = path.join(root, "skills");
  const skills = [];
  for (const name of readdirSync(dir).sort()) {
    const file = path.join(dir, name, "SKILL.md");
    if (!existsSync(file)) continue;
    const text = readFileSync(file, "utf8");
    const front = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(text);
    if (!front) continue;
    const fields = {};
    for (const line of front[1].split(/\r?\n/)) {
      const kv = /^([A-Za-z][\w-]*):\s*(.*)$/.exec(line);
      if (kv) fields[kv[1]] = kv[2].trim().replace(/^(["'])(.*)\1$/, "$2");
    }
    const id = fields.name || name;
    // `path` is the SKILL.md itself: OpenCode tells the model its folder is the skill's base
    // directory, so the skills' relative links resolve.
    skills.push({ id, name: id, description: fields.description, path: file, content: text.slice(front[0].length).replace(/^\s+/, "") });
  }
  return skills;
}

export default {
  id: "dev-workbook",
  async setup(ctx) {
    const minutes = Number(ctx.options?.idleMinutes);
    const idleMs = (Number.isFinite(minutes) && minutes >= 0 ? minutes : 5) * 60_000;
    const starts = new Map(); // sessionID → Promise<context text>, root and subagent sessions alike
    const roots = new Set(); // root sessions this plugin started
    let timer;
    let pending = false; // a root session has worked since the last `end`
    let ending = Promise.resolve();

    const endNow = () => {
      clearTimeout(timer);
      timer = undefined;
      if (!pending) return ending;
      pending = false;
      ending = ending.then(() => run(["end"]));
      return ending;
    };

    const start = (sessionID) => {
      if (!starts.has(sessionID)) {
        starts.set(sessionID, (async () => {
          let info;
          try {
            info = await ctx.session.get({ sessionID });
          } catch {
            info = undefined; // unknown session: treat it as a root in the server's directory
          }
          if (info?.parentID) return "";
          roots.add(sessionID);
          return (await run(["start", "--format", "plain"], info?.location?.directory)).trim();
        })());
      }
      return starts.get(sessionID);
    };

    try {
      const skills = readSkills();
      await ctx.skill.transform((editor) => {
        // A copy of a skill installed some other way (e.g. ~/.agents/skills) wins.
        for (const skill of skills) if (!editor.get(skill.id)) editor.add(skill);
      });
    } catch (error) {
      warn("skills", `could not register skills: ${error}`);
    }

    await ctx.session.hook("context", async (input) => {
      try {
        const text = await start(input.sessionID);
        if (text) input.system.push({ type: "text", text });
      } catch (error) {
        warn("context", `session context failed: ${error}`);
      }
    });

    const abort = new AbortController();
    (async () => {
      const types = ["session.execution.started", ...END_EVENTS, ...GONE_EVENTS];
      for await (const event of ctx.event.subscribe({ types, signal: abort.signal })) {
        const id = event?.data?.sessionID;
        if (GONE_EVENTS.includes(event.type)) {
          starts.delete(id);
          if (roots.delete(id)) endNow();
          continue;
        }
        if (!roots.has(id)) continue;
        if (event.type === "session.execution.started") {
          clearTimeout(timer);
          timer = undefined;
          pending = true;
        } else {
          pending = true;
          clearTimeout(timer);
          timer = setTimeout(endNow, idleMs);
          timer.unref?.();
        }
      }
    })().catch((error) => {
      if (!abort.signal.aborted) warn("events", `event stream ended: ${error}`);
    });

    return async () => {
      abort.abort();
      await endNow();
    };
  },
};
