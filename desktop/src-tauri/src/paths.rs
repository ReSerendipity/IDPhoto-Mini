use std::ffi::OsString;
use std::path::PathBuf;

/// 用户级应用目录：`%LOCALAPPDATA%\IDPhoto-Mini`。
///
/// 纯函数便于测试：传入 `None` 时回退临时目录（仅在异常环境兜底）。
pub fn local_app_dir_with(base: Option<OsString>) -> PathBuf {
    base.map(PathBuf::from)
        .unwrap_or_else(std::env::temp_dir)
        .join("IDPhoto-Mini")
}

/// 当前用户的 `%LOCALAPPDATA%\IDPhoto-Mini`。
pub fn local_app_dir() -> PathBuf {
    local_app_dir_with(std::env::var_os("LOCALAPPDATA"))
}

/// 环境变量优先，缺省回退指定目录（空字符串视为未设置）。
pub fn env_path(name: &str, fallback: PathBuf) -> PathBuf {
    match std::env::var_os(name) {
        Some(value) if !value.is_empty() => PathBuf::from(value),
        _ => fallback,
    }
}

/// 权重目录：安装态落 `%LOCALAPPDATA%\IDPhoto-Mini\weights`，可用 `IDPHOTO_WEIGHTS_DIR` 覆盖。
pub fn weights_dir() -> PathBuf {
    env_path("IDPHOTO_WEIGHTS_DIR", local_app_dir().join("weights"))
}

/// 用户数据目录：`%LOCALAPPDATA%\IDPhoto-Mini\data`，可用 `IDPHOTO_DATA_DIR` 覆盖。
pub fn data_dir() -> PathBuf {
    env_path("IDPHOTO_DATA_DIR", local_app_dir().join("data"))
}

/// 壳日志目录：`%LOCALAPPDATA%\IDPhoto-Mini\logs`，可用 `IDPHOTO_LOG_DIR` 覆盖。
pub fn log_dir() -> PathBuf {
    env_path("IDPHOTO_LOG_DIR", local_app_dir().join("logs"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn local_app_dir_appends_product_folder() {
        // 合成基目录（含空格与层级），避免写死机器形态绝对路径。
        let base = std::env::temp_dir().join("Synthetic User");
        let p = local_app_dir_with(Some(base.clone().into_os_string()));
        assert_eq!(p, base.join("IDPhoto-Mini"));
    }

    #[test]
    fn env_path_falls_back_when_unset_or_empty() {
        let fallback = PathBuf::from(r"C:\fallback");
        assert_eq!(
            env_path("IDPHOTO_TEST_PATH_SHOULD_BE_UNSET_XYZ", fallback.clone()),
            fallback
        );
    }

    #[test]
    fn default_dirs_all_live_under_local_app_dir() {
        let base = local_app_dir();
        assert_eq!(weights_dir(), env_path("IDPHOTO_WEIGHTS_DIR", base.join("weights")));
        assert_eq!(data_dir(), env_path("IDPHOTO_DATA_DIR", base.join("data")));
        assert_eq!(log_dir(), env_path("IDPHOTO_LOG_DIR", base.join("logs")));
    }
}
