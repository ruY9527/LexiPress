/* ==========================================================================
   LexiPress Admin · mastery.js（v2.2 AdaptiveMasteryFilter 管理面板）
   ========================================================================== */
(function () {
  'use strict';

  var A = window.ADMIN || {};
  if (A.page !== 'mastery') return;

  var textEl = document.querySelector('[data-role="mastery-text"]');
  var fileEl = document.querySelector('[data-role="mastery-file"]');
  var minEl = document.querySelector('[data-role="mastery-min-srs"]');
  var modeEl = document.querySelector('[data-role="mastery-mode"]');
  var statusEl = document.querySelector('[data-role="mastery-status"]');
  var countEl = document.querySelector('[data-role="mastery-count"]');
  var listEl = document.querySelector('[data-role="mastery-words"]');

  function setStatus(message, tone) {
    if (!statusEl) return;
    statusEl.textContent = message || '';
    statusEl.style.color = tone === 'error' ? 'var(--error)' : tone === 'ok' ? 'var(--ok)' : 'var(--text-muted)';
  }

  function renderWords(words) {
    if (!listEl) return;
    listEl.innerHTML = '';
    if (!words || !words.length) {
      var empty = document.createElement('div');
      empty.className = 'empty';
      empty.style.padding = '18px 0';
      empty.textContent = '熟词表还是空的。';
      listEl.appendChild(empty);
      return;
    }
    words.forEach(function (word) {
      var badge = document.createElement('span');
      badge.className = 'badge';
      badge.textContent = word;
      listEl.appendChild(badge);
    });
  }

  async function reload() {
    try {
      var res = await A.api('/api/mastery/known-words');
      if (countEl) countEl.textContent = res.data.count;
      renderWords(res.data.words);
      setStatus('已载入 ' + res.data.count + ' 个熟词');
    } catch (e) {
      setStatus('载入失败：' + e.message, 'error');
    }
  }

  function readFile(file) {
    return new Promise(function (resolve, reject) {
      var reader = new FileReader();
      reader.onload = function () { resolve(String(reader.result || '')); };
      reader.onerror = function () { reject(new Error('文件读取失败')); };
      reader.readAsText(file, 'utf-8');
    });
  }

  async function save() {
    var text = textEl ? textEl.value : '';
    var mode = modeEl ? modeEl.value : 'merge';
    var minSrs = minEl ? parseInt(minEl.value, 10) || 4 : 4;
    var backup = null;

    if (fileEl && fileEl.files && fileEl.files[0]) {
      try {
        backup = await readFile(fileEl.files[0]);
      } catch (e) {
        setStatus('读取备份失败：' + e.message, 'error');
        return;
      }
    }

    if (!text.trim() && !backup) {
      setStatus('请粘贴词表或选择 VocabAtlas 备份 JSON', 'error');
      return;
    }

    setStatus('正在保存…');
    try {
      var res = await A.api('/api/mastery/known-words', {
        method: 'POST',
        body: { text: text, backup: backup, min_srs_level: minSrs, mode: mode }
      });
      if (countEl) countEl.textContent = res.data.total;
      setStatus(res.message || '已保存', 'ok');
      await reload();
      if (textEl) textEl.value = '';
      if (fileEl) fileEl.value = '';
    } catch (e) {
      setStatus('保存失败：' + e.message, 'error');
    }
  }

  function download() {
    A.api('/api/mastery/known-words').then(function (res) {
      var words = res.data.words || [];
      if (!words.length) {
        A.toast('熟词表为空', 'error');
        return;
      }
      var payload = '# LexiPress known words\n# generated ' + new Date().toISOString() + '\n' + words.join('\n') + '\n';
      var blob = new Blob([payload], { type: 'text/plain;charset=utf-8' });
      var url = URL.createObjectURL(blob);
      var link = document.createElement('a');
      link.href = url;
      link.download = 'known_words.txt';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(url); }, 2000);
      A.toast('已下载 ' + words.length + ' 个熟词', 'ok');
    }).catch(function (e) {
      A.toast('下载失败：' + e.message, 'error');
    });
  }

  document.addEventListener('click', function (event) {
    var target = event.target.closest('[data-action]');
    if (!target) return;
    var action = target.getAttribute('data-action');
    if (action === 'mastery-reload') {
      event.preventDefault();
      reload();
    } else if (action === 'mastery-save') {
      event.preventDefault();
      save();
    } else if (action === 'mastery-download') {
      event.preventDefault();
      download();
    }
  });
})();
