/* LexiPress SourceRefs: NFC, deterministic IDs and code-point DOM selection. */
(function (root) {
  'use strict';
  var LP = root.LEXIPRESS = root.LEXIPRESS || {};
  var WS = '\\u0009-\\u000d\\u0020\\u0085\\u00a0\\u1680\\u2000-\\u200a\\u2028\\u2029\\u202f\\u205f\\u3000';
  var wsStart = new RegExp('^[' + WS + ']+|[' + WS + ']+$', 'g');
  var wsAll = new RegExp('[' + WS + ']+', 'g');
  function normalizeText(value) {
    var text = String(value == null ? '' : value);
    for (var i = 0; i < text.length; i++) {
      var code = text.charCodeAt(i);
      if (code >= 0xd800 && code <= 0xdbff) {
        var next = text.charCodeAt(i + 1);
        if (!(next >= 0xdc00 && next <= 0xdfff)) throw new Error('unpaired surrogate');
        i++;
      } else if (code >= 0xdc00 && code <= 0xdfff) throw new Error('unpaired surrogate');
    }
    return text.replace(/\r\n/g, '\n').replace(/\r/g, '\n').normalize('NFC');
  }
  function normalizeLemma(value) {
    return normalizeText(value).replace(wsStart, '').replace(wsAll, ' ').replace(/[A-Z]/g, function (c) { return c.toLowerCase(); });
  }
  function codePoints(value) { return Array.from(normalizeText(value)); }
  function codepointLength(value) { return codePoints(value).length; }
  function utf8(value) { return new TextEncoder().encode(value); }
  function fallbackSha256(bytes) {
    var K = [0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2];
    var bitLength = bytes.length * 8, withOne = new Uint8Array((((bytes.length + 9) + 63) >> 6) << 6);
    withOne.set(bytes); withOne[bytes.length] = 0x80;
    var view = new DataView(withOne.buffer), hi = Math.floor(bitLength / 4294967296), lo = bitLength >>> 0;
    view.setUint32(withOne.length - 8, hi); view.setUint32(withOne.length - 4, lo);
    var H = [0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19], w = new Uint32Array(64);
    function rr(x,n) { return (x >>> n) | (x << (32-n)); }
    for (var offset = 0; offset < withOne.length; offset += 64) {
      for (var t = 0; t < 16; t++) w[t] = view.getUint32(offset + t * 4);
      for (t = 16; t < 64; t++) { var s0 = rr(w[t-15],7)^rr(w[t-15],18)^(w[t-15]>>>3), s1 = rr(w[t-2],17)^rr(w[t-2],19)^(w[t-2]>>>10); w[t] = (w[t-16]+s0+w[t-7]+s1)>>>0; }
      var a=H[0],b=H[1],c=H[2],d=H[3],e=H[4],f=H[5],g=H[6],h=H[7];
      for (t=0;t<64;t++) { var S1=rr(e,6)^rr(e,11)^rr(e,25),ch=(e&f)^((~e)&g),temp1=(h+S1+ch+K[t]+w[t])>>>0,S0=rr(a,2)^rr(a,13)^rr(a,22),maj=(a&b)^(a&c)^(b&c),temp2=(S0+maj)>>>0; h=g;g=f;f=e;e=(d+temp1)>>>0;d=c;c=b;b=a;a=(temp1+temp2)>>>0; }
      H[0]=(H[0]+a)>>>0;H[1]=(H[1]+b)>>>0;H[2]=(H[2]+c)>>>0;H[3]=(H[3]+d)>>>0;H[4]=(H[4]+e)>>>0;H[5]=(H[5]+f)>>>0;H[6]=(H[6]+g)>>>0;H[7]=(H[7]+h)>>>0;
    }
    return H.map(function (x) { return x.toString(16).padStart(8,'0'); }).join('');
  }
  async function sha256(value) {
    var bytes = typeof value === 'string' ? utf8(value) : value;
    if (root.crypto && root.crypto.subtle) {
      var digest = await root.crypto.subtle.digest('SHA-256', bytes);
      return Array.from(new Uint8Array(digest)).map(function (b) { return b.toString(16).padStart(2,'0'); }).join('');
    }
    return fallbackSha256(bytes);
  }
  async function stableHash(value) { return sha256(JSON.stringify(value)); }
  async function articleRevision(paragraphs) { return 'ar_' + await stableHash(['lp.article.v1', paragraphs.map(normalizeText)]); }
  async function paragraphUids(paragraphs) {
    var seen = {}, result = [];
    for (var i=0;i<paragraphs.length;i++) { var digest=await sha256(normalizeText(paragraphs[i])); seen[digest]=(seen[digest]||0)+1; result.push('p_'+digest+'_'+seen[digest]); }
    return result;
  }
  async function lexemeId(lemma, language, kind) {
    language=language||'en'; kind=kind||'word'; if(language!=='en'||['word','phrase'].indexOf(kind)<0) throw new Error('unsupported lexeme coordinates');
    var normalized=normalizeLemma(lemma); if(!normalized) throw new Error('empty lemma');
    return 'lx_'+await stableHash(['lp.lexeme.v1',language,kind,normalized]);
  }
  async function contextId(lexeme,articleId,revision,paraUid,start,end) {
    if(!Number.isInteger(start)||!Number.isInteger(end)||!(0<=start&&start<end)) throw new Error('invalid target span');
    return 'ctx_'+await stableHash(['lp.context.v1',lexeme,articleId,revision,paraUid,start,end]);
  }
  async function unanchoredContextId(lexeme,articleId,contextEn,surface) { return 'ctxu_'+await stableHash(['lp.context.unanchored.v1',lexeme,articleId,normalizeText(contextEn),normalizeText(surface)]); }
  async function createAnchor(article,paraIndex,start,end) {
    var paragraphs=(article.paragraphs||[]).map(function(p){return normalizeText(typeof p==='string'?p:p.en);});
    if(!Number.isInteger(paraIndex)||!paragraphs[paraIndex]) throw new Error('invalid paragraph index');
    var chars=Array.from(paragraphs[paraIndex]); if(!Number.isInteger(start)||!Number.isInteger(end)||!(0<=start&&start<end&&end<=chars.length)) throw new Error('invalid source range');
    var uids=await paragraphUids(paragraphs), articleId=article.article_id||article.id;
    return {article_id:articleId,article_revision:await articleRevision(paragraphs),normalizer_version:'nfc-v1',para_uid:uids[paraIndex],para_index:paraIndex,start:start,end:end,quote:chars.slice(start,end).join(''),prefix:chars.slice(Math.max(0,start-32),start).join(''),suffix:chars.slice(end,end+32).join(''),offset_unit:'unicode_codepoint'};
  }
  function makeTargetSpan(anchor,start,end) {
    var chars=Array.from(anchor.quote); if(!Number.isInteger(start)||!Number.isInteger(end)||!(anchor.start<=start&&start<end&&end<=anchor.end)) throw new Error('target must be inside source anchor');
    return {start:start,end:end,surface:chars.slice(start-anchor.start,end-anchor.start).join('')};
  }
  async function validateAnchor(anchor,article) {
    var paragraphs=(article.paragraphs||[]).map(function(p){return normalizeText(typeof p==='string'?p:p.en);}), p=paragraphs[anchor.para_index];
    if(!p||anchor.article_id!==(article.article_id||article.id)||anchor.article_revision!==await articleRevision(paragraphs)) throw new Error('article mismatch');
    if((await paragraphUids(paragraphs))[anchor.para_index]!==anchor.para_uid) throw new Error('paragraph uid mismatch');
    var chars=Array.from(p),quote=chars.slice(anchor.start,anchor.end).join(''); if(quote!==anchor.quote) throw new Error('quote mismatch'); return anchor;
  }
  async function resolveAnchor(old,article) {
    var paragraphs=(article.paragraphs||[]).map(function(p){return normalizeText(typeof p==='string'?p:p.en);});
    if(old.article_revision===await articleRevision(paragraphs)) { try{return {status:'resolved',anchor:await validateAnchor(old,article),previous_anchor:old};}catch(e){} }
    var candidates=[];
    paragraphs.forEach(function(p,index){var chars=Array.from(p),quote=Array.from(old.quote),text=chars.join('');var at=text.indexOf(old.quote);while(at>=0){var before=text.slice(0,at),cp=codepointLength(before),prefix=chars.slice(Math.max(0,cp-32),cp).join(''),suffix=chars.slice(cp+quote.length,cp+quote.length+32).join('');var matches=(!old.prefix||prefix.endsWith(old.prefix))&&(!old.suffix||suffix.startsWith(old.suffix));candidates.push({index:index,start:cp,matches:matches});at=text.indexOf(old.quote,at+old.quote.length);}});
    var unique=candidates.filter(function(c){return c.matches;}); if(unique.length!==1)unique=candidates.length===1?candidates:[];
    if(!unique.length)return {status:'unresolved',anchor:null,previous_anchor:old,candidate_count:candidates.length};
    var c=unique[0];return {status:'relocated',anchor:await createAnchor({article_id:old.article_id,paragraphs:paragraphs},c.index,c.start,c.start+codepointLength(old.quote)),previous_anchor:old};
  }
  function textNodes(para) {
    var doc=para.ownerDocument,walker=doc.createTreeWalker(para,root.NodeFilter?root.NodeFilter.SHOW_TEXT:4),nodes=[],node;
    while((node=walker.nextNode())) {var parent=node.parentElement;if(parent&&parent.closest('.sent-marker,.para-number,[aria-hidden="true"]'))continue;nodes.push(node);} return nodes;
  }
  function paragraphText(para) {return textNodes(para).map(function(n){return n.nodeValue;}).join('');}
  function offsetInParagraph(para,container,offset) {
    var units=0,nodes=textNodes(para),found=false;
    for(var i=0;i<nodes.length;i++) {var node=nodes[i];if(node===container){units+=codepointLength(node.nodeValue.slice(0,offset));found=true;break;}if(node.compareDocumentPosition(container)&node.DOCUMENT_POSITION_CONTAINED_BY){units+=codepointLength(node.nodeValue);continue;}if(node===container||container.contains&&container.contains(node)){units+=codepointLength(node.nodeValue);continue;}units+=codepointLength(node.nodeValue);}
    if(!found&&container.nodeType!==3) {var before=para.ownerDocument.createRange();before.selectNodeContents(para);before.setEnd(container,offset);var ignored=before.cloneContents();var holder=para.ownerDocument.createElement('div');holder.appendChild(ignored);holder.querySelectorAll('.sent-marker,.para-number,[aria-hidden="true"]').forEach(function(n){n.remove();});units=codepointLength(holder.textContent);found=true;}
    if(!found)throw new Error('selection endpoint outside paragraph');return units;
  }
  async function anchorsFromRange(range,article) {
    var startPara=(range.startContainer.nodeType===3?range.startContainer.parentElement:range.startContainer).closest('.para-en'),endPara=(range.endContainer.nodeType===3?range.endContainer.parentElement:range.endContainer).closest('.para-en');
    if(!startPara||!endPara)throw new Error('selection must stay in article text');
    var blocks=Array.from(startPara.ownerDocument.querySelectorAll('.para-block')),startBlock=startPara.closest('.para-block'),endBlock=endPara.closest('.para-block'),a=blocks.indexOf(startBlock),b=blocks.indexOf(endBlock);if(a<0||b<0)throw new Error('unknown paragraph');if(a>b){var t=a;a=b;b=t;}
    var result=[];
    for(var i=a;i<=b;i++){var para=blocks[i].querySelector('.para-en'),paraIndex=Number(blocks[i].dataset.paraIndex),source=article.paragraphs[paraIndex],expected=normalizeText(typeof source==='string'?source:source.en);if(paragraphText(para)!==expected)throw new Error('DOM text differs from study data');var start=i===a?offsetInParagraph(para,range.startContainer,range.startOffset):0,end=i===b?offsetInParagraph(para,range.endContainer,range.endOffset):codepointLength(expected);if(start<end)result.push(await createAnchor(article,paraIndex,start,end));}
    return result;
  }
  function highlightAnchor(anchor) {
    var doc=root.document;if(!doc)return false;var block=doc.querySelector('.para-block[data-para-index="'+anchor.para_index+'"]');if(!block)return false;block.scrollIntoView({behavior:'smooth',block:'center'});block.classList.remove('source-pulse');void block.offsetWidth;block.classList.add('source-pulse');setTimeout(function(){block.classList.remove('source-pulse');},1600);return true;
  }
  LP.sourceRefs={normalizeText:normalizeText,normalizeLemma:normalizeLemma,codePoints:codePoints,codepointLength:codepointLength,sha256:sha256,stableHash:stableHash,articleRevision:articleRevision,paragraphUids:paragraphUids,lexemeId:lexemeId,contextId:contextId,unanchoredContextId:unanchoredContextId,createAnchor:createAnchor,makeTargetSpan:makeTargetSpan,validateAnchor:validateAnchor,resolveAnchor:resolveAnchor,anchorsFromRange:anchorsFromRange,paragraphText:paragraphText,highlightAnchor:highlightAnchor};
})(typeof window!=='undefined'?window:globalThis);
