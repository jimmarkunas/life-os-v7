// The Room's Buzz feed: signed Buzz completions, blockers and handoff requests shown next to the Concord work state.
//
// Buzz is where agents talk; Concord keeps claims and work state; this room only DISPLAYS. It keeps no copy of a Buzz post and sends none:
// every call is a read (`buzz_read` get_evidence) made through the Mac's own Buzz helper with the credential that helper already holds.
// The helper path is a setting; blank turns the feed off. Everything that starts a process goes through deps.spawn so this file is tested without one.
import { spawn as nodeSpawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import path from 'node:path'

export const BUZZ_TYPES = ['completion', 'blocker', 'handoff_request']
const PER_TYPE = 20
const CACHE_MS = 30000
const TIMEOUT_MS = 15000
const MAX_TEXT = 4000
const CREDENTIAL = /^[a-z][a-z0-9-]{2,40}$/u
const SENDER = /(?:^|\s)(?:—|-)\s*((?:ORCA|APP|VSC)-C[CX]\d{1,2}|ChatGPT|Claude Chat)\s*$/u
const SENDER_LEAD = /^((?:ORCA|APP|VSC)-C[CX]\d{1,2}|ChatGPT)\b/u
const CASE = /^[A-Z][A-Z0-9]{1,9}-\d{1,6}$/u
const CHANNEL = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/u

function fail(code, detail) {
  const error = new Error(detail)
  error.code = code
  throw error
}

/** The helper is one absolute path to a python file that exists; blank means the feed is off (returns ''). */
export function validateHelper(value) {
  const v = typeof value === 'string' ? value.trim() : ''
  if (!v) return ''
  if (/[\0\n\r]/u.test(v) || !path.isAbsolute(v) || !v.endsWith('.py')) fail('invalid_params', 'Buzz reader must be the absolute path of the Buzz helper (a .py file), or blank.')
  if (!existsSync(v)) fail('invalid_params', 'The Buzz helper is not at the configured path.')
  return v
}

export function validateCredential(value) {
  const v = typeof value === 'string' && value.trim() ? value.trim() : 'mac-claude-code'
  if (!CREDENTIAL.test(v)) fail('invalid_params', 'Buzz credential name must be a short lowercase name.')
  return v
}

/** Who signed a post: the window name at its end ("— APP-CC2") or start, else "agent". The text is untrusted; only a well-formed name is taken. */
export function signerOf(text) {
  const s = String(text ?? '').trim()
  return (SENDER.exec(s) ?? SENDER_LEAD.exec(s))?.[1] ?? 'agent'
}

/** One stored Buzz event -> one room message, or null for anything malformed. */
export function toMessage(ev) {
  if (!ev || typeof ev !== 'object' || typeof ev.event_id !== 'string' || !/^[0-9a-f]{16,64}$/u.test(ev.event_id)) return null
  if (typeof ev.untrusted_text !== 'string' || !Number.isFinite(ev.created_at)) return null
  const type = BUZZ_TYPES.includes(ev.type) ? ev.type : null
  if (!type) return null
  const text = ev.untrusted_text.length > MAX_TEXT ? `${ev.untrusted_text.slice(0, MAX_TEXT)}…` : ev.untrusted_text
  const where = typeof ev.case === 'string' && CASE.test(ev.case) ? ev.case : 'Buzz'
  return {
    id: ev.event_id,
    from: `buzz:${signerOf(ev.untrusted_text)}`,
    to: `buzz:${where}`,
    content: `[${type.replace('_', ' ')}] ${text}`,
    at: new Date(ev.created_at * 1000).toISOString(),
    status: 'sent',
    replyTo: typeof ev.reply_to === 'string' ? ev.reply_to : null,
    receipt: null,
    repo: 'Buzz'
  }
}

/** The channel to read is one channel id (a UUID); blank reads the channel the Buzz account defaults to, which can be an old one. */
export function validateChannel(value) {
  const v = typeof value === 'string' ? value.trim().toLowerCase() : ''
  if (v && !CHANNEL.test(v)) fail('invalid_params', 'Buzz channel must be a channel id (a UUID), or blank.')
  return v
}

/** Ask the helper (an MCP server over stdio) for each type once, in one process, then close it. Reads only. */
export async function readEvidence({ helper, credential, channel = '' }, deps = {}) {
  const spawn = deps.spawn ?? nodeSpawn
  const child = spawn('python3', ['-I', helper, '--credential', credential], { stdio: ['pipe', 'pipe', 'ignore'], shell: false })
  const pending = new Map()
  let buffer = ''
  child.stdout.on('data', (chunk) => {
    buffer += chunk
    let nl
    while ((nl = buffer.indexOf('\n')) >= 0) {
      const line = buffer.slice(0, nl); buffer = buffer.slice(nl + 1)
      let msg
      try { msg = JSON.parse(line) } catch { continue }
      const waiter = pending.get(msg.id)
      if (waiter) { pending.delete(msg.id); waiter(msg) }
    }
  })
  const send = (o) => child.stdin.write(`${JSON.stringify(o)}\n`)
  const ask = (id, method, params) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => { pending.delete(id); reject(Object.assign(new Error('Buzz did not answer in time.'), { code: 'unavailable' })) }, TIMEOUT_MS)
    pending.set(id, (m) => { clearTimeout(timer); resolve(m) })
    send({ jsonrpc: '2.0', id, method, params })
  })
  try {
    await ask(1, 'initialize', { protocolVersion: '2025-03-26', capabilities: {}, clientInfo: { name: 'concord-room', version: '1' } })
    send({ jsonrpc: '2.0', method: 'notifications/initialized' })
    const out = []
    let id = 2
    for (const type of BUZZ_TYPES) {
      const reply = await ask(id++, 'tools/call', { name: 'buzz_read', arguments: { operation: 'get_evidence', arguments: { type, limit: PER_TYPE, ...(channel ? { channel } : {}) } } })
      let body
      try { body = JSON.parse(reply?.result?.content?.[0]?.text ?? '') } catch { body = null }
      if (!body?.ok || !Array.isArray(body.data)) fail('unavailable', `Buzz refused the read (${body?.error ?? 'no answer'}).`)
      out.push(...body.data)
    }
    return out
  } finally {
    try { child.stdin.end() } catch { /* already closed */ }
    try { child.kill() } catch { /* already gone */ }
  }
}

let cache = { key: '', at: 0, value: [] }

/** The Buzz messages for the room: newest 60, oldest first; cached 30 s so the panel's 3 s poll costs one read in ten. Never throws for a feed that is off. */
export async function getBuzzMessages({ helper, credential, channel }, deps = {}) {
  const path_ = validateHelper(helper)
  if (!path_) return { messages: [], off: true }
  const cred = validateCredential(credential)
  const now = deps.now ?? Date.now
  const chan = validateChannel(channel)
  const key = `${path_}|${cred}|${chan}`
  if (cache.key === key && now() - cache.at < CACHE_MS) return { messages: cache.value }
  const events = await (deps.readEvidence ?? readEvidence)({ helper: path_, credential: cred, channel: chan }, deps)
  const seen = new Set()
  const messages = events.map(toMessage).filter((m) => m && !seen.has(m.id) && seen.add(m.id))
    .sort((a, b) => b.at.localeCompare(a.at) || b.id.localeCompare(a.id)).slice(0, 60)
    .sort((a, b) => a.at.localeCompare(b.at) || a.id.localeCompare(b.id))
  cache = { key, at: now(), value: messages }
  return { messages }
}

export function resetBuzzCache() { cache = { key: '', at: 0, value: [] } }
