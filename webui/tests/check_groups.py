"""Isolated integration checks. No HTTP host, OCR model, or real library is used."""
import asyncio
import base64
from io import BytesIO
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
from zipfile import ZipFile

import httpx
from lxml import etree
from PIL import Image


HERE = Path(__file__).resolve().parents[1]
RUNTIME = HERE


async def main(tmp):
    data, web = tmp / "library-db", tmp / "web"
    data.mkdir()
    (web / "static").mkdir(parents=True)
    for fname in ("app.py", "library.py", "word_export.py", "translations.py", "translate_client.py",
                  "engine.py", "translation_service.py", "translation_api.py",
                  "task_stats.py","settings_store.py","pdf_export.py","layout_postprocess.py",
                  "markdown_export.py","glossary.py","disciplines.py"):
        shutil.copyfile(HERE / fname, web / fname)
    sys.path[:0] = [str(web), str(RUNTIME / "web_lib"), str(RUNTIME / "word_lib"), str(RUNTIME)]
    os.environ["PADDLE_WORKBENCH_DATA"] = str(data)
    os.environ["PADDLE_WORKBENCH_PORT"] = "18801"
    conn = sqlite3.connect(data / "documents.sqlite")
    conn.executescript("""
        CREATE TABLE docs(id TEXT PRIMARY KEY, name TEXT, kind TEXT, size INTEGER, pages INTEGER,
            created REAL, status TEXT, elapsed REAL DEFAULT 0, active INTEGER DEFAULT 0,
            error TEXT DEFAULT '', sample INTEGER DEFAULT 0);
        CREATE TABLE results(doc TEXT, number INTEGER, md TEXT, revision INTEGER DEFAULT 1, seconds REAL,
            PRIMARY KEY(doc,number));
        INSERT INTO docs VALUES ('legacy','旧数据.pdf','pdf',999,1,100.0,'done',7.3,0,'',0);
        INSERT INTO results VALUES ('legacy',1,'手工修订',9,5.1);
    """)
    conn.close()
    import app
    import library as lib
    assert lib.DATA == data and Path(lib.__file__).parent == web

    class Fake:
        ready = True
        def start(self):
            pass
        def stop(self):
            pass
        def __init__(self):
            self.pages = []
        def predict(self, page, *, metrics):
            with Image.open(page) as rendered:
                self.pages.append((page.stem, rendered.size))
            return f"重新识别 {page.stem}"

    app.work.engine = Fake()
    pic, pdf = BytesIO(), BytesIO()
    im = Image.new("RGB", (100, 70), "#80f0f0")
    im.save(pic, "PNG")
    im.save(pdf, "PDF", save_all=True, append_images=[im])
    uri = "data:image/png;base64," + base64.b64encode(pic.getvalue()).decode()
    async with app.lifespan(app.app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app.app), base_url="http://127.0.0.1:18801",
        headers={"X-Workbench": "1"},
    ) as client:
        async def req(method, url, expected=200, **kw):
            response = await client.request(method, "/api/" + url, **kw)
            assert response.status_code == expected, (method,url,expected,response.status_code,response.text[:200])
            if response.headers.get("content-type","").startswith("application/json"):
                return response.json()
            return response

        async def upload(name, group=None, expected=200):
            blob = pdf if name.endswith(".pdf") else pic
            headers = {"X-Group-Id": group} if group is not None else {}
            out = await req("POST","import",expected,files={"file":(name,blob.getvalue())},headers=headers)
            return out.get("id")

        async def snapshot():
            status = await req("GET","status")
            return {group["id"]:group for group in status["groups"]}

        initial = await req("GET","status")
        assert initial["product"] == "PaperMT" and initial["stats"] == []
        pref = await req("GET", "settings")
        assert pref["skip_references"] and pref["prompt"] == pref["default_prompt"]
        settings = {**pref, "prompt": "Translate this paper.", "theme": "eye", "skip_references": False}
        saved_prefs = await req("PUT", "settings", json=settings)
        assert saved_prefs["theme"] == "eye" and not saved_prefs["skip_references"]
        assert (await req("GET", "settings"))["prompt"] == settings["prompt"]
        await req("PUT", "settings", 400, json=settings)
        bad = {**saved_prefs["paths"], "translation_server": str(tmp / "missing" / "llama-server.exe")}
        await req("PUT", "settings", 400, json={**saved_prefs,"paths":bad})
        assert (await req("GET", "settings"))["paths"] == pref["paths"]
        await req("PUT", "settings", json={**pref,"revision":saved_prefs["revision"]})
        print("PASS settings defaults, persistence, stale edits, engine validation")
        assert initial["groups"] == [] and initial["docs"][0]["edited"] == 1
        assert (await req("GET","docs/legacy/text/1")) == {"md":"手工修订","revision":9,"seconds":5.1}
        for name in ("","  ","..","../bad","a\\b","a:b","COM1","LPT1.txt","NUL","evil\r\nbad","z"*81):
            await req("POST","groups",400,json={"name":name})
        group = await req("POST","groups",json={"name":"  批次甲  ","ids":[]})
        g = group["id"]
        assert group["name"] == "批次甲" and group["ids"] == [] and group["revision"] == 1
        for fmt in ("markdown","word"):
            await req("GET",f"groups/{g}/{fmt}?partial=true",400)
        print("PASS migration, safe titles, empty groups")

        a = await upload("原始一.pdf",g)
        b = await upload("原始二.png",g)
        c = await upload("原始三.png")
        await upload("应回滚.png","missing",404)
        assert len((await req("GET","status"))["docs"]) == 4 and len(list(lib.LIB.iterdir())) == 3
        assert (await snapshot())[g]["ids"] == [a,b]
        await req("POST","groups",404,json={"name":"应回滚","ids":[a,"missing"]})
        assert (await snapshot())[g]["ids"] == [a,b] and len(await snapshot()) == 1
        h = (await req("POST","groups",json={"name":"批次乙","ids":[b,c]}))["id"]
        assert (await snapshot())[g]["ids"] == [a] and (await snapshot())[g]["revision"] == 4
        group = await req("POST",f"groups/{g}/add",json={"ids":[c,a,b,b]})
        assert group["ids"] == [a,c,b] and (await snapshot())[h]["ids"] == []
        assert (await req("POST",f"groups/{g}/add",json={"ids":[c,b]})) == group
        await req("POST","ungroup",404,json={"ids":[b,"missing"]})
        assert (await snapshot())[g] == group
        await req("POST","ungroup",json={"ids":[b,c]})
        assert (await snapshot())[g]["ids"] == [a]
        await req("PUT",f"groups/{g}",409,json=group)
        group = await req("POST",f"groups/{g}/add",json={"ids":[b,c]})
        await req("PUT",f"groups/{g}",400,json={**group,"ids":[a,"legacy"]})
        group = await req("PUT",f"groups/{g}",json={**group,"name":"有序批次","ids":[b,a]})
        assert group["ids"] == [b,a] and group["name"] == "有序批次"
        print("PASS import, membership moves, rollback, unsort, reorder, stale revisions")

        first = "甲第一页 $x_i$"
        second = "甲第二页\n\n$$\\frac{1}{2}$$\n\n" + f'<img src="{uri}" alt="图">\n\n<table><tr><td>表格</td></tr></table>'
        early = "乙页\n\n" + chr(96)*3 + "\n未闭合代码段"
        with lib.db() as db:
            db.executemany("INSERT INTO results(doc,number,md) VALUES(?,?,?)",
                           [(b,1,early),(a,2,second)])
            db.execute("UPDATE docs SET status='done' WHERE id=?", (b,))
            db.execute("UPDATE docs SET status='cancelled' WHERE id=?", (a,))
        for fmt in ["word","markdown"]:
            await req("GET",f"groups/{g}/{fmt}",409)
        # Page 2 is ready first. A single-page request must not depend on page 1.
        assert (await req("GET",f"docs/{a}/markdown?number=2")).text == second
        # The public download keeps images next to the document. Raw pages
        # above are still required by the offline HTML preview.
        packaged = await req("GET",f"docs/{a}/markdown?number=2&bundle=true")
        with ZipFile(BytesIO(packaged.content)) as files:
            body = files.read(next(s for s in files.namelist() if s.endswith(".md"))).decode("utf8")
            image = next(s for s in files.namelist() if s.startswith("images/"))
            assert image in body and "data:image/" not in body
        for fmt in ("markdown","word","pdf"):
            await req("GET",f"docs/{a}/{fmt}?number=0",400)
            await req("GET",f"docs/{a}/{fmt}?number=3&version=zh",400)
            await req("GET",f"docs/{a}/{fmt}?number=1&partial=true",409)
            await req("GET",f"docs/{a}/{fmt}?number=2&version=zh",409)
        part = await req("GET",f"groups/{g}/markdown?partial=true")
        assert part.text == lib.PAGE_BREAK.join([early,second])
        download = await req("GET",f"groups/{g}/markdown?partial=true&bundle=true")
        with ZipFile(BytesIO(download.content)) as files:
            assert any(s.startswith("images/") for s in files.namelist())
        word = await req("GET",f"groups/{g}/word?partial=true")
        assert word.content[:2] == b"PK"
        with lib.db() as db:
            db.execute("INSERT INTO results(doc,number,md) VALUES(?,?,?)", (a,1,first))
            db.execute("UPDATE docs SET status='done' WHERE id=?", (a,))
        r = await req("GET",f"groups/{g}/markdown")
        assert r.text == lib.PAGE_BREAK.join([early,first,second])
        word = await req("GET",f"groups/{g}/word")
        with ZipFile(BytesIO(word.content)) as archive:
            root = etree.fromstring(archive.read("word/document.xml"))
            body = "".join(root.itertext())
            assert body.index("乙页") < body.index("甲第一页") < body.index("甲第二页")
            assert all(rem not in body for rem in ("有序批次","原始一","原始二"))
            for tag, count in (("pBdr",2), ("oMath",2), ("tbl",1), ("drawing",1)):
                assert len(root.findall(f".//{{*}}{tag}")) == count, (tag,body)
            assert any(item.startswith("word/media/") for item in archive.namelist())
        print("PASS partial/full Markdown + Word, cross-page isolation, OMML, image, table, separators")
        assert (await req("GET",f"docs/{a}/word")).content[:2] == b"PK"
        with lib.db() as db:
            db.execute("INSERT INTO translations VALUES(?,?,?,?,?,?)",(a,2,1,7,"手工校对的译文",2.0))
            db.execute("INSERT INTO translations VALUES(?,?,?,?,?,?)",(a,1,0,1,"过期译文",1.0))
        d = next(row for row in (await req("GET","status"))["docs"] if row["id"]==a)
        assert d["translated_pages"] == [2]
        await req("GET",f"docs/{a}/markdown?number=1&version=zh&partial=true",409)
        assert (await req("GET",f"docs/{a}/markdown?number=2&version=zh")).text == "手工校对的译文"
        single = await req("GET",f"docs/{a}/word?number=2&version=zh")
        with ZipFile(BytesIO(single.content)) as archive:
            body="".join(etree.fromstring(archive.read("word/document.xml")).itertext())
            assert "手工校对的译文" in body and "过期" not in body and "甲第一页" not in body
        with lib.db() as db:
            db.execute("DELETE FROM translations WHERE doc=? AND number=1",(a,))
        print("PASS selected page only, PDF and Word guards, missing and stale translation")
        original=lib.describe(a)
        copy=app.reparse_copy(original,1)
        copy_id=copy["id"]
        assert copy_id!=a and copy["done"]==1
        assert (await req("GET",f"docs/{copy_id}/text/1"))["revision"]==0
        assert (await req("GET",f"docs/{copy_id}/text/2"))["md"]==second
        tr=await req("GET",f"docs/{copy_id}/translation/2")
        assert tr["revision"]==7 and tr["md"]=="手工校对的译文" and not tr["stale"]
        assert (await snapshot())[g]==group
        assert lib.describe(a)==original
        await req("POST","translation",400,json={"gid":g,"reparse":True})
        print("PASS reparse a page into a separate copy, preserving edits and group")
        new = await req("POST",f"docs/{a}/run")
        await asyncio.to_thread(app.work.queue.join)
        assert (await snapshot())[g]["ids"] == [b,new["id"]]
        assert (await snapshot())[g]["revision"] == group["revision"]+1
        assert (await req("GET",f"docs/{a}/text/1"))["md"] == first
        await req("DELETE",f"docs/{b}")
        assert (await snapshot())[g]["ids"] == [new["id"]]
        assert (await snapshot())[g]["revision"] == group["revision"]+2
        await req("DELETE",f"groups/{g}")
        assert (await req("GET",f"docs/{new['id']}/text/1"))["md"] == "重新识别 1"
        assert (await req("GET",f"docs/{new['id']}/image/1")).content.startswith(b"\x89PNG")
        assert (await snapshot())[h]["ids"] == []
        await req("POST",f"groups/{h}/add",json={"ids":[c,"legacy"]})
        saved = await snapshot()
        print("PASS rerun replacement, preservation, document deletion, dissolution")

        source = HERE / "PaperMT-Sample.pdf"
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(source) as sample:
            assert len(sample) == 1 and sample[0].get_textpage().count_chars() > 500
        doc = await req("POST", "import", files={"file": ("selectable.pdf", source.read_bytes())})
        token = doc["id"]
        app.work.engine.pages.clear()
        await req("POST", f"docs/{token}/run")
        await asyncio.to_thread(app.work.queue.join)
        assert (await req("GET", f"docs/{token}/text/1"))["md"] == "重新识别 1"
        assert len(app.work.engine.pages) == 1
        page, (width, height) = app.work.engine.pages[0]
        assert page == "1" and width > 1200 and height > 1750
        report = next(item for item in await req("GET", "stats") if item["ids"] == [token])
        assert report["status"] == "done" and report["ocr"] == report["scan_pages"] == 1
        assert report["render"] > 0 and report["recognition"] > 0 and "native" not in report
        print("PASS selectable PDF uses one full-page OCR call and reports measured times")

        from unittest.mock import patch
        x,y,z = [await upload(label) for label in ("chosen.png","also.png","keep.png")]
        batch_group = await req("POST","groups",json={"name":"批量删除检查","ids":[x,z,y]})
        group_key = batch_group["id"]
        with lib.db() as db:
            db.execute("INSERT INTO results(doc,number,md) VALUES(?,1,'text')",(x,))
            db.execute("INSERT INTO translations VALUES(?,1,1,1,'译文',1)",(x,))
        async def delete(ids, status=200, *, dissolve=None):
            body = {"ids":ids}
            if dissolve is not None:
                body["dissolve"] = dissolve
            return await req("POST","docs/batch-delete",status,json=body)
        await delete([],400)
        await delete([x,"missing"],404)
        lib.update(y,status="recognizing")
        await delete([x,y],409)
        lib.update(y,status="done")
        with patch.object(app.tr,"busy",side_effect=lambda key:key==y):
            await delete([x,y],409)
        actual_rename = Path.rename
        def locked(folder, dest):
            if folder==lib.LIB/y:
                raise PermissionError("locked")
            return actual_rename(folder,dest)
        with patch.object(Path,"rename",locked),patch.object(app.logger,"exception"):
            await delete([x,y],409)
            await delete([x,z,y],409,dissolve={group_key:batch_group["revision"]})
        assert (await snapshot())[group_key]==batch_group
        assert all((lib.LIB/key).is_dir() for key in (x,y,z))
        assert (await req("GET",f"docs/{x}/translation/1"))["md"]=="译文"
        result=await delete([x,y,x,token])
        assert result=={"ok":True,"deleted":3,"pending":0}
        assert not any((lib.LIB/key).exists() for key in (x,y,token))
        assert not any(lib.LIB.glob(".removing-*"))
        assert not any(token in t["ids"] for t in await req("GET","stats"))
        assert (lib.LIB/z).is_dir()
        with lib.db() as db:
            for table in ("results","translations"):
                assert not db.execute("SELECT 1 FROM "+table+" WHERE doc=?",(x,)).fetchone()
        survivor=(await snapshot())[group_key]
        assert survivor["ids"]==[z] and survivor["revision"]==batch_group["revision"]+1
        saved[group_key]=survivor
        print("PASS batch deletion, transaction rollback, group order, active jobs and report cleanup")

        # The default remains "keep the group", even when all its files are deleted.
        keep_ids = [await upload("a.png"), await upload("b.png")]
        keep = await req("POST","groups",json={"name":"保留空组","ids":keep_ids})
        await delete(keep_ids)
        empty = (await snapshot())[keep["id"]]
        assert empty["ids"] == [] and empty["revision"] == keep["revision"]+1
        saved[keep["id"]] = empty

        left = [await upload("left.png"),await upload("right.png")]
        right = [await upload("extra.png")]
        one = await req("POST","groups",json={"name":"整组删除甲","ids":left})
        two = await req("POST","groups",json={"name":"整组删除乙","ids":right})
        keys = {g["id"]:g["revision"] for g in (one,two)}
        both = left+right
        before = await snapshot()
        await delete(left[:1]+right,409,dissolve=keys)
        await delete(both,409,dissolve={**keys,empty["id"]:empty["revision"]})
        assert await snapshot() == before
        # A rename after the confirmation dialog opened invalidates the whole request.
        changed = await req("PUT",f"groups/{two['id']}",json={**two,"name":"已更名"})
        await delete(both,409,dissolve=keys)
        assert await snapshot() == {**before,two["id"]:changed}
        assert all((lib.LIB/key).is_dir() for key in both)
        keys[two["id"]] = changed["revision"]
        result = await delete(both,dissolve=keys)
        assert result["deleted"] == len(both) and await snapshot() == saved
        assert not any((lib.LIB/key).exists() for key in both)
        print("PASS keep empty groups, optional multi-group dissolution, stale and partial selection guards")

    lib.init()
    with lib.db() as c:
        assert {row["id"]:row for row in lib.groups(c)} == saved
        assert c.execute("PRAGMA foreign_key_check").fetchall() == []
    print("PASS persisted groups and SQLite references")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(dir=HERE / "tests") as folder:
        asyncio.run(main(Path(folder)))
