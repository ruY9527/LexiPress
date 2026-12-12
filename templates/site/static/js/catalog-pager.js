/* ==========================================================================
   LexiPress · catalog-pager.js
   v2.8 HybridPaginationEngine · 纯函数内核（零依赖 UMD）

   职责（与 DOM 完全解耦，便于 Node vm 直接单测）：
     - filterCatalog(items, opts)                跨全站筛选（源 / 分类 / 难度 / 已读态 / Hero 去重）
     - sortCatalog(items, sortBy)                最新刊期 / 编辑高分 / 短篇快读
     - paginateItems(items, page, pageSize)      真页码分页 + 越界 clamp
     - buildPageNumbers(current, totalPages)     页码省略号窗口
     - parseQueryState / serializeQueryState     URL Query 编解码（默认值省略）
     - isDefaultState(state, defaults)           首屏零请求判定

   挂载：浏览器 window.LEXIPRESS.catalogPager；Node module.exports。
   ========================================================================== */
(function (root, factory) {
  'use strict';
  var api = factory();
  if (typeof module === 'object' && module && module.exports) {
    module.exports = api;
  }
  if (root) {
    var ns = (root.LEXIPRESS = root.LEXIPRESS || {});
    ns.catalogPager = api;
    if (root.window && root.window !== root) {
      var winNs = (root.window.LEXIPRESS = root.window.LEXIPRESS || {});
      winNs.catalogPager = api;
    }
  }
})(typeof globalThis !== 'undefined' ? globalThis : typeof window !== 'undefined' ? window : this, function () {
  'use strict';

  var SORTS = ['latest', 'score', 'quick'];
  var STATES = ['all', 'unread', 'read'];
  var DEFAULT_PAGE_SIZE = 12;
  var MAX_PAGE_SIZE = 60;
  var ELLIPSIS = '…';

  /* ----------------------------------------------------------------------
     基础工具
     ---------------------------------------------------------------------- */

  function num(value) {
    var n = Number(value);
    return isFinite(n) ? n : 0;
  }

  function text(value) {
    return value == null ? '' : String(value);
  }

  function str(value, fallback) {
    var s = text(value).trim();
    return s || fallback;
  }

  function toPositiveInt(value, fallback) {
    var n = parseInt(value, 10);
    if (!isFinite(n) || n < 1) return fallback;
    return n;
  }

  function toIdSet(value) {
    var set = new Set();
    if (!value) return set;
    if (typeof value.forEach === 'function' && typeof value.has === 'function') {
      // 已是 Set / Map 风格的集合
      value.forEach(function (id) {
        if (id != null) set.add(text(id));
      });
      return set;
    }
    if (typeof value.length === 'number') {
      for (var i = 0; i < value.length; i++) {
        if (value[i] != null) set.add(text(value[i]));
      }
    }
    return set;
  }

  function asArray(items) {
    return Object.prototype.toString.call(items) === '[object Array]' ? items : [];
  }

  function cmpTextDesc(a, b) {
    var left = text(a);
    var right = text(b);
    if (left === right) return 0;
    return left < right ? 1 : -1;
  }

  /* ----------------------------------------------------------------------
     1) 筛选
     opts: { source, category, level, state, readIds, excludeId }
     - excludeId 仅在「无筛选 + 默认排序」时传 Hero id，避免首屏网格与头条重复；
       一旦开启任意筛选/排序（Hero 收起），excludeId 传空串，Hero 文章本身也参与筛选。
     ---------------------------------------------------------------------- */

  function filterCatalog(items, opts) {
    var options = opts || {};
    var source = str(options.source, 'all');
    var category = str(options.category, 'all');
    var level = str(options.level, 'all');
    var state = STATES.indexOf(str(options.state, 'all')) >= 0 ? str(options.state, 'all') : 'all';
    var excludeId = text(options.excludeId).trim();
    var readIds = toIdSet(options.readIds);
    var list = asArray(items);
    var out = [];

    for (var i = 0; i < list.length; i++) {
      var item = list[i];
      if (!item) continue;
      var id = text(item.id);
      if (excludeId && id === excludeId) continue;
      if (source !== 'all' && text(item.source_id || item.source) !== source) continue;
      if (category !== 'all' && text(item.primary_category) !== category) continue;
      if (level !== 'all' && text(item.difficulty) !== level) continue;
      if (state === 'read' && !readIds.has(id)) continue;
      if (state === 'unread' && readIds.has(id)) continue;
      out.push(item);
    }
    return out;
  }

  /* ----------------------------------------------------------------------
     2) 排序（返回新数组，不修改入参）
     - latest：保持构建期默认顺序（published_at 降序 → score 降序）
     - score ：score 降序 → published_at 降序
     - quick ：read_time_min 升序 → word_count 升序
     ---------------------------------------------------------------------- */

  function sortCatalog(items, sortBy) {
    var list = asArray(items).slice();
    var mode = SORTS.indexOf(sortBy) >= 0 ? sortBy : 'latest';
    if (mode === 'latest') return list;

    list.sort(function (a, b) {
      if (!a || !b) return 0;
      if (mode === 'score') {
        var diff = num(b.score) - num(a.score);
        if (diff) return diff;
        return cmpTextDesc(a.published_at, b.published_at);
      }
      var timeDiff = num(a.read_time_min) - num(b.read_time_min);
      if (timeDiff) return timeDiff;
      return num(a.word_count) - num(b.word_count);
    });
    return list;
  }

  /* ----------------------------------------------------------------------
     3) 分页
     ---------------------------------------------------------------------- */

  function normalizePageSize(value) {
    var n = parseInt(value, 10);
    if (!isFinite(n) || n < 1 || n > MAX_PAGE_SIZE) return DEFAULT_PAGE_SIZE;
    return n;
  }

  function clampPage(value, totalPages) {
    var limit = Math.max(1, toPositiveInt(totalPages, 1));
    return Math.min(toPositiveInt(value, 1), limit);
  }

  function paginateItems(items, page, pageSize) {
    var list = asArray(items);
    var size = normalizePageSize(pageSize);
    var total = list.length;
    var totalPages = Math.max(1, Math.ceil(total / size));
    var current = clampPage(page, totalPages);
    var startIndex = (current - 1) * size;
    var slice = list.slice(startIndex, startIndex + size);
    return {
      page: current,
      pageSize: size,
      total: total,
      totalPages: totalPages,
      startIndex: startIndex,
      endIndex: startIndex + slice.length,
      items: slice
    };
  }

  /* ----------------------------------------------------------------------
     4) 页码省略号窗口
     - totalPages <= 7：全量页码
     - 首页附近：1 2 3 4 … N
     - 中段：1 … c-1 c c+1 … N
     - 尾页附近：1 … N-3 N-2 N-1 N
     ---------------------------------------------------------------------- */

  function buildPageNumbers(currentPage, totalPages) {
    var total = Math.max(1, toPositiveInt(totalPages, 1));
    var current = clampPage(currentPage, total);
    var pages = [];
    var i;

    if (total <= 7) {
      for (i = 1; i <= total; i++) pages.push(i);
      return pages;
    }

    var start = Math.max(2, current - 1);
    var end = Math.min(total - 1, current + 1);
    if (current <= 3) {
      start = 2;
      end = Math.min(total - 1, 4);
    } else if (current >= total - 2) {
      start = Math.max(2, total - 3);
      end = total - 1;
    }

    pages.push(1);
    if (start > 2) pages.push(ELLIPSIS);
    for (i = start; i <= end; i++) pages.push(i);
    if (end < total - 1) pages.push(ELLIPSIS);
    pages.push(total);
    return pages;
  }

  /* ----------------------------------------------------------------------
     5) URL Query 状态编解码
     ---------------------------------------------------------------------- */

  function defaultState(defaults) {
    var base = defaults || {};
    return {
      page: toPositiveInt(base.page, 1),
      source: str(base.source, 'all'),
      category: str(base.category, 'all'),
      level: str(base.level, 'all'),
      state: STATES.indexOf(str(base.state, 'all')) >= 0 ? str(base.state, 'all') : 'all',
      sort: SORTS.indexOf(str(base.sort, 'latest')) >= 0 ? str(base.sort, 'latest') : 'latest',
      size: normalizePageSize(base.size)
    };
  }

  function decodePart(value) {
    var raw = text(value).replace(/\+/g, ' ');
    try {
      return decodeURIComponent(raw);
    } catch (e) {
      return raw;
    }
  }

  function parseQueryState(searchString, defaults) {
    var state = defaultState(defaults);
    var raw = text(searchString).replace(/^\?/, '');
    if (!raw) return state;

    raw.split('&').forEach(function (pair) {
      if (!pair) return;
      var index = pair.indexOf('=');
      var key = decodePart(index < 0 ? pair : pair.slice(0, index));
      var value = index < 0 ? '' : decodePart(pair.slice(index + 1));
      switch (key) {
        case 'page':
          state.page = toPositiveInt(value, 1);
          break;
        case 'source':
          state.source = str(value, 'all');
          break;
        case 'category':
          state.category = str(value, 'all');
          break;
        case 'level':
          state.level = str(value, 'all');
          break;
        case 'state':
          if (STATES.indexOf(value) >= 0) state.state = value;
          break;
        case 'sort':
          if (SORTS.indexOf(value) >= 0) state.sort = value;
          break;
        case 'size':
          state.size = normalizePageSize(value);
          break;
        default:
          break;
      }
    });
    return state;
  }

  function serializeQueryState(state, defaults) {
    var base = defaultState(defaults);
    var current = state || {};
    var parts = [];
    var page = toPositiveInt(current.page, base.page);
    if (page !== base.page) parts.push('page=' + page);

    ['source', 'category', 'level', 'state', 'sort'].forEach(function (key) {
      var value = str(current[key], base[key]);
      if (key === 'state' && STATES.indexOf(value) < 0) value = base.state;
      if (key === 'sort' && SORTS.indexOf(value) < 0) value = base.sort;
      if (value !== base[key]) parts.push(key + '=' + encodeURIComponent(value));
    });

    var size = normalizePageSize(current.size == null ? base.size : current.size);
    if (size !== base.size) parts.push('size=' + size);
    return parts.join('&');
  }

  function isDefaultState(state, defaults) {
    return serializeQueryState(state, defaults) === '';
  }

  return {
    SORTS: SORTS,
    STATES: STATES,
    DEFAULT_PAGE_SIZE: DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE: MAX_PAGE_SIZE,
    ELLIPSIS: ELLIPSIS,
    filterCatalog: filterCatalog,
    sortCatalog: sortCatalog,
    paginateItems: paginateItems,
    buildPageNumbers: buildPageNumbers,
    parseQueryState: parseQueryState,
    serializeQueryState: serializeQueryState,
    isDefaultState: isDefaultState,
    normalizePageSize: normalizePageSize,
    clampPage: clampPage
  };
});
