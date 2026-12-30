param(
  [string]$Src = "$env:USERPROFILE\Music\Test",
  [string]$Dst = "$env:USERPROFILE\PycharmProjects\TTML Render for M4A",
  [string]$Mp4box = "C:\Program Files\GPAC\mp4box.exe"
)

$ErrorActionPreference = 'Stop'
Set-Location $Dst

function Get-Lang([string]$path) {
  $t = Get-Content -LiteralPath $path -Raw -Encoding UTF8
  if ($t -match '[\u3040-\u30FF\u4E00-\u9FFF]') { 'jpn' } else { 'eng' }
}

function Convert-Entities([string]$s) {
  $s -replace '<[^>]+>','' -replace '&amp;','&' -replace '&apos;',"'" `
      -replace '&quot;','"' -replace '&lt;','<' -replace '&gt;','>' -replace '\s+',' '
}

$audioExt = '.flac', '.m4a', '.mp3'
$audio = Get-ChildItem -LiteralPath $Src -File |
  Where-Object { $audioExt -contains $_.Extension.ToLower() }

if (-not $audio) { throw "В $Src нет аудиофайлов" }

foreach ($a in $audio) {
  $base = $a.BaseName
  $ttml = Get-ChildItem -LiteralPath $Src -Filter '*.ttml' -File |
    Where-Object {
      $_.BaseName -eq $base -or
      $_.BaseName -like "*$base*" -or
      $base -like "*$($_.BaseName)*" -or
      ($_.BaseName -replace ' \(feat\. [^)]+\)','') -eq ($base -replace ', ', ' - ')
    } |
    Select-Object -First 1
  if (-not $ttml) { Write-Host "ПРОПУСК: к '$($a.Name)' нет .ttml"; continue }

  Write-Host "=== $base ==="

  # 1. нормализация таймингов
  $norm = Join-Path $Dst ($ttml.BaseName + '_normalized.ttml')
  python ttml_normalize.py --in $ttml.FullName --out $norm
  if ($LASTEXITCODE -ne 0) { throw "ttml_normalize упал на $($ttml.Name)" }

  # 2. сборка контейнера
  $out = Join-Path $Dst ($base + ' [ttml].m4a')
  & $Mp4box -add "$($a.FullName)#audio" `
            -add "$($norm):lang=$(Get-Lang $norm)" `
            -new $out
  if ($LASTEXITCODE -ne 0) { throw "mp4box упал на $base" }
  Write-Host "контейнер: $out"

  # 3. проверка: вытянуть дорожку обратно в txt
  $dumpLocal = Join-Path $Dst ($base + ' [ttml]_track2.xml')
  & $Mp4box -raw 2 "$out" | Out-Null
  if (-not (Test-Path -LiteralPath $dumpLocal)) {
    $dumpLocal = Get-ChildItem -LiteralPath $Dst -Filter '*_track*.xml' |
      Sort-Object LastWriteTime -Descending | Select-Object -First 1 -ExpandProperty FullName
  }
  if (-not $dumpLocal -or -not (Test-Path -LiteralPath $dumpLocal)) {
    throw "MP4Box не вытянул дорожку из $base"
  }

  $xml = Get-Content -LiteralPath $dumpLocal -Raw
  $txt = [System.Collections.Generic.List[string]]::new()
  $txt.Add("вытянуто из: $(Split-Path $out -Leaf) (дорожка 2, stpp/ttml)")
  $txt.Add("")
  foreach ($p in [regex]::Matches($xml, '<p\b([^>]*)>(.*?)</p>', 'Singleline')) {
    $attrs = $p.Groups[1].Value
    $text  = (Convert-Entities $p.Groups[2].Value).Trim()
    $begin = if ($attrs -match 'begin="([^"]+)"') { $Matches[1] } else { '??:??:??.???' }
    $end   = if ($attrs -match 'end="([^"]+)"')   { $Matches[1] } else { '??:??:??.???' }
    $mark  = if ($attrs -match 'ttm:role="([^"]+)"') { " [$($Matches[1])]" } else { "" }
    $txt.Add("$begin --> $end$mark  $text")
  }
  $txtFile = Join-Path $Dst ($base + ' (вытянуто).txt')
  $txt | Set-Content -LiteralPath $txtFile -Encoding UTF8
  Write-Host ("проверка: {0} строк -> {1}" -f ($txt.Count - 2), $txtFile)

  Remove-Item -LiteralPath $dumpLocal
  Write-Host ""
}

