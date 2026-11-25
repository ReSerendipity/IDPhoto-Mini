"""IDPhoto-Mini 浏览器真实链路验收脚本。

阶段 A（--prepare-only）只验证 NOT_READY 页面语义与批量/JPEG/自定义尺寸的准备条件，
不触发任何推理；真实阶段通过页面控件上传、检测、制作、下载并校验产物与缩略预览。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

PROJECT = "IDPhoto-Mini"
DEFAULT_PORT = 8871
VIEWPORT = {"width": 1440, "height": 1000}


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="IDPhoto-Mini 浏览器验收（--prepare-only 只验证 NOT_READY 语义）"
    )
    parser.add_argument("--base-url", default=f"http://127.0.0.1:{DEFAULT_PORT}")
    parser.add_argument(
        "--input",
        default="results/real-20261124-223930/input.jpg",
        help="真实阶段的人像样本；--prepare-only 可省略（脚本自造两张合成样本）",
    )
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--timeout", type=float, default=900.0, help="秒；默认 900")
    parser.add_argument(
        "--prepare-only",
        action="store_true",
        help="只验证页面状态、文件输入与按钮禁用语义，禁止触发真实任务",
    )
    return parser.parse_args(argv)


def write_json(path: Path, payload) -> None:
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def validate_screenshot(path: Path, viewport: dict) -> dict:
    from PIL import Image, ImageStat

    image = Image.open(path).convert("RGB")
    stat = ImageStat.Stat(image)
    stddev = sum(stat.stddev) / 3.0
    ok = image.size == (viewport["width"], viewport["height"]) and stddev > 3.0
    return {"file": path.name, "size": list(image.size), "stddev": round(stddev, 2), "ok": ok}


def make_sample(path: Path, width: int = 600, height: int = 800) -> Path:
    """准备阶段自造人像样本：不下载、不触发推理，只给页面 file input 用。"""

    from PIL import Image, ImageDraw

    img = Image.new("RGB", (width, height), (205, 205, 205))
    d = ImageDraw.Draw(img)
    d.ellipse([width * 0.30, height * 0.14, width * 0.70, height * 0.52], fill=(70, 70, 70))
    d.polygon(
        [(width * 0.18, height), (width * 0.22, height * 0.72),
         (width * 0.78, height * 0.72), (width * 0.82, height)],
        fill=(50, 50, 50),
    )
    img.save(path, format="PNG")
    return path


def main(argv=None) -> int:
    args = parse_args(argv)
    base = args.base_url.rstrip("/")
    parsed_base = urlparse(base)
    host, port = parsed_base.hostname, parsed_base.port

    input_path = Path(args.input).expanduser().resolve()
    if not args.prepare_only and not input_path.is_file():
        print(f"[blocked] 样本不存在：{input_path}", file=sys.stderr)
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = "browser-prep" if args.prepare_only else "browser-real"
    out_dir = Path(args.output_dir) if args.output_dir else Path("results") / f"{prefix}-{stamp}"
    out_dir.mkdir(parents=True, exist_ok=True)

    samples: list[Path] = []
    if args.prepare_only:
        sample_dir = out_dir / "samples"
        sample_dir.mkdir(exist_ok=True)
        samples = [
            make_sample(sample_dir / "batch-01.png", 600, 800),
            make_sample(sample_dir / "batch-02.png", 560, 720),
        ]
        input_path = samples[0]
    if not input_path.is_file():
        print(f"[blocked] 样本不存在：{input_path}", file=sys.stderr)
        return 2

    try:
        from playwright.sync_api import sync_playwright
    except Exception as exc:  # noqa: BLE001
        print(f"[blocked] Playwright 不可用：{exc}", file=sys.stderr)
        return 2

    started = now_iso()
    t0 = time.time()
    checks = {
        "status_ready": False,
        "status_not_ready": False,
        "file_upload_preview": False,
        "buttons_disabled_in_not_ready": False,
        "notready_banner_visible": False,
        "batch_input_multiple": False,
        "batch_two_files_selected": False,
        "jpeg_option_present": False,
        "jpeg_selection_effective": False,
        "custom_size_inputs_present": False,
        "custom_size_spec_effective": False,
        "no_job_created": False,
        "no_third_party_requests": False,
        "screenshots_valid": False,
        "real_job_started": False,
        "terminal_success": False,
        "result_visible": False,
        "thumb_visible": False,
        "zip_link_visible": False,
        "download_nonempty": False,
        "artifact_valid": False,
        "no_demo": False,
    }
    console_lines: list[str] = []
    page_errors: list[str] = []
    network: list[dict] = []
    screenshots: list[dict] = []
    artifacts: dict = {}
    status_payload: dict = {}
    error_msg = ""

    with sync_playwright() as pw:
        try:
            browser = pw.chromium.launch(channel="msedge", headless=True)
        except Exception as exc:  # noqa: BLE001
            print(f"[blocked] 无法启动系统 Edge：{exc}", file=sys.stderr)
            return 2

        ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True, locale="zh-CN")
        page = ctx.new_page()
        page.on("console", lambda m: console_lines.append(f"[{m.type}] {m.text}"))
        page.on("pageerror", lambda e: page_errors.append(str(e)))
        page.on("response", lambda r: network.append(
            {"method": r.request.method, "url": r.url, "status": r.status,
             "resource_type": r.request.resource_type}
        ))

        def same_origin(url: str) -> bool:
            p = urlparse(url)
            if p.scheme not in ("http", "https"):
                return True
            return (p.hostname in ("127.0.0.1", "localhost", "::1")) and p.port == port

        def shot(name: str) -> None:
            path = out_dir / name
            page.screenshot(path=str(path), full_page=False)
            screenshots.append(validate_screenshot(path, VIEWPORT))

        try:
            resp = ctx.request.get(f"{base}/api/status", timeout=30_000)
            status_payload = resp.json()
        except Exception as exc:  # noqa: BLE001
            print(f"[blocked] 状态端点不可用：{exc}", file=sys.stderr)
            browser.close()
            return 2

        ready = bool(status_payload.get("ready"))
        checks["status_ready"] = ready
        checks["status_not_ready"] = not ready

        if args.prepare_only and ready:
            error_msg = "准备阶段要求 NOT_READY 开发模式，但 /api/status 返回 ready=true"
        if not args.prepare_only and not ready:
            print("[blocked] 真实阶段要求 READY，当前 NOT_READY", file=sys.stderr)
            browser.close()
            return 2

        page.goto(base + "/", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_function(
            "document.getElementById('statusBadge').textContent.indexOf('检测中') === -1",
            timeout=30_000,
        )
        title = page.title()
        layout = page.evaluate(
            "(() => { const m = document.querySelector('main'); const r = m ? m.getBoundingClientRect() : null;"
            " return { title: document.title, scrollWidth: document.documentElement.scrollWidth,"
            " innerWidth: window.innerWidth, mainWidth: r ? r.width : 0, mainHeight: r ? r.height : 0,"
            " mainRight: r ? r.right : 0 }; })()"
        )
        badge_text = page.locator("#statusBadge").inner_text()
        banner_visible = page.evaluate(
            "getComputedStyle(document.getElementById('banner')).display !== 'none'"
        )
        banner_text = page.locator("#banner").inner_text() if banner_visible else ""
        detect_disabled = page.locator("#detectBtn").is_disabled()
        render_disabled = page.locator("#renderBtn").is_disabled()

        no_overflow = layout["scrollWidth"] <= layout["innerWidth"] + 1
        main_ok = layout["mainWidth"] > 0 and layout["mainHeight"] > 0 and layout["mainRight"] <= layout["innerWidth"] + 1
        checks["no_demo"] = "DEMO" not in badge_text and "DEMO" not in banner_text

        if args.prepare_only:
            checks["notready_banner_visible"] = banner_visible and "NOT_READY" in banner_text
            checks["buttons_disabled_in_not_ready"] = detect_disabled and render_disabled
            shot("01-notready.png")
        else:
            if not badge_text.startswith("READY"):
                error_msg = f"页面状态徽标非 READY：{badge_text}"
            shot("01-ready.png")

        # 通过页面原生 file input 选择样本（不点击任何推理按钮）
        page.set_input_files("#fileInput", str(input_path))
        page.wait_for_selector("#canvasWrap", state="visible", timeout=30_000)
        canvas = page.evaluate(
            "(() => { const c = document.getElementById('cv'); return [c.width, c.height]; })()"
        )
        message_text = page.locator("#msg").inner_text()
        checks["file_upload_preview"] = (
            canvas[0] > 0 and canvas[1] > 0 and "已载入" in message_text
        )

        if args.prepare_only:
            shot("02-preview-notready.png")
            # 批量：一次选 2 个文件，只载入预览，不创建任务
            page.set_input_files("#fileInput", [str(p) for p in samples])
            page.wait_for_function(
                "document.getElementById('msg').textContent.indexOf('已载入 2 个文件') !== -1",
                timeout=30_000,
            )
            checks["batch_two_files_selected"] = True
            checks["batch_input_multiple"] = page.evaluate(
                "document.getElementById('fileInput').multiple === true"
            )
            # JPEG 选项与其选中态
            fmt_values = page.evaluate(
                "[...document.getElementById('format').options].map(o => o.value)"
            )
            checks["jpeg_option_present"] = "jpeg" in fmt_values
            page.select_option("#format", "jpeg")
            checks["jpeg_selection_effective"] = page.input_value("#format") == "jpeg"
            # 自定义像素尺寸输入与其换算结果
            bounds = page.evaluate(
                "(() => { const w = document.getElementById('customW'),"
                " h = document.getElementById('customH');"
                " return { w: !!w, h: !!h, min: w && w.min, max: w && w.max }; })()"
            )
            checks["custom_size_inputs_present"] = bool(
                bounds["w"] and bounds["h"] and bounds["min"] == "16" and bounds["max"] == "8000"
            )
            page.fill("#customW", "300")
            page.fill("#customH", "400")
            checks["custom_size_spec_effective"] = page.evaluate("currentSizeSpec()") == "px:300x400"
            shot("03-batch-options-notready.png")
            posts = [n for n in network if n["method"] == "POST"
                     and ("/api/render" in n["url"] or "/api/detect" in n["url"])]
            job_stage = page.locator("#jobStage").inner_text().strip()
            checks["no_job_created"] = (not posts) and not job_stage
        else:
            page.click("#detectBtn")
            page.wait_for_function(
                "(() => { const t = document.getElementById('msg').textContent || '';"
                " return t.indexOf('检测到') !== -1 || t.indexOf('无法自动定位') !== -1; })()",
                timeout=int(args.timeout * 1000),
            )
            shot("02-detected.png")
            page.click("#renderBtn")
            checks["real_job_started"] = True
            page.wait_for_function(
                "(() => { const t = document.getElementById('jobStage').textContent || '';"
                " return t.indexOf('完成') === 0; })()",
                timeout=int(args.timeout * 1000),
            )
            checks["terminal_success"] = True
            page.wait_for_selector("#results a.dl", state="visible", timeout=60_000)
            checks["result_visible"] = True
            page.wait_for_selector("#results img.thumb", state="visible", timeout=60_000)
            page.wait_for_function(
                "[...document.querySelectorAll('#results img.thumb')]"
                ".every(i => i.complete && i.naturalWidth > 0)",
                timeout=60_000,
            )
            checks["thumb_visible"] = page.evaluate(
                "(() => { const i = document.querySelector('#results img.thumb');"
                " return !!i && i.naturalWidth > 0; })()"
            )
            checks["zip_link_visible"] = page.evaluate(
                "!!document.querySelector('#results .zipbar a.dl')"
            )
            shot("03-done.png")
            with page.expect_download(timeout=60_000) as download_info:
                page.click("#results a.dl")
            download = download_info.value
            target = out_dir / (download.suggested_filename or "idphoto.png")
            download.save_as(str(target))
            size = target.stat().st_size
            checks["download_nonempty"] = size > 0
            artifacts = {
                "file": target.name,
                "bytes": size,
                "sha256": sha256_file(target),
            }
            try:
                from PIL import Image

                with Image.open(target) as img:
                    dpi = img.info.get("dpi")
                    artifacts["width"], artifacts["height"] = img.size
                    artifacts["dpi"] = list(dpi) if dpi else None
                    checks["artifact_valid"] = (
                        img.size == (295, 413)
                        and dpi is not None
                        and abs(float(dpi[0]) - 300) <= 1
                        and abs(float(dpi[1]) - 300) <= 1
                    )
            except Exception as exc:  # noqa: BLE001
                error_msg = error_msg or f"产物校验失败：{exc}"

        third_party = [n for n in network if not same_origin(n["url"])]
        checks["no_third_party_requests"] = not third_party
        checks["screenshots_valid"] = all(s["ok"] for s in screenshots) and bool(screenshots)
        if not no_overflow:
            error_msg = error_msg or "页面存在横向溢出，截图右缘可能被裁切"
        if not main_ok:
            error_msg = error_msg or "页面主体不可见"

        ctx.close()
        browser.close()

    if args.prepare_only:
        required = ["status_not_ready", "notready_banner_visible",
                    "buttons_disabled_in_not_ready", "file_upload_preview",
                    "batch_input_multiple", "batch_two_files_selected",
                    "jpeg_option_present", "jpeg_selection_effective",
                    "custom_size_inputs_present", "custom_size_spec_effective",
                    "no_job_created"]
    else:
        required = ["status_ready", "no_demo", "file_upload_preview",
                    "real_job_started", "terminal_success", "result_visible",
                    "thumb_visible", "download_nonempty", "artifact_valid"]
    ok = bool(error_msg == "") and all(checks[k] for k in required) and checks["screenshots_valid"] \
        and checks["no_third_party_requests"]

    finished = now_iso()
    acceptance = {
        "project": PROJECT,
        "base_url": base,
        "started_at": started,
        "finished_at": finished,
        "prepare_only": bool(args.prepare_only),
        "browser": {"channel": "msedge", "headless": True, "viewport": VIEWPORT},
        "input": {"path": str(input_path), "bytes": input_path.stat().st_size,
                  "sha256": sha256_file(input_path)},
        "samples": [
            {"path": str(p), "bytes": p.stat().st_size, "sha256": sha256_file(p)}
            for p in samples
        ],
        "checks": checks,
        "artifacts": artifacts,
        "screenshots": screenshots,
        "service_log": "见 console.log 与服务端日志",
        "ok": ok,
        "error": error_msg,
    }
    metrics = {
        "project": PROJECT,
        "mode": "prepare-only" if args.prepare_only else "real",
        "base_url": base,
        "port": port,
        "duration_s": round(time.time() - t0, 2),
        "status_payload": status_payload,
        "badge": badge_text,
        "layout": layout,
        "requests": len(network),
        "third_party_requests": len(third_party),
        "exit_code": 0 if ok else 1,
    }
    write_json(out_dir / "acceptance.json", acceptance)
    write_json(out_dir / "metrics.json", metrics)
    write_json(out_dir / "network.json", network)
    (out_dir / "console.log").write_text("\n".join(console_lines), encoding="utf-8")
    (out_dir / "pageerror.log").write_text("\n".join(page_errors), encoding="utf-8")

    print(f"[{PROJECT}] {'OK' if ok else 'FAIL'} -> {out_dir}")
    for key, value in checks.items():
        print(f"  {key}: {value}")
    if error_msg:
        print(f"  error: {error_msg}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
