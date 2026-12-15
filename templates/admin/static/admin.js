/* ==========================================================================
   LexiPress Admin · admin.js（公共层）
   API 客户端、Toast、任务轮询、SSE 订阅、通用工具。
   ========================================================================== */
(function () {
  'use strict';

  var A = (window.ADMIN = window.ADMIN || {});
  A.page = A.page || 'dashboard';

  /* ----------------------------------------------------------------------
     API 客户端
     ---------------------------------------------------------------------- */
  async function api(path, options) {
    var opts = Object.assign({ headers: {} }, options || {});
    var rawBody = !!opts.rawBody;
    delete opts.rawBody;
    if (opts.body && typeof opts.body !== 'string' && !rawBody) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(opts.body);
    }
    var res = await fetch(path, opts);
    var payload = null;
    try {
      payload = await res.json();
    } catch (e) {
      payload = { ok: false, message: 'HTTP ' + res.status };
    }
    if (!res.ok) {
      var msg = (payload && (payload.detail || payload.message)) || 'HTTP ' + res.status;
      var err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      err.status = res.status;
      err.payload = payload;
      throw err;
    }
    return payload;
  }
  A.api = api;

  var bookmark = document.querySelector('[data-role="clipper-bookmark"]');
  if (bookmark) {
    var clipFunction = function () {
      var target = document.querySelector('article') || document.querySelector('main') || document.body;
      var message = document.createElement('div');
      message.style.cssText = 'position:fixed;right:20px;top:20px;z-index:2147483647;padding:18px;background:#FAF8F5;color:#1C1B19;border:1px solid #aaa;border-radius:8px;font:14px/1.6 sans-serif;max-width:360px;box-shadow:0 4px 20px #0002';
      message.textContent = '正在剪藏至 LexiPress…'; document.body.appendChild(message);
      var controller = new AbortController(); var timer = setTimeout(function () { controller.abort(); }, __CLIP_TIMEOUT__);
      fetch('http://127.0.0.1:8088/api/articles/clip', { method: 'POST', headers: { 'Content-Type': 'application/json' }, signal: controller.signal,
        body: JSON.stringify(Object.assign({ url: location.href, title: document.title, html: target.outerHTML, text: target.innerText, source_name: location.hostname }, JSON.parse('__CLIP_EXTRA__')))
      }).then(function (r) { return r.json().then(function (d) { if (!r.ok || !d.ok) throw new Error(d.detail || d.message || '剪藏失败'); return d; }); }).then(function (d) {
        message.textContent = '✓ 已剪藏至 LexiPress（' + d.data.word_count + ' 词）' + (d.data.creator_url ? ' · 素材包已生成，请到后台 /creator 查看' : '');
      }).catch(function (e) { message.textContent = '剪藏失败：' + e.message + '。请确认后台已启动并允许访问本地网络。'; }).finally(function () { clearTimeout(timer); setTimeout(function () { message.remove(); }, 9000); });
    };
    var oneStopBox = document.querySelector('[data-role="clipper-onestop"]');
    var oneStop = !!(oneStopBox && oneStopBox.checked);
    var extra = oneStop
      ? { auto_parse: true, auto_creator_pack: true, card_template: 'apple-minimal', audio_mode: 'both' }
      : {};
    var functionText = clipFunction.toString()
      .replace('__CLIP_EXTRA__', JSON.stringify(extra))
      .replace('__CLIP_TIMEOUT__', oneStop ? '600000' : '15000');
    var script = 'javascript:(' + functionText + ')()';
    function rebuildClipperScript() {
      var enabled = !!(oneStopBox && oneStopBox.checked);
      var flags = enabled
        ? { auto_parse: true, auto_creator_pack: true, card_template: 'apple-minimal', audio_mode: 'both' }
        : {};
      script = 'javascript:(' + clipFunction.toString()
        .replace('__CLIP_EXTRA__', JSON.stringify(flags))
        .replace('__CLIP_TIMEOUT__', enabled ? '600000' : '15000') + ')()';
      bookmark.href = script;
    }
    bookmark.href = script;
    if (oneStopBox) oneStopBox.addEventListener('change', rebuildClipperScript);
    document.querySelector('[data-action="copy-clipper"]').addEventListener('click', async function () {
      rebuildClipperScript();
      try { await navigator.clipboard.writeText(script); toast('已复制，请粘贴为书签网址'); }
      catch (e) { var input = document.querySelector('[data-role="clipper-script"]'); input.hidden = false; input.value = script; input.select(); toast('请复制下方书签脚本'); }
    });
  }


  /* ----------------------------------------------------------------------
     Toast
     ---------------------------------------------------------------------- */
  var toastTimer = null;
  function toast(message, kind) {
    var el = document.querySelector('[data-role="toast"]');
    if (!el) return;
    el.textContent = message;
    el.className = 'toast is-visible' + (kind === 'error' ? ' is-error' : kind === 'ok' ? ' is-ok' : '');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () {
      el.className = 'toast';
    }, 3200);
  }
  A.toast = toast;

  /** Phase 4：等待后台命名任务结束（轮询 /api/tasks，超时后返回最后状态）。 */
  A.waitTask = async function waitTask(name, timeoutMs) {
    var deadline = Date.now() + (timeoutMs || 180000);
    while (Date.now() < deadline) {
      await new Promise(function (resolve) { setTimeout(resolve, 1200); });
      try {
        var res = await api('/api/tasks');
        var state = ((res.data || {})[name]) || {};
        if (state.status === 'done' || state.status === 'error' || state.status === 'idle') return state;
      } catch (e) { /* 轮询暂不可用时继续重试 */ }
    }
    return { status: 'timeout' };
  };

  /* ----------------------------------------------------------------------
     工具
     ---------------------------------------------------------------------- */
  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }
  A.el = el;

  function escapeHtml(value) {
    return String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }
  A.escapeHtml = escapeHtml;

  function scoreClass(score) {
    var s = Number(score) || 0;
    if (s >= 8) return 'badge--score-high';
    if (s >= 6) return 'badge--score-mid';
    return 'badge--score-low';
  }
  A.scoreClass = scoreClass;

  function fmtTime(iso) {
    if (!iso) return '—';
    return String(iso).replace('T', ' ').slice(0, 16);
  }
  A.fmtTime = fmtTime;

  /* ----------------------------------------------------------------------
     任务状态轮询（全局）
     ---------------------------------------------------------------------- */
  var TASK_LABELS = { publish: '发布', crawl: '采集', parse: '解析', build: '构建', tts: '语音', media: '图片', creator: '素材', social_draft: '存草稿', daily_run: '今日全流程' };

  function updateTaskBadges(states) {
    var running = [];
    Object.keys(states || {}).forEach(function (name) {
      if (states[name] && states[name].status === 'running') {
        running.push(TASK_LABELS[name] || name);
      }
    });

    var badge = document.querySelector('[data-role="global-task-badge"]');
    if (badge) {
      badge.hidden = running.length === 0;
      var text = badge.querySelector('[data-role="global-task-text"]');
      if (text) text.textContent = running.join(' / ') + ' 运行中';
    }

    var navDot = document.querySelector('[data-role="nav-running-dot"]');
    if (navDot) navDot.hidden = running.length === 0;

    var banner = document.querySelector('[data-role="run-banner"]');
    if (banner) {
      banner.hidden = running.length === 0;
      var bannerText = banner.querySelector('[data-role="run-banner-text"]');
      if (bannerText && running.length) {
        var name = Object.keys(states).find(function (k) {
          return states[k] && states[k].status === 'running';
        });
        var state = states[name] || {};
        bannerText.textContent =
          (TASK_LABELS[name] || name) +
          ' 运行中 · ' +
          (state.message || '') +
          (state.progress ? ' · ' + Math.round(state.progress) + '%' : '');
      }
    }

    var progressFill = document.querySelector('[data-role="run-progress"]');
    var progressText = document.querySelector('[data-role="run-progress-text"]');
    if (progressFill || progressText) {
      var anyState = null;
      Object.keys(states || {}).some(function (k) {
        if (states[k] && states[k].status === 'running') {
          anyState = states[k];
          return true;
        }
        return false;
      });
      var pct = anyState ? Math.round(anyState.progress || 0) : 0;
      if (progressFill) progressFill.style.width = pct + '%';
      if (progressText) progressText.textContent = pct + '%';
    }
  }
  A.updateTaskBadges = updateTaskBadges;

  var pollTimer = null;
  function startTaskPolling() {
    if (pollTimer) return;
    var tick = async function () {
      try {
        var res = await api('/api/tasks');
        var states = (res && res.data) || {};
        updateTaskBadges(states);
        A.tasks = states;
        document.dispatchEvent(new CustomEvent('admin:tasks', { detail: states }));
      } catch (e) {
        /* 静默：轮询失败不打断用户操作 */
      }
    };
    tick();
    pollTimer = setInterval(tick, 2500);
  }
  A.startTaskPolling = startTaskPolling;

  /* ----------------------------------------------------------------------
     触发采集（全局通用）
     ---------------------------------------------------------------------- */
  async function runCrawl() {
    try {
      await api('/api/crawl/run', { method: 'POST', body: { trigger_type: 'manual' } });
      toast('采集任务已启动，正在实时输出日志…', 'ok');
      startTaskPolling();
      if (A.page !== 'logs') {
        setTimeout(function () {
          window.location.href = '/logs';
        }, 900);
      }
    } catch (e) {
      if (e.status === 409) {
        toast('已有采集任务在运行，正在查看实时日志…');
        setTimeout(function () {
          window.location.href = '/logs';
        }, 900);
      } else {
        toast('启动失败：' + e.message, 'error');
      }
    }
  }
  A.runCrawl = runCrawl;

  /* ----------------------------------------------------------------------
     全局点击分发（供各页面复用）
     ---------------------------------------------------------------------- */
  document.addEventListener('click', function (event) {
    var target = event.target.closest('[data-action]');
    if (!target) return;
    var action = target.getAttribute('data-action');

    if (action === 'run-daily-pipeline') {
      event.preventDefault();
      var dailyBtn = target;
      if (dailyBtn.disabled) return;
      dailyBtn.disabled = true;
      api('/api/daily-run', { method: 'POST', body: { top: 5, audio_mode: 'none', card_template: 'apple-minimal' } })
        .then(function () {
          toast('今日全流程已启动：正在发布 Top 5 篇并精选 1 篇出小红书素材…', 'ok');
          if (typeof startTaskPolling === 'function') startTaskPolling();
        })
        .catch(function (err) {
          toast((err && err.message) || '启动今日全流程失败', 'error');
        })
        .finally(function () {
          setTimeout(function () {
            dailyBtn.disabled = false;
          }, 1200);
        });
      return;
    }

    if (action === 'run-crawl') {
      event.preventDefault();
      var btn = target;
      if (btn.disabled) return;
      btn.disabled = true;
      runCrawl().finally(function () {
        setTimeout(function () {
          btn.disabled = false;
        }, 600);
      });
      return;
    }

    if (action === 'manual-fetch') {
      event.preventDefault();
      var input = document.querySelector('[data-role="manual-url"]');
      var url = input ? input.value.trim() : '';
      if (!url) {
        toast('请先粘贴文章 URL', 'error');
        return;
      }
      target.disabled = true;
      api('/api/articles/manual', { method: 'POST', body: { url: url } })
        .then(function (res) {
          if (res.ok) {
            toast(res.message || '已入库', 'ok');
            if (input) input.value = '';
            setTimeout(function () {
              window.location.href = '/articles';
            }, 900);
          } else {
            toast(res.message || '抓取未成功', 'error');
          }
        })
        .catch(function (e) {
          toast('抓取失败：' + e.message, 'error');
        })
        .finally(function () {
          target.disabled = false;
        });
      return;
    }
    if (action === 'open-output-folder') {
      event.preventDefault();
      openOutputFolder();
      return;
    }
    if (action === 'doctor-refresh' || action === 'doctor-feeds') {
      event.preventDefault();
      var checkFeeds = action === 'doctor-feeds';
      var original = target.textContent;
      target.disabled = true;
      target.textContent = checkFeeds ? '正在联通…' : '正在体检…';
      var url = '/api/system/doctor' + (checkFeeds ? '?check_feeds=true' : '');
      fetch(url)
        .then(function (r) { return r.json(); })
        .then(function (res) {
          if (!res.ok) throw new Error(res.message || '体检失败');
          var counts = res.data.counts || {};
          toast('体检完成：✓' + (counts.pass || 0) + ' ⚠' + (counts.warn || 0) + ' ✗' + (counts.fail || 0), counts.fail ? 'error' : 'ok');
          setTimeout(function () { window.location.reload(); }, 900);
        })
        .catch(function (e) { toast('体检失败：' + e.message, 'error'); })
        .finally(function () {
          target.disabled = false;
          target.textContent = original;
        });
      return;
    }
  });
  // v2.6 Phase 2 · Ollama 状态与 .env 片段（仪表盘按需探测，失败静默）
  var ollamaCard = document.querySelector('[data-role="ollama-card"]');
  if (ollamaCard) {
    var ollamaData = null;
    async function refreshOllama() {
      var status = ollamaCard.querySelector('[data-role="ollama-status"]');
      status.textContent = '检测中…';
      try {
        var res = await api('/api/llm/ollama-models');
        ollamaData = res.data || {};
        status.textContent = ollamaData.running ? '已运行' : '未运行（将自动走规则 + 免密翻译）';
        ollamaCard.querySelector('[data-role="ollama-models"]').textContent = (ollamaData.models || []).slice(0, 5).join(' · ');
        ollamaCard.querySelector('[data-role="ollama-snippet"]').textContent = ollamaData.env_snippet || '';
      } catch (e) {
        status.textContent = '检测失败（不影响其它功能）';
      }
    }
    ollamaCard.querySelector('[data-action="ollama-refresh"]').addEventListener('click', refreshOllama);
    ollamaCard.querySelector('[data-action="ollama-copy"]').addEventListener('click', async function () {
      if (!ollamaData) await refreshOllama();
      try {
        await navigator.clipboard.writeText(ollamaData.env_snippet || '');
        toast('已复制 Ollama .env 配置片段', 'ok');
      } catch (e) {
        toast('复制失败，请手动选取文本框内容', 'error');
      }
    });
    refreshOllama();
  }

  /* ----------------------------------------------------------------------
     v2.7 · 桌面壳模式识别与顶部视图切换胶囊
     - 命中 ?desktop=1 或存在 window.pywebview（pywebview 注入）时启用；
     - 用 sessionStorage 记住状态，避免站内跳转后切换条闪烁消失。
     ---------------------------------------------------------------------- */
  var DESKTOP_FLAG = 'lexipress_desktop';

  function isDesktopShell() {
    try {
      if (window.pywebview && window.pywebview.api) return true;
      if (sessionStorage.getItem(DESKTOP_FLAG) === '1') return true;
      var params = new URLSearchParams(window.location.search);
      if (params.get('desktop') === '1') return true;
    } catch (e) {
      /* 隐私模式下 sessionStorage 不可用时按浏览器处理 */
    }
    return false;
  }
  A.isDesktopShell = isDesktopShell;

  function revealDesktopSwitcher() {
    var bar = document.querySelector('[data-role="desktop-switch"]');
    if (!bar || !isDesktopShell()) return;
    try {
      sessionStorage.setItem(DESKTOP_FLAG, '1');
    } catch (e) { /* ignore */ }
    bar.hidden = false;
    var path = window.location.pathname;
    var active = 'admin';
    if (path.indexOf('/LexiPress/studio/cards') === 0) active = 'cards';
    else if (path.indexOf('/LexiPress') === 0) active = 'site';
    else if (path.indexOf('/creator') === 0) active = 'creator';
    Array.prototype.forEach.call(bar.querySelectorAll('[data-view]'), function (pill) {
      pill.classList.toggle('is-active', pill.getAttribute('data-view') === active);
    });
  }
  A.revealDesktopSwitcher = revealDesktopSwitcher;

  function initDesktopMode() {
    revealDesktopSwitcher();
    // pywebview 的 bridge 在页面加载后才注入，需要监听就绪事件再补一次
    window.addEventListener('pywebviewready', function () {
      try {
        sessionStorage.setItem(DESKTOP_FLAG, '1');
      } catch (e) { /* ignore */ }
      revealDesktopSwitcher();
    });
  }

  async function openOutputFolder() {
    var bridge = window.pywebview && window.pywebview.api;
    if (bridge && typeof bridge.open_folder === 'function') {
      try {
        var res = await bridge.open_folder('creator_output', '');
        toast((res && res.message) || '已打开素材输出目录', res && res.ok === false ? 'error' : 'ok');
        return;
      } catch (e) {
        toast('打开失败：' + (e && e.message ? e.message : e), 'error');
        return;
      }
    }
    try {
      var payload = await api('/api/system/open-folder', {
        method: 'POST',
        body: { target: 'creator_output', subpath: '' }
      });
      toast(payload.message || '已打开素材输出目录', 'ok');
    } catch (e) {
      toast('打开失败：' + e.message, 'error');
    }
  }
  A.openOutputFolder = openOutputFolder;

  /* ----------------------------------------------------------------------
     v3.1 · 「打开数据目录」：安装模式下直达 %LOCALAPPDATA%\LexiPress
     （.env / 数据库 / 素材包 / 日志都在这里），浏览器模式走白名单 API。
     ---------------------------------------------------------------------- */
  async function openDataFolder(subpath) {
    var sub = subpath || '';
    var bridge = window.pywebview && window.pywebview.api;
    if (bridge && typeof bridge.open_folder === 'function') {
      try {
        var res = await bridge.open_folder('user_data', sub);
        toast((res && res.message) || '已打开数据目录', res && res.ok === false ? 'error' : 'ok');
        return res;
      } catch (e) {
        toast('打开失败：' + (e && e.message ? e.message : e), 'error');
        return null;
      }
    }
    try {
      var payload = await api('/api/system/open-folder', {
        method: 'POST',
        body: { target: 'user_data', subpath: sub }
      });
      toast(payload.message || '已打开数据目录', 'ok');
      return payload;
    } catch (e) {
      toast('打开失败：' + e.message, 'error');
      return null;
    }
  }
  A.openDataFolder = openDataFolder;

  document.addEventListener('click', function (event) {
    var btn = event.target.closest('[data-role="open-data-folder"]');
    if (!btn) return;
    event.preventDefault();
    openDataFolder('');
  });

  async function checkUpdatesQuietly() {
    var badge = document.querySelector('[data-role="update-badge"]');
    if (!badge) return;
    try {
      var res = await api('/api/system/update-check');
      var info = res && res.data;
      if (info && info.update_available && info.latest_version) {
        badge.textContent = '⬆ v' + info.latest_version;
        badge.href = info.release_url || 'https://github.com/ruy9527/LexiPress/releases';
        badge.hidden = false;
      }
    } catch (_e) {
      /* 只读检测失败静默忽略 */
    }
  }

  function boot() {
    startTaskPolling();
    initDesktopMode();
    checkUpdatesQuietly();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
