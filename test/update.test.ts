import assert from "node:assert/strict";
import { mkdtemp, readFile, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { keepChecking, LATEST, newer, updates } from "../worker/update.mjs";

const DAY = 24 * 60 * 60 * 1000;
const file = async () => join(await mkdtemp(join(tmpdir(), "update-test-")), "sub", "update.json");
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
  const { asked, fetch } = answers({ tag_name: "v1.10.0", html_url: "https://example.com/not-used", body: "text" });
  let time = 1_000_000_000_000;
  const u = updates({ installed: "1.9.0", file: path, fetch, now: () => time });
  assert.equal(await u.current(), null);
  await u.check();
  await u.check();
  assert.deepEqual(await u.current(), { version: "1.10.0", url: "https://github.com/impinethanku/ask-me-for-orca/releases/tag/v1.10.0", page: "https://orca.dev/plugins/impinethanku.ask-popup?catalog=community" });
  assert.equal(asked.length, 1);
  assert.equal(asked[0]![0], LATEST);
  assert.deepEqual(asked[0]![1]!.headers, { accept: "application/vnd.github+json" });
  assert.equal(asked[0]![1]!.body, undefined);
  // a restart reads what was saved and does not ask again
  const again = updates({ installed: "1.9.0", file: path, fetch, now: () => time });
  await again.check();
  assert.equal((await again.current())?.version, "1.10.0");
  assert.equal(asked.length, 1);
  time += DAY;
  await again.check();
  assert.equal(asked.length, 2);
  // after the update there is nothing to tell
  assert.equal(await updates({ installed: "1.10.0", file: path, fetch, now: () => time }).current(), null);
});

test("no newer release, a failure, a rate limit and an odd answer say nothing", async () => {
  const offline = (async () => { throw new TypeError("fetch failed"); }) as unknown as typeof globalThis.fetch;
  const cases: typeof globalThis.fetch[] = [
    offline,
    answers({ tag_name: "v1.9.0" }).fetch,
    answers({ tag_name: "v1.8.0" }).fetch,
    answers({ tag_name: "v2.0.0", prerelease: true }).fetch,
    answers({ tag_name: "v2.0.0", draft: true }).fetch,
    answers({ tag_name: "v2.0.0-rc.1" }).fetch,
    answers({ tag_name: "v2.0.0<img src=x>" }).fetch,
    answers({ tag_name: 3 }).fetch,
    answers({ message: "API rate limit exceeded" }, 403).fetch,
    answers({ tag_name: "v2.0.0" }, 429).fetch,
    answers("<html>").fetch,
    answers("null").fetch,
  ];
  for (const fetch of cases) {
    const u = updates({ installed: "1.9.0", file: await file(), fetch });
    await u.check();
    assert.equal(await u.current(), null);
  }
});

test("a failed question keeps what was known and waits a day too; a broken file is asked over", async () => {
  const path = await file();
  let time = 1_000_000_000_000;
  const first = updates({ installed: "1.0.0", file: path, fetch: answers({ tag_name: "v1.1.0" }).fetch, now: () => time });
  await first.check();
  time += DAY;
  const bad = answers({}, 500);
  const second = updates({ installed: "1.0.0", file: path, fetch: bad.fetch, now: () => time });
  await second.check();
  await second.check();
  assert.equal((await second.current())?.version, "1.1.0");
  assert.equal(bad.asked.length, 1);
  assert.equal(JSON.parse(await readFile(path, "utf8")).checkedAt, time);
  await writeFile(path, "not json");
  const fresh = answers({ tag_name: "v1.2.0" });
  const third = updates({ installed: "1.0.0", file: path, fetch: fresh.fetch, now: () => time });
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

test("turned off, nothing is asked or told, across restarts; turned on again, it asks", async () => {
  const path = await file();
  const { asked, fetch } = answers({ tag_name: "v1.1.0" });
  const first = updates({ installed: "1.0.0", file: path, fetch });
  await first.check();
  assert.equal(await first.setOn(true), false);
  assert.equal(await first.setOn(false), true);
  assert.equal(await first.current(), null);
  const restarted = updates({ installed: "1.0.0", file: path, fetch, now: () => Date.now() + 2 * DAY });
  await restarted.check();
  assert.equal(await restarted.current(), null);
  assert.equal(asked.length, 1);
  assert.equal(await restarted.setOn(true), true);
  await restarted.check();
  assert.equal(asked.length, 2);
  assert.equal((await restarted.current())?.version, "1.1.0");
});

test("a plugin turned off before its first check never asks", async () => {
  const path = await file();
  const { asked, fetch } = answers({ tag_name: "v9.0.0" });
  const u = updates({ installed: "1.0.0", file: path, fetch });
  await u.setOn(false);
  await u.check();
  await updates({ installed: "1.0.0", file: path, fetch }).check();
  assert.equal(asked.length, 0);
});
