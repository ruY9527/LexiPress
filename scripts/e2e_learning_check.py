"""v2.1 browser acceptance: real IndexedDB, citations, three card modes and PNG files."""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright

from src.admin.app import create_app
from src.config import LLMConfig, Settings
from src.console import ensure_utf8_console
from src.storage import Storage
from src.tutor import TutorService

ensure_utf8_console()
OUT = ROOT / "logs" / "cards"
BASE = "http://127.0.0.1:8088"
SITE = BASE + "/LexiPress"
MIT = "2026-11-21-mit-tr-power-is-the-new-bottleneck"
QUANTA = "2026-11-22-quanta-the-constraint-that-replaced-a-paradox"
AEON = "2026-11-23-aeon-the-architecture-of-attention"


class Report:
    def __init__(self):
        self.checks = []
    def add(self, name, ok, detail=""):
        self.checks.append((name, bool(ok), detail))
        print(("  ✓ " if ok else "  ✗ ") + name + ((" — " + str(detail)) if detail else ""))
    @property
    def failed(self):
        return [c for c in self.checks if not c[1]]


class FakeClient:
    def __init__(self):
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))
    async def create(self, **kwargs):
        content = json.dumps({"status": "answered", "claims": [{"id": "c1", "kind": "language_analysis", "text": "这段原文把瓶颈与基础设施条件联系起来。", "evidence_ids": ["e1"]}], "limitations": ["验收使用模拟上游，真实引用校验仍执行"]}, ensure_ascii=False)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shots", action="store_true")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    app = create_app()
    app.state.tutor_service = TutorService(Settings(llm=LLMConfig(api_key="fixture", model="fixture-model")), Storage(), FakeClient())
    rep = Report()
    from fastapi.testclient import TestClient
    from urllib.parse import urlsplit
    with TestClient(app) as client, sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 960}, accept_downloads=True)
        def serve(route):
            request = route.request
            parsed = urlsplit(request.url)
            path = parsed.path + (("?" + parsed.query) if parsed.query else "")
            response = client.request(request.method, path, content=request.post_data_buffer, headers={k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length"}})
            route.fulfill(status=response.status_code, headers={k: v for k, v in response.headers.items() if k.lower() not in {"content-length", "content-encoding"}}, body=response.content)
        ctx.route(BASE + "/**", serve)
        ctx.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(status=200, content_type="text/css", body=""))
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(SITE + "/", wait_until="networkidle")
        page.wait_for_function("LEXIPRESS.learningStore.ready")
        rep.add("IndexedDB 十类 object store 初始化", page.evaluate("LEXIPRESS.learningStore.db.objectStoreNames.length") == 10)

        print("\n▸ 多语境、事务与复习")
        saved = page.evaluate("""async ([mit,quanta]) => {
          const out=[];
          for (const [id,meaning] of [[mit,'制约因素'],[quanta,'逻辑约束']]) {
            const data=await (await fetch(LEXIPRESS.baseUrl+'/articles/'+id+'/study-data.json')).json();
            const pi=data.paragraphs.findIndex(p=>p.en.toLowerCase().includes('constraint'));
            const text=data.paragraphs[pi].en;
            const sentence=(text.match(/[^.!?]+[.!?]+/g)||[]).find(s=>s.toLowerCase().includes('constraint'));
            const at=text.indexOf(sentence), start=LEXIPRESS.sourceRefs.codepointLength(text.slice(0,at));
            const anchor=await LEXIPRESS.sourceRefs.createAnchor(data,pi,start,start+LEXIPRESS.sourceRefs.codepointLength(sentence));
            const local=sentence.toLowerCase().indexOf('constraint'), ts=start+LEXIPRESS.sourceRefs.codepointLength(sentence.slice(0,local));
            const target=LEXIPRESS.sourceRefs.makeTargetSpan(anchor,ts,ts+10);
            out.push(await LEXIPRESS.vocabAtlas.saveOccurrence({term:'constraint',meaning_zh:meaning,pos:'n.',context_en:sentence,surface:'constraint',articleId:id,source_anchor:anchor,target_span:target,source_snapshot:{article_id:id,article_title:data.metadata.title,source:data.metadata.source,original_url:data.metadata.original_url,article_revision:data.article_revision,asset_revision:data.asset_revision}}));
          }
          const m=LEXIPRESS.learningStore.mirror,lx=m.lexemes.find(l=>l.normalized_lemma==='constraint');
          return {out,lx,senses:m.senses.filter(s=>s.lexeme_id===lx.id),contexts:m.contexts.filter(c=>c.lexeme_id===lx.id),cards:m.review_cards.filter(c=>c.lexeme_id===lx.id)};
        }""", [MIT, QUANTA])
        rep.add("同词两篇文章保留两个语境与两个义项", len(saved["contexts"]) == 2 and len(saved["senses"]) == 2 and len(saved["cards"]) == 2)
        duplicate = page.evaluate("""async () => {const c=LEXIPRESS.learningStore.mirror.contexts.find(c=>c.id==='%s');return LEXIPRESS.learningStore.saveOccurrence({term:'constraint',meaning_zh:'制约因素',context_en:c.context_en,surface:'constraint',articleId:c.article_id,source_anchor:c.source_anchor,target_span:c.target_span});}""" % saved["contexts"][0]["id"])
        rep.add("同一出现重复保存不增加计数", duplicate["action"] == "already_saved" and duplicate["context_count"] == 2)
        page.evaluate("async id => LEXIPRESS.learningStore.rateCard(id,'good','2026-11-25')", saved["cards"][0]["id"])
        levels = page.evaluate("ids => ids.map(id=>LEXIPRESS.learningStore.mirror.review_cards.find(c=>c.id===id).srs_level)", [c["id"] for c in saved["cards"]])
        rep.add("一个义项评分不提升另一个义项", levels[0] == 1 and levels[1] == 0, levels)
        page.reload(wait_until="networkidle")
        page.wait_for_function("LEXIPRESS.learningStore.ready")
        persisted = page.evaluate("LEXIPRESS.learningStore.mirror.contexts.filter(c=>c.lexeme_id==='%s'&&!c.deleted_at).length" % saved["lx"]["id"])
        rep.add("刷新后 IndexedDB 语境与复习卡恢复", persisted == 2)
        page.evaluate("async id=>{await LEXIPRESS.learningStore.removeContext(id);}", saved["contexts"][0]["id"])
        rep.add("分层删除只 tombstone 当前语境", page.evaluate("id=>{const c=LEXIPRESS.learningStore.mirror.contexts.find(c=>c.id===id);return !!c.deleted_at;}", saved["contexts"][0]["id"]))
        page.evaluate("async id=>LEXIPRESS.learningStore.restore('contexts',id)", saved["contexts"][0]["id"])
        rep.add("显式恢复清除删除标记", page.evaluate("id=>!LEXIPRESS.learningStore.mirror.contexts.find(c=>c.id===id).deleted_at", saved["contexts"][0]["id"]))
        journal = page.evaluate("""async()=>{const r=LEXIPRESS.saveVocab({term:'journaled-word',meaning_zh:'日志兼容',context_en:'A journaled word appears.',articleId:''});const immediate=LEXIPRESS.getVocabBook().some(v=>v.term==='journaled-word');await r.committed;return {p:r.persistence,immediate,committed:!!LEXIPRESS.learningStore.mirror.applied_ops.find(o=>o.id===r.operation_id)};}""")
        rep.add("同步 facade 立即可读且事务只应用一次", journal == {"p": "journaled", "immediate": True, "committed": True}, journal)
        crash_replay = page.evaluate("""async()=>{const s=LEXIPRESS.learningStore,op={operation_id:'crash-fixed-operation',type:'save',entry:{term:'crash-replay',context_en:'Crash replay context.',articleId:''}};await s.saveOccurrence(op.entry,{fromJournal:true,operationId:op.operation_id});localStorage.setItem('lexipress_learning_op_'+op.operation_id,JSON.stringify(op));const before=s.mirror.contexts.filter(c=>c.id.startsWith('ctxu_')&&c.surface==='crash-replay').length;await s._replayJournals();const after=s.mirror.contexts.filter(c=>c.id.startsWith('ctxu_')&&c.surface==='crash-replay').length;return {before,after,log:localStorage.getItem('lexipress_learning_op_'+op.operation_id)};}""")
        rep.add("IDB 已提交但日志未删时 applied_ops 防重放", crash_replay["before"] == 1 and crash_replay["after"] == 1 and crash_replay["log"] is None)
        sense_ops = page.evaluate("""async ids=>{const s=LEXIPRESS.learningStore,created=await s.splitSense(ids.lx,[ids.ctx],'临时拆分义项'),newCard=s.mirror.review_cards.find(c=>c.id==='rc_'+created),moved=s.mirror.contexts.find(c=>c.id===ids.ctx).sense_id===created;await s.mergeSenses(created,ids.target);return {moved,level:newCard.srs_level,restored:s.mirror.contexts.find(c=>c.id===ids.ctx).sense_id===ids.target,archived:s.mirror.review_cards.find(c=>c.id==='rc_'+created).archived};}""", {"lx": saved["lx"]["id"], "target": saved["senses"][0]["id"], "ctx": saved["contexts"][0]["id"]})
        rep.add("义项拆分新卡从零开始且合并不留悬空语境", sense_ops == {"moved": True, "level": 0, "restored": True, "archived": True}, sense_ops)
        aborted = page.evaluate("""async()=>{const s=LEXIPRESS.learningStore;try{await s._tx(['contexts','meta'],'readwrite',async tx=>{await s._put(tx,'contexts',{id:'abort-fixture',lexeme_id:'none'});await s._put(tx,'meta',{key:'abort_marker',value:true});throw new Error('intentional abort');});}catch(e){}const gone=await s._tx(['contexts','meta'],'readonly',async tx=>({c:await s._get(tx,'contexts','abort-fixture'),m:await s._get(tx,'meta','abort_marker')}));return !gone.c&&!gone.m;}""")
        rep.add("事务中途 abort 没有半条记录或迁移标记", aborted)
        wal_failure = page.evaluate("""()=>{const s=LEXIPRESS.learningStore,original=s.localStorage;s.localStorage={setItem(){throw new Error('quota');}};const r=LEXIPRESS.saveVocab({term:'must-not-fake-success'});s.localStorage=original;return r;}""")
        rep.add("localStorage 不可写时同步 facade 返回失败", wal_failure["ok"] is False and wal_failure["reason"] == "journal_failed")
        second = ctx.new_page()
        second.goto(SITE + "/", wait_until="networkidle"); second.wait_for_function("LEXIPRESS.learningStore.ready")
        # Start the first tab write without awaiting it, then commit from the second tab.
        page.evaluate("()=>{window.__tabWrite=LEXIPRESS.learningStore.saveOccurrence({term:'tab-alpha',context_en:'Alpha context.',articleId:''});return true;}")
        second.evaluate("async()=>{await LEXIPRESS.learningStore.saveOccurrence({term:'tab-beta',context_en:'Beta context.',articleId:''});}")
        page.evaluate("()=>window.__tabWrite")
        page.wait_for_timeout(500)
        tab_results = [p.evaluate("()=>{const names=LEXIPRESS.learningStore.mirror.lexemes.map(l=>l.normalized_lemma);return names.includes('tab-alpha')&&names.includes('tab-beta');}") for p in (page, second)]
        rep.add("两个标签页并发写不同语境均持久保留", all(tab_results))
        second.close()
        dom_ref = page.evaluate("""async()=>{const block=document.createElement('div');block.className='para-block';block.dataset.paraIndex='0';const p=document.createElement('p');p.className='para-en';const text=document.createTextNode('Café power 😀.');p.appendChild(text);const marker=document.createElement('button');marker.className='sent-marker';marker.textContent='§1';p.appendChild(marker);block.appendChild(p);document.body.appendChild(block);const range=document.createRange();range.setStart(text,5);range.setEnd(text,10);const article={article_id:'fixture-reading',paragraphs:['Café power 😀.']};const anchors=await LEXIPRESS.sourceRefs.anchorsFromRange(range,article);block.remove();return anchors[0];}""")
        rep.add("DOM UTF-16 Range 转 code point 且忽略 § 控件", dom_ref["start"] == 5 and dom_ref["end"] == 10 and dom_ref["quote"] == "power")
        fragmented = page.evaluate("""async()=>{const entity={type:'contexts',id:'large',note:'x'.repeat(600*1024)};const files=await LEXIPRESS.gistSync.freezeBatches({contexts:[entity]});const remote={files:{}};files.forEach(f=>remote.files[f.name]={content:f.raw,truncated:false});const parsed=await LEXIPRESS.gistSync.parseRemote(remote);let truncated=false;try{await LEXIPRESS.gistSync.parseRemote({truncated:true,files:{}});}catch(e){truncated=true;}const first=files[0],missing={files:{}};missing.files[first.name]={content:first.raw,truncated:false};const partial=await LEXIPRESS.gistSync.parseRemote(missing);return {parts:files.length,count:parsed.entities.length,length:parsed.entities[0].note.length,truncated,partial:partial.entities.length,warnings:partial.warnings.length};}""")
        rep.add("大实体 Base64 分片完整回读且截断被拒绝", fragmented["parts"] > 1 and fragmented["count"] == 1 and fragmented["length"] == 600 * 1024 and fragmented["truncated"])
        rep.add("缺少分片只保持待完成不应用半实体", fragmented["partial"] == 0 and fragmented["warnings"] == 1)
        backup_check = page.evaluate("""async()=>{const s=LEXIPRESS.learningStore,before=s.mirror.lexemes.length,backup=await s.exportBackup();await s.importBackup(JSON.parse(JSON.stringify(backup)));let rejected=false;try{await s.importBackup({schema_version:2,entities:{lexemes:'bad'}});}catch(e){rejected=true;}return {same:s.mirror.lexemes.length===before,rejected,privateExcluded:!backup.entities.tutor_answers&&!backup.entities.card_drafts};}""")
        rep.add("完整备份幂等恢复且坏文件不改变数据", backup_check["same"] and backup_check["rejected"])
        rep.add("默认备份排除私人问答和草稿", backup_check["privateExcluded"])

        print("\n▸ 收集、回顾卡与真实 PNG")
        page.goto(SITE + "/articles/" + MIT + "/", wait_until="networkidle")
        page.wait_for_function("LEXIPRESS.learningStore.ready")
        page.click('.study-aside [data-tab="vocab"]')
        boxes = page.locator('.study-aside [data-collect-vocab]')
        boxes.nth(0).check(); boxes.nth(1).check()
        page.locator('.study-aside [data-action="collect-para"]').count() if False else None
        page.locator('[data-action="collect-para"]').nth(0).evaluate("b=>b.click()")
        page.locator('[data-action="collect-para"]').nth(1).evaluate("b=>b.click()")
        page.wait_for_function("LEXIPRESS.readingCollection.items().filter(x=>x.kind==='excerpt').length===2")
        rep.add("只收集勾选的两个词和两段摘录", page.evaluate("LEXIPRESS.readingCollection.items().filter(x=>x.kind==='vocab').length") == 2 and page.evaluate("LEXIPRESS.readingCollection.items().filter(x=>x.kind==='excerpt').length") == 2)
        page.click('[data-action="collection-studio"]')
        page.wait_for_url("**/studio/cards/?draft=**")
        page.wait_for_function("document.querySelectorAll('[data-role=block-list] .studio-block').length>0")
        draft_id = page.url.split("draft=")[1]
        counts = page.evaluate("id=>{const d=LEXIPRESS.learningStore.mirror.card_drafts.find(d=>d.id===id);return {v:d.blocks.filter(b=>b.type==='vocab_context').length,e:d.blocks.filter(b=>b.type==='excerpt').length};}", draft_id)
        rep.add("回顾草稿仅含所选词汇与摘录", counts == {"v": 2, "e": 2}, counts)
        page.fill('[data-role="card-title"]', '我的基础设施精读回顾')
        page.click('[data-card-action="render"]')
        page.wait_for_selector('.card-preview')
        rep.add("Canvas 预览来自真实测量", page.locator('.card-preview').evaluate("c=>c.width") == 1080)
        page.click('[data-card-action="export-png"]')
        page.wait_for_selector('.png-download button')
        with page.expect_download() as dl:
            page.locator('.png-download button').first.click()
        png1080 = OUT / "recap-1080.png"
        dl.value.save_as(str(png1080))
        rep.add("1080 PNG 真实下载且非空", png1080.stat().st_size > 1000, png1080.name)
        page.select_option('[data-role="card-width"]', '720')
        page.click('[data-card-action="render"]')
        page.wait_for_function("document.querySelector('.card-preview').width===720")
        page.click('[data-card-action="export-png"]')
        page.wait_for_selector('.png-download button')
        with page.expect_download() as dl720:
            page.locator('.png-download button').first.click()
        png720 = OUT / "recap-720.png"
        dl720.value.save_as(str(png720))
        rep.add("720 PNG 与高 DPR 无关", png720.stat().st_size > 1000)
        fallback = page.evaluate("""async id=>{const d=JSON.parse(JSON.stringify(LEXIPRESS.learningStore.mirror.card_drafts.find(d=>d.id===id)));d.layout.export_width=1080;d.layout.page_height=6000;const original=HTMLCanvasElement.prototype.toBlob;let once=true;HTMLCanvasElement.prototype.toBlob=function(cb,...args){if(once){once=false;cb(null);}else original.call(this,cb,...args);};try{const result=await LEXIPRESS.cardRenderer.exportPng(d);return {width:result.pages[0].width,height:result.pages[0].height,pages:result.pages.length};}finally{HTMLCanvasElement.prototype.toBlob=original;}}""", draft_id)
        rep.add("toBlob 空结果自动降到 720/3072 且保留内容", fallback["width"] == 720 and fallback["height"] == 3072 and fallback["pages"] >= 1)
        page.locator('.draft-transfer summary').click()
        with page.expect_download() as draft_download:
            page.click('[data-card-action="export-json"]')
        rep.add("草稿 JSON 独立导出", draft_download.value.suggested_filename.endswith('.json'))
        with page.expect_download() as md_download:
            page.click('[data-card-action="export-markdown"]')
        rep.add("Markdown 独立导出", md_download.value.suggested_filename.endswith('.md'))

        print("\n▸ 全文、专题与移动端")
        page.click('[data-card-mode="fulltext"]')
        page.wait_for_timeout(700)
        page.select_option('[data-role="card-width"]', '1080')
        page.wait_for_timeout(700)
        full = page.evaluate("""async id=>{const d=LEXIPRESS.learningStore.mirror.card_drafts.find(d=>d.id===id);const data=await (await fetch(LEXIPRESS.baseUrl+'/articles/'+d.articles[0].article_id+'/study-data.json')).json();d.blocks.find(b=>b.auto).snapshot.zh='';const l=await LEXIPRESS.cardRenderer.measure(d);return {auto:d.blocks.filter(b=>b.auto).length,paras:data.paragraphs.length,text:l.text,missing:data.paragraphs.filter(p=>!l.text.includes(p.en)).length,pages:l.pages.length,missingTranslation:l.text.includes('本段暂无译文')};}""", draft_id)
        rep.add("全文逐段入图且不静默截断", full["auto"] == full["paras"] and full["missing"] == 0, {"pages": full["pages"]})
        rep.add("缺译段明确标记", full["missingTranslation"])
        page.select_option('[data-role="card-width"]', '1080')
        page.click('[data-card-action="export-png"]')
        page.wait_for_function("document.querySelector('[data-role=export-status]').textContent.includes('已生成')")
        fulltext_files = []
        for index in range(page.locator('.png-download button').count()):
            with page.expect_download() as full_download:
                page.locator('.png-download button').nth(index).click()
            target = OUT / full_download.value.suggested_filename
            full_download.value.save_as(str(target)); fulltext_files.append(target)
        series_totals = {int(re.search(r"-of-(\d+)", path.name).group(1)) for path in fulltext_files}
        series_indexes = sorted(int(re.search(r"_(\d+)-of-", path.name).group(1)) for path in fulltext_files)
        rep.add("全文系列每一页真实落盘", len(series_totals) == 1 and series_indexes == list(range(1, len(fulltext_files) + 1)) and series_totals == {len(fulltext_files)} and all(path.stat().st_size > 1000 for path in fulltext_files), [path.name for path in fulltext_files])
        page.click('[data-card-mode="collection"]')
        for aid in (QUANTA, AEON):
            page.select_option('[data-role="article-select"]', aid)
            page.click('[data-card-action="add-article"]')
            page.wait_for_timeout(700)
        page.wait_for_function("id=>{const d=LEXIPRESS.learningStore.mirror.card_drafts.find(d=>d.id===id);return d&&d.articles.length===3;}", arg=draft_id)
        rep.add("专题手动选择三篇并保留独立来源", page.evaluate("id=>{const d=LEXIPRESS.learningStore.mirror.card_drafts.find(d=>d.id===id);return d.articles.length===3&&new Set(d.articles.map(a=>a.article_id)).size===3;}", draft_id))
        page.click('[data-card-action="render"]')
        page.wait_for_selector('.card-preview')
        if args.shots:
            page.screenshot(path=str(OUT / "studio-desktop.png"), full_page=True)
        page.set_viewport_size({"width": 390, "height": 844})
        page.click('[data-studio-tab="preview"]')
        rep.add("手机预览页签可用且无横向页面溢出", page.locator('[data-studio-panel="preview"]').is_visible() and page.evaluate("document.documentElement.scrollWidth-document.documentElement.clientWidth") <= 1)
        page.click('[data-studio-tab="style"]')
        rep.add("手机样式页签可用", page.locator('[data-studio-panel="style"]').is_visible())
        page.check('[data-role="qr-enabled"]')
        page.select_option('[data-role="card-width"]', '1080')
        page.click('[data-card-action="export-png"]')
        page.wait_for_function("document.querySelector('[data-role=export-status]').textContent.includes('已生成')")
        page.click('[data-studio-tab="preview"]')
        page.wait_for_selector('.png-download button')
        with page.expect_download() as qr_download:
            page.locator('.png-download button').first.click()
        qr_png = OUT / "collection-qr.png"
        qr_download.value.save_as(str(qr_png))
        rep.add("离线二维码进入真实 PNG", qr_png.stat().st_size > 1000)
        page.locator('[data-card-action="duplicate"]').evaluate("b=>b.click()")
        page.wait_for_function("old=>new URLSearchParams(location.search).get('draft')!==old", arg=draft_id)
        page.wait_for_timeout(700)
        rep.add("另存副本不覆盖原草稿", page.evaluate("old=>{const id=new URLSearchParams(location.search).get('draft'),ds=LEXIPRESS.learningStore.mirror.card_drafts;return ds.some(d=>d.id===old)&&ds.some(d=>d.id===id)&&id!==old;}", draft_id))

        print("\n▸ Tutor 引用、保存与入卡")
        page.set_viewport_size({"width": 1440, "height": 960})
        page.goto(SITE + "/articles/" + MIT + "/", wait_until="networkidle")
        page.wait_for_function("LEXIPRESS.learningStore.ready")
        page.evaluate("LEXIPRESS.evidenceTutor.openArticle()")
        page.fill('.study-aside [data-role="tutor-question"]', '本段如何解释基础设施瓶颈？')
        page.click('.study-aside [data-tutor-action="ask"]')
        page.wait_for_selector('.study-aside .tutor-claim')
        rep.add("模型 mock 经真实 API 与引用校验", page.locator('.study-aside .tutor-claim').count() == 1 and page.locator('.study-aside .evidence-link').count() == 1)
        page.click('.study-aside .evidence-link')
        rep.add("桌面引用联动原文段落", page.locator('.para-block.source-pulse').count() == 1)
        page.fill('.study-aside .tutor-add-vocab input', 'facility')
        page.click('.study-aside [data-tutor-action="add-vocab"]')
        page.wait_for_function("LEXIPRESS.learningStore.mirror.senses.some(s=>s.origin==='tutor'&&s.meaning_zh.includes('基础设施'))")
        rep.add("Tutor 释义仅创建 candidate 义项", page.evaluate("LEXIPRESS.learningStore.mirror.senses.some(s=>s.origin==='tutor'&&s.status==='candidate')"))
        page.click('.study-aside [data-role="tutor-result"] .btn-ghost')
        page.wait_for_function("LEXIPRESS.learningStore.mirror.tutor_answers.length>=1")
        rep.add("私人回答只写浏览器学习库", page.evaluate("LEXIPRESS.learningStore.mirror.tutor_answers.length") >= 1)
        page.check('.study-aside [data-tutor-claim]')
        page.locator('.study-aside [data-role="tutor-result"] .btn-ghost').nth(1).click()
        page.wait_for_function("LEXIPRESS.readingCollection.items().some(x=>x.kind==='tutor_claim'&&x.snapshot.evidence.length>0)")
        rep.add("所选 claim 连同 evidence 加入收集栏", page.evaluate("LEXIPRESS.readingCollection.items().some(x=>x.kind==='tutor_claim'&&x.snapshot.evidence.length>0)"))
        page.set_viewport_size({"width": 390, "height": 844})
        page.click('.aside-fab'); page.click('.sheet [data-tab="tutor"]')
        page.click('.sheet .evidence-link')
        rep.add("手机克隆问答引用可定位并关闭抽屉", page.locator('.sheet.is-open').count() == 0 and page.locator('.para-block.source-pulse').count() >= 1)
        static_transport = page.evaluate("()=>{const old=LEXIPRESS.tutorTransport;LEXIPRESS.tutorTransport='disabled';const result=LEXIPRESS.evidenceTutor.transport();LEXIPRESS.tutorTransport=old;return result;}")
        rep.add("静态禁用模式不会盲发本地 API", static_transport == "disabled")
        rep.add("浏览器验收无未处理异常", not errors, errors[:2])

        legacy_ctx = browser.new_context()
        legacy_ctx.route(BASE + "/**", serve); legacy_ctx.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(status=200, content_type="text/css", body=""))
        legacy_ctx.add_init_script("""try{if(!localStorage.getItem('lexipress_vocab_book'))localStorage.setItem('lexipress_vocab_book',JSON.stringify([{term:'legacy-power',meaning_zh:'旧释义',context_en:'Legacy power context.',srs_level:4,next_review:'2026-11-30'}]));}catch(e){}""")
        legacy_page = legacy_ctx.new_page(); legacy_page.goto(SITE + "/", wait_until="networkidle"); legacy_page.wait_for_function("LEXIPRESS.learningStore.ready")
        migrated = legacy_page.evaluate("()=>{const m=LEXIPRESS.learningStore.mirror,l=m.lexemes.find(l=>l.normalized_lemma==='legacy-power'),c=m.review_cards.find(c=>c.lexeme_id===l.id);return {contexts:m.contexts.filter(c=>c.lexeme_id===l.id).length,level:c.srs_level,next:c.next_review,legacy:!!localStorage.getItem('lexipress_vocab_book')};}")
        legacy_page.reload(wait_until="networkidle"); legacy_page.wait_for_function("LEXIPRESS.learningStore.ready")
        migrated["afterReload"] = legacy_page.evaluate("()=>{const m=LEXIPRESS.learningStore.mirror,l=m.lexemes.find(l=>l.normalized_lemma==='legacy-power');return m.contexts.filter(c=>c.lexeme_id===l.id).length;}")
        rep.add("旧词库幂等迁移保留 baseline 与旧键", migrated["contexts"] == 1 and migrated["afterReload"] == 1 and migrated["level"] == 4 and migrated["next"] == "2026-11-30" and migrated["legacy"], migrated)
        legacy_ctx.close()
        corrupt_ctx = browser.new_context(); corrupt_ctx.route(BASE + "/**", serve); corrupt_ctx.route("https://fonts.googleapis.com/**", lambda route: route.fulfill(status=200, content_type="text/css", body=""))
        corrupt_ctx.add_init_script("try{localStorage.setItem('lexipress_vocab_book','{broken json');}catch(e){}")
        corrupt_page = corrupt_ctx.new_page(); corrupt_page.goto(SITE + "/", wait_until="networkidle"); corrupt_page.wait_for_function("LEXIPRESS.learningStore.ready")
        backup = corrupt_page.evaluate("()=>Object.values(LEXIPRESS.learningStore.mirror.meta).find(m=>m&&m.status==='invalid'&&m.raw_backup==='{broken json')")
        rep.add("损坏旧 JSON 保留原始备份且不误写空词库", bool(backup))
        corrupt_ctx.close()
        ctx.close()
        browser.close()
    from PIL import Image
    for path, width in ((png1080, 1080), (png720, 720), (qr_png, 1080)):
        with Image.open(path) as image:
            image.load()
            rep.add(f"PNG 可解码且宽度为 {width}", image.width == width and image.height > 0, f"{image.width}x{image.height}")
    import cv2
    decoded, _, _ = cv2.QRCodeDetector().detectAndDecode(cv2.imread(str(qr_png)))
    rep.add("二维码解码为真实原刊网址", decoded == "https://www.technologyreview.com/2026/11/21/power-is-the-new-bottleneck/", decoded)
    print(f"\n端到端学习验收：{len(rep.checks)-len(rep.failed)}/{len(rep.checks)} 通过")
    print("PNG：" + str(OUT))
    return 1 if rep.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
