using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("PaperMT @NAME@")]
[assembly: AssemblyDescription("PaperMT Windows x64 installer")]
[assembly: AssemblyProduct("PaperMT")]
[assembly: AssemblyVersion("1.0.0.2")]
[assembly: AssemblyInformationalVersion("1.0.0-Beta.2")]

// Each download, uv run and quantizer belongs to this installation alone.
// Closing the job also stops grandchildren blocked on network or file IO.
sealed class InstallJob : IDisposable {
    [StructLayout(LayoutKind.Sequential)]
    struct Limits {
        public long processTime, jobTime;
        public uint flags;
        public UIntPtr workingMin, workingMax;
        public uint active;
        public UIntPtr affinity;
        public uint priority, schedule;
        public ulong readOps, writeOps, otherOps, readBytes, writeBytes, otherBytes;
        public UIntPtr processLimit, jobLimit, peakProcess, peakJob;
    }
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern IntPtr CreateJobObject(IntPtr attrs, string name);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool SetInformationJobObject(IntPtr job, int kind, ref Limits info, uint size);
    [DllImport("kernel32.dll",SetLastError=true)]
    static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll")]
    static extern bool CloseHandle(IntPtr job);
    IntPtr handle;
    public InstallJob() {
        handle=CreateJobObject(IntPtr.Zero,null);
        var bounds=new Limits{flags=0x2000}; // JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if(handle==IntPtr.Zero || !SetInformationJobObject(handle,9,ref bounds,(uint)Marshal.SizeOf(typeof(Limits)))) {
            Dispose();
            throw new InvalidOperationException("无法创建安装任务。请检查系统权限后重试。");
        }
    }
    public void Add(Process child) {
        if(!AssignProcessToJobObject(handle,child.Handle) && !child.HasExited){
            try{child.Kill();}catch(InvalidOperationException){}
            throw new InvalidOperationException("无法管理安装任务。请检查系统权限后重试。");
        }
    }
    public void Dispose(){
        if(handle!=IntPtr.Zero){CloseHandle(handle);handle=IntPtr.Zero;}
    }
}

class Installer : Form {
    const string Edition = "@NAME@";
    const string Desc = "@DESC@";
    const string Space = "@SPACE@";
    static readonly Color Ink = Color.FromArgb(24,44,76), Blue = Color.FromArgb(39,88,210);
    static readonly Encoding Utf8 = new UTF8Encoding(false);
    static string DefaultPath = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"PaperMT",Edition);
    TextBox location = new TextBox();
    Label status = new Label();
    Button choose = new Button(), start = new Button(), stop = new Button(), license = new Button();
    ComboBox source = new ComboBox();
    CheckBox shortcut = new CheckBox(), open = new CheckBox();
    ProgressBar progress = new ProgressBar();
    bool active;
    volatile bool cancelled;
    string provider;
    string pending;

    void checkStop(){
        if(cancelled)throw new OperationCanceledException();
    }
    void requestStop(){
        if(!active || cancelled)return;
        cancelled=true;stop.Enabled=false;
        status.Text="正在停止本次安装，请稍候…";
    }
    void showLicense(){
        using(Stream raw=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        using(ZipArchive z=new ZipArchive(raw,ZipArchiveMode.Read))
        using(var reader=new StreamReader(z.GetEntry("LICENSE").Open(),Utf8))
        using(var viewer=new Form())
        using(var text=new TextBox()){
            viewer.Text="PaperMT · Apache License 2.0";
            viewer.StartPosition=FormStartPosition.CenterParent;
            viewer.Size=new Size(780,540);
            viewer.MinimumSize=new Size(420,300);
            viewer.ShowInTaskbar=false;
            viewer.Icon=Icon;
            text.Multiline=true;
            text.ReadOnly=true;
            text.BackColor=SystemColors.Window;
            text.WordWrap=true;
            text.ScrollBars=ScrollBars.Vertical;
            text.Dock=DockStyle.Fill;
            text.Text=reader.ReadToEnd().Replace("\r\n","\n").Replace("\n",Environment.NewLine);
            text.Select(0,0);
            viewer.Controls.Add(text);
            viewer.ShowDialog(this);
        }
    }

    Label line(string title, int y, float size, bool bold=false) {
        Label l = new Label { Text=title, AutoSize=false, ForeColor=Ink,
            Font=new Font("Microsoft YaHei UI",size,bold?FontStyle.Bold:FontStyle.Regular),
            Location=new Point(28,y), Size=new Size(534,40) };
        Controls.Add(l); return l;
    }
    readonly string engineRoot;
    internal Installer(string engineRoot=null) {
        this.engineRoot=engineRoot;
        Text="安装 PaperMT "+Edition; Icon=Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        Font=new Font("Microsoft YaHei UI",9.5f); BackColor=Color.White;
        StartPosition=FormStartPosition.CenterScreen; FormBorderStyle=FormBorderStyle.FixedSingle;
        MaximizeBox=false; AutoScaleMode=AutoScaleMode.None;
        ClientSize=new Size(590,526);
        line("PaperMT   /   "+Edition,22,19,true).ForeColor=Blue;
        line(Desc,75,10).Height=48;
        line("安装位置",129,10,true).Height=24;
        location.Text=PaperMT.InstalledPath() ?? DefaultPath; location.SetBounds(30,158,434,29);
        choose.Text="浏览…"; choose.SetBounds(472,156,86,31);
        choose.Click+=(a,b)=>{ using (var panel=new FolderBrowserDialog()) {
            panel.Description="选择安装目录的上一级文件夹";
            if(panel.ShowDialog()==DialogResult.OK)location.Text=Path.Combine(panel.SelectedPath,"PaperMT",Edition);
        }};
        Controls.AddRange(new Control[]{location,choose});
        bool standalone=Edition.Equals("Workbench");
        line(standalone?"自备引擎和模型，请在「设置 → 本地引擎」中配置。":"模型下载源",205,10,true).Height=26;
        source.DropDownStyle=ComboBoxStyle.DropDownList;
        source.Items.AddRange(new object[]{"自动（优先 ModelScope，失败后换源）","仅 ModelScope（魔搭）","仅 Hugging Face"});
        source.SelectedIndex=0;source.SetBounds(150,201,408,30);Controls.Add(source);source.BringToFront();
        source.Visible=!standalone;
        line((standalone?"首次安装需联网下载 Python 和文档组件。":"首次安装需联网，另需访问 GitHub、PyPI 和飞桨。")+"请预留 "+Space+" 空间。",243,9).Height=29;
        shortcut.Text="创建桌面快捷方式"; open.Text="安装完成后打开工作台";
        shortcut.SetBounds(30,280,180,28);open.SetBounds(222,280,234,28);
        shortcut.Checked=open.Checked=true;
        progress.SetBounds(30,331,528,9);
        status=line("只安装 "+Edition+" 版。停止后可在原位置继续，已下载的模型会优先复用。",357,9);
        status.Size=new Size(528,70);
        start.Text="开始安装";start.SetBounds(414,451,144,42);start.FlatStyle=FlatStyle.Flat;
        start.BackColor=Blue;start.ForeColor=Color.White;start.FlatAppearance.BorderSize=0;
        Controls.AddRange(new Control[]{shortcut,open,progress,start});
        line("v1.0.0-Beta.2",462,9).Width=112;
        license.Text="开源许可";license.SetBounds(140,453,100,38);
        license.Click+=(a,b)=>showLicense();Controls.Add(license);
        stop.Text="停止安装";stop.SetBounds(276,451,125,42);stop.Enabled=false;
        stop.Click+=(a,b)=>requestStop();Controls.Add(stop);
        start.Click+=(a,b)=>begin();
        FormClosing+=(a,b)=>{ if(active){b.Cancel=true;requestStop();}};
        if(engineRoot!=null) {
            Text="配置 PaperMT "+Edition+" 引擎和模型";
            location.Text=engineRoot;
            location.ReadOnly=true;
            choose.Visible=false;
            shortcut.Checked=false;
            start.Text="下载并配置";
        }
    }

    internal static void unpack(string root, Action check=null, bool preserveEngines=false) {
        root=Path.GetFullPath(root).TrimEnd('\\');
        Directory.CreateDirectory(root);
        string marker=Path.Combine(root,".papermt-edition");
        if(Directory.EnumerateFileSystemEntries(root).Any() && (!File.Exists(marker) || File.ReadAllText(marker)!=Edition))
            throw new Exception("此文件夹已有其他文件，请选择空目录。不会覆盖其他版本或旧工作台。");
        if(check==null && (File.Exists(Path.Combine(root,@"setup\ready.txt")) ||
                           File.Exists(Path.Combine(root,@"setup\app-ready.txt"))))
            throw new Exception("解包测试请使用空文件夹。");
        File.WriteAllText(marker,Edition,Utf8);
        string ready=Path.Combine(root,@"setup\ready.txt");
        if(!preserveEngines && check!=null && File.Exists(ready))File.Delete(ready);
        using(Stream raw=Assembly.GetExecutingAssembly().GetManifestResourceStream("app.zip"))
        using(ZipArchive z=new ZipArchive(raw,ZipArchiveMode.Read)){
            foreach(var f in z.Entries){
                if(check!=null)check();
                string dest=Path.GetFullPath(Path.Combine(root,f.FullName));
                if(!dest.StartsWith(root+"\\",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException();
                Directory.CreateDirectory(Path.GetDirectoryName(dest));
                using(var src=f.Open())using(var dst=File.Create(dest))src.CopyTo(dst);
            }
        }
    }
    void progressLine(string root,string exe,string args,Action<int,string> report) {
        checkStop();
        ProcessStartInfo si=new ProcessStartInfo(Path.Combine(root,exe),args);
        si.WorkingDirectory=root;si.UseShellExecute=false;si.CreateNoWindow=true;
        si.RedirectStandardOutput=si.RedirectStandardError=true;
        si.StandardOutputEncoding=si.StandardErrorEncoding=Utf8;
        si.EnvironmentVariables["UV_PYTHON_INSTALL_DIR"]=Path.Combine(root,"python");
        si.EnvironmentVariables["UV_NO_PROGRESS"]="1";
        si.EnvironmentVariables["UV_NO_CONFIG"]="1";
        si.EnvironmentVariables["UV_HTTP_TIMEOUT"]="120";
        si.EnvironmentVariables["UV_HTTP_RETRIES"]="4";
        si.EnvironmentVariables["PYTHONUTF8"]="1";
        si.EnvironmentVariables["PAPERMT_MODEL_SOURCE"]=provider;
        si.EnvironmentVariables.Remove("VIRTUAL_ENV");
        string why=null;
        var err=new StringBuilder();
        using (var p=new Process())
        using (var job=new InstallJob()){
            p.StartInfo=si;
            p.OutputDataReceived+=(o,e)=>{
                if(e.Data==null)return;
                string[] v=e.Data.Split(new char[]{'|'},2);int n;
                if(v.Length==2&&int.TryParse(v[0],out n))report(n,v[1]);
                else if(v.Length==2&&v[0]=="ERROR")why=v[1];
            };
            p.ErrorDataReceived+=(o,e)=>{if(e.Data!=null)err.AppendLine(e.Data);};
            p.Start();job.Add(p);p.BeginOutputReadLine();p.BeginErrorReadLine();
            while(!p.WaitForExit(100)){
                if(cancelled){
                    job.Dispose();
                    p.WaitForExit();
                    break;
                }
            }
            p.WaitForExit();
            if(err.Length>0)File.AppendAllText(Path.Combine(root,"install.log"),err.ToString(),Utf8);
            checkStop();
            if(p.ExitCode!=0)throw new Exception(why??"运行环境未安装完成，请查看安装目录中的 install.log，检查网络后重试。");
        }
    }
    void install(string root,Action<int,string> report) {
        if(root.Length>105)throw new Exception("请使用较短的安装路径，以免超过 Windows 路径限制。");
        PaperMT.CheckStopped(root);
        checkStop();
        if(engineRoot==null){
            report(1,"正在释放 "+Edition+" 版工作台");unpack(root,checkStop);
        }else if(!String.Equals(root,engineRoot,StringComparison.OrdinalIgnoreCase) ||
                 !String.Equals(root,PaperMT.InstalledPath(),StringComparison.OrdinalIgnoreCase) ||
                 File.ReadAllText(Path.Combine(root,@"setup\app-ready.txt")).Trim()!=Edition){
            throw new InvalidDataException("工作台安装位置或版本不匹配。");
        }
        report(3,"下载独立的 Python 3.13 环境");
        progressLine(root,@"tools\uv.exe","python install 3.13.9 --no-bin --no-config",report);
        report(10,"建立专用运行环境");
        progressLine(root,@"tools\uv.exe","venv --managed-python --python 3.13.9 --no-config --allow-existing .venv",report);
        progressLine(root,@".venv\Scripts\python.exe",@"-I -B -u -X utf8 setup\install.py",report);
        checkStop();
    }
    static void makeLink(string root){
        dynamic shell=Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        string link=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory),"PaperMT "+Edition+".lnk");
        dynamic sc=shell.CreateShortcut(link);
        sc.TargetPath=Path.Combine(root,"PaperMT.exe");sc.WorkingDirectory=root;
        sc.IconLocation=Path.Combine(root,@"webui\static\mark.ico");sc.Save();
    }
    void update(int n,string msg) {
        BeginInvoke(new Action(()=>{if(active&&!cancelled){progress.Value=Math.Max(0,Math.Min(n,100));status.Text=msg;}}));
    }
    void finishStopped(string why){
        bool stopped=cancelled;
        stop.Enabled=active=false;
        start.Enabled=location.Enabled=choose.Enabled=shortcut.Enabled=open.Enabled=source.Enabled=true;
        start.Text=stopped?"继续安装":"重试";
        status.Text=stopped?"安装已停止。已保留下载进度和文档，可在原位置继续安装，或关闭窗口。":why;
    }
    // Share the installation checks and mutex between WinForms and WinGet.
    void installEdition(string root,Action<int,string> report) {
        using(var guard=PaperMT.InstallLock(Edition)){
            string existing=PaperMT.InstalledPath();
            if(existing!=null && !String.Equals(existing,root,StringComparison.OrdinalIgnoreCase))
                throw new InvalidOperationException("此版本已安装在 "+existing+"。请在原目录更新，或卸载后更换目录。");
            try{
                install(root,report);
                checkStop();
                PaperMT.Register(root);
            }finally{
                guard.ReleaseMutex();
            }
        }
    }

    internal static int unattended(string engineRoot=null) {
        string root=DefaultPath;
        string phase="检查安装位置";
        try{
            root=PaperMT.InstalledPath() ?? root;
            using(var ui=new Installer(engineRoot)){
                ui.provider="auto";
                ui.installEdition(root,(n,msg)=>{phase=msg;});
            }
            return 0;
        }catch(Exception ex){
            try{
                if(Directory.Exists(root) && File.ReadAllText(Path.Combine(root,".papermt-edition"))==Edition)
                    File.AppendAllText(Path.Combine(root,"install.log"),
                        DateTime.Now.ToString("s")+" "+phase+" "+ex.Message+Environment.NewLine,Utf8);
            }catch(IOException){}catch(UnauthorizedAccessException){}
            return ex is PaperMT.Busy ? 1618 : 1;
        }
    }

    void begin(){
        if(active)return;
        if(pending!=null){Close();return;}
        string root;
        try{root=Path.GetFullPath(location.Text.Trim());}
        catch{status.Text="安装位置无效。";return;}
        provider=new[]{"auto","modelscope","huggingface"}[source.SelectedIndex];
        cancelled=false;active=stop.Enabled=true;progress.Value=0;
        source.Enabled=choose.Enabled=start.Enabled=location.Enabled=shortcut.Enabled=open.Enabled=false;
        start.Text="正在安装";
        var t=new Thread(()=>{
            try{
                installEdition(root,update);
                BeginInvoke(new Action(()=>{
                    if(cancelled){finishStopped("");return;}
                    stop.Enabled=active=false;start.Enabled=true;start.Text="完成";pending=root;
                    progress.Value=100;status.Text="安装完成。工作台保存在 "+root;
                    try{if(shortcut.Checked)makeLink(root);}
                    catch{status.Text="安装完成，快捷方式创建失败。可双击安装目录中的 PaperMT.cmd。";}
                    if(open.Checked)try{Process.Start(new ProcessStartInfo(Path.Combine(root,"PaperMT.cmd")){UseShellExecute=true,WorkingDirectory=root});}
                    catch{status.Text="安装完成，请双击安装目录中的 PaperMT.cmd。";}
                }));
            }catch(Exception e){
                string why=e.Message;
                BeginInvoke(new Action(()=>finishStopped(why)));
            }
        });
        t.IsBackground=true;t.Start();
    }
    [STAThread]
    static int Main(string[] args){
        if(args.Length==2&&args[0]=="--extract"){
            try{unpack(args[1]);return 0;}catch{return 1;}
        }
        Application.EnableVisualStyles();Application.SetCompatibleTextRenderingDefault(false);
        if(args.Length==1 && (args[0]=="--silent" || args[0]=="--silent-with-progress"))
            return unattended();
        if(args.Length!=0)return 87;
        try{Application.Run(new Installer());return 0;}
        catch(Exception e){MessageBox.Show(e.Message,"PaperMT");return 1;}
    }
}
