/**
 * Keeps the popup's Python files in ~/.ask-popup-orca/app (Claude Code's hooks need a path that
 * outlives plugin updates), lists the latest popups, and passes settings on.
 * Claude Code's hooks and OpenCode's plugin run the popup themselves; this worker runs it for the
 * other agents' questions (see asks.mjs).
 */
import { spawn } from 'node:child_process'
import { watch } from 'node:fs'
import { access, cp, mkdir, readdir, readFile, rm, stat, writeFile } from 'node:fs/promises'
import { homedir, tmpdir } from 'node:os'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { asker, chatQuestions } from './asks.mjs'

const SOURCE = join(dirname(fileURLToPath(import.meta.url)), '..', 'popup')
// Not under AppData: Python from the Microsoft Store gets a private copy of that folder.
const APP = join(process.env.ASK_POPUP_HOME || join(homedir(), '.ask-popup-orca'), 'app')
const LIVE = join(APP, 'live')
const HISTORY = join(APP, 'history')
const POLL_MS = 2000
const BEAT_MS = 5000 // How often the hooks hear that the plugin is on (see lifecycle.py).
const ASK_MS = 1000 // How often Orca's record of the chats is asked for waiting questions (well under 1 ms each).
const FRESH_MS = 20 * 1000 // An open popup's hook touches its list entry every 5 seconds.
const WEBVIEW = ['Microsoft.Web.WebView2.Core.dll', 'Microsoft.Web.WebView2.WinForms.dll', 'WebView2Loader.dll']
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
    webview: 'The WebView2 files could not be copied, so popups may use the plain Windows window. Restart the plugin after closing open popups.'
  },
  ko: {
    webview: 'WebView2 파일을 복사하지 못해 팝업이 기본 Windows 창으로 뜰 수 있습니다. 열린 팝업을 닫고 플러그인을 다시 시작해 주세요.'
  }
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
  throw new Error(process.platform === 'win32' ? 'Python 3.10 or newer was not found.' : 'Python 3.9 or newer was not found.')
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

/** Copies the popup into APP. Returns false when the WebView2 files there are not this version's. */
async function copyApp() {
  if (process.platform === 'win32') await mkdir(join(APP, 'wv2'), { recursive: true })
  await mkdir(LIVE, { recursive: true })
  await mkdir(HISTORY, { recursive: true })
  for (const name of await readdir(SOURCE)) {
    if (name === '__pycache__' || name === 'wv2' || name.startsWith('test_')) continue
    await cp(join(SOURCE, name), join(APP, name), { recursive: true })
  }
  if (process.platform !== 'win32') return true
  let whole = true
  for (const name of WEBVIEW) {
    const from = join(SOURCE, 'wv2', name)
    const to = join(APP, 'wv2', name)
    // A DLL an open popup has loaded can't be replaced, which is fine when it is already this one.
    await cp(from, to).catch(() => {})
    const [wanted, there] = await Promise.all([readFile(from), readFile(to).catch(() => null)])
    if (!there || !wanted.equals(there)) whole = false
  }
  return whole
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

const stops = []

export default async function activate(orca) {
  const state = { language: 'en', paused: false, history: [], hooks: null, settingErrors: [], warning: '', problem: '' }
  let open = []
  let webviewMissing = false
  let shown = ''

  async function publish() {
    const t = TEXT[state.language]
    state.warning = webviewMissing ? t.webview : ''
    const now = JSON.stringify(state)
    if (now === shown) return
    shown = now
    orca.panels.post('state', state)
  }

  let reading
  const refresh = () =>
    (reading ??= (async () => {
      try {
        open = await readOpen()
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
  async function applySettings() {
    try {
      const result = await bridge('apply', await orca.settings.get())
      if (result.language) state.language = result.language === 'ko' ? 'ko' : 'en'
      if (typeof result.paused === 'boolean') state.paused = result.paused
      state.settingErrors = [...Object.values(result.errors ?? {}), ...(result.error ? [result.error] : [])]
    } catch (error) {
      state.settingErrors = [error.message]
    }
    await publish()
  }

  async function showPanel() {
    const reply = JSON.parse(await orcaCli('plugin list --json'))
    const key = reply.result?.plugins?.map((p) => p.pluginKey).find((k) => /^[\w-]+\.ask-popup$/.test(k ?? ''))
    if (!key) throw new Error('Ask Me is not in the plugin list.')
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
    if (!supportedPlatform()) throw new Error('Ask Me is not supported on this platform.')
    await beat()
    const beating = setInterval(() => void beat().catch((error) => orca.log(`alive: ${error.message}`)), BEAT_MS)
    stops.push(() => clearInterval(beating), watchForRemoval)
    webviewMissing = !(await copyApp())
    const started = await bridge('init')
    if (started.values) {
      for (const [key, value] of Object.entries(started.values)) await orca.settings.set(key, value)
      orca.log(`settings taken from ${started.from}`)
    }
    await applySettings()
    await refreshHooks()
    await refresh()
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
    state.problem = error.message
    orca.log(`start: ${error.message}`)
    await publish()
  })

  // Orca's settings, the panel's Save and the switch each write the same file: one at a time, in order.
  let queue = ready.catch(() => {})
  const serial = (fn) => {
    const run = queue.then(fn)
    queue = run.catch(() => {})
    return run
  }
  let settling
  stops.push(
    () => clearTimeout(settling),
    orca.settings.onDidChange(() => {
      clearTimeout(settling)
      settling = setTimeout(() => {
        serial(applySettings).catch((error) => orca.log(`settings: ${error.message}`))
      }, 300)
    })
  )

  const preview = () => {
    void bridge('preview').catch((error) => orca.log(`preview: ${error.message}`))
    return null
  }
  // Orca's own settings page keeps the same values, so what is saved here goes there too.
  async function saveSettings(given) {
    await ready
    const { errors = {}, error = '', values } = await bridge('apply', given)
    if (error || Object.keys(errors).length) {
      await applySettings() // Pausing applies even next to a wrong value: go back to what Orca has.
      return { errors, error }
    }
    const now = await orca.settings.get()
    for (const [key, value] of Object.entries(values)) {
      if (now[key] !== value) await orca.settings.set(key, value)
    }
    await applySettings()
    return { errors, error }
  }
  const change = (action) => async () => {
    await ready
    const result = await bridge(action)
    await refreshHooks()
    return result
  }

  orca.panels.handle('state', async () => {
    await ready
    if (!state.problem) await refreshHooks()
    return state
  })
  for (const action of ['chat', 'draft']) {
    orca.panels.handle(action, async ({ id }) => {
      const item = state.history.find((one) => one.id === id)
      return bridge(action, item ? JSON.parse(await readFile(join(HISTORY, `${id}.json`), 'utf8')) : {})
    })
  }
  orca.panels.handle('form', async () => (await ready, bridge('form')))
  orca.panels.handle('save', (given) => serial(() => saveSettings(given)))
  // Only this one value: a wrong value waiting in Orca's settings is neither saved nor in the way.
  orca.panels.handle('pause', ({ paused }) => serial(async () => {
    await ready
    const result = await bridge('apply', { paused })
    if (result.paused === paused) await orca.settings.set('paused', paused)
    await refreshHooks()
    return { error: result.error ?? '' }
  }))
  orca.panels.handle('preview', preview)
  orca.panels.handle('install', change('install'))
  orca.panels.handle('uninstall', change('uninstall'))
  orca.panels.handle('opencode', async ({ on }) => {
    await ready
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
