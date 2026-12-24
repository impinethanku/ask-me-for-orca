// `orca/testing` for CI. The real one ships inside the Orca app, and the npm package named `orca` is something else.
//   node --import ./scripts/orca_testing.mjs --test "test/*.test.ts"
// It covers only what the tests in test/ use. test/host.test.ts holds the answers both must give:
// run it with `orca plugin test .` as well after changing this file.
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'
import { isDeepStrictEqual } from 'node:util'

export { default as assert } from 'node:assert/strict'
export { test } from 'node:test'

registerHooks({
  resolve: (name, context, next) => (name === 'orca/testing' ? { url: import.meta.url, shortCircuit: true } : next(name, context))
})

const { contributes } = JSON.parse(readFileSync(new URL('../orca-plugin.json', import.meta.url), 'utf8'))
const failure = (code, message) => Object.assign(new Error(message), { code })
const isJson = (value) => {
  try {
    return isDeepStrictEqual(JSON.parse(JSON.stringify(value)), value) // Not NaN, a Date or an undefined field.
  } catch {
    return false
  }
}

export function mockHost({ capabilities = [], settings = {} } = {}) {
  const calls = []
  const refusals = []
  const listeners = new Set()
  const saved = { ...settings }
  const refuse = (method, code, message) => {
    refusals.push({ method, code, message })
    throw failure(code, message)
  }
  const call = (method, params) => {
    calls.push(params === undefined ? { method } : { method, params })
    if (!capabilities.includes('settings:own')) refuse(method, 'capability_denied', `${method} needs the settings:own capability`)
  }
  return {
    calls,
    refusals,
    callsOf: (method) => calls.filter((c) => c.method === method).map((c) => c.params),
    // As Orca's own: what the plugin's settings hold now, read without a call.
    data: () => ({ storage: {}, settings: structuredClone(saved), secrets: {} }),
    settings: {
      async get() {
        call('settings.get')
        return structuredClone(saved)
      },
      async set(key, value) {
        call('settings.set', { key, value })
        if (!isJson(value)) refuse('settings.set', 'invalid_params', 'Invalid input')
        saved[key] = structuredClone(value)
        for (const listener of listeners) listener({ key })
      },
      onDidChange(listener) {
        listeners.add(listener)
        return { dispose: () => listeners.delete(listener) }
      }
    },
    forget: () => listeners.clear()
  }
}

export async function mountWorker(module, { host = mockHost() } = {}) {
  if (typeof module.default !== 'function') throw new TypeError('mountWorker: the module has no default-exported activate(orca) function')
  const handlers = new Map()
  const commands = new Map()
  const mustRun = (where, run) => {
    if (typeof run !== 'function') throw new TypeError(`${where}: the handler is not a function`)
  }
  const into = (where, map) => (name, run) => {
    mustRun(where, run)
    map.set(name, run)
    return { dispose: () => map.delete(name) }
  }
  // Hooks and events are only checked by name here: the tests call asks.mjs directly for what they do.
  // Orca knows its own hook names; here the ones in orca-plugin.json stand for them.
  const known = (where, names) => (name, run) => {
    if (!names.includes(name)) throw new TypeError(`${where}: unknown hook or event ${name}`)
    mustRun(where, run)
    return { dispose() {} }
  }
  await module.default({
    log: (line) => console.error(`[worker] ${line}`), // The reason behind a test that only says "timed out".
    settings: host.settings,
    panels: { handle: into('orca.panels.handle', handlers), post() {} },
    commands: { register: into('orca.commands.register', commands) },
    hooks: { on: known('orca.hooks.on', contributes.hooks.map((h) => h.event)) },
    events: { on: known('orca.events.on', contributes.events.map((e) => e.on)) }
  })
  const extra = [...commands.keys()].find((id) => !contributes.commands.some((c) => c.id === id))
  if (extra) throw new Error(`registered undeclared command ${extra}: list it in contributes.commands`)
  let mounted = true
  return {
    refusals: host.refusals,
    async request(name, input) {
      if (!handlers.has(name)) throw failure('unknown_method', `no panel handler named ${name}`)
      return handlers.get(name)(input)
    },
    async command(id) {
      if (!commands.has(id)) throw new Error(`command: the worker registered no "${id}"`)
      return commands.get(id)()
    },
    async deactivate() {
      if (!mounted) return
      mounted = false
      host.forget()
      handlers.clear()
      commands.clear()
      await module.deactivate?.()
    }
  }
}
