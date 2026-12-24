import { assert, mockHost, mountWorker, test } from 'orca/testing'

// `orca plugin test .` runs this with Orca's own test host, CI with scripts/orca_testing.mjs: both must pass.
const mount = async (host: any, extra: (orca: any) => void = () => {}) => {
  let orca: any
  let stopped = 0
  const worker: any = await mountWorker({ default: (o: any) => { orca = o; extra(o) }, deactivate: () => void stopped++ } as any, { host })
  return { orca, worker, stopped: () => stopped }
}
const own = (settings = {}) => mockHost({ capabilities: ['settings:own', 'agent:read'], settings })

test('settings are kept, announced and recorded', async () => {
  const host = own({ language: 'en' })
  const { orca, worker } = await mount(host)
  const seen: string[] = []
  orca.settings.onDidChange((e: any) => seen.push(e.key))
  assert.deepEqual(await orca.settings.get(), { language: 'en' })
  await orca.settings.set('paused', true)
  assert.deepEqual(await orca.settings.get(), { language: 'en', paused: true })
  assert.deepEqual(host.data().settings, { language: 'en', paused: true })
  assert.deepEqual(seen, ['paused'])
  assert.deepEqual(host.callsOf('settings.set'), [{ key: 'paused', value: true }])
  assert.deepEqual(worker.refusals, [])
  await worker.deactivate()
})

test('a setting that is not JSON and a missing capability are refused', async () => {
  const { orca, worker } = await mount(own())
  for (const wrong of [undefined, NaN, new Date(), () => {}]) {
    await assert.rejects(async () => orca.settings.set('popupSeconds', wrong), { code: 'invalid_params' })
  }
  assert.deepEqual(worker.refusals.map((r: any) => [r.method, r.code]), Array(4).fill(['settings.set', 'invalid_params']))
  await orca.settings.set('popupSeconds', { list: [1, 'a', null, false] })
  await worker.deactivate()
  const bare = await mount(mockHost({ capabilities: [] }))
  await assert.rejects(async () => bare.orca.settings.get(), { code: 'capability_denied' })
  assert.deepEqual(bare.worker.refusals.map((r: any) => r.code), ['capability_denied'])
  await bare.worker.deactivate()
})

test('requests and commands reach the worker until it stops', async () => {
  const { worker, stopped } = await mount(own(), (orca) => {
    orca.panels.handle('echo', (input: any) => input)
    orca.panels.handle('broken', () => { throw new Error('broken') })
    orca.commands.register('askPopup.show', () => 5)
  })
  assert.deepEqual(await worker.request('echo', { a: 1 }), { a: 1 })
  assert.equal(await worker.command('askPopup.show'), 5)
  await assert.rejects(async () => worker.request('broken'), /broken/)
  await assert.rejects(async () => worker.request('missing'), { code: 'unknown_method' })
  await assert.rejects(async () => worker.command('missing'), /registered no "missing"/)
  await worker.deactivate()
  await worker.deactivate()
  assert.equal(stopped(), 1)
  await assert.rejects(async () => worker.request('echo', 1), { code: 'unknown_method' })
})

test('unknown hooks, missing handlers and commands missing from orca-plugin.json are refused', async () => {
  await assert.rejects(mount(own(), (orca) => orca.hooks.on('not.a.hook', () => {})), /unknown hook/)
  await assert.rejects(mount(own(), (orca) => orca.panels.handle('state', undefined)), TypeError)
  await assert.rejects(mount(own(), (orca) => orca.hooks.on('agent.tool.before', undefined)), TypeError)
  await assert.rejects(mount(own(), (orca) => orca.commands.register('not.listed', () => {})), /undeclared command not\.listed/)
})
