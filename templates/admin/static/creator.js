/* ==========================================================================
   LexiPress Admin · creator.js（v3.0 SocialDraftBridge）
   素材工厂：生成素材包 / 4 平台发布台账 / 存草稿预览微调 / 坐标校准。
   安全红线：前端只调用「存草稿」接口，绝不触发平台「发布」按钮。
   ========================================================================== */
(function () {
  'use strict';

  var A = (window.ADMIN = window.ADMIN || {});
  var api = A.api;
  if (typeof api !== 'function') return;

  var grid = document.querySelector('[data-role="pack-grid"]');
  if (!grid) return;

  var form = document.querySelector('[data-role="creator-form"]');
  var runBtn = document.querySelector('[data-role="creator-run"]');
  var statusEl = document.querySelector('[data-role="creator-status"]');
  var countEl = document.querySelector('[data-role="packs-count"]');
  var summaryEl = document.querySelector('[data-role="pack-summary"]');

  var PLATFORM_ROWS = [
    { key: 'xiaohongshu', draft: 'xhs', label: '小红书', draftLabel: '📤 存小红书草稿' },
    { key: 'douyin', draft: 'douyin', label: '抖音图文', draftLabel: '📤 存抖音草稿' },
    { key: 'ximalaya', draft: '', label: '喜马拉雅' },
    { key: 'wechat', draft: '', label: '公众号/知乎' }
  ];
  var STATUS_OPTIONS = [
    ['pending', '待发布'],
    ['draft_saved', '已存草稿'],
    ['published', '已发布'],
    ['skipped', '已跳过']
  ];

  var state = { packs: [], filter: 'all', social: null };

  function esc(value) {
    return A.escapeHtml ? A.escapeHtml(String(value == null ? '' : value)) : String(value || '');
  }

  function statusLabel(status) {
    for (var i = 0; i < STATUS_OPTIONS.length; i += 1) {
      if (STATUS_OPTIONS[i][0] === status) return STATUS_OPTIONS[i][1];
    }
    return '待发布';
  }

  function setStatus(text, kind) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      kind === 'error' ? 'var(--error)' : kind === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }

  /* ----------------------------------------------------------------
     表单读取（保持不变）
     ---------------------------------------------------------------- */
  function readForm() {
    var payload = {
      article_id: '',
      ratio: 'xhs',
      audio_mode: 'both',
      card_template: 'apple-minimal',
      max_cards: 9,
      max_audio_paras: 12,
      skip_crawl: false,
      force: false,
      fulltext: false
    };
    if (!form) return payload;
    var article = form.querySelector('[data-field="article_id"]');
    if (article) payload.article_id = String(article.value || '').trim();

    ['ratio', 'audio_mode', 'card_template'].forEach(function (name) {
      var checked = form.querySelector('input[name="' + name + '"]:checked');
      if (checked) payload[name] = checked.value;
    });

    var cards = form.querySelector('[data-field="max_cards"]');
    if (cards) payload.max_cards = Math.max(1, Math.min(60, Number(cards.value) || 9));
    var paras = form.querySelector('[data-field="max_audio_paras"]');
    if (paras) payload.max_audio_paras = Math.max(0, Math.min(300, Number(paras.value) || 0));

    ['skip_crawl', 'force', 'fulltext', 'pdf_notes'].forEach(function (name) {
      var box = form.querySelector('[data-field="' + name + '"]');
      if (box) payload[name] = !!box.checked;
    });

    // v3.2 · 品牌覆盖 / 封面标题 / 自定义封面 / 超 18 图策略
    ['cover_title_zh', 'brand_name', 'brand_subtitle', 'footer_note', 'custom_cover_path'].forEach(function (name) {
      var input = form.querySelector('[data-field="' + name + '"]');
      if (input) payload[name] = String(input.value || '').trim();
    });
    var overflow = form.querySelector('[data-field="overflow_mode"]');
    if (overflow) payload.overflow_mode = String(overflow.value || '');
    return payload;
  }

  /* v3.2 · 自定义封面上传（写入用户数据目录，返回受白名单保护的路径） */
  function wireCoverUpload() {
    var input = form && form.querySelector('[data-role="cover-file"]');
    var hidden = form && form.querySelector('[data-field="custom_cover_path"]');
    var hint = form && form.querySelector('[data-role="cover-hint"]');
    if (!input || !hidden) return;
    input.addEventListener('change', async function () {
      var file = input.files && input.files[0];
      if (!file) return;
      if (hint) hint.textContent = '正在上传封面…';
      try {
        var body = new FormData();
        body.append('file', file);
        var res = await A.api('/api/creator/cover-upload', { method: 'POST', body: body, rawBody: true });
        hidden.value = res.data.path || '';
        if (hint) hint.textContent = '✓ 已上传：' + (res.data.name || '自定义封面');
      } catch (e) {
        hidden.value = '';
        if (hint) hint.textContent = '上传失败：' + (e.message || '未知错误');
      }
    });
  }
  wireCoverUpload();

  /* ----------------------------------------------------------------
     原生打开目录 / 复制
     ---------------------------------------------------------------- */
  async function openFolder(target, subpath) {
    var bridge = window.pywebview && window.pywebview.api;
    if (bridge && typeof bridge.open_folder === 'function') {
      try {
        var res = await bridge.open_folder(target, subpath || '');
        if (res && res.ok) {
          A.toast(res.message || '已打开目录', 'ok');
          return res;
        }
        throw new Error((res && (res.message || res.error)) || '桌面桥拒绝该路径');
      } catch (err) {
        A.toast('打开失败：' + (err && err.message ? err.message : err), 'error');
        return null;
      }
    }
    try {
      var payload = await api('/api/system/open-folder', {
        method: 'POST',
        body: { target: target, subpath: subpath || '' }
      });
      A.toast(payload.message || '已打开目录', 'ok');
      return payload;
    } catch (err) {
      A.toast('打开失败：' + err.message, 'error');
      return null;
    }
  }
  A.openFolder = A.openFolder || openFolder;

  async function copyText(text, label) {
    try {
      await navigator.clipboard.writeText(text);
      A.toast((label || '内容') + '已复制', 'ok');
      return true;
    } catch (err) {
      try {
        var area = document.createElement('textarea');
        area.value = text;
        area.style.cssText = 'position:fixed;left:-9999px;top:0;';
        document.body.appendChild(area);
        area.select();
        document.execCommand('copy');
        area.remove();
        A.toast((label || '内容') + '已复制', 'ok');
        return true;
      } catch (err2) {
        A.toast('复制失败，请手动打开素材文件夹内的 copywriting/ 目录', 'error');
        return false;
      }
    }
  }

  function findPack(name) {
    for (var i = 0; i < state.packs.length; i += 1) {
      if (state.packs[i].pack_name === name) return state.packs[i];
    }
    return null;
  }

  function packFlags(pack) {
    var states = pack.publish_status || {};
    var pending = 0;
    var done = true;
    PLATFORM_ROWS.forEach(function (row) {
      var status = ((states[row.key] || {}).status) || 'pending';
      if (status === 'pending' || status === 'draft_saved') pending += 1;
      if (status !== 'published' && status !== 'skipped') done = false;
    });
    return { pending: pending, done: done };
  }

  /* ----------------------------------------------------------------
     历史素材包渲染
     ---------------------------------------------------------------- */
  function platformRowHtml(pack, row) {
    var st = (pack.publish_status || {})[row.key] || {};
    var status = st.status || 'pending';
    var options = STATUS_OPTIONS.map(function (pair) {
      return (
        '<option value="' + pair[0] + '"' + (pair[0] === status ? ' selected' : '') + '>' +
        pair[1] + '</option>'
      );
    }).join('');
    var actions = '';
    if (row.draft) {
      actions =
        '<button class="btn btn--sm" type="button" data-pack-action="draft" data-platform="' +
        row.draft + '">' + row.draftLabel + '</button>';
      if (st.failed_step) {
        actions +=
          '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="resume" data-platform="' +
          row.draft + '" data-step="' + esc(st.failed_step) + '">🔁 从「' + esc(st.failed_step) + '」续传</button>';
      }
      var shot = (pack.draft_shots || {})[row.draft];
      if (shot) {
        actions +=
          '<a class="btn btn--sm btn--ghost" target="_blank" rel="noopener" href="/api/social/shot?path=' +
          encodeURIComponent(shot) + '">🖼 验收截图</a>';
      }
    } else if (row.key === 'ximalaya') {
      actions =
        '<button class="btn btn--sm" type="button" data-pack-action="copy-ximalaya">📋 复制节目单</button>' +
        '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="open-audio">📂 打开音频目录</button>';
    } else {
      actions =
        '<button class="btn btn--sm" type="button" data-pack-action="copy-wechat">📋 复制双语长文</button>' +
        '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="copy-wechat-rich" ' +
        'title="100% 内联样式，粘贴到公众号编辑器不丢格式">✨ 一键复制公众号富文本排版</button>';
    }

    return (
      '<div class="platform-row" data-platform="' + row.key + '">' +
      '<div class="platform-row__id">' +
      '<span class="platform-row__name">' + row.label + '</span>' +
      '<span class="badge badge--status badge--status-' + status + '">' + statusLabel(status) + '</span>' +
      '</div>' +
      '<select class="select select--xs" data-status-select data-platform="' + row.key + '">' + options + '</select>' +
      '<div class="platform-row__actions">' + actions + '</div>' +
      (st.last_error
        ? '<div class="platform-row__error mono">⚠ ' + esc(st.last_error) +
          (st.failed_step ? '（断点：' + esc(st.failed_step) + '）' : '') + '</div>'
        : '') +
      '</div>'
    );
  }

  /* v3.1 · 双 PDF 入口：「双语精读 PDF（带翻译）」与「纯英文阅读 PDF（无翻译）」 */
  function pdfButtons(pack) {
    var html = '';
    if (pack.has_bilingual_pdf) {
      html +=
        '<button class="btn btn--sm" type="button" data-pack-action="pdf" data-kind="bilingual" ' +
        'title="A4 全文 + 逐段翻译 + 生词 + 长难句">📄 打开双语精读 PDF（带翻译）</button>';
    }
    if (pack.has_en_only_pdf) {
      html +=
        '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="pdf" data-kind="en_only" ' +
        'title="A4 纯英文全文，适合通读与打印">📄 打开纯英文阅读 PDF（无翻译）</button>';
    }
    if (pack.has_notes_pdf) {
      html +=
        '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="pdf" data-kind="notes" ' +
        'title="A4 左英文右横线批注，iPad / 打印友好">✎ 打开分栏笔记版 PDF</button>';
    }
    return html;
  }

  /**
   * 打开素材包内的 A4 PDF：
   * - 桌面壳：优先 window.pywebview.api.open_path() 用系统默认 PDF 阅读器打开；
   * - 浏览器：走 /api/creator/packs/<pack>/file?kind=... 预览（下载参数供手动另存）。
   */
  async function openPackPdf(pack, kind) {
    var rel = kind === 'en_only' ? pack.pdf_en_only : (kind === 'notes' ? pack.pdf_notes : pack.pdf_bilingual);
    if (!rel) {
      A.toast('该素材包未生成对应 PDF', 'error');
      return;
    }
    var bridge = window.pywebview && window.pywebview.api;
    var base = String(pack.pack_dir || '').replace(/\\/g, '/').replace(/\/+$/, '');
    if (bridge && typeof bridge.open_path === 'function' && base) {
      try {
        var res = await bridge.open_path(base + '/' + rel);
        if (res && res.ok) {
          A.toast(res.message || '已用系统默认阅读器打开', 'ok');
          return;
        }
        throw new Error((res && (res.message || res.error)) || '桌面桥拒绝该文件');
      } catch (err) {
        A.toast('打开失败：' + (err && err.message ? err.message : err), 'error');
        return;
      }
    }
    window.open(
      '/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/file?kind=' + encodeURIComponent(kind),
      '_blank',
      'noopener'
    );
  }

  function cardHtml(pack) {
    var tags = (pack.audio_modes || [])
      .map(function (mode) {
        var map = { bilingual: '双语精讲', en: '纯英原声' };
        return '<span class="pack-tag">' + esc(map[mode] || mode) + '</span>';
      })
      .join('');
    var warn =
      pack.warnings && pack.warnings.length
        ? '<div class="pack-warn">⚠ ' + esc(pack.warnings.slice(0, 2).join('；')) +
          (pack.warnings.length > 2 ? ' 等 ' + pack.warnings.length + ' 条' : '') + '</div>'
        : '';
    var flags = packFlags(pack);
    var overall = flags.done ? '已全部完成' : flags.pending + ' 个平台待处理';
    return (
      '<article class="pack-card" data-pack-name="' + esc(pack.pack_name) + '">' +
      '<header class="pack-card__head">' +
      '<span class="pack-card__date mono">' + esc(pack.date || '—') + '</span>' +
      '<span class="badge">' + (pack.card_count || 0) + ' 张卡片</span>' +
      '<span class="badge ' + (flags.done ? 'badge--published' : 'badge--shortlisted') + '">' + overall + '</span>' +
      '</header>' +
      '<h3 class="pack-card__title" title="' + esc(pack.title || '') + '">' +
      esc(pack.title || pack.pack_name) + '</h3>' +
      '<div class="pack-card__meta">' + esc(pack.source || '—') +
      ' · ' + (pack.duration_sec ? pack.duration_sec + 's' : '未记录耗时') + '</div>' +
      '<div class="pack-card__tags">' + tags + '</div>' +
      warn +
      '<div class="pack-platforms">' +
      PLATFORM_ROWS.map(function (row) { return platformRowHtml(pack, row); }).join('') +
      '</div>' +
      '<div class="pack-card__actions">' +
      pdfButtons(pack) +
      '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="open">📂 打开素材文件夹</button>' +
      '</div>' +
      '</article>'
    );
  }

  function updateSummary() {
    if (countEl) countEl.textContent = state.packs.length + ' 个素材包';
    if (!summaryEl) return;
    var pendingTasks = 0;
    var donePacks = 0;
    state.packs.forEach(function (pack) {
      var flags = packFlags(pack);
      pendingTasks += flags.pending;
      if (flags.done) donePacks += 1;
    });
    summaryEl.textContent =
      '待存草稿：' + pendingTasks + ' 个平台任务 · 已全部完成：' + donePacks + ' / ' +
      state.packs.length + ' 个素材包';
  }

  function filteredPacks() {
    if (state.filter === 'pending') {
      return state.packs.filter(function (pack) { return packFlags(pack).pending > 0; });
    }
    if (state.filter === 'done') {
      return state.packs.filter(function (pack) { return packFlags(pack).done; });
    }
    return state.packs;
  }

  function renderPacks() {
    updateSummary();
    if (!state.packs.length) {
      grid.innerHTML =
        '<div class="empty"><strong>还没有生成过素材包</strong>' +
        '点击上方「✨ 一键生成今日素材包」即可产出小红书卡片、双语播客与文案。</div>';
      return;
    }
    var list = filteredPacks();
    if (!list.length) {
      grid.innerHTML = '<div class="empty"><strong>当前筛选下没有素材包</strong>切换到「全部」查看历史记录。</div>';
      return;
    }
    grid.innerHTML = list.map(cardHtml).join('');
  }

  async function loadPacks() {
    try {
      var res = await api('/api/creator/packs');
      state.packs = (res.data && res.data.packs) || [];
      renderPacks();
    } catch (err) {
      grid.innerHTML =
        '<div class="empty"><strong>读取素材包失败</strong>' + esc(err.message) + '</div>';
    }
  }

  /* ----------------------------------------------------------------
     平台就绪条
     ---------------------------------------------------------------- */
  var socialHint = document.querySelector('[data-role="social-hint"]');

  function renderLights(probe) {
    ['xhs', 'douyin'].forEach(function (key) {
      var card = document.querySelector('[data-light-platform="' + key + '"]');
      if (!card) return;
      var info = ((probe || {}).platforms || {})[key] || {};
      var dot = card.querySelector('[data-role="social-light-dot"]');
      var text = card.querySelector('[data-role="social-light-text"]');
      if (dot) dot.className = 'dot ' + (info.ready ? 'dot--ok' : 'dot--warn');
      if (text) {
        text.textContent = info.ready
          ? 'Chrome 标签页已就绪 · ' + (info.window_title || '')
          : '未检测到，请先打开并登录';
      }
      var link = card.querySelector('[data-role="social-light-url"]');
      if (link && info.url) link.href = info.url;
    });
    if (socialHint) {
      if (!probe || !probe.script_found) {
        socialHint.textContent =
          '未找到草稿脚本 publish_draft.py：请在工作区配置 .agents/skills/xhs-douyin-draft-publisher/scripts/。';
      } else if (probe.available) {
        socialHint.textContent = '已复用你手动登录的 Chrome 标签页 · 只点「暂存离开」，绝不发布。';
      } else {
        socialHint.textContent = '请先在 Chrome 打开并登录创作者后台（小红书创作服务平台 / 抖音创作者中心）。';
      }
    }
  }

  async function loadSocial() {
    try {
      var res = await api('/api/social/status');
      state.social = res.data || {};
      renderLights(state.social);
    } catch (err) {
      if (socialHint) socialHint.textContent = '平台检测失败：' + err.message;
    }
  }

  /* ----------------------------------------------------------------
     存草稿预览与微调弹窗
     ---------------------------------------------------------------- */
  var draftModal = document.querySelector('[data-role="draft-modal"]');
  var draftTitleEl = document.querySelector('[data-role="draft-modal-title"]');
  var draftThumbs = document.querySelector('[data-role="draft-thumbs"]');
  var draftTitleInput = document.querySelector('[data-field="draft-title"]');
  var draftBodyInput = document.querySelector('[data-field="draft-body"]');
  var draftTagsBox = document.querySelector('[data-role="draft-tags"]');
  var draftTitleCount = document.querySelector('[data-role="draft-title-count"]');
  var draftBodyCount = document.querySelector('[data-role="draft-body-count"]');
  var draftTagCount = document.querySelector('[data-role="draft-tag-count"]');
  var draftTitleWarn = document.querySelector('[data-role="draft-title-warn"]');
  var draftResult = document.querySelector('[data-role="draft-result"]');
  var draftCountdown = document.querySelector('[data-role="draft-countdown"]');
  var draftConfirm = document.querySelector('[data-role="draft-confirm"]');

  var draft = { pack: null, platform: 'xhs', startFrom: 'nav', data: null, busy: false, timer: 0 };

  function openOverlay(node) {
    if (node) node.classList.add('is-open');
  }

  function closeOverlay(node) {
    if (node) node.classList.remove('is-open');
  }

  function resetCountdown() {
    if (draft.timer) {
      clearInterval(draft.timer);
      draft.timer = 0;
    }
    if (draftCountdown) {
      draftCountdown.hidden = true;
      draftCountdown.textContent = '';
    }
  }

  function renderThumbs(items) {
    if (!draftThumbs) return;
    if (!items || !items.length) {
      draftThumbs.innerHTML = '<span class="draft-thumbs__empty mono">该素材包没有可上传图片</span>';
      return;
    }
    draftThumbs.innerHTML = items
      .map(function (item, index) {
        var label = String(index + 1).padStart(2, '0');
        var inner = item.url
          ? '<img src="' + esc(item.url) + '" alt="' + esc(item.name) + '" loading="lazy">'
          : '<span class="draft-thumbs__file mono">' + esc(item.name) + '</span>';
        return (
          '<figure class="draft-thumb" title="' + esc(item.name) + '">' + inner +
          '<figcaption class="mono">' + label + '</figcaption></figure>'
        );
      })
      .join('');
  }

  function renderTagInputs(tags) {
    if (!draftTagsBox) return;
    var values = (tags || []).slice(0, 4);
    while (values.length < 4) values.push('');
    draftTagsBox.innerHTML = values
      .map(function (tag, index) {
        return (
          '<input class="input" type="text" maxlength="12" data-draft-tag="' + index +
          '" placeholder="标签 ' + (index + 1) + '" value="' + esc(tag) + '" autocomplete="off">'
        );
      })
      .join('');
  }

  function readTags() {
    var out = [];
    if (!draftTagsBox) return out;
    Array.prototype.forEach.call(draftTagsBox.querySelectorAll('[data-draft-tag]'), function (input) {
      var value = String(input.value || '').trim().replace(/^#+/, '');
      if (value) out.push(value);
    });
    return out.slice(0, 4);
  }

  function suggestedTitleLimit() {
    return draft.platform === 'douyin' ? 16 : 18;
  }

  function syncCounters() {
    var title = draftTitleInput ? draftTitleInput.value || '' : '';
    var body = draftBodyInput ? draftBodyInput.value || '' : '';
    var tags = readTags();
    var tagsCost = tags.reduce(function (sum, tag) { return sum + tag.length + 2; }, 0);
    var total = body.length + tagsCost;
    if (draftTitleCount) {
      draftTitleCount.textContent = title.length + ' / 20';
      draftTitleCount.classList.toggle('is-over', title.length > suggestedTitleLimit());
    }
    if (draftTitleWarn) draftTitleWarn.hidden = title.length <= suggestedTitleLimit();
    if (draftBodyCount) {
      draftBodyCount.textContent = total + ' / 1000';
      draftBodyCount.classList.toggle('is-over', total > 1000);
    }
    if (draftTagCount) {
      draftTagCount.textContent = tags.length + ' / 4';
      draftTagCount.classList.toggle('is-over', tags.length > 4);
    }
    if (draftConfirm) draftConfirm.disabled = draft.busy || !title.trim();
  }

  async function openDraft(pack, platform, startFrom) {
    var res;
    try {
      res = await api(
        '/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/draft-preview?platform=' + platform
      );
    } catch (err) {
      A.toast('读取预览失败：' + err.message, 'error');
      return;
    }
    var data = res.data || {};
    draft.pack = pack;
    draft.platform = platform;
    draft.startFrom = startFrom || 'nav';
    draft.data = data;
    draft.busy = false;
    if (draftTitleEl) {
      draftTitleEl.textContent =
        '存草稿前预览与微调 · ' + (platform === 'xhs' ? '小红书' : '抖音图文');
    }
    if (draftTitleInput) draftTitleInput.value = data.title || '';
    if (draftBodyInput) draftBodyInput.value = data.body || '';
    renderTagInputs(data.tags || []);
    renderThumbs(data.image_items || []);
    if (draftResult) {
      draftResult.hidden = true;
      draftResult.innerHTML = '';
    }
    resetCountdown();
    if (draftConfirm) {
      draftConfirm.disabled = false;
      draftConfirm.textContent =
        draft.startFrom === 'nav' ? '确认存入草稿' : '确认从「' + draft.startFrom + '」续传';
    }
    syncCounters();
    openOverlay(draftModal);
  }

  function showDraftResult(result) {
    if (!draftResult) return;
    draftResult.hidden = false;
    if (result && result.ok) {
      var shots = (result.shot_urls || [])
        .map(function (url, index) {
          return (
            '<a class="draft-shot" target="_blank" rel="noopener" href="' + esc(url) + '">' +
            '<img src="' + esc(url) + '" alt="验收截图 ' + (index + 1) + '" loading="lazy">' +
            '<span class="mono">截图 ' + String(index + 1).padStart(2, '0') + '</span></a>'
          );
        })
        .join('');
      draftResult.className = 'draft-result draft-result--ok';
      draftResult.innerHTML =
        '<strong>✓ 已存入草稿箱（仅保存草稿，未发布）</strong>' +
        '<p class="mono">请到创作者后台「草稿箱」人工复核后再手动发布。</p>' +
        '<div class="draft-shots">' + shots + '</div>';
      return;
    }
    draftResult.className = 'draft-result draft-result--error';
    draftResult.innerHTML =
      '<strong>✗ 存草稿未完成</strong>' +
      '<p class="mono">断点：' + esc((result && result.failed_step) || '未知') + '</p>' +
      '<p>' + esc((result && result.error) || '未知错误') + '</p>' +
      '<p class="mono">可关闭弹窗后点击「🔁 续传」，从断点继续。</p>';
  }

  async function runSaveDraft(payload) {
    if (!draft.pack) return;
    try {
      var res = await api(
        '/api/creator/packs/' + encodeURIComponent(draft.pack.pack_name) + '/save-draft',
        {
          method: 'POST',
          body: {
            platform: draft.platform,
            title: payload.title,
            body: payload.body,
            tags: payload.tags,
            start_from: draft.startFrom
          }
        }
      );
      var data = res.data || {};
      showDraftResult(data);
      if (data.ok) {
        A.toast('草稿已存入：' + (data.shots || []).length + ' 张验收截图', 'ok');
        await loadPacks();
      } else {
        A.toast('存草稿未完成：' + (data.error || ''), 'error');
        await loadPacks();
      }
    } catch (err) {
      var message = err.status === 409 ? '已有存草稿任务在运行，请等待完成' : err.message;
      if (draftCountdown) {
        draftCountdown.hidden = false;
        draftCountdown.textContent = '⚠ ' + message;
      }
      showDraftResult({ ok: false, error: message, failed_step: '' });
      A.toast(message, 'error');
    } finally {
      draft.busy = false;
      if (draftConfirm) {
        draftConfirm.disabled = false;
        draftConfirm.textContent = '重试存入草稿';
      }
    }
  }

  function startCountdown() {
    if (draft.busy || !draft.pack) return;
    var title = draftTitleInput ? String(draftTitleInput.value || '').trim() : '';
    var body = draftBodyInput ? String(draftBodyInput.value || '') : '';
    var tags = readTags();
    if (!title) {
      A.toast('标题不能为空', 'error');
      return;
    }
    if (body.length + tags.reduce(function (s, t) { return s + t.length + 2; }, 0) > 1000) {
      A.toast('正文 + 标签超过 1000 字，请先精简', 'error');
      return;
    }
    draft.busy = true;
    if (draftConfirm) draftConfirm.disabled = true;
    var left = 3;
    if (draftCountdown) {
      draftCountdown.hidden = false;
      draftCountdown.textContent = '⏳ ' + left + ' 秒后开始自动填表，请勿移动鼠标…';
    }
    draft.timer = setInterval(function () {
      left -= 1;
      if (left > 0) {
        if (draftCountdown) draftCountdown.textContent = '⏳ ' + left + ' 秒后开始自动填表，请勿移动鼠标…';
        return;
      }
      clearInterval(draft.timer);
      draft.timer = 0;
      if (draftCountdown) draftCountdown.textContent = '⚙ 正在操作窗口（只点「暂存离开」）…';
      runSaveDraft({ title: title, body: body, tags: tags });
    }, 1000);
  }

  if (draftConfirm) draftConfirm.addEventListener('click', startCountdown);
  if (draftTitleInput) draftTitleInput.addEventListener('input', syncCounters);
  if (draftBodyInput) draftBodyInput.addEventListener('input', syncCounters);
  if (draftTagsBox) draftTagsBox.addEventListener('input', syncCounters);
  ['[data-role="draft-close"]', '[data-role="draft-cancel"]'].forEach(function (selector) {
    var btn = document.querySelector(selector);
    if (btn) {
      btn.addEventListener('click', function () {
        resetCountdown();
        draft.busy = false;
        closeOverlay(draftModal);
      });
    }
  });
  if (draftModal) {
    draftModal.addEventListener('click', function (event) {
      if (event.target === draftModal) {
        resetCountdown();
        draft.busy = false;
        closeOverlay(draftModal);
      }
    });
  }

  /* ----------------------------------------------------------------
     坐标校准弹窗
     ---------------------------------------------------------------- */
  var calibModal = document.querySelector('[data-role="calib-modal"]');
  var calibImg = document.querySelector('[data-role="calib-img"]');
  var calibEmpty = document.querySelector('[data-role="calib-empty"]');
  var calibResolution = document.querySelector('[data-role="calib-resolution"]');
  var calib = { platform: 'xhs' };

  function calibPlatform() {
    var checked = document.querySelector('input[name="calib_platform"]:checked');
    return checked ? checked.value : calib.platform;
  }

  function fillCoordInputs(coords) {
    Array.prototype.forEach.call(document.querySelectorAll('[data-coord]'), function (input) {
      var name = input.getAttribute('data-coord');
      var axis = input.getAttribute('data-axis');
      var pair = (coords || {})[name];
      var index = axis === 'y' ? 1 : 0;
      input.value = pair && pair.length === 2 ? pair[index] : '';
    });
  }

  function readCoordInputs() {
    var out = {};
    Array.prototype.forEach.call(document.querySelectorAll('[data-coord]'), function (input) {
      var name = input.getAttribute('data-coord');
      var axis = input.getAttribute('data-axis');
      var value = Number(input.value);
      if (!isFinite(value) || value < 0) return;
      out[name] = out[name] || [0, 0];
      out[name][axis === 'y' ? 1 : 0] = Math.round(value);
    });
    return out;
  }

  function syncCalibFromState() {
    calib.platform = calibPlatform();
    var entry = ((state.social || {}).coords || {})[calib.platform] || {};
    fillCoordInputs(entry.coords || {});
    if (calibResolution) calibResolution.textContent = entry.resolution || '—';
    if (calibImg && calibImg.getAttribute('src')) {
      calibImg.hidden = false;
      if (calibEmpty) calibEmpty.hidden = true;
    }
  }

  async function captureCalibration() {
    var platform = calibPlatform();
    try {
      var res = await api('/api/social/calibrate', { method: 'POST', body: { platform: platform } });
      if (!res.ok) {
        A.toast(res.message || '校准截图失败', 'error');
        return;
      }
      var data = res.data;
      if (calibImg) {
        calibImg.src = data.url + '&t=' + Date.now();
        calibImg.hidden = false;
      }
      if (calibEmpty) calibEmpty.hidden = true;
      fillCoordInputs((data.coords || {}).coords || {});
      if (calibResolution) calibResolution.textContent = (data.coords || {}).resolution || '—';
      A.toast('校准截图已生成', 'ok');
    } catch (err) {
      A.toast('校准截图失败：' + err.message, 'error');
    }
  }

  async function saveCalibration() {
    var coords = readCoordInputs();
    var expected = ['upload', 'title', 'body', 'tags_anchor', 'save'];
    for (var i = 0; i < expected.length; i += 1) {
      if (!coords[expected[i]]) {
        A.toast('请先填写完整的 5 组坐标', 'error');
        return;
      }
    }
    try {
      await api('/api/social/coords', {
        method: 'PUT',
        body: { platform: calibPlatform(), coords: coords, resolution: (calibResolution || {}).textContent || '' }
      });
      A.toast('坐标已保存', 'ok');
      closeOverlay(calibModal);
      await loadSocial();
    } catch (err) {
      A.toast('保存坐标失败：' + err.message, 'error');
    }
  }

  document.querySelectorAll('input[name="calib_platform"]').forEach(function (radio) {
    radio.addEventListener('change', syncCalibFromState);
  });
  var calibCaptureBtn = document.querySelector('[data-role="calib-capture"]');
  if (calibCaptureBtn) calibCaptureBtn.addEventListener('click', captureCalibration);
  var calibSaveBtn = document.querySelector('[data-role="calib-save"]');
  if (calibSaveBtn) calibSaveBtn.addEventListener('click', saveCalibration);
  ['[data-role="calib-close"]', '[data-role="calib-cancel"]'].forEach(function (selector) {
    var btn = document.querySelector(selector);
    if (btn) btn.addEventListener('click', function () { closeOverlay(calibModal); });
  });
  if (calibModal) {
    calibModal.addEventListener('click', function (event) {
      if (event.target === calibModal) closeOverlay(calibModal);
    });
  }
  var calibOpenBtn = document.querySelector('[data-role="social-calibrate"]');
  if (calibOpenBtn) {
    calibOpenBtn.addEventListener('click', function () {
      syncCalibFromState();
      openOverlay(calibModal);
    });
  }
  var socialRefreshBtn = document.querySelector('[data-role="social-refresh"]');
  if (socialRefreshBtn) {
    socialRefreshBtn.addEventListener('click', function () {
      if (socialHint) socialHint.textContent = '正在重新检测 Chrome 窗口…';
      loadSocial();
    });
  }

  document.addEventListener('keydown', function (event) {
    if (event.key !== 'Escape') return;
    resetCountdown();
    closeOverlay(draftModal);
    closeOverlay(calibModal);
  });

  /* ----------------------------------------------------------------
     素材包交互
     ---------------------------------------------------------------- */
  async function copySnippet(pack, platform) {
    try {
      var res = await api(
        '/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/copy-snippet?platform=' + platform
      );
      var data = res.data || {};
      var text = (data.title ? data.title + '\n\n' : '') + (data.body || '');
      if (data.tags && data.tags.length) {
        text += '\n\n' + data.tags.map(function (tag) { return '#' + tag; }).join(' ');
      }
      if (data.audio && data.audio.length) {
        text += '\n\n音频：\n' + data.audio.join('\n');
      }
      if (data.cover && platform === 'ximalaya') {
        text += '\n\n封面：' + data.cover;
      }
      copyText(text, data.label || '文案');
    } catch (err) {
      A.toast('读取文案失败：' + err.message, 'error');
    }
  }

  async function openAudioDir(pack) {
    try {
      var res = await api('/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/copy-snippet?platform=ximalaya');
      var dir = (res.data || {}).audio_dir;
      openFolder('creator_output', dir || pack.pack_name);
    } catch (err) {
      A.toast('读取音频目录失败：' + err.message, 'error');
    }
  }

  async function changeStatus(pack, platform, status) {
    try {
      var res = await api(
        '/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/publish-status',
        { method: 'PATCH', body: { platform: platform, status: status } }
      );
      pack.publish_status = (res.data || {}).publish_status || pack.publish_status;
      renderPacks();
      A.toast('发布台账已更新：' + statusLabel(status), 'ok');
    } catch (err) {
      A.toast('更新失败：' + err.message, 'error');
      loadPacks();
    }
  }

  /* v3.2 · 公众号富文本：优先写 text/html + text/plain 双格式，兼容回退到选区复制 */
  async function copyWechatRich(pack) {
    try {
      var res = await api('/api/creator/packs/' + encodeURIComponent(pack.pack_name) + '/wechat-html');
      var rich = res.data.html || '';
      var probe = document.createElement('div'); probe.innerHTML = rich;
      var plain = (probe.textContent || '').replace(/\n{3,}/g, '\n\n').trim();
      var done = false;
      if (window.ClipboardItem && navigator.clipboard && navigator.clipboard.write && window.Blob) {
        try {
          var item = new ClipboardItem({
            'text/html': new Blob([rich], { type: 'text/html' }),
            'text/plain': new Blob([plain], { type: 'text/plain' })
          });
          await navigator.clipboard.write([item]);
          done = true;
        } catch (e) { done = false; }
      }
      if (!done) {
        var holder = document.createElement('div');
        holder.contentEditable = 'true';
        holder.style.cssText = 'position:fixed;left:-9999px;top:0;';
        holder.innerHTML = rich;
        document.body.appendChild(holder);
        var range = document.createRange(); range.selectNodeContents(holder);
        var sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
        try { done = document.execCommand('copy'); } catch (e) { done = false; }
        sel.removeAllRanges(); holder.remove();
      }
      A.toast(done ? '公众号富文本已复制，直接粘贴到微信编辑器即可' : '复制失败，请手动复制', done ? 'ok' : 'error');
    } catch (e) { A.toast(e.message || '生成富文本失败', 'error'); }
  }

  grid.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-pack-action]');
    if (!btn) return;
    var card = btn.closest('[data-pack-name]');
    var pack = card ? findPack(card.getAttribute('data-pack-name')) : null;
    if (!pack) return;
    var action = btn.getAttribute('data-pack-action');
    if (action === 'open') {
      openFolder('creator_output', pack.pack_name);
      return;
    }
    if (action === 'pdf') {
      openPackPdf(pack, btn.getAttribute('data-kind') || 'bilingual');
      return;
    }
    if (action === 'draft') {
      openDraft(pack, btn.getAttribute('data-platform') || 'xhs', 'nav');
      return;
    }
    if (action === 'resume') {
      openDraft(pack, btn.getAttribute('data-platform') || 'xhs', btn.getAttribute('data-step') || 'nav');
      return;
    }
    if (action === 'copy-ximalaya') {
      copySnippet(pack, 'ximalaya');
      return;
    }
    if (action === 'copy-wechat') {
      copySnippet(pack, 'wechat');
      return;
    }
    if (action === 'copy-wechat-rich') {
      copyWechatRich(pack);
      return;
    }
    if (action === 'open-audio') {
      openAudioDir(pack);
    }
  });

  grid.addEventListener('change', function (event) {
    var select = event.target.closest('[data-status-select]');
    if (!select) return;
    var card = select.closest('[data-pack-name]');
    var pack = card ? findPack(card.getAttribute('data-pack-name')) : null;
    if (!pack) return;
    changeStatus(pack, select.getAttribute('data-platform'), select.value);
  });

  document.querySelectorAll('[data-pack-filter]').forEach(function (pill) {
    pill.addEventListener('click', function () {
      document.querySelectorAll('[data-pack-filter]').forEach(function (node) {
        node.classList.toggle('is-active', node === pill);
      });
      state.filter = pill.getAttribute('data-pack-filter') || 'all';
      renderPacks();
    });
  });

  /* ----------------------------------------------------------------
     顶部表单
     ---------------------------------------------------------------- */
  var refreshBtn = document.querySelector('[data-role="creator-refresh"]');
  if (refreshBtn) refreshBtn.addEventListener('click', loadPacks);
  var folderBtn = document.querySelector('[data-role="open-creator-folder"]');
  if (folderBtn) folderBtn.addEventListener('click', function () { openFolder('creator_output'); });

  if (form) {
    form.addEventListener('submit', async function (event) {
      event.preventDefault();
      if (runBtn && runBtn.disabled) return;
      if (runBtn) runBtn.disabled = true;
      setStatus('正在生成素材包…（无头渲染卡片 + 语音合成，通常 1~5 分钟）');
      A.startTaskPolling && A.startTaskPolling();
      try {
        var res = await api('/api/creator/run', { method: 'POST', body: readForm() });
        if (!res.ok) {
          setStatus(res.message || '生成失败', 'error');
          A.toast(res.message || '生成失败', 'error');
          return;
        }
        var summary = (res.data && res.data.summary) || {};
        setStatus('✓ ' + (summary.pack_name || '素材包已生成'), 'ok');
        A.toast('素材包已生成：' + (summary.card_count || 0) + ' 张卡片', 'ok');
        await loadPacks();
      } catch (err) {
        if (err.status === 409) {
          setStatus('已有素材包任务在运行，请查看实时日志', 'error');
          A.toast('已有素材包任务在运行，正在跳转实时日志…');
          setTimeout(function () { window.location.href = '/logs'; }, 900);
        } else {
          setStatus('生成失败：' + err.message, 'error');
          A.toast('生成失败：' + err.message, 'error');
        }
      } finally {
        if (runBtn) runBtn.disabled = false;
      }
    });
  }

  loadPacks();
  loadSocial();
})();
