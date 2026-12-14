using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

namespace DawnStudio;

public partial class MainWindow : Window
{
    readonly Options settings=Options.Load();
    readonly Engine machine;
    readonly Dictionary<string,BitmapImage> thumbnails=[];
    List<Look> rows=[];
    CancellationTokenSource? active;
    bool pendingClose;
    string lastOutput="";
    class Group(string name,List<Look> items,ImageSource? icon)
    {
        public string Name { get; }=name;
        public List<Look> Items { get; }=items;
        public ImageSource? Icon { get; }=icon;
        public string Initial => Icon==null?Name.Substring(0,1):"";
        public string Number => Items.Count+" 款";
    }

    public MainWindow()
    {
        InitializeComponent();
        Width=Math.Min(Width,SystemParameters.WorkArea.Width-18);
        Height=Math.Min(Height,SystemParameters.WorkArea.Height-20);
        machine=new((n,s)=>Dispatcher.InvokeAsync(()=>{if(active!=null)SetStatus(n,s);}));
        Loaded+=async (_,_)=>{
            Full.IsChecked=settings.Full;
            Only.IsChecked=!settings.Full;
            Whole.IsChecked=settings.Whole;
            Paths();
            await Refresh();
        };
        Closing+=ClosingWindow;
        Closed+=(_,_)=>machine.Dispose();
    }

    void ClosingWindow(object? sender,CancelEventArgs e)
    {
        if(active!=null)
        {
            pendingClose=true;
            e.Cancel=true;
            active.Cancel();
        }
        else Save();
    }

    void Save()
    {
        settings.Full=Full.IsChecked==true;
        settings.Whole=Whole.IsChecked==true;
        if(Skins.SelectedItem is Look s)settings.Prefix=s.Prefix;
        settings.Save();
    }
    void Paths()
    {
        RootPath.Text=string.IsNullOrEmpty(settings.Root)?"请选择游戏资源目录或 DB 文件":settings.Root;
        RootPath.ToolTip=RootPath.Text;
        OutputPath.Text=settings.Output;
        OutputPath.ToolTip=OutputPath.Text;
        BlenderPath.Text=File.Exists(settings.Blender)?settings.Blender:"请选择 Blender 4.3 的 blender.exe";
        BlenderPath.ToolTip=BlenderPath.Text;
    }
    void SetStatus(int value,string message,bool error=false)
    {
        Status.Text=message;
        Status.ToolTip=message;
        Status.Foreground=error?Brushes.Firebrick:Brushes.DarkSlateGray;
        Progress.Value=value;
    }
    BitmapImage? Picture(string path)
    {
        if(!File.Exists(path))return null;
        if(thumbnails.TryGetValue(path,out var hit))return hit;
        try
        {
            var image=new BitmapImage();
            image.BeginInit();
            image.CacheOption=BitmapCacheOption.OnLoad;
            image.DecodePixelWidth=480;
            image.UriSource=new Uri(path);
            image.EndInit();
            image.Freeze();
            return thumbnails[path]=image;
        }
        catch {return null;}
    }
    void Filter()
    {
        string query=Search.Text.Trim();
        Prompt.Visibility=query.Length==0?Visibility.Visible:Visibility.Collapsed;
        var preferred=(Skins.SelectedItem as Look)?.Prefix??settings.Prefix;
        var matches=rows.Where(r=>($"{r.Hero} {r.Skin} {r.Prefix} {r.Db}").IndexOf(query,StringComparison.OrdinalIgnoreCase)>=0);
        var groups=matches.GroupBy(x=>x.Hero).Select(g=>new Group(g.Key,g.ToList(),Picture(g.First().Portrait))).ToList();
        Library.Text=File.Exists(settings.Root)?"资源包":"英雄库";
        Count.Text=File.Exists(settings.Root)?$"{groups.Sum(g=>g.Items.Count)} 项":$"{groups.Count} 位 · {groups.Sum(g=>g.Items.Count)} 款";
        Heroes.ItemsSource=groups;
        Empty.Visibility=groups.Count==0?Visibility.Visible:Visibility.Collapsed;
        var group=groups.FirstOrDefault(g=>g.Items.Any(r=>r.Prefix==preferred))??groups.FirstOrDefault();
        Heroes.SelectedItem=group;
        if(group!=null)
        {
            Heroes.ScrollIntoView(group);
            Skins.SelectedItem=group.Items.FirstOrDefault(r=>r.Prefix==preferred)??group.Items[0];
        }
        else Skins.ItemsSource=null;
    }
    void SearchChanged(object sender,TextChangedEventArgs e){if(IsLoaded)Filter();}
    void HeroChanged(object sender,SelectionChangedEventArgs e)
    {
        Skins.ItemsSource=(Heroes.SelectedItem as Group)?.Items;
        if(Skins.Items.Count>0)Skins.SelectedIndex=0;
    }
    void SkinChanged(object sender,SelectionChangedEventArgs e)
    {
        var row=Skins.SelectedItem as Look;
        HeroTitle.Text=row?.Hero??"选择英雄";
        SkinTitle.Text=row?.Skin??"";
        Portrait.Source=row==null?null:Picture(row.Portrait);
        Portrait.ToolTip=row==null?null:"资源库中的英雄图，仅供识别";
        Package.Text=row==null?"":row.Id==-1?$"索引文件   {row.Db}.db":$"资源包  {row.Db}    /    英雄编号  {row.Id}";
        Only.IsEnabled=row?.Id!=-1;
        if(row?.Id==-1)
        {
            Full.IsChecked=true;
            Whole.IsChecked=true;
        }
        Export.IsEnabled=active!=null||row!=null;
        if(row!=null && active==null)SetStatus(0,$"已选择 {row.Hero} · {row.Skin}");
        ScopeChanged(sender,e);
    }
    void ScopeChanged(object sender,RoutedEventArgs e)
    {
        if(Whole==null)return;
        var page=Full.IsChecked==true;
        Whole.IsEnabled=page;
        ScopeText.Text=page?"导出合并 FBX、分类 FBX 和 PNG，保留特效原始网格。":"导出展示角色及其贴图，保留可读取的骨骼和权重。";
        var current=Skins.SelectedItem as Look;
        if(current?.Id==-1)
        {
            Whole.IsEnabled=false;
            ScopeText.Text="读取同目录的全部配套分片，保留模型的原始坐标。";
            ShareHint.Text="如需其他包里的关联贴图，可切换到完整资源目录。";
            ShareHint.ToolTip=ShareHint.Text;
            return;
        }
        var n=rows.Count(x=>x.Db==current?.Db);
        ShareHint.Text=!page?"仅角色模式会跳过场景和特效。":n>1?$"这个包有 {n} 款造型。勾选后会一并导出同包资源。":"取消勾选可缩小到按名称匹配的关联资源。";
        if(current?.Prefix is "26_zhugeliang" or "11_lixin")
            ShareHint.Text="该造型存在缺失的骨骼层级，导出时会按绑定矩阵补建。";
        ShareHint.ToolTip=ShareHint.Text;
    }
    async Task Work(Look? selected)
    {
        if(active!=null)return;
        var token=active=new CancellationTokenSource();
        Header.IsEnabled=Controls.IsEnabled=false;
        Export.Content="取消";
        Export.IsEnabled=true;
        SetStatus(1,selected==null?"正在扫描资源库…":"正在准备导出…");
        try
        {
            var result=await Task.Run(()=>machine.Execute(settings,selected,token.Token));
            if(selected==null)
            {
                rows=result.Rows;
                settings.Root=result.Root;
                Paths();
                Filter();
                string summary=File.Exists(settings.Root)?$"已打开 {Path.GetFileName(settings.Root)}，可直接导出整包":$"已识别 {rows.Count} 款造型";
                SetStatus(0,summary+(result.Warnings.Count>0?$"，{result.Warnings.Count} 个索引读取异常":""));
                if(result.Warnings.Count>0)Status.ToolTip=string.Join("\n",result.Warnings.Take(8));
            }
            else
            {
                lastOutput=result.DirectoryPath;
                Open.ToolTip=lastOutput;
                result.Counts.TryGetValue("贴图",out int images);
                int meshes=result.Counts.Values.Sum()-images;
                var text=$"{selected.Hero} · 已导出 {meshes} 个网格、{result.Bones} 根角色骨骼、{images} 张贴图";
                if(result.Warnings.Count>0)text+=$" · {result.Warnings.Count} 条提示";
                SetStatus(100,text,result.Warnings.Count>0);
                if(result.Warnings.Count>0)
                    MessageBox.Show(this,string.Join("\n",result.Warnings.Take(4))+"\n\n详见导出目录中的「导出提示.txt」。","部分资源需要检查",MessageBoxButton.OK,MessageBoxImage.Warning);
            }
            Save();
        }
        catch(OperationCanceledException){SetStatus(0,"已取消");}
        catch(Exception ex)
        {
            SetStatus(0,ex.Message,true);
            if(!pendingClose)MessageBox.Show(this,ex.Message,"破晓模型工坊",MessageBoxButton.OK,MessageBoxImage.Warning);
        }
        finally
        {
            token.Dispose();
            active=null;
            Header.IsEnabled=Controls.IsEnabled=true;
            Export.Content="一键导出 FBX";
            Export.IsEnabled=Skins.SelectedItem!=null;
            if(pendingClose)Close();
        }
    }
    async Task Refresh(string? preferred=null)
    {
        Save();
        if(preferred!=null)settings.Prefix=preferred;
        rows.Clear();
        thumbnails.Clear();
        Search.Text="";
        Filter();
        if(!File.Exists(settings.Blender) || string.IsNullOrWhiteSpace(settings.Root))
        {
            SetStatus(0,!File.Exists(settings.Blender)?"请先选择 Blender 4.3，再选择资源目录或 DB 文件。":"请选择资源目录或打开 DB 文件。");
            return;
        }
        await Work(null);
    }
    async void RefreshClick(object sender,RoutedEventArgs e)=>await Refresh();
    async void BrowseDb(object sender,RoutedEventArgs e)
    {
        var dlg=new OpenFileDialog{Title="选择星之破晓 DB 索引或数据分片",Filter="星之破晓资源包 (*.db)|*.db",CheckFileExists=true};
        dlg.InitialDirectory=Directory.Exists(settings.Root)?settings.Root:Path.GetDirectoryName(settings.Root);
        if(dlg.ShowDialog(this)!=true)return;
        settings.Root=dlg.FileName;
        Paths();
        await Refresh("");
    }
    async void ExportClick(object sender,RoutedEventArgs e)
    {
        if(active!=null){active.Cancel();return;}
        if(Skins.SelectedItem is not Look row)return;
        Save();
        await Work(row);
    }
    private string? Pick(string title,string current)
    {
        using var dlg=new System.Windows.Forms.FolderBrowserDialog{Description=title};
        if(Directory.Exists(current))dlg.SelectedPath=current;
        return dlg.ShowDialog()==System.Windows.Forms.DialogResult.OK?dlg.SelectedPath:null;
    }
    async void BrowseRoot(object sender,RoutedEventArgs e)
    {
        if(Pick("选择完整资源包或 QtsVFSCache",File.Exists(settings.Root)?Path.GetDirectoryName(settings.Root):settings.Root) is string directory)
        {
            settings.Root=directory;
            Paths();
            await Refresh();
        }
    }
    void BrowseOutput(object sender,RoutedEventArgs e)
    {
        if(Pick("选择 FBX 保存位置",settings.Output) is string directory)
        {
            settings.Output=directory;
            lastOutput="";
            Open.ToolTip=directory;
            Paths();
            Save();
        }
    }
    async void BrowseBlender(object sender,RoutedEventArgs e)
    {
        var file=new OpenFileDialog{Title="选择 Blender 4.3",Filter="Blender|blender.exe"};
        if(file.ShowDialog(this)!=true)return;
        try {Engine.Python(file.FileName);}
        catch(Exception ex){MessageBox.Show(this,ex.Message);return;}
        settings.Blender=file.FileName;
        Paths();
        await Refresh();
    }
    void OpenClick(object sender,RoutedEventArgs e)
    {
        var path=Directory.Exists(lastOutput)?lastOutput:settings.Output;
        if(!Directory.Exists(path)){SetStatus(0,"请先选择有效的保存目录",true);return;}
        Process.Start(new ProcessStartInfo {FileName=path,UseShellExecute=true});
    }
}
