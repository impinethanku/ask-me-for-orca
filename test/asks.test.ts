import { mkdir, mkdtemp, rm, readFile } from 'node:fs/promises'
import { EventEmitter } from 'node:events'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { DatabaseSync } from 'node:sqlite'
import { assert, test } from 'orca/testing'

const { asker, chatQuestions, isAsking, questionsIn, orcaDataFolder }: any = await import('../worker/asks.mjs')

test('Orca data folder follows each platform and its overrides', () => {
  const env = { APPDATA: 'C:/roaming', XDG_CONFIG_HOME: '/tmp/config' }
  assert.equal(orcaDataFolder('win32', env, '/home/test'), join('C:/roaming', 'orca'))
  assert.equal(orcaDataFolder('darwin', env, '/Users/test'), join('/Users/test', 'Library', 'Application Support', 'orca'))
  assert.equal(orcaDataFolder('linux', env, '/home/test'), join('/tmp/config', 'orca'))
  assert.equal(orcaDataFolder('linux', {}, '/home/test'), join('/home/test', '.config', 'orca'))
  for (const platform of ['win32', 'darwin', 'linux']) {
    assert.equal(orcaDataFolder(platform, { ...env, ORCA_USER_DATA_PATH: '/tmp/orca-override' }), '/tmp/orca-override')
  }
})

function watcher(now = () => 1000) {
  const shown: any[] = [], closed: string[] = []
  const asks = asker({ open: async (q: any) => void shown.push(q), close: (id: string) => closed.push(id), skip: (a: string) => a === 'claude', now })
  return { asks, shown, closed }
}

test('every agent names its question tool and fields its own way', () => {
  for (const tool of ['request_user_input', 'request_user_input_async', 'ask_user', 'ask_user_question', 'AskUserQuestion', 'askQuestion', 'question', 'functions.request_user_input']) assert.ok(isAsking(tool), tool)
  for (const tool of ['Bash', 'Read', 'ask_expert', 'user_input', '', undefined]) assert.ok(!isAsking(tool), String(tool))
  const want = [{ question: 'Where?', header: '', multiSelect: false, options: [{ label: 'A', description: '' }, { label: 'B', description: '' }] }]
  assert.deepEqual(questionsIn({ question: 'Where?', choices: ['A', 'B'] }), want)
  assert.deepEqual(questionsIn({ questions: [{ id: '1', prompt: 'Where?', allowMultiple: false, options: [{ id: 'a', label: 'A' }, { id: 'b', label: 'B' }] }] }), want)
  assert.deepEqual(questionsIn('{"question":"Where?","options":["A","B"]}'), want)
  assert.deepEqual(questionsIn({ questions: [{ question: 'Which?', header: 'Pick', multiSelect: true }] }), [{ question: 'Which?', header: 'Pick', multiSelect: true, options: [] }])
  assert.equal(questionsIn({ header: 'Export', question: 'Questions\n\nExport\n\nWhere?' })[0].question, 'Where?')
  assert.equal(questionsIn({ question: 'Long text.\n\nWhere?' })[0].question, 'Long text.\n\nWhere?')
  for (const bad of [null, 'x', 3, {}, { questions: [null, {}] }]) assert.deepEqual(questionsIn(bad), [])
})

test('questions waiting in Orca chats are read, and nothing else', async () => {
  const dir = await mkdtemp(join(tmpdir(), 'ask-me-'))
  const reader = chatQuestions(join(dir, 'orca'))
  try {
    assert.deepEqual(await reader.read(), []) // No record yet.
    await mkdir(join(dir, 'orca'))
    const db = new DatabaseSync(join(dir, 'orca', 'agent-session-domain.db'))
    db.exec(`CREATE TABLE journal_chat_state (session_id TEXT, epoch TEXT, last_activity_at INTEGER);
      CREATE TABLE journal_items (session_id TEXT, epoch TEXT, item_id TEXT, hidden INTEGER, kind TEXT, lifecycle_state TEXT, payload_json TEXT);
      CREATE TABLE agent_session_records (session_id TEXT, record_json TEXT)`)
    const body = (state?: string) => JSON.stringify({ observedAt: 5, body: { kind: 'question', questions: [{ id: 'q', question: 'Where?', options: [{ id: 'a', label: 'A' }] }], ...(state ? { resolution: { state } } : {}) } })
    db.prepare('INSERT INTO journal_chat_state VALUES (?,?,?)').run('c1', 'e2', Date.now())
    db.prepare('INSERT INTO agent_session_records VALUES (?,?)').run('c1', JSON.stringify({ provider: 'codex', conversationName: 'Export', location: { workspaceId: 'r1::C:\\work\\app' } }))
    const add = db.prepare('INSERT INTO journal_items VALUES (?,?,?,?,?,?,?)')
    add.run('c1', 'e2', 'now', 0, 'question', 'pending', body())
    add.run('c1', 'e1', 'before-clear', 0, 'question', 'pending', body())
    add.run('c1', 'e2', 'hidden', 1, 'question', 'pending', body())
    add.run('c1', 'e2', 'answered', 0, 'question', 'completed', body('resolved'))
    add.run('c1', 'e2', 'approval', 0, 'approval', 'pending', body())
    const found = await reader.read()
    assert.equal(found.length, 1)
    const { session_id, ...rest } = found[0]
    assert.match(session_id, /^ask-[0-9a-f]{32}$/)
    assert.deepEqual(rest, { source: 'codex', agent: 'Codex', chat: 'c1', cwd: 'C:\\work\\app', who: '', title: 'Export', asked: 5, reply: false, questions: [{ question: 'Where?', header: '', multiSelect: false, options: [{ label: 'A', description: '' }] }] })
    db.exec('DROP TABLE agent_session_records')
    assert.equal(await reader.read(), null) // Another format: no popups, no crash.
    db.close()
  } finally {
    reader.close()
    await rm(dir, { recursive: true, force: true })
  }
})

test('a chat question opens once and closes when it is answered in the chat', () => {
  const { asks, shown, closed } = watcher(() => 1_000_000)
  const q = (id: string, patch = {}) => ({ session_id: id, source: 'codex', asked: 1_000_000, questions: [{ question: '?' }], ...patch })
  const all = [q('a'), q('old', { asked: 5 }), q('claude', { source: 'claude' }), q('empty', { questions: [] })]
  asks.chats(all); asks.chats(all)
  assert.deepEqual(shown.map((s) => s.session_id), ['a'])
  asks.chats(null) // The record could not be read this time.
  assert.deepEqual(closed, [])
  asks.chats([])
  assert.deepEqual(closed, ['a'])
})

test('a terminal question follows its tool call; async ones wait for the end of the turn', () => {
  const { asks, shown, closed } = watcher()
  const call = { agent: 'gemini', tool: 'ask_user', input: { question: 'Where?' }, terminalId: 't1', workspaceId: process.platform === 'win32' ? 'r1::C:\\work\\app' : 'r1::/work/app' }
  asks.tool({ ...call, agent: 'claude', tool: 'AskUserQuestion' }); asks.tool({ ...call, terminalId: undefined }); asks.tool({ ...call, tool: 'Bash' })
  assert.equal(shown.length, 0)
  asks.tool(call)
  assert.equal(shown[0].who, 'app'); assert.equal(shown[0].terminal, 't1'); assert.equal(shown[0].agent, 'Gemini')
  asks.toolEnded({ ...call, tool: 'Read' })
  assert.deepEqual(closed, [])
  asks.toolEnded(call)
  assert.deepEqual(closed, [shown[0].session_id])
  const later = { ...call, agent: 'codex', tool: 'request_user_input_async' }
  asks.tool(later); asks.toolEnded(later)
  assert.equal(closed.length, 1)
  asks.settled('t1'); asks.settled('t1')
  assert.equal(closed.length, 2)
})

test('overlapping terminal questions close only when their own call ends', () => {
  const { asks, shown, closed } = watcher()
  const first = { agent: 'codex', tool: 'ask_user', input: { question: 'First?' }, callId: 'one', terminalId: 't1' }
  const second = { ...first, input: { question: 'Second?' }, callId: 'two' }
  asks.tool(first)
  asks.tool(second)
  assert.deepEqual(shown.map((q) => q.questions[0].question), ['First?', 'Second?'])
  assert.deepEqual(closed, [])
  asks.toolEnded(first)
  assert.deepEqual(closed, [shown[0].session_id])
  asks.toolEnded(second)
  assert.deepEqual(closed, shown.map((q) => q.session_id))
})

test('a repeated before event does not reopen the same terminal question', () => {
  const { asks, shown, closed } = watcher()
  const call = { agent: 'codex', tool: 'ask_user', input: { question: 'Where?' }, callId: 'one', terminalId: 't1' }
  asks.tool(call)
  asks.tool(call)
  assert.equal(shown.length, 1)
  assert.deepEqual(closed, [])
  asks.settled('t1')
  assert.deepEqual(closed, [shown[0].session_id])
})

test('a chat question is displayed when its content arrives or its agent is enabled', () => {
  const shown: any[] = []
  let skipped = true
  const asks = asker({ open: async (q: any) => void shown.push(q), close: () => {}, skip: () => skipped, now: () => 1000 })
  const q = { session_id: 'one', source: 'opencode', asked: 1000, questions: [{ question: 'Where?' }] }
  asks.chats([q])
  skipped = false
  asks.chats([q])
  asks.chats([{ ...q, session_id: 'two', questions: [] }])
  asks.chats([{ ...q, session_id: 'two' }])
  assert.deepEqual(shown.map((item) => item.session_id), ['one', 'two'])
})

test('a chat question cancelled during preparation cannot launch late', async () => {
  let release!: () => void
  const gate = new Promise<void>((resolve) => { release = resolve })
  const launched: string[] = [], errors: string[] = []
  const asks = asker({
    open: async (q: any, stillWaiting: () => boolean) => {
      await gate
      if (stillWaiting()) launched.push(q.session_id)
    },
    close: () => {}, skip: () => false, now: () => 1000, log: (message: string) => errors.push(message)
  })
  asks.chats([{ session_id: 'one', source: 'codex', asked: 1000, questions: [{ question: '?' }] }])
  asks.chats([])
  release()
  await new Promise((resolve) => setImmediate(resolve))
  assert.deepEqual(errors, [])
  assert.deepEqual(launched, [])
})

test('OpenCode repeats neither active nor settled forms', async () => {
  const platform = Object.getOwnPropertyDescriptor(process, 'platform')!
  const previous = (globalThis as any).__askMeSpawn
  const calls: { mode: string, child: any }[] = [], replies: any[] = [], queue: any[] = [], warnings: any[] = []
  const warn = console.warn
  let refuse: any
  let pending: ((value: any) => void) | undefined
  const emit = async (value: any) => {
    if (pending) { const resolve = pending; pending = undefined; resolve({ value, done: false }) }
    else queue.push(value)
    await new Promise((resolve) => setImmediate(resolve))
  }
  const subscribe = ({ signal }: any) => {
    signal.addEventListener('abort', () => { if (pending) pending({ done: true }) })
    return {
      [Symbol.asyncIterator]() { return this },
      next() {
        if (queue.length) return Promise.resolve({ value: queue.shift(), done: false })
        return new Promise((resolve) => { pending = resolve })
      }
    }
  }
  const spawnPopup = (_python: string, args: string[]) => {
    const child: any = new EventEmitter()
    const stdout: any = new EventEmitter()
    stdout.setEncoding = () => stdout
    child.stdout = stdout
    child.stdin = { on() { return this }, end() {} }
    calls.push({ mode: args[1], child })
    return child
  }
  Object.defineProperty(process, 'platform', { ...platform, value: 'win32' })
  ;(globalThis as any).__askMeSpawn = spawnPopup
  let cleanup: (() => void) | undefined
  try {
    const source = await readFile(join(process.cwd(), 'popup', 'opencode-ask-me.js'), 'utf8')
    const fake = source.replace('import { spawn } from "node:child_process";', 'const spawn = globalThis.__askMeSpawn;')
    const plugin = (await import('data:text/javascript;base64,' + Buffer.from(fake).toString('base64'))).default
    cleanup = await plugin.setup({
      event: { subscribe },
      session: { form: { reply: async (answer: any) => { replies.push(answer); if (refuse) throw refuse } } },
      location: { directory: 'C:/isolated' }
    })
    const form = (id: string) => ({
      id, sessionID: 'session-1', title: 'Question', metadata: { kind: 'question' },
      fields: [{ key: 'reason', title: 'Why?', type: 'string', options: [] }]
    })
    const created = (id: string) => ({ type: 'form.created', data: { form: form(id) } })
    await emit(created('f1'))
    await emit(created('f1'))
    assert.equal(calls.filter((c) => c.mode === 'ask').length, 1)
    await emit({ type: 'form.cancelled', data: { id: 'f1' } })
    assert.equal(calls.filter((c) => c.mode === 'close').length, 1)
    await emit(created('f1'))
    assert.equal(calls.filter((c) => c.mode === 'ask').length, 1)
    await emit(created('f2'))
    const second = calls.filter((c) => c.mode === 'ask')[1].child
    second.stdout.emit('data', '{"answers":[["because"]]}')
    second.emit('close', 0)
    await new Promise((resolve) => setImmediate(resolve))
    assert.equal(replies.length, 1)
    await emit(created('f2'))
    await emit({ type: 'form.replied', data: { id: 'f2' } })
    await emit(created('f2'))
    assert.equal(calls.filter((c) => c.mode === 'ask').length, 2)
    // The chat answered first: OpenCode refuses the popup's answer, and only other errors are worth a warning.
    console.warn = (...words: any[]) => { warnings.push(words) }
    for (const [id, tag, warned] of [['f3', 'FormAlreadySettledError', 0], ['f4', 'FormInvalidAnswerError', 1]] as const) {
      refuse = Object.assign(new Error(id), { _tag: tag })
      await emit(created(id))
      const { child } = calls.filter((c) => c.mode === 'ask').at(-1)!
      child.stdout.emit('data', '{"answers":[["late"]]}')
      child.emit('close', 0)
      await new Promise((resolve) => setImmediate(resolve))
      assert.equal(warnings.length, warned)
    }
    assert.equal(replies.length, 3)
  } finally {
    console.warn = warn
    cleanup?.()
    Object.defineProperty(process, 'platform', platform)
    ;(globalThis as any).__askMeSpawn = previous
  }
})

test('OpenCode names the terminal tab it runs in only when it serves that one terminal', async () => {
  const platform = Object.getOwnPropertyDescriptor(process, 'platform')!
  const previous = (globalThis as any).__askMeSpawn
  const argv = [...process.argv], env = { tab: process.env.ORCA_TAB_ID, chat: process.env.ORCA_AGENT_SESSION_ID, handle: process.env.ORCA_TERMINAL_HANDLE }
  const inputs: any[] = []
  const spawnPopup = (_python: string, args: string[]) => {
    const child: any = new EventEmitter()
    const stdout: any = new EventEmitter()
    stdout.setEncoding = () => stdout
    child.stdout = stdout
    child.stdin = { on() { return this }, end(text: string) { if (args[1] === 'ask') inputs.push(JSON.parse(text)) } }
    return child
  }
  const asked = async (plugin: any) => {
    const queue: any[] = [{ type: 'form.created', data: { form: {
      id: 'f1', sessionID: 'session-1', title: 'Question', metadata: { kind: 'question' },
      fields: [{ key: 'reason', title: 'Why?', type: 'string', options: [] }]
    } } }]
    const subscribe = ({ signal }: any) => ({
      [Symbol.asyncIterator]() { return this },
      next() {
        if (queue.length) return Promise.resolve({ value: queue.shift(), done: false })
        return new Promise((resolve) => signal.addEventListener('abort', () => resolve({ done: true })))
      }
    })
    const cleanup = await plugin.setup({ event: { subscribe }, session: { form: { reply: async () => {} } }, location: { directory: 'C:/isolated' } })
    await new Promise((resolve) => setImmediate(resolve))
    cleanup?.()
    return inputs.at(-1)
  }
  Object.defineProperty(process, 'platform', { ...platform, value: 'win32' })
  ;(globalThis as any).__askMeSpawn = spawnPopup
  try {
    const source = await readFile(join(process.cwd(), 'popup', 'opencode-ask-me.js'), 'utf8')
    // Another text than the test above, so this import is not that module again with its spawn.
    const fake = source.replace('import { spawn } from "node:child_process";', 'const spawn = globalThis.__askMeSpawn; // tab')
    const plugin = (await import('data:text/javascript;base64,' + Buffer.from(fake).toString('base64'))).default
    process.env.ORCA_TAB_ID = 'tab-term-1'
    process.env.ORCA_TERMINAL_HANDLE = 'term_1'
    delete process.env.ORCA_AGENT_SESSION_ID
    const own = await asked(plugin)
    assert.equal(own.terminal, 'term_1') // Where "Answer in the app" and the panel's list go.
    process.env.ORCA_AGENT_SESSION_ID = 'chat-a' // With a chat id the handle isn't the chat's own place.
    assert.equal((await asked(plugin)).terminal, '')
    delete process.env.ORCA_AGENT_SESSION_ID
    assert.equal(own.tab, 'tab-term-1')
    assert.equal(own.chat, '')
    process.argv.push('serve') // A server can serve several terminals: its own tab is not the one that asked.
    const served = await asked(plugin)
    assert.equal(served.tab, '')
    assert.equal(served.terminal, '')
    assert.equal(served.chat, '')
    process.argv.push('--stdio') // Run for one terminal over stdio.
    assert.equal((await asked(plugin)).tab, 'tab-term-1')
  } finally {
    process.argv.splice(0, process.argv.length, ...argv)
    for (const [name, value] of [['ORCA_TAB_ID', env.tab], ['ORCA_AGENT_SESSION_ID', env.chat], ['ORCA_TERMINAL_HANDLE', env.handle]] as const) {
      if (value === undefined) delete process.env[name]
      else process.env[name] = value
    }
    Object.defineProperty(process, 'platform', platform)
    ;(globalThis as any).__askMeSpawn = previous
  }
})
