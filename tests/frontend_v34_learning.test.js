/* v3.4 前端纯函数单测：精听听写逐词 Diff、高亮合并（LWW + tombstone）与 Obsidian Markdown 导出。 */
'use strict';

const assert = require('assert');
const shadowing = require('../templates/site/static/js/shadowing.js');
const highlights = require('../templates/site/static/js/highlights.js');

// 1. 听写逐词 Diff：全对（忽略大小写与标点）
{
  const res = shadowing.diffDictationWords(
    'Modern science relies on open data.',
    'modern science relies on open data'
  );
  assert.strictEqual(res.accuracy, 100);
  assert.strictEqual(res.exactCount, 6);
  assert.strictEqual(res.totalExpected, 6);
}

// 2. 听写逐词 Diff：漏词与多词
{
  const res = shadowing.diffDictationWords(
    'The quick brown fox jumps',
    'The fast brown fox'
  );
  assert.strictEqual(res.exactCount, 3);
  assert.strictEqual(res.totalExpected, 5);
  assert.strictEqual(res.accuracy, 60);
  assert.ok(res.tokens.some((t) => t.status === 'missing' && t.word === 'quick'));
  assert.ok(res.tokens.some((t) => t.status === 'extra' && t.word === 'fast'));
}

// 3. 高亮 LWW + tombstone 合并
{
  const local = [
    highlights.createHighlightRecord({
      id: 'hl_1',
      articleId: 'a1',
      articleTitle: 'Demo Article',
      quote: 'Deliberate practice builds mastery.',
      color: 'amber',
      note: 'old note',
      updatedAt: '2026-12-16T08:00:00Z'
    }),
    highlights.createHighlightRecord({
      id: 'hl_2',
      articleId: 'a1',
      quote: 'To be deleted remotely',
      color: 'rose',
      updatedAt: '2026-12-16T08:00:00Z'
    })
  ];
  const remote = [
    highlights.createHighlightRecord({
      id: 'hl_1',
      articleId: 'a1',
      articleTitle: 'Demo Article',
      quote: 'Deliberate practice builds mastery.',
      color: 'mint',
      note: 'newer note',
      updatedAt: '2026-12-16T09:00:00Z'
    }),
    highlights.createHighlightRecord({
      id: 'hl_2',
      articleId: 'a1',
      quote: 'To be deleted remotely',
      color: 'rose',
      deleted: true,
      updatedAt: '2026-12-16T10:00:00Z'
    })
  ];

  const merged = highlights.mergeHighlights(local, remote);
  assert.strictEqual(merged.length, 2);
  const hl1 = merged.find((x) => x.id === 'hl_1');
  const hl2 = merged.find((x) => x.id === 'hl_2');
  assert.strictEqual(hl1.note, 'newer note');
  assert.strictEqual(hl1.color, 'mint');
  assert.strictEqual(hl2.deleted, true);

  // 4. Obsidian Markdown 导出忽略 deleted 记录
  const md = highlights.renderHighlightsMarkdown(merged, 'a1');
  assert.ok(md.includes('## 高亮与批注'));
  assert.ok(md.includes('> Deliberate practice builds mastery.'));
  assert.ok(md.includes('newer note'));
  assert.ok(!md.includes('To be deleted remotely'));
}

console.log('✓ frontend_v34_learning.test.js passed (4/4 groups)');
