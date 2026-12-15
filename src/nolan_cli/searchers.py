"""Low-frequency keyword search across Bilibili, YouTube, Xiaohongshu, and Douyin."""

from __future__ import annotations

import json
import shutil
import subprocess
from typing import Any
from urllib.parse import quote

from .core.browser import close_tab, open_isolated_tab, wait_for_eval


def search_youtube(query: str, limit: int = 8) -> dict[str, Any]:
    if not shutil.which("yt-dlp"):
        return {"ok": False, "platform": "youtube", "error": "本机未找到 yt-dlp"}

    proc = subprocess.run(
        [
            "yt-dlp",
            "--ignore-config",
            f"ytsearch{limit}:{query}",
            "--flat-playlist",
            "--dump-single-json",
            "--no-warnings",
        ],
        capture_output=True,
        text=True,
        timeout=45,
    )
    if proc.returncode != 0:
        return {"ok": False, "platform": "youtube", "error": "YouTube 搜索失败"}

    data = json.loads(proc.stdout)
    items = []
    entries = data.get("entries") if isinstance(data, dict) else data
    if not isinstance(entries, list):
        entries = []
    for e in entries[:limit]:
        if not isinstance(e, dict):
            continue
        vid = e.get("id")
        url = e.get("url") or (f"https://www.youtube.com/watch?v={vid}" if vid else "")
        if url and not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={url}"
        items.append(
            {
                "title": e.get("title") or "",
                "author": e.get("channel") or e.get("uploader") or "",
                "duration_sec": e.get("duration"),
                "views": e.get("view_count"),
                "url": url,
            }
        )
    return {"ok": True, "platform": "youtube", "query": query, "count": len(items), "items": items}


def search_bilibili(query: str, limit: int = 8, order: str = "default") -> dict[str, Any]:
    if not shutil.which("bili"):
        return {
            "ok": False,
            "platform": "bilibili",
            "error": "未找到全局命令 bili，请运行 `uv tool install bili-agent`",
        }

    proc = subprocess.run(
        ["bili", "search", "video", query, "--order", order, "--size", str(limit)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    raw = (proc.stdout or "").strip()
    if not raw:
        return {"ok": False, "platform": "bilibili", "error": "bili 无输出"}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return {"ok": False, "platform": "bilibili", "error": "无法解析 B 站搜索结果"}

    if isinstance(data, list):
        data = {"ok": True, "data": data}
    if not isinstance(data, dict) or (proc.returncode and data.get("ok")):
        return {"ok": False, "platform": "bilibili", "error": "B 站搜索失败"}
    if not data.get("ok"):
        err = data.get("error") if isinstance(data.get("error"), dict) else {}
        return {
            "ok": False,
            "status": err.get("code", "error"),
            "platform": "bilibili",
            "error": err.get("message", "B 站搜索失败"),
            "hint": err.get("hint") or "如需完整搜索与字幕，可运行 `bili auth login` 独立扫码登录。",
        }

    payload = data.get("data") or {}
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        rows = payload.get("items") or payload.get("results") or payload.get("videos") or []
    else:
        rows = []
    items = []
    if not isinstance(rows, list):
        rows = []
    for r in rows[:limit]:
        if not isinstance(r, dict):
            continue
        bvid = r.get("bvid") or r.get("id") or ""
        url = r.get("url") or (f"https://www.bilibili.com/video/{bvid}" if bvid else "")
        raw_author = r.get("author") or r.get("owner")
        if isinstance(raw_author, dict):
            author_name = raw_author.get("name") or ""
        else:
            author_name = raw_author if isinstance(raw_author, str) else ""
        items.append(
            {
                "title": r.get("title") or "",
                "author": author_name,
                "bvid": bvid,
                "views": r.get("views") or r.get("play"),
                "duration": r.get("duration"),
                "published_at": r.get("published_at") or r.get("pubdate"),
                "url": url,
            }
        )
    return {"ok": True, "platform": "bilibili", "query": query, "count": len(items), "items": items}


XHS_SEARCH_JS = r"""
(() => {
  const isVisible = (el) => {
    if (!el) return false;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  const loginModal = document.querySelector('.login-modal, .login-container, [class*="login-modal"]');
  const loginRequired = Boolean(
    isVisible(loginModal) ||
    /安全验证|拖动滑块|完成下列验证/.test(bodyText.slice(0, 1200))
  );

  const cards = Array.from(document.querySelectorAll('section.note-item, .feeds-container section'));
  const items = [];
  for (const card of cards) {
    const tokenLink = card.querySelector('a[href*="xsec_token"][href*="/search_result/"], a[href*="xsec_token"][href*="/explore/"], a.cover, a.title');
    const fallbackLink = card.querySelector('a[href*="/explore/"]');
    const rawHref = (tokenLink && tokenLink.href) || (fallbackLink && fallbackLink.href) || '';
    if (!rawHref) continue;

    let url = rawHref;
    try {
      const u = new URL(rawHref);
      if (u.pathname.startsWith('/search_result/')) {
        u.pathname = u.pathname.replace('/search_result/', '/explore/');
      }
      if (u.searchParams.get('xsec_token') && !u.searchParams.get('xsec_source')) {
        u.searchParams.set('xsec_source', 'pc_search');
      }
      url = u.toString();
    } catch (e) {}

    const titleEl = card.querySelector('.title span, .title, a.title');
    const authorEl = card.querySelector('.author .name, .name');
    const likeEl = card.querySelector('.like-wrapper .count, .count');
    const title = titleEl ? titleEl.innerText.trim() : '';
    if (title || url.includes('/explore/')) {
      items.push({
        title: title || '(无标题图文)',
        author: authorEl ? authorEl.innerText.trim() : '',
        likes: likeEl ? likeEl.innerText.trim() : '',
        url
      });
    }
  }
  return { ready: items.length > 0, loginRequired: items.length === 0 && loginRequired, items };
})()
"""


DOUYIN_SEARCH_JS = r"""
(() => {
  const isVisible = (el) => {
    if (!el) return false;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  const captchaEl = document.querySelector('[class*="captcha"], iframe[src*="verify"]');
  const loginRequired = Boolean(
    isVisible(captchaEl) ||
    /拖动滑块|完成下列验证|验证失败/.test(bodyText.slice(0, 1200))
  );

  const cards = Array.from(document.querySelectorAll('[data-e2e="scroll-list"] > li'));
  const seen = new Set();
  const items = [];
  for (const li of cards) {
    const a = li.querySelector('a[href*="/video/"], a[href*="/note/"]');
    const href = a ? a.href : '';
    if (!href || seen.has(href)) continue;
    seen.add(href);
    const lines = (li.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
    let duration = '';
    let likes = '';
    let author = '';
    let published_at = '';
    const titleParts = [];
    for (const line of lines) {
      if (!duration && /^\d{1,2}:\d{2}(:\d{2})?$/.test(line)) {
        duration = line;
      } else if (!likes && /^[\d.]+[万亿]?$/.test(line)) {
        likes = line;
      } else if (!author && line.startsWith('@')) {
        author = line.slice(1).trim();
      } else if (!published_at && /(分钟前|小时前|天前|周前|月前|年前|刚刚|\d{4}-\d{2}-\d{2})/.test(line) && line.length <= 16) {
        published_at = line;
      } else {
        titleParts.push(line);
      }
    }
    const title = titleParts.join(' ').trim();
    if (!title) continue;
    items.push({
      title: title.slice(0, 180),
      author,
      likes,
      duration,
      published_at,
      url: href
    });
  }
  return { ready: items.length > 0, loginRequired: items.length === 0 && loginRequired, items };
})()
"""


def _search_via_isolated_browser(platform: str, query: str, limit: int = 8) -> dict[str, Any]:
    if platform == "xiaohongshu":
        url = f"https://www.xiaohongshu.com/search_result?keyword={quote(query)}&source=web_search_result_notes"
        js = XHS_SEARCH_JS
    elif platform == "douyin":
        url = f"https://www.douyin.com/search/{quote(query)}?type=video"
        js = DOUYIN_SEARCH_JS
    else:
        raise ValueError(f"不支持的浏览器搜索平台：{platform}")

    page_id = open_isolated_tab(url, focus=False)
    data = wait_for_eval(
        page_id,
        js,
        predicate=lambda v: isinstance(v, dict) and (v.get("ready") or v.get("loginRequired")),
        timeout_sec=14.0,
    )

    if not isinstance(data, dict) or not data.get("ready"):
        return {
            "ok": False,
            "status": "login_required",
            "platform": platform,
            "query": query,
            "page_id": page_id,
            "hint": f"隔离浏览器中的 {platform} 搜索页需要扫码登录或过滑块，已保留该标签页；请在 Orca 切到该 Tab 完成一次登录后重试。",
        }

    close_tab(page_id)
    items = (data.get("items") or [])[:limit]
    return {"ok": True, "platform": platform, "query": query, "count": len(items), "items": items}


def search_platform(platform: str, query: str, limit: int = 8, order: str = "default") -> dict[str, Any]:
    p = platform.lower().strip()
    if p in ("yt", "youtube"):
        return search_youtube(query, limit=limit)
    if p in ("bili", "bilibili"):
        return search_bilibili(query, limit=limit, order=order)
    if p in ("xhs", "xiaohongshu"):
        return _search_via_isolated_browser("xiaohongshu", query, limit=limit)
    if p in ("dy", "douyin"):
        return _search_via_isolated_browser("douyin", query, limit=limit)
    return {"ok": False, "error": f"不支持的搜索平台：{platform}（支持 bilibili / youtube / xiaohongshu / douyin）"}
