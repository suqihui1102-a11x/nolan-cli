"""Draft-only multi-platform stagers (Xiaohongshu / Douyin / Bilibili).

Safety invariant: NEVER clicks any button containing '发布' (publish). Only saves drafts or leaves preview tabs open.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .core.browser import click_ref, close_tab, eval_on_tab, fill, open_isolated_tab, snapshot, upload, wait_for_eval
from .core.workspace import ensure_inside_workspace
from .media.cards import validate_xhs_copy


def _fill_contenteditable(page_id: str, selector: str, text: str) -> bool:
    """Fill ProseMirror / DraftJS contenteditable editors and trigger framework events."""
    js = f"""(() => {{
      const el = document.querySelector({json.dumps(selector)});
      if (!el) return false;
      el.focus();
      const sel = window.getSelection();
      const range = document.createRange();
      range.selectNodeContents(el);
      sel.removeAllRanges();
      sel.addRange(range);
      const ok = document.execCommand('insertText', false, {json.dumps(text)});
      if (!ok || !(el.innerText || '').trim()) {{
        el.innerText = {json.dumps(text)};
        el.dispatchEvent(new InputEvent('input', {{ bubbles: true, data: {json.dumps(text)} }}));
      }}
      el.dispatchEvent(new Event('change', {{ bubbles: true }}));
      return (el.innerText || '').trim() === {json.dumps(text)};
    }})()"""
    return eval_on_tab(page_id, js) is True


_DRAFT_LABELS = ("暂存离开", "存草稿", "保存草稿")


def _click_exact_draft_button(page_id: str, *, modal: bool = False) -> dict[str, Any]:
    if not modal:
        for line in snapshot(page_id).splitlines():
            match = re.fullmatch(r'\s*(?:-\s*)?button\s+"([^"]+)"\s+\[ref=(e\d+)\]\s*', line)
            if not match:
                continue
            label = re.sub(r"\s+", "", match[1])
            if "发布" in label or label not in _DRAFT_LABELS:
                continue
            click_ref(page_id, match[2])
            return {"clicked": True, "label": label, "via": "orca_snapshot", "ref": match[2]}

    # 弹窗上下文和按钮文字必须在同一次 DOM 求值中验证。
    labels = (*_DRAFT_LABELS, "确定", "确认") if modal else _DRAFT_LABELS
    js = r"""(() => {
      const modal = MODAL;
      const allowed = new Set(LABELS);
      const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
          && getComputedStyle(el).opacity !== '0';
      const dialogs = [...document.querySelectorAll('.d-modal, [role="dialog"]')].filter(visible);
      if (modal ? dialogs.length !== 1 : dialogs.length > 0) return {clicked:false};
      const root = modal ? dialogs[0] : document;
      if (modal) {
        const context = (root.innerText || '').replace(/\s+/g, '');
        if (!/暂存|草稿|离开/.test(context) || /发布|删除|丢弃|不保存|放弃|舍弃|不暂存|丢失|不会保存/.test(context)) {
          return {clicked:false};
        }
      }
      for (const el of root.querySelectorAll('button, [role="button"]')) {
        if (!visible(el) || el.matches(':disabled, [aria-disabled="true"]')) continue;
        const names = [el.innerText, el.getAttribute('aria-label'), el.title]
          .filter(Boolean).map(s => s.replace(/\s+/g, ''));
        if (!names.length || names.some(s => s.includes('发布') || !allowed.has(s))) continue;
        el.click();
        return {clicked:true, label:names[0], via:'dom', tag:el.tagName};
      }
      return {clicked:false};
    })()""".replace("MODAL", json.dumps(modal)).replace("LABELS", json.dumps(labels))
    res = eval_on_tab(page_id, js)
    if isinstance(res, dict) and res.get("clicked") is True and res.get("label") in labels:
        return res
    return {"clicked": False}


_DRAFT_STATE = r"""(() => {
  const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible';
  const modal = [...document.querySelectorAll('.d-modal, [role="dialog"]')].some(visible);
  const messages = [...document.querySelectorAll('[role="alert"], [role="status"], [class*="toast"], [class*="message"]')]
      .filter(el => visible(el) && !el.closest('[contenteditable]'))
      .map(el => (el.innerText || '').trim());
  const saved = messages.some(t => /^(已保存至草稿箱|已存入草稿箱|已保存到草稿箱|草稿保存成功|保存草稿成功|暂存成功|已暂存)[！!。]?$/.test(t));
  const failed = messages.some(t => /保存失败|暂存失败|草稿失败|上传失败|未能保存/.test(t));
  return {url:location.origin + location.pathname, modal, saved, failed};
})()"""


def _confirmed(page_id: str, before: str, xhs: bool) -> bool:
    origin = f"https://{urlsplit(before).netloc}/"

    def outcome(state: Any) -> bool:
        if not isinstance(state, dict) or state.get("modal") is not False or state.get("failed"):
            return False
        url = state.get("url") or ""
        if not url.startswith(origin) or re.search(r"/(login|verify|error|captcha)(/|$)", url):
            return False
        if state.get("saved") is True:
            return True
        return url != before and bool(re.search(r"/(drafts?|manage|home)/?$", url))

    def finished(state: Any) -> bool:
        return isinstance(state, dict) and (
            state.get("failed") or outcome(state) or (xhs and state.get("modal") is True)
        )

    state = wait_for_eval(page_id, _DRAFT_STATE, finished)
    if not isinstance(state, dict) or state.get("failed"):
        return False
    if xhs and state.get("modal") is True:
        if state.get("url") != before or not _click_exact_draft_button(page_id, modal=True)["clicked"]:
            return False
        state = wait_for_eval(page_id, _DRAFT_STATE, lambda v: outcome(v) or (isinstance(v, dict) and v.get("failed")))
    return outcome(state)


def _stage_browser(
    platform: str, files: list[Path], title: str, body: str, save_draft: bool, keep_tab: bool,
) -> dict[str, Any]:
    xhs = platform == "xiaohongshu"
    if xhs:
        url = "https://creator.xiaohongshu.com/publish/publish?from=menu&target=image"
        upload_sel = "input.upload-input"
        title_sel = 'input[placeholder="填写标题会有更多赞哦"]'
        editor = "div.tiptap.ProseMirror"
    else:
        url = "https://creator.douyin.com/creator-micro/content/upload"
        upload_sel = 'input[type="file"]'
        title_sel = 'input[placeholder="填写作品标题，为作品获得更多流量"]'
        editor = 'div[contenteditable="true"]'

    page_id = open_isolated_tab(url, focus=not save_draft)
    failure = {"ok": False, "platform": platform, "page_id": page_id}
    try:
        ready = wait_for_eval(
            page_id, f"Boolean(document.querySelector({json.dumps(upload_sel)}))",
            lambda v: v is True, timeout_sec=14,
        )
        if ready is not True:
            return {**failure, "status": "login_required", "hint": "未检测到上传控件，请确认已登录创作者平台。"}
        up = upload(page_id, upload_sel, files)
        if up.get("uploaded", len(files)) != len(files):
            return {**failure, "error": "上传数量不符，已保留标签页。"}
        form_ready = wait_for_eval(
            page_id, f"Boolean(document.querySelector({json.dumps(title_sel)}))",
            lambda v: v is True, timeout_sec=16 if xhs else 25,
        )
        if form_ready is not True:
            return {**failure, "status": "form_timeout", "error": "未等到编辑表单就绪，已保留标签页供检查。"}

        fill(page_id, title_sel, title)
        body_ok = not body or _fill_contenteditable(page_id, editor, body)
        result = {
            **failure, "mode": "preview_ready", "uploaded_count": up.get("uploaded", len(files)),
            "title": title, "body_filled": body_ok, "draft_click": {"clicked": False},
        }
        if body_ok is not True:
            return result
        complete = wait_for_eval(
            page_id,
            r"""((titleSelector, editorSelector, titleValue, bodyValue, count) => {
              const title = document.querySelector(titleSelector);
              if (!title || title.value !== titleValue) return false;
              const editor = document.querySelector(editorSelector);
              if (bodyValue && (!editor || editor.innerText.trim() !== bodyValue)) return false;
              const signals = [...document.querySelectorAll(
                'button, [role="button"], [role="alert"], [role="status"], [class*="upload"], [class*="progress"], [class*="video"]'
              )].filter(el => el.getClientRects().length && !el.closest('[contenteditable]') && !el.contains(editor))
                .map(el => el.innerText || '').join(' ');
              if (/上传中|正在上传|上传失败|上传错误|处理中|处理失败/.test(signals)) return false;
              if (count === 0) return /重新上传|上传完成|上传成功|更换视频/.test(signals);
              return [...document.querySelectorAll('[class*="preview"] img, [class*="upload"] img, [class*="sortable"] img')]
                  .filter(el => el.complete && el.naturalWidth && el.getClientRects().length).length >= count;
            })(...""" + json.dumps([title_sel, editor, title, body, len(files) if xhs else 0]) + ")",
            lambda v: v is True, timeout_sec=35,
        )
        if complete is not True:
            return result
        if not save_draft:
            return {**result, "ok": True}

        before = eval_on_tab(page_id, _DRAFT_STATE)
        if not isinstance(before, dict) or before.get("failed"):
            return result
        if before.get("saved") is not False or before.get("modal") is not False:
            return result
        if not (before.get("url") or "").startswith(f"https://{urlsplit(url).netloc}/"):
            return result
        click = _click_exact_draft_button(page_id)
        result["draft_click"] = click
        if click["clicked"] is not True or not _confirmed(page_id, before["url"], xhs):
            return result
        if not keep_tab:
            close_tab(page_id)
        return {**result, "ok": True, "mode": "draft_saved", "page_id": page_id if keep_tab else None}
    except Exception:
        return {**failure, "error": "草稿操作未能确认，已保留标签页供检查。"}


def stage_xiaohongshu(
    images: list[Path], title: str, body: str, save_draft: bool = False, keep_tab: bool = False,
) -> dict[str, Any]:
    warnings = validate_xhs_copy(title, body)
    if warnings:
        return {"ok": False, "platform": "xiaohongshu", "status": "validation_failed", "warnings": warnings}
    if not images:
        return {"ok": False, "platform": "xiaohongshu", "status": "invalid_input", "error": "至少需要提供 1 张图片"}
    return _stage_browser("xiaohongshu", images, title.strip(), body.strip(), save_draft, keep_tab)


def stage_douyin(
    video_path: Path, title: str, body: str = "", save_draft: bool = False, keep_tab: bool = False,
) -> dict[str, Any]:
    return _stage_browser("douyin", [video_path], title.strip()[:30], body.strip(), save_draft, keep_tab)


def _bili_error(data: dict[str, Any], message: str) -> str | dict[str, Any]:
    # 保留结构化错误的字段，不回显可能含命令参数和正文的第三方消息。
    error = data.get("error")
    if not isinstance(error, dict):
        return message
    safe = {key: None for key in error}
    if "code" in error:
        code = error["code"]
        safe["code"] = code if isinstance(code, int) or re.fullmatch(r"[A-Z0-9_]+", str(code)) else "ERROR"
    safe["message"] = message
    return safe


def stage_bilibili_article(
    title: str,
    html_body: str,
    cover_image: Path | None = None,
    category: int = 34,
) -> dict[str, Any]:
    """Save a Bilibili column draft via `bili` CLI (never calls `publish`)."""
    if not shutil.which("bili"):
        return {"ok": False, "platform": "bilibili", "error": "未安装全局命令 bili（`uv tool install bili-agent`）"}

    cover_url = ""
    if cover_image:
        img_path = ensure_inside_workspace(cover_image)
        p_img = subprocess.run(["bili", "article", "image", str(img_path)], capture_output=True, text=True, timeout=45)
        img_data = json.loads((p_img.stdout or "{}").strip())
        if p_img.returncode or img_data.get("ok") is not True:
            return {"ok": False, "platform": "bilibili", "step": "upload_image", "error": _bili_error(img_data, "封面上传失败")}
        cover_url = (img_data.get("data") or {}).get("url") or ""
        if not cover_url:
            return {"ok": False, "platform": "bilibili", "step": "upload_image", "error": "未收到封面地址"}

    cmd = [
        "bili",
        "article",
        "draft",
        "--title",
        title.strip()[:40],
        "--content",
        html_body,
        "--category",
        str(category),
    ]
    if cover_url:
        cmd.extend(["--cover", cover_url])

    p_draft = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    draft_data = json.loads((p_draft.stdout or "{}").strip())
    if p_draft.returncode or draft_data.get("ok") is not True:
        return {"ok": False, "platform": "bilibili", "step": "create_draft", "error": _bili_error(draft_data, "专栏草稿创建失败")}

    return {
        "ok": True,
        "platform": "bilibili",
        "mode": "article_draft_saved",
        "cover_url": cover_url,
        "data": draft_data.get("data"),
    }


def stage_bilibili_video_dry_run(
    video_path: Path,
    title: str,
    tags: list[str],
    desc: str = "",
    cover_image: Path | None = None,
) -> dict[str, Any]:
    """Dry-run Bilibili video upload via `bili --dry-run upload video` (zero public submission)."""
    if not shutil.which("bili"):
        return {"ok": False, "platform": "bilibili", "error": "未安装全局命令 bili（`uv tool install bili-agent`）"}
    vp = ensure_inside_workspace(video_path)
    cmd = ["bili", "--dry-run", "upload", "video", str(vp), "--title", title.strip()[:80], "--private"]
    for t in (tags or ["AI", "效率工具"])[:10]:
        cmd.extend(["--tag", t])
    if desc.strip():
        cmd.extend(["--desc", desc.strip()[:2000]])
    if cover_image:
        cmd.extend(["--cover", str(ensure_inside_workspace(cover_image))])
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
    raw = (proc.stdout or "").strip()
    data = json.loads(raw) if raw else {}
    ok = proc.returncode == 0 and data.get("ok") is True
    return {
        "ok": ok,
        "platform": "bilibili",
        "mode": "video_dry_run",
        "data": data.get("data") if ok else None,
        "error": None if ok else _bili_error(data, "视频预演失败"),
    }
