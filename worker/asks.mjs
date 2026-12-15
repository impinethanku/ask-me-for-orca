/**
 * Questions from agents other than Claude Code, which has hooks of its own.
 * In Orca's chats they are read from Orca's record of the chat; in terminals they come as tool calls.
 */
import { createHash } from 'node:crypto'
import { existsSync, statSync } from 'node:fs'
import { homedir } from 'node:os'
import { basename, join } from 'node:path'

const DAY = 86400_000
const FRESH = 60_000 // A question that waited before the plugin started is not news.
export const NAMES = {
  codex: 'Codex', opencode: 'OpenCode', opencode2: 'OpenCode', gemini: 'Gemini', copilot: 'Copilot', grok: 'Grok',
  cursor: 'Cursor', pi: 'Pi', amp: 'Amp', droid: 'Droid', qwen: 'Qwen Code', devin: 'Devin'
}
const nameOf = (agent) => NAMES[agent] ?? String(agent ?? '').replace(/^./, (c) => c.toUpperCase())
const idOf = (...parts) => `ask-${createHash('sha256').update(parts.join('\0')).digest('hex').slice(0, 32)}`
const text = (value) => (typeof value === 'string' ? value.trim() : '')

/** One question as the popup takes it. Agents name the same fields differently. */
function question(q) {
  const asked = text(q?.question) || text(q?.prompt) || text(q?.text) || text(q?.message)
  if (!asked) return null
  const options = [q.options, q.choices].find(Array.isArray) ?? []
  const header = text(q.header) || (text(q.title) === asked ? '' : text(q.title))
  // Orca's record puts the form's title and the header above the question itself.
  const parts = asked.split(/\n{2,}/)
  while (parts.length > 1 && (parts[0] === header || /^questions?$/i.test(parts[0]))) parts.shift()
  return {
    question: parts.join('\n\n'),
    header,
    multiSelect: !!(q.multiSelect ?? q.multiple ?? q.allowMultiple ?? q.allow_multiple),
    options: options
      .map((o) => (typeof o === 'string' ? { label: o, description: '' } : { label: text(o?.label) || text(o?.value) || text(o?.title), description: text(o?.description) }))
      .filter((o) => o.label)
  }
}
export function questionsIn(input) {
  let given = input
  if (typeof given === 'string') try { given = JSON.parse(given) } catch { return [] }
  if (!given || typeof given !== 'object') return []
  return (Array.isArray(given.questions) ? given.questions : [given]).map(question).filter(Boolean)
}

/** request_user_input, ask_user, ask_user_question, AskUserQuestion, ask_question, question */
const ASKING = /^(request_?user_?input(_?async)?|ask_?user(_?questions?)?|ask_?questions?|question)$/i
export const isAsking = (tool) => ASKING.test(text(tool).split(/[./:]/).pop())

const QUERY = `SELECT j.session_id chat, j.item_id item, j.payload_json payload, r.record_json record
  FROM journal_chat_state s
  CROSS JOIN journal_items j ON j.session_id = s.session_id AND j.epoch = s.epoch
  CROSS JOIN agent_session_records r ON r.session_id = s.session_id
  WHERE s.epoch IS NOT NULL AND s.last_activity_at > ? AND j.hidden = 0 AND j.kind = 'question' AND j.lifecycle_state = 'pending'`

/** Orca stores chats in the user's platform configuration folder. */
export function orcaDataFolder(platform = process.platform, env = process.env, home = homedir()) {
  if (env.ORCA_USER_DATA_PATH) return env.ORCA_USER_DATA_PATH
  if (platform === 'darwin') return join(home, 'Library', 'Application Support', 'orca')
  if (platform === 'linux') return join(env.XDG_CONFIG_HOME || join(home, '.config'), 'orca')
  return join(env.APPDATA ?? join(home, 'AppData', 'Roaming'), 'orca')
}

/** Questions now waiting in Orca's chats. Only reads; null when the record can't be read this time. */
export function chatQuestions(folder = orcaDataFolder()) {
  const path = join(folder, 'agent-session-domain.db')
  let db, inode
  const close = () => { db?.close(); db = undefined }
  return {
    close,
    async read() {
      if (!existsSync(path)) return []
      const { DatabaseSync } = await import('node:sqlite')
      try {
        const now = statSync(path).ino
        if (db && now !== inode) close() // Orca made the file anew.
        db ??= new DatabaseSync(path, { readOnly: true, timeout: 250 })
        inode = now
        return db.prepare(QUERY).all(Date.now() - DAY).flatMap((row) => {
          const { body, observedAt } = JSON.parse(row.payload), record = JSON.parse(row.record)
          if (body?.resolution && body.resolution.state !== 'pending') return []
          const cwd = text(record.location?.workspaceId).split('::')[1] ?? ''
          return [{
            session_id: idOf(row.chat, row.item), source: record.provider, agent: nameOf(record.provider), chat: row.chat, cwd,
            who: '', title: text(record.conversationName), asked: observedAt, reply: false, questions: questionsIn(body)
          }]
        })
      } catch {
        close() // Orca is writing, or has changed the format: the next read tries again.
        return null
      }
    }
  }
}

/**
 * Opens a popup for each new question and closes it once the question is gone.
 * open(question) resolves when the popup is done, close(id) closes it. skip(agent): has its own way to popups.
 */
export function asker({ open, close, skip, log = () => {}, now = Date.now }) {
  const start = now(), seen = new Set(), chats = new Set(), terminals = new Map(), active = new Map()
  const show = (q) => {
    const token = {}
    active.set(q.session_id, token)
    void open(q, () => active.get(q.session_id) === token).catch((error) => log(`popup: ${error.message}`))
  }
  const hide = (id) => { active.delete(id); close(id) }
  return {
    chats(found) {
      if (!found) return
      const waiting = new Set(found.map((q) => q.session_id))
      for (const id of chats) if (!waiting.has(id)) { chats.delete(id); hide(id) }
      for (const id of seen) if (!waiting.has(id)) seen.delete(id)
      for (const q of found) {
        if (seen.has(q.session_id)) continue
        if (skip(q.source) || !q.questions.length || q.asked < start - FRESH) continue
        seen.add(q.session_id)
        chats.add(q.session_id)
        show(q)
      }
    },
    tool({ agent, tool, input, callId, terminalId, workspaceId }) {
      if (!terminalId || skip(agent) || !isAsking(tool)) return
      const questions = questionsIn(input)
      if (!questions.length) return
      if (!callId) this.settled(terminalId) // Without a call ID, only one question can be tracked.
      const calls = terminals.get(terminalId) ?? new Map()
      if (calls.has(callId)) return
      const cwd = text(workspaceId).split('::')[1] ?? '', session_id = idOf(terminalId, callId ?? '', String(now()))
      calls.set(callId, session_id)
      terminals.set(terminalId, calls)
      show({ session_id, agent: nameOf(agent), chat: '', terminal: terminalId, cwd, who: cwd ? basename(cwd) : nameOf(agent), reply: false, questions })
    },
    toolEnded({ tool, terminalId, callId }) {
      // An async question is only handed over when its tool ends; the agent goes on while it waits.
      if (isAsking(tool) && !/async$/i.test(tool)) {
        const calls = terminals.get(terminalId)
        if (callId || calls?.size === 1) this.settled(terminalId, callId)
      }
    },
    /** The question was answered, or the agent's turn ended. */
    settled(terminalId, callId) {
      const calls = terminals.get(terminalId)
      if (!calls) return
      if (callId) {
        const id = calls.get(callId)
        if (id) { calls.delete(callId); hide(id) }
      } else {
        for (const id of calls.values()) hide(id)
        calls.clear()
      }
      if (!calls.size) terminals.delete(terminalId)
    }
  }
}
