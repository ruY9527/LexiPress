/* StudyCardStudio: recap/fulltext/collection editor, live preview, and durable drafts. */
(function (root) {
  'use strict';

  var LP = root.LEXIPRESS = root.LEXIPRESS || {};
  var doc = null, articles = new Map(), search = [], layout = null;
  var previewIndex = 0, saveTimer = null, previewTimer = null, pngResults = [];

  var BLOCK_LABELS = {
    masthead: '刊头标题',
    article_header: '文章信息',
    overview: '导读概览',
    excerpt: '原文摘录',
    vocab_context: '生词语境',
    sentence_analysis: '长难句拆解',
    review_cta: '复习互动卡',
    tutor_answer: '精读问答',
    reflection: '个人心得',
    source_footer: '来源落款'
  };

  function $(selector) { return document.querySelector(selector); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function uuid() { return LP.learningCore.uuid(); }
  function fmtBytes(n) {
    if (!n || n < 1024) return (n || 0) + ' B';
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + ' KB';
    return (n / (1024 * 1024)).toFixed(2) + ' MB';
  }
  function baseBlock(type, article, snapshot, auto) {
    return {
      id: uuid(),
      type: type,
      article_id: article.article_id,
      source_ref: { article_id: article.article_id },
      snapshot: snapshot || {},
      display: {},
      enabled: true,
      auto: !!auto
    };
  }
  function snapshot(data) {
    return {
      article_id: data.article_id,
      article_revision: data.article_revision,
      asset_revision: data.asset_revision,
      title: data.metadata.title,
      source: data.metadata.source,
      author: data.metadata.author,
      published_at: data.metadata.published_at,
      difficulty: data.metadata.difficulty,
      original_url: data.metadata.original_url,
      cover_src: data.metadata.cover_src || '',
      primary_category: data.primary_category || '',
      content_type: data.content_type || '',
      overview: data.overview
    };
  }
  function fromStudy(data, mode) {
    var a = snapshot(data), stamp = new Date().toISOString();
    var d = {
      schema_version: 1,
      id: uuid(),
      renderer_version: 'canvas-v1',
      mode: mode || 'recap',
      title: a.title,
      subtitle: '',
      articles: [a],
      blocks: [],
      template: 'editorial-paper',
      metadata: { cover_src: a.cover_src || '', source: a.source, difficulty: a.difficulty },
      layout: { logical_width: 540, export_width: 1080, font_size: 'm', language: 'bilingual', page_height: 3072, cover_slide: false },
      privacy: { include_reflection: false, include_full_chat: false },
      created_at: stamp,
      updated_at: stamp,
      rev: null
    };
    d.blocks.push(baseBlock('masthead', a, { label: 'LexiPress · 精读回顾' }), baseBlock('article_header', a, a));
    if (data.overview.summary_zh || data.overview.takeaways.length) d.blocks.push(baseBlock('overview', a, data.overview));
    d.blocks.push(baseBlock('source_footer', a, a));
    articles.set(a.article_id, data);
    return d;
  }

  function setStatus(text) {
    var node = $('[data-role="draft-status"]');
    if (node) node.textContent = text;
  }

  async function controlledFetch(entry) {
    var url = new URL(entry.study_data_url, location.href);
    if (url.origin !== location.origin) throw new Error('学习数据必须同源');
    var prefix = LP.baseUrl + '/articles/';
    if (url.pathname.indexOf(prefix) !== 0) throw new Error('学习数据路径无效');
    var response = await fetch(url.href);
    if (!response.ok) throw new Error('文章学习数据加载失败');
    var data = await response.json();
    if (data.article_id !== entry.id || data.article_revision !== entry.article_revision) {
      throw new Error('文章 ID 或版本与索引不一致');
    }
    return data;
  }

  async function initSearch() {
    var response = await fetch(LP.baseUrl + '/search-index.json');
    if (!response.ok) throw new Error('文章索引不可用');
    search = await response.json();
    var select = $('[data-role="article-select"]');
    select.replaceChildren();
    var first = el('option', '', '选择已发布文章…');
    first.value = '';
    select.appendChild(first);
    search.forEach(function (a) {
      var o = el('option', '', a.title + ' · ' + a.source);
      o.value = a.id;
      select.appendChild(o);
    });
  }

  async function load() {
    await LP.learningReady;
    await initSearch();
    var params = new URLSearchParams(location.search);
    var id = params.get('draft'), reqArticle = params.get('article'), reqMode = params.get('mode');
    var saved = id && LP.learningStore.mirror.card_drafts.find(function (d) { return d.id === id; });

    if (saved) {
      doc = JSON.parse(JSON.stringify(saved));
      for (var i = 0; i < doc.articles.length; i++) {
        var entry = search.find(function (a) { return a.id === doc.articles[i].article_id; });
        if (entry) {
          try {
            var data = await controlledFetch(entry);
            articles.set(data.article_id, data);
          } catch (e) { /* keep snapshot */ }
        }
      }
      if (doc.mode === 'fulltext' && !doc.blocks.some(function (b) { return b.auto; })) {
        await buildFulltext();
      }
    } else {
      if (!search.length) { setStatus('暂无已发布文章'); return; }
      var targetEntry = (reqArticle && search.find(function (a) { return a.id === reqArticle; })) || search[0];
      var loaded = await controlledFetch(targetEntry);
      var initMode = ['recap', 'fulltext', 'collection'].indexOf(reqMode) >= 0 ? reqMode : 'recap';
      doc = fromStudy(loaded, initMode);
      if (initMode === 'fulltext') await buildFulltext();
      await persistNow();
      history.replaceState(null, '', LP.baseUrl + '/studio/cards/?draft=' + doc.id);
    }
    syncControls();
    renderAll();
    renderPreview();
  }

  function syncSwatches() {
    if (!doc) return;
    document.querySelectorAll('[data-swatch]').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.dataset.swatch === doc.template);
    });
  }

  function syncPresets() {
    if (!doc || !LP.cardLayout || !LP.cardLayout.presets) return;
    document.querySelectorAll('[data-preset]').forEach(function (btn) {
      var preset = LP.cardLayout.presets[btn.dataset.preset];
      var active = preset && Number(preset.export_width) === Number(doc.layout.export_width)
        && Number(preset.page_height) === Number(doc.layout.page_height);
      btn.classList.toggle('is-active', !!active);
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
  }

  function syncControls() {
    if (!doc) return;
    $('[data-role="card-title"]').value = doc.title;
    $('[data-role="card-subtitle"]').value = doc.subtitle || '';
    $('[data-role="card-template"]').value = doc.template;
    $('[data-role="card-language"]').value = doc.layout.language;
    $('[data-role="card-font"]').value = doc.layout.font_size;
    $('[data-role="card-width"]').value = String(doc.layout.export_width);
    $('[data-role="card-height"]').value = String(doc.layout.page_height);
    $('[data-role="cover-slide"]').checked = !!doc.layout.cover_slide;
    syncPresets();
    $('[data-role="include-reflection"]').checked = !!doc.privacy.include_reflection;
    $('[data-role="qr-enabled"]').checked = !!(doc.qr && doc.qr.enabled);
    $('[data-role="qr-source"]').value = (doc.qr && doc.qr.source) || 'original';
    document.querySelectorAll('[data-card-mode]').forEach(function (b) {
      var active = b.dataset.cardMode === doc.mode;
      b.classList.toggle('is-active', active);
      b.setAttribute('aria-pressed', active ? 'true' : 'false');
    });
    syncSwatches();
  }

  function schedule() {
    setStatus('saving…');
    clearTimeout(saveTimer);
    saveTimer = setTimeout(function () {
      persistNow().catch(function (e) {
        setStatus(e.message === 'draft_conflict' ? '保存冲突：请另存副本' : '保存失败，可下载草稿 JSON');
      });
    }, 500);
  }

  function schedulePreview() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(function () { renderPreview(); }, 280);
  }

  async function persistNow() {
    if (!doc || !LP.learningStore.db) {
      setStatus('当前草稿未持久保存，请导出 JSON');
      return doc;
    }
    doc = await LP.learningStore.saveCardDraft(doc);
    setStatus('saved · ' + new Date().toLocaleTimeString());
    return doc;
  }

  function renderAll() {
    if (!doc) return;
    renderArticles();
    renderBlocks();
    renderAccessible();
    schedule();
  }

  function renderArticles() {
    var host = $('[data-role="selected-articles"]');
    host.replaceChildren();
    doc.articles.forEach(function (a, index) {
      var row = el('div', 'selected-article'), title = el('strong', '', (index + 1) + '. ' + a.title);
      row.appendChild(title);
      var up = el('button', 'mini-button', '↑');
      up.type = 'button'; up.disabled = index === 0;
      up.addEventListener('click', function () {
        doc.articles.splice(index - 1, 0, doc.articles.splice(index, 1)[0]);
        reorderBlocksByArticles(); renderAll(); renderPreview();
      });
      var down = el('button', 'mini-button', '↓');
      down.type = 'button'; down.disabled = index === doc.articles.length - 1;
      down.addEventListener('click', function () {
        doc.articles.splice(index + 1, 0, doc.articles.splice(index, 1)[0]);
        reorderBlocksByArticles(); renderAll(); renderPreview();
      });
      var remove = el('button', 'mini-button', '移除');
      remove.type = 'button';
      remove.addEventListener('click', function () {
        doc.articles.splice(index, 1);
        articles.delete(a.article_id);
        doc.blocks = doc.blocks.filter(function (b) { return b.article_id !== a.article_id; });
        renderAll(); renderPreview();
      });
      row.append(up, down, remove);
      host.appendChild(row);
    });
  }

  function reorderBlocksByArticles() {
    var order = doc.articles.map(function (a) { return a.article_id; });
    doc.blocks.sort(function (a, b) {
      var ai = order.indexOf(a.article_id), bi = order.indexOf(b.article_id);
      return (ai < 0 ? 99 : ai) - (bi < 0 ? 99 : bi);
    });
  }

  async function addArticle() {
    var id = $('[data-role="article-select"]').value;
    if (!id) return;
    if (doc.articles.some(function (a) { return a.article_id === id; })) { LP.toast('这篇文章已在草稿中'); return; }
    if (doc.mode === 'collection' && doc.articles.length >= 5) { LP.toast('多篇专题最多 5 篇'); return; }
    var entry = search.find(function (a) { return a.id === id; });
    try {
      var data = await controlledFetch(entry), a = snapshot(data);
      if (doc.mode !== 'collection') {
        // 单篇回顾 / 单篇全文模式：直接切换为新选中的文章，并自动刷新全文段落
        doc.articles = [a];
        articles.set(id, data);
        doc.title = a.title;
        doc.blocks = [
          baseBlock('masthead', a, { label: doc.mode === 'fulltext' ? 'LexiPress · 全文精读' : 'LexiPress · 精读回顾' }),
          baseBlock('article_header', a, a)
        ];
        if (data.overview.summary_zh || data.overview.takeaways.length) {
          doc.blocks.push(baseBlock('overview', a, data.overview));
        }
        doc.blocks.push(baseBlock('source_footer', a, a));
        if (doc.mode === 'fulltext') await buildFulltext();
        previewIndex = 0;
        syncControls();
        renderAll();
        renderPreview();
        return;
      }
      doc.articles.push(a);
      articles.set(id, data);
      var insert = Math.max(0, doc.blocks.length - 1);
      var header = baseBlock('article_header', a, a), overview = baseBlock('overview', a, data.overview);
      doc.blocks.splice(insert, 0, header);
      if (data.overview.summary_zh || data.overview.takeaways.length) doc.blocks.splice(insert + 1, 0, overview);
      renderAll();
      renderPreview();
    } catch (e) {
      LP.toast(e.message + '；可重试，当前草稿未清空');
    }
  }

  async function setMode(mode) {
    if (!doc || mode === doc.mode) return;
    doc.mode = mode;
    if (mode === 'collection' && doc.articles.length > 5) doc.articles = doc.articles.slice(0, 5);
    if (mode !== 'collection' && doc.articles.length > 1) {
      var keep = doc.articles[0].article_id;
      doc.articles = doc.articles.slice(0, 1);
      doc.blocks = doc.blocks.filter(function (b) { return b.article_id === keep; });
    }
    if (mode === 'fulltext') await buildFulltext();
    else doc.blocks = doc.blocks.filter(function (b) { return !b.auto; });
    previewIndex = 0;
    syncControls();
    renderAll();
    renderPreview();
  }

  async function buildFulltext() {
    doc.blocks = doc.blocks.filter(function (b) { return !b.auto; });
    var a = doc.articles[0];
    if (!a) return;
    var data = articles.get(a.article_id);
    if (!data) {
      var entry = search.find(function (item) { return item.id === a.article_id; });
      if (entry) {
        try {
          data = await controlledFetch(entry);
          articles.set(a.article_id, data);
        } catch (e) { data = null; }
      }
    }
    if (!data || !Array.isArray(data.paragraphs) || !data.paragraphs.length) {
      LP.toast('未能加载该文完整段落，请重新选择已发布文章');
      return;
    }
    var footer = doc.blocks.findIndex(function (b) { return b.type === 'source_footer'; });
    if (footer < 0) footer = doc.blocks.length;
    data.paragraphs.forEach(function (p) {
      var rawEn = String(p.en || '').trim();
      // 跳过 trafilatura 遗留的纯 Markdown 图片行，不污染左侧模块列表
      if (!rawEn || /^!\[[^\]]*\]\([^)]+\)$/.test(rawEn)) return;
      var b = baseBlock('excerpt', a, { en: p.en, zh: p.zh || '', para_index: p.index, auto_fulltext: true }, true);
      b.source_ref = { article_id: a.article_id, article_revision: a.article_revision, para_uid: p.para_uid };
      doc.blocks.splice(footer++, 0, b);
    });
  }

  function blockSnippet(b) {
    var s = b.snapshot || {};
    if (b.type === 'vocab_context') return s.lemma || s.term || '';
    if (b.type === 'excerpt' && s.auto_fulltext) return '¶' + String((Number(s.para_index) || 0) + 1).padStart(2, '0') + ' ' + String(s.en || '').slice(0, 18);
    if (b.type === 'excerpt') return String(s.en || s.text || '').slice(0, 22);
    if (b.type === 'overview') return String(s.summary_zh || '').slice(0, 18);
    if (b.type === 'reflection') return String(s.text || '').slice(0, 18) || '待填写';
    return '';
  }

  function renderBlocks() {
    var host = $('[data-role="block-list"]');
    host.replaceChildren();
    var quickBar = $('[data-role="block-quick-bar"]');
    var autoCount = doc.blocks.filter(function (b) { return b.auto; }).length;
    if (quickBar) quickBar.hidden = autoCount <= 5;

    doc.blocks.forEach(function (b, index) {
      var li = el('li', 'studio-block' + (b.enabled ? '' : ' is-disabled'));
      var head = el('div', 'studio-block__head');
      var check = el('input');
      check.type = 'checkbox';
      check.checked = b.enabled;
      check.setAttribute('aria-label', '启用 ' + b.type);
      check.addEventListener('change', function () {
        b.enabled = check.checked;
        renderAll();
        schedulePreview();
      });
      var labelText = b.auto
        ? ('¶' + String((Number((b.snapshot || {}).para_index) || 0) + 1).padStart(2, '0'))
        : (BLOCK_LABELS[b.type] || b.type);
      head.append(check, el('span', 'studio-block__label', labelText), el('span', 'studio-block__snippet', blockSnippet(b)));

      var btns = el('span', 'studio-block__btns');
      var editable = ['overview', 'reflection', 'excerpt'].indexOf(b.type) >= 0;
      var area = null;
      var zhArea = null;
      if (editable) {
        area = el('textarea');
        area.rows = b.auto ? 3 : 3;
        area.value = b.type === 'overview' ? (b.snapshot.summary_zh || '') : b.type === 'reflection' ? (b.snapshot.text || '') : (b.snapshot.en || '');
        area.setAttribute('aria-label', '编辑 ' + b.type);
        // 全文模式自动生成的段落默认折叠编辑框，点击「编」再展开，避免 30 段撑爆侧栏
        if (b.auto) area.hidden = true;
        area.addEventListener('input', function () {
          if (b.type === 'overview') b.snapshot.summary_zh = area.value;
          else if (b.type === 'reflection') b.snapshot.text = area.value;
          else {
            if (area.value !== b.snapshot.en) b.snapshot.provenance = 'personal_paraphrase';
            b.snapshot.en = area.value;
          }
          renderAccessible();
          schedule();
          schedulePreview();
        });
        if (b.type === 'excerpt') {
          zhArea = el('textarea', 'studio-block__zh');
          zhArea.rows = 2;
          zhArea.value = b.snapshot.zh || '';
          zhArea.placeholder = '中文译文（可选，空则卡片仅显示英文）';
          zhArea.setAttribute('aria-label', '编辑中文译文');
          if (b.auto) zhArea.hidden = true;
          zhArea.addEventListener('input', function () {
            b.snapshot.zh = zhArea.value;
            renderAccessible();
            schedule();
            schedulePreview();
          });
        }
        if (b.auto) {
          var editBtn = el('button', 'mini-button', '编');
          editBtn.type = 'button';
          editBtn.title = '展开/收起段落与译文编辑';
          editBtn.addEventListener('click', function () {
            area.hidden = !area.hidden;
            if (zhArea) zhArea.hidden = area.hidden;
            if (!area.hidden) area.focus();
          });
          btns.appendChild(editBtn);
        }
      }

      var up = el('button', 'mini-button', '↑');
      up.type = 'button'; up.disabled = index === 0;
      up.addEventListener('click', function () {
        doc.blocks.splice(index - 1, 0, doc.blocks.splice(index, 1)[0]);
        renderAll(); schedulePreview();
      });
      var down = el('button', 'mini-button', '↓');
      down.type = 'button'; down.disabled = index === doc.blocks.length - 1;
      down.addEventListener('click', function () {
        doc.blocks.splice(index + 1, 0, doc.blocks.splice(index, 1)[0]);
        renderAll(); schedulePreview();
      });
      btns.append(up, down);
      if (['masthead', 'source_footer'].indexOf(b.type) < 0) {
        var del = el('button', 'mini-button', '✕');
        del.type = 'button';
        del.title = '移除该模块';
        del.addEventListener('click', function () {
          doc.blocks.splice(index, 1);
          renderAll(); schedulePreview();
        });
        btns.appendChild(del);
      }
      head.appendChild(btns);
      li.appendChild(head);

      if (area) li.appendChild(area);
      if (zhArea) li.appendChild(zhArea);
      if (b.type === 'vocab_context') {
        var toggles = el('div', 'check-row');
        [['show_phonetic', '音标'], ['show_context', '例句']].forEach(function (pair) {
          var label = el('label'), input = el('input');
          input.type = 'checkbox';
          input.checked = b.display[pair[0]] !== false;
          input.addEventListener('change', function () {
            b.display[pair[0]] = input.checked;
            schedule();
            schedulePreview();
          });
          label.append(input, document.createTextNode(pair[1]));
          toggles.appendChild(label);
        });
        li.appendChild(toggles);
      }
      host.appendChild(li);
    });
  }

  function renderAccessible() {
    var host = $('[data-role="card-text"]');
    host.replaceChildren();
    if (!doc) return;
    var model = LP.cardLayout.buildRenderBlocks(doc);
    model.blocks.forEach(function (b) {
      var section = el('section');
      b.paragraphs.forEach(function (p) { section.appendChild(el('p', '', p.text)); });
      host.appendChild(section);
    });
  }

  function renderPagePills() {
    var host = $('[data-role="preview-pills"]');
    var stepper = $('[data-role="preview-stepper"]');
    var counter = $('[data-role="preview-counter"]');
    var prevTop = $('[data-card-action="page-prev"]');
    var nextTop = $('[data-card-action="page-next"]');
    var lengthHint = $('[data-role="length-hint"]');
    var multi = !!(layout && layout.pages.length > 1);

    if (stepper) stepper.hidden = !multi;
    if (counter && layout) counter.textContent = (previewIndex + 1) + ' / ' + layout.pages.length;
    if (prevTop && layout) prevTop.disabled = previewIndex === 0;
    if (nextTop && layout) nextTop.disabled = previewIndex >= layout.pages.length - 1;
    if (lengthHint && layout && doc) {
      lengthHint.hidden = !(layout.pages.length >= 6 && Number(doc.layout.page_height) <= 3072);
    }
    var transHint = $('[data-role="translation-hint"]');
    if (transHint && doc) {
      var enabledExcerpts = doc.blocks.filter(function (b) { return b.enabled && b.type === 'excerpt'; });
      var missingZh = enabledExcerpts.filter(function (b) { return !String((b.snapshot || {}).zh || '').trim(); }).length;
      if (doc.layout.language === 'bilingual' && enabledExcerpts.length > 0 && missingZh > 0) {
        transHint.hidden = false;
        transHint.textContent = '⚠ 当前有 ' + missingZh + '/' + enabledExcerpts.length + ' 段缺少本地中文译文（文章以规则模式解析，卡片已自动省略空译文行；配置 LLM_API_KEY 并运行 python main.py --reparse-missing 即可补齐双语，或点左侧「编」手动补充）';
      } else {
        transHint.hidden = true;
      }
    }

    if (!host) return;
    host.replaceChildren();
    host.hidden = !multi;
    if (!multi) return;
    layout.pages.forEach(function (_, idx) {
      var pill = el('button', 'page-pill' + (idx === previewIndex ? ' is-active' : ''), 'P' + (idx + 1));
      pill.type = 'button';
      pill.addEventListener('click', function () {
        previewIndex = idx;
        drawPreview();
      });
      host.appendChild(pill);
    });
  }

  async function renderPreview() {
    if (!doc) return;
    try {
      layout = await LP.cardRenderer.measure(doc);
      previewIndex = Math.max(0, Math.min(previewIndex, layout.pages.length - 1));
      drawPreview();
      $('[data-role="layout-summary"]').textContent = layout.pages.length + ' 张 · ' + layout.pages[0].width + '×' + layout.pages[0].height;
      renderAccessible();
    } catch (e) {
      $('[data-role="layout-summary"]').textContent = e.message;
    }
  }

  function drawPreview() {
    if (doc && doc.layout.cover_slide && LP.cardRenderer.prepareCoverImage && !LP.cardRenderer.hasCoverImage()) {
      LP.cardRenderer.prepareCoverImage(doc).then(function () {
        if (LP.cardRenderer.hasCoverImage()) drawPreview();
      });
    }
    var host = $('[data-role="preview-canvases"]');
    host.replaceChildren();
    if (!layout) return;
    var c = LP.cardRenderer.renderPage(layout, previewIndex);
    c.className = 'card-preview';
    host.appendChild(c);

    var nav = el('div', 'preview-nav');
    var prev = el('button', 'btn-ghost', '上一张');
    var next = el('button', 'btn-ghost', '下一张');
    prev.type = next.type = 'button';
    prev.disabled = previewIndex === 0;
    next.disabled = previewIndex >= layout.pages.length - 1;
    prev.addEventListener('click', function () { previewIndex--; drawPreview(); });
    next.addEventListener('click', function () { previewIndex++; drawPreview(); });
    nav.append(prev, el('span', '', (previewIndex + 1) + ' / ' + layout.pages.length), next);
    host.appendChild(nav);
    renderPagePills();
  }

  async function exportPng() {
    if (doc.mode === 'collection' && (doc.articles.length < 2 || doc.articles.length > 5)) {
      LP.toast('多篇专题需要 2～5 篇文章');
      return;
    }
    if (!doc.articles.length) {
      LP.toast('请先选择来源文章');
      return;
    }
    var status = $('[data-role="export-status"]'), host = $('[data-role="png-pages"]');
    status.textContent = '正在逐页测量与编码…';
    host.replaceChildren();
    pngResults = [];

    try {
      var result = await LP.cardRenderer.exportPng(doc, function (page) {
        pngResults.push(page);
        var row = el('div', 'png-download');
        var button = el('button', 'btn-ghost', '下载 ' + page.filename);
        button.type = 'button';
        button.addEventListener('click', function () {
          LP.cardRenderer.downloadPage(page);
          status.textContent = '已发起下载：' + page.filename + '（可在浏览器下载记录确认）';
        });
        row.append(el('span', '', '第 ' + page.page + ' 页 · ' + page.width + '×' + page.height + ' · ' + fmtBytes(page.blob.size)), button);
        host.appendChild(row);
      });

      if (pngResults.length > 1) {
        var head = el('div', 'png-pages__head');
        head.appendChild(el('span', '', '共生成 ' + pngResults.length + ' 张高清 PNG'));
        var allBtn = el('button', 'btn-primary', '📦 打包下载全部（' + pngResults.length + ' 张 .zip）');
        allBtn.type = 'button';
        allBtn.addEventListener('click', async function () {
          if (!LP.miniZip) {
            pngResults.forEach(function (page, i) {
              setTimeout(function () { LP.cardRenderer.downloadPage(page); }, i * 320);
            });
            status.textContent = 'ZIP 模块不可用，已回退为逐张下载';
            return;
          }
          status.textContent = '正在打包 ' + pngResults.length + ' 张 PNG…';
          try {
            var entries = [];
            for (var i = 0; i < pngResults.length; i++) {
              entries.push({
                name: pngResults[i].filename,
                data: new Uint8Array(await pngResults[i].blob.arrayBuffer())
              });
            }
            var bytes = LP.miniZip.createZip(entries);
            var zipBlob = new Blob([bytes], { type: 'application/zip' });
            var zipUrl = URL.createObjectURL(zipBlob);
            var link = document.createElement('a');
            link.href = zipUrl;
            link.download = 'lexipress-cards-' + doc.id.slice(0, 12) + '.zip';
            document.body.appendChild(link);
            link.click();
            link.remove();
            setTimeout(function () { URL.revokeObjectURL(zipUrl); }, 2000);
            status.textContent = '已打包 ' + pngResults.length + ' 张 PNG 为 1 个 ZIP 文件';
          } catch (err) {
            status.textContent = 'ZIP 打包失败：' + err.message;
          }
        });
        head.appendChild(allBtn);
        host.prepend(head);
      }
      status.textContent = '已生成 ' + result.pages.length + ' 张 PNG；可逐张或全部下载。';
    } catch (e) {
      status.textContent = e.message + '；草稿和其他导出仍可用。';
    }
  }

  function exportJson() {
    if (!doc) return;
    LP.download('lexipress-card-' + doc.id.slice(0, 12) + '.json', JSON.stringify(doc, null, 2), 'application/json');
  }

  function exportMarkdown() {
    if (!doc) return;
    var model = LP.cardLayout.buildRenderBlocks(doc), lines = ['# ' + doc.title, ''];
    if (doc.subtitle) lines.push('> 个人整理：' + doc.subtitle, '');
    model.blocks.forEach(function (b) {
      b.paragraphs.forEach(function (p) { lines.push(p.text, ''); });
    });
    lines.push('', '## 来源');
    doc.articles.forEach(function (a) {
      lines.push('- [' + a.title + '](' + (a.original_url || '') + ') · ' + a.source);
    });
    LP.download('lexipress-card-' + doc.id.slice(0, 12) + '.md', lines.join('\n'), 'text/markdown');
  }

  function bind() {
    var rootEl = $('[data-role="card-studio"]');
    if (!rootEl) return;

    document.querySelectorAll('[data-card-mode]').forEach(function (b) {
      b.addEventListener('click', function () { setMode(b.dataset.cardMode); });
    });

    document.querySelectorAll('[data-swatch]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        if (!doc) return;
        doc.template = btn.dataset.swatch;
        $('[data-role="card-template"]').value = doc.template;
        syncSwatches();
        renderAll();
        renderPreview();
      });
    });

    $('[data-card-action="add-article"]').addEventListener('click', addArticle);
    $('[data-role="card-title"]').addEventListener('input', function (e) { doc.title = e.target.value; schedule(); schedulePreview(); });
    $('[data-role="card-subtitle"]').addEventListener('input', function (e) { doc.subtitle = e.target.value; schedule(); schedulePreview(); });

    [['card-template', 'template'], ['card-language', 'language'], ['card-font', 'font_size'], ['card-width', 'export_width'], ['card-height', 'page_height']].forEach(function (pair) {
      $('[data-role="' + pair[0] + '"]').addEventListener('change', function (e) {
        var value = e.target.value;
        if (pair[0] === 'card-template') {
          doc.template = value;
          syncSwatches();
        } else {
          doc.layout[pair[1]] = ['export_width', 'page_height'].indexOf(pair[1]) >= 0 ? Number(value) : value;
        }
        renderAll();
        renderPreview();
      });
    });

    document.querySelectorAll('[data-preset]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        var preset = LP.cardLayout.presets && LP.cardLayout.presets[btn.dataset.preset];
        if (!preset || !doc) return;
        doc.layout.logical_width = preset.logical_width;
        doc.layout.export_width = preset.export_width;
        doc.layout.page_height = preset.page_height;
        $('[data-role="card-width"]').value = String(preset.export_width);
        $('[data-role="card-height"]').value = String(preset.page_height);
        syncPresets();
        renderAll();
        renderPreview();
      });
    });
    $('[data-role="cover-slide"]').addEventListener('change', function (e) {
      doc.layout.cover_slide = e.target.checked;
      renderAll();
      renderPreview();
    });

    $('[data-role="include-reflection"]').addEventListener('change', function (e) {
      doc.privacy.include_reflection = e.target.checked;
      renderAll();
      renderPreview();
    });
    $('[data-role="qr-enabled"]').addEventListener('change', function (e) {
      doc.qr = doc.qr || { source: 'original' };
      doc.qr.enabled = e.target.checked;
      schedule();
      renderPreview();
    });
    $('[data-role="qr-source"]').addEventListener('change', function (e) {
      doc.qr = doc.qr || { enabled: false };
      doc.qr.source = e.target.value;
      schedule();
      renderPreview();
    });

    [['show-phonetic', 'show_phonetic'], ['show-context', 'show_context']].forEach(function (pair) {
      $('[data-role="' + pair[0] + '"]').addEventListener('change', function (e) {
        doc.blocks.forEach(function (b) {
          if (b.type === 'vocab_context') b.display[pair[1]] = e.target.checked;
        });
        schedule();
        renderPreview();
      });
    });

    var fitBtn = $('[data-card-action="toggle-fit"]');
    if (fitBtn) {
      fitBtn.addEventListener('click', function () {
        var box = $('[data-role="preview-canvases"]');
        if (!box) return;
        var fit = box.classList.toggle('is-fit');
        fitBtn.textContent = fit ? '原宽查看' : '适应高度';
      });
    }

    document.querySelectorAll('[data-card-action]').forEach(function (b) {
      var action = b.dataset.cardAction;
      if (action === 'render') b.addEventListener('click', renderPreview);
      else if (action === 'page-prev') b.addEventListener('click', function () { if (layout && previewIndex > 0) { previewIndex--; drawPreview(); } });
      else if (action === 'page-next') b.addEventListener('click', function () { if (layout && previewIndex < layout.pages.length - 1) { previewIndex++; drawPreview(); } });
      else if (action === 'blocks-all') b.addEventListener('click', function () {
        doc.blocks.forEach(function (blk) { if (blk.auto) blk.enabled = true; });
        renderAll(); renderPreview();
      });
      else if (action === 'blocks-first5') b.addEventListener('click', function () {
        var seen = 0;
        doc.blocks.forEach(function (blk) { if (blk.auto) { seen++; blk.enabled = seen <= 5; } });
        previewIndex = 0;
        renderAll(); renderPreview();
      });
      else if (action === 'export-png') b.addEventListener('click', exportPng);
      else if (action === 'export-json') b.addEventListener('click', exportJson);
      else if (action === 'export-markdown') b.addEventListener('click', exportMarkdown);
      else if (action === 'add-reflection') b.addEventListener('click', function () {
        doc.blocks.push(baseBlock('reflection', doc.articles[0], { text: '' }));
        renderAll();
        schedulePreview();
      });
      else if (action === 'suggestions') b.addEventListener('click', function () {
        var a = doc.articles[0], data = articles.get(a.article_id);
        if (!data) return;
        if (!doc.blocks.some(function (blk) { return blk.type === 'overview'; })) doc.blocks.push(baseBlock('overview', a, data.overview));
        data.vocab.slice(0, 5).forEach(function (v) {
          doc.blocks.push(baseBlock('vocab_context', a, {
            lemma: v.term, surface: v.surface, meaning_zh: v.meaning_zh, phonetic: v.phonetic,
            pos: v.pos, note: v.note, context_en: v.context_en, article_title: a.title, suggested: true
          }));
        });
        renderAll();
        renderPreview();
      });
      else if (action === 'duplicate') b.addEventListener('click', function () {
        doc.id = uuid();
        doc.rev = null;
        doc.created_at = new Date().toISOString();
        history.replaceState(null, '', LP.baseUrl + '/studio/cards/?draft=' + doc.id);
        persistNow().then(renderAll);
      });
    });

    document.querySelectorAll('[data-studio-tab]').forEach(function (b) {
      b.addEventListener('click', function () {
        document.querySelectorAll('[data-studio-tab]').forEach(function (x) { x.classList.toggle('is-active', x === b); });
        document.querySelectorAll('[data-studio-panel]').forEach(function (p) { p.classList.toggle('is-active', p.dataset.studioPanel === b.dataset.studioTab); });
      });
    });

    $('[data-role="import-json"]').addEventListener('change', async function (e) {
      var file = e.target.files[0];
      if (!file) return;
      if (file.size > 5 * 1024 * 1024) { LP.toast('草稿文件超过 5 MiB'); return; }
      try {
        var imported = LP.cardLayout.normalizeCardDocument(JSON.parse(await file.text()));
        var preview = $('[data-role="import-preview"]');
        preview.replaceChildren();
        var p = el('p', '', imported.mode + ' · ' + imported.articles.length + ' 篇 · ' + imported.blocks.length + ' 块 · 私人心得 ' + (imported.privacy.include_reflection ? '包含' : '不包含'));
        var confirm = el('button', 'btn-ghost', '确认为新草稿导入');
        confirm.type = 'button';
        confirm.addEventListener('click', function () {
          imported.id = uuid();
          imported.rev = null;
          doc = imported;
          articles.clear();
          syncControls();
          persistNow().then(function () {
            history.replaceState(null, '', LP.baseUrl + '/studio/cards/?draft=' + doc.id);
            renderAll();
            renderPreview();
          });
        });
        preview.append(p, confirm);
      } catch (error) {
        LP.toast('草稿校验失败：' + error.message);
      }
    });

    document.addEventListener('keydown', function (e) {
      if (!layout || layout.pages.length <= 1) return;
      var tag = (e.target && e.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || tag === 'select' || (e.target && e.target.isContentEditable)) return;
      if (e.key === 'ArrowLeft' && previewIndex > 0) { previewIndex--; drawPreview(); }
      else if (e.key === 'ArrowRight' && previewIndex < layout.pages.length - 1) { previewIndex++; drawPreview(); }
    });

    rootEl.addEventListener('pagehide', function () { clearTimeout(saveTimer); clearTimeout(previewTimer); });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', function () { bind(); load().catch(function (e) { setStatus(e.message); }); });
  } else {
    bind();
    load().catch(function (e) { setStatus(e.message); });
  }
})(typeof window !== 'undefined' ? window : globalThis);
