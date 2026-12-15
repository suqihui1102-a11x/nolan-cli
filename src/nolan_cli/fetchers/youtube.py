from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from ..core.workspace import ensure_inside_workspace
from ..media.video_pipeline import parse_srt_to_transcript


def _try_fast_youtube_subs(url: str, stage_dir: Path) -> tuple[str, str, int | None]:
    """Fetch YouTube metadata & subtitles without downloading large video files."""
    stage_dir = ensure_inside_workspace(stage_dir)
    if not shutil.which("yt-dlp"):
        return "", "", None
    cmd = [
        "yt-dlp",
        "--ignore-config",
        "--skip-download",
        "--write-subs",
        "--write-auto-subs",
        "--sub-langs",
        "zh-Hans,zh-Hant,zh,en.*",
        "--convert-subs",
        "srt",
        "--print-json",
        "--no-warnings",
        "-o",
        str(ensure_inside_workspace(stage_dir / "yt_sub.%(ext)s")),
        url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    except subprocess.TimeoutExpired:
        return "", "", None
    title = ""
    duration = None
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            meta = json.loads(proc.stdout.strip().splitlines()[-1])
            title = meta.get("title") or ""
            duration = meta.get("duration")
        except Exception:
            pass
    srts = sorted(stage_dir.glob("yt_sub*.srt"))
    zh_srts = [s for s in srts if any(k in s.name.lower() for k in (".zh", "zh-hans", "zh-hant"))]
    picked = zh_srts[0] if zh_srts else (srts[0] if srts else None)
    transcript = parse_srt_to_transcript(picked) if picked else ""
    return title, transcript, duration
