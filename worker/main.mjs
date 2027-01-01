/**
 * Keeps the popup's Python files in ~/.ask-popup-orca/app (Claude Code's hooks need a path that
 * outlives plugin updates), lists the latest popups, and passes settings on.
 * Claude Code's hooks and OpenCode's plugin run the popup themselves; this worker runs it for the
 * other agents' questions (see asks.mjs).
 */
import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { readFileSync, watch } from 'node:fs'
import { access, cp, mkdir, readdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { setTimeout as wait } from 'node:timers/promises'
import { fileURLToPath } from 'node:url'
import { isDeepStrictEqual } from 'node:util'
import { inflateRawSync } from 'node:zlib'
import { asker, chatQuestions } from './asks.mjs'
import { problemAfter, startProblem, watchesScreen } from './screen.mjs'
import { keepChecking, readPlain, updates } from './update.mjs'

const SOURCE = join(dirname(fileURLToPath(import.meta.url)), '..', 'popup')
// Not under AppData: Python from the Microsoft Store gets a private copy of that folder.
const APP = join(process.env.ASK_POPUP_HOME || join(homedir(), '.ask-popup-orca'), 'app')
const LIVE = join(APP, 'live')
const HISTORY = join(APP, 'history')
// The settings bridge init took from an older copy, until Orca has them all (see activate).
const PENDING = join(APP, 'orca-settings.pending.json')
// What the local file gives in place of a PENDING that could not be read, until Orca has it all; once it is empty, says
// that the local file has already stood in for that PENDING (see standIn).
const STOOD_IN = join(APP, 'orca-settings.pending.stood-in')
const MANIFEST = join(dirname(fileURLToPath(import.meta.url)), '..', 'orca-plugin.json')
// Beside APP, not in it: what GitHub last said about new versions, and the newest version seen in the settings.
const UPDATE = join(dirname(APP), 'update.json')
const SEEN = join(dirname(APP), 'update-seen.txt')
const POLL_MS = 2000
const BEAT_MS = 5000 // How often the hooks hear that the plugin is on (see lifecycle.py).
const ASK_MS = 1000 // How often Orca's record of the chats is asked for waiting questions (well under 1 ms each).
const FRESH_MS = 20 * 1000 // An open popup's hook touches its list entry every 5 seconds.
// A file in APP that another process is reading (an antivirus or indexer, a hook starting) can't be
// replaced on Windows for a moment. The copy is tried again for about 5 seconds before the start fails.
const COPY_TRIES = 20
const COPY_WAIT_MS = 250
// Once files have started taking their real names, a held one is tried again for this long even after the
// plugin is turned off or the copy fails: short, as Orca may end the worker soon after turning it off. Measured
// with performance.now, which setting the clock does not move.
const PLACE_MS = 2000
// How long a start that stopped for a later one waits for it to have put its files in place before it runs the popup's
// Python in APP: about as long as that start can take to try its held files again and put the rest in place.
const LATER_MS = COPY_TRIES * COPY_WAIT_MS + PLACE_MS
// The Windows popup's WebView2 files, from Microsoft's own package on NuGet. They are not in the
// plugin (the community marketplace takes no binary files), so the worker fetches them once and
// keeps only files whose SHA-256 is the one written here.
const WEBVIEW_PACKAGE = process.env.ASK_POPUP_WV2_URL ||
  'https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.2903.40/microsoft.web.webview2.1.0.2903.40.nupkg'
export const WEBVIEW = {
  'Microsoft.Web.WebView2.Core.dll': ['lib/net462/Microsoft.Web.WebView2.Core.dll', '88a3b62f45225a811cdb85df6dfd95c2bff9a0e43e3b04f813b125eaca56cc9f'],
  'Microsoft.Web.WebView2.WinForms.dll': ['lib/net462/Microsoft.Web.WebView2.WinForms.dll', '29fc954c3fde1749817d158f3dd5ebe9efd3b3ce9708d86092fb1e9f023a1cb0'],
  'WebView2Loader.dll': ['build/native/x64/WebView2Loader.dll', '462b36fd1be6ca9f7563466a89e57c41ef4a4def3e0a84fa885d203aea4a3aaf']
}
export const supportedPlatform = (platform = process.platform) => ['win32', 'darwin', 'linux'].includes(platform)
export const pythonCandidates = (platform = process.platform) =>
  platform === 'win32' ? [['python'], ['py', '-3']] : [['python3'], ['/usr/bin/python3']]
export const cliName = (platform = process.platform) => ({ win32: 'orca.exe', linux: 'orca-ide' })[platform] ?? 'orca' // Linux has another `orca`, the screen reader.
/** Where Orca's own CLI can be, next to the app. The same places as bundled_clis() in lifecycle.py. */
export function bundledClis(exe = process.execPath, platform = process.platform) {
  if (platform !== 'darwin') return [join(dirname(exe), 'resources', 'bin', cliName(platform))]
  const found = [] // .../Orca.app/Contents/MacOS/Orca, or a helper app further in.
  for (let up = dirname(exe); up !== dirname(up); up = dirname(up)) if (basename(up) === 'Contents') found.push(join(up, 'Resources', 'bin', 'orca'))
  return found
}

const TEXT = {
  en: {
    webview: 'The WebView2 files could not be copied, so popups may use the plain Windows window. Restart the plugin after closing open popups.',
    download: 'The WebView2 files could not be downloaded from Microsoft, so popups use the plain Windows window. Check the connection, then restart the plugin.',
    xwayland: "Popups can't open here. On Linux Ask Me needs X11, and this Wayland session has no XWayland. Install XWayland (the xwayland package) and sign in again, or turn off this plugin.",
    display: "Popups can't open here: no screen reached the agents (neither DISPLAY nor WAYLAND_DISPLAY is set). Answer in the chat, or turn off this plugin.",
    stale: 'The list was out of date and has been refreshed. This question is no longer in the history.',
    python: 'Python 3.10 or newer was not found.',
    pythonPosix: 'Python 3.9 or newer was not found.',
    platform: 'Ask Me is not supported on this platform.',
    plugin: 'Ask Me is not in the plugin list.',
    off: 'Ask Me was turned off.',
    settings: 'settings: {detail}'
  },
  ko: {
    webview: 'WebView2 파일을 복사하지 못해 팝업이 단순한 창으로 뜰 수 있습니다. 열린 팝업을 닫고 플러그인을 다시 시작해 주세요.',
    download: 'Microsoft에서 WebView2 파일을 받지 못해 팝업이 단순한 창으로 뜹니다. 인터넷 연결을 확인한 뒤 플러그인을 다시 시작해 주세요.',
    xwayland: '여기서는 팝업을 띄울 수 없습니다. Linux에서 Ask Me는 X11이 필요한데 이 Wayland 세션에는 XWayland가 없습니다. XWayland(xwayland 패키지)를 설치하고 다시 로그인하거나, 이 플러그인을 끄세요.',
    display: '여기서는 팝업을 띄울 수 없습니다. 에이전트에 화면 정보가 전달되지 않았습니다(DISPLAY도 WAYLAND_DISPLAY도 없음). 채팅에서 답하거나 이 플러그인을 끄세요.',
    stale: '목록이 오래돼 새로 고쳤습니다. 이 질문은 이제 기록에 없습니다.',
    python: 'Python 3.10 이상을 찾지 못했습니다.',
    pythonPosix: 'Python 3.9 이상을 찾지 못했습니다.',
    platform: '이 운영체제에서는 Ask Me를 쓸 수 없습니다.',
    plugin: '플러그인 목록에 Ask Me가 없습니다.',
    off: 'Ask Me가 꺼져 있습니다.',
    settings: '설정을 불러오지 못했습니다: {detail}'
  }
}

/** One of the errors above, which can be said again in the language Orca has (see the start's catch). */
function failure(key, language = 'en', detail = '') {
  const say = (language) => TEXT[language][key].replace('{detail}', () => detail)
  return Object.assign(new Error(say(language)), { say })
}

/** The line that says what went wrong: Node puts it above a long stack, Python last, the Orca CLI first. */
function reason(err) {
  const named = err.match(/^\w*Error: .+$/m)
  return (named?.[0] ?? err.trim().split('\n')[0]).trim().slice(0, 300)
}

function run(command, args, input, options = {}) {
  return new Promise((resolve, reject) => {
    const child = spawn(command, args, { windowsHide: true, ...options })
    let out = ''
    let err = ''
    child.stdout.setEncoding('utf8').on('data', (d) => (out += d))
    child.stderr.setEncoding('utf8').on('data', (d) => (err += d))
    child.on('error', reject)
    child.on('close', (code) =>
      code === 0 ? resolve(out) : reject(new Error(reason(err) || `exit ${code}`))
    )
    child.stdin.on('error', () => {})
    child.stdin.end(input)
  })
}

/**
 * Runs the Orca CLI. Workers start in Orca's install folder, where Windows takes a bare `orca` for
 * the app itself (Orca.exe), so this uses the CLI's full path and another folder.
 */
async function cliPath() {
  if (process.env.ORCA_CLI_COMMAND) return process.env.ORCA_CLI_COMMAND
  for (const bundled of bundledClis()) if (await access(bundled).then(() => true, () => false)) return bundled
  return ''
}

async function orcaCli(args) {
  const path = await cliPath()
  // Unquoted when found on PATH: a quoted bare name gives .cmd files a wrong %~dp0.
  return run(`${path ? `"${path}"` : process.platform === 'linux' ? 'orca-ide' : 'orca'} ${args}`, [], '', { cwd: homedir(), shell: true })
}

let python
async function findPython() {
  for (const candidate of pythonCandidates()) {
    try {
      const [command, ...args] = candidate
      const minor = process.platform === 'win32' ? 10 : 9
      await run(command, [...args, '-c', `import sys; sys.exit(sys.version_info < (3, ${minor}))`], '')
      return candidate
    } catch {
      // Try the next one.
    }
  }
  throw failure(process.platform === 'win32' ? 'python' : 'pythonPosix')
}

async function bridge(action, input = {}) {
  python ??= await findPython()
  const [command, ...args] = python
  const env = { ...process.env, ORCA_CLI_COMMAND: await cliPath() }
  const out = await run(command, [...args, 'plugin_bridge.py', action], JSON.stringify(input), { cwd: APP, env })
  return JSON.parse(out)
}

const chatPlace = async (chat) => {
  if (!/^[\w-]+$/.test(chat)) return '' // Goes into a command line.
  const found = await orcaCli(`agent show orca_session_id:${chat} --json`).then((out) => JSON.parse(out).result, () => null)
  return found?.places?.[0]?.workspace ?? ''
}

/** Runs the popup the way the hooks do: `ask` ends with the popup, `close` closes it. */
export async function popup(mode, input, stillWaiting = () => true) {
  python ??= await findPython()
  const [command, ...args] = python
  const cli = await cliPath()
  if (mode === 'ask' && !stillWaiting()) return
  return run(command, [...args, 'ask_popup.py', mode], JSON.stringify(input), { cwd: APP, env: { ...process.env, ORCA_CLI_COMMAND: cli } })
}

export const appFiles = { cp, rename } // The tests make the copy fail the way Windows does.

// Each start's temporary names carry its process id and a token of its own, so a worker still cleaning up
// after it was turned off, or another Orca using the same folder, never takes or removes this start's files.
const partOf = (copy, name) => join(APP, `${name}.${copy.tag}.part`)
const PART = /\.(\d+)-[0-9a-f]+\.part$/
// `<name>.part`, from versions before the token, says no process: it is left alone while a copy may still use it.
const OLD_PART_MS = 10 * 60 * 1000
// Each start leaves an empty file of its own in APP, `copy.<token>.start`, and another, `copy.<token>.placing`, just
// before its files start taking their real names: a stopped copy puts no more files in place once a later start is
// putting its own there, in this worker or another Orca's (placeRest). A later start that fails or is turned off
// before that leaves no `.placing`, so it stops no one, and neither does a start whose `.start` is not there then
// (copyOnce). Marks are only ever made new, never written over: a start looking at them, or an antivirus or another
// process holding one, can't keep a later start's mark from being left. Once its `.placing` is there, a start removes
// its own `.start` and the marks of its own process's earlier starts, and clearParts those of processes that no longer
// run. `copy.<token>.placed` says that a start with a `.placing` is done with its files (laterPlaced).
const MARK = /^copy\.((\d+)-[0-9a-f]+)\.(start|placing|placed)$/
const markOf = (copy, kind = 'start') => `copy.${copy.tag}.${kind}`

/**
 * Removes the temporary files and start marks a worker that no longer runs left in APP (ended while copying, say).
 * Those of a running process stay, this one's too: a later start in this process removes them (leaveMark). A process
 * id the system has given to another program since keeps its marks until that one ends.
 */
async function clearParts() {
  for (const name of await readdir(APP).catch(() => [])) {
    const mark = MARK.exec(name)
    if (!mark && !name.endsWith('.part')) continue
    const file = join(APP, name)
    const pid = Number(mark ? mark[2] : PART.exec(name)?.[1])
    const left = pid ? pid !== process.pid && !alive(pid)
      : await stat(file).then((found) => Date.now() - found.mtimeMs > OLD_PART_MS, () => false)
    if (left) await rm(file, { recursive: true, force: true }).catch(() => {})
  }
}

/**
 * Copies the popup into APP, once. Every file is copied to a temporary name first, and only when all
 * are there do they take the real names, so a failed or stopped copy leaves the old files in place and
 * old and new are not mixed. Files already copied (copy.ready) or put in place (copy.done) are not
 * copied again on the next try, and putting them in place goes on from the file that was held.
 */
async function copyOnce(copy, signal) {
  await mkdir(LIVE, { recursive: true })
  await mkdir(HISTORY, { recursive: true })
  // live and history are this machine's records, never part of the app.
  const names = (await readdir(SOURCE)).filter((name) =>
    !(name === '__pycache__' || name === 'wv2' || name === 'live' || name === 'history' || name.startsWith('test_')))
  for (const name of names) {
    if (copy.done.has(name) || copy.ready.has(name)) continue
    try {
      await appFiles.cp(join(SOURCE, name), partOf(copy, name), { recursive: true })
    } catch (error) {
      await rm(partOf(copy, name), { recursive: true, force: true }).catch(() => {})
      throw error
    }
    copy.ready.add(name)
    signal.throwIfAborted()
  }
  // A start whose `.start` is not there (it could not be left, or a later start of this process that is putting its
  // files in place removed it) leaves no `.placing`: the starts that listed the marks without its `.start` would take it
  // for a later one and stop, while it stops for them. It still puts all its files in place unless a later start does.
  if (await access(join(APP, markOf(copy))).then(() => true, () => false)) await leaveMark(copy, 'placing')
  copy.placing = true
  for (const name of names) {
    if (copy.done.has(name)) continue
    // A later start putting its files in place stops this one here too, also between tries (see copyApp).
    if (await laterStart(copy)) return false
    await appFiles.rename(partOf(copy, name), join(APP, name))
    copy.ready.delete(name)
    copy.done.add(name)
  }
  return true
}

/**
 * Whether a copy that failed this way is tried again: a held file (EBUSY), and on Windows also a file
 * another process opened, deleted and still holds (EPERM, EACCES). Elsewhere those are real permission errors.
 */
export const copyAgain = (error, platform = process.platform) =>
  error.code === 'EBUSY' || (platform === 'win32' && (error.code === 'EPERM' || error.code === 'EACCES'))

/**
 * Leaves this start's mark of that kind (see MARK). Once its `.placing` is there, every earlier start sees it, so its own
 * `.start` and the marks of this process's earlier starts (those there when it started) go: they stop no one any more.
 */
async function leaveMark(copy, kind) {
  if (!(await writeFile(join(APP, markOf(copy, kind)), '', { flag: 'wx' }).then(() => true, () => false))) return false
  if (kind !== 'placing') return true
  const earlier = [...(copy.before ?? [])].filter((tag) => tag.startsWith(`${process.pid}-`) && tag !== copy.tag)
  for (const name of [markOf(copy), ...earlier.flatMap((tag) => [`copy.${tag}.start`, `copy.${tag}.placing`, `copy.${tag}.placed`])]) {
    await rm(join(APP, name), { force: true }).catch(() => {})
  }
  return true
}

/**
 * Waits, for LATER_MS at most, until every later start that is putting its files in place (laterStart) has left its
 * `.placed`, which it leaves once it is done with them however that went (copyApp), or its process no longer runs.
 * Turned off meanwhile, it stops at once. Not done by then (still trying a held file, or its `.placed` could not be
 * left), the start goes on and says so: the files may then be mixed, as they were before this wait.
 */
async function laterPlaced(copy, signal, log) {
  const until = performance.now() + LATER_MS
  for (;;) {
    const names = await readdir(APP).catch(() => null)
    if (!names || copy.before === null) return
    const placing = names.some((name) => {
      const [, tag, pid, kind] = MARK.exec(name) ?? []
      return kind === 'placing' && tag !== copy.tag && !copy.before.has(tag) && !names.includes(`copy.${tag}.placed`) &&
        (Number(pid) === process.pid || alive(Number(pid)))
    })
    if (!placing) return
    if (performance.now() >= until) return void log(`copy: a later start is still putting its files in ${APP}, so this start goes on without waiting for it`)
    await wait(COPY_WAIT_MS, undefined, { signal })
  }
}

/** Whether a start that began after this one is putting its files in place (see MARK). */
const laterStart = (copy) => copy.before !== null && readdir(APP).then((names) => names.some((name) => {
  const [, tag, , kind] = MARK.exec(name) ?? []
  return kind === 'placing' && tag !== copy.tag && !copy.before.has(tag)
}), () => false)

/**
 * Puts in place the files copied but not yet in place, when the copy stopped while files were taking their
 * real names. A held file (copyAgain) is tried again until PLACE_MS has passed; then, or after any other
 * error, that file keeps its old version and the next ones are still put in place. It stops at once when a
 * later start is putting its own files in place (laterStart), and only then. Files left out are logged: old and
 * new ones are mixed until the next start, or until that later start has put its own in place.
 */
async function placeRest(copy, log) {
  const until = performance.now() + PLACE_MS // Not the clock: setting it does not shorten or lengthen the tries.
  let later = false
  for (const name of [...copy.ready]) {
    for (;;) {
      // A later start's copy may already be in place, and its files are newer: this one stops, and its temporary
      // files are removed. A later start is one whose mark was not there when this one started (copyApp), so no
      // clock is used. One that started between this look and the rename can still be overwritten. Not able to
      // tell (APP could not be read, at the start or now), this one puts its files in place.
      later ||= await laterStart(copy)
      if (later) break
      try {
        await appFiles.rename(partOf(copy, name), join(APP, name))
        copy.ready.delete(name)
        copy.done.add(name)
        break
      } catch (error) {
        if (!copyAgain(error) || performance.now() >= until) break
        await wait(COPY_WAIT_MS)
      }
    }
    if (later) break
  }
  if (copy.ready.size) {
    log(later ? `copy: a later start is putting its files in ${APP}, so ${copy.ready.size} of this start's were left out`
      : `copy: ${copy.ready.size} files could not be put in ${APP} (${[...copy.ready].join(', ')}), so old and new files are mixed until the next start`)
  }
}

/**
 * Copies the popup into APP, again while a file there is held (copyAgain). Any other error ends it at
 * once, and so does turning the plugin off (signal). The temporary files left are removed then.
 * Stopped while files are taking their real names, the rest are put in place first (placeRest): stopping
 * there would leave old and new files mixed, the one thing copying in two steps is for. A file still held
 * after PLACE_MS, or one that fails for another reason, does stay old next to new ones, and so do the files
 * not yet in place if Orca ends the worker before then; the next start copies all of them again. A later start
 * that is putting its own files in place (its `.placing` mark) stops this copy before its next file, between tries
 * too, and the start goes on with that start's files once that start is done with them (its `.placed` mark, see
 * laterPlaced), so that the popup's Python is not run while they take their names; if that start then ends before it
 * has put them all in place, or takes longer than LATER_MS, old and new stay mixed until the next start. Files left
 * out are logged. Done with its own files, however that went, a start that left its `.placing` leaves its `.placed`.
 */
async function copyApp(signal, log) {
  const copy = { done: new Set(), ready: new Set(), placing: false, tag: `${process.pid}-${randomBytes(4).toString('hex')}`, before: null }
  await mkdir(APP, { recursive: true })
  // Its own mark first, then the marks already there: those are the earlier starts'. Two starts that leave their marks
  // at the same moment may each count the other's as earlier, and then neither stops for the other, as without marks.
  // Not left (APP not writable, say), it leaves no `.placing` either (copyOnce), so an earlier start that is still
  // putting files in place does not see this one; this one still puts all its own files in place unless a later start
  // does. Nothing here locks APP: a later start that begins and puts a file in place between an earlier one's look
  // (laterStart) and its rename can still get one old file over a new one; the next start copies them all again.
  await leaveMark(copy, 'start')
  copy.before = await readdir(APP).then((names) => new Set(names.map((name) => MARK.exec(name)?.[1]).filter(Boolean)), () => null)
  await clearParts()
  try {
    for (let tries = 1; ; tries++) {
      signal.throwIfAborted()
      try {
        if (await copyOnce(copy, signal)) return
        break
      } catch (error) {
        if (!copyAgain(error) || tries >= COPY_TRIES) throw error
      }
      await wait(COPY_WAIT_MS, undefined, { signal })
    }
  } catch (error) {
    if (copy.placing) await placeRest(copy, log)
    for (const name of copy.ready) await rm(partOf(copy, name), { recursive: true, force: true }).catch(() => {})
    throw error
  } finally {
    // Done with its files, however that went: an earlier start that stopped for this one may run the popup now.
    if (copy.placing) await leaveMark(copy, 'placed')
  }
  // Stopped for a later start that is putting its files in place: they are newer and they are all its own, so this
  // start leaves out the rest of its own and goes on with those once that start has put them there (laterPlaced), as
  // it would after that start had copied.
  log(`copy: a later start is putting its files in ${APP}, so ${copy.ready.size} of this start's were left out`)
  for (const name of copy.ready) await rm(partOf(copy, name), { recursive: true, force: true }).catch(() => {})
  await laterPlaced(copy, signal, log)
}

const sha256 = (data) => createHash('sha256').update(data).digest('hex')

/** The files a zip holds under the given names. Enough for a NuGet package: no ZIP64, stored or deflated. */
export function unzip(zip, names) {
  let end = zip.length - 22
  while (end >= 0 && zip.readUInt32LE(end) !== 0x06054b50) end--
  if (end < 0) throw new Error('not a zip file')
  const found = {}
  for (let i = 0, at = zip.readUInt32LE(end + 16); i < zip.readUInt16LE(end + 10); i++) {
    if (zip.readUInt32LE(at) !== 0x02014b50) throw new Error('broken zip directory')
    const method = zip.readUInt16LE(at + 10), size = zip.readUInt32LE(at + 20)
    const nameLength = zip.readUInt16LE(at + 28), skip = zip.readUInt16LE(at + 30) + zip.readUInt16LE(at + 32)
    const name = zip.toString('utf8', at + 46, at + 46 + nameLength), local = zip.readUInt32LE(at + 42)
    if (names.includes(name)) {
      const start = local + 30 + zip.readUInt16LE(local + 26) + zip.readUInt16LE(local + 28), data = zip.subarray(start, start + size)
      found[name] = method === 8 ? inflateRawSync(data) : method === 0 ? data : null
    }
    at += 46 + nameLength + skip
  }
  return found
}

/**
 * Makes sure APP/wv2 holds the WebView2 files, downloading them when one is missing or not the
 * expected file. Returns '' when they are there, or which warning to show.
 */
export async function ensureWebView() {
  const dir = join(APP, 'wv2')
  const there = async (name) => sha256(await readFile(join(dir, name)).catch(() => '')) === WEBVIEW[name][1]
  const missing = []
  for (const name of Object.keys(WEBVIEW)) if (!(await there(name))) missing.push(name)
  if (!missing.length) return ''
  let files
  try {
    const response = await fetch(WEBVIEW_PACKAGE, { signal: AbortSignal.timeout(120000) })
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    files = unzip(Buffer.from(await response.arrayBuffer()), missing.map((name) => WEBVIEW[name][0]))
  } catch {
    return 'download'
  }
  if (!(await mkdir(dir, { recursive: true }).then(() => true, () => false))) return 'webview'
  for (const name of missing) {
    const data = files[WEBVIEW[name][0]]
    if (!data || sha256(data) !== WEBVIEW[name][1]) return 'download'
    // A DLL an open popup has loaded can't be replaced; the warning asks to close popups and restart.
    const part = join(dir, `${name}.part`)
    try {
      await writeFile(part, data)
      await rename(part, join(dir, name))
    } catch {
      await rm(part, { force: true }).catch(() => {})
      return 'webview'
    }
  }
  return ''
}

/** Says the plugin is on: which Orca this worker belongs to, rewritten while it runs. */
async function beat() {
  await mkdir(APP, { recursive: true })
  const orca = { pid: process.ppid, exe: process.execPath, profile: process.env.ORCA_USER_DATA_PATH }
  await writeFile(join(APP, 'alive'), JSON.stringify(orca))
  await rm(join(APP, 'disabled'), { force: true })
}

const alive = (pid) => {
  try {
    process.kill(pid, 0)
    return true
  } catch (error) {
    return error.code === 'EPERM'
  }
}

/** Popups that are open now. Entries whose hook is gone are cleared away. */
export async function readOpen() {
  const names = await readdir(LIVE)
  const found = []
  for (const name of names.filter((n) => n.endsWith('.json'))) {
    const id = name.slice(0, -5)
    try {
      const file = join(LIVE, name)
      const original = await readFile(file, 'utf8')
      const q = JSON.parse(original)
      // The process id alone could be another program's by now, so the entry also has to be freshly touched.
      const before = await stat(file, { bigint: true })
      const age = Date.now() - Number(before.mtimeNs) / 1e6
      if (alive(q.pid) && age < FRESH_MS) {
        found.push({ id, created: q.created, folded: names.includes(`${id}.min`), preview: !!q.preview })
      } else if (!alive(q.pid) || age > 10 * 60 * 1000) {
        // Not at the first stale read: right after sleep the hook has not touched its entry yet.
        await bridge('prune', { id, original, mtime_ns: String(before.mtimeNs), size: Number(before.size) })
      }
    } catch {
      // Being replaced right now; the next read gets it.
    }
  }
  return found.sort((a, b) => a.created - b.created)
}

/** The latest popups, newest first. */
async function readHistory() {
  const names = (await readdir(HISTORY)).filter((n) => n.endsWith('.json')).sort().reverse()
  const found = await Promise.all(names.map(async (name) => {
    try {
      const q = JSON.parse(await readFile(join(HISTORY, name), 'utf8'))
      return { id: name.slice(0, -5), who: q.who, text: q.text, created: q.created * 1000, chat: !!(q.chat || q.terminal), draft: q.draft || '' }
    } catch {
      return null // Being replaced or removed right now.
    }
  }))
  return found.filter(Boolean)
}

/**
 * Writes a file under a temporary name first, so that a process ended while writing never leaves part of it. Readable
 * by its owner only from the moment it is made, as ask-popup.local.json is: it holds settings the person wrote (folder
 * paths, say). Windows does not use the mode.
 */
async function writeWhole(path, text) {
  const part = `${path}.${process.pid}-${randomBytes(4).toString('hex')}.part` // Removed by clearParts if left.
  try {
    await writeFile(part, text, { mode: 0o600 })
    await rename(part, path)
  } finally {
    await rm(part, { force: true }).catch(() => {})
  }
}

/** skipApps' default in 1.0.6 and before ("orca.exe") and since (""). */
const SKIP_DEFAULTS = ['orca.exe', '']

/** Each setting's default in orca-plugin.json: what Orca's settings.get gives for a value never saved. */
async function defaults() {
  const { contributes } = JSON.parse(await readFile(MANIFEST, 'utf8'))
  return Object.fromEntries(contributes.settings.filter((s) => s.default !== undefined).map((s) => [s.key, s.default]))
}

/**
 * An Orca profile (ORCA_USER_DATA_PATH, or '' for the default profile, which has none) in a form that compares: a
 * trailing separator names the same folder, and Windows and macOS take a path in any case.
 */
const profileKey = (path) => {
  if (!path) return ''
  const key = resolve(path)
  return process.platform === 'win32' || process.platform === 'darwin' ? key.toLowerCase() : key
}

const isObject = (value) => typeof value === 'object' && value !== null && !Array.isArray(value)
/** Whether a PENDING read as JSON has the shape it is written in: `values` an object, and `profile`, if there, a path or null. */
const wellShaped = (found) => isObject(found) && isObject(found.values) &&
  (!('profile' in found) || found.profile === null || typeof found.profile === 'string')

const stops = []

export default async function activate(orca) {
  const state = { language: 'en', paused: false, history: [], hooks: null, settingErrors: [], warning: '', problem: '', update: null }
  let open = []
  // Linux without DISPLAY: say from the start why popups may not open (screen.mjs).
  let webviewProblem = startProblem()
  let shown = ''
  const quit = new AbortController()
  // Turned off while the start waited: deactivate has already run, so nothing is started after that.
  const off = () => quit.signal.aborted

  async function publish() {
    if (off()) return // Turned off while a refresh still ran, say: nothing is sent to the panel after deactivate.
    const t = TEXT[state.language]
    state.warning = webviewProblem ? t[webviewProblem] : ''
    const now = JSON.stringify(state)
    if (now === shown) return
    shown = now
    orca.panels.post('state', state)
  }

  // The notice of a newer release: GitHub is asked at most once a day.
  // Read at once: an await here would let deactivate run before there is anything for it to stop.
  const update = updates({ installed: JSON.parse(readFileSync(MANIFEST, 'utf8')).version, file: UPDATE })
  // What Orca's setting last read as, for when it cannot be read.
  let noticeOn = true
  // Seen in this run, so the dot goes out even when SEEN cannot be written.
  let seenNow = ''
  async function showUpdate() {
    const on = (noticeOn = (await orca.settings.get()).updateNotice !== false)
    // Off, GitHub is not asked; on again, it is asked right away, without holding up whoever called.
    if (await update.setOn(on)) void update.check().then(async () => { await showUpdate(); await publish() }).catch(() => {})
    const found = await update.current()
    state.update = found && { ...found, seen: found.version === seenNow || found.version === (await readPlain(SEEN).catch(() => '')) }
  }

  let reading
  const refresh = () =>
    (reading ??= (async () => {
      try {
        open = await readOpen()
        if (watchesScreen()) {
          // The hook may still find a screen (lifecycle.py use_screen); ask_popup.py SCREEN_STATE says how it went.
          const screen = await readFile(join(LIVE, '.screen_state'), 'utf8').then((t) => t.trim(), () => '')
          webviewProblem = problemAfter(webviewProblem, screen, open.length)
        }
        state.history = await readHistory()
        await publish()
      } catch (error) {
        orca.log(`popups: ${error.message}`)
      } finally {
        reading = undefined
      }
    })())

  async function refreshHooks() {
    state.hooks = await bridge('hooks')
    state.paused = state.hooks.paused === true
    await publish()
  }

  // The panel shows what was saved and is in effect, never just what was asked for.
  // Orca's own copy of the app list is not written here: one that still names Orca keeps naming it, and the list in
  // use goes without it (ask_config.without_orca). Orca has no call that sets a value only if it is still the one read,
  // so a write could undo what was just saved in Orca's settings page.
  async function applySettings() {
    try {
      const result = await bridge('apply', await orca.settings.get())
      if (result.language) state.language = result.language === 'ko' ? 'ko' : 'en'
      if (typeof result.paused === 'boolean') state.paused = result.paused
      state.settingErrors = [...Object.values(result.errors ?? {}), ...(result.error ? [result.error] : [])]
    } catch (error) {
      state.settingErrors = [error.message]
    }
    await showUpdate().catch(() => {})
    await publish()
  }

  // PENDING as an earlier start left it, or null when there is none. One that can't be read (empty, cut off by a
  // start that ended while an older version wrote it, or refused by the system) does not stop the start: it is
  // logged by name, and the local file stands for it, as it still holds what init took until applySettings runs
  // (see standIn). Orca's values then were not noted, so only those still at their default are given. A file the
  // system refused is kept (`kept`): what it holds, and for which Orca profile, is not known, so removing it could
  // lose values not yet given; the next start that can read it gives them.
  async function readPending() {
    let text
    try {
      text = await readFile(PENDING, 'utf8')
    } catch (error) {
      if (error.code !== 'ENOENT') return standIn(error, true)
      await rm(STOOD_IN, { force: true }).catch(() => {}) // Left by a start that ended before it could remove it.
      return null
    }
    let found
    try {
      found = JSON.parse(text)
    } catch (error) {
      return standIn(error, false)
    }
    // Of the right JSON but another shape (`values` not an object, or `profile` neither a path nor null), it is taken as
    // one that can't be read, so nothing in it is given: values that are not settings would reach Orca as settings, and
    // with a `profile` that names no profile, values that may be another profile's would be taken by this one.
    if (found !== null && !wellShaped(found)) return standIn(new Error('it is not in the shape PENDING is written in'), false)
    await rm(STOOD_IN, { force: true }).catch(() => {}) // Read now: what it holds is given as it is.
    // APP is shared by every Orca profile: one written for another profile is left, neither given nor removed, for
    // that profile's next start. `profile` is null for Orca's default profile; a PENDING with no `profile` at all was
    // written by a version before it, which did not say, and is taken by whichever profile starts.
    if (found && typeof found === 'object' && 'profile' in found && profileKey(found.profile) !== profileKey(process.env.ORCA_USER_DATA_PATH)) {
      orca.log(`settings: ${PENDING} is for another Orca profile (${found.profile ? `folder ${basename(found.profile)}` : 'the default one'}), so it is left for that one`)
      return null
    }
    return found
  }
  // The local file stands in only once: what it gives is written to STOOD_IN before anything is given, and each value
  // is taken out of it as it is settled, as from PENDING (handOver). A start that is cut short (Orca's settings not
  // read, turned off, ended) leaves the rest there, and the next start gives that rest, whatever applySettings has
  // saved in the local file since. Once it is empty, giving the local file again could only overwrite a value put back
  // to its default in Orca's settings since, so nothing is given. Not written, nothing is given, as the person's
  // values come first, and a PENDING that can't be read is kept for a later start to stand in for. What the PENDING
  // holds is still given once a start can read it. `values` is empty when nothing is given, so that one cut off is
  // removed. A STOOD_IN that holds no values (the empty one of versions before this, or one that is not JSON) gives
  // nothing either. One the system refused (busy, say) gives nothing at this start and is kept, PENDING too, as it may
  // still hold values not given yet: the next start that can read it gives them.
  async function standIn(error, kept) {
    const unread = { values: {}, from: 'ask-popup.local.json', standIn: true, kept }
    const left = await readFile(STOOD_IN, 'utf8').then((text) => text, (failed) => failed.code === 'ENOENT' ? null : failed)
    if (left !== null && typeof left !== 'string') {
      orca.log(`settings: ${PENDING} could not be read (${error.message}), nor ${STOOD_IN} (${left.message}), so nothing is given and both are kept for the next start`)
      return null
    }
    if (left !== null) {
      let rest = {}
      try {
        const found = JSON.parse(left)?.values
        if (found && typeof found === 'object') rest = found
      } catch {}
      const count = Object.keys(rest).length
      orca.log(`settings: ${PENDING} could not be read (${error.message}); ask-popup.local.json stood in for it already, so ${count ? `the ${count} values it had not given yet are given` : 'nothing is given'}`)
      return { ...unread, values: rest }
    }
    orca.log(`settings: ${PENDING} could not be read (${error.message}), so ask-popup.local.json is given to Orca in its place, once`)
    const { values } = await bridge('form')
    if (!values) return null
    const noted = await writeWhole(STOOD_IN, JSON.stringify({ values })).then(() => true, (failed) =>
      void orca.log(`settings: ${STOOD_IN} could not be written (${failed.message}), so nothing is given in place of ${PENDING}`))
    return noted ? { ...unread, values } : { ...unread, kept: true }
  }

  // Gives Orca the settings in `pending` (see the start); `fresh` when init has just taken them.
  async function handOver(pending, fresh) {
    // Orca's settings that can't be read (once, say) do not stop the start: what is left in PENDING is given at the
    // next start, and applySettings, which reads them again, shows the error if it stays.
    const read = () => orca.settings.get().catch((error) =>
      void orca.log(`settings: Orca's settings could not be read (${error.message}), so ${pending.from} is given at the next start`))
    const now = await read()
    if (off() || !now) return
    if (fresh) {
      pending.before = now
      pending.appsNoted = true // Noted with "" as the app list's default: see unchanged.
      await writeWhole(PENDING, JSON.stringify(pending))
      if (off()) return
    }
    const before = pending.before ?? await defaults()
    if (off()) return
    // The app list's default was "orca.exe" before Orca came off it (1.0.6) and is "" now: Orca gives the new default
    // for a list never saved, and keeps the old one where it was saved. So where what Orca had was noted by 1.0.6 or
    // before, or not at all, either default is a list the person did not change, and the local file's list is given: a
    // list put back to "" since can't be told from that. Noted by this version (`appsNoted`), a list that differs was
    // changed by the person, one emptied too; any such list, and any other than a default, is kept.
    const untouched = (value) => SKIP_DEFAULTS.includes(value)
    const unchanged = (now, key) => isDeepStrictEqual(now[key], before[key]) || (!pending.before && now[key] === undefined) ||
      (key === 'skipApps' && !pending.appsNoted && untouched(now[key]) && untouched(before[key]))
    const took = []
    let writing = true
    // A PENDING that could not be read is not written over: what the local file gives in its place is in STOOD_IN.
    const file = pending.standIn ? STOOD_IN : PENDING
    // Each value is taken out of the file once it is settled (given, already there, changed in Orca's settings, or
    // refused), so that a start after this one ended compares only the rest. Not written (held, say), the rest of
    // this start does not try again, and the next start compares those values again: one Orca already has is not
    // given again; one put back to what Orca had before is, as nothing tells it from one never given.
    const settled = async (key) => {
      if (!writing) return
      delete pending.values[key]
      await writeWhole(file, JSON.stringify(pending)).catch((error) => {
        writing = false
        orca.log(`settings: ${file} could not be written (${error.message}), so the settings still in it are compared again at the next start`)
      })
    }
    for (const [key, value] of Object.entries(pending.values)) {
      // Read again for each value: one changed in Orca's settings while the one before it was given is not overwritten.
      // One changed between this read and settings.set still is: Orca has no call that sets a value only if it is
      // still the one read.
      const current = await read()
      if (off() || !current) return
      if (isDeepStrictEqual(current[key], value) || !unchanged(current, key)) {
        await settled(key)
        if (off()) return
        continue
      }
      try {
        await orca.settings.set(key, value)
        took.push(key)
      } catch (error) {
        // Refused by Orca (too long for it, say): Orca keeps its own, which applySettings saves. Failed because
        // the plugin was turned off, it is given again at the next start.
        if (off()) return
        orca.log(`settings: ${key} from ${pending.from} was not taken: ${error.message}`)
      }
      await settled(key)
      if (off()) return
    }
    // Not removed (held, say), the start goes on: what is left in it is compared again at the next start, and the
    // settled values are no longer in it unless it could not be written either. A kept PENDING keeps STOOD_IN, now
    // empty, so that the local file does not stand in for it again.
    if (!pending.kept && await rm(PENDING, { force: true }).then(() => true, (error) =>
      void orca.log(`settings: ${PENDING} could not be removed (${error.message}), so what is left in it is compared again at the next start`))) {
      await rm(STOOD_IN, { force: true }).catch(() => {})
    }
    if (took.length) orca.log(`settings taken from ${pending.from}: ${took.join(', ')}`)
  }

  async function showPanel() {
    const reply = JSON.parse(await orcaCli('plugin list --json'))
    const key = reply.result?.plugins?.map((p) => p.pluginKey).find((k) => /^[\w-]+\.ask-popup$/.test(k ?? ''))
    if (!key) throw failure('plugin', state.language)
    await orcaCli(`plugin open ${key} --panel questions`)
  }

  const log = (line) => orca.log(line)
  const asks = asker({
    log,
    open: async (question, stillWaiting) => {
      // A chat in a folder workspace (a bot's, say) has no path in its id: Orca knows the name.
      const who = question.who || (question.cwd ? '' : await chatPlace(question.chat)) || question.title || ''
      if (!stillWaiting()) return
      return popup('ask', { ...question, who }, stillWaiting)
    },
    close: (id) => void popup('close', { session_id: id }).catch((error) => log(`close: ${error.message}`)),
    // Claude Code has its hooks, and OpenCode its plugin once connected.
    skip: (agent) => agent === 'claude' || (/^opencode/.test(agent) && state.hooks?.opencode?.on === true)
  })
  orca.hooks.on('agent.tool.before', (call) => void asks.tool(call))
  orca.hooks.on('agent.tool.after', (call) => void asks.toolEnded(call))
  orca.events.on('agent.status.changed', ({ terminalId, state: now }) => void (now === 'done' && asks.settled(terminalId)))

  const ready = (async () => {
    if (!supportedPlatform()) throw failure('platform')
    stops.push(() => quit.abort())
    stops.push(keepChecking(async () => {
      await ready // Nothing goes to the panel before the start is through.
      await showUpdate()
      await update.check()
      await showUpdate()
      await publish()
    }))
    await beat()
    if (off()) return
    const beating = setInterval(() => void beat().catch((error) => orca.log(`alive: ${error.message}`)), BEAT_MS)
    stops.push(() => clearInterval(beating), watchForRemoval)
    await copyApp(quit.signal, (line) => orca.log(line))
    if (off()) return
    // The agents' hooks tell the user once after each plugin start that popups can't open (ask_popup.py NO_X11_MARK),
    // and the panel starts again from this worker's own DISPLAY.
    if (process.platform === 'linux') {
      for (const name of ['.no_xwayland_notice', '.screen_state']) await rm(join(LIVE, name), { force: true }).catch(() => {})
      if (off()) return
    }
    if (process.platform === 'win32') {
      // In the background: popups use the plain window until the files are there.
      void ensureWebView().then((problem) => {
        webviewProblem = problem
        if (problem) orca.log(`WebView2: ${problem}`)
        return publish()
      }, (error) => orca.log(`WebView2: ${error.message}`))
    }
    // init saves the settings it takes from an older copy and returns them only once, so it writes them to
    // PENDING before it saves them, and they wait there until Orca has them all: turned off or ended before
    // then, the next start gives Orca the rest. Not written, init saves nothing and the start stops here, so
    // the next start takes them again. The worker writes PENDING again with what Orca had (`before`), then once
    // more as each value is settled, which takes it out (handOver), and removes it at the end. A value that is no
    // longer what Orca had before (changed in Orca's settings since) is not overwritten, and so comes into the file
    // with applySettings. Turned off before Orca's values were noted, they are not known: Orca's settings.get fills
    // in the default from orca-plugin.json for each value never saved, so a value that is still the default, or that
    // Orca does not have at all, is taken as not changed then.
    const started = await bridge('init')
    if (started.error) throw failure('settings', 'en', started.error)
    if (off()) return
    if (started.values) await rm(STOOD_IN, { force: true }).catch(() => {}) // A new PENDING: nothing stood in for it.
    const pending = started.values ? { values: started.values, from: started.from, profile: started.profile ?? null } : await readPending()
    if (pending?.values) await handOver(pending, !!started.values)
    if (off()) return
    await applySettings()
    if (off()) return
    await refreshHooks()
    if (off()) return
    await refresh()
    if (off()) return
    const watcher = watch(LIVE, () => void refresh())
    watcher.on('error', () => {})
    const poll = setInterval(() => void refresh(), POLL_MS)
    const record = chatQuestions()
    let asking = false
    const looking = setInterval(async () => {
      if (asking) return
      asking = true
      try {
        asks.chats(await record.read())
      } finally {
        asking = false
      }
    }, ASK_MS)
    stops.push(() => watcher.close(), () => clearInterval(poll), () => clearInterval(looking), record.close)
  })().catch(async (error) => {
    if (off()) return // Turned off while the start waited: no error for a panel that is gone.
    // The start may fail before applySettings has taken the language.
    const language = await orca.settings.get().then((now) => (now.language === 'ko' ? 'ko' : 'en'), () => state.language)
    if (off()) return
    state.language = language
    state.problem = error.say?.(language) ?? error.message
    orca.log(`start: ${error.message}`)
    await publish()
  })

  // A request that waited for the start, or for its turn, does nothing once the plugin is turned off.
  const afterStart = async () => {
    await ready
    if (off()) throw failure('off', state.language)
  }
  // Orca's settings, the panel's Save and the switch each write the same file: one at a time, in order.
  let queue = ready.catch(() => {})
  const serial = (fn) => {
    const run = queue.then(afterStart).then(fn)
    queue = run.catch(() => {})
    return run
  }
  let settling
  stops.push(
    () => clearTimeout(settling),
    orca.settings.onDidChange(() => {
      clearTimeout(settling)
      settling = setTimeout(() => {
        serial(applySettings).catch((error) => void (off() || orca.log(`settings: ${error.message}`)))
      }, 300)
    })
  )

  const preview = () => {
    void bridge('preview').catch((error) => orca.log(`preview: ${error.message}`))
    return null
  }
  // Orca's own settings page keeps the same values, so what is saved here goes there too.
  async function saveSettings(given) {
    await afterStart()
    const { errors = {}, error = '', values } = await bridge('apply', given)
    if (error || Object.keys(errors).length) {
      await applySettings() // Pausing applies even next to a wrong value: go back to what Orca has.
      return { errors, error }
    }
    const now = await orca.settings.get()
    for (const [key, value] of Object.entries(values)) {
      if (now[key] !== value) await orca.settings.set(key, value)
    }
    // Only Orca keeps this one: the popup does not use it.
    if (typeof given.updateNotice === 'boolean' && (now.updateNotice !== false) !== given.updateNotice) await orca.settings.set('updateNotice', given.updateNotice)
    await applySettings()
    return { errors, error }
  }
  const change = (action) => async () => {
    await afterStart()
    const result = await bridge(action)
    await refreshHooks()
    return result
  }

  orca.panels.handle('state', async () => {
    await afterStart()
    await showUpdate().catch(() => {})
    if (!state.problem) await refreshHooks()
    return state
  })
  for (const action of ['chat', 'draft']) {
    orca.panels.handle(action, async ({ id }) => {
      await afterStart()
      // The file, not state.history: a panel can still show a list from before this worker started.
      let item
      if (/^[\w-]+$/.test(id)) {
        item = await readFile(join(HISTORY, `${id}.json`), 'utf8').then(JSON.parse, (error) => {
          if (error.code !== 'ENOENT') throw error
        })
      }
      if (item) return bridge(action, item)
      shown = '' // Sent again even when nothing changed here: the panel's list is the old one.
      await refresh()
      return { error: TEXT[state.language].stale }
    })
  }
  orca.panels.handle('seeUpdate', async ({ version }) => {
    seenNow = String(version)
    await mkdir(dirname(SEEN), { recursive: true })
      .then(() => writeWhole(SEEN, seenNow))
      .catch((error) => orca.log(`Ask Me: could not write ${SEEN}: ${error.message}`))
    await showUpdate().catch(() => {})
    await publish()
  })
  orca.panels.handle('form', async () => {
    await afterStart()
    const form = await bridge('form')
    return { ...form, values: { ...form.values, updateNotice: await orca.settings.get().then((now) => now.updateNotice !== false, () => noticeOn) } }
  })
  orca.panels.handle('save', (given) => serial(() => saveSettings(given)))
  // Only this one value: a wrong value waiting in Orca's settings is neither saved nor in the way.
  orca.panels.handle('pause', ({ paused }) => serial(async () => {
    await afterStart()
    const result = await bridge('apply', { paused })
    if (result.paused === paused) await orca.settings.set('paused', paused)
    await refreshHooks()
    return { error: result.error ?? '' }
  }))
  orca.panels.handle('preview', preview)
  orca.panels.handle('install', change('install'))
  orca.panels.handle('uninstall', change('uninstall'))
  orca.panels.handle('opencode', async ({ on }) => {
    await afterStart()
    const result = await bridge('opencode', { on })
    await refreshHooks()
    return result
  })

  orca.commands.register('askPopup.preview', () => void preview())
  // Folded popups open first, then any popup comes to the front; without one the history opens.
  orca.commands.register('askPopup.show', async () => {
    await refresh()
    open.sort((a, b) => a.preview - b.preview)
    const pick = open.find((q) => q.folded) ?? open[0]
    if (pick) await writeFile(join(LIVE, `${pick.id}.open`), '')
    else {
      await showPanel().catch((error) => {
        orca.log(`panel: ${error.message}`)
        throw error
      })
    }
  })
}

/**
 * Orca stops a worker the same way whether it quits or the plugin is turned off, removed or updated.
 * A separate process looks a little later and turns the hooks off only if Orca is still running
 * without a worker.
 */
function watchForRemoval() {
  if (!python) return
  // pythonw hides the console on Windows; POSIX uses its selected interpreter.
  const [command, ...args] = process.platform !== 'win32' ? python
    : python[0] === 'py' ? ['pyw', ...python.slice(1)] : ['pythonw']
  spawn(command, [...args, '-B', join(APP, 'lifecycle.py')], {
    cwd: tmpdir(),
    detached: true,
    stdio: 'ignore',
    windowsHide: true
  })
    .on('error', () => {})
    .unref()
}

export function deactivate() {
  for (const stop of stops.splice(0)) typeof stop === 'function' ? stop() : stop.dispose()
}
