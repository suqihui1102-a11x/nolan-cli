# creator-studio-cli (`studio`)

[English](./README.md)

一套面向个人与 AI Agent（Orca Bots / Claude Code / Codex / Antigravity）的**严格隔离、草稿箱优先**的多平台 AI 情报采集与本地创作 CLI，覆盖 **小红书、抖音、B 站、YouTube、微信公众号文章**。

---

## 核心设计特点

1. **代码级严格隔离**：
   - **目录隔离**：全部采集与创作产物强制锁死在独立工作区（默认 `~/creator-studio`，可通过 `CREATOR_STUDIO_HOME` 自定义），拦截一切目录穿越与越权写盘。
   - **浏览器隔离**：小红书/抖音读写强制校验目标 Orca 浏览器 Profile 必须满足 `scope == isolated` 且 `source == null`（零宿主 Chrome Cookie 继承）。
   - **离线渲染隔离**：HTML 卡片渲染调用本机 Chrome/Chromium 时强制使用用完即删的临时空 `--user-data-dir`，不接触日常浏览器数据。
2. **只推草稿箱，绝不自动发布**：
   - `studio stage` 负责上传素材、校验小红书字数红线（标题 ≤20 字 / 正文 ≤1000 字）、预填标题正文，并支持点击「暂存离开 / 存草稿」或留在预览页；
   - 代码级守卫**明确拒绝点击任何包含“发布”字样的按钮**，最终审核与发布始终由本人完成，极大降低平台风控风险。
3. **极速通道优先 + 自包含视频管线**：
   - **B 站**：优先通过 [`bili-agent`](https://github.com/kukemc/bili-cli) 秒拉官方字幕与置顶/热门评论（约 2–6 秒）；
   - **YouTube**：优先秒拉字幕，需要看画面细节时追加 `--with-frames` 抽取 3×2 关键帧网格图；
   - **抖音**：先通过隔离浏览器提取完整文案、抖音官方「章节要点」、高清图文与热门评论；内置独立视频处理管线（`yt-dlp` / 移动端分享页 + `ffmpeg` 流检测防纯音频报错 + 可选 `SILICONFLOW_API_KEY` 云端 SenseVoice 或离线 `faster-whisper`）；
   - **小红书**：搜索自动保留并规范化 `xsec_token` 链接（避免裸链接 404），支持抓取正文、本地下载配图与热门评论，并在遇到 404 时精准拦截不污染 `inbox/`；
   - **微信公众号**：完整提取嵌套 `<section>` 正文落盘为 Markdown。

---

## 快速上手

### 1. 安装依赖与 CLI

需要 Python 3.10+、[`uv`](https://docs.astral.sh/uv/)，以及视频处理所需的 `ffmpeg`、`yt-dlp`：

```bash
# 从 GitHub 全局安装（独立隔离 venv）
uv tool install git+https://github.com/suqihui1102-a11x/creator-studio-cli.git

# 或本地克隆可编辑安装
git clone https://github.com/suqihui1102-a11x/creator-studio-cli.git
uv tool install -e ./creator-studio-cli

# 可选：全局安装 B 站 Agent CLI（独立扫码登录，不偷读 Chrome Cookie）
uv tool install bili-agent
```

### 2. 一键初始化隔离工作区

```bash
# 自动建 ~/creator-studio，并自动创建与绑定 Orca 隔离浏览器 Profile
# 若本机未安装 Orca，可追加 --skip-orca（仍可使用本地出图/短视频合成及 B站/YouTube/公众号采集）
studio init

# 核验隔离状态与依赖工具链
studio doctor
```

### 3. 首次隔离扫码登录（按需）

```bash
studio browser login xiaohongshu
studio browser login douyin
bili auth login   # 可选，解锁 B 站官方字幕、AI 总结与专栏草稿
```

### 4. 采集、本地出图/合成短视频与草稿箱投递

卡片和视频编码在本地完成。`studio render video` 使用 `edge-tts` 在线合成语音，会将分镜的 `speech` 文本发送到语音服务。

```bash
# 多平台低频检索与单条拆解（支持直接粘贴手机复制的整段分享口令或裸 BV 号）
studio search bilibili "AI Agent" --limit 5
studio search xiaohongshu "Claude Code" --limit 5
studio search douyin "AI Agent" --limit 5
studio fetch "<链接或整段分享口令>"

# 渲染 3:4（1080x1440）小红书/抖音知识卡片 + 9:16 配音短视频
studio project-init my-demo --title "本地AI工作流"
# 将下面的路径替换为 project-init 输出的 dir，在仓库根目录执行。
project="$HOME/creator-studio/projects/<project-directory>"
cp examples/cards.example.json "$project/cards.json"
cp examples/video.example.json "$project/video.json"

studio render cards "$project/cards.json"
studio render video "$project/video.json"

# 推送到平台草稿箱（绝不自动点发布）
studio stage xiaohongshu --images <img1,img2> --title "<≤20字>" --body "<正文>" --save-draft
studio stage douyin --video <video.mp4> --title "<≤30字>" --body "<简介>" --save-draft
studio stage bilibili --type article --title "<≤40字>" --body "<p>正文</p>" --cover <cover.png>
studio stage bilibili --type video --video <video.mp4> --title "<标题>" --tags "AI,工作流" --cover <cover.png>
```

---

## 接入 AI Agent Skill

仓库自带通用 Skill 模板 [`skills/creator-studio/SKILL.md`](./skills/creator-studio/SKILL.md)，复制到你的 Claude Code / Codex / Antigravity / Orca Bot 的 `skills/` 目录即可直接用自然语言驱使。

---

## 合规与免责声明

本项目仅供**个人学习、低频公开信息整理、本地图文/视频制作与草稿箱辅助**使用。严禁用于高频批量爬取、自动群发营销、刷量互动或绕过平台安全验证。请严格遵守各平台服务条款，并在遇到安全验证或最终发布前由人工完成操作。

## License

[MIT](./LICENSE)
