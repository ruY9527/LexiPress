/* ==========================================================================
   LexiPress · highlights.js（v3.4）
   自由 3 色荧光高亮与边栏批注：localStorage 持久化、Gist tombstone 并集合并、
   Obsidian Markdown 导出与 StudyCardStudio 快捷引用。
   纯静态原生 JS，零后端依赖；同时导出纯函数供 Node 单元测试。
   ========================================================================== */
(function (root) {
  'use strict';

  var LP = (root.LEXIPRESS = root.LEXIPRESS || {});
  var STORAGE_KEY = 'lexipress_highlights_v1';
  var VALID_COLORS = ['amber', 'mint', 'rose'];
  var COLOR_LABELS = { amber: '金句', mint: '表达', rose: '疑难' };

  function cleanColor(color) {
    var c = String(color || 'amber').toLowerCase();
    return VALID_COLORS.indexOf(c) >= 0 ? c : 'amber';
  }

  function createHighlightRecord(input) {
    var now = (input && input.updatedAt) || new Date().toISOString();
    var articleId = String((input && input.articleId) || '');
    var paraUid = String((input && input.paraUid) || 'p-0');
    var start = Math.max(0, Number((input && input.start) || 0));
    var end = Math.max(start, Number((input && input.end) || start));
    var quote = String((input && input.quote) || '').trim();
    var id = (input && input.id) || ('hl_' + articleId + '_' + paraUid + '_' + start + '_' + end);
    return {
      id: id,
      articleId: articleId,
      articleTitle: String((input && input.articleTitle) || ''),
      paraUid: paraUid,
      start: start,
      end: end,
      quote: quote,
      color: cleanColor(input && input.color),
      note: String((input && input.note) || '').trim(),
      createdAt: (input && input.createdAt) || now,
      updatedAt: now,
      deleted: Boolean(input && input.deleted)
    };
  }

  /**
   * 按 updatedAt LWW + tombstone（deleted: true）合并本地与远端高亮集合。
   */
  function mergeHighlights(localList, remoteList) {
    var map = new Map();
    [localList, remoteList].forEach(function (list) {
      if (!Array.isArray(list)) return;
      list.forEach(function (raw) {
        if (!raw || !raw.id) return;
        var rec = createHighlightRecord(raw);
        var prev = map.get(rec.id);
        if (!prev || String(rec.updatedAt) >= String(prev.updatedAt)) {
          map.set(rec.id, rec);
        }
      });
    });
    return Array.from(map.values()).sort(function (a, b) {
      return String(b.updatedAt).localeCompare(String(a.updatedAt));
    });
  }

  /**
   * 渲染 Obsidian 友好的高亮与批注 Markdown 区块。
   */
  function renderHighlightsMarkdown(list, articleId) {
    var items = (Array.isArray(list) ? list : []).filter(function (item) {
      if (!item || item.deleted || !item.quote) return false;
      if (articleId && item.articleId !== articleId) return false;
      return true;
    });
    if (!items.length) return '';
    var lines = ['## 高亮与批注（Highlights & Notes）', ''];
    items.forEach(function (item) {
      var tag = COLOR_LABELS[item.color] || item.color;
      lines.push('> ' + item.quote);
      lines.push('- **分类**：#' + tag + (item.articleTitle ? ' · [[' + item.articleTitle + ']]' : ''));
      if (item.note) lines.push('- **批注**：' + item.note);
      lines.push('');
    });
    return lines.join('\n');
  }

  function loadAll() {
    try {
      var raw = root.localStorage && root.localStorage.getItem(STORAGE_KEY);
      if (!raw) return [];
      var parsed = JSON.parse(raw);
      return Array.isArray(parsed) ? parsed : [];
    } catch (e) {
      return [];
    }
  }

  function saveAll(list) {
    try {
      if (root.localStorage) root.localStorage.setItem(STORAGE_KEY, JSON.stringify(list));
      return true;
    } catch (e) {
      return false;
    }
  }

  function upsert(record) {
    var rec = createHighlightRecord(record);
    var merged = mergeHighlights(loadAll(), [rec]);
    saveAll(merged);
    return rec;
  }

  function remove(id) {
    var all = loadAll();
    var target = all.find(function (x) { return x.id === id; });
    if (!target) return false;
    target.deleted = true;
    target.updatedAt = new Date().toISOString();
    saveAll(all);
    return true;
  }

  function listForArticle(articleId) {
    return loadAll().filter(function (x) { return !x.deleted && x.articleId === articleId; });
  }

  LP.highlights = {
    STORAGE_KEY: STORAGE_KEY,
    VALID_COLORS: VALID_COLORS,
    createHighlightRecord: createHighlightRecord,
    mergeHighlights: mergeHighlights,
    renderHighlightsMarkdown: renderHighlightsMarkdown,
    loadAll: loadAll,
    saveAll: saveAll,
    upsert: upsert,
    remove: remove,
    listForArticle: listForArticle
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = LP.highlights;
  }

  if (typeof document === 'undefined') return;

  function boot() {
    var dataEl = document.querySelector('script[data-role="article-data"]');
    var article = {};
    if (dataEl) {
      try { article = JSON.parse(dataEl.textContent || '{}'); } catch (e) { article = {}; }
    }
    var articleId = String(article.id || '');
    var articleTitle = String(article.title || '');
    var panel = document.querySelector('[data-role="highlights-panel"]');
    var pill = document.querySelector('[data-role="reading-selection"]');
    var countBadge = document.querySelector('[data-role="highlights-count"]');

    function renderPanel() {
      var items = listForArticle(articleId);
      if (countBadge) countBadge.textContent = items.length ? '(' + items.length + ')' : '';
      if (!panel) return;
      panel.replaceChildren();
      if (!items.length) {
        var empty = document.createElement('p');
        empty.className = 'empty-hint';
        empty.textContent = '在正文划选任意英文句子，点击颜色圆点即可添加荧光高亮与批注。';
        panel.appendChild(empty);
        return;
      }
      var toolbar = document.createElement('div');
      toolbar.style.cssText = 'display:flex;justify-content:flex-end;margin-bottom:10px;';
      var expBtn = document.createElement('button');
      expBtn.type = 'button';
      expBtn.className = 'mini-button';
      expBtn.textContent = '⬇ 导出高亮 Markdown';
      expBtn.addEventListener('click', function () {
        var md = renderHighlightsMarkdown(items, articleId);
        if (LP.download) LP.download('lexipress-highlights-' + articleId + '.md', md, 'text/markdown');
      });
      toolbar.appendChild(expBtn);
      panel.appendChild(toolbar);

      items.forEach(function (item) {
        var card = document.createElement('div');
        card.className = 'hl-card hl-card--' + item.color;
        var quote = document.createElement('p');
        quote.className = 'hl-card__quote';
        quote.textContent = '“' + item.quote + '”';
        card.appendChild(quote);
        if (item.note) {
          var note = document.createElement('p');
          note.className = 'hl-card__note';
          note.textContent = item.note;
          card.appendChild(note);
        }
        var ops = document.createElement('div');
        ops.className = 'hl-card__ops';
        var editBtn = document.createElement('button');
        editBtn.type = 'button';
        editBtn.className = 'mini-button';
        editBtn.textContent = item.note ? '改批注' : '+ 批注';
        editBtn.addEventListener('click', function () {
          var next = window.prompt('编辑批注内容：', item.note || '');
          if (next === null) return;
          upsert(Object.assign({}, item, { note: next, updatedAt: new Date().toISOString() }));
          renderPanel();
        });
        var delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'mini-button';
        delBtn.textContent = '删除';
        delBtn.addEventListener('click', function () {
          remove(item.id);
          renderPanel();
        });
        ops.append(editBtn, delBtn);
        card.appendChild(ops);
        panel.appendChild(card);
      });
    }

    if (pill) {
      pill.addEventListener('click', function (ev) {
        var btn = ev.target && ev.target.closest && ev.target.closest('[data-highlight-color]');
        if (!btn) return;
        var color = btn.getAttribute('data-highlight-color') || 'amber';
        var sel = window.getSelection && window.getSelection();
        var quote = sel ? String(sel.toString() || '').trim() : '';
        if (quote.length < 3) {
          if (LP.toast) LP.toast('请先划选至少 3 个字符的英文句子');
          return;
        }
        var anchorEl = sel && sel.anchorNode && (sel.anchorNode.nodeType === 1 ? sel.anchorNode : sel.anchorNode.parentElement);
        var paraEl = anchorEl && anchorEl.closest && anchorEl.closest('.para');
        var paraUid = (paraEl && (paraEl.getAttribute('data-para-uid') || ('p-' + (paraEl.getAttribute('data-para-index') || '0')))) || 'p-0';
        var fullText = (paraEl && paraEl.textContent) || '';
        var start = Math.max(0, fullText.indexOf(quote));
        var end = start + quote.length;
        var note = btn.hasAttribute('data-highlight-note') ? (window.prompt('添加批注（可选）：', '') || '') : '';
        upsert({
          articleId: articleId,
          articleTitle: articleTitle,
          paraUid: paraUid,
          start: start,
          end: end,
          quote: quote,
          color: color,
          note: note
        });
        if (sel && sel.removeAllRanges) sel.removeAllRanges();
        pill.hidden = true;
        renderPanel();
        if (LP.toast) LP.toast('✨ 已保存高亮（' + (COLOR_LABELS[color] || color) + '）');
      });
    }

    renderPanel();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})(typeof window !== 'undefined' ? window : globalThis);
