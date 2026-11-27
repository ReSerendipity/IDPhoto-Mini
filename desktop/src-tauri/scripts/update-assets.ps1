#Requires -Version 5.1
<#
.SYNOPSIS
IDPhoto-Mini complete Release asset validation, streaming download and SHA256 verification.
This file is embedded into the desktop executable with include_str! and is also reused by CI.
#>
[CmdletBinding()]
param(
    [ValidateSet('Check', 'Download', 'Validate', 'Verify')]
    [string]$Mode = 'Validate',
    [string]$ExpectedVersion,
    [string]$RepoSlug = 'ReSerendipity/IDPhoto-Mini',
    [string]$OutputRoot,
    [string]$Directory,
    [switch]$LibraryOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$ProgressPreference = 'SilentlyContinue'

function Assert-ValidVersion([string]$Version) {
    if ($Version -notmatch '^\d+\.\d+\.\d+$') {
        throw "版本号必须是三段数字：$Version"
    }
}

function Assert-HttpsDownloadUrl([string]$Url) {
    $uri = $null
    if (-not [Uri]::TryCreate($Url, [UriKind]::Absolute, [ref]$uri)) {
        throw "下载 URL 非法：$Url"
    }
    if ($uri.Scheme -ine 'https') {
        throw "下载 URL 必须使用 HTTPS：$Url"
    }
    if (-not [string]::IsNullOrEmpty($uri.UserInfo) -or -not [string]::IsNullOrEmpty($uri.Fragment)) {
        throw "下载 URL 不得包含用户信息或片段：$Url"
    }
    if ($uri.HostNameType -ne [UriHostNameType]::Dns -or $uri.Host.EndsWith('.')) {
        throw "下载 URL 不得指向 IP 或本地主机：$Url"
    }
    $hostName = $uri.IdnHost
    if ($hostName -notmatch '\.' -or
        $hostName -ieq 'localhost' -or $hostName -imatch '\.(localhost|local|localdomain|internal|lan|home)$') {
        throw "下载 URL 不得指向本地主机：$Url"
    }
}

function Resolve-ReleaseAssets($Release, [string]$ExpectedVersion) {
    if ($null -eq $Release.PSObject.Properties['tag_name'] -or $null -eq $Release.tag_name) {
        throw 'Release 缺少 tag_name'
    }
    $version = ([string]$Release.tag_name) -replace '^v', ''
    Assert-ValidVersion $version
    if ($ExpectedVersion -and $version -cne $ExpectedVersion) {
        throw "Release 版本不符：expected=$ExpectedVersion actual=$version"
    }
    if ($null -eq $Release.PSObject.Properties['assets']) {
        throw 'Release 缺少 assets'
    }

    $setupName = "IDPhoto-Mini-Setup-v$version.exe"
    $sumsName = 'SHA256SUMS'
    $dataPattern = '^IDPhoto-Mini-Data\.7z\.(\d{3})$'
    $setups = @($Release.assets | Where-Object { $_.name -ceq $setupName })
    $sums = @($Release.assets | Where-Object { $_.name -ceq $sumsName })
    if ($setups.Count -ne 1) {
        throw "Release 缺少唯一完整安装包 $setupName（实际 $($setups.Count) 个）"
    }
    if ($sums.Count -ne 1) {
        throw "Release 缺少唯一 $sumsName（实际 $($sums.Count) 个）"
    }

    $volumes = @()
    $seen = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($candidate in $Release.assets) {
        if ($candidate.name -cmatch $dataPattern) {
            if (-not $seen.Add([string]$candidate.name)) {
                throw "Release 数据分卷重名：$($candidate.name)"
            }
            $number = [int]$Matches[1]
            $volumes += [pscustomobject]@{
                name = [string]$candidate.name
                url = [string]$candidate.browser_download_url
                size = [long]$candidate.size
                number = $number
            }
        }
    }
    if ($volumes.Count -eq 0) {
        throw 'Release 缺少数据分卷 IDPhoto-Mini-Data.7z.001..NNN'
    }
    $volumes = @($volumes | Sort-Object number)
    if ($volumes[0].number -ne 1) {
        throw "Release 缺少数据分卷 IDPhoto-Mini-Data.7z.001"
    }
    for ($i = 1; $i -lt $volumes.Count; $i++) {
        if ($volumes[$i].number -ne $volumes[$i - 1].number + 1) {
            throw ("Release 数据分卷不连续：缺少 .{0:D3}" -f ($volumes[$i - 1].number + 1))
        }
    }

    $assets = @()
    foreach ($selected in @($setups[0]) + $volumes + @($sums[0])) {
        $selectedUrl = ''
        if ($null -ne $selected.PSObject.Properties['browser_download_url']) {
            $selectedUrl = [string]$selected.browser_download_url
        } elseif ($null -ne $selected.PSObject.Properties['url']) {
            $selectedUrl = [string]$selected.url
        } else {
            throw "Release 资产缺少下载 URL：$($selected.name)"
        }
        Assert-HttpsDownloadUrl $selectedUrl
        $size = 0L
        if (-not [long]::TryParse([string]$selected.size, [ref]$size) -or $size -lt 0) {
            throw "Release 资产大小非法：$($selected.name)"
        }
        $assets += [pscustomobject]@{
            name = [string]$selected.name
            url = $selectedUrl
            size = $size
        }
    }

    $notes = ''
    if ($null -ne $Release.PSObject.Properties['body'] -and $null -ne $Release.body) {
        $notes = [string]$Release.body
    }
    [pscustomobject]@{
        version = $version
        notes = $notes
        asset = $setupName
        has_asset = $true
        assets = @($assets | ForEach-Object { $_.name })
        volumes = @($volumes | ForEach-Object { $_.name })
        resolved_assets = $assets
    }
}

function Read-ChecksumManifest([string]$Path) {
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "未见 SHA256SUMS：$Path"
    }
    $map = [hashtable]::new([StringComparer]::Ordinal)
    foreach ($line in [IO.File]::ReadLines($Path)) {
        $text = $line.Trim()
        if (-not $text -or $text.StartsWith('#')) { continue }
        if ($text -notmatch '^([0-9a-fA-F]{64})[ \t]+\*?(.+)$') {
            throw "SHA256SUMS 格式错误：$text"
        }
        $expected = $Matches[1].ToLowerInvariant()
        $name = $Matches[2]
        if ($name.Contains('/') -or $name.Contains('\') -or $name -eq '.' -or $name -eq '..') {
            throw "SHA256SUMS 文件名不安全：$name"
        }
        if ($map.ContainsKey($name)) {
            throw "SHA256SUMS 条目重名：$name"
        }
        $map[$name] = $expected
    }
    if ($map.Count -eq 0) { throw 'SHA256SUMS 为空' }
    return $map
}

function Get-AssetSha256([string]$Path) {
    $algorithm = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($Path)
    try {
        return [BitConverter]::ToString($algorithm.ComputeHash($stream)).Replace('-', '').ToLowerInvariant()
    } finally {
        $stream.Dispose()
        $algorithm.Dispose()
    }
}

function Assert-AssetDirectory([string]$Directory, $Assets) {
    $resolved = (Resolve-Path -LiteralPath $Directory).Path
    $expectedNames = @($Assets | ForEach-Object { $_.name })
    $payloadNames = @($expectedNames | Where-Object { $_ -cne 'SHA256SUMS' })
    $manifest = Read-ChecksumManifest (Join-Path $resolved 'SHA256SUMS')
    if ($manifest.Count -ne $payloadNames.Count) {
        throw "SHA256SUMS 条目数不符：expected=$($payloadNames.Count) actual=$($manifest.Count)"
    }
    foreach ($name in $payloadNames) {
        if (-not $manifest.ContainsKey($name)) {
            throw "SHA256SUMS 缺少 $name 条目"
        }
    }
    foreach ($name in $manifest.Keys) {
        if ($payloadNames -cnotcontains $name) {
            throw "SHA256SUMS 包含未知资产 $name"
        }
    }

    $entries = @(Get-ChildItem -LiteralPath $resolved -Force)
    foreach ($entry in $entries) {
        if ($entry.PSIsContainer -or $expectedNames -cnotcontains $entry.Name) {
            throw "更新目录包含未知资产：$($entry.Name)"
        }
    }
    if ($entries.Count -ne $expectedNames.Count) {
        throw "更新目录资产数不符：expected=$($expectedNames.Count) actual=$($entries.Count)"
    }
    foreach ($name in $payloadNames) {
        $actual = Get-AssetSha256 (Join-Path $resolved $name)
        if ($actual -cne $manifest[$name]) {
            throw "$name SHA256 不匹配：expected=$($manifest[$name]) actual=$actual"
        }
    }
}

function New-HttpClient {
    Add-Type -AssemblyName System.Net.Http
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.AllowAutoRedirect = $false
    $client = [Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromMinutes(30)
    $client.DefaultRequestHeaders.UserAgent.ParseAdd('IDPhoto-Mini-Updater/1.0')
    return $client
}

function Invoke-HttpsToFile([string]$Url, [string]$Destination, [long]$ExpectedLength) {
    Assert-HttpsDownloadUrl $Url
    $client = New-HttpClient
    $current = [Uri]$Url
    $response = $null
    try {
        for ($redirect = 0; $redirect -le 5; $redirect++) {
            $response = $client.GetAsync($current, [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            if ([int]$response.StatusCode -ge 300 -and [int]$response.StatusCode -lt 400) {
                $location = $response.Headers.Location
                if ($null -eq $location) { throw "HTTPS 重定向缺少 Location：$current" }
                if (-not $location.IsAbsoluteUri) {
                    $location = [Uri]::new($current, $location)
                }
                $next = $location.AbsoluteUri
                $response.Dispose()
                $response = $null
                Assert-HttpsDownloadUrl $next
                $current = [Uri]$next
                continue
            }
            $response.EnsureSuccessStatusCode()
            $inputStream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            $outputStream = [IO.File]::Open($Destination, [IO.FileMode]::CreateNew, [IO.FileAccess]::Write, [IO.FileShare]::None)
            $buffer = [byte[]]::new(81920)
            $written = 0L
            try {
                while (($read = $inputStream.Read($buffer, 0, $buffer.Length)) -gt 0) {
                    $outputStream.Write($buffer, 0, $read)
                    $written += $read
                }
                $outputStream.Flush($true)
            } finally {
                $outputStream.Dispose()
                $inputStream.Dispose()
            }
            if ($written -ne $ExpectedLength) {
                throw "下载长度不符：$Url expected=$ExpectedLength actual=$written"
            }
            return
        }
        throw "HTTPS 重定向次数过多：$Url"
    } finally {
        if ($null -ne $response) { $response.Dispose() }
        $client.Dispose()
    }
}

function Invoke-HttpsText([string]$Url) {
    Assert-HttpsDownloadUrl $Url
    $client = New-HttpClient
    $current = [Uri]$Url
    $response = $null
    try {
        for ($redirect = 0; $redirect -le 5; $redirect++) {
            $response = $client.GetAsync($current, [Net.Http.HttpCompletionOption]::ResponseHeadersRead).GetAwaiter().GetResult()
            if ([int]$response.StatusCode -ge 300 -and [int]$response.StatusCode -lt 400) {
                $location = $response.Headers.Location
                if ($null -eq $location) { throw "HTTPS 重定向缺少 Location：$current" }
                if (-not $location.IsAbsoluteUri) { $location = [Uri]::new($current, $location) }
                $next = $location.AbsoluteUri
                $response.Dispose()
                $response = $null
                Assert-HttpsDownloadUrl $next
                $current = [Uri]$next
                continue
            }
            $response.EnsureSuccessStatusCode()
            $stream = $response.Content.ReadAsStreamAsync().GetAwaiter().GetResult()
            $reader = [IO.StreamReader]::new($stream, [Text.Encoding]::UTF8)
            try {
                $text = $reader.ReadToEnd()
                if ($text.Length -gt 4MB) { throw 'Release API 响应异常过大' }
                return $text
            } finally {
                $reader.Dispose()
            }
        }
        throw "HTTPS 重定向次数过多：$Url"
    } finally {
        if ($null -ne $response) { $response.Dispose() }
        $client.Dispose()
    }
}

function Get-RemoteRelease([string]$RepoSlug) {
    if ($RepoSlug -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$' -or $RepoSlug -match '\.\.') {
        throw "更新仓库名非法：$RepoSlug"
    }
    $api = "https://api.github.com/repos/$RepoSlug/releases/latest"
    return (Invoke-HttpsText $api | ConvertFrom-Json)
}

function Move-FileAtomically([string]$Source, [string]$Destination) {
    if (Test-Path -LiteralPath $Destination) {
        [IO.File]::Replace($Source, $Destination, $null)
    } else {
        [IO.File]::Move($Source, $Destination)
    }
}

function Invoke-CompleteDownload($Release, [string]$Version, [string]$OutputRoot) {
    $resolved = Resolve-ReleaseAssets $Release $Version
    $assets = @($resolved.resolved_assets)
    $versionDir = Join-Path $OutputRoot $Version
    New-Item -ItemType Directory -Path $versionDir -Force | Out-Null
    $pending = Join-Path $versionDir ('.pending-' + [Guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $pending | Out-Null
    try {
        foreach ($asset in $assets) {
            $part = Join-Path $pending ($asset.name + '.part')
            Invoke-HttpsToFile $asset.url $part $asset.size
            Move-FileAtomically $part (Join-Path $pending $asset.name)
        }
        Assert-AssetDirectory $pending $assets
        foreach ($asset in $assets) {
            Move-FileAtomically (Join-Path $pending $asset.name) (Join-Path $versionDir $asset.name)
        }
    } finally {
        if (Test-Path -LiteralPath $pending) {
            Remove-Item -LiteralPath $pending -Recurse -Force
        }
    }
    return (Join-Path (Resolve-Path -LiteralPath $versionDir).Path $resolved.asset)
}

if (-not $LibraryOnly) {
    [Console]::OutputEncoding = [Text.Encoding]::UTF8
    switch ($Mode) {
        'Check' {
            $release = Get-RemoteRelease $RepoSlug
            $resolved = Resolve-ReleaseAssets $release ''
            $resolved | Select-Object version, notes, asset, has_asset, assets, volumes | ConvertTo-Json -Depth 5 -Compress
        }
        'Download' {
            if (-not $OutputRoot) {
                if (-not $env:LOCALAPPDATA) { throw 'LOCALAPPDATA 未设置' }
                $OutputRoot = Join-Path $env:LOCALAPPDATA 'IDPhoto-Mini\updates'
            }
            Assert-ValidVersion $ExpectedVersion
            $release = Get-RemoteRelease $RepoSlug
            $installer = Invoke-CompleteDownload $release $ExpectedVersion $OutputRoot
            [pscustomobject]@{ path = $installer } | ConvertTo-Json -Compress
        }
        'Validate' {
            $release = [Console]::In.ReadToEnd() | ConvertFrom-Json
            $resolved = Resolve-ReleaseAssets $release $ExpectedVersion
            $resolved | Select-Object version, notes, asset, has_asset, assets, volumes | ConvertTo-Json -Depth 5 -Compress
        }
        'Verify' {
            if (-not $Directory) { throw 'Verify 模式必须提供 -Directory' }
            $release = [Console]::In.ReadToEnd() | ConvertFrom-Json
            $resolved = Resolve-ReleaseAssets $release $ExpectedVersion
            Assert-AssetDirectory $Directory @($resolved.resolved_assets)
            [pscustomobject]@{ verified = $true; directory = (Resolve-Path -LiteralPath $Directory).Path } | ConvertTo-Json -Compress
        }
    }
}
