const fs=require('fs'),vm=require('vm'),assert=require('assert');const {webcrypto}=require('crypto');const {TextEncoder,TextDecoder}=require('util');
const context={console,crypto:webcrypto,TextEncoder,TextDecoder,Intl,setTimeout,clearTimeout};context.window=context;context.globalThis=context;vm.createContext(context);
['source-refs.js','learning-core.js','card-layout.js'].forEach(f=>vm.runInContext(fs.readFileSync('templates/site/static/js/'+f,'utf8'),context));
const layout=context.LEXIPRESS.cardLayout;let checks=0;function check(name,value){assert(value,name);checks++;console.log('✓ '+name);}
const ctx={font:'',measureText(text){return {width:Array.from(text).reduce((n,c)=>n+(/[\u4e00-\u9fff]/.test(c)?16:8),0)};}};
function block(type,snapshot){return {id:Math.random().toString(36).slice(2),type,article_id:'a',source_ref:{},snapshot,display:{},enabled:true};}
function doc(blocks){return {schema_version:1,id:'12345678-abcd',mode:'recap',title:'A very long reading card title that wraps across lines',articles:[{article_id:'a',title:'Article',source:'Journal',original_url:'https://example.org/a'}],blocks,template:'editorial-paper',renderer_version:'canvas-v1',layout:{logical_width:540,export_width:1080,font_size:'m',language:'bilingual',page_height:3072},privacy:{include_reflection:false,include_full_chat:false},created_at:'',updated_at:'',rev:null};}
const graphemes=layout.graphemes('Cafe\u0301 😀👨‍👩‍👧‍👦 🇨🇳');check('grapheme fallback preserves combining marks and emoji sequences',graphemes.includes('e\u0301')&&graphemes.includes('😀')&&graphemes.includes('👨‍👩‍👧‍👦')&&graphemes.includes('🇨🇳'));
let model=layout.layoutDocument(doc([block('excerpt',{en:'A https://example.org/'+('x'.repeat(300))+' ending',zh:'中文标点，组合音标 Cafe\u0301 😀。'})]),ctx);
check('long URL and CJK wrap within measured width',model.pages.every(p=>p.items.every(b=>b.lines.every(l=>l.width<=476))));
const longBlocks=[];for(let i=0;i<200;i++)longBlocks.push(block('excerpt',{en:'Paragraph '+i+' '+('attention architecture '.repeat(12)),zh:i%2?'':'本段暂无译文'}));for(let i=0;i<50;i++)longBlocks.push(block('vocab_context',{lemma:'word'+i,meaning_zh:'释义'+i,context_en:'A selected context for word'+i+'.'}));
model=layout.layoutDocument(doc(longBlocks),ctx);const flattened=model.pages.flatMap(p=>p.items.flatMap(b=>b.lines.flatMap(l=>l.runs.map(r=>r.text)))).join('');
check('200 paragraphs and 50 selected words paginate without blank pages',model.pages.length>10&&model.pages.every(p=>p.items.length>0));
check('all enabled content reaches page layout',longBlocks.every(b=>flattened.includes((b.snapshot.lemma||b.snapshot.en).slice(0,20))));
check('1080 output uses scale two and fixed page height',model.pages.every(p=>p.width===1080&&p.height===3072&&p.scale===2));
const small=layout.normalizeCardDocument(doc(longBlocks));small.layout.export_width=720;const smallModel=layout.layoutDocument(small,ctx);check('720 output is independent of device pixel ratio',smallModel.pages.every(p=>p.width===720&&p.scale===4/3));
const privateDoc=doc([block('reflection',{text:'private note'}),block('excerpt',{en:'public quote',zh:''})]);model=layout.layoutDocument(privateDoc,ctx);check('private reflection is excluded by default',!model.text.includes('private note')&&model.text.includes('public quote'));
privateDoc.privacy.include_reflection=true;model=layout.layoutDocument(privateDoc,ctx);check('explicit reflection opt-in is rendered',model.text.includes('private note'));
const edited=doc([block('excerpt',{en:'my paraphrase',provenance:'personal_paraphrase',zh:''})]);check('edited quote is labelled personal paraphrase',layout.layoutDocument(edited,ctx).text.includes('个人改写'));
const malicious=doc([block('excerpt',{en:'<img src=x onerror=alert(1)>',zh:''})]);malicious.extra=JSON.parse('{"__proto__":{"polluted":true}}');assert.throws(()=>layout.normalizeCardDocument(malicious));checks++;console.log('✓ dangerous draft keys are rejected');
const six=doc([block('excerpt',{en:'x',zh:''})]);six.articles=Array.from({length:6},(_,i)=>({article_id:'a'+i}));assert.throws(()=>layout.normalizeCardDocument(six));checks++;console.log('✓ sixth article exceeds product limit');
const noZhDoc=doc([block('excerpt',{en:'English paragraph without translation.',zh:''}),block('excerpt',{en:'![cover](https://example.org/a.jpg)',zh:''})]);const noZhModel=layout.layoutDocument(noZhDoc,ctx);check('empty zh omits placeholder spam and skips raw markdown images',!noZhModel.text.includes('暂无译文')&&!noZhModel.text.includes('https://example.org/a.jpg'));
// v2.6 Phase 3 · 社媒画幅预设：旧草稿 3072/6000 与新 1080/1440/1920 全部兼容
const presetCases = [
  { key: 'xhs', width: 1080, height: 1440 },
  { key: 'douyin', width: 1080, height: 1920 },
  { key: 'square', width: 1080, height: 1080 },
  { key: 'long', width: 1080, height: 3072 },
  { key: 'ultra', width: 1080, height: 6000 }
];
presetCases.forEach(function (preset) {
  const card = doc([block('excerpt', { en: 'A short social card paragraph.', zh: '一张社媒精读卡。' })]);
  card.layout.export_width = layout.presets[preset.key].export_width;
  card.layout.page_height = layout.presets[preset.key].page_height;
  const presetModel = layout.layoutDocument(layout.normalizeCardDocument(card), ctx);
  check(preset.key + ' preset renders ' + preset.width + 'x' + preset.height,
    presetModel.pages.every(p => p.width === preset.width && p.height === preset.height));
});
const legacyDraft = doc([block('excerpt', { en: 'legacy draft', zh: '' })]);
delete legacyDraft.layout.cover_slide;
check('legacy draft without cover_slide defaults to false', layout.normalizeCardDocument(legacyDraft).layout.cover_slide === false);

const coverDoc = doc([block('excerpt', { en: 'Content paragraph after cover.', zh: '封面之后是正文。' })]);
coverDoc.layout.cover_slide = true;
coverDoc.metadata = { cover_src: '/LexiPress/media/demo/cover.webp' };
const coverModel = layout.layoutDocument(layout.normalizeCardDocument(coverDoc), ctx);
check('cover_slide=true inserts a standalone first page', coverModel.pages.length === 2 && coverModel.pages[0].cover === true && coverModel.pages[0].items.length === 0);
check('cover page shares the selected social ratio', coverModel.pages[0].width === 1080 && coverModel.pages[0].height === 3072 && coverModel.pages[1].index === 1 && coverModel.pages[1].total === 2);
check('cover source metadata survives normalization', layout.normalizeCardDocument(coverDoc).metadata.cover_src === '/LexiPress/media/demo/cover.webp');
const noCoverModel = layout.layoutDocument(layout.normalizeCardDocument(doc([block('excerpt', { en: 'plain', zh: '' })])), ctx);
check('default export keeps the original page count', !noCoverModel.pages.some(p => p.cover));

// ---------------------------------------------------------------------------
// v2.9 · 运营卡片（creator_mode）专属能力
// ---------------------------------------------------------------------------
check('creator_mode defaults to false for legacy drafts', layout.normalizeCardDocument(doc([])).layout.creator_mode === false);
check('cover_title_zh defaults to empty string', layout.normalizeCardDocument(doc([])).cover_title_zh === '');

const creatorDoc = doc([
  block('overview', { summary_zh: '中文导读正文，绝不含链接。', takeaways: ['要点一', '要点二'] }),
  block('vocab_context', { lemma: 'counterexample', meaning_zh: '反例', context_en: 'Anthropic found a counterexample that settled it.' }),
  block('excerpt', { en: 'Clean paragraph body.', zh: '干净段落。' }),
  block('review_cta', { title: '今日复习 · 遮住中文，你还记得几个？', words: ['counterexample 反例', 'tumultuous 混乱的'], prompt: '任选 3 个词造句。', footer_tip: '收藏反复磨耳朵 · 配套中英双语播客已同步' })
]);
creatorDoc.layout.creator_mode = true;
creatorDoc.cover_title_zh = 'AI 正在改写数学：一个月内连破三个猜想';
creatorDoc.layout.cover_slide = true;
const creatorModel = layout.layoutDocument(layout.normalizeCardDocument(creatorDoc), ctx);
check('creator_mode survives normalization', layout.normalizeCardDocument(creatorDoc).layout.creator_mode === true);
check('review_cta block renders title, words, prompt and footer tip',
  creatorModel.text.includes('遮住中文') && creatorModel.text.includes('counterexample 反例') && creatorModel.text.includes('配套中英双语播客已同步'));
check('review_cta is treated as a card container',
  creatorModel.blocks.some(b => b.type === 'review_cta' && b.boxed === true));

const vocabDoc = doc([block('vocab_context', { lemma: 'counterexample', meaning_zh: '反例', context_en: 'A clean sentence.', article_title: 'The Long Article Title' })]);
const withSource = layout.layoutDocument(vocabDoc, ctx).text;
vocabDoc.blocks[0].display = { show_source: false };
const withoutSource = layout.layoutDocument(vocabDoc, ctx).text;
check('show_source=false hides the duplicated article title', withSource.includes('The Long Article Title') && !withoutSource.includes('The Long Article Title'));

const dirtyDoc = doc([
  block('overview', { summary_zh: '导读 ![img](https://example.org/wp-content/uploads/a.webp) 正文 https://example.org/x', takeaways: ['要点 ![](https://example.org/i.webp)'] }),
  block('excerpt', { en: 'Inline ![pic](https://example.org/wp-content/uploads/b.webp) paragraph with https://example.org/y inside.', zh: '含 ![](https://example.org/z.webp) 的译文' }),
  block('sentence_analysis', { en: 'A sentence [anchor](https://example.org/s) here.', structure: '主干', zh: '译文' })
]);
const dirtyText = layout.layoutDocument(dirtyDoc, ctx).text;
check('residual markdown images and bare URLs are scrubbed from every block',
  !/https?:\/\//.test(dirtyText) && !dirtyText.includes('![') && !dirtyText.includes('wp-content') && dirtyText.includes('正文') && dirtyText.includes('anchor'));

// v2.9 · 英文词边界折行：绝不把 to / Sweep 拆到两行
const measureEn = text => Array.from(text).reduce((n, c) => n + (/[\u4e00-\u9fff]/.test(c) ? 16 : 8.5), 0);
const wrapped = layout.wrapLines('The AI Avalanche Continues to Sweep Over Math and Beyond', measureEn, 120);
const nonSpaceTokens = layout.tokens('The AI Avalanche Continues to Sweep Over Math and Beyond').filter(t => !/^\s+$/.test(t));
check('word-boundary wrapping keeps "to" and "Sweep" intact',
  wrapped.every(line => !/(^|\s)t$/.test(line) && !/(^|\s)o(\s|$)/.test(line)) &&
  wrapped.some(line => /\bto\b/.test(line)) && wrapped.some(line => /\bSweep\b/.test(line)));
check('wrapped english lines never break inside a word',
  wrapped.every(line => line.split(/\s+/).every(word => nonSpaceTokens.some(t => t.includes(word.replace(/[.,;:]$/, ''))))));
check('every wrapped line fits the measured width', wrapped.every(line => measureEn(line) <= 120));
check('overlong single token still degrades to character splitting',
  layout.wrapLines('x'.repeat(60), measureEn, 100).length > 1);

// v2.9 · 页数预算裁剪优先级：excerpt → sentence_analysis → vocab_context（且至少留 1 词）
const trimBlocks = [
  { type: 'overview' },
  { type: 'vocab_context' }, { type: 'vocab_context' },
  { type: 'sentence_analysis' },
  { type: 'excerpt' }, { type: 'excerpt' },
  { type: 'review_cta' }
];
const trimIdx = layout.nextTrimIndex(trimBlocks);
check('trim priority removes the trailing excerpt first', trimIdx === 5 && trimBlocks[trimIdx].type === 'excerpt');
trimBlocks.splice(trimIdx, 1);
check('second trim still targets excerpts', trimBlocks[layout.nextTrimIndex(trimBlocks)].type === 'excerpt');
trimBlocks.splice(layout.nextTrimIndex(trimBlocks), 1);
check('after excerpts, sentences are trimmed next', trimBlocks[layout.nextTrimIndex(trimBlocks)].type === 'sentence_analysis');
trimBlocks.splice(layout.nextTrimIndex(trimBlocks), 1);
check('vocab is trimmed only after sentences', trimBlocks[layout.nextTrimIndex(trimBlocks)].type === 'vocab_context');
trimBlocks.splice(layout.nextTrimIndex(trimBlocks), 1);
check('the last remaining vocab block is never trimmed', layout.nextTrimIndex(trimBlocks) === -1);

console.log(`\n${checks} card layout checks passed`);
