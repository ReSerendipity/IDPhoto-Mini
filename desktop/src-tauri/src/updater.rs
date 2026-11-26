//! 单一完整包更新路线：查 Release → 下载完整 NSIS exe → SHA256 校验 →
//! emit `update-installing` → `/S /RELAUNCH` 启动安装器 → 应用有序退出，安装器装完重启。
//!
//! 不引入新 Rust 依赖：HTTPS 与 SHA256 通过本机 PowerShell 完成（Windows 桌面包专用）。
//! 资产名只认精确完整安装包，不回退任何增量 zip。

use anyhow::{anyhow, Result};
use serde::Serialize;
use std::cmp::Ordering;
use std::path::PathBuf;
use tauri::{AppHandle, Emitter};

const DEFAULT_REPO: &str = "ReSerendipity/IDPhoto-Mini";
const ASSET_TEMPLATE: &str = "IDPhoto-Mini-Setup-v{version}.exe";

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
    if safe.is_empty() {
        DEFAULT_REPO.to_string()
    } else {
        safe
    }
}

fn powershell(script: &str) -> Result<String> {
    let output = std::process::Command::new("powershell.exe")
        .arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-Command")
        .arg(script)
        .output()?;
    let stdout = String::from_utf8_lossy(&output.stdout).to_string();
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr).to_string();
        return Err(anyhow!("PowerShell 失败：{} {}", stderr.trim(), stdout.trim()));
    }
    Ok(stdout.trim().to_string())
}

/// 只查最新 Release 的精确完整包资产；没有资产就明确不可用，不回退。
pub fn check() -> Result<UpdateStatus> {
    let current = env!("CARGO_PKG_VERSION").to_string();
    let script = format!(
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; \
         $r=Invoke-RestMethod -Uri 'https://api.github.com/repos/{}/releases/latest' \
         -Headers @{{'User-Agent'='IDPhoto-Mini-Updater'}}; \
         $tag=[string]$r.tag_name; $ver=$tag -replace '^v',''; \
         $asset='{}'; \
         $found=($r.assets | Where-Object {{ $_.name -eq $asset }} | Measure-Object).Count -gt 0; \
         [pscustomobject]@{{version=$ver; has_asset=$found; notes=[string]$r.body}} | ConvertTo-Json -Compress",
        repo_slug(),
        "IDPhoto-Mini-Setup-v$ver.exe"
    );
    let raw = powershell(&script)?;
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

/// 下载完整包 + SHA256 校验，返回本地安装包路径。
pub fn download_verified(version: &str) -> Result<PathBuf> {
    if !valid_version(version) {
        return Err(anyhow!("非法版本号：{}", version));
    }
    let asset = asset_name(version);
    let script = format!(
        "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; \
         $dir=Join-Path $env:LOCALAPPDATA 'IDPhoto-Mini\\updates'; \
         New-Item -ItemType Directory -Path $dir -Force | Out-Null; \
         $base='https://github.com/{0}/releases/download/v{1}'; \
         $file=Join-Path $dir '{2}'; \
         Invoke-WebRequest -Uri \"$base/{2}\" -OutFile $file -UseBasicParsing; \
         $sum=Join-Path $dir 'SHA256SUMS'; \
         Invoke-WebRequest -Uri \"$base/SHA256SUMS\" -OutFile $sum -UseBasicParsing; \
         $line=Get-Content -LiteralPath $sum | Where-Object {{ $_ -match ('\\s' + [regex]::Escape($asset) + '$') }} | Select-Object -First 1; \
         if (-not $line) {{ throw 'SHA256SUMS 中未见安装包条目' }}; \
         $expected=($line -split '\\s+')[0].ToLowerInvariant(); \
         $actual=(Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant(); \
         if ($expected -ne $actual) {{ throw \"SHA256 不匹配: expected=$expected actual=$actual\" }}; \
         Write-Output $file",
        repo_slug(), version, asset
    );
    let path = powershell(&script)?;
    if path.is_empty() {
        return Err(anyhow!("下载安装包未返回本地路径"));
    }
    Ok(PathBuf::from(path))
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

    // 事件必须在安装器启动/应用退出之前发完，否则将死的应用发不出去。
    let _ = app.emit("update-installing", serde_json::json!({
        "version": version,
        "message": "应用即将关闭，安装程序将自动完成更新并重新启动本应用。"
    }));

    let mut cmd = std::process::Command::new(&installer);
    cmd.args(installer_args());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const DETACHED_PROCESS: u32 = 0x0000_0008;
        const CREATE_NEW_PROCESS_GROUP: u32 = 0x0000_0200;
        cmd.creation_flags(DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP);
    }
    cmd.spawn().map_err(|e| format!("启动安装器失败：{e}"))?;

    // 第 5 步：Windows 安装器不允许覆盖运行中的 exe，必须有序退出；
    // 第 7 步交给带 /RELAUNCH 的安装器完成。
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
}
