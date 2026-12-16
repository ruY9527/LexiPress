/* ==========================================================================
   LexiPress · shadowing.js（v3.4）
   深度精听训练：单段 A-B 循环 + 跟读停顿、盲听遮罩（B）、句级听写逐词 Diff。
   纯静态原生 JS，零后端依赖；同时导出纯函数供 Node 单元测试。
   ========================================================================== */
(function (root) {
  'use strict';

  var LP = (root.LEXIPRESS = root.LEXIPRESS || {});

  function normalizeWord(w) {
    return String(w || '')
      .toLowerCase()
      .replace(/^[^a-z0-9']+|[^a-z0-9']+$/g, '');
  }

  function tokenizeWords(text) {
    return String(text || '')
      .split(/\s+/)
      .map(function (raw) {
        return { raw: raw, norm: normalizeWord(raw) };
      })
      .filter(function (tok) {
        return tok.norm.length > 0;
      });
  }

  /**
   * 词级 LCS 对齐：将用户输入与标准英文句子逐词比对。
   * 返回 { accuracy: 0..100, exactCount, totalExpected, tokens: [{status, word, expected?}] }
   */
  function diffDictationWords(expectedText, actualText) {
    var exp = tokenizeWords(expectedText);
    var act = tokenizeWords(actualText);
    var n = exp.length;
    var m = act.length;
    if (n === 0) {
      return { accuracy: m === 0 ? 100 : 0, exactCount: 0, totalExpected: 0, tokens: [] };
    }

    var dp = [];
    for (var i = 0; i <= n; i += 1) {
      dp[i] = new Array(m + 1).fill(0);
    }
    for (var i2 = n - 1; i2 >= 0; i2 -= 1) {
      for (var j2 = m - 1; j2 >= 0; j2 -= 1) {
        if (exp[i2].norm === act[j2].norm) {
          dp[i2][j2] = 1 + dp[i2 + 1][j2 + 1];
        } else {
          dp[i2][j2] = dp[i2 + 1][j2] >= dp[i2][j2 + 1] ? dp[i2 + 1][j2] : dp[i2][j2 + 1];
        }
      }
    }

    var tokens = [];
    var exact = 0;
    var ei = 0;
    var aj = 0;
    while (ei < n && aj < m) {
      if (exp[ei].norm === act[aj].norm) {
        tokens.push({ status: 'exact', word: exp[ei].raw });
        exact += 1;
        ei += 1;
        aj += 1;
      } else if (dp[ei + 1][aj] >= dp[ei][aj + 1]) {
        tokens.push({ status: 'missing', word: exp[ei].raw });
        ei += 1;
      } else {
        tokens.push({ status: 'extra', word: act[aj].raw });
        aj += 1;
      }
    }
    while (ei < n) {
      tokens.push({ status: 'missing', word: exp[ei].raw });
      ei += 1;
    }
    while (aj < m) {
      tokens.push({ status: 'extra', word: act[aj].raw });
      aj += 1;
    }

    var accuracy = Math.round((exact / n) * 100);
    return {
      accuracy: accuracy,
      exactCount: exact,
      totalExpected: n,
      tokens: tokens
    };
  }

  function findSegmentForTime(segments, currentTime) {
    if (!Array.isArray(segments) || !segments.length) return null;
    for (var i = 0; i < segments.length; i += 1) {
      var seg = segments[i];
      if (currentTime >= Number(seg.start_sec || 0) - 0.05 && currentTime <= Number(seg.end_sec || 0) + 0.05) {
        return seg;
      }
    }
    return segments[0];
  }

  LP.shadowing = {
    diffDictationWords: diffDictationWords,
    findSegmentForTime: findSegmentForTime
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = LP.shadowing;
  }

  if (typeof document === 'undefined') return;

  function boot() {
    var dataEl = document.querySelector('script[data-role="article-data"]');
    var articleData = {};
    if (dataEl) {
      try { articleData = JSON.parse(dataEl.textContent || '{}'); } catch (e) { articleData = {}; }
    }
    var segments = Array.isArray(articleData.audio_segments) ? articleData.audio_segments : [];
    var paragraphs = Array.isArray(articleData.paragraphs) ? articleData.paragraphs : [];
    var audio = document.querySelector('[data-role="podcast-audio"]');
    var bodyEl = document.querySelector('.article-body');

    /* ---------------- 1. 盲听遮罩（B 快捷键） ---------------- */
    var blindBtn = document.querySelector('[data-action="blind-toggle"]');
    var blindOn = false;
    function setBlind(enabled) {
      blindOn = !!enabled;
      if (bodyEl) bodyEl.classList.toggle('is-blind-mode', blindOn);
      if (blindBtn) {
        blindBtn.classList.toggle('is-active', blindOn);
        blindBtn.setAttribute('aria-pressed', String(blindOn));
      }
      if (!blindOn && bodyEl) {
        bodyEl.querySelectorAll('.para.is-revealed').forEach(function (el) { el.classList.remove('is-revealed'); });
      }
    }
    if (blindBtn) {
      blindBtn.addEventListener('click', function () { setBlind(!blindOn); });
    }
    if (bodyEl) {
      bodyEl.addEventListener('click', function (ev) {
        if (!blindOn) return;
        var para = ev.target && ev.target.closest && ev.target.closest('.para');
        if (para) para.classList.toggle('is-revealed');
      });
    }
    document.addEventListener('keydown', function (ev) {
      if (ev.target && /^(INPUT|TEXTAREA|SELECT)$/.test(ev.target.tagName)) return;
      if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
      if (ev.key === 'b' || ev.key === 'B') {
        setBlind(!blindOn);
      }
    });

    /* ---------------- 2. 单段 A-B 循环与跟读停顿 ---------------- */
    var loopBtn = document.querySelector('[data-action="shadow-loop"]');
    var pauseSel = document.querySelector('[data-role="shadow-pause"]');
    var loopOn = false;
    var loopSeg = null;
    var pauseTimer = null;

    function clearPause() {
      if (pauseTimer) { clearTimeout(pauseTimer); pauseTimer = null; }
    }

    if (loopBtn && audio && segments.length) {
      loopBtn.addEventListener('click', function () {
        loopOn = !loopOn;
        clearPause();
        loopBtn.classList.toggle('is-active', loopOn);
        loopBtn.setAttribute('aria-pressed', String(loopOn));
        if (loopOn) {
          loopSeg = findSegmentForTime(segments, audio.currentTime || 0);
          if (LP.toast && loopSeg) LP.toast('🔁 单段跟读循环：第 ' + (Number(loopSeg.para_index || 0) + 1) + ' 段');
        } else {
          loopSeg = null;
        }
      });

      audio.addEventListener('timeupdate', function () {
        if (!loopOn || !loopSeg || pauseTimer) return;
        var endSec = Number(loopSeg.end_sec || 0);
        if (endSec > 0 && audio.currentTime >= endSec - 0.08) {
          var pauseSec = pauseSel ? Number(pauseSel.value || 0) : 0;
          var startSec = Number(loopSeg.start_sec || 0);
          if (pauseSec > 0) {
            audio.pause();
            pauseTimer = setTimeout(function () {
              pauseTimer = null;
              if (!loopOn) return;
              audio.currentTime = startSec;
              audio.play().catch(function () {});
            }, pauseSec * 1000);
          } else {
            audio.currentTime = startSec;
          }
        }
      });

      // 点击某段跳播时，自动把 A-B 循环锁定切换到该段
      document.addEventListener('click', function (ev) {
        if (!loopOn) return;
        var speakBtn = ev.target && ev.target.closest && ev.target.closest('.para-speak');
        if (!speakBtn) return;
        var idx = Number(speakBtn.getAttribute('data-para-index'));
        var found = segments.find(function (s) { return Number(s.para_index) === idx; });
        if (found) {
          clearPause();
          loopSeg = found;
        }
      });
    }

    /* ---------------- 3. 句级听写自测抽屉 ---------------- */
    var dictBtn = document.querySelector('[data-action="open-dictation"]');
    var dictPanel = document.querySelector('[data-role="dictation-panel"]');
    if (dictBtn && dictPanel) {
      var targetIdx = 0;
      var inputEl = dictPanel.querySelector('[data-role="dictation-input"]');
      var resultEl = dictPanel.querySelector('[data-role="dictation-result"]');
      var metaEl = dictPanel.querySelector('[data-role="dictation-meta"]');

      function currentText() {
        var p = paragraphs[targetIdx] || {};
        return String(p.en || '').trim();
      }
      function updateMeta() {
        if (metaEl) metaEl.textContent = '第 ' + (targetIdx + 1) + ' / ' + Math.max(1, paragraphs.length) + ' 段';
      }
      function playTarget() {
        var seg = segments.find(function (s) { return Number(s.para_index) === targetIdx; });
        if (audio && seg) {
          audio.currentTime = Number(seg.start_sec || 0);
          audio.play().catch(function () {});
        } else if (LP.speak) {
          LP.speak(currentText());
        }
      }

      dictBtn.addEventListener('click', function () {
        dictPanel.hidden = !dictPanel.hidden;
        if (!dictPanel.hidden) {
          if (audio && segments.length) {
            var seg = findSegmentForTime(segments, audio.currentTime || 0);
            if (seg) targetIdx = Number(seg.para_index || 0);
          }
          updateMeta();
          if (resultEl) resultEl.innerHTML = '';
        }
      });

      var closeBtn = dictPanel.querySelector('[data-action="dictation-close"]');
      if (closeBtn) closeBtn.addEventListener('click', function () { dictPanel.hidden = true; });
      var playBtn = dictPanel.querySelector('[data-action="dictation-play"]');
      if (playBtn) playBtn.addEventListener('click', playTarget);
      var prevBtn = dictPanel.querySelector('[data-action="dictation-prev"]');
      if (prevBtn) prevBtn.addEventListener('click', function () { targetIdx = Math.max(0, targetIdx - 1); updateMeta(); if (resultEl) resultEl.innerHTML = ''; });
      var nextBtn = dictPanel.querySelector('[data-action="dictation-next"]');
      if (nextBtn) nextBtn.addEventListener('click', function () { targetIdx = Math.min(Math.max(0, paragraphs.length - 1), targetIdx + 1); updateMeta(); if (resultEl) resultEl.innerHTML = ''; });
      var checkBtn = dictPanel.querySelector('[data-action="dictation-check"]');
      if (checkBtn && inputEl && resultEl) {
        checkBtn.addEventListener('click', function () {
          var diff = diffDictationWords(currentText(), inputEl.value || '');
          var frag = document.createDocumentFragment();
          var score = document.createElement('div');
          score.className = 'dictation-score';
          score.textContent = '准确率：' + diff.accuracy + '%（命中 ' + diff.exactCount + ' / ' + diff.totalExpected + ' 词）';
          frag.appendChild(score);
          var line = document.createElement('p');
          line.className = 'dictation-diff';
          diff.tokens.forEach(function (t) {
            var span = document.createElement('span');
            span.className = 'dictation-word dictation-word--' + t.status;
            span.textContent = t.word + ' ';
            line.appendChild(span);
          });
          frag.appendChild(line);
          resultEl.replaceChildren(frag);
        });
      }
    }
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})(typeof window !== 'undefined' ? window : globalThis);
