"""L1/L2 更新契约：Rust 命令、前端入口、NSIS 与真实 PowerShell 助手必须成对存在。

动态用例向助手传入 fake Release JSON，不访问网络：完整集接受；缺卷/断号/缺清单拒绝；
未知 Release 资产忽略；非 HTTPS、本地主机、IP 与带凭据下载源拒绝；清单双向覆盖并校验全部文件。
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
UPDATER_SCRIPT = ROOT / "desktop/src-tauri/scripts/update-assets.ps1"
POWERSHELL = shutil.which("powershell.exe")
SETUP = "IDPhoto-Mini-Setup-v0.2.0.exe"
VOLUMES = ["IDPhoto-Mini-Data.7z.001", "IDPhoto-Mini-Data.7z.002"]
MANIFEST = "SHA256SUMS"


def read(relative: str) -> str:
    path = ROOT / relative
    assert path.is_file(), f"缺文件：{relative}"
    return path.read_text(encoding="utf-8-sig")


def fake_release() -> dict:
    names = [SETUP, *VOLUMES, MANIFEST]
    return {
        "tag_name": "v0.2.0",
        "body": "notes",
        "assets": [
            {
                "name": name,
                "browser_download_url": f"https://example.com/{name}",
                "size": 1,
            }
            for name in names
        ]
        + [
            {
                "name": "unknown.zip",
                "browser_download_url": "http://localhost/ignored",
                "size": 99,
            }
        ],
    }


def run_contract(
    release: dict,
    *,
    mode: str = "Validate",
    directory: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    if POWERSHELL is None:
        pytest.skip("Windows PowerShell is required for updater script contracts")
    command = [
        POWERSHELL,
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(UPDATER_SCRIPT),
        "-Mode",
        mode,
        "-ExpectedVersion",
        "0.2.0",
    ]
    if directory is not None:
        command.extend(["-Directory", str(directory)])
    return subprocess.run(
        command,
        input=json.dumps(release),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )


def assert_accepted(release: dict, *, directory: Path | None = None) -> dict:
    mode = "Verify" if directory is not None else "Validate"
    result = run_contract(release, mode=mode, directory=directory)
    assert result.returncode == 0, result.stderr + result.stdout
    return json.loads(result.stdout)


def assert_rejected(release: dict, *, directory: Path | None = None) -> None:
    mode = "Verify" if directory is not None else "Validate"
    result = run_contract(release, mode=mode, directory=directory)
    assert result.returncode != 0, result.stdout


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
    assert "fn installer_args()" in updater
    assert '${StrStr} $0 "$CMDLINE" "/RELAUNCH"' in nsi
    assert 'Exec \'"$INSTDIR\\${APP_EXE}"\'' in nsi
    assert "WriteUninstaller" in nsi  # 第 7 步必须在卸载器写入之后


def test_single_full_package_route() -> None:
    updater = read("desktop/src-tauri/src/updater.rs")
    assert 'ASSET_TEMPLATE: &str = "IDPhoto-Mini-Setup-v{version}.exe"' in updater
    assert 'include_str!("../scripts/update-assets.ps1")' in updater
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


def test_ci_downloads_and_verifies_complete_set_before_relaunch() -> None:
    workflow = read(".github/workflows/verify-relaunch.yml")
    assert "Resolve-ReleaseAssets" in workflow
    assert "Assert-AssetDirectory" in workflow
    assert "$patterns += '--pattern'" in workflow
    assert "ArgumentList '/S','/RELAUNCH'" in workflow


def test_complete_asset_set_is_accepted_and_unknown_release_asset_is_ignored() -> None:
    status = assert_accepted(fake_release())
    assert status["version"] == "0.2.0"
    assert status["asset"] == SETUP
    assert status["has_asset"] is True
    assert status["assets"] == [SETUP, *VOLUMES, MANIFEST]
    assert status["volumes"] == VOLUMES


@pytest.mark.parametrize("missing", [SETUP, VOLUMES[0], MANIFEST])
def test_missing_required_release_asset_is_rejected(missing: str) -> None:
    release = fake_release()
    release["assets"] = [asset for asset in release["assets"] if asset["name"] != missing]
    assert_rejected(release)


def test_gapped_volumes_are_rejected() -> None:
    release = fake_release()
    release["assets"] = [
        asset for asset in release["assets"] if asset["name"] != VOLUMES[-1]
    ]
    release["assets"].append(
        {
            "name": "IDPhoto-Mini-Data.7z.003",
            "browser_download_url": "https://example.com/003",
            "size": 1,
        }
    )
    assert_rejected(release)


def test_duplicate_setup_and_manifest_are_rejected() -> None:
    release = fake_release()
    setup = next(asset for asset in release["assets"] if asset["name"] == SETUP)
    release["assets"].append(dict(setup))
    assert_rejected(release)

    release = fake_release()
    manifest = next(asset for asset in release["assets"] if asset["name"] == MANIFEST)
    release["assets"].append(dict(manifest))
    assert_rejected(release)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/setup",
        "file:///C:/payload.exe",
        "https://localhost/setup",
        "https://service.local/setup",
        "https://127.0.0.1/setup",
        "https://10.0.0.8/setup",
        "https://user:pass@example.com/setup",
    ],
)
def test_insecure_or_local_download_urls_are_rejected(url: str) -> None:
    release = fake_release()
    release["assets"][0]["browser_download_url"] = url
    assert_rejected(release)


def test_manifest_is_bidirectional_and_all_files_are_hash_verified(tmp_path: Path) -> None:
    payloads = {SETUP: b"setup", VOLUMES[0]: b"volume one", VOLUMES[1]: b"volume two"}
    for name, payload in payloads.items():
        (tmp_path / name).write_bytes(payload)
    lines = [f"{hashlib.sha256(payload).hexdigest()}  {name}" for name, payload in payloads.items()]
    (tmp_path / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    assert assert_accepted(fake_release(), directory=tmp_path)["verified"] is True

    (tmp_path / VOLUMES[1]).write_bytes(b"tampered")
    assert_rejected(fake_release(), directory=tmp_path)
    (tmp_path / VOLUMES[1]).write_bytes(payloads[VOLUMES[1]])

    (tmp_path / MANIFEST).unlink()
    assert_rejected(fake_release(), directory=tmp_path)

    (tmp_path / MANIFEST).write_text(
        "\n".join(lines) + f"\n{'0' * 64}  unknown.exe\n", encoding="utf-8"
    )
    assert_rejected(fake_release(), directory=tmp_path)

    (tmp_path / MANIFEST).write_text("\n".join(lines) + "\n", encoding="utf-8")
    (tmp_path / "unexpected.exe").write_bytes(b"unknown")
    assert_rejected(fake_release(), directory=tmp_path)
