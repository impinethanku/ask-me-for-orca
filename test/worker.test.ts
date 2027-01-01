import fsp, { mkdtemp, readFile, readdir, writeFile, mkdir, rm, access, utimes } from 'node:fs/promises'
import childProcess, { spawn } from 'node:child_process'
import { readFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { syncBuiltinESMExports } from 'node:module'
import { after, afterEach } from 'node:test'
import { basename, join, sep } from 'node:path'
import { assert, mockHost, mountWorker, test } from 'orca/testing'

// Everything happens in a temporary folder: never the person's popup or Claude Code settings.
const dir = await mkdtemp(join(homedir(), '.ask-popup-test-'))
const claude = join(dir, 'settings.json')
const app = join(dir, 'app')
const old = join(dir, 'old')
process.env.ASK_POPUP_HOME = dir
process.env.ASK_POPUP_CLAUDE_SETTINGS = claude
process.env.ASK_POPUP_OPENCODE = join(dir, 'opencode')
process.env.ORCA_USER_DATA_PATH = join(dir, 'orca')
process.env.ASK_POPUP_WV2_URL = 'http://127.0.0.1:9/none.nupkg' // Never the real download in tests.

await mkdir(old)
await writeFile(join(old, 'ask_popup.py'), '')
await writeFile(join(old, 'ask-popup.local.json'), JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
const before = {
  hooks: {
    Stop: [
      { hooks: [{ type: 'command', command: 'notify' }] },
      { hooks: [{ type: 'command', command: `python ${join(old, 'ask_popup.py').replaceAll('\\', '/')} stop`, asyncRewake: true }] }
    ]
  }
}
await writeFile(claude, JSON.stringify(before))

// Never the real question about new versions in tests.
const realFetch = globalThis.fetch
globalThis.fetch = (input: any, init?: any) => (String(input).includes('api.github.com') ? Promise.resolve(new Response('', { status: 404 })) : realFetch(input, init))

const main = await import('../worker/main.mjs')

// What a test swaps out for its run is put back after it even when it fails, so that the next tests do not
// fail with it: the copy, console.error, spawn, the platform, a worker still running, and each step in undo
// (the settings file and marks nothingAfterOff moves aside, a copy left waiting at a gate).
const swapped = { appFiles: { ...main.appFiles }, error: console.error, spawn: childProcess.spawn, platform: Object.getOwnPropertyDescriptor(process, 'platform')! }
const undo: (() => unknown)[] = []
afterEach(async () => {
  for (const step of undo.splice(0).reverse()) await step()
  main.deactivate()
  Object.assign(main.appFiles, swapped.appFiles)
  console.error = swapped.error
  if (childProcess.spawn !== swapped.spawn) {
    childProcess.spawn = swapped.spawn
    syncBuiltinESMExports()
  }
  Object.defineProperty(process, 'platform', swapped.platform)
})
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
const until = async (ok: () => boolean | Promise<boolean>) => {
  for (let i = 0; i < 80; i++) {
    if (await ok()) return
    await sleep(100)
  }
  throw new Error('timed out')
}
const exists = (p: string) => access(p).then(() => true, () => false)
// Waits until Orca's echo of the settings write at host.calls[write] has been applied, Python bridge included: the
// echo, 300 ms after the write, starts with a settings.get after it, and a request queued after that ends only when
// the echo has. Counted from the write itself, so an echo already over by now is found too (a slow Python start can
// keep the test away that long). Only what Orca's own test host has too: calls and data().
const settled = async (worker: any, host: any, write: number) => {
  assert.ok(write >= 0, 'no settings write to wait for')
  await until(() => host.calls.slice(write + 1).some((c: any) => c.method === 'settings.get'))
  const { paused = false } = host.data().settings
  await worker.request('pause', { paused })
}
// A start with no local settings file takes an older copy's (bridge init, from `old` above) and writes them to Orca
// first, skipApps included: a test run on its own, or first, would count those writes as its own.
const withLocalSettings = async () => {
  const local = join(app, 'ask-popup.local.json')
  await mkdir(app, { recursive: true })
  if (!(await exists(local))) await writeFile(local, JSON.stringify({ LANGUAGE: 'en' }))
}
const writeOf = (host: any, key: string, value?: unknown) =>
  host.calls.findIndex((c: any) => c.method === 'settings.set' && c.params?.key === key && (value === undefined || c.params.value === value))
// A process id no program has: far above any a system gives out. The id of a program that just ended will not do:
// Windows can give it to another program at once.
const endedPid = 0x7ffffffc
// The worker, given an `orca` whose settings are the host's with `swap`'s methods in their place: orca/testing's
// host has no host.settings to swap (only scripts/orca_testing.mjs has) and freezes the `orca` it passes.
// `seen` gets that `orca`, so a test can read and change Orca's settings the way the worker does.
const withSettings = (swap: (settings: any) => object, seen: (orca: any) => void = () => {}) => ({
  ...main,
  default: (given: any) => {
    const orca = { ...given, settings: { ...given.settings, ...swap(given.settings) } }
    seen(orca)
    return main.default(orca)
  }
})

test('a question cancelled during popup preparation never starts Python', { timeout: 15000 }, async () => {
  let waiting = true
  const launched = main.popup('ask', { session_id: 'already-closed' }, () => waiting)
  waiting = false // Close arrives while popup() waits for Python and the CLI path.
  assert.equal(await launched, undefined)
})

// The real hook code, told which app is in front, with a window that closes at once.
const HOOK = `import sys, ask_popup
ask_popup.front_exe = lambda: sys.argv.pop()
ask_popup.run_ui = lambda *a, **k: None
sys.exit(ask_popup.main())`
const hook = (mode: string, input: object, front = 'code.exe') =>
  new Promise<number | null>((done) => {
    const p = spawn('python', ['-c', HOOK, mode, front], { cwd: app, windowsHide: true, timeout: 20000, env: { ...process.env, ORCA_AGENT_SESSION_ID: '', ORCA_TERMINAL_HANDLE: '' } })
    p.on('error', () => done(null))
    p.on('close', done)
    p.stdin.end(JSON.stringify({ session_id: 'sess-1', cwd: 'C:/work/demo', ...input }))
  })

// The hooks and the popup are Windows programs.
const windows = { skip: process.platform !== 'win32' && 'Windows only' }

test('unsupported platforms stop before copying', { timeout: 60000 }, async () => {
  const real = Object.getOwnPropertyDescriptor(process, 'platform')!
  Object.defineProperty(process, 'platform', { ...real, value: 'freebsd' })
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    const s: any = await worker.request('state')
    assert.equal(s.problem, 'Ask Me is not supported on this platform.')
    assert.equal(await exists(app), false)
  } finally {
    await worker.deactivate()
    Object.defineProperty(process, 'platform', real)
  }
})

test('Windows, macOS and Linux choose the right Python and CLI', () => {
  for (const platform of ['win32', 'darwin', 'linux']) assert.equal(main.supportedPlatform(platform), true)
  assert.equal(main.supportedPlatform('freebsd'), false)
  assert.deepEqual(main.pythonCandidates('win32'), [['python'], ['py', '-3']])
  assert.deepEqual(main.pythonCandidates('darwin'), [['python3'], ['/usr/bin/python3']])
  assert.deepEqual(main.pythonCandidates('linux'), [['python3'], ['/usr/bin/python3']])
  assert.equal(main.cliName('win32'), 'orca.exe')
  assert.equal(main.cliName('darwin'), 'orca')
  assert.equal(main.cliName('linux'), 'orca-ide')
  const mac = main.bundledClis('/Applications/Orca.app/Contents/Frameworks/Orca Helper.app/Contents/MacOS/Orca Helper', 'darwin')
  assert.equal(mac.at(-1).replaceAll('\\', '/'), '/Applications/Orca.app/Contents/Resources/bin/orca')
  assert.deepEqual(main.bundledClis('/opt/Orca/orca-ide', 'linux').map((path) => path.replaceAll('\\', '/')), ['/opt/Orca/resources/bin/orca-ide'])
})

test('settings, hooks and the history', { ...windows, timeout: 90000 }, async () => {
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    let s: any = await worker.request('state')
    assert.equal(s.problem, '')
    assert.equal(s.language, 'ko') // Taken from the copy that is registered now.
    assert.equal(s.hooks.count, 0)
    assert.equal(s.hooks.others.length, 1)

    const local = async () => JSON.parse(await readFile(join(app, 'ask-popup.local.json'), 'utf8'))
    assert.equal((await local()).BOARD_SYNC, true)

    await worker.request('install')
    s = await worker.request('state')
    assert.equal(s.hooks.count, 4)
    assert.deepEqual(s.hooks.others, [])
    const set = JSON.parse(await readFile(claude, 'utf8'))
    assert.equal(set.hooks.Stop.length, 2)
    assert.equal(set.hooks.Stop[0].hooks[0].command, 'notify')

    // A skipped app in front (Code.exe, from the old copy): no popup opens, so nothing is added to the history.
    await hook('stop', { last_assistant_message: '정리했습니다.\n이 폴더를 지울까요?' })
    assert.deepEqual(((await worker.request('state')) as any).history, [])

    // With another app in front the popup opens and stays in the history after it closes.
    await hook('stop', { last_assistant_message: '정리했습니다.\n이 폴더를 지울까요?' }, 'notepad.exe')
    await until(async () => ((await worker.request('state')) as any).history.length === 1)
    s = await worker.request('state')
    assert.equal(s.history[0].text, '이 폴더를 지울까요?')
    assert.equal(s.history[0].who, 'demo')
    assert.equal(s.history[0].chat, false)
    assert.ok(s.hooks.lastCall)

    // A popup left folded by a live process can be opened with the command.
    const live = join(app, 'live')
    const entry = { id: 'x', who: 'A', text: 'B?', created: Date.now() / 1000 }
    await writeFile(join(live, 'x.json'), JSON.stringify({ ...entry, pid: process.pid }))
    await writeFile(join(live, 'x.min'), '0')
    await worker.command('askPopup.show')
    assert.ok(await exists(join(live, 'x.open')))
    // Its process died: the entry and the fold mark go.
    await writeFile(join(live, 'x.json'), JSON.stringify({ ...entry, pid: endedPid }))
    await until(async () => !(await exists(join(live, 'x.json'))) && !(await exists(join(live, 'x.min'))))

    const back: any = await worker.request('uninstall')
    assert.equal(back.restored, true)
    assert.deepEqual(JSON.parse(await readFile(claude, 'utf8')), before)
    assert.deepEqual(worker.refusals, [])
    assert.ok(await exists(join(app, 'alive')))
  } finally {
    await worker.deactivate()
  }
})

test('dead popup clears all markers without touching live or reopened sessions', { timeout: 60000 }, async () => {
  // Starting the worker copies the popup into the app folder; the test above does it on Windows only.
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
  } finally {
    await worker.deactivate()
  }
  const live = join(app, 'live')
  await mkdir(live, { recursive: true })
  const flags = ['json', 'min', 'open', 'typing', 'hold']
  const write = async (id: string, pid: number) => {
    await writeFile(join(live, `${id}.json`), JSON.stringify({ id, pid, created: Date.now() / 1000 }))
    for (const ext of flags.slice(1)) await writeFile(join(live, `${id}.${ext}`), '1')
  }
  await write('dead', endedPid)
  await write('live', process.pid)
  await write('reopened', endedPid)
  await writeFile(join(live, 'reopened.json'), JSON.stringify({ id: 'reopened', pid: process.pid, created: Date.now() / 1000 }))
  try {
    const found = await main.readOpen()
    assert.deepEqual(found.map((q: any) => q.id).sort(), ['live', 'reopened'])
    for (const ext of flags) {
      assert.equal(await exists(join(live, `dead.${ext}`)), false, ext)
      assert.equal(await exists(join(live, `live.${ext}`)), true, ext)
      assert.equal(await exists(join(live, `reopened.${ext}`)), true, ext)
    }
  } finally {
    for (const id of ['dead', 'live', 'reopened']) {
      for (const ext of flags) await rm(join(live, `${id}.${ext}`), { force: true })
    }
  }
})

test('a popup restarted during stale cleanup keeps its new files', { ...windows, timeout: 15000 }, async () => {
  const live = join(app, 'live')
  const id = 'restart-during-cleanup'
  const flags = ['json', 'min', 'open', 'typing', 'hold']
  const ready = join(live, `${id}.ready`)
  const release = join(live, `${id}.release`)
  await mkdir(live, { recursive: true })
  await writeFile(join(live, `${id}.json`), JSON.stringify({ id, pid: endedPid, created: 1 }))
  for (const ext of flags.slice(1)) await writeFile(join(live, `${id}.${ext}`), 'old')
  const script = `import pathlib, sys, time, live
sid, ready, release, owner = sys.argv[1:]
with live.locked(sid):
    pathlib.Path(ready).touch()
    while not pathlib.Path(release).exists():
        time.sleep(.01)
    live.os.getpid = lambda: int(owner)
    live.put(sid, {'mode': 'text', 'text': 'New question?'}, 'New')
    for ext in ('min', 'open', 'typing', 'hold'):
        live.path(sid, ext).write_text('new')`
  const child = spawn('python', ['-B', '-c', script, id, ready, release, String(process.pid)], { cwd: app, windowsHide: true })
  const ended = new Promise<number | null>((resolve, reject) => {
    child.on('error', reject)
    child.on('close', resolve)
  })
  try {
    await until(() => exists(ready))
    let finished = false
    const scanning = main.readOpen().then((found: any) => { finished = true; return found })
    await sleep(300)
    assert.equal(finished, false) // The worker must wait for the new owner to finish writing.
    await writeFile(release, '')
    assert.equal(await ended, 0)
    await scanning
    assert.deepEqual((await main.readOpen()).map((q: any) => q.id).filter((name: string) => name === id), [id])
    assert.equal(JSON.parse(await readFile(join(live, `${id}.json`), 'utf8')).pid, process.pid)
    for (const ext of flags.slice(1)) assert.equal(await readFile(join(live, `${id}.${ext}`), 'utf8'), 'new', ext)
  } finally {
    await writeFile(release, '')
    await ended
    for (const ext of [...flags, 'ready', 'release']) await rm(join(live, `${id}.${ext}`), { force: true })
  }
})

test('settings saved in the panel reach Orca, wrong ones do not', { ...windows, timeout: 60000 }, async () => {
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', popupSeconds: 1500, paused: false } })
  const worker = await mountWorker(main, { host })
  try {
    await worker.request('state')
    const { values, apps }: any = await worker.request('form')
    assert.ok(Array.isArray(apps))
    const bad: any = await worker.request('save', { ...values, paused: true, popupSeconds: 'abc', focusApp: 'a?b' })
    assert.deepEqual(bad, JSON.parse(JSON.stringify(bad))) // Orca refuses undefined.
    assert.deepEqual(Object.keys(bad.errors).sort(), ['focusApp', 'popupSeconds'])
    assert.equal(((await worker.request('state')) as any).paused, false)
    const saved: any = await worker.request('save', { ...values, popupSeconds: '300', skipApps: 'orca.exe\nCode.exe', language: 'ko' })
    assert.deepEqual(saved.errors, {})
    // The switch in the panel: applied, kept in Orca, and not undone by saving other settings.
    assert.deepEqual(await worker.request('pause', { paused: true }), { error: '' })
    assert.equal(((await worker.request('state')) as any).paused, true)
    const { paused: _, ...rest } = values
    await worker.request('save', { ...rest, popupSeconds: '300', skipApps: 'orca.exe\nCode.exe', language: 'ko' })
    assert.equal(((await worker.request('state')) as any).paused, true)
    await sleep(400) // Orca's settings echo back after 300 ms: they must not undo the switch.
    assert.equal(((await worker.request('state')) as any).paused, true)
    // Fast toggles and a save in between end in the last one.
    const last = await Promise.all([worker.request('pause', { paused: false }), worker.request('save', { ...rest, popupSeconds: '300', skipApps: 'orca.exe\nCode.exe', language: 'ko' }), worker.request('pause', { paused: true })])
    assert.deepEqual(last[2], { error: '' })
    await sleep(400)
    assert.equal(((await worker.request('state')) as any).paused, true)
    assert.equal(await exists(join(app, 'ask_popup.off')), true)
    await worker.request('pause', { paused: false })
    assert.equal(((await worker.request('state')) as any).paused, false)
    const again: any = await worker.request('form')
    assert.deepEqual([again.values.popupSeconds, again.values.skipApps, again.values.language], [300, 'Code.exe', 'ko']) // Never Orca.
    const set = host.callsOf('settings.set').map((c: any) => JSON.stringify(c))
    assert.ok(set.some((c: string) => c.includes('popupSeconds') && c.includes('300')), set.join())
  } finally {
    await worker.deactivate()
  }
})

test('Orca saved in the app list stays in Orca\'s own setting, unused: the start writes nothing there', { timeout: 60000 }, async () => {
  await withLocalSettings()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', skipApps: 'orca.exe\nCode.exe', orcaOtherChats: false } })
  const worker = await mountWorker(main, { host })
  try {
    await worker.request('state')
    await worker.request('pause', { paused: false }) // Queued behind the start.
    const code = process.platform === 'win32' ? 'Code.exe' : 'Code'
    assert.deepEqual(host.callsOf('settings.set').filter((c: any) => c.key === 'skipApps'), [])
    assert.equal(host.data().settings.skipApps, 'orca.exe\nCode.exe') // Kept for an older version put back.
    const { values }: any = await worker.request('form')
    assert.deepEqual([values.skipApps, values.orcaOtherChats], [code, false]) // The list in use goes without Orca.
  } finally {
    await worker.deactivate()
  }
})

test('a list being typed in Orca\'s settings page is not written over', { timeout: 60000 }, async () => {
  const code = process.platform === 'win32' ? 'Code.exe' : 'Code'
  await withLocalSettings()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', skipApps: code } })
  // The `orca` the worker got: a change through it reaches the worker as one in Orca's settings page does.
  let orca: any
  const worker = await mountWorker({ ...main, default: (given: any) => main.default((orca = given)) }, { host })
  try {
    await worker.request('state')
    await orca.settings.set('skipApps', `${code}\nOrca`) // On the way to "OrcaSlicer", with a pause after "Orca".
    await settled(worker, host, writeOf(host, 'skipApps', `${code}\nOrca`))
    const written = host.callsOf('settings.set').filter((c: any) => c.key === 'skipApps')
    assert.deepEqual(written.map((c: any) => c.value), [`${code}\nOrca`], JSON.stringify(written)) // Only the typing.
    const { values }: any = await worker.request('form')
    assert.equal(values.skipApps, code) // The list in use still goes without Orca.
  } finally {
    await worker.deactivate()
  }
})

test('a wrong setting is named and the saved ones stay', { ...windows, timeout: 60000 }, async () => {
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', focusApp: 'a?b' } })
  const worker = await mountWorker(main, { host })
  try {
    const s: any = await worker.request('state')
    assert.equal(s.settingErrors.length, 1)
  } finally {
    await worker.deactivate()
  }
})

test('pause applies although another value is wrong', { ...windows, timeout: 60000 }, async () => {
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', focusApp: 'a?b', paused: true } })
  const worker = await mountWorker(main, { host })
  try {
    const s: any = await worker.request('state')
    assert.equal(s.paused, true)
    assert.ok(await exists(join(app, 'ask_popup.off')))
    await rm(join(app, 'ask_popup.off'))
    assert.equal(((await worker.request('state')) as any).paused, false) // Shows what is in effect.
  } finally {
    await worker.deactivate()
  }
})

test('WebView2 files that could not be downloaded are reported', { ...windows, timeout: 60000 }, async () => {
  await rm(join(app, 'wv2'), { recursive: true, force: true })
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    await until(async () => ((await worker.request('state')) as any).warning.includes('WebView2'))
    const s: any = await worker.request('state')
    assert.equal(s.problem, '')
    assert.ok(/downloaded|받지 못해/.test(s.warning)) // The language may be Korean, taken from an earlier popup.
  } finally {
    await worker.deactivate()
  }
})

// On Windows a file in the app folder that another process is reading can't be replaced (EBUSY).
// Linux lets it go, so these tests make the copy itself fail the first times.
const held = (times: number, code = 'EBUSY') => {
  const real = main.appFiles.cp
  let calls = 0
  main.appFiles.cp = async (...args: any[]) => {
    if (++calls <= times) throw Object.assign(new Error(`${code}: made up for the test, unlink 'plugin_bridge.py'`), { code })
    return real(...args)
  }
  return { calls: () => calls, restore: () => void (main.appFiles.cp = real) }
}

test('a file held for a moment at the start is copied again', { timeout: 60000 }, async () => {
  const copy = held(3)
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.ok(copy.calls() > 3)
  } finally {
    copy.restore()
    await worker.deactivate()
  }
})

test('a file that stays held is named', { timeout: 60000 }, async () => {
  const copy = held(Infinity)
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.match(((await worker.request('state')) as any).problem, /^EBUSY/)
    assert.ok(copy.calls() > 1) // Tried again before giving up.
  } finally {
    copy.restore()
    await worker.deactivate()
  }
})

test('a copy that fails for another reason is named at once', { timeout: 60000 }, async () => {
  const copy = held(Infinity, 'ENOENT')
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.match(((await worker.request('state')) as any).problem, /^ENOENT/)
    assert.equal(copy.calls(), 1)
  } finally {
    copy.restore()
    await worker.deactivate()
  }
})

// On Windows a file another process opened can be deleted, and copying to its name then fails with EPERM or EACCES for a moment.
test('only Windows copies again after EPERM or EACCES', () => {
  const error = (code: string) => Object.assign(new Error(code), { code })
  for (const platform of ['win32', 'darwin', 'linux']) assert.equal(main.copyAgain(error('EBUSY'), platform), true, platform)
  for (const code of ['EPERM', 'EACCES']) {
    assert.equal(main.copyAgain(error(code), 'win32'), true, code)
    assert.equal(main.copyAgain(error(code), 'darwin'), false, code)
    assert.equal(main.copyAgain(error(code), 'linux'), false, code)
  }
  assert.equal(main.copyAgain(error('ENOENT'), 'win32'), false)
})

test('a file Windows refuses for a moment (EPERM) is copied again', { ...windows, timeout: 60000 }, async () => {
  const copy = held(3, 'EPERM')
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.ok(copy.calls() > 3)
  } finally {
    copy.restore()
    await worker.deactivate()
  }
})

test('a permission error outside Windows is named at once', { skip: process.platform === 'win32' && 'not Windows', timeout: 60000 }, async () => {
  const copy = held(Infinity, 'EACCES')
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.match(((await worker.request('state')) as any).problem, /^EACCES/)
    assert.equal(copy.calls(), 1)
  } finally {
    copy.restore()
    await worker.deactivate()
  }
})

// What activate must not do once the plugin is turned off, seen from outside the worker. Orca's settings
// (applySettings, and init's values) are in host's calls; bridge init writes the settings file again from
// the old copy (see the top of this file); on Linux the start removes two marks in live; the error goes to
// the log; the watcher and the timers would stay active.
const local = join(app, 'ask-popup.local.json')
const pending = join(app, 'orca-settings.pending.json') // The settings init took, until Orca has them all.
const stoodIn = join(app, 'orca-settings.pending.stood-in') // The local file stood in for a PENDING that could not be read.
// Orca's settings.get fills in these for the values never saved (pluginSettingDefaults in Orca); neither
// orca/testing's mockHost nor scripts/orca_testing.mjs does, so a test that needs it gives them as saved.
const { contributes } = JSON.parse(readFileSync(new URL('../orca-plugin.json', import.meta.url), 'utf8'))
const defaults = Object.fromEntries(contributes.settings.filter((s: any) => s.default !== undefined).map((s: any) => [s.key, s.default]))
const marked = ['.no_xwayland_notice', '.screen_state']
const active = () => process.getActiveResourcesInfo().filter((name) => name === 'Timeout' || name === 'FSEventWrap').length
async function nothingAfterOff() {
  const saved = await readFile(local).catch(() => null)
  await rm(local, { force: true })
  await mkdir(join(app, 'live'), { recursive: true })
  for (const name of marked) await writeFile(join(app, 'live', name), '')
  const lines: string[] = []
  const error = console.error
  console.error = (...args: any[]) => {
    lines.push(args.join(' '))
    error(...args)
  }
  const before = active()
  let undone = false
  const putBack = async () => {
    console.error = error
    if (undone) return
    undone = true
    for (const name of marked) await rm(join(app, 'live', name), { force: true })
    if (saved) await writeFile(local, saved)
    await rm(pending, { force: true })
  }
  undo.push(putBack) // Also when the test fails before it checks.
  // marks and init: whether the start was turned off before it removed the marks or ran bridge init.
  return async (host: any, { marks = true, init = true } = {}) => {
    await sleep(2000)
    console.error = error
    try {
      assert.deepEqual(host.callsOf('settings.get'), [])
      assert.deepEqual(host.callsOf('settings.set'), [])
      if (init) assert.equal(await exists(local), false, 'bridge init ran')
      if (marks && process.platform === 'linux') for (const name of marked) assert.equal(await exists(join(app, 'live', name)), true, name)
      assert.deepEqual(lines.filter((line) => line.includes('] start: ')), [])
      assert.ok(active() <= before, 'a watcher or a timer was started')
    } finally {
      await putBack()
    }
  }
}

test('turning the plugin off stops copying again', { timeout: 60000 }, async () => {
  const copy = held(Infinity)
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    await until(() => copy.calls() > 0)
  } finally {
    await worker.deactivate()
  }
  const calls = copy.calls()
  await sleep(1500)
  copy.restore()
  assert.equal(copy.calls(), calls)
  await checked(host)
})

const leftovers = async () => (await readdir(app)).filter((name) => name.endsWith('.part'))

test('a failed try copies again only the files not yet in place, under a temporary name', { timeout: 60000 }, async () => {
  const real = main.appFiles.cp
  const sources: string[] = []
  const targets: string[] = []
  const counts = new Map<string, number>()
  main.appFiles.cp = async (from: string, to: string, ...rest: any[]) => {
    if (!sources.includes(from)) sources.push(from)
    counts.set(from, (counts.get(from) ?? 0) + 1)
    targets.push(to)
    if (from === sources[2] && counts.get(from)! <= 2) throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    return real(from, to, ...rest)
  }
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.ok(sources.length > 3)
    assert.deepEqual(sources.map((from) => counts.get(from)), sources.map((_, i) => (i === 2 ? 3 : 1)))
    assert.ok(targets.every((to) => to.endsWith('.part')), targets.join())
    assert.deepEqual(await leftovers(), [])
  } finally {
    main.appFiles.cp = real
    await worker.deactivate()
  }
})

test('a file whose copy keeps failing stays as it was', { timeout: 60000 }, async () => {
  const first = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await first.request('state')) as any).problem, '')
  } finally {
    await first.deactivate()
  }
  const kept = await readFile(join(app, 'plugin_bridge.py'))
  const real = main.appFiles.cp
  // As on Windows: the old file is gone first, then the copy to its name fails.
  main.appFiles.cp = async (from: string, to: string, ...rest: any[]) => {
    if (from.endsWith('plugin_bridge.py')) {
      await rm(to, { force: true })
      throw Object.assign(new Error('EPERM: made up for the test'), { code: 'EPERM' })
    }
    return real(from, to, ...rest)
  }
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.notEqual(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(await readFile(join(app, 'plugin_bridge.py')), kept)
    assert.deepEqual(await leftovers(), [])
  } finally {
    main.appFiles.cp = real
    await worker.deactivate()
  }
})

test('a file held when it is put in place is tried again', { timeout: 60000 }, async () => {
  const real = main.appFiles.rename
  let calls = 0
  main.appFiles.rename = async (...args: any[]) => {
    if (++calls <= 2) throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    return real(...args)
  }
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.ok(calls > 2)
    assert.ok(await exists(join(app, 'plugin_bridge.py')))
    assert.deepEqual(await leftovers(), [])
  } finally {
    main.appFiles.rename = real
    await worker.deactivate()
  }
})

// Every file is copied under a temporary name before any takes its real name: a stop halfway mixes no old and new files.
const steps = () => {
  const real = { ...main.appFiles }
  const done: string[] = []
  main.appFiles.cp = async (from: string, ...rest: any[]) => {
    done.push(`cp ${basename(from)}`)
    return real.cp(from, ...rest)
  }
  main.appFiles.rename = async (from: string, ...rest: any[]) => {
    done.push(`rename ${basename(from)}`)
    return real.rename(from, ...rest)
  }
  return { done, real, restore: () => void Object.assign(main.appFiles, real) }
}

test('every file is copied before any takes its real name', { timeout: 60000 }, async () => {
  const log = steps()
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    const first = log.done.findIndex((step) => step.startsWith('rename'))
    assert.ok(first > 1, log.done.join())
    assert.ok(log.done.slice(first).every((step) => step.startsWith('rename')), log.done.join())
    assert.equal(log.done.length, first * 2)
  } finally {
    log.restore()
    await worker.deactivate()
  }
})

// A real copy can stop partway through a file, as on a full disk: the part already written goes too.
test('a copy that fails within a file leaves no temporary file', { timeout: 60000 }, async () => {
  const real = main.appFiles.cp
  let calls = 0
  main.appFiles.cp = async (from: string, to: string, ...rest: any[]) => {
    if (++calls === 2) {
      await writeFile(to, 'half')
      throw Object.assign(new Error('ENOSPC: made up for the test'), { code: 'ENOSPC' })
    }
    return real(from, to, ...rest)
  }
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      assert.match(((await worker.request('state')) as any).problem, /^ENOSPC/)
      assert.deepEqual(await leftovers(), [])
    } finally {
      await worker.deactivate()
    }
  } finally {
    main.appFiles.cp = real
  }
})

test('a copy that fails partway puts no file in place', { timeout: 60000 }, async () => {
  const log = steps()
  let calls = 0
  const cp = main.appFiles.cp
  main.appFiles.cp = async (...args: any[]) => {
    if (++calls === 3) throw Object.assign(new Error('ENOENT: made up for the test'), { code: 'ENOENT' })
    return cp(...args)
  }
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.match(((await worker.request('state')) as any).problem, /^ENOENT/)
    assert.deepEqual(log.done.filter((step) => step.startsWith('rename')), [])
    assert.deepEqual(await leftovers(), [])
  } finally {
    log.restore()
    await worker.deactivate()
  }
})

test('turning the plugin off while copying puts no file in place', { timeout: 60000 }, async () => {
  const log = steps()
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let calls = 0
  const cp = main.appFiles.cp
  main.appFiles.cp = async (...args: any[]) => {
    if (++calls === 2) await gate
    return cp(...args)
  }
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    await until(() => calls === 2)
  } finally {
    await worker.deactivate()
  }
  release()
  await sleep(1000)
  log.restore()
  assert.deepEqual(log.done.filter((step) => step.startsWith('rename')), [])
  assert.deepEqual(await leftovers(), [])
})

test('turning the plugin off while a file is held puts the rest in place once', { timeout: 60000 }, async () => {
  let held = 0
  const rename = main.appFiles.rename
  main.appFiles.rename = async (...args: any[]) => {
    if (++held === 1) throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    return rename(...args)
  }
  const log = steps() // Counts the held try too.
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    await until(() => held === 1)
  } finally {
    await worker.deactivate() // While copyApp waits to try again.
  }
  await sleep(1000)
  log.restore()
  main.appFiles.rename = rename
  const copied = log.done.filter((step) => step.startsWith('cp')).map((step) => step.slice(3))
  const renamed = log.done.filter((step) => step.startsWith('rename')).map((step) => step.slice(7))
  assert.equal(renamed[0], renamed[1], renamed.join()) // The held one first, once more.
  assert.deepEqual(renamed.slice(1).map((name) => name.replace(/\.\d+-[0-9a-f]+\.part$/, '')), copied) // Each start's own temporary name.
  assert.deepEqual(await leftovers(), [])
})

// The files copyOnce puts in place: those in popup, without the tests and this machine's records.
const appNames = async () => (await readdir(new URL('../popup', import.meta.url))).filter((name) =>
  !(name === '__pycache__' || name === 'wv2' || name === 'live' || name === 'history' || name.startsWith('test_')))

// The first file put in place (or the one at `which`) fails for `times` tries; every try and every file put in place are counted.
const heldRename = (times: number, code = 'EBUSY', which = 0) => {
  const real = main.appFiles.rename
  const tries = new Map<string, number>()
  const placed: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    const name = basename(to)
    tries.set(name, (tries.get(name) ?? 0) + 1)
    if (name === [...tries.keys()][which] && tries.get(name)! <= times) {
      throw Object.assign(new Error(`${code}: made up for the test`), { code })
    }
    await real(from, to)
    placed.push(name)
  }
  return { tries, placed, restore: () => void (main.appFiles.rename = real) }
}

test('turning the plugin off while a file is held still puts every file in place', { timeout: 60000 }, async () => {
  const names = await appNames()
  const files = heldRename(4) // Held for about a second, longer than one more try.
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => files.tries.size > 0)
    } finally {
      await worker.deactivate() // While copyApp waits to try again.
    }
    await until(() => files.placed.length === names.length)
    assert.deepEqual([...files.placed].sort(), [...names].sort())
    assert.equal(files.tries.get(files.placed[0]), 5)
    assert.deepEqual(await leftovers(), [])
  } finally {
    files.restore()
  }
})

test('a file still held after turning the plugin off is given up, the others are put in place', { timeout: 60000 }, async () => {
  const names = await appNames()
  const files = heldRename(Infinity)
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => files.tries.size > 0)
    } finally {
      await worker.deactivate()
    }
    await until(() => files.placed.length === names.length - 1)
    const held = [...files.tries.keys()][0]
    const tries = files.tries.get(held)!
    await sleep(1000)
    assert.equal(files.tries.get(held), tries) // No longer tried.
    assert.ok(tries > 2 && tries < 20, String(tries))
    assert.deepEqual(await leftovers(), [])
  } finally {
    files.restore()
  }
})

test('a file that fails for another reason while files are put in place leaves the others put in place', { timeout: 60000 }, async () => {
  const names = await appNames()
  const files = heldRename(Infinity, 'EIO', 1)
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      assert.match(((await worker.request('state')) as any).problem, /^EIO/)
    } finally {
      await worker.deactivate()
    }
    const failed = [...files.tries.keys()][1]
    assert.deepEqual([...files.placed].sort(), names.filter((name) => name !== failed).sort())
    assert.deepEqual(await leftovers(), [])
  } finally {
    files.restore()
  }
})

// The worker's own writeFile, rename, readFile and rm (node:fs/promises, not appFiles) fail where `refused` says so, with
// the code it gives or EPERM for true, as on Windows while another process holds the file: the same in the code before
// and after start marks.
type FsCall = 'writeFile' | 'rename' | 'readFile' | 'rm'
const refuseFs = (refused: (call: FsCall, to: string) => boolean | string | Promise<boolean | string>) => {
  const real = { writeFile: fsp.writeFile, rename: fsp.rename, readFile: fsp.readFile, rm: fsp.rm }
  const swap = (call: FsCall, file: string, rest: any[]) => async () => {
    const code = typeof file === 'string' && await refused(call, file)
    if (code) throw Object.assign(new Error(`${code === true ? 'EPERM' : code}: made up for the test, ${call} '${file}'`), { code: code === true ? 'EPERM' : code })
    return (real[call] as any)(...rest)
  }
  Object.assign(fsp, {
    writeFile: (file: any, ...rest: any[]) => swap('writeFile', file, [file, ...rest])(),
    rename: (from: any, to: any) => swap('rename', to, [from, to])(),
    readFile: (file: any, ...rest: any[]) => swap('readFile', file, [file, ...rest])(),
    rm: (file: any, ...rest: any[]) => swap('rm', file, [file, ...rest])()
  })
  syncBuiltinESMExports()
  const restore = () => {
    Object.assign(fsp, real)
    syncBuiltinESMExports()
  }
  undo.push(restore)
  return restore
}
// What a start leaves to say that it started: copy.latest, or a mark of its own, and their temporary files.
const startFile = (file: string) => basename(file).startsWith('copy.')

// A start whose mark could not be left (held on Windows, say) stops putting its files in place only for a later start,
// never for the earlier one whose mark is still there: turned off while a file is held, it puts every file in place.
test('a start that could not leave its mark still puts all its files in place once turned off', { timeout: 60000 }, async () => {
  const names = await appNames()
  const first = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await first.request('state')) as any).problem, '')
  } finally {
    await first.deactivate()
  }
  for (const name of names) await writeFile(join(app, name), 'OLD')
  const restore = refuseFs((_, to) => startFile(to))
  const real = main.appFiles.rename
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let calls = 0
  let held = false
  main.appFiles.rename = async (from: string, to: string) => {
    if (++calls === 6) {
      held = true
      await gate // Held until the plugin is turned off, then given up: copyApp goes on to placeRest at once.
      throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    }
    return real(from, to)
  }
  const fresh = async () => {
    for (const name of names) {
      if (!(await readFile(join(app, name))).equals(await readFile(new URL(`../popup/${name}`, import.meta.url)))) return false
    }
    return true
  }
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => held)
    } finally {
      await worker.deactivate()
      release()
    }
    await until(fresh)
    assert.ok(calls > 6, String(calls)) // The held file was tried again.
    assert.deepEqual(await leftovers(), [])
  } finally {
    release()
    main.appFiles.rename = real
    restore()
  }
})

// Start A can't leave its `.start` once, and start B lists the marks while A still copies, so B's list has no mark of A.
// A goes on once B has put one file in place, B once A's start has ended. A leaves no `.placing` that B would take for a
// later start's, so they do not both stop: B, the later one, puts all its files in place, and A stops for it.
test('a start that could not leave its mark and a later start that overlaps it do not both stop', { timeout: 60000 }, async () => {
  const names = await appNames()
  // An earlier copy is there, as A, stopped for B, may run the popup from APP before B has put all its files in place.
  const earlier = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await earlier.request('state')) as any).problem, '')
  } finally {
    await earlier.deactivate()
  }
  const real = { ...main.appFiles }
  let failed = false
  const restore = refuseFs((call, to) => call === 'writeFile' && /copy\.\d+-[0-9a-f]+\.start$/.test(to) && !failed && (failed = true))
  let letA = () => {}
  let letB = () => {}
  const gateA = new Promise<void>((resolve) => (letA = resolve))
  const gateB = new Promise<void>((resolve) => (letB = resolve))
  undo.push(() => { letA(); letB() })
  let first = ''
  let aWaits = false
  let bWaits = false
  let bTries = 0
  const placed: string[] = []
  const tagOf = (path: string) => /\.(\d+-[0-9a-f]+)\.part$/.exec(path)![1]
  main.appFiles.cp = async (from: any, to: any, options: any) => {
    first ||= tagOf(to)
    if (tagOf(to) === first && !aWaits) { aWaits = true; await gateA }
    return real.cp(from, to, options)
  }
  main.appFiles.rename = async (from: string, to: string) => {
    const who = tagOf(from) === first ? 'A' : 'B'
    if (who === 'B' && ++bTries === 2) { bWaits = true; await gateB }
    await real.rename(from, to)
    placed.push(who)
  }
  const workers: any[] = []
  const start = async () => workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
  try {
    await start()
    await until(() => aWaits)
    await start()
    await until(() => bWaits)
    letA()
    assert.equal(((await workers[0].request('state')) as any).problem, '')
    letB()
    assert.equal(((await workers[1].request('state')) as any).problem, '')
    const count = (who: string) => placed.filter((one) => one === who).length
    assert.deepEqual([count('A'), count('B')], [0, names.length])
  } finally {
    letA()
    letB()
    restore()
    Object.assign(main.appFiles, real)
    for (const worker of workers) await worker.deactivate()
  }
})

// Time stands still for placeRest, which measures PLACE_MS with performance.now, until the returned function is called.
const freezeClock = () => {
  const own = Object.getOwnPropertyDescriptor(performance, 'now')
  const frozen = performance.now()
  Object.defineProperty(performance, 'now', { value: () => frozen, configurable: true, writable: true })
  const thaw = () => void (own ? Object.defineProperty(performance, 'now', own) : delete (performance as any).now)
  undo.push(thaw)
  return thaw
}

// A clock set forward (or back) while a held file is tried again neither cuts the tries short nor draws them out.
test('a clock set forward while a held file is tried again does not cut the tries short', { timeout: 60000 }, async () => {
  const names = await appNames()
  const now = Date.now
  undo.push(() => (Date.now = now))
  const files = heldRename(4) // Held for about a second.
  const rename = main.appFiles.rename
  main.appFiles.rename = async (from: string, to: string) => {
    if (files.tries.size === 1 && [...files.tries.values()][0] === 1) Date.now = () => now() + 3600 * 1000 // The second try: in placeRest.
    return rename(from, to)
  }
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => files.tries.size > 0)
    } finally {
      await worker.deactivate() // While copyApp waits to try again.
    }
    await until(() => files.placed.length === names.length)
    assert.equal(files.tries.get(files.placed[0]), 5)
  } finally {
    Date.now = now
    files.restore()
  }
})

// A start turned off while a file is held keeps putting files in place for a moment (placeRest); a later start,
// in this worker or another Orca's, may copy all of them meanwhile. The earlier start's files are older, so once
// the later copy has started they no longer take the real names. Time stands still for the earlier start until
// the later one has copied (freezeClock), so it is still trying however long that takes, and only the later start's mark stops it.
// `later` runs once the earlier start is putting files in place, before the later one starts.
const overLaterCopy = async (later: () => unknown = () => {}) => {
  const names = await appNames()
  let thaw = () => {}
  const real = main.appFiles.rename
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let first = ''
  let held = 0
  const placed: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    const tag = /\.(\d+-[0-9a-f]+)\.part$/.exec(from)![1]
    first ||= tag
    if (tag === first) {
      held++
      if (held === 1 || !(await Promise.race([gate.then(() => true), sleep(0).then(() => false)]))) {
        throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
      }
    }
    await real(from, to)
    placed.push(`${tag === first ? 'old' : 'new'} ${basename(to)}`)
  }
  const logs: string[] = []
  const logged = { ...main, default: (given: any) => main.default({ ...given, log: (line: string) => void logs.push(line) }) }
  try {
    const worker = await mountWorker(logged, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => held > 0)
      await later()
      thaw = freezeClock()
    } finally {
      await worker.deactivate() // While copyApp waits to try again: the held file is tried again, PLACE_MS from now.
    }
    const second = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => placed.filter((step) => step.startsWith('new')).length === names.length)
      const tries = held
      release()
      await sleep(1500)
      assert.ok(tries > 1, String(tries)) // The earlier start was still trying when the later one had copied.
      assert.deepEqual(placed.filter((step) => step.startsWith('old')), [])
      assert.deepEqual(await leftovers(), [])
      assert.equal(logs.filter((line) => line.includes('a later start is putting its files')).length, 1, logs.join('\n'))
    } finally {
      await second.deactivate()
    }
  } finally {
    thaw()
    release()
    main.appFiles.rename = real
  }
}

test("a start turned off while a file is held puts nothing in place over a later start's copy", { timeout: 60000 }, () => overLaterCopy())

// On Windows a mark another process has open (an antivirus that has just seen it, say) can be neither written over nor
// removed (EPERM). Marks are only made new, so the later start's are left all the same; removing its own `.start` and
// the earlier start's marks, once its `.placing` is there, fails, and neither that nor anything else stops it, while the
// earlier start stops for it. (Before marks, copy.latest was written over by rename: that is no longer done.)
test("a later start's marks are left, and the earlier start stops for them, while the marks there can't be written over or removed", { timeout: 60000 }, async () => {
  let refused = 0
  await overLaterCopy(() => refuseFs(async (call, to) => {
    if (!startFile(to) || !(await exists(to))) return false
    if (call === 'rm') refused++
    return true
  }))
  assert.ok(refused > 0, 'no mark was to be removed')
})

// A later start leaves its mark, then fails before any of its files takes its real name (its copy fails here; turned off
// or ended does the same): nothing would put its files in place, so the earlier start, turned off while a file is held,
// still puts all of its own there. Time stands still for the earlier start, as in overLaterCopy.
test('a later start that fails before putting its files in place does not stop the earlier one', { timeout: 60000 }, async () => {
  const names = await appNames()
  let thaw = () => {}
  const real = { ...main.appFiles }
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let held = 0
  const placed: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    held++
    if (held === 1 || !(await Promise.race([gate.then(() => true), sleep(0).then(() => false)]))) {
      throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    }
    await real.rename(from, to)
    placed.push(basename(to))
  }
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => held > 0)
      thaw = freezeClock()
    } finally {
      await worker.deactivate() // While copyApp waits to try again: the held file is tried again until it is let go.
    }
    main.appFiles.cp = async () => {
      throw Object.assign(new Error('ENOENT: made up for the test'), { code: 'ENOENT' })
    }
    const second = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      assert.match(((await second.request('state')) as any).problem, /^ENOENT/)
    } finally {
      await second.deactivate()
    }
    const tries = held
    release()
    await until(() => placed.length === names.length)
    assert.ok(tries > 1, String(tries)) // The earlier start was still trying when the later one failed.
    assert.deepEqual(await leftovers(), [])
  } finally {
    thaw()
    release()
    Object.assign(main.appFiles, real)
  }
})

// A start still on, trying a held file again, when a later start (another Orca, say) copies too: once the later start is
// putting its files in place, the earlier one leaves out the rest of its own and goes on with the later start's. Its
// held file is let go only after the later start has finished, so time does not matter. With `fails`, the later start's
// copy fails before any file is in place, and the earlier one puts all of its own there.
const retryingUnderLater = async (fails: boolean) => {
  const names = await appNames()
  const real = { ...main.appFiles }
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let first = ''
  let held = 0
  const placed: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    const tag = /\.(\d+-[0-9a-f]+)\.part$/.exec(from)![1]
    first ||= tag
    if (tag === first && ++held === 1) {
      await gate
      throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    }
    await real.rename(from, to)
    placed.push(`${tag === first ? 'old' : 'new'} ${basename(to)}`)
  }
  const workers: any[] = []
  try {
    workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
    await until(() => held > 0)
    if (fails) {
      main.appFiles.cp = async () => {
        throw Object.assign(new Error('ENOENT: made up for the test'), { code: 'ENOENT' })
      }
    }
    workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
    if (fails) assert.match(((await workers[1].request('state')) as any).problem, /^ENOENT/)
    else await until(() => placed.filter((step) => step.startsWith('new')).length === names.length)
    main.appFiles.cp = real.cp
    release()
    assert.equal(((await workers[0].request('state')) as any).problem, '')
    assert.deepEqual(placed.filter((step) => step.startsWith('old')).length, fails ? names.length : 0, placed.join())
    assert.deepEqual(await leftovers(), [])
  } finally {
    release()
    Object.assign(main.appFiles, real)
    for (const worker of workers) await worker.deactivate()
  }
}

test("a start trying a held file again puts nothing in place over a later start's copy", { timeout: 60000 }, () => retryingUnderLater(false))

test('a start trying a held file again is not stopped by a later start that fails before putting its files in place', { timeout: 60000 }, () => retryingUnderLater(true))

// Start A tries a held file again while start B, later, is part way through putting its files in place (held at its
// second rename). A stops for B, and runs no Python in APP until B is done with its files: A's own `.placed` says that A
// has stopped, and no bridge call has started by then or while B is still held.
test('a start that stopped for a later one runs the popup only once that start has put its files in place', { timeout: 60000 }, async () => {
  const names = await appNames()
  const real = { ...main.appFiles }
  const spawn = childProcess.spawn
  let letA = () => {}
  let letB = () => {}
  const gateA = new Promise<void>((resolve) => (letA = resolve))
  const gateB = new Promise<void>((resolve) => (letB = resolve))
  undo.push(() => { letA(); letB() })
  let first = ''
  let aTries = 0
  let bTries = 0
  let bPlaced = 0
  const order: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    const tag = /\.(\d+-[0-9a-f]+)\.part$/.exec(from)![1]
    first ||= tag
    if (tag === first && ++aTries === 1) {
      await gateA
      throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    }
    if (tag !== first && ++bTries === 2) await gateB
    await real.rename(from, to)
    if (tag !== first) bPlaced++
  }
  const workers: any[] = []
  const start = async () => workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
  try {
    await start()
    await until(() => aTries > 0)
    await start()
    await until(() => bTries > 1)
    childProcess.spawn = ((command: any, args: any, ...rest: any[]) => {
      if (Array.isArray(args) && args.includes('plugin_bridge.py')) order.push(bPlaced === names.length ? 'bridge after B' : 'bridge before B')
      return (spawn as any)(command, args, ...rest)
    }) as any
    syncBuiltinESMExports()
    letA()
    await until(async () => order.length > 0 || await exists(join(app, `copy.${first}.placed`)))
    assert.deepEqual(order, [])
    letB()
    for (const worker of workers) assert.equal(((await worker.request('state')) as any).problem, '')
    assert.ok(order.length > 0 && !order.includes('bridge before B'), order.join())
  } finally {
    letA()
    letB()
    childProcess.spawn = spawn
    syncBuiltinESMExports()
    Object.assign(main.appFiles, real)
    for (const worker of workers) await worker.deactivate()
  }
})

// Another Orca's start (another process, still running: this test's parent stands for it) leaves its marks while an earlier
// start here, turned off, is still putting files in place: that start stops for it, and neither it nor a later start in
// this process removes the other process's marks. Time stands still for the earlier start, as in overLaterCopy.
test("another process's start stops an earlier start here, and its marks are left to it", { timeout: 60000 }, async () => {
  let thaw = () => {}
  const real = main.appFiles.rename
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let held = 0
  const placed: string[] = []
  main.appFiles.rename = async (from: string, to: string) => {
    held++
    if (held === 1 || !(await Promise.race([gate.then(() => true), sleep(0).then(() => false)]))) {
      throw Object.assign(new Error('EBUSY: made up for the test'), { code: 'EBUSY' })
    }
    await real(from, to)
    placed.push(basename(to))
  }
  const theirs = ['start', 'placing'].map((kind) => join(app, `copy.${process.ppid}-0a1b2c3d.${kind}`))
  undo.push(async () => {
    for (const file of theirs) await rm(file, { force: true })
  })
  try {
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => held > 0)
      thaw = freezeClock()
    } finally {
      await worker.deactivate()
    }
    await until(() => held > 1) // Trying the held file again after it was turned off (placeRest).
    for (const file of theirs) await writeFile(file, '') // Its start, then its files taking their real names.
    await until(async () => (await leftovers()).length === 0) // Stopped: its temporary files are gone.
    release()
    await sleep(500)
    assert.deepEqual(placed, [])
    thaw()
    main.appFiles.rename = real
    const later = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      assert.equal(((await later.request('state')) as any).problem, '')
    } finally {
      await later.deactivate()
    }
    for (const file of theirs) assert.equal(await exists(file), true, file)
  } finally {
    thaw()
    release()
    main.appFiles.rename = real
  }
})

// A file still held after the plugin is turned off stays old next to new ones until the next start: the log says so.
test('files a stopped copy could not put in place are logged', { timeout: 60000 }, async () => {
  const names = await appNames()
  const files = heldRename(Infinity)
  const logs: string[] = []
  try {
    const worker = await mountWorker({ ...main, default: (given: any) => main.default({ ...given, log: (line: string) => void logs.push(line) }) },
      { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      await until(() => files.tries.size > 0)
    } finally {
      await worker.deactivate()
    }
    await until(() => files.placed.length === names.length - 1)
    await until(() => logs.some((line) => line.includes('could not be put')))
    const held = [...files.tries.keys()][0]
    assert.deepEqual(logs.filter((line) => line.includes('could not be put') && line.includes(held)).length, 1, logs.join('\n'))
  } finally {
    files.restore()
  }
})

// A worker turned off, or another Orca, cleans up its temporary files while a new start copies to the same folder.
test("another start's cleanup leaves this start's temporary files alone", { timeout: 60000 }, async () => {
  const real = { ...main.appFiles }
  const release = { first: () => {}, second: () => {} }
  const gate = {
    first: new Promise<void>((resolve) => (release.first = resolve)),
    second: new Promise<void>((resolve) => (release.second = resolve))
  }
  let phase = 'first'
  let copies = 0
  let waiting = ''
  main.appFiles.cp = async (...args: any[]) => {
    if (phase === 'first' && ++copies === 2) {
      waiting = 'first'
      await gate.first // The first start has one file ready under its temporary name...
      throw Object.assign(new Error('ENOENT: made up for the test'), { code: 'ENOENT' }) // ...and removes it now.
    }
    return real.cp(...args)
  }
  let renames = 0
  main.appFiles.rename = async (...args: any[]) => {
    if (phase === 'second' && ++renames === 1) {
      waiting = 'second'
      await gate.second // Every file of the second start is ready under its temporary name.
    }
    return real.rename(...args)
  }
  const workers: any[] = []
  try {
    workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
    await until(() => waiting === 'first')
    phase = 'second'
    workers.push(await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) }))
    await until(() => waiting === 'second')
    release.first()
    assert.match(((await workers[0].request('state')) as any).problem, /^ENOENT/)
    release.second()
    assert.equal(((await workers[1].request('state')) as any).problem, '')
    assert.deepEqual(await leftovers(), [])
  } finally {
    release.first()
    release.second()
    Object.assign(main.appFiles, real)
    for (const worker of workers) await worker.deactivate()
  }
})

test('temporary files left by workers that no longer run are removed, not those of running ones', { timeout: 60000 }, async () => {
  await mkdir(app, { recursive: true })
  const name = (tag: string) => join(app, `ask_popup.py.${tag}.part`)
  const dead = name(`${endedPid}-0a1b2c3d`)
  const running = name(`${process.ppid}-0a1b2c3d`) // Another worker, still running.
  const mine = name(`${process.pid}-0a1b2c3d`) // An earlier start in this process: it removes its own.
  const fresh = join(app, 'ask_popup.py.part') // An earlier version's, maybe still copying.
  const old = join(app, 'plugin_bridge.py.part')
  for (const file of [dead, running, mine, fresh, old]) await writeFile(file, 'left')
  const hour = Date.now() / 1000 - 3600
  await utimes(old, hour, hour)
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.equal(await exists(dead), false)
    assert.equal(await exists(old), false)
    for (const file of [running, mine, fresh]) assert.equal(await exists(file), true, file)
  } finally {
    await worker.deactivate()
    for (const file of [dead, running, mine, fresh, old]) await rm(file, { force: true })
  }
})

// A start's mark stays while its process runs (an earlier start there may still be putting files in place), and only
// this process's newest start keeps one.
test('start marks of workers that no longer run are removed, and of this one only the newest stays', { timeout: 60000 }, async () => {
  await mkdir(app, { recursive: true })
  const dead = join(app, `copy.${endedPid}-0a1b2c3d.start`)
  const running = join(app, `copy.${process.ppid}-0a1b2c3d.start`) // Another worker, still running.
  for (const file of [dead, running]) await writeFile(file, '')
  // Each start's marks, by its token: a start that has put its files in place leaves its `.placing` and its `.placed`.
  const marks = async () => [...new Set((await readdir(app)).filter((name) => name.startsWith(`copy.${process.pid}-`)).map((name) => name.split('.')[1]))]
  try {
    for (let i = 0; i < 2; i++) {
      const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
      try {
        assert.equal(((await worker.request('state')) as any).problem, '')
      } finally {
        await worker.deactivate()
      }
      assert.equal((await marks()).length, 1, (await marks()).join())
    }
    assert.equal(await exists(dead), false)
    assert.equal(await exists(running), true)
  } finally {
    for (const file of [dead, running]) await rm(file, { force: true })
  }
})

// Turned off while the start still waited: nothing may run afterwards, so Orca's settings are never read.
test('turning the plugin off while the copy runs starts nothing after it', { timeout: 60000 }, async () => {
  const real = main.appFiles.cp
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let calls = 0
  main.appFiles.cp = async (...args: any[]) => {
    if (++calls === 1) await gate
    return real(...args)
  }
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    await until(() => calls > 0)
  } finally {
    await worker.deactivate()
  }
  release()
  await sleep(2000)
  main.appFiles.cp = real
  assert.deepEqual(host.callsOf('settings.get'), [])
  assert.deepEqual(host.callsOf('settings.set'), [])
  await checked(host)
})

// The popup files are put in place even so (see copyApp); what comes after them is not started.
test('turning the plugin off while the files are put in place starts nothing after it', { timeout: 60000 }, async () => {
  const real = main.appFiles.rename
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let calls = 0
  main.appFiles.rename = async (...args: any[]) => {
    if (++calls === 1) await gate
    return real(...args)
  }
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    await until(() => calls > 0)
  } finally {
    await worker.deactivate()
  }
  release()
  await until(() => calls > 1)
  main.appFiles.rename = real
  await checked(host)
  assert.deepEqual(await leftovers(), [])
})

// Turned off the moment the last file is in place: on Linux while the start removes the marks in live,
// elsewhere while bridge init runs, which writes the settings file again (so that is not checked there).
test('turning the plugin off right after the copy starts nothing after it', { timeout: 60000 }, async () => {
  const names = (await readdir(new URL('../popup', import.meta.url))).filter((name) =>
    !(name === '__pycache__' || name === 'wv2' || name === 'live' || name === 'history' || name.startsWith('test_')))
  const real = main.appFiles.rename
  let calls = 0
  let off = () => {}
  main.appFiles.rename = async (...args: any[]) => {
    await real(...args)
    if (++calls === names.length) setImmediate(off) // After activate's own check that follows the copy.
  }
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  let stopped = false
  off = () => void worker.deactivate().then(() => (stopped = true))
  try {
    await until(() => stopped)
  } finally {
    main.appFiles.rename = real
    await worker.deactivate()
  }
  assert.equal(calls, names.length)
  await checked(host, { marks: false, init: process.platform === 'linux' })
})

// The bridge actions the worker runs (plugin_bridge.py's argument), each told to `each` with its process as it starts.
const bridged = (each: (action: string, child: any) => void) => {
  const real = childProcess.spawn
  childProcess.spawn = ((command: string, args: string[] = [], ...rest: any[]) => {
    const child = (real as any)(command, args, ...rest)
    const at = args.indexOf('plugin_bridge.py')
    if (at >= 0) each(args[at + 1], child)
    return child
  }) as any
  syncBuiltinESMExports() // main.mjs imported spawn by name.
  return { restore: () => void (childProcess.spawn = real, syncBuiltinESMExports()) }
}
const ended = (child: any) => new Promise((done) => child.on('close', done).on('error', done))

// Turned off while bridge init runs: it writes the settings file from the old copy and returns them for Orca.
// Turned off as its process starts, and checked once it has ended: a change in the folder that a watcher
// heard could be an earlier one, told late (macOS).
test('turning the plugin off while bridge init runs starts nothing after it', { timeout: 60000 }, async () => {
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  let worker: any
  let init: Promise<unknown> | undefined
  const bridge = bridged((action, child) => {
    if (action !== 'init' || init) return
    init = ended(child)
    void worker?.deactivate()
  })
  try {
    worker = await mountWorker(main, { host })
    await assert.rejects(worker.request('state'), /turned off/) // Answered once the start has ended.
    await init
  } finally {
    bridge.restore()
    await worker?.deactivate()
  }
  assert.equal(await exists(local), true, 'bridge init did not run')
  await checked(host, { marks: false, init: false })
})

// Panel requests and Orca's settings changes wait for the start: turned off meanwhile, they do nothing afterwards.
test('requests that waited for the start do nothing once the plugin is turned off', { timeout: 60000 }, async () => {
  const real = main.appFiles.cp
  let release = () => {}
  const gate = new Promise<void>((resolve) => (release = resolve))
  undo.push(() => release())
  let calls = 0
  main.appFiles.cp = async (...args: any[]) => {
    if (++calls === 1) await gate
    return real(...args)
  }
  const off = join(app, 'ask_popup.off')
  await rm(off, { force: true })
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  let orca: any
  try {
    const worker = await mountWorker(withSettings(() => ({}), (it) => (orca = it)), { host })
    let asked: Promise<PromiseSettledResult<unknown>[]>
    try {
      await until(() => calls > 0)
      asked = Promise.allSettled(['state', 'form', 'install', 'opencode'].map((name) => worker.request(name, { on: false }))
        .concat(worker.request('pause', { paused: true }), worker.request('save', {})))
      await orca.settings.set('popupSeconds', 300) // Changed in Orca's settings: applied after the start.
      await sleep(400)
    } finally {
      await worker.deactivate()
    }
    const seen = host.calls.length
    release()
    const answers = await asked!
    await sleep(1000)
    assert.deepEqual(host.calls.slice(seen), [])
    assert.equal(await exists(off), false) // The switch was not applied.
    assert.deepEqual(answers.map((answer) => answer.status), Array(6).fill('rejected'))
  } finally {
    release()
    main.appFiles.cp = real
    await rm(off, { force: true })
  }
})

// Starts with no settings file, so that bridge init takes the old copy's (see the top of this file); then the
// second start, with Orca's settings as the first left them and one changed in Orca's settings since. `stop`
// turns the first start off: with `off`, from the worker it gives to start (withSettings) in place of main, or
// as the bridge action `at` starts. Each start is over once the bridge processes it ran have ended, so that
// none still writes the settings file when the next step reads or replaces it.
async function handOver(stop: (host: any, off: () => void) => { module?: any, at?: string }, test: (handed: any, host: any, first: any) => Promise<void>) {
  const running: Promise<unknown>[] = []
  let at: string | undefined
  let off = () => {}
  const bridge = bridged((action, child) => {
    running.push(ended(child))
    if (action === at) off()
  })
  const over = async () => {
    while (running.length) await Promise.all(running.splice(0))
  }
  const saved = await readFile(local).catch(() => null)
  try {
    await rm(local, { force: true })
    await rm(pending, { force: true })
    const first = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults })
    let worker: any
    off = () => void worker?.deactivate()
    const turn = stop(first, off)
    at = turn.at
    try {
      worker = await mountWorker(turn.module ?? main, { host: first })
      await assert.rejects(worker.request('state'), /turned off/) // Answered once the start has ended.
    } finally {
      await worker?.deactivate()
      await over()
    }
    const handed = JSON.parse(await readFile(pending, 'utf8'))
    assert.equal(handed.values.skipApps, 'Code.exe')
    assert.equal(handed.appsNoted, handed.before && true) // Said with what Orca had, when that was noted.
    const given = Object.fromEntries(first.callsOf('settings.set').map(({ key, value }: any) => [key, value]))
    const second = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults, ...given, skipApps: 'notepad.exe' } })
    let orca: any
    const again = await mountWorker(withSettings(() => ({}), (it) => (orca = it)), { host: second })
    try {
      assert.equal(((await again.request('state')) as any).problem, '')
      const now = await orca.settings.get()
      assert.equal(now.skipApps, 'notepad.exe') // Changed in Orca's settings: not overwritten...
      assert.deepEqual(JSON.parse(await readFile(local, 'utf8')).SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['notepad']) // ...and saved.
      for (const [key, value] of Object.entries(handed.values)) if (key !== 'skipApps') assert.deepEqual(now[key], value, key)
      assert.equal(await exists(pending), false)
      await test(handed, second, first)
    } finally {
      await again.deactivate()
      await over()
    }
  } finally {
    bridge.restore()
    await rm(pending, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}

test('settings turned off while Orca gets them reach Orca at the next start', { timeout: 60000 }, async () => {
  await handOver((_, off) => ({
    module: withSettings((settings) => ({
      set: async (...args: any[]) => {
        await settings.set(...args)
        off() // After the first value.
      }
    }))
  }), async (handed, host, first) => {
    assert.deepEqual(first.callsOf('settings.set').map(({ key }: any) => key), ['language']) // Nothing after it.
    assert.ok(!host.callsOf('settings.set').some(({ key }: any) => key === 'language')) // Orca has it already.
    assert.equal(handed.values.language, undefined) // Orca took it, so it is out of PENDING.
  })
})

test('settings turned off while bridge init runs reach Orca at the next start', { timeout: 60000 }, async () => {
  await handOver(() => ({ at: 'init' }), async (handed) => {
    assert.equal(handed.before, undefined) // Turned off before Orca's settings were read.
  })
})

// Turned off before Orca's settings were noted (while bridge init ran, or right after Orca's were read): the
// next start finds no `before`, while Orca gives its defaults for the values never saved.
test('settings handed over without what Orca had reach Orca although Orca gives its defaults', { timeout: 60000 }, async () => {
  const saved = await readFile(local).catch(() => null)
  await mkdir(app, { recursive: true })
  await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
  await writeFile(pending, JSON.stringify({ values: { language: 'ko', skipApps: 'Code.exe', focusApp: 'Terminal' }, from: 'old' }))
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults, focusApp: 'Code' } }) // Changed in Orca's settings.
  const worker = await mountWorker(main, { host })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [{ key: 'language', value: 'ko' }, { key: 'skipApps', value: 'Code.exe' }])
    const file = JSON.parse(await readFile(local, 'utf8'))
    assert.equal(file.LANGUAGE, 'ko')
    assert.deepEqual(file.SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['Code'])
    assert.equal(file.FOCUS_APP, 'Code') // Not overwritten, and saved.
    assert.equal(await exists(pending), false)
  } finally {
    await worker.deactivate()
    await rm(pending, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
})

// The starts in `steps`, one after the other, each over once the bridge processes it ran have ended (see
// handOver), with the local file and PENDING put back afterwards. `start` mounts the worker with Orca's
// settings at their defaults and gives its host, its log and the problem its start reported.
async function starts(steps: (start: () => Promise<{ host: any, logs: string[], problem: string }>) => Promise<void>) {
  const running: Promise<unknown>[] = []
  const bridge = bridged((_, child) => void running.push(ended(child)))
  const over = async () => {
    while (running.length) await Promise.all(running.splice(0))
  }
  const saved = await readFile(local).catch(() => null)
  try {
    await steps(async () => {
      const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults })
      const logs: string[] = []
      const worker = await mountWorker({ ...main, default: (given: any) => main.default({ ...given, log: (line: string) => void logs.push(line) }) }, { host })
      try {
        return { host, logs, problem: ((await worker.request('state')) as any).problem }
      } finally {
        await worker.deactivate()
        await over()
      }
    })
  } finally {
    bridge.restore()
    await over()
    await rm(pending, { recursive: true, force: true })
    await rm(stoodIn, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}
// What Orca was given, key by key.
const given = (host: any) => Object.fromEntries(host.callsOf('settings.set').map(({ key, value }: any) => [key, value]))

// bridge init on its own, as a start runs it: what is on disk when the worker ends as soon as init has
// answered, before it reads the answer (orca/testing's deactivate does not end the worker, so it is not used).
function initAlone() {
  const failed: string[] = []
  for (const [command, ...args] of main.pythonCandidates()) {
    const ran = childProcess.spawnSync(command, [...args, 'plugin_bridge.py', 'init'], { cwd: app, input: '{}', encoding: 'utf8' })
    if (!ran.error && ran.status === 0) return JSON.parse(ran.stdout) // Not started, or failed (too old, say): the next one.
    failed.push(`${command}: ${ran.error?.message ?? `exit ${ran.status}: ${ran.stderr.trim().split('\n').at(-1)}`}`)
  }
  throw new Error(`bridge init ran with no Python (${failed.join('; ')})`)
}

test('settings init took reach Orca although the worker ended as soon as init answered', { timeout: 60000 }, async () => {
  await starts(async (start) => {
    await start() // So that the app is there.
    await rm(local, { force: true })
    await rm(pending, { force: true })
    assert.equal(initAlone().values.skipApps, 'Code.exe')
    assert.equal(await exists(local), true, 'init saved the settings')
    const { host, problem } = await start()
    assert.equal(problem, '')
    assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
    assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, 'ko')
    assert.equal(await exists(pending), false)
  })
})

// A folder in PENDING's place: neither init's Python nor the worker can write the file.
test('settings init took reach Orca at the next start when PENDING could not be written', { timeout: 60000 }, async () => {
  await starts(async (start) => {
    await start() // So that the app is there.
    await rm(local, { force: true })
    await rm(pending, { force: true })
    await mkdir(pending)
    const first = await start()
    assert.notEqual(first.problem, '')
    assert.deepEqual(first.host.callsOf('settings.set'), [])
    await rm(pending, { recursive: true })
    const { host, problem } = await start()
    assert.equal(problem, '')
    assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
    assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, 'ko')
    assert.equal(await exists(pending), false)
  })
})

// A PENDING left empty or cut off while it was written: the local file still has what init took from the old copy.
for (const [what, text] of [['empty', ''], ['cut off', '{"values": {"language": "ko", "skipApps": "Co']]) {
  test(`a PENDING that is ${what} is named in the log and the start goes on with the settings init took`, { timeout: 60000 }, async () => {
    await starts(async (start) => {
      await start() // So that the app is there.
      await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
      await writeFile(pending, text)
      const { host, logs, problem } = await start()
      assert.equal(problem, '')
      assert.equal(logs.filter((line) => line.includes(pending)).length, 1, logs.join('\n'))
      assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
      assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, 'ko')
      assert.equal(await exists(pending), false)
    })
  })
}

// Orca's settings.set refuses a value that does not fit orca-plugin.json (too long, say) with `<key> <reason>`:
// `refuse`, given each key Orca is to get, stands for it, and may turn the plugin off with `off`. `settings` are what
// Orca has, before and at the start.
async function refused(refuse: (key: string, off: () => void) => void, test: (worker: any, host: any, logs: string[]) => Promise<void>, settings: object = defaults) {
  const saved = await readFile(local).catch(() => null)
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings })
  const logs: string[] = []
  let worker: any
  const module = {
    ...main,
    default: (given: any) => main.default({
      ...given,
      log: (line: string) => void logs.push(line),
      settings: {
        ...given.settings,
        set: async (key: string, value: unknown) => {
          refuse(key, () => void worker?.deactivate())
          return given.settings.set(key, value)
        }
      }
    })
  }
  const running: Promise<unknown>[] = []
  const bridge = bridged((_, child) => void running.push(ended(child)))
  try {
    await mkdir(app, { recursive: true })
    await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
    await writeFile(pending, JSON.stringify({ values: { language: 'ko', skipApps: 'Code.exe', focusApp: 'Terminal' }, from: 'old', before: settings }))
    worker = await mountWorker(module, { host })
    await test(worker, host, logs)
  } finally {
    await worker?.deactivate()
    bridge.restore()
    while (running.length) await Promise.all(running.splice(0)) // An apply still running would write the next test's local file.
    await rm(pending, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}

test('a handed-over setting Orca refuses is logged and holds back neither the others nor the start', { timeout: 60000 }, async () => {
  await refused((key) => {
    if (key === 'skipApps') throw Object.assign(new Error('skipApps is too long'), { code: 'invalid_params' })
  }, async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [{ key: 'language', value: 'ko' }, { key: 'focusApp', value: 'Terminal' }])
    assert.equal(logs.filter((line) => line.includes('skipApps') && line.includes('skipApps is too long')).length, 1, logs.join('\n'))
    assert.equal(await exists(pending), false)
    const file = JSON.parse(await readFile(local, 'utf8'))
    assert.deepEqual(file.SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['Notepad']) // What Orca kept.
    assert.equal(file.LANGUAGE, 'ko')
  }, { ...defaults, skipApps: 'Notepad.exe' })
})

test('a handed-over setting that failed because the plugin was turned off is given again', { timeout: 60000 }, async () => {
  await refused((key, off) => {
    if (key !== 'language') return
    off()
    throw new Error('the worker was stopped')
  }, async (worker, host, logs) => {
    await assert.rejects(worker.request('state'), /turned off/) // Answered once the start has ended.
    assert.deepEqual(host.callsOf('settings.set'), [])
    assert.deepEqual(logs.filter((line) => line.includes('was not taken')), [])
    assert.equal(JSON.parse(await readFile(pending, 'utf8')).values.language, 'ko')
  })
})

// Settings handed over from PENDING (`values` with `before`, as a start left them) to a worker made from `module`,
// with the local file there, so that init takes nothing. `test` gets the worker, its host and its log.
const handedOver = { values: { language: 'ko', skipApps: 'Code.exe', focusApp: 'Terminal' }, from: 'old', before: defaults }
async function handing(file: object | null, wrap: (given: any) => object, test: (worker: any, host: any, logs: string[]) => Promise<void>, settings: object = defaults, keepStoodIn = false) {
  const saved = await readFile(local).catch(() => null)
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings })
  const logs: string[] = []
  const running: Promise<unknown>[] = []
  const bridge = bridged((_, child) => void running.push(ended(child)))
  let worker: any
  try {
    await mkdir(app, { recursive: true })
    await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
    if (file) await writeFile(pending, JSON.stringify(file))
    worker = await mountWorker({ ...main, default: (given: any) => main.default({ ...given, log: (line: string) => void logs.push(line), ...wrap(given) }) }, { host })
    await test(worker, host, logs)
  } finally {
    await worker?.deactivate()
    bridge.restore()
    while (running.length) await Promise.all(running.splice(0))
    await rm(pending, { recursive: true, force: true })
    if (!keepStoodIn) await rm(stoodIn, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}

// Noted by this version (`appsNoted`), "orca.exe" was saved in Orca's settings, so "" now is a list the person emptied.
test('an app list emptied after this version noted it is not filled again by the hand-over', { timeout: 60000 }, async () => {
  await handing({ values: { skipApps: 'Code.exe' }, from: 'old', before: { ...defaults, skipApps: 'orca.exe' }, appsNoted: true }, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set').filter((c: any) => c.key === 'skipApps'), [])
    assert.deepEqual(JSON.parse(await readFile(local, 'utf8')).SKIP_FRONT, [])
    assert.equal(await exists(pending), false)
  }, { ...defaults, skipApps: '' })
})

// skipApps' default was "orca.exe" up to 1.0.6 and is "" now. A start of 1.0.6 that did not finish giving its settings
// leaves the app list to give: whichever of the two defaults Orca has, before and now, the list is the person's
// untouched one, so the local file's list reaches Orca and stays in the local file.
const appListGiven = async (host: any) => {
  assert.deepEqual(host.callsOf('settings.set').filter((c: any) => c.key === 'skipApps')[0], { key: 'skipApps', value: 'Code.exe' })
  assert.deepEqual(JSON.parse(await readFile(local, 'utf8')).SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['Code'])
  assert.equal(await exists(pending), false)
}
test('an app list noted as the old default "orca.exe" is given when Orca now has the new default', { timeout: 60000 }, async () => {
  await handing({ values: { skipApps: 'Code.exe' }, from: 'old', before: { ...defaults, skipApps: 'orca.exe' } }, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    await appListGiven(host)
  })
})
test('an app list with nothing noted is given when Orca has the old default "orca.exe"', { timeout: 60000 }, async () => {
  await handing({ values: { skipApps: 'Code.exe' }, from: 'old' }, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    await appListGiven(host)
  }, { ...defaults, skipApps: 'orca.exe' })
})
test('the local file standing in for a PENDING gives its app list when Orca has the old default "orca.exe"', { timeout: 60000 }, async () => {
  await mkdir(app, { recursive: true })
  await writeFile(pending, '') // Cut off: the local file stands in for it.
  await handing(null, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.equal(logs.filter((line) => line.includes(pending)).length, 1, logs.join('\n'))
    await appListGiven(host)
  }, { ...defaults, skipApps: 'orca.exe' })
})
test("an app list the person changed in Orca's settings is not overwritten by the old default's hand-over", { timeout: 60000 }, async () => {
  await handing({ values: { skipApps: 'Code.exe' }, from: 'old', before: { ...defaults, skipApps: 'orca.exe' } }, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set').filter((c: any) => c.key === 'skipApps'), [])
    assert.deepEqual(JSON.parse(await readFile(local, 'utf8')).SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['Notepad'])
    assert.equal(await exists(pending), false)
  }, { ...defaults, skipApps: 'Notepad.exe' })
})

// Changed in Orca's settings while the value before it was given: the start reads Orca's settings again for each value.
test("a setting changed in Orca's settings while another is handed over is not overwritten", { timeout: 60000 }, async () => {
  await handing(handedOver, (given) => ({
    settings: {
      ...given.settings,
      set: async (key: string, value: unknown) => {
        await given.settings.set(key, value)
        if (key === 'language') await given.settings.set('skipApps', 'notepad.exe') // The person, in Orca's settings.
      }
    }
  }), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set').slice(0, 3), [{ key: 'language', value: 'ko' }, { key: 'skipApps', value: 'notepad.exe' }, { key: 'focusApp', value: 'Terminal' }])
    assert.deepEqual(JSON.parse(await readFile(local, 'utf8')).SKIP_FRONT.map((name: string) => name.replace(/\.exe$/, '')), ['notepad'])
    assert.equal(await exists(pending), false)
  })
})

// Ended after Orca took a value and before PENDING was removed: the next start does not give that value again,
// though the person has since put it back to what Orca had before.
test('a handed-over setting Orca took is not given again at the next start', { timeout: 60000 }, async () => {
  let stop = () => {}
  await handing(handedOver, (given) => ({
    settings: {
      ...given.settings,
      set: async (key: string, value: unknown) => {
        await given.settings.set(key, value)
        if (key === 'language') stop() // Taken, then turned off.
      }
    }
  }), async (worker, host) => {
    stop = () => void worker.deactivate()
    await assert.rejects(worker.request('state'), /turned off/) // Answered once the start has ended.
    assert.deepEqual(host.callsOf('settings.set'), [{ key: 'language', value: 'ko' }])
    const left = JSON.parse(await readFile(pending, 'utf8'))
    assert.deepEqual(Object.keys(left.values), ['skipApps', 'focusApp'])
    assert.deepEqual(left.before, defaults)
    const second = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults }) // language is back at its default.
    const again = await mountWorker(main, { host: second })
    try {
      assert.equal(((await again.request('state')) as any).problem, '')
      assert.deepEqual(given(second), { skipApps: 'Code.exe', focusApp: 'Terminal' })
      assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, defaults.language)
      assert.equal(await exists(pending), false)
    } finally {
      await again.deactivate()
    }
  })
})

// A PENDING the system refuses to read (a folder in its place here, EACCES or EBUSY elsewhere) is not taken for
// no PENDING: it is named in the log, the local file stands for it, and it is kept, as whose it is is not known.
test('a PENDING that cannot be read is named in the log and kept, and the start goes on with the settings init took', { timeout: 60000 }, async () => {
  await mkdir(pending, { recursive: true })
  await handing(null, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.equal(logs.filter((line) => line.includes(pending)).length, 1, logs.join('\n'))
    assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
    assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, 'ko')
    assert.equal(await exists(pending), true)
  })
})

// Settled values (given, changed in Orca's settings, refused) leave PENDING one by one: ended before the end, the next
// start compares only those not settled yet, so it does not give again one the person has put back meanwhile.
test('handed-over settings changed in Orca or refused leave PENDING as each is settled', { timeout: 60000 }, async () => {
  let stop = () => {}
  const file = { values: { skipApps: 'Code.exe', focusApp: 'Terminal', language: 'ko' }, from: 'old', before: defaults }
  await handing(file, (given) => ({
    settings: {
      ...given.settings,
      set: async (key: string, value: unknown) => {
        if (key === 'skipApps') throw Object.assign(new Error('skipApps is too long'), { code: 'invalid_params' })
        await given.settings.set(key, value)
        if (key === 'language') stop() // The last one, then turned off before PENDING is removed.
      }
    }
  }), async (worker, host) => {
    stop = () => void worker.deactivate()
    await assert.rejects(worker.request('state'), /turned off/) // Answered once the start has ended.
    assert.deepEqual(host.callsOf('settings.set'), [{ key: 'language', value: 'ko' }])
    assert.deepEqual(JSON.parse(await readFile(pending, 'utf8')).values, {})
    const second = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults, language: 'ko' } }) // focusApp put back.
    const again = await mountWorker(main, { host: second })
    try {
      assert.equal(((await again.request('state')) as any).problem, '')
      assert.deepEqual(second.callsOf('settings.set'), [])
      assert.equal(await exists(pending), false)
    } finally {
      await again.deactivate()
    }
  }, { ...defaults, focusApp: 'Code' })
})

// A value Orca already has (taken by a start that ended before PENDING was written again, say) is not given again.
test('a handed-over setting Orca already has is not given again', { timeout: 60000 }, async () => {
  await handing({ values: { language: 'ko', skipApps: 'Code.exe', focusApp: defaults.focusApp }, from: 'old' }, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [{ key: 'skipApps', value: 'Code.exe' }])
    assert.equal(await exists(pending), false)
  }, { ...defaults, language: 'ko' })
})

// PENDING held (Windows) while the values are given: they still all reach Orca, and the log says so once, not for each.
test('a PENDING that cannot be written again while settings are given is logged once', { timeout: 60000 }, async () => {
  refuseFs((call, to) => call === 'rename' && to === pending)
  await handing(handedOver, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(given(host), handedOver.values)
    assert.equal(logs.filter((line) => line.includes('could not be written')).length, 1, logs.join('\n'))
    assert.equal(await exists(pending), false)
  })
})

// Orca's settings could not be read once, when the start first reads them: the start goes on, and the next start gives
// the values still in PENDING.
test("Orca's settings that could not be read once while settings are handed over do not stop the start", { timeout: 60000 }, async () => {
  let reads = 0
  await handing(handedOver, (given) => ({
    settings: {
      ...given.settings,
      get: async () => {
        if (++reads === 1) throw new Error('made up for the test')
        return given.settings.get()
      }
    }
  }), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [])
    assert.equal(logs.filter((line) => line.includes('made up for the test')).length, 1, logs.join('\n'))
    assert.deepEqual(JSON.parse(await readFile(pending, 'utf8')).values, handedOver.values)
    const second = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults })
    const again = await mountWorker(main, { host: second })
    try {
      assert.equal(((await again.request('state')) as any).problem, '')
      assert.deepEqual(given(second), handedOver.values)
      assert.equal(await exists(pending), false)
    } finally {
      await again.deactivate()
    }
  })
})

// PENDING held (Windows) when it is to be removed, after Orca has every value: the start does not fail, and as the values
// left PENDING one by one, the next start gives nothing again.
test('a PENDING that cannot be removed once Orca has its settings does not fail the start and gives nothing again', { timeout: 60000 }, async () => {
  const restore = refuseFs((call, to) => call === 'rm' && to === pending)
  await handing(handedOver, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(given(host), handedOver.values)
    assert.equal(logs.filter((line) => line.includes('could not be removed')).length, 1, logs.join('\n'))
    assert.deepEqual(JSON.parse(await readFile(pending, 'utf8')).values, {})
    restore()
    const second = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults }) // As if all were put back.
    const again = await mountWorker(main, { host: second })
    try {
      assert.equal(((await again.request('state')) as any).problem, '')
      assert.deepEqual(second.callsOf('settings.set'), [])
      assert.equal(await exists(pending), false)
    } finally {
      await again.deactivate()
    }
  })
})

// The system refuses to read PENDING (EACCES here; EBUSY on Windows while another process holds it), start after start.
// The local file stands in for it once; after that start the local file has Orca's values, so giving it again could only
// overwrite one the person put back to its default in Orca's settings meanwhile. What the PENDING holds still reaches Orca
// once it can be read.
test('a PENDING that cannot be read has the local file stand in for it once, not at every start', { timeout: 60000 }, async () => {
  const left = { values: { focusApp: 'Terminal' }, from: 'old', before: defaults, profile: process.env.ORCA_USER_DATA_PATH }
  const unread = async () => {
    await mkdir(app, { recursive: true })
    await writeFile(pending, JSON.stringify(left))
  }
  undo.push(() => rm(stoodIn, { force: true }))
  const restore = refuseFs((call, to) => call === 'readFile' && to === pending && 'EACCES')
  await unread()
  await handing(null, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
    assert.equal(logs.filter((line) => line.includes(pending)).length, 1, logs.join('\n'))
    assert.equal(logs.filter((line) => line.startsWith('settings taken')).length, 1, logs.join('\n'))
    assert.equal(await exists(pending), true)
  }, defaults, true)
  // Turned off, the language is put back to its default in Orca's settings; the local file still says ko.
  await unread()
  await handing(null, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [])
    assert.equal(logs.filter((line) => line.includes(pending)).length, 1, logs.join('\n'))
    assert.deepEqual(logs.filter((line) => line.startsWith('settings taken')), []) // Nothing was.
    assert.equal(JSON.parse(await readFile(local, 'utf8')).LANGUAGE, defaults.language)
    assert.equal(await exists(pending), true)
  }, { ...defaults, skipApps: 'Code.exe' }, true)
  restore()
  await handing(left, () => ({}), async (worker, host) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(given(host), left.values)
    assert.equal(await exists(pending), false)
    assert.equal(await exists(stoodIn), false)
  }, { ...defaults, skipApps: 'Code.exe' })
})

// The local file stands in for a PENDING that can't be used, broken (not JSON) or refused by the system (EACCES) start
// after start, and that start is cut short: Orca's settings can't be read once, the plugin is turned off right after the
// first value is given, or the process ends there (the call never returns, so the disk stays as it was at that moment).
// The next start gives what the first did not, whatever applySettings saved in the local file meanwhile, and the start
// after that gives nothing again, so a value put back to its default in Orca's settings since stays.
const standInCutShort = async (how: 'get' | 'off' | 'endget' | 'endset', kept: boolean) => {
  const saved = await readFile(local).catch(() => null)
  const hosts = [mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults } })]
  const got: Record<string, unknown> = {}
  const workers: any[] = []
  let restore = () => {}
  let reads = 0
  let sets = 0
  let reached = false
  const running: Promise<unknown>[] = []
  const bridge = bridged((_, child) => void running.push(ended(child)))
  try {
    await mkdir(app, { recursive: true })
    await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
    await writeFile(pending, kept ? JSON.stringify({ values: { focusApp: 'Terminal' }, from: 'old', before: defaults }) : '{"values": {"language":')
    if (kept) restore = refuseFs((call, to) => call === 'readFile' && to === pending && 'EACCES')
    const first = { ...main, default: (orca: any) => main.default({ ...orca, settings: {
      ...orca.settings,
      get: async () => {
        reads++
        if (how === 'get' && reads === 1) { reached = true; throw new Error('made up for the test') }
        if (how === 'endget') { reached = true; await new Promise(() => {}) }
        return orca.settings.get()
      },
      set: async (key: string, value: unknown) => {
        await orca.settings.set(key, value)
        if (++sets > 1) return
        if (how === 'off') { void workers[0].deactivate(); reached = true }
        if (how === 'endset') { reached = true; await new Promise(() => {}) }
      }
    } }) }
    workers.push(await mountWorker(first, { host: hosts[0] }))
    if (how === 'endget' || how === 'endset') await until(() => reached)
    else await workers[0].request('state').catch(() => {}) // Answered, or refused as turned off, once the start has ended.
    assert.ok(reached)
    Object.assign(got, given(hosts[0]))
    assert.notDeepEqual([got.language, got.skipApps], ['ko', 'Code.exe']) // Cut short before the local file was all given.
    hosts.push(mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults, ...got } }))
    workers.push(await mountWorker(main, { host: hosts[1] }))
    assert.equal(((await workers[1].request('state')) as any).problem, '')
    Object.assign(got, given(hosts[1]))
    assert.deepEqual([got.language, got.skipApps], ['ko', 'Code.exe'])
    await workers[1].deactivate()
    // The language is put back to its default in Orca's settings; the local file says ko again only once applySettings runs.
    await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
    hosts.push(mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { ...defaults, ...got, language: defaults.language } }))
    workers.push(await mountWorker(main, { host: hosts[2] }))
    assert.equal(((await workers[2].request('state')) as any).problem, '')
    assert.deepEqual(hosts[2].callsOf('settings.set'), [])
    assert.equal(await exists(pending), kept)
  } finally {
    for (const worker of workers) await worker.deactivate()
    restore()
    bridge.restore()
    while (running.length) await Promise.all(running.splice(0)) // An apply still running would write the next test's local file.
    await rm(pending, { force: true })
    await rm(stoodIn, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}
for (const how of ['get', 'off', 'endget', 'endset'] as const) {
  for (const kept of [false, true]) {
    const cut = { get: "Orca's settings can't be read once", off: 'turned off after one value', endget: 'the process ends while it reads Orca', endset: 'the process ends after one value' }[how]
    test(`a PENDING ${kept ? 'the system refuses to read' : 'that is broken'}: the next start gives the rest when the local file's stand-in is cut short (${cut}), and once only`, { timeout: 60000 }, () => standInCutShort(how, kept))
  }
}

// As above, with the system itself refusing to read the file (EACCES; EBUSY on Windows while another process holds it).
for (const code of ['EACCES', 'EBUSY']) {
  test(`a PENDING the system refuses to read (${code}) is named in the log and kept, and the start goes on`, { timeout: 60000 }, async () => {
    const read = fsp.readFile
    refuseFs((call, to) => call === 'readFile' && to === pending && code)
    await handing(handedOver, () => ({}), async (worker, host, logs) => {
      assert.equal(((await worker.request('state')) as any).problem, '')
      assert.equal(logs.filter((line) => line.includes(pending) && line.includes(code)).length, 1, logs.join('\n'))
      assert.deepEqual([given(host).language, given(host).skipApps], ['ko', 'Code.exe'])
      assert.deepEqual(JSON.parse(await read(pending, 'utf8')), handedOver) // Kept as it was.
    })
  })
}

// The local file stands in for a broken PENDING (not JSON), and the start is turned off right after the first value is
// given, so STOOD_IN keeps the rest. `next` then runs with what Orca has by then.
const standInLeft = async (next: (settings: object) => Promise<void>) => {
  const saved = await readFile(local).catch(() => null)
  const running: Promise<unknown>[] = []
  const bridge = bridged((_, child) => void running.push(ended(child)))
  try {
    await mkdir(app, { recursive: true })
    await writeFile(local, JSON.stringify({ LANGUAGE: 'ko', SKIP_FRONT: ['Code.exe'], BOARD_SYNC: true }))
    await writeFile(pending, '{"values": {"language":')
    const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: defaults })
    let worker: any
    worker = await mountWorker(withSettings((settings) => ({
      set: async (key: string, value: unknown) => { await settings.set(key, value); void worker.deactivate() }
    })), { host })
    await worker.request('state').catch(() => {}) // Refused as turned off, once the start has ended.
    assert.deepEqual([given(host).language, given(host).skipApps], ['ko', undefined])
    assert.equal(JSON.parse(await readFile(stoodIn, 'utf8')).values.skipApps, 'Code.exe') // Not given yet.
    await next({ ...defaults, ...given(host) })
  } finally {
    bridge.restore()
    while (running.length) await Promise.all(running.splice(0)) // An apply still running would write the next test's local file.
    await rm(pending, { force: true })
    await rm(stoodIn, { force: true })
    if (saved) await writeFile(local, saved)
    else await rm(local, { force: true })
  }
}
const startOnce = async (settings: object) => {
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings })
  const worker = await mountWorker(main, { host })
  try {
    assert.equal(((await worker.request('state')) as any).problem, '')
  } finally {
    await worker.deactivate()
  }
  return given(host)
}

// The system refuses once to read a STOOD_IN that still holds values (busy, say): that start gives nothing and keeps it,
// PENDING too, and the next start that can read it gives the rest.
for (const code of ['EBUSY', 'EPERM']) {
  test(`a STOOD_IN with values left that the system refuses to read once (${code}) is kept for the next start`, { timeout: 60000 }, () => standInLeft(async (settings) => {
    let refused = 0
    const restore = refuseFs((call, to) => call === 'readFile' && to === stoodIn && !refused++ && code)
    assert.deepEqual(await startOnce(settings), {})
    restore()
    assert.equal(refused > 0, true)
    assert.deepEqual([await exists(pending), await exists(stoodIn)], [true, true])
    assert.equal((await startOnce(settings)).skipApps, 'Code.exe')
    assert.deepEqual([await exists(pending), await exists(stoodIn)], [false, false])
  }))
}

// STOOD_IN and PENDING written again hold settings the person wrote (folder paths, say): readable by their owner only,
// as ask-popup.local.json is, whatever the umask.
const posix = { skip: process.platform === 'win32' && 'no modes on Windows', timeout: 60000 }
const modeOf = async (path: string) => ((await fsp.stat(path)).mode & 0o777).toString(8)
const umask = (mask: number) => {
  const was = process.umask(mask)
  undo.push(() => process.umask(was))
}
test('STOOD_IN is readable by its owner only', posix, () => {
  umask(0o022)
  return standInLeft(async () => assert.equal(await modeOf(stoodIn), '600'))
})
test('a PENDING written again is readable by its owner only', posix, async () => {
  umask(0o022)
  let worker: any
  await handing(handedOver, (orca) => ({ settings: { ...orca.settings,
    set: async (key: string, value: unknown) => { await orca.settings.set(key, value); void worker.deactivate() }
  } }), async (mounted) => {
    worker = mounted
    await worker.request('state').catch(() => {}) // Refused as turned off, once the start has ended.
    assert.equal('language' in JSON.parse(await readFile(pending, 'utf8')).values, false) // Written again by the worker.
    assert.equal(await modeOf(pending), '600')
  })
})

// APP is shared by every Orca profile: PENDING says which one it is for, from init's own write on, and another
// profile's worker neither gives it to its Orca nor removes it.
test('settings init took say which Orca profile they are for', { timeout: 60000 }, async () => {
  await starts(async (start) => {
    await start() // So that the app is there.
    await rm(local, { force: true })
    await rm(pending, { force: true })
    initAlone()
    assert.equal(JSON.parse(await readFile(pending, 'utf8')).profile, process.env.ORCA_USER_DATA_PATH)
  })
  await handOver((_, off) => ({
    module: withSettings((settings) => ({
      set: async (...args: any[]) => {
        await settings.set(...args)
        off() // After the first value, once the worker has written PENDING again with what Orca had.
      }
    }))
  }), async (handed) => {
    assert.deepEqual(handed.before, defaults)
    assert.equal(handed.profile, process.env.ORCA_USER_DATA_PATH)
  })
})

test("another Orca profile's PENDING is neither given nor removed", { timeout: 60000 }, async () => {
  const theirs = { ...handedOver, profile: join(dir, 'other-orca') }
  await handing(theirs, () => ({}), async (worker, host, logs) => {
    assert.equal(((await worker.request('state')) as any).problem, '')
    assert.deepEqual(host.callsOf('settings.set'), [])
    assert.equal(logs.filter((line) => line.includes(pending) && line.includes('other-orca')).length, 1, logs.join('\n'))
    assert.deepEqual(logs.filter((line) => line.includes(theirs.profile)), []) // Only the profile's folder name.
    assert.deepEqual(JSON.parse(await readFile(pending, 'utf8')), theirs)
  })
})

// Without ORCA_USER_DATA_PATH the worker belongs to Orca's default profile, whose PENDING says `profile: null`.
const withoutProfile = () => {
  const saved = process.env.ORCA_USER_DATA_PATH
  delete process.env.ORCA_USER_DATA_PATH
  const restore = () => void (process.env.ORCA_USER_DATA_PATH = saved)
  undo.push(restore)
  return restore
}
const leftAlone = (file: object) => async (worker: any, host: any) => {
  assert.equal(((await worker.request('state')) as any).problem, '')
  assert.deepEqual(host.callsOf('settings.set'), [])
  assert.deepEqual(JSON.parse(await readFile(pending, 'utf8')), file)
}
const taken = async (worker: any, host: any) => {
  assert.equal(((await worker.request('state')) as any).problem, '')
  assert.deepEqual(given(host), handedOver.values)
  assert.equal(await exists(pending), false)
}

test("Orca's default profile leaves another profile's PENDING, and another profile the default profile's", { timeout: 60000 }, async () => {
  const theirs = { ...handedOver, profile: join(dir, 'other-orca') }
  const restore = withoutProfile()
  try {
    await handing(theirs, () => ({}), leftAlone(theirs))
  } finally {
    restore()
  }
  const defaultOne = { ...handedOver, profile: null }
  await handing(defaultOne, () => ({}), leftAlone(defaultOne))
})

test('a PENDING written before profiles were noted is taken by any profile', { timeout: 60000 }, async () => {
  await handing(handedOver, () => ({}), taken)
  const restore = withoutProfile()
  try {
    await handing(handedOver, () => ({}), taken)
  } finally {
    restore()
  }
})

// A PENDING of the right JSON but another shape is taken as one that can't be read: the start goes on, the log names it,
// nothing in it reaches Orca, and the local file stands in for it as for a broken one, once, as it is then removed.
for (const [what, file] of [
  ['a profile that is a number', { values: { focusApp: 'Terminal' }, from: 'old', profile: 5 }],
  ['a profile that is an object', { values: { focusApp: 'Terminal' }, from: 'old', profile: {} }],
  ['values that are a string', { values: 'ko', from: 'old' }],
  ['values that are a list', { values: ['ko'], from: 'old' }],
  ['values that are a number', { values: 5, from: 'old' }]
] as const) {
  test(`a PENDING with ${what} does not fail the start and gives nothing of it`, { timeout: 60000 }, async () => {
    await handing(file, () => ({}), async (worker, host, logs) => {
      assert.equal(((await worker.request('state')) as any).problem, '')
      const got = given(host)
      assert.deepEqual([got.language, got.skipApps], ['ko', 'Code.exe']) // The local file's.
      assert.notEqual(got.focusApp, 'Terminal')
      assert.deepEqual(Object.keys(got).filter((key) => !(key in defaults)), [])
      assert.ok(logs.some((line) => line.includes(pending) && line.includes('shape')), logs.join('\n'))
      assert.equal(await exists(pending), false)
    })
  })
}

// Windows and macOS take a path in any case; a trailing separator names the same folder on every system.
test("this profile's PENDING is taken although its path is written with a trailing separator or in another case", { timeout: 60000 }, async () => {
  const written = process.env.ORCA_USER_DATA_PATH + sep
  const profile = process.platform === 'win32' || process.platform === 'darwin' ? written.toUpperCase() : written
  await handing({ ...handedOver, profile }, () => ({}), taken)
})

// Turned off when Orca's settings are read (applySettings) or when a bridge action starts: then none of the
// actions in `never` runs, and no watcher or timer is started. A popup entry whose process is gone makes
// refresh run the bridge's prune.
async function stopAt(when: { get?: boolean, action?: string }, never: string[]) {
  await rm(pending, { force: true })
  const live = join(app, 'live')
  await mkdir(live, { recursive: true })
  const dead = join(live, 'off-check.json')
  await writeFile(dead, JSON.stringify({ id: 'off-check', pid: endedPid, created: 1 }))
  let worker: any
  let stopped = false
  let after: string[] | null = null
  const off = () => {
    if (after) return
    after = []
    setImmediate(() => void worker.deactivate().then(() => (stopped = true)))
  }
  const bridge = bridged((action) => {
    after?.push(action)
    if (action === when.action) off()
  })
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const module = withSettings((settings) => ({
    get: async (...args: any[]) => {
      const found = await settings.get(...args)
      if (when.get) off()
      return found
    }
  }))
  const before = active()
  try {
    worker = await mountWorker(module, { host })
    await until(() => stopped)
    await sleep(2000)
    assert.deepEqual(after!.filter((action) => never.includes(action)), [], after!.join())
    assert.ok(active() <= before, 'a watcher or a timer was started')
  } finally {
    bridge.restore()
    await worker?.deactivate()
    await rm(dead, { force: true })
  }
}

test('turning the plugin off while the settings are applied reads no hooks after it', { timeout: 60000 }, async () => {
  await stopAt({ get: true }, ['hooks', 'prune'])
})

test('turning the plugin off while the hooks are read reads no popups after it', { timeout: 60000 }, async () => {
  await stopAt({ action: 'hooks' }, ['prune'])
})

test('turning the plugin off while the popups are read starts no watcher after it', { timeout: 60000 }, async () => {
  await stopAt({ action: 'prune' }, [])
})

// Turned off while a refresh reads the popups: it sends the panel nothing after that, though what it read changed.
test('turning the plugin off while the popups are read sends the panel nothing after it', { timeout: 60000 }, async () => {
  await rm(pending, { force: true })
  const live = join(app, 'live')
  const history = join(app, 'history')
  await mkdir(live, { recursive: true })
  await mkdir(history, { recursive: true })
  const posts: unknown[] = []
  let worker: any
  let stopped = false
  let after: unknown[] | null = null
  const bridge = bridged((action, child) => {
    if (action !== 'prune' || after) return
    after = []
    void worker.deactivate().then(() => ended(child)).then(() => (stopped = true))
  })
  const module = { ...main, default: (given: any) => main.default({ ...given, panels: { ...given.panels, post: (...args: unknown[]) => void (after ?? posts).push(args) } }) }
  const dead = join(live, 'post-check.json')
  const added = join(history, '99999999-post-check.json')
  try {
    worker = await mountWorker(module, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    assert.equal(((await worker.request('state')) as any).problem, '')
    await writeFile(added, JSON.stringify({ who: 'test', text: 'post check', created: 1 })) // A new popup in the history...
    await writeFile(dead, JSON.stringify({ id: 'post-check', pid: endedPid, created: 1 })) // ...and one whose hook is gone, for prune.
    await until(() => stopped)
    await sleep(1000)
    assert.ok(posts.length > 0, 'nothing was sent before')
    assert.deepEqual(after, [])
  } finally {
    bridge.restore()
    await worker?.deactivate()
    await rm(dead, { force: true })
    await rm(added, { force: true })
  }
})

test('turning the plugin off during the first beat starts nothing', { timeout: 60000 }, async () => {
  const copy = held(0)
  const checked = await nothingAfterOff()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  await worker.deactivate() // ready is still writing the first beat.
  await sleep(2000)
  copy.restore()
  assert.equal(copy.calls(), 0)
  assert.deepEqual(host.callsOf('settings.get'), [])
  await checked(host)
})

test('a file another process reads at the start is copied once it is let go', { ...windows, timeout: 60000 }, async () => {
  const first = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    assert.equal(((await first.request('state')) as any).problem, '')
  } finally {
    await first.deactivate()
  }
  // Python opens files without letting others delete them, so the copy can't replace this one for 1.5 seconds.
  const opened = join(dir, 'held.ready')
  const reader = spawn('python', ['-c', `import pathlib, sys, time
with open(sys.argv[1], 'rb'):
    pathlib.Path(sys.argv[2]).touch()
    time.sleep(1.5)`, join(app, 'plugin_bridge.py'), opened], { windowsHide: true })
  const ended = new Promise<number | null>((resolve, reject) => {
    reader.on('error', reject)
    reader.on('close', resolve)
  })
  try {
    await until(() => exists(opened))
    const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      assert.equal(((await worker.request('state')) as any).problem, '')
    } finally {
      await worker.deactivate()
    }
    assert.equal(await ended, 0)
  } finally {
    reader.kill()
    await ended.catch(() => {})
    await rm(opened, { force: true })
  }
})

test('the Linux panel warning follows how the last popup window went', { skip: process.platform !== 'linux' && 'Linux only', timeout: 30000 }, async () => {
  const display = process.env.DISPLAY
  const wayland = process.env.WAYLAND_DISPLAY
  const state = join(app, 'live', '.screen_state')
  let worker: any
  try {
    delete process.env.DISPLAY // Orca starts plugin workers without one; the hooks may still find a screen.
    delete process.env.WAYLAND_DISPLAY
    const bare = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    try {
      // No screen at all: the start says so, not "install XWayland".
      await until(async () => (((await bare.request('state')) as any).warning as string).includes('DISPLAY'))
    } finally {
      await bare.deactivate()
    }
    process.env.WAYLAND_DISPLAY = 'wayland-test'
    worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
    const warning = async () => ((await worker.request('state')) as any).warning as string
    await until(async () => (await warning()).includes('XWayland')) // Not known yet: the worker has no DISPLAY.
    assert.equal(await exists(state), false) // A plugin start forgets the last window.
    await writeFile(state, 'ok') // A GTK window showed.
    await until(async () => (await warning()) === '')
    await writeFile(state, 'display') // Then one found no screen at all.
    await until(async () => (await warning()).includes('DISPLAY'))
    await writeFile(state, 'xwayland')
    await until(async () => (await warning()).includes('XWayland'))
    // A popup open right now wins over what the file says (after a plugin start it is gone, or another window wrote last).
    const entry = join(app, 'live', 'screen_test.json')
    await writeFile(entry, JSON.stringify({ pid: process.pid, question: 'q' }))
    try {
      await until(async () => (await warning()) === '')
    } finally {
      await rm(entry, { force: true })
    }
  } finally {
    await worker?.deactivate()
    await rm(state, { force: true })
    if (display === undefined) delete process.env.DISPLAY
    else process.env.DISPLAY = display
    if (wayland === undefined) delete process.env.WAYLAND_DISPLAY
    else process.env.WAYLAND_DISPLAY = wayland
  }
})

test('unzip reads stored and deflated entries and skips the rest', { timeout: 20000 }, async () => {
  const zip = join(dir, 't.zip')
  const [python] = main.pythonCandidates()[0] // Ubuntu may have python3 only.
  const made = spawn(python, ['-c', `import zipfile, sys
with zipfile.ZipFile(sys.argv[1], 'w') as z:
    z.writestr('a/stored.dll', b'one' * 50, zipfile.ZIP_STORED)
    z.writestr('b/deflated.dll', b'two' * 500, zipfile.ZIP_DEFLATED)
    z.writestr('c/other.txt', b'x')`, zip], { windowsHide: true })
  await new Promise((done) => made.on('close', done))
  const files = main.unzip(await readFile(zip), ['a/stored.dll', 'b/deflated.dll'])
  assert.equal(files['a/stored.dll'].toString(), 'one'.repeat(50))
  assert.equal(files['b/deflated.dll'].toString(), 'two'.repeat(500))
  assert.equal(Object.keys(files).length, 2)
})

test('the panel is opened by the key in the plugin list', { ...windows, timeout: 60000 }, async () => {
  const cli = join(dir, 'fake-orca.cmd')
  const list = { ok: true, result: { plugins: [{ pluginKey: 'a.other', description: 'x.ask-popup' }, { pluginKey: 'local.ask-popup' }] } }
  await writeFile(join(dir, 'list.json'), JSON.stringify(list))
  await writeFile(cli, `@echo off\r\nif "%2"=="list" (type "%~dp0list.json") else (echo %* >>"%~dp0opened.txt")\r\n`)
  process.env.ORCA_CLI_COMMAND = cli
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  try {
    await worker.request('state')
    await worker.command('askPopup.show')
    await until(() => exists(join(dir, 'opened.txt')))
    assert.ok((await readFile(join(dir, 'opened.txt'), 'utf8')).includes('plugin open local.ask-popup --panel questions'))
  } finally {
    delete process.env.ORCA_CLI_COMMAND
    await worker.deactivate()
  }
})

// Orca starts workers in its install folder, where a bare `orca` is the app itself and not the CLI.
test('a click does not take the app in the working folder for the CLI', { ...windows, timeout: 60000 }, async () => {
  const bin = join(dir, 'bin')
  const install = join(dir, 'install')
  await mkdir(bin)
  await mkdir(install)
  const list = { ok: true, result: { plugins: [{ pluginKey: 'local.ask-popup' }] } }
  await writeFile(join(bin, 'list.json'), JSON.stringify(list))
  await writeFile(join(bin, 'orca.cmd'), `@echo off\r\nif "%2"=="list" (type "%~dp0list.json") else (echo %* >>"%~dp0opened.txt")\r\n`)
  await writeFile(join(install, 'orca.cmd'), `@echo off\r\necho Error: Cannot find module 'plugin' 1>&2\r\nexit /b 1\r\n`)
  const path = process.env.PATH
  const cwd = process.cwd()
  const cli = process.env.ORCA_CLI_COMMAND // Set when the tests run from an Orca chat.
  process.env.PATH = `${bin};${path}`
  delete process.env.ORCA_CLI_COMMAND
  process.chdir(install)
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    await worker.request('state')
    await worker.command('askPopup.show')
    assert.ok((await readFile(join(bin, 'opened.txt'), 'utf8')).includes('plugin open local.ask-popup --panel questions'))
  } finally {
    process.chdir(cwd)
    process.env.PATH = path
    if (cli) process.env.ORCA_CLI_COMMAND = cli
    await worker.deactivate()
  }
})

test('a panel that could not be opened fails the command with the reason', { ...windows, timeout: 60000 }, async () => {
  const cli = join(dir, 'broken-orca.cmd')
  await writeFile(cli, `@echo off\r\necho Error: Orca is not running 1>&2\r\necho     at a long stack 1>&2\r\nexit /b 1\r\n`)
  const before = process.env.ORCA_CLI_COMMAND
  process.env.ORCA_CLI_COMMAND = cli
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(main, { host })
  try {
    await worker.request('state')
    await assert.rejects(async () => worker.command('askPopup.show'), /Orca is not running/)
    assert.equal(host.callsOf('statusBar.update').length, 0)
  } finally {
    if (before) process.env.ORCA_CLI_COMMAND = before
    else delete process.env.ORCA_CLI_COMMAND
    await worker.deactivate()
  }
})

// Deactivating starts the short-lived removal watcher; it ends as soon as this folder is gone.
after(() => rm(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 200 }))

test('a popup picked in a list from before the worker started is found in the history file', { timeout: 60000 }, async () => {
  await withLocalSettings()
  const worker = await mountWorker(main, { host: mockHost({ capabilities: ['settings:own', 'agent:read'] }) })
  const history = join(app, 'history')
  const ids = ['1700000000000000001', '1700000000000000002']
  try {
    await worker.request('state')
    // Written after the list was read, so only the files have them. No Orca runs in the test's folder, so a group room can't be opened.
    const entry = { who: 'A', text: 'B?', created: Date.now() / 1000, cwd: '', terminal: '', draft: '' }
    await writeFile(join(history, `${ids[0]}.json`), JSON.stringify({ ...entry, chat: 'bot-group-member-1' }))
    const room: any = await worker.request('chat', { id: ids[0] })
    assert.equal(room.error, '')
    assert.ok(room.notice)
    await writeFile(join(history, `${ids[1]}.json`), JSON.stringify({ ...entry, chat: '' }))
    assert.match(((await worker.request('chat', { id: ids[1] })) as any).error, /Orca (chat|대화|채팅)/)
    for (const action of ['chat', 'draft']) {
      const gone: any = await worker.request(action, { id: '1700000000000000003' })
      assert.match(gone.error, /out of date|오래돼/)
    }
    assert.match(((await worker.request('chat', { id: '../ask-popup.local' })) as any).error, /out of date|오래돼/)
  } finally {
    for (const id of ids) await rm(join(history, `${id}.json`), { force: true })
    await worker.deactivate()
  }
})

test('the new version notice goes off and on with its setting, and a version seen in the settings is marked so', { ...windows, timeout: 60000 }, async () => {
  await withLocalSettings()
  await writeFile(join(dir, 'update.json'), JSON.stringify({ checkedAt: Date.now(), tag: 'v99.0.0' }))
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', paused: false } })
  let worker = await mountWorker(main, { host })
  const state = async () => (await worker.request('state')) as any
  try {
    assert.equal((await state()).update.version, '99.0.0')
    const { values }: any = await worker.request('form')
    assert.equal(values.updateNotice, true)
    await worker.request('save', { ...values, updateNotice: false })
    assert.equal(host.data().settings.updateNotice, false)
    assert.equal((await state()).update, null)
    await worker.request('save', { ...values, updateNotice: true })
    assert.equal((await state()).update.version, '99.0.0')
    assert.equal((await state()).update.seen, false)
    await worker.request('seeUpdate', { version: '99.0.0' })
    assert.equal((await state()).update.seen, true)
    assert.equal((await state()).update.version, '99.0.0', 'still in the settings')
    assert.equal(await readFile(join(dir, 'update-seen.txt'), 'utf8'), '99.0.0', 'kept for the next run')
    // A new run, where the seen version cannot be written: the dot still goes out.
    await worker.deactivate()
    await rm(join(dir, 'update-seen.txt'))
    await mkdir(join(dir, 'update-seen.txt'))
    worker = await mountWorker(main, { host })
    assert.equal((await state()).update.seen, false)
    await worker.request('seeUpdate', { version: '99.0.0' })
    assert.equal((await state()).update.seen, true)
  } finally {
    await rm(join(dir, 'update.json'), { force: true })
    await rm(join(dir, 'update-seen.txt'), { recursive: true, force: true })
    await worker.deactivate()
  }
})

test('the new version notice is asked after the start and told to the panel; an unreadable setting stops nothing', { timeout: 60000 }, async () => {
  await rm(join(dir, 'update.json'), { force: true })
  let asked = 0, broken = false, off = false
  const fetch = globalThis.fetch, realTimeout = globalThis.setTimeout, checks: (() => void)[] = []
  globalThis.fetch = (input: any, init?: any) => String(input).includes('api.github.com') ? (asked++, Promise.resolve(new Response('{"statusVersion":1,"repos":{"impinethanku/ask-me-for-orca":{"state":"listed","ref":"refs/tags/impinethanku/ask-me-for-orca/99.0.0"}}}'))) : fetch(input, init)
  globalThis.setTimeout = ((run: () => void, ms?: number, ...rest: any[]) => {
    if (ms === 30_000) checks.push(run)
    return realTimeout(run, ms, ...rest)
  }) as typeof setTimeout
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'] })
  const worker = await mountWorker(withSettings((settings) => ({
    get: async (...args: any[]) => {
      if (broken) throw new Error('made up for the test')
      const found = await settings.get(...args)
      return off ? { ...found, updateNotice: false } : found
    }
  })), { host })
  const state = async () => (await worker.request('state')) as any
  try {
    assert.equal((await state()).update, null)
    assert.equal(asked, 0)
    assert.equal(checks.length, 1)
    broken = true
    checks[0]!() // A rejection nobody catches would fail the test.
    await sleep(200)
    assert.equal((await state()).update, null)
    assert.equal(((await worker.request('form')) as any).values.updateNotice, true)
    broken = false
    checks[0]!()
    await until(async () => (await state()).update?.version === '99.0.0')
    assert.equal(asked, 1)
    off = true
    assert.equal((await state()).update, null)
  } finally {
    globalThis.fetch = fetch
    globalThis.setTimeout = realTimeout
    await rm(join(dir, 'update.json'), { force: true })
    await worker.deactivate()
  }
})

test('a start that fails says why in the chosen language, on macOS and Linux', { timeout: 60000 }, async () => {
  // Its own copy of the worker: this one has not found a Python yet.
  const fresh: typeof main = await import(`../worker/main.mjs?${'no-python'}`)
  const path = process.env.PATH
  undo.push(() => { process.env.PATH = path })
  for (const [platform, language, problem] of [
    ['darwin', 'ko', 'Python 3.9 이상을 찾지 못했습니다.'],
    ['linux', 'ko', 'Python 3.9 이상을 찾지 못했습니다.'],
    ['darwin', 'en', 'Python 3.9 or newer was not found.'],
    ['win32', 'en', 'Python 3.10 or newer was not found.'],
    ['freebsd', 'ko', '이 운영체제에서는 Ask Me를 쓸 수 없습니다.']
  ]) {
    Object.defineProperty(process, 'platform', { ...swapped.platform, value: platform })
    // No Python to be found: neither on PATH nor at /usr/bin/python3, as every spawn of it fails.
    childProcess.spawn = ((command: string, ...rest: any[]) =>
      (swapped.spawn as any)(/python|^py$/.test(command) ? 'no-such-python' : command, ...rest)) as typeof spawn
    syncBuiltinESMExports()
    const worker = await mountWorker(fresh, { host: mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language } }) })
    try {
      const s: any = await worker.request('state')
      assert.deepEqual([s.problem, s.language], [problem, language])
    } finally {
      await worker.deactivate()
    }
  }
})
