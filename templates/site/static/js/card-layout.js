/* Pure CardDocument normalization, measured grapheme wrapping (with CJK kinsoku),
 * visual typography metrics, and widow/orphan-aware pagination. */
(function (root) {
  'use strict';

  var LP = root.LEXIPRESS = root.LEXIPRESS || {};
  var WIDTH = 540;
  var MARGIN = 32;
  var CARD_PAD_X = 16;
  var CARD_PAD_Y = 14;
  var BLOCK_GAP = 14;

  // v2.6 Phase 3 · 社媒画幅预设（逻辑画布宽度固定 540，仅改变导出尺寸）
  var PRESETS = {
    xhs: { label: '小红书 3:4', export_width: 1080, page_height: 1440, logical_width: 540 },
    douyin: { label: '抖音图文 9:16', export_width: 1080, page_height: 1920, logical_width: 540 },
    square: { label: '方图 1:1', export_width: 1080, page_height: 1080, logical_width: 540 },
    long: { label: '精读长图', export_width: 1080, page_height: 3072, logical_width: 540 },
    ultra: { label: '超长图文', export_width: 1080, page_height: 6000, logical_width: 540 }
  };
  var ALLOWED_HEIGHTS = [1080, 1440, 1920, 3072, 6000];

  // 行首禁则标点（不可出现在行首，需与前一个字符粘连）
  var NO_START_RE = /^[，。、；：！？）》】」』”’%％.,;:!?)\]}—…]$/u;
  // 行尾禁则标点（不可单独留在行尾，需与后一个字符粘连）
  var NO_END_RE = /^[（《【「『“‘(\[{]$/u;

  function graphemes(text) {
    text = String(text == null ? '' : text);
    if (root.Intl && Intl.Segmenter) {
      try {
        return Array.from(
          new Intl.Segmenter('zh', { granularity: 'grapheme' }).segment(text),
          function (x) { return x.segment; }
        );
      } catch (e) { /* fallback below */ }
    }
    var chars = Array.from(text), out = [], i = 0;
    while (i < chars.length) {
      var g = chars[i++], cp = g.codePointAt(0);
      if (cp >= 0x1f1e6 && cp <= 0x1f1ff && i < chars.length && chars[i].codePointAt(0) >= 0x1f1e6 && chars[i].codePointAt(0) <= 0x1f1ff) {
        g += chars[i++];
      }
      while (i < chars.length) {
        var c = chars[i], code = c.codePointAt(0);
        if (/^\p{Mark}$/u.test(c) || code === 0xfe0f || code === 0x200d || (code >= 0x1f3fb && code <= 0x1f3ff)) {
          g += c;
          i++;
          if (code === 0x200d && i < chars.length) g += chars[i++];
        } else {
          break;
        }
      }
      out.push(g);
    }
    return out;
  }

  function tokens(text) {
    var gs = graphemes(text);
    var raw = [];
    var buffer = '';
    for (var i = 0; i < gs.length; i++) {
      var g = gs[i];
      // 合并连续破折号 —— 或省略号 …… 防止被腰斩跨行
      if ((g === '—' || g === '…') && i + 1 < gs.length && gs[i + 1] === g) {
        if (buffer) { raw.push(buffer); buffer = ''; }
        var pair = g;
        while (i + 1 < gs.length && gs[i + 1] === g) { pair += gs[++i]; }
        raw.push(pair);
        continue;
      }
      if (/\s/u.test(g)) {
        if (buffer) { raw.push(buffer); buffer = ''; }
        raw.push(g);
      } else if (/^[A-Za-z0-9_\-'’\/:.#?&=%+]$/u.test(g)) {
        buffer += g;
      } else {
        if (buffer) { raw.push(buffer); buffer = ''; }
        raw.push(g);
      }
    }
    if (buffer) raw.push(buffer);

    // 禁则粘连：行首禁则标点附着到前一个非空 token；行尾禁则标点附着到后一个 token
    var glued = [];
    for (var j = 0; j < raw.length; j++) {
      var tok = raw[j];
      if (glued.length && (NO_START_RE.test(tok) || tok === '——' || tok === '……') && !/^\s+$/u.test(glued[glued.length - 1])) {
        glued[glued.length - 1] += tok;
      } else if (NO_END_RE.test(tok) && j + 1 < raw.length && !/^\s+$/u.test(raw[j + 1])) {
        glued.push(tok + raw[++j]);
      } else {
        glued.push(tok);
      }
    }
    return glued;
  }

  function normalize(doc) {
    if (!LP.learningCore) throw new Error('LearningCore is required');
    doc = LP.learningCore.safeCardDocument(JSON.parse(JSON.stringify(doc)));
    doc.renderer_version = 'canvas-v1';
    doc.layout = Object.assign(
      { logical_width: 540, export_width: 1080, font_size: 'm', language: 'bilingual', page_height: 3072, cover_slide: false },
      doc.layout || {}
    );
    if ([720, 1080].indexOf(Number(doc.layout.export_width)) < 0) throw new Error('invalid export width');
    // 旧草稿的 3072 / 6000 与新增社媒画幅都合法，历史数据零迁移。
    if (ALLOWED_HEIGHTS.indexOf(Number(doc.layout.page_height)) < 0) throw new Error('invalid page height');
    doc.layout.cover_slide = !!doc.layout.cover_slide;
    if (doc.metadata && typeof doc.metadata === 'object') {
      doc.metadata.cover_src = String(doc.metadata.cover_src || '');
    }
    doc.privacy = { include_reflection: !!doc.privacy.include_reflection, include_full_chat: false };
    doc.blocks.forEach(function (b) {
      if (!b.snapshot || typeof b.snapshot !== 'object') b.snapshot = {};
      b.enabled = b.enabled !== false;
      b.display = b.display || {};
    });
    return doc;
  }

  function para(text, style, runs, gapAfter) {
    return {
      text: String(text == null ? '' : text),
      style: style || 'body',
      runs: runs || null,
      gapAfter: typeof gapAfter === 'number' ? gapAfter : 0
    };
  }

  function escapeRegex(str) {
    return String(str || '').replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  }

  function autoHighlightRuns(sentence, lemma, surface) {
    var text = String(sentence || '');
    if (!text) return null;
    var candidates = [surface, lemma].filter(function (x) { return x && String(x).trim().length >= 2; });
    if (!candidates.length) return null;
    var pattern = new RegExp('(?<![A-Za-z])(' + candidates.map(escapeRegex).join('|') + ')(?![A-Za-z])', 'i');
    var m = pattern.exec(text);
    if (!m) return null;
    return [
      { text: text.slice(0, m.index) },
      { text: m[0], highlight: true },
      { text: text.slice(m.index + m[0].length) }
    ];
  }

  function blockContent(block, doc) {
    var s = block.snapshot || {}, p = [], lang = doc.layout.language;
    switch (block.type) {
      case 'masthead':
        p.push(para(doc.title, 'title', null, doc.subtitle ? 6 : 2));
        if (doc.subtitle) p.push(para(doc.subtitle, 'subtitle', null, 2));
        break;
      case 'article_header':
        p.push(para(s.title || doc.title, 'heading', null, 4));
        var metaLine = [s.source, s.author, s.published_at, s.difficulty].filter(Boolean).join(' · ');
        if (metaLine) p.push(para(metaLine, 'meta', null, 0));
        break;
      case 'overview':
        p.push(para('导读 · OVERVIEW', 'label', null, 6));
        if (s.summary_zh) p.push(para(s.summary_zh, 'body', null, (s.takeaways && s.takeaways.length) ? 8 : 0));
        (s.takeaways || []).forEach(function (t, idx, arr) {
          p.push(para('• ' + t, 'bullet', null, idx < arr.length - 1 ? 4 : 0));
        });
        break;
      case 'excerpt':
        var rawEn = String(s.en || s.text || '').trim();
        // 过滤 trafilatura 遗留的纯 Markdown 图片行 ![alt](url)，避免丑陋 URL 进入精读卡片
        if (/^!\[[^\]]*\]\([^)]+\)$/.test(rawEn)) break;
        var excerptLabel = s.provenance === 'personal_paraphrase'
          ? '个人改写 · PARAPHRASE'
          : s.auto_fulltext
            ? ('¶ ' + String((Number(s.para_index) || 0) + 1).padStart(2, '0'))
            : '原文摘录 · EXCERPT';
        p.push(para(excerptLabel, 'label', null, 6));
        var runs = null;
        if (s.target_span && s.source_anchor) {
          var chars = Array.from(rawEn),
            a = Math.max(0, s.target_span.start - s.source_anchor.start),
            b = Math.max(a, s.target_span.end - s.source_anchor.start);
          runs = [
            { text: chars.slice(0, a).join('') },
            { text: chars.slice(a, b).join(''), highlight: true },
            { text: chars.slice(b).join('') }
          ];
        }
        var rawZh = String(s.zh || '').trim();
        var hasAnyZh = (doc.blocks || []).some(function (blk) {
          return blk && blk.enabled !== false && blk.type === 'excerpt' && String((blk.snapshot || {}).zh || '').trim();
        });
        var zhText = rawZh || (hasAnyZh ? '本段暂无译文' : '');
        p.push(para(rawEn, 'quote', runs, lang === 'bilingual' && rawEn && zhText ? 8 : 0));
        if (lang === 'bilingual' && rawEn && zhText) p.push(para(zhText, 'translation', null, 0));
        break;
      case 'vocab_context':
        p.push(para(s.lemma || s.term || '', 'vocab', null, 4));
        var meaningLine = [s.pos, block.display.show_phonetic === false ? '' : s.phonetic, s.meaning_zh].filter(Boolean).join(' · ');
        if (meaningLine) p.push(para(meaningLine, 'meaning', null, 8));
        if (block.display.show_context !== false && s.context_en) {
          var vr = null;
          if (s.target_span && s.source_anchor) {
            var vc = Array.from(s.context_en),
              va = Math.max(0, s.target_span.start - s.source_anchor.start),
              vb = Math.max(va, s.target_span.end - s.source_anchor.start);
            vr = [
              { text: vc.slice(0, va).join('') },
              { text: vc.slice(va, vb).join(''), highlight: true },
              { text: vc.slice(vb).join('') }
            ];
          } else {
            vr = autoHighlightRuns(s.context_en, s.lemma || s.term, s.surface);
          }
          p.push(para(s.context_en, 'quote', vr, 6));
        }
        if (s.note) p.push(para(s.note, 'note', null, 6));
        p.push(para(s.anchor_status === 'unanchored' ? '旧例句，位置待确认' : (s.article_title || s.article_id || '来源待确认'), 'meta', null, 0));
        break;
      case 'sentence_analysis':
        p.push(para('句法拆解 · SYNTAX', 'label', null, 6));
        p.push(para(s.en || '', 'quote', null, 8));
        if (s.structure) p.push(para(s.structure, 'note', null, lang === 'bilingual' && s.zh ? 6 : 0));
        if (lang === 'bilingual' && s.zh) p.push(para(s.zh, 'translation', null, 0));
        break;
      case 'tutor_answer':
        p.push(para('精读解释 · ' + (s.kind || 'ANALYSIS'), 'label', null, 6));
        p.push(para(s.text || '', 'body', null, (s.evidence && s.evidence.length) ? 8 : 0));
        (s.evidence || []).forEach(function (e, idx, arr) {
          p.push(para('出处：' + e.quote, 'quote', null, idx < arr.length - 1 ? 4 : 0));
        });
        break;
      case 'reflection':
        if (doc.privacy.include_reflection) {
          p.push(para('个人心得 · REFLECTION', 'label', null, 6));
          p.push(para(s.text || '', 'body', null, 0));
        }
        break;
      case 'source_footer':
        p.push(para('来源 · ' + (s.source || ''), 'label', null, 4));
        p.push(para(s.original_url || '来源待确认', 'meta', null, 0));
        break;
      default:
        break;
    }
    return p;
  }

  function isCardContainer(type) {
    return ['overview', 'excerpt', 'vocab_context', 'sentence_analysis', 'tutor_answer', 'reflection'].indexOf(type) >= 0;
  }

  function buildRenderBlocks(document) {
    var doc = normalize(document), blocks = [];
    doc.blocks.forEach(function (b) {
      if (!b.enabled) return;
      if (b.type === 'reflection' && !doc.privacy.include_reflection) return;
      var paragraphs = blockContent(b, doc).filter(function (p) { return p.text || p.runs; });
      if (paragraphs.length) {
        blocks.push({
          id: b.id,
          type: b.type,
          article_id: b.article_id,
          paragraphs: paragraphs,
          source_ref: b.source_ref || {}
        });
      }
    });
    return { document: doc, blocks: blocks };
  }

  function fonts(size) {
    var body = { s: 15.5, m: 17, l: 19 }[size] || 17;
    return {
      body: body,
      line: Math.round(body * 1.68),
      title: body + 11,
      heading: body + 5,
      vocab: body + 5,
      small: Math.max(11.5, body - 5)
    };
  }

  function lineHeightFor(style, f) {
    if (style === 'title') return Math.round(f.title * 1.38);
    if (style === 'heading') return Math.round(f.heading * 1.42);
    if (style === 'vocab') return Math.round(f.vocab * 1.35);
    if (style === 'subtitle') return Math.round(f.body * 1.55);
    if (style === 'label' || style === 'kicker' || style === 'meta') return Math.round(f.small * 1.75);
    if (style === 'note') return Math.round((f.body - 2) * 1.62);
    return f.line;
  }

  function fontFor(style, f) {
    var serifEn = '"Newsreader", Georgia, "Noto Serif SC", "PingFang SC", "Microsoft YaHei", serif';
    var sansZh = '"PingFang SC", "Microsoft YaHei", "Noto Sans SC", "Inter", Arial, sans-serif';
    var size = f.body;
    var weight = '400';
    var family = sansZh;

    if (style === 'title') {
      size = f.title;
      weight = '700';
      family = serifEn;
    } else if (style === 'heading') {
      size = f.heading;
      weight = '700';
      family = serifEn;
    } else if (style === 'vocab') {
      size = f.vocab;
      weight = '700';
      family = serifEn;
    } else if (style === 'quote') {
      size = f.body;
      weight = '400';
      family = serifEn;
    } else if (style === 'label' || style === 'kicker') {
      size = f.small;
      weight = '700';
      family = sansZh;
    } else if (style === 'meta') {
      size = f.small;
      weight = '400';
      family = sansZh;
    } else if (style === 'note') {
      size = Math.max(13, f.body - 2);
      weight = '400';
      family = sansZh;
    } else if (style === 'meaning') {
      size = Math.max(14, f.body - 1);
      weight = '500';
      family = sansZh;
    } else if (style === 'subtitle') {
      size = Math.max(14, f.body - 1);
      weight = '400';
      family = sansZh;
    }
    return weight + ' ' + size + 'px ' + family;
  }

  function measureBlocks(model, ctx) {
    var f = fonts(model.document.layout.font_size);
    var outerWidth = WIDTH - MARGIN * 2; // 476

    return model.blocks.map(function (block) {
      var boxed = isCardContainer(block.type);
      var available = boxed ? (outerWidth - CARD_PAD_X * 2) : outerWidth;
      var lines = [];

      block.paragraphs.forEach(function (p) {
        ctx.font = fontFor(p.style, f);
        var lh = lineHeightFor(p.style, f);
        var indentX = (p.style === 'quote' && boxed) ? 12 : 0;
        var maxW = available - indentX;
        var runs = p.runs || [{ text: p.text }];
        var current = [];
        var width = 0;

        function pushLine(force, extraGap) {
          if (current.length || force) {
            lines.push({
              style: p.style,
              runs: current,
              width: width,
              height: lh + (extraGap || 0),
              lineHeight: lh,
              indentX: indentX,
              font: ctx.font
            });
            current = [];
            width = 0;
          }
        }

        runs.forEach(function (run) {
          tokens(run.text).forEach(function (token) {
            // 避免行首多余空格
            if (!current.length && /^\s+$/u.test(token)) return;
            var w = ctx.measureText(token).width;
            if (width + w > maxW && current.length) {
              pushLine(false, 0);
              if (/^\s+$/u.test(token)) return;
            }
            if (w > maxW) {
              var part = '';
              Array.from(token).forEach(function (g) {
                if (width + ctx.measureText(part + g).width > maxW && (part || current.length)) {
                  if (part) {
                    current.push({ text: part, highlight: !!run.highlight });
                    width += ctx.measureText(part).width;
                    part = '';
                  }
                  pushLine(false, 0);
                }
                part += g;
              });
              if (part) {
                current.push({ text: part, highlight: !!run.highlight });
                width += ctx.measureText(part).width;
              }
            } else {
              current.push({ text: token, highlight: !!run.highlight });
              width += w;
            }
          });
        });

        pushLine(true, p.gapAfter || 0);
      });

      var padTotal = boxed ? (CARD_PAD_Y * 2 + BLOCK_GAP) : 16;
      var height = lines.reduce(function (n, l) { return n + l.height; }, 0) + padTotal;
      if (!lines.length) height = 0;
      return {
        id: block.id,
        type: block.type,
        boxed: boxed,
        article_id: block.article_id,
        lines: lines,
        height: height,
        source_ref: block.source_ref
      };
    });
  }

  function paginate(measured, doc) {
    var scale = Number(doc.layout.export_width) / WIDTH;
    var pageLogical = Number(doc.layout.page_height) / scale;
    var headerTop = 58;
    var reservedBottom = doc.qr && doc.qr.enabled ? 128 : 68;
    var budget = pageLogical - headerTop - reservedBottom;
    if (budget < 100) throw new Error('页面高度不足，请使用更高分图档');

    var pages = [], current = [], used = 0;
    function newPage() {
      if (current.length) pages.push({ items: current, used: used });
      current = [];
      used = 0;
    }

    measured.forEach(function (block) {
      if (!block.lines.length) return;
      var padTotal = block.boxed ? (CARD_PAD_Y * 2 + BLOCK_GAP) : 16;
      if (block.lines[0].height + padTotal > budget) {
        throw new Error('单行高度超过页面预算，请减小字号');
      }

      // 防孤儿切分：若整块本身能放进一页，但当前页只够放不足 3 行，则整块顺延下一页
      if (current.length && block.height <= budget && (used + block.height > budget)) {
        var availHere = budget - used - padTotal;
        var fitLines = 0, accH = 0;
        for (var k = 0; k < block.lines.length; k++) {
          if (accH + block.lines[k].height > availHere) break;
          accH += block.lines[k].height;
          fitLines++;
        }
        if (fitLines < 3 || (block.type === 'vocab_context' && fitLines < block.lines.length)) {
          newPage();
        }
      }

      var remaining = block.lines.slice(), continuation = 0;
      while (remaining.length) {
        var contExtra = continuation > 0 ? 22 : 0;
        var available = budget - used;
        var lines = [];
        var height = padTotal + contExtra;

        for (var i = 0; i < remaining.length; i++) {
          if (height + remaining[i].height > available) break;
          lines.push(remaining[i]);
          height += remaining[i].height;
        }
        if (!lines.length) {
          newPage();
          if (!pages.length && used === 0 && budget < remaining[0].height + padTotal) {
            throw new Error('布局无法分页');
          }
          continue;
        }
        var item = {
          id: block.id,
          type: block.type,
          boxed: block.boxed,
          article_id: block.article_id,
          lines: lines,
          height: height,
          continuation: continuation++
        };
        current.push(item);
        used += height;
        remaining = remaining.slice(lines.length);
        if (remaining.length) newPage();
      }
    });

    newPage();
    if (!pages.length) pages = [{ items: [], used: 0 }];

    return pages.map(function (page, index) {
      page.index = index;
      page.total = pages.length;
      page.width = doc.layout.export_width;
      page.height = doc.layout.page_height;
      page.scale = scale;
      return page;
    });
  }

  function layoutDocument(document, ctx) {
    var model = buildRenderBlocks(document);
    var measured = measureBlocks(model, ctx);
    var pages = paginate(measured, model.document);
    if (model.document.layout.cover_slide) {
      var total = pages.length + 1;
      pages.forEach(function (page, i) { page.index = i + 1; page.total = total; });
      pages.unshift({
        cover: true,
        items: [],
        used: 0,
        index: 0,
        total: total,
        width: model.document.layout.export_width,
        height: model.document.layout.page_height,
        scale: Number(model.document.layout.export_width) / WIDTH
      });
    }
    return {
      document: model.document,
      blocks: measured,
      pages: pages,
      text: model.blocks.map(function (b) {
        return b.paragraphs.map(function (p) { return p.text; }).join('\n');
      }).join('\n\n')
    };
  }

  LP.cardLayout = {
    graphemes: graphemes,
    tokens: tokens,
    normalizeCardDocument: normalize,
    buildRenderBlocks: buildRenderBlocks,
    measureBlocks: measureBlocks,
    paginate: paginate,
    layoutDocument: layoutDocument,
    fonts: fonts,
    fontFor: fontFor,
    presets: PRESETS,
    allowedHeights: ALLOWED_HEIGHTS,
    WIDTH: WIDTH,
    MARGIN: MARGIN
  };
})(typeof window !== 'undefined' ? window : globalThis);
