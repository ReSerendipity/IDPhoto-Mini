//! 单一完整包更新路线：查 Release → 流式下载 Setup + 连续 Data 分卷 + SHA256SUMS →
//! 逐文件校验 → emit `update-installing` → `/S /RELAUNCH` 启动安装器 → 应用退出。
//!
//! PowerShell 助手在编译期嵌入可执行文件；安装态不依赖源码目录。
//! 资产名只认唯一精确完整安装包、唯一 SHA256SUMS 与连续 IDPhoto-Mini-Data.7z.001..NNN。

use anyhow::{anyhow, Context, Result};
use serde::Serialize;
use std::cmp::Ordering;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::{Mutex, OnceLock};
use tauri::{AppHandle, Emitter};

const DEFAULT_REPO: &str = "ReSerendipity/IDPhoto-Mini";
const ASSET_TEMPLATE: &str = "IDPhoto-Mini-Setup-v{version}.exe";
const UPDATE_SCRIPT: &str = include_str!("../scripts/update-assets.ps1");
static UPDATE_SCRIPT_PATH: OnceLock<PathBuf> = OnceLock::new();
static UPDATE_SCRIPT_LOCK: Mutex<()> = Mutex::new(());

#[derive(Debug, Clone, Serialize)]
pub struct UpdateStatus {
    pub available: bool,
    pub current: String,
    pub latest: String,
    /// 兼容旧前端：始终是唯一 Setup 的精确文件名。
    pub asset: String,
    pub has_asset: bool,
    /// 完整资产集：Setup、全部数据分卷、SHA256SUMS。
    pub assets: Vec<String>,
    /// 连续数据分卷，供前端展示完整包规模。
    pub volumes: Vec<String>,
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
        && parts
            .iter()
            .all(|p| !p.is_empty() && p.bytes().all(|b| b.is_ascii_digit()))
}

pub fn compare_versions(current: &str, latest: &str) -> Result<Ordering> {
    if !valid_version(current) || !valid_version(latest) {
        return Err(anyhow!(
            "版本号必须是三段数字：current={current} latest={latest}"
        ));
    }
    let parse = |v: &str| -> Result<Vec<u64>> {
        v.split('.')
            .map(|part| {
                part.parse::<u64>()
                    .map_err(|e| anyhow!("版本号超出支持范围：{part}（{e}）"))
            })
            .collect()
    };
    Ok(parse(current)?.cmp(&parse(latest)?))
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

fn update_script_path() -> Result<PathBuf> {
    let _guard = UPDATE_SCRIPT_LOCK
        .lock()
        .map_err(|_| anyhow!("更新脚本锁已中毒"))?;
    if let Some(path) = UPDATE_SCRIPT_PATH.get() {
        return Ok(path.clone());
    }
    let path =
        std::env::temp_dir().join(format!("idphoto-mini-updater-{}.ps1", std::process::id()));
    std::fs::write(&path, UPDATE_SCRIPT).context("写入内嵌更新脚本失败")?;
    let _ = UPDATE_SCRIPT_PATH.set(path.clone());
    Ok(path)
}

fn run_updater_script(args: &[&str], input: &str) -> Result<String> {
    let script = update_script_path()?;
    let mut command = Command::new("powershell.exe");
    command
        .arg("-NoProfile")
        .arg("-NonInteractive")
        .arg("-ExecutionPolicy")
        .arg("Bypass")
        .arg("-File")
        .arg(&script)
        .args(args)
        .stdout(Stdio::piped())
        .stderr(Stdio::piped());
    if !input.is_empty() {
        command.stdin(Stdio::piped());
    }
    let mut child = command.spawn().context("启动 PowerShell 更新助手失败")?;
    if let Some(mut stdin) = child.stdin.take() {
        stdin
            .write_all(input.as_bytes())
            .context("向更新助手传递 Release JSON 失败")?;
    }
    let output = child
        .wait_with_output()
        .context("等待 PowerShell 更新助手失败")?;
    let stdout = String::from_utf8_lossy(&output.stdout).trim().to_string();
    if !output.status.success() {
        let stderr = String::from_utf8_lossy(&output.stderr);
        return Err(anyhow!("更新助手失败：{} {}", stderr.trim(), stdout));
    }
    Ok(stdout)
}

fn json_string_list(value: &serde_json::Value, key: &str) -> Result<Vec<String>> {
    value
        .get(key)
        .and_then(serde_json::Value::as_array)
        .map(|items| {
            items
                .iter()
                .filter_map(serde_json::Value::as_str)
                .map(str::to_string)
                .collect()
        })
        .ok_or_else(|| anyhow!("检查更新响应缺少 {key} 列表"))
}

/// 检查最新 Release，并验证唯一 Setup、连续数据分卷、唯一 SHA256SUMS 与安全下载 URL。
pub fn check() -> Result<UpdateStatus> {
    let current = env!("CARGO_PKG_VERSION").to_string();
    let repo = repo_slug();
    let raw = run_updater_script(&["-Mode", "Check", "-RepoSlug", &repo], "")?;
    let value: serde_json::Value = serde_json::from_str(&raw)
        .map_err(|e| anyhow!("解析检查更新响应失败：{e}；原文：{}", snippet(&raw)))?;
    let latest = value
        .get("version")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_string();
    if !valid_version(&latest) {
        return Err(anyhow!("Release 版本号非法：{}", snippet(&latest)));
    }
    let has_asset = value
        .get("has_asset")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let assets = json_string_list(&value, "assets")?;
    let volumes = json_string_list(&value, "volumes")?;
    let asset = assets
        .iter()
        .find(|name| name.as_str() == asset_name(&latest))
        .cloned()
        .ok_or_else(|| anyhow!("Release 缺少唯一完整安装包 {}", asset_name(&latest)))?;
    Ok(UpdateStatus {
        available: matches!(compare_versions(&current, &latest)?, Ordering::Less) && has_asset,
        current,
        latest,
        asset,
        has_asset,
        assets,
        volumes,
        notes: value
            .get("notes")
            .and_then(|v| v.as_str())
            .unwrap_or("")
            .to_string(),
    })
}

fn snippet(text: &str) -> String {
    text.chars().take(160).collect()
}

fn updates_root() -> Result<PathBuf> {
    if let Some(path) = std::env::var_os("IDPHOTO_UPDATES_DIR").filter(|v| !v.is_empty()) {
        return Ok(PathBuf::from(path));
    }
    let local = std::env::var_os("LOCALAPPDATA")
        .filter(|v| !v.is_empty())
        .ok_or_else(|| anyhow!("LOCALAPPDATA 未设置，无法定位更新目录"))?;
    Ok(PathBuf::from(local).join("IDPhoto-Mini").join("updates"))
}

/// 下载完整资产集到同一版本目录；全部流式落盘、临时改名并按清单校验后才返回 Setup。
pub fn download_verified(version: &str) -> Result<PathBuf> {
    if !valid_version(version) {
        return Err(anyhow!("非法版本号：{}", version));
    }
    let root = updates_root()?;
    let root = root.to_string_lossy().into_owned();
    let repo = repo_slug();
    let raw = run_updater_script(
        &[
            "-Mode",
            "Download",
            "-ExpectedVersion",
            version,
            "-RepoSlug",
            &repo,
            "-OutputRoot",
            &root,
        ],
        "",
    )?;
    let value: serde_json::Value = serde_json::from_str(&raw)
        .map_err(|e| anyhow!("解析下载结果失败：{e}；原文：{}", snippet(&raw)))?;
    let installer = value
        .get("path")
        .and_then(|v| v.as_str())
        .map(PathBuf::from)
        .filter(|path| path.is_file())
        .ok_or_else(|| anyhow!("完整资产集校验后未返回本地安装包"))?;
    if installer.file_name().and_then(|name| name.to_str()) != Some(asset_name(version).as_str())
        || installer
            .parent()
            .and_then(Path::file_name)
            .and_then(|name| name.to_str())
            != Some(version)
    {
        return Err(anyhow!(
            "安装包路径不符合版本目录契约：{}",
            installer.display()
        ));
    }
    Ok(installer)
}

#[tauri::command]
pub fn check_update() -> Result<UpdateStatus, String> {
    check().map_err(|e| format!("{e:#}"))
}

#[tauri::command]
pub fn install_update(app: AppHandle, version: String) -> Result<(), String> {
    let status = check().map_err(|e| format!("{e:#}"))?;
    if status.latest != version || !status.available {
        return Err(format!(
            "版本 {} 不是当前可用的完整包（最新 {}）",
            version, status.latest
        ));
    }
    // install_update 不接收前端 URL；下载阶段重新获取并验证同一 Release。
    let installer = download_verified(&version).map_err(|e| format!("{e:#}"))?;

    // 事件必须在安装器启动/应用退出之前发完，否则将死的应用发不出去。
    app.emit(
        "update-installing",
        serde_json::json!({
            "version": version,
            "message": "应用即将关闭，安装程序将自动完成更新并重新启动本应用。"
        }),
    )
    .map_err(|e| format!("发送更新安装事件失败：{e}"))?;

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

    // Windows 安装器不允许覆盖运行中的 exe，必须退出；第 7 步交给 /RELAUNCH。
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
        assert_eq!(
            compare_versions("0.2.0", "0.1.9").unwrap(),
            Ordering::Greater
        );
        assert!(compare_versions("0.1", "0.1.1").is_err());
        assert!(compare_versions("999999999999999999999999.0.0", "0.1.0").is_err());
    }

    #[test]
    fn repo_slug_filters_unsafe_characters() {
        std::env::set_var("IDPHOTO_UPDATE_REPO", "Owner/Repo'; malicious");
        assert_eq!(repo_slug(), "Owner/Repomalicious");
        std::env::remove_var("IDPHOTO_UPDATE_REPO");
        assert_eq!(repo_slug(), DEFAULT_REPO);
    }

    #[cfg(windows)]
    fn release_fixture() -> serde_json::Value {
        serde_json::json!({
            "tag_name": "v0.2.0",
            "body": "notes",
            "assets": [
                {"name":"IDPhoto-Mini-Setup-v0.2.0.exe","browser_download_url":"https://example.com/setup","size":5},
                {"name":"IDPhoto-Mini-Data.7z.001","browser_download_url":"https://example.com/001","size":0},
                {"name":"IDPhoto-Mini-Data.7z.002","browser_download_url":"https://example.com/002","size":0},
                {"name":"SHA256SUMS","browser_download_url":"https://example.com/sums","size":1},
                {"name":"unknown.zip","browser_download_url":"http://localhost/ignored","size":99}
            ]
        })
    }

    #[cfg(windows)]
    fn validate_release(release: &serde_json::Value) -> Result<serde_json::Value> {
        let input = serde_json::to_string(release)?;
        let raw = run_updater_script(&["-Mode", "Validate", "-ExpectedVersion", "0.2.0"], &input)?;
        Ok(serde_json::from_str(&raw)?)
    }

    #[cfg(windows)]
    #[test]
    fn script_contract_accepts_complete_set_and_ignores_unknown_assets() {
        let status = validate_release(&release_fixture()).unwrap();
        assert_eq!(status["version"], "0.2.0");
        assert_eq!(status["assets"].as_array().unwrap().len(), 4);
        assert_eq!(status["volumes"].as_array().unwrap().len(), 2);
        assert!(status["assets"]
            .as_array()
            .unwrap()
            .iter()
            .all(|name| name != "unknown.zip"));
    }

    #[cfg(windows)]
    #[test]
    fn script_contract_rejects_missing_setup_volumes_or_manifest() {
        for missing in [
            "IDPhoto-Mini-Setup-v0.2.0.exe",
            "IDPhoto-Mini-Data.7z.001",
            "SHA256SUMS",
        ] {
            let mut release = release_fixture();
            release["assets"] = serde_json::Value::Array(
                release["assets"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .filter(|asset| asset["name"] != missing)
                    .cloned()
                    .collect(),
            );
            assert!(
                validate_release(&release).is_err(),
                "accepted missing {missing}"
            );
        }
    }

    #[cfg(windows)]
    #[test]
    fn script_contract_rejects_gapped_and_duplicate_assets() {
        let mut release = release_fixture();
        release["assets"]
            .as_array_mut()
            .unwrap()
            .retain(|asset| asset["name"] != "IDPhoto-Mini-Data.7z.002");
        release["assets"]
            .as_array_mut()
            .unwrap()
            .push(serde_json::json!({
                "name":"IDPhoto-Mini-Data.7z.003",
                "browser_download_url":"https://example.com/003",
                "size":0
            }));
        assert!(validate_release(&release).is_err());

        let mut release = release_fixture();
        let setup = release["assets"][0].clone();
        release["assets"].as_array_mut().unwrap().push(setup);
        assert!(validate_release(&release).is_err());
    }

    #[cfg(windows)]
    #[test]
    fn script_contract_rejects_insecure_and_local_urls() {
        for url in [
            "http://example.com/setup",
            "file:///C:/payload.exe",
            "https://localhost/setup",
            "https://127.0.0.1/setup",
            "https://10.0.0.8/setup",
            "https://user:pass@example.com/setup",
        ] {
            let mut release = release_fixture();
            release["assets"][0]["browser_download_url"] =
                serde_json::Value::String(url.to_string());
            assert!(validate_release(&release).is_err(), "accepted URL {url}");
        }
    }

    #[cfg(windows)]
    #[test]
    fn script_contract_verifies_every_file_and_rejects_hash_mismatch() {
        let unique = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let dir = std::env::temp_dir().join(format!(
            "idphoto-updater-test-{}-{unique}",
            std::process::id()
        ));
        std::fs::create_dir_all(&dir).unwrap();
        let empty_hash = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855";
        let names = [
            "IDPhoto-Mini-Setup-v0.2.0.exe",
            "IDPhoto-Mini-Data.7z.001",
            "IDPhoto-Mini-Data.7z.002",
            "SHA256SUMS",
        ];
        for name in names {
            if name != "SHA256SUMS" {
                std::fs::write(dir.join(name), b"").unwrap();
            }
        }
        let manifest = names
            .iter()
            .filter(|name| **name != "SHA256SUMS")
            .map(|name| format!("{empty_hash}  {name}\n"))
            .collect::<String>();
        std::fs::write(dir.join("SHA256SUMS"), &manifest).unwrap();
        let input = serde_json::to_string(&release_fixture()).unwrap();
        let dir_text = dir.to_string_lossy().into_owned();
        let args = [
            "-Mode",
            "Verify",
            "-ExpectedVersion",
            "0.2.0",
            "-Directory",
            &dir_text,
        ];
        assert!(run_updater_script(&args, &input).is_ok());

        std::fs::write(
            dir.join("SHA256SUMS"),
            format!("{}  IDPhoto-Mini-Setup-v0.2.0.exe\n", "0".repeat(64)),
        )
        .unwrap();
        assert!(run_updater_script(&args, &input).is_err());
        std::fs::remove_file(dir.join("SHA256SUMS")).unwrap();
        assert!(run_updater_script(&args, &input).is_err());
        let _ = std::fs::remove_dir_all(&dir);
    }
}
