/* BUG-05 regression: MP3 available => click/dblclick only use LP.podcast.seekPara. */
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function makeEl(attrs = {}) {
  const classes = new Set();
  const listeners = new Map();
  const el = {
    attrs,
    dataset: {},
    textContent: attrs.textContent || '',
    hidden: false,
    style: {},
    checked: false,
    closest(sel) { return (this.closestMap && this.closestMap[sel]) || null; },
    getAttribute(name) { return Object.prototype.hasOwnProperty.call(this.attrs, name) ? this.attrs[name] : null; },
    setAttribute(name, value) { this.attrs[name] = String(value); },
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, []);
      listeners.get(type).push(fn);
    },
    fire(type, event) { (listeners.get(type) || []).forEach(fn => fn(event)); },
    classList: {
      add(c) { classes.add(c); },
      remove(c) { classes.delete(c); },
      contains(c) { return classes.has(c); },
      toggle(c, force) {
        const on = force === undefined ? !classes.has(c) : Boolean(force);
        if (on) classes.add(c); else classes.delete(c);
        return on;
      }
    },
    querySelector(sel) { return (this._query && this._query[sel]) || null; },
    querySelectorAll(sel) { return (this._queryAll && this._queryAll[sel]) || []; },
    getBoundingClientRect() { return { top: 0, bottom: 100 }; },
    scrollIntoView() { el.scrolled = true; }
  };
  return el;
}

const body = makeEl({ 'data-article-id': 'fixture' });
const blocks = [makeEl({ 'data-para-index': '0' }), makeEl({ 'data-para-index': '1' })];
blocks.forEach(block => { block.closestMap = { '.para-block': block }; });
body._queryAll = { '.para-block': blocks };

const bar = makeEl();
const audio = makeEl({ src: '/LexiPress/audio/fixture.mp3' });
audio.paused = true;
audio.currentTime = 0;
audio.duration = 10;
audio.playCount = 0;
audio.play = function () { audio.paused = false; audio.playCount++; return Promise.resolve(); };
audio.pause = function () { audio.paused = true; };

const articleData = makeEl({
  textContent: JSON.stringify({
    audio_segments: [
      { para_index: 0, start_sec: 0, end_sec: 3 },
      { para_index: 1, start_sec: 3, end_sec: 7 }
    ],
    audio_duration_sec: 7
  })
});

const listenBar = makeEl();
const toggleListen = makeEl();
const docListeners = new Map();
const doc = {
  readyState: 'loading',
  documentElement: makeEl(),
  addEventListener(type, fn) {
    if (!docListeners.has(type)) docListeners.set(type, []);
    docListeners.get(type).push(fn);
  },
  querySelector(sel) {
    return {
      '[data-role="article-body"]': body,
      '[data-role="podcast-bar"]': bar,
      '[data-role="podcast-audio"]': audio,
      '[data-role="article-data"]': articleData,
      '[data-role="listen-bar"]': listenBar,
      '[data-action="toggle-listen"]': toggleListen
    }[sel] || null;
  },
  querySelectorAll() { return []; }
};

const speech = {
  speakCalls: 0,
  cancelCalls: 0,
  speak() { speech.speakCalls++; },
  cancel() { speech.cancelCalls++; },
  pause() {},
  resume() {}
};
const win = {
  speechSynthesis: speech,
  MediaMetadata: undefined,
  addEventListener() {}
};
const context = {
  window: win,
  document: doc,
  navigator: {},
  speechSynthesis: speech,
  localStorage: { getItem() { return null; }, setItem() {} },
  innerWidth: 1280,
  scrollY: 0,
  Date, Promise, setTimeout, clearTimeout,
  Map, Set, JSON, Math, Number, String, Array, Object, console
};
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, '../templates/site/static/js/reader.js'), 'utf8'),
  context
);

const LP = win.LEXIPRESS;
assert.equal(typeof LP.PodcastPlayer, 'function');
assert.equal(typeof LP.ReadAlongController, 'function');
LP.toast = () => {};

const player = new LP.PodcastPlayer();
assert.equal(player.available, true);
const seekCalls = [];
const originalSeek = player.seekPara.bind(player);
player.seekPara = (index) => { seekCalls.push(index); originalSeek(index); };
LP.podcast = player;
LP.readAlong = new LP.ReadAlongController();

const preventCalls = [];
function clickEvent(target) {
  return { target, preventDefault() { preventCalls.push(true); }, stopPropagation() {} };
}
function fireDocumentClick(target) {
  (docListeners.get('click') || []).forEach(fn => fn(clickEvent(target)));
}
function fireBody(type, target) {
  body.fire(type, clickEvent(target));
}

// 关闭自动跟随也不得阻止手动点段跳播。
player.follow = false;
const listenButton = makeEl({ 'data-action': 'listen-para' });
listenButton.closestMap = {
  '[data-action="listen-para"]': listenButton,
  '[data-action="podcast-seek-para"]': null,
  '.para-block': blocks[1]
};
fireDocumentClick(listenButton);
fireBody('click', listenButton);
assert.deepEqual(seekCalls, [1]);
assert.equal(speech.speakCalls, 0, '不得启动浏览器语音朗读');

// 双击段落走同一条 MP3 跳播路径。
fireBody('dblclick', blocks[1]);
assert.deepEqual(seekCalls, [1, 1]);
assert.equal(speech.speakCalls, 0, '双击段落不得触发 speechSynthesis');
assert.ok(audio.playCount >= 2);
assert.equal(audio.currentTime, 3);

console.log('2 reader audio regression checks passed');
