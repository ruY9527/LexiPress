/* ==========================================================================
   LexiPress Admin · env-config.js（v2.7 可视化 .env 配置）
   读取脱敏配置 → 渲染引擎状态 → 保存白名单键 → 一键填入本机 Ollama。
   红线：前端永不持有明文密钥，输入框留空即表示「保持原值不变」。
   ========================================================================== */
(function () {
  'use strict';

  var A = (window.ADMIN = window.ADMIN || {});
  var api = A.api;
  if (typeof api !== 'function') return;

  var card = document.querySelector('[data-role="env-config-card"]');
  if (!card) return;

  var el = function (role) { return card.querySelector('[data-role="' + role + '"]'); };
  var engineEl = el('env-engine');
  var keyStateEl = el('env-key-state');
  var deeplStateEl = el('env-deepl-state');
  var baseInput = el('env-base-url');
  var modelInput = el('env-model');
  var hostInput = el('env-host');
  var portInput = el('env-port');
  var llmKeyInput = el('env-llm-key');
  var deeplKeyInput = el('env-deepl-key');
  var saveBtn = el('env-save');
  var ollamaBtn = el('env-ollama');
  var noteEl = el('env-note');
  var lastPayload = null;

  function setNote(text, kind) {
    if (!noteEl) return;
    noteEl.textContent = text || '';
    noteEl.style.color =
      kind === 'error' ? 'var(--error)' : kind === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }

  function describeSecret(bucket) {
    if (!bucket || !bucket.configured) return '未配置';
    return (bucket.masked || '已配置') + ' · ' + (bucket.length || 0) + ' 字符';
  }

  function renderEngine(data) {
    if (!engineEl) return;
    var values = data.values || {};
    var hasLlm = values.LLM_API_KEY && values.LLM_API_KEY.configured;
    var ollama = data.ollama || {};
    var parts = [];
    if (hasLlm) {
      parts.push('<span class="badge badge--published">云端 LLM 已配置</span>');
    } else {
      parts.push('<span class="badge badge--fetched">云端 LLM 未配置</span>');
    }
    if (ollama.running) {
      parts.push(
        '<span class="badge badge--published">本机 Ollama 运行中</span>' +
          '<span class="mono" style="font-size:0.68rem;color:var(--text-muted);">' +
          A.escapeHtml((ollama.models || []).slice(0, 4).join(' · ') || '暂无模型') +
          '</span>'
      );
    } else {
      parts.push('<span class="badge">本机 Ollama 未运行</span>');
    }
    if (!hasLlm) {
      parts.push('<span class="badge badge--fetched">免密多引擎回退可用</span>');
    }
    engineEl.innerHTML = parts.join(' ');
  }

  function fillForm(data) {
    var values = data.values || {};
    if (baseInput) baseInput.value = values.LLM_BASE_URL || '';
    if (modelInput) modelInput.value = values.LLM_MODEL || '';
    if (hostInput) hostInput.value = values.ADMIN_HOST || '';
    if (portInput) portInput.value = values.ADMIN_PORT || '';
    if (llmKeyInput) llmKeyInput.value = '';
    if (deeplKeyInput) deeplKeyInput.value = '';
    if (keyStateEl) {
      keyStateEl.textContent =
        'LLM_API_KEY：' + describeSecret(values.LLM_API_KEY) + '（留空表示保持不变）';
    }
    if (deeplStateEl) {
      deeplStateEl.textContent =
        'DEEPL_API_KEY：' + describeSecret(values.DEEPL_API_KEY) + '（留空表示保持不变）';
    }
  }

  async function load() {
    try {
      var res = await api('/api/system/env-config');
      lastPayload = res.data || {};
      renderEngine(lastPayload);
      fillForm(lastPayload);
      setNote(lastPayload.env_exists ? '已读取 .env 配置' : '尚未创建 .env，保存后自动生成');
    } catch (err) {
      setNote('读取配置失败：' + err.message, 'error');
    }
  }

  function collect() {
    var payload = {};
    if (baseInput && baseInput.value.trim() !== '') payload.LLM_BASE_URL = baseInput.value.trim();
    if (modelInput && modelInput.value.trim() !== '') payload.LLM_MODEL = modelInput.value.trim();
    if (hostInput && hostInput.value.trim() !== '') payload.ADMIN_HOST = hostInput.value.trim();
    if (portInput && String(portInput.value).trim() !== '') payload.ADMIN_PORT = String(portInput.value).trim();
    if (llmKeyInput && llmKeyInput.value.trim() !== '') payload.LLM_API_KEY = llmKeyInput.value.trim();
    if (deeplKeyInput && deeplKeyInput.value.trim() !== '') payload.DEEPL_API_KEY = deeplKeyInput.value.trim();
    return payload;
  }

  async function save(payload, okMessage) {
    if (saveBtn) saveBtn.disabled = true;
    setNote('正在保存…');
    try {
      var res = await api('/api/system/env-config', { method: 'PUT', body: payload });
      lastPayload = { values: (res.data && res.data.values) || {}, env_exists: true, ollama: (lastPayload || {}).ollama || {} };
      renderEngine(lastPayload);
      fillForm(lastPayload);
      setNote(okMessage || res.message || '已保存，下一次解析立即生效', 'ok');
      A.toast(okMessage || '配置已保存', 'ok');
      return true;
    } catch (err) {
      setNote('保存失败：' + err.message, 'error');
      A.toast('保存失败：' + err.message, 'error');
      return false;
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  }

  if (saveBtn) {
    saveBtn.addEventListener('click', function () {
      var payload = collect();
      if (!Object.keys(payload).length) {
        setNote('没有填写任何新值（密钥留空即保持原值）', 'error');
        return;
      }
      save(payload);
    });
  }

  if (ollamaBtn) {
    ollamaBtn.addEventListener('click', async function () {
      ollamaBtn.disabled = true;
      setNote('正在探测本机 Ollama…');
      try {
        var res = await api('/api/llm/ollama-models');
        var data = res.data || {};
        if (!data.running) {
          setNote('本机 Ollama 未运行，请先执行 `ollama serve` 后重试', 'error');
          return;
        }
        var models = data.models || [];
        if (!models.length) {
          setNote('Ollama 已运行但没有任何模型，请先 `ollama pull qwen2.5:7b`', 'error');
          return;
        }
        if (baseInput) baseInput.value = 'http://127.0.0.1:11434/v1';
        if (modelInput) modelInput.value = models[0];
        await save(
          {
            LLM_BASE_URL: 'http://127.0.0.1:11434/v1',
            LLM_MODEL: models[0],
            LLM_API_KEY: 'ollama'
          },
          '已填入 Ollama 本地配置：' + models[0]
        );
      } catch (err) {
        setNote('探测 Ollama 失败：' + err.message, 'error');
      } finally {
        ollamaBtn.disabled = false;
      }
    });
  }

  var reloadBtn = el('env-reload');
  if (reloadBtn) reloadBtn.addEventListener('click', load);

  load();
})();
