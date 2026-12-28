<#
图片型 PDF 的 OCR 驱动（Windows 原生，无需安装）。

输入 : 一个无文字层的 PDF
输出 : 原始 OCR 文本（逐页，页间有 ===== 第 N 页 ===== 标记），可断点续跑
作用 : 用 Windows.Data.Pdf 栅格化 + Windows.Media.Ocr(zh-Hans-CN) 识别。
用法 : powershell.exe -NoProfile -ExecutionPolicy Bypass -File ocr_pdf.ps1 -Pdf "路径.pdf" -Out "输出.txt" [-Start 1] [-End 0] [-Width 3200]
说明 : End=0 表示到末页；已存在的输出会从最后一页之后继续（断点续跑）。
#>
param(
  [Parameter(Mandatory=$true)][string]$Pdf,
  [Parameter(Mandatory=$true)][string]$Out,
  [int]$Start = 1,
  [int]$End = 0,
  [int]$Width = 3200
)

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskOp = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAct = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
  $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function AwaitOp($op, $type) { $t = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }
function AwaitAct($act) { $t = $asTaskAct.Invoke($null, @($act)); $t.Wait(-1) | Out-Null }

$null = [Windows.Data.Pdf.PdfDocument, Windows.Data.Pdf, ContentType = WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage((New-Object Windows.Globalization.Language 'zh-Hans-CN'))
if (-not $engine) { Write-Error "OCR engine unavailable"; exit 2 }

$resume = 0
if (Test-Path -LiteralPath $Out) {
  $marks = @()
  foreach ($line in (Get-Content -LiteralPath $Out -Encoding UTF8 -ErrorAction SilentlyContinue)) {
    if ($line -match '===== 第 (\d+) 页 =====') { $marks += [int]$Matches[1] }
  }
  if ($marks.Count -gt 0) { $resume = ($marks | Measure-Object -Maximum).Maximum }
  if ($resume -ge $Start) { $Start = $resume + 1 }
}
if ($Start -le 0) { $Start = 1 }

$doc = $null
try {
  $sf = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($Pdf)) ([Windows.Storage.StorageFile])
  $doc = AwaitOp ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($sf)) ([Windows.Data.Pdf.PdfDocument])
} catch {
  # 长中文路径会让 WinRT 拒绝加载：复制到临时英文路径后重试
  $tmp = Join-Path $env:TEMP ("cas_ocr_" + [guid]::NewGuid().ToString('N') + ".pdf")
  Copy-Item -LiteralPath $Pdf -Destination $tmp -Force
  Write-Output ("  path rejected by WinRT, copied to " + $tmp)
  $sf = AwaitOp ([Windows.Storage.StorageFile]::GetFileFromPathAsync($tmp)) ([Windows.Storage.StorageFile])
  $doc = AwaitOp ([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($sf)) ([Windows.Data.Pdf.PdfDocument])
}
if ($doc -eq $null) { Write-Error "PDF load failed"; exit 3 }
if ($End -le 0) { $last = $doc.PageCount } else { $last = [Math]::Min($End, $doc.PageCount) }

Write-Output ("PDF pages=" + $doc.PageCount + " range=" + $Start + "-" + $last + " width=" + $Width + "px")
$sw = [System.Diagnostics.Stopwatch]::StartNew()
$n = 0

for ($i = $Start - 1; $i -lt $last; $i++) {
  $page = $doc.GetPage($i)
  $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
  $opts = New-Object Windows.Data.Pdf.PdfPageRenderOptions
  $opts.DestinationWidth = $Width
  AwaitAct ($page.RenderToStreamAsync($stream, $opts))
  $stream.Seek(0)
  $dec = AwaitOp ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
  $bmp = AwaitOp ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
  $res = AwaitOp ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])

  $sb = New-Object System.Text.StringBuilder
  [void]$sb.AppendLine("")
  [void]$sb.AppendLine("===== 第 " + ($i + 1) + " 页 =====")
  foreach ($line in $res.Lines) { [void]$sb.AppendLine($line.Text) }
  [System.IO.File]::AppendAllText($Out, $sb.ToString(), (New-Object System.Text.UTF8Encoding($false)))
  $bmp.Dispose(); $page.Dispose()
  $n++

  if ($n % 25 -eq 0) {
    $per = $sw.Elapsed.TotalSeconds / $n
    $eta = [Math]::Round(($last - $i - 1) * $per / 60, 1)
    Write-Output ("  progress " + ($i + 1) + "/" + $last + " " + [Math]::Round($per, 2) + "s/page ETA " + $eta + "min")
  }
}
$sw.Stop()
Write-Output ("done pages=" + $n + " minutes=" + [Math]::Round($sw.Elapsed.TotalMinutes, 1) + " -> " + $Out)
