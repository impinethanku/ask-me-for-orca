// `orca/testing` for CI. The real one ships inside the Orca app, and the npm package named `orca` is something else.
//   node --import ./scripts/orca_testing.mjs --test "test/*.test.ts"
// It covers only what test/worker.test.ts and test/asks.test.ts use. test/host.test.ts passes with
// `orca plugin test .` too, so it shows when this file and Orca answer differently.
import { readFileSync } from 'node:fs'
import { registerHooks } from 'node:module'

export { default as assert } from 'node:assert/strict'
export { test } from 'node:test'

registerHooks({
  resolve: (name, context, next) => (name === 'orca/testing' ? { url: import.meta.url, shortCircuit: true } : next(name, context))
})

const { contributes } = JSON.parse(readFileSync(new URL('../orca-plugin.json', import.meta.url), 'utf8'))
const failure = (code, message) => Object.assign(new Error(message), { code })
const isJson = (value) => {
  try {
    return JSON.stringify(value) !== undefined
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
  const into = (map) => (name, run) => {
    map.set(name, run)
    return { dispose: () => map.delete(name) }
  }
  // Hooks and events are only checked by name here: the tests call asks.mjs directly for what they do.
  const known = (kind, names) => (name) => {
    if (!names.includes(name)) throw new TypeError(`orca.${kind}.on: ${name} is not in orca-plugin.json`)
    return { dispose() {} }
  }
  await module.default({
    log() {},
    settings: host.settings,
    panels: { handle: into(handlers), post() {} },
    commands: { register: into(commands) },
    hooks: { on: known('hooks', contributes.hooks.map((h) => h.event)) },
    events: { on: known('events', contributes.events.map((e) => e.on)) }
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
