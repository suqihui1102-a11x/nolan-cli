from __future__ import annotations

import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Any


def _extract_bvid(url: str) -> str | None:
    m = re.search(r"(BV[0-9A-Za-z]{10})", url)
    return m.group(1) if m else None


def _run_bili_json(args: list[str]) -> dict[str, Any] | None:
    if not shutil.which("bili"):
        return None
    try:
        proc = subprocess.run(["bili", *args], capture_output=True, text=True, timeout=25)
        raw = (proc.stdout or "").strip()
        if not raw:
            return None
        data = json.loads(raw)
        return data if proc.returncode == 0 and isinstance(data, dict) and data.get("ok") else None
    except (ValueError, OSError, subprocess.SubprocessError):
        return None


def _format_bili_subtitles(sub_resp: dict[str, Any] | None) -> str:
    items = ((sub_resp or {}).get("data") or {}).get("items") or []
    lines: list[str] = []
    for it in items:
        text = (it.get("content") or "").strip()
        if not text:
            continue
        sec = int(float(it.get("from") or 0))
        lines.append(f"[{sec // 60:02d}:{sec % 60:02d}] {text}")
    return "\n".join(lines)


def _format_bili_comments(cmt_resp: dict[str, Any] | None, limit: int = 12) -> list[str]:
    data = (cmt_resp or {}).get("data") or {}
    raw_list = list(data.get("pinned") or []) + list(data.get("items") or [])
    out: list[str] = []
    seen: set[str] = set()
    for c in raw_list:
        rpid = str(c.get("rpid") or "")
        if rpid and rpid in seen:
            continue
        if rpid:
            seen.add(rpid)
        user = (c.get("user") or {}).get("name") or "网友"
        likes = c.get("like") or 0
        content = (c.get("content") or "").replace("\n", " ").strip()
        if content:
            out.append(f"- **{user}**（赞 {likes}）：{content[:260]}")
        if len(out) >= limit:
            break
    return out


def fetch_details(url: str, with_frames: bool) -> dict[str, Any]:
    bvid = _extract_bvid(url)
    if not bvid:
        return {}
    calls = {
        "info": ["video", "info", bvid],
        "summary": ["video", "summary", bvid],
        "comments": ["comment", "list", bvid, "--sort", "hot"],
    }
    if not with_frames:
        calls["subtitle"] = ["video", "subtitle", bvid]
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = dict(zip(calls, pool.map(_run_bili_json, calls.values())))
    info = (results["info"] or {}).get("data")
    return {
        "bvid": bvid,
        "info": info if isinstance(info, dict) else {},
        "summary": (results["summary"] or {}).get("data"),
        "comments": _format_bili_comments(results["comments"]),
        "transcript": _format_bili_subtitles(results.get("subtitle")),
    }
