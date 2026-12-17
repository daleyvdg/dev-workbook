// Tests for the OpenCode adapter (adapters/opencode/server.js) against a fake plugin context and
// a stub `dev-workbook`. The adapter finds the CLI and skills relative to its own file, so each
// test copies it into a scratch plugin root.
//
//     node --test tests/test-opencode-adapter.mjs

import assert from "node:assert/strict";
import { chmodSync, copyFileSync, mkdirSync, mkdtempSync, readFileSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { after, test } from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";

const REPO = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const scratch = realpathSync(mkdtempSync(path.join(tmpdir(), "devwb-opencode-")));
after(() => rmSync(scratch, { recursive: true, force: true }));

// STUB_MODE: ok (default), fail (exit 1), slow (sleep 0.3s first).
const STUB = `#!/usr/bin/env bash
[ "\${STUB_MODE-}" = slow ] && sleep 0.3
# Git Bash spells the directory /tmp/x; the test compares Node's own spelling.
dir="$PWD"; command -v cygpath >/dev/null 2>&1 && dir="$(cygpath -w "$dir")"
printf '%s %s\\n' "$*" "$dir" >> "$STUB_LOG"
[ "\${STUB_MODE-}" = fail ] && exit 1
[ "$1" = start ] && printf 'VAULT CONTEXT\\n'
exit 0
`;

let n = 0;
async function load({ cli = true } = {}) {
  const root = path.join(scratch, `root${++n}`);
  mkdirSync(path.join(root, "adapters", "opencode"), { recursive: true });
  copyFileSync(path.join(REPO, "adapters", "opencode", "server.js"), path.join(root, "adapters", "opencode", "server.js"));
  mkdirSync(path.join(root, "skills", "alpha"), { recursive: true });
  mkdirSync(path.join(root, "skills", "no-skill-file"), { recursive: true });
  writeFileSync(path.join(root, "skills", "alpha", "SKILL.md"), '---\nname: alpha\ndescription: "Alpha skill: does A"\nallowed-tools: Bash(x *)\n---\n\n# Alpha\n\nSee [ref](reference/x.md).\n');
  if (cli) {
    mkdirSync(path.join(root, "bin"));
    writeFileSync(path.join(root, "bin", "dev-workbook"), STUB);
    chmodSync(path.join(root, "bin", "dev-workbook"), 0o755);
  }
  process.env.STUB_LOG = path.join(root, "calls.log");
  writeFileSync(process.env.STUB_LOG, "");
  const mod = await import(pathToFileURL(path.join(root, "adapters", "opencode", "server.js")).href);
  return { root, plugin: mod.default, readSkills: mod.readSkills, calls: () => readFileSync(process.env.STUB_LOG, "utf8").split("\n").filter(Boolean) };
}

// A fake OpenCode plugin context: sessions by id, an event stream the test feeds, captured hooks.
function fakeContext({ sessions = {}, options = {}, existingSkills = [] } = {}) {
  const hooks = {};
  const skills = new Map(existingSkills.map((s) => [s.id, s]));
  const queue = [];
  let wake;
  const ctx = {
    options,
    skill: {
      transform: async (cb) => {
        cb({ get: (id) => skills.get(id), add: (s) => skills.set(s.id, s), list: () => [...skills.values()] });
        return { dispose: async () => {} };
      },
    },
    session: {
      hook: async (name, cb) => {
        hooks[name] = cb;
        return { dispose: async () => {} };
      },
      get: async ({ sessionID }) => {
        if (!sessions[sessionID]) throw new Error("no such session");
        return sessions[sessionID];
      },
    },
    event: {
      subscribe: ({ types, signal }) => ({
        async *[Symbol.asyncIterator]() {
          while (!signal?.aborted) {
            if (queue.length) {
              const ev = queue.shift();
              if (!types || types.includes(ev.type)) yield ev;
              continue;
            }
            await new Promise((r) => {
              wake = r;
              signal?.addEventListener("abort", r, { once: true });
            });
          }
        },
      }),
    },
  };
  const emit = async (type, sessionID) => {
    queue.push({ type, data: { sessionID } });
    wake?.();
    await tick();
  };
  // One model request: run the context hook and return what it pushed onto `system`.
  const request = async (sessionID) => {
    const input = { sessionID, agent: "build", system: [{ type: "text", text: "base" }] };
    await hooks.context(input);
    return input.system.slice(1).map((p) => p.text);
  };
  return { ctx, emit, request, skills };
}

const tick = (ms = 20) => new Promise((r) => setTimeout(r, ms));
const root = (dir) => ({ id: "x", location: { directory: dir } });

test("registers the skills with their real paths and without frontmatter", async () => {
  const { root: r, plugin } = await load();
  const f = fakeContext();
  await plugin.setup(f.ctx);
  const alpha = f.skills.get("alpha");
  assert.equal(alpha.path, path.join(r, "skills", "alpha", "SKILL.md"));
  assert.equal(alpha.description, "Alpha skill: does A");
  assert.ok(alpha.content.startsWith("# Alpha"), alpha.content);
  assert.equal(f.skills.size, 1, "a folder without SKILL.md is skipped");
});

test("a skill already installed another way is left alone", async () => {
  const { plugin } = await load();
  const mine = { id: "alpha", name: "alpha", path: "/elsewhere/SKILL.md", content: "mine" };
  const f = fakeContext({ existingSkills: [mine] });
  await plugin.setup(f.ctx);
  assert.equal(f.skills.get("alpha"), mine);
});

test("start runs once per root session, in its directory, and its text is injected on every request", async () => {
  const { plugin, calls } = await load();
  const f = fakeContext({ sessions: { s1: root(scratch) } });
  await plugin.setup(f.ctx);
  const [a, b] = await Promise.all([f.request("s1"), f.request("s1")]);
  const c = await f.request("s1");
  for (const got of [a, b, c]) assert.deepEqual(got, ["VAULT CONTEXT"]);
  assert.deepEqual(calls(), [`start --format plain ${scratch}`]);
});

test("subagent sessions get no start and no context", async () => {
  const { plugin, calls } = await load();
  const f = fakeContext({ sessions: { kid: { ...root(scratch), parentID: "s1" } } });
  await plugin.setup(f.ctx);
  assert.deepEqual(await f.request("kid"), []);
  assert.deepEqual(calls(), []);
});

test("end runs once after the idle delay, and new work resets the delay", async () => {
  const { plugin, calls } = await load();
  const f = fakeContext({ sessions: { s1: root(scratch) }, options: { idleMinutes: 0.1 / 60 } }); // 100ms
  await plugin.setup(f.ctx);
  await f.request("s1");
  await f.emit("session.execution.succeeded", "s1");
  await tick(50);
  await f.emit("session.execution.started", "s1");
  await tick(150);
  assert.ok(!calls().some((c) => c.startsWith("end")), "work started before the delay ran out");
  await f.emit("session.execution.succeeded", "s1");
  await tick(200);
  assert.equal(calls().filter((c) => c.startsWith("end")).length, 1);
});

test("deleting a session ends at once; events for sessions it never started are ignored", async () => {
  const { plugin, calls } = await load();
  const f = fakeContext({ sessions: { s1: root(scratch) } });
  await plugin.setup(f.ctx);
  await f.emit("session.execution.succeeded", "other");
  await f.emit("session.deleted", "other");
  assert.deepEqual(calls(), []);
  await f.request("s1");
  await f.emit("session.execution.succeeded", "s1");
  await f.emit("session.deleted", "s1");
  await tick(100);
  assert.equal(calls().filter((c) => c.startsWith("end")).length, 1);
});

test("cleanup awaits end when a session worked, and skips it when none did", async () => {
  const { plugin, calls } = await load();
  const idle = fakeContext();
  await (await plugin.setup(idle.ctx))();
  assert.deepEqual(calls(), []);

  process.env.STUB_MODE = "slow";
  try {
    const f = fakeContext({ sessions: { s1: root(scratch) } });
    const cleanup = await plugin.setup(f.ctx);
    await f.request("s1");
    await f.emit("session.execution.started", "s1");
    await cleanup();
    assert.equal(calls().filter((c) => c.startsWith("end")).length, 1, "end finished before cleanup returned");
  } finally {
    delete process.env.STUB_MODE;
  }
});

test("a failing or missing dev-workbook never throws and injects nothing", async () => {
  process.env.STUB_MODE = "fail";
  const warn = console.warn;
  const warnings = [];
  console.warn = (m) => warnings.push(m);
  const savedPath = process.env.PATH;
  try {
    const failing = await load();
    const f = fakeContext({ sessions: { s1: root(scratch) } });
    const cleanup = await failing.plugin.setup(f.ctx);
    assert.deepEqual(await f.request("s1"), []);
    await f.emit("session.execution.succeeded", "s1");
    await cleanup();

    const missing = await load({ cli: false });
    process.env.PATH = "/usr/bin:/bin";
    const g = fakeContext({ sessions: { s1: root(scratch) } });
    const cleanup2 = await missing.plugin.setup(g.ctx);
    assert.deepEqual(await g.request("s1"), []);
    await cleanup2();
    assert.ok(warnings.some((w) => /exited 1/.test(w)), warnings.join("\n"));
    assert.ok(warnings.some((w) => /not found/.test(w)), warnings.join("\n"));
  } finally {
    console.warn = warn;
    process.env.PATH = savedPath;
    delete process.env.STUB_MODE;
  }
});

test("the real skills all register", async () => {
  const { readSkills } = await import(pathToFileURL(path.join(REPO, "adapters", "opencode", "server.js")).href);
  const skills = readSkills(REPO);
  assert.deepEqual(skills.map((s) => s.id), ["capture-notes", "condense-vault", "ingest-project-docs", "log-work", "manage-project-workspaces", "summarize-contribution"]);
  for (const s of skills) {
    assert.ok(s.description && s.description.length > 40, `${s.id} has a description`);
    assert.ok(!s.content.startsWith("---"), `${s.id} content has no frontmatter`);
  }
});
