"""Self-contained video download, keyframe grid extraction, and subtitle/ASR pipeline.

Zero external private skill dependencies; relies only on standard tools (`yt-dlp`, `ffmpeg`, `ffprobe`,
optional `uv` for isolated `faster-whisper` or optional `SILICONFLOW_API_KEY` for cloud SenseVoice).
Never reads host browser cookies.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

from ..core.workspace import ensure_inside_workspace, temporary_dir

MOBILE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.2 Mobile/15E148 Safari/604.1"
)


def parse_srt_to_transcript(srt_path: Path) -> str:
    """Clean an SRT file into deduplicated `[MM:SS] text` lines."""
    raw = ensure_inside_workspace(srt_path).read_text(encoding="utf-8", errors="ignore")
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    lines: list[str] = []
    last_text = ""
    for block in blocks:
        parts = [p.strip() for p in block.splitlines() if p.strip()]
        ts_line = next((p for p in parts if "-->" in p), None)
        if not ts_line:
            continue
        m = re.search(r"(\d{2}):(\d{2}):(\d{2})", ts_line)
        ts = f"[{int(m.group(1)) * 60 + int(m.group(2)):02d}:{int(m.group(3)):02d}]" if m else ""
        text_lines = [
            re.sub(r"<[^>]+>", "", p).strip()
            for p in parts
            if p != ts_line and not p.isdigit()
        ]
        text = " ".join(t for t in text_lines if t).strip()
        if text and text != last_text:
            lines.append(f"{ts} {text}".strip())
            last_text = text
    return "\n".join(lines)


def probe_media_streams(media_path: Path) -> dict[str, Any]:
    """Return duration and whether video/audio streams exist."""
    media_path = ensure_inside_workspace(media_path)
    if not shutil.which("ffprobe"):
        return {"duration": 0.0, "has_video": False, "has_audio": False}
    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration:stream=codec_type",
            "-of",
            "json",
            str(media_path),
        ],
        capture_output=True,
        text=True,
        timeout=20,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return {"duration": 0.0, "has_video": False, "has_audio": False}
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"duration": 0.0, "has_video": False, "has_audio": False}
    streams = data.get("streams") or []
    codec_types = {s.get("codec_type") for s in streams}
    dur_str = (data.get("format") or {}).get("duration") or "0"
    try:
        duration = float(dur_str)
    except ValueError:
        duration = 0.0
    return {
        "duration": duration,
        "has_video": "video" in codec_types,
        "has_audio": "audio" in codec_types,
    }


def _download_with_ytdlp(url: str, out_dir: Path) -> tuple[Path | None, Path | None, str]:
    out_dir = ensure_inside_workspace(out_dir)
    if not shutil.which("yt-dlp"):
        raise RuntimeError("未找到 yt-dlp，请先安装（如 `uv tool install yt-dlp` 或 `brew install yt-dlp`）")

    cmd = [
        "yt-dlp",
        "--ignore-config",
        "-f",
        "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/b[height<=720]/b",
        "--merge-output-format",
        "mp4",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs",
        "zh-Hans,zh-Hant,zh,en.*",
        "--convert-subs",
        "srt",
        "--no-warnings",
        "--print-json",
        "-o",
        str(ensure_inside_workspace(out_dir / "video.%(ext)s")),
        url,
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RuntimeError(f"yt-dlp 下载失败：{(proc.stderr or proc.stdout).strip()[-400:]}")

    title = ""
    if proc.stdout.strip():
        try:
            meta = json.loads(proc.stdout.strip().splitlines()[-1])
            title = meta.get("title") or ""
        except Exception:
            pass

    videos = sorted(p for p in out_dir.glob("video.*") if p.suffix.lower() in (".mp4", ".mkv", ".webm", ".m4a"))
    video_path = videos[0] if videos else None
    srts = sorted(out_dir.glob("video*.srt"))
    zh_srts = [s for s in srts if any(k in s.name.lower() for k in (".zh", "zh-hans", "zh-hant"))]
    sub_path = zh_srts[0] if zh_srts else (srts[0] if srts else None)
    return video_path, sub_path, title


def _stream_video(url: str, out_dir: Path, **headers: str) -> Path:
    dst = ensure_inside_workspace(out_dir / "video.mp4")
    partial = ensure_inside_workspace(out_dir / "video.mp4.part")
    try:
        with httpx.stream(
            "GET", url, headers={"User-Agent": MOBILE_UA, **headers}, timeout=60.0, follow_redirects=True,
        ) as response:
            response.raise_for_status()
            with partial.open("wb") as output:
                for chunk in response.iter_bytes():
                    output.write(chunk)
        os.replace(partial, dst)
    finally:
        partial.unlink(missing_ok=True)
    return dst


def _download_douyin_optional_api(url: str, out_dir: Path) -> tuple[Path, str] | None:
    """Optional local Douyin_TikTok_Download_API hook if DOUYIN_API_BASE is explicitly set."""
    api_base = os.environ.get("DOUYIN_API_BASE", "").strip().rstrip("/")
    if not api_base:
        return None
    try:
        endpoint = f"{api_base}/api/hybrid/video_data?url={quote(url, safe='')}&minimal=false"
        with httpx.Client(timeout=10.0, follow_redirects=True) as client:
            data = client.get(endpoint).json()
        payload = data.get("data") if isinstance(data, dict) else None
        if not isinstance(payload, dict):
            return None
        title = payload.get("desc") or ""
        vdata = payload.get("video_data") or {}
        nwm = vdata.get("nwm_video_url_HQ") or vdata.get("nwm_video_url")
        if not nwm:
            return None
        return _stream_video(nwm, out_dir), title
    except (httpx.HTTPError, json.JSONDecodeError):
        return None


def _download_douyin_mobile_share(url: str, out_dir: Path) -> tuple[Path, str]:
    """Zero-service Douyin fallback via mobile share page `_ROUTER_DATA`."""
    with httpx.Client(timeout=20.0, follow_redirects=True, headers={"User-Agent": MOBILE_UA}) as client:
        resp = client.get(url)
        final_url = str(resp.url)
        html = resp.text

        vid_match = re.search(r"/(?:video|note)/(\d+)", final_url)
        if vid_match and "iesdouyin.com" not in final_url:
            share_url = f"https://www.iesdouyin.com/share/video/{vid_match.group(1)}/"
            resp2 = client.get(share_url)
            html = resp2.text

        m = re.search(r"window\._ROUTER_DATA\s*=\s*(\{.*?\})\s*</script>", html, re.S)
        if not m:
            raise RuntimeError("抖音分享页未返回 _ROUTER_DATA（可能触发风控或需通过隔离浏览器查看）")
        router = json.loads(m.group(1))
        item = None
        for val in (router.get("loaderData") or {}).values():
            if isinstance(val, dict):
                items = (val.get("videoInfoRes") or {}).get("item_list") or []
                if items:
                    item = items[0]
                    break
        if not item:
            raise RuntimeError("抖音 _ROUTER_DATA 中未找到 item_list")
        title = (item.get("desc") or "").strip()
        url_list = ((item.get("video") or {}).get("play_addr") or {}).get("url_list") or []
        if not url_list:
            raise RuntimeError("抖音分享页未包含 play_addr.url_list")
        play_url = url_list[0].replace("playwm", "play")
        return _stream_video(play_url, out_dir, Referer="https://www.iesdouyin.com/"), title


def _transcribe_siliconflow(audio_path: Path, api_key: str) -> str:
    """SiliconFlow 的 SenseVoiceSmall 转录接口支持 MP3。"""
    mime = "audio/mpeg" if audio_path.suffix == ".mp3" else "audio/wav"
    with httpx.Client(timeout=120.0) as client, audio_path.open("rb") as f:
        resp = client.post(
            "https://api.siliconflow.cn/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key}"},
            data={"model": "FunAudioLLM/SenseVoiceSmall"},
            files={"file": (audio_path.name, f, mime)},
        )
        resp.raise_for_status()
        return (resp.json().get("text") or "").strip()


def _transcribe_faster_whisper(wav_path: Path, model_size: str = "base") -> str:
    """Offline ASR using isolated `uv run --with faster-whisper`."""
    if not shutil.which("uv"):
        raise RuntimeError("未找到 uv，无法运行离线 faster-whisper")
    py_code = (
        "import sys; from faster_whisper import WhisperModel; "
        f"m = WhisperModel({model_size!r}, device='cpu', compute_type='int8'); "
        "segs, _ = m.transcribe(sys.argv[1], vad_filter=True); "
        "print('\\n'.join(f'[{int(s.start//60):02d}:{int(s.start%60):02d}] {s.text.strip()}' for s in segs if s.text.strip()))"
    )
    proc = subprocess.run(
        ["uv", "run", "--with", "faster-whisper", "python", "-c", py_code, str(wav_path)],
        capture_output=True,
        text=True,
        timeout=480,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"faster-whisper 转写失败：{proc.stderr.strip()[-400:]}")
    return proc.stdout.strip()


def _extract_media(
    media: Path, out_dir: Path, duration: float, max_frames: int, *,
    video: bool, audio: bool, compress: bool,
) -> tuple[list[str], list[str], Path | None, Path | None]:
    """一次解码，采样后分流到原始帧和 3×2 拼图；音轨同时输出离线 WAV 和可选云端 MP3。"""
    frames: list[str] = []
    grids: list[str] = []
    wav = mp3 = None
    if not shutil.which("ffmpeg") or not ((video and max_frames > 0) or audio):
        return frames, grids, wav, mp3
    inputs = ["ffmpeg", "-y", "-i", str(ensure_inside_workspace(media))]
    images: list[str] = []
    sound: list[str] = []
    compressed: list[str] = []
    if video and max_frames > 0:
        dur = duration if duration > 0 else 30.0
        fps = min(max_frames, max(4, int(dur // 3))) / max(dur, 1.0)
        images = [
            "-filter_complex",
            (f"[0:v:0]fps={fps:.4f},trim=end_frame={max_frames},scale=960:-2,split[frame][sample];"
            "[sample]tile=3x2:padding=4:color=black,scale=1440:-2[grid]"),
            "-map", "[frame]", "-q:v", "3", "-fps_mode", "passthrough", "frame_%03d.jpg",
            "-map", "[grid]", "-fps_mode", "passthrough", "grid_%02d.jpg",
        ]
    if audio:
        sound = ["-map", "0:a:0", "-ac", "1", "-ar", "16000", "audio.wav"]
        if compress:
            compressed = ["-map", "0:a:0", "-ac", "1", "-ar", "16000", "-b:a", "32k", "audio.mp3"]

    with temporary_dir(out_dir, ".nolan_extract_") as stage:
        def run(outputs: list[str]) -> bool:
            return subprocess.run(inputs + outputs, cwd=stage, capture_output=True, timeout=120, check=False).returncode == 0

        ok = run(images + sound + compressed)
        # 可选 MP3 编码器缺失或单路损坏时，保留原本可独立成功的产物。
        if not ok and compressed:
            compressed = []
            ok = run(images + sound)
        video_ok = audio_ok = ok
        if not ok and images and sound:
            video_ok = run(images)
            audio_ok = run(sound)

        if video_ok and images:
            frames_dir = ensure_inside_workspace(out_dir / "frames")
            frames_dir.mkdir(parents=True, exist_ok=True)
            for pattern, paths in (("frame_*.jpg", frames), ("grid_*.jpg", grids)):
                for path in sorted(stage.glob(pattern)):
                    dest = ensure_inside_workspace(frames_dir / path.name)
                    os.replace(path, dest)
                    paths.append(str(dest))
        if audio_ok and sound and (stage / "audio.wav").stat().st_size > 1000:
            wav = ensure_inside_workspace(out_dir / "audio.wav")
            os.replace(stage / "audio.wav", wav)
            if compressed and (stage / "audio.mp3").stat().st_size > 0:
                mp3 = ensure_inside_workspace(out_dir / "audio.mp3")
                os.replace(stage / "audio.mp3", mp3)
    return frames, grids, wav, mp3


def process_video_url(
    url: str,
    platform: str,
    out_dir: Path,
    whisper_model: str = "base",
    max_frames: int = 12,
) -> dict[str, Any]:
    """Download media, transcribe speech (subtitles -> optional SenseVoice -> offline faster-whisper),
    and extract 3x2 keyframe grids when a video stream is present.
    """
    out_dir = ensure_inside_workspace(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    video_path: Path | None = None
    sub_path: Path | None = None
    title = ""
    warnings: list[str] = []

    if platform == "douyin":
        api_res = _download_douyin_optional_api(url, out_dir)
        if api_res:
            video_path, title = api_res
        else:
            try:
                video_path, title = _download_douyin_mobile_share(url, out_dir)
            except (RuntimeError, httpx.HTTPError, json.JSONDecodeError):
                warnings.append("移动端分享页兜底未命中，尝试 yt-dlp")
                video_path, sub_path, title = _download_with_ytdlp(url, out_dir)
    else:
        video_path, sub_path, title = _download_with_ytdlp(url, out_dir)

    if not video_path or not ensure_inside_workspace(video_path).is_file():
        raise RuntimeError("未能下载到有效音视频文件")

    stream_info = probe_media_streams(video_path)
    if not stream_info["has_video"] and not stream_info["has_audio"]:
        raise RuntimeError("ffprobe 未检测到音视频流")
    duration = round(stream_info["duration"], 2)

    transcript_text = ""
    transcript_source = "none"
    if sub_path and ensure_inside_workspace(sub_path).is_file():
        transcript_text = parse_srt_to_transcript(sub_path)
        if transcript_text:
            transcript_source = f"subtitle ({sub_path.name})"

    need_audio = stream_info["has_audio"] and not transcript_text
    sf_key = os.environ.get("SILICONFLOW_API_KEY", "").strip() if need_audio else ""
    frames, grids, wav, mp3 = _extract_media(
        video_path, out_dir, duration, max_frames, video=stream_info["has_video"],
        audio=need_audio, compress=bool(sf_key),
    )
    if wav:
        if sf_key:
            try:
                transcript_text = _transcribe_siliconflow(mp3 or wav, sf_key)
                if transcript_text:
                    transcript_source = "siliconflow_sensevoice"
            except (httpx.HTTPError, ValueError, RuntimeError):
                warnings.append("SiliconFlow ASR 失败，回退离线 faster-whisper")
        if not transcript_text:
            transcript_text = _transcribe_faster_whisper(wav, model_size=whisper_model)
            transcript_source = f"faster_whisper ({whisper_model})"
    if not stream_info["has_video"]:
        warnings.append("媒体文件不包含视频流（可能为纯音频或抖音图文配音），已跳过抽帧并保留口播。")

    transcript_path = ensure_inside_workspace(out_dir / "transcript.txt")
    if transcript_text:
        transcript_path.write_text(transcript_text + "\n", encoding="utf-8")

    summary = {
        "title": title,
        "platform": platform,
        "duration_sec": duration,
        "video_path": str(video_path),
        "transcript_path": str(transcript_path) if transcript_path.exists() else None,
        "transcript_source": transcript_source,
        "frames": frames,
        "grids": grids,
        "has_video_stream": stream_info["has_video"],
        "warnings": warnings,
    }
    ensure_inside_workspace(out_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def relocate_summary(stage: Path, final: Path) -> None:
    path = ensure_inside_workspace(final / "summary.json")
    if not path.is_file():
        return
    summary = json.loads(path.read_text(encoding="utf-8"))

    def moved(name: str) -> str:
        return str(ensure_inside_workspace(final / Path(name).relative_to(stage)))

    for key in ("video_path", "transcript_path"):
        if summary.get(key):
            summary[key] = moved(summary[key])
    for key in ("frames", "grids"):
        if key in summary:
            summary[key] = [moved(name) for name in summary[key]]
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
