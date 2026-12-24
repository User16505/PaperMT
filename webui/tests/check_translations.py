"""Isolated SQLite and mocked model checks for translations.py."""
from pathlib import Path
import os, sys, tempfile, time, types, threading
from contextlib import contextmanager

work = Path(__file__).resolve().parent
web = work.parent
sys.path[:0] = [str(web), str(web / "web_lib")]
temp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = temp.name
import library as lib
import translations as tr
assert lib.DATA.resolve() == Path(temp.name).resolve()
client = types.ModuleType("translate_client")
class TranslationError(Exception): pass
class TranslationCancelled(Exception): pass
client.TranslationError = TranslationError
client.TranslationCancelled = TranslationCancelled
sys.modules["translate_client"] = client
calls = []
def good(md, event):
    calls.append(md)
    return "汉" + md
client.translate = good

@contextmanager
def fails(code=409):
    try:
        yield
    except lib.Problem as e:
        assert e.code == code, (e.code, e)
    else:
        raise AssertionError("expected failure")
def snap():
    with lib.db() as c:
        c.execute("BEGIN")
        docs = lib.describe(conn=c)
        state = tr.snapshot(c, docs)
    return state, {doc["id"]:doc["translated"] for doc in docs}
def wait(status="done"):
    until = time.monotonic() + 5
    while tr.busy() and time.monotonic() < until:
        time.sleep(.02)
    state, counts = snap()
    assert state["status"] == status, state
    return state, counts

lib.init()
tr.init()
assert snap() == (None,{})
with lib.db() as c:
    for token, pages, recognized in [("A", 3, 2),("B", 1, 1),("C", 1, 0)]:
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES(?,?,?,?,?)",
            (token,token+".v1.pdf",pages,"done" if pages == recognized else "ready","pdf"))
        for n in range(recognized):
            c.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)",(token,n+1,token+str(n+1)))
g = lib.create_group("批次",["B","A","C"])
gid = g["id"]
assert tr.fetch("A",1)==dict(md=None,revision=0,seconds=None,stale=False)
for options,code in [({},400),({"token":"A","gid":gid},400),({"number":1,"gid":gid},400),
                     ({"force":True,"token":"C"},409),({"token":"C"},409),({"token":"A","number":3},409),
                     ({"token":"Z"},404),({"gid":"Z"},404)]:
    with fails(code):
        tr.start(**options)
j=tr.start(gid=gid)
assert j["status"]=="running" and j["total"]==3
assert j["ids"]==["B","A","C"]
s,counts=wait()
assert calls==["B1","A1","A2"] and counts==dict(A=2,B=1,C=0)
assert s["done"]==s["total"]==3
assert tr.export_pages(gid=gid,partial=True)==("批次",["汉B1","汉A1","汉A2"])
assert tr.export_pages(token="B")==("B.v1",["汉B1"])
with fails(): tr.export_pages(gid=gid)
with fails(): tr.start(gid=gid)
with fails(400): tr.export_pages(token="C",partial=True)
tr.init()
assert tr.save("B",1,1,"译B")==dict(revision=2)
with fails(): tr.save("B",1,1,"overwrite")
assert tr.fetch("B",1)["md"]=="译B"
lib.save_edit("B",1,1,"source 2")
assert tr.fetch("B",1)["stale"] is True and tr.fetch("B",1)["md"]=="译B"
assert snap()[1]["B"]==0
with fails(): tr.save("B",1,2,"bad")
assert tr.export_pages(gid=gid, partial=True)[1]==["汉A1","汉A2"]
assert tr.start(gid=gid)["total"]==1
wait()
assert tr.fetch("B",1)["revision"]==3 and tr.fetch("B",1)["md"]=="汉source 2"
assert not tr.fetch("B",1)["stale"]
print("PASS ordered group, partial export, stale source, revisions and retry")

def block(md, event):
    entered.set()
    assert go.wait(timeout=3)
    return "replace"
client.translate = block
def start_block():
    global entered,go
    entered=threading.Event()
    go=threading.Event()
    job=tr.start(token="B",number=1,force=True)
    assert entered.wait(timeout=2)
    return job["id"]
job_id = start_block()
assert tr.busy() and tr.busy("B") and not tr.busy("C")
with fails(): tr.start(token="B",number=1,force=True)
with fails(): tr.cancel("other")
assert tr.cancel(job_id)["status"]=="stopping"
go.set()
wait("cancelled")
assert tr.fetch("B",1)["md"]=="汉source 2"
start_block()
tr.save("B",1,3,"keep me")
go.set()
assert "更改" in wait("error")[0]["error"]
assert tr.fetch("B",1)["md"]=="keep me"
start_block()
lib.save_edit("B",1,2,"source 3")
go.set()
assert "更改" in wait("error")[0]["error"]
assert tr.fetch("B",1)["md"]=="keep me" and tr.fetch("B",1)["stale"]
def offline(md,event): raise TranslationError("未连接")
client.translate = offline
tr.start(token="B")
assert wait("error")[0]["error"]=="未连接"
assert tr.fetch("B",1)["md"]=="keep me"
print("PASS cancel, model offline, simultaneous edits on either side, no overwritten content")
with lib.db() as c:
    c.executemany("INSERT INTO results(doc,number,md) VALUES(?,?,?)",[("A",3,"A3"),("C",1,"")])
client.translate = good
tr.start(gid=gid)
assert wait()[1]==dict(A=3,B=1,C=1)
assert tr.export_pages(gid=gid)==("批次",["汉source 3","汉A1","汉A2","汉A3",""])
assert tr.fetch("B",1)["revision"]==5
lib.edit_group(gid,"排序",["C","A","B"],g["revision"])
assert tr.export_pages(gid=gid)==("排序",["","汉A1","汉A2","汉A3","汉source 3"])
lib.remove(lib.describe("B"))
assert tr.fetch("B",1)["revision"]==0
with lib.db() as c:
    assert not c.execute("PRAGMA foreign_key_check").fetchall()

# Follow-mode pre-translation cross-page stitching: when page 1 ends mid-sentence
# and page 2 OCR has not yet been saved, translation must wait for page 2 OCR so
# the English sentence is joined BEFORE translation (no post-translation seam).
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES(?,?,?,?,?)",
        ("F","follow.pdf",2,"recognizing","pdf"))
    c.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)",
        ("F",1,"Taken together, these comparisons indicate many strong formulations, but relatively few studies that"))
follow_calls = []
def record_follow(md, event):
    follow_calls.append(md)
    return "译：" + md
client.translate = record_follow
tr.start(token="F", follow=True)
def finish_p2_ocr():
    time.sleep(0.15)
    with lib.db() as c:
        c.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)",
            ("F",2,"examine how battery chemistry and degradation jointly shape outcomes.\n\nTable 1 follows here."))
        c.execute("UPDATE docs SET status='done' WHERE id='F'")
    tr.notify("F")
ocr_t = threading.Thread(target=finish_p2_ocr, daemon=True)
ocr_t.start()
wait("done")
ocr_t.join(timeout=2)
assert len(follow_calls) == 2, follow_calls
assert "relatively few studies that examine how battery chemistry and degradation jointly shape outcomes." in follow_calls[0], follow_calls[0]
assert follow_calls[1] == "Table 1 follows here.", follow_calls[1]
lib.remove(lib.describe("F"))
tr.close()
temp.cleanup()
print("PASS resumed completion, blank pages, group reorder, follow-mode cross-page stitching and cascade delete")
