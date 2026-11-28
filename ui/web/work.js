// Twine's plain logic: how to read what the assistant sent back, and how routines are kept.
// There is no page code in here (no DOM), so `node ui/dev/work_test.js` can test it, and the page uses the same code.
//
// The assistant's "steps" have no fixed shape: a string, a list of strings, a list of objects, anything. Everything
// here is written so an unknown shape is shown as best it can be, and never throws.
(function (root, factory) {
  if (typeof module === 'object' && module.exports) module.exports = factory();
  else root.Work = factory();
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  /* ---------- small helpers ---------- */

  function clip(text, n) {
    text = String(text);
    return text.length > n ? text.slice(0, n - 1).trimEnd() + '…' : text;
  }

  // Any value as one line of text: strings stay as they are, everything else becomes compact JSON.
  function flat(x) {
    if (typeof x === 'string') return x;
    try {
      const out = JSON.stringify(x);
      return out === undefined ? String(x) : out;
    } catch (e) {
      return String(x);   // circular and other oddities
    }
  }

  const has = (v) => v != null && v !== '';
  const isPlain = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

  /* ---------- the apps and their tools ---------- */

  // The mock workspace's tool names all look like slack_send_message, calendar_create_event, ...
  const TOOL_RE = /\b(?:slack|calendar|email|docs|tasks|reminders|contacts)_[a-z_]+\b/g;
  const TOOL_SPLIT = /\b((?:slack|calendar|email|docs|tasks|reminders|contacts)_[a-z_]+)\b/;
  // The 29 tools of the mock workspace: 12 change something ("did"), 17 only look ("looked"). The same split the
  // engine uses (WRITE_TOOLS in engine/world_tools.py). A name that is on neither list is shown without a tag.
  const WRITE_TOOLS = new Set([
    'slack_send_message', 'slack_schedule_message',
    'calendar_create_event', 'calendar_update_event', 'calendar_cancel_event', 'calendar_respond',
    'email_send', 'email_reply', 'docs_comment', 'tasks_update', 'reminders_create', 'reminders_complete',
  ]);
  const READ_TOOLS = new Set([
    'slack_list_channels', 'slack_read_messages', 'slack_read_thread', 'slack_search_messages',
    'calendar_list_events', 'calendar_get_event', 'calendar_find_free_slots',
    'email_list', 'email_search', 'email_read_thread', 'docs_search', 'docs_read',
    'tasks_list', 'tasks_get', 'tasks_search', 'reminders_list', 'contacts_lookup',
  ]);

  function toolsIn(x) { return flat(x).match(TOOL_RE) || []; }

  // Which apps does one step mention? Looks for tool names anywhere inside it.
  function appsIn(item) {
    return [...new Set(toolsIn(item).map((name) => name.split('_')[0]))];
  }

  // 'calendar_create_event' -> { app: 'calendar', words: 'create event', kind: 'did' }
  function describeTool(name) {
    const [app, ...rest] = name.split('_');
    return { app, words: rest.join(' '), kind: WRITE_TOOLS.has(name) ? 'did' : READ_TOOLS.has(name) ? 'looked' : '' };
  }

  /* ---------- the assistant's steps ---------- */

  // The list of steps, whatever it arrived as. An object wrapping a list (under steps, trace or items) is unwrapped.
  function traceList(trace) {
    if (Array.isArray(trace)) return trace;
    if (trace == null || trace === '') return [];
    if (isPlain(trace)) {
      const inner = ['steps', 'trace', 'items'].map((k) => trace[k]).find(Array.isArray);
      if (inner) return inner;
    }
    return [trace];
  }

  const LABEL_KEYS = ['step', 'action', 'tool', 'name', 'type'];
  const ARG_KEYS = ['args', 'input', 'arguments', 'params'];
  const RESULT_KEYS = ['result_summary', 'result', 'output', 'summary', 'message'];

  function statusOf(o) {
    if (typeof o.ok === 'boolean') return o.ok ? 'worked' : 'failed';
    if (has(o.error) || has(o.err) || o.isError === true) return 'failed';
    const word = String(has(o.status) ? o.status : has(o.outcome) ? o.outcome : '').toLowerCase();
    if (/fail|error|denied|refused|timeout/.test(word)) return 'failed';
    if (/^(ok|success|succeeded|done|complete|completed|worked)$/.test(word)) return 'worked';
    return 'unknown';
  }

  // One step as plain data the page can draw as a card.
  //   { n, title, app, tool, kind: 'looked'|'did'|'', status: 'worked'|'failed'|'unknown', args: [[key, value]], moreArgs, summary }
  function normalizeStep(item, n) {
    const step = { n, title: '', app: '', tool: '', kind: '', status: 'unknown', args: [], moreArgs: 0, summary: '' };
    if (isPlain(item)) {
      const labelKey = LABEL_KEYS.find((k) => has(item[k]));
      const label = labelKey ? flat(item[labelKey]) : '';
      const tool = (label.match(TOOL_RE) || toolsIn(item))[0] || '';
      if (tool) Object.assign(step, { tool }, describeTool(tool));
      step.status = statusOf(item);

      const argKey = ARG_KEYS.find((k) => has(item[k]));
      const resultKey = RESULT_KEYS.find((k) => has(item[k]));
      // The input to the step, then any other fields it came with (nothing the assistant sent is left out).
      const used = new Set([labelKey, argKey, resultKey, 'ok', 'error', 'err', 'isError', 'status', 'outcome']);
      const given = argKey ? (isPlain(item[argKey]) ? Object.entries(item[argKey]) : [['', item[argKey]]]) : [];
      const extras = Object.entries(item).filter(([k, v]) => !used.has(k) && has(v));
      const pairs = given.concat(extras);
      step.args = pairs.slice(0, 6).map(([k, v]) => [k, clip(flat(v), 90)]);
      step.moreArgs = Math.max(0, pairs.length - 6);
      step.summary = resultKey ? clip(flat(item[resultKey]), 240) : has(item.error) ? clip(flat(item.error), 240) : '';

      if (tool) step.title = step.words ? step.words.charAt(0).toUpperCase() + step.words.slice(1) : tool;
      else step.title = clip(label || step.summary || flat(item), 160);
      if (!tool && !label) step.summary = '';   // the summary became the title: do not show it twice
    } else {
      const text = flat(item);
      const tool = toolsIn(text)[0] || '';
      if (tool) Object.assign(step, { tool }, describeTool(tool));
      step.title = clip(text, 300);
    }
    return step;
  }

  // All the steps, plus the tallies the page shows as little stat tiles.
  function normalizeTrace(trace, limit) {
    const list = traceList(trace);
    const steps = list.slice(0, 500).map((it, i) => normalizeStep(it, i + 1));
    const shown = steps.slice(0, limit || 60);
    return {
      total: list.length,
      steps: shown,
      more: list.length - shown.length,
      looked: steps.filter((s) => s.kind === 'looked').length,
      did: steps.filter((s) => s.kind === 'did').length,
      worked: steps.filter((s) => s.status === 'worked').length,
      failed: steps.filter((s) => s.status === 'failed').length,
      apps: [...new Set(list.flatMap(appsIn))],
    };
  }

  /* ---------- the assistant's sources ---------- */

  // Evidence as the assistant returned it (any shape), labelled from the ledger of messages the page sent:
  // { id, text, meta: { app, who, ts } | null }. Nothing is dropped or reworded.
  function normalizeEvidence(raw, ledger) {
    const byId = new Map();
    for (const e of ledger || []) { byId.set(String(e.id), e); if (e.ref) byId.set(String(e.ref), e); }
    const list = Array.isArray(raw) ? raw : (raw == null || raw === '' ? [] : [raw]);
    return list.map((ev) => {
      const obj = isPlain(ev) ? ev : { text: ev };
      const id = obj.message_id == null ? '' : String(obj.message_id);
      const hit = byId.get(id);
      const text = typeof obj.text === 'string' ? obj.text : (obj.text == null ? '' : flat(obj.text));
      return { id, text, meta: hit ? { app: hit.app, who: hit.who, ts: hit.ts } : null };
    });
  }

  // The answer or reply as text (it should be a string; if not, show what it is).
  function asText(x) {
    if (typeof x === 'string') return x;
    if (x == null) return '';
    try { return JSON.stringify(x, null, 2); } catch (e) { return String(x); }
  }

  /* ---------- forgetting: what the page does when the assistant hands over a forget receipt ---------- */

  // A receipt is counts and ids, never text. These are the counts the page may show, in order, with plain words.
  const RECEIPT_COUNTS = [
    ['spans_removed', 'lines'], ['facts_removed', 'facts'], ['derived_removed', 'built from them'],
    ['index_entries_removed', 'search entries'], ['people_removed', 'people'], ['terms_blocked', 'guards up'],
  ];
  function receiptTiles(receipt) {
    const r = isPlain(receipt) ? receipt : {};
    return RECEIPT_COUNTS.filter(([k]) => typeof r[k] === 'number').map(([k, label]) => ({ key: k, label, value: r[k] }));
  }
  // How much was actually removed (the guards do not count: they are not removals). Zero means nothing matched.
  function receiptTotal(receipt) {
    return receiptTiles(receipt).filter((t) => t.key !== 'terms_blocked').reduce((sum, t) => sum + t.value, 0);
  }

  // Hide the messages the assistant says it forgot: from the thread, from every run's sources, from what the page
  // keeps. They stay as an id (a "Forgotten" placeholder) and never as words. Works on any thread shape, in place.
  // Returns how many places were hidden.
  function scrubThread(thread, runs, ids) {
    const gone = new Set((ids || []).map(String));
    let n = 0;
    const items = [].concat(Array.isArray(thread) ? thread : [], Object.values(isPlain(runs) ? runs : {}));
    for (const item of items) {
      if (!isPlain(item) || !isPlain(item.result)) continue;
      if (item.result.id != null && gone.has(String(item.result.id))) {
        item.text = '';
        item.scrubbed = true;
        n += 1;
      }
      for (const src of Array.isArray(item.result.sources) ? item.result.sources : []) {
        if (isPlain(src) && gone.has(String(src.id))) { src.text = ''; src.meta = null; src.forgotten = true; n += 1; }
      }
    }
    return n;
  }

  /* ---------- routines: saved instructions you can run again ---------- */

  // The ready-made one, written the way you would say it to a friend.
  const EVENING_BRIEF = {
    id: 'evening-brief', name: 'Evening brief', builtin: true, mode: 'ask',
    instruction: "Sum up my day for me: what's still pending, what changed, and what I should remember for tomorrow.",
  };

  // A routine is run as a question (Ask, the default) or as a job (Do). The ready-made Evening brief is always an Ask.
  // Anything saved without a mode, or with an odd one, is an Ask.
  function routineMode(routine) {
    return isPlain(routine) && !routine.builtin && routine.mode === 'do' ? 'do' : 'ask';
  }

  // Routines live in the browser only (no scheduler anywhere). `storage` is localStorage, or anything with
  // getItem/setItem. If it is blocked or broken we keep going in memory for this visit.
  function routineStore(storage) {
    const KEY = 'twine.routines.v1';
    let mem = null;

    function read() {
      try {
        const data = JSON.parse(storage.getItem(KEY));
        if (data && Array.isArray(data.items)) {
          return data.items
            .filter((r) => r && typeof r.id === 'string' && typeof r.name === 'string' && typeof r.instruction === 'string')
            .map((r) => ({ ...r, mode: routineMode(r) }));
        }
      } catch (e) { /* missing, corrupt or blocked */ }
      return null;
    }
    function write(items) {
      mem = items;
      try { storage.setItem(KEY, JSON.stringify({ seeded: true, items })); } catch (e) { /* kept in memory */ }
      return items;
    }

    function load() {
      return (mem = read() || mem || write([{ ...EVENING_BRIEF }]));
    }
    // A blank name becomes the first few words of the instruction.
    function tidy(name, instruction, mode) {
      const text = String(instruction == null ? '' : instruction).trim();
      if (!text) return { error: 'Tell me what the routine should do first.' };
      const title = String(name == null ? '' : name).trim() || text.split(/\s+/).slice(0, 4).join(' ');
      return { name: clip(title, 60), instruction: clip(text, 1000), mode: mode === 'do' ? 'do' : 'ask' };
    }
    function add(name, instruction, mode) {
      const t = tidy(name, instruction, mode);
      if (t.error) return { ok: false, error: t.error };
      const routine = { id: 'r' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6), name: t.name, instruction: t.instruction, mode: t.mode };
      write([...load(), routine]);
      return { ok: true, routine };
    }
    function update(id, name, instruction, mode) {
      const t = tidy(name, instruction, mode);
      if (t.error) return { ok: false, error: t.error };
      const items = load();
      if (!items.some((r) => r.id === id)) return { ok: false, error: "I can't find that routine any more." };
      write(items.map((r) => (r.id === id ? { ...r, name: t.name, instruction: t.instruction, mode: r.builtin ? 'ask' : t.mode } : r)));
      return { ok: true };
    }
    function remove(id) { write(load().filter((r) => r.id !== id)); }
    function restoreBrief() {
      const items = load();
      if (!items.some((r) => r.id === EVENING_BRIEF.id)) write([{ ...EVENING_BRIEF }, ...items]);
    }
    return { load, add, update, remove, restoreBrief };
  }

  return {
    clip, flat, traceList, TOOL_SPLIT, appsIn, describeTool, normalizeStep, normalizeTrace, normalizeEvidence,
    asText, EVENING_BRIEF, routineStore, routineMode, WRITE_TOOLS, READ_TOOLS, receiptTiles, receiptTotal, scrubThread,
  };
});
