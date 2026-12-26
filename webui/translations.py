"""One local translation job, with independently editable per-page results."""
from __future__ import annotations

import asyncio
from collections import Counter
import hashlib
import html
import json
import logging
import math
import re
from pathlib import Path
import secrets
import sys
import threading
import time

import library as lib


_lock = threading.Lock()
_job = None
_logger = logging.getLogger("uvicorn.error")


def init():
    with lib.db() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS translations(
                doc TEXT NOT NULL, number INTEGER NOT NULL,
                source_revision INTEGER NOT NULL, revision INTEGER NOT NULL,
                md TEXT NOT NULL, seconds REAL NOT NULL,
                PRIMARY KEY(doc,number),
                FOREIGN KEY(doc,number) REFERENCES results(doc,number) ON DELETE CASCADE
            )
        """)
        # Only a committed translation may claim part of its neighbour. Old
        # databases have no reliable record of whether a sentence was moved.
        c.executescript("""
            CREATE TABLE IF NOT EXISTS translation_joins(
                doc TEXT NOT NULL, number INTEGER NOT NULL,
                left_rev INTEGER NOT NULL, right_rev INTEGER NOT NULL,
                fragment TEXT NOT NULL, PRIMARY KEY(doc,number),
                FOREIGN KEY(doc,number) REFERENCES translations(doc,number) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS translation_notes(
                doc TEXT NOT NULL, number INTEGER NOT NULL, notes TEXT NOT NULL,
                PRIMARY KEY(doc,number),
                FOREIGN KEY(doc,number) REFERENCES translations(doc,number) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS translation_disciplines(
                doc TEXT NOT NULL, number INTEGER NOT NULL, discipline TEXT NOT NULL,
                PRIMARY KEY(doc,number),
                FOREIGN KEY(doc,number) REFERENCES translations(doc,number) ON DELETE CASCADE
            );
            CREATE TRIGGER IF NOT EXISTS invalidate_translation_join
            AFTER UPDATE OF revision ON results WHEN NEW.revision != OLD.revision
            BEGIN
                UPDATE translations SET source_revision=-1
                WHERE doc=NEW.doc AND number IN (
                    SELECT CASE WHEN number=NEW.number THEN number+1 ELSE number END
                    FROM translation_joins WHERE doc=NEW.doc AND number IN (NEW.number-1,NEW.number)
                );
                DELETE FROM translation_joins WHERE doc=NEW.doc AND number IN (NEW.number-1,NEW.number);
            END;
        """)


def copy_dependencies(c, dest, source, excluded):
    """Keep only complete pairs when reparsing one page into a new document."""
    c.execute("""INSERT INTO translation_joins
                 SELECT ?,number,left_rev,right_rev,fragment FROM translation_joins
                 WHERE doc=? AND number NOT IN (?-1,?)""", (dest,source,excluded,excluded))
    c.execute("""UPDATE translations SET source_revision=-1 WHERE doc=? AND number IN (
                 SELECT CASE WHEN number=? THEN number+1 ELSE number END
                 FROM translation_joins WHERE doc=? AND number IN (?-1,?))""",
              (dest,excluded,source,excluded,excluded))
    c.execute("""INSERT INTO translation_notes SELECT ?,number,notes FROM translation_notes
                 WHERE doc=? AND number!=?""", (dest,source,excluded))
    c.execute("""INSERT INTO translation_disciplines SELECT ?,number,discipline FROM translation_disciplines
                 WHERE doc=? AND number!=?""", (dest,source,excluded))


def _join(c, token, n):
    row = c.execute("""
        SELECT j.fragment FROM translation_joins j
        JOIN translations t USING(doc,number) JOIN results a USING(doc,number)
        JOIN results b ON b.doc=j.doc AND b.number=j.number+1
        WHERE j.doc=? AND j.number=? AND j.left_rev=a.revision AND j.right_rev=b.revision
          AND t.source_revision=a.revision
    """, (token,n)).fetchone()
    return row[0] if row else None


_PARA_SPLIT_RE = re.compile(r"(?:\r?\n){2,}")


def _try_without_fragment(source, fragment):
    if not fragment:
        return source
    norm_frag = fragment.replace("\r\n", "\n").replace("\r", "\n")
    blocks = _PARA_SPLIT_RE.split(source)
    for i, block in enumerate(blocks):
        norm_blk = block.replace("\r\n", "\n").replace("\r", "\n")
        prefix = norm_blk if norm_blk.startswith(norm_frag) else norm_blk.lstrip()
        if prefix.startswith(norm_frag):
            blocks[i] = prefix[len(norm_frag):].lstrip()
            return "\n\n".join(b.strip("\r\n") for b in blocks if b.strip())
    return None


def _without_fragment(source, fragment):
    if not fragment:
        return source
    # A page may begin with one or more floats. Keep them in place and
    # remove exactly the recorded prefix, never a matching occurrence in prose.
    res = _try_without_fragment(source, fragment)
    if res is not None:
        return res
    raise lib.Problem("跨页原文边界已改变，请重新翻译相邻页。", 409)


def snapshot(c, docs):
    counts = {row[0]: tuple(row[1:]) for row in c.execute("""
        SELECT t.doc, SUM(t.source_revision=r.revision),
               SUM(t.source_revision!=r.revision), SUM(t.revision),
               GROUP_CONCAT(CASE WHEN t.source_revision=r.revision THEN t.number END),
               GROUP_CONCAT(CASE WHEN t.source_revision=r.revision THEN s.discipline END)
        FROM translations t JOIN results r USING(doc,number)
        LEFT JOIN translation_disciplines s USING(doc,number) GROUP BY t.doc
    """)}
    for d in docs:
        d["translated"], d["tr_stale"], d["tr_revision"], ready, subjects = counts.get(d["id"], (0, 0, 0, None, None))
        if d["translated"]:
            tagged = Counter(subjects.split(",")) if subjects else Counter()
            # Pages created before the profile selector used the electrical pipeline.
            if sum(tagged.values()) < d["translated"]:
                tagged["electrical"] += d["translated"] - sum(tagged.values())
            d["translation_subjects"] = dict(tagged)
        if ready and d["translated"] < d["pages"]:
            d["translated_pages"] = [int(n) for n in ready.split(",")]
    with _lock:
        return _job.summary() if _job else None


async def stream(job_id):
    """Send only new text; a reconnect obtains the current page from scratch."""
    page, previous, prior_repair, heartbeat = None, "", False, time.monotonic()
    while True:
        with _lock:
            if not _job or _job.id != job_id or _job.status != "running":
                break
            key = (_job.token,_job.number)
            current = _job.draft
            repair = _job.repairing
        if key != page or current != previous or prior_repair != repair:
            reset = key != page or not current.startswith(previous)
            packet = {"token":key[0],"number":key[1],"reset":reset,"repair":repair,
                      "text":current if reset else current[len(previous):]}
            yield "data: "+json.dumps(packet,ensure_ascii=False)+"\n\n"
            page, previous, heartbeat = key, current, time.monotonic()
            prior_repair = repair
        elif time.monotonic()-heartbeat>12:
            yield ": keep-alive\n\n"
            heartbeat=time.monotonic()
        await asyncio.sleep(.095)
    yield "event: end\ndata: {}\n\n"


def fetch(token, n, *, summary=False):
    with lib.db() as c:
        row = c.execute("""
            SELECT CASE WHEN ? THEN NULL ELSE t.md END AS md, t.revision, t.seconds,
                   length(t.md)=0 AS empty,
                   t.source_revision!=r.revision AS stale,
                   coalesce(s.discipline,'electrical') AS discipline,
                   (SELECT notes FROM translation_notes a WHERE a.doc=t.doc AND a.number=t.number) AS notes
            FROM translations t JOIN results r USING(doc,number)
            LEFT JOIN translation_disciplines s USING(doc,number)
            WHERE t.doc=? AND t.number=?
        """, (summary, token, n)).fetchone()
        joined = row and not row["stale"] and n > 1 and _join(c, token, n-1)
    if not row:
        return {"md": None, "revision": 0, "seconds": None, "stale": False}
    result = dict(row)
    result["empty"] = bool(result["empty"])
    if joined:
        result["joined_into"] = n-1
    notes = result.pop("notes")
    if notes:
        payload = json.loads(notes)
        if isinstance(payload, dict):
            result["warnings"] = payload.get("warnings", [])
            if payload.get("notices"):
                result["notices"] = payload["notices"]
            if payload.get("review_items"):
                result["review_items"] = payload["review_items"]
        else:
            result["warnings"] = payload
    result["stale"] = bool(row["stale"])
    return result


def save(token, n, revision, md):
    import glossary as _glossary

    with lib.db() as c:
        old = c.execute(
            "SELECT notes FROM translation_notes WHERE doc=? AND number=?", (token, n)).fetchone()
        source_row = c.execute(
            "SELECT md FROM results WHERE doc=? AND number=?", (token, n)).fetchone()
        updated = c.execute("""
            UPDATE translations SET md=?, revision=revision+1
            WHERE doc=? AND number=? AND revision=? AND source_revision=(
                SELECT revision FROM results WHERE doc=? AND number=?
            )
        """, (md, token, n, revision, token, n)).rowcount
        if not updated:
            raise lib.Problem("原文或译文已更改，请先复制当前内容，再刷新页面。", 409)
        notices = []
        review_items = []
        if old and old[0]:
            try:
                payload = json.loads(old[0])
            except (TypeError, ValueError):
                payload = []
            if isinstance(payload, dict):
                notices = list(payload.get("notices") or [])
                review_items = list(payload.get("review_items") or [])
        # A manual edit must not silently clear the page's pending-review
        # notices. Warnings are re-evaluated against the edited text so fixed
        # words disappear while unresolved/new leaks remain visible.
        warnings = []
        if isinstance(md, str) and source_row and isinstance(source_row[0], str):
            import disciplines
            import settings_store as prefs
            settings = prefs.get() or {}
            chosen = c.execute(
                "SELECT discipline FROM translation_disciplines WHERE doc=? AND number=?",
                (token, n)).fetchone()
            discipline = (chosen[0] if chosen and chosen[0] in disciplines.PROFILES
                          else settings.get("discipline") or disciplines.DEFAULT)
            profile = disciplines.profile_values(
                discipline, (settings.get("profiles") or {}).get(discipline) or {})
            try:
                keep_labels = disciplines.parse_keep_labels(profile.get("keep_labels", ""))
            except ValueError:
                keep_labels = disciplines.parse_keep_labels(
                    disciplines.PROFILES[discipline].keep_labels)
            warning_text = disciplines.strip_warning_spans(md, keep_labels, ignore_case=True)
            warnings = _glossary.find_untranslated_english_words(
                warning_text, min_len=3, include_short=True, source=source_row[0])
        # Once a retained-original block has actually been translated by hand,
        # its old validation notice is obsolete. Keep only items whose English
        # locator is still materially present in the saved Markdown.
        if review_items and isinstance(md, str):
            lowered = html.unescape(md).lower()
            still_open = []
            for item in review_items:
                locator = html.unescape(str(item.get("locator") or ""))
                words = {word.lower() for word in re.findall(r"[A-Za-z]{3,}", locator)
                         if word.islower()}
                if len(words) < 2:
                    still_open.append(item)
                    continue
                found = sum(bool(re.search(r"(?<![a-z])" + re.escape(word) + r"(?![a-z])", lowered))
                            for word in words)
                if found >= max(2, math.ceil(len(words) * 0.3)):
                    still_open.append(item)
            if still_open != review_items:
                review_items = still_open
                summary = re.compile(r"^有\s*\d+\s*处未能通过自动校验")
                other = [notice for notice in notices if not summary.match(notice)]
                if any(summary.match(notice) for notice in notices):
                    notices = other + ([f"有 {len(review_items)} 处未能通过自动校验，已保留原文，请核对后重译。"]
                                       if review_items else [])
        c.execute("DELETE FROM translation_notes WHERE doc=? AND number=?", (token, n))
        if warnings or notices or review_items:
            payload = {"warnings": warnings}
            if notices:
                payload["notices"] = notices
            if review_items:
                payload["review_items"] = review_items
            c.execute("INSERT INTO translation_notes VALUES(?,?,?)",
                      (token, n, json.dumps(payload, ensure_ascii=False)))
    return {"revision": revision + 1}


def _target(c, token, gid):
    """Return the title and ordered member IDs from the caller's read snapshot."""
    if (token is None) == (gid is None):
        raise lib.Problem("请选择一个文档或分组")
    if token is not None:
        doc = lib.describe(token, conn=c)
        return lib.doc_stem(doc["name"]), [token], doc["pages"]
    group = lib.groups(c, gid)
    if not group["ids"]:
        raise lib.Problem("分组为空，请先添加文档")
    pages = c.execute("""
        SELECT SUM(d.pages) FROM group_items i JOIN docs d ON d.id=i.doc WHERE i.gid=?
    """, (gid,)).fetchone()[0]
    return group["name"], group["ids"], pages


def export_pages(token=None, gid=None, partial=False, number=None):
    with lib.db() as c:
        c.execute("BEGIN")
        title, ids, total = _target(c, token, gid)
        if number is not None:
            if not token or not 1 <= number <= total:
                raise lib.Problem("请选择当前文档中的有效页码")
            title += f"-第{number}页"
            total = 1
        pages = [lib.ExportPage(row) for key in ids for row in c.execute("""
            SELECT t.md,t.doc,t.number,
                   CASE WHEN j.doc IS NOT NULL THEN 0 ELSE p.prose END AS prose,
                   p.tables,
                   (j.doc IS NOT NULL) AS pre_joined
            FROM translations t JOIN results r USING(doc,number)
            LEFT JOIN page_links p USING(doc,number)
            LEFT JOIN translation_joins j
              ON j.doc=t.doc AND j.number=t.number-1 AND j.right_rev=r.revision
              AND EXISTS (
                  SELECT 1 FROM translations tp JOIN results rp USING(doc,number)
                  WHERE tp.doc=j.doc AND tp.number=j.number
                    AND tp.source_revision=rp.revision AND j.left_rev=rp.revision
              )
            JOIN docs d ON d.id=t.doc
            WHERE t.doc=? AND t.number BETWEEN 1 AND d.pages
              AND t.source_revision=r.revision AND (? IS NULL OR t.number=?)
            ORDER BY t.number
        """, (key,number,number))]
        if number and pages and pages[0].pre_joined:
            # There is no reliable bilingual word offset. Keep the complete
            # previous page rather than cutting a sentence or generating text.
            previous = c.execute("""SELECT t.md,t.doc,t.number,0 AS prose,0 AS tables
                FROM translations t JOIN results r USING(doc,number)
                WHERE t.doc=? AND t.number=? AND t.source_revision=r.revision""",
                (token,number-1)).fetchone()
            if previous and previous["md"].strip():
                # A wholly pulled page has nothing of its own to add. A page
                # that still has its own translation needs BOTH pages: the
                # pulled sentence lives at the end of the previous translation.
                pages = [lib.ExportPage(previous), *([pages[0]] if pages[0].strip() else [])]
                total = len(pages)
                title = title.removesuffix(f"-第{number}页")+f"-第{number-1}-{number}页-跨页合译"
    if not pages:
        if number is not None:
            raise lib.Problem("本页尚未翻译或译文已过期，请先翻译本页。", 409)
        raise lib.Problem("还没有可导出的译文，请先翻译。")
    if number is not None and not pages[0].strip():
        raise lib.Problem("本页译文为空，请核对原文或重新翻译后再导出。",409)
    if not any(p.strip() for p in pages):
        raise lib.Problem("所选译文为空，请核对原文后再导出。",409)
    if not partial and len(pages) != total:
        raise lib.Problem(f"可导出译文 {len(pages)} / {total} 页，请先补齐翻译或仅导出已翻译页。", 409)
    return title, pages


def _plan(c, ids, number, force, follow, expected_revisions=None):
    # Freeze both revisions, without keeping all page bodies in memory.
    items = []
    hits = 0
    if expected_revisions is not None and set(ids) != set(expected_revisions):
        raise lib.Problem("分组已更改，请重新选择翻译范围。", 409)
    for token in ids:
        pages = c.execute("SELECT pages FROM docs WHERE id=?", (token,)).fetchone()[0]
        if number and number > pages:
            raise lib.Problem("页码超出范围")
        known = {r[0]: tuple(r[1:]) for r in c.execute("""
            SELECT r.number, r.revision, COALESCE(t.revision,0), t.source_revision
            FROM results r LEFT JOIN translations t USING(doc,number)
            WHERE r.doc=? AND r.md IS NOT NULL
        """, (token,))}
        # Same aggregate as snapshot(). Re-check at submission to protect edits
        # made in another window while the overwrite confirmation was open.
        if expected_revisions is not None and expected_revisions[token] != sum(v[1] for v in known.values()):
            raise lib.Problem("译文已在其他窗口更改，请重新打开翻译窗口确认。", 409)
        for n in ([number] if number else range(1, pages + 1)):
            if n not in known:
                if follow:
                    # Missing OCR rows may arrive during this job.
                    items.append((token, n, None, 0))
                continue
            source, prior, translated_from = known[n]
            if not force and source == translated_from:
                hits += 1
            else:
                items.append((token, n, source, prior))
    if not items:
        if force:
            raise lib.Problem("所选范围还没有已保存的原文，请先识别。", 409)
        raise lib.Problem("没有待翻译的页面。已有译文可选择重新翻译。", 409)
    return items, hits


def _check(c, item, *, read=False):
    col = "r.md" if read else "1"
    row = c.execute(f"""
        SELECT {col} FROM results r LEFT JOIN translations t USING(doc,number)
        WHERE r.doc=? AND r.number=? AND r.revision=? AND COALESCE(t.revision,0)=?
    """, item).fetchone()
    if not row:
        raise lib.Problem("翻译期间原文或译文已更改，已保留最新内容，请重新翻译。", 409)
    return row[0]


class _Job:
    def __init__(self, ids, items, follow, metrics):
        import translate_client as client
        # Independent sessions share neither reference state nor prompt changes.
        self.client = client.TranslationSession(metrics) if hasattr(client, "TranslationSession") else client
        self.discipline = getattr(self.client, "discipline", "electrical")
        self.draft = ""
        self.repairing = False
        if hasattr(self.client,"on_preview"):
            self.client.on_preview=self.publish
        self.follow = follow
        self.metrics = metrics
        self.waiting = False
        self.wake = threading.Event()
        self.failures = {}
        self.warnings = {}
        self.scan_inputs = {}
        self.scan_previews = {}
        self.id = secrets.token_hex(12)
        self.ids = ids
        self.status, self.error = "running", ""
        self.done, self.total = 0, len(items)
        self.token, self.number = items[0][:2]
        self.stop = threading.Event()
        self.thread = threading.Thread(
            target=self.run, args=(items,), name="local-translation", daemon=True
        )

    def publish(self,text):
        with _lock:
            if self.status=="running":
                self.draft=text
                self.repairing = bool(getattr(self.client.preview,"repairing",False))

    def summary(self):
        out = {"id": self.id, "status": self.status, "ids": list(self.ids),
               "discipline": self.discipline,
               "done": self.done, "total": self.total, "token": self.token,
               "number": self.number, "error": self.error,
               "follow": self.follow, "waiting": self.waiting,
               "metrics_id": self.metrics.id if self.metrics is not None else None}
        if self.warnings:
            out["warnings"] = dict(self.warnings)
        return out

    @property
    def active(self):
        return self.status in ("running", "stopping")

    def _await_page(self, token, number):
        """Wait without holding the database or either coordinator lock."""
        while not self.stop.is_set():
            self.wake.clear()
            with lib.db() as c:
                row = c.execute("""
                    SELECT d.status, r.revision, COALESCE(t.revision, 0)
                    FROM docs d LEFT JOIN results r
                    ON d.id=r.doc AND r.number=? AND r.md IS NOT NULL
                    LEFT JOIN translations t ON r.doc=t.doc AND r.number=t.number
                    WHERE d.id=?
                """, (number, token)).fetchone()
            if not row:
                raise lib.Problem("文档已移除，翻译已停止。")
            status, revision, prior = row
            with _lock:
                status = self.failures.get(token, status)
                self.waiting = revision is None
            if status in ("cancelled", "stopping"):
                self.stop.set()
                return None
            if revision is not None:
                if prior:
                    raise lib.Problem("本页译文已在别处更改，请重新提交。", 409)
                return token, number, revision, prior
            if status not in lib.BUSY:
                raise lib.Problem(f"第 {number} 页未能完成识别，已保留之前的译文。请重试。")
            started = time.perf_counter()
            self.wake.wait(timeout=1.5)
            if hasattr(self.metrics, "translation_wait"):
                self.metrics.translation_wait(token, number, time.perf_counter() - started)
        return None

    def _await_next_ocr(self, token, number):
        """Wait for page `number`'s OCR when page `number - 1` ends mid-sentence in follow mode.

        Returns the next page's raw Markdown once saved, or None if cancelled or OCR stops
        before producing that page (never fails the current page).
        """
        while not self.stop.is_set():
            self.wake.clear()
            with lib.db() as c:
                row = c.execute("""
                    SELECT d.status, r.md
                    FROM docs d LEFT JOIN results r
                    ON d.id=r.doc AND r.number=? AND r.md IS NOT NULL
                    WHERE d.id=?
                """, (number, token)).fetchone()
            if not row:
                with _lock:
                    self.waiting = False
                return None
            status, md = row
            with _lock:
                status = self.failures.get(token, status)
                self.waiting = md is None
            if status in ("cancelled", "stopping"):
                with _lock:
                    self.waiting = False
                self.stop.set()
                return None
            if md is not None:
                with _lock:
                    self.waiting = False
                return md
            if status not in lib.BUSY:
                with _lock:
                    self.waiting = False
                return None
            started = time.perf_counter()
            self.wake.wait(timeout=1.5)
            if hasattr(self.metrics, "translation_wait"):
                self.metrics.translation_wait(token, number, time.perf_counter() - started)
        with _lock:
            self.waiting = False
        return None

    def translate_pages(self, items):
        from translate_client import TranslationError, TranslationCancelled
        import layout_postprocess

        previous_token, previous_number = None, 0
        glossary_state: tuple[str | None, int, bool, frozenset[str]] = (None, 0, False, frozenset())
        edge_keys_state: tuple[str | None, int, set[str], set[str]] = (None, 0, set(), set())
        track_sections = getattr(self.client, "skip_references", False)
        scheduled = {it[:2]:it for it in items}
        pdf_pages = []

        for item in items:
            with _lock:
                if self.stop.is_set():
                    return
                self.token, self.number = item[:2]
                self.draft = ""
                self.repairing = False
            if item[2] is None:
                item = self._await_page(self.token, self.number)
                if item is None:
                    return
            outgoing = None
            with lib.db() as c:
                if self.token != previous_token:
                    if hasattr(self.client, "new_document"):
                        self.client.new_document()
                    previous_token, previous_number = self.token, 0
                    pdf_pages = []
                    glossary_state = (None, 0, False, frozenset())
                    edge_keys_state = (None, 0, set(), set(), set(), set())
                doc_pages = None
                pdf_path = lib.LIB / self.token / "original.pdf"
                if hasattr(self.client, "set_document_glossary"):
                    import glossary as _glossary
                    first_doc_setup = (self.token != glossary_state[0])
                    is_scan_follow = (self.follow and not glossary_state[2])
                    if first_doc_setup or is_scan_follow:
                        doc_pages = [
                            row[0] for row in c.execute(
                                "SELECT md FROM results WHERE doc=? AND md IS NOT NULL ORDER BY number",
                                (self.token,),
                            )
                        ]
                        if first_doc_setup:
                            has_pdf_text = False
                            if pdf_path.is_file():
                                with lib.render_lock:
                                    pdf_pages = _glossary.extract_pdf_text_pages(pdf_path, keep_empty=True)
                                    has_pdf_text = bool(pdf_pages)
                            seen_abbrs = frozenset(
                                abbr.lower() for abbr, _ in _glossary.extract_inline_definitions(doc_pages)
                            )
                            try:
                                if has_pdf_text:
                                    with lib.render_lock:
                                        self.client.set_document_glossary(
                                            doc_pages, csv_path=lib.DATA / "glossary.csv", pdf_path=pdf_path
                                        )
                                else:
                                    self.client.set_document_glossary(
                                        doc_pages, csv_path=lib.DATA / "glossary.csv"
                                    )
                            except TypeError:
                                self.client.set_document_glossary(doc_pages, csv_path=lib.DATA / "glossary.csv")
                            glossary_state = (self.token, len(doc_pages), has_pdf_text, seen_abbrs)
                        elif len(doc_pages) != glossary_state[1]:
                            # Pure-scan streaming mode: only refresh glossary when newly arrived OCR
                            # pages introduce a brand-new `(ABBR)` definition (keeps KV cache hot!).
                            new_abbrs = frozenset(
                                abbr.lower() for abbr, _ in _glossary.extract_inline_definitions(doc_pages)
                            )
                            if new_abbrs != glossary_state[3]:
                                self.client.set_document_glossary(doc_pages, csv_path=lib.DATA / "glossary.csv")
                            glossary_state = (self.token, len(doc_pages), False, new_abbrs)
                # Detect repeated top/bottom running headers/footers across pages so
                # they never enter cross-page stitching or translation.
                first_edge_setup = (self.token != edge_keys_state[0])
                if first_edge_setup or self.follow:
                    if doc_pages is None:
                        doc_pages = [
                            row[0] for row in c.execute(
                                "SELECT md FROM results WHERE doc=? AND md IS NOT NULL ORDER BY number",
                                (self.token,),
                            )
                        ]
                    if first_edge_setup:
                        pdf_top_k: set[str] = set()
                        pdf_bot_k: set[str] = set()
                        if pdf_path.is_file():
                            with lib.render_lock:
                                for flt in layout_postprocess.extract_pdf_repeated_edge_filters(pdf_path):
                                    (pdf_top_k if flt["zone"] == "top" else pdf_bot_k).add(flt["key"])
                        top_k, bot_k = layout_postprocess.detect_repeated_edge_keys(doc_pages)
                        top_k |= pdf_top_k
                        bot_k |= pdf_bot_k
                        edge_keys_state = (self.token, len(doc_pages), top_k, bot_k, pdf_top_k, pdf_bot_k)
                    elif len(doc_pages) != edge_keys_state[1]:
                        top_k, bot_k = layout_postprocess.detect_repeated_edge_keys(doc_pages)
                        top_k |= edge_keys_state[4]
                        bot_k |= edge_keys_state[5]
                        edge_keys_state = (
                            self.token, len(doc_pages), top_k, bot_k, edge_keys_state[4], edge_keys_state[5]
                        )
                top,bot = lib.margin_keys(c,self.token,self.number)
                top_edge_keys = edge_keys_state[2] | top
                bot_edge_keys = edge_keys_state[3] | bot
                if track_sections:
                    if self.number > previous_number + 1:
                        # An earlier page may already have been translated, or the user
                        # may have requested just one page within the bibliography.
                        prior = dict(c.execute("""
                            SELECT number,md FROM results
                            WHERE doc=? AND number>? AND number<? AND md IS NOT NULL
                            ORDER BY number
                        """, (self.token, previous_number, self.number)))
                        for idx in range(previous_number + 1, self.number):
                            if self.stop.is_set():
                                return
                            # Empty PDF pages count too: never shift chapter boundaries.
                            text = prior.get(idx, pdf_pages[idx-1] if idx <= len(pdf_pages) else "")
                            if text:
                                self.client.observe(text)
                    previous_number = self.number
                raw_source = _check(c, item, read=True)
                incoming = _join(c, self.token, self.number-1)
                previous_join = _join(c, self.token, self.number)
                source = layout_postprocess.strip_edge_headers_from_page(
                    raw_source, top_edge_keys, bot_edge_keys
                )
                # Publisher-layout & math repairs run on `clean_nxt` before a
                # fragment is pulled into `translation_joins`, so normalize
                # `source` first before stripping `incoming` (keeping legacy
                # pre-normalized and pure-scan late-header fallbacks).
                normalized_source = layout_postprocess.normalize_front_matter_layout(source)
                if self.follow:
                    self.scan_inputs[item[:2]] = (item[2],item[3]+1,top,bot)
                if incoming:
                    stripped_source = _try_without_fragment(normalized_source, incoming)
                    if stripped_source is not None:
                        source = layout_postprocess.normalize_front_matter_layout(stripped_source)
                    else:
                        stripped_legacy = _try_without_fragment(source, incoming)
                        if stripped_legacy is not None:
                            source = layout_postprocess.normalize_front_matter_layout(stripped_legacy)
                        else:
                            # In pure-scan follow mode, Page N-1 may have pulled a top edge line
                            # before Page N+1 reached the 3-page running-header threshold.
                            norm_raw = layout_postprocess.normalize_front_matter_layout(raw_source)
                            raw_without = _try_without_fragment(norm_raw, incoming)
                            if raw_without is None:
                                raw_without = _without_fragment(raw_source, incoming)
                            source = layout_postprocess.normalize_front_matter_layout(
                                layout_postprocess.strip_edge_headers_from_page(
                                    raw_without, top_edge_keys, bot_edge_keys
                                )
                            )
                else:
                    source = normalized_source
                next_key = (self.token, self.number+1)
                need_next = (next_key in scheduled or previous_join is not None) and (
                    layout_postprocess.ends_mid_sentence(source)
                )
            if need_next:
                if self.follow and next_key in scheduled:
                    self._await_next_ocr(*next_key)
                    if self.stop.is_set():
                        return
                with lib.db() as c:
                    planned = scheduled.get(next_key)
                    if planned and planned[2] is not None:
                        _check(c,planned)
                    nxt = c.execute("""SELECT r.md,r.revision,COALESCE(t.revision,0),p.prose
                        FROM results r LEFT JOIN translations t USING(doc,number)
                        LEFT JOIN page_links p USING(doc,number)
                        WHERE r.doc=? AND r.number=?""",next_key).fetchone()
                    next_top,next_bot = lib.margin_keys(c,*next_key)
                    if self.follow:
                        self.scan_previews[next_key] = (next_top,next_bot)
                if nxt and nxt[0]:
                    clean_nxt = layout_postprocess.strip_edge_headers_from_page(
                        nxt[0], edge_keys_state[2] | next_top, edge_keys_state[3] | next_bot
                    )
                    clean_nxt = layout_postprocess.normalize_front_matter_layout(clean_nxt)
                    stitched = layout_postprocess.extract_cross_page_continuation(
                        source,clean_nxt,native=bool(nxt[3]),translating=True)
                    if stitched:
                        source, pulled, _ = stitched
                        outgoing = (pulled, nxt[1], nxt[2])
            if previous_join and next_key not in scheduled and (not outgoing or outgoing[0] != previous_join):
                raise lib.Problem("跨页边界已改变，请同时重新翻译相邻页。", 409)
            success = False
            if hasattr(self.metrics, "translation_begin"):
                self.metrics.translation_begin(self.token, self.number)
            try:
                if source.strip() and hasattr(self.metrics, "translation_source"):
                    # Bound temporary memory for pages containing base64 images.
                    digest = hashlib.blake2b(digest_size=16)
                    for offset in range(0, len(source), 65536):
                        digest.update(source[offset:offset+65536].encode())
                    self.metrics.translation_source(self.token, self.number, digest.hexdigest())
                success = self._translate_page(source, item, incoming, outgoing)
                if not success:
                    return
                leaked = list(getattr(self.client, "last_warnings", ()) or ()) if source.strip() else []
                with _lock:
                    self.warnings.pop(f"{self.token}:{self.number}",None)
                if leaked:
                    _logger.warning(
                        "Suspected untranslated English words in %s page %s: %s",
                        self.token, self.number, ", ".join(leaked),
                    )
                    with _lock:
                        self.warnings[f"{self.token}:{self.number}"] = leaked
            except TranslationCancelled:
                self.stop.set()
                return
            except TranslationError as exc:
                raise lib.Problem(str(exc) or "翻译服务异常，请稍后重试。") from exc
            finally:
                if hasattr(self.metrics, "translation_end"):
                    self.metrics.translation_end(self.token, self.number, success=success)
            with _lock:
                self.done += 1

    def _translate_page(self, source, item, incoming, outgoing):
        started = time.perf_counter()
        try:
            import layout_postprocess
            if hasattr(self.client, "page_number"):
                self.client.page_number = self.number
            md = self.client.translate(source, self.stop) if source.strip() else source
        finally:
            duration = time.perf_counter() - started
            if self.metrics is not None:
                self.metrics.add("translation", duration)
        if self.stop.is_set():
            return False
        if not isinstance(md, str) or (source.strip() and not md.strip()):
            raise lib.Problem("未收到有效译文，请重试。")
        with lib.db() as c:
            c.execute("BEGIN IMMEDIATE")
            if self.stop.is_set():
                return False
            _check(c, item)
            token,n = item[:2]
            if _join(c,token,n-1) != incoming:
                raise lib.Problem("前页原文已修改，请重新翻译。",409)
            old = _join(c,token,n)
            if outgoing:
                _check(c,(token,n+1,outgoing[1],outgoing[2]))
            if old != (outgoing[0] if outgoing else None):
                # A cancelled job must not leave a second valid copy in the next page.
                c.execute("UPDATE translations SET source_revision=-1 WHERE doc=? AND number=?", (token,n+1))
            c.execute("""
                INSERT INTO translations(doc,number,source_revision,revision,md,seconds)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(doc,number) DO UPDATE SET
                    source_revision=excluded.source_revision, revision=excluded.revision,
                    md=excluded.md, seconds=excluded.seconds
            """, (*item[:3], item[3] + 1, md, round(duration, 2)))
            c.execute("INSERT OR REPLACE INTO translation_disciplines VALUES(?,?,?)",
                      (token,n,self.discipline))
            c.execute("DELETE FROM translation_joins WHERE doc=? AND number=?", (token,n))
            if outgoing:
                c.execute("INSERT INTO translation_joins VALUES(?,?,?,?,?)",
                          (token,n,item[2],outgoing[1],outgoing[0]))
            warnings = list(getattr(self.client,"last_warnings",()) or ()) if source.strip() else []
            notices = list(getattr(self.client,"last_notices",()) or ()) if source.strip() else []
            review_items = list(getattr(self.client,"last_review_items",()) or ()) if source.strip() else []
            c.execute("DELETE FROM translation_notes WHERE doc=? AND number=?", (token,n))
            if warnings or notices or review_items:
                payload = {"warnings": warnings}
                if notices:
                    payload["notices"] = notices
                if review_items:
                    payload["review_items"] = review_items
                c.execute("INSERT INTO translation_notes VALUES(?,?,?)",
                          (token,n,json.dumps(payload,ensure_ascii=False)))
        return True

    def _late_margins(self):
        """A third scan may have arrived after we translated its first two hits.

        Recheck only pages this job just committed, at the exact revisions it
        wrote. Never replace an edit or a cached translation from another job.
        """
        import layout_postprocess as lp
        affected = set()
        with lib.db() as c:
            c.execute("BEGIN")
            def _native_prose(doc, num):
                row = c.execute(
                    "SELECT prose FROM page_links WHERE doc=? AND number=?", (doc, num)
                ).fetchone()
                return bool(row and row[0])

            for (doc,n),(rev,written,top,bot) in self.scan_inputs.items():
                t,b = lib.margin_keys(c,doc,n)
                seen_top,seen_bot = self.scan_previews.get((doc,n),(top,bot))
                if not (t-top or b-bot or t-seen_top or b-seen_bot):
                    continue
                raw = _check(c,(doc,n,rev,written),read=True)
                clean = lp.normalize_front_matter_layout(lp.strip_edge_headers_from_page(raw,t,b))
                changed = clean != lp.normalize_front_matter_layout(
                    lp.strip_edge_headers_from_page(raw,top,bot))
                preview_changed = clean != lp.normalize_front_matter_layout(
                    lp.strip_edge_headers_from_page(raw,seen_top,seen_bot))
                if not changed and not preview_changed:
                    continue
                if changed:
                    affected.add((doc,n))
                if (doc,n-1) in self.scan_inputs:
                    prev = c.execute("SELECT md FROM results WHERE doc=? AND number=?",(doc,n-1)).fetchone()
                    prev_clean = (
                        lp.normalize_front_matter_layout(
                            lp.strip_edge_headers_from_page(prev[0], *lib.margin_keys(c, doc, n - 1)))
                        if prev and prev[0] else ""
                    )
                    if _join(c,doc,n-1) or (
                        prev_clean and lp.extract_cross_page_continuation(
                            prev_clean, clean, native=_native_prose(doc, n), translating=True
                        )
                    ):
                        affected.update(((doc,n-1),(doc,n)))
                if changed and (doc,n+1) in self.scan_inputs:
                    if _join(c, doc, n):
                        affected.add((doc, n + 1))
                    elif lp.ends_mid_sentence(clean):
                        nxt = c.execute("SELECT md FROM results WHERE doc=? AND number=?",(doc,n+1)).fetchone()
                        if nxt and nxt[0]:
                            right = lp.normalize_front_matter_layout(
                                lp.strip_edge_headers_from_page(nxt[0],*lib.margin_keys(c,doc,n+1)))
                            if lp.extract_cross_page_continuation(
                                clean, right, native=_native_prose(doc, n + 1), translating=True
                            ):
                                affected.add((doc,n+1))

            # Ensure any existing join boundary touching an affected page always includes both sides
            # (or drops an unsafe partial redo when the neighbour was not part of this follow run).
            progressed = True
            while progressed:
                progressed = False
                for (doc, k) in list(affected):
                    if _join(c, doc, k):
                        if (doc, k + 1) in self.scan_inputs:
                            if (doc, k + 1) not in affected:
                                affected.add((doc, k + 1))
                                progressed = True
                        else:
                            affected.discard((doc, k))
                    if _join(c, doc, k - 1) and (doc, k - 1) in self.scan_inputs:
                        if (doc, k - 1) not in affected:
                            affected.add((doc, k - 1))
                            progressed = True

            redo = []
            for key,(rev,written,_,_) in self.scan_inputs.items():
                if key in affected:
                    item = (*key,rev,written)
                    _check(c,item)
                    redo.append(item)
            return redo

    def run(self, items):
        error = ""
        try:
            self.translate_pages(items)
            if self.follow and not self.stop.is_set():
                redo = self._late_margins()
                if redo:
                    with _lock:
                        self.done -= len(redo)
                    self.translate_pages(redo)
        except lib.Problem as exc:
            error = str(exc)[:500]
        except Exception:
            _logger.exception("Translation failed for %s, page %s", self.token, self.number)
            error = "本地翻译失败，请检查服务日志后重试。"
        finally:
            with _lock:
                self.waiting = False
                self.draft = ""
                self.repairing = False
                if hasattr(self.client,"on_preview"):
                    self.client.on_preview = None
                if self.done == self.total and not error:
                    self.status = "done"
                elif self.stop.is_set():
                    self.status = "cancelled"
                else:
                    self.status = "error"
                    self.error = error or "翻译任务异常中断，请重试。"
            if self.metrics is not None:
                self.metrics.translation_finished(self.status)


def busy(token=None):
    with _lock:
        return bool(_job and _job.active and (token is None or token in _job.ids))


def _api_busy() -> bool:
    mod = sys.modules.get("translation_api")
    return bool(mod and getattr(mod, "busy", lambda: False)())


def start(token=None, gid=None, number=None, force=False, *, follow=False, metrics=None, expected_ids=None,
          expected_revisions=None):
    global _job
    if number is not None and (not token or type(number) is not int or number < 1):
        raise lib.Problem("请选择文档中的有效页码")
    if busy() or _api_busy():
        raise lib.Problem("已有翻译任务，请先完成或取消。", 409)
    with lib.db() as c:
        c.execute("BEGIN")
        _, ids, _ = _target(c, token, gid)
        if expected_ids is not None and ids != expected_ids:
            raise lib.Problem("分组已更改，请重新选择翻译范围。", 409)
        items, hits = _plan(c, ids, number, force, follow, expected_revisions)
    with _lock:
        if (_job and _job.active) or _api_busy():
            raise lib.Problem("已有翻译任务，请先完成或取消。", 409)
        job = _Job(ids, items, follow, metrics)
        if metrics is not None:
            if force and not follow and hasattr(metrics, "ocr_reused"):
                for key, n, *_ in items:
                    metrics.ocr_reused(key,n,1)
            if hasattr(metrics, "translation_cache"):
                metrics.translation_cache(hits, len(items))
            else:
                if hits:
                    metrics.cache(True, hits)
                metrics.cache(False, len(items))
            if hasattr(metrics, "translation_queued"):
                for key, n, *_ in items:
                    metrics.translation_queued(key, n)
        job.thread.start()
        _job = job
        return job.summary()


def notify(token, failure=None):
    """OCR commits and terminal events may arrive before the worker starts waiting."""
    with _lock:
        if _job and _job.follow and _job.active and token in _job.ids:
            if failure:
                _job.failures[token] = failure
            _job.wake.set()


def cancel(job_id):
    with _lock:
        if not _job or _job.id != job_id:
            raise lib.Problem("翻译任务已变更，请刷新后重试。", 409)
        if _job.active:
            _job.status = "stopping"
            _job.stop.set()
            _job.wake.set()
        return _job.summary()


def close():
    with _lock:
        job = _job
        if not job or not job.active:
            return
        job.status = "stopping"
        job.stop.set()
        job.wake.set()
    job.thread.join(timeout=5)
