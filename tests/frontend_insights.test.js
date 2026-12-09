// v2.6 Phase 5 · LearningInsights 纯函数测试（热力图聚合 + 领域统计 + Anki TSV 转义）。
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const context = { console, Date, Math, Set, Object, Array, String, Number, fetch: () => Promise.reject(new Error('no network')) };
context.window = context;
context.globalThis = context;
vm.createContext(context);
vm.runInContext(fs.readFileSync('templates/site/static/js/learning-insights.js', 'utf8'), context);
const insights = context.LEXIPRESS.learningInsights;
let checks = 0;
function check(name, value) { assert(value, name); checks++; console.log('✓ ' + name); }

const TODAY = '2026-12-08';
const report = insights.aggregateInsights({
  today: TODAY,
  history: {
    readIds: ['a1', 'a2', 'a3'],
    streakDays: 6,
    activity: { '2026-12-08': 2, '2026-12-07': 1, '2025-01-01': 4 }
  },
  events: [
    { grade: 'good', review_date: '2026-12-08' },
    { grade: 'good', review_date: '2026-12-06' },
    { grade: 'hard', review_date: '2026-12-05' },
    { grade: 'again', review_date: '2026-12-04' }
  ],
  cards: [
    { id: 'c1', srs_level: 5 },
    { id: 'c2', srs_level: 4 },
    { id: 'c3', srs_level: 2 },
    { id: 'c4', srs_level: 5, archived: true }
  ],
  contexts: [
    { created_at: '2026-12-08T10:00:00Z' },
    { created_at: '2026-12-03T10:00:00Z', deleted_at: '2026-12-04' }
  ],
  searchIndex: [
    { id: 'a1', primary_category: 'tech', category_label: '科技', word_count: 800 },
    { id: 'a2', primary_category: 'tech', category_label: '科技', word_count: 700 },
    { id: 'a3', primary_category: 'culture', category_label: '文化', word_count: 500 },
    { id: 'a4', primary_category: 'science', category_label: '科学', word_count: 900 }
  ]
});

check('12-week heatmap has exactly 84 daily cells', report.heatmap.length === 84);
check('heatmap ends on the requested today and starts 83 days earlier', report.heatmap[83].date === TODAY && report.heatmap[0].date === '2026-09-16');
check('reviews, reading events and new contexts aggregate per day', report.heatmap[83].count === 4 && report.heatmap[82].count === 1);
check('out-of-window activity is ignored', report.heatmap.every(cell => cell.date >= '2026-09-16'));
check('core metrics combine read history, SRS and review grades',
  report.metrics.articles_read === 3 && report.metrics.words_read === 2000 &&
  report.metrics.streak_days === 6 && report.metrics.mastered_lexemes === 2 &&
  report.metrics.review_accuracy === 50 && report.metrics.reviews_total === 4);
check('category distribution is counted only from read articles',
  report.categories.length === 2 && report.categories[0].id === 'tech' &&
  report.categories[0].count === 2 && report.categories[0].ratio === 0.667 &&
  report.categories[1].label === '文化');
check('active days are derived from the heatmap', report.active_days >= 3);

const rows = [
  {
    term: 'attention', phonetic: '/əˈtenʃən/', pos: 'noun',
    meaning_zh: '注意力\n第二行', context_en: 'col\tumn "quoted"',
    note: 'line1\r\nline2', source_title: 'The "Attention" Issue',
    tags: ['CET-6', '考研'], srs_level: 0, next_review: '2026-12-01'
  },
  {
    term: 'commons', phonetic: '/kɒmənz/', pos: 'noun', meaning_zh: '公共领域',
    context_en: 'an attentional commons', note: '', source_title: 'Journal',
    tags: ['IELTS'], srs_level: 4, next_review: '2027-01-01'
  },
  { term: 'deleted', deleted_at: '2026-12-01', tags: [], srs_level: 0 }
];
const tsv = insights.toAnkiTsv(rows, { today: TODAY });
const lines = tsv.trim().split('\r\n');
check('Anki header uses the exact 8 required columns', lines[0] === 'Term\tPhonetic\tPOS\tMeaning_ZH\tContext_EN\tNote\tSource_Title\tTags');
check('Anki export skips deleted cards and preserves field order', lines.length === 3 && lines[1].startsWith('attention\t/əˈtenʃən/\tnoun\t'));
check('newlines, tabs and quotes are safely escaped',
  lines[1].includes('注意力<br>第二行') && lines[1].includes('col umn ""quoted""') &&
  lines[1].includes('line1<br>line2') && !lines.slice(1).some(line => /\t[^\t]*\n/.test(line)));
check('every row keeps exactly 8 tab-separated fields', lines.every(line => line.split('\t').length === 8));

const due = insights.toAnkiTsv(rows, { filter: 'due', today: TODAY });
check('due filter keeps only low-level or overdue cards', due.includes('attention') && !due.includes('\ncommons') && !due.includes('deleted'));
const tier = insights.toAnkiTsv(rows, { filter: 'tier', tier: 'CET-6', today: TODAY });
check('tier filter matches exam tags case-insensitively', tier.includes('attention') && !tier.includes('commons'));
check('BOM prefix is added for UTF-8 Anki import', insights.withBom(tsv).charCodeAt(0) === 0xFEFF);

console.log(`\n${checks} learning insights checks passed`);
