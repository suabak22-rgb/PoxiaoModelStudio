$ErrorActionPreference='Stop'
$root=Split-Path $PSScriptRoot
$build=Join-Path $root DawnBuild
[void][IO.Directory]::CreateDirectory($build)
Add-Type -AssemblyName System.Drawing
$iconPath=Join-Path $build Dawn.ico
if (!(Test-Path -LiteralPath $iconPath)) {
    $bmp=[Drawing.Bitmap]::new(128,128)
    $g=[Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode=[Drawing.Drawing2D.SmoothingMode]::AntiAlias
    $g.FillEllipse([Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(20,30,51)),1,1,126,126)
    function Add-IconShape([string]$color,[int[]]$xy) {
        $brush=[Drawing.SolidBrush]::new([Drawing.ColorTranslator]::FromHtml($color))
        $points=for($i=0;$i -lt $xy.Count;$i+=2) { [Drawing.Point]::new($xy[$i],$xy[$i+1]) }
        $g.FillPolygon($brush,[Drawing.Point[]]$points)
        $brush.Dispose()
    }
    Add-IconShape '#62E4CC' @(17,73,60,21,80,48,61,44,40,73)
    Add-IconShape '#9C95FA' @(44,86,86,44,112,81,88,68,60,100)
    Add-IconShape '#FFFFFF' @(36,81,63,53,73,56,48,81)
    $g.Dispose()
    $i=[Drawing.Icon]::FromHandle($bmp.GetHicon())
    $handle=[IO.File]::Create($iconPath)
    try {$i.Save($handle)} finally {$handle.Dispose();$i.Dispose();$bmp.Dispose()}
}
$zipPath=Join-Path $build engine.zip
$zip=[IO.Compression.ZipArchive]::new([IO.File]::Create($zipPath),[IO.Compression.ZipArchiveMode]::Create)
try {
    foreach ($f in Get-ChildItem (Join-Path $PSScriptRoot engine) -Filter '*.py') {
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,$f.FullName,$f.Name)
    }
    $libs=Join-Path $root pxlibs
    foreach ($f in Get-ChildItem $libs -File -Recurse) {
        $rel=[IO.Path]::GetRelativePath($libs,$f.FullName).Replace('\','/')
        if ($rel -match '(__pycache__|\.pyc$|\.iobj$|\.ipdb$|^bin/|^include/|^share/|^fmod_toolkit[/-]|^pyfmodex[/-])') {continue}
        [void][IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip,$f.FullName,"vendor/$rel")
    }
} finally {$zip.Dispose()}
$msbuild=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\MSBuild.exe'
& $msbuild (Join-Path $PSScriptRoot DawnStudio.csproj) /nologo /v:minimal /toolsversion:4.0 /p:Configuration=Release /p:IntermediateOutputPath=obj\Native\ /target:PrepareForBuild,ResolveReferences,MarkupCompilePass1
if ($LASTEXITCODE -ne 0) {throw '界面编译失败'}
$gen=Join-Path $PSScriptRoot 'obj\Native'
$uiFile=Join-Path $gen 'ui.resources'
$resources=[Resources.ResourceWriter]::new($uiFile)
try {
    $stream=[IO.File]::OpenRead((Join-Path $gen 'MainWindow.baml'))
    $resources.AddResource('mainwindow.baml',$stream,$true)
} finally {$resources.Close()}

# Use Roslyn from PowerShell 7 so rebuilding doesn't depend on a particular VS installation.
$framework=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
$references=[Microsoft.CodeAnalysis.MetadataReference[]]@(
    foreach ($dll in @('mscorlib','System','System.Core','System.Xml','System.Xaml','System.Web.Extensions',
        'System.Windows.Forms','System.IO.Compression','System.IO.Compression.FileSystem','WPF\WindowsBase',
        'WPF\PresentationFramework','WPF\PresentationCore')) {
        [Microsoft.CodeAnalysis.MetadataReference]::CreateFromFile((Join-Path $framework "$dll.dll"))
    }
)
$sources=[Microsoft.CodeAnalysis.SyntaxTree[]]@(
    foreach ($path in @('Engine.cs','MainWindow.xaml.cs','obj\Native\MainWindow.g.cs')) {
        [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText([IO.File]::ReadAllText((Join-Path $PSScriptRoot $path)))
    }
    [Microsoft.CodeAnalysis.CSharp.CSharpSyntaxTree]::ParseText('[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8")]')
)
$name='破晓模型工坊'
$compiler=[Microsoft.CodeAnalysis.CSharp.CSharpCompilation]::Create($name)
$options=$compiler.Options.WithOutputKind([Microsoft.CodeAnalysis.OutputKind]::WindowsApplication).WithPlatform([Microsoft.CodeAnalysis.Platform]::X64).WithOptimizationLevel([Microsoft.CodeAnalysis.OptimizationLevel]::Release).WithNullableContextOptions([Microsoft.CodeAnalysis.NullableContextOptions]::Enable)
$compiler=$compiler.WithOptions($options).AddReferences($references).AddSyntaxTrees($sources)
$manifest=[Microsoft.CodeAnalysis.ResourceDescription[]]@(
    [Microsoft.CodeAnalysis.ResourceDescription]::new('engine.zip',[Func[IO.Stream]]{[IO.File]::OpenRead($zipPath)},$true)
    [Microsoft.CodeAnalysis.ResourceDescription]::new("$name.g.resources",[Func[IO.Stream]]{[IO.File]::OpenRead($uiFile)},$true)
)
$ico=[IO.File]::OpenRead($iconPath)
$native=$compiler.CreateDefaultWin32Resources($true,$false,$null,$ico)
$image=[IO.MemoryStream]::new()
try {
    $result=$compiler.Emit($image,$null,$null,$native,$manifest,$null,[Threading.CancellationToken]::None)
    if (!$result.Success) {
        $result.Diagnostics | Where-Object Severity -eq 'Error' | ForEach-Object ToString
        throw '发布失败'
    }
    $dest=Join-Path $root $name
    [void][IO.Directory]::CreateDirectory($dest)
    [IO.File]::WriteAllBytes((Join-Path $dest "$name.exe"),$image.ToArray())
    Get-Item -LiteralPath (Join-Path $dest "$name.exe") | Select-Object FullName,Length
} finally { $image.Dispose(); $native.Dispose(); $ico.Dispose() }
