# creator-studio-cli (`studio`)

[简体中文](./README_CN.md)

An **agent-friendly, workspace-isolated CLI** for personal multi-platform content research, local visual card & narrated short-video rendering, and **draft-only** staging across **Xiaohongshu (RedNote), Douyin, Bilibili, YouTube, and WeChat Official Account articles**.

Built for developers and AI agents (Orca Bots, Claude Code, Codex, Antigravity) who want a lightweight, inspectable CLI instead of bloated automation platforms or brittle multi-MCP setups.

---

## Core Design Principles

1. **Strict Isolation by Code**:
   - All fetched data, projects, and exports are enforced inside a dedicated workspace (`~/creator-studio` by default, or `CREATOR_STUDIO_HOME`). Path traversal and writes outside the workspace are rejected.
   - Browser-based platforms (Xiaohongshu / Douyin) require an **isolated browser profile** (`scope: isolated`, zero imported host Chrome cookies). The CLI refuses to run if misconfigured to a default/imported profile.
   - Offline HTML-to-PNG card rendering launches headless Chrome/Chromium with a disposable empty `--user-data-dir`.
2. **Draft-Only Safety Guard**:
   - Staging commands (`studio stage`) upload media, fill title/body copy, and optionally save to **Drafts** (`暂存离开` / `bili article draft`).
   - Code-level guards **explicitly refuse to click any button containing "发布" (Publish)**—the final publish click always stays with the human owner.
3. **Fast Paths First, Full Pipeline When Needed**:
   - **Bilibili**: fetches official subtitles + hot comments in ~2–6s via [`bili-agent`](https://github.com/kukemc/bili-cli) (`bili` CLI).
   - **YouTube**: fetches metadata & subtitles directly via `yt-dlp`, with optional `--with-frames` 3×2 keyframe contact sheets.
   - **Douyin**: extracts full copy, official AI chapter breakdowns, gallery images, and top comments via isolated browser, plus a self-contained fallback video/audio pipeline (`yt-dlp` / mobile share + `ffmpeg` + optional SiliconFlow SenseVoice or offline `faster-whisper`).
   - **Xiaohongshu**: preserves `xsec_token` from search results so fetched links open cleanly without 404 blocks, downloads original images, and extracts top comments.
   - **WeChat Articles**: extracts complete nested `<section>` text cleanly into Markdown.

---

## Platform Capability Matrix

| Platform | `search` | `fetch` (Read) | `stage` (Draft Only) | Requirements |
| --- | --- | --- | --- | --- |
| **Xiaohongshu** | Keyword search (with `xsec_token`) | Text, images, top comments | Upload 3:4 cards, fill copy, save draft | Orca isolated browser profile |
| **Douyin** | Keyword search (structured cards) | Copy, official chapters, images, comments, ASR | Upload MP4, fill copy, save draft | Orca isolated browser profile (+ `ffmpeg` for ASR) |
| **Bilibili** | Keyword search (`bili`) | Official subtitles, AI summary, hot comments, optional frames | Article draft (`bili article draft`) & video `--dry-run` | `uv tool install bili-agent` |
| **YouTube** | Keyword search (`yt-dlp`) | Subtitles + optional 3×2 keyframe grids | — | `yt-dlp`, `ffmpeg` |
| **WeChat Articles** | — | Full article Markdown (handles nested `<section>`) | — | Built-in (`httpx` + `bs4`) |

> **No Orca installed?** You can still run `studio init --skip-orca` to use local card/video rendering (`studio render`), YouTube/Bilibili/WeChat fetching, and Bilibili staging.

---

## Quick Start

### 1. Install
Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/) (recommended), plus `ffmpeg` and `yt-dlp` for video workflows.

```bash
# Install globally from GitHub
uv tool install git+https://github.com/suqihui1102-a11x/creator-studio-cli.git

# Or install editable from a local clone
git clone https://github.com/suqihui1102-a11x/creator-studio-cli.git
uv tool install -e ./creator-studio-cli

# Optional: global Bilibili CLI (independent QR login, does not read Chrome cookies)
uv tool install bili-agent
```

### 2. Initialize Isolated Workspace
```bash
# Creates ~/creator-studio and binds an isolated Orca browser profile (or pass --skip-orca)
studio init

# Verify environment & isolation guards
studio doctor
```

### 3. Sign In Once (Isolated Profile / Independent QR)
```bash
# Opens isolated Orca browser tabs for personal QR sign-in
studio browser login xiaohongshu
studio browser login douyin

# Independent Bilibili QR sign-in (optional)
bili auth login
```

### 4. Research, Render, and Stage Drafts
Cards and video encoding run locally. `studio render video` uses `edge-tts` for online speech synthesis and sends scene `speech` text to the speech service.

```bash
# Search & fetch into ~/creator-studio/inbox/
studio search bilibili "AI Agent" --limit 5
studio search xiaohongshu "Claude Code" --limit 5
studio fetch "<url_or_mobile_share_text>"

# Initialize a project & render 3:4 knowledge cards + 9:16 narrated short video
studio project-init my-ai-demo --title "Local AI Studio Demo"
# Replace this path with the dir returned by project-init. Run from the repository root.
project="$HOME/creator-studio/projects/<project-directory>"
cp examples/cards.example.json "$project/cards.json"
cp examples/video.example.json "$project/video.json"

studio render cards "$project/cards.json"
studio render video "$project/video.json"

# Stage to platform draft boxes (never clicks Publish)
studio stage xiaohongshu \
  --images "$project/exports/xiaohongshu/card_01_cover.png" \
  --title "3步搭好本地AI创作工作台" \
  --body "草稿测试正文 #AI工作流" \
  --save-draft

studio stage douyin \
  --video "$project/exports/douyin/demo_9x16.mp4" \
  --title "30秒看懂本地AI创作流" \
  --body "草稿测试简介 #AI工作流" \
  --save-draft
```

---

## Optional Environment Variables

- `CREATOR_STUDIO_HOME`: Override default workspace directory (`~/creator-studio`).
- `STUDIO_CHROME_BIN`: Override Chrome/Chromium executable path for offline HTML-to-PNG card rendering.
- `SILICONFLOW_API_KEY`: Optional cloud ASR via SiliconFlow SenseVoiceSmall (transcribes long audio in seconds; falls back to offline `faster-whisper` when unset).
- `DOUYIN_API_BASE`: Optional local `Douyin_TikTok_Download_API` base URL.

---

## Using as an AI Agent Skill

A ready-to-use Agent Skill is bundled at [`skills/creator-studio/SKILL.md`](./skills/creator-studio/SKILL.md). Copy or symlink it into your agent's skills directory (e.g., `~/.claude/skills/`, `~/.codex/skills/`, or `~/.orca/bots/<bot>/skills/`).

---

## Testing

```bash
# Run portable offline unit & isolation guard tests
PYTHONPATH=src python3 -m unittest discover -s tests -v

# Run read-only live smoke checks (requires initialized workspace)
python3 eval_live.py
```

---

## Disclaimer & Compliance

This tool is strictly intended for **personal learning, low-frequency research, local media rendering, and draft-box preparation**. Do not use it for bulk scraping, automated mass publishing, spam, or account farming. Always respect platform terms of service and complete verification/publishing manually.

## License

[MIT](./LICENSE)
