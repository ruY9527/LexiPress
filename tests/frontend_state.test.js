/* Run with node tests/frontend_state.test.js; no npm dependencies. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const data = new Map();
const context = {
  window: {},
  document: {
    readyState: 'loading', addEventListener() {},
    querySelector() { return null; }, querySelectorAll() { return []; },
    documentElement: { getAttribute() { return 'paper'; } }
  },
  localStorage: { getItem(k) { return data.get(k) || null; }, setItem(k, v) { data.set(k, v); } },
  Date, setTimeout, clearTimeout, Map, Set, JSON, Math, Number, String, Array, Object, console
};
vm.createContext(context);
vm.runInContext(fs.readFileSync(path.join(__dirname, '../templates/site/static/js/app.js'), 'utf8'), context);
const LP = context.window.LEXIPRESS;
const emptyHistory = { readIds: [], streakDays: 0, lastReadDate: '' };
let count = 0;
function check(name, fn) { fn(); count++; console.log('✓ ' + name); }
check('old vocabulary entries gain context and SRS fields', () => {
  LP.saveVocab({ term: 'attention', context_en: 'Attention matters.', meaning_zh: '注意力' });
  const entry = LP.getVocabBook()[0];
  assert.equal(entry.srs_level, 0); assert.equal(entry.next_review, LP.todayStr());
  assert.equal(entry.context_en, 'Attention matters.');
});
check('resaving a word preserves review schedule and original saved date', () => {
  const entry = LP.getVocabBook()[0]; entry.srs_level = 4; entry.next_review = '2099-01-01';
  LP.writeJSON(LP.KEYS.vocab, [entry]);
  LP.saveVocab({ term: 'attention', meaning_zh: '专注' });
  const updated = LP.getVocabBook()[0];
  assert.equal(updated.srs_level, 4); assert.equal(updated.next_review, '2099-01-01');
  assert.equal(updated.savedAt, entry.savedAt); assert.equal(updated.context_en, entry.context_en);
});
check('merge takes the union of vocabulary and read histories', () => {
  const merged = LP.mergeLearningData(
    { vocab_book: [{ term: 'Attention', context_en: 'Attention matters.' }], read_history: { readIds: ['a'], lastReadDate: '2026-11-23', streakDays: 3 } },
    { vocab_book: [{ term: 'attention', meaning_zh: '注意力' }, { term: 'context' }], read_history: { readIds: ['b', 'a'], lastReadDate: '2026-11-24', streakDays: 4 } });
  assert.equal(merged.vocab_book.length, 2);
  assert.equal(merged.vocab_book[0].context_en, 'Attention matters.');
  assert.equal(merged.vocab_book[0].meaning_zh, '注意力');
  assert.equal(merged.read_history.readIds.length, 2); assert.equal(merged.read_history.streakDays, 4);
});
check('newer review reset beats stale high mastery', () => {
  const merged = LP.mergeLearningData(
    { vocab_book: [{ term: 'study', srs_level: 5, updatedAt: '2026-11-23', next_review: '2099-01-01' }], read_history: emptyHistory },
    { vocab_book: [{ term: 'study', srs_level: 0, updatedAt: '2026-11-24', next_review: '2026-11-24' }], read_history: emptyHistory });
  assert.equal(merged.vocab_book[0].srs_level, 0); assert.equal(merged.vocab_book[0].next_review, '2026-11-24');
});
check('equal timestamps retain higher mastery', () => {
  const result = LP.mergeLearningData(
    { vocab_book: [{ term: 'study', savedAt: '2026-11-24', srs_level: 1 }], read_history: emptyHistory },
    { vocab_book: [{ term: 'Study', savedAt: '2026-11-24', srs_level: 3 }], read_history: emptyHistory });
  assert.equal(result.vocab_book[0].srs_level, 3);
});
check('malformed cloud data is rejected before writing local data', () => {
  assert.throws(() => LP.mergeLearningData({ vocab_book: [], read_history: {} }, { vocab_book: 'bad' }));
  assert.throws(() => LP.mergeLearningData({ vocab_book: [], read_history: {} }, { vocab_book: [{ foo: 'bar' }] }));
});
check('Again resets and Hard schedules one day without losing context', () => {
  const again = LP.reviewVocab({ term: 'word', srs_level: 4, context_en: 'A word.' }, 'again');
  assert.equal(again.srs_level, 0); assert.equal(again.next_review, LP.todayStr());
  assert.equal(again.context_en, 'A word.');
  const hard = LP.reviewVocab({ term: 'word', srs_level: 0 }, 'hard');
  assert.equal(hard.srs_level, 1); assert.ok(hard.next_review > LP.todayStr());
});
check('Good grows to the level cap and follows exponential intervals', () => {
  const entry = LP.reviewVocab({ term: 'word', srs_level: 5 }, 'good');
  assert.equal(entry.srs_level, 5);
  const today = new Date(LP.todayStr() + 'T12:00:00Z');
  const next = new Date(entry.next_review + 'T12:00:00Z');
  assert.equal((next - today) / 86400000, 32);
});
check('Obsidian export contains frontmatter, links, context and sentence analysis', () => {
  const note = LP.obsidianMarkdown({ id: 'a', title: 'A note', source: 'Aeon', tags: ['English'], vocab: [{ term: 'attention', context_en: 'Attention matters.' }], overview: { summary_zh: '导读' }, sentences: [{ en: 'A sentence.', structure: '主干：A sentence.' }], paragraphs: [{ plain: 'Original paragraph.' }] });
  for (const part of ['---', 'title: "A note"', '[[attention]]', 'Attention matters.', '## 长难句拆解', 'Original paragraph.']) assert.ok(note.includes(part));
});
console.log(`${count} frontend state checks passed`);
