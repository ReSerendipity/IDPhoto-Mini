# FAM-07：用 SSH Ed25519 给发布清单签名（Windows 自带 ssh-keygen）
# 用法：
#   $env:FAMILY_RELEASE_KEY = "C:\keys\family-release-ssh"
#   .\scripts\release\sign_release.ps1 -DistDir .\dist -AssetName IDPhoto-Mini-Setup-v0.1.0.exe
param(
  [Parameter(Mandatory = $true)][string]$DistDir,
  [Parameter(Mandatory = $true)][string]$AssetName
)
$ErrorActionPreference = 'Stop'
$key = $env:FAMILY_RELEASE_KEY
if (-not $key -or -not (Test-Path $key)) { throw 'FAMILY_RELEASE_KEY 未指向发布私钥' }
$installer = Join-Path $DistDir $AssetName
if (-not (Test-Path $installer)) { throw "安装包不存在: $installer" }
$sums = Join-Path $DistDir 'SHA256SUMS'
$hash = (Get-FileHash -LiteralPath $installer -Algorithm SHA256).Hash.ToLowerInvariant()
[IO.File]::WriteAllText($sums, "$hash  $AssetName`n", (New-Object Text.UTF8Encoding($false)))
# 清单签名是更新器信任根；安装包完整性由清单 SHA256 覆盖。
& ssh-keygen -Y sign -f $key -n family-release $sums | Out-Null
if (-not (Test-Path "$sums.sig")) { throw 'ssh-keygen 未生成 SHA256SUMS.sig' }
Write-Output "已签名: $sums.sig"
