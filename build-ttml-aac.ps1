# build-ttml-aac.ps1
param(
    [string]$AudioPath = "",
    [string]$TtmlPath = "",
    [string]$TrackName = "Ado - Show",
    [string]$ProjectDir = ".",
    [string]$OutDir = ".",
    [string]$Lang = "eng",
    [int]$BitrateKbps = 256,
    [string]$Mp4Box = "C:\Program Files\GPAC\mp4box.exe",
    [switch]$CleanLegacyArtifacts
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$projectAbs = (Resolve-Path -LiteralPath $ProjectDir).Path
$outAbs     = [System.IO.Path]::GetFullPath((Join-Path $projectAbs $OutDir))
New-Item -ItemType Directory -Force -Path $outAbs | Out-Null

function Resolve-ExistingFile([string[]]$Candidates) {
    foreach ($c in $Candidates) {
        if ([string]::IsNullOrWhiteSpace($c)) { continue }
        $p = if ([System.IO.Path]::IsPathRooted($c)) { $c } else { Join-Path $projectAbs $c }
        if (Test-Path -LiteralPath $p) { return (Resolve-Path -LiteralPath $p).Path }
    }
    return $null
}

$cleanBase = ($TrackName -replace '\s*\[ttml\]$', '') -replace '(_normalized)+$', ''

# 1. Ищем готовый TTML (приоритет: свежий *_normalized.ttml в проекте, затем исходный)
$resolvedTtml = Resolve-ExistingFile @(
    $TtmlPath,
    "$cleanBase`_normalized.ttml",
    "$cleanBase.ttml",
    "$env:USERPROFILE\Music\Test\$cleanBase.ttml"
)
if (-not $resolvedTtml) { throw "Не найден TTML для '$cleanBase' в $projectAbs" }

# 2. Сначала чистые аудиофайлы (.flac / .m4a), и только в самом конце готовый [ttml].m4a
$resolvedAudio = Resolve-ExistingFile @(
    $AudioPath,
    "$cleanBase.flac",
    "$cleanBase.m4a",
    "$env:USERPROFILE\Music\Test\$cleanBase.flac",
    "$env:USERPROFILE\Music\Test\$cleanBase.m4a",
    "$cleanBase [ttml].m4a"
)
if (-not $resolvedAudio) { throw "Не найден аудиофайл для '$cleanBase' в $projectAbs" }

if (-not (Test-Path -LiteralPath $Mp4Box)) { throw "Не найден MP4Box: $Mp4Box" }
if (-not (Get-Command ffmpeg -ErrorAction SilentlyContinue)) { throw "Не найден ffmpeg в PATH" }

if ($CleanLegacyArtifacts) {
    $legacy = Get-ChildItem -Path $projectAbs -File -ErrorAction SilentlyContinue | Where-Object {
        $_.Name -eq "_ttml_dump.xml" -or
        $_.Name -like "$cleanBase*_track*.xml" -or
        $_.Name -like "$cleanBase*_track*.ttml" -or
        ($_.Name -like "$cleanBase*_normalized_normalized.ttml")
    }
    $legacy | Remove-Item -Force -ErrorAction SilentlyContinue
}

$tmpDir  = Join-Path $env:TEMP ("ttml_build_" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tmpDir | Out-Null

$tmpAac  = Join-Path $tmpDir "$cleanBase.m4a"
$outM4a  = Join-Path $outAbs "$cleanBase [ttml].m4a"
$dumpOut = Join-Path $tmpDir "sub_dump"

function Count-P-Tags([string]$Text) {
    return ([regex]::Matches($Text, '<p(?:\s|>|/)')).Count
}

function Invoke-Mp4BoxQuiet([string[]]$BoxArgs) {
    $prevPref = $ErrorActionPreference
    try {
        $ErrorActionPreference = "Continue"
        $lines = & $Mp4Box @BoxArgs 2>&1
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
    return ($lines | ForEach-Object { "$_" }) -join "`n"
}

function Find-Subtitle-TrackId([string]$M4aPath) {
    $info = Invoke-Mp4BoxQuiet @("-info", $M4aPath)
    foreach ($m in [regex]::Matches($info, 'Track #\s*(\d+)\s+Info\s*-\s*([^\r\n]+)')) {
        if ($m.Groups[2].Value -match 'SubTitle|TTML|subt|Timed') {
            return [int]$m.Groups[1].Value
        }
    }
    return 2
}

try {
    Write-Host "[USE] Audio: $resolvedAudio"
    Write-Host "[USE] TTML : $resolvedTtml"

    $srcXml = Get-Content -LiteralPath $resolvedTtml -Raw -Encoding UTF8
    $srcCount = Count-P-Tags $srcXml
    Write-Host "[SRC] <p: $srcCount"

    # Перекодируем в AAC (-map 0:a:0 игнорирует старые дорожки субтитров, если вход уже [ttml].m4a)
    Write-Host "[AAC] Кодирую в $BitrateKbps kbps..."
    & ffmpeg -y -hide_banner -loglevel error `
        -i $resolvedAudio `
        -map 0:a:0 -vn -c:a aac -b:a "${BitrateKbps}k" -movflags +faststart `
        $tmpAac

    # Если вход и выход совпадают, пишем во временный файл и заменяем после проверки
    $sameTarget = ([System.IO.Path]::GetFullPath($resolvedAudio).ToLowerInvariant() -eq
                   [System.IO.Path]::GetFullPath($outM4a).ToLowerInvariant())
    $muxTarget = if ($sameTarget) { Join-Path $tmpDir "$cleanBase [ttml].m4a" } else { $outM4a }

    Write-Host "[MUX] Собираю $outM4a"
    $null = Invoke-Mp4BoxQuiet @(
        "-add", "$tmpAac#audio",
        "-add", "${resolvedTtml}:lang=${Lang}",
        "-new", $muxTarget
    )

    $subTrackId = Find-Subtitle-TrackId -M4aPath $muxTarget
    Write-Host "[CHK] Дорожка субтитров: #$subTrackId"
    $null = Invoke-Mp4BoxQuiet @("-raw", "$subTrackId", "-out", $dumpOut, $muxTarget)

    $dumpFile = Get-ChildItem -Path $tmpDir -File -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -notin @("$cleanBase.m4a", "$cleanBase [ttml].m4a") } |
        Sort-Object Length -Descending |
        Select-Object -First 1

    if (-not $dumpFile) {
        $dumpFile = Get-ChildItem -Path $outAbs -File -ErrorAction SilentlyContinue |
            Where-Object { $_.Name -like "${cleanBase}*track${subTrackId}*" -or $_.Name -eq "_ttml_dump.xml" } |
            Sort-Object LastWriteTime -Descending |
            Select-Object -First 1
    }

    if ($dumpFile) {
        $dstXml = Get-Content -LiteralPath $dumpFile.FullName -Raw -Encoding UTF8
        $dstCount = Count-P-Tags $dstXml
        $diff = $dstCount - $srcCount
        Write-Host "[CHK] Выгружено ($($dumpFile.Name)) <p: $dstCount (разница: $diff)"
        if ($dstCount -eq 0 -or $dstCount -lt $srcCount) {
            Write-Warning "Потеря строк при упаковке! Было $srcCount, стало $dstCount."
            exit 2
        }
    } else {
        Write-Warning "Дамп дорожки #$subTrackId не найден."
        exit 3
    }

    if ($sameTarget) {
        Move-Item -LiteralPath $muxTarget -Destination $outM4a -Force
    }
}
finally {
    if (Test-Path -LiteralPath $tmpDir) {
        Remove-Item -LiteralPath $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
    }
}

