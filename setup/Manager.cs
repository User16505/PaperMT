// Shared per-user install identity, launcher and remover. Requires .NET Framework 4.8.
using System;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Net.Sockets;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

internal static class PaperMT {
    const string Edition = "@NAME@";
    const string Version = "1.0.0-Beta.2";
    const string Title = "PaperMT " + Edition;
    const string Key = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\PaperMT." + Edition;
    static readonly string Root = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
    static readonly string Shortcut = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.Programs), Title + ".lnk");

    internal sealed class Busy : Exception {
        public Busy(string reason) : base(reason) {}
    }

    internal static Mutex InstallLock(string edition) {
        string name="Local\\PaperMT-install-"+edition;
        var guard = new Mutex(false,name);
        try {
            if (!guard.WaitOne(0)) throw new Busy("该目录正在安装或卸载，请稍后重试。");
        } catch (AbandonedMutexException) {
            // The previous installer exited unexpectedly. We now own the lock.
        } catch {
            guard.Dispose();
            throw;
        }
        return guard;
    }

    internal static void CheckStopped(){
        using(var client=new TcpClient()) {
            try { client.Connect("127.0.0.1",8918); } catch(SocketException) {}
            if(client.Connected)throw new Busy("请先在设置中退出 PaperMT 本地服务，再安装或卸载。");
        }
    }

    internal static string InstalledPath(){
        using(var key=Registry.CurrentUser.OpenSubKey(Key)){
            string path=key==null ? null : key.GetValue("InstallLocation") as string;
            if(string.IsNullOrEmpty(path) || !Directory.Exists(path))return null;
            if(File.ReadAllText(Path.Combine(path,".papermt-edition"))!=Edition)
                throw new InvalidOperationException("已登记的安装目录与当前版本不符。");
            return path;
        }
    }

    internal static void Register(string root){
        if (File.ReadAllText(Path.Combine(root, @"setup\ready.txt")).Trim()!=Edition)
            throw new InvalidDataException("安装校验未完成。");
        string exe=Path.Combine(root,"PaperMT.exe");
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic sc=shell.CreateShortcut(Shortcut);
        sc.TargetPath=exe;
        sc.WorkingDirectory=root;
        sc.Arguments="";
        sc.Save();
        using(var key=Registry.CurrentUser.CreateSubKey(Key)){
            key.SetValue("DisplayName",Title);
            key.SetValue("Publisher","User16505");
            key.SetValue("DisplayVersion",Version);
            key.SetValue("InstallLocation",root);
            key.SetValue("DisplayIcon",exe);
            key.SetValue("URLInfoAbout","https://github.com/User16505/PaperMT");
            key.SetValue("NoModify",1);
            key.SetValue("NoRepair",1);
            key.SetValue("UninstallString","\""+exe+"\" --uninstall");
            key.SetValue("QuietUninstallString","\""+exe+"\" --uninstall --silent");
        }
    }

    static void RemoveLink(string path){
        if(!File.Exists(path))return;
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        dynamic sc=shell.CreateShortcut(path);
        string target=(string)sc.TargetPath;
        if (String.Equals(target,Path.Combine(Root,"PaperMT.exe"),StringComparison.OrdinalIgnoreCase) ||
            String.Equals(target,Path.Combine(Root,"PaperMT.cmd"),StringComparison.OrdinalIgnoreCase))
            File.Delete(path);
    }

    static bool IsLink(string path){
        return (File.GetAttributes(path) & FileAttributes.ReparsePoint)!=0;
    }

    static void Uninstall(){
        if(IsLink(Root) || !String.Equals(InstalledPath(),Root,StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("安装位置不匹配，已停止卸载。");
        if(IsLink(Path.Combine(Root,"webui")) || !File.Exists(Path.Combine(Root,@"webui\edition.txt")) ||
           File.ReadAllText(Path.Combine(Root,@"webui\edition.txt")).Trim()!=Edition)
            throw new InvalidOperationException("安装版本标识不匹配，已停止卸载。");
        CheckStopped();
        // Do not recurse over the application root. Keep webui/data, custom files and external engines.
        foreach(string folder in new[]{".venv","python","llama.cpp","models",".download","tools","setup"}){
            if(Edition.Equals("Workbench") && (folder=="llama.cpp" || folder=="models"))continue;
            string path=Path.Combine(Root,folder);
            if(Directory.Exists(path))Directory.Delete(path,!IsLink(path));
        }
        string web=Path.Combine(Root,"webui");
        if(Directory.Exists(web) && !IsLink(web)){
            string assets=Path.Combine(web,"static");
            if(Directory.Exists(assets))Directory.Delete(assets,!IsLink(assets));
            foreach(string name in EmbeddedFiles)File.Delete(Path.Combine(web,name));
            if(!Directory.EnumerateFileSystemEntries(web).Any())Directory.Delete(web);
        }
        foreach(string name in new[]{"PaperMT.cmd","LICENSE","NOTICE","THIRD_PARTY.md","README.md","install.log"})
            File.Delete(Path.Combine(Root,name));
        RemoveLink(Shortcut);
        RemoveLink(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),Title+".lnk"));
        Registry.CurrentUser.DeleteSubKey(Key);
        // On Windows the running image can be renamed but may stay locked until exit.
        try {
            string tmp=Path.Combine(Path.GetTempPath(),"PaperMT-"+Guid.NewGuid().ToString("N")+".tmp");
            File.Move(Path.Combine(Root,"PaperMT.exe"),tmp);
            File.Delete(tmp);
        } catch(IOException) {} catch(UnauthorizedAccessException) {}
    }

    static readonly string[] EmbeddedFiles = { @FILES@ };

    [STAThread]
    static int Main(string[] args){
        bool silent=Array.IndexOf(args,"--silent")>=0;
        try{
            if(args.Length==0){
                var start=new ProcessStartInfo(Path.Combine(Root,@".venv\Scripts\python.exe"),
                    "-I -B -X utf8 webui\\launch.py");
                start.WorkingDirectory=Root;
                start.CreateNoWindow=true;
                start.UseShellExecute=false;
                start.EnvironmentVariables.Remove("PAPERMT_LLAMA_DIR");
                start.EnvironmentVariables.Remove("PADDLE_WORKBENCH_DATA");
                start.EnvironmentVariables.Remove("PADDLEX_DOC_POSTPROCESS_MODELS");
                using(var p=Process.Start(start)){
                    p.WaitForExit();
                    if(p.ExitCode!=0)throw new Exception("启动失败，请查看 webui\\data\\logs\\web.log");
                }
                return 0;
            }
            if(args[0]!="--uninstall" || args.Length!=(silent?2:1))return 87;
            if(!silent && MessageBox.Show("卸载 "+Title+" 及其运行环境和模型？论文、历史和设置将保留在 webui\\data。",
                Title,MessageBoxButtons.YesNo,MessageBoxIcon.Question)!=DialogResult.Yes)return 1602;
            using(var guard=InstallLock(Edition)){
                try { Uninstall(); } finally { guard.ReleaseMutex(); }
            }
            return 0;
        }catch(Exception ex){
            if(!silent)MessageBox.Show(ex.Message,Title,MessageBoxButtons.OK,MessageBoxIcon.Error);
            return ex is Busy ? 1618 : 1;
        }
    }
}
