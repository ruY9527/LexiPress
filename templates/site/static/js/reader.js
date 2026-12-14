/* ==========================================================================
   LexiPress · reader.js
   精读页交互：阅读进度、三模式切换、字号、禅模式、单段译文、Tab、移动端抽屉、
   已读标记、快捷键（1/2/3 · Z · T）。
   ========================================================================== */
(function () {
  'use strict';

  var LP = window.LEXIPRESS = window.LEXIPRESS || {};
  var body = document.querySelector('[data-role="article-body"]');
  if (!body) return;

  var layout = document.querySelector('[data-role="article-layout"]');
  var progress = document.querySelector('[data-role="reading-progress"]');
  var aaPanel = document.querySelector('[data-role="aa-panel"]');
  var articleId = body.getAttribute('data-article-id') || '';

  var MODES = ['en', 'vocab', 'dual'];
  var MODE_LABEL = { en: '纯英', vocab: '生词', dual: '双语' };

  /* ----------------------------------------------------------------------
     阅读偏好持久化
     ---------------------------------------------------------------------- */
  function getPrefs() {
    var prefs = LP.readJSON ? LP.readJSON(LP.KEYS.prefs, null) : null;
    if (!prefs || typeof prefs !== 'object') prefs = {};
    if (MODES.indexOf(prefs.mode) < 0) prefs.mode = 'vocab';
    if (['s', 'm', 'l'].indexOf(prefs.fontSize) < 0) prefs.fontSize = 'm';
    if (typeof prefs.zen !== 'boolean') prefs.zen = false;
    return prefs;
  }

  function savePrefs(patch) {
    var prefs = Object.assign(getPrefs(), patch || {});
    if (LP.writeJSON) LP.writeJSON(LP.KEYS.prefs, prefs);
    return prefs;
  }

  /* ----------------------------------------------------------------------
     阅读模式
     ---------------------------------------------------------------------- */
  function setMode(mode, persist) {
    if (MODES.indexOf(mode) < 0) mode = 'vocab';
    body.classList.remove('reader-mode-en', 'reader-mode-vocab', 'reader-mode-dual');
    body.classList.add('reader-mode-' + mode);

    document.querySelectorAll('.segmented__btn[data-mode]').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-mode') === mode);
    });

    // 双语模式：全部展开；切回纯英/生词模式：统一收起（之后每段仍可点「译」或段落单独切换）
    var openAll = mode === 'dual';
    if (openAll && body.getAttribute('data-has-translation') === '0' && persist !== false && LP.toast) {
      LP.toast('本文为规则模式解析，暂无本地中文译文；配置 LLM_API_KEY 重解析后即可显示双语');
    }
    document.querySelectorAll('.para-block').forEach(function (block) {
      var hasZh = !!block.querySelector('.para-zh');
      var shouldOpen = openAll && hasZh;
      block.classList.toggle('is-zh-open', shouldOpen);
      var btn = block.querySelector('[data-action="toggle-para"]');
      if (btn) btn.setAttribute('aria-expanded', shouldOpen ? 'true' : 'false');
    });

    if (persist !== false) savePrefs({ mode: mode });
    if (typeof LP.vocab === 'object' && LP.vocab.close) LP.vocab.close();
  }
  LP.setMode = setMode;

  /* ----------------------------------------------------------------------
     字号
     ---------------------------------------------------------------------- */
  function setFontSize(size, persist) {
    if (['s', 'm', 'l'].indexOf(size) < 0) size = 'm';
    document.documentElement.setAttribute('data-font', size);
    document.querySelectorAll('.size-btn').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.getAttribute('data-size') === size);
    });
    if (persist !== false) savePrefs({ fontSize: size });
  }

  /* ----------------------------------------------------------------------
     禅模式
     ---------------------------------------------------------------------- */
  function setZen(on, persist) {
    if (!layout) return;
    layout.classList.toggle('is-zen', on);
    var btn = document.querySelector('[data-action="toggle-zen"]');
    if (btn) btn.classList.toggle('is-active', on);
    if (persist !== false) savePrefs({ zen: on });
    if (on) LP.toast('禅模式已开启');
  }

  function toggleZen() {
    setZen(!(layout && layout.classList.contains('is-zen')));
  }

  /* ----------------------------------------------------------------------
     进度条
     ---------------------------------------------------------------------- */
  function updateProgress() {
    if (!progress) return;
    var doc = document.documentElement;
    var scrollTop = window.scrollY || doc.scrollTop || 0;
    var height = doc.scrollHeight - window.innerHeight;
    var pct = height > 0 ? Math.min(100, (scrollTop / height) * 100) : 0;
    progress.style.width = pct.toFixed(2) + '%';
  }

  /* ----------------------------------------------------------------------
     单段译文（支持点右侧「译」按钮 + 直接点击英文段落展开/收起中文）
     ---------------------------------------------------------------------- */
  function bindParaToggles() {
    function toggleBlock(block) {
      if (!block || !block.querySelector('.para-zh')) return;
      block.classList.toggle('is-zh-open');
      var btn = block.querySelector('[data-action="toggle-para"]');
      if (btn) {
        btn.setAttribute(
          'aria-expanded',
          block.classList.contains('is-zh-open') ? 'true' : 'false'
        );
      }
    }

    body.addEventListener('click', function (event) {
      var toggle = event.target.closest('[data-action="toggle-para"]');
      if (toggle) {
        var block = toggle.closest('.para-block');
        if (!block) return;
        event.preventDefault();
        toggleBlock(block);
        return;
      }

      // 直接点击英文段落：非划词拖选、非点生词/角标/按钮时，切换本段中文译文（三模式通用）
      var paraEn = event.target.closest('.para-en');
      if (!paraEn) return;
      if (event.target.closest('.vocab-term, .sent-marker, button, a, input, textarea')) return;
      var sel = window.getSelection ? window.getSelection().toString().trim() : '';
      if (sel.length > 0) return;
      var parentBlock = paraEn.closest('.para-block');
      if (parentBlock && parentBlock.querySelector('.para-zh')) {
        toggleBlock(parentBlock);
      } else if (parentBlock && LP.toast) {
        LP.toast('本段暂无本地中文译文（本文当前为规则模式解析）');
      }
    });
  }

  /* ----------------------------------------------------------------------
     助手栏 Tab（桌面 + 移动端共享逻辑）
     ---------------------------------------------------------------------- */
  function bindTabs(scope) {
    var tabs = scope.querySelectorAll('.aside-tab');
    if (!tabs.length) return;
    tabs.forEach(function (tab) {
      tab.addEventListener('click', function () {
        var target = tab.getAttribute('data-tab');
        tabs.forEach(function (peer) {
          peer.classList.toggle('is-active', peer === tab);
        });

        if (scope.hasAttribute('data-role') && scope.getAttribute('data-role') === 'sheet') {
          // 移动端：把对应面板搬到 sheet body
          renderSheetPanel(target);
        } else {
          scope.querySelectorAll('.aside-panel').forEach(function (panel) {
            panel.classList.toggle('is-active', panel.getAttribute('data-panel') === target);
          });
        }
      });
    });
  }

  /* ----------------------------------------------------------------------
     移动端抽屉
     ---------------------------------------------------------------------- */
  var sheet = document.querySelector('[data-role="sheet"]');
  var sheetBody = document.querySelector('[data-role="sheet-body"]');

  function renderSheetPanel(name) {
    if (!sheetBody) return;
    var aside = document.querySelector('[data-role="study-aside"]');
    sheetBody.innerHTML = '';
    if (!aside) {
      sheetBody.innerHTML = '<p class="empty-hint">本文暂无精读笔记。</p>';
      return;
    }
    var source = aside.querySelector('.aside-panel[data-panel="' + name + '"]');
    if (!source) {
      sheetBody.innerHTML = '<p class="empty-hint">该栏目暂无内容。</p>';
      return;
    }
    var clone = source.cloneNode(true);
    clone.classList.add('is-active');
    // 去掉 id/for 冲突（克隆元素里没有 id，安全）
    sheetBody.appendChild(clone);

    // 重新绑定克隆内的交互
    if (typeof LP.vocab === 'object' && LP.vocab && LP.vocab.rebind) LP.vocab.rebind(sheetBody);
    bindClonedInteractions(sheetBody);
  }

  function bindClonedInteractions(scope) {
    scope.querySelectorAll('[data-action="reveal-spoiler"]').forEach(function (veil) {
      veil.addEventListener('click', function () {
        var spoiler = veil.closest('.spoiler');
        if (spoiler) spoiler.classList.add('is-revealed');
      });
    });

    scope.querySelectorAll('[data-action="speak"]').forEach(function (btn) {
      btn.addEventListener('click', function (event) {
        event.stopPropagation();
        LP.speak(btn.getAttribute('data-term') || '');
      });
    });

    scope.querySelectorAll('[data-action="save-vocab"]').forEach(function (btn) {
      btn.addEventListener('click', async function (event) {
        event.stopPropagation(); if (btn.disabled) return;
        var term = btn.getAttribute('data-term') || ''; if (!term) return;
        var articleData = JSON.parse(document.querySelector('[data-role="article-data"]').textContent);
        var entry = (articleData.vocab || []).find(function (v) { return v.term.toLowerCase() === term.toLowerCase(); }) || {};
        entry = Object.assign({}, entry, { term: term, phonetic: btn.getAttribute('data-phonetic') || '', meaning_zh: btn.getAttribute('data-meaning') || '', articleId: btn.getAttribute('data-article-id') || '', source: btn.getAttribute('data-source') || '' });
        btn.disabled = true;
        try {
          if (LP.vocabAtlas && LP.learningStore && LP.learningStore.ready) {
            if (LP.isSaved(term)) { LP.toast('已收藏，可在 VocabAtlas 管理具体语境'); return; }
            var mark = Array.from(document.querySelectorAll('.vocab-term')).find(function(m){return (m.dataset.term||'').toLowerCase()===term.toLowerCase();});
            await LP.vocabAtlas.saveEntry(entry, mark);
          } else if (LP.isSaved(term)) { LP.removeVocab(term); LP.toast('已移除 · ' + term); }
          else { var result=LP.saveVocab(entry); if(result.committed)await result.committed; LP.toast('已加入生词本 · ' + term); }
        } catch(error) { LP.toast(error.message || '保存失败，请重试'); }
        finally { btn.disabled=false; syncCloneButtons(scope); }
      });
    });

    scope.querySelectorAll('.vocab-card').forEach(function (card) {
      card.addEventListener('click', function (event) {
        if (event.target.closest('button')) return;
        var term = card.getAttribute('data-term') || '';
        closeSheet();
        if (typeof LP.vocab === 'object' && LP.vocab.jumpToTerm) {
          LP.vocab.jumpToTerm(term, null);
        }
      });
    });

    syncCloneButtons(scope);
  }

  function syncCloneButtons(scope) {
    scope.querySelectorAll('[data-action="save-vocab"]').forEach(function (btn) {
      var term = btn.getAttribute('data-term') || '';
      var saved = LP.isSaved(term);
      btn.textContent = saved ? '★ 已收藏' : '☆ 收藏';
    });
  }

  function openSheet() {
    if (!sheet) return;
    var activeTab = document.querySelector('.sheet .aside-tab.is-active');
    renderSheetPanel(activeTab ? activeTab.getAttribute('data-tab') : 'overview');
    sheet.classList.add('is-open');
    var overlay = document.querySelector('[data-role="overlay"][data-target="sheet"]');
    if (overlay) {
      overlay.hidden = false;
      overlay.classList.add('is-open');
    }
    document.body.classList.add('is-locked');
  }

  function closeSheet() {
    if (!sheet) return;
    sheet.classList.remove('is-open');
    var overlay = document.querySelector('[data-role="overlay"][data-target="sheet"]');
    if (overlay) {
      overlay.hidden = true;
      overlay.classList.remove('is-open');
    }
    if (!document.querySelector('.drawer.is-open') && !document.querySelector('.palette.is-open')) {
      document.body.classList.remove('is-locked');
    }
  }

  window.lexipressCloseSheet = closeSheet;
  LP.openSheet = openSheet;
  LP.closeSheet = closeSheet;

  /* ----------------------------------------------------------------------
     已读标记
     ---------------------------------------------------------------------- */
  function initMarkRead() {
    var btn = document.querySelector('[data-action="mark-read"]');
    if (!btn) return;
    var label = btn.querySelector('[data-role="mark-read-label"]');

    function sync() {
      var done = LP.isRead(articleId);
      btn.classList.toggle('is-done', done);
      if (label) label.textContent = done ? '已标记为已读' : '标记为已读';
    }

    btn.addEventListener('click', function () {
      if (LP.isRead(articleId)) {
        LP.toast('这篇文章已经在你的已读清单里');
        return;
      }
      var stats = LP.markRead(articleId);
      sync();
      if (LP.updateBadges) LP.updateBadges();
      LP.toast('已读打卡 · 连续 ' + (stats.streakDays || 1) + ' 天');
    });

    sync();
  }

  /* ----------------------------------------------------------------------
     盲读保护罩
     ---------------------------------------------------------------------- */
  function bindSpoiler() {
    document.querySelectorAll('[data-action="reveal-spoiler"]').forEach(function (veil) {
      function reveal() {
        var spoiler = veil.closest('.spoiler');
        if (spoiler) spoiler.classList.add('is-revealed');
      }
      veil.addEventListener('click', reveal);
      veil.addEventListener('keydown', function (event) {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          reveal();
        }
      });
    });
  }

  /* ----------------------------------------------------------------------
     Aa 面板
     ---------------------------------------------------------------------- */
  function bindAaPanel() {
    var toggle = document.querySelector('[data-action="toggle-aa"]');
    if (toggle && aaPanel) {
      toggle.addEventListener('click', function (event) {
        event.stopPropagation();
        aaPanel.classList.toggle('is-open');
      });
      document.addEventListener('click', function (event) {
        if (!aaPanel.classList.contains('is-open')) return;
        if (aaPanel.contains(event.target) || event.target.closest('[data-action="toggle-aa"]')) return;
        aaPanel.classList.remove('is-open');
      });
    }

    document.querySelectorAll('.size-btn').forEach(function (btn) {
      btn.addEventListener('click', function (event) {
        event.stopPropagation();
        setFontSize(btn.getAttribute('data-size'));
      });
    });
  }

  /* ----------------------------------------------------------------------
     播客级神经语音播放器（v2.2 NeuralPodcastTTS）
     - 真实 MP3：±10s / 倍速 / 拖动进度 / timeupdate 驱动段落高亮 / 点段跳播 / MediaSession
     - 无 MP3：无缝回退 ReadAlongController（Web Speech API 逐段伴读）
     ---------------------------------------------------------------------- */
  function readArticleAudio() {
    var node = document.querySelector('[data-role="article-data"]');
    if (!node) return {};
    try {
      var data = JSON.parse(node.textContent || '{}');
      return data && typeof data === 'object' ? data : {};
    } catch (error) {
      return {};
    }
  }

  function formatClock(seconds) {
    var total = Math.max(0, Math.floor(Number(seconds) || 0));
    var m = Math.floor(total / 60);
    var s = total % 60;
    return m + ':' + (s < 10 ? '0' + s : String(s));
  }

  function formatRate(rate) {
    var value = Number(rate) || 1;
    return (Math.round(value * 100) / 100).toFixed(2).replace(/0$/, '') + '×';
  }

  class PodcastPlayer {
    constructor() {
      this.bar = document.querySelector('[data-role="podcast-bar"]');
      this.audio = document.querySelector('[data-role="podcast-audio"]');
      if (!this.bar || !this.audio) {
        this.available = false;
        return;
      }
      var data = readArticleAudio();
      this.segments = Array.isArray(data.audio_segments) ? data.audio_segments : [];
      this.available = Boolean(this.audio.getAttribute('src'));
      this.blocks = Array.from(body.querySelectorAll('.para-block'));
      // v3.2 · 与规范一致的倍速档位：0.75× / 1.0× / 1.25× / 1.5×（默认 1.0×）
      this.speeds = [0.75, 1.0, 1.25, 1.5];
      this.speedIndex = 1;
      this.activePara = -1;
      this.follow = true;
      if (!this.available) return;
      this.bind();
    }

    t(key) {
      return this.bar.querySelector('[data-role="' + key + '"]');
    }

    bind() {
      var self = this;
      var toggle = this.bar.querySelector('[data-podcast="toggle"]');
      var iconPlay = this.t('podcast-icon-play');
      var iconPause = this.t('podcast-icon-pause');
      var seek = this.t('podcast-seek');
      var current = this.t('podcast-current');
      var total = this.t('podcast-total');
      var speedBtn = this.t('podcast-speed');
      var followBox = this.t('podcast-follow');

      function paintToggle(playing) {
        if (iconPlay) iconPlay.hidden = playing;
        if (iconPause) iconPause.hidden = !playing;
        if (toggle) toggle.setAttribute('aria-label', playing ? '暂停' : '播放');
      }

      this.bar.addEventListener('click', function (event) {
        var btn = event.target.closest('[data-podcast]');
        if (!btn) return;
        var action = btn.getAttribute('data-podcast');
        if (action === 'toggle') {
          if (self.audio.paused) self.audio.play().catch(function () { LP.toast('音频暂不可播放，请检查网络或文件'); });
          else self.audio.pause();
        }
        if (action === 'rewind') self.audio.currentTime = Math.max(0, self.audio.currentTime - 10);
        if (action === 'forward') self.audio.currentTime = Math.min(self.duration(), self.audio.currentTime + 10);
        if (action === 'speed') {
          self.speedIndex = (self.speedIndex + 1) % self.speeds.length;
          self.audio.playbackRate = self.speeds[self.speedIndex];
          if (speedBtn) {
            speedBtn.textContent = formatRate(self.speeds[self.speedIndex]);
            speedBtn.setAttribute('aria-label', '播放速度 ' + formatRate(self.speeds[self.speedIndex]));
          }
        }
      });

      this.audio.addEventListener('play', function () { paintToggle(true); self.stopSpeech(); });
      this.audio.addEventListener('pause', function () { paintToggle(false); });
      this.audio.addEventListener('ended', function () {
        paintToggle(false);
        self.activePara = -1;
        self.blocks.forEach(function (b) { b.classList.remove('is-speaking'); });
      });

      this.audio.addEventListener('loadedmetadata', function () {
        if (total && isFinite(self.duration())) total.textContent = formatClock(self.duration());
      });

      this.audio.addEventListener('timeupdate', function () {
        var dur = self.duration();
        if (seek && dur > 0) seek.value = String(Math.round((self.audio.currentTime / dur) * 1000));
        if (current) current.textContent = formatClock(self.audio.currentTime);
        self.highlight(self.audio.currentTime);
      });

      if (seek) {
        seek.addEventListener('input', function () {
          var dur = self.duration();
          if (dur > 0) self.audio.currentTime = (Number(seek.value) / 1000) * dur;
        });
      }

      if (followBox) {
        followBox.addEventListener('change', function () { self.follow = followBox.checked; });
      }

      // 点段跳播
      document.addEventListener('click', function (event) {
        var target = event.target.closest('[data-action="podcast-seek-para"]');
        if (target) {
          event.preventDefault();
          self.seekPara(Number(target.getAttribute('data-para-index')));
          return;
        }
        var block = event.target.closest('.para-block');
        // 关闭自动滚动跟随不影响手动点段跳播；有 MP3 时只走真实音轨。
        if (block && event.target.closest('[data-action="listen-para"]')) {
          event.preventDefault();
          self.seekPara(Number(block.getAttribute('data-para-index')));
        }
      });

      if (speedBtn) {
        speedBtn.textContent = formatRate(this.speeds[this.speedIndex]);
        speedBtn.setAttribute('aria-label', '播放速度 ' + formatRate(this.speeds[this.speedIndex]));
      }
      this.registerMediaSession();
      paintToggle(false);
    }

    duration() {
      if (isFinite(this.audio.duration) && this.audio.duration) return this.audio.duration;
      var data = readArticleAudio();
      return Number(data.audio_duration_sec) || 0;
    }

    stopSpeech() {
      if (LP.readAlong && LP.readAlong.active) LP.readAlong.stop();
      if ('speechSynthesis' in window) speechSynthesis.cancel();
    }

    segmentFor(seconds) {
      for (var i = 0; i < this.segments.length; i++) {
        var seg = this.segments[i];
        if (seconds >= Number(seg.start_sec) && seconds < Number(seg.end_sec)) return seg;
      }
      return null;
    }

    blockForPara(paraIndex) {
      return this.blocks.find(function (block) {
        return Number(block.getAttribute('data-para-index')) === Number(paraIndex);
      }) || null;
    }

    highlight(seconds) {
      var seg = this.segmentFor(seconds);
      var paraIndex = seg ? Number(seg.para_index) : -1;
      if (paraIndex === this.activePara) return;
      this.activePara = paraIndex;
      this.blocks.forEach(function (block) {
        block.classList.toggle('is-speaking', Number(block.getAttribute('data-para-index')) === paraIndex);
      });
      var block = this.blockForPara(paraIndex);
      if (block && this.follow && this.audio && !this.audio.paused && block.scrollIntoView) {
        block.scrollIntoView({ behavior: 'smooth', block: 'center' });
      }
    }

    seekPara(paraIndex) {
      if (!this.available) return;
      this.stopSpeech(); // 防止 Web Speech 残留朗读与 MP3 重叠
      var seg = this.segments.find(function (item) { return Number(item.para_index) === Number(paraIndex); });
      if (!seg) { LP.toast('该段没有独立音轨'); return; }
      this.audio.currentTime = Number(seg.start_sec) || 0;
      var self = this;
      this.audio.play().catch(function () { LP.toast('音频暂不可播放，请检查网络或文件'); });
      this.highlight(Number(seg.start_sec) || 0);
      void self;
    }

    registerMediaSession() {
      if (!('mediaSession' in navigator) || !window.MediaMetadata) return;
      var data = readArticleAudio();
      try {
        navigator.mediaSession.metadata = new MediaMetadata({
          title: data.title || document.title,
          artist: data.source || 'LexiPress',
          album: 'LexiPress · Neural Audio',
        });
        var self = this;
        navigator.mediaSession.setActionHandler('play', function () { self.audio.play(); });
        navigator.mediaSession.setActionHandler('pause', function () { self.audio.pause(); });
        navigator.mediaSession.setActionHandler('seekbackward', function (details) {
          self.audio.currentTime = Math.max(0, self.audio.currentTime - (details.seekOffset || 10));
        });
        navigator.mediaSession.setActionHandler('seekforward', function (details) {
          self.audio.currentTime = Math.min(self.duration(), self.audio.currentTime + (details.seekOffset || 10));
        });
        navigator.mediaSession.setActionHandler('seekto', function (details) {
          if (typeof details.seekTime === 'number') self.audio.currentTime = details.seekTime;
        });
      } catch (error) { /* 部分移动端浏览器不支持自定义 action */ }
    }
  }

  LP.PodcastPlayer = PodcastPlayer;

  /* ----------------------------------------------------------------------
     v3.2 · 段落小喇叭：仅当存在段落时间戳映射时显示，无时间戳平滑降级
     ---------------------------------------------------------------------- */
  function syncParaSpeakIcons() {
    document.querySelectorAll('.para-speak').forEach(function (btn) { btn.remove(); });
    var podcast = LP.podcast;
    if (!podcast || !podcast.available || !Array.isArray(podcast.segments) || !podcast.segments.length) return;
    var timed = {};
    podcast.segments.forEach(function (seg) {
      if (Number.isFinite(Number(seg.para_index)) && isFinite(Number(seg.start_sec))) {
        timed[Number(seg.para_index)] = true;
      }
    });
    Array.from(body.querySelectorAll('.para-block')).forEach(function (block) {
      if (!timed[Number(block.getAttribute('data-para-index'))]) return;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'para-speak';
      btn.setAttribute('data-action', 'podcast-seek-para');
      btn.setAttribute('data-para-index', block.getAttribute('data-para-index') || '');
      btn.setAttribute('aria-label', '跳到本段音频');
      btn.title = '跳到本段音频';
      btn.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9v6h3l5 4V5L7 9H4z"></path><path d="M16.5 8.5a5 5 0 0 1 0 7"></path></svg>';
      block.insertBefore(btn, block.firstChild);
    });
  }

  /* ----------------------------------------------------------------------
     v3.2 · 双击 / 划词即查浮卡
     - 优先读当前文章内嵌词表（零网络，静态站离线可用）
     - 未命中且处于本地预览环境时请求 /api/mastery/lookup?word=...
     - 纯静态环境给出 Cambridge / Bing 外链兜底
     - 内置「加入生词本」「标为已掌握」，联动 IndexedDB 与页面高亮
     ---------------------------------------------------------------------- */
  function initWordBubble() {
    var data = readArticleAudio();
    var vocabMap = {};
    (data.vocab || []).forEach(function (v) {
      if (!v || !v.term) return;
      vocabMap[String(v.term).trim().toLowerCase()] = v;
      if (v.surface) vocabMap[String(v.surface).trim().toLowerCase()] = v;
    });

    var masteredKey = 'lexipress_mastered_words';
    var mastered = {};
    (LP.readJSON ? LP.readJSON(masteredKey, []) : []).forEach(function (word) {
      mastered[String(word).trim().toLowerCase()] = true;
    });

    var bubble = document.createElement('div');
    bubble.className = 'word-bubble';
    bubble.setAttribute('data-role', 'word-bubble');
    bubble.setAttribute('role', 'dialog');
    bubble.setAttribute('aria-label', '即时查词');
    bubble.hidden = true;
    bubble.innerHTML =
      '<div class="word-bubble__head">' +
        '<span class="word-bubble__term" data-role="wb-term"></span>' +
        '<span class="word-bubble__pos" data-role="wb-pos" hidden></span>' +
        '<button type="button" class="word-bubble__close" data-wb="close" aria-label="关闭">×</button>' +
      '</div>' +
      '<p class="word-bubble__phonetic" data-role="wb-phonetic" hidden></p>' +
      '<p class="word-bubble__meaning" data-role="wb-meaning"></p>' +
      '<p class="word-bubble__context" data-role="wb-context" hidden></p>' +
      '<p class="word-bubble__hint" data-role="wb-hint" hidden></p>' +
      '<div class="word-bubble__links" data-role="wb-links" hidden>' +
        '<a data-role="wb-cambridge" target="_blank" rel="noopener noreferrer">Cambridge ↗</a>' +
        '<a data-role="wb-bing" target="_blank" rel="noopener noreferrer">Bing 词典 ↗</a>' +
      '</div>' +
      '<div class="word-bubble__foot">' +
        '<button type="button" class="word-bubble__speak" data-wb="speak" aria-label="朗读该词" title="朗读">🔊</button>' +
        '<button type="button" data-wb="save">☆ 加入生词本</button>' +
        '<button type="button" data-wb="mastered">✓ 标为已掌握</button>' +
      '</div>';
    document.body.appendChild(bubble);

    function ref(name) { return bubble.querySelector('[data-role="wb-' + name + '"]'); }
    var refs = {
      term: ref('term'), pos: ref('pos'), phonetic: ref('phonetic'), meaning: ref('meaning'),
      context: ref('context'), hint: ref('hint'), links: ref('links'),
      cambridge: ref('cambridge'), bing: ref('bing')
    };
    var state = { entry: null, rect: null, seq: 0, controller: null };

    function isLocalPreview() {
      var host = (location.hostname || '').toLowerCase();
      return host === 'localhost' || host === '127.0.0.1' || host === '::1' || location.protocol === 'file:';
    }

    function positionFor(rect) {
      if (!rect) return;
      var width = bubble.offsetWidth;
      var height = bubble.offsetHeight;
      var gap = 12;
      var left = rect.left + rect.width / 2 - width / 2;
      left = Math.max(12, Math.min(left, window.innerWidth - width - 12));
      var top = rect.top - height - gap;
      if (top < 12) top = rect.bottom + gap;
      if (top + height > window.innerHeight - 12) top = window.innerHeight - height - 12;
      bubble.style.left = Math.round(Math.max(12, left)) + 'px';
      bubble.style.top = Math.round(Math.max(12, top)) + 'px';
    }

    function syncButtons() {
      if (!state.entry) return;
      var term = String(state.entry.term || '');
      var key = term.trim().toLowerCase();
      var saveBtn = bubble.querySelector('[data-wb="save"]');
      var masteredBtn = bubble.querySelector('[data-wb="mastered"]');
      var saved = typeof LP.isSaved === 'function' && LP.isSaved(term);
      saveBtn.textContent = saved ? '★ 已在生词本' : '☆ 加入生词本';
      saveBtn.disabled = saved;
      var done = !!mastered[key];
      masteredBtn.textContent = done ? '✓ 已掌握' : '✓ 标为已掌握';
      masteredBtn.disabled = done;
      Array.from(body.querySelectorAll('.vocab-term')).forEach(function (mark) {
        if (String(mark.getAttribute('data-term') || '').trim().toLowerCase() === key) {
          mark.classList.toggle('is-mastered', done);
        }
      });
    }

    function render(entry, rect) {
      state.entry = entry;
      state.rect = rect;
      refs.term.textContent = entry.term || '';
      refs.pos.textContent = entry.pos || '';
      refs.pos.hidden = !entry.pos;
      refs.phonetic.textContent = entry.phonetic || '';
      refs.phonetic.hidden = !entry.phonetic;
      refs.meaning.textContent = entry.meaning_zh || '本地词表暂无释义，可点下方外链查词。';
      refs.hint.hidden = true;
      refs.links.hidden = true;
      refs.context.textContent = entry.context_en || '';
      refs.context.hidden = !entry.context_en;
      var encoded = encodeURIComponent(String(entry.term || '').toLowerCase());
      refs.cambridge.href = 'https://dictionary.cambridge.org/dictionary/english/' + encoded;
      refs.bing.href = 'https://www.bing.com/search?q=' + encoded + '+definition';
      bubble.hidden = false;
      document.body.classList.add('has-word-bubble');
      positionFor(rect);
      syncButtons();
    }

    function close() {
      if (bubble.hidden) return;
      bubble.hidden = true;
      document.body.classList.remove('has-word-bubble');
      if (state.controller) state.controller.abort();
      state.controller = null;
      state.entry = null;
    }

    function showFallbackHint() {
      if (!state.entry || state.entry.fromVocab) return;
      refs.hint.textContent = isLocalPreview()
        ? '本地词库暂无释义，可点外链查词或自行添加笔记。'
        : '离线静态站暂无法联网查词，可点外链查询。';
      refs.hint.hidden = false;
      refs.links.hidden = false;
      positionFor(state.rect);
    }

    function lookupLocal(word, seq) {
      if (!isLocalPreview()) { showFallbackHint(); return; }
      var controller = new AbortController();
      state.controller = controller;
      var timer = setTimeout(function () { controller.abort(); }, 4000);
      fetch('/api/mastery/lookup?word=' + encodeURIComponent(word), {
        signal: controller.signal, credentials: 'same-origin'
      }).then(function (response) {
        return response.ok ? response.json() : null;
      }).then(function (payload) {
        clearTimeout(timer);
        if (seq !== state.seq || !state.entry) return;
        var info = (payload && payload.data) || {};
        if (info.phonetic) {
          state.entry.phonetic = info.phonetic;
          refs.phonetic.textContent = info.phonetic;
          refs.phonetic.hidden = false;
        }
        if (info.meaning_zh) {
          state.entry.meaning_zh = info.meaning_zh;
          refs.meaning.textContent = info.meaning_zh;
          refs.hint.hidden = true;
          refs.links.hidden = true;
        } else {
          showFallbackHint();
        }
        if (info.effective || info.pinned) {
          mastered[word] = true;
          if (LP.writeJSON) LP.writeJSON(masteredKey, Object.keys(mastered));
          syncButtons();
        }
        positionFor(state.rect);
      }).catch(function () {
        clearTimeout(timer);
        if (seq !== state.seq) return;
        showFallbackHint();
      });
    }

    function open(word, rect, paraEn) {
      var key = String(word || '').trim().toLowerCase();
      if (!/^[a-z][a-z'’-]{1,31}$/.test(key)) return false;
      state.seq += 1;
      var seq = state.seq;
      if (state.controller) state.controller.abort();
      var vocab = vocabMap[key] || null;
      var context = paraEn ? String(paraEn.textContent || '').replace(/§\d+/g, '').trim() : '';
      var sentence = context;
      if (context) {
        var parts = context.match(/[^.!?]+[.!?]*/g) || [];
        var escaped = key.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
        var pattern = new RegExp('\\b' + escaped + '\\b', 'i');
        sentence = (parts.find(function (piece) { return pattern.test(piece); }) || context).trim();
      }
      var entry = vocab
        ? Object.assign({}, vocab, { term: vocab.term || word, context_en: vocab.context_en || sentence })
        : { term: String(word).trim(), context_en: sentence };
      entry.fromVocab = !!vocab;
      render(entry, rect);
      if (!vocab) lookupLocal(key, seq);
      return true;
    }

    function readSelection() {
      var selection = window.getSelection ? window.getSelection() : null;
      if (!selection || selection.isCollapsed || !selection.rangeCount) return null;
      var text = String(selection.toString() || '').trim();
      if (!/^[A-Za-z][A-Za-z'’-]{1,31}$/.test(text)) return null;
      var range = selection.getRangeAt(0);
      var node = range.commonAncestorContainer;
      if (node && node.nodeType === 3) node = node.parentElement;
      if (!node || typeof node.closest !== 'function') return null;
      if (node.closest('.vocab-term, button, a')) return null;
      var paraEn = node.closest('.para-en');
      if (!paraEn || !body.contains(paraEn)) return null;
      return { word: text, rect: range.getBoundingClientRect(), para: paraEn };
    }

    body.addEventListener('mouseup', function (event) {
      if (event.target.closest('.vocab-term, button, a')) return;
      setTimeout(function () {
        var picked = readSelection();
        if (picked) open(picked.word, picked.rect, picked.para);
      }, 0);
    });

    // 捕获阶段拦截双击，避免与逐段伴读的 dblclick 冲突。
    body.addEventListener('dblclick', function (event) {
      if (event.target.closest('.vocab-term, button, a')) return;
      var picked = readSelection();
      if (picked && open(picked.word, picked.rect, picked.para)) {
        event.preventDefault();
        event.stopPropagation();
      }
    }, true);

    document.addEventListener('mousedown', function (event) {
      if (bubble.hidden || bubble.contains(event.target)) return;
      close();
    });

    document.addEventListener('keydown', function (event) {
      if (event.key === 'Escape' && !bubble.hidden) close();
    });

    window.addEventListener('scroll', function () {
      if (!bubble.hidden) close();
    }, { passive: true });

    bubble.addEventListener('click', async function (event) {
      var btn = event.target.closest('[data-wb]');
      if (!btn || !state.entry) return;
      var action = btn.getAttribute('data-wb');
      if (action === 'close') { close(); return; }
      var term = String(state.entry.term || '');
      if (!term) return;
      if (action === 'speak') { LP.speak(term); return; }

      if (action === 'save') {
        if (typeof LP.isSaved === 'function' && LP.isSaved(term)) { LP.toast('已在生词本'); return; }
        var entry = Object.assign({}, state.entry);
        delete entry.fromVocab;
        entry.articleId = articleId;
        entry.source = data.title || '';
        btn.disabled = true;
        try {
          if (LP.vocabAtlas && LP.learningStore && LP.learningStore.ready) {
            await LP.vocabAtlas.saveEntry(entry, null);
          } else {
            var result = LP.saveVocab(entry);
            if (result && result.committed) await result.committed;
          }
          LP.toast('已加入生词本 · ' + term);
        } catch (error) {
          LP.toast((error && error.message) || '保存失败，请重试');
        } finally {
          btn.disabled = false;
          syncButtons();
        }
        return;
      }

      if (action === 'mastered') {
        var key = term.trim().toLowerCase();
        if (mastered[key]) { LP.toast('已标记为掌握'); return; }
        btn.disabled = true;
        try {
          if (isLocalPreview()) {
            var response = await fetch('/api/mastery/known-words', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              credentials: 'same-origin',
              body: JSON.stringify({ words: [term], mode: 'merge' })
            });
            if (!response.ok) throw new Error('本地熟词表写入失败');
          }
          var masteredEntry = Object.assign({}, state.entry, { srs_level: 4 });
          delete masteredEntry.fromVocab;
          var saved = LP.saveVocab(masteredEntry);
          if (saved && saved.committed) await saved.committed;
          mastered[key] = true;
          if (LP.writeJSON) LP.writeJSON(masteredKey, Object.keys(mastered));
          LP.toast('已标为掌握 · ' + term);
        } catch (error) {
          LP.toast((error && error.message) || '标记失败，请重试');
        } finally {
          btn.disabled = false;
          syncButtons();
        }
      }
    });

    LP.wordBubble = {
      close: close,
      isOpen: function () { return !bubble.hidden; },
      openFor: function (word) { return open(word, { left: 24, top: 120, width: 0, bottom: 160, right: 24 }, null); }
    };
  }

  /* ----------------------------------------------------------------------
     快捷键
     ---------------------------------------------------------------------- */
  function bindShortcuts() {
    document.addEventListener('keydown', function (event) {
      var tag = (event.target.tagName || '').toLowerCase();
      if (tag === 'input' || tag === 'textarea' || event.target.isContentEditable) return;
      if (event.metaKey || event.ctrlKey || event.altKey) return;

      if (event.key === '1') {
        setMode('en');
        LP.toast('纯英沉浸');
      } else if (event.key === '2') {
        setMode('vocab');
        LP.toast('生词高亮');
      } else if (event.key === '3') {
        setMode('dual');
        LP.toast('双语对照');
      } else if (event.key === 'z' || event.key === 'Z') {
        toggleZen();
      } else if (event.key === 't' || event.key === 'T') {
        if (typeof LP.cycleTheme === 'function') LP.cycleTheme();
      }
    });
  }

  /* ----------------------------------------------------------------------
     启动
     ---------------------------------------------------------------------- */
  function boot() {
    var prefs = getPrefs();
    setMode(prefs.mode, false);
    setFontSize(prefs.fontSize, false);
    if (prefs.zen) setZen(true, false);

    // Aa 面板中的主题色块高亮
    document.querySelectorAll('.theme-dot').forEach(function (dot) {
      dot.classList.toggle(
        'is-active',
        dot.getAttribute('data-theme-value') === (LP.currentTheme ? LP.currentTheme() : 'paper')
      );
    });

    bindParaToggles();
    bindTabs(document.querySelector('[data-role="study-aside"]') || document);
    bindTabs(sheet || document);
    bindSpoiler();
    bindAaPanel();
    // v3.2 浮卡须在 ReadAlongController 注册 dblclick 之前完成捕获监听。
    initWordBubble();
    LP.podcast = new PodcastPlayer();
    syncParaSpeakIcons();
    initMarkRead();
    bindShortcuts();
    initSentenceLinker();
    initClozeQuiz();
    LP.readAlong = new ReadAlongController();

    var fab = document.querySelector('[data-action="open-sheet"]');
    if (fab) fab.addEventListener('click', openSheet);
    var sheetClose = document.querySelector('[data-action="close-sheet"]');
    if (sheetClose) sheetClose.addEventListener('click', closeSheet);

    var zenBtn = document.querySelector('[data-action="toggle-zen"]');
    if (zenBtn) zenBtn.addEventListener('click', toggleZen);

    document.querySelectorAll('.segmented__btn[data-mode]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        setMode(btn.getAttribute('data-mode'));
      });
    });

    // 首次进入文章自动记为“浏览过”，但不自动标记已读（尊重用户主动打卡）
    updateProgress();
    window.addEventListener('scroll', updateProgress, { passive: true });
    window.addEventListener('resize', updateProgress);
  }

  function pulse(el) {
    if (!el) return;
    el.classList.remove('is-pulsing');
    void el.offsetWidth;
    el.classList.add('is-pulsing');
    setTimeout(function () { el.classList.remove('is-pulsing'); }, 1500);
  }

  function initSentenceLinker() {
    function activate(event) {
      var marker = event.target.closest('.sent-marker');
      var card = event.target.closest('.sentence-card');
      if (!marker && !card) return;
      event.preventDefault();
      if (marker) {
        var mobile = innerWidth < 1100;
        if (mobile) {
          openSheet();
          sheet.querySelector('[data-tab="sentences"]').click();
        } else {
          document.querySelector('[data-role="study-aside"] [data-tab="sentences"]').click();
          layout.classList.remove('is-zen');
        }
        var scope = mobile ? sheetBody : document.querySelector('[data-role="study-aside"]');
        var target = Array.from(scope.querySelectorAll('.sentence-card')).find(function (c) { return c.dataset.sentId === marker.dataset.sentId; });
        if (target) { target.scrollIntoView({ behavior: 'smooth', block: 'nearest' }); pulse(target); }
      } else {
        closeSheet();
        var para = body.querySelector('[data-para-index="' + Number(card.dataset.paraIndex) + '"]');
        if (para) { para.scrollIntoView({ behavior: 'smooth', block: 'center' }); pulse(para); }
      }
    }
    document.addEventListener('click', activate);
    document.addEventListener('keydown', function (e) {
      if (e.key === 'Enter' && e.target.matches('.sentence-card')) activate(e);
    });
  }

  function initClozeQuiz() {
    var box = document.querySelector('[data-role="cloze-box"]');
    if (!box) return;
    var data = JSON.parse(document.querySelector('[data-role="article-data"]').textContent);
    var bank = box.querySelector('[data-role="cloze-bank"]');
    var questions = box.querySelector('[data-role="cloze-questions"]');
    var score = box.querySelector('[data-role="cloze-score"]');
    var selected = '', solved = 0, total = 0;
    function escapeRegex(text) { return text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'); }
    function shuffle(items) {
      for (var i = items.length - 1; i > 0; i--) { var j = Math.floor(Math.random() * (i + 1)); var t = items[i]; items[i] = items[j]; items[j] = t; }
      return items;
    }
    function reset() {
      bank.replaceChildren(); questions.replaceChildren(); selected = ''; solved = 0;
      var eligible = (data.vocab || []).map(function (v) {
        var para = body.querySelector('[data-para-index="' + Number(v.para_index) + '"] .para-en');
        var text = v.context_en || (para ? para.textContent.replace(/§\d+/g, '') : '');
        var variants = [v.surface, v.term].filter(Boolean).map(escapeRegex).join('|');
        var match = new RegExp('\\b(?:' + variants + ')\\b', 'i').exec(text);
        return match ? { entry: v, text: text, match: match } : null;
      }).filter(Boolean);
      var chosen = shuffle(eligible).slice(0, 5);
      total = chosen.length;
      chosen.forEach(function (q) {
        var button = document.createElement('button'); button.type = 'button'; button.className = 'cloze-word'; button.textContent = q.entry.term;
        button.addEventListener('click', function () { selected = q.entry.term; bank.querySelectorAll('button').forEach(function (b) { b.classList.toggle('is-active', b === button); }); });
        bank.appendChild(button);
        var row = document.createElement('p'); var blank = document.createElement('button'); blank.type = 'button'; blank.className = 'cloze-blank'; blank.dataset.answer = q.entry.term; blank.textContent = '[ ? ]';
        row.append(document.createTextNode(q.text.slice(0, q.match.index)), blank, document.createTextNode(q.text.slice(q.match.index + q.match[0].length)));
        var hint = document.createElement('small'); hint.textContent = ' · ' + (q.entry.meaning_zh || q.entry.pos || '选择合适的词'); row.appendChild(hint);
        blank.addEventListener('click', function () {
          if (blank.disabled) return;
          if (!selected) {
            box.querySelectorAll('.cloze-choices').forEach(function (c) { c.remove(); });
            var choices = document.createElement('span'); choices.className = 'cloze-choices';
            Array.from(bank.children).forEach(function (word) {
              var choice = document.createElement('button'); choice.type = 'button'; choice.className = 'cloze-word'; choice.textContent = word.textContent;
              choice.addEventListener('click', function () { word.click(); choices.remove(); blank.click(); });
              choices.appendChild(choice);
            });
            row.appendChild(choices); choices.querySelector('button')?.focus(); return;
          }
          if (selected !== q.entry.term) { blank.classList.add('is-wrong'); setTimeout(function () { blank.classList.remove('is-wrong'); }, 500); LP.toast('再想一想'); return; }
          blank.textContent = q.match[0]; blank.disabled = true; blank.classList.add('is-correct'); solved++;
          score.textContent = solved + ' / ' + total;
          if (solved === total) {
            LP.markRead(articleId); LP.updateBadges();
            var read = document.querySelector('[data-action="mark-read"]'); read.classList.add('is-done'); read.querySelector('[data-role="mark-read-label"]').textContent = '已标记为已读';
            LP.toast('🎉 满分通过语境自测！已自动为你打卡今日精读');
          }
        });
        questions.appendChild(row);
      });
      shuffle(Array.from(bank.children)).forEach(function (b) { bank.appendChild(b); });
      score.textContent = total ? '0 / ' + total : '本文暂无可出题原句';
    }
    box.querySelector('[data-action="cloze-reset"]').addEventListener('click', reset);
    reset();
  }

  class ReadAlongController {
    constructor() {
      this.blocks = Array.from(body.querySelectorAll('.para-block')); this.bar = document.querySelector('[data-role="listen-bar"]');
      this.index = 0; this.rate = 1; this.active = false; this.paused = false; this.generation = 0;
      var self = this;
      document.querySelector('[data-action="toggle-listen"]').addEventListener('click', function () { self.toggle(); });
      this.bar.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-listen]'); if (!btn) return;
        var action = btn.dataset.listen;
        if (action === 'close') self.stop();
        if (action === 'prev') self.play(Math.max(0, self.index - 1));
        if (action === 'next') { if (self.index + 1 < self.blocks.length) self.play(self.index + 1); else self.stop(); }
        if (action === 'speed') { var speeds = [0.85, 1, 1.15, 1.3]; self.rate = speeds[(speeds.indexOf(self.rate) + 1) % speeds.length]; btn.textContent = self.rate + 'x'; self.play(self.index); }
        if (action === 'play') { self.paused = !self.paused; if (self.paused) speechSynthesis.pause(); else speechSynthesis.resume(); btn.textContent = self.paused ? '播放' : '暂停'; }
      });
      body.addEventListener('dblclick', function (e) {
        var p = e.target.closest('.para-block');
        if (!p) return;
        // 有神经语音时双击段落 = 跳播 MP3，绝不再启动 Web Speech。
        if (LP.podcast && LP.podcast.available) {
          LP.podcast.seekPara(Number(p.getAttribute('data-para-index')));
          return;
        }
        self.play(self.blocks.indexOf(p));
      });
      body.addEventListener('click', function (e) {
        if (!e.target.closest('[data-action="listen-para"]')) return;
        // 点段按钮由 PodcastPlayer 统一处理，这里直接让路，避免双重 seek/朗读。
        if (LP.podcast && LP.podcast.available) return;
        self.play(self.blocks.indexOf(e.target.closest('.para-block')));
      });
      document.addEventListener('keydown', function (e) {
        if (e.key.toLowerCase() === 'l' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.target.closest('input,textarea,[contenteditable="true"]')) { e.preventDefault(); self.toggle(); }
      });
      window.addEventListener('pagehide', function () { self.stop(); });
      window.addEventListener('beforeunload', function () { self.stop(); });
    }
    toggle() {
      // v2.2：若本文已有神经语音 MP3，🎧 优先控制真实音轨，其次才退回 Web Speech
      if (LP.podcast && LP.podcast.available) {
        if (LP.podcast.audio.paused) LP.podcast.audio.play().catch(function () { LP.toast('音频暂不可播放，请检查网络或文件'); });
        else LP.podcast.audio.pause();
        return;
      }
      if (this.active) { this.stop(); return; }
      var i = this.blocks.findIndex(function (p) { return p.getBoundingClientRect().bottom > 90; });
      this.play(Math.max(0, i));
    }
    play(index) {
      // 防御性兜底：任何路径都不得在已有 MP3 的文章上启动浏览器朗读。
      if (LP.podcast && LP.podcast.available) {
        var block = this.blocks[index];
        LP.podcast.seekPara(block ? Number(block.getAttribute('data-para-index')) : index);
        return;
      }
      if (!('speechSynthesis' in window)) { LP.toast('当前浏览器不支持语音朗读'); return; }
      this.generation++; var generation = this.generation; speechSynthesis.cancel();
      this.index = index; this.active = true; this.paused = false; this.bar.hidden = false;
      this.blocks.forEach(function (p) { p.classList.remove('is-speaking'); });
      var block = this.blocks[index]; if (!block) { this.stop(); return; }
      block.classList.add('is-speaking'); block.scrollIntoView({ behavior: 'smooth', block: 'center' });
      this.bar.querySelector('[data-role="listen-progress"]').textContent = 'Para ' + (index + 1) + ' / ' + this.blocks.length;
      this.bar.querySelector('[data-listen="play"]').textContent = '暂停';
      var u = new SpeechSynthesisUtterance(block.querySelector('.para-en').textContent.replace(/§\d+/g, '')); u.lang = 'en-US'; u.rate = this.rate;
      var self = this;
      u.onend = function () { if (!self.active || self.generation !== generation) return; if (index + 1 < self.blocks.length) self.play(index + 1); else { self.stop(); LP.toast('全文伴读完成'); } };
      u.onerror = function (e) { if (generation === self.generation && e.error !== 'canceled' && e.error !== 'interrupted') { self.stop(); LP.toast('朗读暂不可用，请重试'); } };
      this.utterance = u; speechSynthesis.speak(u);
    }
    stop() { this.generation++; this.active = false; this.paused = false; this.bar.hidden = true; this.blocks.forEach(function (p) { p.classList.remove('is-speaking'); }); if ('speechSynthesis' in window) speechSynthesis.cancel(); }
  }
  LP.ReadAlongController = ReadAlongController;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
