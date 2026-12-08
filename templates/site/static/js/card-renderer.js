/* Canvas renderer: Editorial Luxury PNG & preview renderer consuming exact measured pages. */
(function (root) {
  'use strict';

  var LP = root.LEXIPRESS = root.LEXIPRESS || {};

  var TOKENS = {
    paper: {
      bg: '#F7F3EC',
      surface: '#FFFFFF',
      ink: '#1C1B19',
      secondary: '#4A453F',
      muted: '#847B71',
      accent: '#9B2C2C',
      soft: '#F6E5E1',
      pillBg: '#F1EBE2',
      border: '#E4DCD1',
      quoteBar: '#C8A89A',
      shadow: 'rgba(28, 27, 25, 0.05)'
    },
    notes: {
      bg: '#F2E7D3',
      surface: '#FBF5E8',
      ink: '#2F251B',
      secondary: '#594836',
      muted: '#8A7660',
      accent: '#8C3B2B',
      soft: '#ECD9C4',
      pillBg: '#EBDDC6',
      border: '#DCCBAE',
      quoteBar: '#B98F6C',
      shadow: 'rgba(47, 37, 27, 0.06)'
    },
    ink: {
      bg: '#13161B',
      surface: '#1B1F27',
      ink: '#ECE8E1',
      secondary: '#B8B3AA',
      muted: '#7B7974',
      accent: '#D97757',
      soft: 'rgba(217, 119, 87, 0.20)',
      pillBg: '#252A34',
      border: '#2B313D',
      quoteBar: '#D97757',
      shadow: 'rgba(0, 0, 0, 0.25)'
    }
  };

  function resolveTheme(templateName) {
    if (templateName === 'vocab-notes') return TOKENS.notes;
    if (templateName === 'deep-ink') return TOKENS.ink;
    return TOKENS.paper;
  }

  function canvas() {
    return document.createElement('canvas');
  }

  async function freezeFonts() {
    if (!document.fonts) return 'system';
    var timeout = new Promise(function (resolve) { setTimeout(function () { resolve('fallback'); }, 1500); });
    return Promise.race([document.fonts.ready.then(function () { return 'ready'; }), timeout]);
  }

  async function capability(width, height) {
    var c = canvas();
    c.width = width || 16;
    c.height = height || 16;
    var ctx = c.getContext('2d', { willReadFrequently: true });
    if (!ctx) return false;
    ctx.fillStyle = '#fff';
    ctx.fillRect(0, 0, c.width, c.height);
    ctx.fillStyle = '#9B2C2C';
    ctx.fillRect(0, 0, 1, 1);
    ctx.fillRect(c.width - 1, c.height - 1, 1, 1);
    var pixels = ctx.getImageData(0, 0, 1, 1).data;
    if (pixels[0] < 100) return false;
    var blob = await new Promise(function (resolve) { c.toBlob(resolve, 'image/png'); });
    c.width = c.height = 1;
    return !!blob && blob.size > 20;
  }

  function publicArticleUrl(doc, article) {
    var origin = LP.publicOrigin || '';
    if (!origin || /^https?:\/\/(localhost|127\.0\.0\.1|\[::1\])/i.test(origin)) return '';
    try {
      var url = new URL(origin);
      if (url.protocol !== 'https:') return '';
      return origin.replace(/\/$/, '') + LP.baseUrl + '/articles/' + encodeURIComponent(article.article_id) + '/';
    } catch (e) {
      return '';
    }
  }

  function qrText(doc) {
    if (!doc.qr || !doc.qr.enabled) return '';
    var article = doc.articles[0] || {};
    return doc.qr.source === 'site' ? publicArticleUrl(doc, article) : (article.original_url || '');
  }

  function roundRectPath(ctx, x, y, w, h, r) {
    var radius = Math.min(r, w / 2, h / 2);
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + w, y, x + w, y + h, radius);
    ctx.arcTo(x + w, y + h, x, y + h, radius);
    ctx.arcTo(x, y + h, x, y, radius);
    ctx.arcTo(x, y, x + w, y, radius);
    ctx.closePath();
  }

  function drawQr(ctx, text, x, y, size, theme) {
    if (!text || typeof root.qrcode !== 'function') return false;
    var qr = root.qrcode(0, 'M');
    qr.addData(text);
    qr.make();
    var count = qr.getModuleCount(), cell = size / count;
    ctx.save();
    roundRectPath(ctx, x - 5, y - 5, size + 10, size + 10, 6);
    ctx.fillStyle = '#FFFFFF';
    ctx.fill();
    ctx.strokeStyle = theme.border;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = '#1C1B19';
    for (var r = 0; r < count; r++) {
      for (var c = 0; c < count; c++) {
        if (qr.isDark(r, c)) {
          ctx.fillRect(x + c * cell, y + r * cell, Math.ceil(cell), Math.ceil(cell));
        }
      }
    }
    ctx.restore();
    return true;
  }

  function renderPage(layout, pageIndex, target) {
    var page = layout.pages[pageIndex];
    if (!page) throw new Error('page not found');

    var c = target || canvas();
    var scale = page.scale;
    var logicalH = page.height / scale;
    var theme = resolveTheme(layout.document.template);

    c.width = page.width;
    c.height = page.height;
    var ctx = c.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D unavailable');

    ctx.scale(scale, scale);

    // 1. 纸张底色与顶部刊物装饰条
    ctx.fillStyle = theme.bg;
    ctx.fillRect(0, 0, 540, logicalH);

    ctx.fillStyle = theme.accent;
    ctx.fillRect(0, 0, 540, 5);

    // 2. 顶部页眉（单次清爽呈现，不再与 masthead 重复）
    var modeLabel = layout.document.mode === 'fulltext' ? 'FULL-TEXT STUDY' : layout.document.mode === 'collection' ? 'THEMED COLLECTION' : 'READING RECAP';
    ctx.font = '600 11px "Inter", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = theme.accent;
    ctx.fillText('LEXIPRESS', 32, 30);

    var brandW = ctx.measureText('LEXIPRESS').width;
    ctx.font = '400 11px "Inter", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = theme.muted;
    ctx.fillText('  ·  ' + modeLabel, 32 + brandW, 30);

    // 页码胶囊
    var pageText = String(page.index + 1).padStart(2, '0') + ' / ' + String(page.total).padStart(2, '0');
    ctx.font = '600 10.5px "Inter", monospace';
    var ptW = ctx.measureText(pageText).width;
    roundRectPath(ctx, 508 - ptW - 16, 17, ptW + 16, 19, 9);
    ctx.fillStyle = theme.pillBg;
    ctx.fill();
    ctx.fillStyle = theme.secondary;
    ctx.fillText(pageText, 508 - ptW - 8, 30);

    // 页眉细线
    ctx.strokeStyle = theme.border;
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    ctx.moveTo(32, 44);
    ctx.lineTo(508, 44);
    ctx.stroke();

    // 3. 正文模块绘制
    var y = 58;
    page.items.forEach(function (block) {
      var boxed = !!block.boxed;
      var cardX = 32;
      var cardW = 476;
      var blockGap = boxed ? 14 : 16;
      var cardH = block.height - blockGap;

      if (boxed) {
        // 柔和浮层卡片容器
        ctx.save();
        ctx.shadowColor = theme.shadow;
        ctx.shadowBlur = 10;
        ctx.shadowOffsetY = 3;
        roundRectPath(ctx, cardX, y, cardW, cardH, 10);
        ctx.fillStyle = theme.surface;
        ctx.fill();
        ctx.restore();

        roundRectPath(ctx, cardX, y, cardW, cardH, 10);
        ctx.strokeStyle = theme.border;
        ctx.lineWidth = 0.8;
        ctx.stroke();

        // 生词卡左侧强调竖条
        if (block.type === 'vocab_context') {
          ctx.save();
          roundRectPath(ctx, cardX, y, 4, cardH, 2);
          ctx.fillStyle = theme.accent;
          ctx.fill();
          ctx.restore();
        }
      }

      var curY = boxed ? (y + 14) : y;
      var baseX = boxed ? (cardX + 16) : cardX;

      if (block.continuation) {
        ctx.font = '600 10.5px "Inter", "Microsoft YaHei", sans-serif';
        ctx.fillStyle = theme.accent;
        ctx.fillText('续 · CONTINUED', baseX, curY + 12);
        curY += 22;
      }

      block.lines.forEach(function (line) {
        var lh = line.lineHeight || line.height;
        var drawX = baseX + (line.indentX || 0);

        // 英文摘录 / 例句左侧平滑连续引用竖线
        if (line.style === 'quote' && boxed) {
          ctx.fillStyle = theme.quoteBar;
          ctx.fillRect(baseX, curY + 1, 2.5, line.height);
        }

        // 板块标签微胶囊
        if (line.style === 'label') {
          ctx.font = line.font;
          var labelText = line.runs.map(function (r) { return r.text; }).join('');
          var lw = ctx.measureText(labelText).width;
          roundRectPath(ctx, drawX, curY + 1, lw + 14, lh - 3, 4);
          ctx.fillStyle = theme.soft;
          ctx.fill();
          ctx.fillStyle = theme.accent;
          ctx.fillText(labelText, drawX + 7, curY + lh * 0.72);
          curY += line.height;
          return;
        }

        ctx.font = line.font;
        var x = drawX;
        line.runs.forEach(function (run) {
          var w = ctx.measureText(run.text).width;
          if (run.highlight) {
            roundRectPath(ctx, x - 2, curY + 2, w + 4, lh - 4, 4);
            ctx.fillStyle = theme.soft;
            ctx.fill();
            ctx.fillStyle = theme.accent;
          } else if (line.style === 'meta') {
            ctx.fillStyle = theme.muted;
          } else if (line.style === 'translation' || line.style === 'note' || line.style === 'subtitle') {
            ctx.fillStyle = theme.secondary;
          } else if (line.style === 'vocab') {
            ctx.fillStyle = theme.ink;
          } else {
            ctx.fillStyle = theme.ink;
          }
          ctx.fillText(run.text, x, curY + lh * 0.74);
          x += w;
        });
        curY += line.height;
      });

      y += block.height;

      // 非卡片区块（masthead / article_header）下方加极细杂志分割线
      if (!boxed && block.type !== 'source_footer') {
        ctx.strokeStyle = theme.border;
        ctx.lineWidth = 0.7;
        ctx.beginPath();
        ctx.moveTo(32, y - 8);
        ctx.lineTo(508, y - 8);
        ctx.stroke();
      }
    });

    // 4. 底部落款栏（Colophon Footer）
    var footerY = logicalH - 40;
    ctx.strokeStyle = theme.border;
    ctx.lineWidth = 0.8;
    ctx.beginPath();
    ctx.moveTo(32, footerY - 12);
    ctx.lineTo(508, footerY - 12);
    ctx.stroke();

    ctx.font = '500 10.5px "Inter", "Microsoft YaHei", sans-serif';
    ctx.fillStyle = theme.muted;
    var sources = layout.document.articles.map(function (a) { return a.source || a.title; }).join(' · ');
    ctx.fillText(sources.slice(0, 56), 32, footerY + 8);

    ctx.font = '400 10px "Inter", sans-serif';
    ctx.fillStyle = theme.muted;
    var colophon = 'Curated with LexiPress';
    var cw = ctx.measureText(colophon).width;
    ctx.fillText(colophon, 508 - cw, footerY + 8);

    var qr = qrText(layout.document);
    if (qr) {
      drawQr(ctx, qr, 434, footerY - 94, 72, theme);
    }
    return c;
  }

  function toBlob(c) {
    return new Promise(function (resolve, reject) {
      try {
        c.toBlob(function (blob) {
          if (!blob || !blob.size) reject(new Error('PNG 编码返回空文件'));
          else resolve(blob);
        }, 'image/png');
      } catch (e) {
        reject(e);
      }
    });
  }

  async function measure(document) {
    await freezeFonts();
    var c = canvas(), ctx = c.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D unavailable');
    return LP.cardLayout.layoutDocument(document, ctx);
  }

  async function exportPng(document, onPage, retried) {
    var layout = await measure(document), results = [];
    for (var i = 0; i < layout.pages.length; i++) {
      var c = null;
      try {
        c = renderPage(layout, i);
        var blob = await toBlob(c);
        var result = {
          blob: blob,
          width: c.width,
          height: c.height,
          page: i + 1,
          total: layout.pages.length,
          filename: 'lexipress_' + String(layout.document.id).replace(/[^a-z0-9-]/gi, '').slice(0, 12) + '_' + String(i + 1).padStart(2, '0') + '-of-' + String(layout.pages.length).padStart(2, '0') + '.png'
        };
        results.push(result);
        if (onPage) await onPage(result, layout);
      } catch (error) {
        if (!retried) {
          document = JSON.parse(JSON.stringify(document));
          document.layout.export_width = 720;
          document.layout.page_height = 3072;
          return exportPng(document, onPage, true);
        }
        throw new Error('PNG 第 ' + (i + 1) + ' 页生成失败：' + error.message);
      } finally {
        if (c) { c.width = 1; c.height = 1; }
      }
    }
    return { layout: layout, pages: results };
  }

  function downloadPage(result) {
    var url = URL.createObjectURL(result.blob), a = document.createElement('a');
    a.href = url;
    a.download = result.filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(function () { URL.revokeObjectURL(url); }, 1500);
    return result.filename;
  }

  LP.cardRenderer = {
    measure: measure,
    renderPage: renderPage,
    exportPng: exportPng,
    toBlob: toBlob,
    capability: capability,
    downloadPage: downloadPage,
    publicArticleUrl: publicArticleUrl,
    qrText: qrText,
    TOKENS: TOKENS
  };
})(typeof window !== 'undefined' ? window : globalThis);
