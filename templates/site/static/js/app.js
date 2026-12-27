/* ==========================================================================
   LexiPress · app.js
   全局交互：主题切换、学习工作台抽屉、LocalStorage 统计、Anki / Markdown 导出。
   所有持久化键统一 `lexipress_` 前缀。
   ========================================================================== */
(function () {
  'use strict';

  var LP = window.LEXIPRESS = window.LEXIPRESS || {};
  LP.baseUrl = LP.baseUrl || '';
  LP.defaultTheme = LP.defaultTheme || 'paper';

  var KEYS = {
    theme: 'lexipress_theme',
    prefs: 'lexipress_reader_prefs',
    history: 'lexipress_read_history',
    sync: 'lexipress_gist_sync',
    vocab: 'lexipress_vocab_book'
  };
  LP.KEYS = KEYS;

  var THEME_ORDER = ['paper', 'sepia', 'ink'];
  var THEME_LABEL = { paper: '晨纸白', sepia: '羊皮纸', ink: '静谧夜' };

  /* ----------------------------------------------------------------------
     安全读写：隐私模式 / 禁用 localStorage 时不抛错
     ---------------------------------------------------------------------- */
  function readJSON(key, fallback) {
    try {
      var raw = localStorage.getItem(key);
      if (!raw) return fallback;
      var parsed = JSON.parse(raw);
      return parsed == null ? fallback : parsed;
    } catch (e) {
      return fallback;
    }
  }

  function writeJSON(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
      return true;
    } catch (e) {
      return false;
    }
  }

  function readString(key, fallback) {
    try {
      return localStorage.getItem(key) || fallback;
    } catch (e) {
      return fallback;
    }
  }

  function writeString(key, value) {
    try {
      localStorage.setItem(key, value);
      return true;
    } catch (e) {
      return false;
    }
  }

  LP.readJSON = readJSON;
  LP.writeJSON = writeJSON;
  LP.readString = readString;
  LP.writeString = writeString;

  /* ----------------------------------------------------------------------
     主题
     ---------------------------------------------------------------------- */
  function currentTheme() {
    var t = document.documentElement.getAttribute('data-theme');
    return THEME_ORDER.indexOf(t) >= 0 ? t : LP.defaultTheme;
  }

  function applyTheme(theme, persist) {
    if (THEME_ORDER.indexOf(theme) < 0) theme = LP.defaultTheme;
    document.documentElement.setAttribute('data-theme', theme);
    if (persist) writeString(KEYS.theme, theme);
    document.querySelectorAll('.theme-dot').forEach(function (dot) {
      dot.classList.toggle('is-active', dot.getAttribute('data-theme-value') === theme);
    });
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) {
      meta.setAttribute('content', theme === 'ink' ? '#121417' : theme === 'sepia' ? '#f4ecd8' : '#faf8f5');
    }
    return theme;
  }

  function cycleTheme() {
    var idx = THEME_ORDER.indexOf(currentTheme());
    var next = THEME_ORDER[(idx + 1) % THEME_ORDER.length];
    applyTheme(next, true);
    toast('主题 · ' + (THEME_LABEL[next] || next));
  }

  LP.applyTheme = applyTheme;
  LP.currentTheme = currentTheme;
  LP.cycleTheme = cycleTheme;

  /* ----------------------------------------------------------------------
     Toast
     ---------------------------------------------------------------------- */
  var toastTimer = null;
  function toast(message) {
    var el = document.querySelector('[data-role="toast"]');
    if (!el) return;
    el.textContent = message;
    el.classList.add('is-visible');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.classList.remove('is-visible');
    }, 1900);
  }
  LP.toast = toast;

  /* ----------------------------------------------------------------------
     阅读历史 / 打卡统计
     ---------------------------------------------------------------------- */
  function getHistory() {
    var h = readJSON(KEYS.history, null);
    if (!h || typeof h !== 'object') h = {};
    if (!Array.isArray(h.readIds)) h.readIds = [];
    if (typeof h.streakDays !== 'number') h.streakDays = 0;
    if (!h.lastReadDate) h.lastReadDate = '';
    return h;
  }

  function todayStr() {
    var d = new Date();
    var m = d.getMonth() + 1;
    var day = d.getDate();
    return d.getFullYear() + '-' + (m < 10 ? '0' + m : m) + '-' + (day < 10 ? '0' + day : day);
  }

  function dayDiff(a, b) {
    // a, b: 'YYYY-MM-DD'
    var pa = a.split('-').map(Number);
    var pb = b.split('-').map(Number);
    var da = Date.UTC(pa[0], pa[1] - 1, pa[2]);
    var db = Date.UTC(pb[0], pb[1] - 1, pb[2]);
    return Math.round((da - db) / 86400000);
  }

  function markRead(articleId) {
    var h = getHistory();
    if (h.readIds.indexOf(articleId) < 0) h.readIds.push(articleId);
    var today = todayStr();
    // v2.6 Phase 5：逐日阅读活跃度（旧 history 无此字段时安全补齐）
    h.activity = h.activity && typeof h.activity === 'object' ? h.activity : {};
    h.activity[today] = (Number(h.activity[today]) || 0) + 1;
    if (h.lastReadDate !== today) {
      if (h.lastReadDate && dayDiff(today, h.lastReadDate) === 1) {
        h.streakDays = (h.streakDays || 0) + 1;
      } else if (!h.lastReadDate || dayDiff(today, h.lastReadDate) > 1) {
        h.streakDays = 1;
      }
      h.lastReadDate = today;
    } else if (!h.streakDays) {
      h.streakDays = 1;
    }
    writeJSON(KEYS.history, h);
    return h;
  }

  function isRead(articleId) {
    var h = getHistory();
    return h.readIds.indexOf(articleId) >= 0;
  }

  function getStats() {
    var h = getHistory();
    var book = getVocabBook();
    return {
      streak: h.streakDays || 0,
      readCount: h.readIds ? h.readIds.length : 0,
      vocabCount: book.length
    };
  }

  LP.markRead = markRead;
  LP.isRead = isRead;
  LP.getStats = getStats;
  LP.todayStr = todayStr;

  /* ----------------------------------------------------------------------
     生词本
     ---------------------------------------------------------------------- */
  function getVocabBook() {
    if (LP.learningStore && LP.learningStore.ready) return LP.learningStore.getVocabBook();
    var book = readJSON(KEYS.vocab, []);
    return Array.isArray(book) ? book : [];
  }

  function normalizeTerm(term) {
    return String(term || '').trim().toLowerCase();
  }

  function isSaved(term) {
    var key = normalizeTerm(term);
    return getVocabBook().some(function (item) {
      return normalizeTerm(item.term) === key;
    });
  }

  function saveVocab(entry) {
    if (!entry || !entry.term) return { ok: false, reason: 'empty' };
    if (LP.learningStore && LP.learningStore.ready) return LP.learningStore.journalLegacySave(entry);
    if (LP.learningStore && !LP.learningStore.error) return { ok: false, reason: 'not_ready' };
    var book = getVocabBook();
    var key = normalizeTerm(entry.term);
    var existing = book.findIndex(function (item) {
      return normalizeTerm(item.term) === key;
    });
    var previous = existing >= 0 ? book[existing] : {};
    var record = Object.assign({}, previous, {
      term: String(entry.term).trim(),
      phonetic: entry.phonetic || '',
      meaning_zh: entry.meaning_zh || '',
      note: entry.note || '',
      pos: entry.pos || '',
      source: entry.source || '',
      articleId: entry.articleId || '',
      surface: entry.surface || previous.surface || '',
      context_en: entry.context_en || previous.context_en || '',
      srs_level: entry.srs_level == null ? (previous.srs_level || 0) : entry.srs_level,
      next_review: entry.next_review || previous.next_review || todayStr(),
      savedAt: previous.savedAt || new Date().toISOString(),
      updatedAt: new Date().toISOString()
    });
    if (existing >= 0) {
      book[existing] = record;
      writeJSON(KEYS.vocab, book);
      updateBadges();
      return { ok: true, action: 'updated', count: book.length };
    }
    book.unshift(record);
    writeJSON(KEYS.vocab, book);
    updateBadges();
    return { ok: true, action: 'added', count: book.length };
  }

  function removeVocab(term) {
    if (LP.learningStore && LP.learningStore.ready) return LP.learningStore.journalLegacyRemove(term);
    if (LP.learningStore && !LP.learningStore.error) return -1;
    var key = normalizeTerm(term);
    var book = getVocabBook().filter(function (item) {
      return normalizeTerm(item.term) !== key;
    });
    writeJSON(KEYS.vocab, book);
    updateBadges();
    return book.length;
  }

  LP.getVocabBook = getVocabBook;
  LP.saveVocab = saveVocab;
  LP.removeVocab = removeVocab;
  LP.isSaved = isSaved;

  /* ----------------------------------------------------------------------
     徽标与统计刷新
     ---------------------------------------------------------------------- */
  function updateBadges() {
    var stats = getStats();
    var badge = document.querySelector('[data-role="vocab-badge"]');
    if (badge) {
      if (stats.vocabCount > 0) {
        badge.textContent = stats.vocabCount > 99 ? '99+' : String(stats.vocabCount);
        badge.hidden = false;
      } else {
        badge.hidden = true;
      }
    }
    var streakEl = document.querySelector('[data-role="stat-streak"]');
    if (streakEl) streakEl.textContent = String(stats.streak);
    var readEl = document.querySelector('[data-role="stat-read"]');
    if (readEl) readEl.textContent = String(stats.readCount);
    var vocabEl = document.querySelector('[data-role="stat-vocab"]');
    if (vocabEl) vocabEl.textContent = String(stats.vocabCount);

    // v2.8：首页首屏只渲染第 1 页，已读进度不能再按 DOM 卡片数统计，
    // 改为「已读总数 / 全站已发布总数」，分母由服务端写入 data-total。
    var readCount = document.querySelector('[data-role="read-count"]');
    var readTotal = document.querySelector('[data-role="read-total"]');
    var fill = document.querySelector('[data-role="read-fill"]');
    if (readCount && readTotal) {
      var homeTotal = parseInt(readTotal.getAttribute('data-total') || '0', 10) || 0;
      var homeRead = homeTotal > 0 ? Math.min(stats.readCount, homeTotal) : 0;
      readCount.textContent = String(homeRead);
      if (fill && homeTotal > 0) {
        fill.style.width = Math.min(100, (homeRead / homeTotal) * 100) + '%';
      }
    }
    renderVocabList();
    updateDueCount();
  }
  LP.updateBadges = updateBadges;

  /* ----------------------------------------------------------------------
     生词本渲染
     ---------------------------------------------------------------------- */
  function articleHref(articleId) {
    if (!articleId) return '';
    return LP.baseUrl + '/articles/' + articleId + '/';
  }

  function renderVocabList() {
    var listEl = document.querySelector('[data-role="vocab-list"]');
    var emptyEl = document.querySelector('[data-role="vocab-empty"]');
    if (!listEl) return;
    var filterEl = document.querySelector('[data-role="vocab-filter"]');
    var filter = filterEl ? filterEl.value.trim().toLowerCase() : '';
    var book = getVocabBook();
    if (filter) {
      book = book.filter(function (item) {
        return (
          String(item.term || '').toLowerCase().indexOf(filter) >= 0 ||
          String(item.meaning_zh || '').toLowerCase().indexOf(filter) >= 0
        );
      });
    }
    listEl.innerHTML = '';
    if (!book.length) {
      if (emptyEl) emptyEl.style.display = 'block';
      return;
    }
    if (emptyEl) emptyEl.style.display = 'none';

    book.forEach(function (item) {
      var li = document.createElement('li');
      li.className = 'vocab-entry';

      var head = document.createElement('div');
      head.className = 'vocab-entry__head';
      var term = document.createElement('span');
      term.className = 'vocab-entry__term';
      term.textContent = item.term;
      var phon = document.createElement('span');
      phon.className = 'vocab-entry__phonetic';
      phon.textContent = item.phonetic || '';
      head.appendChild(term);
      head.appendChild(phon);
      li.appendChild(head);

      if (item.meaning_zh) {
        var meaning = document.createElement('p');
        meaning.className = 'vocab-entry__meaning';
        meaning.textContent = item.meaning_zh;
        li.appendChild(meaning);
      }

      var foot = document.createElement('div');
      foot.className = 'vocab-entry__foot';

      var speakBtn = document.createElement('button');
      speakBtn.className = 'mini-button';
      speakBtn.type = 'button';
      speakBtn.textContent = '🔊';
      speakBtn.setAttribute('aria-label', '朗读 ' + item.term);
      speakBtn.addEventListener('click', function () {
        speak(item.term);
      });
      foot.appendChild(speakBtn);

      if (item.articleId) {
        var link = document.createElement('a');
        link.href = articleHref(item.articleId);
        link.textContent = item.source ? truncate(item.source, 22) : '查看原文';
        foot.appendChild(link);
      }

      var delBtn = document.createElement('button');
      delBtn.className = 'mini-button';
      delBtn.type = 'button';
      delBtn.textContent = '删除';
      delBtn.style.marginLeft = 'auto';
      delBtn.addEventListener('click', function () {
        removeVocab(item.term);
        toast('已从生词本移除 · ' + item.term);
      });
      foot.appendChild(delBtn);

      li.appendChild(foot);
      listEl.appendChild(li);
    });
  }

  function truncate(text, n) {
    text = String(text || '');
    return text.length > n ? text.slice(0, n - 1) + '…' : text;
  }

  /* ----------------------------------------------------------------------
     发音（Web Speech API）
     ---------------------------------------------------------------------- */
  function speak(text) {
    if (!text) return;
    if (LP.readAlong && LP.readAlong.active) LP.readAlong.stop();
    if (!('speechSynthesis' in window)) {
      toast('当前浏览器不支持语音朗读');
      return;
    }
    try {
      window.speechSynthesis.cancel();
      var utter = new SpeechSynthesisUtterance(String(text));
      utter.lang = 'en-US';
      utter.rate = 0.92;
      utter.pitch = 1;
      var voices = window.speechSynthesis.getVoices();
      for (var i = 0; i < voices.length; i++) {
        if (/en[-_]US/i.test(voices[i].lang)) {
          utter.voice = voices[i];
          break;
        }
      }
      window.speechSynthesis.speak(utter);
    } catch (e) {
      toast('朗读失败');
    }
  }
  LP.speak = speak;

  /* ----------------------------------------------------------------------
     导出
     ---------------------------------------------------------------------- */
  function download(filename, content, mime) {
    try {
      var blob = new Blob([content], { type: (mime || 'text/plain') + ';charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      setTimeout(function () {
        URL.revokeObjectURL(url);
      }, 1000);
      return true;
    } catch (e) {
      toast('导出失败，请检查浏览器权限');
      return false;
    }
  }

  function csvEscape(value) {
    var s = String(value == null ? '' : value);
    if (/[",\n\r]/.test(s)) {
      return '"' + s.replace(/"/g, '""') + '"';
    }
    return s;
  }

  function exportAnki() {
    var book = getVocabBook();
    if (!book.length) {
      toast('生词本为空，先收藏几个词吧');
      return;
    }
    var rows = ['Word,Phonetic,Meaning,Context,Source'];
    book.forEach(function (item) {
      rows.push(
        [
          csvEscape(item.term),
          csvEscape(item.phonetic),
          csvEscape(item.meaning_zh),
          csvEscape(item.context_en || item.note),
          csvEscape(item.source)
        ].join(',')
      );
    });
    // UTF-8 BOM，确保 Excel / Anki 导入中文不乱码
    var content = '\ufeff' + rows.join('\r\n') + '\r\n';
    if (download('lexipress-vocab-' + todayStr() + '.csv', content, 'text/csv')) {
      toast('已导出 Anki CSV · ' + book.length + ' 词');
    }
  }

  function exportMarkdown() {
    var book = getVocabBook();
    if (!book.length) {
      toast('生词本为空，先收藏几个词吧');
      return;
    }
    var stats = getStats();
    var lines = [];
    lines.push('# LexiPress 生词复习清单');
    lines.push('');
    lines.push('- 导出日期：' + todayStr());
    lines.push('- 生词数：' + book.length);
    lines.push('- 已读文章：' + stats.readCount);
    lines.push('- 连续打卡：' + stats.streak + ' 天');
    lines.push('');
    lines.push('---');
    lines.push('');
    book.forEach(function (item, idx) {
      lines.push('## ' + (idx + 1) + '. ' + item.term);
      lines.push('');
      if (item.phonetic) lines.push('- **音标**：' + item.phonetic);
      if (item.pos) lines.push('- **词性**：' + item.pos);
      if (item.meaning_zh) lines.push('- **释义**：' + item.meaning_zh);
      if (item.note) lines.push('- **用法**：' + item.note);
      if (item.source) {
        var src = item.source;
        if (item.articleId) {
          src = '[' + src + '](' + articleHref(item.articleId) + ')';
        }
        lines.push('- **来源**：' + src);
      }
      if (item.savedAt) lines.push('- **收藏于**：' + String(item.savedAt).slice(0, 10));
      lines.push('');
    });
    if (LP.highlights && typeof LP.highlights.loadAll === 'function' && typeof LP.highlights.renderHighlightsMarkdown === 'function') {
      var hlMd = LP.highlights.renderHighlightsMarkdown(LP.highlights.loadAll());
      if (hlMd) {
        lines.push('---');
        lines.push('');
        lines.push(hlMd);
      }
    }
    var content = lines.join('\n');
    if (download('lexipress-vocab-' + todayStr() + '.md', content, 'text/markdown')) {
      toast('已导出 Markdown · ' + book.length + ' 词');
    }
  }

  LP.exportAnki = exportAnki;
  LP.exportMarkdown = exportMarkdown;
  LP.download = download;

  /* ----------------------------------------------------------------------
     遮罩 / 抽屉
     ---------------------------------------------------------------------- */
  function setOverlay(target, open) {
    document.querySelectorAll('[data-role="overlay"]').forEach(function (el) {
      if (el.getAttribute('data-target') === target) {
        el.hidden = !open;
        el.classList.toggle('is-open', open);
      }
    });
  }

  function anyOpen() {
    return (
      document.querySelector('.palette.is-open') ||
      document.querySelector('.drawer.is-open') ||
      document.querySelector('.sheet.is-open')
    );
  }

  function openDrawer() {
    var el = document.querySelector('[data-role="drawer"]');
    if (!el) return;
    el.classList.add('is-open');
    setOverlay('drawer', true);
    document.body.classList.add('is-locked');
    renderVocabList();
  }

  function closeDrawer() {
    var el = document.querySelector('[data-role="drawer"]');
    if (!el) return;
    el.classList.remove('is-open');
    setOverlay('drawer', false);
    if (!anyOpen()) document.body.classList.remove('is-locked');
  }

  LP.openDrawer = openDrawer;
  LP.closeDrawer = closeDrawer;

  /* ----------------------------------------------------------------------
     RSS 订阅中心弹窗与一键复制
     ---------------------------------------------------------------------- */
  function resolveFeedUrl(path) {
    var base = (LP.baseUrl || '').replace(/\/+$/, '');
    var origin = (LP.publicOrigin || '').replace(/\/+$/, '') || window.location.origin;
    var rel = path.charAt(0) === '/' ? path : '/' + path;
    return origin + base + rel;
  }

  function openSubscribeModal() {
    var modal = document.querySelector('[data-role="subscribe-modal"]');
    var overlay = document.querySelector('[data-role="overlay"][data-target="subscribe"]');
    if (!modal || !overlay) return;
    modal.querySelectorAll('.subscribe-item__url').forEach(function (input) {
      var btn = input.parentElement && input.parentElement.querySelector('[data-feed-path]');
      if (btn) input.value = resolveFeedUrl(btn.getAttribute('data-feed-path') || '/feed.xml');
    });
    modal.hidden = false;
    overlay.hidden = false;
    requestAnimationFrame(function () {
      overlay.classList.add('is-open');
      modal.classList.add('is-open');
    });
  }

  function closeSubscribeModal() {
    var modal = document.querySelector('[data-role="subscribe-modal"]');
    var overlay = document.querySelector('[data-role="overlay"][data-target="subscribe"]');
    if (!modal || !overlay) return;
    overlay.classList.remove('is-open');
    modal.classList.remove('is-open');
    modal.hidden = true;
    overlay.hidden = true;
  }

  function copyFeedUrl(btn) {
    var path = btn.getAttribute('data-feed-path') || '/feed.xml';
    var url = resolveFeedUrl(path);
    var originalText = btn.getAttribute('data-orig-label') || btn.textContent;
    btn.setAttribute('data-orig-label', originalText);

    function markCopied() {
      btn.textContent = '已复制';
      btn.classList.add('is-copied');
      toast('订阅链接已复制：' + path);
      setTimeout(function () {
        btn.textContent = originalText;
        btn.classList.remove('is-copied');
      }, 1800);
    }

    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(url).then(markCopied).catch(function () {
        fallbackCopy(url, markCopied);
      });
    } else {
      fallbackCopy(url, markCopied);
    }
  }

  function fallbackCopy(text, onDone) {
    try {
      var ta = document.createElement('textarea');
      ta.value = text;
      ta.setAttribute('readonly', '');
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      var ok = document.execCommand('copy');
      document.body.removeChild(ta);
      if (ok && onDone) onDone();
      else toast('请手动复制：' + text);
    } catch (e) {
      toast('请手动复制：' + text);
    }
  }

  /* ----------------------------------------------------------------------
     事件绑定
     ---------------------------------------------------------------------- */
  function bindGlobal() {
    document.addEventListener('click', function (event) {
      var actionEl = event.target.closest('[data-action]');
      if (actionEl) {
        var action = actionEl.getAttribute('data-action');
        if (action === 'open-subscribe') {
          openSubscribeModal();
          return;
        }
        if (action === 'close-subscribe') {
          closeSubscribeModal();
          return;
        }
        if (action === 'copy-feed') {
          copyFeedUrl(actionEl);
          return;
        }
        if (action === 'cycle-theme') {
          cycleTheme();
          return;
        }
        if (action === 'open-drawer') {
          openDrawer();
          return;
        }
        if (action === 'close-drawer') {
          closeDrawer();
          return;
        }
        if (action === 'export-anki') {
          exportAnki();
          return;
        }
        if (action === 'export-markdown') {
          exportMarkdown();
          return;
        }
        if (action === 'export-known-words') {
          exportKnownWords();
          return;
        }
        if (action === 'reset-filters') {
          if (typeof window.lexipressResetFilters === 'function') window.lexipressResetFilters();
          return;
        }
        if (action === 'open-search') {
          if (typeof window.lexipressOpenSearch === 'function') window.lexipressOpenSearch();
          return;
        }
      }

      // 点击遮罩关闭
      var overlay = event.target.closest('[data-role="overlay"]');
      if (overlay) {
        var target = overlay.getAttribute('data-target');
        if (target === 'drawer') closeDrawer();
        if (target === 'subscribe') closeSubscribeModal();
        if (target === 'palette' && typeof window.lexipressCloseSearch === 'function') window.lexipressCloseSearch();
        if (target === 'sheet' && typeof window.lexipressCloseSheet === 'function') window.lexipressCloseSheet();
      }
    });

    var filterEl = document.querySelector('[data-role="vocab-filter"]');
    if (filterEl) {
      filterEl.addEventListener('input', renderVocabList);
    }

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape') {
        closeDrawer();
        closeSubscribeModal();
        if (typeof window.lexipressCloseSheet === 'function') window.lexipressCloseSheet();
      }
    });
  }

  /* ----------------------------------------------------------------------
     首页：v2.8 HybridPaginationEngine
     首屏真静态（SSR 12 篇）+ 惰性全量目录 + 真页码分页 + URL 状态记忆
     - 默认状态（第 1 页 / 无筛选 / 默认排序 / 默认每页）零额外请求；
     - 翻页、筛选、排序、切换每页条数才惰性拉取 articles-catalog.json 一次并内存缓存；
     - 动态卡片一律 createElement + textContent，杜绝 innerHTML 拼接。
     ---------------------------------------------------------------------- */
  function initHome() {
    var grid = document.querySelector('[data-role="grid"]');
    if (!grid) return;
    var pager = LP.catalogPager;
    var hero = document.querySelector('[data-role="hero"][data-article-id]');
    var heroId = grid.getAttribute('data-featured-id') || (hero ? hero.getAttribute('data-article-id') : '');
    var ssrCards = Array.prototype.slice.call(grid.querySelectorAll('.card[data-article-id]'));
    var ssrTotal = parseInt(grid.getAttribute('data-total-grid') || '0', 10) || ssrCards.length;
    var totalArticles = parseInt(grid.getAttribute('data-total-articles') || '0', 10) || ssrTotal;
    var catalogUrl = grid.getAttribute('data-catalog-url') || ((LP.baseUrl || '') + '/articles-catalog.json');
    var filterSummary = document.querySelector('[data-role="filter-summary"]');
    var filterReset = document.querySelector('[data-role="filter-reset"]');
    var emptyState = document.querySelector('[data-role="empty-state"]');
    var pageControls = document.querySelector('[data-role="page-controls"]');
    var pageNumbers = document.querySelector('[data-role="page-numbers"]');
    var pagePrev = document.querySelector('[data-role="page-prev"]');
    var pageNext = document.querySelector('[data-role="page-next"]');
    var pageStatus = document.querySelector('[data-role="page-status"]');

    // 分页内核缺失时（极端缓存错配）退化为只同步已读态，不阻塞页面。
    if (!pager) {
      ssrCards.forEach(function (card) { syncCardRead(card); });
      return;
    }

    var defaultPageSize = pager.normalizePageSize(grid.getAttribute('data-page-size'));
    var DEFAULTS = {
      page: 1,
      source: 'all',
      category: 'all',
      level: 'all',
      state: 'all',
      sort: 'latest',
      size: defaultPageSize
    };

    var state = pager.parseQueryState(window.location.search, DEFAULTS);
    var catalog = null;        // { items, featuredId, total }
    var catalogPromise = null;
    var renderToken = 0;

    /* --------------------------- 已读态同步 --------------------------- */
    function readIds() {
      var history = getHistory();
      return history.readIds || [];
    }

    function hasFilter() {
      return (
        state.source !== 'all' || state.category !== 'all' || state.level !== 'all' || state.state !== 'all'
      );
    }

    // Hero 只在「第 1 页 + 无筛选 + 默认排序」时展示；其余情况收起，让用户聚焦列表。
    function heroVisible() {
      return state.page === 1 && !hasFilter() && state.sort === 'latest';
    }

    // Hero 展示期间网格排除头条文章（避免同一屏重复）；Hero 收起且「无筛选 + 默认排序」时
    // 仍排除它——头条已作为 Hero 占据第 1 页首屏，后续页无需再重复。
    // 一旦开启筛选或非默认排序，Hero 文章必须参与全站筛选/排序，绝不漏掉头条。
    function excludeFeatured() {
      return !hasFilter() && state.sort === 'latest';
    }

    function syncCardRead(card) {
      var read = isRead(card.getAttribute('data-article-id'));
      card.setAttribute('data-read', read ? '1' : '0');
      card.classList.toggle('is-read', read);
      var dot = card.querySelector('[data-role="read-dot"]');
      if (dot) dot.setAttribute('title', read ? '已精读' : '未读');
    }

    function syncHero() {
      if (!hero) return;
      hero.classList.toggle('is-hidden', !heroVisible());
      var read = isRead(hero.getAttribute('data-article-id'));
      hero.setAttribute('data-read', read ? '1' : '0');
      hero.classList.toggle('is-read', read);
      var badge = hero.querySelector('[data-role="hero-read-badge"]');
      if (badge) badge.hidden = !read;
    }

    /* --------------------- 安全 DOM 卡片渲染（零 innerHTML） --------------------- */
    function el(tag, className, value) {
      var node = document.createElement(tag);
      if (className) node.className = className;
      if (value != null && value !== '') node.textContent = String(value);
      return node;
    }

    function renderCardNode(item, index) {
      var card = document.createElement('article');
      card.className = 'card';
      card.setAttribute('data-article-id', item.id);
      card.setAttribute('data-card-index', String(index));
      card.setAttribute('data-source', item.source_id || item.source || '');
      card.setAttribute('data-category', item.primary_category || '');
      card.setAttribute('data-content-type', item.content_type || '');
      card.setAttribute('data-level', item.difficulty || '');
      card.setAttribute('data-read', '0');

      var top = el('div', 'card__top');
      top.appendChild(el('span', 'card__source', item.source));
      top.appendChild(el('span', 'card__date', item.published_display));
      var dot = el('span', 'card__read-dot');
      dot.setAttribute('data-role', 'read-dot');
      dot.setAttribute('title', '阅读状态');
      dot.setAttribute('aria-hidden', 'true');
      top.appendChild(dot);
      card.appendChild(top);

      var title = el('h2', 'card__title');
      var link = document.createElement('a');
      link.setAttribute('href', articleHref(item.id));
      link.textContent = item.title || '';
      title.appendChild(link);
      card.appendChild(title);

      if (item.editorial_note) card.appendChild(el('p', 'card__note', '✦ ' + item.editorial_note));
      card.appendChild(el('p', 'card__excerpt', item.excerpt));

      if (item.primary_category || item.content_type) {
        var taxonomy = el('div', 'card__taxonomy');
        if (item.primary_category) taxonomy.appendChild(el('span', 'tax-badge tax-badge--category', item.category_label));
        if (item.content_type) taxonomy.appendChild(el('span', 'tax-badge tax-badge--type', item.content_type_label));
        card.appendChild(taxonomy);
      }

      if (item.tags && item.tags.length) {
        var tags = el('div', 'card__tags');
        item.tags.slice(0, 3).forEach(function (tag) {
          tags.appendChild(el('span', 'card__tag', tag));
        });
        card.appendChild(tags);
      }

      var bottom = el('div', 'card__bottom');
      bottom.appendChild(el('span', 'badge-level', item.difficulty));
      bottom.appendChild(el('span', null, (item.word_count || 0) + ' words'));
      bottom.appendChild(el('span', null, (item.read_time_min || 0) + ' min'));
      if (item.vocab_count) bottom.appendChild(el('span', null, item.vocab_count + ' vocab'));
      var arrow = el('span', 'card__arrow', '→');
      arrow.setAttribute('aria-hidden', 'true');
      bottom.appendChild(arrow);
      card.appendChild(bottom);

      syncCardRead(card);
      return card;
    }

    /* --------------------------- 分页条渲染 --------------------------- */
    function renderPagination(pageInfo) {
      if (pageNumbers) {
        pageNumbers.replaceChildren();
        pager.buildPageNumbers(pageInfo.page, pageInfo.totalPages).forEach(function (value) {
          if (value === pager.ELLIPSIS) {
            var gap = el('span', 'pagination__gap', '…');
            gap.setAttribute('aria-hidden', 'true');
            pageNumbers.appendChild(gap);
            return;
          }
          var btn = document.createElement('button');
          btn.type = 'button';
          btn.className = 'pagination__page' + (value === pageInfo.page ? ' is-active' : '');
          btn.setAttribute('data-action', 'page-goto');
          btn.setAttribute('data-page', String(value));
          btn.setAttribute('aria-label', '第 ' + value + ' 页');
          if (value === pageInfo.page) btn.setAttribute('aria-current', 'page');
          btn.textContent = String(value);
          pageNumbers.appendChild(btn);
        });
      }
      if (pageControls) pageControls.hidden = pageInfo.totalPages <= 1;
      if (pagePrev) pagePrev.disabled = pageInfo.page <= 1;
      if (pageNext) pageNext.disabled = pageInfo.page >= pageInfo.totalPages;
      if (pageStatus) {
        pageStatus.textContent =
          '第 ' + pageInfo.page + ' / ' + pageInfo.totalPages + ' 页 · 共 ' + displayTotal(pageInfo) + ' 篇';
      }
    }

    function syncSummary(pageInfo) {
      var active = !pager.isDefaultState(state, DEFAULTS);
      if (filterSummary) {
        filterSummary.textContent = active
          ? '匹配 ' + pageInfo.total + ' / ' + totalArticles + ' 篇'
          : '共 ' + totalArticles + ' 篇';
      }
      if (filterReset) filterReset.hidden = !active;
    }

    function syncPills() {
      ['source', 'category', 'level', 'state', 'sort'].forEach(function (group) {
        var current = String(state[group] || 'all');
        document.querySelectorAll('.pill[data-filter="' + group + '"]').forEach(function (btn) {
          btn.classList.toggle('is-active', btn.getAttribute('data-value') === current);
        });
      });
    }

    function syncSizeButtons() {
      document.querySelectorAll('[data-action="page-size"]').forEach(function (btn) {
        var active = parseInt(btn.getAttribute('data-size'), 10) === state.size;
        btn.classList.toggle('is-active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
    }

    /* --------------------------- URL 状态 --------------------------- */
    function syncUrl(mode) {
      var query = pager.serializeQueryState(state, DEFAULTS);
      var next = window.location.pathname + (query ? '?' + query : '') + (window.location.hash || '');
      var currentUrl = window.location.pathname + window.location.search + (window.location.hash || '');
      if (next === currentUrl) return;
      if (mode === 'push') window.history.pushState({ lpPage: state.page }, '', next);
      else if (mode === 'replace') window.history.replaceState({ lpPage: state.page }, '', next);
    }

    function scrollToFilterBar() {
      var anchor = document.querySelector('.filter-bar') || grid;
      if (!anchor || typeof anchor.scrollIntoView !== 'function') return;
      var reduce = false;
      try {
        reduce = !!(window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      } catch (e) {
        reduce = false;
      }
      anchor.scrollIntoView({ behavior: reduce ? 'auto' : 'smooth', block: 'start' });
    }

    /* --------------------------- 惰性目录 --------------------------- */
    function loadCatalog() {
      if (catalog) return Promise.resolve(catalog);
      if (catalogPromise) return catalogPromise;
      catalogPromise = fetch(catalogUrl, { credentials: 'same-origin' })
        .then(function (response) {
          if (!response.ok) throw new Error('HTTP ' + response.status);
          return response.json();
        })
        .then(function (data) {
          catalog = {
            items: data && Array.isArray(data.items) ? data.items : [],
            featuredId: (data && data.featured_id) || heroId || '',
            total: (data && data.total) || 0
          };
          return catalog;
        })
        .catch(function (error) {
          catalogPromise = null;
          throw error;
        });
      return catalogPromise;
    }

    function filteredPool() {
      var items = pager.filterCatalog(catalog.items, {
        source: state.source,
        category: state.category,
        level: state.level,
        state: state.state,
        readIds: readIds(),
        excludeId: excludeFeatured() ? catalog.featuredId || heroId : ''
      });
      return pager.sortCatalog(items, state.sort);
    }

    // 状态栏总篇数：无筛选时按全站已发布数计（Hero 也算一篇），
    // 有筛选时按实际匹配数计，避免「23 / 24」的口径撕裂。
    function displayTotal(pageInfo) {
      return hasFilter() ? pageInfo.total : Math.max(totalArticles, pageInfo.total);
    }

    function renderPool(pool, pageInfo) {
      var fragment = document.createDocumentFragment();
      pageInfo.items.forEach(function (item, index) {
        fragment.appendChild(renderCardNode(item, pageInfo.startIndex + index));
      });
      Array.prototype.slice.call(grid.querySelectorAll('.card[data-article-id]')).forEach(function (node) {
        node.remove();
      });
      grid.insertBefore(fragment, grid.firstChild);
      grid.setAttribute('data-visible-count', String(pageInfo.items.length));
      grid.classList.toggle('grid--two', pageInfo.items.length === 2);
      grid.classList.toggle('grid--single', pageInfo.items.length === 1);
      if (emptyState) emptyState.hidden = pageInfo.total > 0;
      renderPagination(pageInfo);
      syncSummary(pageInfo);
    }

    /* --------------------------- 状态落地 --------------------------- */
    function applyState(options) {
      var opts = options || {};
      var token = ++renderToken;

      // 首屏默认视图：完全沿用 SSR HTML，零 fetch、零闪烁
      if (!catalog && pager.isDefaultState(state, DEFAULTS)) {
        ssrCards.forEach(syncCardRead);
        var ssrInfo = {
          page: 1,
          pageSize: state.size,
          total: ssrTotal,
          totalPages: Math.max(1, Math.ceil(ssrTotal / state.size)),
          startIndex: 0,
          endIndex: ssrCards.length
        };
        grid.setAttribute('data-visible-count', String(ssrCards.length));
        grid.classList.remove('grid--two', 'grid--single');
        if (emptyState) emptyState.hidden = ssrTotal > 0;
        renderPagination(ssrInfo);
        syncSummary(ssrInfo);
        syncHero();
        syncPills();
        syncSizeButtons();
        updateBadges();
        if (opts.url) syncUrl(opts.url);
        return;
      }

      loadCatalog().then(function () {
        if (token !== renderToken) return;
        var pool = filteredPool();
        var pageInfo = pager.paginateItems(pool, state.page, state.size);
        if (pageInfo.page !== state.page) state.page = pageInfo.page; // 越界页码回写
        renderPool(pool, pageInfo);
        syncHero();
        syncPills();
        syncSizeButtons();
        updateBadges();
        if (opts.url) syncUrl(opts.url);
        if (opts.scroll) scrollToFilterBar();
      }).catch(function () {
        if (token !== renderToken) return;
        toast('文章目录加载失败，已保留首屏内容');
      });
    }

    /* --------------------------- 事件绑定 --------------------------- */
    document.querySelectorAll('.pill[data-filter]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var group = btn.getAttribute('data-filter');
        var value = btn.getAttribute('data-value');
        if (!group || state[group] === value) return;
        state[group] = value;
        state.page = 1; // 筛选 / 排序变更回到第 1 页
        applyState({ url: 'push' });
      });
    });

    document.querySelectorAll('[data-action="page-size"]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var size = pager.normalizePageSize(btn.getAttribute('data-size'));
        if (size === state.size) return;
        state.size = size;
        state.page = 1;
        applyState({ url: 'push' });
      });
    });

    document.addEventListener('click', function (event) {
      var target = event.target && event.target.closest
        ? event.target.closest('[data-action="page-goto"], [data-action="page-prev"], [data-action="page-next"]')
        : null;
      if (!target) return;
      var action = target.getAttribute('data-action');
      var next = state.page;
      if (action === 'page-goto') next = parseInt(target.getAttribute('data-page'), 10);
      else if (action === 'page-prev') next = state.page - 1;
      else next = state.page + 1;
      if (!next || next === state.page) return;
      state.page = next;
      applyState({ url: 'push', scroll: true });
    });

    window.addEventListener('popstate', function () {
      state = pager.parseQueryState(window.location.search, DEFAULTS);
      applyState({ url: 'replace' });
    });

    window.lexipressResetFilters = function () {
      state = {
        page: 1,
        source: 'all',
        category: 'all',
        level: 'all',
        state: 'all',
        sort: 'latest',
        size: defaultPageSize
      };
      applyState({ url: 'push' });
    };

    // 已读状态变化时（同页其他脚本写入）重新分流
    window.lexipressRefreshHome = function () {
      applyState({});
    };

    applyState({ url: 'replace' });
  }

  /* ----------------------------------------------------------------------
     PWA：Service Worker 注册 / 离线状态条 / 离线缓存本文（v2.2）
     ---------------------------------------------------------------------- */
  function initPWA() {
    var base = (LP.baseUrl || '').replace(/\/$/, '');
    var swUrl = base + '/sw.js';
    var scope = base + '/';
    var offlineBar = document.querySelector('[data-role="offline-bar"]');
    var updateToast = document.querySelector('[data-role="sw-update-toast"]');
    var waitingWorker = null;

    function showOffline() {
      if (offlineBar) offlineBar.hidden = false;
    }
    function hideOffline() {
      if (offlineBar) offlineBar.hidden = true;
    }
    window.addEventListener('online', hideOffline);
    window.addEventListener('offline', showOffline);
    if (navigator.onLine === false) showOffline();

    if (!('serviceWorker' in navigator)) {
      // 无 SW 支持时，离线缓存按钮降级为提示
      document.querySelectorAll('[data-action="offline-cache"]').forEach(function (btn) {
        btn.addEventListener('click', function () {
          toast('当前浏览器不支持离线缓存');
        });
      });
      return;
    }

    navigator.serviceWorker.register(swUrl, { scope: scope }).then(function (reg) {
      if (reg.waiting && updateToast) {
        waitingWorker = reg.waiting;
        updateToast.hidden = false;
      }
      reg.addEventListener('updatefound', function () {
        var installing = reg.installing;
        if (!installing) return;
        installing.addEventListener('statechange', function () {
          if (installing.state === 'installed' && navigator.serviceWorker.controller && updateToast) {
            waitingWorker = installing;
            updateToast.hidden = false;
          }
        });
      });
    }).catch(function () { /* 注册失败（file:// 预览等）静默降级 */ });

    navigator.serviceWorker.addEventListener('message', function (event) {
      var data = event.data || {};
      if (data.type === 'ARTICLE_CACHED') {
        toast('已存入离线缓存，断网也能继续读');
        document.querySelectorAll('[data-action="offline-cache"]').forEach(function (btn) {
          btn.textContent = '✓ 已离线缓存';
        });
      }
    });

    document.addEventListener('click', function (event) {
      var target = event.target.closest('[data-action="sw-update"], [data-action="sw-dismiss"], [data-action="offline-cache"]');
      if (!target) return;
      var action = target.getAttribute('data-action');
      if (action === 'sw-dismiss') {
        if (updateToast) updateToast.hidden = true;
        return;
      }
      if (action === 'sw-update') {
        if (waitingWorker) waitingWorker.postMessage({ type: 'SKIP_WAITING' });
        if (updateToast) updateToast.hidden = true;
        setTimeout(function () { window.location.reload(); }, 220);
        return;
      }
      if (action === 'offline-cache') {
        var body = document.querySelector('[data-role="article-body"]');
        var payload = document.querySelector('[data-role="article-data"]');
        var urls = [];
        if (body) {
          var id = body.getAttribute('data-article-id');
          if (id) urls.push(base + '/articles/' + id + '/');
          if (id) urls.push(base + '/articles/' + id + '/study-data.json');
        }
        urls.push(window.location.href);
        if (!urls.length) return;
        navigator.serviceWorker.ready.then(function (reg) {
          if (reg.active) reg.active.postMessage({ type: 'CACHE_ARTICLE', urls: urls });
          else toast('离线缓存尚未就绪，请稍后再试');
        });
        void payload;
      }
    });
  }

  /* ----------------------------------------------------------------------
     已掌握熟词表导出（v2.2 AdaptiveMasteryFilter）
     ---------------------------------------------------------------------- */
  function collectKnownWords() {
    var book = getVocabBook();
    var words = [];
    book.forEach(function (item) {
      if (!item || typeof item.term !== 'string') return;
      var level = Number(item.srs_level || item.srsLevel || 0);
      if (level >= 4) words.push(item.term.toLowerCase());
    });
    return words.filter(function (word, index) {
      return words.indexOf(word) === index;
    }).sort();
  }

  function exportKnownWords() {
    var words = collectKnownWords();
    if (!words.length) {
      toast('还没有熟练度 ≥ 4 的词，先复习几轮再导出');
      return;
    }
    var text = '# LexiPress 已掌握熟词表（srs_level >= 4）\n# 导入后台「熟词表」或放入 data/known_words.txt 即可启用 i+1 过滤\n' + words.join('\n');
    var blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = 'known_words.txt';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    toast('已导出 ' + words.length + ' 个已掌握熟词');
  }

  LP.initPWA = initPWA;
  LP.exportKnownWords = exportKnownWords;
  LP.collectKnownWords = collectKnownWords;

  /* ----------------------------------------------------------------------
     主题色块绑定（精读页 Aa 面板）
     ---------------------------------------------------------------------- */
  function bindThemeDots() {
    var dots = document.querySelectorAll('.theme-dot');
    if (!dots.length) return;
    dots.forEach(function (dot) {
      dot.classList.toggle('is-active', dot.getAttribute('data-theme-value') === currentTheme());
      dot.addEventListener('click', function () {
        applyTheme(dot.getAttribute('data-theme-value'), true);
      });
    });
  }

  /* ----------------------------------------------------------------------
     启动
     ---------------------------------------------------------------------- */
  function boot() {
    applyTheme(currentTheme(), false);
    bindGlobal();
    bindThemeDots();
    // v2.8：catalog-pager.js 是本页 defer 脚本、在 app.js 之后执行，
    // 而 defer 阶段 readyState 已是 interactive（早于 DOMContentLoaded），
    // 因此分页内核未就绪时把首页初始化推迟到 DOMContentLoaded（所有 defer 脚本之后）。
    if (LP.catalogPager || document.readyState === 'complete') {
      initHome();
    } else {
      document.addEventListener('DOMContentLoaded', initHome);
    }
    initPWA();
    updateBadges();

    // 预加载语音列表（部分浏览器异步填充）
    if ('speechSynthesis' in window) {
      window.speechSynthesis.getVoices();
      window.speechSynthesis.onvoiceschanged = function () {
        window.speechSynthesis.getVoices();
      };
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
  function normalizeSync(payload) {
    if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new Error('同步数据格式无效');
    var book = payload.vocab_book || [];
    var history = payload.read_history || {};
    if (!Array.isArray(book) || typeof history !== 'object' || history === null || (history.readIds && !Array.isArray(history.readIds))) throw new Error('同步数据格式无效');
    if (book.some(function (v) { return !v || typeof v.term !== 'string'; })) throw new Error('云端词条格式无效');
    return { vocab_book: book, read_history: history };
  }
  function mergeLearningData(local, remote) {
    local = normalizeSync(local); remote = normalizeSync(remote);
    var map = new Map();
    local.vocab_book.concat(remote.vocab_book).forEach(function (entry) {
      var key = normalizeTerm(entry.term); if (!key) return;
      var old = map.get(key);
      if (!old) { map.set(key, Object.assign({}, entry)); return; }
      var entryTime = String(entry.updatedAt || entry.savedAt || '');
      var oldTime = String(old.updatedAt || old.savedAt || '');
      var newer = entryTime > oldTime ? entry : old;
      var older = newer === entry ? old : entry;
      var merged = Object.assign({}, older);
      Object.keys(newer).forEach(function (k) { if (newer[k] !== '' && newer[k] != null) merged[k] = newer[k]; });
      // A later explicit review (including Again) wins over older mastery.
      if (entryTime === oldTime && Number(entry.srs_level || 0) > Number(old.srs_level || 0)) {
        merged.srs_level = entry.srs_level; merged.next_review = entry.next_review;
      }
      map.set(key, merged);
    });
    var lh = local.read_history, rh = remote.read_history;
    var latest = String(rh.lastReadDate || '') > String(lh.lastReadDate || '') ? rh : lh;
    var streak = Math.max(0, Number(latest.streakDays) || 0);
    if (lh.lastReadDate === rh.lastReadDate) streak = Math.max(streak, Number(rh.streakDays) || 0, Number(lh.streakDays) || 0);
    return { version: 1, vocab_book: Array.from(map.values()), read_history: {
      readIds: Array.from(new Set((lh.readIds || []).concat(rh.readIds || []).filter(function (id) { return typeof id === 'string'; }))),
      lastReadDate: latest.lastReadDate || '', streakDays: streak
    } };
  }
  LP.mergeLearningData = mergeLearningData;
  var syncing = false;
  LP.syncWithGist = async function (mode) {
    if (LP.learningStore && LP.learningStore.ready && LP.gistSync) return LP.gistSync.sync(mode);
    if (syncing) throw new Error('同步正在进行');
    if (['both', 'upload', 'download'].indexOf(mode) < 0) throw new Error('未知同步模式');
    var tokenInput = document.querySelector('[data-role="sync-token"]');
    var gistInput = document.querySelector('[data-role="sync-gist"]');
    var status = document.querySelector('[data-role="sync-status"]');
    var config = readJSON(KEYS.sync, {});
    config.token = tokenInput.value.trim(); config.gistId = gistInput.value.trim();
    if (!config.token) throw new Error('请填写具有 gist 权限的 GitHub Token');
    if (config.gistId && !/^[a-f0-9]+$/i.test(config.gistId)) throw new Error('Gist ID 格式无效');
    if (!config.gistId && mode === 'download') throw new Error('仅拉取需要提供 Gist ID');
    syncing = true; status.textContent = '同步中…';
    document.querySelectorAll('[data-sync]').forEach(function (b) { b.disabled = true; });
    async function request(path, method, body, etag) {
      var controller = new AbortController(); var timer = setTimeout(function () { controller.abort(); }, 15000);
      try {
        var headers = { Authorization: 'Bearer ' + config.token, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' };
        if (body) headers['Content-Type'] = 'application/json';
        if (etag) headers['If-Match'] = etag;
        var res = await fetch('https://api.github.com/gists' + path, { method: method, headers: headers, body: body ? JSON.stringify(body) : undefined, signal: controller.signal });
        if (!res.ok) throw new Error(res.status === 412 ? '云端已更新，请重新同步以合并最新数据' : 'GitHub 同步失败（HTTP ' + res.status + '）');
        return { data: await res.json(), etag: res.headers.get('ETag') };
      } finally { clearTimeout(timer); }
    }
    try {
      var remote = { vocab_book: [], read_history: {} }, etag = null;
      if (config.gistId) {
        var fetched = await request('/' + config.gistId, 'GET'); etag = fetched.etag;
        var file = (fetched.data.files || {})['lexipress_sync_v1.json'];
        if (!file) throw new Error('该 Gist 中没有 LexiPress 同步文件');
        if (file.truncated) throw new Error('云端同步文件过大，已停止以保护数据');
        remote = normalizeSync(JSON.parse(file.content));
      }
      // Read local data after the network request so edits during fetch are retained.
      var local = { vocab_book: getVocabBook(), read_history: getHistory() };
      var merged = mergeLearningData(local, remote);
      if (mode !== 'download') {
        var files = {}; files['lexipress_sync_v1.json'] = { content: JSON.stringify(merged, null, 2) };
        var saved = await request(config.gistId ? '/' + config.gistId : '', config.gistId ? 'PATCH' : 'POST', { description: 'LexiPress learning progress', public: false, files: files }, etag);
        config.gistId = saved.data.id; gistInput.value = config.gistId;
      }
      if (mode !== 'upload') {
        // A second merge retains learning actions made while the PATCH was in flight.
        merged = mergeLearningData({ vocab_book: getVocabBook(), read_history: getHistory() }, merged);
        if (!writeJSON(KEYS.vocab, merged.vocab_book) || !writeJSON(KEYS.history, merged.read_history)) throw new Error('本地存储空间不足，请先导出笔记');
      }
      config.lastSyncAt = new Date().toISOString(); config.autoSync = !!config.autoSync;
      writeJSON(KEYS.sync, config); updateBadges();
      status.textContent = '上次同步：' + new Date(config.lastSyncAt).toLocaleString();
      toast('☁️ 同步成功：共 ' + merged.vocab_book.length + ' 个生词 · ' + merged.read_history.readIds.length + ' 篇已读');
      return merged;
    } catch (e) { status.textContent = e.name === 'AbortError' ? '同步超时，请重试' : e.message; throw e; }
    finally { syncing = false; document.querySelectorAll('[data-sync]').forEach(function (b) { b.disabled = false; }); }
  };

  var deckQueue = [], deckEntry = null, flipped = false;
  function updateDueCount() {
    var el = document.querySelector('[data-role="srs-due"]');
    if (el) el.textContent = getVocabBook().filter(function (v) { return !v.next_review || v.next_review <= todayStr(); }).length;
  }
  LP.reviewVocab = function (entry, grade) {
    var level = Math.max(0, Math.min(5, Number(entry.srs_level) || 0));
    var days;
    if (grade === 'again') { level = 0; days = 0; }
    else if (grade === 'hard') { level = Math.max(1, level); days = 1; }
    else if (grade === 'good') { level = Math.min(5, level + 1); days = 2 ** level; }
    else throw new Error('无效复习评分');
    var next = new Date(); next.setDate(next.getDate() + days);
    var nextDate = next.getFullYear() + '-' + String(next.getMonth() + 1).padStart(2, '0') + '-' + String(next.getDate()).padStart(2, '0');
    return Object.assign({}, entry, { srs_level: level, next_review: nextDate, updatedAt: new Date().toISOString() });
  };
  function renderFlashcard() {
    var card = document.querySelector('[data-role="flashcard"]');
    if (!card) return;
    card.replaceChildren();
    var grades = document.querySelector('.srs-grades'); grades.hidden = !deckEntry || !flipped;
    if (!deckEntry) { card.textContent = '今日复习完成。也可以随机抽查全部生词。'; return; }
    var title = document.createElement('h2'); title.textContent = deckEntry.term; card.appendChild(title);
    var phon = document.createElement('p'); phon.textContent = deckEntry.phonetic || ''; card.appendChild(phon);
    var audio = document.createElement('button'); audio.type = 'button'; audio.className = 'mini-button'; audio.textContent = '🔊 朗读';
    audio.addEventListener('click', function (e) { e.stopPropagation(); speak(deckEntry.term); }); card.appendChild(audio);
    var context = document.createElement('p'); context.className = 'flashcard__context';
    var text = deckEntry.context_en || '收藏时未记录原句，可从原文补充。';
    var escapedTerm = String(deckEntry.surface || deckEntry.term).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    var match = new RegExp('\\b' + escapedTerm + '\\b', 'i').exec(text);
    if (match) {
      var mark = document.createElement('mark'); mark.textContent = match[0];
      context.append(document.createTextNode(text.slice(0, match.index)), mark, document.createTextNode(text.slice(match.index + match[0].length)));
    } else context.textContent = text;
    card.appendChild(context);
    if (flipped) {
      var answer = document.createElement('p'); answer.textContent = [deckEntry.pos, deckEntry.meaning_zh, deckEntry.note].filter(Boolean).join(' · ') || '暂无释义'; card.appendChild(answer);
      if (deckEntry.articleId) { var link = document.createElement('a'); link.href = articleHref(deckEntry.articleId); link.textContent = deckEntry.source || '返回原文'; link.addEventListener('click', function (e) { e.stopPropagation(); }); card.appendChild(link); }
    } else { var hint = document.createElement('small'); hint.textContent = '点击卡片或按空格翻面'; card.appendChild(hint); }
  }
  function startDeck(all) {
    deckQueue = getVocabBook().filter(function (v) { return all || !v.next_review || v.next_review <= todayStr(); });
    if (all) deckQueue.sort(function () { return Math.random() - 0.5; });
    nextCard();
  }
  function nextCard() { deckEntry = deckQueue.shift() || null; flipped = false; renderFlashcard(); updateDueCount(); }

  function obsidianMarkdown(article) {
    var metadata = article || { title: 'LexiPress 生词本', source: 'LexiPress', published_at: todayStr(), difficulty: '', word_count: 0, tags: ['English'], original_url: '' };
    var lines = ['---'];
    ['title', 'source', 'published_at', 'difficulty', 'word_count', 'tags', 'original_url'].forEach(function (key) { lines.push(key + ': ' + JSON.stringify(metadata[key] == null ? '' : metadata[key])); });
    lines.push('---', '', '# ' + metadata.title, '');
    if (article && article.overview) { lines.push('## 导读', article.overview.summary_zh || '', ''); (article.overview.takeaways || []).forEach(function (t) { lines.push('- ' + t); }); }
    lines.push('', '## 核心词汇', '');
    (article ? article.vocab || [] : getVocabBook()).forEach(function (v) {
      var term = String(v.term || '').replace(/[\[\]\n\r|]/g, '');
      lines.push('### [[' + term + ']]', '', [v.phonetic, v.pos, v.meaning_zh].filter(Boolean).join(' · '), v.note || '', '', '> ' + (v.context_en || '').replace(/\n/g, '\n> '), '');
      if (!article && v.articleId) lines.push('[来源：' + (v.source || v.articleId) + '](' + articleHref(v.articleId) + ')', '');
    });
    if (article) {
      lines.push('## 长难句拆解', '');
      (article.sentences || []).forEach(function (s) { lines.push('> ' + s.en, '', s.structure || '', s.zh || '', ''); });
      lines.push('## 原文摘录', '');
      (article.paragraphs || []).forEach(function (p) { lines.push(p.plain || p.en || '', '', p.zh || '', ''); });
    }
    return lines.join('\n');
  }
  LP.obsidianMarkdown = obsidianMarkdown;
  LP.exportObsidian = function (article) { download('lexipress-' + (article ? article.id : 'vocab-' + todayStr()) + '.md', obsidianMarkdown(article), 'text/markdown'); };

  function initWorkbench() {
    var token = document.querySelector('[data-role="sync-token"]'); if (!token) return;
    var config = readJSON(KEYS.sync, {}); token.value = config.token || '';
    document.querySelector('[data-role="sync-gist"]').value = config.gistId || '';
    document.querySelector('[data-role="sync-status"]').textContent = config.lastSyncAt ? '上次同步：' + new Date(config.lastSyncAt).toLocaleString() : '尚未同步';
    document.querySelectorAll('[data-sync]').forEach(function (b) { b.addEventListener('click', function () { LP.syncWithGist(b.dataset.sync).catch(function (e) { toast(e.name === 'AbortError' ? '同步超时，请重试' : e.message); }); }); });
    document.querySelectorAll('[data-workbench]').forEach(function (b) { b.addEventListener('click', function () {
      var view = b.dataset.workbench;
      document.querySelector('[data-role="vocab-list-view"]').hidden = view !== 'list';
      document.querySelector('[data-role="srs-deck"]').hidden = view !== 'deck';
      var atlas = document.querySelector('[data-role="atlas-view"]'); if (atlas) atlas.hidden = view !== 'atlas';
      var insights = document.querySelector('[data-role="insights-view"]'); if (insights) insights.hidden = view !== 'insights';
      document.querySelectorAll('[data-workbench]').forEach(function (p) { p.classList.toggle('is-active', p === b); p.setAttribute('aria-selected', p === b ? 'true' : 'false'); });
      if (view === 'deck') startDeck(false);
      if (view === 'atlas' && LP.vocabAtlas) LP.vocabAtlas.render();
      if (view === 'insights' && LP.learningInsights) LP.learningInsights.render();
    }); });
    var card = document.querySelector('[data-role="flashcard"]');
    function flip() { if (deckEntry) { flipped = !flipped; renderFlashcard(); } }
    card.addEventListener('click', flip);
    document.addEventListener('keydown', function (e) {
      if ((e.code === 'Space' || e.key === ' ') && document.querySelector('.drawer.is-open') && !document.querySelector('[data-role="srs-deck"]').hidden && !e.target.closest('input,textarea,a,button')) { e.preventDefault(); flip(); }
    });
    document.querySelector('[data-action="srs-random"]').addEventListener('click', function () { startDeck(true); });
    document.querySelectorAll('[data-grade]').forEach(function (b) { b.addEventListener('click', async function () {
      if (!deckEntry || !flipped || b.disabled) return;
      b.disabled = true;
      try {
        var reviewed;
        if (LP.learningStore && LP.learningStore.ready) {
          var current = deckEntry, cardId = current.sense_id ? 'rc_' + current.sense_id : 'rc_legacy_' + current.lexeme_id;
          await LP.learningStore.rateCard(cardId, b.dataset.grade);
          reviewed = getVocabBook().find(function(v){return v.lexeme_id===current.lexeme_id && v.sense_id===current.sense_id;}) || current;
        } else {
          reviewed = LP.reviewVocab(deckEntry, b.dataset.grade);
          var book = getVocabBook().map(function (v) { return normalizeTerm(v.term) === normalizeTerm(reviewed.term) ? reviewed : v; });
          writeJSON(KEYS.vocab, book);
        }
        if (b.dataset.grade === 'again') deckQueue.push(reviewed);
        nextCard(); updateBadges();
      } catch (error) { toast(error.message || '评分保存失败，请重试'); }
      finally { b.disabled = false; }
    }); });
    document.querySelector('[data-action="export-obsidian"]').addEventListener('click', function () { LP.exportObsidian(); });
    var exportArticle = document.querySelector('[data-action="export-obsidian-article"]');
    if (exportArticle) exportArticle.addEventListener('click', function () { LP.exportObsidian(JSON.parse(document.querySelector('[data-role="article-data"]').textContent)); });
    updateDueCount();
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initWorkbench);
  else initWorkbench();
})();
