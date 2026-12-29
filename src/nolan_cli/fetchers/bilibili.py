from __future__ import annotations

import json
import re
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import urlparse

import httpx

from . import USER_AGENT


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


def _public_data(client: httpx.Client, endpoint: str, **params: Any) -> dict[str, Any]:
    resp = client.get(f"https://api.bilibili.com/x/{endpoint}", params=params)
    resp.raise_for_status()
    payload = resp.json()
    if not isinstance(payload, dict) or payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        raise ValueError("B 站公开接口未返回可用数据")
    return payload["data"]


def _public_details(client: httpx.Client, kind: str, bvid: str, info: dict[str, Any]) -> dict[str, Any] | None:
    if kind == "info":
        data = _public_data(client, "web-interface/view", bvid=bvid)
        return data if isinstance(data.get("title"), str) and data["title"] else None
    if kind == "comments":
        data = _public_data(client, "v2/reply", oid=info["aid"], type=1, sort=2, pn=1)
        pinned = list(data.get("top_replies") or [])
        top = (data.get("upper") or {}).get("top")
        if top:
            pinned.append(top)
        rows = pinned + (data.get("replies") or [])
        page = data.get("page") or {}
        total = page.get("count") or page.get("acount") or (info.get("stat") or {}).get("reply")
        if (not rows and "replies" not in data) or (data.get("replies") is None and total):
            return None
        return {"items": [
            {"rpid": row.get("rpid"), "user": {"name": (row.get("member") or {}).get("uname")},
             "like": row.get("like"), "content": (row.get("content") or {}).get("message")}
            for row in rows
        ]}
    cid = info["pages"][0]["cid"] if info.get("pages") else info["cid"]
    if kind == "summary":
        data = _public_data(client, "web-interface/view/conclusion/get", bvid=bvid, aid=info["aid"],
                            cid=cid, up_mid=info["owner"]["mid"])
        model = data.get("model_result") or {}
        if not model.get("summary"):
            return None
        return {
            "bvid": bvid, "summary": model["summary"],
            "outline": [
                {"title": section.get("title"), "start": section.get("timestamp"),
                 "points": [{"time": p.get("timestamp"), "content": p.get("content")}
                            for p in section.get("part_outline") or []]}
                for section in model.get("outline") or []
            ],
        }

    player = _public_data(client, "player/v2", bvid=bvid, cid=cid)
    subs = (player.get("subtitle") or {}).get("subtitles") or []
    if not subs:
        return None
    url = subs[0].get("subtitle_url") or ""
    if url.startswith("//"):
        url = "https:" + url
    parsed = urlparse(url)
    if parsed.scheme != "https" or not (parsed.hostname or "").endswith((".hdslb.com", ".bilibili.com", ".bilivideo.com")):
        return None
    response = client.get(url)
    response.raise_for_status()
    items = response.json().get("body")
    if not isinstance(items, list) or not items:
        return None
    return {"items": [{"from": int(float(it.get("from") or 0)), "content": it["content"].strip()} for it in items]}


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

    headers = {"User-Agent": USER_AGENT, "Referer": f"https://www.bilibili.com/video/{bvid}"}
    with httpx.Client(http2=True, timeout=8.0, headers=headers) as client:
        def query(kind: str) -> dict[str, Any]:
            try:
                data = _public_details(client, kind, bvid, info)
                if data is not None:
                    return {"data": data}
            except (httpx.HTTPError, httpx.InvalidURL, ValueError, KeyError, IndexError, TypeError, AttributeError, OverflowError):
                # 登录限制、风控或公开接口结构变化，只回退缺失的这一项。
                pass
            return _run_bili_json(calls[kind]) or {}

        # 热评、总结和字幕分别依赖 aid、up_mid 和首 P 的 cid。
        info: dict[str, Any] = {}
        info = query("info").get("data") or {}
        kinds = [kind for kind in calls if kind != "info"]
        with ThreadPoolExecutor(max_workers=3) as pool:
            results = dict(zip(kinds, pool.map(query, kinds)))
    return {
        "bvid": bvid,
        "info": info if isinstance(info, dict) else {},
        "summary": results["summary"].get("data"),
        "comments": _format_bili_comments(results["comments"]),
        "transcript": _format_bili_subtitles(results.get("subtitle")),
    }
