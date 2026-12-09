/* v2.6 Phase 3 · 零依赖 STORE ZIP 打包器（标准 CRC32 + ZIP 格式）。
 * 只使用浏览器内置 Uint8Array / DataView / TextEncoder，不加载任何外部库。
 */
(function (root) {
  'use strict';

  var LP = root.LEXIPRESS = root.LEXIPRESS || {};

  var CRC_TABLE = (function () {
    var table = new Uint32Array(256);
    for (var i = 0; i < 256; i++) {
      var c = i;
      for (var k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      table[i] = c >>> 0;
    }
    return table;
  })();

  function crc32(bytes) {
    var crc = 0xFFFFFFFF;
    for (var i = 0; i < bytes.length; i++) crc = CRC_TABLE[(crc ^ bytes[i]) & 0xFF] ^ (crc >>> 8);
    return (crc ^ 0xFFFFFFFF) >>> 0;
  }

  function utf8(text) {
    if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(String(text || ''));
    var out = [], value = String(text || '');
    for (var i = 0; i < value.length; i++) {
      var code = value.charCodeAt(i);
      if (code < 0x80) out.push(code);
      else if (code < 0x800) out.push(0xC0 | (code >> 6), 0x80 | (code & 0x3F));
      else out.push(0xE0 | (code >> 12), 0x80 | ((code >> 6) & 0x3F), 0x80 | (code & 0x3F));
    }
    return new Uint8Array(out);
  }

  function dosStamp(date) {
    var d = date || new Date();
    return {
      time: (d.getHours() << 11) | (d.getMinutes() << 5) | (Math.floor(d.getSeconds() / 2)),
      date: (((d.getFullYear() - 1980) & 0x7F) << 9) | ((d.getMonth() + 1) << 5) | d.getDate()
    };
  }

  /** files: [{ name: '01-of-02.png', data: Uint8Array | string }] → Uint8Array(ZIP) */
  function createZip(files) {
    var list = Array.isArray(files) ? files : [];
    var encoder = typeof TextEncoder !== 'undefined' ? new TextEncoder() : null;
    var entries = list.map(function (file) {
      var name = encoder ? encoder.encode(String(file.name || 'file')) : utf8(file.name || 'file');
      var data = file.data instanceof Uint8Array
        ? file.data
        : (encoder ? encoder.encode(String(file.data == null ? '' : file.data)) : utf8(file.data));
      return { name: name, data: data, crc: crc32(data) };
    });

    var localSize = entries.reduce(function (n, e) { return n + 30 + e.name.length + e.data.length; }, 0);
    var centralSize = entries.reduce(function (n, e) { return n + 46 + e.name.length; }, 0);
    var totalSize = localSize + centralSize + 22;
    var out = new Uint8Array(totalSize);
    var view = new DataView(out.buffer);
    var offset = 0;
    var stamp = dosStamp();

    entries.forEach(function (entry) {
      var nameOffset = offset + 30;
      var dataOffset = nameOffset + entry.name.length;
      view.setUint32(offset, 0x04034B50, true);       // local file header signature
      view.setUint16(offset + 4, 20, true);           // version needed
      view.setUint16(offset + 6, 0x0800, true);       // UTF-8 filename flag
      view.setUint16(offset + 8, 0, true);            // STORE (no compression)
      view.setUint16(offset + 10, stamp.time, true);
      view.setUint16(offset + 12, stamp.date, true);
      view.setUint32(offset + 14, entry.crc, true);
      view.setUint32(offset + 18, entry.data.length, true);
      view.setUint32(offset + 22, entry.data.length, true);
      view.setUint16(offset + 26, entry.name.length, true);
      view.setUint16(offset + 28, 0, true);
      out.set(entry.name, nameOffset);
      out.set(entry.data, dataOffset);
      entry.localOffset = offset;
      offset = dataOffset + entry.data.length;
    });

    var centralOffset = offset;
    entries.forEach(function (entry) {
      var nameOffset = offset + 46;
      view.setUint32(offset, 0x02014B50, true);       // central directory signature
      view.setUint16(offset + 4, 20, true);           // version made by
      view.setUint16(offset + 6, 20, true);           // version needed
      view.setUint16(offset + 8, 0x0800, true);
      view.setUint16(offset + 10, 0, true);           // STORE
      view.setUint16(offset + 12, stamp.time, true);
      view.setUint16(offset + 14, stamp.date, true);
      view.setUint32(offset + 16, entry.crc, true);
      view.setUint32(offset + 20, entry.data.length, true);
      view.setUint32(offset + 24, entry.data.length, true);
      view.setUint16(offset + 28, entry.name.length, true);
      view.setUint16(offset + 30, 0, true);
      view.setUint16(offset + 32, 0, true);
      view.setUint16(offset + 34, 0, true);
      view.setUint16(offset + 36, 0, true);
      view.setUint32(offset + 38, 0, true);
      view.setUint32(offset + 42, entry.localOffset, true);
      out.set(entry.name, nameOffset);
      offset = nameOffset + entry.name.length;
    });

    view.setUint32(offset, 0x06054B50, true);         // end of central directory
    view.setUint16(offset + 4, 0, true);
    view.setUint16(offset + 6, 0, true);
    view.setUint16(offset + 8, entries.length, true);
    view.setUint16(offset + 10, entries.length, true);
    view.setUint32(offset + 12, centralSize, true);
    view.setUint32(offset + 16, centralOffset, true);
    view.setUint16(offset + 20, 0, true);
    return out;
  }

  LP.miniZip = { crc32: crc32, createZip: createZip };
})(typeof window !== 'undefined' ? window : globalThis);
