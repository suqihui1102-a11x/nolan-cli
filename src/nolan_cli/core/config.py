"""工作区配置与名称生成。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .workspace import ensure_inside_workspace, get_workspace_root


def get_worktree_selector() -> str:
    return f"path:{get_workspace_root()}"


def default_config(
    workspace_dir: Path | None = None,
    profile_id: str = "",
    profile_label: str = "nolan-studio",
    repo_id: str = "",
    brand: str = "Nolan Studio",
    bot_name: str = "",
) -> dict[str, Any]:
    ws = str((workspace_dir or get_workspace_root()).expanduser().resolve())
    return {
        "profile_id": profile_id,
        "profile_label": profile_label,
        "repo_id": repo_id,
        "workspace_dir": ws,
        "brand": brand,
        "bot_name": bot_name,
        "platforms": {
            "douyin": {
                "read": True,
                "write_mode": "draft_only",
                "creator_url": "https://creator.douyin.com/",
                "search_url": "https://www.douyin.com/search/",
            },
            "xiaohongshu": {
                "read": True,
                "write_mode": "draft_only",
                "creator_url": "https://creator.xiaohongshu.com/",
                "web_url": "https://www.xiaohongshu.com/",
            },
            "bilibili": {
                "read": True,
                "write_mode": "draft_or_cli",
                "creator_url": "https://member.bilibili.com/",
            },
            "youtube": {"read": True, "write_mode": "disabled"},
            "wechat": {"read": True, "write_mode": "disabled"},
        },
        "ai_keywords": [
            "AI Agent workflow",
            "Claude Code",
            "AI video automation",
        ],
        "creators": {
            "douyin": [],
            "xiaohongshu": [],
            "bilibili": [],
            "youtube": [],
        },
    }


def load_config(allow_missing: bool = False) -> dict[str, Any]:
    cfg_path = ensure_inside_workspace(get_workspace_root() / "state" / "config.json")
    if not cfg_path.exists():
        if allow_missing:
            return {}
        raise FileNotFoundError(
            f"未找到配置文件：{cfg_path}。请先运行 `nolan init` 初始化隔离工作区。"
        )
    return json.loads(cfg_path.read_text(encoding="utf-8"))


def save_config(cfg: dict[str, Any]) -> Path:
    cfg_path = ensure_inside_workspace(get_workspace_root() / "state" / "config.json")
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return cfg_path


def slugify(text: str, max_len: int = 42) -> str:
    cleaned = re.sub(r"[^\w\u4e00-\u9fff-]+", "-", (text or "").strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    if not cleaned:
        cleaned = "item"
    return cleaned[:max_len].strip("-_") or "item"
