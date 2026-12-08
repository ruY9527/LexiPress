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
console.log(`\n${checks} card layout checks passed`);
