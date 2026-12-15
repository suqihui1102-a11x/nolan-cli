---
name: nolan-cli
description: Isolated multi-platform content research (Douyin, Xiaohongshu, Bilibili, YouTube, WeChat articles), local 3:4 card & narrated short-video rendering, and draft-only staging via the `nolan` CLI.
---

# Nolan CLI Agent Skill

Use the global `nolan` CLI (`nolan-cli`) to collect public AI/tech insights, render visual cards & narrated short videos, and stage drafts inside an isolated workspace (`~/nolan-studio` by default, configurable via `NOLAN_HOME`).

## Safety & Isolation Rules

1. **Workspace boundary**: Keep all artifacts, JSON specs, and exports strictly inside the configured workspace (`~/nolan-studio`).
2. **Draft-only staging**: Never auto-publish content. `nolan stage` only fills creator forms or clicks draft-saving buttons (`暂存离开` / `存草稿`) so the human owner reviews and publishes manually.
3. **Low-frequency & human-in-the-loop**: If a platform returns `status: "login_required"` (login or captcha), stop immediately and ask the owner to complete verification in the opened isolated browser tab.

Parse command results from stdout as JSON. Keep stderr separate for interactive status messages. The optional `nolan banner` command prints terminal art instead of JSON.

## Common Commands

### 1. First-Time Setup & Health Check
```bash
nolan init
nolan doctor
nolan browser login xiaohongshu   # or douyin / bilibili / all
```

### 2. Search & Fetch Public Content
```bash
nolan search bilibili "AI Agent" --limit 6
nolan search youtube "AI Agent workflow" --limit 6
nolan search xiaohongshu "Claude Code" --limit 6
nolan search douyin "AI Agent" --limit 6

# Accepts raw URLs, mobile share texts, or bare Bilibili BV IDs
nolan fetch "<url_or_share_text>"
# Add --with-frames when visual slide/code details are needed
nolan fetch "<url>" --with-frames
```

When `nolan fetch` succeeds, read `note_path`, `transcript_path` (if any), and `grids`/`images` to synthesize key insights, hooks, and actionable takeaways.

### 3. Rendering (3:4 Cards + Narrated Short Video)

Video narration sends scene text to the online speech service via `edge-tts`.
```bash
nolan project-init my-topic --title "My Topic"
nolan render cards ~/nolan-studio/projects/<dir>/cards.json
nolan render video ~/nolan-studio/projects/<dir>/video.json
```

### 4. Draft-Only Multi-Platform Staging
```bash
nolan stage xiaohongshu --images <p1,p2> --title "<title<=20 chars>" --body "<body<=1000 chars>" --save-draft
nolan stage douyin --video <video.mp4> --title "<title<=30 chars>" --body "<desc>" --save-draft
nolan stage bilibili --type article --title "<title<=40 chars>" --body "<html_body>" --cover <cover.png>
nolan stage bilibili --type video --video <video.mp4> --title "<title>" --tags "AI,Workflow" --cover <cover.png>
```
