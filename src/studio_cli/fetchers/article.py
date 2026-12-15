from __future__ import annotations

import json
from datetime import datetime
from itertools import groupby
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup

from . import USER_AGENT, _finish_run, _write_note


def _fetch_article(url: str, platform: str, stage_dir: Path) -> dict[str, Any]:
    """Fetch a WeChat Official Account article (including nested <section> blocks) or generic web article."""
    with httpx.Client(follow_redirects=True, timeout=20.0, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(url)
        resp.raise_for_status()
        html = resp.text
        final_url = str(resp.url)

    soup = BeautifulSoup(html, "html.parser")
    if platform == "wechat":
        title_el = soup.select_one("#activity-name") or soup.find("title")
        author_el = soup.select_one("#js_name") or soup.select_one(".rich_media_meta_nickname")
        content_el = soup.select_one("#js_content") or soup.body
    else:
        title_el = soup.find("h1") or soup.find("title")
        author_el = None
        content_el = soup.find("article") or soup.find("main") or soup.body

    title = title_el.get_text(" ", strip=True) if title_el else final_url
    author = author_el.get_text(" ", strip=True) if author_el else ""

    for tag in (content_el.select("script, style, noscript") if content_el else []):
        tag.decompose()

    paragraphs: list[str] = []
    if content_el:
        block_tags = ["h1", "h2", "h3", "h4", "p", "li", "pre", "blockquote", "section"]
        # 按最近的块元素分组，保留嵌套 section 前后的直接文本，避免重复提取子段落。
        blocks = (
            (text.find_parent(block_tags), text.strip()) for text in content_el.strings if text.strip()
        )
        for _, group in groupby(blocks, key=lambda pair: id(pair[0])):
            parts = list(group)
            el = parts[0][0]
            if el is None:
                continue
            txt = " ".join(text for _, text in parts)
            if el.name in ("h1", "h2", "h3", "h4"):
                level = int(el.name[1])
                paragraphs.append(f"{'#' * min(level + 1, 4)} {txt}")
            elif el.name == "li":
                paragraphs.append(f"- {txt}")
            elif el.name == "blockquote":
                paragraphs.append(f"> {txt}")
            elif el.name == "pre":
                paragraphs.append(f"```\n{txt}\n```")
            else:
                paragraphs.append(txt)
    if not paragraphs and content_el:
        paragraphs = [line.strip() for line in content_el.get_text("\n").splitlines() if line.strip()]

    deduped: list[str] = []
    for p in paragraphs:
        if not deduped or deduped[-1] != p:
            deduped.append(p)

    final_dir = _finish_run(stage_dir, platform, title, final_url)
    lines = [
        "---",
        f"platform: {platform}",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        f"author: {json.dumps(author, ensure_ascii=False)}",
        f"url: {final_url}",
        f"fetched_at: {datetime.now().isoformat(timespec='seconds')}",
        "---",
        "",
        f"# {title}",
        "",
        f"- 来源链接：{final_url}",
    ]
    if author:
        lines.append(f"- 来源账号：{author}")
    lines.extend(["", "## 正文", "", "\n\n".join(deduped)])

    note_path = final_dir / "note.md"

    meta = {
        "ok": True,
        "status": "ok",
        "platform": platform,
        "title": title,
        "author": author,
        "url": final_url,
        "dir": str(final_dir),
        "note_path": str(note_path),
        "paragraphs_count": len(deduped),
    }
    return _write_note(final_dir, lines, meta)
