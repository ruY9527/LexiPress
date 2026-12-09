/* ==========================================================================
   LexiPress Admin · publish.js
   构建状态、Git 同步面板、上线开关、重新解析、清单过滤。
   ========================================================================== */
(function () {
  'use strict';

  var A = window.ADMIN || {};
  var api = A.api;
  var toast = A.toast;

  /* ----------------------------------------------------------------------
     构建状态
     ---------------------------------------------------------------------- */
  async function loadSiteStatus() {
    try {
      var res = await api('/api/site/status');
      var d = res.data || {};
      set('[data-role="s-built"]', d.built_at || '—');
      set('[data-role="s-pages"]', d.article_pages != null ? String(d.article_pages) : '—');
      set('[data-role="s-nojekyll"]', d.has_nojekyll ? '✓ 已生成' : '✗ 缺失');
      set('[data-role="s-404"]', d.has_404 ? '✓ 已生成' : '✗ 缺失');
      set('[data-role="s-search"]', d.has_search_index ? '✓ 已生成' : '✗ 缺失');
      set('[data-role="s-size"]', d.size_kb ? d.size_kb + ' KB' : '—');

      var badge = document.querySelector('[data-role="dist-badge"]');
      if (badge) {
        badge.textContent = d.index_exists ? 'dist/ 已就绪' : 'dist/ 未构建';
        badge.className = 'badge ' + (d.index_exists ? 'badge--published' : 'badge--rejected');
      }
    } catch (e) {
      set('[data-role="s-built"]', '读取失败');
    }
  }

  function set(selector, text) {
    var el = document.querySelector(selector);
    if (el) el.textContent = text;
  }

  /* ----------------------------------------------------------------------
     构建
     ---------------------------------------------------------------------- */
  async function buildSite(btn) {
    if (btn) btn.disabled = true;
    try {
      toast('正在构建静态站…');
      var res = await api('/api/site/build', { method: 'POST', body: {} });
      toast(res.message || '构建完成', 'ok');
      await loadSiteStatus();
      if (A.startTaskPolling) A.startTaskPolling();
    } catch (e) {
      if (e.status === 409) toast('已有构建任务在运行', 'error');
      else toast('构建失败：' + e.message, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  document.querySelectorAll('[data-action="build"]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      buildSite(btn);
    });
  });

  /* ----------------------------------------------------------------------
     Git 状态
     ---------------------------------------------------------------------- */
  async function loadGit() {
    var panel = document.querySelector('[data-role="git-panel"]');
    if (!panel) return;
    try {
      var res = await api('/api/git/status');
      var d = res.data || {};
      if (!d.is_repo) {
        panel.innerHTML = '<div class="alert alert--warn">' + A.escapeHtml(d.summary || '当前目录不是 Git 仓库') + '</div>';
        return;
      }

      var html = '';
      html += '<div class="row" style="margin-bottom:12px;">';
      html += '<span class="badge">branch · ' + A.escapeHtml(d.branch || '—') + '</span>';
      html +=
        '<span class="badge ' + (d.has_changes ? 'badge--shortlisted' : 'badge--published') + '">' +
        (d.has_changes ? (d.changed || []).length + ' 项待提交' : '工作区干净') +
        '</span>';
      html += '</div>';

      if (d.has_changes) {
        html += '<div class="preview-body" style="max-height:190px;font-family:var(--font-mono);font-size:0.7rem;background:#1b1d21;color:#c9ccd2;border-color:transparent;">';
        (d.changed || []).slice(0, 40).forEach(function (line) {
          html += '<div style="margin:0 0 2px;font-family:inherit;font-size:inherit;line-height:1.6;color:#c9ccd2;">' + A.escapeHtml(line) + '</div>';
        });
        if ((d.changed || []).length > 40) {
          html += '<div style="color:#7d818a;">… 还有 ' + ((d.changed || []).length - 40) + ' 项</div>';
        }
        html += '</div>';

        html += '<p style="margin:12px 0 6px;font-size:0.74rem;color:var(--text-muted);">一键复制提交命令：</p>';
        html +=
          '<div class="row row--tight"><input class="input input--grow" readonly value="' +
          A.escapeHtml(d.commit_hint || '') +
          '" data-role="commit-hint"><button class="btn btn--sm" data-action="copy-hint">复制</button></div>';
        html +=
          '<p style="margin:10px 0 0;font-size:0.72rem;color:var(--text-muted);line-height:1.7;">' +
          '推送后 <code>.github/workflows/deploy-site.yml</code> 会自动重建并发布，约 30 秒上线。' +
          '</p>';
      } else {
        html += '<p style="margin:0;font-size:0.8rem;color:var(--text-secondary);line-height:1.75;">' +
          '没有待提交的内容。若刚完成解析或构建，可先在上方生成静态站，再提交 <code>data/parsed/</code> 与 <code>data/index.json</code>。</p>';
      }

      panel.innerHTML = html;

      var copyBtn = panel.querySelector('[data-action="copy-hint"]');
      if (copyBtn) {
        copyBtn.addEventListener('click', async function () {
          var input = panel.querySelector('[data-role="commit-hint"]');
          if (!input) return;
          try {
            await navigator.clipboard.writeText(input.value);
            toast('已复制提交命令', 'ok');
          } catch (e) {
            input.select();
            toast('请手动复制（Ctrl+C）');
          }
        });
      }
    } catch (e) {
      panel.innerHTML = '<div class="alert alert--error">读取失败：' + A.escapeHtml(e.message) + '</div>';
    }
  }

  var refreshGit = document.querySelector('[data-action="refresh-git"]');
  if (refreshGit) refreshGit.addEventListener('click', loadGit);

  /* ----------------------------------------------------------------------
     文章清单：漏斗筛选 / 排序 / 计数 / 待构建提醒
     ---------------------------------------------------------------------- */
  var rowsEl = document.querySelector('[data-role="publish-rows"]');
  var activeFilter = 'all';

  function allRows() {
    return rowsEl ? Array.prototype.slice.call(rowsEl.querySelectorAll('tr[data-article-id]')) : [];
  }

  function matchesFilter(tr, filter) {
    if (filter === 'online') return tr.dataset.online === '1';
    if (filter === 'pending') return tr.dataset.online !== '1';
    if (filter === 'rule') return tr.dataset.mode === 'rule';
    if (filter === 'noaudio') return tr.dataset.hasAudio !== '1';
    return true;
  }

  function applyFilters() {
    var q = (document.querySelector('[data-role="publish-search"]') || {}).value || '';
    q = q.trim().toLowerCase();
    allRows().forEach(function (tr) {
      var title = tr.getAttribute('data-title') || '';
      tr.style.display = (!q || title.indexOf(q) >= 0) && matchesFilter(tr, activeFilter) ? '' : 'none';
    });
  }

  function applySort() {
    var sel = document.querySelector('[data-role="publish-sort"]');
    var key = sel ? sel.value : 'parsed';
    if (!rowsEl) return;
    allRows().sort(function (a, b) {
      var va = a.dataset[key + 'At'] || '';
      if (key === 'words') va = String(a.dataset.words || 0).padStart(10, '0');
      var vb = b.dataset[key + 'At'] || '';
      if (key === 'words') vb = String(b.dataset.words || 0).padStart(10, '0');
      return va === vb ? 0 : va > vb ? -1 : 1;
    }).forEach(function (tr) { rowsEl.appendChild(tr); });
  }

  function refreshCounts() {
    var rows = allRows();
    var counts = {
      all: rows.length,
      online: rows.filter(function (tr) { return tr.dataset.online === '1'; }).length,
      pending: rows.filter(function (tr) { return tr.dataset.online !== '1'; }).length,
      rule: rows.filter(function (tr) { return tr.dataset.mode === 'rule'; }).length,
      noaudio: rows.filter(function (tr) { return tr.dataset.hasAudio !== '1'; }).length
    };
    Object.keys(counts).forEach(function (key) {
      var el = document.querySelector('[data-count="' + key + '"]');
      if (el) el.textContent = String(counts[key]);
    });
    var pendingBuild = rows.filter(function (tr) { return tr.dataset.online === '1' && tr.dataset.inDist !== '1'; }).length;
    var alert = document.querySelector('[data-role="rebuild-alert"]');
    var countEl = document.querySelector('[data-role="rebuild-count"]');
    if (countEl) countEl.textContent = String(pendingBuild);
    if (alert) alert.hidden = pendingBuild === 0;
    return counts;
  }

  document.querySelectorAll('[data-filter]').forEach(function (pill) {
    pill.addEventListener('click', function () {
      activeFilter = pill.getAttribute('data-filter');
      document.querySelectorAll('[data-filter]').forEach(function (p) { p.classList.toggle('is-active', p === pill); });
      applyFilters();
    });
  });

  var sortSel = document.querySelector('[data-role="publish-sort"]');
  if (sortSel) sortSel.addEventListener('change', applySort);

  var publishAll = document.querySelector('[data-action="publish-all"]');
  if (publishAll) {
    publishAll.addEventListener('click', async function () {
      var pending = allRows().filter(function (tr) { return tr.dataset.online !== '1'; });
      if (!pending.length) { toast('没有待上线的已解析文章'); return; }
      publishAll.disabled = true;
      var done = 0;
      for (var i = 0; i < pending.length; i++) {
        var tr = pending[i];
        try {
          await api('/api/articles/' + encodeURIComponent(tr.getAttribute('data-article-id')) + '/publish', {
            method: 'POST', body: { online: true }
          });
          tr.dataset.online = '1';
          var label = tr.querySelector('[data-role="online-label"]');
          if (label) label.textContent = '已上线';
          var toggle = tr.querySelector('[data-action="toggle-online"]');
          if (toggle) toggle.classList.add('is-on');
          var buildLabel = tr.querySelector('[data-role="build-label"]');
          if (buildLabel) { buildLabel.textContent = '待构建'; buildLabel.className = 'rebuild-badge is-pending'; tr.dataset.inDist = '0'; }
          done++;
        } catch (e) { toast('上线失败：' + e.message, 'error'); }
      }
      publishAll.disabled = false;
      refreshCounts(); applyFilters();
      toast('已一键上线 ' + done + ' 篇 · 请前往发布中心重新生成静态站使其生效', 'ok');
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
        if (task.status === 'done' && window.confirm(item[3] + '完成。是否立即重建静态站？')) {
          await api('/api/site/build', { method: 'POST', body: {} });
          toast('静态站已重建', 'ok');
        } else {
          toast(res.message || (item[3] + '完成'), 'ok');
        }
        window.location.reload();
      } catch (e) {
        toast(item[3] + '失败：' + e.message, 'error');
        button.disabled = false;
        button.textContent = original;
      }
    });
  });

  refreshCounts();

  var ttsBatch = document.querySelector('[data-action="tts-batch"]');
  if (ttsBatch) {
    ttsBatch.addEventListener('click', async function () {
      var voiceSel = document.querySelector('[data-role="tts-voice"]');
      var voice = voiceSel ? voiceSel.value : '';
      var online = Array.prototype.slice.call(document.querySelectorAll('tr[data-article-id]'))
        .filter(function (tr) { return tr.querySelector('[data-action="toggle-online"]') && tr.querySelector('[data-action="toggle-online"]').classList.contains('is-on'); })
        .map(function (tr) { return tr.getAttribute('data-article-id'); });
      if (!online.length) {
        toast('没有已上线文章可生成语音', 'error');
        return;
      }
      ttsBatch.disabled = true;
      var done = 0;
      var failed = 0;
      for (var i = 0; i < online.length; i++) {
        try {
          toast('合成中 ' + (i + 1) + '/' + online.length + '：' + online[i]);
          var res = await api('/api/articles/' + encodeURIComponent(online[i]) + '/tts', {
            method: 'POST',
            body: { voice: voice }
          });
          if (res.ok) done++;
          else failed++;
        } catch (e) {
          failed++;
        }
      }
      ttsBatch.disabled = false;
      toast('语音合成结束：成功 ' + done + ' 篇' + (failed ? '，失败 ' + failed + ' 篇' : ''), failed ? 'error' : 'ok');
      if (done) setTimeout(function () { window.location.reload(); }, 1200);
    });
  }

  if (rowsEl) {
    rowsEl.querySelectorAll('tr[data-article-id]').forEach(function (tr) {
      var id = tr.getAttribute('data-article-id');

      var toggle = tr.querySelector('[data-action="toggle-online"]');
      if (toggle) {
        toggle.addEventListener('click', async function () {
          var isOn = toggle.classList.contains('is-on');
          toggle.disabled = true;
          try {
            await api('/api/articles/' + encodeURIComponent(id) + '/publish', {
              method: 'POST',
              body: { online: !isOn }
            });
            toggle.classList.toggle('is-on', !isOn);
            tr.dataset.online = isOn ? '0' : '1';
            var label = tr.querySelector('[data-role="online-label"]');
            if (label) label.textContent = isOn ? '未上线' : '已上线';
            if (!isOn) {
              var buildLabel = tr.querySelector('[data-role="build-label"]');
              if (buildLabel) { buildLabel.textContent = '待构建'; buildLabel.className = 'rebuild-badge is-pending'; tr.dataset.inDist = '0'; }
            }
            refreshCounts();
            applyFilters();
            toast(id + (isOn ? ' 已下线' : ' 已上线 · 请重新生成静态站使其生效'), 'ok');
          } catch (e) {
            toast('操作失败：' + e.message, 'error');
          } finally {
            toggle.disabled = false;
          }
        });
      }

      var reparse = tr.querySelector('[data-action="reparse"]');
      if (reparse) {
        reparse.addEventListener('click', async function () {
          reparse.disabled = true;
          try {
            toast('重新解析中…');
            var res = await api('/api/articles/' + encodeURIComponent(id) + '/parse', {
              method: 'POST',
              body: { publish: true }
            });
            toast(res.message || '解析完成', 'ok');
          } catch (e) {
            toast('解析失败：' + e.message, 'error');
          } finally {
            reparse.disabled = false;
          }
        });
      }

      var preview = tr.querySelector('[data-action="open-article"]');
      if (preview) {
        preview.addEventListener('click', function () {
          window.open('/LexiPress/articles/' + encodeURIComponent(id) + '/', '_blank', 'noopener');
        });
      }

      var ttsBtn = tr.querySelector('[data-action="tts-one"]');
      if (ttsBtn) {
        ttsBtn.addEventListener('click', async function () {
          var voiceSel = document.querySelector('[data-role="tts-voice"]');
          var voice = voiceSel ? voiceSel.value : '';
          ttsBtn.disabled = true;
          var original = ttsBtn.textContent;
          ttsBtn.textContent = '…';
          try {
            var res = await api('/api/articles/' + encodeURIComponent(id) + '/tts', {
              method: 'POST',
              body: { voice: voice }
            });
            if (!res.ok) throw new Error(res.message || '语音生成失败');
            toast('语音已生成：' + (res.data.segment_count || 0) + ' 段 / ' + (res.data.duration_sec || 0) + 's', 'ok');
            ttsBtn.textContent = '✓';
          } catch (e) {
            toast('语音生成失败：' + e.message, 'error');
            ttsBtn.textContent = original;
          } finally {
            ttsBtn.disabled = false;
          }
        });
      }
    });

    var search = document.querySelector('[data-role="publish-search"]');
    if (search) {
      search.addEventListener('input', function () {
        var q = search.value.trim().toLowerCase();
        applyFilters();
      });
    }
  }

  /* ----------------------------------------------------------------------
     启动
     ---------------------------------------------------------------------- */
  loadSiteStatus();
  loadGit();
  document.querySelectorAll('[data-action="git-publish"]').forEach(function (button) {
    button.addEventListener('click', async function () {
      var buttons = document.querySelectorAll('[data-action="git-publish"]');
      buttons.forEach(function (b) { b.disabled = true; });
      var output = document.querySelector('[data-role="publish-log"]');
      var result = document.querySelector('[data-role="publish-result"]');
      output.textContent = '正在启动发布…\n'; result.textContent = '';
      var events = new EventSource('/api/logs/stream');
      events.addEventListener('log', function (e) {
        var entry = JSON.parse(e.data);
        if (entry.scope === 'publish' || entry.scope === 'build') { output.textContent += entry.message + '\n'; output.scrollTop = output.scrollHeight; }
      });
      try {
        var res = await api('/api/git/publish', { method: 'POST', body: {
          commit_message: document.querySelector('[data-role="commit-message"]').value,
          push: button.dataset.push === 'true', build_first: true
        } });
        var d = res.data;
        result.textContent = res.message + (d.commit ? ' · Commit ' + d.commit.slice(0, 12) + ' · ' + d.branch : '') + ' · ' + (d.pushed ? '已推送' : '未推送') + ' · 总耗时 ' + d.duration_sec + 's' + (d.push_duration_sec != null ? ' · 推送耗时 ' + d.push_duration_sec + 's' : '');
        toast(d.push_error ? '提交已保存，推送失败，请查看结果' : res.message, d.push_error ? 'error' : 'ok');
        await loadSiteStatus(); await loadGit();
      } catch (e) { result.textContent = e.message; toast(e.message, 'error'); }
      finally { events.close(); buttons.forEach(function (b) { b.disabled = false; }); }
    });
  });
})();
