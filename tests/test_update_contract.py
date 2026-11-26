"""L1 静态契约：Rust 传参 ↔ NSIS 检测 ↔ 前端提示三处必须成对存在。

同时钉住单一完整包路线：只认完整 exe，不回退增量 zip / 原子换载。
"""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def read(relative: str) -> str:
    path = ROOT / relative
    assert path.is_file(), f"缺文件：{relative}"
    return path.read_text(encoding="utf-8-sig")


def test_rust_updater_registers_commands() -> None:
    main_rs = read("desktop/src-tauri/src/main.rs")
    build_rs = read("desktop/src-tauri/build.rs")
    capabilities = read("desktop/src-tauri/capabilities/main.json")
    assert "mod updater;" in main_rs
    assert "updater::check_update" in main_rs
    assert "updater::install_update" in main_rs
    assert '"check_update"' in build_rs and '"install_update"' in build_rs
    assert "allow-check-update" in capabilities
    assert "allow-install-update" in capabilities


def test_relaunch_contract_is_paired() -> None:
    updater = read("desktop/src-tauri/src/updater.rs")
    nsi = read("scripts/installer/setup.nsi")
    assert '"/S"' in updater and '"/RELAUNCH"' in updater
    assert 'fn installer_args()' in updater
    assert '${StrStr} $0 "$CMDLINE" "/RELAUNCH"' in nsi
    assert 'Exec \'"$INSTDIR\\${APP_EXE}"\'' in nsi
    assert "WriteUninstaller" in nsi  # 第 7 步必须在卸载器写入之后


def test_single_full_package_route() -> None:
    updater = read("desktop/src-tauri/src/updater.rs")
    assert 'ASSET_TEMPLATE: &str = "IDPhoto-Mini-Setup-v{version}.exe"' in updater
    assert ".zip" not in updater.split("fn check()")[0]  # 资产模板段无增量回退
    for rel in ("README.md", "docs/ADR-CLI-AND-UPDATE.md"):
        text = read(rel)
        assert "完整包" in text or "完整安装包" in text


def test_frontend_listens_update_installing() -> None:
    for rel in ("desktop/src/index.html", "static/index.html"):
        text = read(rel)
        assert "update-installing" in text, rel
        assert "check_update" in text, rel
        assert "install_update" in text, rel


def test_no_incremental_update_route() -> None:
    for rel in (
        "desktop/src-tauri/src/main.rs",
        "desktop/src-tauri/src/updater.rs",
        "static/index.html",
        "scripts/build_desktop_bundle.ps1",
    ):
        text = read(rel).lower()
        assert "shell-update" not in text
        assert "原子换载" not in text
