// Twine demo page. Plain JavaScript, no libraries, nothing loaded from the internet.
//
// The page only ever talks to ui/serve.py (same origin, /api/...). That server takes the calls one at a time
// and passes them on to the assistant and the mock workspace. Everything the assistant sends back is shown
// as text, never as HTML, and nothing here invents assistant words. How the assistant's steps and sources are
// read (and how routines are saved) lives in work.js, which has its own tests.
//
// Sections: 1 helpers · 2 words and settings · 3 state · 4 talking to the server · 5 time · 6 show my work
//           7 drawing the thread · 7b screens · 8 the composer · 9 status and clock · 10 menu and dialog
//           11 routines · 11b memory · 12 running things · 13 start
(function () {
  'use strict';

  const Work = window.Work;

  /* ============================== 1. helpers ============================== */

  const $ = (sel, root = document) => root.querySelector(sel);
  const { clip } = Work;

  // h('div', {class: 'x', onclick: fn}, child, 'text') builds an element. Text goes in as text, never as HTML,
  // because everything the assistant sends back is untrusted.
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
    return el;
  }

  // An icon element. The markup comes from icons.js (our own fixed strings), never from the assistant.
  function ico(name, extra) {
    const span = h('span', { class: 'ico' + (extra ? ' ' + extra : '') });
    span.innerHTML = window.icon(name);
    return span;
  }

  function hydrateIcons(root) {
    root.querySelectorAll('[data-icon]').forEach((el) => {
      el.classList.add('ico');
      el.innerHTML = window.icon(el.dataset.icon);
    });
  }

  /* ============================== 2. words and settings ============================== */

  const MODES = {
    tell: { label: 'Tell', endpoint: '/api/tell', field: 'text', wait: 40000 },
    ask:  { label: 'Ask',  endpoint: '/api/ask',  field: 'question', wait: 40000 },
    do:   { label: 'Do',   endpoint: '/api/do',   field: 'request', wait: 110000 },
  };
  const MODE_ORDER = ['tell', 'ask', 'do'];

  // The helper line and the example in the empty box change with the mode.
  const WORDS = {
    tell: { helper: 'Tell me something to hang on to, change, or let go of.', placeholder: "e.g. I'm switching to decaf from today." },
    ask:  { helper: 'Ask me what I know.', placeholder: 'e.g. What did I say about coffee?' },
    do:   { helper: 'Give me a job to do in your apps.', placeholder: 'e.g. Remind me tomorrow at 9 am to call the bank.' },
  };

  // The seven apps of the organisers' mock workspace (29 tools in all). `does` says what the assistant can do
  // there. `example` is what the Try it button puts in the box (it never sends).
  const APPS = [
    { key: 'slack',     name: 'Slack',     tools: 6, does: 'Read and search channels, send a message, schedule one for later.', example: "What's new in my Slack channels?" },
    { key: 'calendar',  name: 'Calendar',  tools: 7, does: "See what's coming up, find free time, add, move, cancel or reply to events.", example: "What's on my calendar this week?" },
    { key: 'email',     name: 'Email',     tools: 5, does: 'Look through your inbox, read threads, send and reply.', example: 'Which emails still need a reply?' },
    { key: 'docs',      name: 'Docs',      tools: 3, does: 'Search and read docs, and leave comments.', example: 'Which docs were edited recently?' },
    { key: 'tasks',     name: 'Tasks',     tools: 4, does: 'List, find and edit tasks.', example: 'Which tasks are assigned to me?' },
    { key: 'reminders', name: 'Reminders', tools: 3, does: 'Set reminders, see them, tick them off.', example: 'Remind me tomorrow at 9 am to stretch.' },
    { key: 'contacts',  name: 'Contacts',  tools: 1, does: 'Look people up.', example: 'Who is my manager?' },
  ];
  const APP_NAMES = Object.fromEntries(APPS.map((a) => [a.key, a.name]));
  APP_NAMES.chat = 'Chat';

  // The "Try it" cards on the empty Chat screen. Each picks a mode and fills the box; none of them sends.
  // In order they walk through what the demo is about: tell, ask, change, forget, do.
  const STARTERS = [
    { icon: 'tell',  mode: 'tell', title: 'Tell',             desc: 'Give me a fact to keep.',       text: "I'm switching to decaf from today." },
    { icon: 'ask',   mode: 'ask',  title: 'Ask',              desc: 'See what I know.',              text: 'What did I say about coffee?' },
    { icon: 'reset', mode: 'tell', title: 'Change something', desc: 'Fix something you told me.',    text: "Actually, I'm going back to regular coffee." },
    { icon: 'close', mode: 'tell', title: 'Forget something', desc: 'Ask me to let one go.',         text: 'Please forget that I switched to decaf.' },
    { icon: 'do',    mode: 'do',   title: 'Do',               desc: 'Give me a job in your apps.',   text: 'Remind me tomorrow at 9 am to call the bank.' },
  ];

  const TELL_FIRST = 'Tell me something first. I only know what time it is from what you tell me.';
  const EMPTY_TEXT = 'Hmm, that came back empty.';

  /* ============================== 3. state ============================== */

  const S = {
    screen: 'chat',
    mode: 'tell',
    cfg: { user_name: '', user_org: '', brand: 'Twine' },
    status: null,        // the last /api/status we got (null = the demo server did not answer)
    clock: null,         // { wall, at }: the demo clock as of the last status, ticked locally in between
    thread: [],          // what is on screen in Chat: one item per thing you sent
    runs: {},            // routine id -> the latest run of that routine (shown on the Routines screen)
    queue: [],           // items waiting for the one before them
    running: false,
    nextId: 1,
    epoch: null,         // changes when the server starts fresh; a thread from another epoch is dropped
    editing: null,       // the routine being edited, if any
    memory: { state: 'idle' },   // the Memory screen: idle, loading, ready, unavailable or error
  };

  // The thread survives a refresh (sessionStorage). Wrapped in try/catch: it can be blocked or full.
  const STORE_KEY = 'twine.session.v2';
  function save() {
    try { sessionStorage.setItem(STORE_KEY, JSON.stringify({ epoch: S.epoch, thread: S.thread, runs: S.runs, nextId: S.nextId })); } catch (e) { /* fine */ }
  }
  function restore() {
    try { return JSON.parse(sessionStorage.getItem(STORE_KEY) || 'null'); } catch (e) { return null; }
  }

  // Routines are saved in this browser (localStorage), never on a server. See work.js.
  function safeStorage() {
    try { return window.localStorage; } catch (e) { return { getItem() { throw e; }, setItem() { throw e; } }; }
  }
  const routines = Work.routineStore(safeStorage());

  /* ============================== 4. talking to the server ============================== */

  // GET when there is no body, POST (JSON) when there is. Gives up after `wait` ms.
  async function api(path, body, wait) {
    const ctl = new AbortController();
    const timer = setTimeout(() => ctl.abort(), wait || 15000);
    try {
      const init = body === undefined
        ? { signal: ctl.signal }
        : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: ctl.signal };
      const res = await fetch(path, init);
      return await res.json();
    } finally {
      clearTimeout(timer);
    }
  }

  // When the page itself cannot reach the demo server, make the same shape of answer the server would.
  function lostContact(err) {
    if (err && err.name === 'AbortError') {
      return { ok: false, error: 'This is taking too long, so I stopped waiting.', detail: 'The page gave up waiting for the demo server.' };
    }
    return { ok: false, error: "I can't reach the demo page's server. Is it still running?", detail: String(err) };
  }

  /* ============================== 5. time ============================== */

  // Times arrive as 2026-11-14T20:00:09+05:30. We show the clock as written (never converted to your timezone),
  // because the demo clock is the workspace's clock.
  const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  const WALL = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?/;
  const pad = (n) => String(n).padStart(2, '0');

  function wallMs(iso) {
    const m = WALL.exec(iso || '');
    return m ? Date.UTC(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +(m[6] || 0)) : null;
  }
  const fmtDay = (ms) => { const d = new Date(ms); return `${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}`; };
  const fmtHM = (ms) => { const d = new Date(ms); return `${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`; };
  const fmtHMS = (ms) => `${fmtHM(ms)}:${pad(new Date(ms).getUTCSeconds())}`;
  function fmtStamp(iso) { const ms = wallMs(iso); return ms == null ? '' : `${fmtDay(ms)}, ${fmtHM(ms)}`; }
  const fmtTook = (ms) => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);
  const fmtTimer = (sec) => `${Math.floor(sec / 60)}:${pad(sec % 60)}`;

  /* ============================== 6. show my work ============================== */

  // The one under-the-hood view. It sits under every answer and every job reply: where the answer came from,
  // what the assistant did step by step, what the page itself did, and exactly what came back (Show raw).

  function statTile(value, label, icon, tone) {
    return h('div', { class: 'stat' + (tone ? ' ' + tone : '') }, ico(icon, 'ico-sm'), h('b', { text: String(value) }), h('span', { text: label }));
  }

  // Text with the workspace's tool names set in monospace.
  function withTools(text) {
    return String(text).split(Work.TOOL_SPLIT).map((part, i) => (i % 2 ? h('code', { text: part }) : part));
  }

  // One source: the message it came from (id and quote), and who said it and when if this page sent it.
  function sourceCard(src) {
    if (src.forgotten) {
      return h('div', { class: 'chip scrubbed' }, h('span', { class: 'tile' }, ico('close', 'ico-sm')),
        h('span', { class: 'chip-main' }, h('span', { class: 'chip-text', text: `Forgotten · ${src.id}` })));
    }
    const short = clip(src.text, 160);
    const clipped = short !== src.text;
    const who = src.meta ? `${src.meta.who} · ${fmtStamp(src.meta.ts)}` : "wasn't sent from this page";
    const quote = h('span', { class: 'chip-text', text: short ? `“${short}”` : '(no quote)' });
    const more = clipped ? h('span', { class: 'chip-more', text: 'Show more' }) : null;
    const inner = [h('span', { class: 'tile' }, ico(src.meta ? src.meta.app : 'knot', 'ico-sm')),
      h('span', { class: 'chip-main' }, quote,
        h('span', { class: 'chip-meta' }, h('code', { class: 'msg-id', text: src.id || 'no id' }), ` ${who}`), more)];
    if (!clipped) return h('div', { class: 'chip' }, inner);
    const chip = h('button', { type: 'button', class: 'chip', 'aria-expanded': 'false' }, inner);
    chip.addEventListener('click', () => {
      const open = chip.getAttribute('aria-expanded') === 'true';
      chip.setAttribute('aria-expanded', String(!open));
      quote.textContent = open ? `“${short}”` : `“${src.text}”`;
      more.textContent = open ? 'Show more' : 'Show less';
    });
    return chip;
  }

  // One step of the assistant's work, as a card on a timeline: what it was, whether it looked or did, whether it worked.
  function stepCard(s) {
    const badge = s.status === 'worked' ? h('span', { class: 'badge worked' }, ico('check', 'ico-sm'), 'Worked')
      : s.status === 'failed' ? h('span', { class: 'badge failed' }, ico('warning', 'ico-sm'), "Didn't work")
        : h('span', { class: 'badge unknown', text: 'No result shown' });
    const showTool = s.tool && !s.title.includes(s.tool);
    return h('li', { class: 't-step', 'data-status': s.status },
      h('span', { class: 't-node', 'aria-hidden': 'true', text: String(s.n) }),
      h('div', { class: 't-card' },
        h('div', { class: 't-head' },
          s.app ? h('span', { class: 'tile' }, ico(s.app, 'ico-sm')) : null,
          h('span', { class: 't-title' }, s.app ? h('span', { class: 't-app', text: `${APP_NAMES[s.app] || s.app} · ` }) : null, withTools(s.title)),
          s.kind ? h('span', { class: 'tag ' + s.kind, text: s.kind === 'did' ? 'Did' : 'Looked' }) : null,
          badge),
        showTool ? h('code', { class: 't-tool', text: s.tool }) : null,
        s.args.length ? h('dl', { class: 't-args' }, s.args.flatMap(([k, v]) => [h('dt', { text: k || 'input' }), h('dd', { text: v })]),
          s.moreArgs ? h('dt', { text: `…and ${s.moreArgs} more` }) : null) : null,
        s.summary ? h('p', { class: 't-result', text: s.summary }) : null));
  }

  function timeline(trace) {
    if (!trace.total) return h('p', { class: 'steps-none', text: 'Nothing to show here.' });
    return h('ol', { class: 'timeline' }, trace.steps.map(stepCard),
      trace.more > 0 ? h('li', { class: 't-more', text: `…and ${trace.more} more` }) : null);
  }

  // What the page itself did around the call, so nothing happens out of sight.
  function behindTheScenes(r, mode) {
    const row = (label, value) => [h('dt', { text: label }), h('dd', { text: value })];
    return h('dl', { class: 'facts small' },
      row('I sent it as', mode === 'ask' ? 'a question (Ask)' : 'a job (Do)'),
      row('Demo time', fmtStamp(r.ts) || 'unknown'),
      r.workspace ? row('Workspace clock set to', r.ts || 'unknown') : null,
      r.workspace ? row('Workspace address I handed over', r.workspace) : null);
  }

  function rawToggle(raw) {
    const pre = h('pre', { class: 'raw', hidden: true, text: JSON.stringify(raw === undefined ? null : raw, null, 2) });
    const btn = h('button', { type: 'button', class: 'btn btn-small', 'aria-expanded': 'false', text: 'Show raw' });
    btn.addEventListener('click', () => {
      pre.hidden = !pre.hidden;
      btn.textContent = pre.hidden ? 'Show raw' : 'Hide raw';
      btn.setAttribute('aria-expanded', String(!pre.hidden));
    });
    return h('div', { class: 'raw-row' }, btn, pre);
  }

  function workPanel(r, mode) {
    const raw = r.raw || {};
    const trace = Work.normalizeTrace(raw.trace);
    const sources = mode === 'ask' ? r.sources || [] : [];
    const stats = [];
    if (mode === 'ask') stats.push(statTile(sources.length, sources.length === 1 ? 'source' : 'sources', 'docs'));
    stats.push(statTile(trace.total, trace.total === 1 ? 'step' : 'steps', 'chevron'));
    if (trace.looked) stats.push(statTile(trace.looked, 'looked', 'ask'));
    if (trace.did) stats.push(statTile(trace.did, 'did', 'do'));
    if (trace.worked) stats.push(statTile(trace.worked, 'worked', 'check', 'ok'));
    if (trace.failed) stats.push(statTile(trace.failed, "didn't work", 'warning', 'bad'));
    stats.push(statTile(fmtTook(r.ms), 'took', 'clock'));

    return h('details', { class: 'work', open: true },
      h('summary', {}, ico('chevron', 'ico-sm'), h('span', { class: 'work-title', text: 'Show my work' })),
      h('div', { class: 'work-body' },
        h('div', { class: 'stats' }, stats),
        mode === 'ask' ? h('div', {}, h('div', { class: 'section-label', text: 'Where I got this' }),
          sources.length ? h('div', { class: 'chips' }, sources.map(sourceCard))
            : h('span', { class: 'sticker is-empty', text: "I couldn't point to a source for this." })) : null,
        h('div', {}, h('div', { class: 'section-label', text: 'What I did' }), timeline(trace)),
        h('div', {}, h('div', { class: 'section-label', text: 'Behind the scenes' }), behindTheScenes(r, mode)),
        rawToggle(r.raw)));
  }

  /* ============================== 7. drawing the thread ============================== */

  const nodes = new Map();   // item id -> { reply } so one card can be redrawn on its own

  function addTurn(item) {
    const reply = h('div', { class: 'reply' });
    // A message the assistant gave a forget receipt for keeps only its id: no words from it stay on the page.
    const bubble = item.scrubbed ? h('div', { class: 'bubble scrubbed', text: `Forgotten · ${item.result.id}` })
      : h('div', { class: 'bubble pop', text: item.text });
    const el = h('article', { class: 'turn', 'data-mode': item.mode }, bubble, reply);
    nodes.set(item.id, { reply });
    $('#thread').append(el);
    paintReply(item);
  }

  function paintReply(item) {
    const { reply } = nodes.get(item.id);
    let view;
    if (item.state === 'queued' || item.state === 'running') view = pendingView(item);
    else if (item.state === 'error') view = errorCard(item);
    else if (item.mode === 'tell') view = sentSticker(item);
    else if (item.mode === 'ask') view = answerCard(item);
    else view = replyCard(item);
    reply.replaceChildren(view);
  }

  // Redraw one item wherever it lives: in the Chat thread, or under its routine on the Routines screen.
  function paint(item) {
    if (item.routine) drawRoutines(); else paintReply(item);
  }

  const findItem = (id) => S.thread.find((t) => t.id === id) || Object.values(S.runs).find((t) => t.id === id);

  // Waiting. The timer is real elapsed time; no invented steps.
  function pendingView(item) {
    const queued = item.state === 'queued';
    const words = queued ? 'Hang on, finishing the last one first…'
      : item.mode === 'tell' ? 'Sending…' : item.mode === 'ask' ? 'Let me think…' : 'On it, working in your apps…';
    return h('div', { class: 'pending pop' },
      h('span', { class: 'dots', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')),
      h('span', { text: words }),
      queued ? null : h('span', { class: 'when', 'data-timer': item.id, 'aria-hidden': 'true', text: '0:00' }),
      item.mode === 'do' && !queued ? h('span', { text: '(this can take up to 90 seconds)' }) : null);
  }

  // Tell: "Sent" only means the message call came back ok. It says nothing about what was remembered.
  function sentSticker(item) {
    const r = item.result;
    const when = wallMs(r.ts) == null ? '' : fmtHMS(wallMs(r.ts));
    const sticker = h('div', { class: 'sticker pop' }, ico('check', 'ico-sm'), 'Sent',
      h('span', { class: 'small', text: [r.id, when, fmtTook(r.ms)].filter(Boolean).join(' · ') }));
    const receipts = (r.receipts || []).map(receiptCard);
    return receipts.length ? h('div', { class: 'sent-stack' }, sticker, receipts) : sticker;
  }

  // The assistant's own forget receipt: counts only. Playful words appear only when something was actually removed,
  // and never carry anything from what was forgotten.
  function receiptCard(receipt) {
    const tiles = Work.receiptTiles(receipt);
    const removed = Work.receiptTotal(receipt) > 0;
    const guarded = tiles.some((t) => t.key === 'terms_blocked' && t.value > 0);
    return h('div', { class: 'receipt pop' },
      h('div', { class: 'receipt-head' }, ico('check', 'ico-sm'), h('b', { text: 'Receipt from the assistant' }),
        receipt.ts ? h('span', { text: fmtStamp(receipt.ts) }) : null),
      removed ? h('p', { class: 'receipt-line', text: guarded ? "Poof. It's gone, and there are guards up so it can't sneak back in." : "Poof. It's gone." })
        : h('p', { class: 'receipt-line', text: 'Nothing matched, so nothing was removed.' }),
      h('div', { class: 'stats' }, tiles.map((t) => statTile(t.value, t.label, t.key === 'terms_blocked' ? 'warning' : 'close', t.value > 0 && t.key !== 'terms_blocked' ? 'ok' : ''))));
  }

  const bodyOf = (text) => h('div', { class: 'card-body' + (text.trim() ? '' : ' is-empty'), text: text.trim() ? text : EMPTY_TEXT });

  function answerCard(item) {
    const r = item.result;
    return h('div', { class: 'card pop' },
      h('div', { class: 'card-label' }, ico('ask'), "Here's my answer"),
      bodyOf(Work.asText((r.raw || {}).answer)),
      workPanel(r, 'ask'));
  }

  function replyCard(item) {
    const r = item.result;
    const raw = r.raw || {};
    const text = Work.asText(raw.reply != null && raw.reply !== '' ? raw.reply : raw.answer);
    const apps = Work.normalizeTrace(raw.trace).apps;
    return h('div', { class: 'card pop' },
      h('div', { class: 'card-label' }, ico('do'), "Here's my reply"),
      bodyOf(text),
      apps.length ? h('div', {}, h('div', { class: 'section-label', text: 'Apps I used' }),
        h('div', { class: 'apps-used' }, apps.map((a) => h('span', { class: 'app-pill' }, ico(a, 'ico-sm'), APP_NAMES[a] || a)))) : null,
      workPanel(r, 'do'));
  }

  // A routine's reply: a brief card with a coloured header, then the same show-my-work panel.
  function briefCard(item) {
    const r = item.result;
    const raw = r.raw || {};
    const isDo = item.mode === 'do';
    const apps = isDo ? Work.normalizeTrace(raw.trace).apps : [];
    return h('div', { class: 'card brief pop' },
      h('div', { class: 'brief-head' }, ico('repeat'), h('b', { text: item.name }),
        h('span', { text: `${isDo ? 'Job' : 'Brief'} · ${fmtStamp(r.ts)}` })),
      bodyOf(Work.asText(isDo ? (raw.reply != null && raw.reply !== '' ? raw.reply : raw.answer) : raw.answer)),
      apps.length ? h('div', {}, h('div', { class: 'section-label', text: 'Apps I used' }),
        h('div', { class: 'apps-used' }, apps.map((a) => h('span', { class: 'app-pill' }, ico(a, 'ico-sm'), APP_NAMES[a] || a)))) : null,
      workPanel(r, item.mode));
  }

  // Something went wrong: say it plainly, keep the raw cause one click away, offer another try.
  function errorCard(item) {
    const e = item.error || {};
    const again = item.mode === 'tell' ? 'Send it again (might double up)' : 'Try again';
    const details = [e.detail, e.hint].filter(Boolean).join('\n\n');
    const raw = h('pre', { class: 'raw', hidden: true, text: details });
    const showBtn = h('button', { type: 'button', class: 'btn btn-small', 'aria-expanded': 'false', text: 'What happened?' });
    showBtn.addEventListener('click', () => {
      raw.hidden = !raw.hidden;
      showBtn.textContent = raw.hidden ? 'What happened?' : 'Hide that';
      showBtn.setAttribute('aria-expanded', String(!raw.hidden));
    });
    return h('div', { class: 'card error pop' },
      h('div', { class: 'card-label' }, ico('warning'), "Oops, that didn't go through"),
      h('div', { class: 'card-body', text: e.error || 'Something went wrong.' }),
      e.hint ? h('p', { class: 'step-detail', text: e.hint }) : null,
      h('div', { class: 'card-actions' },
        h('button', { type: 'button', class: 'btn', text: again, onclick: () => retry(item) }),
        details ? showBtn : null),
      details ? raw : null);
  }

  function scrollEnd() {
    const sc = $('#chat-scroll');
    sc.scrollTop = sc.scrollHeight;
  }

  function setEmpty(empty) { $('#screen-chat').classList.toggle('is-empty', empty); }

  // Redraw the thread from scratch (after a refresh, or after Start fresh empties it).
  function drawThread() {
    $('#thread').replaceChildren();
    nodes.clear();
    S.thread.forEach((item) => (item.kind === 'replay' ? addGroup(item) : addTurn(item)));
    setEmpty(S.thread.length === 0);
    scrollEnd();
    drawApps();
    drawRoutines();
  }

  /* ============================== 7b. screens: Chat, Apps and Routines ============================== */

  function go(screen) {
    S.screen = screen;
    for (const name of ['chat', 'routines', 'memory', 'apps']) $(`#screen-${name}`).hidden = screen !== name;
    document.querySelectorAll('.nav-item').forEach((btn) => {
      if (btn.dataset.screen === screen) btn.setAttribute('aria-current', 'page'); else btn.removeAttribute('aria-current');
    });
    if (screen === 'apps') drawApps();
    else if (screen === 'routines') drawRoutines();
    else if (screen === 'memory') loadMemory();
    else scrollEnd();
  }

  // How often each app showed up in the steps of the jobs run this session. Counted from the thread, so it
  // survives a refresh and is wiped with Start fresh.
  function appUsage() {
    const use = {};
    for (const item of S.thread) {
      if (item.mode !== 'do' || item.state !== 'done') continue;
      for (const step of Work.traceList((item.result.raw || {}).trace)) {
        for (const app of Work.appsIn(step)) {
          const u = use[app] || (use[app] = { n: 0, last: null });
          u.n += 1;
          if (!u.last || wallMs(item.result.ts) > wallMs(u.last)) u.last = item.result.ts;
        }
      }
    }
    return use;
  }

  function drawApps() {
    if (S.screen !== 'apps') return;
    const use = appUsage();
    const world = S.status && S.status.world;
    const [dotKind, reachText] = !world || world.ok === null ? ['', 'Checking…'] : world.ok ? ['ok', 'Answering'] : ['down', 'Not answering'];
    $('#tiles').replaceChildren(...APPS.map((app) => {
      const u = use[app.key];
      const last = u && wallMs(u.last) != null ? `, most recently at ${fmtHM(wallMs(u.last))}` : '';
      return h('article', { class: 'app-tile', 'data-app': app.key },
        h('div', { class: 'app-tile-head' },
          h('span', { class: 'glyph' }, ico(app.key)),
          h('div', {}, h('h2', { class: 'app-name', text: app.name }),
            h('div', { class: 'reach' }, h('span', { class: 'dot ' + dotKind }), reachText))),
        h('p', { class: 'app-does', text: app.does }),
        h('p', { class: 'app-usage' + (u ? ' is-used' : ''),
          text: u ? `Showed up in ${u.n} ${u.n === 1 ? 'step' : 'steps'} of your jobs so far${last}` : "Haven't used it yet" }),
        h('div', { class: 'app-foot' },
          h('span', { class: 'app-tools', text: `${app.tools} ${app.tools === 1 ? 'tool' : 'tools'}` }),
          h('button', { type: 'button', class: 'btn', onclick: () => tryApp(app) }, ico('do', 'ico-sm'), 'Try it')));
    }));
  }

  // Try it puts a generic example in the Do box and takes you to Chat. You still press send yourself.
  function tryApp(app) {
    go('chat');
    setMode('do');
    box.value = app.example;
    autosize();
    box.focus();
  }

  function drawTryit() {
    $('#tryit-grid').replaceChildren(...STARTERS.map((s) => h('button', { type: 'button', class: 'try-card', 'data-mode': s.mode, onclick: () => fillStarter(s) },
      h('span', { class: 'tile' }, ico(s.icon, 'ico-sm')),
      h('span', {}, h('span', { class: 'try-title', text: s.title }), h('span', { class: 'try-desc', text: s.desc })))));
  }

  function fillStarter(s) {
    go('chat');
    setMode(s.mode);
    box.value = s.text;
    autosize();
    updateNudge();
    box.focus();
  }

  // The tour banner can be dismissed; it stays gone for this tab.
  function drawTour() {
    let gone = false;
    try { gone = sessionStorage.getItem('twine.tour') === 'gone'; } catch (e) { /* fine */ }
    $('#tour').hidden = gone;
  }
  $('#tour-dismiss').addEventListener('click', () => {
    $('#tour').hidden = true;
    try { sessionStorage.setItem('twine.tour', 'gone'); } catch (e) { /* fine */ }
  });

  // The one-row summary on the empty Chat screen.
  function drawAppsRow() {
    $('#apps-row').replaceChildren(
      h('span', { class: 'glyphs' }, APPS.map((a) => h('span', { class: 'glyph', 'data-app': a.key, title: a.name }, ico(a.key)))),
      h('span', { text: 'Seven pretend apps to play with' }),
      h('button', { type: 'button', class: 'link', text: 'Take a look', onclick: () => go('apps') }));
  }

  /* ============================== 8. the composer ============================== */

  const box = $('#box');
  const composer = $('#composer');

  function setMode(mode) {
    const changed = mode !== S.shownMode;
    S.mode = S.shownMode = mode;
    composer.dataset.mode = mode;
    composer.querySelector(`input[value="${mode}"]`).checked = true;
    $('#seg').style.setProperty('--i', MODE_ORDER.indexOf(mode));
    $('#helper').textContent = WORDS[mode].helper;
    box.placeholder = WORDS[mode].placeholder;
    if (changed) drawStarters();   // not on every status refresh: that would steal focus from a chip
    updateNudge();
  }

  // Only in Tell. They put a few words in the box; they never send.
  function drawStarters() {
    const el = $('#starters');
    el.replaceChildren();
    if (S.mode !== 'tell') return;
    for (const [label, lead] of [['Change something', 'Actually, '], ['Forget something', 'Please forget that ']]) {
      el.append(h('button', { type: 'button', class: 'chip-btn', text: label, onclick: () => {
        box.value = lead + box.value;
        autosize();
        box.focus();
        box.setSelectionRange(lead.length, lead.length);
      } }));
    }
  }

  // A line that ends in "?" probably wants Ask. We only suggest it: the person decides which call is made.
  function updateNudge() {
    $('#nudge').hidden = !(S.mode !== 'ask' && box.value.trim().endsWith('?'));
  }
  $('#nudge-switch').addEventListener('click', () => { setMode('ask'); box.focus(); });

  function autosize() {
    box.style.height = 'auto';
    box.style.height = Math.min(box.scrollHeight, 220) + 'px';
  }

  function showNotice(text, kind) {
    const el = $('#notice');
    el.textContent = text;
    el.hidden = false;
    el.dataset.kind = kind || 'warn';
  }
  function hideNotice() { $('#notice').hidden = true; }

  // Ask and Do need a Tell first. A Tell still on its way counts: it will be sent before the one you add now.
  function toldSomething() {
    if (!S.status || S.status.sent > 0) return true;   // unknown status: let the server decide
    return S.thread.some((t) => t.mode === 'tell' && (t.state === 'queued' || t.state === 'running'));
  }

  function submit() {
    const text = box.value.trim();
    if (!text) return;
    if (S.mode !== 'tell' && !toldSomething()) return showNotice(TELL_FIRST);
    hideNotice();
    const item = { id: 't' + S.nextId++, mode: S.mode, text, state: 'queued' };
    S.thread.push(item);
    setEmpty(false);
    addTurn(item);
    box.value = '';
    autosize();
    updateNudge();
    scrollEnd();
    enqueue(item);
    save();
  }

  composer.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
  box.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); submit(); }
  });
  box.addEventListener('input', () => { autosize(); updateNudge(); });
  window.addEventListener('resize', autosize);   // the box is measured, so measure again when the window changes
  composer.addEventListener('change', (e) => { if (e.target.name === 'mode') setMode(e.target.value); });

  // Cmd/Ctrl+1, 2, 3 pick Tell, Ask, Do. (Alt+1, 2, 3 too, for browsers that keep Cmd/Ctrl+number for tabs.)
  window.addEventListener('keydown', (e) => {
    if (!(e.metaKey || e.ctrlKey || e.altKey)) return;
    const i = ['Digit1', 'Digit2', 'Digit3'].indexOf(e.code);
    if (i < 0) return;
    e.preventDefault();
    go('chat');
    setMode(MODE_ORDER[i]);
    box.focus();
  });

  /* ============================== 9. status and clock ============================== */

  // `fresh` makes the server ask the assistant and the workspace again right now (Are we connected?).
  async function pollStatus(fresh) {
    if (document.hidden && S.status && !fresh) return;
    try { S.status = await api('/api/status' + (fresh ? '?fresh=1' : ''), undefined, 8000); } catch (e) { S.status = null; }
    applyStatus();
  }

  // Every 5 seconds, or about once a second while a Practice week runs (it has a live ticker).
  let pollTimer = null;
  function schedulePoll(ms) {
    clearTimeout(pollTimer);
    pollTimer = setTimeout(async () => { await pollStatus(); schedulePoll(replayRunning() ? 800 : 5000); }, ms);
  }

  // The server's session can change under us: Start fresh from another tab, a restart, or our own Practice week.
  // When it does, the thread on this page is no longer true, so it goes (unless the change is our own replay).
  function syncSession(st) {
    if (S.epoch !== null && S.epoch !== st.epoch) {
      const ours = S.ownReplay;
      S.epoch = st.epoch;
      if (!ours) { S.thread = []; S.runs = {}; S.queue = []; S.nextId = 1; drawThread(); save(); }
    }
    if (S.epoch === null) S.epoch = st.epoch;
    if (!st.replay.running) S.ownReplay = false;
    if (st.replay.running && !S.thread.some((t) => t.kind === 'replay')) {   // a Practice week started elsewhere
      S.thread.unshift({ id: 'practice', kind: 'replay' });
      drawThread();
    }
  }

  function applyStatus() {
    const st = S.status;
    const pillDot = $('#pill-dot');
    let kind = '', text;
    if (!st) {
      kind = 'down'; text = 'Demo server is off';
    } else {
      S.cfg = st.config;
      S.clock = { wall: wallMs(st.demo_clock), at: Date.now() };
      if (st.engine.ok === null) text = 'Just a sec…';
      else if (!st.engine.ok) { kind = 'down'; text = "Can't reach your assistant"; }
      else if (!st.world.ok) text = 'Workspace is offline';
      else { kind = 'ok'; text = st.engine.fake ? 'Fake engine (dev)' : 'All good'; }
    }
    pillDot.className = 'dot ' + kind;
    $('#pill-text').textContent = text;
    $('#user-dot').className = 'dot ' + kind;
    $('#user-dot').setAttribute('aria-label', text);
    $('#fake-banner').hidden = !(st && st.engine.fake);   // the real server never sets this

    const { user_name: name, user_org: org, brand } = S.cfg;
    document.title = brand;
    $('#brand-name').textContent = brand;
    $('#greeting').textContent = name ? `Hey ${name}, what should I hold on to?` : 'Hey, what should I hold on to?';
    $('#user-name').textContent = name;
    $('#user-org').textContent = org;
    $('#avatar').textContent = name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('');
    setMode(S.mode);
    tickClock();
    drawApps();        // the apps' "answering" dots follow the status
    if (st) syncSession(st);
    setLocked(replayRunning());
    updateGroup();
  }

  // The demo clock ticks every second on the page, and is corrected by each status.
  function tickClock() {
    if (!S.clock) return;
    const ms = S.clock.wall + (Date.now() - S.clock.at);
    $('#clock-time').textContent = `${fmtDay(ms)} · ${fmtHMS(ms)}`;
  }

  // Elapsed-time counters on the "Let me think..." and "On it..." lines.
  function tickTimers() {
    document.querySelectorAll('[data-timer]').forEach((el) => {
      const item = findItem(el.dataset.timer);
      if (item && item.startedAt) el.textContent = fmtTimer(Math.floor((Date.now() - item.startedAt) / 1000));
    });
  }

  /* ============================== 10. menu and dialog ============================== */

  // `always`: still available while a Practice week runs.
  const MENU = [
    { id: 'fresh',    icon: 'reset',  label: 'Start fresh',       run: startFresh },
    { id: 'practice', icon: 'replay', label: 'Practice week',     run: startPractice },
    { id: 'check',    icon: 'plug',   label: 'Are we connected?', run: connectionCheck, always: true },
  ];

  const menuBtn = $('#menu-btn');
  const menu = $('#menu');

  const replayRunning = () => !!(S.status && S.status.replay && S.status.replay.running);

  function drawMenu() {
    const busy = replayRunning();
    menu.replaceChildren(...MENU.map((m) => h('button', {
      type: 'button', class: 'menu-item', role: 'menuitem', disabled: busy && !m.always,
      onclick: () => { closeMenu(); m.run(); },
    }, ico(m.icon), m.label)));
    if (busy) menu.append(h('p', { class: 'menu-note', text: 'Practice week is in progress.' }));
  }
  function openMenu() {
    drawMenu();
    menu.hidden = false;
    menuBtn.setAttribute('aria-expanded', 'true');
    menu.querySelector('.menu-item:not([disabled])').focus();
  }
  function closeMenu(refocus) {
    menu.hidden = true;
    menuBtn.setAttribute('aria-expanded', 'false');
    if (refocus) menuBtn.focus();
  }
  menuBtn.addEventListener('click', () => (menu.hidden ? openMenu() : closeMenu()));
  document.addEventListener('click', (e) => { if (!menu.hidden && !e.target.closest('.menu-wrap')) closeMenu(); });
  menu.addEventListener('keydown', (e) => {
    const items = [...menu.querySelectorAll('.menu-item:not([disabled])')];
    const at = items.indexOf(document.activeElement);
    if (e.key === 'Escape') { e.preventDefault(); closeMenu(true); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); items[(at + 1) % items.length].focus(); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); items[(at - 1 + items.length) % items.length].focus(); }
  });

  // A small modal. Resolves to the value of the button you pressed, or '' if you closed it.
  const dlg = $('#dialog');
  function showDialog({ title, body, actions, wide }) {
    return new Promise((resolve) => {
      dlg.classList.toggle('wide', !!wide);
      $('#dialog-title').textContent = title;
      $('#dialog-body').replaceChildren(...[].concat(body));
      $('#dialog-actions').replaceChildren(...actions.map((a) =>
        h('button', { type: 'button', class: 'btn' + (a.primary ? ' btn-primary' : ''), text: a.label, onclick: () => dlg.close(a.value) })));
      dlg.returnValue = '';
      dlg.onclose = () => resolve(dlg.returnValue);
      dlg.showModal();
    });
  }

  // Start fresh: the assistant forgets everything, the mock workspace reloads, this page empties.
  async function startFresh() {
    const answer = await showDialog({
      title: 'Start fresh?',
      body: h('p', { text: "This wipes everything you've told me, resets the mock workspace, and clears this chat." }),
      actions: [{ label: 'Never mind', value: '' }, { label: 'Start fresh', value: 'yes', primary: true }],
    });
    if (answer !== 'yes') return;
    let res;
    try { res = await api('/api/reset', {}, 60000); } catch (err) { res = lostContact(err); }
    if (!res.ok) {
      showNotice([res.error, res.hint].filter(Boolean).join(' '), 'error');
      return;
    }
    S.thread = []; S.runs = {}; S.queue = []; S.nextId = 1; S.epoch = res.epoch; S.memory = { state: 'idle' };
    save();
    drawThread();
    setMode('tell');   // Ask and Do need a message first, so Tell is the natural place to begin
    await pollStatus();
    showNotice("All clean. We're starting from scratch.", 'ok');
  }

  // Practice week: start fresh, then replay the sample persona's messages one at a time as if they were live.
  // The server does the sending; this page shows a ticker and locks the box until it ends.
  async function startPractice() {
    const total = S.status && S.status.replay ? S.status.replay.total : 0;
    const answer = await showDialog({
      title: 'Replay the practice week?',
      body: [h('p', { text: `I'll start fresh, then replay ${total || 'the sample'} messages one at a time, as if they were happening live.` }),
        h('p', { class: 'helper', text: "The box stays off until they're all in." })],
      actions: [{ label: 'Never mind', value: '' }, { label: 'Start the practice week', value: 'yes', primary: true }],
    });
    if (answer !== 'yes') return;
    let res;
    try { res = await api('/api/replay/start', {}, 15000); } catch (err) { res = lostContact(err); }
    if (!res.ok) return showNotice([res.error, res.hint].filter(Boolean).join(' '), 'error');
    S.ownReplay = true;   // the fresh start that follows is ours: do not treat it as someone else wiping the session
    S.thread = [{ id: 'practice', kind: 'replay' }]; S.runs = {}; S.queue = []; S.nextId = 1;
    go('chat');
    drawThread();
    save();
    schedulePoll(200);
  }

  async function stopPractice() {
    try { await api('/api/replay/stop', {}, 8000); } catch (err) { /* the next status says what happened */ }
    schedulePoll(200);
  }

  // The Practice week card in the thread. Built once; updateGroup() keeps it current from each status.
  function addGroup(item) {
    const ui = {
      title: h('span'),
      fill: h('i'),
      line: h('p', { class: 'ticker' }),
      stop: h('button', { type: 'button', class: 'btn btn-small', text: 'Stop', onclick: stopPractice }),
      list: h('ul', { class: 'sent-list' }),
      filled: -1,
    };
    ui.bar = h('div', { class: 'bar', role: 'progressbar', 'aria-label': 'Practice week progress', 'aria-valuemin': '0' }, ui.fill);
    ui.fold = h('details', { class: 'fold' },
      h('summary', {}, ico('chevron', 'ico-sm'), 'See what went in'), h('div', { class: 'fold-body' }, ui.list));
    ui.fold.addEventListener('toggle', () => { if (ui.fold.open) fillSent(ui); });
    const reply = h('div', { class: 'reply' }, h('div', { class: 'card pop' },
      h('div', { class: 'card-label' }, ico('replay'), ui.title), ui.bar, ui.line,
      h('div', { class: 'card-actions' }, ui.stop), ui.fold));
    nodes.set(item.id, { reply, ui });
    $('#thread').append(h('article', { class: 'turn' }, reply));
    updateGroup();
  }

  function updateGroup() {
    const node = nodes.get('practice');
    if (!node) return;
    const ui = node.ui;
    const r = (S.status && S.status.replay) || { running: false, n: 0, total: 0, failed: [], current: null, error: null };
    const pct = r.total ? Math.round((r.n / r.total) * 100) : 0;
    ui.title.textContent = `Practice week (${r.total} messages)`;
    ui.fill.style.width = pct + '%';
    ui.bar.setAttribute('aria-valuemax', String(r.total));
    ui.bar.setAttribute('aria-valuenow', String(r.n));
    ui.stop.hidden = !r.running;
    ui.stop.disabled = !!r.stopping;
    ui.stop.textContent = r.stopping ? 'Stopping…' : 'Stop';

    const failed = r.failed.length ? ` ${r.failed.length} couldn't be sent, so I skipped ${r.failed.length === 1 ? 'it' : 'them'} (${r.failed.join(', ')}).` : '';
    let line;
    if (r.error) line = `Practice week stopped early: ${r.error}`;
    else if (r.running && r.current) line = `${r.n + 1} of ${r.total} · ${r.current.id} · ${APP_NAMES[r.current.app] || r.current.app} · ${r.current.text}`;
    else if (r.running) line = 'Starting from scratch…';
    else if (r.n < r.total) line = `Stopped after ${r.n} of ${r.total}.${failed}${forgetNote(r)}`;
    else line = `That was all of them: ${r.n - r.failed.length} of ${r.total} sent.${failed}${forgetNote(r)} Go ahead and ask me something.`;
    ui.line.textContent = line;
    ui.line.classList.toggle('is-error', !!r.error);

    if (ui.fold.open && ui.filled !== r.n) fillSent(ui, r.n);
  }

  // Forget requests that came through in the replay (their lines show as "Forgotten" in the list below).
  const forgetNote = (r) => (r.receipts ? ` ${r.receipts} forget ${r.receipts === 1 ? 'request' : 'requests'} came through, so ${r.receipts === 1 ? 'that message is' : 'those messages are'} hidden here.` : '');

  // The list inside the group: what was sent, from the ledger (this page never invents it).
  async function fillSent(ui, n) {
    let ledger = [];
    try { ledger = (await api('/api/ledger')).ledger || []; } catch (e) { /* leave the list as it was */ }
    ui.filled = n === undefined ? ledger.length : n;
    ui.list.replaceChildren(...ledger.map((e) => e.forgotten ? h('li', {}, h('span', { class: 'tile' }, ico('close', 'ico-sm')), h('span', { class: 'when', text: `Forgotten · ${e.id}` })) : h('li', {},
      h('span', { class: 'tile' }, ico(e.app, 'ico-sm')),
      h('span', {}, h('span', { class: 'when', text: `${fmtStamp(e.ts)} · ` }),
        h('span', { class: e.ok ? '' : 'failed', text: `${e.who}: ${clip(e.text, 80)}${e.ok ? '' : ' (not sent)'}` })))));
  }

  // The box is off while a Practice week runs.
  function setLocked(locked) {
    composer.classList.toggle('is-locked', locked);
    box.disabled = locked;
    $('#send').disabled = locked;
    composer.querySelectorAll('input[name="mode"]').forEach((input) => { input.disabled = locked; });
    if (locked) { showNotice("Practice week is running. The box is off till it's finished.", 'info'); S.lockNotice = true; }
    else if (S.lockNotice) { hideNotice(); S.lockNotice = false; }
  }

  // Are we connected? Where everything is, and whether it answers. Read-only.
  async function connectionCheck() {
    for (;;) {
      await pollStatus(true);
      const answer = await showDialog({
        title: 'Are we connected?', wide: true, body: facts(S.status),
        actions: [{ label: 'Check again', value: 'again' }, { label: 'Close', value: '', primary: true }],
      });
      if (answer !== 'again') return;
    }
  }

  function facts(st) {
    if (!st) return h('p', { text: "I can't reach the demo page's server. Is it still running?" });
    const reach = (ok, ms) => h('span', { class: 'reach' }, h('span', { class: 'dot ' + (ok ? 'ok' : ok === false ? 'down' : '') }),
      ok ? `Answering${ms != null ? ` · ${ms} ms` : ''}` : ok === false ? 'Not answering' : 'Checking…');
    const row = (label, ...value) => [h('dt', { text: label }), h('dd', {}, ...value)];
    return h('dl', { class: 'facts' },
      row('Your assistant', h('code', { text: st.urls.engine }), reach(st.engine.ok, st.engine.ms)),
      row('Is it the fake engine?', st.engine.fake ? 'Yes, the dev-only fake' : 'No'),
      row('Mock workspace', h('code', { text: st.urls.world }), reach(st.world.ok)),
      row('Where your assistant finds the workspace', h('code', { text: st.urls.world_public })),
      row('Demo clock', st.demo_clock),
      row('Workspace clock', st.world.clock || 'unknown'),
      row('What time your assistant thinks it is', st.last_ts || 'Nothing yet. Tell me something first.'));
  }

  /* ============================== 11. routines ============================== */

  // A routine is a name and an instruction in plain words. Run now sends the instruction as a question (Ask)
  // and shows the reply as a brief. Nothing runs on a schedule.

  function routineNote(text, kind) {
    const el = $('#routines-notice');
    el.textContent = text;
    el.hidden = !text;
    el.dataset.kind = kind || 'warn';
  }

  function runView(item) {
    if (item.state === 'queued' || item.state === 'running') return pendingView(item);
    if (item.state === 'error') return errorCard(item);
    return briefCard(item);
  }

  function routineCard(r) {
    const run = S.runs[r.id];
    const busy = run && (run.state === 'queued' || run.state === 'running');
    return h('article', { class: 'routine' },
      h('div', { class: 'routine-head' },
        h('span', { class: 'glyph' }, ico('repeat')),
        h('h2', { class: 'app-name', text: r.name }),
        h('span', { class: 'tag ' + (Work.routineMode(r) === 'do' ? 'did' : 'looked'), text: Work.routineMode(r) === 'do' ? 'Do' : 'Ask' }),
        r.builtin ? h('span', { class: 'tag ready', text: 'Ready-made' }) : null),
      h('p', { class: 'routine-text', text: r.instruction }),
      h('div', { class: 'card-actions' },
        h('button', { type: 'button', class: 'btn btn-primary', disabled: busy, onclick: () => runRoutine(r) }, ico('replay', 'ico-sm'), 'Run now'),
        h('button', { type: 'button', class: 'btn', text: 'Edit', onclick: () => startEdit(r) }),
        h('button', { type: 'button', class: 'btn', text: 'Delete', onclick: () => deleteRoutine(r) })),
      run ? h('div', { class: 'routine-run', 'data-mode': run.mode }, runView(run)) : null);
  }

  function drawRoutines() {
    if (S.screen !== 'routines') return;
    const list = routines.load();
    $('#routine-list').replaceChildren(...(list.length ? list.map(routineCard) : [
      h('div', { class: 'empty-card' }, h('b', { text: 'No routines yet.' }),
        h('span', { text: 'Want the Evening brief back? Or make your own below.' }),
        h('button', { type: 'button', class: 'btn', text: 'Bring back the Evening brief', onclick: () => { routines.restoreBrief(); drawRoutines(); } }))]));
  }

  function runRoutine(r) {
    if (replayRunning()) return routineNote('Practice week is still running. Give it a moment.');
    if (!toldSomething()) return routineNote(TELL_FIRST);
    routineNote('');
    const item = { id: 'x' + S.nextId++, mode: Work.routineMode(r), routine: r.id, name: r.name, text: r.instruction, state: 'queued' };
    S.runs[r.id] = item;
    drawRoutines();
    enqueue(item);
    save();
  }

  const form = $('#routine-form');
  const modeRadios = () => [...form.querySelectorAll('input[name="routine-mode"]')];
  const pickedMode = () => (modeRadios().find((i) => i.checked) || { value: 'ask' }).value;
  function showModeHelp() {
    $('#routine-helper').textContent = pickedMode() === 'do'
      ? "Write it like you'd ask a friend. When you press Run now, I'll send it as a job and work in your apps. That can change things in the mock workspace."
      : "Write it like you'd ask a friend. When you press Run now, I'll send it as a question and show you a brief.";
  }
  form.addEventListener('change', (e) => { if (e.target.name === 'routine-mode') showModeHelp(); });
  function resetForm() {
    S.editing = null;
    form.reset();
    modeRadios().forEach((i) => { i.disabled = false; });
    showModeHelp();
    $('#routine-form-title').textContent = 'Make your own';
    $('#routine-save').textContent = 'Save routine';
    $('#routine-cancel').hidden = true;
  }
  function startEdit(r) {
    S.editing = r.id;
    $('#routine-name').value = r.name;
    $('#routine-text').value = r.instruction;
    modeRadios().forEach((i) => { i.checked = i.value === Work.routineMode(r); i.disabled = !!r.builtin; });   // the Evening brief stays an Ask
    showModeHelp();
    $('#routine-form-title').textContent = 'Edit routine';
    $('#routine-save').textContent = 'Save changes';
    $('#routine-cancel').hidden = false;
    form.scrollIntoView({ block: 'center' });
    $('#routine-text').focus();
  }
  form.addEventListener('submit', (e) => {
    e.preventDefault();
    const name = $('#routine-name').value, text = $('#routine-text').value;
    const res = S.editing ? routines.update(S.editing, name, text, pickedMode()) : routines.add(name, text, pickedMode());
    if (!res.ok) return routineNote(res.error);
    resetForm();
    drawRoutines();
    routineNote("Added to the list above.", 'ok');
  });
  $('#routine-cancel').addEventListener('click', resetForm);
  showModeHelp();

  async function deleteRoutine(r) {
    const answer = await showDialog({
      title: `Delete "${r.name}"?`,
      body: h('p', { text: "It's gone from this browser. You can always make it again." }),
      actions: [{ label: 'Keep it', value: '' }, { label: 'Delete', value: 'yes', primary: true }],
    });
    if (answer !== 'yes') return;
    routines.remove(r.id);
    delete S.runs[r.id];
    if (S.editing === r.id) resetForm();
    save();
    drawRoutines();
  }

  /* ============================== 11b. memory ============================== */

  // A read-only look at what the assistant holds, from the views it offers for exactly this. Nothing here can be
  // edited or deleted. If this assistant has no such views, the screen says so and shows nothing.

  async function loadMemory() {
    S.memory = { state: 'loading' };
    drawMemory();
    let res;
    try { res = await api('/api/memory', undefined, 30000); } catch (err) { res = lostContact(err); }
    S.memory = !res.ok ? { state: 'error', error: res } : !res.available ? { state: 'unavailable' } : { state: 'ready', data: res };
    drawMemory();
  }

  const ORIGINS = { user_typed: 'You told me', user_action: 'You did it', inbound: 'Someone else', assistant: 'From me', pasted: 'Pasted in' };

  function memoryItem(it) {
    const o = it && typeof it === 'object' && !Array.isArray(it) ? it : { value: it };
    const title = [o.subject, o.slot].filter((x) => x != null && x !== '').join(' · ') || 'Something I hold';
    const status = String(o.status == null ? '' : o.status);
    const origin = ORIGINS[o.origin] || (o.origin ? String(o.origin) : '');
    return h('article', { class: 'mem-item', 'data-status': status },
      h('div', { class: 't-head' },
        h('b', { class: 't-title', text: title }),
        status ? h('span', { class: status === 'current' ? 'badge worked' : status === 'planned' ? 'tag looked' : 'badge unknown', text: status }) : null,
        o.private ? h('span', { class: 'tag did', text: 'Private' }) : null),
      h('p', { class: 'mem-value', text: Work.asText(o.value) }),
      h('div', { class: 'chip-meta' },
        o.source_msg ? h('code', { class: 'msg-id', text: String(o.source_msg) }) : null,
        [origin, o.importance != null ? `importance ${o.importance}` : '', o.quote ? `“${clip(String(o.quote), 120)}”` : ''].filter(Boolean).join(' · ')));
  }

  function memoryReceipt(r) {
    return h('li', { class: 'mem-receipt' },
      h('span', { class: 'chip-meta' }, `Receipt ${r.id != null ? r.id : ''}`, r.ts ? ` · ${fmtStamp(r.ts)}` : '', r.request_msg ? ` · asked in ${r.request_msg}` : ''),
      h('div', { class: 'stats' }, Work.receiptTiles(r).map((t) => statTile(t.value, t.label, t.key === 'terms_blocked' ? 'warning' : 'close'))));
  }

  function drawMemory() {
    if (S.screen !== 'memory') return;
    const body = $('#memory-body');
    const m = S.memory;
    if (m.state === 'loading') return body.replaceChildren(h('p', { class: 'steps-none', text: 'Taking a look…' }));
    if (m.state === 'unavailable') return body.replaceChildren(h('div', { class: 'empty-card' }, h('b', { text: 'Nothing to look at yet.' }),
      h('span', { text: "This assistant doesn't have a memory view, so there's nothing for me to show here." })));
    if (m.state === 'error') return body.replaceChildren(h('div', { class: 'card error' }, h('div', { class: 'card-label' }, ico('warning'), "Oops, I couldn't take a look"),
      h('div', { class: 'card-body', text: m.error.error || 'Something went wrong.' }), m.error.detail ? h('pre', { class: 'raw', text: m.error.detail }) : null));
    if (m.state !== 'ready') return body.replaceChildren();
    const d = m.data;
    const counts = (d.state && d.state.counts) || {};
    const tiles = [['open_facts', 'held now', 'docs'], ['closed_facts', 'outdated', 'clock'], ['cancelled_facts', 'cancelled', 'close'],
      ['people', 'people', 'contacts'], ['tombstones', 'forget receipts', 'reset'], ['instructions_dropped', 'instructions ignored', 'warning']]
      .filter(([k]) => typeof counts[k] === 'number').map(([k, label, icon]) => statTile(counts[k], label, icon));
    const shown = d.items.slice(0, 100);
    body.replaceChildren(
      h('div', { class: 'stats' }, tiles, d.state && d.state.now ? h('span', { class: 'chip-meta', text: `The assistant thinks it's ${fmtStamp(d.state.now)}.` }) : null),
      h('div', {}, h('div', { class: 'section-label', text: "What I'm holding on to" }),
        shown.length ? h('div', { class: 'mem-list' }, shown.map(memoryItem), d.items.length > shown.length ? h('p', { class: 'steps-none', text: `…and ${d.items.length - shown.length} more` }) : null)
          : h('p', { class: 'steps-none', text: "I'm not holding on to anything yet. Tell me something!" })),
      d.receipts.length ? h('div', {}, h('div', { class: 'section-label', text: 'Forget receipts' }),
        h('p', { class: 'steps-none', text: 'Counts only. The assistant never shows what it let go of.' }),
        h('ul', { class: 'mem-receipts' }, d.receipts.map(memoryReceipt))) : null);
  }
  $('#memory-refresh').addEventListener('click', loadMemory);

  /* ============================== 12. running things, one at a time ============================== */

  function enqueue(item) { S.queue.push(item); pump(); }

  async function pump() {
    if (S.running) return;
    const item = S.queue.shift();
    if (!item) return;
    S.running = true;
    try { await run(item); } finally { S.running = false; pump(); }
  }

  async function run(item) {
    item.state = 'running';
    item.startedAt = Date.now();
    paint(item);
    const mode = MODES[item.mode];
    let res, scrubbed = false;
    try { res = await api(mode.endpoint, { [mode.field]: item.text }, mode.wait); } catch (err) { res = lostContact(err); }

    if (res.ok) {
      item.state = 'done';
      // `raw` is exactly what the assistant sent back (the server passes it along untouched).
      const raw = res.raw || { answer: res.answer, evidence: res.evidence, trace: res.trace, reply: res.reply };
      if (item.mode === 'tell') {
        const forget = res.forget || { new: [], scrubbed: [] };
        item.result = { id: res.id, ts: res.ts, ms: res.ms, receipts: forget.new };
        if (S.status) S.status.sent += 1;
        // The assistant named messages it forgot: hide them everywhere the page keeps them.
        if (forget.scrubbed.length) { Work.scrubThread(S.thread, S.runs, forget.scrubbed); scrubbed = true; }
      } else if (item.mode === 'ask') {
        item.result = { raw, ms: res.ms, ts: res.ts, sources: await sourcesFor(raw.evidence) };
      } else {
        item.result = { raw, ms: res.ms, ts: res.ts, workspace: res.workspace };
      }
    } else if (res.code === 'tell_first') {
      // The server has no message of ours (it was restarted). Take the card back and say why.
      if (item.routine) {
        delete S.runs[item.routine];
        routineNote(res.error);
        drawRoutines();
      } else {
        S.thread = S.thread.filter((t) => t !== item);
        box.value = item.text;
        autosize();
        drawThread();
        showNotice(res.error);
      }
      return;
    } else {
      item.state = 'error';
      item.error = res;
      pollStatus();   // the dot should show it quickly if something is down
    }
    delete item.startedAt;
    paint(item);
    if (scrubbed) drawThread();   // hidden messages must disappear from the screen, not just from storage
    else if (!item.routine) scrollEnd();
    drawApps();
    if (S.screen === 'memory') loadMemory();   // what the assistant holds may have just changed
    save();
  }

  // Label each source with what this page knows about the message: its app, who said it, when.
  async function sourcesFor(evidence) {
    let ledger = [];
    try { ledger = (await api('/api/ledger')).ledger || []; } catch (e) { /* sources fall back to the bare id */ }
    return Work.normalizeEvidence(evidence, ledger);
  }

  function retry(item) {
    item.state = 'queued';
    item.error = null;
    item.result = null;
    paint(item);
    enqueue(item);
    save();
  }

  /* ============================== 13. start ============================== */

  async function boot() {
    hydrateIcons(document);
    document.querySelectorAll('.nav-item').forEach((btn) => btn.addEventListener('click', () => go(btn.dataset.screen)));
    drawAppsRow();
    drawTryit();
    drawTour();
    setMode('tell');
    autosize();
    await pollStatus();

    // Bring back this tab's thread, unless the server started fresh since (then it is not true any more).
    const saved = restore();
    S.epoch = S.status ? S.status.epoch : null;
    if (saved && saved.thread && (!S.status || saved.epoch === S.status.epoch)) {
      S.thread = saved.thread;
      S.runs = saved.runs || {};
      S.nextId = saved.nextId || S.thread.length + 1;
      // Anything still in flight when the page closed is lost.
      for (const item of [...S.thread, ...Object.values(S.runs)]) {
        if (item.state === 'queued' || item.state === 'running') {
          item.state = 'error';
          item.error = { error: "The page reloaded while this was on its way, so I'm not sure it went through." };
        }
      }
    }
    drawThread();
    save();

    schedulePoll(replayRunning() ? 800 : 5000);
    setInterval(() => { tickClock(); tickTimers(); }, 1000);
    box.focus();
  }

  boot();
})();
