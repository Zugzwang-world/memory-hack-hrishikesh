// Tests for ui/web/work.js (the show-your-work reader and the routine store). Plain node, no packages.
//   node ui/dev/work_test.js        (ui/dev/smoke.py runs this too)
const assert = require('assert');
const W = require('../web/work.js');

let passed = 0, total = 0;
function check(name, fn) {
  total += 1;
  try { fn(); passed += 1; console.log('  ok    ' + name); } catch (e) { console.log('  FAIL  ' + name + '   <- ' + e.message); }
}

console.log('\nreading the assistant\'s steps (any shape, never a crash)');
const weird = [undefined, null, '', 0, 42, true, 'just a string', [], ['a', 'b'], {}, { x: 1 }, [1, null, [2, 3], {}],
  { tool: 'calendar_create_event' }, { steps: ['one', 'two'] }, [{ tool: 7, args: 'text', ok: 'maybe' }]];
check('every odd shape is read without throwing', () => {
  for (const w of weird) { const t = W.normalizeTrace(w); assert(Array.isArray(t.steps)); assert(typeof t.total === 'number'); }
});
check('a circular object does not throw', () => { const a = { tool: 'docs_read' }; a.self = a; W.normalizeTrace([a, 'x']); });
check('nothing at all is zero steps', () => { assert.strictEqual(W.normalizeTrace(undefined).total, 0); assert.strictEqual(W.normalizeTrace('').total, 0); });
check('a single string is one step', () => { const t = W.normalizeTrace('looked at my messages'); assert.strictEqual(t.total, 1); assert.strictEqual(t.steps[0].title, 'looked at my messages'); });
check('a list of strings is one step each', () => assert.strictEqual(W.normalizeTrace(['a', 'b', 'c']).total, 3));
check('an object that wraps a list (under steps) is unwrapped', () => assert.strictEqual(W.normalizeTrace({ steps: ['a', 'b'] }).total, 2));

console.log('\nthe step shape engine/world.py records: {tool, args, ok, result_summary}');
const trace = [
  { tool: 'calendar_list_events', args: { start: '2026-11-15', end: '2026-11-16' }, ok: true, result_summary: '3 events' },
  { tool: 'calendar_create_event', args: { title: 'Dentist', start: '2026-11-16T10:00' }, ok: true, result_summary: '{"id":"evt_9"}' },
  { tool: 'slack_send_message', args: { to: '#general', text: 'hi' }, ok: false, result_summary: 'unknown channel' },
  'wrote the reply',
];
const nt = W.normalizeTrace(trace);
check('a tool step becomes a card with app, action, args and result', () => {
  const s = nt.steps[1];
  assert.strictEqual(s.app, 'calendar'); assert.strictEqual(s.title, 'Create event'); assert.strictEqual(s.tool, 'calendar_create_event');
  assert.deepStrictEqual(s.args[0], ['title', 'Dentist']); assert.strictEqual(s.summary, '{"id":"evt_9"}');
});
check('reads are marked looked and changes are marked did', () => {
  assert.strictEqual(nt.steps[0].kind, 'looked'); assert.strictEqual(nt.steps[1].kind, 'did'); assert.strictEqual(nt.steps[2].kind, 'did');
});
check('ok: true is worked and ok: false is failed', () => {
  assert.strictEqual(nt.steps[0].status, 'worked'); assert.strictEqual(nt.steps[2].status, 'failed'); assert.strictEqual(nt.steps[3].status, 'unknown');
});
check('the tallies add up', () => {
  assert.deepStrictEqual([nt.total, nt.looked, nt.did, nt.worked, nt.failed], [4, 1, 2, 2, 1]);
  assert.deepStrictEqual(nt.apps.sort(), ['calendar', 'slack']);
});
check('other fields on a step are shown too, not dropped', () => {
  const s = W.normalizeStep({ step: 'search', query: 'payments', matches: 3 }, 1);
  assert.deepStrictEqual(s.args, [['query', 'payments'], ['matches', '3']]);
});
check('an error field marks a step failed even without ok', () => assert.strictEqual(W.normalizeStep({ tool: 'docs_read', error: 'not found' }, 1).status, 'failed'));
check('a status word is understood', () => {
  assert.strictEqual(W.normalizeStep({ step: 'x', status: 'success' }, 1).status, 'worked');
  assert.strictEqual(W.normalizeStep({ step: 'x', status: 'failed' }, 1).status, 'failed');
});
check('the label comes from the first of step, action, tool, name, type', () => {
  assert.strictEqual(W.normalizeStep({ type: 'think', name: 'plan', action: 'weigh options' }, 1).title, 'weigh options');
});
check('a long list is cut at 60 with a count of the rest', () => {
  const t = W.normalizeTrace(Array.from({ length: 200 }, (_, i) => 'step ' + i));
  assert.strictEqual(t.steps.length, 60); assert.strictEqual(t.more, 140); assert.strictEqual(t.total, 200);
});
check('long text is clipped, not dropped', () => assert(W.normalizeStep({ step: 'x'.repeat(1000) }, 1).title.length <= 160));
console.log('\nthe 29 workspace tools: exactly 12 change things');
const WRITE_12 = ['slack_send_message', 'slack_schedule_message', 'calendar_create_event', 'calendar_update_event', 'calendar_cancel_event',
  'calendar_respond', 'email_send', 'email_reply', 'docs_comment', 'tasks_update', 'reminders_create', 'reminders_complete'];
const READ_17 = ['slack_list_channels', 'slack_read_messages', 'slack_read_thread', 'slack_search_messages', 'calendar_list_events',
  'calendar_get_event', 'calendar_find_free_slots', 'email_list', 'email_search', 'email_read_thread', 'docs_search', 'docs_read',
  'tasks_list', 'tasks_get', 'tasks_search', 'reminders_list', 'contacts_lookup'];
check('there are 12 changing tools and 17 looking tools, 29 in all, no name twice', () => {
  assert.strictEqual(WRITE_12.length, 12); assert.strictEqual(READ_17.length, 17); assert.strictEqual(new Set([...WRITE_12, ...READ_17]).size, 29);
});
check('exactly the 12 changing tools (full names) are "did"', () => {
  for (const n of WRITE_12) assert.strictEqual(W.describeTool(n).kind, 'did', n);
  assert.deepStrictEqual([...W.WRITE_TOOLS].sort(), [...WRITE_12].sort());
});
check('the other 17 are "looked"', () => {
  for (const n of READ_17) assert.strictEqual(W.describeTool(n).kind, 'looked', n);
  assert.deepStrictEqual([...W.READ_TOOLS].sort(), [...READ_17].sort());
});
check('a made-up tool name gets no tag instead of a guess', () => assert.strictEqual(W.describeTool('email_teleport').kind, ''));
check('a step built from each of the 29 tools gets the right tag', () => {
  for (const n of WRITE_12) assert.strictEqual(W.normalizeStep({ tool: n, ok: true }, 1).kind, 'did', n);
  for (const n of READ_17) assert.strictEqual(W.normalizeStep({ tool: n, ok: true }, 1).kind, 'looked', n);
});
check('a tool name inside a plain string still marks the app', () => {
  const s = W.normalizeStep('called slack_search_messages for "payments"', 1);
  assert.strictEqual(s.app, 'slack'); assert.strictEqual(s.kind, 'looked');
});
check('apps are found anywhere inside a step', () => assert.deepStrictEqual(W.appsIn({ a: { b: 'email_reply sent' } }), ['email']));

console.log('\nreading the assistant\'s sources');
const ledger = [{ id: 'm003', app: 'slack', who: '@deepa', ts: '2026-11-02T09:17:00+05:30', ref: 'm_ax00508' }, { id: 'u0001', app: 'chat', who: 'You', ts: '2026-11-14T20:00:09+05:30' }];
check('evidence is labelled from what the page sent (by id or by the message\'s own id)', () => {
  const ev = W.normalizeEvidence([{ message_id: 'm003', text: 'Settlement ran clean' }, { message_id: 'm_ax00508', text: 'same one' }], ledger);
  assert.strictEqual(ev[0].meta.who, '@deepa'); assert.strictEqual(ev[1].meta.app, 'slack'); assert.strictEqual(ev[0].text, 'Settlement ran clean');
});
check('an id the page never sent has no label but keeps its id and text', () => {
  const ev = W.normalizeEvidence([{ message_id: 'zz9', text: 'old' }], ledger);
  assert.strictEqual(ev[0].meta, null); assert.strictEqual(ev[0].id, 'zz9'); assert.strictEqual(ev[0].text, 'old');
});
check('odd evidence shapes never throw and are never dropped', () => {
  for (const w of [undefined, null, 'a quote', { message_id: 1 }, [null, 5, 'x', { text: { a: 1 } }]]) W.normalizeEvidence(w, ledger);
  assert.strictEqual(W.normalizeEvidence('a quote', ledger).length, 1); assert.strictEqual(W.normalizeEvidence([], ledger).length, 0);
});

console.log('\nforgetting: receipts and hiding');
const receipt = { id: 1, request_msg: 'u0003', spans_removed: 2, facts_removed: 3, derived_removed: 1, index_entries_removed: 4, people_removed: 0, terms_blocked: 6, facts_reopened: 0 };
check('a receipt becomes counts with plain words, in order', () => {
  const t = W.receiptTiles(receipt);
  assert.deepStrictEqual(t.map((x) => x.label), ['lines', 'facts', 'built from them', 'search entries', 'people', 'guards up']);
  assert.deepStrictEqual(t.map((x) => x.value), [2, 3, 1, 4, 0, 6]);
});
check('a receipt is "above zero" only when something was removed (guards alone do not count)', () => {
  assert.strictEqual(W.receiptTotal(receipt), 10);
  assert.strictEqual(W.receiptTotal({ spans_removed: 0, facts_removed: 0, derived_removed: 0, terms_blocked: 5 }), 0);
});
check('odd receipts never throw and show only numbers', () => {
  for (const r of [null, undefined, 'text', [], { spans_removed: 'many' }, { quote: 'Biscuit' }]) { W.receiptTiles(r); W.receiptTotal(r); }
  assert.deepStrictEqual(W.receiptTiles({ spans_removed: 'many', quote: 'Biscuit' }), []);
});
function sampleThread() {
  return [
    { id: 't1', mode: 'tell', text: 'My cat is called Biscuit', state: 'done', result: { id: 'u0001', ts: 'x', ms: 3 } },
    { id: 't2', mode: 'tell', text: 'Please forget that my cat was called Biscuit', state: 'done', result: { id: 'u0003', ts: 'x', ms: 3, receipts: [receipt] } },
    { id: 't3', mode: 'ask', text: 'What is my cat called?', state: 'done', result: { raw: { answer: 'Waffles' }, sources: [
      { id: 'u0003', text: 'Please forget that my cat was called Biscuit', meta: { app: 'chat', who: 'You', ts: 'x' } },
      { id: 'u0002', text: 'Waffles now', meta: { app: 'chat', who: 'You', ts: 'x' } }] } },
    { id: 't4', kind: 'replay' }, null, { id: 't5', result: null },
  ];
}
check('the messages a receipt names are blanked everywhere, and only those', () => {
  const thread = sampleThread(), runs = { r1: { id: 'x1', mode: 'ask', routine: 'r1', result: { sources: [{ id: 'u0003', text: 'Biscuit again', meta: null }] } } };
  const n = W.scrubThread(thread, runs, ['u0003']);
  assert.strictEqual(n, 3);
  assert.strictEqual(thread[1].text, ''); assert.strictEqual(thread[1].scrubbed, true);
  assert.strictEqual(thread[2].result.sources[0].forgotten, true); assert.strictEqual(thread[2].result.sources[0].text, '');
  assert.strictEqual(runs.r1.result.sources[0].text, '');
  assert.strictEqual(thread[0].text, 'My cat is called Biscuit');   // not named by the receipt, so not touched
  assert.strictEqual(thread[2].result.sources[1].text, 'Waffles now');
});
check('after hiding, the forgotten request\'s words are nowhere in what the page keeps', () => {
  const thread = sampleThread(); W.scrubThread(thread, {}, ['u0003']);
  const kept = JSON.stringify(thread);
  assert(!kept.includes('Please forget')); assert(!kept.includes('was called Biscuit'));
});
check('hiding handles odd threads and ids without throwing', () => {
  assert.strictEqual(W.scrubThread(null, undefined, ['u1']), 0); assert.strictEqual(W.scrubThread([], {}, null), 0);
  assert.strictEqual(W.scrubThread(sampleThread(), {}, []), 0);
});

console.log('\nroutines');
function fakeStorage() { const m = {}; return { getItem: (k) => (k in m ? m[k] : null), setItem: (k, v) => { m[k] = v; }, m }; }
check('the Evening brief is ready-made, in friendly words', () => {
  const b = W.EVENING_BRIEF; assert.strictEqual(b.name, 'Evening brief');
  for (const word of ['Sum up my day', 'pending', 'changed', 'remember', 'tomorrow']) assert(b.instruction.includes(word), word);
});
check('a first visit starts with the Evening brief', () => {
  const r = W.routineStore(fakeStorage()).load(); assert.strictEqual(r.length, 1); assert.strictEqual(r[0].name, 'Evening brief');
});
check('a routine has a name and plain-words instruction, and can be added', () => {
  const s = fakeStorage(), store = W.routineStore(s);
  const res = store.add('Monday plan', 'What is on my plate this week?');
  assert(res.ok); assert.strictEqual(res.routine.name, 'Monday plan'); assert.strictEqual(store.load().length, 2);
  assert.strictEqual(W.routineStore(s).load().length, 2);   // saved, so a fresh store sees it
});
check('a blank name becomes the first words of the instruction', () => {
  assert.strictEqual(W.routineStore(fakeStorage()).add('', 'Who do I owe a reply to today').routine.name, 'Who do I owe');
});
check('an empty instruction is refused politely', () => {
  const res = W.routineStore(fakeStorage()).add('Empty', '   '); assert.strictEqual(res.ok, false); assert(res.error.length > 0);
});
check('a routine can be edited and deleted', () => {
  const store = W.routineStore(fakeStorage()); const id = store.add('A', 'one').routine.id;
  assert(store.update(id, 'B', 'two').ok); assert.strictEqual(store.load().find((r) => r.id === id).name, 'B');
  store.remove(id); assert(!store.load().some((r) => r.id === id));
});
check('a routine runs as Ask by default, or as Do when you pick Do', () => {
  const store = W.routineStore(fakeStorage());
  const ask = store.add('Plan', 'What is on my plate?').routine, job = store.add('Stretch', 'Remind me tomorrow at 9 am to stretch.', 'do').routine;
  assert.strictEqual(ask.mode, 'ask'); assert.strictEqual(job.mode, 'do');
  assert.strictEqual(W.routineMode(ask), 'ask'); assert.strictEqual(W.routineMode(job), 'do');
});
check('the mode is saved, can be edited, and survives a reload', () => {
  const s = fakeStorage(), store = W.routineStore(s); const id = store.add('A', 'one', 'do').routine.id;
  assert.strictEqual(W.routineStore(s).load().find((r) => r.id === id).mode, 'do');
  store.update(id, 'A', 'one', 'ask'); assert.strictEqual(W.routineStore(s).load().find((r) => r.id === id).mode, 'ask');
});
check('the Evening brief stays an Ask, whatever anyone tries', () => {
  const store = W.routineStore(fakeStorage());
  assert.strictEqual(W.routineMode(W.EVENING_BRIEF), 'ask');
  store.update('evening-brief', 'Evening brief', W.EVENING_BRIEF.instruction, 'do');
  assert.strictEqual(store.load().find((r) => r.id === 'evening-brief').mode, 'ask');
  assert.strictEqual(W.routineMode({ builtin: true, mode: 'do' }), 'ask');
});
check('routines saved before there was a mode, or with an odd one, are Asks', () => {
  const s = fakeStorage();
  s.setItem('twine.routines.v1', JSON.stringify({ seeded: true, items: [{ id: 'a', name: 'Old', instruction: 'x' }, { id: 'b', name: 'Odd', instruction: 'y', mode: 'shout' }, { id: 'c', name: 'Job', instruction: 'z', mode: 'do' }] }));
  assert.deepStrictEqual(W.routineStore(s).load().map((r) => r.mode), ['ask', 'ask', 'do']);
  for (const w of [null, undefined, 'do', 5, {}, { mode: 'do' }]) assert.strictEqual(W.routineMode(w), w && w.mode === 'do' ? 'do' : 'ask');
});
check('a deleted Evening brief can be brought back', () => {
  const store = W.routineStore(fakeStorage()); store.remove('evening-brief'); assert.strictEqual(store.load().length, 0);
  store.restoreBrief(); assert.strictEqual(store.load()[0].name, 'Evening brief');
});
check('corrupt saved data falls back to the Evening brief', () => {
  const s = fakeStorage(); s.setItem('twine.routines.v1', '{nope'); assert.strictEqual(W.routineStore(s).load()[0].name, 'Evening brief');
});
check('blocked storage still works for this visit', () => {
  const blocked = { getItem() { throw new Error('blocked'); }, setItem() { throw new Error('blocked'); } };
  const store = W.routineStore(blocked); assert.strictEqual(store.load().length, 1); store.add('X', 'y'); assert.strictEqual(store.load().length, 2);
});

console.log(`\n${passed} of ${total} checks passed`);
process.exit(passed === total ? 0 : 1);
