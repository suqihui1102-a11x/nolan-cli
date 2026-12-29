![Nolan CLI](./assets/nolan-banner.png)

# nolan-cli (`nolan`)

[简体中文](./README_CN.md)

Use `nolan` to research public content, turn a script into cards or narrated videos, and prepare drafts for human review. Each project stays in an isolated workspace.

[Quick start](#quick-start) · [Terminal preview](#terminal-preview) · [Platform support](#platform-capability-matrix)

---

## Core Design Principles

1. **Strict Isolation by Code**:
   - All fetched data, projects, and exports are enforced inside a dedicated workspace (`~/nolan-studio` by default, or `NOLAN_HOME`). Path traversal and writes outside the workspace are rejected.
   - Browser-based platforms (Xiaohongshu / Douyin) require an **isolated browser profile** (`scope: isolated`, zero imported host Chrome cookies). The CLI refuses to run if misconfigured to a default/imported profile.
   - Offline HTML-to-PNG card rendering launches headless Chrome/Chromium with a disposable empty `--user-data-dir`.
2. **Draft-Only Safety Guard**:
   - Staging commands (`nolan stage`) upload media, fill title/body copy, and optionally save to **Drafts** (`暂存离开` / `bili article draft`).
   - Code-level guards **explicitly refuse to click any button containing "发布" (Publish)**—the final publish click always stays with the human owner.
3. **Fast Paths First, Full Pipeline When Needed**:
   - **Bilibili**: uses public HTTP APIs first, with [`bili-agent`](https://github.com/kukemc/bili-cli) as a fallback for restricted or unavailable details.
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

> **No Orca installed?** You can still run `nolan init --skip-orca` to use local card/video rendering (`nolan render`), YouTube/Bilibili/WeChat fetching, and Bilibili staging.

---

## Quick Start

### 1. Install
Requires Python 3.10+ and [`uv`](https://docs.astral.sh/uv/) (recommended), plus `ffmpeg` and `yt-dlp` for video workflows.

```bash
# Install or update from GitHub (or run bash scripts/install.sh from a checkout)
curl -fsSL https://raw.githubusercontent.com/suqihui1102-a11x/nolan-cli/main/scripts/install.sh | bash

# Equivalent direct installation
uv tool install --upgrade git+https://github.com/suqihui1102-a11x/nolan-cli.git

# Or install editable from a local clone
git clone https://github.com/suqihui1102-a11x/nolan-cli.git
uv tool install -e ./nolan-cli

# Optional: global Bilibili CLI (independent QR login, does not read Chrome cookies)
uv tool install bili-agent
```

### 2. Initialize Isolated Workspace
```bash
# Creates ~/nolan-studio and binds an isolated Orca browser profile (or pass --skip-orca)
nolan init

# Verify environment & isolation guards
nolan doctor
```

### 3. Sign In Once (Isolated Profile / Independent QR)
```bash
# Opens isolated Orca browser tabs for personal QR sign-in
nolan browser login xiaohongshu
nolan browser login douyin

# Independent Bilibili QR sign-in (optional)
bili auth login
```

### 4. Research, Render, and Stage Drafts
Cards and video encoding run locally. `nolan render video` uses `edge-tts` for online speech synthesis and sends scene `speech` text to the speech service.

```bash
# Search & fetch into ~/nolan-studio/inbox/
nolan search bilibili "AI Agent" --limit 5
nolan search xiaohongshu "Claude Code" --limit 5
nolan fetch "<url_or_mobile_share_text>"

# Initialize a project & render 3:4 knowledge cards + 9:16 narrated short video
nolan project-init my-ai-demo --title "Local AI Studio Demo"
# Replace this path with the dir returned by project-init. Run from the repository root.
project="$HOME/nolan-studio/projects/<project-directory>"
cp examples/cards.example.json "$project/cards.json"
cp examples/video.example.json "$project/video.json"

nolan render cards "$project/cards.json"
nolan render video "$project/video.json"

# Stage to platform draft boxes (never clicks Publish)
nolan stage xiaohongshu \
  --images "$project/exports/xiaohongshu/card_01_cover.png" \
  --title "3步搭好本地AI创作工作台" \
  --body "草稿测试正文 #AI工作流" \
  --save-draft

nolan stage douyin \
  --video "$project/exports/douyin/demo_9x16.mp4" \
  --title "30秒看懂本地AI创作流" \
  --body "草稿测试简介 #AI工作流" \
  --save-draft
```

---

## Terminal preview

```text
$ nolan banner --plain
[]  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []
         ▄▄ ▄██▀
  ▄██▀ ▀▀▀            NOLAN  /  70 MM                               v0.2.0
  ▟█▀ ▄█▀ ▄█▀ ▄█      ██▙    ██  ▟███████▙  ██          ▟███▙    ██▙    ██
  ▛▀▀▀▀▀▀▀▀▀▀▀▀▜      ███▙   ██  ██     ██  ██         ▟██ ██▙   ███▙   ██
▐█▌  ██    ██  ▐█▌    ██▜██▙ ██  ██     ██  ██         ██   ██   ██▜██▙ ██
▐█▌  ▀▀ ▄▄ ▀▀  ▐█▌    ██ ▜██▙██  ██     ██  ██        ▟███████▙  ██ ▜██▙██
  ▙▄▄▄▄▄▄▄▄▄▄▄▄▟      ██   ▜███  ██     ██  ██        ██     ██  ██   ▜███
     ▟▀ ██ ▀▙         ██    ▜██  ▜███████▛  ████████  ██     ██  ██    ▜██
    ▀   ▀▀   ▀

SCENE 01 / TAKE 01   //  Isolated Research  /  Local Render  /  Draft-Only
[]  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []  []
```

Use `nolan banner --compact` for the five-line camera. Color follows the terminal, `NO_COLOR`, `FORCE_COLOR` and `TERM=dumb`. Pass `--color` to keep ANSI in a pipe or `--plain` to remove it.

Only `banner` sends art to stdout. `init` and `update` write a compact slate to interactive stderr and keep stdout valid JSON. Keep the streams separate when parsing results.

```bash
nolan update --dry-run --json   # Preview without running uv
nolan update                    # Upgrade the installed tool
nolan update --source .         # Or install from a trusted local checkout or Git URL
```

## Optional Environment Variables

- `NOLAN_HOME`: Override default workspace directory (`~/nolan-studio`). Rendered PNGs, narration MP3s and MP4 segments are cached under `state/cache/` in this workspace. Remove that directory between runs to force a fresh render, for example after changing fonts.
- `NOLAN_CHROME_BIN`: Override Chrome/Chromium executable path for offline HTML-to-PNG card rendering.
- `SILICONFLOW_API_KEY`: Optional cloud ASR via SiliconFlow SenseVoiceSmall (transcribes long audio in seconds; falls back to offline `faster-whisper` when unset).
- `DOUYIN_API_BASE`: Optional local `Douyin_TikTok_Download_API` base URL.

---

## Using as an AI Agent Skill

A ready-to-use Agent Skill is bundled at [`skills/nolan-cli/SKILL.md`](./skills/nolan-cli/SKILL.md). Copy or symlink it into your agent's skills directory (e.g., `~/.claude/skills/`, `~/.codex/skills/`, or `~/.orca/bots/<bot>/skills/`).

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
