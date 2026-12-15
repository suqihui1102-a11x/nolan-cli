"""隔离 Chrome 渲染与小红书文案校验。"""

import json
import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..core.workspace import directory_commit_lock, ensure_inside_workspace, temporary_dir
from .template import _build_card_html, _default_brand


def find_chrome_binary() -> str:
    """Cross-platform discovery for Chrome / Chromium / Edge headless binary."""
    env_bin = os.environ.get("NOLAN_CHROME_BIN", "").strip()
    if env_bin and Path(env_bin).exists():
        return env_bin

    candidates = [
        # macOS
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        # Windows
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if Path(path).exists():
            return path

    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found

    raise RuntimeError(
        "未找到 Chrome / Chromium 可执行文件。请安装 Chrome/Chromium，或通过环境变量 NOLAN_CHROME_BIN 指定路径。"
    )


def validate_xhs_copy(title: str, body: str) -> list[str]:
    """Validate Xiaohongshu hard copy limits (title <= 20 chars, body <= 1000 chars)."""
    warnings: list[str] = []
    if len(title.strip()) > 20:
        warnings.append(f"小红书标题超长：{len(title.strip())} 字（上限 20 字）")
    if len(body.strip()) > 1000:
        warnings.append(f"小红书正文超长：{len(body.strip())} 字（上限 1000 字）")
    return warnings


def _render_html_to_png(html_content: str, out_png: Path, width: int, height: int) -> None:
    """Render local HTML to crisp PNG using a disposable isolated Chrome profile (zero host cookie access)."""
    chrome_bin = find_chrome_binary()
    out_png = ensure_inside_workspace(out_png)
    out_png.parent.mkdir(parents=True, exist_ok=True)

    with temporary_dir(out_png.parent, ".nolan_chrome_") as tmp_path:
        screenshot = tmp_path / "card.png"
        html_file = tmp_path / "card.html"
        profile_dir = tmp_path / "profile"
        html_file.write_text(html_content, encoding="utf-8")

        cmd = [
            chrome_bin,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            "--hide-scrollbars",
            f"--user-data-dir={profile_dir}",
            f"--window-size={width},{height}",
            "--force-device-scale-factor=1",
            f"--screenshot={screenshot}",
            html_file.as_uri(),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if proc.returncode != 0 or not screenshot.exists() or screenshot.stat().st_size == 0:
            raise RuntimeError(f"HTML 渲染 PNG 失败 (rc={proc.returncode}): {(proc.stderr or proc.stdout)[:400]}")
        os.replace(screenshot, out_png)


def render_cards(spec_path: Path, out_dir: Path | None = None) -> dict[str, Any]:
    """Render a set of 3:4 (1080x1440) knowledge cards from a JSON spec."""
    spec_file = ensure_inside_workspace(spec_path)
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    target_dir = ensure_inside_workspace(out_dir or (spec_file.parent / "exports" / "xiaohongshu"))
    target_dir.mkdir(parents=True, exist_ok=True)

    theme = spec.get("theme", "editorial")
    width = int(spec.get("width", 1080))
    height = int(spec.get("height", 1440))
    footer_brand = spec.get("brand") or _default_brand()
    slides = spec.get("slides") or []
    total_pages = (1 if spec.get("cover") else 0) + len(slides)

    jobs: list[tuple[str, Path]] = []
    page_no = 0

    cover = spec.get("cover")
    if isinstance(cover, dict):
        page_no += 1
        html_str = _build_card_html(
            theme_name=theme,
            width=width,
            height=height,
            is_cover=True,
            badge=cover.get("badge", "AI 实战笔记"),
            title=cover.get("title", "未命名封面"),
            subtitle=cover.get("subtitle", ""),
            callout=cover.get("callout", ""),
            footer_left=cover.get("footer", footer_brand),
            footer_right=f"{page_no:02d} / {total_pages:02d}",
        )
        png_path = target_dir / f"card_{page_no:02d}_cover.png"
        jobs.append((html_str, ensure_inside_workspace(png_path)))

    for idx, slide in enumerate(slides, 1):
        page_no += 1
        html_str = _build_card_html(
            theme_name=theme,
            width=width,
            height=height,
            is_cover=False,
            badge=slide.get("tag", f"要点 {idx:02d}"),
            title=slide.get("heading", ""),
            subtitle=slide.get("subtitle", ""),
            bullets=slide.get("bullets") or [],
            callout=slide.get("callout", ""),
            footer_left=slide.get("footer", footer_brand),
            footer_right=f"{page_no:02d} / {total_pages:02d}",
        )
        png_path = target_dir / f"card_{page_no:02d}.png"
        jobs.append((html_str, ensure_inside_workspace(png_path)))

    with temporary_dir(target_dir, ".nolan_cards_batch_") as stage_dir:
        staged_jobs = [(html, ensure_inside_workspace(stage_dir / path.name), path) for html, path in jobs]
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(_render_html_to_png, html, staged, width, height) for html, staged, _ in staged_jobs]
            for task in tasks:
                task.result()
        # 整批卡片全部渲染成功后再加锁提交，避免中途失败留下新旧混杂成品。
        with directory_commit_lock(target_dir):
            for _, staged, final in staged_jobs:
                os.replace(staged, final)
    generated = [str(path) for _, path in jobs]
    xhs_title = spec.get("xhs_title") or (cover.get("title") if isinstance(cover, dict) else "") or ""
    xhs_body = spec.get("xhs_body") or ""
    warnings = validate_xhs_copy(xhs_title, xhs_body)

    return {
        "ok": True,
        "theme": theme,
        "size": f"{width}x{height}",
        "out_dir": str(target_dir),
        "images": generated,
        "count": len(generated),
        "xhs_title": xhs_title,
        "xhs_title_len": len(xhs_title.strip()),
        "xhs_body_len": len(xhs_body.strip()),
        "warnings": warnings,
    }
