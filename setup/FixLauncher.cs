using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Reflection;
using System.Security.Cryptography;
using System.Windows.Forms;
using System.Collections.Generic;

[assembly: AssemblyTitle("PaperMT 启动修复")]
[assembly: AssemblyDescription("PaperMT 1.0.0 launch repair")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyInformationalVersion("1.0.0-Beta")]

static class FixLauncher {
    const string Old = "e58192bf73a2cc4afdaa87ad997357925ceed84067a240b36eb9ccd72c243669";
    static readonly string[] Editions={"CPU","Hybrid","Vulkan","CUDA"};
    static string Digest(byte[] data){
        using(var hash=SHA256.Create())
            return BitConverter.ToString(hash.ComputeHash(data)).Replace("-","").ToLowerInvariant();
    }
    static byte[] ReadLauncher(){
        using(var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("PaperMT.cmd"))
        using(var copy=new MemoryStream()){
            stream.CopyTo(copy);
            return copy.ToArray();
        }
    }
    static string Repair(string dir){
        dir=Path.GetFullPath(dir);
        string marker=Path.Combine(dir,".papermt-edition");
        if(!File.Exists(marker) || !Editions.Contains(File.ReadAllText(marker).Trim()) ||
            !File.Exists(Path.Combine(dir,@"webui\launch.py")))
            throw new InvalidDataException("请选择含 PaperMT.cmd 的 PaperMT 安装目录。");
        string cmd=Path.Combine(dir,"PaperMT.cmd");
        if(!File.Exists(cmd) || (File.GetAttributes(cmd)&FileAttributes.ReparsePoint)!=0 ||
           new FileInfo(cmd).Length>16384)throw new IOException("找不到原版 PaperMT.cmd 或文件类型异常，未改动。");
        byte[] data=File.ReadAllBytes(cmd),fix=ReadLauncher();
        if(data.SequenceEqual(fix))return "已是修复版";
        if(Digest(data)!=Old)throw new IOException("启动文件与 v1.0.0 原版不一致，已跳过，保留现有文件。");
        string tmp=Path.Combine(dir,".papermt-fix-"+Guid.NewGuid().ToString("N")+".tmp");
        try {
            using(var f=new FileStream(tmp,FileMode.CreateNew,FileAccess.Write,FileShare.None)){
                f.Write(fix,0,fix.Length);f.Flush(true);
            }
            if(!File.ReadAllBytes(cmd).SequenceEqual(data))throw new IOException("启动文件已变化，请重试。");
            File.Replace(tmp,cmd,null);
        } finally {
            if(File.Exists(tmp))File.Delete(tmp);
        }
        return "启动文件已修复";
    }
    static void AddFolder(List<string> paths,string dir){
        if(String.IsNullOrWhiteSpace(dir) || dir.StartsWith(@"\\") ||
           !Path.IsPathRooted(dir) || !File.Exists(Path.Combine(dir,".papermt-edition")))return;
        dir=Path.GetFullPath(dir);
        if(!paths.Contains(dir,StringComparer.OrdinalIgnoreCase))paths.Add(dir);
    }
    [STAThread]
    static int Main(string[] args){
        if(args.Length==2 && args[0]=="--repair"){
            try{Repair(args[1]);return 0;}catch{return 1;}
        }
        Application.EnableVisualStyles();
        string title="PaperMT · 启动修复";
        List<string> paths=new List<string>();
        foreach(string ed in Editions){
            AddFolder(paths,Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"PaperMT",ed));
            try{
                string link=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"PaperMT "+ed+".lnk");
                if(File.Exists(link)){
                    dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
                    string file=shell.CreateShortcut(link).TargetPath;
                    if(!String.IsNullOrEmpty(file) && Path.GetFileName(file).Equals("PaperMT.cmd",StringComparison.OrdinalIgnoreCase))
                        AddFolder(paths,Path.GetDirectoryName(file));
                }
            }catch{}
        }
        AddFolder(paths,AppDomain.CurrentDomain.BaseDirectory);
        if(paths.Count>0){
            var answer=MessageBox.Show("只更新 v1.0.0 的 PaperMT.cmd，保留模型、设置和历史记录。\n\n"+
                String.Join("\n",paths)+"\n\n点“是”修复以上位置，点“否”手动选择其他位置。",title,
                MessageBoxButtons.YesNoCancel,MessageBoxIcon.Question);
            if(answer==DialogResult.Cancel)return 0;
            if(answer==DialogResult.No)paths.Clear();
        }
        if(paths.Count==0){
            using(var panel=new FolderBrowserDialog()){
                panel.Description="选择含 PaperMT.cmd 的安装目录（例如 PaperMT 下的 Hybrid 文件夹）";
                panel.ShowNewFolderButton=false;
                if(panel.ShowDialog()!=DialogResult.OK)return 0;
                paths.Add(panel.SelectedPath);
            }
        }
        bool failed=false;
        var info=new StringBuilder();
        foreach(string dir in paths){
            info.AppendLine(dir);
            try{info.AppendLine(Repair(dir));}
            catch(Exception e){failed=true;info.AppendLine(e.Message);}
        }
        info.AppendLine("\n修复完成的版本可以直接双击桌面快捷方式启动。");
        MessageBox.Show(info.ToString(),title,MessageBoxButtons.OK,failed?MessageBoxIcon.Warning:MessageBoxIcon.Information);
        return failed?1:0;
    }
}
