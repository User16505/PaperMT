"""PaperMT local paper translation workbench."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path[:0] = [str(ROOT), str(ROOT/"web_lib")]

import logging
import msvcrt
import os
import queue
import re
import threading
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

os.environ["OTEL_SDK_DISABLED"] = "true"
import uvicorn
from fastapi import FastAPI, Header, UploadFile, Request
from fastapi.responses import FileResponse, Response, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
import edition
import library as lib
import settings_store as prefs
import disciplines
import task_stats
import translations as tr
import translation_api
from translation_service import service as translator, TranslationError
from engine import Engine
from typing import Literal

PORT = int(os.environ.get("PADDLE_WORKBENCH_PORT", "8918"))
HOST = "127.0.0.1"
STATIC = ROOT / "static"
logger = logging.getLogger("uvicorn.error")


class Coordinator:
    """Serialise page calls. Never interrupt another document's engine session."""
    def __init__(self):
        self.engine = Engine()
        self.lock = threading.RLock()
        self.queue = queue.Queue()
        self.tickets = {}
        self.runs = {}
        self.unsaved = {}
        self.current = None
        self.abort = threading.Event()
        self.shutting_down = False
        self.since = self.prior = 0.0

    def describe(self, token=None, *, conn=None):
        # If a disk error also prevented saving the terminal status, never
        # present the abandoned task as running or block a user's retry.
        result = lib.describe(token, conn=conn)
        for doc in result if token is None else [result]:
            doc.update(self.unsaved.get(doc["id"], {}))
        return result

    def _finish(self, token, **fields):
        try:
            lib.update(token, **fields)
        except Exception:
            logger.exception("Could not store final status for %s", token)
            self.unsaved[token] = fields

    def _stop_engine(self):
        try:
            self.engine.stop()
        except Exception:
            logger.exception("Could not stop OCR engine")

    def enqueue(self, token, *, stats=None, number=None):
        with self.lock:
            if self.shutting_down:
                raise lib.Problem("服务正在关闭，请稍后重新启动")
            doc = self.describe(token)
            if token in self.runs or doc["status"] in lib.BUSY:
                raise lib.Problem("文档已在识别队列中", 409)
            if doc["status"] == "done":
                if stats is not None or tr.busy(token):
                    raise lib.Problem("该文件已有结果或正在翻译，请刷新后再试", 409)
                doc = lib.duplicate(doc)
                token = doc["id"]
            lib.update(token, status="queued", error="", active=0)
            self.unsaved.pop(token, None)
            ticket = self.tickets[token] = object()
            self.runs[token] = (stats or task_stats.Task([token],"ocr",[token]), number)
            self.runs[token][0].ocr_queued(token, number, doc["pages"], len(self.tickets) + int(bool(self.current)))
            self.queue.put((token, ticket))
            return lib.describe(token)

    def end_task(self, token, status):
        run = self.runs.pop(token, None)
        if run:
            run[0].finish(token, status)
        if status in ("error","cancelled"):
            tr.notify(token, failure=status)
        else:
            tr.notify(token)

    def cancel(self, token):
        with self.lock:
            doc = self.describe(token)
            if token == self.current:
                self.abort.set()
                try:
                    lib.update(token, status="stopping")
                finally:
                    self._stop_engine()
            elif doc["status"] == "queued":
                lib.update(token, status="cancelled")
                self.tickets.pop(token, None)
                self.end_task(token,"cancelled")
            return self.describe(token)

    def elapsed(self):
        return round(self.prior + time.monotonic() - self.since, 2)

    def loop(self):
        while True:
            try:
                item = self.queue.get(timeout=600)
            except queue.Empty:
                self._stop_engine()   # release model memory after ten idle minutes
                continue
            if item is None:
                self.queue.task_done()
                return
            token, ticket = item
            accepted = False
            outcome = "done"
            try:
                with self.lock:
                    # A cancelled entry might have been requeued at the tail.
                    if self.tickets.get(token) is not ticket:
                        continue
                    del self.tickets[token]
                    accepted = True
                    if self.shutting_down:
                        outcome = "cancelled"
                        self._finish(token, status="cancelled", active=0)
                        continue
                    doc = lib.describe(token)
                    if doc["status"] != "queued":
                        outcome = "cancelled"
                        continue
                    self.current = token
                    self.runs[token][0].ocr_dequeued(token)
                    self.abort.clear()
                    self.since, self.prior = time.monotonic(), doc["elapsed"]
                    lib.update(token, status="starting")
                self.recognize(doc,*self.runs[token])
            except Exception as e:
                outcome = "error"
                with self.lock:
                    if self.current != token or not self.abort.is_set():
                        logger.exception("Recognition failed for %s", token)
                        timing = {"elapsed": self.elapsed()} if self.current == token else {}
                        self._finish(token, status="error", error=str(e)[:500], active=0, **timing)
                        self.current = None
            finally:
                with self.lock:
                    if self.current == token:
                        if self.abort.is_set():
                            outcome = "cancelled"
                            self._stop_engine()
                            self._finish(token, status="cancelled", active=0, elapsed=self.elapsed())
                        self.current = None
                    if accepted:
                        self.end_task(token,outcome)
                self.queue.task_done()

    def recognize(self, doc, metrics, number):
        import layout_postprocess as lp

        token = doc["id"]
        edge_filters: list[dict] = []
        with lib.db() as c:
            edge_history = lib.scan_history(c,token)
        pdf_path = lib.LIB / token / "original.pdf"
        if doc["kind"] == "pdf" and doc["pages"] >= 3:
            if pdf_path.is_file():
                with lib.render_lock:
                    edge_filters = lp.extract_pdf_repeated_edge_filters(pdf_path)
        for n in ([number] if number else range(1, doc["pages"]+1)):
            if self.abort.is_set():
                return
            cached=bool(lib.fetch_page(token,n)["revision"])
            metrics.ocr_cache(token,n,cached)
            if cached:
                continue
            lib.update(token, status="recognizing", active=n)
            t0 = time.monotonic()
            # Use the same rendered page for the viewer and PaddleOCR-VL.
            # The pipeline owns the layout, reading order, formulas and tables.
            with lib.render_lock:
                preview = doc["kind"]=="pdf" and (lib.LIB/token/f"{n}.png").exists()
                image_path = lib.displayed(doc, n)
            metrics.page_image(image_path, doc["kind"]=="pdf", preview)
            if self.abort.is_set():
                return
            loading = not self.engine.ready
            load_start = time.perf_counter()
            try:
                self.engine.start()
            finally:
                if loading:
                    metrics.ocr_load(load_start,time.perf_counter()-load_start)
            if self.abort.is_set():
                return
            metrics.ocr_begin()
            page_edges: list[dict] = []
            boundary = {}
            try:
                if isinstance(self.engine, Engine):
                    filters = edge_filters + lp.scan_edge_candidates(edge_history, n)
                    md = self.engine.predict(image_path, metrics=metrics, edge_filters=filters,
                                             edge_blocks_out=page_edges, boundary_out=boundary)
                else:
                    md = self.engine.predict(image_path, metrics=metrics)
            except BaseException:
                metrics.ocr_end(False)
                raise
            if doc["kind"]=="pdf":
                from formula_check import check_pdf_page
                md = check_pdf_page(lib,pdf_path,n,md)
            md = lp.normalize_extracted_math(md)
            metrics.ocr_end(True)
            with self.lock:
                if self.abort.is_set():
                    return
                with lib.db() as c:
                    c.execute("INSERT INTO results(doc,number,md,seconds) VALUES(?,?,?,?)",
                              (token,n,md,round(time.monotonic()-t0,2)))
                    lib.record_margins(c,token,n,page_edges,edge_history)
                    if boundary and n > 1:
                        lib.record_boundary(c, token, n, boundary)
                    c.execute("UPDATE docs SET elapsed=? WHERE id=?", (self.elapsed(),token))
                tr.notify(token)
                # Rendered PDF page caches can be recreated on demand.
                if image_path and doc["kind"] == "pdf" and n > 1:
                    with lib.render_lock:
                        try:
                            image_path.unlink(missing_ok=True)
                        except OSError:
                            pass
        with self.lock:
            if not self.abort.is_set():
                complete = lib.describe(token)["done"]==doc["pages"]
                lib.update(token, status="done" if complete else "ready", active=0, elapsed=self.elapsed())
                self.current = None

    def close(self):
        with self.lock:
            self.shutting_down = True
            if self.current:
                self.abort.set()
            self._stop_engine()
            self.queue.put(None)


work = Coordinator()


@asynccontextmanager
async def lifespan(app):
    # Uvicorn runs lifespan before binding the port. Lock the data directory
    # before recovery so a second launch cannot reset a live queue.
    with (lib.DATA / "workbench.lock").open("a+b") as handle:
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise RuntimeError("此文档库已有工作台在运行，请打开原窗口。") from exc
        lib.init()
        tr.init()
        task_stats.init()
        thread = threading.Thread(target=work.loop, daemon=True, name="ocr")
        thread.start()
        if getattr(app.state, "start_translator", False):
            translator.start()
        try:
            yield
        finally:
            work.close()
            tr.close()
            translator.close()
            thread.join()


app = FastAPI(title="PaperMT", version=edition.VERSION, lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(translation_api.router)


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = request.headers.get("host", "")
    origin = request.headers.get("origin")
    if host not in (f"127.0.0.1:{PORT}", f"localhost:{PORT}"):
        return Response(status_code=403)
    if (origin and origin != "http://"+host) or request.headers.get("sec-fetch-site") == "cross-site" and request.headers.get("sec-fetch-mode") != "navigate":
        return Response(status_code=403)
    # Only the local JSON translation API accepts a standard client without
    # X-Workbench. All document mutations keep their original header checks.
    local_chat = (request.method == "POST" and request.url.path == "/v1/chat/completions"
                  and request.headers.get("content-type", "").split(";")[0].strip().lower() == "application/json")
    if request.method not in ("GET","HEAD") and not local_chat and request.headers.get("x-workbench") != "1":
        return Response(status_code=403)
    if int(request.headers.get("content-length", "0")) > lib.MAX_UPLOAD + 65536:
        return JSONResponse({"detail":"单个文件不能超过 128 MB"}, status_code=413)
    resp = await call_next(request)
    resp.headers.update({
        "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        "X-Content-Type-Options": "nosniff",
        "Referrer-Policy": "no-referrer",
        "Cross-Origin-Resource-Policy": "same-origin",
        "Cache-Control": "no-cache" if request.url.path.startswith("/static") else "no-store",
    })
    return resp


@app.exception_handler(lib.Problem)
async def problem(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=exc.code)


@app.get("/")
def home():
    return FileResponse(STATIC/"index.html")


@app.get("/api/status")
def status():
    with work.lock, lib.db() as c:
        # Read membership and documents from the same upload/recognition snapshot.
        c.execute("BEGIN")
        docs = work.describe(conn=c)
        for doc in docs:
            if work.current == doc["id"]:
                doc["elapsed"] = work.elapsed()
        partial={d["id"]:d for d in docs if 0<d["done"]<d["pages"]}
        edited={d["id"]:d for d in docs if d["edited"]}
        if edited:
            for row in c.execute("SELECT doc,number,revision FROM results WHERE revision>1"):
                if row["doc"] in edited:
                    edited[row["doc"]].setdefault("source_revisions",{})[row["number"]]=row["revision"]
        if partial:
            for row in c.execute("SELECT doc,number FROM results ORDER BY doc,number"):
                if row["doc"] in partial:
                    partial[row["doc"]].setdefault("processed",[]).append(row["number"])
        recent=task_stats.results()
        return {"app":"paddle-workbench-v1","product":"PaperMT","edition":edition.info(),"engine":work.engine.ready,
                "stats":recent[:8],
                "translation": tr.snapshot(c, docs),
                "docs":docs, "groups":lib.groups(c)}


class TranslateTarget(BaseModel):
    token: str | None = None
    gid: str | None = None
    number: int | None = Field(default=None, ge=1, strict=True)
    force: bool = False
    reparse: bool = False
    expected_revisions: dict[str,int] | None = None
    expected_settings_revision: int | None = Field(default=None, ge=0)


@app.get("/api/translation/model")
def translation_model():
    try:
        return {**translator.info(), "port": PORT}
    except TranslationError as exc:
        raise lib.Problem(str(exc), 503) from exc


class ProfileEdit(BaseModel):
    prompt: str = Field(max_length=24000)
    rules: str = Field(max_length=12000)
    enabled: bool
    keep_labels: str | None = Field(default=None, max_length=12000)
    term_fixes: str | None = Field(default=None, max_length=12000)


class QuickPreferences(BaseModel):
    revision: int = Field(ge=0)
    discipline: str | None = None
    theme: Literal["light","dark","eye","system"] | None = None


class Preferences(BaseModel):
    theme: Literal["light","dark","eye","system"]
    prompt: str = Field(max_length=24000)
    skip_references: bool
    formula_image_fallback: bool | None = None
    auto_save: bool | None = None
    paths: dict[str,str]
    revision: int = Field(ge=0)
    discipline: str | None = None
    profile_edits: dict[str, ProfileEdit] | None = None


def preference_view(values):
    key = values["discipline"]
    profiles = {k: {"name":p.name, "description":p.description, "default_prompt":p.prompt,
                    "default_rules":p.rules, "abbreviations":p.abbreviations,
                    "default_keep_labels":p.keep_labels, "default_term_fixes":p.term_fixes,
                    **disciplines.profile_values(k, values["profiles"].get(k, {}))}
                for k,p in disciplines.PROFILES.items()}
    return {"theme":values["theme"], "prompt":profiles[key]["prompt"],
            "default_prompt":profiles[key]["default_prompt"],"skip_references":values["skip_references"],
            "discipline":key, "profiles":profiles, "original_prompt":values["original_prompt"],
            "formula_image_fallback":values.get("formula_image_fallback", True),
            "auto_save":values.get("auto_save", True),
            "revision":values["revision"],"defaults":prefs.DEFAULTS,
            "paths":{k:values[k] for k in prefs.DEFAULTS},"issues":prefs.validate_paths(values)}


@app.get("/api/settings")
def preferences():
    return preference_view(prefs.get())


@app.put("/api/settings/quick")
def quick_preferences(body: QuickPreferences):
    # A dropdown or theme change must never write an old textarea snapshot.
    updates = {k: v for k,v in (("discipline",body.discipline),("theme",body.theme)) if v is not None}
    if not updates:
        raise lib.Problem("请选择外观或学科预设。")
    with work.lock:
        try:
            return preference_view(prefs.save(updates,body.revision))
        except (ValueError,OSError) as exc:
            raise lib.Problem(str(exc)) from exc


@app.put("/api/settings")
def change_preferences(body: Preferences):
    if set(body.paths)!=set(prefs.DEFAULTS):
        raise lib.Problem("请检查本地引擎路径设置")
    if not body.prompt.strip():
        raise lib.Problem("提示词不能为空，可以恢复默认提示词。")
    paths={k:v.strip().strip('"') for k,v in body.paths.items()}
    with work.lock:
        previous=prefs.get()
        key = body.discipline if body.discipline is not None else previous["discipline"]
        profiles = dict(previous["profiles"])
        if key not in disciplines.PROFILES:
            raise lib.Problem("请选择有效的学科预设。")
        for which, edit in (body.profile_edits or {}).items():
            if which not in disciplines.PROFILES or not edit.prompt.strip():
                raise lib.Problem("请选择有效的学科并填写提示词。")
            try:
                disciplines.parse_rules(edit.rules)
                if edit.keep_labels is not None:
                    disciplines.parse_keep_labels(edit.keep_labels)
                if edit.term_fixes is not None:
                    disciplines.parse_term_fixes(edit.term_fixes)
            except ValueError as exc:
                raise lib.Problem(f"{disciplines.PROFILES[which].name} · {exc}") from exc
            profile = disciplines.PROFILES[which]
            entry = {**profiles.get(which, {}),
                     "prompt":"" if edit.prompt == profile.prompt else edit.prompt,
                     "enabled":edit.enabled, "rules":edit.rules}
            if edit.keep_labels is not None:
                entry["keep_labels"] = edit.keep_labels
            if edit.term_fixes is not None:
                entry["term_fixes"] = edit.term_fixes
            profiles[which] = entry
        # Older clients send one prompt only. Never move it across subjects.
        if body.profile_edits is None and key == previous["discipline"]:
            profiles[key] = {**profiles.get(key, {}),
                             "prompt":"" if body.prompt == disciplines.PROFILES[key].prompt else body.prompt}
        changed=[k for k,v in paths.items() if v!=previous[k]]
        if changed and (work.runs or tr.busy() or translation_api.busy()):
            raise lib.Problem("请在当前任务完成后更改引擎路径",409)
        if changed:
            issues = prefs.validate_paths(paths)
            for field in changed:
                if field in issues:
                    raise lib.Problem(f"{prefs.LABELS[field]} · {issues[field]}")
        tr_change=any(k.startswith("translation_") for k in changed)
        if tr_change and not translator._owned():
            try:
                if translator.info()["mode"] in ("external","sleeping","starting"):
                    raise lib.Problem("当前正在使用独立运行的翻译服务，请先关闭该实例再切换。",409)
            except TranslationError:
                pass
        # Keep the single /v1 slot closed from the busy check until reconfigure
        # finishes, so a request cannot start on the old worker in between.
        slot_held = False
        if tr_change:
            if not translation_api._slot.acquire(blocking=False):
                raise lib.Problem("已有翻译请求正在处理，请稍候再切换翻译引擎。",409)
            slot_held = True
        try:
            try:
                values=prefs.save({**paths,"theme":body.theme,
                       **({"formula_image_fallback":body.formula_image_fallback}
                          if body.formula_image_fallback is not None else {}),
                       **({"auto_save":body.auto_save} if body.auto_save is not None else {}),
                       "discipline":key,"profiles":profiles,
                       "skip_references":body.skip_references},body.revision)
            except (ValueError,OSError) as exc:
                raise lib.Problem(str(exc)) from exc
            if any(not k.startswith("translation_") for k in changed):
                work._stop_engine()
            if tr_change:
                translator.reconfigure(values)
        finally:
            if slot_held:
                translation_api._slot.release()
        return preference_view(values)


@app.get("/api/stats")
def get_stats():
    return task_stats.results()


@app.get("/api/stats/{key}")
def stats_detail(key: str):
    return task_stats.detail(key)


class ExportTime(BaseModel):
    ids: list[str] = Field(min_length=1)
    seconds: float = Field(ge=0,le=86400)
    format: Literal["pdf","docx","html","md"] | None = None


@app.post("/api/stats/export")
def export_duration(body: ExportTime):
    with work.lock:
        if not set(body.ids).issubset({d["id"] for d in work.describe()}):
            raise lib.Problem("文档已移除",404)
        return task_stats.record_export(body.ids, body.seconds, body.format)


def reparse_copy(source,number):
    """Start from the original PDF. Keep both the old edits and group intact."""
    if source["kind"]!="pdf" or source["status"] in lib.BUSY:
        raise lib.Problem("请选择已停止处理的 PDF 文件。",409)
    with (lib.LIB/source["id"]/"original.pdf").open("rb") as stream:
        raw_stem = lib.doc_stem(source["name"])
        base_stem = re.sub(r"(?:-重新解析(?:\s*\(\d+\))?)+$", "", raw_stem).strip() or raw_stem
        stem = base_stem[:163]
        copy = lib.ingest(stream, stem + "-重新解析.pdf")
    if number is None:
        return copy
    # For a single-page retry keep the other pages ready for a full export.
    args=(copy["id"],source["id"],number)
    try:
        with lib.db() as c:
            c.execute("""INSERT INTO results(doc,number,md,revision,seconds)
                         SELECT ?,number,md,revision,seconds FROM results
                         WHERE doc=? AND number!=?""",args)
            c.execute("""INSERT INTO translations(doc,number,source_revision,revision,md,seconds)
                         SELECT ?,number,source_revision,revision,md,seconds FROM translations
                         WHERE doc=? AND number!=?""",args)
            tr.copy_dependencies(c,*args)
            c.execute("""INSERT INTO scan_margins
                         SELECT ?,number,zone,signature,y1,y2,confirmed FROM scan_margins
                         WHERE doc=? AND number!=?""",args)
            c.execute("""INSERT INTO page_links
                         SELECT ?,prev,number,prose,tables,ms FROM page_links
                         WHERE doc=? AND prev!=? AND number!=?""", (*args,number))
        return lib.describe(copy["id"])
    except Exception:
        lib.remove(copy)
        raise


@app.post("/api/translation")
def translate(body: TranslateTarget):
    if bool(body.token) == bool(body.gid) or (body.number is not None and not body.token):
        raise lib.Problem("请选择一个文件或分组")
    if body.force and body.reparse:
        raise lib.Problem("重新翻译仅使用已保存的原文，请勿同时选择重新识别。")
    if body.reparse and not body.token:
        raise lib.Problem("重新解析时请选择本页或当前文件。")
    with work.lock:
        if (body.expected_settings_revision is not None
                and body.expected_settings_revision != prefs.get()["revision"]):
            raise lib.Problem("学科或设置已在其他窗口更改，请重新打开翻译窗口。",409)
        if work.shutting_down:
            raise lib.Problem("服务正在关闭，请稍后重新启动")
        if tr.busy() or translation_api.busy():
            raise lib.Problem("已有翻译任务，请先等待完成或停止。",409)
        # A retranslation never queues OCR, waits for an OCR worker or copies
        # a PDF. Only committed source records are candidates, even in groups.
        if body.force:
            with lib.db() as c:
                ids=lib.groups(c,body.gid)["ids"] if body.gid else [body.token]
            if not ids:
                raise lib.Problem("分组中没有文件")
            metrics=task_stats.Task(ids,"translate")
            try:
                return tr.start(token=body.token,gid=body.gid,number=body.number,force=True,
                                metrics=metrics,expected_ids=ids,expected_revisions=body.expected_revisions)
            except Exception:
                metrics.discard()
                raise
        with lib.db() as c:
            c.execute("BEGIN")
            ids=lib.groups(c,body.gid)["ids"] if body.gid else [body.token]
            if not ids:
                raise lib.Problem("分组中没有文件")
            docs=[work.describe(t,conn=c) for t in ids]
            if body.number and body.number>docs[0]["pages"]:
                raise lib.Problem("页码超出范围")
            missing=[d for d in docs if d["done"]<d["pages"] and (
                not body.number or not c.execute("SELECT 1 FROM results WHERE doc=? AND number=?",
                                                (d["id"],body.number)).fetchone())]
        if body.reparse:
            fresh=reparse_copy(docs[0],body.number)
            ids=[fresh["id"]]
            docs=missing=[fresh]
        todo=[d for d in missing if d["status"] not in lib.BUSY]
        for d in missing:
            limited=work.runs.get(d["id"],(None,None))[1]
            if d["status"]=="stopping" or (limited and limited!=body.number):
                raise lib.Problem("请等待当前页处理完毕再翻译。",409)
        metrics=task_stats.Task(ids,"translate",[d["id"] for d in todo])
        queued=[]
        try:
            for d in todo:
                # A re-parse copy may have been taken while the source OCR was
                # still filling later pages. Queue the whole copy (cached
                # pages are skipped) so the selected replacement page and all
                # missing pages finish instead of freezing a partial document.
                work.enqueue(d["id"], stats=metrics,
                             number=None if body.reparse else body.number)
                queued.append(d)
            for d in docs:
                if d not in missing:
                    metrics.ocr_reused(d["id"],body.number,d["pages"])
            return tr.start(token=ids[0] if body.reparse else body.token,gid=body.gid,number=body.number,
                            follow=bool(missing),metrics=metrics,expected_ids=ids)
        except Exception:
            for d in queued:
                key=d["id"]
                work.tickets.pop(key,None)
                work.runs.pop(key,None)
                lib.update(key,status=d["status"],error=d["error"],active=0)
            metrics.discard()
            if body.reparse:
                lib.remove(fresh)
            raise


@app.get("/api/translation/{job_id}/stream")
def translation_preview(job_id: str):
    return StreamingResponse(tr.stream(job_id), media_type="text/event-stream")


@app.post("/api/translation/{job_id}/cancel")
def cancel_translation(job_id: str):
    return tr.cancel(job_id)


Version = Literal["original", "zh"]


@app.post("/api/import")
def upload(file: UploadFile, x_group_id: str | None = Header(default=None)):
    return lib.ingest(file.file, file.filename or "文档", group_id=x_group_id)


class Selection(BaseModel):
    ids: list[str]


class DeleteSelection(Selection):
    # Only groups explicitly approved for dissolution, with their displayed revisions.
    dissolve: dict[str, int] = Field(default_factory=dict)


class NewGroup(BaseModel):
    name: str
    ids: list[str] = Field(default_factory=list)


class GroupEdit(Selection):
    name: str
    revision: int = Field(ge=1, strict=True)


@app.post("/api/groups")
def create_group(body: NewGroup):
    return lib.create_group(body.name, body.ids)


@app.post("/api/groups/{gid}/add")
def add_group_items(gid: str, body: Selection):
    return lib.add_to_group(gid, body.ids)


@app.post("/api/ungroup")
def ungroup(body: Selection):
    lib.ungroup(body.ids)
    return {"ok": True}


@app.put("/api/groups/{gid}")
def edit_group(gid: str, body: GroupEdit):
    return lib.edit_group(gid, body.name, body.ids, body.revision)


@app.delete("/api/groups/{gid}")
def dissolve_group(gid: str):
    lib.dissolve_group(gid)
    return {"ok": True}


def markdown_bundle_response(title: str, pages: list[str]):
    import markdown_export as me
    safe_title = me.safe_filename_stem(title)
    md_text, images = me.prepare_markdown_export(pages)
    if images:
        archive = me.build_markdown_zip(safe_title, md_text, images)
        return Response(
            archive,
            media_type="application/zip",
            headers={
                "Content-Disposition": "attachment; filename*=UTF-8''" + quote(safe_title + ".zip"),
                "X-Export-Ext": "zip",
            },
        )
    return Response(
        md_text,
        media_type="text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": "attachment; filename*=UTF-8''" + quote(safe_title + ".md"),
            "X-Export-Ext": "md",
        },
    )


@app.get("/api/groups/{gid}/markdown")
def group_markdown(gid: str, partial: bool = False, version: Version = "original", bundle: bool = False, clean: bool = False):
    name, pages = translated_export(gid=gid, partial=partial) if version == "zh" else lib.group_pages(gid, partial)
    if bundle:
        return markdown_bundle_response(name, pages)
    if clean:
        import markdown_export as me
        pages = me.prepare_export_pages(pages)
        return Response("\n\n".join(p.strip("\r\n") for p in pages if p.strip()),
                        media_type="text/plain; charset=utf-8")
    # The raw page API preserves explicit page breaks across per-page records.
    return Response(lib.PAGE_BREAK.join(pages), media_type="text/plain; charset=utf-8")


@app.get("/api/groups/{gid}/word")
def group_word(gid: str, partial: bool = False, version: Version = "original"):
    name, pages = translated_export(gid=gid, partial=partial) if version == "zh" else lib.group_pages(gid, partial)
    return word_response(name, pages)


@app.post("/api/sample")
def sample():
    f = ROOT / "PaperMT-Sample.pdf"
    if not f.is_file():
        raise lib.Problem("未找到示例论文，请直接选择文件")
    with f.open("rb") as src:
        return lib.ingest(src, f.name, sample=True)


@app.post("/api/docs/{token}/run")
def run(token: str):
    return work.enqueue(token)


@app.post("/api/docs/{token}/cancel")
def cancel(token: str):
    return work.cancel(token)


@app.delete("/api/docs/{token}")
def remove(token: str):
    return remove_selected(DeleteSelection(ids=[token]))


@app.post("/api/docs/batch-delete")
def remove_selected(body: DeleteSelection):
    ids = list(dict.fromkeys(body.ids))
    with work.lock:
        if any(tr.busy(key) for key in ids):
            raise lib.Problem("所选文件正在翻译，请先完成或停止翻译。未删除任何记录。", 409)
        with lib.db() as c:
            docs = [work.describe(key, conn=c) for key in ids]
        try:
            pending = lib.remove_many(docs, dissolve=body.dissolve)
        except OSError as exc:
            logger.exception("Could not move document folders for removal")
            raise lib.Problem("无法移除工作台副本，请关闭占用文件的程序后重试。", 409) from exc
        for key in ids:
            work.unsaved.pop(key, None)
        task_stats.forget_many(ids)
    return {"ok": True, "deleted": len(ids), "pending": pending}


@app.get("/api/docs/{token}/image/{n}")
def image(token: str, n: int):
    with lib.render_lock:
        path = lib.displayed(lib.describe(token), n)
        return Response(path.read_bytes(),media_type="image/png" if path.suffix==".png" else "image/jpeg")


@app.get("/api/docs/{token}/text/{n}")
def page(token: str, n: int):
    return lib.fetch_page(token, n)


class Edit(BaseModel):
    md: str = Field(max_length=64_000_000)
    revision: int = Field(ge=1)


@app.put("/api/docs/{token}/text/{n}")
def save(token: str, n: int, edit: Edit):
    return lib.save_edit(token, n, edit.revision, edit.md)


@app.get("/api/docs/{token}/translation/{n}")
def translation_page(token: str, n: int, summary: bool = False):
    return tr.fetch(token, n, summary=summary)


@app.put("/api/docs/{token}/translation/{n}")
def edit_translation(token: str, n: int, edit: Edit):
    saved = tr.save(token, n, edit.revision, edit.md)
    # Return the freshly persisted review state with the revision so the
    # editor never flashes/clears pending notices while waiting for a poll.
    notes = tr.fetch(token, n, summary=True)
    return {**saved, "warnings": notes.get("warnings", []),
            "notices": notes.get("notices", []),
            "review_items": notes.get("review_items", []),
            "joined_into": notes.get("joined_into"),
            "empty": bool(notes.get("empty"))}


def translated_export(**kwargs):
    title, pages = tr.export_pages(**kwargs)
    return title + "-中文译文", pages


def document_export(token, partial, version, number):
    """Read just the requested pages from one consistent document snapshot."""
    if version == "zh":
        return translated_export(token=token, partial=partial, number=number)
    with lib.db() as c:
        c.execute("BEGIN")
        doc = lib.describe(token, conn=c)
        title, total = lib.doc_stem(doc["name"]), doc["pages"]
        if number is not None:
            if not 1 <= number <= total:
                raise lib.Problem("请选择当前文档中的有效页码")
            title += f"-第{number}页"
            total = 1
        pages = [lib.original_page(c,r) for r in c.execute("""
            SELECT r.md,r.doc,r.number,p.prose,p.tables FROM results r
            LEFT JOIN page_links p USING(doc,number)
            WHERE r.doc=? AND r.md IS NOT NULL
            AND r.number BETWEEN 1 AND ? AND (? IS NULL OR r.number=?) ORDER BY r.number
        """, (token,doc["pages"],number,number))]
    if not pages and number is not None:
        raise lib.Problem("本页尚未识别，请先识别本页。",409)
    if not pages or (len(pages)<total and not partial):
        raise lib.Problem("请完成识别或仅导出已完成页。",409)
    return title,pages


@app.get("/api/docs/{token}/markdown")
def markdown(token: str, partial: bool = False, version: Version = "original", number: int | None = None, bundle: bool = False, clean: bool = False):
    title, pages = document_export(token,partial,version,number)
    if bundle:
        return markdown_bundle_response(title, pages)
    if clean:
        import markdown_export as me
        pages = me.prepare_export_pages(pages)
        return Response("\n\n".join(p.strip("\r\n") for p in pages if p.strip()),
                        media_type="text/plain; charset=utf-8")
    return Response(lib.PAGE_BREAK.join(pages), media_type="text/plain; charset=utf-8")


@app.get("/api/docs/{token}/word")
def word(token: str, partial: bool = False, version: Version = "original", number: int | None = None):
    return word_response(*document_export(token,partial,version,number))


def word_response(title, pages):
    import markdown_export as me
    from word_export import build_docx_pages
    safe_title = me.safe_filename_stem(title)
    try:
        data = build_docx_pages(pages, title)
    except Exception as e:
        logger.exception("Word export failed")
        raise lib.Problem("Word 转换失败，请检查公式或表格格式。"+str(e)[:120]) from e
    return Response(data,media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                    headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(safe_title+".docx")})


@app.get("/api/docs/{token}/pdf")
def document_pdf(token: str, partial: bool = False, version: Version = "original", number: int | None = None):
    return pdf_response(*document_export(token,partial,version,number))


@app.get("/api/groups/{gid}/pdf")
def group_pdf(gid: str, partial: bool = False, version: Version = "original"):
    if version=="zh":
        return pdf_response(*translated_export(gid=gid,partial=partial))
    return pdf_response(*lib.group_pages(gid,partial))


def pdf_response(title,pages):
    import markdown_export as me
    from pdf_export import build_pdf
    safe_title = me.safe_filename_stem(title)
    try:
        data=build_pdf(title,pages)
    except Exception as exc:
        logger.exception("PDF export failed")
        raise lib.Problem("PDF 导出失败。"+str(exc)[:160]) from exc
    return Response(data,media_type="application/pdf",
                    headers={"Content-Disposition":"attachment; filename*=UTF-8''"+quote(safe_title+".pdf")})


@app.post("/api/quit")
def quit_server():
    with work.lock:
        if tr.busy() or translation_api.busy() or any(d["status"] in lib.BUSY for d in work.describe()):
            raise lib.Problem("请先取消或等待所有任务完成")
        work.shutting_down = True
        server.should_exit = True
    return {"ok":True}


app.mount("/static", StaticFiles(directory=STATIC), name="static")

if __name__ == "__main__":
    app.state.start_translator = (PORT == 8918 and lib.DATA == (ROOT / "data").resolve()
                                  and Path(sys.executable).parent != ROOT.parent / "setup" / "runtime")
    server = uvicorn.Server(uvicorn.Config(app,host=HOST,port=PORT,access_log=False,
                                          proxy_headers=False, log_level="info"))
    server.run()
