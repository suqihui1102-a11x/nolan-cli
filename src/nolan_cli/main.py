"""Nolan CLI 命令入口。"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from . import __version__


def cmd_banner(args: argparse.Namespace) -> None:
    from .core.branding import render_banner, supports_color

    color = args.color or (not args.plain and supports_color(sys.stdout))
    print(render_banner("compact" if args.compact else "full", color=color))
    sys.exit(0)


def cmd_update(args: argparse.Namespace) -> dict[str, Any]:
    import subprocess

    command = ["uv", "tool", "upgrade", "nolan-cli"]
    if args.source is not None:
        source = args.source
        if not source or source.startswith("-"):
            return {"ok": False, "error": "--source 需要 Git URL 或本地路径"}
        if source.startswith(("https://", "http://", "ssh://")):
            source = "git+" + source
        command = ["uv", "tool", "install", "--upgrade", source]
    if args.dry_run:
        # 自定义源可能包含私有路径或访问凭据，预演只回显命令结构。
        preview = command if args.source is None else [*command[:-1], "<source>"]
        return {"ok": True, "dry_run": True, "command": preview}
    try:
        proc = subprocess.run(command, capture_output=True)
    except FileNotFoundError:
        return {"ok": False, "error": "未找到 uv，请先安装 uv 并检查 PATH"}
    if proc.returncode:
        return {"ok": False, "error": "uv 更新失败，请检查安装来源与网络", "returncode": proc.returncode}
    return {"ok": True, "dry_run": False}


def cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    from .core.doctor import initialize

    return initialize(args)


def cmd_doctor(args: argparse.Namespace) -> dict[str, Any]:
    from .core.doctor import doctor

    return doctor()


def cmd_browser_login(args: argparse.Namespace) -> dict[str, Any]:
    from .core.browser import open_isolated_tab
    from .core.config import load_config

    cfg = load_config()
    platforms = cfg.get("platforms") or {}
    mapping = {
        "douyin": ("抖音创作者/网页", platforms.get("douyin", {}).get("creator_url", "https://creator.douyin.com/")),
        "xiaohongshu": ("小红书创作/网页", platforms.get("xiaohongshu", {}).get("web_url", "https://www.xiaohongshu.com/")),
        "xhs": ("小红书创作/网页", platforms.get("xiaohongshu", {}).get("web_url", "https://www.xiaohongshu.com/")),
        "bilibili": ("B 站创作中心", platforms.get("bilibili", {}).get("creator_url", "https://member.bilibili.com/")),
    }

    targets: list[tuple[str, str]] = []
    if args.platform == "all":
        for key in ("xiaohongshu", "douyin", "bilibili"):
            targets.append(mapping[key])
    elif args.platform in mapping:
        targets.append(mapping[args.platform])

    opened = []
    for label, url in targets:
        page_id = open_isolated_tab(url, focus=True)
        opened.append({"label": label, "url": url, "page_id": page_id})

    return {
        "ok": True,
        "profile": cfg.get("profile_id"),
        "opened": opened,
        "hint": "已在隔离浏览器 Profile 中打开登录页，请在 Orca 标签页内扫码；登录态仅保存在隔离 Profile 中。",
    }


def cmd_search(args: argparse.Namespace) -> dict[str, Any]:
    from .searchers import search_platform

    return search_platform(args.platform, args.query, limit=args.limit, order=args.order)


def cmd_fetch(args: argparse.Namespace) -> dict[str, Any]:
    from .fetchers import fetch_item

    return fetch_item(args.input, whisper_model=args.whisper_model, keep_tab=args.keep_tab, with_frames=args.with_frames)


def cmd_inbox(args: argparse.Namespace) -> dict[str, Any]:
    from .core.workspace import load_fetched_index

    items = load_fetched_index()[: args.limit]
    return {"ok": True, "count": len(items), "items": items}


def cmd_project_init(args: argparse.Namespace) -> dict[str, Any]:
    from datetime import datetime

    from .core.config import slugify
    from .core.workspace import ensure_inside_workspace, get_workspace_root

    day = datetime.now().strftime("%Y-%m-%d")
    slug = slugify(args.slug, 40)
    proj_dir = ensure_inside_workspace(get_workspace_root() / "projects" / f"{day}-{slug}")
    for sub in ("assets", "exports/xiaohongshu", "exports/douyin", "exports/bilibili"):
        ensure_inside_workspace(proj_dir / sub).mkdir(parents=True, exist_ok=True)

    title = args.title or args.slug
    brief = ensure_inside_workspace(proj_dir / "brief.md")
    if not brief.exists():
        brief.write_text(
            f"# {title}\n\n"
            f"- 创建时间：{datetime.now().isoformat(timespec='seconds')}\n"
            "- 目标平台：小红书（3:4 图文 / 标题 ≤20 字 / 正文 ≤1000 字）、抖音（图文或 9:16 竖屏）、B 站（16:9 横屏）\n"
            "- 灵感来源（inbox 链接/路径）：\n\n"
            "## 核心观点（3 句话讲透）\n\n1. \n2. \n3. \n",
            encoding="utf-8",
        )
    script = ensure_inside_workspace(proj_dir / "script.md")
    if not script.exists():
        script.write_text(
            f"# {title} — 脚本与分镜\n\n"
            "## 黄金前 3 秒钩子\n\n\n"
            "## 正文分段 / 卡片大纲\n\n\n"
            "## 各平台标题备选\n\n"
            "- 小红书（≤20 字）：\n"
            "- 抖音：\n"
            "- B 站：\n",
            encoding="utf-8",
        )

    return {"ok": True, "dir": str(proj_dir), "brief": str(brief), "script": str(script)}


def cmd_render_cards(args: argparse.Namespace) -> dict[str, Any]:
    from pathlib import Path

    from .media.cards import render_cards

    return render_cards(Path(args.spec), out_dir=Path(args.out) if args.out else None)


def cmd_render_video(args: argparse.Namespace) -> dict[str, Any]:
    from pathlib import Path

    from .media.video import render_video

    return render_video(Path(args.spec), out_dir=Path(args.out) if args.out else None)


def cmd_stage_xhs(args: argparse.Namespace) -> dict[str, Any]:
    from pathlib import Path

    from .stagers import stage_xiaohongshu

    imgs = [Path(x.strip()) for x in args.images.split(",") if x.strip()]
    return stage_xiaohongshu(imgs, args.title, args.body, save_draft=args.save_draft, keep_tab=args.keep_tab)


def cmd_stage_douyin(args: argparse.Namespace) -> dict[str, Any]:
    from pathlib import Path

    from .stagers import stage_douyin

    return stage_douyin(Path(args.video), args.title, args.body, save_draft=args.save_draft, keep_tab=args.keep_tab)


def cmd_stage_bili(args: argparse.Namespace) -> dict[str, Any]:
    from pathlib import Path

    from .stagers import stage_bilibili_article, stage_bilibili_video_dry_run

    cover = Path(args.cover) if args.cover else None
    if args.type == "article":
        return stage_bilibili_article(args.title, args.body, cover_image=cover, category=args.category)
    if not args.video:
        return {"ok": False, "platform": "bilibili", "error": "video 模式必须传入 --video"}
    tags = [x.strip() for x in args.tags.split(",") if x.strip()]
    return stage_bilibili_video_dry_run(Path(args.video), args.title, tags, desc=args.body, cover_image=cover)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="nolan",
        description="Nolan CLI — isolated AI content research, card/video rendering, and draft-only staging",
    )
    p.add_argument("--version", action="version", version=f"nolan-cli {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_banner = sub.add_parser("banner", help="显示 Nolan 终端场记板")
    p_banner.add_argument("--compact", action="store_true", help="显示迷你版")
    colors = p_banner.add_mutually_exclusive_group()
    colors.add_argument("--plain", action="store_true", help="禁用 ANSI 颜色")
    colors.add_argument("--color", action="store_true", help="强制使用 ANSI 颜色，包括管道输出")
    p_banner.set_defaults(func=cmd_banner)

    p_update = sub.add_parser("update", help="通过 uv 更新 nolan-cli")
    p_update.add_argument("--source", help="指定 Git URL 或本地项目路径")
    p_update.add_argument("--dry-run", action="store_true", help="仅预览命令，不运行 uv")
    p_update.add_argument("--json", action="store_true", help="默认输出 JSON")
    p_update.set_defaults(func=cmd_update)

    p_init = sub.add_parser("init", help="一键初始化隔离工作区、配置文件与 Orca 隔离浏览器 Profile")
    p_init.add_argument("--dir", default="", help="工作区目录（默认 ~/nolan-studio，也可通过 NOLAN_HOME 设置）")
    p_init.add_argument("--profile-label", default="nolan-studio", help="Orca 隔离浏览器 Profile 名称")
    p_init.add_argument("--brand", default="", help="卡片与视频默认底部品牌署名")
    p_init.add_argument("--bot-name", default=None, help="可选：绑定检查的 Orca Bot 名称")
    p_init.add_argument("--skip-orca", action="store_true", help="跳过 Orca 隔离浏览器初始化（仅用本地渲染/B站/YouTube/公众号）")
    p_init.set_defaults(func=cmd_init)

    p_doc = sub.add_parser("doctor", help="检查隔离边界、Orca Profile 绑定与依赖工具链")
    p_doc.add_argument("--json", action="store_true", help="兼容保留参数（默认输出 JSON）")
    p_doc.set_defaults(func=cmd_doctor)

    p_br = sub.add_parser("browser", help="隔离浏览器 Profile 操作")
    sub_br = p_br.add_subparsers(dest="browser_cmd", required=True)
    p_login = sub_br.add_parser("login", help="在隔离 Profile 中打开社媒平台供扫码登录")
    p_login.add_argument("platform", choices=["douyin", "xiaohongshu", "xhs", "bilibili", "all"])
    p_login.add_argument("--json", action="store_true")
    p_login.set_defaults(func=cmd_browser_login)

    p_search = sub.add_parser("search", help="按关键词低频检索公开内容")
    p_search.add_argument("platform", choices=["bilibili", "bili", "youtube", "yt", "xiaohongshu", "xhs", "douyin", "dy"])
    p_search.add_argument("query", help="搜索关键词")
    p_search.add_argument("--limit", type=int, default=8)
    p_search.add_argument("--order", default="default", help="B 站排序：default / views / new / favorites")
    p_search.add_argument("--json", action="store_true")
    p_search.set_defaults(func=cmd_search)

    p_fetch = sub.add_parser("fetch", help="采集并拆解单条链接/分享口令到工作区 inbox/")
    p_fetch.add_argument("input", help="URL、抖音/小红书分享口令或 B 站 BV 号")
    p_fetch.add_argument("--whisper-model", default="base", help="离线 faster-whisper 模型规格（默认 base）")
    p_fetch.add_argument("--with-frames", action="store_true", help="强制下载视频并抽 3x2 关键帧网格图")
    p_fetch.add_argument("--keep-tab", action="store_true", help="采集后保留隔离浏览器标签页")
    p_fetch.add_argument("--json", action="store_true")
    p_fetch.set_defaults(func=cmd_fetch)

    p_inbox = sub.add_parser("inbox", help="查看最近落盘到工作区 inbox/ 的情报卡片")
    p_inbox.add_argument("--limit", type=int, default=20)
    p_inbox.add_argument("--json", action="store_true")
    p_inbox.set_defaults(func=cmd_inbox)

    p_proj = sub.add_parser("project-init", help="在工作区 projects/ 初始化新作品目录")
    p_proj.add_argument("slug", help="英文或中文短标识")
    p_proj.add_argument("--title", default="", help="作品标题")
    p_proj.add_argument("--json", action="store_true")
    p_proj.set_defaults(func=cmd_project_init)

    p_render = sub.add_parser("render", help="本地素材渲染（3:4 知识卡片 / 短视频合成）")
    sub_render = p_render.add_subparsers(dest="render_cmd", required=True)

    p_rc = sub_render.add_parser("cards", help="根据 JSON 规格渲染 3:4（1080x1440）小红书/抖音图文卡片")
    p_rc.add_argument("spec", help="卡片规格 JSON 路径（须位于工作区内）")
    p_rc.add_argument("--out", default="", help="输出目录（默认 <spec同级>/exports/xiaohongshu）")
    p_rc.add_argument("--json", action="store_true")
    p_rc.set_defaults(func=cmd_render_cards)

    p_rv = sub_render.add_parser("video", help="根据 JSON 分镜规格用 edge-tts + ffmpeg 合成带配音短视频")
    p_rv.add_argument("spec", help="视频分镜 JSON 路径（须位于工作区内）")
    p_rv.add_argument("--out", default="", help="输出目录（默认 <spec同级>/exports/douyin 或 bilibili）")
    p_rv.add_argument("--json", action="store_true")
    p_rv.set_defaults(func=cmd_render_video)

    p_stage = sub.add_parser("stage", help="多平台草稿预填（仅存草稿或停在预览页，代码级禁点发布）")
    sub_stage = p_stage.add_subparsers(dest="stage_cmd", required=True)

    p_sx = sub_stage.add_parser("xiaohongshu", help="上传图文到小红书创作平台并预填/存草稿")
    p_sx.add_argument("--images", required=True, help="逗号分隔的图片路径（须位于工作区内）")
    p_sx.add_argument("--title", required=True, help="笔记标题（≤20字）")
    p_sx.add_argument("--body", default="", help="正文与标签（≤1000字）")
    p_sx.add_argument("--save-draft", action="store_true", help="自动点击「暂存离开」存入草稿箱")
    p_sx.add_argument("--keep-tab", action="store_true", help="保留标签页")
    p_sx.add_argument("--json", action="store_true")
    p_sx.set_defaults(func=cmd_stage_xhs)

    p_sd = sub_stage.add_parser("douyin", help="上传短视频到抖音创作者中心并预填/存草稿")
    p_sd.add_argument("--video", required=True, help="MP4 视频路径（须位于工作区内）")
    p_sd.add_argument("--title", required=True, help="作品标题（≤30字）")
    p_sd.add_argument("--body", default="", help="作品简介与话题")
    p_sd.add_argument("--save-draft", action="store_true", help="自动点击「暂存离开」存入草稿箱")
    p_sd.add_argument("--keep-tab", action="store_true", help="保留标签页")
    p_sd.add_argument("--json", action="store_true")
    p_sd.set_defaults(func=cmd_stage_douyin)

    p_sb = sub_stage.add_parser("bilibili", help="B 站专栏草稿写入或视频投稿 dry-run 预演")
    p_sb.add_argument("--type", choices=["article", "video"], default="article")
    p_sb.add_argument("--title", required=True)
    p_sb.add_argument("--body", default="")
    p_sb.add_argument("--video", default="")
    p_sb.add_argument("--cover", default="")
    p_sb.add_argument("--tags", default="AI,效率工具")
    p_sb.add_argument("--category", type=int, default=34, help="B 站专栏二级分类 ID（默认 34 学习）")
    p_sb.add_argument("--json", action="store_true")
    p_sb.set_defaults(func=cmd_stage_bili)

    return p


def main() -> None:
    args = build_parser().parse_args()
    slate = None
    if args.cmd in ("init", "update") and sys.stderr.isatty():
        # uv 可能替换当前工具目录，先用本次运行的版本生成场记板。
        from .core.branding import render_banner, supports_color

        subtitle = "Welcome to the set!"
        if args.cmd == "update":
            subtitle = "Dry run / No changes made." if args.dry_run else "Update complete. Roll camera!"
        slate = render_banner("compact", color=supports_color(sys.stderr), subtitle=subtitle)

    try:
        result = args.func(args)
    except Exception as exc:
        import subprocess

        from .core.browser import BrowserIsolationError

        # 命令行参数、第三方异常及 stderr 均可能含正文，错误只输出受控描述。
        if isinstance(exc, (subprocess.TimeoutExpired, TimeoutError)):
            message = "操作超时，请稍后重试"
        elif isinstance(exc, BrowserIsolationError):
            message = "浏览器隔离校验失败，请运行 nolan doctor"
        elif isinstance(exc, ValueError):
            message = "输入、路径或数据格式无效，请检查参数和工作区范围"
        elif isinstance(exc, FileNotFoundError):
            message = "缺少文件或工具，请检查路径并运行 nolan doctor"
        else:
            message = f"操作失败（{type(exc).__name__}）"
        result = {"ok": False, "error": message}
        if args.cmd == "fetch":
            result["status"] = "isolation_error" if isinstance(exc, BrowserIsolationError) else "error"
        if args.cmd == "stage":
            result["platform"] = args.stage_cmd
    if slate and result.get("ok"):
        print(slate, file=sys.stderr)

    import json

    print(json.dumps(result, ensure_ascii=False, indent=2))
    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()
