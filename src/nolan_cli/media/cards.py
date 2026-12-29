"""隔离 Chrome 渲染与小红书文案校验。"""

import base64
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any

from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

from ..core.workspace import (
    directory_commit_lock,
    ensure_inside_workspace,
    temporary_dir,
)
from .cache import CacheEntry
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


class _Tab:
    """每个截图线程独占一条 CDP 连接和一个页面，命令按序收发。"""

    def __init__(self, ws: ClientConnection):
        self.ws = ws
        self.seq = 0
        self.session = ""
        target = self.call("Target.createTarget", url="about:blank")
        self.session = self.call("Target.attachToTarget", targetId=target["targetId"], flatten=True)["sessionId"]
        self.frame = self.call("Page.getFrameTree")["frameTree"]["frame"]["id"]

    def call(self, method: str, **params: Any) -> dict[str, Any]:
        self.seq += 1
        message = {"id": self.seq, "method": method, "params": params}
        if self.session:
            message["sessionId"] = self.session
        self.ws.send(json.dumps(message))
        deadline = time.monotonic() + 30
        while True:
            response = json.loads(self.ws.recv(timeout=deadline - time.monotonic()))
            if response.get("id") == self.seq:
                if "error" in response:
                    raise RuntimeError(f"Chrome CDP 调用失败：{method}")
                return response["result"]

    def capture(self, html: str, width: int, height: int) -> bytes:
        self.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
        self.call("Page.setDocumentContent", frameId=self.frame, html=html)
        self.call("Runtime.evaluate", expression="document.fonts.ready.then(() => true)", awaitPromise=True)
        png = self.call("Page.captureScreenshot", format="png", captureBeyondViewport=True)
        return base64.b64decode(png["data"], validate=True)


class ChromeBatch:
    def __init__(self, profile: Path):
        self.profile = ensure_inside_workspace(profile)
        self.local = threading.local()
        self.lock = threading.Lock()
        self.process: subprocess.Popen[bytes] | None = None
        self.url = ""
        self.connections: list[ClientConnection] = []

    def _start(self) -> str:
        self.process = subprocess.Popen([
            find_chrome_binary(), "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--no-first-run", "--no-default-browser-check", "--disable-background-networking",
            "--force-device-scale-factor=1", f"--user-data-dir={self.profile}",
            "--remote-debugging-address=127.0.0.1", "--remote-debugging-port=0", "about:blank",
        ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=os.name == "posix")
        # 只信任本次新建的 Profile，绝不探测宿主浏览器端口。
        port_file = self.profile / "DevToolsActivePort"
        deadline = time.monotonic() + 30
        while self.process.poll() is None and time.monotonic() < deadline:
            if port_file.is_file():
                lines = port_file.read_text().splitlines()
                if len(lines) == 2 and lines[1].startswith("/devtools/browser/"):
                    return f"ws://127.0.0.1:{int(lines[0])}{lines[1]}"
            time.sleep(0.02)
        raise RuntimeError("隔离 Chrome 启动失败或超时")

    def render(self, html: str, dest: Path, width: int, height: int) -> None:
        dest = ensure_inside_workspace(dest)
        entry = CacheEntry("png", "cdp-v1", html, width, height)
        if entry.restore(dest):
            return
        if not hasattr(self.local, "tab"):
            with self.lock:
                if self.process is None:
                    self.url = self._start()
                if not self.url:
                    raise RuntimeError("隔离 Chrome 未就绪")
                ws = connect(self.url, proxy=None, max_size=None, compression=None, close_timeout=1)
                self.connections.append(ws)
            self.local.tab = _Tab(ws)
        dest.write_bytes(self.local.tab.capture(html, width, height))
        entry.store(dest)

    def close(self) -> None:
        proc = self.process
        if proc is None:
            return
        try:
            if self.connections:
                with suppress(WebSocketException, OSError):
                    self.connections[0].send('{"id":0,"method":"Browser.close"}')
            else:
                with suppress(ProcessLookupError):
                    proc.terminate()
            proc.wait(timeout=3)
        except BaseException as exc:
            # 即使 Ctrl-C 打断优雅退出，也先回收本批独立进程组，再把中断交还调用者。
            if os.name == "posix":
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
            proc.wait()
            if not isinstance(exc, subprocess.TimeoutExpired):
                raise
        finally:
            for ws in self.connections:
                ws.close()


@contextmanager
def chrome_batch(stage: Path) -> Iterator[ChromeBatch]:
    batch = ChromeBatch(stage / "profile")
    try:
        yield batch
    finally:
        batch.close()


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
        with chrome_batch(stage_dir) as batch, ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [pool.submit(batch.render, html, staged, width, height) for html, staged, _ in staged_jobs]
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
