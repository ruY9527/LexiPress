/* ==========================================================================
   LexiPress Admin · articles.js
   候选池：多维筛选、分页、批量操作、右侧正文预览抽屉。
   ========================================================================== */
(function () {
  'use strict';

  var A = window.ADMIN || {};
  var api = A.api;
  var toast = A.toast;

  var rowsEl = document.querySelector('[data-role="article-rows"]');
  if (!rowsEl) return;

  var state = {
    status: 'all',
    source_id: 'all',
    category: 'all',
    content_type: 'all',
    q: '',
    sort: 'score',
    page: 1,
    page_size: 20,
    total: 0,
    pages: 1,
    selected: new Set(),
    statusById: {}
  };

  var pageState = { current: null };
  var taxonomy = { categories: [], content_types: [] };

  function labelFor(list, id) {
    var found = (list || []).find(function (item) { return item.id === id; });
    return found ? found.label_zh : '';
  }

  async function loadTaxonomy() {
    try {
      var res = await api('/api/taxonomy');
      taxonomy = res.data || taxonomy;
    } catch (e) {
      // 元数据加载失败时徽章退化为 ID，不影响候选池主流程
    }
  }

  /* ----------------------------------------------------------------------
     渲染
     ---------------------------------------------------------------------- */
  function statusBadge(status, label) {
    var cls = 'badge--' + (status || 'fetched');
    return '<span class="badge ' + cls + '">' + A.escapeHtml(label || status) + '</span>';
  }

  function taxonomyBadges(item) {
    var bits = [];
    if (item.primary_category) bits.push('<span class="tax-badge tax-badge--category">' + A.escapeHtml(labelFor(taxonomy.categories, item.primary_category) || item.primary_category) + '</span>');
    if (item.content_type) bits.push('<span class="tax-badge tax-badge--type">' + A.escapeHtml(labelFor(taxonomy.content_types, item.content_type) || item.content_type) + '</span>');
    (item.tags || []).slice(0, 2).forEach(function (tag) {
      bits.push('<span class="tax-badge tax-badge--tag">' + A.escapeHtml(tag) + '</span>');
    });
    if (!bits.length) return '';
    return '<span class="table__taxonomy" title="' + A.escapeHtml((item.tags || []).join(', ')) + '">' + bits.join('') + '</span>';
  }

  function translationBadge(item) {
    if (typeof item.translatable_count !== 'number') return '';
    var translated = Number(item.translated_count || 0);
    var total = Number(item.translatable_count || 0);
    var missing = Number(item.missing_zh_count || 0);
    var cls = missing === 0 ? 'badge--published' : (translated === 0 ? 'badge--rejected' : 'badge--warn');
    var label = '译 ' + translated + '/' + total;
    var bits = ['<span class="badge ' + cls + '" title="译文完整度">' + label + '</span>'];
    if (item.has_local_cover) bits.push('<span class="badge badge--published" title="封面已本地化">🖼️ 本地封面</span>');
    return bits.join(' ');
  }

  function renderRows(items) {
    rowsEl.innerHTML = '';
    if (!items.length) {
      var tr = document.createElement('tr');
      tr.innerHTML = '<td colspan="8" class="empty"><strong>没有符合条件的文章</strong>试试切换状态页签、清空搜索词，或运行一次采集。</td>';
      rowsEl.appendChild(tr);
      return;
    }

    items.forEach(function (item) {
      var tr = document.createElement('tr');
      tr.setAttribute('data-id', item.id);
      state.statusById[item.id] = item.status || 'fetched';

      var statusCls = item.status || 'fetched';

      tr.innerHTML =
        '<td><input class="checkbox" type="checkbox" data-role="row-check" data-id="' + A.escapeHtml(item.id) + '"' +
        (state.selected.has(item.id) ? ' checked' : '') + ' aria-label="选择"></td>' +
        '<td>' +
        '<div class="table__title" data-action="preview">' + A.escapeHtml(item.title) + '</div>' +
        taxonomyBadges(item) +
        translationBadge(item) +
        '<span class="table__title-meta">' + A.escapeHtml(item.id) + '</span>' +
        '</td>' +
        '<td style="font-size:0.78rem;color:var(--text-secondary);">' + A.escapeHtml(item.source_name || '—') + '</td>' +
        '<td class="mono" style="font-size:0.68rem;">' + A.escapeHtml(item.published_at || '—') + '</td>' +
        '<td class="mono" style="font-size:0.7rem;">' +
        (item.word_count || 0) +
        (item.read_time_min ? '<span class="table__title-meta">' + item.read_time_min + ' min</span>' : '') +
        '</td>' +
        '<td><span class="badge ' + A.scoreClass(item.score) + '">' + Number(item.score || 0).toFixed(1) + '</span></td>' +
        '<td>' + statusBadge(statusCls, item.status_label) + '</td>' +
        '<td>' +
        '<div class="table__actions">' +
        '<button class="btn btn--xs" data-action="preview">预览</button>' +
        (statusCls === 'fetched' || statusCls === 'shortlisted'
          ? '<button class="btn btn--xs" data-act="shortlist">★ 精选</button>'
          : '') +
        (statusCls === 'fetched' || statusCls === 'shortlisted' || statusCls === 'parsed'
          ? '<button class="btn btn--xs" data-act="parse">✨ 解析</button>'
          : '') +
        (statusCls === 'failed' || statusCls === 'paywalled'
          ? '<button class="btn btn--xs" data-act="refetch">↻ 重试</button>'
          : '') +
        (statusCls === 'parsed'
          ? '<button class="btn btn--xs btn--primary" data-act="publish">🚀 上线</button>'
          : '') +
        (statusCls === 'published'
          ? '<a class="btn btn--xs" href="/LexiPress/articles/' + A.escapeHtml(item.id) + '/" target="_blank" rel="noopener">预览博客 ↗</a>' +
            '<button class="btn btn--xs" data-act="unpublish">下线</button>'
          : '') +
        (statusCls !== 'rejected' ? '<button class="btn btn--xs btn--danger" data-act="reject">✕</button>' : '') +
        '</div>' +
        '</td>';

      rowsEl.appendChild(tr);
    });

    bindRowActions();
    syncBatchBar();
  }

  /* ----------------------------------------------------------------------
     行事件
     ---------------------------------------------------------------------- */
  function bindRowActions() {
    rowsEl.querySelectorAll('tr[data-id]').forEach(function (tr) {
      var id = tr.getAttribute('data-id');

      tr.querySelectorAll('[data-action="preview"]').forEach(function (node) {
        node.addEventListener('click', function (event) {
          event.preventDefault();
          openPreview(id);
        });
      });

      tr.querySelectorAll('[data-act]').forEach(function (btn) {
        btn.addEventListener('click', function (event) {
          event.preventDefault();
          event.stopPropagation();
          var act = btn.getAttribute('data-act');
          if (act === 'shortlist') changeStatus(id, 'shortlisted');
          else if (act === 'reject') changeStatus(id, 'rejected');
          else if (act === 'refetch') refetch(id);
          else if (act === 'parse') parseOne(id);
          else if (act === 'publish') publishOne(id, true);
          else if (act === 'unpublish') publishOne(id, false);
        });
      });

      var check = tr.querySelector('[data-role="row-check"]');
      if (check) {
        check.addEventListener('change', function () {
          if (check.checked) state.selected.add(id);
          else state.selected.delete(id);
          syncBatchBar();
        });
      }
    });
  }

  /* ----------------------------------------------------------------------
     操作
     ---------------------------------------------------------------------- */
  async function changeStatus(id, status) {
    try {
      await api('/api/articles/' + encodeURIComponent(id) + '/status', {
        method: 'PATCH',
        body: { status: status }
      });
      toast('状态已更新为 ' + status, 'ok');
      load();
    } catch (e) {
      toast('更新失败：' + e.message, 'error');
    }
  }

  async function refetch(id) {
    try {
      toast('正在重新抓取…');
      var res = await api('/api/articles/' + encodeURIComponent(id) + '/refetch', { method: 'POST' });
      toast(res.message || '已重取', res.ok ? 'ok' : 'error');
      load();
    } catch (e) {
      toast('重取失败：' + e.message, 'error');
    }
  }

  async function parseOne(id) {
    try {
      toast('正在解析（LLM 或规则降级）…');
      var res = await api('/api/articles/' + encodeURIComponent(id) + '/parse', {
        method: 'POST',
        body: { publish: false }
      });
      toast(res.ok ? '已解析到待发布清单 · 前往 /publish 构建并推送' : (res.message || '解析失败'), res.ok ? 'ok' : 'error');
      load();
    } catch (e) {
      toast('解析失败：' + e.message, 'error');
    }
  }

  async function publishOne(id, online) {
    try {
      var res = await api('/api/articles/' + encodeURIComponent(id) + '/publish', {
        method: 'POST',
        body: { online: online }
      });
      state.statusById[id] = online ? 'published' : 'parsed';
      toast(online ? '已上线到博客 · 请前往 /publish 重新生成静态站' : '已下线，回到待发布清单', 'ok');
      load();
      if (drawer && drawer.classList.contains('is-open') && pageState.current === id) openPreview(id);
    } catch (e) {
      toast((online ? '上线' : '下线') + '失败：' + e.message, 'error');
    }
  }

  /* ----------------------------------------------------------------------
     批量操作
     ---------------------------------------------------------------------- */
  function syncBatchBar() {
    var bar = document.querySelector('[data-role="batch-bar"]');
    var countEl = document.querySelector('[data-role="batch-count"]');
    if (!bar) return;
    var n = state.selected.size;
    if (countEl) countEl.textContent = String(n);
    bar.classList.toggle('is-open', n > 0);
  }

  document.querySelector('[data-action="batch-shortlist"]') &&
    document.querySelector('[data-action="batch-shortlist"]').addEventListener('click', function () {
      batchStatus('shortlisted');
    });
  document.querySelector('[data-action="batch-reject"]') &&
    document.querySelector('[data-action="batch-reject"]').addEventListener('click', function () {
      batchStatus('rejected');
    });
  document.querySelector('[data-action="batch-clear"]') &&
    document.querySelector('[data-action="batch-clear"]').addEventListener('click', function () {
      state.selected.clear();
      rowsEl.querySelectorAll('[data-role="row-check"]').forEach(function (c) {
        c.checked = false;
      });
      syncBatchBar();
    });
  document.querySelector('[data-action="batch-parse"]') &&
    document.querySelector('[data-action="batch-parse"]').addEventListener('click', async function () {
      var ids = Array.from(state.selected);
      if (!ids.length) return;
      try {
        toast('批量解析 ' + ids.length + ' 篇…');
        var res = await api('/api/articles/parse-batch', {
          method: 'POST',
          body: { ids: ids, publish: true }
        });
        toast(res.message || '批量解析完成', 'ok');
        state.selected.clear();
        load();
      } catch (e) {
        toast('批量解析失败：' + e.message, 'error');
      }
    });

  document.querySelector('[data-action="batch-publish"]') &&
    document.querySelector('[data-action="batch-publish"]').addEventListener('click', async function () {
      var ids = Array.from(state.selected);
      if (!ids.length) return;
      var ready = ids.filter(function (id) { return state.statusById[id] === 'parsed' || state.statusById[id] === 'published'; });
      if (ready.length !== ids.length) {
        toast('所选文章中有 ' + (ids.length - ready.length) + ' 篇尚未解析，请先解析再上线', 'error');
        return;
      }
      try {
        toast('批量上线 ' + ready.length + ' 篇…');
        var done = 0;
        for (var i = 0; i < ready.length; i++) {
          try {
            await api('/api/articles/' + encodeURIComponent(ready[i]) + '/publish', { method: 'POST', body: { online: true } });
            done++;
          } catch (e) { toast(ready[i] + ' 上线失败：' + e.message, 'error'); }
        }
        toast('已批量上线 ' + done + ' 篇 · 前往 /publish 构建并推送', 'ok');
        state.selected.clear();
        load();
      } catch (e) {
        toast('批量上线失败：' + e.message, 'error');
      }
    });

  async function batchStatus(status) {
    var ids = Array.from(state.selected);
    if (!ids.length) return;
    try {
      await Promise.all(
        ids.map(function (id) {
          return api('/api/articles/' + encodeURIComponent(id) + '/status', {
            method: 'PATCH',
            body: { status: status }
          });
        })
      );
      toast('已批量更新 ' + ids.length + ' 篇 → ' + status, 'ok');
      state.selected.clear();
      load();
    } catch (e) {
      toast('批量更新失败：' + e.message, 'error');
      load();
    }
  }

  /* ----------------------------------------------------------------------
     预览抽屉
     ---------------------------------------------------------------------- */
  var drawer = document.querySelector('[data-role="drawer"]');
  var overlay = document.querySelector('[data-role="drawer-overlay"]');

  function openDrawer() {
    if (drawer) drawer.classList.add('is-open');
    if (overlay) overlay.classList.add('is-open');
    document.body.style.overflow = 'hidden';
  }

  function closeDrawer() {
    if (drawer) drawer.classList.remove('is-open');
    if (overlay) overlay.classList.remove('is-open');
    document.body.style.overflow = '';
  }

  document.querySelector('[data-action="close-drawer"]') &&
    document.querySelector('[data-action="close-drawer"]').addEventListener('click', closeDrawer);
  overlay && overlay.addEventListener('click', closeDrawer);
  document.addEventListener('keydown', function (e) {
    if (e.key === 'Escape') closeDrawer();
  });

  async function openPreview(id) {
    pageState.current = id;
    document.querySelector('[data-role="asset-editor"]').hidden = true;
    document.querySelector('[data-role="drawer-body"]').hidden = false;
    document.querySelector('[data-role="drawer-foot"]').hidden = false;
    document.querySelectorAll('[data-inspector-tab]').forEach(function (b) { b.classList.toggle('is-active', b.dataset.inspectorTab === 'raw'); });
    document.querySelector('[data-inspector-tab="parsed"]').disabled = true;
    openDrawer();
    var titleEl = document.querySelector('[data-role="drawer-title"]');
    var metaEl = document.querySelector('[data-role="drawer-meta"]');
    var bodyEl = document.querySelector('[data-role="drawer-body"]');
    var footEl = document.querySelector('[data-role="drawer-foot"]');
    if (titleEl) titleEl.textContent = '加载中…';
    if (metaEl) metaEl.textContent = '';
    if (bodyEl) bodyEl.innerHTML = '<p class="empty">正在读取正文…</p>';
    if (footEl) footEl.innerHTML = '';

    try {
      var res = await api('/api/articles/' + encodeURIComponent(id));
      var row = res.data || {};
      if (pageState.current !== id) return;
      renderPreview(row);
      document.querySelector('[data-inspector-tab="parsed"]').disabled = !row.has_parsed;
    } catch (e) {
      if (bodyEl) bodyEl.innerHTML = '<p class="alert alert--error">读取失败：' + A.escapeHtml(e.message) + '</p>';
    }
  }

  function renderPreview(row) {
    var titleEl = document.querySelector('[data-role="drawer-title"]');
    var metaEl = document.querySelector('[data-role="drawer-meta"]');
    var bodyEl = document.querySelector('[data-role="drawer-body"]');
    var footEl = document.querySelector('[data-role="drawer-foot"]');

    if (titleEl) titleEl.textContent = row.title || '(untitled)';
    if (metaEl) {
      metaEl.textContent =
        (row.source_name || '—') +
        ' · ' + (row.published_at || '—') +
        ' · ' + (row.word_count || 0) + ' words' +
        ' · 状态 ' + (row.status || '—');
    }

    var html = '';
    if (row.error_message) {
      html += '<div class="alert alert--error"><strong>抓取异常：</strong>' + A.escapeHtml(row.error_message) + '</div>';
    }
    if (row.has_parsed && row.parsed_summary) {
      var ps = row.parsed_summary;
      html +=
        '<div class="alert alert--ok">已生成精读资产：' +
        (ps.parser_mode === 'llm' ? 'LLM 模式' : '规则模式') +
        ' · 生词 ' + ps.vocab + ' · 长难句 ' + ps.sentences +
        ' · 已译段落 ' + ps.translated + '/' + ps.paragraphs +
        '</div>';
    }

    html += '<div class="diag-grid">';
    html += cell('来源', row.source_name || '—');
    html += cell('作者', row.author || '—');
    html += cell('发布时间', row.published_at || '—');
    html += cell('抓取时间', A.fmtTime(row.fetched_at));
    html += cell('词数 / 时长', (row.word_count || 0) + ' 词 · ' + (row.read_time_min || 0) + ' min');
    html += cell('推荐分', Number(row.score || 0).toFixed(2));
    html += cell('段落数', String(row.paragraph_count || 0));
    html += cell('状态', row.status_label || row.status || '—');
    html += '</div>';

    if (row.cover_image) {
      html +=
        '<div style="margin-bottom:14px;"><img src="' + A.escapeHtml(row.cover_image) +
        '" alt="cover" style="max-height:130px;border-radius:6px;border:1px solid var(--border-subtle);" referrerpolicy="no-referrer"></div>';
    }

    html += '<div style="margin:14px 0 8px;font-family:var(--font-mono);font-size:0.58rem;letter-spacing:0.12em;text-transform:uppercase;color:var(--text-muted);">清洗后正文预览</div>';
    var paragraphs = row.paragraphs || [];
    if (paragraphs.length) {
      html += '<div class="preview-body">';
      paragraphs.forEach(function (p, i) {
        html += '<p' + (i === 0 ? ' class="is-first"' : '') + '>' + A.escapeHtml(p) + '</p>';
      });
      html += '</div>';
    } else {
      html += '<p class="empty">没有可预览的正文段落。</p>';
    }

    if (bodyEl) bodyEl.innerHTML = html;

    var id = row.id;
    if (footEl) {
      footEl.innerHTML =
        (row.status !== 'shortlisted' ? '<button class="btn btn--sm" data-foot="shortlist">★ 设为精选</button>' : '') +
        '<button class="btn btn--sm btn--primary" data-foot="parse">✨ 立即解析</button>' +
        (row.has_parsed && row.status !== 'published'
          ? '<button class="btn btn--sm btn--primary" data-foot="publish">🚀 上线到博客</button>'
          : '') +
        (row.status === 'published'
          ? '<a class="btn btn--sm" href="/LexiPress/articles/' + A.escapeHtml(id) + '/" target="_blank" rel="noopener">查看博客页 ↗</a>' +
            '<button class="btn btn--sm" data-foot="unpublish">下线</button>'
          : '') +
        (row.canonical_url
          ? '<a class="btn btn--sm" href="' + A.escapeHtml(row.canonical_url) + '" target="_blank" rel="noopener">原文 ↗</a>'
          : '') +
        '<span class="spacer"></span>' +
        (row.status !== 'rejected' ? '<button class="btn btn--sm btn--danger" data-foot="reject">淘汰</button>' : '');

      footEl.querySelectorAll('[data-foot]').forEach(function (btn) {
        btn.addEventListener('click', async function () {
          var act = btn.getAttribute('data-foot');
          if (act === 'shortlist') {
            await changeStatus(id, 'shortlisted');
            closeDrawer();
          } else if (act === 'reject') {
            await changeStatus(id, 'rejected');
            closeDrawer();
          } else if (act === 'parse') {
            await parseOne(id);
            closeDrawer();
          } else if (act === 'publish') {
            await publishOne(id, true);
          } else if (act === 'unpublish') {
            await publishOne(id, false);
          }
        });
      });
    }
  }

  function cell(label, value) {
    return (
      '<div class="diag-cell"><span class="diag-cell__label">' + A.escapeHtml(label) +
      '</span><span class="diag-cell__value">' + A.escapeHtml(value) + '</span></div>'
    );
  }

  /* ----------------------------------------------------------------------
     加载
     ---------------------------------------------------------------------- */
  async function load() {
    var params = new URLSearchParams({
      status: state.status,
      source_id: state.source_id,
      category: state.category,
      content_type: state.content_type,
      q: state.q,
      sort: state.sort,
      page: String(state.page),
      page_size: String(state.page_size)
    });
    try {
      var res = await api('/api/articles?' + params.toString());
      var data = res.data || {};
      state.total = data.total || 0;
      state.pages = data.pages || 1;
      renderRows(data.items || []);

      var info = document.querySelector('[data-role="pager-info"]');
      if (info) {
        info.textContent =
          '共 ' + state.total + ' 篇 · 第 ' + state.page + ' / ' + state.pages + ' 页';
      }
      var prev = document.querySelector('[data-action="prev-page"]');
      var next = document.querySelector('[data-action="next-page"]');
      if (prev) prev.disabled = state.page <= 1;
      if (next) next.disabled = state.page >= state.pages;
    } catch (e) {
      rowsEl.innerHTML = '<tr><td colspan="8" class="empty">加载失败：' + A.escapeHtml(e.message) + '</td></tr>';
    }
  }

  /* ----------------------------------------------------------------------
     筛选事件
     ---------------------------------------------------------------------- */
  document.querySelectorAll('[data-role="status-tabs"] .tab').forEach(function (tab) {
    tab.addEventListener('click', function () {
      document.querySelectorAll('[data-role="status-tabs"] .tab').forEach(function (t) {
        t.classList.toggle('is-active', t === tab);
      });
      state.status = tab.getAttribute('data-status');
      state.page = 1;
      state.selected.clear();
      load();
    });
  });

  var searchInput = document.querySelector('[data-role="search"]');
  if (searchInput) {
    var timer = null;
    searchInput.addEventListener('input', function () {
      if (timer) clearTimeout(timer);
      timer = setTimeout(function () {
        state.q = searchInput.value.trim();
        state.page = 1;
        load();
      }, 260);
    });
  }

  var sourceFilter = document.querySelector('[data-role="source-filter"]');
  if (sourceFilter) {
    sourceFilter.addEventListener('change', function () {
      state.source_id = sourceFilter.value;
      state.page = 1;
      load();
    });
  }

  [['[data-role="category-filter"]', 'category'], ['[data-role="content-type-filter"]', 'content_type']].forEach(function (pair) {
    var el = document.querySelector(pair[0]);
    if (!el) return;
    el.addEventListener('change', function () {
      state[pair[1]] = el.value;
      state.page = 1;
      load();
    });
  });

  var reclassifyBtn = document.querySelector('[data-action="reclassify"]');
  if (reclassifyBtn) {
    reclassifyBtn.addEventListener('click', async function () {
      reclassifyBtn.disabled = true;
      try {
        var res = await api('/api/articles/reclassify', { method: 'POST', body: {} });
        toast(res.message || '分类补全完成', 'ok');
        load();
      } catch (e) {
        toast('补全失败：' + e.message, 'error');
      } finally {
        reclassifyBtn.disabled = false;
      }
    });
  }

  [['reparse-missing', '/api/articles/reparse-missing', 'parse', '译文补全'],
   ['localize-media', '/api/media/localize-all', 'media', '图片本地化']].forEach(function (item) {
    var button = document.querySelector('[data-action="' + item[0] + '"]');
    if (!button) return;
    button.addEventListener('click', async function () {
      var original = button.textContent;
      button.disabled = true;
      button.textContent = item[3] + '进行中…';
      try {
        var res = await api(item[1], { method: 'POST', body: {} });
        var task = await A.waitTask(item[2]);
        var rebuild = task.status === 'done' && window.confirm(item[3] + '完成。是否立即重建静态站使前台生效？');
        if (rebuild) {
          await api('/api/site/build', { method: 'POST', body: {} });
          toast('静态站已重建', 'ok');
        } else {
          toast(res.message || (item[3] + '完成'), 'ok');
        }
        load();
      } catch (e) {
        toast(item[3] + '失败：' + e.message, 'error');
      } finally {
        button.disabled = false;
        button.textContent = original;
      }
    });
  });

  var sortSelect = document.querySelector('[data-role="sort"]');
  if (sortSelect) {
    sortSelect.addEventListener('change', function () {
      state.sort = sortSelect.value;
      state.page = 1;
      load();
    });
  }

  var reloadBtn = document.querySelector('[data-action="reload"]');
  if (reloadBtn) reloadBtn.addEventListener('click', load);

  var prevBtn = document.querySelector('[data-action="prev-page"]');
  if (prevBtn) {
    prevBtn.addEventListener('click', function () {
      if (state.page > 1) {
        state.page -= 1;
        load();
      }
    });
  }

  var nextBtn = document.querySelector('[data-action="next-page"]');
  if (nextBtn) {
    nextBtn.addEventListener('click', function () {
      if (state.page < state.pages) {
        state.page += 1;
        load();
      }
    });
  }

  var checkAll = document.querySelector('[data-role="check-all"]');
  if (checkAll) {
    checkAll.addEventListener('change', function () {
      rowsEl.querySelectorAll('[data-role="row-check"]').forEach(function (c) {
        c.checked = checkAll.checked;
        var id = c.getAttribute('data-id');
        if (checkAll.checked) state.selected.add(id);
        else state.selected.delete(id);
      });
      syncBatchBar();
    });
  }

  loadTaxonomy().then(load);
  var asset = null;
  var assetEditor = document.querySelector('[data-role="asset-editor"]');
  function field(label, value, multiline, onInput) {
    var wrapper = document.createElement('label'); wrapper.className = 'asset-field';
    var caption = document.createElement('span'); caption.textContent = label;
    var input = document.createElement(multiline ? 'textarea' : 'input'); input.className = 'input'; input.value = value || '';
    if (multiline) input.rows = 3;
    input.addEventListener('input', function () { onInput(input.value); if (multiline) { input.style.height = 'auto'; input.style.height = input.scrollHeight + 'px'; } });
    wrapper.append(caption, input); return wrapper;
  }
  function selectField(label, value, options, onInput) {
    var wrapper = document.createElement('label'); wrapper.className = 'asset-field';
    var caption = document.createElement('span'); caption.textContent = label;
    var select = document.createElement('select'); select.className = 'select';
    options.forEach(function (opt) {
      var option = document.createElement('option');
      option.value = opt.id; option.textContent = opt.label_zh;
      option.selected = opt.id === value;
      select.appendChild(option);
    });
    select.addEventListener('change', function () { onInput(select.value); });
    wrapper.append(caption, select); return wrapper;
  }

  function indexOfParagraph(item) { return asset.paragraphs.indexOf(item); }
  function indexOfVocab(item) { return asset.vocab.indexOf(item); }
  function assetPayload() {
    var payload = {};
    ['title', 'difficulty', 'primary_category', 'content_type', 'tags', 'editorial_note', 'overview', 'paragraphs', 'vocab', 'sentences'].forEach(function (k) { payload[k] = asset[k]; });
    return payload;
  }

  function renderAssetEditor() {
    assetEditor.replaceChildren();
    assetEditor.appendChild(field('标题', asset.title, false, function (v) { asset.title = v; }));
    assetEditor.appendChild(selectField('主领域', asset.primary_category || 'general', taxonomy.categories, function (v) { asset.primary_category = v; }));
    assetEditor.appendChild(selectField('文章体裁', asset.content_type || 'deep-dive', taxonomy.content_types, function (v) { asset.content_type = v; }));
    assetEditor.appendChild(field('主题标签（逗号分隔）', (asset.tags || []).join(', '), false, function (v) { asset.tags = v.split(/[,，]/).map(function (s) { return s.trim(); }).filter(Boolean); }));
    assetEditor.appendChild(field('主编推荐语', asset.editorial_note, true, function (v) { asset.editorial_note = v; }));
    assetEditor.appendChild(field('导读摘要', asset.overview.summary_zh, true, function (v) { asset.overview.summary_zh = v; }));
    assetEditor.appendChild(field('要点列表（每行一条）', (asset.overview.takeaways || []).join('\n'), true, function (v) { asset.overview.takeaways = v.split('\n').filter(function (line) { return line.trim(); }); }));
    var paraTitle = document.createElement('h3'); paraTitle.textContent = '分段双语对照'; assetEditor.appendChild(paraTitle);
    asset.paragraphs.forEach(function (p) {
      var section = document.createElement('section'); section.className = 'asset-paragraph';
      var en = document.createElement('p'); en.textContent = (p.index + 1) + '. ' + p.en;
      var zh = field('译文', p.zh, true, function (v) { p.zh = v; });
      var retranslate = document.createElement('button'); retranslate.type = 'button'; retranslate.className = 'btn btn--sm'; retranslate.textContent = '↻ 仅重译本段';
      retranslate.addEventListener('click', async function () {
        retranslate.disabled = true;
        try {
          var res = await api('/api/articles/' + encodeURIComponent(asset.id) + '/retranslate-para', { method: 'POST', body: { para_index: p.index } });
          p.zh = res.data.zh; zh.querySelector('textarea').value = p.zh; toast('本段已重译并保存', 'ok');
        } catch (e) { toast(e.message, 'error'); }
        finally { retranslate.disabled = false; }
      });
      var dropNoise = document.createElement('button'); dropNoise.type = 'button'; dropNoise.className = 'btn btn--sm'; dropNoise.textContent = '🗑 删除噪音段';
      dropNoise.title = '一键剔除图注 / 署名 / 版权残渣段，并自动重排段落序号';
      dropNoise.addEventListener('click', function () {
        asset.paragraphs.splice(indexOfParagraph(p), 1);
        asset.paragraphs.forEach(function (item, i) { item.index = i; });
        renderAssetEditor(); toast('已删除该段并重排序号', 'ok');
      });
      section.append(en, zh, retranslate, dropNoise); assetEditor.appendChild(section);
    });
    var vocabTitle = document.createElement('h3'); vocabTitle.textContent = '核心生词'; assetEditor.appendChild(vocabTitle);
    asset.vocab.forEach(function (v, index) {
      var row = document.createElement('section'); row.className = 'asset-vocab';
      var pick = document.createElement('input'); pick.type = 'checkbox'; pick.className = 'checkbox'; pick.dataset.role = 'vocab-check'; pick.setAttribute('aria-label', '勾选生词 ' + (v.term || index));
      row.appendChild(pick);
      [['词典原形', 'term'], ['原文词形', 'surface'], ['音标', 'phonetic'], ['词性', 'pos'], ['中文释义', 'meaning_zh'], ['用法笔记', 'note']].forEach(function (pair) {
        row.appendChild(field(pair[0], v[pair[1]], false, function (value) { v[pair[1]] = value; }));
      });
      var remove = document.createElement('button'); remove.type = 'button'; remove.className = 'btn btn--sm'; remove.textContent = '删除生词';
      remove.addEventListener('click', function () { asset.vocab.splice(indexOfVocab(v), 1); renderAssetEditor(); });
      row.appendChild(remove); assetEditor.appendChild(row);
    });
    var dropPicked = document.createElement('button'); dropPicked.type = 'button'; dropPicked.className = 'btn btn--sm'; dropPicked.textContent = '✂ 剔除勾选生词';
    dropPicked.addEventListener('click', function () {
      var picked = Array.prototype.slice.call(assetEditor.querySelectorAll('[data-role="vocab-check"]'))
        .map(function (box, i) { return box.checked ? i : -1; }).filter(function (i) { return i >= 0; });
      if (!picked.length) { toast('请先勾选要剔除的生词', 'error'); return; }
      asset.vocab = asset.vocab.filter(function (_, i) { return picked.indexOf(i) < 0; });
      renderAssetEditor(); toast('已剔除 ' + picked.length + ' 条生词', 'ok');
    });
    var add = document.createElement('button'); add.type = 'button'; add.className = 'btn'; add.textContent = '+ 手动新增生词';
    add.addEventListener('click', function () { asset.vocab.push({ term: '', surface: '', meaning_zh: '', para_index: 0 }); renderAssetEditor(); assetEditor.querySelector('.asset-vocab:last-of-type input')?.focus(); });
    var save = document.createElement('button'); save.type = 'button'; save.className = 'btn btn--primary'; save.textContent = '💾 保存精读修改'; save.dataset.action = 'save-parsed';
    save.addEventListener('click', async function () {
      save.disabled = true;
      try {
        var res = await api('/api/articles/' + encodeURIComponent(asset.id) + '/parsed', { method: 'PUT', body: assetPayload() });
        asset = res.data; renderAssetEditor(); toast(res.message, 'ok'); load();
      } catch (e) { toast(e.message, 'error'); }
      finally { save.disabled = false; }
    });
    var build = document.createElement('button'); build.type = 'button'; build.className = 'btn'; build.textContent = '重新构建静态站';
    build.addEventListener('click', async function () { build.disabled = true; try { var r = await api('/api/site/build', { method: 'POST', body: {} }); toast(r.message, 'ok'); } catch (e) { toast(e.message, 'error'); } finally { build.disabled = false; } });
    var regen = document.createElement('button'); regen.type = 'button'; regen.className = 'btn btn--primary'; regen.textContent = '⚡ 保存并重生成素材包';
    regen.title = '保存上述精修结果后，以 force 模式重新生成该文章的卡片与双 PDF';
    regen.addEventListener('click', async function () {
      regen.disabled = true;
      try {
        var saved = await api('/api/articles/' + encodeURIComponent(asset.id) + '/parsed', { method: 'PUT', body: assetPayload() });
        asset = saved.data;
        await api('/api/creator/run', { method: 'POST', body: { article_id: asset.id, force: true, skip_crawl: true } });
        toast('已保存并重出素材包，正在跳转素材工厂…', 'ok');
        location.href = '/creator';
      } catch (e) { toast(e.message, 'error'); }
      finally { regen.disabled = false; }
    });
    var actions = document.createElement('div'); actions.className = 'asset-actions'; actions.append(add, dropPicked, save, build, regen); assetEditor.appendChild(actions);
  }
  document.querySelectorAll('[data-inspector-tab]').forEach(function (button) {
    button.addEventListener('click', async function () {
      var parsed = button.dataset.inspectorTab === 'parsed';
      document.querySelectorAll('[data-inspector-tab]').forEach(function (b) { b.classList.toggle('is-active', b === button); });
      document.querySelector('[data-role="drawer-body"]').hidden = parsed;
      document.querySelector('[data-role="drawer-foot"]').hidden = parsed;
      assetEditor.hidden = !parsed;
      if (!parsed) return;
      var id = pageState.current; assetEditor.textContent = '正在加载精读资产…';
      try {
        var res = await api('/api/articles/' + encodeURIComponent(id) + '/parsed');
        if (pageState.current !== id) return;
        asset = res.data; renderAssetEditor();
      } catch (e) { assetEditor.textContent = e.message; }
    });
  });
  document.querySelector('[data-action="editorial-triage"]').addEventListener('click', async function (e) {
    var button = e.currentTarget; button.disabled = true;
    try { var res = await api('/api/articles/triage', { method: 'POST', body: { limit: 3 } }); toast(res.message + ' · 入选 ' + res.data.items.length + ' 篇', 'ok'); load(); }
    catch (error) { toast(error.message, 'error'); } finally { button.disabled = false; }
  });

  /* v3.4 · 本地文档 / 英文原文导入弹窗 */
  var importModal = document.querySelector('[data-role="local-import-modal"]');
  var openImportBtn = document.querySelector('[data-action="open-local-import"]');
  if (importModal && openImportBtn) {
    var importErr = importModal.querySelector('[data-role="import-error"]');
    var closeImport = function () { importModal.classList.remove('is-open'); if (importErr) importErr.hidden = true; };
    openImportBtn.addEventListener('click', function () { importModal.classList.add('is-open'); });
    importModal.querySelectorAll('[data-action="close-local-import"]').forEach(function (b) { b.addEventListener('click', closeImport); });
    var submitImport = importModal.querySelector('[data-action="submit-local-import"]');
    if (submitImport) {
      submitImport.addEventListener('click', async function () {
        if (importErr) importErr.hidden = true;
        var fileInput = importModal.querySelector('[data-role="import-file"]');
        var titleInput = importModal.querySelector('[data-role="import-title"]');
        var textInput = importModal.querySelector('[data-role="import-text"]');
        var privInput = importModal.querySelector('[data-role="import-private"]');
        var autoInput = importModal.querySelector('[data-role="import-autoparse"]');
        var file = fileInput && fileInput.files && fileInput.files[0];
        submitImport.disabled = true;
        try {
          var res;
          if (file) {
            var form = new FormData();
            form.append('file', file);
            form.append('title', (titleInput && titleInput.value) || '');
            form.append('private_only', privInput && privInput.checked ? 'true' : 'false');
            form.append('auto_parse', autoInput && autoInput.checked ? 'true' : 'false');
            res = await api('/api/articles/import', { method: 'POST', body: form, rawBody: true });
          } else {
            res = await api('/api/articles/import', {
              method: 'POST',
              body: {
                title: (titleInput && titleInput.value) || '',
                text: (textInput && textInput.value) || '',
                private_only: !!(privInput && privInput.checked),
                auto_parse: !!(autoInput && autoInput.checked)
              }
            });
          }
          toast(res.message || '本地文章导入成功', 'ok');
          if (fileInput) fileInput.value = '';
          if (titleInput) titleInput.value = '';
          if (textInput) textInput.value = '';
          closeImport();
          load();
        } catch (err) {
          if (importErr) { importErr.textContent = err.message || '导入失败'; importErr.hidden = false; }
        } finally {
          submitImport.disabled = false;
        }
      });
    }
  }

  /* v3.4 · 批量生成素材包队列 */
  var batchCreatorBtn = document.querySelector('[data-action="batch-creator-pack"]');
  if (batchCreatorBtn) {
    batchCreatorBtn.addEventListener('click', async function () {
      var ids = Array.from(document.querySelectorAll('[data-role="article-rows"] input.checkbox:checked')).map(function (c) { return c.value; }).filter(Boolean);
      if (!ids.length) { toast('请先勾选至少 1 篇文章', 'error'); return; }
      if (ids.length > 10) { toast('单次批量素材包最多支持 10 篇', 'error'); return; }
      batchCreatorBtn.disabled = true;
      try {
        var res = await api('/api/creator/batch-run', { method: 'POST', body: { article_ids: ids } });
        toast(res.message || '已加入批量素材包队列', 'ok');
      } catch (err) { toast(err.message, 'error'); }
      finally { batchCreatorBtn.disabled = false; }
    });
  }
})();
