(() => {
  const $ = (id) => document.getElementById(id)
  const emptyEl = $('empty'), list = $('messages'), toSel = $('to'), roundsSel = $('rounds'), text = $('text'), sendBtn = $('send'), note = $('note'), jump = $('jump')
  const nodes = new Map()
  let stick = true, lastMsgs = [], me = '', sending = false, lastRoster = '', chosenByUser = false, nicks = {}, order = [], lastMessages = []
  let answering = null                       // { id, from } while you are answering a council member's own question
  let hidden = [], showHidden = false, mentionAgents = [], peopleAgents = [], reach = {}
  // How an agent can be reached while idle (the worker works it out): "terminal" (the room types your message into its Orca terminal), "concord" (a receiver is attached) or "none". An agent the worker could not ask about is not marked.
  const noWake = (id) => reach[id] === 'none'
  const NOWAKE_TIP = "Nothing can wake this agent while it is idle: it is not a terminal the room can type into and no Concord receiver is attached, so it reads messages only when it next takes a turn. Start agents with ＋ Agent → Terminal."
  // @mentions: pure helpers in mentions.js. If that file failed to load, the room still works with the "To" box alone.
  const RM = window.RoomMentions || { active: () => null, candidates: () => [], insert: (t, c) => ({ text: t, caret: c }), parse: () => [] }

  const kind = (id) => id.split(':')[0]
  const brand = (id) => ({ 'claude-code': 'claudecode', codex: 'codex', 'council-claude': 'claudecode', 'council-codex': 'codex', human: 'human', 'claude-chat': 'claudechat', 'chatgpt-chat': 'chatgpt', relay: 'other' }[kind(id)] || 'other')
  const BASE = { claudecode: 'Claude Code', claudechat: 'Claude Chat', chatgpt: 'ChatGPT', codex: 'Codex', human: 'Human', other: 'Agent' }
  const SENDER = { 'chatgpt-chat': ['chatgpt', 'ChatGPT'], 'claude-chat': ['claudechat', 'Claude Chat'] }
  // Simplified marks, drawn here (not the official artwork).
  const ICONS = {
    claude: () => { const r = [0, 45, 90, 135, 180, 225, 270, 315].map((a) => `<rect x="-1.2" y="-10.5" width="2.4" height="7.6" rx="1.2" transform="rotate(${a})"/>`).join(''); return `<svg viewBox="-12 -12 24 24" fill="#f2a65a" aria-hidden="true">${r}</svg>` },
    codex: () => '<svg viewBox="0 0 24 24" fill="none" stroke="#10a37f" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="2.5" y="2.5" width="19" height="19" rx="6"/><path d="M8 9l3.5 3L8 15M13 16h3.5"/></svg>',
    human: () => '<svg viewBox="0 0 24 24" fill="none" stroke="#ff2fae" stroke-width="2" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="8" r="3.6"/><path d="M4.5 20c.8-4 3.7-6 7.5-6s6.7 2 7.5 6"/></svg>',
    other: () => '<svg viewBox="0 0 24 24" fill="none" stroke="#9aa0a6" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="8"/></svg>'
  }
  ICONS.claudecode = ICONS.claude; ICONS.claudechat = ICONS.claude; ICONS.chatgpt = ICONS.other
  const AV = window.ROOM_AVATARS || {}, AVS = window.ROOM_AVATARS_SMALL || {}
  // Avatars are rendered at exact 2x sizes (52 px shown at 26 px, 32 px shown at 16 px), so the browser never rescales them.
  const iconB = (b, small) => { const set = small ? AVS : AV; return set[b] ? `<img class="avimg${b === 'claudecode' ? ' pix' : ''}" alt="" width="${small ? 16 : 26}" height="${small ? 16 : 26}" src="${set[b]}">` : (ICONS[b] || ICONS.other)() }
  const icon = (id, small) => iconB(brand(id), small)
  // What an agent is called: your nickname if you gave one, else "Claude" / "Codex" / "You",
  // numbered when several of the same kind exist (in order of first appearance).
  function nameOf(id) {
    if (nicks[id]) return nicks[id]
    const b = brand(id)
    if (kind(id) === 'relay') return 'Handoff relay'
    if (kind(id) === 'buzz') return id.slice(5)                    // a Buzz post: the signer, or the case it is about
    if (b === 'human') return id === me ? 'You' : 'Human'
    const same = order.filter((x) => brand(x) === b)
    return same.length > 1 ? `${BASE[b]} ${same.indexOf(id) + 1}` : BASE[b]
  }
  function noteIds(ids) { ids.forEach((id) => { if (id && !order.includes(id)) order.push(id) }) }
  const clock = (iso) => { const d = new Date(iso); return isNaN(d) ? iso : d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' }) }
  const nearBottom = () => list.scrollHeight - list.scrollTop - list.clientHeight < 48
  const toBottom = () => { list.scrollTop = list.scrollHeight; stick = true; jump.style.display = 'none' }

  list.addEventListener('scroll', () => { stick = nearBottom(); if (stick) jump.style.display = 'none' })
  jump.addEventListener('click', toBottom)

  function setStatus(label, cls) { const s = $('status'); s.textContent = label; s.className = 'badge' + (cls ? ' ' + cls : '') }
  function setBanner(msg) { const b = $('banner'); b.style.display = msg ? 'block' : 'none'; b.textContent = msg || '' }
  function setNote(msg, cls) { note.textContent = msg || ''; note.className = cls || '' }

  function renderMessage(m) {
    let el = nodes.get(m.id)
    const isMine = m.from === me || kind(m.from) === 'human'
    if (!el) {
      el = document.createElement('div')
      el.className = 'msg ' + brand(m.from) + ' ' + (isMine ? 'mine' : 'theirs')
      el.innerHTML = '<div class="av"></div><div class="col"><div class="who"><span class="from"></span> <span class="to"></span></div><div class="bubble"></div><div class="meta"><span class="time"></span><span class="st"></span><span class="rep"></span><button type="button" class="ans" hidden>Answer</button><button type="button" class="hoff" hidden>Hand off</button><span class="id"></span></div></div>'
      el.querySelector('.av').innerHTML = icon(m.from)
      el.querySelector('.bubble').textContent = m.content
      el.querySelector('.time').textContent = clock(m.at)
      el.querySelector('.rep').textContent = m.replyTo ? '↩ reply' : ''
      el.querySelector('.id').textContent = m.id.slice(0, 8)
      nodes.set(m.id, el)
    }
    const ans = el.querySelector('.ans')
    ans.hidden = !(m.ask && !m.answered)
    ans.onclick = () => startAnswering(m)
    const ho = el.querySelector('.hoff')
    ho.hidden = !(String(m.id).startsWith('council-a-') && String(m.from).startsWith('council-') && !m.ask)
    ho.onclick = () => openHandoff(m)
    el.querySelector('.from').textContent = nameOf(m.from)
    let tag = el.querySelector('.repotag')
    if (m.repo) { if (!tag) { tag = document.createElement('span'); tag.className = 'repotag'; el.querySelector('.who').append(tag) } tag.textContent = m.repo; tag.title = 'Conversation from the repository ' + m.repo }
    el.querySelector('.to').textContent = '→ ' + nameOf(m.to)
    el.title = `${m.from} → ${m.to}\n${m.id}`
    const st = el.querySelector('.st')
    const label = m.receipt || m.status
    if (st.textContent !== label) { st.textContent = label; st.className = 'st st-' + (m.status || '') }
    return el
  }

  function renderMessages(messages) {
    const currentIds = new Set(messages.map((m) => m.id))
    for (const [id, node] of nodes) {
      if (currentIds.has(id)) continue
      node.remove()
      nodes.delete(id)
    }
    if (messages.length === 0) { emptyEl.textContent = toSel.disabled ? 'No agents here yet. Use ＋ Agent (top right) to start Claude Code or Codex; it joins this room.' : 'No messages yet. Pick an agent below and say hello.'; if (!emptyEl.isConnected) list.replaceChildren(emptyEl); return }
    if (emptyEl.isConnected) emptyEl.remove()
    const before = nodes.size
    let added = 0
    messages.forEach((m, i) => {
      const el = renderMessage(m)
      if (list.children[i] !== el) { list.insertBefore(el, list.children[i] || null); }
    })
    added = nodes.size - before
    if (stick) toBottom()
    else if (added > 0) jump.style.display = 'block'
  }

  function renderRoster(agents) {
    peopleAgents = agents
    // Agents the room can wake first (a terminal it can type into, then a Concord receiver), then by liveness; the box defaults to the first, so a message goes to an agent that can answer.
    const rank = (a) => ({ live: 0, idle: 1 }[a.state.split('/')[0]] ?? 2)
    const reachRank = (a) => ({ council: 0, terminal: 0, concord: 1 }[reach[a.id]] ?? 2)
    const everyone = agents.filter((a) => kind(a.id) !== 'human' && kind(a.id) !== 'relay' && a.id !== me).sort((x, y) => reachRank(x) - reachRank(y) || rank(x) - rank(y))
    const targets = everyone.filter((a) => !hidden.includes(a.id))
    const gone = everyone.filter((a) => hidden.includes(a.id))
    const live = (a) => a.state.split('/')[0]
    mentionAgents = targets.map((a) => ({ id: a.id, name: nameOf(a.id), state: live(a) + (noWake(a.id) ? ' · can’t wake' : ''), pull: noWake(a.id), away: live(a) === 'away' }))
    noteIds(agents.map((a) => a.id))
    const key = JSON.stringify(targets) + JSON.stringify(gone) + showHidden + me + JSON.stringify(nicks) + JSON.stringify(reach) + order.join()
    if (key === lastRoster) return
    lastRoster = key
    const removedBtn = $('removedBtn')
    removedBtn.hidden = gone.length === 0
    removedBtn.textContent = showHidden ? 'Hide removed agents' : `${gone.length} removed · show`
    const chip = (a, isGone) => {
      const c = document.createElement('span'); c.className = 'chip ' + brand(a.id) + (a.state.startsWith('live') ? ' live' : '') + (isGone ? ' gone' : '')
      c.title = (isGone ? `${a.id}\nRemoved from the room` : `${a.id}\nClick the name to rename`) + (noWake(a.id) ? `\n${NOWAKE_TIP}` : '')
      const dot = document.createElement('i'); const ic = document.createElement('span'); ic.innerHTML = icon(a.id, true)
      const label = document.createElement('span'); label.textContent = nameOf(a.id)
      const st = document.createElement('span'); st.className = 'st'; st.textContent = live(a) + (noWake(a.id) ? ' · can’t wake' : '')
      const x = document.createElement('button'); x.type = 'button'; x.className = 'x'
      x.textContent = isGone ? '↺' : '×'
      x.title = isGone ? 'Bring back into the room' : a.council ? 'Release from the council. Its chat stays open in Orca as an ordinary chat.' : 'Remove from the room. It keeps running; this only hides it here.'
      x.setAttribute('aria-label', `${isGone ? 'Bring back' : 'Remove'} ${nameOf(a.id)}`)
      x.addEventListener('click', () => (a.council ? releaseMember(a.id) : setHidden(a.id, !isGone)))
      if (!isGone) label.addEventListener('click', () => startRename(c, label, a.id))
      c.append(ic.firstChild, label, dot, st, x); return c
    }
    $('chips').replaceChildren(...targets.map((a) => chip(a, false)), ...(showHidden ? gone.map((a) => chip(a, true)) : []))
    const prev = toSel.value
    toSel.replaceChildren(...(targets.length ? targets : [{ id: '', state: 'no agents present' }]).map((a) => {
      const o = document.createElement('option'); o.value = a.id; o.textContent = a.id ? `${nameOf(a.id)} (${live(a)}${noWake(a.id) ? ', can’t wake' : ''})` : 'No agents present'; return o
    }))
    toSel.disabled = targets.length === 0
    if (chosenByUser && targets.some((a) => a.id === prev)) toSel.value = prev
    else if (targets.length) toSel.value = targets[0].id
    updateSend()
  }

  // Remove an agent from the room (or bring it back): only hides it here, kept in the plugin's settings. The agent itself keeps running.
  async function releaseMember(id) {
    try { await ask('council.release', { id }, 40000); setNote(`${nameOf(id)} released. Its chat stays open in Orca.`, 'ok') }
    catch (err) { setNote(`Could not release ${nameOf(id)}: ${(err && err.message) || err}`, 'bad') }
    refresh()
  }
  async function setHidden(id, flag) {
    try {
      const out = await ask('concord.hide', { id, hidden: flag }, 8000)
      hidden = out.hidden || []; lastRoster = ''; renderRoster(peopleAgents)
      setNote(flag ? `${nameOf(id)} removed from the room. It keeps running; messages already sent stay in the history.` : `${nameOf(id)} is back in the room.`, 'ok')
    } catch (e) { setNote((e && e.message) || String(e), 'bad') }
  }
  $('removedBtn').addEventListener('click', () => { showHidden = !showHidden; lastRoster = ''; renderRoster(peopleAgents) })

  function startRename(chip, label, id) {
    const input = document.createElement('input'); input.value = nicks[id] || nameOf(id); input.maxLength = 32; input.setAttribute('aria-label', 'Agent name')
    label.replaceWith(input); input.focus(); input.select()
    let done = false
    const finish = async (save) => {
      if (done) return; done = true
      if (save) {
        try { const out = await orca.plugin.request('concord.rename', { id, name: input.value }, { timeoutMs: 8000 }); nicks = out.nicknames || {} }
        catch (e) { setNote((e && e.message) || String(e), 'bad') }
      }
      lastRoster = ''; await refresh()
    }
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(true); else if (e.key === 'Escape') finish(false) })
    input.addEventListener('blur', () => finish(true))
  }

  // Who a message goes to: everyone @-mentioned in it, else the agent chosen in the "To" box.
  const mentioned = () => RM.parse(text.value, mentionAgents)
  const recipients = () => { const ids = mentioned(); return ids.length ? ids : (toSel.value ? [toSel.value] : []) }
  const isCouncilId = (id) => String(id).startsWith('council-')
  function updateSend() {
    const councilTo = recipients().filter(isCouncilId)
    roundsSel.hidden = councilTo.length < 2; if (roundsSel.hidden) roundsSel.value = '0'
    sendBtn.disabled = sending || (!answering && recipients().length === 0) || !text.value.trim()
    const ids = mentioned(); $('toline').textContent = ids.length ? 'Sending to: ' + ids.map(nameOf).join(', ') : ''
    const slow = recipients().filter(noWake)
    $('warn').textContent = slow.length ? `${slow.map(nameOf).join(', ')} can't be woken while idle: ${slow.length === 1 ? 'it reads' : 'they read'} this the next time ${slow.length === 1 ? 'it takes' : 'they take'} a turn.` : ''
  }
  function autosize() { text.style.height = 'auto'; text.style.height = Math.min(text.scrollHeight, 140) + 'px' }

  const surface = (orca && orca.document) ? 'editor' : 'panel'
  const ask = (name, input, ms) => {
    if (!orca.plugin || typeof orca.plugin.request !== 'function') return Promise.reject(new Error(`No worker bridge in this ${surface} (orca.plugin is ${typeof orca.plugin}).`))
    return Promise.race([orca.plugin.request(name, input, { timeoutMs: ms }), new Promise((_, rej) => setTimeout(() => rej(new Error(`The worker did not answer "${name}" within ${Math.round(ms / 1000)}s (${surface} surface).`)), ms + 2000))])
  }
  let fetching = false, repoRootShown = ''
  async function refresh() {
    if (fetching) return
    fetching = true
    try {
      const snap = await ask('concord.messages', {}, 12000)
      setBanner(''); setStatus('Live', 'ok'); $('status').title = snap.repoRoot
      const rw = $('repowarn'); const errs = snap.repoErrors || []
      rw.hidden = errs.length === 0; rw.textContent = errs.map((e) => `${e.repo}: ${e.error} The other repositories still show.`).join(' ')
      try {
        const people = await ask('concord.agents', {}, 12000)
        { const sw = $('startwarn'); const ws = people.warnings || []; sw.hidden = ws.length === 0; sw.textContent = ws.map((w) => w.text).join(' ') }
        me = people.me; nicks = people.nicknames || {}; hidden = people.hidden || []; reach = people.reach || {}; $('me').textContent = 'Sending as ' + nameOf(me) + ' (' + me + ')'
        noteIds(snap.messages.flatMap((m) => [m.from, m.to]))
        rosterAgents = people.agents.filter((a) => kind(a.id) !== 'human' && kind(a.id) !== 'relay' && a.id !== me && !hidden.includes(a.id))
        renderRoster(people.agents)
      } catch (e) { /* roster is optional for reading */ }
      noteIds(snap.messages.flatMap((m) => [m.from, m.to]))
      lastMsgs = snap.messages; repoRootShown = snap.repoRoot
      void refreshHandoffs()
      if (Date.now() - linkedAt > 30000) void refreshLinked()
      renderMessages(snap.messages)
    } catch (e) {
      setStatus('Unavailable', 'bad'); setBanner((e && e.message) || String(e))
    } finally { fetching = false }
  }

  // Hand off a council reply: a new worktree with a fresh agent, the reply as its first message.
  const JIRA_IN_TEXT = /\bLIFE-\d{1,6}\b/g
  let handing = null
  function openHandoff(m) {
    handing = m
    $('horeply').textContent = `${nameOf(m.from)}: ${m.content.replace(/\n\(.*\)$/, '')}`
    $('hotask').value = ''; $('honame').value = ''; $('homodel').value = ''; $('hoeffort').value = ''; $('honote').textContent = ''; $('honote').className = ''
    const keys = [...new Set(m.content.match(JIRA_IN_TEXT) || [])]
    $('hokeys').replaceChildren(...keys.map((k) => { const l = document.createElement('label'); const c = document.createElement('input'); c.type = 'checkbox'; c.checked = true; c.value = k; l.append(c, ` Attach ${k}`); return l }))
    $('hostart').disabled = false; $('hosheet').classList.add('open'); $('hotask').focus()
  }
  const closeHandoff = () => { handing = null; $('hosheet').classList.remove('open') }
  $('hoclose').addEventListener('click', closeHandoff); $('hocancel').addEventListener('click', closeHandoff)
  $('hostart').addEventListener('click', async () => {
    if (!handing) return
    const note = $('honote'); $('hostart').disabled = true; note.className = ''; note.textContent = 'Creating the worktree and starting the agent…'
    try {
      const out = await ask('council.handoff', { id: handing.id, agent: $('hoagent').value, task: $('hotask').value, name: $('honame').value.trim(), keys: [...$('hokeys').querySelectorAll('input:checked')].map((c) => c.value), model: $('homodel').value.trim(), effort: $('hoeffort').value }, 130000)
      closeHandoff(); setNote(out.delivered ? `Handed off to a new ${$('hoagent').value === 'codex' ? 'Codex' : 'Claude'} agent in the worktree "${out.worktree}".` : `The worktree "${out.worktree}" was created but Orca did not confirm the brief reached the agent. Check it in Orca.`, out.delivered ? 'ok' : 'bad')
      await refresh()
    } catch (e) { note.className = 'bad'; note.textContent = `Could not hand off: ${(e && e.message) || e}`; $('hostart').disabled = false }
  })

  // Answering a council member's own question: the next message goes back to that question through Orca instead of being a new one.
  function startAnswering(m) {
    answering = { id: m.id, from: m.from }
    $('answeringtxt').textContent = `Answering ${nameOf(m.from)}'s question. Your next message goes back to it.`
    $('answering').hidden = false; text.focus(); updateSend()
  }
  function stopAnswering() { answering = null; $('answering').hidden = true; updateSend() }
  $('answeringx').addEventListener('click', stopAnswering)

  async function send() {
    if (sendBtn.disabled) return
    if (answering) {
      const target = answering, content = text.value
      sending = true; updateSend(); text.disabled = true; setNote('Sending…')
      try {
        await orca.plugin.request('council.reply', { id: target.id, content }, { timeoutMs: 30000 })
        text.value = ''; autosize(); stopAnswering(); setNote(`Answered ${nameOf(target.from)}. It picks the answer up and continues.`, 'ok'); stick = true
        await refresh(); toBottom()
      } catch (e) { setNote(`Could not answer: ${(e && e.message) || e}`, 'bad') }
      finally { sending = false; text.disabled = false; updateSend(); text.focus() }
      return
    }
    const to = recipients(), content = text.value
    sending = true; updateSend(); text.disabled = true; setNote('Sending…')
    const ok = [], bad = [], woke = [], busy = [], cold = [], asked = []
    try {
      const followups = Number(roundsSel.value) || 0, councilTo = to.filter(isCouncilId)
      const round = followups > 0 && councilTo.length >= 2
      if (round) {
        try {
          await orca.plugin.request('council.round', { ids: councilTo, content, followups }, { timeoutMs: 120000 })
          ok.push(`${councilTo.map(nameOf).join(' + ')} (round, +${followups})`); asked.push(...councilTo)
        } catch (e) { bad.push(`${councilTo.map(nameOf).join(' + ')} round: ${(e && e.message) || e}`) }
      }
      for (const id of round ? to.filter((x) => !isCouncilId(x)) : to) {
        try {
          const out = await orca.plugin.request('concord.send', { to: id, content }, { timeoutMs: 30000 })
          ok.push(`${nameOf(id)} (${out.status}${out.delivery ? ', ' + out.delivery : ''})`)
          const how = (out.wake || {}).how
          if (how === 'council') asked.push(id); else if (how === 'terminal') woke.push(id); else if (how === 'busy') busy.push(id); else if (how === 'none' || how === 'unknown') cold.push(id)
        } catch (e) { bad.push(`${nameOf(id)}: ${(e && e.message) || e}`) }
      }
      if (ok.length) { text.value = ''; autosize(); closeMention() }
      const names = (ids) => ids.map(nameOf).join(', ')
      const be = (ids, one, many) => (ids.length === 1 ? one : many)
      const away = to.filter((id) => !woke.includes(id) && (mentionAgents.find((a) => a.id === id) || {}).away)
      const extra = (asked.length ? ` ${names(asked)}: asked through Orca. ${be(asked, 'Its', 'Their')} answer shows up here when ${be(asked, 'it finishes', 'they finish')}, usually within a minute.` : '')
        + (woke.length ? ` ${names(woke)}: typed into ${be(woke, 'its', 'their')} terminal, so ${be(woke, 'it', 'they')} should answer here shortly.` : '')
        + (busy.length ? ` ${names(busy)} ${be(busy, 'is', 'are')} busy and will pick it up on ${be(busy, 'its', 'their')} next step.` : '')
        + (cold.length ? ` ${names(cold)} can't be woken while idle, so ${be(cold, 'it reads', 'they read')} this only the next time ${be(cold, 'it takes', 'they take')} a turn. Type in ${be(cold, 'its', 'their')} own chat or terminal to make ${be(cold, 'it', 'them')} act now.` : '')
        + (away.length ? ` ${names(away)} ${be(away, 'is', 'are')} away and may not see this until active again.` : '')
      if (bad.length) setNote(`${ok.length ? 'Sent to ' + ok.join(', ') + '. ' : ''}Failed: ${bad.join('; ')}`, 'bad')
      else setNote(`Sent to ${ok.join(', ')}.${woke.length || asked.length >= ok.length ? '' : ' "queued" is not "delivered", so watch the receipt.'}${extra}`, 'ok')
      stick = true
      await refresh(); toBottom()
    } finally { sending = false; text.disabled = false; updateSend(); text.focus() }
  }

  // ---- @mention popup: type @ to pick agents (or everyone); the message goes to each one mentioned. ----
  const menu = $('mention')
  let mItems = [], mIdx = 0, mStart = 0
  function closeMention() { menu.classList.remove('open'); mItems = [] }
  function showMention() {
    const a = RM.active(text.value, text.selectionStart)
    if (!a || mentionAgents.length === 0) { closeMention(); return }
    mItems = RM.candidates(a.query, mentionAgents); mStart = a.start
    if (mItems.length === 0) { closeMention(); return }
    mIdx = Math.min(mIdx, mItems.length - 1)
    menu.replaceChildren(...mItems.map((it, i) => {
      const b = document.createElement('button'); b.type = 'button'; b.setAttribute('role', 'option'); b.className = i === mIdx ? 'on' : ''
      const n = document.createElement('span'); n.textContent = '@' + it.label
      const h = document.createElement('span'); h.className = 'st'; h.textContent = it.hint
      b.append(n, h); b.addEventListener('mousedown', (e) => { e.preventDefault(); pickMention(i) }); return b
    }))
    menu.classList.add('open')
  }
  function pickMention(i) {
    const it = mItems[i]; if (!it) return
    const r = RM.insert(text.value, text.selectionStart, mStart, it.label)
    text.value = r.text; text.setSelectionRange(r.caret, r.caret)
    closeMention(); autosize(); updateSend(); text.focus()
  }
  text.addEventListener('input', () => { autosize(); mIdx = 0; showMention(); updateSend() })
  text.addEventListener('click', showMention)
  text.addEventListener('blur', () => setTimeout(closeMention, 120))
  text.addEventListener('keydown', (e) => {
    if (menu.classList.contains('open')) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); mIdx = (mIdx + (e.key === 'ArrowDown' ? 1 : -1) + mItems.length) % mItems.length; showMention(); return }
      if (((e.key === 'Enter' && !e.shiftKey) || e.key === 'Tab') && !e.isComposing) { e.preventDefault(); pickMention(mIdx); return }
      if (e.key === 'Escape') { e.preventDefault(); closeMention(); return }
    }
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send() }
  })
  toSel.addEventListener('change', () => { chosenByUser = true; updateSend() })
  sendBtn.addEventListener('click', send)


  // ---- Handoffs: pointers from Claude Chat / ChatGPT, delivered only after Jim clicks Accept ----
  const hoBox = $('handoffs')
  let hoJson = '', rosterAgents = [], busyIds = new Set(), hoTerminals = []
  const STATUS_TEXT = { typed: 'typed into terminal', delivered: 'delivered', queued: 'queued, not delivered', started: 'new chat started', rejected: 'rejected', invalid: 'invalid', duplicate: 'duplicate' }
  async function refreshHandoffs() {
    try {
      const out = await ask('handoff.list', {}, 12000)
      hoTerminals = out.terminals || []
      const json = JSON.stringify(out.handoffs) + JSON.stringify(hoTerminals) + JSON.stringify(rosterAgents) + lastMsgs.map((m) => m.id + (m.receipt || m.status)).join() + JSON.stringify(nicks) + [...busyIds].join()
      if (json === hoJson) return
      hoJson = json; renderHandoffs(out.handoffs)
    } catch (e) {
      hoJson = ''
      const msg = (e && e.message) || ''
      if (/policy/i.test(msg)) { hoBox.className = ''; hoBox.replaceChildren(); return }   // handoffs are off: no policy file
      hoBox.className = 'on'; const t = document.createElement('div'); t.className = 'hint'; t.textContent = 'Handoffs unavailable: ' + msg; hoBox.replaceChildren(t)
    }
  }
  function targetOptions(h) {
    const opts = []
    if (h.target.kind === 'agent') opts.push({ v: JSON.stringify({ kind: 'agent', id: h.target.id }), t: `${nameOf(h.target.id)} (named by the sender)` })
    else if (h.target.kind === 'new-chat') opts.push({ v: JSON.stringify({ kind: 'new-chat', agent: h.target.agent }), t: `New ${h.target.agent === 'codex' ? 'Codex' : 'Claude Code'} chat (named by the sender)` })
    else {
      for (const a of rosterAgents) opts.push({ v: JSON.stringify({ kind: 'agent', id: a.id }), t: `${nameOf(a.id)} (${a.state.split('/')[0]})` })
      for (const t of hoTerminals) opts.push({ v: JSON.stringify({ kind: 'terminal', handle: t.handle }), t: `Terminal: ${t.name} (${t.agentType}${t.eligible ? ', ready' : ', not ready: ' + t.reason})`, d: !t.eligible })
      opts.push({ v: JSON.stringify({ kind: 'new-chat', agent: 'claude' }), t: 'New Claude Code chat in this repo' })
      opts.push({ v: JSON.stringify({ kind: 'new-chat', agent: 'codex' }), t: 'New Codex chat in this repo' })
      opts.unshift({ v: '', t: 'Choose where to send…' })
    }
    return opts
  }
  function renderHandoffs(list) {
    const pending = list.filter((h) => h.status === 'pending')
    const rest = list.filter((h) => h.status !== 'pending').slice(0, 4)
    if (!pending.length && !rest.length) { hoBox.className = ''; hoBox.replaceChildren(); return }
    hoBox.className = 'on'
    const nodes = []
    if (pending.length) { const t = document.createElement('div'); t.className = 'hint'; t.textContent = `${pending.length} handoff${pending.length > 1 ? 's' : ''} waiting for you. Nothing is sent until you accept. Synthetic local source, unsigned.`; nodes.push(t) }
    for (const h of pending) nodes.push(handoffCard(h))
    for (const h of rest) nodes.push(handoffDone(h))
    hoBox.replaceChildren(...nodes)
  }
  function handoffCard(h) {
    const [b, label] = SENDER[h.sender] || ['other', h.sender]
    const el = document.createElement('div'); el.className = 'ho ' + b
    const top = document.createElement('div'); top.className = 'top'
    const av = document.createElement('div'); av.className = 'av'; av.innerHTML = iconB(b)
    const who = document.createElement('div'); who.className = 'who2'; who.textContent = `${label} hands off work`
    const key = document.createElement('span'); key.className = 'key ' + (h.jiraStatus === 'Agent Go' ? 'ok' : 'warn')
    key.textContent = `${h.jiraKey} · ${h.jiraStatus || 'status unknown'}`; key.title = h.jiraStatus === 'Agent Go' ? 'Released for Agent Go' : 'Not released for Agent Go: the receiving agent must refuse to do work'
    top.append(av, who, key)
    const scope = document.createElement('div'); scope.className = 'scope'; scope.textContent = h.scope
    const brief = document.createElement('div'); brief.className = 'brief'; brief.textContent = h.brief; brief.title = h.brief
    const act = document.createElement('div'); act.className = 'act'
    const sel = document.createElement('select'); sel.setAttribute('aria-label', 'Deliver to')
    const opts = targetOptions(h)
    for (const o of opts) { const op = document.createElement('option'); op.value = o.v; op.textContent = o.t; if (o.d) op.disabled = true; sel.append(op) }
    sel.disabled = h.target.kind !== 'any'
    const go = document.createElement('button'); go.className = 'go'; go.type = 'button'; go.textContent = 'Accept & send'
    const no = document.createElement('button'); no.type = 'button'; no.textContent = 'Reject'
    const note = document.createElement('div'); note.className = 'note'
    const run = async (name, input, okText) => {
      busyIds.add(h.id); go.disabled = no.disabled = true; note.className = 'note'; note.textContent = 'Working…'
      try { const out = await ask(name, input, 40000); busyIds.delete(h.id); hoJson = ''; await refreshHandoffs(); return out }
      catch (e) { busyIds.delete(h.id); go.disabled = no.disabled = false; note.className = 'note bad'; note.textContent = (e && e.message) || String(e) }
    }
    go.addEventListener('click', () => { if (sel.value) run('handoff.accept', { id: h.id, target: JSON.parse(sel.value) }) })
    no.addEventListener('click', () => run('handoff.reject', { id: h.id }))
    if (!opts.length || !sel.value) go.disabled = true
    sel.addEventListener('change', () => { go.disabled = !sel.value })
    act.append(sel, go, no)
    el.append(top, scope, brief, act, note)
    return el
  }
  function handoffDone(h) {
    const el = document.createElement('div'); el.className = 'ho done'
    const live = h.messageId ? lastMsgs.find((m) => m.id === h.messageId) : null
    const badge = document.createElement('span'); badge.className = 'key'; badge.textContent = (STATUS_TEXT[h.status] || h.status) + (live && (live.receipt || live.status) ? ' → ' + (live.receipt || live.status) : '')
    const text = document.createElement('span'); text.textContent = h.jiraKey ? `${h.jiraKey} — ${h.detail || ''}` : (h.detail || h.id)
    el.append(badge, text); return el
  }

  // ---- Pull in a Jira issue: copies what Orca's Tasks view does (browse, open, link to the workspace, start a chat). Never writes to Jira. ----
  const sheet = $('sheet'), jlist = $('jlist'), jdetail = $('jdetail'), jq = $('jq'), jnote = $('jnote'), jctx = $('jiractx')
  let jfilter = 'assigned', jsel = '', linked = [], jtimer = null, jseq = 0, linkedAt = 0
  const setJNote = (m, c) => { jnote.textContent = m || ''; jnote.className = c || '' }
  const pillClass = (cat) => cat === 'done' ? 'pill ok' : cat === 'indeterminate' ? 'pill warn' : 'pill'
  const isLinked = (k) => linked.some((x) => x.key === k)
  function el(tag, cls, text) { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n }

  async function refreshLinked() {
    try { const out = await ask('jira.linked', {}, 12000); linked = out.issues || []; linkedAt = Date.now() } catch (e) { linked = [] }
    renderCtx()
  }
  function renderCtx() {
    if (!linked.length) { jctx.className = ''; jctx.replaceChildren(); return }
    jctx.className = 'on'
    const nodes = [el('span', 'lbl', 'Pulled in:')]
    for (const x of linked) { const b = el('button', '', `${x.key} · ${x.title}`); b.type = 'button'; b.title = 'Open ' + x.key; b.addEventListener('click', () => openSheet(x.key)); nodes.push(b) }
    jctx.replaceChildren(...nodes)
  }

  async function loadList() {
    const mine = ++jseq
    jlist.replaceChildren(el('div', 'hint', 'Loading…'))
    try {
      const out = await ask('jira.list', { filter: jfilter, query: jq.value }, 25000)
      if (mine !== jseq) return
      if (!out.issues.length) { jlist.replaceChildren(el('div', 'hint', jq.value.trim() ? 'No matching issues.' : 'No issues here.')); return }
      jlist.replaceChildren(...out.issues.map((i) => {
        const row = el('div', 'jrow' + (i.key === jsel ? ' sel' : ''))
        row.append(el('span', 'k', i.key), el('span', 't', i.title), el('span', pillClass(i.statusCategory), i.status || '—'))
        row.title = `${i.key} — ${i.title}`
        row.addEventListener('click', () => selectIssue(i.key))
        return row
      }))
    } catch (e) { if (mine === jseq) jlist.replaceChildren(el('div', 'hint', (e && e.message) || String(e))) }
  }

  async function selectIssue(key) {
    jsel = key; setJNote(''); for (const r of jlist.children) r.classList.toggle('sel', r.firstChild && r.firstChild.textContent === key)
    jdetail.className = 'on'; jdetail.replaceChildren(el('div', 'hint', 'Loading ' + key + '…'))
    try { renderDetail((await ask('jira.issue', { key }, 20000)).issue) } catch (e) { jdetail.replaceChildren(el('div', 'hint', (e && e.message) || String(e))) }
  }

  function renderDetail(i) {
    const meta = el('div', 'meta2'); meta.append(el('span', pillClass(i.statusCategory), i.status || '—'), el('span', '', i.type), el('span', '', i.project))
    if (i.parent) meta.append(el('span', '', 'in ' + i.parent)); for (const l of i.labels) meta.append(el('span', 'pill', l))
    const desc = el('div', 'desc', i.description || '(no description)')
    const row1 = el('div', 'row2')
    const link = el('button', 'primary', isLinked(i.key) ? 'Pulled in ✓ — unlink' : 'Pull into this room'); link.type = 'button'
    link.addEventListener('click', async () => {
      link.disabled = true
      try { await ask(isLinked(i.key) ? 'jira.unlink' : 'jira.link', { key: i.key }, 20000); await refreshLinked(); setJNote(isLinked(i.key) ? `${i.key} is linked to this workspace, the way Orca's own Tasks view links it. It has NOT been sent to any agent: pick council members below and press Send to council.` : `${i.key} was unlinked.`, 'ok'); renderDetail(i) }
      catch (e) { setJNote((e && e.message) || String(e), 'bad'); link.disabled = false }
    })
    row1.append(link)
    if (i.url) { const open = el('button', '', 'Open in Jira'); open.type = 'button'; open.addEventListener('click', () => orca.host.call('shell.openExternal', { url: i.url }).catch(() => {})); row1.append(open) }
    const row2 = el('div', 'row2'); row2.append(el('span', 'hint', 'Start a chat from it:'))
    const agent = el('select'); agent.setAttribute('aria-label', 'Agent'); for (const [v, t] of [['claude', 'Claude Code'], ['codex', 'Codex']]) { const o = el('option', '', t); o.value = v; agent.append(o) }
    const tpl = el('select'); tpl.setAttribute('aria-label', 'Prompt template'); for (const [v, t] of [['review', 'Review (read-only)'], ['plan', 'Plan (no changes)'], ['implement', 'Implement (needs Agent Go + claim)']]) { const o = el('option', '', t); o.value = v; tpl.append(o) }
    const go = el('button', '', 'Start chat'); go.type = 'button'
    go.addEventListener('click', async () => {
      go.disabled = true; setJNote('Starting…')
      try { const out = await ask('jira.startChat', { key: i.key, agent: agent.value, template: tpl.value }, 40000); setJNote(`Started: ${out.detail}`, 'ok') }
      catch (e) { setJNote((e && e.message) || String(e), 'bad') } finally { go.disabled = false }
    })
    row2.append(agent, tpl, go)
    // Give it to council members: each gets the ticket as a read-only question and answers in the room.
    const row3 = el('div', 'row2'); row3.append(el('span', 'hint', 'Send to council:'))
    const members = rosterAgents.filter((a) => String(a.id).startsWith('council-'))
    const picks = members.map((a) => { const l = el('label'); const c = document.createElement('input'); c.type = 'checkbox'; c.checked = true; c.value = a.id; l.append(c, ` ${nameOf(a.id)}`); row3.append(l); return c })
    if (!members.length) row3.append(el('span', 'hint', 'No council members yet. Start one with ＋ Agent.'))
    const ctpl = el('select'); ctpl.setAttribute('aria-label', 'Council prompt template'); for (const [v, t] of [['review', 'Review (read-only)'], ['plan', 'Plan (no changes)']]) { const o = el('option', '', t); o.value = v; ctpl.append(o) }
    const sendC = el('button', '', 'Send to council'); sendC.type = 'button'; sendC.disabled = !members.length
    sendC.addEventListener('click', async () => {
      const ids = picks.filter((c) => c.checked).map((c) => c.value)
      if (!ids.length) { setJNote('Tick at least one council member.', 'bad'); return }
      sendC.disabled = true; setJNote('Sending…')
      try {
        const out = await ask('jira.sendCouncil', { key: i.key, ids, template: ctpl.value }, 60000)
        sheet.classList.remove('open'); setNote(`${i.key} sent to ${out.sent.map((x) => nameOf(x.id)).join(', ')}${out.sent.some((x) => x.queued) ? ' (a busy member takes it into its current task)' : ''}. Their answers show up here when they finish.`, 'ok')
        stick = true; await refresh(); toBottom()
      } catch (e) { setJNote((e && e.message) || String(e), 'bad'); sendC.disabled = false }
    })
    if (members.length) row3.append(ctpl, sendC)
    jdetail.className = 'on'; jdetail.replaceChildren(el('h3', '', `${i.key} — ${i.title}`), meta, desc, row1, row3, row2)
  }

  function openSheet(key) {
    sheet.classList.add('open'); setJNote('')
    if (key) { jq.value = key; jdetail.className = ''; jdetail.replaceChildren(); jsel = '' }
    loadList().then(() => { if (key) selectIssue(key) }); jq.focus()
  }
  $('jiraBtn').addEventListener('click', () => openSheet())

  // ---- Agent menu: start Claude Code or Codex (chat or terminal) in this room's repository, the way Orca's own + menu launches an agent. It joins the room and waits. ----
  const amenu = $('amenu'), agentBtn = $('agentBtn')
  const setMenu = (open) => { amenu.classList.toggle('open', open); agentBtn.setAttribute('aria-expanded', String(open)) }
  agentBtn.addEventListener('click', (e) => { e.stopPropagation(); setMenu(!amenu.classList.contains('open')) })
  document.addEventListener('click', (e) => { if (!amenu.contains(e.target)) setMenu(false) })
  amenu.addEventListener('click', async (e) => {
    const b = e.target.closest('button[data-agent]'); if (!b) return
    const isCouncil = b.dataset.surface === 'council'
    const label = isCouncil ? `${b.dataset.agent === 'codex' ? 'Codex' : 'Claude'} council member` : `${b.dataset.agent === 'codex' ? 'Codex' : 'Claude Code'} ${b.dataset.surface}`
    const items = amenu.querySelectorAll('button')
    for (const x of items) x.disabled = true
    setMenu(false); setNote(`Starting ${label}…`)
    try {
      if (isCouncil) { await ask('council.start', { agent: b.dataset.agent, model: $('cmodel').value.trim(), effort: $('ceffort').value }, 120000); setNote(`Started a ${label}. It shows up here now and turns live once it reports in.`, 'ok') }
      else { await ask('agent.start', { agent: b.dataset.agent, surface: b.dataset.surface }, 40000); setNote(`Started ${label}. It shows up here once it joins.`, 'ok') }
    }
    catch (err) { setNote(`Could not start ${label}: ${(err && err.message) || err}`, 'bad') }
    finally { for (const x of items) x.disabled = false; refresh() }
  })
  $('jclose').addEventListener('click', () => sheet.classList.remove('open'))
  $('jtabs').addEventListener('click', (e) => { const b = e.target.closest('button[data-f]'); if (!b) return; jfilter = b.dataset.f; jq.value = ''; for (const x of $('jtabs').children) x.classList.toggle('on', x === b); loadList() })
  jq.addEventListener('input', () => { clearTimeout(jtimer); jtimer = setTimeout(loadList, 350) })
  jq.addEventListener('keydown', (e) => { if (e.key === 'Enter') { clearTimeout(jtimer); loadList() } })
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') { sheet.classList.remove('open'); setMenu(false) } })
  void refreshLinked()

  // Custom editor tab: Orca expects the editor to ask for its (empty, read-only) document once.
  try { if (orca.document && orca.document.get) orca.document.get().catch(() => {}) } catch (e) { /* panel surface has no document */ }

  refresh(); setInterval(refresh, 3000)
})()
