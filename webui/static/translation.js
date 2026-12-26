'use strict';

// The visible editor belongs to exactly one revision, either OCR or Chinese.
let zhView=false, trPlan=null, dismissedJob=null, stoppingJob=null;
const dismissedReview=new Set();
let reviewDetailsKey='';
const translating=(job=state.translation)=>job?.status==='running'||job?.status==='stopping';
const pageRecord=()=>({url:base()+(zhView?'/translation/':'/text/')+page,revision:0});
const outputCount=(items,zh)=>items.reduce((n,d)=>n+(zh?d.translated||0:d.done),0);

// The live draft has a separate DOM node and never touches the revision, editor,
// copy or export paths. Keep listening across page changes in a group.
let liveTranslation=null;
function showingTranslationDraft(){
  return !!liveTranslation && !liveTranslation.box.hidden;
}
function paintTranslationDraft(){
  const v=liveTranslation;
  if(!v)return;
  const visible=zhView&&v.token===id&&v.number===page&&v.text.length>0&&
    !active?.dirty&&!active?.saving&&!offline;
  if(!visible){
    if(!v.box.hidden){
      v.box.hidden=true;
      if(active?.revision)stats();
    }
    return;
  }
  $('empty').hidden=paper.hidden=editor.hidden=$('staleTranslation').hidden=true;
  for(const k of ['preview','code','copy'])$(k).disabled=true;
  $('stats').textContent=v.repair?'实时译文 · 正在核对公式与格式':'实时译文 · 完成后排版';
  $('savePage').hidden=$('savePage').disabled=true;
  $('saveState').textContent='尚未保存';
  $('saveState').title='停止任务将丢弃本页草稿，原有译文保留';
  if(v.box.hidden){
    v.box.hidden=false;
    v.output.data=v.text;
    content.scrollTop=content.scrollHeight;
  }
}
function typeTranslationDraft(v){
  if(v!==liveTranslation)return;
  v.timer=null;
  const node=v.output;
  if(!v.text.startsWith(node.data))node.data='';
  const left=v.text.slice(node.length);
  if(!left||v.box.hidden)return;
  const bottom=content.scrollHeight-content.clientHeight-content.scrollTop<52;
  if(document.hidden||left.length>28||matchMedia('(prefers-reduced-motion: reduce)').matches){
    node.data=v.text;
  }else{
    node.appendData(Array.from(left).slice(0,Math.ceil(left.length/6)).join(''));
  }
  if(bottom)content.scrollTop=content.scrollHeight;
  if(node.length<v.text.length)v.timer=setTimeout(()=>typeTranslationDraft(v),36);
}
function watchTranslationDraft(job){
  const running=job?.status==='running'&&job.id!==stoppingJob&&!quitting;
  if(liveTranslation&&(!running||liveTranslation.id!==job.id)){
    const v=liveTranslation;
    liveTranslation=null;
    v.source.close();clearTimeout(v.timer);v.box.remove();
    if(active?.revision&&!v.box.hidden)stats();
  }
  if(!running||liveTranslation||!window.EventSource)return;
  const box=make('article','paper');
  box.hidden=true;box.id='translationDraft';box.setAttribute('aria-label','实时译文草稿');
  const output=document.createTextNode('');
  box.append(output);content.append(box);
  const source=new EventSource('/api/translation/'+job.id+'/stream');
  const v=liveTranslation={id:job.id,source,box,output,text:'',timer:null};
  source.onmessage=e=>{
    if(liveTranslation!==v)return;
    const patch=JSON.parse(e.data);
    const changed=patch.repair!==v.repair;
    v.repair=patch.repair;
    v.token=patch.token;v.number=patch.number;
    v.text=patch.reset?patch.text:v.text+patch.text;
    if(patch.reset||changed||(v.box.hidden&&zhView&&v.token===id&&v.number===page&&
      !active?.dirty&&!active?.saving&&!offline))paint();
    if(!v.timer)typeTranslationDraft(v);
  };
  source.addEventListener('end',()=>{
    source.close();
    if(liveTranslation===v)ui(()=>update())();
  });
}

async function changeVersion(zh){
  const old=active;
  if(!old||zh===zhView)return;
  await flush();
  if(old!==active)return;
  const paneElm=pane==='code'?editor:content;
  const pos=paneElm.scrollTop/Math.max(1,paneElm.scrollHeight-paneElm.clientHeight);
  zhView=zh;
  const record=active=pageRecord();
  editor.value='';paper.replaceChildren();paint();
  await loadText();
  if(active===record)paneElm.scrollTop=pos*Math.max(0,paneElm.scrollHeight-paneElm.clientHeight);
}

function paintTranslation(d,rows){
  const job=state.translation, running=translating();
  watchTranslationDraft(job);
  const stopping=running&&(job.status==='stopping'||job.id===stoppingJob);
  const problem=job?.status==='error'&&job.id!==dismissedJob&&rows.some(x=>job.ids.includes(x.id));
  const bar=$('translationNotice');
  bar.hidden=offline||(!running&&!problem);
  if(!bar.hidden){
    const current=state.docs.find(x=>x.id===job.token);
    const group=job.ids.length>1;
    const unit=group&&job.ids.every(id=>state.docs.find(x=>x.id===id)?.kind==='image')?'张':'页';
    const pos=job.ids.indexOf(job.token)+1;
    const target=unit==='张'?'第 '+pos+' 张':(group?'第 '+pos+' 份 · ':'')+'第 '+job.number+' 页';
    const jobName=paperPrefs?.profiles[job.discipline]?.name;
    const prefix=jobName&&job.discipline!==paperPrefs.discipline?jobName+' · ':'';
    const activity=prefix+(stopping?'正在停止翻译':job.waiting?'等待'+target+'原文':'正在翻译'+target);
    const stats=state.stats?.find(x=>x.id===job.metrics_id);
    paintPageProgress(bar,'翻译',{done:job.done,total:job.total,unit,elapsed:stats?.elapsed,activity,
      problem:problem?'翻译未完成 · '+job.error:'',hint:current?current.name+' · '+target:''});
    $('dismissTranslationError').hidden=!problem;
    const jump=bar.querySelector('.activity');
    jump.tabIndex=running&&!stopping?0:-1;
    jump.title=running&&!stopping?'查看实时译文 · '+(jobName?jobName+' · ':'')+(current?.name||target):'';
  }
  $('sourceConflict').hidden=!d||zhView||!active?.conflict;
  const notes=active?.warnings??[];
  const notices=active?.notices??[];
  const reviewItems=active?.review_items??[];
  const joined=active?.joined_into;
  const revision=active?.revision||0;
  const reviewKey=kind=>id+':'+page+':'+revision+':'+kind;
  const usable=!!d&&zhView&&!!active?.revision&&!active.stale&&!active.dirty&&!showingTranslationDraft();
  const joinBar=$('joinNotice'),checkBar=$('checkNotice'),details=$('reviewDetailsPanel');
  const joinVisible=usable&&joined&&!dismissedReview.has(reviewKey('join'));
  joinBar.hidden=!joinVisible;
  if(joinVisible){
    const text=(active?.empty?'本页译文已全部合并到第 ':'本页部分译文已合并到第 ')+joined+' 页';
    joinBar.querySelector('span').textContent=text;
    joinBar.title=text;
    $('reviewPrev').textContent='查看第 '+joined+' 页';
    $('reviewPrev').title='打开第 '+joined+' 页查看本页合并过去的译文';
  }
  const hasReview=notes.length>0||notices.length>0;
  const checkVisible=usable&&hasReview&&!dismissedReview.has(reviewKey('check'));
  checkBar.hidden=!checkVisible;
  if(checkVisible){
    let summary;
    if(notes.length&&notices.length)summary='有 '+notices.length+' 处未通过自动校验，另有 '+notes.length+' 个可能漏译词，请核对';
    else if(notices.length)summary='有 '+notices.length+' 处未通过自动校验，已保留原文';
    else summary='发现 '+notes.length+' 个可能漏译词，请核对';
    checkBar.querySelector('span').textContent=summary;
    checkBar.title=summary;
    $('reviewWord').hidden=!notes.length;
    $('reviewWord').textContent='定位漏词';
    $('reviewWord').title='切到预览并定位到可能漏译的词';
    $('reviewCheck').hidden=!notices.length;
    $('reviewCheck').textContent='定位校验';
    $('reviewCheck').title='切到预览并定位到未通过校验、保留原文的段落';
    const opened=reviewDetailsKey===reviewKey('check');
    $('reviewDetails').textContent=opened?'收起详情':'详情';
    $('reviewDetails').setAttribute('aria-expanded',String(opened));
    $('reviewDetails').title=opened?'收起校验详情':'查看未通过校验的原因与位置';
    details.hidden=!opened;
    if(opened)paintReviewDetails(notes,notices,reviewItems);
  }else{
    $('reviewDetails').setAttribute('aria-expanded','false');
    details.hidden=true;
  }
  if(!d)return;
  const btn=$('translate');
  btn.disabled=offline||stopping||(!running&&runningAction);
  btn.className=running?'outline danger':'primary';
  btn.innerHTML=running?icon('stop')+(stopping?'停止中':'停止翻译'):icon('lang')+'翻译';
  btn.setAttribute('aria-haspopup',running?'false':'dialog');
  btn.title=running?'停止当前翻译任务，保留已完成的译文':'翻译或使用已保存的原文重新翻译';
  $('originalText').setAttribute('aria-pressed',String(!zhView));
  $('translatedText').setAttribute('aria-pressed',String(zhView));
  $('translatedText').classList.toggle('hasResult',!!d.translated);
  $('translatedText').title=d.translated?'已翻译 '+d.translated+' / '+d.pages+' 页':'查看中文译文';
  $('mobile').lastElementChild.textContent=zhView?'中文译文':'识别结果';
  $('staleTranslation').hidden=!(zhView&&active?.stale);
  $('refreshTranslation').disabled=running||offline;
  $('translateEmpty').hidden=true;
  editor.readOnly=!!active?.stale;
  editor.setAttribute('aria-label',zhView?'中文译文 Markdown 编辑器':'Markdown 编辑器');
  $('copy').title=zhView?'复制本页译文 Markdown':'复制本页 Markdown';
  $('copy').setAttribute('aria-label',$('copy').title);
}

function paintReviewDetails(notes,notices,reviewItems){
  const panel=$('reviewDetailsPanel');
  panel.replaceChildren();
  const group=(title,extraClass)=>{
    const box=document.createElement('div');box.className='detailGroup '+extraClass;
    const heading=document.createElement('div');heading.className='detailTitle';heading.textContent=title;
    box.append(heading);return box;
  };
  if(notes.length){
    const box=group('可能漏译的词（'+notes.length+' 个）','detailWarnings');
    const words=document.createElement('p');words.className='detailWords';words.textContent=notes.join('、');
    box.append(words);panel.append(box);
  }
  if(notices.length){
    const box=group('未通过自动校验（'+notices.length+' 处，原文已保留）','detailChecks');
    const items=reviewItems.filter(item=>item&&(item.reason||item.locator));
    if(items.length){
      items.forEach((item,index)=>{
        const row=document.createElement('div');row.className='detailRow';
        const text=document.createElement('div');text.className='detailText';
        const reason=document.createElement('div');reason.className='detailReason';reason.textContent=item.reason||'未通过自动校验';
        text.append(reason);
        if(item.locator){
          const location=document.createElement('div');location.className='detailLocator';
          location.textContent=item.locator;location.title=item.locator;text.append(location);
        }
        const locate=document.createElement('button');locate.type='button';locate.className='text';
        locate.dataset.reviewIndex=String(index);locate.textContent='定位';
        locate.title='在预览中定位这处保留原文的段落';
        row.append(text,locate);box.append(row);
      });
    }else{
      for(const notice of notices){
        const row=document.createElement('div');row.className='detailLocator';row.textContent=notice;box.append(row);
      }
    }
    panel.append(box);
  }
}

let locateTimer=0;
function previewLocateBlocks(){
  // OCR often emits centered table/figure labels as bare top-level <div>
  // blocks. They are real preview targets even though they are not prose tags.
  const selector='p,li,td,th,h1,h2,h3,h4,h5,h6,blockquote,.paper-block,.paper>div';
  return [...paper.querySelectorAll(selector)].filter(el=>!el.closest('svg')&&
    ![...el.children].some(child=>child.matches('p,li,td,th,h1,h2,h3,h4,h5,h6,blockquote,.paper-block,.paper>div')));
}
function highlightPreviewBlock(block){
  if(!block)return;
  clearTimeout(locateTimer);
  for(const old of paper.querySelectorAll('.paper-locate'))old.classList.remove('paper-locate');
  block.classList.add('paper-locate');
  const top=content.scrollTop+block.getBoundingClientRect().top-content.getBoundingClientRect().top-content.clientHeight*.32;
  content.scrollTo({top:Math.max(0,top),behavior:'smooth'});
  locateTimer=setTimeout(()=>block.classList.remove('paper-locate'),4200);
}
async function ensureTranslationPreview(){
  if(!zhView||!active?.revision)return false;
  await flush();
  if(!zhView||!active?.revision)return false;
  const needsRender=pane!=='preview'||!paper.childElementCount;
  if(pane!=='preview'){pane='preview';paint();stats();}
  if(needsRender)await render();
  if(showRight)showRight(true);
  return true;
}
function locatePlain(value){
  return String(value||'').toLowerCase().replace(/[^a-z0-9\u4e00-\u9fff]+/g,' ').trim();
}
function findNoticeBlock(item,items){
  const blocks=previewLocateBlocks();
  const hay=blocks.map(block=>locatePlain(block.textContent));
  const needle=locatePlain(item?.locator||'');
  const variants=[needle];
  // A retained-English caption (TABLE IX) and its translated label (表 IX)
  // are the same visual anchor. Also accept the reverse direction.
  for(const [pattern,replacement] of [
    [/^(?:table|tab)\s+([a-z0-9]+)\b/,'表 $1'],
    [/^(?:figure|fig)\s+([a-z0-9]+)\b/,'图 $1'],
    [/^表\s*([a-z0-9]+)/,'table $1'],
    [/^图\s*([a-z0-9]+)/,'figure $1'],
  ]){
    const match=needle.match(pattern);
    if(match){
      variants.push(needle.replace(pattern,replacement));
      // Chinese captions are often typeset without a space ("表IX").
      if(replacement.startsWith('表'))variants.push(replacement.replace(' ','').replace('$1',match[1]));
    }
  }
  const captionLocator=/^(?:table|tab|figure|fig|表|图)\s*[a-z0-9]+\b/.test(needle);
  const captionBlock=block=>{
    const raw=(block.textContent||'').replace(/\s+/g,' ').trim();
    return raw.length>0&&raw.length<=320&&
      /^(?:TABLE|TAB\.?|表|FIGURE|FIG\.?|图)\s*(?:[IVXLCDM]+|\d+)(?:\b|[\s.:：、-])/i.test(raw);
  };
  const phraseHit=(text,part)=>{
    for(let at=text.indexOf(part);at>=0;at=text.indexOf(part,at+1)){
      const before=at?text[at-1]:' ',after=text[at+part.length]||' ';
      if(!/[a-z0-9]/.test(before)&&!/[a-z0-9]/.test(after))return true;
    }
    return false;
  };
  const search=(pool,texts)=>{
    for(const variant of [...new Set(variants)]){
      const tokens=variant.split(' ').filter(Boolean);
      for(const count of [tokens.length,12,8,5,3,2]){
        if(count<1||count>tokens.length)continue;
        const part=tokens.slice(0,count).join(' ');
        const hit=texts.findIndex(text=>phraseHit(text,part));
        if(hit>=0)return pool[hit];
      }
    }
    return null;
  };
  if(needle&&captionLocator){
    // Prefer the actual caption block over a prose reference such as
    // "汇总于表 IX" or an earlier "见表 X" in the body.
    const captions=blocks.filter(captionBlock);
    const found=search(captions,captions.map(block=>locatePlain(block.textContent)));
    if(found)return found;
    const any=search(blocks,hay);
    if(any)return any;
    return null;
  }
  if(needle){
    const tokens=needle.split(' ').filter(Boolean);
    for(const count of [tokens.length,12,8,5,3,2]){
      if(count<1||count>tokens.length)continue;
      const part=tokens.slice(0,count).join(' ');
      const hit=hay.findIndex(text=>text.includes(part));
      if(hit>=0)return blocks[hit];
    }
    const distinctive=new Set(tokens.filter(word=>word.length>=4));
    if(distinctive.size){
      let best=-1,bestScore=0;
      hay.forEach((text,index)=>{
        const words=new Set(text.split(' '));let score=0;
        for(const word of distinctive)if(words.has(word))score++;
        if(score>bestScore){best=index;bestScore=score}
      });
      if(best>=0&&bestScore>=Math.min(2,distinctive.size))return blocks[best];
    }
  }
  // Legacy notes saved before structured review details existed: show the
  // first substantive retained-Latin block as a best-effort review location.
  if(items.length===1){
    const legacy=blocks.find(block=>{
      const raw=(block.textContent||'').trim();
      return raw.length>=8&&/[A-Za-z]{3,}/.test(raw)&&!block.closest('table')&&
        (raw.match(/[A-Za-z]{3,}/g)||[]).length>=(raw.match(/[\u4e00-\u9fff]/g)||[]).length;
    });
    if(legacy)return legacy;
  }
  return blocks[0]||null;
}
async function locateReviewWord(){
  if(!zhView||!active?.revision)return;
  const words=active.warnings??[];
  if(!words.length){if(active.joined_into)ui(()=>select(id,active.joined_into,true))();return}
  if(!await ensureTranslationPreview())return;
  const blocks=previewLocateBlocks(),matches=[];
  blocks.forEach((block,index)=>{
    const text=block.textContent||'';
    for(const word of words){
      const pattern=new RegExp('(?<![A-Za-z])'+word.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'(?![A-Za-z])','g');
      let hit;
      while((hit=pattern.exec(text))!==null){matches.push({word,block,index,pos:hit.index});if(!hit[0].length)pattern.lastIndex++}
    }
  });
  matches.sort((a,b)=>a.index-b.index||a.pos-b.pos||a.word.localeCompare(b.word));
  if(!matches.length)return;
  let slot=Number(active.reviewFrom)||0;
  if(slot>=matches.length){slot=0}
  const found=matches[slot];
  active.reviewFrom=slot+1;
  highlightPreviewBlock(found.block);
  $('stats').textContent='可能漏译词「'+found.word+'」 · 预览定位 '+(slot+1)+' / '+matches.length;
}
async function locateReviewNotice(index=null){
  if(!zhView||!active?.revision)return;
  const items=(active.review_items??[]).filter(item=>item&&(item.reason||item.locator));
  if(!items.length&&!(active.notices??[]).length)return;
  if(!await ensureTranslationPreview())return;
  const all=items.length?items:[{}];
  const slot=Number(active.reviewNoticeFrom)||0;
  const chosen=Number.isInteger(index)?index:slot%all.length;
  const targetIndex=((chosen%all.length)+all.length)%all.length;
  active.reviewNoticeFrom=targetIndex+1;
  const block=findNoticeBlock(all[targetIndex],all);
  if(!block)return;
  highlightPreviewBlock(block);
  $('stats').textContent='未通过自动校验 · 预览定位 '+(targetIndex+1)+' / '+all.length;
}
function emptyTranslation(d){
  const job=state.translation;
  const processing=translating()&&job.ids.includes(d.id);
  const exact=processing&&job.token===id&&job.number===page;
  $('emptyIcon').innerHTML=processing?'<span class="spinner"></span>':icon('lang');
  $('empty').querySelector('h3').textContent=exact?(job.waiting?'正在提取本页原文':'正在翻译本页'):processing?'等待本页翻译':'本页尚未翻译';
  $('empty').querySelector('p').textContent=processing?'任务进行中，译文会逐页保存到本机。':'可直接翻译本页，原文和译文将分别保存。';
  $('translateEmpty').hidden=translating()||offline;
  $('stats').textContent=(d.translated||0)+' / '+d.pages+' 页已翻译';
}

// Only reload generated text when a new result can exist. Never overwrite typing.
async function syncTranslation(oldJob,oldDoc){
  const job=state.translation, d=doc(), a=active;
  const finished=job&&oldJob?.id===job.id&&translating(oldJob)&&!translating(job);
  if(finished){
    if(job.status==='done')toast('翻译完成，共 '+job.done+' 页');
    if(job.status==='cancelled')toast('翻译已停止，已保留 '+job.done+' 页译文');
    if(job.status==='error'&&!job.ids.includes(id))toast(job.error,6000);
  }
  if(!zhView||!a||!d||a.dirty||a.saving||a.loading)return;
  const progress=job?.ids.includes(id)&&(oldJob?.id!==job.id||oldJob.done!==job.done||finished);
  if(!progress&&oldDoc?.translated===d.translated&&oldDoc?.tr_revision===d.tr_revision)return;
  const r=await api(a.url);
  if(a!==active||a.dirty||a.saving||a.revision>r.revision)return;
  if(a.revision===r.revision){
    a.stale=r.stale;a.warnings=r.warnings||[];a.notices=r.notices||[];a.review_items=r.review_items||[];a.joined_into=r.joined_into;a.empty=!!r.empty;paint();return;
  }
  active={...a,...r,warnings:r.warnings||[],notices:r.notices||[],review_items:r.review_items||[],joined_into:r.joined_into,reviewFrom:0,reviewNoticeFrom:0};delete active.md;
  setEditorText(r.md||'');editor.scrollTop=0;content.scrollTop=0;
  paint();await render();
}
function setVersionButtons(name,zh,rows){
  const box=$(name);
  box.hidden=false;
  const original=rows.some(d=>d.done);
  box.firstElementChild.disabled=!original;
  box.firstElementChild.textContent=original?'识别结果':'识别结果（未识别）';
  box.lastElementChild.disabled=!rows.some(d=>d.translated);
  [...box.children].forEach((b,i)=>b.setAttribute('aria-pressed',String(!!i===zh)));
}

function translatorLabel(data){
  const modes={managed:'已启动',external:'已连接独立实例',starting:'正在加载',sleeping:'休眠中，使用时唤醒',standby:'待机，使用时启动'};
  return 'Hy-MT3 · '+(modes[data.mode]||'本机运行')+' · '+(data.port||8918);
}
async function showTranslatorInfo(){
  $('translatorInfo').textContent='正在连接…';
  try{
    const data=await api('/api/translation/model');
    $('translatorInfo').textContent=translatorLabel(data);
    $('translatorInfo').title=data.model;
  }catch(e){$('translatorInfo').textContent=e.message}
}

function updatePlan(){
  const p=trPlan;
  if(!p)return;
  const {scope,d,group}=p, single=scope==='page';
  const rows=scope==='group'?p.items:[d];
  const totals=ocrTotals(rows), total=single?1:totals.total;
  const ready=single?Number(pageAvailable(d,p.page)):totals.done;
  const missing=total-ready;
  const existing=single?Number(p.prior):outputCount(rows,true);
  const stale=single?0:rows.reduce((n,x)=>n+(x.tr_stale||0),0);
  const prior=existing+stale;
  const choices=[];
  if(missing||!prior||(existing&&existing<total))choices.push('resume');
  if(ready&&(prior||missing))choices.push('redo');
  if(ready&&scope!=='group'&&d.kind==='pdf'&&!busy(d))choices.push('reparse');
  p.mode=choices.includes(p.mode)?p.mode:choices[0];
  const redo=p.mode==='redo', reparse=p.mode==='reparse';
  const amount=redo?ready:reparse?total:total-existing;
  p.overwrite=redo?prior:reparse?0:stale;
  $('resumeLabel').textContent=missing?'自动识别缺页并翻译':'仅翻译缺失或过期的页面';
  if(!prior&&!missing)$('resumeLabel').textContent='使用已识别的原文翻译';
  $('redoLabel').textContent=prior?'仅用已有原文重新翻译':'仅翻译已识别的页面';
  $('translationModes').hidden=choices.length===1;
  for(const opt of $('translationModes').querySelectorAll('input')){
    opt.parentElement.hidden=!choices.includes(opt.value);
    opt.disabled=p.pending||opt.parentElement.hidden;
    opt.checked=opt.value===p.mode;
  }
  for(const btn of $('translationScope').children){
    const choice=btn.dataset.scope;
    btn.hidden=(choice==='group'&&!group)||(choice==='doc'&&d.pages===1);
    btn.disabled=p.pending;
    btn.setAttribute('aria-pressed',String(choice===scope));
  }
  $('translationScope').hidden=!group&&d.pages===1;
  let label=scope==='group'?'「'+group.name+'」':single?'当前第 '+p.page+' 页':'当前文件';
  if(reparse){
    label+='将重新识别并翻译，原记录保留。'+(single&&d.pages>1?'其他页的结果一并复制。':'');
  }else{
    if(!single)label+='共 '+total+' 页，本次翻译 '+amount+' 页。';
    if(redo||!missing)label+='使用已保存的原文和当前提示词，不再识别。';
    else label+=single?'将先识别本页，再翻译。':'自动识别 '+missing+' 页缺失原文。';
    if(redo&&missing)label+='跳过 '+missing+' 页未识别的内容。';
    if(!redo&&existing)label+='保留 '+existing+' 页已有译文。';
    if(p.overwrite)label+='将替换'+(single?'本页':' '+p.overwrite+' 页')+'译文，包括手动修改。';
  }
  $('translationPlan').textContent=label;
  const subject=paperPrefs?.discipline;
  const other=single?Number(p.prior&&p.priorSubject!==subject):
    rows.reduce((sum,x)=>sum+(x.translated||0)-(x.translation_subjects?.[subject]||0),0);
  const hint=$('priorSubject');
  hint.hidden=!other||reparse;
  if(!hint.hidden){
    hint.textContent=single?'原译文使用「'+(paperPrefs.profiles[p.priorSubject]?.name||'电气工程')+'」。':
      '已有 '+other+' 页使用了其他学科。'+(redo?'本次将统一为所选学科。':'继续翻译会保留这些页面，选“重新翻译”可统一学科。');
  }
  $('startTranslation').textContent=reparse?'重新识别并翻译':redo&&prior?'重新翻译':existing&&!redo?'继续翻译':'开始翻译';
  $('trSubject').disabled=subjectSaving||p.pending;
  $('startTranslation').disabled=subjectSaving||!p.online||!amount||p.pending||translating();
}
async function openTranslation(single=false){
  if(translating()||!doc())return;
  const a=active;
  await flush();
  await preferenceSaving;
  if(!await readPreferences())return;
  await update();
  if(a!==active||!doc()||translating())return;
  const d=doc(),items=batchFor(d),group=items.length>1?groupOf(d.id):null;
  const p=trPlan={d,items,group,page,prior:false,online:false,pending:false,
    scope:single?'page':group&&ocrTotals(items).total>outputCount(items,true)?'group':
      d.pages>1&&d.pages>(d.translated||0)?'doc':'page'};
  $('trIntro').textContent='识别结果和译文分开保存在本机。'+(paperPrefs?.skip_references?'参考文献保留原文。':'参考文献也会翻译。');
  const box=$('translationModel');
  box.className='';$('translationModelText').textContent='正在连接本地翻译模型…';
  updatePlan();$('translationDialog').showModal();
  try{
    const [model,text]=await Promise.all([api('/api/translation/model'),
      d.translated||d.tr_stale?api(base()+'/translation/'+page+'?summary=true'):null]);
    if(p!==trPlan)return;
    p.prior=!!text?.revision;p.priorSubject=text?.discipline;p.online=true;
    box.className='ready';$('translationModelText').textContent=translatorLabel(model);
    $('translationModelText').title=model.model;
  }catch(e){
    if(p!==trPlan)return;
    box.className='error';$('translationModelText').textContent=e.message;
  }
  updatePlan();
}

async function startTranslation(){
  const p=trPlan;
  if(subjectSaving||!p||p.pending||!p.online||translating())return;
  if(id!==p.d.id||p.page!==page||(p.scope==='group'&&byGroup(p.group.id)?.revision!==p.group.revision)){
    $('translationDialog').close();throw Error('文件或分组已更新，请重新选择翻译范围。');
  }
  p.pending=true;updatePlan();
  try{
    const target=p.scope==='group'?{gid:p.group.id}:{token:p.d.id};
    target.expected_settings_revision=paperPrefs.revision;
    if(p.scope==='page')target.number=p.page;
    if(p.mode==='reparse')target.reparse=true;
    if(p.mode==='redo'){
      target.force=true;
      const rows=p.scope==='group'?p.items:[p.d];
      target.expected_revisions=Object.fromEntries(rows.map(x=>[x.id,x.tr_revision||0]));
    }
    if(p.scope!=='page'&&p.overwrite){
      const name=p.scope==='group'?p.group.name:p.d.name;
      if(!await ask('替换已有译文？','「'+name+'」中 '+p.overwrite+' 页的译文及手动修改将逐页替换。识别结果保留。','确认翻译',true))return;
      if(trPlan!==p||translating())return;
      if(id!==p.d.id||p.page!==page||(p.scope==='group'&&byGroup(p.group.id)?.revision!==p.group.revision)){
        $('translationDialog').close();throw Error('文件或分组已更新，请重新选择翻译范围。');
      }
    }
    const job=await api('/api/translation','POST',target);
    ++seq;state.translation=job;wake();paint();
    if(trPlan!==p)return;
    $('translationDialog').close();
    if(id===p.d.id&&p.page===page){
      if(p.mode==='reparse'){
        await update();
        await select(job.ids[0],p.scope==='page'?p.page:1);
      }
      showRight(true);await changeVersion(true);
    }
  }finally{p.pending=false;updatePlan()}
}

function initTranslationUI(){
  $('reviewWord').onclick=ui(locateReviewWord);
  $('reviewCheck').onclick=ui(locateReviewNotice);
  $('reviewDetails').onclick=()=>{
    if(!active?.revision)return;
    const key=id+':'+page+':'+active.revision+':check';
    reviewDetailsKey=reviewDetailsKey===key?'':key;
    paint();
  };
  $('reviewDetailsPanel').onclick=ui(async event=>{
    const button=event.target.closest('button[data-review-index]');
    if(!button)return;
    await locateReviewNotice(Number(button.dataset.reviewIndex));
  });
  $('joinClose').onclick=()=>{
    if(!active?.revision||!active.joined_into)return;
    dismissedReview.add(id+':'+page+':'+active.revision+':join');
    paint();
  };
  $('checkClose').onclick=()=>{
    if(!active?.revision)return;
    const key=id+':'+page+':'+active.revision+':check';
    dismissedReview.add(key);
    if(reviewDetailsKey===key)reviewDetailsKey='';
    paint();
  };
  $('reviewPrev').onclick=()=>{
    if(active?.joined_into)ui(()=>select(id,active.joined_into,true))();
  };
  const jump=$('translationNotice').querySelector('.activity');
  jump.setAttribute('role','button');
  jump.onclick=ui(async()=>{
    const job=state.translation;
    if(job?.status!=='running'||job.id===stoppingJob)return;
    if(id!==job.token||page!==job.number)await select(job.token,job.number);
    showRight(true);await changeVersion(true);
  });
  jump.onkeydown=e=>{
    if(e.key==='Enter'||e.key===' '){e.preventDefault();jump.click()}
  };
  $('translationModes').onchange=e=>{
    if(!trPlan||trPlan.pending)return;
    trPlan.mode=e.target.value;updatePlan();
  };
  $('originalText').onclick=ui(()=>changeVersion(false));
  $('translatedText').onclick=ui(()=>changeVersion(true));
  $('translate').onclick=ui(async()=>{
    if(!translating())return openTranslation();
    const job=state.translation;
    if(job.status==='stopping'||stoppingJob===job.id)return;
    stoppingJob=job.id;paint();
    try{
      await api('/api/translation/'+job.id+'/cancel','POST');
      await update();wake();
    }finally{stoppingJob=null;paint()}
  });
  $('translateEmpty').onclick=$('refreshTranslation').onclick=ui(()=>openTranslation(true));
  $('dismissTranslation').onclick=()=>$('translationDialog').close();
  $('translationDialog').addEventListener('close',()=>{trPlan=null});
  for(const btn of $('translationScope').children){
    btn.onclick=()=>{if(trPlan&&!trPlan.pending&&trPlan.scope!==btn.dataset.scope){
      trPlan.scope=btn.dataset.scope;trPlan.mode=null;updatePlan();
    }};
  }
  $('startTranslation').onclick=ui(startTranslation);
  $('dismissTranslationError').onclick=()=>{dismissedJob=state.translation?.id;paint()};
  [...$('exportVersions').children].forEach((b,i)=>b.onclick=()=>{exportZh=!!i;exportLabels(doc())});
  [...$('groupVersions').children].forEach((b,i)=>b.onclick=()=>{historyZh=!!i;const g=byGroup(historyExport);if(g)historyLabels(g)});
}
