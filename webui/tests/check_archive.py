"""Verify the browser ZIP writer with an independent reader. No service needed."""
import io
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

root = Path(__file__).resolve().parents[1]
node = shutil.which("node")
if not node:
    print("SKIP browser ZIP check (requires Node 18 or newer)")
    raise SystemExit

script = (root/"static/archive.js").read_text("utf-8") + r"""
(async()=>{
  const zip=PaperArchive.create();
  const bytes=new Uint8Array(280000).map((_,i)=>i&255);
  for(const name of ['技术报告','技术报告','Ref','REF','NUL','x/y','A:B','试'.repeat(150)]){
    await zip.add(PaperArchive.safeStem(name),'pdf',new Blob([name,bytes]));
  }
  process.stdout.write(Buffer.from(await zip.finish().arrayBuffer()));
})().catch(e=>{console.error(e);process.exitCode=1});
"""
data = subprocess.run([node,"-"], input=script.encode(), stdout=subprocess.PIPE, check=True, timeout=10)
with ZipFile(io.BytesIO(data.stdout)) as z:
    assert z.testzip() is None
    entries=z.namelist()
    assert entries[:-1] == ["技术报告.pdf","技术报告 (2).pdf","Ref.pdf","REF (2).pdf",
                           "_NUL.pdf","x_y.pdf","A_B.pdf"]
    assert len(entries[-1].encode())<=255
    assert z.read("技术报告.pdf")=="技术报告".encode()+(bytes(range(256))*1094)[:280000]
    assert z.read("REF (2).pdf").startswith(b"REF")
print("PASS ZIP headers, CRC, order, multibyte names, collisions and reserved filenames")
