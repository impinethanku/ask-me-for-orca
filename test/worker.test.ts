import { mkdtemp, readFile, writeFile, mkdir, rm, access } from 'node:fs/promises'
import { spawn } from 'node:child_process'
import { homedir } from 'node:os'
import { after } from 'node:test'
import { join } from 'node:path'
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

const main = await import('../worker/main.mjs')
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
    const p = spawn('python', ['-c', HOOK, mode, front], { cwd: app, windowsHide: true, timeout: 20000, env: { ...process.env, ORCA_AGENT_SESSION_ID: '' } })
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
    await writeFile(join(live, 'x.json'), JSON.stringify({ ...entry, pid: 999999 }))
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
  await write('dead', 999999)
  await write('live', process.pid)
  await write('reopened', 999999)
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
  await writeFile(join(live, `${id}.json`), JSON.stringify({ id, pid: 999999, created: 1 }))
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

test('Orca saved in the app list is taken out of Orca\'s own setting, once', { timeout: 60000 }, async () => {
  await withLocalSettings()
  const host = mockHost({ capabilities: ['settings:own', 'agent:read'], settings: { language: 'en', skipApps: 'orca.exe\nCode.exe', orcaOtherChats: false } })
  const worker = await mountWorker(main, { host })
  try {
    await worker.request('state')
    const code = process.platform === 'win32' ? 'Code.exe' : 'Code'
    await until(() => host.callsOf('settings.set').some((c: any) => JSON.stringify(c).includes('skipApps')))
    await settled(worker, host, writeOf(host, 'skipApps')) // The write echoes back after 300 ms: it must not be written again.
    const written = host.callsOf('settings.set').map((c: any) => JSON.stringify(c)).filter((c: string) => c.includes('skipApps'))
    assert.equal(written.length, 1, written.join())
    assert.ok(written[0].includes(JSON.stringify(code)) && !/orca/i.test(written[0]), written[0])
    const { values }: any = await worker.request('form')
    assert.deepEqual([values.skipApps, values.orcaOtherChats], [code, false]) // The switch keeps what was saved.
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
