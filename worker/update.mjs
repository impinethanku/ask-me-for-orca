/**
 * Asks GitHub whether Orca's marketplace lists a newer release of this plugin, at most once a day. The marketplace keeps
 * what it lists in one file, written in the same commit as its catalog, and only this plugin's version number is taken
 * from it. Nothing about the person or the computer is sent with the question.
 */
import { randomBytes } from "node:crypto";
import { lstat, mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import { dirname } from "node:path";

const REPO = "impinethanku/ask-me-for-orca";
const TAGS = `refs/tags/${REPO}/`;
/** What the marketplace lists, repository by repository. Asked for as the file itself. */
export const LISTED = "https://api.github.com/repos/stablyai/orca-community-plugins/contents/status.json";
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

/** The file's text; "" for anything that is not a plain file, so a link is not followed and a pipe not waited on. */
export const readPlain = async (file) => ((await lstat(file)).isFile() ? readFile(file, "utf8") : "");

/**
 * The release the marketplace lists for this plugin, as "v1.2.3", or "" for every other answer: the plugin taken out or
 * refused, or a file that is not laid out as it was. What is not known to be listed is not told of.
 */
function listedIn(status) {
  const file = status;
  const repo = file?.statusVersion === 1 ? file.repos?.[REPO] : undefined;
  const ref = repo?.state === "listed" ? repo.ref : "";
  const name = typeof ref === "string" && ref.startsWith(TAGS) ? ref.slice(TAGS.length) : "";
  return /^\d{1,6}\.\d{1,6}\.\d{1,6}$/.test(name) ? `v${name}` : "";
}

/**
 * `file` keeps when GitHub was last asked and what it said, so restarts do not ask again. A failed, offline or
 * rate limited question counts as asked, and keeps what was known.
 *
 * GitHub is asked only after `setOn(true)` in this run, which the panel or the settings call: a file that is lost,
 * broken or cannot be written must not bring back a question that was turned off.
 */
export function updates({ installed, file, fetch = globalThis.fetch, now = Date.now }) {
  let checkedAt = 0, tag = "", off = false;
  // `on` is what this run was told, `missed` a check that came before it was.
  let on = false, missed = false;
  const loaded = readPlain(file).then(
    (text) => {
      const saved = JSON.parse(text);
      off = saved.off === true;
      if (typeof saved.checkedAt === "number") checkedAt = saved.checkedAt;
      if (typeof saved.tag === "string" && VERSION.test(saved.tag)) tag = saved.tag;
    },
  ).catch(() => {});
  // Under another name first: a cut off write leaves the old file, and a link in its place is replaced, not followed.
  const save = async () => {
    const part = `${file}.${randomBytes(4).toString("hex")}.part`;
    try {
      await mkdir(dirname(file), { recursive: true });
      await writeFile(part, JSON.stringify({ checkedAt, tag, off }), { flag: "wx", mode: 0o600 });
      await rename(part, file);
    } catch {
      // unwritable: kept in memory only
    } finally {
      await rm(part, { force: true }).catch(() => {});
    }
  };
  let asking;
  // While a question is out, turning on again waits for its answer instead of asking once more.
  let sending = false;
  const ask = async () => {
    await loaded;
    if (!on) {
      missed = true;
      return;
    }
    const age = now() - checkedAt;
    if (age >= 0 && age < DAY) return;
    checkedAt = now();
    sending = true;
    await save();
    if (!on) return; // turned off while saving
    try {
      const answer = await fetch(LISTED, { headers: { accept: "application/vnd.github.raw" }, signal: AbortSignal.timeout(10_000) });
      if (!answer.ok) return;
      // An answer that cannot be read (offline, an error status, cut off) says nothing and keeps what was known.
      tag = listedIn(await answer.json());
      await save();
    } catch {
      // offline, timed out or not JSON: nothing is said
    }
  };
  return {
    /**
     * Turns the notice on or off; off, GitHub is not asked. True when it is to be asked right away: turned on again,
     * or a check came before this run knew. Turned on again, the day already waited does not count.
     */
    async setOn(want) {
      await loaded;
      if (want === on && off === !want) return false;
      const now = want && (off || missed);
      if (want && off && !sending) checkedAt = 0;
      const changed = off === want;
      on = want;
      off = !want;
      missed = false;
      if (changed) await save();
      return now;
    },
    check: () => (asking ??= ask().finally(() => ((asking = undefined), (sending = false)))),
    /** The newer release, or null. The links are built here, never taken from the answer. */
    async current() {
      await loaded;
      return on && newer(tag, installed) ? { version: tag.replace(/^v/, ""), url: `https://github.com/${REPO}/releases/tag/${tag}`, page: PLUGIN_PAGE } : null;
    },
  };
}

/** Checks shortly after the start, then looks every hour whether a day has passed (a sleeping computer included). */
export function keepChecking(check, delay = 30_000, every = 60 * 60 * 1000) {
  let timer;
  const run = (wait) => {
    timer = setTimeout(() => {
      // A rejection nobody catches ends the worker.
      try {
        void Promise.resolve(check()).catch(() => {});
      } catch {}
      run(every);
    }, wait);
    timer.unref();
  };
  run(delay);
  return () => clearTimeout(timer);
}
