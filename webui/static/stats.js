'use strict';
let reportItems=[],reportData=null,reportPage=0,reportTab=0,reportEpoch=0,reportNext=0,reportLoading=false,reportError=null;
const taskKinds={translate:'翻译',ocr:'识别',export:'导出'};
const taskStatus={done:'已完成',running:'进行中',cancelled:'已停止',error:'未完成'};
const timing=s=>s==null?'—':s===0?'0 秒':s<.001?'< 1 毫秒':s<1?Math.round(s*1000)+' 毫秒':
  s<60?s.toFixed(2)+' 秒':Math.floor(s/60)+' 分 '+(s%60).toFixed(1)+' 秒';
const statNum=x=>x==null?'—':x.toLocaleString('zh-CN');
const rate=(n,s)=>n!=null&&s>0?(n/s).toFixed(1)+' t/s':'—';
const reportName=doc=>state.docs.find(d=>d.id===doc)?.name||'文件';
const statPage=(t,p)=>(t.ids.length>1?'文件 '+(t.ids.indexOf(p.doc)+1)+' · ':'')+'第 '+p.number+' 页';
const note=(box,text)=>box.append(make('p','metricNote',text));
const statTitle=(box,text)=>box.append(make('h3','',text));
function reportTitle(t){
  const name=(t.ids.length>1&&state.groups?.find(g=>g.ids.length===t.ids.length&&g.ids.every(x=>t.ids.includes(x)))?.name)||reportName(t.ids[0]);
  const when=new Date(t.started*1000).toLocaleString('zh-CN',{month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false});
  return when+'　'+taskKinds[t.kind]+' · '+name;
}
function statCards(box,values){
  const cards=make('div','summaryCards');
  for(const [label,val] of values.filter(Boolean)){
    const card=make('div','');
    card.append(make('span','',label),make('b','',val));
    cards.append(card);
  }
  if(cards.childElementCount)box.append(cards);
}
function statTable(box,head,rows){
  if(!rows.length)return;
  const wrap=make('div','reportTable'),table=make('table',''),tr=make('tr',''),body=make('tbody','');
  for(const h of head)tr.append(make('th','',h));
  table.createTHead().append(tr);
  for(const row of rows){
    const r=make('tr','');
    for(const col of row)r.append(make('td','',col??'—'));
    body.append(r);
  }
  table.append(body);wrap.append(table);box.append(wrap);
}
function reportOverview(box,t){
  const head=make('div','metricHead');
  const total=t.elapsed+(t.export||0);
  const caption=[taskStatus[t.status]];
  if(t.scan_pages)caption.push('识别 '+t.scan_pages+' 页');
  if(t.translations)caption.push('译文 '+t.translations+' 页');
  head.append(make('span','',caption.join(' · ')),make('strong','','总耗时 '+timing(total)));
  box.append(head);
  const calls=t.calls||[],q=t.pipeline;
  statCards(box,[
    t.ocr&&['整页识别',timing(t.recognition)],t.regions&&['识别区域',statNum(t.regions)+' 个'],
    t.translation&&['翻译请求',t.tr_calls==null?'—':t.tr_calls+' 次'],
    (t.version?t.decode:t.generation)&&['生成速度',t.version?rate(t.decode_tokens,t.decode):rate(t.generated,t.generation)],
    q&&t.ocr&&t.tr_calls&&['实际并行',timing(q.parallel)]
  ]);
  const stages=[['render',t.version?'PDF 渲染':'PDF 页面准备'],['native','PDF 原生解析'],['layout','版面分析'],
    ['body','正文识别'],['formula','公式识别'],['table','表格识别'],['translation','翻译'],
    ['export','文档导出'+(t.export_format?' · '+t.export_format.toUpperCase():'')]];
  const shown=stages.filter(([k])=>t[k]>0);
  if(shown.length)statTitle(box,'阶段耗时');
  const peak=Math.max(...shown.map(([k])=>t[k]),0.001);
  for(const [k,label] of shown){
    const line=make('div','metricLine'),bar=make('span','metricBar'),fill=make('span','');
    fill.style.width=Math.max(.7,100*t[k]/peak)+'%';
    bar.append(fill);line.append(make('span','',label),bar,make('b','',timing(t[k])));box.append(line);
  }
  const reuse=[];
  if(t.ocr_hits)reuse.push('复用原文 '+t.ocr_hits+' / '+t.ocr_count+' 页');
  if(t.tr_hits)reuse.push('复用译文 '+t.tr_hits+' / '+t.tr_count+' 页');
  if(reuse.length)note(box,reuse.join('，')+'。');
  if(t.preview)note(box,'PDF 渲染中有 '+timing(t.preview)+' 在任务开始前已完成，复用了预览图，这段时间不计入总耗时。');
  if(t.version&&t.kind!=='export')note(box,'只列出有实测数据的阶段。同类区域并发耗时取并集，跨阶段可能重叠。总耗时计入排队、加载和最近一次导出。');
  if(!t.version)note(box,'旧版任务只保留了当时的汇总数据。新任务可查看逐页、请求及资源明细。');
  const issues=t.issues||{};
  const reason={ocr:'相同页图重复识别',crop:'同页相同区域再次识别',translate:'相同原文重复翻译',request:'输入相同的请求',ocr_retry:'OCR 重试',
    retry:'翻译补译或重试',repeat_retry:'其中同页重复重试',failed:'翻译请求失败',cut:'识别输出截断',long_ocr:'区域生成超过 120 秒',long_tr:'翻译生成超过 120 秒',
    reload_ocr:'重复加载 OCR',reload_tr:'重复启动翻译模型',wait:'未解释的空档超过 5 秒'};
  const flags=Object.entries(issues).filter(([,v])=>v>0).map(([k,v])=>(reason[k]||k)+' '+v+' 次');
  if(t.version&&t.kind!=='export'){
    statTitle(box,'运行检查');
    const markers=calls.filter(c=>c.retry_reason==='marker').length;
    const leaks=calls.filter(c=>c.retry_reason==='untranslated').length;
    const issue=flags.length?flags.join(' · ')+(markers?'。其中 '+markers+' 次由公式或术语标记校验触发。':'')+
      (leaks?' 漏译补译 '+leaks+' 次，已计入重试总数。':''):'已记录的调用中未发现重复处理、重试或异常等待。';
    box.append(make('div','diagnostic',issue));
    if(flags.length)note(box,'相同内容也可能来自重复页、页眉或固定术语。请结合明细判断。');
  }
}
function reportPages(box,t){
  const p=t.pages[reportPage]||t.pages[0];
  if(!p)return note(box,'还没有页面记录。');
  const pick=make('select','reportPage');pick.setAttribute('aria-label','选择文件与页码');
  t.pages.forEach((v,i)=>pick.append(new Option(statPage(t,v)+' · '+reportName(v.doc),i)));
  pick.value=String(t.pages.indexOf(p));
  pick.onchange=()=>{reportPage=Number(pick.value);drawReport();$('reportBody').querySelector('select')?.focus()};
  box.append(pick);
  statCards(box,[
    p.width&&['输入尺寸',p.width+' × '+p.height],
    ['整页识别',p.cached?'复用原文':timing(p.recognition)],
    ['翻译',p.tr_cached?'复用译文':timing(p.translation)],p.ocr_calls!=null&&['区域模型调用',p.ocr_calls+' 次'],
    p.ocr_tokens!=null&&['OCR 输出',statNum(p.ocr_tokens)+' token']
  ]);
  const steps=[['PDF 渲染'+(p.preview?'（预览）':''),p.render],['版面分析',p.layout],['正文',p.body],['公式',p.formula],['表格',p.table]].filter(x=>x[1]!=null);
  if(steps.length)note(box,steps.map(([k,v])=>k+' '+timing(v)).join('　'));
  if(p.preview&&!p.render)note(box,'复用了已有预览，原渲染时间未记录。');
  if(p.tr_calls)note(box,'翻译请求 '+p.tr_calls+' 次，输入 / 输出 '+statNum(p.input_tokens)+' / '+statNum(p.output_tokens)+' token。');
  if(!p.regions?.length)return;
  statTitle(box,'识别区域 · '+p.regions.length);
  const kinds={formula:'公式',table:'表格',body:'正文'};
  statTable(box,['区域','类型','输入尺寸','耗时','等待','调用','输出 token'],p.regions.map((r,i)=>[
    (r.index??i+1)+(r.duplicate?' · 重复':''),(kinds[r.kind]||r.kind||'')+' · '+(r.label||'—'),r.width?r.width+' × '+r.height:'—',timing(r.seconds),
    timing(r.wait),r.calls,statNum(r.tokens)]));
  note(box,'区域按版面顺序排列。输入尺寸单位为像素。未调用模型或引擎未返回的数据用横线表示。');
}
function reportCalls(box,t){
  const calls=t.calls||[];
  if(!calls.length)return note(box,'暂无翻译模型请求。');
  statCards(box,[['输入 token',statNum(t.input_tokens)],['输出 token',statNum(t.output_tokens)],
    ['预填充速度',rate(t.prefill_tokens,t.prefill)],['生成速度',rate(t.decode_tokens,t.decode)]]);
  const ctx=(n,limit)=>n!=null&&limit?n+' / '+limit+' ('+(100*n/limit).toFixed(1)+'%)':'—';
  note(box,'峰值上下文 '+ctx(t.context,t.limit)+'。输入含复用前缀，缓存 '+statNum(t.cached_tokens)+' token。速度按实测 token 总数除以对应阶段总秒数计算。');
  note(box,'累计预填充 '+timing(t.prefill)+'，生成 '+timing(t.decode)+'，请求内额外耗时 '+timing(t.overhead)+'，请求外处理 '+timing(t.other)+'。');
  const causes={marker:'标记补译',structure:'段落重试',length:'长度重试',transport:'连接重试',untranslated:'漏译补译'};
  const retries=calls.filter(c=>c.retry);
  if(retries.length){
    const summary=Array.from(new Set(retries.map(c=>c.retry_reason)),key=>{
      const rows=retries.filter(c=>c.retry_reason===key);
      const total=field=>rows.every(c=>c[field]!=null)?rows.reduce((s,c)=>s+c[field],0):null;
      return [causes[key]||'其他',rows.length,rows.filter(c=>c.duplicate).length,timing(total('seconds')),
        statNum(total('input_tokens')),statNum(total('output_tokens'))];
    });
    statTitle(box,'补译和重试 · '+retries.length+' 次，已计入请求总数');
    statTable(box,['原因','请求数','其中重复','耗时','输入 token','输出 token'],summary);
  }
  statTitle(box,'请求明细 · '+calls.length);
  statTable(box,['请求','页码','输入','输出','预填充','生成','额外','请求总计','预填充 t/s','生成 t/s','缓存','上下文','开始偏移'],calls.map((c,i)=>[
    (i+1)+(c.failed?' · 失败':'')+(c.retry?' · '+(causes[c.retry_reason]||'重试'):'')+(c.duplicate?' · 重复':''),
    statPage(t,c),statNum(c.input_tokens),statNum(c.output_tokens),timing(c.prefill),timing(c.generation),timing(c.overhead),timing(c.seconds),
    rate(c.prefill_tokens,c.prefill),rate(c.output_tokens,c.generation),statNum(c.cached_tokens),ctx(c.context,c.limit),timing(c.start)]));
  note(box,'左右滚动可看完整明细。额外耗时为请求总计扣除预填充和生成，包含排队与传输。分词、拼接与保存等在请求外统计。');
}
function reportQueue(box,t){
  const q=t.pipeline;
  if(!q)return;
  const sum=(t.pages||[]).reduce((v,p)=>v+(p.source_wait||0),0);
  statCards(box,[['实际并行',timing(q.parallel)],['翻译等原文',timing(sum)],['两端均空闲',timing(q.neither)]]);
  statTitle(box,'引擎时间线 · '+timing(t.elapsed));
  for(const [label,busy,spans] of [['识别',q.ocr_busy,q.ocr_spans],['翻译',q.tr_busy,q.tr_spans]]){
    const row=make('div','trackRow'),track=make('div','track'+(label==='翻译'?' trLane':''));
    for(const [a,b] of spans){
      const x=make('i','');x.title=timing(a)+' → '+timing(b);
      x.style.left=100*a/t.elapsed+'%';x.style.width=100*(b-a)/t.elapsed+'%';track.append(x);
    }
    row.append(make('span','',label),track,make('span','',timing(busy)));box.append(row);
  }
  note(box,'本任务中识别空闲 '+timing(q.ocr_idle)+'，翻译空闲 '+timing(q.tr_idle)+'。色条为整页 OCR 和翻译请求区间，空白含模型加载与等待。进行中的翻译请求结束后计入。');
  if(t.loads?.length){
    statTitle(box,'本任务触发的模型加载');
    statTable(box,['模型','开始偏移','耗时'],t.loads.map(l=>[l.kind==='ocr'?'PaddleOCR':'Hy-MT3',timing(l.start),timing(l.seconds)]));
  }
  if(t.queues.length){
    statTitle(box,'OCR 文件队列');
    statTable(box,['文件','页数','提交时队列位置','排队'],t.queues.map(v=>[reportName(v.doc),v.pages,v.depth,timing(v.wait)]));
  }
  const rows=t.pages.filter(p=>p.ocr_queue!=null||p.tr_queued!=null);
  if(rows.length){
    statTitle(box,'页面队列');
    statTable(box,['页面','OCR 排队','翻译排队','等原文','OCR 耗时','翻译耗时'],rows.map(p=>[
      statPage(t,p),timing(p.ocr_queue),timing(p.tr_queue),timing(p.source_wait),timing(p.recognition),timing(p.translation)]));
    note(box,'排队时间从提交到该页开始处理，含前页处理时间。等原文是翻译线程实际阻塞的时间，已包含在翻译排队内。');
  }
}
function reportResources(box,t){
  const samples=t.samples||[];
  if(!samples.length)return note(box,'任务过短或采样器不可用，暂无资源读数。');
  const grid=make('div','resourceGrid');
  for(const [k,label] of [['cpu','CPU'],['memory','内存'],['gpu','GPU'],['vram','显存']]){
    const card=make('section',''),rows=samples.filter(x=>Number.isFinite(x[k]));
    const unit=k==='memory'||k==='vram';
    const fmt=n=>unit?(n/(1024**3)).toFixed(2)+' GiB':n.toFixed(1)+'%';
    card.append(make('span','',label));
    grid.append(card);
    if(!rows.length){card.append(make('strong','','暂无读数'));continue}
    const values=rows.map(x=>x[k]),top=Math.max(...values),ceil=unit?rows[0][k+'_total']:100;
    card.append(make('strong','','峰值 '+fmt(top)),make('span','','样本均值 '+fmt(values.reduce((a,b)=>a+b,0)/values.length)+(unit&&ceil?'　总量 '+fmt(ceil):'')));
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg'),line=document.createElementNS(svg.namespaceURI,'polyline');
    svg.setAttribute('viewBox','0 0 300 64');svg.setAttribute('preserveAspectRatio','none');
    line.setAttribute('points',rows.map(x=>[300*x.t/Math.max(t.elapsed,.001),62-60*x[k]/Math.max(ceil||top,1)].join(',')).join(' '));
    line.setAttribute('stroke','currentColor');line.setAttribute('fill','none');line.setAttribute('stroke-width','1.8');line.setAttribute('vector-effect','non-scaling-stroke');svg.append(line);
    if(rows.length>1)card.append(svg);
  }
  box.append(grid);
  const gpu=samples.find(r=>r.device)?.device;
  note(box,'采集 '+samples.length+' 次，约每 2 秒一次。CPU、内存显示整机用量。'+(gpu?'GPU 和显存显示 '+gpu+' 的整卡读数。':'未取得独立显卡读数。')+'短时峰值可能落在采样间隔内。');
}
const reportViews=[['总览',reportOverview],['页面与区域',reportPages],['翻译请求',reportCalls],['流水线',reportQueue],['资源',reportResources]];
function drawReport(){
  const box=$('reportBody'),t=reportData,nav=$('reportTabs');
  const old=[...box.querySelectorAll('.reportTable')].map(n=>[n.scrollLeft,n.scrollTop]),top=box.scrollTop;
  box.replaceChildren();
  $('statsDownload').hidden=!t;
  if(!t){
    nav.replaceChildren();
    box.append(make('p','reportEmpty',reportError?'统计读取失败：'+reportError:(reportItems.length?'正在读取统计…':'完成一次识别、翻译或导出后，即可在这里查看任务。')));return;
  }
  const show=[true,!!t.pages?.length,!!t.calls?.length,!!t.pipeline,!!t.samples?.length];
  if(!show[reportTab])reportTab=0;
  if(nav.dataset.signature!==show.join()){
    nav.dataset.signature=show.join();
    nav.replaceChildren();
    if(show.slice(1).some(Boolean)){
      reportViews.forEach(([title],idx)=>{
        if(!show[idx])return;
        const tab=make('button','',title);
        tab.dataset.view=idx;
        tab.onclick=()=>{reportTab=idx;box.replaceChildren();drawReport();box.scrollTop=0};
        nav.append(tab);
      });
    }
  }
  for(const btn of nav.children)btn.setAttribute('aria-pressed',String(+btn.dataset.view===reportTab));
  reportViews[reportTab][1](box,t);
  box.scrollTop=top;
  box.querySelectorAll('.reportTable').forEach((n,i)=>{if(old[i])n.scrollTo(...old[i])});
}
async function loadReport(fresh=true){
  const key=$('reportList').value,epoch=++reportEpoch;
  if(fresh){
    reportTab=0;reportPage=0;reportData=null;reportError=null;delete $('reportTabs').dataset.signature;drawReport();
  }
  if(!key)return;
  reportLoading=true;
  try{
    const item=await api('/api/stats/'+encodeURIComponent(key));
    if(epoch!==reportEpoch)return;
    reportError=null;reportData=item;
    drawReport();
  }catch(e){
    if(epoch!==reportEpoch)return;
    reportData=null;reportError=e?.message||String(e);drawReport();
    throw e;
  }finally{
    if(epoch===reportEpoch){reportLoading=false;reportNext=performance.now()+2500}
  }
}
async function openReports(key){
  reportItems=await api('/api/stats');
  const pick=$('reportList');
  pick.replaceChildren(...reportItems.map(t=>new Option(reportTitle(t),t.id)));
  pick.hidden=!reportItems.length;
  if(key&&reportItems.some(t=>t.id===key))pick.value=key;
  if(!$('report').open)$('report').showModal();
  $('statsBtn').classList.remove('newReport');
  await loadReport();
}
function watchReports(before,after){
  if(!before||!after)return;
  const changed=after.find(n=>n.status==='done'&&n.kind!=='export'&&!before.some(b=>b.id===n.id&&b.status!=='running'));
  if(changed)$('statsBtn').classList.add('newReport');
  if($('report').open&&reportData?.status==='running'&&!reportLoading){
    const latest=after.find(t=>t.id===reportData.id);
    if((latest&&latest.status!=='running')||performance.now()>reportNext&&document.activeElement?.className!=='reportPage'){
      ui(()=>loadReport(false))();
    }
  }
}
function initReportControls(){
  $('reportList').onchange=ui(()=>loadReport());
  $('statsDownload').onclick=()=>{if(reportData)download(new Blob([JSON.stringify(reportData,null,2)],{type:'application/json'}),'PaperMT-'+reportData.id+'.json')};
  $('report').addEventListener('close',()=>{reportData=null;reportError=null;reportEpoch++;reportLoading=false;$('reportBody').replaceChildren()});
}
