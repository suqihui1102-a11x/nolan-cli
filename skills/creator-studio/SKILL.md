---
name: creator-studio
description: Isolated multi-platform content research (Douyin, Xiaohongshu, Bilibili, YouTube, WeChat articles), local 3:4 card & narrated short-video rendering, and draft-only staging via the `studio` CLI.
---

# Creator Studio Agent Skill

Use the global `studio` CLI (`creator-studio-cli`) to collect public AI/tech insights, render visual cards & narrated short videos, and stage drafts inside an isolated workspace (`~/creator-studio` by default, configurable via `CREATOR_STUDIO_HOME`).

## Safety & Isolation Rules

1. **Workspace boundary**: Keep all artifacts, JSON specs, and exports strictly inside the configured studio workspace (`~/creator-studio`).
2. **Draft-only staging**: Never auto-publish content. `studio stage` only fills creator forms or clicks draft-saving buttons (`暂存离开` / `存草稿`) so the human owner reviews and publishes manually.
3. **Low-frequency & human-in-the-loop**: If a platform returns `status: "login_required"` (login or captcha), stop immediately and ask the owner to complete verification in the opened isolated browser tab.

## Common Commands

### 1. First-Time Setup & Health Check
```bash
studio init
studio doctor
studio browser login xiaohongshu   # or douyin / bilibili / all
```

### 2. Search & Fetch Public Content
```bash
studio search bilibili "AI Agent" --limit 6
studio search youtube "AI Agent workflow" --limit 6
studio search xiaohongshu "Claude Code" --limit 6
studio search douyin "AI Agent" --limit 6

# Accepts raw URLs, mobile share texts, or bare Bilibili BV IDs
studio fetch "<url_or_share_text>"
# Add --with-frames when visual slide/code details are needed
studio fetch "<url>" --with-frames
```

When `studio fetch` succeeds, read `note_path`, `transcript_path` (if any), and `grids`/`images` to synthesize key insights, hooks, and actionable takeaways.

### 3. Rendering (3:4 Cards + Narrated Short Video)

Video narration sends scene text to the online speech service via `edge-tts`.
```bash
studio project-init my-topic --title "My Topic"
studio render cards ~/creator-studio/projects/<dir>/cards.json
studio render video ~/creator-studio/projects/<dir>/video.json
```

### 4. Draft-Only Multi-Platform Staging
```bash
studio stage xiaohongshu --images <p1,p2> --title "<title<=20 chars>" --body "<body<=1000 chars>" --save-draft
studio stage douyin --video <video.mp4> --title "<title<=30 chars>" --body "<desc>" --save-draft
studio stage bilibili --type article --title "<title<=40 chars>" --body "<html_body>" --cover <cover.png>
studio stage bilibili --type video --video <video.mp4> --title "<title>" --tags "AI,Workflow" --cover <cover.png>
```
