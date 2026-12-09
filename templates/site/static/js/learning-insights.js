/* v2.6 Phase 5 · LearningInsights：12 周活跃热力图、核心指标、领域偏好与 Anki 导出。
 * 纯函数部分不依赖 DOM，可在 Node 中直接测试；渲染部分零图表库。
 */
(function (root) {
  'use strict';

  var LP = root.LEXIPRESS = root.LEXIPRESS || {};

  function today() {
    if (LP.learningCore && LP.learningCore.localDate) return LP.learningCore.localDate();
    return new Date().toISOString().slice(0, 10);
  }

  function dateOf(value) {
    if (!value) return '';
    if (typeof value === 'string') return value.slice(0, 10);
    if (value instanceof Date) return value.toISOString().slice(0, 10);
    return '';
  }

  function addDays(date, days) {
    var parts = String(date).slice(0, 10).split('-').map(Number);
    var d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
    d.setUTCDate(d.getUTCDate() + days);
    return d.toISOString().slice(0, 10);
  }

  /** 12 周（84 天）活动与学习指标聚合。 */
  function aggregateInsights(input) {
    var data = input || {};
    var history = data.history || {};
    var events = data.events || [];
    var cards = data.cards || [];
    var contexts = data.contexts || [];
    var searchIndex = data.searchIndex || [];
    var end = data.today || today();
    var readIds = history.readIds || [];
    var readSet = {};
    readIds.forEach(function (id) { readSet[id] = true; });

    var activity = {};
    var historyActivity = history.activity || {};
    Object.keys(historyActivity).forEach(function (day) {
      activity[day] = (activity[day] || 0) + (Number(historyActivity[day]) || 0);
    });
    events.forEach(function (event) {
      var day = dateOf(event.review_date || event.occurred_at);
      if (day) activity[day] = (activity[day] || 0) + 1;
    });
    contexts.forEach(function (context) {
      var day = dateOf(context.created_at);
      if (day && !context.deleted_at) activity[day] = (activity[day] || 0) + 1;
    });

    var heatmap = [];
    for (var offset = 83; offset >= 0; offset--) {
      var date = addDays(end, -offset);
      heatmap.push({ date: date, count: activity[date] || 0 });
    }

    var byId = {};
    searchIndex.forEach(function (item) { byId[item.id] = item; });
    var wordsRead = readIds.reduce(function (sum, id) {
      return sum + Math.max(0, Number((byId[id] || {}).word_count) || 0);
    }, 0);

    var grades = { again: 0, hard: 0, good: 0 };
    events.forEach(function (event) {
      if (grades[event.grade] !== undefined) grades[event.grade]++;
    });
    var reviewed = grades.again + grades.hard + grades.good;

    var categoryCounts = {};
    readIds.forEach(function (id) {
      var item = byId[id] || {};
      var category = item.primary_category || 'general';
      if (!categoryCounts[category]) {
        categoryCounts[category] = { id: category, label: item.category_label || category, count: 0 };
      }
      categoryCounts[category].count++;
    });
    var categories = Object.keys(categoryCounts).map(function (key) { return categoryCounts[key]; })
      .sort(function (a, b) { return b.count - a.count || a.id.localeCompare(b.id); })
      .slice(0, 10)
      .map(function (row) {
        return {
          id: row.id,
          label: row.label,
          count: row.count,
          ratio: readIds.length ? Math.round(row.count / readIds.length * 1000) / 1000 : 0
        };
      });

    return {
      metrics: {
        articles_read: readIds.length,
        words_read: wordsRead,
        streak_days: Number(history.streakDays) || 0,
        mastered_lexemes: cards.filter(function (card) {
          return !card.deleted_at && !card.archived && Number(card.srs_level) >= 4;
        }).length,
        review_accuracy: reviewed ? Math.round(grades.good / reviewed * 1000) / 10 : 0,
        reviews_total: reviewed
      },
      heatmap: heatmap,
      categories: categories,
      active_days: heatmap.filter(function (cell) { return cell.count > 0; }).length
    };
  }

  /** Anki 字段安全转义：换行 → <br>，制表符 → 空格，双引号翻倍。 */
  function escapeAnki(value) {
    return String(value == null ? '' : value)
      .replace(/\r\n?|\n/g, '<br>')
      .replace(/\t/g, ' ')
      .replace(/"/g, '""');
  }

  function withBom(content) {
    return '\uFEFF' + String(content || '');
  }

  var ANKI_HEADER = ['Term', 'Phonetic', 'POS', 'Meaning_ZH', 'Context_EN', 'Note', 'Source_Title', 'Tags'];

  function toAnkiTsv(rows, options) {
    var opts = options || {};
    var filter = opts.filter || 'all';
    var tier = String(opts.tier || '').trim().toLowerCase();
    var current = opts.today || today();
    var selected = (rows || []).filter(function (row) {
      if (!row || row.deleted_at || !String(row.term || '').trim()) return false;
      if (filter === 'due') {
        return Number(row.srs_level || 0) <= 1 || (row.next_review && String(row.next_review).slice(0, 10) <= current);
      }
      if (filter === 'tier' && tier) {
        var tags = Array.isArray(row.tags) ? row.tags : String(row.tags || '').split(/[,;\s]+/);
        return tags.some(function (tag) { return String(tag).trim().toLowerCase() === tier; });
      }
      return true;
    });
    var lines = [ANKI_HEADER.join('\t')];
    selected.forEach(function (row) {
      var tags = Array.isArray(row.tags) ? row.tags.join(' ') : (row.tags || '');
      lines.push([
        row.term, row.phonetic, row.pos, row.meaning_zh, row.context_en,
        row.note, row.source_title || row.source, tags
      ].map(escapeAnki).join('\t'));
    });
    return lines.join('\r\n') + '\r\n';
  }

  // ----------------------------------------------------------------------
  // 渲染（纯 DOM，无图表库）
  // ----------------------------------------------------------------------

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = String(text);
    return node;
  }

  function insightsRows() {
    var store = LP.learningStore || {};
    var mirror = store.mirror || {};
    var lexemes = {}, senses = {}, cards = {};
    (mirror.lexemes || []).forEach(function (x) { lexemes[x.id] = x; });
    (mirror.senses || []).forEach(function (x) { senses[x.id] = x; });
    (mirror.review_cards || []).forEach(function (x) { cards[x.id] = x; });
    return (mirror.contexts || []).filter(function (c) { return !c.deleted_at; }).map(function (c) {
      var sense = senses[c.sense_id] || {};
      var lex = lexemes[c.lexeme_id] || {};
      var card = cards['rc_' + sense.id] || {};
      return {
        term: lex.lemma || c.surface || '',
        phonetic: sense.phonetic || '',
        pos: sense.pos || '',
        meaning_zh: sense.meaning_zh || c.meaning_snapshot || '',
        context_en: c.context_en || '',
        note: c.note || '',
        source_title: (c.source_snapshot || {}).article_title || '',
        tags: lex.exam_tags || [],
        srs_level: card.srs_level || 0,
        next_review: card.next_review || ''
      };
    });
  }

  var cachedIndex = null;
  async function loadSearchIndex() {
    if (cachedIndex) return cachedIndex;
    try {
      var base = (LP.baseUrl || (root.LEXIPRESS_CONFIG || {}).baseUrl || '');
      var response = await fetch(base + '/search-index.json');
      cachedIndex = await response.json();
    } catch (e) {
      cachedIndex = [];
    }
    return cachedIndex;
  }

  async function render() {
    var host = document.querySelector('[data-role="insights-view"]');
    if (!host) return;
    host.replaceChildren();

    var history = LP.readJSON ? LP.readJSON('lexipress_read_history', {}) : {};
    var store = LP.learningStore || {};
    var mirror = store.mirror || {};
    var index = await loadSearchIndex();
    var report = aggregateInsights({
      history: history,
      events: mirror.review_events || [],
      cards: mirror.review_cards || [],
      contexts: mirror.contexts || [],
      searchIndex: index
    });

    var metrics = el('div', 'insight-metrics');
    [
      ['累计精读', report.metrics.articles_read, '篇'],
      ['阅读词数', report.metrics.words_read, '词'],
      ['连续打卡', report.metrics.streak_days, '天'],
      ['已掌握词元', report.metrics.mastered_lexemes, '个'],
      ['复习正确率', report.metrics.review_accuracy, '%']
    ].forEach(function (pair) {
      var cell = el('div', 'insight-metric');
      cell.appendChild(el('span', 'insight-metric__value', pair[1]));
      cell.appendChild(el('span', 'insight-metric__label', pair[0] + ' · ' + pair[2]));
      metrics.appendChild(cell);
    });
    host.appendChild(metrics);

    host.appendChild(el('h3', 'insight-title', '近 12 周活跃热力图 · ' + report.active_days + ' 天有记录'));
    var grid = el('div', 'insight-heatmap');
    grid.setAttribute('aria-label', '近 12 周阅读与复习活跃热力图');
    report.heatmap.forEach(function (cell) {
      var box = el('span', 'insight-heatmap__cell level-' + Math.min(4, cell.count));
      box.title = cell.date + ' · ' + cell.count + ' 次';
      grid.appendChild(box);
    });
    host.appendChild(grid);

    host.appendChild(el('h3', 'insight-title', '领域阅读偏好 Top 10'));
    var bars = el('div', 'insight-bars');
    if (!report.categories.length) bars.appendChild(el('p', 'empty-hint', '还没有已读文章，开始精读后即可看到偏好分布。'));
    report.categories.forEach(function (row) {
      var line = el('div', 'insight-bar');
      line.appendChild(el('span', 'insight-bar__label', row.label));
      var track = el('span', 'insight-bar__track');
      var fill = el('i');
      fill.style.width = Math.max(3, Math.round(row.ratio * 100)) + '%';
      track.appendChild(fill);
      line.appendChild(track);
      line.appendChild(el('b', 'insight-bar__count', String(row.count)));
      bars.appendChild(line);
    });
    host.appendChild(bars);

    host.appendChild(el('h3', 'insight-title', 'Anki 词卡导出'));
    var tools = el('div', 'insight-export');
    var filter = document.createElement('select');
    [['all', '全部词卡'], ['due', '仅待复习'], ['tier', '仅某考纲级别']].forEach(function (pair) {
      var option = document.createElement('option');
      option.value = pair[0]; option.textContent = pair[1]; filter.appendChild(option);
    });
    var tier = document.createElement('input');
    tier.type = 'text'; tier.placeholder = '如 CET-6'; tier.hidden = true;
    filter.addEventListener('change', function () { tier.hidden = filter.value !== 'tier'; });
    var button = el('button', 'btn-ghost', '导出 Anki 词卡 (.tsv)');
    button.type = 'button';
    button.addEventListener('click', function () {
      var tsv = toAnkiTsv(insightsRows(), { filter: filter.value, tier: tier.value });
      var blob = new Blob([withBom(tsv)], { type: 'text/tab-separated-values;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var link = document.createElement('a');
      link.href = url; link.download = 'lexipress-anki.tsv';
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    });
    tools.append(filter, tier, button);
    host.appendChild(tools);
    host.appendChild(el('p', 'empty-hint', 'UTF-8 BOM + 制表符分隔，Anki 桌面端与手机端可直接导入。'));
  }

  LP.learningInsights = {
    aggregateInsights: aggregateInsights,
    escapeAnki: escapeAnki,
    withBom: withBom,
    toAnkiTsv: toAnkiTsv,
    render: render
  };
})(typeof window !== 'undefined' ? window : globalThis);
