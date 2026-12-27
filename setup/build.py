"""Build the Windows x64 installers, including the standalone workbench."""
import os
import zipfile
import tempfile
from pathlib import Path
import hashlib
import json
import urllib.request
import subprocess
import argparse
import sys

ROOT=Path(__file__).resolve().parents[1]
SETUP=ROOT/"setup"
OUT=ROOT/"dist"
FLAVORS={
    "Workbench":("仅安装工作台和文档组件，不下载推理引擎、模型或 PaddleOCR。安装后请在设置中指定本地引擎和模型路径。","1 GB"),
    "CPU":("纯 CPU 翻译速度较慢。仅建议核显性能极弱或无法使用 Vulkan 时选择，其他电脑优先使用 Hybrid。","12 GB"),
    "Hybrid":("CPU 负责版面分析与识别，Vulkan 显卡负责翻译。适合小显存独显或支持 Vulkan 的核显。","12 GB"),
    "Vulkan":("Vulkan 加速识别、视觉投影和翻译，版面分析使用 CPU。建议独立显存 8 GB 起。","12 GB"),
    "CUDA":("NVIDIA CUDA 加速识别、版面分析和翻译。建议独立显存 12 GB 起，需兼容 CUDA 12.9。","25 GB"),
}


def hash_file(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f,"sha256").hexdigest()


def workbench_runtime(temp, uv):
    """Use a clean, redistributable runtime. Never package the developer's venv."""
    if sys.version_info[:2] != (3, 13):
        raise RuntimeError("Build the WinGet package using CPython 3.13 x64")
    archive=OUT/"python-3.13.9-embed-amd64.zip"
    if not archive.exists():
        urllib.request.urlretrieve("https://www.python.org/ftp/python/3.13.9/"+archive.name,archive)
    if hash_file(archive)!="91d828c2da3a029b41699e918674a0cb379c02cf20dab9c501306885f837402a":
        raise RuntimeError("CPython checksum mismatch")
    runtime=temp/"runtime"
    with zipfile.ZipFile(archive) as z:
        z.extractall(runtime)
    (runtime/"python313._pth").write_text("python313.zip\n.\npackages\n",encoding="ascii")
    tool=temp/"uv.exe"
    tool.write_bytes(uv)
    subprocess.run([str(tool),"pip","install","--no-config","--only-binary=:all:",
                    "--link-mode","copy","--python",sys.executable,"--target",str(runtime/"packages"),
                    "-r",str(SETUP/"workbench.lock")],check=True)
    return runtime


def build(workbench_only=False, winget=False):
    OUT.mkdir(exist_ok=True)
    csc=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not csc.exists():
        raise FileNotFoundError("Install .NET Framework 4.8 before building")
    asset=json.loads((SETUP/"downloads.json").read_text("utf-8"))["uv"]
    archive=OUT/asset["name"]
    if not archive.exists() or hash_file(archive)!=asset["sha256"]:
        urllib.request.urlretrieve(asset["url"],archive)
    if hash_file(archive)!=asset["sha256"]:
        raise RuntimeError("uv checksum mismatch")
    with zipfile.ZipFile(archive) as z:
        uv=z.read("uv.exe")
    web=ROOT/"webui"
    paths=[ROOT/"PaperMT.cmd",ROOT/"README.md",ROOT/"LICENSE",ROOT/"NOTICE",ROOT/"THIRD_PARTY.md",web/"PaperMT-Sample.pdf",
           *web.glob("*.py"),*web.glob("*.md"),*(web/"static").rglob("*"),SETUP/"install.py",
           SETUP/"verify.py",SETUP/"downloads.json",*(SETUP/"licenses").glob("*.txt")]
    template=(SETUP/"Installer.cs").read_text("utf-8")
    output=[]
    launcher=(ROOT/"PaperMT.cmd").read_text("utf-8-sig").replace("\n","\r\n").encode("utf-8")
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        temp=Path(tmp)
        bootstrap=temp/"PaperMT.cmd"
        bootstrap.write_bytes(launcher)
        if winget:
            runtime=workbench_runtime(temp,uv)
            license_zip=temp/"license.zip"
            with zipfile.ZipFile(license_zip,"w") as z:
                z.write(ROOT/"LICENSE","LICENSE")
        else:
            fix=temp/"FixLauncher.cs"
            fix.write_text((SETUP/"FixLauncher.cs").read_text("utf8"),encoding="utf-8-sig")
            patch=OUT/"PaperMT-Startup-Fix.exe"
            subprocess.run([str(csc),"/nologo","/optimize+","/platform:x64","/target:winexe",
                            "/r:Microsoft.CSharp.dll","/win32icon:"+str(web/"static/mark.ico"),
                            "/resource:"+str(bootstrap)+",PaperMT.cmd","/out:"+str(patch),str(fix)],check=True)
        for name,(desc,space) in FLAVORS.items():
            if (workbench_only and name != "Workbench") or (winget and name == "Workbench"):
                continue
            prog=temp/"Installer.cs"
            prog.write_text(template.replace("@NAME@",name).replace("@DESC@",desc).replace("@SPACE@",space),encoding="utf-8-sig")
            app=temp/"PaperMT.exe"
            manager=temp/"Manager.cs"
            manager.write_text((SETUP/"Manager.cs").read_text("utf8").replace("@NAME@", name)
                               .replace("@FILES@", ", ".join(json.dumps(f.name) for f in sorted(paths)
                                                             if f.parent == web)),
                               encoding="utf-8-sig")
            shared=["/nologo","/optimize+","/platform:x64","/target:winexe",
                    "/r:Microsoft.CSharp.dll","/win32icon:"+str(web/"static/mark.ico")]
            wizard=[] if not winget else ["/define:WINGET","/r:System.IO.Compression.dll",
                                            "/resource:"+str(license_zip)+",app.zip",str(prog)]
            subprocess.run([str(csc),*shared,"/main:PaperMT","/out:"+str(app),str(manager),*wizard],check=True)
            payload=temp/"app.zip"
            lock=SETUP/{"CUDA":"cuda.lock","Workbench":"workbench.lock"}.get(name,"cpu.lock")
            with zipfile.ZipFile(payload,"w",zipfile.ZIP_DEFLATED,compresslevel=6) as z:
                for f in sorted(paths+[lock]):
                    if name=="Workbench" and f==SETUP/"downloads.json":
                        continue
                    if not f.exists():
                        raise FileNotFoundError(f)
                    if f==ROOT/"PaperMT.cmd":
                        z.writestr("PaperMT.cmd",launcher)
                    elif f.is_file():
                        z.write(f,f.relative_to(ROOT).as_posix())
                z.write(app,"PaperMT.exe")
                z.writestr("webui/edition.txt",name+"\n")
                z.writestr("tools/uv.exe",uv)
                if winget:
                    for f in sorted(runtime.rglob("*")):
                        rel=f.relative_to(runtime)
                        if (f.is_file() and "__pycache__" not in rel.parts and f.name!=".lock"
                                and rel.parts[:2]!=("packages","bin")):
                            z.write(f,"setup/runtime/"+rel.as_posix())
            main="WinGet" if winget else "Installer"
            sources=[str(prog),str(manager)]
            if winget:
                bootstrapper=temp/"WinGet.cs"
                bootstrapper.write_text((SETUP/"WinGet.cs").read_text("utf8").replace("@NAME@",name),
                                        encoding="utf-8-sig")
                sources.append(str(bootstrapper))
            exe=OUT/f"PaperMT-{name}-{'WinGet' if winget else 'Windows'}-x64.exe"
            subprocess.run([str(csc),*shared,"/main:"+main,"/r:System.IO.Compression.dll",
                            "/resource:"+str(payload)+",app.zip","/out:"+str(exe),*sources],check=True)
            output.append(hash_file(exe)+"  "+exe.name)
            print(output[-1],flush=True)
    checksum="SHA256SUMS-WinGet.txt" if winget else ("SHA256SUMS-Workbench.txt" if workbench_only else "SHA256SUMS.txt")
    (OUT/checksum).write_text("\n".join(output)+"\n",encoding="ascii",newline="\n")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    kind=parser.add_mutually_exclusive_group()
    kind.add_argument("--workbench-only",action="store_true")
    kind.add_argument("--winget",action="store_true",help="Offline app with first-run engine provisioning")
    build(**vars(parser.parse_args()))
