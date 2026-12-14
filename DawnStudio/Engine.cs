global using System;
global using System.Linq;
global using System.Collections.Generic;
global using System.Threading;
global using System.Threading.Tasks;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;
using System.Windows;

namespace DawnStudio;

public sealed class Look
{
    public string Hero {get;set;}="";
    public string Skin {get;set;}="";
    public string Prefix {get;set;}="";
    public string Db {get;set;}="";
    public string Portrait {get;set;}="";
    public int Id {get;set;}
    public int Parts {get;set;}
    public string Label => $"{Skin}   ·   {Prefix}";
}

public sealed class Reply
{
    public List<Look> Rows { get; set; } = [];
    public string Root { get; set; } = "";
    public Dictionary<string,int> Counts { get; set; } = [];
    public int Bones { get; set; }
    public int Meshes { get; set; }
    public int Packages { get; set; }
    public List<string> Warnings { get; set; } = [];
    public string DirectoryPath { get; set; } = "";
}

public sealed class Options
{
    public string Root { get; set; } = "";
    public string Output { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments),"破晓模型导出");
    public string Blender { get; set; } = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),"Blender Foundation","Blender 4.3","blender.exe");
    public string Prefix { get; set; } = "83_shizhidaji";
    public bool Full { get; set; } = true;
    public bool Whole { get; set; } = true;
    static readonly string Settings = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"DawnStudio","settings.json");
    public static Options Load()
    {
        try { return new JavaScriptSerializer().Deserialize<Options>(File.ReadAllText(Settings)) ?? new(); }
        catch { return new(); }
    }
    public void Save()
    {
        try
        {
            Directory.CreateDirectory(Path.GetDirectoryName(Settings)!);
            File.WriteAllText(Settings,new JavaScriptSerializer().Serialize(this));
        }
        catch (IOException) {}
        catch (UnauthorizedAccessException) {}
    }
}

public sealed class Engine : IDisposable
{
    private readonly string runtime = Path.Combine(Path.GetTempPath(),"PX"+Guid.NewGuid().ToString("N").Substring(0,16));
    private readonly JavaScriptSerializer json = new() {MaxJsonLength=16*1024*1024};
    private readonly Action<int,string> progress;
    private static void Cleanup(string path)
    {
        try { if (Directory.Exists(path)) Directory.Delete(path,true); }
        catch (IOException) {}
        catch (UnauthorizedAccessException) {}
    }
    public Engine(Action<int,string> progress) {this.progress=progress;}
    public void Dispose() => Cleanup(runtime);

    public static string Python(string blender)
    {
        if (!File.Exists(blender) || !Path.GetFileName(blender).Equals("blender.exe",StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("请先选择 Blender 4.3 的 blender.exe。");
        foreach (var dir in Directory.EnumerateDirectories(Path.GetDirectoryName(blender)!,"4.*").OrderByDescending(x=>x))
        {
            var python=Path.Combine(dir,"python","bin","python.exe");
            if (File.Exists(python) && File.Exists(Path.Combine(dir,"python","bin","python311.dll"))) return python;
        }
        throw new InvalidOperationException("缺少配套的 Python 3.11，请选择完整的 Blender 4.3 安装目录中的 blender.exe。");
    }
    private void Prepare()
    {
        if (Directory.Exists(runtime)) return;
        try
        {
            using var stream=Assembly.GetExecutingAssembly().GetManifestResourceStream("engine.zip")!;
            using var archive=new ZipArchive(stream,ZipArchiveMode.Read);
            archive.ExtractToDirectory(runtime);
        }
        catch { Cleanup(runtime); throw; }
    }
    private async Task Run(string executable,string job,string[] args,CancellationToken cancel)
    {
        cancel.ThrowIfCancellationRequested();
        var psi=new ProcessStartInfo(executable) {
            CreateNoWindow=true,UseShellExecute=false,WorkingDirectory=runtime,
            RedirectStandardOutput=true,RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8,StandardErrorEncoding=Encoding.UTF8
        };
        psi.Arguments=string.Join(" ",args.Select(arg=>"\""+arg+"\""));
        foreach (var key in new[]{"PYTHONHOME","PYTHONPATH","BLENDER_SYSTEM_SCRIPTS","BLENDER_USER_SCRIPTS"})
            psi.Environment.Remove(key);
        psi.Environment["BLENDER_USER_RESOURCES"]=Path.Combine(job,"blender");
        psi.Environment["BLENDER_USER_EXTENSIONS"]=Path.Combine(job,"blender","extensions");
        psi.Environment["BLENDER_USER_CONFIG"]=Path.Combine(job,"blender","config");
        psi.Environment["PYTHONUTF8"]="1";
        using var child=Process.Start(psi) ?? throw new Exception("启动导出进程失败。");
        using var registration=cancel.Register(()=>{try{child.Kill();}catch(InvalidOperationException){}catch(System.ComponentModel.Win32Exception){}});
        var err=child.StandardError.ReadToEndAsync();
        string? failure=null;
        var tail=new Queue<string>();
        while (await child.StandardOutput.ReadLineAsync() is string line)
        {
            var parts=line.Split(new[]{'|'},3);
            if (parts.Length==3 && parts[0]=="PX" && int.TryParse(parts[1],out int p)) progress(p,parts[2]);
            else if (line.StartsWith("PXERROR|")) failure=line.Substring(8);
            else if (!string.IsNullOrWhiteSpace(line)) {tail.Enqueue(line); if(tail.Count>10) tail.Dequeue();}
        }
        child.WaitForExit();
        string errors=await err;
        cancel.ThrowIfCancellationRequested();
        if(child.ExitCode!=0)
        {
            var details=(errors+"\n"+string.Join("\n",tail)).Trim();
            throw new Exception(failure ?? ("解析或写入失败\n"+details.Substring(Math.Max(0,details.Length-950))));
        }
    }

    public async Task<Reply> Execute(Options config,Look? selected,CancellationToken cancel)
    {
        var python=Python(config.Blender);
        if(!Directory.Exists(config.Root) && !File.Exists(config.Root))throw new DirectoryNotFoundException("找不到资源，请重新选择目录或 DB 文件。");
        Prepare();
        var parent=selected==null ? runtime : Path.GetFullPath(config.Output);
        var job=Path.Combine(parent,".Dawn-"+Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(job);
        try
        {
            var req=new {root=config.Root,prefix=selected?.Prefix,full=config.Full,whole=config.Whole};
            File.WriteAllText(Path.Combine(job,"request.json"),json.Serialize(req));
            await Run(python,job,["-I","-B","-X","utf8",Path.Combine(runtime,"export.py"),job],cancel);
            var result=json.Deserialize<Reply>(File.ReadAllText(Path.Combine(job,"response.json")))!;
            if (selected==null) return result;
            var output=Path.Combine(job,"result");
            if(result.Meshes>0)
            {
                await Run(config.Blender,job,["--background","--factory-startup","--disable-autoexec","--python-exit-code","1","--python",Path.Combine(runtime,"fbx.py"),"--",job],cancel);
                foreach (var group in result.Counts.Keys.Where(k=>k!="贴图"))
                    if(!File.Exists(Path.Combine(output,group+".fbx")))throw new Exception("未导出"+group+"文件。");
            }
            if(result.Counts.TryGetValue("贴图",out int images) && Directory.GetFiles(Path.Combine(output,"贴图"),"*.png").Length!=images)
                throw new Exception("贴图数量与资源清单不一致。");
            cancel.ThrowIfCancellationRequested();
            string stem=selected.Id==-1 ? selected.Prefix : selected.Hero+"_"+selected.Skin.Replace(" · ","_")+"_"+selected.Prefix;
            var target=Path.Combine(parent,stem);
            for (int i=2;Directory.Exists(target)||File.Exists(target);i++)target=Path.Combine(parent,stem+"_"+i);
            Directory.Move(output,target);
            result.DirectoryPath=target;
            return result;
        }
        finally {Cleanup(job);}
    }
}

public static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        if(args.Length is 4 or 5 && args[0]=="--export")
        {
            Console.SetOut(new StreamWriter(Console.OpenStandardOutput(),new UTF8Encoding(false)){AutoFlush=true});
            Console.SetError(new StreamWriter(Console.OpenStandardError(),new UTF8Encoding(false)){AutoFlush=true});
            var options=Options.Load();
            options.Root=args[1];
            options.Output=args[3];
            if(args.Length==5)options.Blender=args[4];
            options.Full=options.Whole=true;
            using var machine=new Engine((p,s)=>Console.WriteLine($"{p}%  {s}"));
            try
            {
                var catalog=machine.Execute(options,null,CancellationToken.None).GetAwaiter().GetResult();
                var choice=catalog.Rows.Single(s=>s.Prefix==args[2]);
                var result=machine.Execute(options,choice,CancellationToken.None).GetAwaiter().GetResult();
                Console.WriteLine(new JavaScriptSerializer().Serialize(result));
                return 0;
            }
            catch(Exception e){Console.Error.WriteLine(e);return 1;}
        }
        var app=new Application();
        return app.Run(new MainWindow());
    }
}
