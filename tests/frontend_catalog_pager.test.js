/* Run with node tests/frontend_catalog_pager.test.js; no npm dependencies. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE = path.join(__dirname, '../templates/site/static/js/catalog-pager.js');
const pager = require(SOURCE);

let count = 0;
function check(name, fn) {
  fn();
  count++;
  console.log('✓ ' + name);
}

function makeItem(i, overrides) {
  const day = String((i % 28) + 1).padStart(2, '0');
  return Object.assign(
    {
      id: 'article-' + i,
      url: '/LexiPress/articles/article-' + i + '/',
      title: 'Article ' + i,
      source: i % 2 === 0 ? 'MIT Technology Review' : 'Nature',
      source_id: i % 2 === 0 ? 'mit-technology-review' : 'nature',
      published_at: '2026-11-' + day,
      published_display: 'NOV ' + day + ', 2026',
      score: 6 + (i % 40) / 10,
      excerpt: 'excerpt ' + i,
      editorial_note: '',
      primary_category: ['ai-tech', 'science', 'business'][i % 3],
      category_label: 'label',
      content_type: 'deep-dive',
      content_type_label: '深度解析',
      tags: ['AI', 'Policy', 'Safety'],
      difficulty: ['B1', 'B2', 'C1', 'C2'][i % 4],
      word_count: 800 + i,
      read_time_min: 4 + (i % 9),
      vocab_count: 12
    },
    overrides || {}
  );
}

/* ------------------------------------------------------------------ 挂载 */

check('UMD 同时挂载到 window.LEXIPRESS.catalogPager 与 module.exports', () => {
  const context = { window: {}, console };
  vm.createContext(context);
  vm.runInContext(fs.readFileSync(SOURCE, 'utf8'), context);
  assert.equal(typeof context.window.LEXIPRESS.catalogPager.filterCatalog, 'function');
  assert.equal(typeof pager.filterCatalog, 'function');
});

/* ---------------------------------------------------------------- 筛选 */

check('filterCatalog 无筛选时保留全部（含 Hero）', () => {
  const items = [makeItem(1), makeItem(2), makeItem(3)];
  assert.equal(pager.filterCatalog(items, {}).length, 3);
  assert.equal(pager.filterCatalog(items, { source: 'all', category: 'all', level: 'all', state: 'all' }).length, 3);
});

check('filterCatalog 按 Source / Category / Level 精确匹配', () => {
  const items = [makeItem(1), makeItem(2), makeItem(3), makeItem(4)];
  const mit = pager.filterCatalog(items, { source: 'mit-technology-review' });
  assert.deepEqual(mit.map((i) => i.id), ['article-2', 'article-4']);
  const ai = pager.filterCatalog(items, { category: 'ai-tech' });
  assert.deepEqual(ai.map((i) => i.id), ['article-3']);
  const c1 = pager.filterCatalog(items, { level: 'C1' });
  assert.deepEqual(c1.map((i) => i.id), ['article-2']);
  // 组合筛选：article-3 同时是 ai-tech 与 C2
  assert.equal(pager.filterCatalog(items, { category: 'ai-tech', level: 'C2' }).length, 1);
  assert.equal(pager.filterCatalog(items, { category: 'ai-tech', level: 'B1' }).length, 0);
});

check('filterCatalog 已读 / 未读基于 readIds（Set 与数组都支持）', () => {
  const items = [makeItem(1), makeItem(2), makeItem(3)];
  const readSet = new Set(['article-2']);
  assert.deepEqual(pager.filterCatalog(items, { state: 'read', readIds: readSet }).map((i) => i.id), ['article-2']);
  assert.deepEqual(pager.filterCatalog(items, { state: 'unread', readIds: readSet }).map((i) => i.id), ['article-1', 'article-3']);
  assert.deepEqual(pager.filterCatalog(items, { state: 'read', readIds: ['article-3'] }).map((i) => i.id), ['article-3']);
  assert.equal(pager.filterCatalog(items, { state: 'read' }).length, 0);
});

check('filterCatalog 默认视图排除 Hero 头条（避免同屏重复）', () => {
  const items = [makeItem(1), makeItem(2), makeItem(3)];
  const pool = pager.filterCatalog(items, { excludeId: 'article-1' });
  assert.deepEqual(pool.map((i) => i.id), ['article-2', 'article-3']);
});

check('filterCatalog 开启筛选后 Hero 文章参与筛选（excludeId 为空）', () => {
  const items = [makeItem(1, { primary_category: 'ai-tech' }), makeItem(2, { primary_category: 'science' })];
  const pool = pager.filterCatalog(items, { category: 'ai-tech', excludeId: '' });
  assert.deepEqual(pool.map((i) => i.id), ['article-1']);
});

/* ---------------------------------------------------------------- 排序 */

check('sortCatalog latest 保持构建期默认顺序且不改动入参', () => {
  const items = [makeItem(3), makeItem(1), makeItem(2)];
  const sorted = pager.sortCatalog(items, 'latest');
  assert.deepEqual(sorted.map((i) => i.id), ['article-3', 'article-1', 'article-2']);
  assert.notEqual(sorted, items);
  assert.deepEqual(items.map((i) => i.id), ['article-3', 'article-1', 'article-2']);
});

check('sortCatalog score 按评分降序、同分按日期降序', () => {
  const items = [
    makeItem(1, { score: 7.5, published_at: '2026-11-02' }),
    makeItem(2, { score: 9.1, published_at: '2026-11-01' }),
    makeItem(3, { score: 7.5, published_at: '2026-11-05' })
  ];
  const sorted = pager.sortCatalog(items, 'score');
  assert.deepEqual(sorted.map((i) => i.id), ['article-2', 'article-3', 'article-1']);
});

check('sortCatalog quick 按阅读时长升序、同长按词数升序', () => {
  const items = [
    makeItem(1, { read_time_min: 9, word_count: 900 }),
    makeItem(2, { read_time_min: 3, word_count: 1200 }),
    makeItem(3, { read_time_min: 3, word_count: 700 })
  ];
  const sorted = pager.sortCatalog(items, 'quick');
  assert.deepEqual(sorted.map((i) => i.id), ['article-3', 'article-2', 'article-1']);
});

check('sortCatalog 未知排序值回退 latest', () => {
  const items = [makeItem(2), makeItem(1)];
  assert.deepEqual(pager.sortCatalog(items, 'bogus').map((i) => i.id), ['article-2', 'article-1']);
});

/* ---------------------------------------------------------------- 分页 */

check('paginateItems 正常分页切片', () => {
  const items = Array.from({ length: 25 }, (_, i) => makeItem(i + 1));
  const page2 = pager.paginateItems(items, 2, 12);
  assert.equal(page2.page, 2);
  assert.equal(page2.pageSize, 12);
  assert.equal(page2.total, 25);
  assert.equal(page2.totalPages, 3);
  assert.equal(page2.items.length, 12);
  assert.equal(page2.startIndex, 12);
  assert.equal(page2.endIndex, 24);
  assert.equal(page2.items[0].id, 'article-13');
  const last = pager.paginateItems(items, 3, 12);
  assert.equal(last.items.length, 1);
  assert.equal(last.endIndex, 25);
});

check('paginateItems 越界页码 clamp 到 [1, totalPages]', () => {
  const items = Array.from({ length: 25 }, (_, i) => makeItem(i + 1));
  assert.equal(pager.paginateItems(items, 99, 12).page, 3);
  assert.equal(pager.paginateItems(items, 0, 12).page, 1);
  assert.equal(pager.paginateItems(items, -7, 12).page, 1);
  assert.equal(pager.paginateItems(items, 'abc', 12).page, 1);
});

check('paginateItems 空列表返回 1 页且 items 为空', () => {
  const empty = pager.paginateItems([], 5, 12);
  assert.equal(empty.page, 1);
  assert.equal(empty.total, 0);
  assert.equal(empty.totalPages, 1);
  assert.equal(empty.startIndex, 0);
  assert.equal(empty.endIndex, 0);
  assert.deepEqual(empty.items, []);
});

check('paginateItems 非法 pageSize 兜底 12，允许 12 / 24 / 自定义', () => {
  const items = Array.from({ length: 30 }, (_, i) => makeItem(i + 1));
  assert.equal(pager.paginateItems(items, 1, 0).pageSize, 12);
  assert.equal(pager.paginateItems(items, 1, -5).pageSize, 12);
  assert.equal(pager.paginateItems(items, 1, 'x').pageSize, 12);
  assert.equal(pager.paginateItems(items, 1, 999).pageSize, 12);
  assert.equal(pager.paginateItems(items, 1, 24).pageSize, 24);
  assert.equal(pager.paginateItems(items, 1, 24).totalPages, 2);
  assert.equal(pager.paginateItems(items, 1, 30).pageSize, 30);
});

/* ------------------------------------------------------------ 页码窗口 */

check('buildPageNumbers 总页数 <= 7 时全量展示', () => {
  assert.deepEqual(pager.buildPageNumbers(1, 1), [1]);
  assert.deepEqual(pager.buildPageNumbers(1, 5), [1, 2, 3, 4, 5]);
  assert.deepEqual(pager.buildPageNumbers(4, 7), [1, 2, 3, 4, 5, 6, 7]);
});

check('buildPageNumbers 首页 / 中页 / 尾页的省略号窗口', () => {
  assert.deepEqual(pager.buildPageNumbers(1, 12), [1, 2, 3, 4, '…', 12]);
  assert.deepEqual(pager.buildPageNumbers(2, 12), [1, 2, 3, 4, '…', 12]);
  assert.deepEqual(pager.buildPageNumbers(6, 12), [1, '…', 5, 6, 7, '…', 12]);
  assert.deepEqual(pager.buildPageNumbers(10, 12), [1, '…', 9, 10, 11, 12]);
  assert.deepEqual(pager.buildPageNumbers(11, 12), [1, '…', 9, 10, 11, 12]);
  assert.deepEqual(pager.buildPageNumbers(12, 12), [1, '…', 9, 10, 11, 12]);
});

check('buildPageNumbers 越界输入被 clamp 且始终含首尾页', () => {
  assert.deepEqual(pager.buildPageNumbers(99, 12), [1, '…', 9, 10, 11, 12]);
  assert.deepEqual(pager.buildPageNumbers(-3, 12), [1, 2, 3, 4, '…', 12]);
  const pages = pager.buildPageNumbers(7, 20);
  assert.equal(pages[0], 1);
  assert.equal(pages[pages.length - 1], 20);
  assert.ok(pages.includes(7));
});

/* ---------------------------------------------------------- URL 状态 */

check('parseQueryState 默认值兜底', () => {
  const state = pager.parseQueryState('', { size: 12 });
  assert.deepEqual(state, { page: 1, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'latest', size: 12 });
});

check('parseQueryState 解析完整查询串', () => {
  const state = pager.parseQueryState('?page=3&source=mit&category=ai-tech&level=C1&state=unread&sort=score&size=24', { size: 12 });
  assert.deepEqual(state, { page: 3, source: 'mit', category: 'ai-tech', level: 'C1', state: 'unread', sort: 'score', size: 24 });
});

check('parseQueryState 非法参数回退默认值', () => {
  const state = pager.parseQueryState('?page=abc&sort=bogus&state=weird&size=999', { size: 12 });
  assert.equal(state.page, 1);
  assert.equal(state.sort, 'latest');
  assert.equal(state.state, 'all');
  assert.equal(state.size, 12);
});

check('parseQueryState 兼容 URL 编码与 + 号', () => {
  const state = pager.parseQueryState('?source=MIT+Technology&category=%E7%A7%91%E6%8A%80', { size: 12 });
  assert.equal(state.source, 'MIT Technology');
  assert.equal(state.category, '科技');
});

check('serializeQueryState 省略所有等于默认值的参数', () => {
  const defaults = { size: 12 };
  assert.equal(pager.serializeQueryState({ page: 1, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'latest', size: 12 }, defaults), '');
  assert.equal(pager.serializeQueryState({ page: 2, sort: 'score', size: 24 }, defaults), 'page=2&sort=score&size=24');
  assert.equal(
    pager.serializeQueryState({ page: 1, source: 'mit', category: 'all', level: 'C1', state: 'unread', sort: 'latest', size: 12 }, defaults),
    'source=mit&level=C1&state=unread'
  );
});

check('serializeQueryState 与 parseQueryState 往返一致', () => {
  const defaults = { size: 12 };
  const original = { page: 4, source: 'nature', category: 'science', level: 'B2', state: 'read', sort: 'quick', size: 24 };
  const round = pager.parseQueryState('?' + pager.serializeQueryState(original, defaults), defaults);
  assert.deepEqual(round, original);
});

check('isDefaultState 用于首屏零请求判定', () => {
  const defaults = { size: 12 };
  assert.equal(pager.isDefaultState({ page: 1, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'latest', size: 12 }, defaults), true);
  assert.equal(pager.isDefaultState({ page: 2, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'latest', size: 12 }, defaults), false);
  assert.equal(pager.isDefaultState({ page: 1, source: 'all', category: 'ai-tech', level: 'all', state: 'all', sort: 'latest', size: 12 }, defaults), false);
  assert.equal(pager.isDefaultState({ page: 1, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'score', size: 12 }, defaults), false);
  assert.equal(pager.isDefaultState({ page: 1, source: 'all', category: 'all', level: 'all', state: 'all', sort: 'latest', size: 24 }, defaults), false);
});

/* ------------------------------------------------------------ 性能压测 */

check('1000 篇目录：筛选 + 排序 + 分页 < 50ms 且每页仅 12 条', () => {
  const items = Array.from({ length: 1000 }, (_, i) => makeItem(i + 1));
  const readIds = new Set(items.filter((_, i) => i % 5 === 0).map((i) => i.id));
  const started = Date.now();
  let result = null;
  for (let round = 0; round < 5; round++) {
    const filtered = pager.filterCatalog(items, { category: 'ai-tech', level: 'C1', state: 'unread', readIds });
    const sorted = pager.sortCatalog(filtered, 'score');
    result = pager.paginateItems(sorted, 2, 12);
  }
  const elapsed = Date.now() - started;
  const perRound = elapsed / 5;
  assert.ok(perRound < 50, '每轮耗时 ' + perRound + 'ms 超过 50ms');
  assert.equal(result.items.length, 12);
  assert.equal(result.pageSize, 12);
  assert.ok(result.totalPages > 1);
  console.log('    · 1000 篇单轮耗时 ' + perRound.toFixed(1) + 'ms，总页数 ' + result.totalPages);
});

console.log('\n' + count + ' checks passed.');
