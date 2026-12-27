"""Build a network-free setup fixture and exercise WinGet entry points as the current user."""
from pathlib import Path
import os
import subprocess
import tempfile
import winreg
import zipfile
import uuid


def run(exe,*args,expected=0):
    result=subprocess.run([str(exe),*args],timeout=30)
    assert result.returncode==expected,(exe,args,result.returncode,expected)


def smoke():
    setup=Path(__file__).resolve().parent
    csc=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    edition="Test"+uuid.uuid4().hex[:10]
    key=r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PaperMT."+edition
    with tempfile.TemporaryDirectory(prefix="PMT ") as work:
        tmp=Path(work)
        root=tmp/"测试 安装"
        title="PaperMT "+edition
        script=(setup/"Installer.cs").read_text("utf8").replace("@NAME@",edition)
        manager=(setup/"Manager.cs").read_text("utf8").replace("@NAME@",edition).replace("@FILES@",'"edition.txt"')
        # Isolate all shortcuts, cache, registry identity and model paths from real installs.
        for name in ("Programs","DesktopDirectory"):
            manager=manager.replace("Environment.GetFolderPath(Environment.SpecialFolder."+name+")",'@"'+str(tmp)+'"')
        script=script.replace('Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"PaperMT",Edition)','@"'+str(root)+'"')
        assert str(root) in script and 'SpecialFolder.Programs' not in manager
        # Replace only the download/quantization commands with a completion marker fixture.
        a=script.index('        report(3,');b=script.index('        checkStop();',a)
        script=script[:a]+r'''
        if(File.Exists(Path.Combine(root,"fail"))) throw new Exception("test download failure");
        if(provider!="auto") throw new Exception("wrong download mode");
        File.WriteAllText(Path.Combine(root,@"setup\ready.txt"),Edition);
''' +script[b:]
        (tmp/'Installer.cs').write_text(script,encoding="utf-8-sig")
        (tmp/'Manager.cs').write_text(manager,encoding="utf-8-sig")
        for kind in ("PaperMT","Installer"):
            args=[str(csc),"/nologo","/target:winexe","/platform:x64","/main:"+kind,"/r:Microsoft.CSharp.dll",
                  "/out:"+kind+".exe","Manager.cs"]
            if kind=="Installer":
                with zipfile.ZipFile(tmp/"app.zip","w") as z:
                    z.write(tmp/"PaperMT.exe","PaperMT.exe")
                    z.writestr("webui/edition.txt",edition+"\n")
                    z.writestr("setup/verify.py","")
                    z.writestr("webui/static/index.html","sample")
                args+=["/r:System.IO.Compression.dll","/resource:app.zip,app.zip","Installer.cs"]
            subprocess.run(args,cwd=tmp,check=True)
        def installed():
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER,key) as reg:
                    return {k:winreg.QueryValueEx(reg,k)[0] for k in
                            ["DisplayName","DisplayVersion","InstallLocation","QuietUninstallString"]}
            except FileNotFoundError:
                return {}
        assert not installed()
        try:
            setup_exe=tmp/"Installer.exe"
            run(setup_exe,"--invalid",expected=87)
            run(setup_exe,"--extract",str(root))
            assert not installed()
            (root/'fail').touch()
            run(setup_exe,"--silent",expected=1)
            assert not installed() and (root/'install.log').exists()
            (root/'fail').unlink()
            run(setup_exe,"--silent")
            app=root/"PaperMT.exe"
            info=installed()
            assert info["DisplayName"]==title and info["InstallLocation"]==str(root),info
            assert info["QuietUninstallString"]==f'"{app}" --uninstall --silent',info
            assert (tmp/(title+".lnk")).is_file()
            print("registered",info["DisplayVersion"],flush=True)
            paper=root/"webui/data/sample.pdf"
            paper.parent.mkdir()
            paper.write_bytes(b"keep")
            (root/'my-notes.txt').write_bytes(b"keep")
            import msvcrt
            with (paper.parent/'workbench.lock').open('a+b') as lock:
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
                run(setup_exe,'--silent',expected=1618)
                run(app,'--uninstall','--silent',expected=1618)
                assert installed()==info and paper.read_bytes()==b"keep"
            run(setup_exe,"--silent-with-progress")
            assert installed()==info and paper.read_bytes()==b"keep"
            marker=root/".papermt-edition"
            marker.write_text('other')
            run(app,'--uninstall','--silent',expected=1)
            assert installed() and paper.exists()
            marker.write_text(edition)
            run(app,"--uninstall","--silent")
            assert not installed() and not (tmp/(title+".lnk")).exists()
            assert not (root/"setup").exists() and not app.exists()
            assert paper.read_bytes()==b"keep" and (root/"my-notes.txt").read_bytes()==b"keep"
            print("PASS offline extract, failed installation, retry, registration, upgrade, edition guard, silent uninstall and data retention")
        finally:
            if installed():
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER,key)


if __name__=="__main__":
    smoke()
