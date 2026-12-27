// Install the desktop workbench offline. Engine provisioning is a separate,
// resumable first-run operation, including on machines without a suitable GPU.
using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

internal static class WinGet {
    const string Edition = "@NAME@";
    const string Title = "PaperMT " + Edition;
    static readonly Encoding Utf8 = new UTF8Encoding(false);

    static void Verify(string root) {
        var info=new ProcessStartInfo(Path.Combine(root,@"setup\runtime\python.exe"),
            @"-I -B -X utf8 setup\verify.py --workbench");
        info.WorkingDirectory=root;
        info.UseShellExecute=false;
        info.CreateNoWindow=true;
        info.RedirectStandardOutput=info.RedirectStandardError=true;
        info.StandardOutputEncoding=info.StandardErrorEncoding=Utf8;
        foreach(string key in new[]{"PAPERMT_LLAMA_DIR","PADDLEX_DOC_POSTPROCESS_MODELS","VIRTUAL_ENV"})
            info.EnvironmentVariables.Remove(key);
        using(var child=Process.Start(info)){
            var output=child.StandardOutput.ReadToEndAsync();
            var errors=child.StandardError.ReadToEndAsync();
            if(!child.WaitForExit(120000)){
                if(!child.HasExited)child.Kill();
                throw new TimeoutException("工作台校验超时。");
            }
            File.AppendAllText(Path.Combine(root,"install.log"),output.Result+errors.Result,Utf8);
            if(child.ExitCode!=0)throw new InvalidDataException("工作台校验失败，请查看 install.log。");
        }
    }

    [STAThread]
    static int Main(string[] args) {
        bool silent=args.Length==1 && (args[0]=="--silent" || args[0]=="--silent-with-progress");
        if(!silent && args.Length!=0)return 87;
        string root=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                 "PaperMT",Edition);
        string stage="preflight";
        try {
            if(!silent && MessageBox.Show("安装 "+Title+" 工作台？首次启动时可联网下载引擎和模型。",
                    Title,MessageBoxButtons.OKCancel)!=DialogResult.OK)return 1602;
            using(var guard=PaperMT.InstallLock(Edition)){
                try {
                    root=PaperMT.InstalledPath() ?? root;
                    if(root.Length>105)throw new PathTooLongException(root);
                    PaperMT.CheckStopped(root);
                    stage="extract";
                    Installer.unpack(root,delegate {},true);
                    stage="verify";
                    Verify(root);
                    stage="register";
                    File.WriteAllText(Path.Combine(root,@"setup\app-ready.txt"),Edition,Utf8);
                    PaperMT.Register(root,true);
                } finally { guard.ReleaseMutex(); }
            }
            if(!silent)MessageBox.Show("安装完成。请从开始菜单打开 "+Title+"。",Title);
            return 0;
        } catch(Exception ex) {
            string log=Path.Combine(Path.GetTempPath(),"PaperMT-"+Edition+"-install.log");
            try {
                File.AppendAllText(log,DateTime.Now.ToString("s")+" "+stage+" "+ex+Environment.NewLine,Utf8);
            }catch(IOException){}catch(UnauthorizedAccessException){}
            if(!silent)MessageBox.Show(ex.Message+Environment.NewLine+log,Title,MessageBoxButtons.OK,MessageBoxIcon.Error);
            return ex is PaperMT.Busy ? 1618 : 1;
        }
    }
}
