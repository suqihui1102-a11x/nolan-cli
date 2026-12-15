"""Orca isolated browser profile adapter (enforces scope=isolated and source=null)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import get_worktree_selector, load_config
from .workspace import ensure_inside_workspace


class BrowserIsolationError(RuntimeError):
    """Raised when browser isolation invariants are violated."""


def _run_orca(args: list[str], timeout: float = 30) -> dict[str, Any]:
    if not shutil.which("orca"):
        raise BrowserIsolationError("未在 PATH 中找到 `orca` CLI（小红书/抖音浏览器能力依赖 Orca 桌面端）")
    proc = subprocess.run(
        ["orca", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    raw = (proc.stdout or "").strip()
    if proc.returncode != 0 or not raw:
        raise RuntimeError("Orca 命令执行失败或无输出")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        decoder = json.JSONDecoder()
        data, _ = decoder.raw_decode(raw)
    if data.get("ok") is not True:
        raise RuntimeError("Orca 操作失败")
    return data.get("result") or {}


def ensure_orca_isolated_setup(workspace_dir: Path, profile_label: str = "nolan-studio") -> tuple[str, str]:
    """Idempotently create or reuse an isolated Orca browser profile and bind it to workspace_dir."""
    res = _run_orca(["tab", "profile", "list", "--json"])
    profiles = res.get("profiles") or []
    profile = next(
        (
            p
            for p in profiles
            if p.get("label") == profile_label and p.get("scope") == "isolated" and p.get("source") is None
        ),
        None,
    )
    if not profile:
        created = _run_orca(
            ["tab", "profile", "create", "--label", profile_label, "--scope", "isolated", "--json"]
        )
        profile = created.get("profile") or created
    profile_id = str(profile.get("id") or "")
    if not profile_id:
        raise BrowserIsolationError(f"创建 Orca 隔离 Profile 失败：{profile}")

    ws_str = str(ensure_inside_workspace(workspace_dir))
    repos_res = _run_orca(["repo", "list", "--json"])
    repos = repos_res.get("repos") or []
    repo = next((r for r in repos if r.get("path") == ws_str), None)
    if not repo:
        added = _run_orca(["repo", "add", "--path", ws_str, "--kind", "folder", "--json"])
        repo = added.get("repo") or added
    repo_id = str(repo.get("id") or "")
    if repo_id and repo.get("browserProfileId") != profile_id:
        _run_orca(["repo", "set", "--repo", f"id:{repo_id}", "--browser-profile", profile_id, "--json"])
    return profile_id, repo_id


def verify_isolated_profile() -> dict[str, Any]:
    """Hard check: target profile must exist, scope == 'isolated', and source is None."""
    cfg = load_config()
    profile_id = cfg.get("profile_id")
    if not profile_id:
        raise BrowserIsolationError("state/config.json 缺少 profile_id，请运行 `nolan init` 绑定隔离浏览器 Profile")

    return _verified_profile(os.getpid(), get_worktree_selector(), profile_id).copy()


@lru_cache(maxsize=8)
def _verified_profile(pid: int, worktree: str, profile_id: str) -> dict[str, Any]:
    res = _run_orca(["tab", "profile", "list", "--json"])
    profiles = res.get("profiles") or []
    matched = next((p for p in profiles if p.get("id") == profile_id), None)
    if not matched:
        raise BrowserIsolationError(f"未在 Orca 找到隔离 Profile：{profile_id}")
    if matched.get("scope") != "isolated":
        raise BrowserIsolationError(
            f"隔离校验失败：Profile {profile_id} scope={matched.get('scope')}，必须为 isolated"
        )
    if matched.get("source") is not None:
        raise BrowserIsolationError(
            f"隔离校验失败：Profile {profile_id} 存在导入来源 {matched.get('source')}，拒绝使用"
        )
    return matched


def extract_browser_page_id(res: dict[str, Any]) -> str | None:
    """Extract browserPageId from orca tab create / tab list response."""
    tab = res.get("tab") if isinstance(res.get("tab"), dict) else {}
    val = (
        res.get("browserPageId")
        or res.get("pageId")
        or tab.get("browserPageId")
        or tab.get("pageId")
        or tab.get("unifiedTabId")
        or tab.get("id")
        or res.get("unifiedTabId")
        or res.get("id")
    )
    return str(val) if val else None


def parse_orca_eval_result(res: dict[str, Any]) -> Any:
    """Parse orca eval --json response (objects are JSON-encoded strings in result.result)."""
    val = res["value"] if "value" in res else res.get("result", res)
    if isinstance(val, str):
        stripped = val.strip()
        if (stripped and stripped[0] in ("{", "[", '"')) or stripped in ("true", "false", "null"):
            try:
                return json.loads(stripped)
            except json.JSONDecodeError:
                return val
    return val


def open_isolated_tab(url: str, focus: bool = False) -> str:
    """Open a new tab under the verified isolated profile and return browserPageId."""
    profile = verify_isolated_profile()
    wt = get_worktree_selector()

    def list_tabs() -> list[dict[str, Any]]:
        tabs = _run_orca(["tab", "list", "--worktree", wt, "--json"]).get("tabs")
        if not isinstance(tabs, list) or any(not isinstance(t, dict) or not extract_browser_page_id(t) for t in tabs):
            raise BrowserIsolationError("无法确定已有标签页")
        return tabs

    before = {extract_browser_page_id(t) for t in list_tabs()}
    args = [
        "tab",
        "create",
        "--url",
        url,
        "--worktree",
        wt,
        "--profile",
        profile["id"],
        "--json",
    ]
    if focus:
        args.append("--focus")
    res = _run_orca(args, timeout=30)
    page_id = extract_browser_page_id(res)
    tab = res.get("tab") or {}
    if page_id in before or any(obj.get("profileId", profile["id"]) != profile["id"] for obj in (res, tab)):
        raise BrowserIsolationError("创建响应未指向新的隔离标签页")
    if page_id:
        return page_id
    added = [
        extract_browser_page_id(t) for t in list_tabs()
        if t.get("profileId") == profile["id"] and extract_browser_page_id(t) not in before
    ]
    if len(added) != 1:
        raise BrowserIsolationError("无法唯一识别新建的隔离标签页")
    return added[0]


def eval_on_tab(page_id: str, js_expression: str, timeout: float = 20) -> Any:
    res = _run_orca(
        [
            "eval",
            "--page",
            page_id,
            "--worktree",
            get_worktree_selector(),
            "--expression",
            js_expression,
            "--json",
        ],
        timeout=timeout,
    )
    return parse_orca_eval_result(res)


def close_tab(page_id: str) -> None:
    _run_orca(["tab", "close", "--page", page_id, "--worktree", get_worktree_selector(), "--json"], timeout=15)


def upload(page_id: str, selector: str, files: list[Path]) -> dict[str, Any]:
    checked = [ensure_inside_workspace(f) for f in files]
    if any(not p.is_file() or "," in str(p) for p in checked):
        raise ValueError("上传路径无效")
    return _run_orca([
        "upload", "--page", page_id, "--worktree", get_worktree_selector(),
        "--selector", selector, "--files", ",".join(map(str, checked)), "--json",
    ], timeout=60)


def fill(page_id: str, selector: str, value: str) -> None:
    _run_orca([
        "fill", "--page", page_id, "--worktree", get_worktree_selector(),
        "--selector", selector, "--value", value, "--json",
    ])


def snapshot(page_id: str) -> str:
    proc = subprocess.run(
        ["orca", "snapshot", "--page", page_id, "--worktree", get_worktree_selector()],
        capture_output=True, text=True, timeout=20,
    )
    return proc.stdout if proc.returncode == 0 else ""


def click_ref(page_id: str, ref: str) -> None:
    _run_orca([
        "click", "--page", page_id, "--worktree", get_worktree_selector(), "--element", f"@{ref}", "--json",
    ], timeout=20)


def wait_for_eval(
    page_id: str,
    js_expression: str,
    predicate,
    timeout_sec: float = 14.0,
    interval_sec: float = 1.2,
) -> Any:
    """Poll JS evaluation on tab until predicate returns True or timeout."""
    deadline = time.monotonic() + timeout_sec
    last_val: Any = None
    delays = iter((0.3, 0.5, 0.8))
    while (remaining := deadline - time.monotonic()) > 0:
        try:
            last_val = eval_on_tab(page_id, js_expression, timeout=min(20, remaining))
        except BrowserIsolationError:
            raise
        except (RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            pass
        else:
            if predicate(last_val):
                return last_val
        remaining = deadline - time.monotonic()
        if remaining > 0:
            time.sleep(min(next(delays, 1.2), interval_sec, remaining))
    return last_val
