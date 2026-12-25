/**
 * Asks GitHub whether a newer release of this plugin is out, at most once a day. Only the version number is taken from
 * the answer, and nothing about the person or the computer is sent with the question.
 */
import { mkdir, readFile, writeFile } from "node:fs/promises";
import { dirname } from "node:path";

const REPO = "impinethanku/ask-me-for-orca";
export const LATEST = `https://api.github.com/repos/${REPO}/releases/latest`;
/** Orca's install link (docs: plugin-catalog, Install links) by way of orca.dev, as a panel can open only web pages. */
const CATALOG = "community";
export const PLUGIN_PAGE = `https://orca.dev/plugins/impinethanku.ask-popup?catalog=${CATALOG}`;
const DAY = 24 * 60 * 60 * 1000;
const VERSION = /^v?(\d{1,6})\.(\d{1,6})\.(\d{1,6})$/;


/** Compared as numbers, so 1.10.0 is newer than 1.9.0. Anything that is not a version is never newer. */
export function newer(candidate, installed) {
  const a = VERSION.exec(candidate), b = VERSION.exec(installed);
  if (!a || !b) return false;
  for (let i = 1; i <= 3; i++) if (Number(a[i]) !== Number(b[i])) return Number(a[i]) > Number(b[i]);
  return false;
}

/**
 * `file` keeps when GitHub was last asked and what it said, so restarts do not ask again. A failed, offline or
 * rate limited question counts as asked, and keeps what was known.
 */
export function updates({ installed, file, fetch = globalThis.fetch, now = Date.now }) {
  let checkedAt = 0, tag = "", off = false;
  const loaded = readFile(file, "utf8").then(
    (text) => {
      const saved = JSON.parse(text);
      off = saved.off === true;
      if (typeof saved.checkedAt === "number") checkedAt = saved.checkedAt;
      if (typeof saved.tag === "string" && VERSION.test(saved.tag)) tag = saved.tag;
    },
  ).catch(() => {});
  const save = () => mkdir(dirname(file), { recursive: true }).then(() => writeFile(file, JSON.stringify({ checkedAt, tag, off }))).catch(() => {});
  let asking;
  const ask = async () => {
    await loaded;
    if (off) return;
    const age = now() - checkedAt;
    if (age >= 0 && age < DAY) return;
    checkedAt = now();
    await save();
    try {
      const answer = await fetch(LATEST, { headers: { accept: "application/vnd.github+json" }, signal: AbortSignal.timeout(10_000) });
      if (!answer.ok) return;
      const release = await answer.json();
      if (release.prerelease || release.draft || typeof release.tag_name !== "string" || !VERSION.test(release.tag_name)) return;
      tag = release.tag_name;
      await save();
    } catch {
      // offline, timed out or not JSON: nothing is said
    }
  };
  return {
    /** Turns the notice on or off; off, GitHub is not asked. Kept in `file`. True when it changed. */
    async setOn(on) {
      await loaded;
      if (on === !off) return false;
      off = !on;
      await save();
      return true;
    },
    check: () => (asking ??= ask().finally(() => (asking = undefined))),
    /** The newer release, or null. The links are built here, never taken from the answer. */
    async current() {
      await loaded;
      return !off && newer(tag, installed) ? { version: tag.replace(/^v/, ""), url: `https://github.com/${REPO}/releases/tag/${tag}`, page: PLUGIN_PAGE } : null;
    },
  };
}

/** Checks shortly after the start, then looks every hour whether a day has passed (a sleeping computer included). */
export function keepChecking(check, delay = 30_000, every = 60 * 60 * 1000) {
  let timer;
  const run = (wait) => {
    timer = setTimeout(() => {
      void check();
      run(every);
    }, wait);
    timer.unref();
  };
  run(delay);
  return () => clearTimeout(timer);
}
