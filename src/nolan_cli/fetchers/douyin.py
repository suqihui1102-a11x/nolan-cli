from __future__ import annotations

from pathlib import Path
from typing import Any

from ..core.browser import close_tab, open_isolated_tab, wait_for_eval
from . import _download_images


DOUYIN_DETAIL_JS = r"""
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
  const blocked = Boolean(
    isVisible(captchaEl) ||
    /拖动滑块|完成下列验证|验证失败/.test(bodyText.slice(0, 1000))
  );

  const descEl = document.querySelector('[data-e2e="detail-video-info"] h1, [data-e2e="video-desc"], h1');
  let desc = descEl ? descEl.innerText.trim() : '';
  if (!desc && document.title) {
    desc = document.title.replace(/\s*-\s*抖音\s*$/, '').trim();
  }

  const authorCandidates = [
    '[data-e2e="user-info"] [data-e2e="user-info-nickname"]',
    '[data-e2e="user-info"] a[href*="/user/"]',
    '[data-e2e="feed-video-nickname"]',
    '.account-name',
    'a[href*="/user/"] span'
  ];
  let author = '';
  for (const sel of authorCandidates) {
    const el = document.querySelector(sel);
    const txt = el ? el.innerText.trim().replace(/^@/, '') : '';
    if (txt && txt.length <= 40 && !/关注|粉丝|获赞/.test(txt)) {
      author = txt;
      break;
    }
  }

  let chapters = '';
  const chIdx = bodyText.indexOf('章节要点');
  if (chIdx >= 0) {
    const endMarkers = ['内容由AI生成', '展开', '全部评论', '发布时间：'];
    let endIdx = chIdx + 1800;
    for (const m of endMarkers) {
      const idx = bodyText.indexOf(m, chIdx + 4);
      if (idx > chIdx && idx < endIdx) endIdx = idx;
    }
    chapters = bodyText.slice(chIdx + 4, endIdx).trim();
  }

  // 只保留正文配图，排除页脚、侧栏、头像和消息图标。
  const imgSet = new Set();
  const images = [];
  for (const img of Array.from(document.querySelectorAll('img'))) {
    if (img.closest('footer, header, nav, [class*="conversation"], [class*="sidebar"]')) continue;
    const src = img.currentSrc || img.src || '';
    if (!src || !src.startsWith('http') || imgSet.has(src)) continue;
    if (!/douyinpic\.com/i.test(src)) continue;
    if (/avatar|RELATED_AWEME|FAVORITE|user_avatar|qrcode|license|beian|footer/i.test(src)) continue;
    const w = img.naturalWidth || 0;
    const h = img.naturalHeight || 0;
    if ((src.includes('~noop') && (w >= 600 || h >= 600)) || w >= 900 || h >= 900) {
      imgSet.add(src);
      images.push(src);
    }
  }

  const comments = [];
  const seenCmt = new Set();
  for (const el of Array.from(document.querySelectorAll('[data-e2e="comment-item"]'))) {
    const raw = (el.innerText || '').trim().replace(/\n+/g, ' ').replace(/\s{2,}/g, ' ');
    if (!raw || raw.length < 4) continue;
    const key = raw.slice(0, 60);
    if (seenCmt.has(key)) continue;
    seenCmt.add(key);
    comments.push(raw.slice(0, 420));
    if (comments.length >= 15) break;
  }

  const ready = Boolean(desc || chapters || images.length > 0 || comments.length > 0);
  return { ready, blocked, url: location.href, desc, author, chapters, images, comments };
})()
"""


def _fetch_douyin_browser_detail(url: str, images_dir: Path, keep_tab: bool = False) -> dict[str, Any]:
    """Fetch Douyin title, author, official chapter notes, gallery images, and top comments via isolated browser."""
    page_id = open_isolated_tab(url, focus=False)

    data = wait_for_eval(
        page_id,
        DOUYIN_DETAIL_JS,
        predicate=lambda v: isinstance(v, dict)
        and (
            v.get("blocked")
            or (v.get("ready") and (v.get("comments") or v.get("images") or v.get("chapters")))
        ),
        timeout_sec=10.0,
        interval_sec=1.5,
    )
    if not isinstance(data, dict):
        if not keep_tab:
            close_tab(page_id)
        return {}

    if data.get("blocked"):
        return {"blocked": True, "page_id": page_id}

    if not keep_tab:
        close_tab(page_id)

    data["saved_images"] = _download_images(data.get("images") or [], images_dir, "https://www.douyin.com/")
    return data
