'use strict';
const $ = id => document.getElementById(id);
const icons = {
  save:'M5 3h11l5 5v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2ZM7 3v6h9V3M7 21v-7h10v7',
  sun:'M16.5 12a4.5 4.5 0 1 1-9 0 4.5 4.5 0 1 1 9 0ZM12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.4 1.4M17.6 17.6 19 19M5 19l1.4-1.4M17.6 6.4 19 5',
  moon:'M20.8 14.3A9 9 0 0 1 9.7 3.2a9 9 0 1 0 11.1 11.1Z',
  leaf:'M6 18C.8 11.8 5.5 5.5 12.2 5.2c3.4-.2 5.3-.4 8-2.2.5 3.4 1.7 11.8-3.8 15.2C12.7 20.6 8.5 20.1 6 18Zm-3 3 11.5-10.5',
  chart:'M4 4v16h16M8 16v-5m5 5V5m5 11V8',
  pdf:'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8Zm0 0v6h6M8 17c5-2 7-10 4-9-3 1 2 10 5 7 1-2-6-2-9 2',
  lang:'M3 5h12M9 2v3M12.5 5C12 10 8.6 14.5 3 17M5.8 9c1 2.5 3.3 5 6 6M12 21l5-12 5 12M14 17h6',
  folder:'M3 6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18',
  up:'m6 15 6-6 6 6',
  more:'M4 12a.8.8 0 1 0 1.6 0 .8.8 0 1 0-1.6 0M11.2 12a.8.8 0 1 0 1.6 0 .8.8 0 1 0-1.6 0M18.4 12a.8.8 0 1 0 1.6 0 .8.8 0 1 0-1.6 0',
  upload:'M12 15V3m-5 5 5-5 5 5M4 14v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4',
  download:'M12 3v12m-5-5 5 5 5-5M4 15v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3',
  down:'m6 9 6 6 6-6',next:'m9 6 6 6-6 6',prev:'m15 6-6 6 6 6',
  minus:'M5 12h14',plus:'M5 12h14M12 5v14',x:'m6 6 12 12M6 18 18 6',
  history:'M3 5v5h5M3.5 10a8.7 8.7 0 1 1 .5 6m8-9v5l3 2',
  settings:'m9 4 1-2h4l1 2 2 1 2.4.1 2 3.7-1.4 2v2.4l1.4 2-2 3.7L17 19l-2 1-1 2h-4l-1-2-2-1-2.4-.1-2-3.7 1.4-2v-2.4l-1.4-2 2-3.7L7 5zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0Z',
  image:'M5 3.5h14a2 2 0 0 1 2 2v13a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2ZM3.5 18l5.2-5.1 3.2 3.1 4.6-5L21 15.5M10 8.6a1.65 1.65 0 1 1-3.3 0 1.65 1.65 0 1 1 3.3 0Z',
  file:'M13 2.5H6A2 2 0 0 0 4 4.5v15a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9.5Zm0 0v7h7M8 13h8m-8 4h6',
  fit:'M8 3H5a2 2 0 0 0-2 2v3m13-5h3a2 2 0 0 1 2 2v3M3 16v3a2 2 0 0 0 2 2h3m8 0h3a2 2 0 0 0 2-2v-3M8 7h8v10H8Z',
  width:'M3 4v16M21 4v16M6 12h12M9 9l-3 3 3 3m6-6 3 3-3 3',
  eye:'M2 12Q6 4.8 12 4.8T22 12q-4 7.2-10 7.2T2 12Zm13.1 0a3.1 3.1 0 1 1-6.2 0 3.1 3.1 0 1 1 6.2 0Z',
  text:'M4 4h16v4M4 8V4m8 0v16m-4 0h8',
  code:'M7 6.5 1.8 12 7 17.5m10-11 5.2 5.5-5.2 5.5M14 4l-4 16',
  copy:'M10 8h9q2 0 2 2v9q0 2-2 2h-9q-2 0-2-2v-9q0-2 2-2ZM15.5 5V4.5q0-2-2-2h-9q-2 0-2 2v9q0 2 2 2H5',
  link:'M9 15l6-6m-4 8-2.1 2.1a4.25 4.25 0 0 1-6-6L6 10a4.2 4.2 0 0 1 5.7-.3m.6 4.6A4.2 4.2 0 0 0 18 14l3.1-3.1a4.25 4.25 0 0 0-6-6L13 7',
  globe:'M21.5 12a9.5 9.5 0 1 1-19 0 9.5 9.5 0 1 1 19 0ZM3 12h18M12 2.5q-8 9.5 0 19 8-9.5 0-19Z',
  scan:'M3 9V5q0-2 2-2h4m6 0h4q2 0 2 2v4M3 15v4q0 2 2 2h4m6 0h4q2 0 2-2v-4M3 12h18M8 8h8m-8 8h6',
  redo:'M20 4v6h-6M20 10a8.3 8.3 0 1 0-.6 6',
  stop:'M6 5h12a1 1 0 0 1 1 1v12a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1Z',
  check:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM8 12l3 3 5-6',
  trash:'M3 6h18M9 6V3h6v3M6 6l1 15h10l1-15M10 10v7m4-7v7',
  lock:'M6 10h12q2 0 2 2v7q0 2-2 2H6q-2 0-2-2v-7q0-2 2-2ZM7 10V7a5 5 0 0 1 10 0v3m-5 4v3',
  power:'M12 2v10M6 5.5a9 9 0 1 0 12 0',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0ZM12 7v5l3 2'
};
const icon=k=>'<svg class="icon" aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[k]+'"></path></svg>';
document.querySelectorAll('[data-icon]').forEach(el=> el.outerHTML=icon(el.dataset.icon));
const statusLabels={ready:'待处理',queued:'排队中',starting:'准备中',recognizing:'识别中',stopping:'正在取消',done:'已完成',error:'识别失败',cancelled:'已取消'};
const busy=d=>d && ['queued','starting','recognizing','stopping'].includes(d.status);
const size=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':Math.max(1,Math.round(n/1024))+' KB';
function duration(t) { return t<60 ? t.toFixed(1)+' 秒' : Math.floor(t/60)+' 分 '+Math.floor(t%60)+' 秒'; }
let state={docs:[],groups:[]}, id=null, page=1, pane='preview', active=null, pollTimer, toastTimer, offline=false, quitting=false, seq=0;
const doc=()=>state.docs.find(d=>d.id===id);
const base=(key=id)=>'/api/docs/'+key;
const editor=$('editor'),paper=$('paper'),content=$('content'),canvas=$('canvas'),source=$('source');
function toast(msg,ms=3000) {
  const modal=document.querySelector('dialog[open]:last-of-type')||[...document.querySelectorAll('dialog[open]')].at(-1);
  let el=$('toast');
  if(modal){
    el=modal.querySelector('.toast')||make('div','toast');
    el.setAttribute('role','status');modal.append(el);
  }
  document.querySelectorAll('.toast,#toast').forEach(x=>x.hidden=true);
  el.textContent=msg;el.hidden=false;clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>el.hidden=true,ms);
}
const editCancelled=Symbol('editCancelled');
function fail(err) {if(err!==editCancelled)toast(err.message || String(err),5500)}
function ui(fn) {return async (...args)=>{try{return await fn(...args)}catch(e){fail(e)}}}
async function api(url,method='GET',body,type='json') {
  const opt={method,headers:{'X-Workbench':'1'},cache:'no-store'};
  if(body instanceof FormData)opt.body=body;
  else if(body!==undefined){opt.headers['Content-Type']='application/json';opt.body=JSON.stringify(body)}
  const res=await fetch(url,opt);
  if(!res.ok){
    const msg=await res.json().catch(()=>null);
    throw new Error(typeof msg?.detail==='string'?msg.detail:'操作失败，请查看本地服务日志（'+res.status+'）');
  }
  return res[type]();
}
function ask(title,message,ok,danger=false,files=null,groups=[]) {
  const dlg=$('confirm');dlg.querySelector('h2').textContent=title;dlg.querySelector('p').textContent=message;
  const list=files&&make('ol','deleteList');
  if(list){
    for(const name of files)list.append(make('li','',name));
    dlg.querySelector('p').after(list);
  }
  const dissolve=$('dissolveGroups');
  $('dissolveOption').hidden=!groups.length;
  $('dissolveNames').textContent=groups.map(g=>'「'+g.name+'」').join('、');
  dissolve.checked=groups.length>0;
  const updateLabel=()=>{$('yes').textContent=dissolve.checked?'删除并解散':ok};
  dissolve.onchange=updateLabel;
  updateLabel();$('yes').className=danger?'outline danger':'primary';
  dlg.returnValue='';dlg.showModal();
  return new Promise(resolve=>dlg.addEventListener('close',()=>{
    list?.remove();resolve(dlg.returnValue==='ok');
  },{once:true}));
}
$('yes').onclick=()=>$('confirm').close('ok');
document.querySelectorAll('dialog').forEach(dlg=>{
  dlg.querySelector('.close').onclick=()=>dlg.close('no');
  dlg.onclick=e=>{if(e.target===dlg){const b=dlg.getBoundingClientRect();if(e.clientX<b.left||e.clientX>b.right||e.clientY<b.top||e.clientY>b.bottom)dlg.close('no')}};
});
function showRight(v) {
  $('workspace').classList.toggle('showRight',v);
  [...$('mobile').children].forEach((btn,i)=>btn.classList.toggle('selected',Boolean(i)===v));
}
[...$('mobile').children].forEach((btn,i)=>btn.onclick=()=>showRight(Boolean(i)));
function paint() {
  const d=doc(),count=state.docs.filter(busy).length;
  $('busyBadge').hidden=!count;$('busyBadge').textContent=count;
  $('local').classList.toggle('ready',!offline);
  $('online').textContent=quitting?'服务已退出':offline?'连接中断':'本地运行';
  $('local').setAttribute('aria-label',$('online').textContent+'，查看运行状态');
  $('modelState').textContent=offline?'未连接':state.engine?'已加载':'待机 · 按需加载';
  $('compactNav').hidden=!d;
  $('welcome').hidden=Boolean(d);['workspace','mobile','filebar'].forEach(x=>$(x).hidden=!d);
  const batch=batchFor(d);
  paintOcrProgress(d,batch,offline);
  paintTranslation(d,batch);
  if(!d)return;
  $('name').textContent=d.name;$('name').title=d.name;$('sample').hidden=!d.sample;
  $('fileIcon').className=d.kind;$('fileIcon').innerHTML=icon(d.kind==='pdf'?'file':'image');
  const dims=d.kind==='pdf'?'PDF':(source.naturalWidth?source.naturalWidth+' × '+source.naturalHeight:'图片');
  $('meta').textContent=dims+'　·　'+size(d.size)+'　·　'+d.pages+' 页';
  const complete=d.status==='done', cancel=busy(d);
  $('run').className=cancel?'outline danger':'outline';
  $('run').innerHTML=cancel?icon('stop')+(d.status==='stopping'?'停止中':'停止识别'):complete?icon('redo')+'重新识别':icon('scan')+(d.done?'继续识别':d.status==='error'?'重试识别':'开始识别');
  $('run').disabled=offline||d.status==='stopping'||runningAction||(!cancel&&translating()&&state.translation.ids.includes(id));
  $('run').title=cancel?'停止当前文件的识别':'单独提取原文，保留识别结果';
  exportLabels(d);
  const folder=groupOf(d.id);
  $('groupChip').hidden=!folder;
  $('groupName').textContent=folder?.name||'';
  $('groupChip').title=folder?'查看分组 · '+folder.name:'';
  updateNavigation(d);
  const available=!!active?.revision;
  for (const b of ['copy','preview','code'])$(b).disabled=!available;
  $('empty').hidden=available;
  editor.hidden=!available||pane!=='code';paper.hidden=!available||pane!=='preview';
  $('preview').classList.toggle('selected',pane==='preview');$('code').classList.toggle('selected',pane==='code');
  if(!available) {
    $('emptyIcon').innerHTML=busy(d)?'<span class="spinner"></span>':icon('scan');
    $('empty').querySelector('h3').textContent=busy(d)?(d.active===page?'正在处理本页':'等待识别'):d.status==='error'?'本页识别失败':d.status==='cancelled'?'识别已取消':complete?'正在读取结果':'可以直接翻译';
    $('empty').querySelector('p').textContent=busy(d)?'识别结果会在本页完成后显示':d.status==='cancelled'?'已完成的页面会保留，可以随时继续。':d.status==='error'?'检查上方提示后可以重试。':complete?'':'点击上方“翻译”即可开始。只需提取原文时，选择“开始识别”。';
    const totals=ocrTotals(batch);
    $('stats').textContent=(batch.length>1?'本组 ':'')+totals.done+' / '+totals.total+' '+totals.unit+'已识别';
    if(zhView)emptyTranslation(d);
  }
  saveStatus();
  paintTranslationDraft();
}
let autoSaveEnabled=false;
function saveStatus() {
  const el=$('saveState'), btn=$('savePage'), a=active;
  btn.hidden=!a?.revision||a.stale||(pane!=='code'&&!a.dirty&&!a.saving);
  btn.disabled=btn.hidden||!a.dirty||!!a.saving||!!a.conflict;
  el.className='';el.title='';
  if(!a?.revision){el.textContent='';return}
  if(a.err){
    el.textContent=a.conflict?'版本冲突 · 未保存':'保存失败 · 请重试';
    el.className='error';el.title=a.err;return;
  }
  el.title=zhView?'本页翻译耗时 '+duration(a.seconds||0):'本页识别耗时 '+duration(a.seconds||0);
  if(a.stale){el.textContent='旧译文 · 只读';return}
  if(a.saving){el.textContent='正在保存…';return}
  if(a.dirty){
    el.className='pending';el.textContent=autoSaveEnabled?'待自动保存':'未保存';return;
  }
  const label=a.revision>1?(zhView?'翻译用时 ':'识别用时 '):(zhView?'翻译完成 · ':'识别完成 · ');
  const status=pane==='code'?'已保存':label+duration(a.seconds||0);
  if(el.textContent!==status)el.innerHTML=icon('check')+status;
}
function stats() {
  if(!active?.revision)return;
  if(showingTranslationDraft())return;
  const num=paper.querySelectorAll('.paper-block > svg,.paper-inline > svg').length;
  const tables=paper.querySelectorAll('table').length, fallback=paper.querySelectorAll('.paper-fallback').length;
  const parts=pane==='code'?[(editor.value.length).toLocaleString()+' 字符','Markdown']:['正文 '+paper.textContent.replace(/\s/g,'').length+' 字'];
  if(pane==='preview'){
    if(num)parts.push(num+' 个公式');
    if(tables)parts.push(tables+' 个表格');
    if(fallback)parts.push(fallback+' 个公式待核对');
  }
  $('stats').textContent=parts.join('　·　');
}
async function render() {
  const a=active;
  if(!a?.revision)return;
  try{
    await Paper.render(paper,editor.value);
    if(a===active)stats();
  }catch(e){
    if(a===active){paper.textContent=editor.value;fail(new Error('预览失败，已显示源码'))}
  }
}
function editMode(edit) {
  const from=pane==='code'?editor:content;
  const fraction=from.scrollTop/Math.max(1,from.scrollHeight-from.clientHeight);
  const to=edit?editor:content;
  const position=()=>{to.scrollTop=fraction*Math.max(0,to.scrollHeight-to.clientHeight)};
  pane=edit?'code':'preview';paint();
  if(edit){stats();editor.focus({preventScroll:true});position()}
  else {if(autoSaveEnabled)ui(savePageNow)();position();render().then(position)}
}
$('preview').onclick=()=>editMode(false);$('code').onclick=()=>editMode(true);
function setEditorText(md){
  editor.value=md;
  active.savedText=editor.value;
}
function scheduleSave(){
  const a=active;
  if(!a)return;
  clearTimeout(a.timer);
  if(autoSaveEnabled&&a.dirty&&!a.err&&!a.conflict&&!$('unsavedChanges').open){
    a.timer=setTimeout(()=>{if(a===active&&autoSaveEnabled&&!a.err)ui(savePageNow)()},550);
  }
}
function setAutoSave(enabled){
  if(autoSaveEnabled===enabled)return;
  autoSaveEnabled=enabled;
  scheduleSave();
  if(active&&!showingTranslationDraft())saveStatus();
}
editor.oninput=()=>{
  active.dirty=editor.value!==active.savedText;
  if(!active.dirty)active.conflict=false;
  if(!active.conflict)active.err=null;
  stats();saveStatus();scheduleSave();
};
async function savePageNow() {
  const a=active;
  if(!a?.revision||a.stale||showingTranslationDraft())return;
  clearTimeout(a.timer);
  if(a.saving)return a.saving;
  if(!a.dirty)return;
  if(a.conflict)throw Error(a.err);
  a.err=null;
  a.saving=(async()=>{
    try {
      while(a.dirty){
        const value=editor.value;
        const response=await api(a.url,'PUT',{md:value,revision:a.revision});
        a.savedText=value;
        a.revision=response.revision;a.err=null;a.dirty=editor.value!==value;
        a.conflict=false;
        // Keep/update the server's fresh review state atomically with the
        // revision; never optimistically blank notices while a save returns.
        if('warnings' in response){
          a.warnings=response.warnings||[];a.notices=response.notices||[];
          a.review_items=response.review_items||[];
          a.joined_into=response.joined_into??null;
          a.empty=!!response.empty;
        }
        if(active!==a)break;
        // In manual mode a click commits only the text visible at that instant.
        if(!autoSaveEnabled)break;
      }
    }catch(e){if(a.dirty)a.err=e.message;throw e}
    finally{a.saving=null;if(active===a)paint()}
  })();
  saveStatus();
  return a.saving;
}
$('savePage').onclick=ui(savePageNow);
$('saveAndContinue').onclick=()=>$('unsavedChanges').close('save');
$('discardEdits').onclick=()=>$('unsavedChanges').close('discard');
// Actions that replace the editor or use its persisted revision pass through here.
async function flush(){
  const a=active;
  if(!a?.revision)return;
  if(a.saving)await a.saving;
  if(active!==a)throw editCancelled;
  if(!a.dirty)return;
  if(!autoSaveEnabled||a.conflict){
    const dlg=$('unsavedChanges');
    if(dlg.open)throw editCancelled;
    $('unsavedMessage').textContent='第 '+page+' 页的'+(zhView?'中文译文':'识别结果')+'有未保存的修改。放弃后将恢复到已保存的内容。';
    $('saveAndContinue').disabled=!!a.conflict;
    dlg.returnValue='';dlg.showModal();
    await new Promise(resolve=>dlg.addEventListener('close',resolve,{once:true}));
    if(active!==a)throw editCancelled;
    if(!['save','discard'].includes(dlg.returnValue)){
      scheduleSave();throw editCancelled;
    }
    if(dlg.returnValue==='discard'){
      clearTimeout(a.timer);
      editor.value=a.savedText;
      a.dirty=false;a.err=null;a.conflict=false;
      paint();stats();
      if(pane==='preview')await render();
      if(active!==a||a.dirty)throw editCancelled;
      return;
    }
  }
  if(a.dirty)await savePageNow();
  if(active!==a||a.dirty)throw editCancelled;
}
window.addEventListener('beforeunload',e=>{if(active?.dirty||active?.saving){e.preventDefault();e.returnValue=''}});
document.addEventListener('visibilitychange',()=>{
  if(document.hidden&&autoSaveEnabled&&!$('unsavedChanges').open)ui(savePageNow)();
});
async function loadText() {
  const a=active;
  if(!a||a.loading||a.revision)return;
  a.loading=true;
  try{
    const r=await api(a.url);
    if(a!==active||!r.revision)return;
    Object.assign(a,r);setEditorText(r.md);editor.setSelectionRange(0,0);editor.scrollTop=0;delete a.md;
    paint();await render();
  }finally{a.loading=false}
}
async function select(key,p=1,keepView=false) {
  await flush();
  const d=state.docs.find(it=>it.id===key);
  if(!d){id=null;active=null;localStorage.removeItem('lastDoc');source.removeAttribute('src');editor.value='';paper.replaceChildren();paint();return}
  const changed=id!==key;
  id=key;page=Math.min(d.pages,Math.max(1,Math.round(p)||1));
  localStorage.setItem('lastDoc',id);localStorage.setItem('lastPage',String(page));
  if(changed&&!keepView){pane='preview';mode='width';showRight(false);zhView=false}
  active=pageRecord();editor.value='';paper.replaceChildren();
  canvas.scrollTo(0,0);content.scrollTo(0,0);editor.scrollTo(0,0);
  source.hidden=true;source.src=base()+'/image/'+page;
  paint();await loadText();
}
async function syncSource(){
  const a=active,d=doc();
  if(!d||zhView||!a?.revision||a.loading||a.saving)return false;
  const version=d.source_revisions?.[page]||1;
  if(version<=a.revision)return false;
  if(a.dirty){
    a.conflict=true;clearTimeout(a.timer);
    a.err='另一窗口已保存修改，请复制草稿后查看新版。';
    paint();return false;
  }
  const r=await api(a.url);
  if(active!==a||a.dirty||a.saving||r.revision<=a.revision)return false;
  const {selectionStart,selectionEnd,scrollTop}=editor;
  Object.assign(a,r);delete a.md;setEditorText(r.md);
  editor.setSelectionRange(selectionStart,selectionEnd);editor.scrollTop=scrollTop;
  paint();await render();
  if(active===a)toast('原文已同步其他窗口的修改');
  return true;
}
$('reloadSource').onclick=ui(async()=>{
  const a=active;
  if(!a?.conflict||!await ask('查看最新原文？','此操作会放弃当前窗口未保存的草稿。请确认已经复制需要保留的内容。','放弃草稿并刷新',true))return;
  if(a!==active||a.saving)return;
  const r=await api(a.url);
  if(a!==active||!r.revision||a.saving)return;
  clearTimeout(a.timer);Object.assign(a,r,{dirty:false,conflict:false,err:null});delete a.md;
  setEditorText(r.md);paint();await render();
});
async function update(first=false) {
  const ticket=++seq;
  let data;
  try{data=await api('/api/status')}
  catch(e){if(ticket===seq){offline=true;paint();if(first)toast('未能连接本地服务，请稍候重试')}return}
  if(ticket!==seq)return;
  const old=doc(),oldGroup=currentBatch(),oldJob=state.translation;
  const historyKey=docs=>docs.map(({id,status,done,edited,translated})=>[id,status,done,edited,translated].join(':')).join(',');
  const historyChanged=$('history').open&&(historyKey(state.docs)!==historyKey(data.docs)||JSON.stringify(state.groups)!==JSON.stringify(data.groups));
  const previousStats=state.stats;
  state=data;offline=false;
  if(data.edition){
    const e=data.edition;
    document.title='PaperMT '+e.name+' · 论文翻译工作台';
    document.querySelector('.top-title').textContent='论文翻译工作台 · '+e.name;
    $('editionName').textContent='PaperMT '+e.version+' · '+e.name;
    $('ocrDevice').textContent='llama.cpp · '+e.ocr;
    $('translationDevice').textContent='llama.cpp · '+e.translation;
    $('layoutDevice').textContent='PP-DocLayoutV4 · '+e.layout;
  }
  if(!id&&!active&&state.docs.length){
    const last=localStorage.getItem('lastDoc');
    const keep=state.docs.some(d=>d.id===last);
    const batch=batchFor(state.docs[0]);
    await select(keep?last:batch[0].id,keep?Number(localStorage.getItem('lastPage')):1);
  }else if(id&&!doc()){
    if(active?.dirty)throw new Error('原记录已移除，请复制当前编辑内容');
    const i=oldGroup.findIndex(x=>x.id===id);
    const neighbor=[...oldGroup.slice(i+1),...oldGroup.slice(0,i).reverse()].find(x=>state.docs.some(v=>v.id===x.id));
    await select(neighbor?.id||state.docs[0]?.id);
  }else{
    paint();
    if(doc()&&active&&!active.revision&&!zhView&&pageAvailable(doc(),page))await loadText();
    await syncSource();
    const message=ocrCompletion(oldGroup,currentBatch());if(message&&!translating())toast(message);
    await syncTranslation(oldJob,old);
  }
  if(historyChanged){
    showHistory();
    if($('groupExport').open){
      const hg=byGroup(historyExport);
      if(hg)historyLabels(hg);else $('groupExport').close();
    }
  }
  watchReports(previousStats,data.stats);
}
async function poll(){
  if(quitting)return;
  try{await update()}catch(e){fail(e)}
  finally{clearTimeout(pollTimer);if(!quitting)pollTimer=setTimeout(poll,state.docs.some(busy)||translating()?850:4000)}
}
function wake(){clearTimeout(pollTimer);pollTimer=setTimeout(poll,600)}
function add(d) {
  ++seq;state.docs=[d,...state.docs.filter(o=>o.id!==d.id)];wake();
}
let runningAction=false, exporting=false;
$('run').onclick=ui(async()=>{
  const d=doc();if(!d||runningAction)return;
  if(d.status==='done'&&!await ask('重新识别这份文档？','将创建一份新的识别记录，当前内容和编辑会保留在历史记录里。','重新识别'))return;
  runningAction=true;
  try{
    await flush();paint();
    const newer=await api(base(d.id)+(busy(d)?'/cancel':'/run'),'POST');
    if(newer.id!==d.id){
      const g=groupOf(d.id);
      if(g)g.ids=g.ids.map(x=>x===d.id?newer.id:x);
    }
    add(newer);
    if(id===d.id&&newer.id!==id)await select(newer.id,1,true);
  }finally{runningAction=false;paint()}
});
let mode='width',ratio=1,grip=null;
function fit(restore=false){
  if(!source.naturalWidth||source.hidden||!canvas.clientWidth)return;
  const pad=parseInt(getComputedStyle($('surface')).paddingTop)*2;
  const x=(canvas.scrollLeft+canvas.clientWidth/2)/canvas.scrollWidth;
  const y=(canvas.scrollTop+canvas.clientHeight/2)/canvas.scrollHeight;
  const w=(canvas.clientWidth-pad)/source.naturalWidth,h=(canvas.clientHeight-pad)/source.naturalHeight;
  if(mode==='fit')ratio=Math.min(w,h);
  if(mode==='width')ratio=w;
  ratio=Math.max(0.015,Math.min(8,ratio));
  source.style.width=Math.round(source.naturalWidth*ratio)+'px';
  $('zoom').textContent=Math.round(ratio*100)+'%';
  $('width').classList.toggle('on',mode==='width');$('fit').classList.toggle('on',mode==='fit');
  canvas.classList.toggle('pan',canvas.scrollWidth>canvas.clientWidth||canvas.scrollHeight>canvas.clientHeight);
  if(restore){canvas.scrollLeft=canvas.scrollWidth*x-canvas.clientWidth/2;canvas.scrollTop=canvas.scrollHeight*y-canvas.clientHeight/2}
}
function changeZoom(newRatio){mode='manual';ratio=newRatio;fit(true)}
$('plus').onclick=()=>changeZoom(ratio*1.2);$('minus').onclick=()=>changeZoom(ratio/1.2);
$('zoom').onclick=()=>changeZoom(1);
for(const name of ['fit','width'])$(name).onclick=()=>{mode=name;fit();canvas.scrollTo(0,0)};
source.onload=()=>{source.hidden=false;fit();paint()};
source.onerror=()=>{if(source.hasAttribute('src'))toast('原文预览加载失败，请检查文件或刷新重试')};
new ResizeObserver(()=>fit()).observe(canvas);
canvas.addEventListener('wheel',e=>{if(e.ctrlKey){e.preventDefault();changeZoom(ratio*(e.deltaY<0?1.12:1/1.12))}},{passive:false});
source.onpointerdown=e=>{
  if(e.pointerType!=='mouse'||e.button!==0)return;
  grip=[e.clientX+canvas.scrollLeft,e.clientY+canvas.scrollTop];
  source.setPointerCapture(e.pointerId);canvas.classList.add('moving');
};
source.onpointermove=e=>{if(grip)canvas.scrollTo(grip[0]-e.clientX,grip[1]-e.clientY)};
source.onlostpointercapture=()=>{grip=null;canvas.classList.remove('moving')};
function split(v){
  const pct=Math.max(32,Math.min(68,v));
  $('workspace').style.setProperty('--left',pct+'%');
  $('split').setAttribute('aria-valuenow',Math.round(pct));
}
$('split').onpointerdown=e=>{e.preventDefault();$('split').setPointerCapture(e.pointerId)};
$('split').onpointermove=e=>{
  if(!$('split').hasPointerCapture(e.pointerId))return;
  const b=$('workspace').getBoundingClientRect();split(100*(e.clientX-b.x)/b.width);
};
$('split').ondblclick=()=>split(49);
$('split').onkeydown=e=>{
  if(e.key==='ArrowLeft'||e.key==='ArrowRight'){
    e.preventDefault();split((Number($('split').getAttribute('aria-valuenow'))||49)+(e.key==='ArrowLeft'?-2:2));
  }
};
let follow=false,ignore=null;
function syncScroll(el){
  if(!follow||!active?.revision||showingTranslationDraft())return;
  if(ignore===el){ignore=null;return}
  const peer=el===canvas?(pane==='code'?editor:content):canvas;
  const length=el.scrollHeight-el.clientHeight;
  if(length<=1)return;
  const y=el.scrollTop/length*(peer.scrollHeight-peer.clientHeight);
  if(Math.abs(y-peer.scrollTop)>1){ignore=peer;peer.scrollTop=y}
}
for(const el of [canvas,editor,content])el.addEventListener('scroll',()=>syncScroll(el));
$('sync').onclick=()=>{follow=!follow;ignore=null;$('sync').setAttribute('aria-pressed',String(follow));syncScroll(canvas)};

document.querySelectorAll('[data-pick]').forEach(b=>b.onclick=()=>$('pick').click());
$('pick').onchange=ui(async()=>{const files=[...$('pick').files];$('pick').value='';await importFiles(files)});
$('example').onclick=ui(async()=>{const d=await api('/api/sample','POST');add(d);await select(d.id)});
let importing=false;
async function importFiles(files) {
  if(!files.length||importing)return;
  importing=true;
  const imported=[],errors=[];
  try{
    await flush();
    for(const [n,f] of files.entries()){
      if(f.size>134217728){errors.push(f.name+' 超过 128 MB');continue}
      if(files.length>1||f.size>5e6)toast('正在导入 '+(n+1)+' / '+files.length+' …',15000);
      const data=new FormData();data.append('file',f,f.name||'剪贴板图片.png');
      try{const d=await api('/api/import','POST',data);add(d);imported.push(d)}
      catch(e){errors.push(f.name+'  '+e.message)}
    }
    if(imported.length){
      const groups=[];
      for(const [kind,stem] of [['pdf','PDF 组'],['image','图片组']]){
        const ids=imported.filter(d=>d.kind===kind).map(d=>d.id);
        if(ids.length<2)continue;
        try{
          const joined=await api('/api/groups','POST',{name:suggestedGroup(stem),ids});
          ++seq;state.groups=[joined,...(state.groups||[]).filter(g=>g.id!==joined.id)];
          groups.push('「'+joined.name+'」');
        }catch(e){errors.push(stem+'创建失败，文件已保留，可在历史记录中分组。'+e.message)}
      }
      await select(imported[0].id);
      const message='已导入 '+imported.length+' 份文档';
      toast(groups.length?message+'，已创建'+groups.join('、'):message);
    }
    if(errors.length)toast(errors.slice(0,3).join('　'),6500);
  }finally{importing=false}
}
window.addEventListener('paste',e=>{
  if(e.target.matches('textarea,input')||document.querySelector('dialog[open]'))return;
  const files=[...e.clipboardData.files];
  if(files.length){e.preventDefault();ui(importFiles)(files)}
});
let dragTimeout;
window.addEventListener('dragover',e=>{
  if(!e.dataTransfer.types.includes('Files'))return;
  e.preventDefault();
  if(document.querySelector('dialog[open]'))return;
  $('drag').hidden=false;clearTimeout(dragTimeout);dragTimeout=setTimeout(()=>$('drag').hidden=true,220);
});
window.addEventListener('drop',e=>{
  e.preventDefault();$('drag').hidden=true;
  if(!document.querySelector('dialog[open]'))ui(importFiles)([...e.dataTransfer.files]);
});

$('copy').onclick=ui(async()=>{
  try{await navigator.clipboard.writeText(editor.value);toast('已复制本页 Markdown')}
  catch(e){editMode(true);editor.select();toast('已选中源码，请按 Ctrl + C 复制')}
});
let exportScope='one', historyExport=null, exportZh=false, historyZh=false, historyBatch=false;
function pageOutput(d,n){
  return {pages:1,done:Number(pageAvailable(d,n)),translated:Number(d.translated===d.pages||!!d.translated_pages?.includes(n))};
}
const joinedCache=new Map();
function exportLabels(d) {
  const g=groupOf(d.id);
  const pdf=d.kind==='pdf';
  $('export').disabled=offline||exporting;
  $('export').className='outline';
  $('scope').hidden=!g&&!pdf;
  $('onePage').hidden=!pdf;
  $('whole').hidden=$('batchExport').hidden=!g;
  if($(exportScope).hidden)exportScope='one';
  for(const b of $('scope').children){
    b.classList.toggle('selected',b.id===exportScope);
    b.setAttribute('aria-pressed',String(b.id===exportScope));
  }
  const single=exportScope==='onePage',batch=exportScope==='batchExport';
  const target=single?[pageOutput(d,page)]:batch||exportScope==='whole'?members(g):[d];
  if(!target.some(x=>x.translated))exportZh=false;
  setVersionButtons('exportVersions',exportZh,target);
  const completed=outputCount(target,exportZh), pages=target.reduce((n,x)=>n+x.pages,0);
  for(const button of $('exports').querySelectorAll('[data-format]'))button.disabled=!completed||offline||exporting;
  if(single){
    const cacheKey=d.id+':'+page+':'+(d.tr_revision||0);
    const joined=exportZh?(zhView?active?.joined_into:joinedCache.get(cacheKey)):null;
    $('exportHint').textContent=joined?
      '跨页合译 · 自动包含第 '+joined+' 页':
      '第 '+page+' 页 · '+(completed?'仅导出本页'+(exportZh?'译文':'识别结果'):'本页尚未识别');
    if(exportZh&&!zhView&&completed&&page>1&&!joinedCache.has(cacheKey)){
      api(base(d.id)+'/translation/'+page+'?summary=true').then(meta=>{
        joinedCache.set(cacheKey,meta.joined_into||0);
        if(!exporting&&!$('exports').hidden&&exportScope==='onePage'&&exportZh&&id===d.id)exportLabels(doc());
      }).catch(()=>{});
    }
    return;
  }
  if(!completed){
    $('exportHint').textContent='可直接点“翻译”，完成后再导出。';
    return;
  }
  $('exportHint').textContent=(batch?'整组 '+target.length+' 份文件，分开保存到 ZIP':
    exportScope==='whole'?'整组 '+target.length+' 份合并为一个文件':'当前文件')+
    (completed<pages?' · 已完成 '+completed+' / '+pages+' 页':' · 共 '+pages+' 页');
}
function toggleMenu(show){
  if(show){exportScope=groupOf(id)?'whole':'one';exportZh=zhView;exportLabels(doc())}
  $('exports').hidden=!show;$('export').setAttribute('aria-expanded',String(show));
}
for(const b of $('scope').children)b.onclick=()=>{exportScope=b.id;exportLabels(doc())};
$('export').onclick=()=>toggleMenu($('exports').hidden);
document.addEventListener('click',e=>{if(!e.target.closest('.wrap'))toggleMenu(false)});
document.addEventListener('keydown',e=>{
  if(e.key==='Escape')toggleMenu(false);
  if((e.ctrlKey||e.metaKey)&&e.key.toLowerCase()==='s'&&active?.revision){
    e.preventDefault();
    if(document.querySelector('dialog[open]')||active.stale||showingTranslationDraft())return;
    ui(async()=>{
      const a=active, value=editor.value;
      if(a.saving)await a.saving;
      if(active!==a||editor.value!==value)return;
      await savePageNow();
      if(a===active&&!a.dirty)toast('本页已保存到本机');
    })();
  }
});
function download(blob,name){
  const url=URL.createObjectURL(blob);
  const a=document.createElement('a');a.href=url;a.download=name;document.body.append(a);a.click();a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}
function outputName(g,d,zh,partial,number){
  const stem=PaperArchive.safeStem(g?g.name:d.name.replace(/\.(?:pdf|png|jpe?g|webp|bmp|tiff?|gif)$/i,''));
  return stem+(number?'-第'+number+'页':'')+(zh?'-中文译文':'')+(partial?'-已完成部分':'');
}
async function outputBlob(format,route,stem,zh,partial,number){
  const params=new URLSearchParams();
  if(zh)params.set('version','zh');
  if(partial)params.set('partial','true');
  if(number)params.set('number',number);
  if(format==='md')params.set('bundle','true');
  else if(format==='html')params.set('clean','true');
  const query=params.size?'?'+params:'';
  if(format==='pdf'||format==='docx')return api(route+(format==='pdf'?'/pdf':'/word')+query,'GET',undefined,'blob');
  if(format==='md')return api(route+'/markdown'+query,'GET',undefined,'blob');
  const raw=await api(route+'/markdown'+query,'GET',undefined,'text');
  return new Blob([await Paper.exportHTML(raw,stem)],{type:'text/html;charset=utf-8'});
}
async function exportDocument(format,g,d,zh=false,batch=false,number=null){
  if(exporting)return;
  if(!g&&!d)throw Error('文件或分组已更改，请重新选择');
  const items=g?members(g):[d];
  exporting=true;paint();
  try{
  await flush();
  if(items.some(row=>row.id===id)&&active?.revision&&zh===zhView){
    const before=active,revision=active.revision,stale=active.stale;
    await update();
    if(offline||active!==before||active.revision!==revision||active.stale!==stale||active.conflict)
      throw Error('本页内容已更新或过期，请核对后再导出。');
    await flush();
  }
  let joinedInto=null;
  if(number&&zh&&d&&number>1){
    const meta=await api(base(d.id)+'/translation/'+number+'?summary=true');
    joinedInto=meta.joined_into;
  }
  const pages=number?1:items.reduce((n,x)=>n+x.pages,0),done=outputCount(number?[pageOutput(d,number)]:items,zh);
  if(!done)throw Error(zh?'还没有可导出的译文':'还没有可以导出的识别结果');
  const partial=done<pages;
  const ready=batch?items.filter(x=>outputCount([x],zh)):items;
  if(partial&&!await ask('还有 '+(pages-done)+' 页未完成',
      '共 '+pages+' 页，当前已完成 '+done+' 页。现在导出将跳过'+(zh?'未翻译或译文已过期':'未识别')+'的页面。'+
      (batch?'ZIP 将包含 '+ready.length+' / '+items.length+' 份文件。':''),'仅导出已完成页'))return;
    await flush();
    const stem=joinedInto?outputName(g,d,false,false,null)+'-第'+joinedInto+'-'+number+'页-跨页合译-中文译文':
      outputName(g,d,zh,partial,number);
    const started=performance.now();
    let filename=stem+(batch?'-'+format.toUpperCase()+'.zip':'.'+format);
    if(batch){
      const archive=PaperArchive.create();
      for(const [i,row] of ready.entries()){
        toast('正在批量导出 '+(i+1)+' / '+ready.length+' 份…',30000);
        const incomplete=outputCount([row],zh)<row.pages;
        const name=outputName(null,row,zh,incomplete);
        try{
          const content=await outputBlob(format,base(row.id),name,zh,incomplete);
          const ext=format==='md'&&content.type==='application/zip'?'zip':format;
          await archive.add(name,ext,content);
        }catch(e){throw Error('「'+row.name+'」导出失败。'+e.message)}
      }
      download(archive.finish(),filename);
    }else{
      toast('正在生成'+(g?'合并':'')+'文件…',30000);
      const route=g?groupBase(g.id):base(d.id);
      const blob=await outputBlob(format,route,stem,zh,partial,number);
      if(format==='md'&&blob.type==='application/zip')filename=stem+'.zip';
      download(blob,filename);
    }
    try{
      await api('/api/stats/export','POST',{ids:ready.map(row=>row.id),format,seconds:(performance.now()-started)/1000});
      await update();
      $('statsBtn').classList.add('newReport');
    }catch(e){console.warn('统计未更新',e)}
    toast('已生成 '+filename);
  }finally{exporting=false;paint()}
}
document.querySelectorAll('[data-format]').forEach(b=>b.onclick=ui(async()=>{
  toggleMenu(false);
  const batch=exportScope==='batchExport',grouped=batch||exportScope==='whole';
  await exportDocument(b.dataset.format,grouped?groupOf(id):null,grouped?null:doc(),exportZh,batch,exportScope==='onePage'?page:null);
}));
function openGroupExport(g){
  historyExport=g.id;
  historyBatch=historyZh=false;historyLabels(g);
  $('groupExport').showModal();
}
function historyLabels(g){
  const list=members(g);
  $('histMerge').setAttribute('aria-pressed',String(!historyBatch));
  $('histBatch').setAttribute('aria-pressed',String(historyBatch));
  if(!list.some(row=>row.translated))historyZh=false;
  setVersionButtons('groupVersions',historyZh,list);
  const count=outputCount(list,historyZh),total=list.reduce((n,x)=>n+x.pages,0);
  for(const button of $('groupExport').querySelectorAll('[data-history-format]'))button.disabled=!count||offline||exporting;
  $('groupSummary').textContent='「'+g.name+'」共 '+list.length+' 份文件，已'+(historyZh?'翻译':'识别')+' '+count+' / '+total+' 页。'+
    (historyBatch?'每份文件单独保存，打包下载为 ZIP。':'按组内顺序生成一个文件。');
}
for(const b of [$('histMerge'),$('histBatch')])b.onclick=()=>{
  historyBatch=b.id==='histBatch';
  const g=byGroup(historyExport);if(g)historyLabels(g);
};
document.querySelectorAll('[data-history-format]').forEach(b=>b.onclick=ui(async()=>{
  const g=byGroup(historyExport);$('groupExport').close();
  await exportDocument(b.dataset.historyFormat,g,null,historyZh,historyBatch);
}));
const selected=new Set(),opened=new Set();
let actionGroup=null,reorderGroup=null,editGroup=null,mutating=false;
const byGroup=gid=>(state.groups||[]).find(g=>g.id===gid);
const groupOf=key=>(state.groups||[]).find(g=>g.ids.includes(key));
const groupBase=gid=>'/api/groups/'+gid;
const members=g=>{
  const map=new Map(state.docs.map(d=>[d.id,d]));
  return g.ids.map(k=>map.get(k)).filter(Boolean);
};
function batchFor(d){
  if(!d)return [];
  const g=groupOf(d.id);
  return g?members(g):[d];
}
function suggestedGroup(stem){
  const names=new Set((state.groups||[]).map(g=>g.name));
  let n=1;
  while(names.has(stem+' '+String(n).padStart(2,'0')))n++;
  return stem+' '+String(n).padStart(2,'0');
}
function make(tag,cls,txt){
  const el=document.createElement(tag);el.className=cls;
  if(txt!==undefined)el.textContent=txt;
  return el;
}
function control(label,cls,glyph,fn,showText=false){
  const b=make('button',cls);b.title=label;b.setAttribute('aria-label',label);
  if(glyph)b.innerHTML=icon(glyph);
  if(showText)b.append(document.createTextNode(label));
  b.onclick=ui(fn);
  return b;
}
function tick(label,keys){
  const c=make('input','choose');c.type='checkbox';c.setAttribute('aria-label',label);
  const n=keys.filter(key=>selected.has(key)).length;
  c.checked=n>0&&n===keys.length;c.indeterminate=n>0&&n<keys.length;c.disabled=!keys.length;
  c.onchange=()=>{for(const k of keys){if(c.checked)selected.add(k);else selected.delete(k)}showHistory()};
  return c;
}
function openHistory(){
  $('search').value='';selected.clear();actionGroup=reorderGroup=null;opened.clear();
  const current=groupOf(id);
  if(current)opened.add(current.id);
  showHistory();$('history').showModal();
  $('list').scrollTop=0;
  $('list').querySelector('.present')?.scrollIntoView({block:'nearest'});
}
async function changeHistory(fn,reset=false,removesCurrent=false){
  if(mutating)return;
  mutating=true;
  try{
    if(autoSaveEnabled||removesCurrent)await flush();
    const res=await fn();
    if(reset)selected.clear();
    if(res?.id)opened.add(res.id);
    ++seq;await update();showHistory();paint();
    return res;
  }catch(e){
    await update();showHistory();throw e;
  }finally{mutating=false}
}
function openEditor(mode,g){
  editGroup={mode,original:g,ids:mode==='rename'?[]:[...selected]};
  const rename=mode==='rename',move=mode==='move';
  $('groupTitle').textContent=rename?'重命名分组':move?'移至分组':'新建分组';
  $('targetLabel').hidden=!move;
  const select=$('targetGroup');select.replaceChildren();
  for(const item of state.groups||[])select.add(new Option(item.name+'（'+item.ids.length+' 份）',item.id));
  select.add(new Option('＋ 新建分组','new'));
  $('groupInput').value=rename?g.name:suggestedGroup('分组');
  $('groupDesc').className='';
  $('groupDesc').textContent=rename?'文件内容和顺序不变，组名也用作导出文件名。':
    selected.size?'已选择 '+selected.size+' 份，按勾选顺序加入分组。':'创建后可勾选文件，移至这个分组。';
  showNameField();
  $('groupEditor').showModal();
  if(!$('nameLabel').hidden){$('groupInput').focus();$('groupInput').select()}
}
function showNameField(){
  const move=editGroup.mode==='move';
  $('nameLabel').hidden=move&&$('targetGroup').value!=='new';
  $('saveGroup').textContent=editGroup.mode==='rename'?'保存':move?'确认移动':selected.size?'创建并移入':'创建';
}
$('targetGroup').onchange=showNameField;
$('dismissGroup').onclick=()=>$('groupEditor').close();
$('groupInput').onkeydown=e=>{if(e.key==='Enter'&&!e.isComposing)$('saveGroup').click()};
$('saveGroup').onclick=async()=>{
  if(mutating)return;
  const {mode,original,ids}=editGroup;
  const name=$('groupInput').value.trim(),dest=$('targetGroup').value;
  try{
    $('saveGroup').disabled=true;
    if(!$('nameLabel').hidden&&!name)throw Error('请填写分组名称');
    const g=await changeHistory(()=>{
      if(mode==='rename')return api(groupBase(original.id),'PUT',{name,ids:original.ids,revision:original.revision});
      if(mode==='move'&&dest!=='new')return api(groupBase(dest)+'/add','POST',{ids});
      return api('/api/groups','POST',{name,ids});
    },mode!=='rename');
    if(!g)return;
    $('groupEditor').close();$('search').value='';actionGroup=null;
    showHistory();document.getElementById('folder-'+g.id)?.scrollIntoView({block:'nearest'});
    toast(mode==='rename'?'分组已重命名':ids.length?'已将 '+ids.length+' 份文件移至「'+g.name+'」':'已创建「'+g.name+'」');
  }catch(e){
    if(e===editCancelled)return;
    $('groupDesc').className='error';$('groupDesc').textContent=e.message;
  }
  finally{$('saveGroup').disabled=false}
};
$('newGroup').onclick=()=>openEditor('new');
$('moveTo').onclick=()=>openEditor('move');
$('ungroup').onclick=ui(async()=>{
  const ids=[...selected];
  await changeHistory(()=>api('/api/ungroup','POST',{ids}),true);
  toast('已移至未分组，文件和识别结果已保留');
});
$('clearChecks').onclick=()=>{selected.clear();showHistory()};
async function deleteRecords(ids,batch){
  if(mutating||!ids.length)return;
  const removing=new Set(ids),docs=state.docs.filter(d=>removing.has(d.id));
  if(docs.length!==ids.length)throw Error('记录已更新，请重新选择。');
  if(docs.some(d=>busy(d)||translating()&&state.translation.ids.includes(d.id))){
    toast('所选文件中有任务正在进行，请先停止任务或取消勾选这些文件。',4500);
    return;
  }
  const hidden=ids.filter(key=>!document.getElementById('row-'+key)).length;
  const names=docs.map(d=>(groupOf(d.id)?.name||'未分组')+' / '+d.name);
  // Use all members, not just the rows visible under the current search.
  const full=(state.groups||[]).filter(g=>g.ids.length&&g.ids.every(key=>removing.has(key)));
  const message=(hidden?'其中 '+hidden+' 份在当前列表中不可见。':'')+
    '将永久删除所列文件的工作台副本、识别结果、译文和编辑。原文件和已下载的文件不受影响。';
  if(!await ask('删除选中的 '+ids.length+' 份记录？',message,'删除 '+ids.length+' 份',true,names,full))return;
  const together=full.length>0&&$('dissolveGroups').checked;
  const dissolve=together?Object.fromEntries(full.map(g=>[g.id,g.revision])):{};
  const result=await changeHistory(()=>api('/api/docs/batch-delete','POST',{ids,dissolve}),batch,removing.has(id));
  if(!result)return;
  for(const gid of Object.keys(dissolve)){
    opened.delete(gid);
    if(actionGroup===gid)actionGroup=null;
    if(reorderGroup===gid)reorderGroup=null;
  }
  toast('已删除 '+result.deleted+' 份记录'+(together?'，已解散 '+full.length+' 个分组':'')+
    (result.pending?'，其中 '+result.pending+' 份本地副本未能完全清理。':''));
}
$('batchDelete').onclick=ui(async()=>{
  if(selected.size>=2)await deleteRecords([...selected],true);
});
async function shift(g,key,delta){
  const ids=g.ids.slice(),a=ids.indexOf(key),b=a+delta;
  if(a<0||b<0||b>=ids.length)return;
  [ids[a],ids[b]]=[ids[b],ids[a]];
  await changeHistory(()=>api(groupBase(g.id),'PUT',{ids,name:g.name,revision:g.revision}));
  document.getElementById('row-'+key)?.scrollIntoView({block:'nearest'});
}
function rowFor(d,g,idx){
  const row=make('div','entry'+(id===d.id?' current':'')+(selected.has(d.id)?' selected':''));
  row.id='row-'+d.id;
  row.append(tick('选择 '+d.name,[d.id]));
  const btn=make('button','rowName');
  if(g)btn.append(make('span','position',idx+1));
  const tile=make('span','tile '+(d.kind==='pdf'?'pdf':''));
  tile.innerHTML=icon(d.kind==='pdf'?'file':'image');
  const desc=make('span','desc');
  const at=new Date(d.created*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  const details=(d.status==='done'&&d.edited?'已编辑':statusLabels[d.status])+(d.pages>1?'　'+d.done+'/'+d.pages+' 页':'')+(d.translated?' · 已译 '+d.translated+' 页':'');
  desc.append(make('strong','',d.name+(d.sample?' · 示例':'')),make('small','',at+'　·　'+details));
  btn.append(tile,desc);btn.title=d.name;btn.onclick=ui(async()=>{
    await flush();$('history').close();await select(d.id);
  });
  row.append(btn);
  if(g&&reorderGroup===g.id){
    const up=control('上移 '+d.name,'square reorder','up',()=>shift(g,d.id,-1));
    const down=control('下移 '+d.name,'square reorder','down',()=>shift(g,d.id,1));
    up.disabled=idx===0||!!$('search').value.trim();
    down.disabled=idx===g.ids.length-1||!!$('search').value.trim();
    row.append(up,down);
  }else{
    const side=control(busy(d)?'取消识别':'移除记录','square',busy(d)?'stop':'trash',async()=>{
      if(busy(d))await api(base(d.id)+'/cancel','POST');
      else if(g?.ids.length===1)return deleteRecords([d.id],false);
      else{
        if(!await ask('移除本地记录？','将删除“'+d.name+'”的工作台副本、识别结果、译文和编辑。仅移出分组时，请勾选文件后点“移出分组”。','移除',true))return;
        if(id===d.id)await flush();
        await api(base(d.id),'DELETE');selected.delete(d.id);
      }
      await update();showHistory();paint();
    });
    row.append(side);
  }
  return row;
}
function groupSection(g,entries,searching){
  const box=make('section','groupBox');box.id='folder-'+g.id;
  const current=g.ids.includes(id),expanded=searching||opened.has(g.id);
  const head=make('div','groupLine'+(current?' present':''));
  head.append(tick('全选 '+g.name,entries.map(d=>d.id)));
  const title=control(g.name,'groupTitle',expanded?'down':'next',()=>{
    if(opened.has(g.id))opened.delete(g.id);else opened.add(g.id);
    showHistory();
  });
  title.setAttribute('aria-expanded',String(expanded));
  title.insertAdjacentHTML('beforeend',icon('folder'));title.append(make('strong','',g.name));
  const rows=members(g),totals=ocrTotals(rows);
  const counter=make('span','count',totals.done+' / '+totals.total+' '+totals.unit);counter.title='已识别 / 本组总量';
  const exp=control('导出整组','groupDownload','download',()=>openGroupExport(g),true);
  exp.disabled=!rows.length||exporting||offline;
  const actions=control('管理 '+g.name,'square','more',()=>{
    actionGroup=actionGroup===g.id?null:g.id;
    reorderGroup=null;
    if(actionGroup)opened.add(g.id);
    showHistory();
  });
  head.append(title,counter,exp,actions);box.append(head);
  if(actionGroup===g.id){
    const groupActions=make('div','groupOptions');
    const sorting=reorderGroup===g.id;
    const order=control(sorting?'完成排序':'调整顺序',sorting?'active':'',null,()=>{
      reorderGroup=sorting?null:g.id;
      opened.add(g.id);$('search').value='';showHistory();
    },true);
    order.disabled=rows.length<2;
    const rename=control('重命名','',null,()=>openEditor('rename',g),true);
    const dissolve=control('解散分组','',null,async()=>{
      if(!await ask('解散分组？','「'+g.name+'」内的文件将回到未分组，所有原图、识别结果和编辑都会保留。','解散分组',true))return;
      await changeHistory(()=>api(groupBase(g.id),'DELETE'));
      actionGroup=reorderGroup=null;opened.delete(g.id);
      toast('已解散分组，所有文件均已保留');
    },true);
    groupActions.append(order,rename,dissolve);box.append(groupActions);
  }
  if(expanded){
    if(!entries.length)box.append(make('p','noDocs','勾选下方文件，再点“移至分组”即可添加。'));
    for(const d of entries)box.append(rowFor(d,g,g.ids.indexOf(d.id)));
  }
  return box;
}
function showHistory(){
  const list=$('list'),q=$('search').value.trim().toLowerCase();
  const fragment=document.createDocumentFragment();
  const live=new Set(state.docs.map(d=>d.id));
  for(const k of selected)if(!live.has(k))selected.delete(k);
  const match=d=>d.name.toLowerCase().includes(q);
  const assigned=new Set();
  for(const g of state.groups||[]){
    for(const k of g.ids)assigned.add(k);
    const hit=g.name.toLowerCase().includes(q);
    const entries=members(g).filter(d=>hit||match(d));
    if(!hit&&!entries.length)continue;
    fragment.append(groupSection(g,entries,Boolean(q)));
  }
  const loose=state.docs.filter(d=>!assigned.has(d.id)&&match(d));
  if(loose.length){
    const section=make('section','groupBox');
    const title=make('div','ungrouped');
    title.append(tick('全选未分组',loose.map(d=>d.id)),make('span','','未分组 · '+loose.length));
    section.append(title);
    for(const d of loose)section.append(rowFor(d,null,0));
    fragment.append(section);
  }
  list.replaceChildren(fragment);
  if(!list.children.length)list.append(make('p','noDocs',q?'未找到匹配的分组或文件':'还没有本地记录'));
  $('selectionActions').hidden=!selected.size;
  $('batchDelete').hidden=selected.size<2;
  $('selectedCount').textContent='已选 '+selected.size+' 份';
  $('ungroup').disabled=![...selected].some(k=>assigned.has(k));
}
$('past').onclick=$('groupChip').onclick=openHistory;
$('search').oninput=showHistory;

$('local').onclick=ui(()=>openPreferences('service'));
$('settings').onclick=ui(()=>openPreferences('general'));
$('quit').onclick=ui(async()=>{
  if(state.docs.some(busy)||translating()){toast('仍有任务，请先完成或取消');return}
  if(!await ask('退出本地服务？','已保存的内容会保留。下次使用时，请双击启动脚本。','退出服务',true))return;
  await flush();await api('/api/quit','POST');
  clearTimeout(pollTimer);quitting=offline=true;$('info').close();paint();
  toast('服务已退出，可以关闭本页',10000);
});
// Page numbers always mean the actual page of one document on the server.
// A separate, ordered list lets single-page scans share a file navigator.
const currentBatch=()=>batchFor(doc());
function updateNavigation(d){
  const group=currentBatch(),index=group.findIndex(x=>x.id===d.id);
  const many=group.length>1,paged=d.kind==='pdf'||d.pages>1;
  const images=group.every(x=>x.kind==='image');
  $('filePager').hidden=!many;
  $('pagePager').hidden=!paged;
  $('single').hidden=paged;
  $('single').textContent='单张图片';
  $('fileLabel').textContent=images?'图片':'文件';
  const unit=images?'张图片':'个文件';
  $('filePrev').title='上一'+unit;
  $('fileNext').title='下一'+unit;
  for(const k of ['filePrev','fileNext'])$(k).setAttribute('aria-label',$(k).title);
  $('fileNo').setAttribute('aria-label',images?'跳转到第几张图片':'跳转到第几个文件');
  $('filePrev').disabled=index<=0;
  $('fileNext').disabled=index>=group.length-1;
  if(document.activeElement!==$('fileNo'))$('fileNo').value=index+1;
  $('fileCount').textContent='/ '+group.length;
  $('prev').disabled=page<=1;
  $('next').disabled=page>=d.pages;
  if(document.activeElement!==$('page'))$('page').value=page;
  $('pages').textContent='/ '+d.pages;
  $('page').disabled=d.pages<=1;
  if(many){
    const completed=group.filter(x=>x.status==='done').length;
    $('filePager').title='本组已完成 '+completed+' / '+group.length+' 份，按组内顺序切换';
    if(images){
      $('meta').textContent=$('meta').textContent.replace(/1 页$/,group.some(busy)?'本组共 '+group.length+' 张':'本组已完成 '+completed+' / '+group.length+' 张');

    }
  }
}
async function goNumber(isFile,n){
  const d=doc();if(!d)return;
  const group=currentBatch();
  const input=isFile?$('fileNo'):$('page');
  const last=isFile?group.length:d.pages;
  const pos=isFile?group.findIndex(x=>x.id===id)+1:page;
  const dst=Number(n);
  if(!Number.isInteger(dst)||dst<1||dst>last){
    input.value=pos;toast('请输入 1 到 '+last+' 之间的整数');return;
  }
  // Keep the page/file number aligned with the visible document while confirming edits.
  input.value=pos;
  if(pos===dst)return;
  try{
    await select(isFile?group[dst-1].id:d.id,isFile?1:dst,true);
  }catch(e){input.value=pos;throw e}
}
function stepBy(isFile,delta){
  const group=currentBatch();
  const next=(isFile?group.findIndex(x=>x.id===id)+1:page)+delta;
  if(next>=1&&next<=(isFile?group.length:doc()?.pages))return goNumber(isFile,next);
}
for(const [file,back,key,forward] of [[true,'filePrev','fileNo','fileNext'],[false,'prev','page','next']]){
  $(back).onclick=ui(()=>stepBy(file,-1));$(forward).onclick=ui(()=>stepBy(file,1));
  const field=$(key);
  field.onfocus=()=>field.select();
  field.onchange=ui(()=>goNumber(file,field.value.trim()));
  field.onkeydown=e=>{
    if(e.key==='Escape'){
      field.value=file?currentBatch().findIndex(x=>x.id===id)+1:page;
      field.blur();e.stopPropagation();
    }else if(e.key==='Enter')field.blur();
  };
}
document.addEventListener('keydown',e=>{
  if(!doc()||e.defaultPrevented||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey||e.isComposing||
     e.target.closest('input,textarea,[contenteditable],#split')||document.querySelector('dialog[open]')||!$('exports').hidden)return;
  if(e.key!=='ArrowLeft'&&e.key!=='ArrowRight')return;
  const file=doc().pages===1;
  if(file&&currentBatch().length<2)return;
  if(e.target.closest('#canvas')&&canvas.scrollWidth>canvas.clientWidth+1)return;
  e.preventDefault();ui(stepBy)(file,e.key==='ArrowLeft'?-1:1);
});
// On a narrow screen keep the controls below both views and reserve the same
// height whether a task is running or not.
const compact=matchMedia('(max-width:800px)');
function positionNav(){
  const foot=compact.matches?$('compactNav'):$('originalFooter');
  foot.prepend($('navBlock'));
  (compact.matches?foot:$('taskDock')).append($('taskProgress'));
}
compact.addEventListener('change',positionNav);positionNav();
initTranslationUI();
initPaperMT();
ui(async()=>{try{await update(true)}finally{wake()}})();
