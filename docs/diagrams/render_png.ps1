# Export PNGs from the SVGs with headless Edge (Windows). Usage: powershell -File docs/diagrams/render_png.ps1
$p = Split-Path -Parent $MyInvocation.MyCommand.Path
$e = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
foreach ($f in Get-ChildItem "$p\0*.svg") {
  $m = [regex]::Match((Get-Content $f.FullName -Raw), 'viewBox="0 0 (\d+) (\d+)"')
  $png = [IO.Path]::ChangeExtension($f.FullName, ".png")
  Start-Process -FilePath $e -Wait -NoNewWindow -ArgumentList @("--headless=new","--disable-gpu","--hide-scrollbars","--force-device-scale-factor=2","--window-size=$($m.Groups[1].Value),$($m.Groups[2].Value)","--screenshot=$png","file:///$($f.FullName -replace '\\','/')") 2>$null
}
