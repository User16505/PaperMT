'use strict';
let paperPrefs=null, preferenceRead=0;
let preferenceSaving=Promise.resolve(), subjectSaving=false, profileDrafts={}, profileTab='prompt';
const pathLabels={
  ocr_server:'OCR 推理程序',ocr_model:'OCR 语言模型',vision:'视觉投影模型',
  layout:'版面模型目录',translation_server:'翻译推理程序',translation_model:'翻译模型'
};
const pageAvailable=(d,n)=>d.processed?d.processed.includes(n):d.done>=n;
function appearance(value,persist=false){
  value=applyColorMode(value);
  for(const b of $('themeSwitch').children)b.setAttribute('aria-pressed',String(value===b.dataset.mode));
  for(const b of $('appearances').children)b.setAttribute('aria-pressed',String(value===b.dataset.color));
  if(persist){try{localStorage.setItem('paperMT.theme',value)}catch{}}
}
function fillSubjects(select,prefs){
  if(!select.dataset.ready){
    select.replaceChildren(...Object.entries(prefs.profiles).map(([id,p])=>new Option(p.name,id)));
    select.dataset.ready='1';
  }
  select.value=prefs.discipline;
}
function paintSubjectMenu(prefs){
  const menu=$('subjectMenu'),trigger=$('subjectSwitch');
  if(!menu.childElementCount){
    for(const [key,name] of [...Object.entries(prefs.profiles).map(([id,p])=>[id,p.name]),['edit','编辑学科预设']]){
      const b=document.createElement('button');
      b.type='button';b.tabIndex=-1;b.dataset.subject=key;
      b.setAttribute('role',key==='edit'?'menuitem':'menuitemradio');
      b.innerHTML=icon(key==='edit'?'settings':'check');
      b.append(document.createTextNode(name));
      menu.append(b);
    }
  }
  trigger.value=prefs.discipline;
  $('subjectName').textContent=prefs.profiles[prefs.discipline].name;
  trigger.setAttribute('aria-label','切换学科预设，当前为'+$('subjectName').textContent);
  for(const item of menu.querySelectorAll('[role=menuitemradio]')){
    item.setAttribute('aria-checked',String(item.dataset.subject===prefs.discipline));
  }
}
function initSubjectMenu(){
  const menu=$('subjectMenu'), trigger=$('subjectSwitch'), chip=trigger.parentElement;
  function close(restore=false){
    menu.hidden=true;trigger.setAttribute('aria-expanded','false');
    if(restore)trigger.focus({preventScroll:true});
  }
  function open(last=false){
    if(trigger.disabled)return;
    menu.hidden=false;trigger.setAttribute('aria-expanded','true');
    (last?menu.lastElementChild:menu.querySelector('[aria-checked=true]'))?.focus({preventScroll:true});
  }
  trigger.onclick=()=>menu.hidden?open():close(true);
  menu.onclick=ui(async event=>{
    const b=event.target.closest('button[data-subject]');
    if(!b)return;
    const id=b.dataset.subject;
    close(true);
    if(id==='edit')return openPreferences('prompts');
    if(id===paperPrefs.discipline)return;
    await quickSetting('discipline',id);
    if(document.activeElement===document.body)trigger.focus({preventScroll:true});
  });
  chip.addEventListener('keydown',e=>{
    if(e.key==='Tab'){close(true);return}
    if(e.key==='Escape'&&!menu.hidden){e.preventDefault();close(true);return}
    if(!menu.hidden&&['ArrowLeft','ArrowRight'].includes(e.key)){e.stopPropagation();return}
    if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
    e.preventDefault();
    if(menu.hidden){open(e.key==='ArrowUp'||e.key==='End');return}
    const buttons=[...menu.children],i=buttons.indexOf(document.activeElement);
    const n=e.key==='Home'?0:e.key==='End'?buttons.length-1:i+(e.key==='ArrowDown'?1:-1);
    buttons[(n+buttons.length)%buttons.length].focus();
  });
  for(const type of ['pointerdown','focusin'])document.addEventListener(type,e=>{
    if(!menu.hidden&&!chip.contains(e.target))close();
  });
  window.addEventListener('blur',()=>close());
}
function reflectPreferences(prefs){
  paperPrefs=prefs;
  if(!$('path-ocr_server'))initPathFields(prefs);
  $('configureLocal').hidden=!('ocr_python' in prefs.paths)||!Object.keys(prefs.issues).length;
  setAutoSave(prefs.auto_save!==false);
  appearance(prefs.theme,true);
  paintSubjectMenu(prefs);
  fillSubjects($('trSubject'),prefs);
  $('subjectSwitch').disabled=subjectSaving;
  if($('translationDialog').open)updatePlan();
}
function announcePreferences(){
  try{localStorage.setItem('paperMT.revision',String(paperPrefs.revision))}catch{}
}
function quickSetting(field,value){
  const key=++preferenceRead;
  const subject=field==='discipline';
  if(subject){
    subjectSaving=true;
    $('subjectSwitch').disabled=$('trSubject').disabled=true;
    if($('translationDialog').open)updatePlan();
  }else appearance(value);
  preferenceSaving=preferenceSaving.then(async()=>{
    const prefs=await api('/api/settings');
    paperPrefs=prefs[field]===value?prefs:await api('/api/settings/quick','PUT',{
      revision:prefs.revision,[field]:value
    });
    announcePreferences();
    if(subject&&translating())toast('已切换至'+paperPrefs.profiles[value].name+'，从下次翻译生效');
  }).catch(e=>{
    toast((subject?'学科切换失败。':'外观未保存。')+e.message);
  }).finally(()=>{
    if(subject)subjectSaving=false;
    if(key===preferenceRead){
      if(paperPrefs)reflectPreferences(paperPrefs);
      else appearance(initialMode,true);
    }
  });
  return preferenceSaving;
}
function editPanel(tab='prompt'){
  if(typeof tab==='boolean')tab=tab?'rules':'prompt';
  profileTab=tab;
  const panels={prompt:'promptPanel',rules:'rulesPanel',labels:'labelsPanel',terms:'termsPanel'};
  for(const [name,id] of Object.entries(panels))$(id).hidden=name!==tab;
  $('editPrompt').setAttribute('aria-pressed',String(tab==='prompt'));
  $('editRules').setAttribute('aria-pressed',String(tab==='rules'));
  $('editLabels').setAttribute('aria-pressed',String(tab==='labels'));
  $('editTerms').setAttribute('aria-pressed',String(tab==='terms'));
  const titles={prompt:'当前学科的提示词与翻译术语',rules:'当前学科的译后纠错规则',
    labels:'当前学科保留原文的技术标签',terms:'当前学科的术语补全规则'};
  $('resetProfileTab').title='仅重置'+titles[tab];
  showOriginal();
}
function showOriginal(){
  $('restoreOriginal').hidden=$('promptPanel').hidden||$('prefSubject').value!=='electrical'||
    !paperPrefs.original_prompt||profileDrafts.electrical.prompt===paperPrefs.original_prompt;
}
function showSubject(id){
  $('prefSubject').value=id;
  const p=paperPrefs.profiles[id],draft=profileDrafts[id];
  $('profileNote').textContent=p.description;
  $('promptText').value=draft.prompt;
  $('ruleText').value=draft.rules;
  $('labelText').value=draft.keep_labels;
  $('termText').value=draft.term_fixes;
  $('profileEnabled').checked=draft.enabled;
  $('ruleHint').textContent=id==='electrical'?'包含原有电气工程纠错，可在下方添加规则。':'以下规则只在「'+p.name+'」中使用。';
  showOriginal();
}
function showPreferences(section){
  for(const b of document.querySelectorAll('[data-section]')){
    const here=b.dataset.section===section;
    b.setAttribute('aria-pressed',String(here));
    $(b.dataset.section).hidden=!here;
  }
  $('info').querySelector('.prefBody').scrollTop=0;
  if(section==='service')showTranslatorInfo();
}
function displayPaths(values,issues={}){
  for(const k of Object.keys(pathLabels)){
    const input=$('path-'+k);
    input.value=values[k];
    input.setAttribute('aria-invalid',String(!!issues[k]));
    input.title=issues[k]||values[k];
    $('msg-'+k).textContent=issues[k]||'';
  }
}
async function readPreferences(){
  const key=++preferenceRead;
  const prefs=await api('/api/settings');
  if(key!==preferenceRead)return false;
  reflectPreferences(prefs);
  return true;
}
async function openPreferences(section){
  await preferenceSaving;
  if(!await readPreferences())return;
  $('prefError').hidden=true;
  profileDrafts=Object.fromEntries(Object.entries(paperPrefs.profiles).map(([id,{prompt,rules,enabled,keep_labels,term_fixes}])=>
    [id,{prompt,rules,enabled,keep_labels,term_fixes}]));
  fillSubjects($('prefSubject'),paperPrefs);
  showSubject(paperPrefs.discipline);editPanel(false);
  $('skipReferences').checked=paperPrefs.skip_references;
  $('formulaImageFallback').checked=paperPrefs.formula_image_fallback!==false;
  $('autoSave').checked=paperPrefs.auto_save!==false;
  $('engineRoot').value='';
  displayPaths(paperPrefs.paths,paperPrefs.issues);
  showPreferences(section);
  $('info').showModal();
}
async function savePreferences(){
  if(!paperPrefs||$('prefSave').disabled)return;
  $('prefSave').disabled=true;
  const paths=Object.fromEntries(Object.keys(pathLabels).map(k=>[k,$('path-'+k).value]));
  try{
    const discipline=$('prefSubject').value,profile_edits={};
    for(const [id,draft] of Object.entries(profileDrafts)){
      if(!draft.prompt.trim()){
        showPreferences('prompts');showSubject(id);editPanel(false);$('promptText').focus();
        throw Error(paperPrefs.profiles[id].name+' · 提示词不能为空，可以恢复默认。');
      }
      if(Object.keys(draft).some(k=>draft[k]!==paperPrefs.profiles[id][k]))profile_edits[id]=draft;
    }
    const prefs=await api('/api/settings','PUT',{
      revision:paperPrefs.revision,theme:document.documentElement.dataset.mode,
      discipline,profile_edits,prompt:profileDrafts[discipline].prompt,
      auto_save:$('autoSave').checked,skip_references:$('skipReferences').checked,
      formula_image_fallback:$('formulaImageFallback').checked,paths
    });
    reflectPreferences(prefs);announcePreferences();$('info').close();
    toast(translating()?'已保存，当前任务沿用原预设':'已保存 · '+prefs.profiles[discipline].name);
  }catch(e){
    for(const [id,p] of Object.entries(paperPrefs.profiles)){
      if(e.message.startsWith(p.name+' · ')){
        showPreferences('prompts');showSubject(id);
        if(e.message.includes('保留标签')){editPanel('labels');$('labelText').focus()}
        else if(e.message.includes('术语补全')){editPanel('terms');$('termText').focus()}
        else if(e.message.includes('第')){editPanel('rules');$('ruleText').focus()}
        else {editPanel('prompt');$('promptText').focus()}
        break;
      }
    }
    $('prefError').textContent=e.message;$('prefError').hidden=false;
  }finally{$('prefSave').disabled=false}
}
function initPathFields(prefs){
  if('ocr_python' in prefs.paths){
    Object.assign(pathLabels,{ocr_python:'OCR Python',postprocess:'跨页目录（可选）',
      ocr_backend:'OCR 后端',translation_backend:'翻译后端'});
    $('engineHelp').textContent='本版不下载引擎和模型。请指定安装了 PaddleOCR 的 python.exe、PP-DocLayoutV4 目录和本地模型。跨页目录需包含 bundle.json。下方后端仅控制 llama.cpp，版面分析使用 CPU。';
  }
  for(const [k,title] of Object.entries(pathLabels)){
    const label=make('label','prefPath');
    const backend=k.endsWith('_backend');
    const input=make(backend?'select':'input','');input.id='path-'+k;
    if(backend){
      for(const name of ['CPU','Vulkan','CUDA'])input.add(new Option(name,name.toLowerCase()));
    }else{
      input.type='text';input.spellcheck=false;
      if(k==='ocr_python')input.placeholder='已安装 PaddleOCR 的 python.exe';
      if(k==='postprocess')input.placeholder='包含 bundle.json 的目录';
    }
    const error=make('small','error');error.id='msg-'+k;
    label.append(make('span','',title),input,error);
    $('pathInputs').append(label);
  }
}
function initPaperMT(){
  $('configureLocal').onclick=ui(()=>openPreferences('engines'));
  for(const btn of document.querySelectorAll('[data-section]'))btn.onclick=()=>showPreferences(btn.dataset.section);
  for(const btn of $('appearances').children)btn.onclick=()=>appearance(btn.dataset.color);
  appearance(document.documentElement.dataset.mode);
  for(const btn of $('themeSwitch').children)btn.onclick=()=>quickSetting('theme',btn.dataset.mode);
  initSubjectMenu();
  $('trSubject').onchange=ui(()=>quickSetting('discipline',$('trSubject').value));
  $('prefSubject').onchange=()=>showSubject($('prefSubject').value);
  $('editPrompt').onclick=()=>editPanel(false);
  $('editRules').onclick=()=>editPanel(true);
  $('editLabels').onclick=()=>editPanel('labels');
  $('editTerms').onclick=()=>editPanel('terms');
  const draft=()=>profileDrafts[$('prefSubject').value];
  $('promptText').oninput=()=>{draft().prompt=$('promptText').value;showOriginal()};
  $('ruleText').oninput=()=>{draft().rules=$('ruleText').value};
  $('labelText').oninput=()=>{draft().keep_labels=$('labelText').value};
  $('termText').oninput=()=>{draft().term_fixes=$('termText').value};
  $('profileEnabled').onchange=()=>{draft().enabled=$('profileEnabled').checked};
  $('restoreOriginal').onclick=()=>{draft().prompt=paperPrefs.original_prompt;showSubject('electrical')};
  $('resetProfileTab').onclick=()=>{
    const id=$('prefSubject').value,profile=paperPrefs.profiles[id];
    if(profileTab==='prompt')draft().prompt=profile.default_prompt;
    else if(profileTab==='rules')Object.assign(draft(),{rules:profile.default_rules,enabled:true});
    else if(profileTab==='labels')draft().keep_labels=profile.default_keep_labels;
    else draft().term_fixes=profile.default_term_fixes;
    showSubject(id);
  };
  $('resetPaths').onclick=()=>displayPaths(paperPrefs.defaults);
  $('fillPaths').onclick=()=>{
    const dir=$('engineRoot').value.trim().replace(/^"|"$/g,'').replace(/[\\/]+$/,'');
    if(!dir){$('engineRoot').focus();return}
    const values=Object.fromEntries(Object.keys(pathLabels).map(k=>[k,$('path-'+k).value]));
    for(const [key,original] of Object.entries(paperPrefs.defaults)){
      if(key.endsWith('_server')||key.endsWith('_model')||key==='vision'){
        const tail=original.split(/[\\/]/).slice(-2);
        if(key.endsWith('_server'))tail[0]=values[key.replace('_server','_backend')]||tail[0];
        values[key]=dir+'\\'+tail.join('\\');
      }
    }
    displayPaths(values);
  };
  $('prefSave').onclick=savePreferences;
  $('prefCancel').onclick=()=>$('info').close();
  $('info').addEventListener('close',()=>{if(paperPrefs)appearance(paperPrefs.theme)});
  window.addEventListener('storage',ui(async e=>{
    if(e.key!=='paperMT.revision'||$('info').open||$('translationDialog').open)return;
    await preferenceSaving;
    if(!$('info').open&&!$('translationDialog').open)await readPreferences();
  }));
  $('statsBtn').onclick=ui(()=>openReports());
  initReportControls();
  ui(readPreferences)();
}
