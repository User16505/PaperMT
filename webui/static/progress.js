'use strict';

// Only count committed pages. Queue order can differ from the order in a group.
function ocrTotals(rows) {
  const images=rows.length>1 && rows.every(row=>row.kind==='image');
  return {
    done:rows.reduce((n,row)=>n+row.done,0),
    total:rows.reduce((n,row)=>n+row.pages,0),
    elapsed:rows.reduce((n,row)=>n+row.elapsed,0),
    unit:images?'张':'页'
  };
}

function paintPageProgress(bar,label,{done,total,unit,elapsed,activity,problem,hint,issueTitle}){
  const bad=!!problem;
  bar.classList.toggle('bad',bad);
  const status=bar.querySelector('[role=status]'),track=bar.querySelector('.track');
  const detail=bar.querySelector('.activity'),clock=bar.querySelector('.phaseTime');
  const issue=bar.querySelector('.issue');
  bar.querySelector('.spinner').hidden=track.hidden=detail.hidden=bad;
  clock.hidden=bad||!Number.isFinite(elapsed);
  issue.hidden=!bad;
  const text=bad?(issueTitle||label+'未完成'):label+' '+done+'/'+total+' '+unit;
  if(status.textContent!==text)status.textContent=text;
  if(bad){
    status.title=issue.title=problem;
    issue.onclick=()=>{
      const dialog=$('progressError');
      $('issueTitle').textContent=text;
      dialog.querySelector('p').textContent=problem;
      dialog.showModal();
    };
    return;
  }
  status.title=[hint,label+'已完成 '+done+' / '+total+' '+unit,activity,
    clock.hidden?'':'已用时 '+duration(elapsed)].filter(Boolean).join('\n');
  detail.textContent=activity;
  detail.title=hint||activity;
  if(!clock.hidden){
    const minutes=Math.floor(elapsed/60);
    clock.textContent=minutes+':'+String(Math.floor(elapsed%60)).padStart(2,'0');
    clock.title='已用时 '+duration(elapsed);
  }
  track.setAttribute('role','progressbar');
  track.setAttribute('aria-label',label+'进度');
  track.setAttribute('aria-valuetext','已完成 '+done+' / '+total+' '+unit);
  track.setAttribute('aria-valuemax',total);
  track.setAttribute('aria-valuenow',done);
  track.querySelector('span').style.width=(total?100*done/total:0)+'%';
}

function paintOcrProgress(d,rows,offline) {
  const bar=$('notice');
  if(!d){bar.hidden=true;return}
  const grouped=rows.length>1;
  const task=rows.find(row=>busy(row)&&row.status!=='queued') || rows.find(busy);
  const errors=rows.filter(row=>row.status==='error');
  bar.hidden=!offline&&!task&&!errors.length;
  if(bar.hidden)return;

  const {done,total,elapsed,unit}=ocrTotals(rows);
  const failed=d.status==='error'?d:errors[0];
  const failure=failed ? (grouped?'组内第 '+(rows.findIndex(row=>row.id===failed.id)+1)+(unit==='张'?' 张':' 份')+'识别失败，':'')+
    (failed.error||'请重试识别') : '';
  const problem=offline?'本地服务已断开，请双击启动脚本重新连接':task?'':failure;
  let activity=statusLabels[task?.status];
  if(task?.status==='recognizing'&&task.active){
    const pos=rows.indexOf(task)+1;
    activity=unit==='张'?'正在识别第 '+pos+' 张':(grouped?'第 '+pos+' 份 · ':'正在识别')+'第 '+task.active+' 页';
  }else if(task?.status==='stopping')activity='正在停止识别';
  else if(task?.status==='starting')activity='正在准备原文';
  if(grouped&&errors.length)activity+=' · '+errors.length+' 份失败';
  paintPageProgress(bar,'识别',{done,total,unit,elapsed,activity,problem,hint:failure||task?.name,
    issueTitle:offline?'连接中断':''});
}

function ocrCompletion(before,after) {
  if(!before.some(busy)||before.length!==after.length)return '';
  const ids=new Set(before.map(row=>row.id));
  if(!after.every(row=>ids.has(row.id)&&row.status==='done'&&row.done===row.pages))return '';
  const {total,unit}=ocrTotals(after);
  return (after.length>1?'整组识别完成，共 '+total+' '+unit:'已完成 '+total+' 页识别');
}
