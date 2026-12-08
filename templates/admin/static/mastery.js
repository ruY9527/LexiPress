/* ==========================================================================
   LexiPress Admin · mastery.js（v2.3 TieredMasteryEngine 管理面板）
   总览 / 7 级考纲开关 / 查词豁免 / 分页分类浏览 / 个人导入导出。
   ========================================================================== */
(function () {
  'use strict';

  var A = window.ADMIN || {};
  if (A.page !== 'mastery') return;

  var esc = A.escapeHtml || function (v) { return String(v == null ? '' : v); };

  var textEl = document.querySelector('[data-role="mastery-text"]');
  var fileEl = document.querySelector('[data-role="mastery-file"]');
  var minEl = document.querySelector('[data-role="mastery-min-srs"]');
  var modeEl = document.querySelector('[data-role="mastery-mode"]');
  var targetEl = document.querySelector('[data-role="mastery-target"]');
  var statusEl = document.querySelector('[data-role="mastery-status"]');
  var countEl = document.querySelector('[data-role="mastery-count"]');
  var listEl = document.querySelector('[data-role="mastery-words"]');
  var gridEl = document.querySelector('[data-role="tier-grid"]');
  var tabsEl = document.querySelector('[data-role="browser-tabs"]');
  var wordsEl = document.querySelector('[data-role="tier-words"]');
  var qEl = document.querySelector('[data-role="tier-q"]');
  var lookupEl = document.querySelector('[data-role="lookup-word"]');
  var lookupResult = document.querySelector('[data-role="lookup-result"]');

  var state = { profile: null, catalog: [], activeTier: 'custom', page: 1, page_size: 60, q: '' };

  function setStatus(message, tone) {
    if (!statusEl) return;
    statusEl.textContent = message || '';
    statusEl.style.color = tone === 'error' ? 'var(--error)' : tone === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }

  function set(selector, text) {
    var el = document.querySelector(selector);
    if (el) el.textContent = text;
  }

  function escapeAttr(value) { return esc(value).replace(/"/g, '&quot;'); }

  /* ----------------------------------------------------------------------
     配置总览与卡片开关
     ---------------------------------------------------------------------- */
  async function loadProfile() {
    try {
      var res = await A.api('/api/mastery/profile');
      var d = res.data || {};
      state.profile = d;
      state.catalog = d.tiers || [];
      set('[data-role="overview-total"]', String(d.effective_count || 0) + ' 词');
      set('[data-role="overview-preset"]', String(state.catalog.reduce(function (n, t) { return n + (t.is_known ? t.count : 0); }, 0)) + ' 词');
      set('[data-role="overview-custom"]', String(d.custom_count || 0) + ' 词');
      set('[data-role="overview-pinned"]', String(d.pinned_count || 0) + ' 词');
      if (countEl) countEl.textContent = d.custom_count || 0;
      renderTierCards();
      renderTabs();
      if (targetEl && !targetEl.dataset.ready) {
        targetEl.innerHTML = '<option value="custom">个人熟词（默认）</option>' +
          state.catalog.map(function (t) { return '<option value="' + escapeAttr(t.id) + '">' + esc(t.label) + '</option>'; }).join('');
        targetEl.dataset.ready = '1';
      }
      await loadTier();
    } catch (e) {
      if (gridEl) gridEl.innerHTML = '<div class="alert alert--error">配置读取失败：' + esc(e.message) + '</div>';
    }
  }

  function renderTierCards() {
    if (!gridEl) return;
    gridEl.innerHTML = state.catalog.map(function (t) {
      return '<div class="mastery-card" data-tier-id="' + escapeAttr(t.id) + '">' +
        '<div class="mastery-card__head"><strong>' + esc(t.label) + '</strong><span class="badge">' + esc(t.badge) + ' · ' + t.count + ' 词</span></div>' +
        '<p class="mastery-card__desc">' + esc(t.description || '') + '</p>' +
        '<label class="check-row"><input type="checkbox" data-switch="known" data-tier="' + escapeAttr(t.id) + '"' + (t.is_known ? ' checked' : '') + '> 已掌握（解析跳过）</label>' +
        '<label class="check-row"><input type="checkbox" data-switch="target" data-tier="' + escapeAttr(t.id) + '"' + (t.is_target ? ' checked' : '') + '> 目标考纲（优先提取）</label>' +
        '<div class="mastery-card__foot"><button class="btn btn--xs" data-action="browse-tier" data-tier="' + escapeAttr(t.id) + '">浏览词包</button></div>' +
        '</div>';
    }).join('');
  }

  async function toggleSwitch(input) {
    var tierId = input.getAttribute('data-tier');
    var kind = input.getAttribute('data-switch');
    var p = state.profile || {};
    var known = (p.known_tiers || []).slice();
    var target = (p.target_tiers || []).slice();
    if (kind === 'known') {
      known = input.checked ? known.concat([tierId].filter(function (x) { return known.indexOf(x) < 0; })) : known.filter(function (x) { return x !== tierId; });
    } else {
      target = input.checked ? target.concat([tierId].filter(function (x) { return target.indexOf(x) < 0; })) : target.filter(function (x) { return x !== tierId; });
    }
    input.disabled = true;
    try {
      var res = await A.api('/api/mastery/profile', { method: 'PUT', body: {
        known_tiers: known, target_tiers: target, pinned_words: p.pinned_words || []
      } });
      A.toast(res.message || '配置已保存', 'ok');
      await loadProfile();
    } catch (e) {
      input.checked = !input.checked;
      A.toast('保存失败：' + e.message, 'error');
    } finally {
      input.disabled = false;
    }
  }

  /* ----------------------------------------------------------------------
     分类浏览器
     ---------------------------------------------------------------------- */
  function renderTabs() {
    if (!tabsEl) return;
    var tabs = [{ id: 'custom', label: '个人熟词', badge: '个人' }].concat(state.catalog);
    tabsEl.innerHTML = tabs.map(function (t) {
      return '<button class="tab ' + (state.activeTier === t.id ? 'is-active' : '') + '" data-tier="' + escapeAttr(t.id) + '">' +
        esc(t.label) + (t.count != null ? ' <span class="mono">(' + t.count + ')</span>' : '') + '</button>';
    }).join('');
  }

  async function loadTier() {
    if (!wordsEl) return;
    var params = new URLSearchParams({ q: state.q, page: String(state.page), page_size: String(state.page_size) });
    try {
      var res = await A.api('/api/mastery/tier/' + encodeURIComponent(state.activeTier) + '?' + params.toString());
      var d = res.data || {};
      set('[data-role="browser-total"]', d.total + ' 词');
      set('[data-role="tier-page"]', d.page + ' / ' + d.pages);
      wordsEl.innerHTML = (d.words || []).map(function (w) {
        return '<span class="badge" data-word="' + escapeAttr(w) + '">' + esc(w) + '</span>';
      }).join('') || '<div class="empty" style="padding:12px 0;">没有匹配的词元。</div>';
    } catch (e) {
      wordsEl.innerHTML = '<div class="alert alert--error">读取失败：' + esc(e.message) + '</div>';
    }
  }

  /* ----------------------------------------------------------------------
     查词 / 豁免
     ---------------------------------------------------------------------- */
  async function lookup() {
    var word = lookupEl ? lookupEl.value.trim() : '';
    if (!word) { A.toast('请输入英文单词', 'error'); return; }
    try {
      var res = await A.api('/api/mastery/lookup?word=' + encodeURIComponent(word));
      var d = res.data || {};
      var badges = (d.badges || []).map(function (b) { return '<span class="badge badge--published">' + esc(b) + '</span>'; }).join(' ') || '<span class="mono">不属于预设考纲</span>';
      var sk = d.will_skip ? '将跳过（已掌握）' : d.pinned ? '将保留（已豁免）' : '将保留（生词候选）';
      lookupResult.innerHTML =
        '<div class="row row--tight" style="flex-wrap:wrap;">' +
        '<strong>' + esc(d.word) + '</strong>' + badges +
        '<span class="badge ' + (d.will_skip ? 'badge--published' : '') + '">' + sk + '</span>' +
        '<span class="spacer"></span>' +
        '<button class="btn btn--xs" data-action="pin-word" data-word="' + escapeAttr(d.word) + '" data-pin="' + (d.pinned ? '0' : '1') + '">' +
        (d.pinned ? '移出豁免' : '加入豁免') + '</button>' +
        '</div>';
    } catch (e) {
      lookupResult.innerHTML = '<div class="alert alert--error">查询失败：' + esc(e.message) + '</div>';
    }
  }

  async function pinWord(word, shouldPin) {
    var p = state.profile || {};
    var pinned = (p.pinned_words || []).slice();
    var normalized = word.toLowerCase();
    if (shouldPin && pinned.indexOf(normalized) < 0) pinned.push(normalized);
    if (!shouldPin) pinned = pinned.filter(function (w) { return w !== normalized; });
    try {
      var res = await A.api('/api/mastery/profile', { method: 'PUT', body: {
        known_tiers: p.known_tiers || [], target_tiers: p.target_tiers || [], pinned_words: pinned
      } });
      A.toast(res.message || '豁免配置已保存', 'ok');
      await loadProfile();
      await lookup();
    } catch (e) {
      A.toast('保存失败：' + e.message, 'error');
    }
  }

  /* ----------------------------------------------------------------------
     导入 / 导出
     ---------------------------------------------------------------------- */
  function readFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || '')); };
      reader.onerror = function () { reject(new Error('文件读取失败')); };
      reader.readAsText(file, 'utf-8');
    });
  }

  async function saveWords() {
    var text = textEl ? textEl.value : '';
    var mode = modeEl ? modeEl.value : 'merge';
    var minSrs = minEl ? parseInt(minEl.value, 10) || 4 : 4;
    var tierId = targetEl ? targetEl.value : 'custom';
    var backup = null;
    if (fileEl && fileEl.files && fileEl.files[0]) {
      try { backup = await readFile(fileEl.files[0]); }
      catch (e) { setStatus('读取备份失败：' + e.message, 'error'); return; }
    }
    if (!text.trim() && !backup) { setStatus('请粘贴词表或选择 VocabAtlas 备份 JSON', 'error'); return; }
    if (backup && tierId !== 'custom') { setStatus('VocabAtlas 备份仅支持导入个人熟词', 'error'); return; }
    setStatus('正在保存…');
    try {
      var res;
      if (tierId === 'custom') {
        res = await A.api('/api/mastery/known-words', {
          method: 'POST', body: { text: text, backup: backup, min_srs_level: minSrs, mode: mode }
        });
      } else {
        res = await A.api('/api/mastery/tier/' + encodeURIComponent(tierId), {
          method: 'POST', body: { text: text, mode: mode }
        });
      }
      setStatus(res.message || '已保存', 'ok');
      if (textEl) textEl.value = '';
      if (fileEl) fileEl.value = '';
      await loadProfile();
    } catch (e) {
      setStatus('保存失败：' + e.message, 'error');
    }
  }

  function download() {
    var tierId = targetEl ? targetEl.value : 'custom';
    A.api('/api/mastery/tier/' + encodeURIComponent(tierId) + '?page=1&page_size=500').then(function (res) {
      var words = res.data.words || [];
      if (!words.length) { A.toast('词表为空', 'error'); return; }
      var payload = '# LexiPress wordlist: ' + tierId + '\n' + words.join('\n') + '\n';
      var blob = new Blob([payload], { type: 'text/plain;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var link = document.createElement('a');
      link.href = url; link.download = tierId + '.txt';
      document.body.appendChild(link); link.click(); link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      A.toast('已下载 ' + words.length + ' 个词元', 'ok');
    }).catch(function (e) { A.toast('下载失败：' + e.message, 'error'); });
  }

  function renderWords(words) {
    if (!listEl) return;
    listEl.innerHTML = (words || []).map(function (w) { return '<span class="badge">' + esc(w) + '</span>'; }).join('') ||
      '<div class="empty" style="padding:8px 0;">个人熟词表还是空的。</div>';
  }

  /* ----------------------------------------------------------------------
     事件
     ---------------------------------------------------------------------- */
  document.addEventListener('click', function (event) {
    var node = event.target.closest('[data-action], [data-tier].tab, [data-word].badge');
    if (!node) return;
    if (node.classList.contains('tab') && node.hasAttribute('data-tier')) {
      state.activeTier = node.getAttribute('data-tier'); state.page = 1;
      renderTabs(); loadTier(); return;
    }
    if (node.classList.contains('badge') && node.hasAttribute('data-word') && lookupEl) {
      lookupEl.value = node.getAttribute('data-word'); lookup(); return;
    }
    var action = node.getAttribute('data-action');
    if (action === 'mastery-reload') { event.preventDefault(); loadProfile(); }
    else if (action === 'browse-tier') {
      event.preventDefault(); state.activeTier = node.getAttribute('data-tier'); state.page = 1;
      renderTabs(); loadTier();
    } else if (action === 'lookup') { event.preventDefault(); lookup(); }
    else if (action === 'pin-word') {
      event.preventDefault();
      pinWord(node.getAttribute('data-word'), node.getAttribute('data-pin') === '1');
    } else if (action === 'tier-prev') {
      event.preventDefault(); if (state.page > 1) { state.page -= 1; loadTier(); }
    } else if (action === 'tier-next') {
      event.preventDefault(); state.page += 1; loadTier();
    } else if (action === 'mastery-save') { event.preventDefault(); saveWords(); }
    else if (action === 'mastery-download') { event.preventDefault(); download(); }
  });

  document.addEventListener('change', function (event) {
    var node = event.target;
    if (node && node.hasAttribute && node.hasAttribute('data-switch')) toggleSwitch(node);
  });

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Enter' && event.target === lookupEl) { event.preventDefault(); lookup(); }
  });

  var qTimer = null;
  if (qEl) {
    qEl.addEventListener('input', function () {
      if (qTimer) clearTimeout(qTimer);
      qTimer = setTimeout(function () { state.q = qEl.value.trim(); state.page = 1; loadTier(); }, 220);
    });
  }

  A.api('/api/mastery/known-words').then(function (res) {
    renderWords(res.data.words || []);
  }).catch(function () { /* profile 加载失败时已有提示 */ });

  loadProfile();
})();
