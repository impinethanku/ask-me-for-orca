// The panel itself, with Orca's own runtime: `orca plugin test .` runs this. CI, which has no Orca, runs only *.test.ts.
import { assert, mockHost, mount, test } from 'orca/testing'
import * as panel from '../src/panel'
import type { Settings, State } from '../src/protocol'

const hooks = { count: 4, total: 4, others: [], error: '', settings: 'settings.json', canRestore: true, lastCall: Date.now(), opencode: { found: false, on: false, file: '' } }
const update = { version: '99.0.0', url: 'https://github.com/impinethanku/ask-me-for-orca/releases/tag/v99.0.0', page: 'https://orca.dev/plugins/impinethanku.ask-popup', seen: false }
const base: State = { language: 'en', paused: false, history: [], hooks, settingErrors: [], warning: '', problem: '' }
const values = { language: 'en', askMode: 'all', askKeywords: '', whileUsing: true, updateNotice: true, skipApps: '', skipFolders: '', popupSeconds: '0', awaySkipSeconds: '0', awayCloseSeconds: '0', focusApp: '', imageFolder: '' }
const seen: unknown[] = []
const host = (state: State) => mockHost({
  requests: {
    state: () => state,
    form: () => ({ values: values as unknown as Settings, apps: [], exe: '' }),
    seeUpdate: (input: unknown) => { seen.push(input); return null }
  }
})
const dot = (drawn: { findAll(query: { type: string }): unknown[] }) => drawn.findAll({ type: 'Image' }).length

test('a newer release not seen yet draws the dot, and a seen one does not', async () => {
  const drawn = await mount(panel, { host: host({ ...base, update }) })
  assert.equal(dot(drawn), 1)
  assert.equal(drawn.find({ type: 'Image' })?.props.src, 'media/update-dot-after.png')
  assert.equal(dot(await mount(panel, { host: host({ ...base, update: { ...update, seen: true } }) })), 0)
  assert.equal(dot(await mount(panel, { host: host(base) })), 0)
})

test('opening the settings counts the release as seen, only while the panel can be seen', async () => {
  seen.length = 0
  const drawn = await mount(panel, { host: host({ ...base, update }) })
  assert.equal(seen.length, 0)
  await drawn.setVisible(false)
  await drawn.press({ type: 'Button', text: 'Settings' })
  assert.equal(seen.length, 0)
  await drawn.setVisible(true)
  assert.deepEqual(seen.at(-1), { version: '99.0.0' })
})

test('a release that comes while the settings are open and hidden waits to be seen', async () => {
  seen.length = 0
  const drawn = await mount(panel, { host: host(base) })
  await drawn.press({ type: 'Button', text: 'Settings' })
  await drawn.setVisible(false)
  await drawn.post('state', { ...base, update })
  assert.equal(seen.length, 0)
  await drawn.setVisible(true)
  assert.deepEqual(seen.at(-1), { version: '99.0.0' })
})

test('a refused "seen" leaves the dot, raises no error, and the next drawing asks again', async () => {
  let asked = 0
  const unhandled: unknown[] = []
  const hear = (reason: unknown) => { unhandled.push(reason) }
  const on = (globalThis as any).process
  on.on('unhandledRejection', hear)
  const drawn = await mount(panel, { host: mockHost({ requests: {
    state: () => ({ ...base, update }),
    form: () => ({ values: values as unknown as Settings, apps: [], exe: '' }),
    seeUpdate: () => { asked++; throw new Error('refused') }
  } }) })
  await drawn.press({ type: 'Button', text: 'Settings' })
  await drawn.post('state', { ...base, update })
  await new Promise((done) => setTimeout(done, 20))
  on.off('unhandledRejection', hear)
  assert.ok(asked >= 2)
  assert.deepEqual(unhandled, [])
  assert.deepEqual(drawn.errors, [])
})

test('the notes of a newer release are an underlined link to its page on GitHub', async () => {
  const drawn = await mount(panel, { host: host({ ...base, update }) })
  await drawn.press({ type: 'Button', text: 'Settings' })
  assert.equal(drawn.find({ type: 'Markdown' })?.props.content, `[What’s new](${update.url})`)
})
