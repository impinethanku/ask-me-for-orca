import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { link, mkdir, mkdtemp, readdir, readFile, rm, symlink, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { after, test } from "node:test";
import { keepChecking, LISTED, newer, updates } from "../worker/update.mjs";

const DAY = 24 * 60 * 60 * 1000;
const folders: string[] = [];
after(() => Promise.all(folders.map((folder) => rm(folder, { recursive: true, force: true }))));
const file = async () => {
  folders.push(await mkdtemp(join(tmpdir(), "update-test-")));
  return join(folders.at(-1)!, "sub", "update.json");
};
/** The marketplace's status file with this plugin in it. */
const status = (version: string, state = "listed") => ({
  statusVersion: 1,
  repos: { "impinethanku/ask-me-for-orca": { state, ref: `refs/tags/impinethanku/ask-me-for-orca/${version}` } },
});

const answers = (body: unknown, status = 200) => {
  const asked: [string, RequestInit | undefined][] = [];
  const fetch = (async (url: string, init?: RequestInit) => {
    asked.push([url, init]);
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
  }) as unknown as typeof globalThis.fetch;
  return { asked, fetch };
};

test("versions are compared as numbers", () => {
  assert.ok(newer("v1.10.0", "1.9.0"));
  assert.ok(newer("2.0.0", "1.99.99"));
  assert.ok(!newer("1.9.0", "1.10.0"));
  assert.ok(!newer("1.2.3", "v1.2.3"));
  for (const odd of ["", "1.3", "1.3.0-beta.1", "latest", "<b>9.9.9</b>", "9999999.0.0"]) assert.ok(!newer(odd, "1.0.0"), odd);
});

test("a newer release is told with its page, and GitHub is asked once a day with nothing about the person", async () => {
  const path = await file();
  const { asked, fetch } = answers(status("1.10.0"));
  let time = 1_000_000_000_000;
  const u = updates({ installed: "1.9.0", file: path, fetch, now: () => time });
  assert.equal(await u.current(), null);
  await u.setOn(true);
  await u.check();
  await u.check();
  assert.deepEqual(await u.current(), { version: "1.10.0", url: "https://github.com/impinethanku/ask-me-for-orca/releases/tag/v1.10.0", page: "https://orca.dev/plugins/impinethanku.ask-popup?catalog=community" });
  assert.equal(asked.length, 1);
  assert.equal(asked[0]![0], LISTED);
  assert.deepEqual(asked[0]![1]!.headers, { accept: "application/vnd.github.raw" });
  assert.equal(asked[0]![1]!.body, undefined);
  // a restart reads what was saved and does not ask again
  const again = updates({ installed: "1.9.0", file: path, fetch, now: () => time });
  await again.setOn(true);
  await again.check();
  assert.equal((await again.current())?.version, "1.10.0");
  assert.equal(asked.length, 1);
  time += DAY;
  await again.check();
  assert.equal(asked.length, 2);
  // after the update there is nothing to tell
  const updated = updates({ installed: "1.10.0", file: path, fetch, now: () => time });
  await updated.setOn(true);
  assert.equal(await updated.current(), null);
});

test("no newer release, a failure, a rate limit and an odd answer say nothing", async () => {
  const offline = (async () => { throw new TypeError("fetch failed"); }) as unknown as typeof globalThis.fetch;
  const cases: typeof globalThis.fetch[] = [
    offline,
    answers(status("1.9.0")).fetch,
    answers(status("1.8.0")).fetch,
    answers(status("2.0.0", "rejected")).fetch,
    answers(status("2.0.0-rc.1")).fetch,
    answers(status("2.0.0<img src=x>")).fetch,
    answers(status("nested/2.0.0")).fetch,
    answers({ ...status("2.0.0"), statusVersion: 2 }).fetch,
    answers({ statusVersion: 1, repos: { "someone/else": { state: "listed", ref: "refs/tags/someone/else/9.0.0" } } }).fetch,
    answers({ statusVersion: 1, repos: { "impinethanku/ask-me-for-orca": { state: "listed", ref: "v2.0.0" } } }).fetch,
    answers({ statusVersion: 1, repos: { "impinethanku/ask-me-for-orca": { state: "listed", ref: 3 } } }).fetch,
    // another owner's name as long as ours: the version at the same place is not ours
    answers({ statusVersion: 1, repos: { "impinethanku/ask-me-for-orca": { state: "listed", ref: "refs/tags/impinethankx/ask-me-for-orca/2.0.0" } } }).fetch,
    answers({ statusVersion: 1 }).fetch,
    answers(status("2.0.0"), 404).fetch,
    answers({ message: "API rate limit exceeded" }, 403).fetch,
    answers(status("2.0.0"), 429).fetch,
    answers("<html>").fetch,
    answers("null").fetch,
  ];
  for (const fetch of cases) {
    const u = updates({ installed: "1.9.0", file: await file(), fetch });
    await u.setOn(true);
    await u.check();
    assert.equal(await u.current(), null);
  }
});

test("a failed question keeps what was known and waits a day too; a broken file is asked over", async () => {
  const path = await file();
  let time = 1_000_000_000_000;
  const first = updates({ installed: "1.0.0", file: path, fetch: answers(status("1.1.0")).fetch, now: () => time });
  await first.setOn(true);
  await first.check();
  time += DAY;
  const bad = answers({}, 500);
  const second = updates({ installed: "1.0.0", file: path, fetch: bad.fetch, now: () => time });
  await second.setOn(true);
  await second.check();
  await second.check();
  assert.equal((await second.current())?.version, "1.1.0");
  assert.equal(bad.asked.length, 1);
  assert.equal(JSON.parse(await readFile(path, "utf8")).checkedAt, time);
  await writeFile(path, "not json");
  const fresh = answers(status("1.2.0"));
  const third = updates({ installed: "1.0.0", file: path, fetch: fresh.fetch, now: () => time });
  await third.setOn(true);
  await third.check();
  assert.equal(fresh.asked.length, 1);
});

test("the first check waits, then it repeats, and stopping ends it", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let checks = 0;
  const stop = keepChecking(() => checks++, 1000, 5000);
  t.mock.timers.tick(999);
  assert.equal(checks, 0);
  t.mock.timers.tick(1);
  t.mock.timers.tick(5000);
  assert.equal(checks, 2);
  stop();
  t.mock.timers.tick(10_000);
  assert.equal(checks, 2);
});

test("turned off, nothing is asked or told, across restarts; turned on again, it asks right away", async () => {
  const path = await file();
  const { asked, fetch } = answers(status("1.1.0"));
  const first = updates({ installed: "1.0.0", file: path, fetch });
  assert.equal(await first.setOn(true), false); // the start's own timer asks
  await first.check();
  assert.equal(await first.setOn(true), false);
  await first.setOn(false);
  assert.equal(await first.current(), null);
  const restarted = updates({ installed: "1.0.0", file: path, fetch, now: () => Date.now() + 2 * DAY });
  await restarted.check();
  assert.equal(await restarted.current(), null);
  assert.equal(asked.length, 1);
  // the same day as the last question
  const sameDay = updates({ installed: "1.0.0", file: path, fetch });
  assert.equal(await sameDay.setOn(true), true);
  await sameDay.check();
  assert.equal(asked.length, 2);
  assert.equal((await sameDay.current())?.version, "1.1.0");
});

test("nothing is asked before this run is told the notice is on; a check that came too early is made up", async () => {
  const path = await file();
  const { asked, fetch } = answers(status("9.0.0"));
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, '{"checkedAt":1,"tag":"","off":tr'); // turned off, then cut off while writing
  const broken = updates({ installed: "1.0.0", file: path, fetch });
  await broken.check();
  const unwritable = join(dirname(path), "folder.json");
  await mkdir(unwritable);
  const first = updates({ installed: "1.0.0", file: unwritable, fetch });
  await first.setOn(false);
  await updates({ installed: "1.0.0", file: unwritable, fetch }).check();
  assert.equal(asked.length, 0);
  assert.equal(await broken.setOn(true), true);
  await broken.check();
  assert.equal(asked.length, 1);
});

test("turned off while the time of the question is being saved, nothing is sent", async () => {
  const { asked, fetch } = answers(status("9.0.0"));
  let off: Promise<unknown> | undefined;
  const u = updates({ installed: "1.0.0", file: await file(), fetch, now: () => ((off ??= u.setOn(false)), Date.now()) });
  await u.setOn(true);
  await u.check();
  await off;
  assert.equal(asked.length, 0);
});

test("a link in the saved file's place is replaced, not written through", async () => {
  const path = await file(), target = join(dirname(path), "other");
  await mkdir(dirname(path), { recursive: true });
  await writeFile(target, "keep");
  await link(target, path);
  const u = updates({ installed: "1.0.0", file: path, fetch: answers(status("1.1.0")).fetch });
  await u.setOn(true);
  await u.check();
  assert.equal(await readFile(target, "utf8"), "keep");
  assert.equal(JSON.parse(await readFile(path, "utf8")).tag, "v1.1.0");
  assert.deepEqual(await readdir(dirname(path)), ["other", "update.json"]);
});

test("a symbolic link or a pipe in the saved file's place is not read", { skip: process.platform === "win32" && "no pipes as files", timeout: 5000 }, async () => {
  const path = await file(), target = join(dirname(path), "other");
  await mkdir(dirname(path), { recursive: true });
  await writeFile(target, JSON.stringify({ tag: "v9.0.0" }));
  await symlink(target, path);
  const linked = updates({ installed: "1.0.0", file: path, fetch: answers({}, 500).fetch });
  await linked.setOn(true);
  assert.equal(await linked.current(), null);
  await rm(path);
  execFileSync("mkfifo", [path]);
  const piped = updates({ installed: "1.0.0", file: path, fetch: answers({}, 500).fetch });
  await piped.setOn(true);
  assert.equal(await piped.current(), null);
});

test("a check that fails does not leave a rejection behind", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  let unhandled = 0, checks = 0;
  const count = () => void unhandled++;
  process.on("unhandledRejection", count);
  const stop = keepChecking(async () => { checks++; throw new Error("settings"); }, 1000, 5000);
  t.mock.timers.tick(1000);
  t.mock.timers.tick(5000);
  stop();
  await new Promise((done) => setImmediate(done));
  process.off("unhandledRejection", count);
  assert.equal(checks, 2);
  assert.equal(unhandled, 0);
});

test("turned off and on while the question is out, it is not asked a second time", { timeout: 5000 }, async () => {
  const path = await file();
  let asked = 0, answer!: () => void, out!: () => void;
  const sent = new Promise<void>((done) => (out = done));
  const fetch = (() => (asked++, out(), new Promise<Response>((done) => (answer = () => done(new Response(JSON.stringify(status("1.1.0")))))))) as unknown as typeof globalThis.fetch;
  const u = updates({ installed: "1.0.0", file: path, fetch });
  await u.setOn(true);
  const first = u.check();
  await sent;
  await u.setOn(false);
  await u.setOn(true);
  answer();
  await first;
  await u.check();
  assert.equal(asked, 1);
  assert.equal((await u.current())?.version, "1.1.0");
});

test("a day later, an answer that cannot be read keeps the release, and one that does not list it drops it", async () => {
  const path = await file();
  let time = 1_000_000_000_000;
  const after = async (fetch: typeof globalThis.fetch) => {
    time += DAY;
    const u = updates({ installed: "1.0.0", file: path, fetch, now: () => time });
    await u.setOn(true);
    await u.check();
    return (await u.current())?.version;
  };
  const cut = (async () => new Response('{"statusVersion":1,"repos":{')) as unknown as typeof globalThis.fetch;
  const offline = (async () => { throw new TypeError("fetch failed"); }) as unknown as typeof globalThis.fetch;
  assert.equal(await after(answers(status("1.2.0")).fetch), "1.2.0");
  for (const fetch of [offline, cut, answers("<html>").fetch, ...[403, 404, 429, 500].map((code) => answers({}, code).fetch)]) {
    assert.equal(await after(fetch), "1.2.0");
  }
  // a release taken back: the lower one the marketplace lists now replaces it
  assert.equal(await after(answers(status("1.1.0")).fetch), "1.1.0");
  assert.equal(await after(answers(status("1.0.0")).fetch), undefined);
  for (const body of [status("1.2.0", "rejected"), { statusVersion: 1, repos: {} }, { ...status("1.2.0"), statusVersion: 2 }, "null"]) {
    assert.equal(await after(answers(status("1.2.0")).fetch), "1.2.0");
    assert.equal(await after(answers(body).fetch), undefined);
    assert.equal(JSON.parse(await readFile(path, "utf8")).tag, "");
  }
});

test("a version written with a v in the marketplace's file is not taken for one", async () => {
  const path = await file();
  const u = updates({ installed: "1.0.0", file: path, fetch: answers(status("v2.0.0")).fetch });
  await u.setOn(true);
  await u.check();
  assert.equal(JSON.parse(await readFile(path, "utf8")).tag, "");
});
