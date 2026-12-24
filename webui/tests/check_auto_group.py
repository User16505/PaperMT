"""Run the actual import handler offline with synthetic files and a fake API."""
from pathlib import Path
import shutil
import subprocess

node = shutil.which("node")
if not node:
    print("SKIP automatic grouping check (requires Node)")
    raise SystemExit

source = (Path(__file__).resolve().parents[1] / "static/app.js").read_text("utf-8")
handler = source[source.index("let importing="):source.index("window.addEventListener('paste'")]
names = source[source.index("function suggestedGroup("):source.index("function make(")]
script = handler + names + r"""
const assert=require('node:assert/strict');
const state={groups:[]},docs=[],selected=[],unexpected=[];
let seq=0;
const toast=()=>{},flush=async()=>{},select=async id=>selected.push(id),add=d=>docs.push(d.id);
class FormData { append(key,file){this.file=file} }
async function api(url,method,data){
  if(method==='POST'&&url==='/api/import'){
    const id=data.file.name;
    if(id==='bad.pdf')throw Error('invalid PDF');
    return {id,kind:id.endsWith('.png')?'image':'pdf'};
  }
  if(method==='POST'&&url==='/api/groups')return {...data,id:'g'+state.groups.length};
  unexpected.push([method,url]);
  throw Error('unexpected request');
}
const load=(...names)=>importFiles(names.map(name=>({name,size:100})));
const groups=()=>Object.fromEntries(state.groups.map(g=>[g.name,g.ids]));
(async()=>{
  await load('single.pdf');
  await load('bad.pdf','valid.pdf','one.png');
  assert.deepEqual(state.groups,[]);
  await load('z.pdf','a.pdf');
  assert.deepEqual(groups(),{'PDF 组 01':['z.pdf','a.pdf']});
  await load('b.png','two.PDF','bad.pdf','a.png','one.pdf');
  assert.deepEqual(groups(),{
    'PDF 组 01':['z.pdf','a.pdf'],'PDF 组 02':['two.PDF','one.pdf'],'图片组 01':['b.png','a.png']
  });
  assert.deepEqual(selected,['single.pdf','valid.pdf','z.pdf','b.png']);
  assert.equal(docs.length,9);
  assert.deepEqual(unexpected,[]);
})().catch(e=>{console.error(e);process.exitCode=1});
"""
subprocess.run([node, "-"], input=script.encode(), check=True, timeout=10)
print("PASS automatic PDF/image grouping, import order, partial failures and first selection")
