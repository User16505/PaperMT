"""Local per-task profiler. Frequent status polls return only counters, never traces."""
import hashlib
import json
import logging
import secrets
import threading
import time
import zlib
from collections import Counter
from PIL import Image

import library as lib
import resources

_lock = threading.RLock()
_writes = threading.Lock()
_items = {}
_pending = {}
logger = logging.getLogger("uvicorn.error")


def init():
    with lib.db() as c:
        c.execute("CREATE TABLE IF NOT EXISTS paper_stats (id TEXT PRIMARY KEY, started REAL, value TEXT)")
        c.execute("""CREATE TABLE IF NOT EXISTS paper_details (
            id TEXT PRIMARY KEY REFERENCES paper_stats(id) ON DELETE CASCADE, payload BLOB)""")
        rows = c.execute("SELECT value FROM paper_stats ORDER BY started DESC LIMIT 80").fetchall()
    with _lock:
        _items.clear()
        _pending.clear()
        for row in rows:
            record = json.loads(row[0])
            _items[record["id"]] = record


def _persist(key, details=None):
    """Compress once at completion, outside the lock. Exports only update the summary."""
    try:
        blob = zlib.compress(json.dumps(details,separators=(",",":")).encode(), 2) if details else None
        with _writes:
            with _lock:
                if key not in _items:
                    return
                record = dict(_items[key])
            with lib.db() as c:
                c.execute("""INSERT INTO paper_stats(id,started,value) VALUES(?,?,?)
                    ON CONFLICT(id) DO UPDATE SET value=excluded.value""",
                    (key, record["started"], json.dumps(record)))
                if blob:
                    c.execute("INSERT OR REPLACE INTO paper_details VALUES(?,?)", (key,blob))
                c.execute("""DELETE FROM paper_stats WHERE id NOT IN
                    (SELECT id FROM paper_stats ORDER BY started DESC LIMIT 80)""")
    except Exception:
        logger.exception("Could not save performance summary")
    finally:
        if details:
            with _lock:
                _pending.pop(key,None)


def _trim():
    saved = [v for v in _items.values() if isinstance(v, dict)]
    for row in sorted(saved, key=lambda r:r["started"], reverse=True)[80:]:
        _items.pop(row["id"], None)


def _merge(intervals, elapsed):
    spans = []
    for a,b in sorted(intervals,key=lambda pair:pair[0]):
        a,b = max(a,0), min(b,elapsed)
        if b <= a:
            continue
        if spans and a <= spans[-1][1]:
            spans[-1][1] = max(b,spans[-1][1])
        else:
            spans.append([a,b])
    return spans


def _seconds(spans):
    return sum(b-a for a,b in spans)


def pipeline(ocr, translation, elapsed, expected=()):
    """Intersect the actual invocation windows, not the two aggregate totals."""
    a,b = _merge(ocr,elapsed), _merge(translation,elapsed)
    x,y = _seconds(a), _seconds(b)
    both = _seconds(_merge(a+b,elapsed))
    gaps = []
    last = 0
    for start,stop in _merge(a+b+list(expected),elapsed)+[[elapsed,elapsed]]:
        if start-last >= 5:
            gaps.append([last,start])
        last = stop
    return dict(ocr_busy=x, tr_busy=y, parallel=max(0,x+y-both),
                ocr_idle=max(0,elapsed-x), tr_idle=max(0,elapsed-y),
                neither=max(0,elapsed-both), ocr_spans=a, tr_spans=b, gaps=gaps)


def _add(target,key,value):
    if value is not None:
        target[key] = (target.get(key) or 0) + value


def _public(row):
    return {k:v for k,v in row.items() if not k.startswith("_")}


class Task:
    def __init__(self,ids,kind,pending=()):
        self.id = secrets.token_hex(10)
        self.start = time.perf_counter()
        self.pending = set(pending)
        self.translation = kind == "translate"
        self.final = "done"
        self.pages = {}
        self.queues = {}
        self.current = self.translating = None
        self.loads = []
        self.calls = []
        self.seen = set()
        self.samples = []
        self.issues = Counter()
        self.waits = []
        self.data = {
            "id":self.id,"ids":list(ids),"kind":kind,"started":time.time(),"version":3,
            "status":"running","elapsed":0,"render":None,"preview":0,"recognition":0,
            "layout":None,"body":None,"formula":None,"table":None,"translation":0,
            "export":None,"export_format":None,"ocr":0,"hits":0,"checks":0,
            "generated":0,"generation":0,"scan_pages":0,"ocr_hits":0,"tr_hits":0,
            "tr_count":0,"ocr_count":0,"regions":0,"ocr_calls":0,"translations":0,
            "tr_calls":0,"input_tokens":None,"output_tokens":None,"cached_tokens":None,
            "prefill_tokens":None,"prefill":None,"decode_tokens":None,"decode":None,
            "overhead":None,"context":None,"limit":None,
        }
        with _lock:
            # A translation can follow a separate OCR task already in progress.
            # Only intersect invocation windows for the same source documents.
            self.linked = [(v.start-self.start,v.pages) for v in _items.values()
                           if self.translation and isinstance(v,Task)
                           and v.pending.intersection(self.data["ids"])]
            _items[self.id] = self
        if kind != "export":
            resources.subscribe(self)

    def now(self):
        return time.perf_counter()-self.start

    def _page(self,token,n):
        return self.pages.setdefault((token,n), {"doc":token,"number":n})

    def _duplicate(self,kind,signature,page):
        if not signature:
            return
        key = (kind,signature)
        if key in self.seen:
            self.issues[kind] += 1
            page.setdefault("flags",[]).append(kind)
        self.seen.add(key)

    def sample(self,stamp,data):
        with _lock:
            if self.data["status"]=="running" and stamp>=self.start:
                self.samples.append({"t":stamp-self.start,**data})

    def add(self,field,amount):
        with _lock:
            # The legacy client timer ends before the result is checked and
            # saved. Count the whole page only once, at translation_end().
            if field == "translation" and self.translating is not None:
                self.translating["client_time"] = amount
                return
            _add(self.data,field,amount)

    def tokens(self,generated_count,inference_seconds):
        # Legacy client callback. The decode pair below uses only timings from
        # the engine, never an elapsed HTTP duration as a generation speed.
        if generated_count and inference_seconds and inference_seconds>0:
            with _lock:
                self.data["generated"] += generated_count
                self.data["generation"] += inference_seconds

    def cache(self,hit,count=1):
        with _lock:
            self.data["checks"] += count
            if hit:
                self.data["hits"] += count

    def ocr_queued(self,token,number,count,depth):
        with _lock:
            self.queues[token] = {"doc":token,"at":self.now(),"depth":depth,
                                  "pages":1 if number else count}

    def ocr_dequeued(self,token):
        with _lock:
            q = self.queues[token]
            q["wait"] = self.now()-q["at"]

    def ocr_cache(self,token,n,cached):
        with _lock:
            self.cache(cached)
            self.data["ocr_count"] += 1
            self.data["ocr_hits"] += int(cached)
            self.current = p = self._page(token,n)
            p["cached"] = cached
            if not cached:
                p["prepare"] = self.now()
                p["ocr_queue"] = p["prepare"]-self.queues.get(token,{}).get("at",0)

    def ocr_reused(self,token,number,count):
        with _lock:
            total = 1 if number else count
            self.cache(True,total)
            self.data["ocr_count"] += total
            self.data["ocr_hits"] += total
            for n in ([number] if number else range(1,count+1)):
                self._page(token,n)["cached"] = True

    def page_image(self,path,pdf,preview):
        # Read the header, not a second decoded bitmap. Pillow stops at the
        # first IDAT chunk in a PNG, past the variable render-time metadata.
        try:
            with path.open("rb") as f, Image.open(f) as im:
                size = im.size
                render = im.info.get("papermt_render") if pdf else None
                if im.format!="PNG":
                    f.seek(0)
                h = hashlib.blake2b(str(size).encode(),digest_size=12)
                for chunk in iter(lambda:f.read(262144),b""):
                    h.update(chunk)
            with _lock:
                p = self.current
                p.update(width=size[0],height=size[1],pdf=pdf,preview=preview)
                if render:
                    p["render"] = float(render)
                    _add(self.data,"render",p["render"])
                    if preview:
                        self.data["preview"] += p["render"]
                p["_image"] = h.hexdigest()
        except Exception:
            logger.warning("Could not collect image metadata",exc_info=True)

    def _load(self,kind,start,seconds):
        with _lock:
            if any(load["kind"]==kind for load in self.loads):
                self.issues["reload_ocr" if kind=="ocr" else "reload_tr"] += 1
            self.loads.append(dict(kind=kind,start=start-self.start,seconds=seconds))

    def ocr_load(self,start,seconds):
        self._load("ocr",start,seconds)

    def translation_load(self,start,seconds):
        self._load("translation",start,seconds)

    def ocr_begin(self):
        with _lock:
            p = self.current
            self._duplicate("ocr",p.pop("_image",None),p)
            self.data["ocr"] += 1
            p["ocr_start"] = self.now()

    def ocr_report(self,report):
        with _lock:
            p = self.current
            for k in ("layout","body","formula","table","layout_calls"):
                if report.get(k) is not None:
                    p[k] = report[k]
                    _add(self.data,k,p[k])
            p["regions"] = rows = []
            for raw in report.get("regions",[]):
                r = {k:raw.get(k) for k in (
                    "index","kind","label","width","height","calls","retries",
                    "start","wait","seconds","tokens","input_tokens","generation","truncated")}
                sig = raw.get("fingerprint")
                key = (p["doc"],p["number"],sig)
                if sig and key in self.seen:
                    r["duplicate"] = True
                    self.issues["crop"] += 1
                elif sig:
                    self.seen.add(key)
                if r.get("retries"):
                    self.issues["ocr_retry"] += r["retries"]
                if r.get("truncated"):
                    self.issues["cut"] += 1
                if (r.get("generation") or 0)>120:
                    self.issues["long_ocr"] += 1
                self.data["ocr_calls"] += r.get("calls") or 0
                _add(p,"ocr_calls",r.get("calls"))
                _add(p,"ocr_tokens",r.get("tokens"))
                rows.append(r)
            self.data["regions"] += len(rows)

    def ocr_end(self,success):
        with _lock:
            p = self.current
            p["ocr_ok"] = success
            p["recognition"] = self.now()-p["ocr_start"]
            self.data["recognition"] += p["recognition"]
            if success:
                self.data["scan_pages"] += 1

    def translation_cache(self,hits,planned):
        with _lock:
            self.cache(True,hits)
            self.cache(False,planned)
            self.data["tr_hits"] += hits
            self.data["tr_count"] += hits+planned

    def translation_queued(self,token,n):
        with _lock:
            self._page(token,n)["tr_queued"] = self.now()

    def translation_wait(self,token,n,seconds):
        with _lock:
            p = self._page(token,n)
            _add(p,"source_wait",seconds)
            end = self.now()
            self.waits.append((end-seconds,end))

    def translation_begin(self,token,n):
        with _lock:
            self.translating = p = self._page(token,n)
            p["tr_start"] = self.now()
            p["tr_queue"] = p["tr_start"]-p.get("tr_queued",0)

    def translation_source(self,token,n,fingerprint):
        with _lock:
            self._page(token,n)["_source"] = fingerprint

    def translation_call(self,report):
        with _lock:
            p = self.translating
            if p is None:
                return
            # Whitelist numerical/diagnostic fields. No prompts or model output.
            r = {k:report.get(k) for k in (
                "seconds","retry","retry_reason","failed","input_tokens","output_tokens",
                "prefill_tokens","cached_tokens","prefill","generation","context","limit")}
            signature = report.get("fingerprint")
            if signature:
                # A repeated repair is a subset of retries, not a new request.
                # Count it separately from a new batch repeating an earlier one.
                kind = "repeat_retry" if r["retry"] else "request"
                key = ((kind, p["doc"], p["number"], signature) if r["retry"]
                       else (kind, signature))
                if key in self.seen:
                    r["duplicate"] = True
                    self.issues[kind] += 1
                self.seen.add(key)
            r.update(start=report["start"]-self.start,doc=p["doc"],number=p["number"])
            # Request overhead is observable only when both model phases are
            # known. Tokenization, formatting and DB writes are outside calls.
            overhead = None
            if r["generation"] is not None and r["prefill"] is not None:
                overhead = max(0,r["seconds"]-r["prefill"]-r["generation"])
            r["overhead"] = r["extra"] = overhead
            self.calls.append(r)
            self.data["tr_calls"] += 1
            _add(p,"tr_calls",1)
            _add(p,"request_time",r["seconds"])
            if r["retry"]:
                self.issues["retry"] += 1
            if r["failed"]:
                self.issues["failed"] += 1
            if (r["generation"] or 0)>120:
                self.issues["long_tr"] += 1
            if r["context"] is not None and r["context"] > (self.data["context"] or -1):
                self.data.update(context=r["context"],limit=r["limit"])
            for obj in (self.data,p):
                for k in ("input_tokens","output_tokens","cached_tokens","overhead"):
                    _add(obj,k,r[k])
                # Each speed numerator and denominator cover identical calls.
                for method,key,tokens in (("prefill","prefill","prefill_tokens"),
                                         ("decode","generation","output_tokens")):
                    if r[key] is not None and r[tokens] is not None and r[key]>0:
                        _add(obj,method,r[key])
                        _add(obj,method+"_tokens",r[tokens])

    def translation_end(self,token,n,success=True):
        with _lock:
            p = self._page(token,n)
            already_counted = p.get("tr_ok",False)
            p["tr_ok"] = success
            duration = self.now()-p["tr_start"]
            _add(p,"translation",duration)
            self.data["translation"] += duration
            old_other = p.get("other",0)
            p["other"] = max(0,p["translation"]-p.get("request_time",0))
            _add(self.data,"other",p["other"]-old_other)
            if p.get("tr_calls"):
                self._duplicate("translate",p.pop("_source",None),p)
            if success and not already_counted:
                self.data["translations"] += 1
            self.translating = None

    def snapshot(self):
        return {**self.data,"elapsed":self.now()}

    def _details(self,elapsed):
        order = {doc:i for i,doc in enumerate(self.data["ids"])}
        pages = [_public(p) for p in sorted(self.pages.values(),
                                           key=lambda p:(order[p["doc"]],p["number"]))]
        # tr_queued is set on every cache miss. Only mark hits when the
        # selected pages account for the entire plan, including resumed jobs.
        skipped = [p for p in pages if "tr_queued" not in p and p.get("cached")]
        if len(skipped)==self.data["tr_hits"] and len(pages)==self.data["tr_count"]:
            for p in skipped:
                p["tr_cached"] = True
        queues = [dict(q) for q in self.queues.values()]
        expected = list(self.waits)
        for q in queues:
            expected.append((q["at"],q["at"]+q.get("wait",elapsed)))
        expected.extend((l["start"],l["start"]+l["seconds"]) for l in self.loads)
        expected.extend((p["prepare"],p["ocr_start"]) for p in pages if "ocr_start" in p)
        ocr = []
        for offset,items in [(0,self.pages), *self.linked]:
            for p in items.values():
                if p["doc"] in order and "ocr_start" in p:
                    start = offset+p["ocr_start"]
                    ocr.append((start,start+p["recognition"] if "recognition" in p else elapsed))
        tr = [(r["start"],r["start"]+r["seconds"]) for r in self.calls]
        line = pipeline(ocr,tr,elapsed,expected)
        issues = dict(self.issues)
        if self.data["status"]!="running" and line["gaps"]:
            issues["wait"] = len(line["gaps"])
        return dict(pages=pages,queues=queues,loads=list(self.loads),calls=list(self.calls),
                    samples=list(self.samples),issues=issues,pipeline=line)

    def finish(self,token,status):
        with _lock:
            if token is None:
                self.translation = False
            else:
                self.pending.discard(token)
            if status == "error" or (status == "cancelled" and self.final == "done"):
                self.final = status
            if self.pending or self.translation or self.data["status"]!="running":
                return
            self.data["status"] = self.final
            record = self.snapshot()
            try:
                details = self._details(record["elapsed"])
            except Exception:
                # A nonessential trace must never stop the document queue.
                logger.exception("Could not assemble task details")
                details = None
            if details:
                _pending[self.id] = details
            _items[self.id] = record
            _trim()
            self.seen.clear()
            self.linked.clear()
        resources.unsubscribe(self)
        _persist(self.id,details)

    def translation_finished(self,status):
        self.finish(None,status)

    def discard(self):
        with _lock:
            _items.pop(self.id,None)
            self.data["status"] = "cancelled"
        resources.unsubscribe(self)


def results():
    with _lock:
        rows = [v.snapshot() if isinstance(v,Task) else dict(v) for v in _items.values()]
    return sorted(rows,key=lambda r:r["started"],reverse=True)


def detail(key):
    with _lock:
        item = _items.get(key)
        if item is None:
            raise lib.Problem("任务统计已移除，请刷新后查看。",404)
        if isinstance(item,Task):
            row = item.snapshot()
            return {**row,**item._details(row["elapsed"])}
        row = dict(item)
        pending = _pending.get(key)
    if pending is not None:
        return {**row,**pending}
    with lib.db() as c:
        stored = c.execute("SELECT payload FROM paper_details WHERE id=?",(key,)).fetchone()
    if stored:
        return {**row,**json.loads(zlib.decompress(stored[0]))}
    # Earlier versions recorded only summaries. Preserve that distinction.
    return {**row,"pages":[],"queues":[],"loads":[],"calls":[],"samples":[],
            "issues":{},"pipeline":None}


def record_export(ids,seconds,format=None):
    with _lock:
        def summary(value):
            return value.data if isinstance(value,Task) else value
        values = [v for v in _items.values() if set(ids)==set(summary(v)["ids"])]
        if values:
            last = max(values,key=lambda v:summary(v)["started"])
            summary(last).update(export=seconds,export_format=format)
            if isinstance(last,Task):
                return last.snapshot()
            result = dict(last)
        else:
            task = Task(ids,"export")
            result = {**task.data,"status":"done","export":seconds,"export_format":format}
            _items[task.id] = result
            _trim()
    _persist(result["id"])
    return result


def forget(token):
    forget_many([token])


def forget_many(ids):
    selected = set(ids)
    with _lock:
        dead = [k for k,v in _items.items() if isinstance(v,dict) and not selected.isdisjoint(v["ids"])]
        for k in dead:
            _items.pop(k,None)
    with _writes, lib.db() as c:
        c.executemany("DELETE FROM paper_stats WHERE id=?",[(k,) for k in dead])
