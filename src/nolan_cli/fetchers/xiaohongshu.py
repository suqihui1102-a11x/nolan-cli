from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..core.browser import close_tab, open_isolated_tab, wait_for_eval
from . import _download_images, _finish_run, _resolve_redirect, _write_note


XHS_EXTRACT_JS = r"""
(() => {
  const url = location.href;
  const bodyText = (document.body && document.body.innerText) ? document.body.innerText : '';
  const isBlocked404 = Boolean(
    location.pathname.startsWith('/404') ||
    /error_code=300031|当前笔记暂时无法浏览|笔记不存在|页面不见了/.test(url + ' ' + bodyText.slice(0, 800))
  );
  if (isBlocked404) {
    return {
      ready: false,
      blocked: true,
      loginRequired: false,
      url,
      reason: '当前笔记暂时无法浏览（通常因缺少 xsec_token、链接过期或需先打开搜索页获取有效链接）'
    };
  }

  const isVisible = (el) => {
    if (!el) return false;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || st.opacity === '0') return false;
    const r = el.getBoundingClientRect();
    return r.width > 10 && r.height > 10;
  };
  const loginModal = document.querySelector('.login-modal, .login-container, [class*="login-modal"]');
  const hasLoginModal = Boolean(
    isVisible(loginModal) ||
    /安全验证|拖动滑块|完成下列验证/.test(bodyText.slice(0, 1200))
  );

  let note = null;
  let comments = [];
  try {
    const st = window.__INITIAL_STATE__;
    if (st && st.note && st.note.noteDetailMap) {
      const map = st.note.noteDetailMap;
      for (const k of Object.keys(map)) {
        const entry = map[k];
        if (entry && entry.note && (entry.note.title || entry.note.desc)) {
          note = entry.note;
          if (entry.comments && Array.isArray(entry.comments.list)) {
            comments = entry.comments.list.slice(0, 20).map(c => ({
              user: (c.userInfo && c.userInfo.nickname) || '',
              content: c.content || '',
              likes: c.likeCount || 0
            }));
          }
          break;
        }
      }
    }
  } catch (e) {}

  if (note) {
    const imgs = (note.imageList || []).map(i => i.urlDefault || i.urlPre || i.url || '').filter(Boolean);
    const tags = (note.tagList || []).map(t => t.name).filter(Boolean);
    return {
      ready: true,
      blocked: false,
      loginRequired: false,
      url,
      title: note.title || '',
      desc: note.desc || '',
      author: (note.user && note.user.nickname) || '',
      tags,
      interact: note.interactInfo || {},
      images: imgs,
      comments,
      source: 'initial_state'
    };
  }

  const titleEl = document.querySelector('#detail-title, .note-content .title');
  const descEl = document.querySelector('#detail-desc, .note-content .desc, .note-text');
  const authorEl = document.querySelector('.author-wrapper .username, .user-name');
  const title = titleEl ? titleEl.innerText.trim() : '';
  const desc = descEl ? descEl.innerText.trim() : '';
  const imgEls = Array.from(document.querySelectorAll('.swiper-slide img, .note-slider-img, .media-container img'));
  const images = [...new Set(imgEls.map(img => img.src).filter(s => s && s.startsWith('http')))];
  const commentEls = Array.from(document.querySelectorAll('.comment-item, .list-container .content'));
  const domComments = commentEls.slice(0, 15).map(el => ({
    user: '',
    content: (el.innerText || '').trim().slice(0, 300),
    likes: 0
  })).filter(c => c.content);

  if (title || desc) {
    return {
      ready: true,
      blocked: false,
      loginRequired: false,
      url,
      title,
      desc,
      author: authorEl ? authorEl.innerText.trim() : '',
      tags: [],
      interact: {},
      images,
      comments: domComments,
      source: 'dom'
    };
  }

  return {
    ready: false,
    blocked: false,
    loginRequired: hasLoginModal,
    url,
    snippet: bodyText.slice(0, 300)
  };
})()
"""


def _fetch_xiaohongshu(url: str, stage_dir: Path, keep_tab: bool = False) -> dict[str, Any]:
    """Fetch a Xiaohongshu note (text, images, and top comments) via isolated Orca browser."""
    resolved_url = _resolve_redirect(url) if urlparse(url).hostname in {"xhslink.com", "www.xhslink.com"} else url
    page_id = open_isolated_tab(resolved_url, focus=False)
    data = wait_for_eval(
        page_id,
        XHS_EXTRACT_JS,
        predicate=lambda v: isinstance(v, dict) and (v.get("ready") or v.get("blocked") or v.get("loginRequired")),
        timeout_sec=14.0,
    )

    if isinstance(data, dict) and data.get("blocked"):
        if not keep_tab:
            close_tab(page_id)
        return {
            "ok": False,
            "status": "blocked_or_not_found",
            "platform": "xiaohongshu",
            "url": data.get("url") or resolved_url,
            "error": data.get("reason") or "当前笔记暂时无法浏览",
            "hint": "小红书直接访问 /explore/<id> 需要携带 xsec_token；请使用 `nolan search xiaohongshu` 返回的完整链接或 App 分享的 xhslink 短链。",
        }

    if not isinstance(data, dict) or not data.get("ready"):
        return {
            "ok": False,
            "status": "login_required",
            "platform": "xiaohongshu",
            "url": resolved_url,
            "page_id": page_id,
            "hint": "隔离浏览器中的小红书页面需要登录或验证，已保留该标签页。请在 Orca 中切到该 Tab 完成扫码/滑块后重试。",
            "raw": data,
        }

    if not keep_tab:
        close_tab(page_id)

    title = data.get("title") or (data.get("desc") or "").splitlines()[0:1] or ["小红书笔记"]
    if isinstance(title, list):
        title = title[0] if title else "小红书笔记"
    title = str(title).strip()[:60] or "小红书笔记"

    images = _download_images(data.get("images") or [], stage_dir / "images", "https://www.xiaohongshu.com/")
    final_dir = _finish_run(stage_dir, "xiaohongshu", title, resolved_url)
    saved_images = [str(final_dir / "images" / Path(name).name) for name in images]

    tags = data.get("tags") or []
    comments = data.get("comments") or []
    interact = data.get("interact") or {}

    lines = [
        "---",
        "platform: xiaohongshu",
        f"title: {json.dumps(title, ensure_ascii=False)}",
        f"author: {json.dumps(str(data.get('author') or ''), ensure_ascii=False)}",
        f"url: {data.get('url') or resolved_url}",
        f"tags: {json.dumps(tags, ensure_ascii=False)}",
        f"fetched_at: {datetime.now().isoformat(timespec='seconds')}",
        "---",
        "",
        f"# {title}",
        "",
        f"- 作者：{data.get('author') or '未知'}",
        f"- 链接：{data.get('url') or resolved_url}",
    ]
    if interact:
        lines.append(f"- 互动数据：{json.dumps(interact, ensure_ascii=False)}")
    if tags:
        lines.append(f"- 标签：{' '.join('#' + str(t) for t in tags)}")
    lines.extend(["", "## 正文", "", (data.get("desc") or "").strip()])

    if saved_images:
        lines.extend(["", "## 本地配图", ""])
        for p in saved_images:
            lines.append(f"- `{p}`")

    if comments:
        lines.extend(["", "## 热门评论摘录", ""])
        for c in comments:
            user = c.get("user") or "网友"
            likes = c.get("likes") or 0
            content = (c.get("content") or "").replace("\n", " ").strip()
            if content:
                lines.append(f"- **{user}**（赞 {likes}）：{content}")

    note_path = final_dir / "note.md"

    meta = {
        "ok": True,
        "status": "ok",
        "platform": "xiaohongshu",
        "title": title,
        "author": data.get("author") or "",
        "url": data.get("url") or resolved_url,
        "dir": str(final_dir),
        "note_path": str(note_path),
        "images": saved_images,
        "comments_count": len(comments),
        "source": data.get("source"),
    }
    return _write_note(final_dir, lines, meta)
