"""初始化工作区并检查工具和隔离配置。"""

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from .. import __version__
from ..media.cards import find_chrome_binary
from .browser import ensure_orca_isolated_setup, verify_isolated_profile
from .config import default_config, load_config, save_config
from .workspace import ensure_inside_studio, get_studio_root


def initialize(args: argparse.Namespace) -> dict[str, Any]:
    """Initialize isolated studio workspace, config.json, and optional Orca isolated browser profile."""
    if args.dir:
        os.environ["CREATOR_STUDIO_HOME"] = str(Path(args.dir).expanduser().resolve())
    root = get_studio_root()
    for sub in ("inbox", "projects", "templates", "state"):
        ensure_inside_studio(root / sub).mkdir(parents=True, exist_ok=True)

    existing = load_config(allow_missing=True)
    profile_id = str(existing.get("profile_id") or "")
    repo_id = str(existing.get("repo_id") or "")
    orca_status = "skipped"

    if not args.skip_orca and shutil.which("orca"):
        try:
            profile_id, repo_id = ensure_orca_isolated_setup(root, profile_label=args.profile_label)
            orca_status = "bound"
        except Exception as e:
            orca_status = f"failed: {type(e).__name__}"
    elif not args.skip_orca:
        orca_status = "orca_not_found"

    cfg = default_config(
        workspace_dir=root,
        profile_id=profile_id,
        profile_label=args.profile_label,
        repo_id=repo_id,
        brand=args.brand or existing.get("brand") or "Creator Studio",
        bot_name=args.bot_name if args.bot_name is not None else str(existing.get("bot_name") or ""),
    )
    # 再次初始化时保留用户配置。
    for keep_key in ("ai_keywords", "creators", "platforms"):
        if keep_key in existing:
            cfg[keep_key] = existing[keep_key]
    cfg_path = save_config(cfg)

    return {
        "ok": True,
        "workspace_dir": str(root),
        "config_path": str(cfg_path),
        "orca_status": orca_status,
        "profile_id": profile_id or None,
        "repo_id": repo_id or None,
        "next_steps": [
            "Run `studio doctor` to verify tools & isolation.",
            "If using Orca, run `studio browser login xiaohongshu` / `studio browser login douyin` once to sign in inside the isolated profile.",
            "Optional for Bilibili: `uv tool install bili-agent && bili auth login`.",
        ],
    }


def doctor() -> dict[str, Any]:
    root = get_studio_root()
    cfg = load_config(allow_missing=True)
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, required: bool = True) -> None:
        checks.append({"check": name, "ok": ok, "required": required, "detail": detail})

    missing_dirs = [d for d in ("inbox", "projects", "templates", "state") if not ensure_inside_studio(root / d).is_dir()]
    add("workspace_dirs", not missing_dirs, f"{root}" if not missing_dirs else f"缺少目录: {missing_dirs}（请运行 `studio init`）")

    add("config_json", bool(cfg), f"{root / 'state' / 'config.json'}" if cfg else "缺少 state/config.json（请运行 `studio init`）")

    try:
        chrome = find_chrome_binary()
        add("headless_chrome", True, chrome, required=False)
    except RuntimeError as e:
        add("headless_chrome", False, str(e), required=False)

    orca_configured = bool(cfg.get("profile_id"))
    if shutil.which("orca"):
        try:
            prof = verify_isolated_profile()
            add(
                "isolated_browser_profile",
                True,
                f"label={prof.get('label')} id={prof.get('id')} scope={prof.get('scope')} source={prof.get('source')}",
                required=orca_configured,
            )
        except Exception as e:
            add("isolated_browser_profile", False, type(e).__name__, required=orca_configured)

        try:
            r = subprocess.run(["orca", "repo", "list", "--json"], capture_output=True, text=True, timeout=15)
            repos = (json.loads(r.stdout).get("result") or {}).get("repos") or []
            repo = next((x for x in repos if x.get("path") == str(root)), None)
            bound = bool(repo and cfg.get("profile_id") and repo.get("browserProfileId") == cfg.get("profile_id"))
            add(
                "orca_repo_binding",
                bound,
                f"repoId={repo.get('id')} browserProfileId={repo.get('browserProfileId')}" if repo else "未在 Orca 注册工作区（可运行 `studio init`）",
                required=orca_configured,
            )
        except Exception as e:
            add("orca_repo_binding", False, type(e).__name__, required=orca_configured)
    else:
        add(
            "orca_cli",
            False,
            "未安装 orca（仅影响小红书/抖音浏览器采集与草稿预填；渲染与 B站/YouTube/公众号仍可用）",
            required=orca_configured,
        )

    for bin_name, req in (("yt-dlp", False), ("ffmpeg", False), ("uv", False), ("bili", False)):
        path = shutil.which(bin_name)
        add(f"bin:{bin_name}", bool(path), path or "NOT INSTALLED", required=req)

    if shutil.which("bili"):
        try:
            br = subprocess.run(["bili", "auth", "status"], capture_output=True, text=True, timeout=15)
            bd = json.loads((br.stdout or "{}").strip())
            bdata = bd.get("data") or {}
            buser = bdata.get("user") or {}
            logged = bool(bd.get("ok") and bdata.get("logged_in", True))
            if logged:
                uname = buser.get("name") or bdata.get("username") or "已登录"
                lvl = buser.get("level")
                detail = f"{uname} (Lv.{lvl})" if lvl is not None else str(uname)
            else:
                err = bd.get("error") if isinstance(bd.get("error"), dict) else {}
                code = err.get("code")
                safe_code = str(code) if isinstance(code, int) or re.fullmatch(r"[A-Z0-9_]+", str(code or "")) else ""
                detail = f"未登录（{safe_code}）" if safe_code else "未登录"
        except subprocess.TimeoutExpired:
            logged, detail = False, "bili auth status 查询超时"
        except Exception:
            logged, detail = False, "无法解析 bili auth status"
        add("bili_auth", logged, detail if logged else f"{detail}（独立扫码：bili auth login）", required=False)

    bot_name = (cfg.get("bot_name") or "").strip()
    if bot_name and shutil.which("orca"):
        try:
            br = subprocess.run(["orca", "bot", "list", "--json"], capture_output=True, text=True, timeout=15)
            bots = (json.loads(br.stdout).get("result") or {}).get("bots") or []
            bot = next((b for b in bots if (b.get("name") or "").lower() == bot_name.lower()), None)
            if bot:
                add(f"orca_bot:{bot_name}", True, f"id={bot.get('id')} agent={bot.get('agent')}", required=False)
                tr = subprocess.run(["orca", "bot", "tools", "--bot", bot["name"]], capture_output=True, text=True, timeout=15)
                tout = (tr.stdout or "") + (tr.stderr or "")
                mcp_off = "Your MCP servers: off" in tout
                add(
                    f"bot_host_mcp_isolated:{bot_name}",
                    mcp_off,
                    "Your MCP servers: off" if mcp_off else "Host MCP 未关闭（请检查 Orca Bot 工具权限）",
                    required=False,
                )
            else:
                add(f"orca_bot:{bot_name}", False, f"尚未在 Orca 中创建 Bot `{bot_name}`", required=False)
        except Exception as e:
            add(f"orca_bot:{bot_name}", False, type(e).__name__, required=False)

    return {"ok": all(c["ok"] for c in checks if c["required"]), "version": __version__, "checks": checks}
