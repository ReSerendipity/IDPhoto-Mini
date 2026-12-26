//! 单一完整包更新路线：查 Release → 下载完整 NSIS exe → SHA256 校验 →
//! emit `update-installing` → `/S /RELAUNCH` 启动安装器 → 应用有序退出，安装器装完重启。
//!
//! 不引入新 Rust 依赖：HTTPS 与 SHA256 通过本机 PowerShell 完成（Windows 桌面包专用）。
//! 资产名只认精确完整安装包，不回退任何增量 zip。
//!
//! IDP-08：所有 URL 在 Rust 侧拼装并做「协议 + 主机 + 路径前缀」白名单校验，
//! PowerShell 脚本是固定常量，动态值只通过环境变量传入——脚本里不再拼接任何
//! 外部字符串，恶意 repo/版本/文件名无法变成命令。

use anyhow::{anyhow, Result};
use serde::Serialize;
use std::cmp::Ordering;
use std::path::PathBuf;
use tauri::{AppHandle, Emitter};

const DEFAULT_REPO: &str = "ReSerendipity/IDPhoto-Mini";
const ASSET_TEMPLATE: &str = "IDPhoto-Mini-Setup-v{version}.exe";
const GITHUB_HOST: &str = "github.com";
const GITHUB_API_HOST: &str = "api.github.com";

/// FAM-12：更新源可配置。只接受 https 或本机回环，拒绝空白/控制字符/引号/`..`。
fn family_normalize_base(raw: &str) -> Option<String> {
    family_core::updater::normalize_api_base(raw)
}

fn family_api_base() -> String {
    std::env::var("FAMILY_UPDATE_API_BASE")
        .ok()
        .and_then(|raw| family_normalize_base(&raw))
        .unwrap_or_else(|| format!("https://{GITHUB_API_HOST}"))
}

fn family_download_base() -> String {
    std::env::var("FAMILY_UPDATE_BASE_URL")
        .ok()
        .and_then(|raw| family_normalize_base(&raw))
        .unwrap_or_else(|| format!("https://{GITHUB_HOST}"))
}

/// FAM-07：发布信任根（SSH Ed25519，Windows 自带 ssh-keygen 可验签）。
/// 私钥只在发布机；此公钥可以公开，更新器只信任这一把 key。
const RELEASE_SIGNER_ID: &str = "family-release-2026";
const RELEASE_ALLOWED_SIGNER: &str =
    "family-release-2026 ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIMGlF9rRXZkJ8wXwa/cRV/5xYMHZAKx7f1EV0R/OLacl family-release-2026";

#[derive(Debug, Clone, Serialize)]
pub struct UpdateStatus {
    pub available: bool,
    pub current: String,
    pub latest: String,
    pub asset: String,
    pub has_asset: bool,
    pub notes: String,
}

pub fn asset_name(version: &str) -> String {
    ASSET_TEMPLATE.replace("{version}", version)
}

/// 传给自写 NSIS 的参数：静默安装 + 装完自动拉起应用（第 7 步）。
pub fn installer_args() -> Vec<&'static str> {
    vec!["/S", "/RELAUNCH"]
}

fn valid_version(version: &str) -> bool {
    let parts: Vec<&str> = version.split('.').collect();
    parts.len() == 3
        && parts.iter().all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
}

pub fn compare_versions(current: &str, latest: &str) -> Result<Ordering> {
    if !valid_version(current) || !valid_version(latest) {
        return Err(anyhow!("版本号必须是三段数字：current={current} latest={latest}"));
    }
    let parse = |v: &str| -> Vec<u64> {
        v.split('.').map(|p| p.parse::<u64>().unwrap_or(0)).collect()
    };
    let a = parse(current);
    let b = parse(latest);
    Ok(a.cmp(&b))
}

fn repo_slug() -> String {
    let raw = std::env::var("IDPHOTO_UPDATE_REPO").unwrap_or_else(|_| DEFAULT_REPO.to_string());
    let safe: String = raw
        .chars()
        .filter(|c| c.is_ascii_alphanumeric() || matches!(c, '/' | '_' | '.' | '-'))
        .collect();
    let parts: Vec<&str> = safe.split('/').collect();
    let valid = parts.len() == 2
        && parts
            .iter()
            .all(|p| !p.is_empty() && *p != "." && *p != ".." && !p.starts_with('.'));
    if valid {
        safe
    } else {
        DEFAULT_REPO.to_string()
    }
}

/// URL 白名单：必须 https、主机精确匹配、路径落在预期前缀内，且不含可注入字符。
fn validate_https_url(url: &str, allowed_host: &str, path_prefix: &str) -> Result<()> {
    if !url.starts_with("https://") {
        return Err(anyhow!("只允许 https URL：{}", snippet(url)));
    }
    if url.chars().any(|c| {
        c.is_control()
            || c.is_whitespace()
            || matches!(c, '"' | '\'' | '`' | '$' | ';' | '|' | '&' | '<' | '>' | '%' | '\\')
    }) {
        return Err(anyhow!("URL 含非法字符：{}", snippet(url)));
    }
    if url.contains("..") {
        return Err(anyhow!("URL 不允许包含 ..：{}", snippet(url)));
    }
    let rest = &url["https://".len()..];
    let (host, path) = rest
        .split_once('/')
        .ok_or_else(|| anyhow!("URL 缺少路径：{}", snippet(url)))?;
    if host != allowed_host {
        return Err(anyhow!("URL 主机不在白名单：{}", snippet(host)));
    }
    let prefix = path_prefix.trim_start_matches('/');
    if !path.starts_with(prefix) {
        return Err(anyhow!("URL 路径不在白名单：{}", snippet(path)));
    }
    Ok(())
}

fn latest_release_api_url() -> Result<String> {
    let repo = repo_slug();
    let base = family_api_base();
    let url = format!("{base}/repos/{repo}/releases/latest");
    if base == format!("https://{GITHUB_API_HOST}") {
        validate_https_url(&url, GITHUB_API_HOST, &format!("repos/{repo}/releases/latest"))?;
    }
    Ok(url)
}

/// 安装包、SHA256SUMS 及其 Ed25519 签名的下载地址；版本先过三段数字校验。
fn release_asset_urls(version: &str) -> Result<(String, String, String)> {
    if !valid_version(version) {
        return Err(anyhow!("非法版本号：{}", snippet(version)));
    }
    let repo = repo_slug();
    let host_base = family_download_base();
    let default_host_base = format!("https://{GITHUB_HOST}");
    let base = format!("{host_base}/{repo}/releases/download/v{version}");
    let installer = format!("{base}/{}", asset_name(version));
    let sums = format!("{base}/SHA256SUMS");
    let sums_sig = format!("{base}/SHA256SUMS.sig");
    if host_base == default_host_base {
        let prefix = format!("{repo}/releases/download/v{version}/");
        validate_https_url(&installer, GITHUB_HOST, &prefix)?;
        validate_https_url(&sums, GITHUB_HOST, &prefix)?;
        validate_https_url(&sums_sig, GITHUB_HOST, &prefix)?;
    }
    Ok((installer, sums, sums_sig))
}

fn powershell(script: &str, envs: &[(&str, String)]) -> Result<String> {
    let mut command = std::process::Command::new("powershell.exe");
    command
        .arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-Command")
        .arg(script);
    // 动态值只走环境变量：脚本文本保持常量，外部输入无法参与命令解析。
    for (key, value) in envs {
        command.env(key, value);
    }
    let output = command.output()?;
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).to_string();
        return Err(anyhow!("PowerShell 失败：{} {}", stderr.trim(), stdout.trim()));
    }
    Ok(stdout.trim().to_string())
}

const CHECK_SCRIPT: &str = r#"
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
$r=Invoke-RestMethod -Uri $env:IDPHOTO_UPDATE_API -Headers @{'User-Agent'='IDPhoto-Mini-Updater'}
$tag=[string]$r.tag_name
$ver=$tag -replace '^v',''
$asset='IDPhoto-Mini-Setup-v' + $ver + '.exe'
$found=($r.assets | Where-Object { $_.name -eq $asset } | Measure-Object).Count -gt 0
[pscustomobject]@{version=$ver; has_asset=$found; notes=[string]$r.body} | ConvertTo-Json -Compress
"#;

const DOWNLOAD_SCRIPT: &str = r#"
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12
$dir=Join-Path $env:LOCALAPPDATA 'IDPhoto-Mini\updates'
New-Item -ItemType Directory -Path $dir -Force | Out-Null
$root=[IO.Path]::GetFullPath($dir)
$file=[IO.Path]::GetFullPath((Join-Path $root $env:IDPHOTO_ASSET_NAME))
if (-not $file.StartsWith($root + [IO.Path]::DirectorySeparatorChar)) { throw '安装包文件名越界' }
$part="$file.part"
$remote=[int64]0
try {
  $head=[Net.HttpWebRequest]::Create($env:IDPHOTO_INSTALLER_URL)
  $head.Method='HEAD'
  $head.Timeout=15000
  $head.UserAgent='IDPhoto-Mini-Updater/1.0'
  $headResp=$head.GetResponse()
  $remote=[int64]$headResp.ContentLength
  $headResp.Close()
} catch { $remote=[int64]0 }
if ($remote -gt 0) {
  $drive=New-Object IO.DriveInfo -ArgumentList ([IO.Path]::GetPathRoot($root))
  $need=$remote + 256MB
  if ($drive.AvailableFreeSpace -lt $need) {
    throw "磁盘空间不足：需要约 $([math]::Round($need/1MB,1)) MiB，当前可用 $([math]::Round($drive.AvailableFreeSpace/1MB,1)) MiB"
  }
}
$existing=if (Test-Path $part) { (Get-Item -LiteralPath $part).Length } else { [int64]0 }
$canResume=$existing -gt 0 -and ($remote -eq 0 -or $existing -lt $remote)
if (-not $canResume -and (Test-Path $part)) { Remove-Item -LiteralPath $part -Force }
$request=[Net.HttpWebRequest]::Create($env:IDPHOTO_INSTALLER_URL)
$request.Method='GET'
$request.Timeout=30000
$request.ReadWriteTimeout=30000
$request.UserAgent='IDPhoto-Mini-Updater/1.0'
if ($canResume) { $request.AddRange($existing) }
$response=$request.GetResponse()
$partial=($response.StatusCode -eq [Net.HttpStatusCode]::PartialContent)
$mode=if ($partial) { [IO.FileMode]::Append } else { [IO.FileMode]::Create }
$fs=[IO.File]::Open($part,$mode,[IO.FileAccess]::Write)
try { $response.GetResponseStream().CopyTo($fs) } finally { $fs.Dispose(); $response.Close() }
Move-Item -LiteralPath $part -Destination $file -Force
$sum=Join-Path $root 'SHA256SUMS'
$sig=Join-Path $root 'SHA256SUMS.sig'
Invoke-WebRequest -Uri $env:IDPHOTO_SUMS_URL -OutFile $sum -UseBasicParsing
Invoke-WebRequest -Uri $env:IDPHOTO_SUMS_SIG_URL -OutFile $sig -UseBasicParsing
$line=Get-Content -LiteralPath $sum | Where-Object { $_ -match ('\s' + [regex]::Escape($env:IDPHOTO_ASSET_NAME) + '$') } | Select-Object -First 1
if (-not $line) { throw 'SHA256SUMS 中未见安装包条目' }
$expected=($line -split '\s+')[0].ToLowerInvariant()
$actual=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
if ($expected -ne $actual) { throw "SHA256 不匹配: expected=$expected actual=$actual" }
Write-Output $file
"#;

/// 只查最新 Release 的精确完整包资产；没有资产就明确不可用，不回退。
pub fn check() -> Result<UpdateStatus> {
    let current = env!("CARGO_PKG_VERSION").to_string();
    let api_url = latest_release_api_url()?;
    let raw = powershell(
        CHECK_SCRIPT,
        &[("IDPHOTO_UPDATE_API", api_url)],
    )?;
    let value: serde_json::Value = serde_json::from_str(&raw)
        .map_err(|e| anyhow!("解析检查更新响应失败：{e}；原文：{}", snippet(&raw)))?;
    let latest = value.get("version").and_then(|v| v.as_str()).unwrap_or("").to_string();
    if !valid_version(&latest) {
        return Err(anyhow!("Release 版本号非法：{}", snippet(&latest)));
    }
    let has_asset = value.get("has_asset").and_then(|v| v.as_bool()).unwrap_or(false);
    let asset = asset_name(&latest);
    Ok(UpdateStatus {
        available: matches!(compare_versions(&current, &latest)?, Ordering::Less) && has_asset,
        current,
        latest,
        asset,
        has_asset,
        notes: value.get("notes").and_then(|v| v.as_str()).unwrap_or("").to_string(),
    })
}

fn snippet(text: &str) -> String {
    text.chars().take(160).collect()
}

/// FAM-07：用 Windows 自带 ssh-keygen 校验 SHA256SUMS 的 Ed25519 签名。
/// 直接把清单文件接到 stdin，避免 PowerShell 5.1 管道编码改变清单字节。
fn verify_sums_signature(dir: &std::path::Path) -> Result<()> {
    let allowed = dir.join("allowed_signers");
    std::fs::write(&allowed, format!("{RELEASE_ALLOWED_SIGNER}\n"))?;
    let sums = std::fs::File::open(dir.join("SHA256SUMS"))?;
    let sig = dir.join("SHA256SUMS.sig");
    let output = std::process::Command::new("ssh-keygen.exe")
        .args(["-Y", "verify", "-f"])
        .arg(&allowed)
        .args(["-I", RELEASE_SIGNER_ID, "-n", "family-release", "-s"])
        .arg(&sig)
        .arg("-")
        .stdin(std::process::Stdio::from(sums))
        .output()?;
    if !output.status.success() {
        return Err(anyhow!(
            "SHA256SUMS 签名验证失败，拒绝安装: {}",
            String::from_utf8_lossy(&output.stderr).trim()
        ));
    }
    Ok(())
}

/// 下载完整包 + SHA256 校验，返回本地安装包路径。
pub fn download_verified(version: &str) -> Result<PathBuf> {
    let asset = asset_name(version);
    let (installer_url, sums_url, sums_sig_url) = release_asset_urls(version)?;
    let raw = powershell(
        DOWNLOAD_SCRIPT,
        &[
            ("IDPHOTO_ASSET_NAME", asset),
            ("IDPHOTO_INSTALLER_URL", installer_url),
            ("IDPHOTO_SUMS_URL", sums_url),
            ("IDPHOTO_SUMS_SIG_URL", sums_sig_url),
        ],
    )?;
    if raw.is_empty() {
        return Err(anyhow!("下载安装包未返回本地路径"));
    }
    let path = PathBuf::from(raw);
    let dir = path.parent().ok_or_else(|| anyhow!("无法定位下载目录"))?;
    verify_sums_signature(dir)?;
    Ok(path)
}

const UPDATE_HELPER: &str = r#"
$ErrorActionPreference='Stop'
$installer=$env:FAMILY_INSTALLER
$appDir=$env:FAMILY_APP_DIR
$result=$env:FAMILY_UPDATE_RESULT
$exe=$env:FAMILY_APP_EXE
$health=$env:FAMILY_HEALTH_URL
$stamp=Get-Date -Format 'yyyyMMdd-HHmmss'
$backup=Join-Path $env:LOCALAPPDATA "IDPhoto-Mini\updates\backup-$stamp"
New-Item -ItemType Directory -Path $backup -Force | Out-Null
if (Test-Path (Join-Path $appDir 'app')) {
  Copy-Item (Join-Path $appDir 'app') (Join-Path $backup 'app') -Recurse -Force
}
if (Test-Path $result) { Remove-Item $result -Force }
$ok=$false
try {
  $p=Start-Process -FilePath $installer -ArgumentList '/S','/RELAUNCH' -PassThru -Wait
  if (Test-Path $result) {
    try { $j=Get-Content -LiteralPath $result -Raw | ConvertFrom-Json; $ok=[bool]$j.success } catch { $ok=$false }
  }
} catch { $ok=$false }
$healthy=$false
if ($ok) {
  for ($i=0; $i -lt 30; $i++) {
    try {
      $r=Invoke-WebRequest -UseBasicParsing -Uri $health -TimeoutSec 2
      if ($r.StatusCode -eq 200) { $healthy=$true; break }
    } catch {}
    Start-Sleep -Seconds 1
  }
}
if (-not ($ok -and $healthy)) {
  if (Test-Path (Join-Path $backup 'app')) {
    if (Test-Path (Join-Path $appDir 'app')) { Remove-Item (Join-Path $appDir 'app') -Recurse -Force }
    Copy-Item (Join-Path $backup 'app') (Join-Path $appDir 'app') -Recurse -Force
  }
  if (Test-Path $exe) { Start-Process -FilePath $exe | Out-Null }
  exit 1
}
exit 0
"#;

fn write_update_helper() -> Result<PathBuf> {
    let dir = std::env::var("LOCALAPPDATA")
        .map(PathBuf::from)
        .map_err(|_| anyhow!("LOCALAPPDATA 不可用"))?
        .join("IDPhoto-Mini")
        .join("updates");
    std::fs::create_dir_all(&dir)?;
    let path = dir.join("family_update.ps1");
    std::fs::write(&path, UPDATE_HELPER)?;
    Ok(path)
}

#[tauri::command]
pub fn check_update() -> Result<UpdateStatus, String> {
    check().map_err(|e| format!("{e:#}"))
}

#[tauri::command]
pub fn install_update(app: AppHandle, version: String) -> Result<(), String> {
    let status = check().map_err(|e| format!("{e:#}"))?;
    if status.latest != version || !status.available {
        return Err(format!("版本 {} 不是当前可用的完整包（最新 {}）", version, status.latest));
    }
    let installer = download_verified(&version).map_err(|e| format!("{e:#}"))?;
    let helper = write_update_helper().map_err(|e| format!("{e:#}"))?;
    let exe = std::env::current_exe().map_err(|e| format!("无法定位当前程序：{e}"))?;
    let app_dir = exe
        .parent()
        .ok_or_else(|| "无法定位安装目录".to_string())?
        .to_path_buf();
    let result_file = helper
        .parent()
        .unwrap_or(&app_dir)
        .join(format!("installer-result-{version}.json"));
    if let Some(parent) = result_file.parent() {
        std::fs::create_dir_all(parent).map_err(|e| format!("创建结果目录失败：{e}"))?;
    }

    // 事件必须在安装器启动/应用退出之前发完，否则将死的应用发不出去。
    let _ = app.emit("update-installing", serde_json::json!({
        "version": version,
        "message": "应用即将关闭，更新助手将校验安装结果、健康检查并在失败时自动回滚。"
    }));

    let mut cmd = std::process::Command::new("powershell.exe");
    cmd.arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-ExecutionPolicy")
        .arg("Bypass")
        .arg("-File")
        .arg(&helper)
        .env("FAMILY_INSTALLER", &installer)
        .env("FAMILY_APP_DIR", &app_dir)
        .env("FAMILY_UPDATE_RESULT", &result_file)
        .env("FAMILY_APP_EXE", &exe)
        .env("FAMILY_HEALTH_URL", "http://127.0.0.1:8765/api/status");
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        cmd.creation_flags(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP);
    }
    cmd.spawn().map_err(|e| format!("启动更新助手失败：{e}"))?;

    // 第 5 步：Windows 安装器不允许覆盖运行中的 exe，必须有序退出；
    // 第 7 步交给更新助手等待安装结果并做健康检查/回滚。
    #[cfg(windows)]
    std::process::exit(0);
    #[cfg(not(windows))]
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn installer_args_contain_silent_and_relaunch() {
        assert_eq!(installer_args(), vec!["/S", "/RELAUNCH"]);
    }

    #[test]
    fn asset_name_is_full_installer_only() {
        assert_eq!(asset_name("0.1.1"), "IDPhoto-Mini-Setup-v0.1.1.exe");
        assert!(!asset_name("0.1.1").ends_with(".zip"));
    }

    #[test]
    fn version_compare_handles_semver_triplets() {
        assert_eq!(compare_versions("0.1.0", "0.1.1").unwrap(), Ordering::Less);
        assert_eq!(compare_versions("0.2.0", "0.1.9").unwrap(), Ordering::Greater);
        assert!(compare_versions("0.1", "0.1.1").is_err());
    }

    #[test]
    fn repo_slug_filters_unsafe_characters() {
        std::env::set_var("IDPHOTO_UPDATE_REPO", "Owner/Repo'; malicious");
        assert_eq!(repo_slug(), "Owner/Repomalicious");
        std::env::remove_var("IDPHOTO_UPDATE_REPO");
        assert_eq!(repo_slug(), DEFAULT_REPO);
    }

    #[test]
    fn repo_slug_rejects_extra_path_segments() {
        std::env::set_var("IDPHOTO_UPDATE_REPO", "a/b/c");
        assert_eq!(repo_slug(), DEFAULT_REPO);
        std::env::set_var("IDPHOTO_UPDATE_REPO", "../etc/passwd");
        assert_eq!(repo_slug(), DEFAULT_REPO);
        std::env::remove_var("IDPHOTO_UPDATE_REPO");
    }

    #[test]
    fn url_whitelist_rejects_scheme_host_and_traversal() {
        let prefix = "Owner/Repo/releases/download/v1.0.0/";
        assert!(validate_https_url(
            "https://github.com/Owner/Repo/releases/download/v1.0.0/a.exe",
            GITHUB_HOST,
            prefix
        )
        .is_ok());
        assert!(validate_https_url("http://github.com/Owner/Repo/x", GITHUB_HOST, "Owner/Repo/").is_err());
        assert!(validate_https_url("https://evil.example/Owner/Repo/x", GITHUB_HOST, "Owner/Repo/").is_err());
        assert!(validate_https_url("https://github.com/../secret", GITHUB_HOST, "Owner/Repo/").is_err());
        assert!(validate_https_url(
            "https://github.com/Owner/Repo/x'; calc.exe",
            GITHUB_HOST,
            "Owner/Repo/"
        )
        .is_err());
    }

    #[test]
    fn release_asset_urls_pin_host_and_reject_bad_version() {
        // 注意：repo 由环境变量控制且测试并行执行，这里只锁定协议/主机/路径结构。
        let (installer, sums, sums_sig) = release_asset_urls("0.1.1").unwrap();
        assert!(installer.starts_with("https://github.com/"));
        assert!(installer.contains("/releases/download/v0.1.1/"));
        assert!(installer.ends_with("IDPhoto-Mini-Setup-v0.1.1.exe"));
        assert!(sums.starts_with("https://github.com/"));
        assert!(sums.ends_with("/SHA256SUMS"));
        assert!(sums_sig.ends_with("/SHA256SUMS.sig"));
        assert!(release_asset_urls("1.0").is_err());
        assert!(release_asset_urls("1.0.0-beta").is_err());
        assert!(release_asset_urls("1.0.0; rm -rf /").is_err());
    }

    #[test]
    fn release_trust_root_is_ed25519_and_helper_enforces_contract() {
        assert!(RELEASE_ALLOWED_SIGNER.starts_with("family-release-2026 ssh-ed25519 "));
        assert!(DOWNLOAD_SCRIPT.contains("SHA256SUMS.sig"));
        assert!(DOWNLOAD_SCRIPT.contains("AddRange"));
        assert!(DOWNLOAD_SCRIPT.contains("AvailableFreeSpace"));
        assert!(DOWNLOAD_SCRIPT.contains("Tls12"));
        assert!(UPDATE_HELPER.contains("FAMILY_UPDATE_RESULT"));
        assert!(UPDATE_HELPER.contains("FAMILY_HEALTH_URL"));
        assert!(UPDATE_HELPER.contains("Copy-Item"));
    }

    #[test]
    fn verifies_real_signature_when_fixture_present() {
        let Ok(dir) = std::env::var("IDPHOTO_TEST_SIG_DIR") else {
            return;
        };
        verify_sums_signature(std::path::Path::new(&dir)).expect("真实签名应通过校验");
    }

    #[test]
    fn powershell_scripts_contain_no_format_placeholders() {
        // 动态值只能经环境变量进入脚本；脚本里出现 {} / {0} 说明又回到了字符串拼接。
        assert!(!CHECK_SCRIPT.contains("{0}"));
        assert!(!DOWNLOAD_SCRIPT.contains("{0}"));
        assert!(!CHECK_SCRIPT.contains("IDPHOTO_UPDATE_REPO"));
    }

    #[test]
    fn family_update_base_accepts_https_and_loopback_only() {
        assert_eq!(
            family_normalize_base(" https://mirror.example/family/ "),
            Some("https://mirror.example/family".to_string())
        );
        assert_eq!(
            family_normalize_base("http://127.0.0.1:8080"),
            Some("http://127.0.0.1:8080".to_string())
        );
        assert!(family_normalize_base("http://evil.example").is_none());
        assert!(family_normalize_base("https://x/../y").is_none());
        assert!(family_normalize_base("https://x/a b").is_none());
        assert!(family_normalize_base("").is_none());
    }
}
