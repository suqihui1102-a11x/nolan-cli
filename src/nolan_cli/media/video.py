"""并行合成配音、分镜、封面与字幕。"""

import asyncio
import json
import math
import os
import shutil
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from ..core.workspace import (
    directory_commit_lock,
    ensure_inside_workspace,
    temporary_dir,
)
from .cache import CacheEntry, digest
from .cards import chrome_batch
from .template import _build_card_html, _default_brand


def _probe_duration(media_path: Path) -> float:
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe 读取时长失败：{proc.stderr}")
    return float(proc.stdout.strip())


async def _tts_generate(text: str, out_mp3: Path, voice: str, rate: str) -> None:
    import edge_tts

    comm = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await comm.save(str(out_mp3))


def _fmt_srt_ts(sec: float) -> str:
    total_ms = round(sec * 1000)
    total, ms = divmod(total_ms, 1000)
    minutes, s = divmod(total, 60)
    h, m = divmod(minutes, 60)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def render_video(spec_path: Path, out_dir: Path | None = None) -> dict[str, Any]:
    """Synthesize a narrated 9:16 or 16:9 MP4 with edge-tts voiceover, visual slides, cover PNG, and SRT."""
    spec_file = ensure_inside_workspace(spec_path)
    spec = json.loads(spec_file.read_text(encoding="utf-8"))
    aspect = spec.get("aspect", "9:16")
    if aspect == "16:9":
        width, height = 1920, 1080
        default_sub = "bilibili"
    else:
        width, height = 1080, 1920
        default_sub = "douyin"

    target_dir = ensure_inside_workspace(out_dir or (spec_file.parent / "exports" / default_sub))
    target_dir.mkdir(parents=True, exist_ok=True)

    voice = spec.get("voice", "zh-CN-XiaoxiaoNeural")
    rate = spec.get("rate", "+8%")
    theme = spec.get("theme", "dark-tech")
    brand = spec.get("brand") or _default_brand()
    scenes = spec.get("scenes") or []
    if not scenes:
        raise ValueError("video spec 缺少 scenes 分镜列表")

    out_name = spec.get("output_name", f"video_{aspect.replace(':', 'x')}.mp4")
    final_mp4 = ensure_inside_workspace(target_dir / out_name)
    srt_path = ensure_inside_workspace(final_mp4.with_suffix(".srt"))
    cover_png = ensure_inside_workspace(target_dir / "cover.png")
    if final_mp4.suffix.lower() != ".mp4" or len({final_mp4, srt_path, cover_png}) != 3:
        raise ValueError("请指定有效的 MP4 文件名")

    for path in (final_mp4, srt_path, cover_png):
        if not path.parent.is_dir() or path.is_dir():
            raise ValueError("视频、封面或字幕的输出路径无效")

    speeches = []
    images = []
    for idx, sc in enumerate(scenes, 1):
        speech = (sc.get("speech") or "").strip()
        if not speech:
            raise ValueError(f"第 {idx} 个分镜缺少 speech 口播文本")
        speeches.append(speech)
        images.append(ensure_inside_workspace(Path(sc["image"])) if sc.get("image") else None)

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise RuntimeError("缺少 ffmpeg 或 ffprobe")

    with temporary_dir(target_dir, ".nolan_video_") as work_dir:
        indices = range(1, len(scenes) + 1)

        async def synth(idx: int) -> float:
            text = speeches[idx - 1]
            audio = work_dir / f"scene_{idx:02d}.mp3"
            entry = CacheEntry("mp3", "edge-tts-v1", text, voice, rate)
            async with sem:
                cached = entry.restore(audio)
                if not cached:
                    await _tts_generate(text, audio, voice, rate)
                duration = await asyncio.to_thread(_probe_duration, audio)
                if not cached:
                    entry.store(audio)
                return duration

        def render_slide(idx: int) -> None:
            sc = scenes[idx - 1]
            custom_img = images[idx - 1]
            slide_png = work_dir / f"scene_{idx:02d}.png"
            if custom_img and custom_img.is_file():
                shutil.copyfile(custom_img, slide_png)
                return
            html_str = _build_card_html(
                theme_name=theme,
                width=width,
                height=height,
                is_cover=(idx == 1),
                badge=sc.get("tag", f"SCENE {idx:02d} / {len(scenes):02d}"),
                title=sc.get("heading", ""),
                subtitle=sc.get("subtitle", ""),
                bullets=sc.get("bullets") or [],
                callout=sc.get("caption") or speeches[idx - 1],
                footer_left=brand,
                footer_right=f"{idx:02d} / {len(scenes):02d}",
            )
            batch.render(html_str, slide_png, width, height)

        def encode(idx: int, duration: float) -> float:
            image = work_dir / f"scene_{idx:02d}.png"
            segment = work_dir / f"seg_{idx:02d}.mp4"
            # 自定义图片可能是任意比例的 JPEG；只对尺寸已确认的 PNG 省略缩放。
            with image.open("rb") as stream:
                header = stream.read(24)
            filters = []
            if not (header.startswith(b"\x89PNG\r\n\x1a\n") and header[16:24] == struct.pack(">II", width, height)):
                filters.append(f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
                               f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2")
            filters.append("tpad=stop_mode=clone:stop=-1")
            opts = [
                "-c:v", "libx264", "-preset", "ultrafast", "-tune", "stillimage",
                "-an", "-pix_fmt", "yuv420p", "-vf", ",".join(filters),
                "-t", str(math.ceil(duration * 30) / 30), "-r", "30", "-fps_mode", "cfr",
            ]
            entry = CacheEntry("mp4", "still-video-v2", digest(image), width, height, opts)
            if not entry.restore(segment):
                cmd = ["ffmpeg", "-y", "-framerate", "30", "-i", str(image), *opts, str(segment)]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)
                if proc.returncode:
                    raise RuntimeError(f"ffmpeg 合成第 {idx} 段失败")
                entry.store(segment)
            return duration

        async def compose() -> list[float]:
            loop = asyncio.get_running_loop()

            async def scene(idx: int) -> float:
                duration, _ = await asyncio.gather(synth(idx), loop.run_in_executor(slides, render_slide, idx))
                return await loop.run_in_executor(encoders, encode, idx, duration)

            return list(await asyncio.gather(*(scene(idx) for idx in indices)))

        with (chrome_batch(work_dir) as batch, ThreadPoolExecutor(max_workers=4) as slides,
              ThreadPoolExecutor(max_workers=4) as encoders):
            sem = asyncio.Semaphore(4)
            durations = asyncio.run(compose())

        cursor = 0.0
        entries = []
        segments = []
        previous_us = 0
        for idx, duration in enumerate(durations, 1):
            entries.append(f"{idx}\n{_fmt_srt_ts(cursor)} --> {_fmt_srt_ts(cursor + duration)}\n{speeches[idx - 1]}\n")
            cursor += duration
            # 累计口播时间对齐到最近一帧，避免逐段舍入漂移或拼接后变成可变帧率。
            end_us = round(round(cursor * 30) * 1_000_000 / 30)
            span_us = end_us - previous_us
            previous_us = end_us
            # outpoint 为开区间；向前移 1 微秒，排除时间戳恰在舍入边界上的多余帧。
            segments.append(f"file 'seg_{idx:02d}.mp4'\nduration {span_us / 1e6:.6f}\noutpoint {(span_us - 1) / 1e6:.6f}\n")
        subtitles = work_dir / "video.srt"
        subtitles.write_text("\n".join(entries), encoding="utf-8")
        concat = work_dir / "concat.txt"
        concat.write_text("".join(segments), encoding="utf-8")
        # 视频按帧拼接，口播按解码样本连续计时，只编码一次 AAC，避免逐镜编码延迟引发 DTS 回退。
        narration = work_dir / "narration.txt"
        narration.write_text("".join(f"file 'scene_{idx:02d}.mp3'\n" for idx in indices), encoding="utf-8")
        movie = work_dir / "video.mp4"
        proc = subprocess.run([
            "ffmpeg", "-y", "-f", "concat", "-i", str(concat), "-f", "concat", "-i", str(narration),
            "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-af", "asetpts=N/SR/TB",
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(movie),
        ], capture_output=True, text=True, timeout=120, check=False)
        if proc.returncode or not movie.is_file() or not movie.stat().st_size:
            raise RuntimeError("ffmpeg 拼接成片失败")

        with directory_commit_lock(target_dir):
            os.replace(work_dir / "scene_01.png", cover_png)
            os.replace(subtitles, srt_path)
            os.replace(movie, final_mp4)

    return {
        "ok": True,
        "aspect": aspect,
        "size": f"{width}x{height}",
        "voice": voice,
        "duration_sec": round(cursor, 2),
        "video_path": str(final_mp4),
        "cover_path": str(cover_png),
        "srt_path": str(srt_path),
        "scenes_count": len(scenes),
    }
