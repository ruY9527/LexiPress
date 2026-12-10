/* ==========================================================================
   LexiPress Admin · creator.js（v2.7 素材工厂）
   触发 /api/creator/run、渲染历史素材包卡片、原生打开目录、复制小红书文案。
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
  var packs = [];

  function setStatus(text, kind) {
    if (!statusEl) return;
    statusEl.textContent = text;
    statusEl.style.color =
      kind === 'error' ? 'var(--error)' : kind === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }

  function readForm() {
    var payload = {
      article_id: '',
      ratio: 'xhs',
      audio_mode: 'both',
      card_template: 'editorial-paper',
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

    ['skip_crawl', 'force', 'fulltext'].forEach(function (name) {
      var box = form.querySelector('[data-field="' + name + '"]');
      if (box) payload[name] = !!box.checked;
    });
    return payload;
  }

  /* ----------------------------------------------------------------
     原生打开目录：桌面壳内优先走 pywebview 桥，浏览器内退回后台接口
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
        A.toast('复制失败，请手动打开素材文件夹内的 copywriting/xiaohongshu.md', 'error');
        return false;
      }
    }
  }

  /* ----------------------------------------------------------------
     渲染历史素材包
     ---------------------------------------------------------------- */
  function audioLabel(modes) {
    var map = { bilingual: '双语精讲', en: '纯英原声' };
    if (!modes || !modes.length) return [];
    return modes.map(function (m) {
      return '<span class="pack-tag">' + A.escapeHtml(map[m] || m) + '</span>';
    });
  }

  function renderPacks(list) {
    packs = list || [];
    if (countEl) countEl.textContent = packs.length + ' 个素材包';
    if (!packs.length) {
      grid.innerHTML =
        '<div class="empty"><strong>还没有生成过素材包</strong>' +
        '点击上方「✨ 一键生成今日素材包」即可产出小红书卡片、双语播客与文案。</div>';
      return;
    }
    grid.innerHTML = packs
      .map(function (pack, index) {
        var tags = audioLabel(pack.audio_modes).join('');
        var warn =
          pack.warnings && pack.warnings.length
            ? '<div class="pack-warn">⚠ ' +
              A.escapeHtml(pack.warnings.slice(0, 2).join('；')) +
              (pack.warnings.length > 2 ? ' 等 ' + pack.warnings.length + ' 条' : '') +
              '</div>'
            : '';
        return (
          '<article class="pack-card" data-pack-index="' + index + '">' +
          '<header class="pack-card__head">' +
          '<span class="pack-card__date mono">' + A.escapeHtml(pack.date || '—') + '</span>' +
          '<span class="badge">' + (pack.card_count || 0) + ' 张卡片</span>' +
          '</header>' +
          '<h3 class="pack-card__title" title="' + A.escapeHtml(pack.title || '') + '">' +
          A.escapeHtml(pack.title || pack.pack_name) +
          '</h3>' +
          '<div class="pack-card__meta">' +
          A.escapeHtml(pack.source || '—') +
          ' · ' + (pack.duration_sec ? pack.duration_sec + 's' : '未记录耗时') +
          '</div>' +
          '<div class="pack-card__tags">' + tags + '</div>' +
          warn +
          '<div class="pack-card__actions">' +
          '<button class="btn btn--sm" type="button" data-pack-action="open" data-target="creator_output" data-subpath="' +
          A.escapeHtml(pack.pack_name) + '">📂 打开素材文件夹</button>' +
          '<button class="btn btn--sm btn--ghost" type="button" data-pack-action="copy">📋 复制小红书文案</button>' +
          '</div>' +
          '</article>'
        );
      })
      .join('');
  }

  async function loadPacks() {
    try {
      var res = await api('/api/creator/packs');
      renderPacks((res.data && res.data.packs) || []);
    } catch (err) {
      grid.innerHTML =
        '<div class="empty"><strong>读取素材包失败</strong>' + A.escapeHtml(err.message) + '</div>';
    }
  }

  /* ----------------------------------------------------------------
     事件绑定
     ---------------------------------------------------------------- */
  grid.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-pack-action]');
    if (!btn) return;
    var card = btn.closest('[data-pack-index]');
    var index = card ? Number(card.getAttribute('data-pack-index')) : -1;
    var pack = packs[index];
    if (!pack) return;
    if (btn.getAttribute('data-pack-action') === 'open') {
      openFolder('creator_output', pack.pack_name);
      return;
    }
    var body = pack.xhs_body || (pack.xhs_title ? pack.xhs_title : '');
    if (!body) {
      A.toast('该素材包没有小红书文案', 'error');
      return;
    }
    copyText(body, '小红书文案');
  });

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
})();
