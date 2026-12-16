/* ==========================================================================
   LexiPress Admin · settings.js（v3.2）
   系统设置 / 术语表 / 整库备份恢复。安全红线：密钥只显示脱敏掩码。
   ========================================================================== */
(function () {
  'use strict';

  var A = (window.ADMIN = window.ADMIN || {});
  var api = A.api;
  if (typeof api !== 'function') return;
  if (!document.querySelector('[data-role="glossary-rows"]')) return;

  function esc(value) {
    return A.escapeHtml ? A.escapeHtml(String(value == null ? '' : value)) : String(value || '');
  }
  function status(text, kind) {
    var el = document.querySelector('[data-role="settings-status"]');
    if (!el) return;
    el.textContent = text || '';
    el.style.color = kind === 'error' ? 'var(--error)' : kind === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }
  function systemResult(text) {
    var el = document.querySelector('[data-role="system-result"]');
    if (el) el.textContent = text || '';
  }

  var payloadCache = { sections: {}, llm_api_key: '', clear_llm_key: false, webhook_url: '', clear_webhook_url: false };

  function setByPath(obj, path, value) {
    var parts = path.split('.');
    var node = obj;
    for (var i = 0; i < parts.length - 1; i += 1) {
      if (!node[parts[i]] || typeof node[parts[i]] !== 'object') node[parts[i]] = {};
      node = node[parts[i]];
    }
    node[parts[parts.length - 1]] = value;
  }
  function getByPath(obj, path) {
    var node = obj;
    var parts = path.split('.');
    for (var i = 0; i < parts.length; i += 1) {
      if (!node || typeof node !== 'object') return undefined;
      node = node[parts[i]];
    }
    return node;
  }

  function fillSelect(selector, values, labels) {
    var select = document.querySelector(selector);
    if (!select) return;
    select.replaceChildren();
    values.forEach(function (v, i) {
      var option = document.createElement('option');
      option.value = v;
      option.textContent = labels ? labels[i] : v;
      select.appendChild(option);
    });
  }

  async function loadSettings() {
    try {
      var res = await api('/api/settings');
      payloadCache.sections = res.data.sections || {};
      var runtime = document.querySelector('[data-role="runtime-label"]');
      if (runtime) runtime.textContent = (res.data.runtime_mode || 'source') + ' · ' + (res.data.user_data_root || '');
      var keyState = document.querySelector('[data-role="llm-key-state"]');
      if (keyState) {
        keyState.textContent = res.data.llm_api_key_set
          ? '已配置：' + (res.data.llm_api_key_masked || '***') + '（留空表示保持不变）'
          : '尚未配置密钥';
      }
      var voiceRes = res.data.tts_voices || [];
      fillSelect('[data-role="tts-voice"]', voiceRes.map(function (v) { return v.id; }), voiceRes.map(function (v) { return v.label; }));
      fillSelect('[data-role="card-theme"]', res.data.card_themes || []);
      fillSelect('[data-role="overflow-mode"]', res.data.overflow_modes || [], ['auto · 拆上/下篇', 'compact · 压缩装页', 'none · 不处理']);
      fillSelect('[data-role="webhook-provider"]', res.data.webhook_providers || ['generic', 'feishu', 'dingtalk', 'wecom', 'telegram']);
      var profiles = res.data.parsing_profiles || [
        { id: 'editorial', label: '外刊深度精读（默认）' },
        { id: 'ielts_toefl', label: '雅思 / 托福学术备考' },
        { id: 'kaoyan', label: '考研英语精读' },
        { id: 'briefing', label: '科技与商业快读简报' }
      ];
      fillSelect('[data-role="parsing-profile"]', profiles.map(function (p) { return p.id; }), profiles.map(function (p) { return p.label; }));
      var whState = document.querySelector('[data-role="webhook-state"]');
      if (whState) {
        whState.textContent = res.data.webhook_url_set
          ? '已配置：' + (res.data.webhook_url_masked || '***') + '（留空表示保持不变）'
          : '尚未配置 Webhook URL';
      }
      var podcastEl = document.querySelector('[data-role="podcast-feed-url"]');
      if (podcastEl) podcastEl.value = res.data.podcast_feed_url || '';

      document.querySelectorAll('[data-setting]').forEach(function (input) {
        var value = getByPath(payloadCache.sections, input.dataset.setting);
        if (input.type === 'checkbox') input.checked = !!value;
        else if (value !== undefined && value !== null) input.value = String(value);
      });
      // 品牌段若文件里尚无该配置，使用后端给出的默认值
      var brand = res.data.brand_defaults || {};
      ['brand_name', 'brand_subtitle', 'footer_note'].forEach(function (key) {
        var input = document.querySelector('[data-setting="creator_brand.' + key + '"]');
        if (input && !input.value) input.value = brand[key] || '';
      });
      status('设置已读取', 'ok');
    } catch (e) { status(e.message, 'error'); }
  }

  document.querySelectorAll('[data-setting]').forEach(function (input) {
    var event = input.type === 'checkbox' ? 'change' : 'input';
    input.addEventListener(event, function () {
      var value = input.type === 'checkbox' ? input.checked : input.value;
      setByPath(payloadCache.sections, input.dataset.setting, value);
    });
  });

  var keyInput = document.querySelector('[data-role="llm-key"]');
  if (keyInput) keyInput.addEventListener('input', function () { payloadCache.llm_api_key = keyInput.value; });
  var whInput = document.querySelector('[data-role="webhook-url"]');
  if (whInput) whInput.addEventListener('input', function () { payloadCache.webhook_url = whInput.value; });

  async function loadSchedulerStatus() {
    var badge = document.querySelector('[data-role="scheduler-badge"]');
    if (!badge) return;
    try {
      var res = await api('/api/scheduler');
      var d = res.data || {};
      badge.textContent = !d.supported ? '非 Windows' : (d.installed ? ('已启用 · 下次 ' + (d.next_run || '待定')) : '未注册定时任务');
    } catch (_e) { badge.textContent = '状态读取失败'; }
  }

  document.querySelector('[data-action="scheduler-install"]') && document.querySelector('[data-action="scheduler-install"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="autopilot-result"]');
    this.disabled = true;
    try {
      var ap = (payloadCache.sections && payloadCache.sections.autopilot) || {};
      var res = await api('/api/scheduler/install', {
        method: 'POST',
        body: {
          time: String(ap.time || '08:00'),
          top: Number(ap.top || 5),
          push: !!ap.push,
        }
      });
      if (out) out.textContent = '✓ ' + (res.message || '定时任务已更新');
      await loadSchedulerStatus();
    } catch (e) { if (out) out.textContent = '✗ ' + e.message; }
    finally { this.disabled = false; }
  });

  document.querySelector('[data-action="scheduler-remove"]') && document.querySelector('[data-action="scheduler-remove"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="autopilot-result"]');
    this.disabled = true;
    try {
      var res = await api('/api/scheduler', { method: 'DELETE' });
      if (out) out.textContent = '✓ ' + (res.message || '已移除');
      await loadSchedulerStatus();
    } catch (e) { if (out) out.textContent = '✗ ' + e.message; }
    finally { this.disabled = false; }
  });

  document.querySelector('[data-action="notify-test"]') && document.querySelector('[data-action="notify-test"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="autopilot-result"]');
    this.disabled = true;
    try {
      var ap = (payloadCache.sections && payloadCache.sections.autopilot) || {};
      var res = await api('/api/notifications/test', {
        method: 'POST',
        body: {
          channel: 'webhook',
          provider: String(ap.webhook_provider || 'generic'),
          webhook_url: payloadCache.webhook_url || '__UNCHANGED__',
        }
      });
      if (out) out.textContent = (res.data && res.data.ok ? '✓ ' : '✗ ') + (res.message || '');
    } catch (e) { if (out) out.textContent = '✗ ' + e.message; }
    finally { this.disabled = false; }
  });

  document.querySelector('[data-action="copy-podcast-url"]') && document.querySelector('[data-action="copy-podcast-url"]').addEventListener('click', async function () {
    var input = document.querySelector('[data-role="podcast-feed-url"]');
    if (!input || !input.value) return;
    try {
      await navigator.clipboard.writeText(input.value);
      var out = document.querySelector('[data-role="autopilot-result"]');
      if (out) out.textContent = '✓ 播客 RSS 链接已复制到剪贴板';
    } catch (_e) { input.select(); }
  });

  loadSchedulerStatus();

  document.querySelector('[data-action="settings-save"]') && document.querySelector('[data-action="settings-save"]').addEventListener('click', async function () {
    this.disabled = true;
    try {
      var res = await api('/api/settings', { method: 'PUT', body: payloadCache });
      status(res.message, 'ok');
      await loadSettings();
      if (keyInput) { keyInput.value = ''; payloadCache.llm_api_key = ''; }
    } catch (e) { status(e.message, 'error'); }
    finally { this.disabled = false; }
  });

  document.querySelector('[data-action="test-llm"]') && document.querySelector('[data-action="test-llm"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="test-result"]');
    this.disabled = true; if (out) out.textContent = '探测中…';
    try {
      var res = await api('/api/settings/test-llm', { method: 'POST', body: { api_key: payloadCache.llm_api_key || '__UNCHANGED__' } });
      if (out) out.textContent = (res.data.ok ? '✓ ' : '✗ ') + res.data.message + ' · ' + res.data.latency_ms + 'ms';
    } catch (e) { if (out) out.textContent = e.message; }
    finally { this.disabled = false; }
  });

  /* ---------------- 术语表 ---------------- */
  var glossary = { version: 1, exact_terms: {}, post_zh_fixes: {} };
  function renderGlossary() {
    var tbody = document.querySelector('[data-role="glossary-rows"]');
    if (!tbody) return;
    tbody.replaceChildren();
    var rows = [];
    Object.keys(glossary.exact_terms || {}).forEach(function (k) { rows.push(['exact_terms', k, glossary.exact_terms[k]]); });
    Object.keys(glossary.post_zh_fixes || {}).forEach(function (k) { rows.push(['post_zh_fixes', k, glossary.post_zh_fixes[k]]); });
    if (!rows.length) {
      var empty = document.createElement('tr'); empty.innerHTML = '<td colspan="3" class="empty">暂无用户词条，可点击「新增词条」。</td>';
      tbody.appendChild(empty); return;
    }
    rows.forEach(function (row) {
      var tr = document.createElement('tr');
      var cellKey = document.createElement('td'); var keyInput = document.createElement('input');
      keyInput.className = 'input'; keyInput.value = row[1];
      keyInput.addEventListener('change', function () {
        delete glossary[row[0]][row[1]]; glossary[row[0]][keyInput.value] = row[2];
      });
      cellKey.appendChild(keyInput);
      var cellVal = document.createElement('td'); var valInput = document.createElement('input');
      valInput.className = 'input'; valInput.value = row[2];
      valInput.addEventListener('change', function () { glossary[row[0]][row[1]] = valInput.value; });
      cellVal.appendChild(valInput);
      var cellOp = document.createElement('td'); var del = document.createElement('button');
      del.type = 'button'; del.className = 'btn btn--xs'; del.textContent = '删除';
      del.addEventListener('click', function () { delete glossary[row[0]][row[1]]; renderGlossary(); });
      cellOp.appendChild(del);
      tr.append(cellKey, cellVal, cellOp); tbody.appendChild(tr);
    });
  }
  async function loadGlossary() {
    try {
      var res = await api('/api/glossary');
      glossary = { version: res.data.version || 1, exact_terms: res.data.exact_terms || {}, post_zh_fixes: res.data.post_zh_fixes || {} };
      renderGlossary();
    } catch (e) { status(e.message, 'error'); }
  }
  document.querySelector('[data-action="glossary-add"]') && document.querySelector('[data-action="glossary-add"]').addEventListener('click', function () {
    var key = window.prompt('英文原词 / 误译词：');
    if (!key) return;
    var value = window.prompt('正确译法 / 替换文本：');
    if (!value) return;
    glossary.post_zh_fixes[key] = value;
    renderGlossary();
    api('/api/glossary', { method: 'PUT', body: glossary }).then(function () { status('术语表已保存', 'ok'); }).catch(function (e) { status(e.message, 'error'); });
  });
  document.addEventListener('click', function (e) {
    var btn = e.target && e.target.closest && e.target.closest('[data-action="glossary-save"]');
    if (!btn) return;
    api('/api/glossary', { method: 'PUT', body: glossary }).then(function (res) { status(res.message, 'ok'); }).catch(function (err) { status(err.message, 'error'); });
  });

  /* ---------------- 备份 / 恢复 ---------------- */
  document.querySelector('[data-action="backup-create"]') && document.querySelector('[data-action="backup-create"]').addEventListener('click', async function () {
    this.disabled = true; systemResult('正在生成备份…');
    try {
      var res = await api('/api/system/backup', { method: 'POST', body: {} });
      systemResult('✓ 备份完成：' + res.data.path + '（' + res.data.file_count + ' 个文件，密钥未入包）');
    } catch (e) { systemResult('✗ ' + e.message); }
    finally { this.disabled = false; }
  });
  document.querySelector('[data-action="restore"]') && document.querySelector('[data-action="restore"]').addEventListener('click', async function () {
    var input = document.querySelector('[data-role="restore-file"]');
    var file = input && input.files && input.files[0];
    if (!file) { systemResult('请先选择 .zip 备份文件'); return; }
    if (!window.confirm('恢复将覆盖当前配置与数据（会自动留存恢复前快照），确认继续？')) return;
    this.disabled = true; systemResult('正在校验并恢复…');
    try {
      var form = new FormData(); form.append('file', file);
      var res = await api('/api/system/restore', { method: 'POST', body: form, rawBody: true });
      systemResult('✓ 已恢复 ' + res.data.restored_count + ' 个文件；回滚快照：' + res.data.pre_restore_path);
      await loadSettings();
    } catch (e) { systemResult('✗ ' + e.message); }
    finally { this.disabled = false; }
  });

  async function loadWeeklySchedulerStatus() {
    var badge = document.querySelector('[data-role="weekly-scheduler-badge"]');
    if (!badge) return;
    try {
      var res = await api('/api/scheduler/weekly');
      var d = res.data || {};
      badge.textContent = !d.supported ? '非 Windows' : (d.installed ? ('已启用 · 下次 ' + (d.next_run || '待定')) : '未注册周刊任务');
    } catch (e) { badge.textContent = '状态读取失败'; }
  }
  document.querySelector('[data-action="weekly-scheduler-install"]') && document.querySelector('[data-action="weekly-scheduler-install"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="weekly-autopilot-result"]');
    this.disabled = true;
    try {
      var ap = (payloadCache.sections && payloadCache.sections.autopilot) || {};
      var res = await api('/api/scheduler/weekly', {
        method: 'PUT',
        body: {
          weekly_enabled: true,
          weekly_day: ap.weekly_day || 'SUN',
          weekly_time: ap.weekly_time || '20:00',
          weekly_top: Number(ap.weekly_top || 6),
          weekly_days: Number(ap.weekly_days || 7)
        }
      });
      if (out) out.textContent = '✓ ' + (res.message || '周刊定时任务已注册');
      await loadWeeklySchedulerStatus();
    } catch (e) { if (out) out.textContent = '✗ ' + e.message; }
    finally { this.disabled = false; }
  });
  document.querySelector('[data-action="weekly-scheduler-remove"]') && document.querySelector('[data-action="weekly-scheduler-remove"]').addEventListener('click', async function () {
    var out = document.querySelector('[data-role="weekly-autopilot-result"]');
    this.disabled = true;
    try {
      var res = await api('/api/scheduler/weekly', { method: 'DELETE' });
      if (out) out.textContent = '✓ ' + (res.message || '周刊定时任务已移除');
      await loadWeeklySchedulerStatus();
    } catch (e) { if (out) out.textContent = '✗ ' + e.message; }
    finally { this.disabled = false; }
  });

  loadSettings();
  loadGlossary();
  loadWeeklySchedulerStatus();
})();
