"""本机文档库。原件是只读副本，页图按需生成，识别结果逐页提交。"""
from __future__ import annotations

import os
import math
import re
import secrets
import shutil
import sqlite3
import threading
import time
import unicodedata
from contextlib import contextmanager, closing
from pathlib import Path

from PIL import Image, ImageOps
from PIL.PngImagePlugin import PngInfo
import pypdfium2 as pdfium

BASE = Path(__file__).resolve().parent
DATA = Path(os.environ.get("PADDLE_WORKBENCH_DATA", BASE / "data")).resolve()
LIB = DATA / "library"
LIB.mkdir(parents=True, exist_ok=True)
MAX_UPLOAD = 128 * 1024 * 1024
MAX_PAGES = 500
# PDFium 要求所有文档的渲染调用串行执行。
render_lock = threading.RLock()
BUSY = ("queued", "starting", "recognizing", "stopping")
PAGE_BREAK = "\n\n---\n\n"
_KNOWN_EXT_RE = re.compile(
    r"\.(?:pdf|png|jpe?g|webp|bmp|tiff?|gif|md|txt|docx?|html?)$",
    re.IGNORECASE,
)


def doc_stem(name: str) -> str:
    """Strip only recognized document/image extensions so multi-dot stems stay intact."""
    base = (name or "").replace("\\", "/").split("/")[-1].strip()
    stripped = _KNOWN_EXT_RE.sub("", base).strip()
    return stripped or base or "文档"


class Problem(Exception):
    def __init__(self, message, code=400):
        super().__init__(message)
        self.code = code


@contextmanager
def db():
    with closing(sqlite3.connect(DATA / "documents.sqlite", timeout=15)) as con:
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        with con:
            yield con


def init():
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS docs(
            id TEXT PRIMARY KEY, name TEXT, kind TEXT, size INTEGER, pages INTEGER,
            created REAL, status TEXT, elapsed REAL DEFAULT 0, active INTEGER DEFAULT 0,
            error TEXT DEFAULT '', sample INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS results(
            doc TEXT, number INTEGER, md TEXT, revision INTEGER DEFAULT 1, seconds REAL,
            PRIMARY KEY(doc,number)
        );
        CREATE TABLE IF NOT EXISTS page_links(
            doc TEXT NOT NULL, prev INTEGER NOT NULL, number INTEGER NOT NULL CHECK(number=prev+1),
            prose INTEGER NOT NULL, tables INTEGER NOT NULL, ms INTEGER NOT NULL,
            PRIMARY KEY(doc,number),
            FOREIGN KEY(doc,prev) REFERENCES results(doc,number) ON DELETE CASCADE,
            FOREIGN KEY(doc,number) REFERENCES results(doc,number) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS scan_margins(
            doc TEXT NOT NULL, number INTEGER NOT NULL, zone TEXT NOT NULL,
            signature TEXT NOT NULL, y1 REAL NOT NULL, y2 REAL NOT NULL,
            confirmed INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY(doc,number,zone,signature),
            FOREIGN KEY(doc,number) REFERENCES results(doc,number) ON DELETE CASCADE
        );
        CREATE TRIGGER IF NOT EXISTS clear_edited_margins
        AFTER UPDATE OF revision ON results WHEN NEW.revision != OLD.revision
        BEGIN
            DELETE FROM scan_margins WHERE doc=NEW.doc AND number=NEW.number;
        END;
        CREATE TRIGGER IF NOT EXISTS invalidate_page_links
        AFTER UPDATE OF revision ON results WHEN NEW.revision != OLD.revision
        BEGIN
            DELETE FROM page_links WHERE doc=NEW.doc AND number IN (NEW.number,NEW.number+1);
        END;
        CREATE TABLE IF NOT EXISTS doc_groups(
            id TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS group_items(
            doc TEXT PRIMARY KEY REFERENCES docs(id) ON DELETE CASCADE,
            gid TEXT NOT NULL REFERENCES doc_groups(id) ON DELETE CASCADE,
            position INTEGER NOT NULL, UNIQUE(gid,position)
        );
        """)
        c.execute("UPDATE docs SET status='cancelled',active=0 WHERE status IN (?,?,?,?)", BUSY)


def record_boundary(c, doc, n, boundary):
    # OCR on n-1 could have been edited while n was processing.
    c.execute("""INSERT INTO page_links(doc,prev,number,prose,tables,ms)
                 SELECT doc,number,number+1,?,?,? FROM results
                 WHERE doc=? AND number=? AND revision=1""",
              (boundary["text"],boundary["table"],boundary["ms"],doc,n-1))


def scan_history(c, doc):
    history = {}
    for n, zone, key, y1, y2 in c.execute(
            "SELECT number,zone,signature,y1,y2 FROM scan_margins WHERE doc=?", (doc,)):
        history.setdefault((zone,key), []).append((n,y1,y2))
    return history


def record_margins(c, doc, n, edges, history):
    """Remember only geometric evidence, leaving stored Markdown and edits intact."""
    for edge in edges:
        zone, key = edge.get("zone"), edge.get("key")
        if zone not in ("top","bot") or not key:
            continue
        start,end = float(edge["y1"]),float(edge["y2"])
        if zone=="top" and end>=.18 or zone=="bot" and start<=.82:
            continue
        inserted = c.execute("""INSERT OR IGNORE INTO scan_margins
            (doc,number,zone,signature,y1,y2) VALUES (?,?,?,?,?,?)""",
            (doc,n,zone,key,start,end)).rowcount
        if not inserted:
            continue
        hits = history.setdefault((zone,key), [])
        hits.append((n,start,end))
        # A match on this page proves the two earlier candidates too. Do not
        # match a single page twice, or join unrelated heights via a chain.
        near = sorted(y for _,y,_ in hits if abs(y-start)<=.035)
        if len(near)<3:
            continue
        for lo in near:
            if lo > start:
                break
            if sum(lo <= y <= lo+.035 for y in near) >= 3:
                c.execute("""UPDATE scan_margins SET confirmed=1
                    WHERE doc=? AND zone=? AND signature=? AND y1 BETWEEN ? AND ? AND confirmed=0""",
                    (doc,zone,key,lo,lo+.035))
                break


def margin_keys(c, doc, n):
    top, bot = set(), set()
    for zone,key in c.execute("""SELECT zone,signature FROM scan_margins
            WHERE doc=? AND number=? AND confirmed=1""",(doc,n)):
        (top if zone=="top" else bot).add(key)
    return top,bot


def original_page(c, row):
    """Use page-local evidence only for untouched OCR sources, never for translations."""
    top,bot = margin_keys(c,row["doc"],row["number"])
    if top or bot:
        from layout_postprocess import strip_edge_headers_from_page
        row = dict(row)
        row["md"] = strip_edge_headers_from_page(row["md"],top,bot)
    return ExportPage(row)


class ExportPage(str):
    """Keep page identity through list copies in the Word, PDF and Markdown exporters."""
    def __new__(cls, row):
        page = super().__new__(cls, row["md"])
        page.doc, page.number = row["doc"], row["number"]
        page.prose, page.tables = bool(row["prose"]), bool(row["tables"])
        page.pre_joined = bool(row["pre_joined"]) if "pre_joined" in row.keys() else False
        return page


def describe(doc_id=None, *, conn=None):
    if conn is None:
        with db() as c:
            return describe(doc_id, conn=c)
    q = """SELECT d.*, (SELECT count(*) FROM results WHERE doc=d.id) done,
             (SELECT count(*) FROM results WHERE doc=d.id AND revision>1) edited
             FROM docs d """
    if doc_id is not None:
        row = conn.execute(q + "WHERE id=?", (doc_id,)).fetchone()
        if row is None:
            raise Problem("文档不存在或已移除", 404)
        return dict(row)
    return [dict(row) for row in conn.execute(q + "ORDER BY created DESC")]


def group_name(name):
    # The visible name is also the suggested filename for local exports.
    name = unicodedata.normalize("NFC", name)
    if any(unicodedata.category(ch) in {"Cc", "Cf", "Cs", "Zl", "Zp"} for ch in name):
        raise Problem("组名不能包含控制字符或换行")
    name = name.strip()
    if not 1 <= len(name) <= 80:
        raise Problem("组名需包含 1 至 80 个字符")
    if os.path.isreserved(name) or any(ch in name for ch in '/\\:*?"<>|') or name.endswith("."):
        raise Problem("请选择可用作 Windows 文件名的组名")
    return name


def groups(c, gid=None):
    q = """SELECT g.id,g.name,g.revision,i.doc
           FROM doc_groups g LEFT JOIN group_items i ON i.gid=g.id """
    if gid is not None:
        q += "WHERE g.id=? "
    q += "ORDER BY g.created DESC,g.rowid DESC,i.position"
    result = {}
    for row in c.execute(q, () if gid is None else (gid,)):
        group = result.setdefault(row["id"], {"id": row["id"], "name": row["name"],
                                             "revision": row["revision"], "ids": []})
        if row["doc"] is not None:
            group["ids"].append(row["doc"])
    if gid is None:
        return list(result.values())
    if gid not in result:
        raise Problem("分组不存在或已解散，请刷新后重试", 404)
    return result[gid]


def _membership(c, ids):
    found = {}
    for token in dict.fromkeys(ids):
        row = c.execute("""SELECT i.gid FROM docs d LEFT JOIN group_items i ON i.doc=d.id
                           WHERE d.id=?""", (token,)).fetchone()
        if row is None:
            raise Problem("所选文档不存在或已移除，请刷新后重试", 404)
        found[token] = row["gid"]
    return found


def _move(c, ids, gid=None, *, new_group=False):
    """Move in caller order, touching each affected group only once."""
    moved = {doc: old for doc, old in _membership(c, ids).items() if old != gid}
    if not moved:
        return
    touched = set(moved.values()) - {None}
    c.executemany("DELETE FROM group_items WHERE doc=?", ((doc,) for doc in moved))
    if gid is not None:
        pos = c.execute("SELECT COALESCE(MAX(position),-1)+1 FROM group_items WHERE gid=?",
                        (gid,)).fetchone()[0]
        c.executemany("INSERT INTO group_items(doc,gid,position) VALUES(?,?,?)",
                      ((doc,gid,i) for i,doc in enumerate(moved, pos)))
        if not new_group:
            touched.add(gid)
    c.executemany("UPDATE doc_groups SET revision=revision+1 WHERE id=?",
                  ((group,) for group in touched))


def create_group(name, ids):
    gid = secrets.token_hex(12)
    with db() as c:
        c.execute("INSERT INTO doc_groups(id,name,created) VALUES(?,?,?)",
                  (gid,group_name(name),time.time()))
        _move(c, ids, gid, new_group=True)
        return groups(c, gid)


def add_to_group(gid, ids):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        groups(c, gid)
        _move(c, ids, gid)
        return groups(c, gid)


def ungroup(ids):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        _move(c, ids)


def edit_group(gid, name, ids, revision):
    name = group_name(name)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        current = groups(c, gid)
        if revision != current["revision"]:
            raise Problem("分组已在别处更新，请刷新后再调整顺序", 409)
        if len(set(ids)) != len(ids) or not set(ids).issubset(current["ids"]):
            raise Problem("请仅调整组内现有文档的顺序或移出文档")
        if name == current["name"] and ids == current["ids"]:
            return current
        c.execute("UPDATE doc_groups SET name=?,revision=revision+1 WHERE id=?", (name,gid))
        if ids != current["ids"]:
            c.execute("DELETE FROM group_items WHERE gid=?", (gid,))
            c.executemany("INSERT INTO group_items(doc,gid,position) VALUES(?,?,?)",
                          ((token,gid,i) for i,token in enumerate(ids)))
        return groups(c, gid)


def dissolve_group(gid):
    with db() as c:
        if not c.execute("DELETE FROM doc_groups WHERE id=?", (gid,)).rowcount:
            raise Problem("分组不存在或已解散", 404)


def group_pages(gid, partial=False):
    """Read one consistent snapshot, even if edits or OCR finish mid-export."""
    with db() as c:
        c.execute("BEGIN")
        group = groups(c, gid)
        if not group["ids"]:
            raise Problem("分组为空，请先添加文档")
        counts = c.execute("""
            SELECT SUM(d.pages), SUM(d.status='done'), COUNT(*),
                   SUM((SELECT COUNT(*) FROM results r WHERE r.doc=d.id
                        AND r.number BETWEEN 1 AND d.pages AND r.md IS NOT NULL))
            FROM group_items i JOIN docs d ON d.id=i.doc WHERE i.gid=?""", (gid,)).fetchone()
        total, finished, docs, completed = counts
        if not completed:
            raise Problem("组内还没有识别完成的页面")
        if not partial and (finished != docs or completed != total):
            raise Problem(f"分组尚未全部识别，已完成 {completed}/{total} 页。请等待完成，或仅导出已完成页。", 409)
        pages = [original_page(c,row) for row in c.execute("""
            SELECT r.md,r.doc,r.number,p.prose,p.tables FROM group_items i
            JOIN docs d ON d.id=i.doc JOIN results r ON r.doc=i.doc
            LEFT JOIN page_links p ON p.doc=r.doc AND p.number=r.number
            WHERE i.gid=? AND r.number BETWEEN 1 AND d.pages AND r.md IS NOT NULL
            ORDER BY i.position,r.number""", (gid,))]
        return group["name"], pages


def update(doc_id, **fields):
    with db() as c:
        c.execute("UPDATE docs SET " + ", ".join(f"{k}=?" for k in fields) + " WHERE id=?",
                  (*fields.values(), doc_id))


def fetch_page(doc_id, n):
    with db() as c:
        row = c.execute("SELECT md,revision,seconds FROM results WHERE doc=? AND number=?", (doc_id,n)).fetchone()
        if not row:
            return {"md": None, "revision": 0, "seconds": None}
        result = dict(row)
        top,bot = margin_keys(c,doc_id,n)
        if top or bot:
            from layout_postprocess import strip_edge_headers_from_page
            result["md"] = strip_edge_headers_from_page(result["md"],top,bot)
        return result


def save_edit(doc_id, n, revision, md):
    with db() as c:
        rows = c.execute("""UPDATE results SET md=?, revision=revision+1
                    WHERE doc=? AND number=? AND revision=?""", (md, doc_id, n, revision)).rowcount
        if not rows:
            raise Problem("本页已在别处更改，请先复制当前内容，再刷新页面。", 409)
    return {"revision": revision + 1}


def all_text(doc_id):
    with db() as c:
        pages = c.execute("SELECT number,md FROM results WHERE doc=? ORDER BY number", (doc_id,)).fetchall()
    if not pages:
        raise Problem("还没有可导出的结果")
    return PAGE_BREAK.join(p["md"] for p in pages)


def _image(raw, target):
    with Image.open(raw) as src:
        if src.format not in {"PNG","JPEG","WEBP","BMP","TIFF"} or getattr(src, "n_frames", 1) > 1:
            raise Problem("请使用单帧 JPG、PNG、WebP、BMP、TIFF 或多页 PDF")
        if src.width * src.height > 45_000_000 or min(src.size) < 8:
            raise Problem("图片尺寸不合适，请使用 4500 万像素以内的清晰图片")
        src.load()
        if src.format == "JPEG" and src.mode == "RGB" and src.getexif().get(274, 1) == 1 and max(src.size) <= 4096:
            raw.replace(target / "1.jpg")
            return
        img = ImageOps.exif_transpose(src)
        img.thumbnail((4096,4096), Image.Resampling.LANCZOS)
        if "A" in img.getbands() or "transparency" in img.info:
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size, "white")
            img.paste(rgba, mask=rgba.getchannel("A"))
        img.convert("RGB").save(target / "1.png", compress_level=2)
    raw.unlink()


def _render_pdf(folder, n):
    dest = folder / f"{n}.png"
    with render_lock:
        if dest.exists():
            return dest
        try:
            render_start = time.perf_counter()
            with pdfium.PdfDocument(folder / "original.pdf") as pdf:
                with closing(pdf[n-1]) as page:
                    w,h = page.get_size()
                    if min(w,h) <= 0 or not math.isfinite(w+h):
                        raise Problem("PDF 页面尺寸异常")
                    scale = min(160/72, 2600/max(w,h))
                    with closing(page.render(scale=scale, draw_annots=True)) as bitmap:
                        bmp = bitmap.to_pil().convert("RGB")
                        # Keep the actual rasterisation time even when OCR reuses
                        # a page drawn earlier for the viewer or during import.
                        info = PngInfo()
                        info.add_text("papermt_render", str(time.perf_counter() - render_start))
                        temp = folder / f"{n}.partial"
                        bmp.save(temp, format="PNG", compress_level=2, pnginfo=info)
                        temp.replace(dest)
        except (pdfium.PdfiumError, ValueError, IndexError) as e:
            raise Problem(f"第 {n} 页无法渲染，请检查 PDF 文件") from e
    return dest


def displayed(doc, n):
    if not 1 <= n <= doc["pages"]:
        raise Problem("页码超出范围")
    folder = LIB / doc["id"]
    if doc["kind"] == "pdf":
        return _render_pdf(folder, n)
    return folder / ("1.jpg" if (folder/"1.jpg").exists() else "1.png")


def ingest(stream, name, sample=False, *, group_id=None, replace=None):
    name = name.replace("\\","/").split("/")[-1].strip()[:180] or "文档"
    token = secrets.token_hex(12)
    dest = LIB / token
    dest.mkdir()
    try:
        raw = dest / "source.tmp"
        size = 0
        with raw.open("wb") as out:
            while chunk := stream.read(1024**2):
                size += len(chunk)
                if size > MAX_UPLOAD:
                    raise Problem("单个文件不能超过 128 MB", 413)
                out.write(chunk)
        if not size:
            raise Problem("文件内容为空")
        with raw.open("rb") as f:
            is_pdf = b"%PDF-" in f.read(1024)
        if is_pdf:
            kind = "pdf"
            raw.replace(dest / "original.pdf")
            with render_lock:
                try:
                    with pdfium.PdfDocument(dest/"original.pdf") as pdf:
                        pages = len(pdf)
                except pdfium.PdfiumError as e:
                    raise Problem("PDF 已加密或损坏，请先解密或另存为 PDF") from e
            if not 1 <= pages <= MAX_PAGES:
                raise Problem(f"PDF 需包含 1 至 {MAX_PAGES} 页，请拆分后导入")
            _render_pdf(dest, 1)
        else:
            kind, pages = "image", 1
            try:
                _image(raw,dest)
            except (OSError,ValueError,Image.DecompressionBombError,SyntaxError) as e:
                raise Problem("无法读取图片，请检查格式或重新保存文件") from e
        with db() as c:
            c.execute("""INSERT INTO docs(id,name,kind,size,pages,created,status,sample)
                         VALUES (?,?,?,?,?,?,?,?)""", (token,name,kind,size,pages,time.time(),"ready",int(sample)))
            if group_id is not None:
                if not c.execute("SELECT 1 FROM doc_groups WHERE id=?", (group_id,)).fetchone():
                    raise Problem("目标分组不存在或已解散，请刷新后重试", 404)
                _move(c, [token], group_id)
            elif replace is not None:
                # Only the group's reference moves. Keep the old document and all edits.
                if c.execute("UPDATE group_items SET doc=? WHERE doc=?", (token,replace)).rowcount:
                    c.execute("""UPDATE doc_groups SET revision=revision+1
                                 WHERE id=(SELECT gid FROM group_items WHERE doc=?)""", (token,))
            return describe(token, conn=c)
    except Exception:
        shutil.rmtree(dest, ignore_errors=True)
        raise


def duplicate(doc):
    folder = LIB / doc["id"]
    src = folder / "original.pdf" if doc["kind"] == "pdf" else displayed(doc, 1)
    with src.open("rb") as stream:
        return ingest(stream, doc["name"], bool(doc["sample"]), replace=doc["id"])


def remove(doc):
    return remove_many([doc])


def remove_many(docs, *, dissolve=None):
    """Validate the entire selection before altering files or group membership."""
    folders = {}
    for doc in docs:
        if doc["status"] in BUSY:
            raise Problem("所选文件正在识别或排队，请先完成或取消识别。未删除任何记录。", 409)
        token = doc["id"]
        folder = LIB / token
        if (token != folder.name or folder.resolve().parent != LIB.resolve()
                or folder.is_symlink() or folder.is_junction()):
            raise Problem("文档路径异常")
        folders[token] = folder
    if not folders:
        raise Problem("请先选择要删除的文件")
    dissolve = dissolve or {}
    staged = {}
    with render_lock:
        try:
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                # Check membership under the same write lock as deletion. A
                # changed group must never release an unselected document.
                for gid, revision in dissolve.items():
                    group = groups(c, gid)
                    if (group["revision"] != revision or not group["ids"]
                            or not set(group["ids"]).issubset(folders)):
                        raise Problem("分组内容已变化，未删除任何记录。请重新选择。", 409)
                _move(c, folders)
                c.executemany("DELETE FROM doc_groups WHERE id=?", [(gid,) for gid in dissolve])
                c.executemany("DELETE FROM results WHERE doc=?", [(k,) for k in folders])
                c.executemany("DELETE FROM docs WHERE id=?", [(k,) for k in folders])
                # Renaming on the same volume can be rolled back if another
                # selected folder is locked or the SQLite commit fails.
                for folder in folders.values():
                    if folder.is_dir():
                        staged[folder] = folder.rename(LIB / (".removing-" + secrets.token_hex(16)))
        except Exception:
            for original, temp in staged.items():
                temp.rename(original)
            raise
    pending = 0
    for temp in staged.values():
        try:
            shutil.rmtree(temp)
        except OSError:
            pending += 1
    return pending
