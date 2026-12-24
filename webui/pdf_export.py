"""Local A4 PDF output, using PaperMT's Markdown sanitizer and SVG math renderer."""
from __future__ import annotations

import base64
import html
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import threading
import time

from engine import OwnedProcess

STATIC = Path(__file__).resolve().parent / "static"
_PRINT_LOCK = threading.Lock()

# Never let the print phase race JavaScript. Only after every page has been
# sanitized, typeset and decoded do we transfer the result to a script-free file.
_RENDER = r"""
(async () => {
  const data = document.getElementById('input');
  const decoded = Uint8Array.fromBase64 ? Uint8Array.fromBase64(data.textContent)
    : Uint8Array.from(atob(data.textContent), c => c.charCodeAt(0));
  data.remove();
  const pages = JSON.parse(new TextDecoder().decode(decoded));
  const main = document.createElement('main');
  document.body.appendChild(main);
  for (const md of pages) {
    const article = document.createElement('article');
    await Paper.render(article,md);
    main.appendChild(article);
  }
  await document.fonts.ready;
  await Promise.all(Array.from(main.querySelectorAll("img"), async img => {
    if (!img.complete) {
      await new Promise(resolve => {
        img.addEventListener("load", resolve, {once: true});
        img.addEventListener("error", resolve, {once: true});
        setTimeout(resolve, 4000);
      });
    }
    let ok = img.naturalWidth > 0;
    if (ok) {
      try {
        await Promise.race([img.decode(), new Promise(resolve => setTimeout(resolve, 2500))]);
      } catch {
        ok = img.naturalWidth > 0;
      }
    }
    if (!ok) {
      img.replaceWith(img.alt ? "［图片无法解码 · " + img.alt + "］" : "［图片无法解码］");
    }
  }));
  // Scale down ultra-wide tables (e.g. 15-column literature matrices) smoothly
  // so headers never break mid-word or clip past the A4 right margin.
  for (const frame of main.querySelectorAll('.paper-wide-table')) {
    const tbl = frame.querySelector('table');
    if (!tbl) continue;
    const avail = frame.clientWidth;
    if (avail > 0 && tbl.scrollWidth > avail + 1) {
      const ratio = Math.max(0.56, Math.min(1, (avail / tbl.scrollWidth) * 0.992));
      tbl.style.zoom = ratio.toFixed(4);
    }
  }
  document.body.replaceChildren(main);
  document.body.dataset.ready = 'papermt';
})().catch(() => {document.body.replaceChildren()});
"""

_PRINT_CSS = """
@page {
  size:A4 portrait;
  margin:19mm 18mm 20mm;
  @bottom-center { content:counter(page); color:#536072; font:9pt "Segoe UI",sans-serif; }
}
html,body{background:#fff;margin:0;padding:0}
body{print-color-adjust:exact;-webkit-print-color-adjust:exact}
.paper{font-family:"Times New Roman","Microsoft YaHei","SimSun",serif;color:#19202c;line-height:1.72}
.paper + .paper{margin-top:.72em;break-before:auto;page-break-before:auto}
.paper:is(:empty){min-height:0;display:none}
.paper hr{break-after:auto;page-break-after:auto;break-before:auto;page-break-before:auto}
.paper :is(h1,h2,h3,h4,h5,h6){font-family:"Segoe UI","Microsoft YaHei",sans-serif;break-after:avoid;page-break-after:avoid}
.paper :is(p,li){orphans:2;widows:2}
.paper .paper-caption-above{break-after:avoid;page-break-after:avoid}
.paper .paper-caption-below,.paper .paper-table-note{break-before:avoid;page-break-before:avoid}
.paper .paper-img-box{break-inside:avoid;page-break-inside:avoid;break-after:avoid;page-break-after:avoid}
.paper .paper-figure,.paper .paper-table-group,.paper .paper-table-small{break-inside:avoid;page-break-inside:avoid}
.paper img{max-height:215mm;object-fit:contain;break-inside:avoid;page-break-inside:avoid}
.paper .paper-block svg,.paper .paper-inline svg{max-height:220mm}
.paper .paper-table{overflow:visible}
.paper table{max-width:100%;font-size:9.2pt;overflow-wrap:break-word;word-break:normal}
.paper :is(th,td){min-width:0;padding:.32em .44em;overflow-wrap:break-word;word-break:normal}
.paper .paper-wide-table table{font-size:7.6pt;line-height:1.35;table-layout:auto}
.paper .paper-wide-table :is(th,td){padding:.22em .28em;overflow-wrap:break-word;word-break:normal}
.paper .paper-wide-table th{overflow-wrap:normal;word-break:normal}
.paper .paper-very-wide-table table{font-size:7pt;line-height:1.28}
.paper .paper-very-wide-table :is(th,td){padding:.18em .22em}
.paper table thead{display:table-header-group}
.paper tr,.paper figcaption{break-inside:avoid;page-break-inside:avoid}
.paper pre{white-space:pre-wrap;overflow-wrap:anywhere}
"""


def _browser() -> Path:
    for app in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe"):
        for key in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            if os.environ.get(key):
                exe = Path(os.environ[key]) / app
                if exe.is_file():
                    return exe
    raise RuntimeError("导出 PDF 需要本机安装 Chrome 或 Edge。")


def _headless(browser, folder, page, *action):
    flags = [
        str(browser), "--headless", "--no-first-run", "--no-default-browser-check",
        "--disable-extensions", "--disable-sync", "--disable-background-networking",
        "--disable-component-update", "--disable-gpu", "--no-proxy-server",
        "--host-resolver-rules=MAP * ~NOTFOUND",
        "--user-data-dir=" + str(folder / "profile"), *action,
        (folder / page).as_uri(),
    ]
    with (folder / "dom.txt").open("wb") as output:
        job = OwnedProcess(flags, cwd=folder, stdin=subprocess.DEVNULL,
                           stdout=output, stderr=subprocess.DEVNULL)
        try:
            if job.process.wait(timeout=180):
                raise RuntimeError("浏览器未能生成 PDF，请重试或分批导出。")
        finally:
            job.close()


def _render(browser, folder, pages, stylesheet=None):
    if stylesheet is None:
        stylesheet = (STATIC / "paper.css").read_text(encoding="utf-8") + _PRINT_CSS
    scripts = []
    for src in ("vendor/markdown-it.min.js", "vendor/purify.min.js", "render.js", "vendor/tex-svg.js"):
        name = Path(src).name
        shutil.copyfile(STATIC / src, folder / name)
        scripts.append(f'<script src="{name}"></script>')
    content = base64.b64encode(json.dumps(pages, ensure_ascii=False).encode()).decode("ascii")
    (folder / "make.js").write_text(_RENDER, encoding="utf-8")
    page = (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'script-src \'self\'; img-src data:; style-src \'unsafe-inline\'; '
        'base-uri \'none\'; form-action \'none\'">'
        '<style>main{width:174mm}' + stylesheet + '</style>'
        + "".join(scripts) + '</head><body><script type="application/json" id="input">'
        + content + '</script><script src="make.js"></script></body></html>'
    )
    (folder / "render.html").write_text(page, encoding="utf-8")
    _headless(browser, folder, "render.html", "--dump-dom", "--virtual-time-budget=240000")
    output = (folder / "dom.txt").read_bytes()
    marker = b'<body data-ready="papermt"><main>'
    _, start, body = output.partition(marker)
    body, end, _ = body.rpartition(b"</main></body>")
    if not start or not end or body.count(b'<article class="paper">') != len(pages):
        raise RuntimeError("PDF 排版未完成，请检查图片、公式或分批导出。")
    return body


def _prepare_pages(pages: list[str]) -> list[str]:
    import markdown_export as me

    return me.prepare_export_pages(pages)


def _generate(title, pages, folder):
    browser = _browser()
    css = (STATIC / "paper.css").read_text(encoding="utf-8")
    stylesheet = css + _PRINT_CSS
    prepared = _prepare_pages(pages)
    body = _render(browser, folder, prepared, stylesheet)
    head = (
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        'img-src data:; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
        '<title>' + html.escape(title) + '</title><style>' + stylesheet
        + '</style></head><body>'
    )
    (folder / "print.html").write_bytes(head.encode() + body + b"</body></html>")
    dest = folder / "output.pdf"
    _headless(browser, folder, "print.html", "--no-pdf-header-footer", "--print-to-pdf=" + str(dest))
    if not dest.is_file():
        raise RuntimeError("本机浏览器没有输出 PDF，请检查磁盘空间和浏览器设置。")
    pdf = dest.read_bytes()
    if not pdf.startswith(b"%PDF-") or b"%%EOF" not in pdf[-1024:]:
        raise RuntimeError("未能生成完整 PDF，请重试。")
    return pdf


def build_pdf(title: str, pages: list[str]) -> bytes:
    if not pages or any(not isinstance(p, str) for p in pages):
        raise RuntimeError("没有可导出的 PDF 页面。")
    with _PRINT_LOCK:
        try:
            folder = Path(tempfile.mkdtemp(prefix="papermt-pdf-")).resolve()
            try:
                return _generate(title, pages, folder)
            finally:
                for i in range(12):
                    try:
                        shutil.rmtree(folder)
                        break
                    except OSError:
                        if i == 11:
                            raise
                        time.sleep(.15)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("PDF 生成超时，请将文档分批导出。") from exc
        except (OSError, ValueError) as exc:
            raise RuntimeError("无法写入 PDF，请检查浏览器、临时目录和磁盘空间。") from exc
