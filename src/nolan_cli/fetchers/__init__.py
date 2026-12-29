"""Multi-platform content fetcher with strict workspace isolation."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from ..core.config import slugify
from ..core.workspace import append_fetched_index, ensure_inside_workspace, get_workspace_root, temporary_dir
from ..media.video_pipeline import process_video_url, relocate_summary

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)


def extract_url_and_platform(raw_input: str) -> tuple[str, str]:
    """Extract canonical URL and platform from raw link, share text, or Bilibili BV ID."""
    text = (raw_input or "").strip()
    if not text:
        raise ValueError("输入为空，请提供链接、分享口令或 B 站 BV 号")

    bv_only = re.fullmatch(r"(BV[0-9A-Za-z]{10})", text)
    if bv_only:
        return f"https://www.bilibili.com/video/{bv_only.group(1)}", "bilibili"

    url_match = re.search(r"https?://[^\s\"'<>）)】\]，,]+", text)
    if not url_match:
        raise ValueError(f"未在输入中识别到合法 URL：{text[:80]}")

    url = url_match.group(0).rstrip(".,;!?。，；！？")
    host = (urlparse(url).hostname or "").lower()

    if any(k in host for k in ("douyin.com", "iesdouyin.com")):
        return url, "douyin"
    if any(k in host for k in ("xiaohongshu.com", "xhslink.com")):
        return url, "xiaohongshu"
    if any(k in host for k in ("bilibili.com", "b23.tv")):
        return url, "bilibili"
    if any(k in host for k in ("youtube.com", "youtu.be")):
        return url, "youtube"
    if "mp.weixin.qq.com" in host:
        return url, "wechat"
    return url, "web"


def _resolve_redirect(url: str) -> str:
    try:
        with httpx.Client(follow_redirects=True, timeout=15.0, headers={"User-Agent": USER_AGENT}) as client:
            with client.stream("GET", url) as resp:
                return str(resp.url)
    except httpx.HTTPError:
        return url


def _download_images(urls: list[str], images_dir: Path, referer: str) -> list[str]:
    if not urls:
        return []
    images_dir = ensure_inside_workspace(images_dir)
    images_dir.mkdir(parents=True, exist_ok=True)
    with httpx.Client(
        follow_redirects=True, timeout=15.0, headers={"User-Agent": USER_AGENT, "Referer": referer},
    ) as client:
        def download(pair: tuple[int, str]) -> str | None:
            idx, url = pair
            try:
                response = client.get(url)
            except (httpx.HTTPError, httpx.InvalidURL):
                return None
            if response.status_code != 200 or not response.content:
                return None
            ctype = response.headers.get("content-type", "")
            ext = ".png" if "png" in ctype else ".webp" if "webp" in ctype else ".jpg"
            dst = ensure_inside_workspace(images_dir / f"img_{idx:02d}{ext}")
            dst.write_bytes(response.content)
            return str(dst)

        with ThreadPoolExecutor(max_workers=4) as pool:
            return [name for name in pool.map(download, enumerate(urls[:12], 1)) if name]


def _finish_run(stage: Path, platform: str, title: str, url: str) -> Path:
    stage = ensure_inside_workspace(stage)
    day = datetime.now().strftime("%Y-%m-%d")
    short_hash = hashlib.md5(url.encode("utf-8")).hexdigest()[:6]
    name = f"{day}-{platform}-{slugify(title, 32)}-{short_hash}"
    final = ensure_inside_workspace(stage.parent / name)
    try:
        final.mkdir()
    except FileExistsError:
        # 重复采集保留上一次的目录，索引仍按 URL 指向最新结果。
        final = ensure_inside_workspace(stage.parent / f"{name}-{stage.name[-8:]}")
        final.mkdir()
    for item in stage.iterdir():
        if item.is_symlink():
            raise ValueError("采集产物不能是符号链接")
        os.replace(ensure_inside_workspace(item), ensure_inside_workspace(final / item.name))
    relocate_summary(stage, final)
    return final


def _write_note(final: Path, lines: list[str], meta: dict[str, Any]) -> dict[str, Any]:
    ensure_inside_workspace(final / "note.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    ensure_inside_workspace(final / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    append_fetched_index({key: meta[key] for key in ("platform", "title", "url", "dir", "note_path")})
    return meta


def _fetch_video_platform(
    url: str,
    platform: str,
    stage_dir: Path,
    whisper_model: str = "base",
    with_frames: bool = False,
    keep_tab: bool = False,
) -> dict[str, Any]:
    """Fetch Douyin / Bilibili / YouTube content into isolated workspace inbox."""
    resolved_url = _resolve_redirect(url) if urlparse(url).hostname in {"b23.tv", "www.b23.tv", "v.douyin.com"} else url
    details: dict[str, Any] = {}
    douyin: dict[str, Any] = {}
    fast_mode = None
    fast_transcript = ""
    fast_title = ""
    fast_duration = None
    if platform == "bilibili":
        from .bilibili import fetch_details

        details = fetch_details(resolved_url, with_frames)
        fast_transcript = details.get("transcript") or ""
        if fast_transcript:
            fast_mode = "fast_bili_cli"
    elif platform == "youtube" and not with_frames:
        from .youtube import _try_fast_youtube_subs

        yt_title, fast_transcript, yt_duration = _try_fast_youtube_subs(resolved_url, stage_dir)
        if fast_transcript:
            fast_title, fast_duration = yt_title, yt_duration
            fast_mode = "fast_yt_subs"
    elif platform == "douyin":
        from .douyin import _fetch_douyin_browser_detail

        douyin = _fetch_douyin_browser_detail(resolved_url, stage_dir / "images", keep_tab=keep_tab)
        if douyin.get("blocked"):
            return {
                "ok": False, "platform": platform, "status": "login_required", "url": resolved_url,
                "page_id": douyin["page_id"], "hint": "请在已保留的隔离标签页中完成验证后重试。",
            }
        fast_title = douyin.get("desc") or ""
        if not with_frames and douyin.get("chapters") and (douyin.get("saved_images") or douyin.get("comments")):
            fast_mode = "douyin_browser_note"

    if fast_transcript:
        ensure_inside_workspace(stage_dir / "transcript.txt").write_text(fast_transcript + "\n", encoding="utf-8")

    bvid = details.get("bvid")
    bili_data = details.get("info") or {}
    douyin_chapters = douyin.get("chapters") or ""
    summary_data: dict[str, Any] = {}
    video_err = None
    if not fast_mode:
        try:
            summary_data = process_video_url(
                resolved_url, platform=platform, out_dir=stage_dir, whisper_model=whisper_model,
            )
            if summary_data.get("warnings"):
                video_err = "; ".join(summary_data["warnings"])
        except (OSError, RuntimeError, subprocess.SubprocessError, httpx.HTTPError) as exc:
            video_err = "视频处理超时" if isinstance(exc, subprocess.TimeoutExpired) else "视频下载或解析失败"
        if not summary_data:
            if douyin.get("ready"):
                fast_mode = "douyin_browser_only"
            elif bili_data:
                fast_mode = "bili_metadata_only"

    title = fast_title or summary_data.get("title") or bili_data.get("title") or bvid or f"{platform}-video"
    final_dir = _finish_run(stage_dir, platform, str(title), resolved_url)
    transcript_path = ensure_inside_workspace(final_dir / "transcript.txt")
    transcript_text = transcript_path.read_text(encoding="utf-8") if transcript_path.exists() else fast_transcript
    frames_dir = ensure_inside_workspace(final_dir / "frames")
    grids = sorted(str(ensure_inside_workspace(p)) for p in frames_dir.glob("grid_*.jpg"))
    frames = list(frames_dir.glob("frame_*.jpg"))
    images = ensure_inside_workspace(final_dir / "images")
    saved_images = sorted(str(ensure_inside_workspace(p)) for p in images.glob("*"))

    if not summary_data and not fast_mode:
        return {
            "ok": False,
            "status": "fetch_failed",
            "platform": platform,
            "url": resolved_url,
            "dir": str(final_dir),
            "error": video_err or "视频下载或解析失败",
            "hint": "请检查视频链接、工具依赖和平台登录状态。",
        }

    lines = [
        "---",
        f"platform: {platform}",
        f"title: {json.dumps(str(title), ensure_ascii=False)}",
        f"url: {resolved_url}",
        f"mode: {fast_mode or 'full_video'}",
        f"fetched_at: {datetime.now().isoformat(timespec='seconds')}",
    ]
    if bvid:
        lines.append(f"bvid: {bvid}")
    author_val = douyin.get("author") or ""
    if not author_val and (bili_data.get("owner") or bili_data.get("author")):
        raw_author = bili_data.get("author") or bili_data.get("owner")
        author_val = raw_author.get("name") if isinstance(raw_author, dict) else raw_author
    if author_val:
        lines.append(f"author: {json.dumps(str(author_val), ensure_ascii=False)}")
    dur = summary_data.get("duration_sec") or fast_duration or bili_data.get("duration")
    if dur:
        lines.append(f"duration_sec: {dur}")
    lines.extend(["---", "", f"# {title}", "", f"- 来源链接：{resolved_url}"])
    if author_val:
        lines.append(f"- 作者：{author_val}")

    if bili_data:
        desc = bili_data.get("desc") or bili_data.get("description") or ""
        if desc:
            lines.extend(["", "## 视频简介", "", desc.strip()])
    if douyin_chapters:
        lines.extend(["", "## 抖音官方章节要点", "", douyin_chapters])
    if details.get("summary"):
        sdata = details["summary"]
        lines.extend(["", "## B 站官方 AI 总结", "", json.dumps(sdata, ensure_ascii=False, indent=2)])
    all_comments = details.get("comments") or [f"- {c}" for c in douyin.get("comments") or []]
    if all_comments:
        lines.extend(["", "## 热门评论摘录", "", *all_comments])
    if saved_images:
        lines.extend(["", "## 本地配图", ""])
        for img_p in saved_images:
            lines.append(f"- `{img_p}`")
    if grids:
        lines.extend(["", "## 画面关键帧网格图", ""])
        for g in grids:
            lines.append(f"- `{g}`")
    if transcript_text:
        lines.extend(["", "## 口播 / 字幕全文", "", transcript_text.strip()])
    elif video_err:
        lines.extend(["", "## 预处理备注", "", f"备注：`{video_err}`"])

    note_path = final_dir / "note.md"

    meta = {
        "ok": True,
        "status": "ok",
        "mode": fast_mode or "full_video",
        "platform": platform,
        "title": str(title),
        "author": author_val or "",
        "url": resolved_url,
        "dir": str(final_dir),
        "note_path": str(note_path),
        "transcript_path": str(transcript_path) if transcript_path.exists() else None,
        "grids": grids,
        "images": saved_images,
        "frames_count": len(frames),
        "comments_count": len(all_comments),
        "has_douyin_chapters": bool(douyin_chapters),
        "bvid": bvid,
        "video_warning": video_err if video_err else None,
    }
    return _write_note(final_dir, lines, meta)


def fetch_item(
    raw_input: str,
    whisper_model: str = "base",
    keep_tab: bool = False,
    with_frames: bool = False,
) -> dict[str, Any]:
    url, platform = extract_url_and_platform(raw_input)
    with temporary_dir(get_workspace_root() / "inbox", f".{platform}_") as stage_dir:
        if platform in ("douyin", "bilibili", "youtube"):
            return _fetch_video_platform(
                url, platform, stage_dir, whisper_model=whisper_model, with_frames=with_frames, keep_tab=keep_tab,
            )
        if platform == "xiaohongshu":
            from .xiaohongshu import _fetch_xiaohongshu

            return _fetch_xiaohongshu(url, stage_dir, keep_tab=keep_tab)
        from .article import _fetch_article

        return _fetch_article(url, platform, stage_dir)
