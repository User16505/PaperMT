"""PaperMT Windows setup. Each installer carries a fixed edition, never a hardware selector."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import time
import threading
import urllib.request
import zipfile

HOME = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOME / "webui"))
import edition

SETUP = HOME / "setup"
MANIFEST = {} if edition.NAME=="Workbench" else json.loads((SETUP / "downloads.json").read_text("utf-8"))
CACHE = HOME / ".download"
BIN = HOME / "llama.cpp"
WEIGHTS = BIN / "models"
PYTHON = HOME / ".venv" / "Scripts" / "python.exe"
UV = HOME / "tools" / "uv.exe"
FLAVOR = edition.NAME
NO_WINDOW = subprocess.CREATE_NO_WINDOW
LOG = HOME / "install.log"

_runtime = None


def status(percent, message):
    if _runtime is not None:
        detail = _runtime.progress()
        if detail:
            message += "  ·  " + detail
    print(f"{int(percent)}|{message}", flush=True)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream,"sha256").hexdigest()


def run(args, *, cwd=HOME, env=None, timeout=1800, capture=False):
    with LOG.open("ab") as log:
        log.write(("\n"+str(Path(args[0]).name)+"\n").encode("utf-8"))
        log.flush()
        proc = subprocess.run([str(p) for p in args],cwd=cwd,env=env,stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE if capture else log,stderr=subprocess.STDOUT,
                              timeout=timeout,creationflags=NO_WINDOW)
        if capture:
            log.write(proc.stdout)
        if proc.returncode:
            raise RuntimeError(f"{Path(args[0]).name} 执行失败，详情见 install.log")
        return proc.stdout.decode("utf-8","replace") if capture else ""


def sources(item):
    """Both mirrors must describe the same artifact, including the pinned digest."""
    if "modelscope" not in item:
        return [("",item["url"])]
    ms=("ModelScope",item["modelscope"])
    hf=("Hugging Face",item["url"])
    mode=os.environ.get("PAPERMT_MODEL_SOURCE","auto")
    return {"auto":[ms,hf],"modelscope":[ms],"huggingface":[hf]}[mode]


def fetch(key, low, high, dest=None):
    item = MANIFEST[key]
    dest = dest or CACHE / item["name"]
    dest.parent.mkdir(parents=True,exist_ok=True)
    part = dest.with_suffix(dest.suffix+".partial")
    total = item["size"]
    label = item["label"]
    status(low, "核对"+label)
    if dest.exists() and dest.stat().st_size==total and sha(dest)==item["sha256"]:
        return dest
    providers=sources(item)
    failures=[]
    for attempt in range(4):
        provider,address=providers[attempt%len(providers)]
        caption=f"{label} · {provider}" if provider else label
        try:
            previous = part.stat().st_size if part.exists() else 0
            if previous==total and sha(part)==item["sha256"]:
                part.replace(dest)
                return dest
            if previous >= total:
                part.unlink()
                previous = 0
            status(low+(high-low)*previous/total, "正在连接 "+caption)
            if not address.startswith("https://"):
                raise ValueError("下载地址必须为 HTTPS")
            headers = {"User-Agent":"PaperMT-Windows-Setup/1.0.0-Beta.2","Accept-Encoding":"identity"}
            if previous:
                headers["Range"] = f"bytes={previous}-"
            req = urllib.request.Request(address,headers=headers)
            with urllib.request.urlopen(req,timeout=25 if len(providers)>1 else 75) as reply:
                if not reply.geturl().startswith("https://"):
                    raise IOError("下载链接必须为 HTTPS")
                # Some CDNs send status 200 with an otherwise valid range.
                cr=reply.headers.get("Content-Range")
                if reply.status not in (200,206):
                    raise IOError("下载服务暂时不可用")
                if cr or reply.status==206:
                    match=re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)",cr or "")
                    if not match or tuple(map(int,match.groups()))!=(previous,total-1,total):
                        raise IOError("下载分段位置不符")
                else:
                    previous=0
                size=reply.headers.get("Content-Length")
                if (size and (not size.isdecimal() or int(size)!=total-previous)) or (
                        "text/html" in reply.headers.get("Content-Type","").lower()):
                    raise IOError("文件长度或格式不符")
                with part.open("ab" if previous else "wb") as fp:
                    last=0
                    while chunk:=reply.read(512*1024):
                        if fp.tell()+len(chunk)>total:
                            raise IOError("下载文件大小异常")
                        fp.write(chunk)
                        if time.monotonic()-last>.35:
                            status(low+(high-low)*fp.tell()/total,
                                   f"{caption}   {fp.tell()/1048576:.0f} / {total/1048576:.0f} MB")
                            last=time.monotonic()
            if part.stat().st_size != total:
                raise IOError("下载未完成")
            if sha(part)!=item["sha256"]:
                part.unlink()
                raise IOError("文件校验不通过")
            part.replace(dest)
            return dest
        except (OSError,http.client.HTTPException) as exc:
            reason=type(exc).__name__
            if hasattr(exc,"code"):
                reason+=f" {exc.code}"
            elif type(exc) is OSError and not exc.errno and len(exc.args)==1 and exc.args[0] in (
                    "文件校验不通过","下载分段位置不符","文件长度或格式不符","下载未完成","下载文件大小异常"):
                reason=str(exc)
            failures.append(f"{provider or key} {reason}")
            with LOG.open("a",encoding="utf8") as log:
                print(f"{key} {attempt+1}/4 {failures[-1]}",file=log)
            if getattr(exc,"code",None)==416:
                part.unlink(missing_ok=True)
            if attempt==3:
                raise RuntimeError(f"{label}下载失败，请检查网络、代理或剩余空间后重试。详见 install.log。{failures[-1]}") from exc
            action=("切换至 "+providers[(attempt+1)%len(providers)][0] if len(providers)>1 else "重试")
            status(low,f"{caption} 下载中断，正在{action}（{attempt+1}/3）")
            time.sleep(2**attempt)


def engine_archive(key, folder, lo, hi):
    folder.mkdir(parents=True,exist_ok=True)
    with zipfile.ZipFile(fetch(key,lo,hi)) as z:
        for member in z.infolist():
            leaf=Path(member.filename).name
            if member.is_dir() or not (leaf.lower().endswith(".dll") or leaf in (
                "llama-server.exe","llama-quantize.exe") or leaf.upper().startswith(("LICENSE","COPYING"))):
                continue
            path=folder/leaf
            with z.open(member) as src, path.open("wb") as dst:
                shutil.copyfileobj(src,dst)


def engines():
    status(13,"检查推理引擎")
    if edition.OCR=="cpu":
        engine_archive("cpu",BIN/"cpu",13,16)
    if edition.TRANSLATION=="vulkan":
        engine_archive("vulkan",BIN/"vulkan",16,21)
    if FLAVOR=="CUDA":
        engine_archive("cuda",BIN/"cuda",13,19)
        engine_archive("cudart",BIN/"cuda",19,25)
    for device in sorted({edition.OCR,edition.TRANSLATION}):
        server=BIN/device/"llama-server.exe"
        raw=run([server,"--list-devices"],cwd=server.parent,capture=True,timeout=90)
        if device!="cpu":
            requested=edition.arguments(device)[1]
            if not re.search(r"(?m)^\s*"+re.escape(requested)+r":",raw):
                raise RuntimeError("无法初始化 "+requested+"。请检查显卡驱动，或改装 CPU 版。")


def packages():
    status(25,"安装 Python 组件，首次下载可能需要几分钟")
    lock=SETUP/("workbench.lock" if FLAVOR=="Workbench" else "cpu.lock")
    if FLAVOR=="CUDA":
        lock=SETUP/"cuda.lock"
        wheel=fetch("paddle_gpu",25,34)
    run([UV,"pip","sync","--no-config","--only-binary=:all:","--python",PYTHON,
         "--link-mode","copy",lock],timeout=5400)
    if FLAVOR=="CUDA":
        status(36,"安装 GPU 版 PaddlePaddle")
        run([UV,"pip","install","--no-config","--no-deps","--python",PYTHON,wheel])
    run([UV,"pip","check","--python",PYTHON,"--no-config"])


def models():
    WEIGHTS.mkdir(parents=True,exist_ok=True)
    layout=HOME/"models"/"PP-DocLayoutV4"
    for idx,name in enumerate(["inference.json","inference.yml","inference.pdiparams"]):
        fetch(name,38+idx*2,40+idx*2,layout/name)
    post=HOME/"models"/"doc_postprocess"
    with tarfile.open(fetch("post",44,46),"r:gz") as archive:
        for m in archive:
            if not m.isfile() or not m.name.startswith("PaddleOCR-VL-1.8-doc-postprocess-models/"):
                continue
            dest=(post/m.name.split("/",1)[1]).resolve()
            if not dest.is_relative_to(post.resolve()):
                raise RuntimeError("后处理包路径无效")
            dest.parent.mkdir(exist_ok=True,parents=True)
            with archive.extractfile(m) as src, dest.open("wb") as dst:
                shutil.copyfileobj(src,dst)
    if not (post/"bundle.json").is_file():
        raise RuntimeError("后处理模型不完整")
    for key,low,high in (("vision",46,59),("hy",59,78)):
        fetch(key,low,high,WEIGHTS/MANIFEST[key]["name"])
    quant=WEIGHTS/"PaddleOCR-VL-1.8-Q4_K_M.gguf"
    stamp=SETUP/"ocr-q4.sha256"
    if not (quant.is_file() and stamp.is_file() and stamp.read_text("ascii")==sha(quant)
            and quant.stat().st_size>200*1024*1024):
        raw=fetch("ocr",78,91)
        status(91,"在本机将 OCR 语言模型量化为 Q4_K_M")
        pending=quant.with_suffix(".tmp.gguf")
        binary=BIN/edition.OCR/"llama-quantize.exe"
        run([binary,raw,pending,"Q4_K_M"],cwd=binary.parent)
        with pending.open("rb") as f:
            if f.read(4)!=b"GGUF" or f.seek(0,2)<200*1024*1024:
                raise RuntimeError("OCR 权重转换不完整")
        pending.replace(quant)
        stamp.write_text(sha(quant),"ascii")


def verify_command(mode):
    return [str(PYTHON), "-I", "-B", "-u", "-X", "utf8", str(SETUP / "verify.py"), mode]


def log_event(message):
    with LOG.open("a", encoding="utf-8") as log:
        print(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {message}", file=log)


VERIFY_TIMEOUT = 300


class RuntimeCheck:
    """One isolated interpreter. Importing the SDK needs no model weights."""

    def __init__(self):
        self.stage = "Python"
        self.start = time.monotonic()
        self.proc = subprocess.Popen(
            verify_command("--runtime"), cwd=HOME, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.timed_out = False
        self.timer = threading.Timer(VERIFY_TIMEOUT, self._timeout)
        self.timer.daemon = True
        self.timer.start()

    def _timeout(self):
        if self.proc.poll() is None:
            self.timed_out = True
            self.proc.kill()

    def _read(self):
        with self.proc.stdout as stream:
            for line in stream:
                if line.startswith("CHECK|"):
                    self.stage = line.partition("|")[2].strip()
                log_event(line.rstrip())

    def progress(self):
        elapsed = time.monotonic() - self.start
        code = self.proc.poll()
        if code is not None:
            self.reader.join()
            if self.timed_out:
                raise RuntimeError(f"{self.stage} 检查超时，详情见 install.log")
            if code:
                raise RuntimeError(f"{self.stage} 检查失败（退出码 {code}），详情见 install.log")
            return ""
        return f"正在检查 {self.stage}（环境检查已用 {int(elapsed)} 秒）"

    def close(self):
        self.timer.cancel()
        self.timer.join()
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.reader.join()


def prepare_models():
    global _runtime
    started = time.monotonic()
    log_event("开始并行检查运行环境和准备模型")
    check = RuntimeCheck()
    try:
        _runtime = check
        status(37, "准备模型")
        models()
        ready = time.monotonic()
        log_event(f"模型准备完成 {ready-started:.3f}s")
        _runtime = None
        while message := check.progress():
            status(95, message)
            try:
                check.proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                pass
        log_event(f"等待环境检查额外用时 {time.monotonic()-ready:.3f}s")
    finally:
        _runtime = None
        check.close()
    status(97, "检查模型路径与文件头")
    try:
        run(verify_command("--paths"), cwd=HOME, timeout=300)
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError("模型路径或文件检查失败，详情见 install.log") from exc
    log_event(f"模型与环境检查共用时 {time.monotonic()-started:.3f}s")


def main():
    os.chdir(HOME)
    # Never inherit paths to another installation or its personal library.
    for name in ("PAPERMT_LLAMA_DIR","PADDLE_WORKBENCH_DATA","PADDLEX_DOC_POSTPROCESS_MODELS"):
        os.environ.pop(name,None)
    CACHE.mkdir(exist_ok=True)
    (SETUP / "ready.txt").unlink(missing_ok=True)
    log_event(f"开始安装 PaperMT {FLAVOR}")
    actions = [("Python 组件", packages)]
    if FLAVOR != "Workbench":
        actions.insert(0, ("推理引擎", engines))
    for label, action in actions:
        start = time.monotonic()
        try:
            action()
        except Exception:
            log_event(f"{label}安装失败 {time.monotonic()-start:.3f}s")
            raise
        log_event(f"{label}就绪 {time.monotonic()-start:.3f}s")
    if FLAVOR == "Workbench":
        status(85, "检查工作台和文档组件")
        run(verify_command("--runtime"), timeout=VERIFY_TIMEOUT)
    else:
        prepare_models()
    status(98,"清理已校验的临时下载文件")
    for item in MANIFEST.values():
        path=CACHE/item["name"]
        if path.is_file() and path.parent==CACHE:
            path.unlink(missing_ok=True)
    pending=SETUP/"ready.tmp"
    pending.write_text(FLAVOR,encoding="utf-8")
    pending.replace(SETUP/"ready.txt")
    status(99,"运行环境已就绪")


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        import traceback
        with LOG.open("a",encoding="utf-8") as log:
            traceback.print_exc(file=log)
        print("ERROR|"+str(exc),flush=True)
        raise SystemExit(1)
