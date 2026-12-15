"""卡片与视频分镜共用的主题和 HTML 模板。"""

import html

from ..core.config import load_config

THEMES: dict[str, dict[str, str]] = {
    "editorial": {
        "bg": "linear-gradient(155deg, #FAF7F2 0%, #F1EAE0 100%)",
        "card_bg": "#FFFFFF",
        "ink": "#1C1917",
        "muted": "#57534E",
        "accent": "#C2410C",
        "accent_soft": "#FFEDD5",
        "border": "#E7E5E4",
        "grid_dot": "rgba(28, 25, 23, 0.06)",
    },
    "dark-tech": {
        "bg": "linear-gradient(155deg, #0B1120 0%, #111827 55%, #1E1B4B 100%)",
        "card_bg": "rgba(30, 41, 59, 0.82)",
        "ink": "#F8FAFC",
        "muted": "#94A3B8",
        "accent": "#38BDF8",
        "accent_soft": "rgba(56, 189, 248, 0.16)",
        "border": "rgba(148, 163, 184, 0.22)",
        "grid_dot": "rgba(148, 163, 184, 0.12)",
    },
    "mint-studio": {
        "bg": "linear-gradient(155deg, #ECFDF5 0%, #F0F9FF 100%)",
        "card_bg": "#FFFFFF",
        "ink": "#0F172A",
        "muted": "#475569",
        "accent": "#059669",
        "accent_soft": "#D1FAE5",
        "border": "#CBD5E1",
        "grid_dot": "rgba(5, 150, 105, 0.08)",
    },
}


def _build_card_html(
    *,
    theme_name: str,
    width: int,
    height: int,
    is_cover: bool,
    badge: str,
    title: str,
    subtitle: str = "",
    bullets: list[str] | None = None,
    callout: str = "",
    footer_left: str = "",
    footer_right: str = "",
) -> str:
    t = THEMES.get(theme_name, THEMES["editorial"])
    esc = html.escape
    bullets_html = ""
    if bullets:
        rows = []
        for idx, b in enumerate(bullets, 1):
            rows.append(
                f"""<div class="bullet">
                  <div class="num">{idx:02d}</div>
                  <div class="btext">{esc(b)}</div>
                </div>"""
            )
        bullets_html = f'<div class="bullets">{"".join(rows)}</div>'

    callout_html = f'<div class="callout">{esc(callout)}</div>' if callout else ""
    subtitle_html = f'<div class="subtitle">{esc(subtitle)}</div>' if subtitle else ""

    title_size = "82px" if is_cover else "58px"
    if len(title) > 22 and is_cover:
        title_size = "68px"
    elif len(title) > 26 and not is_cover:
        title_size = "48px"

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  html, body {{
    width: {width}px;
    height: {height}px;
    overflow: hidden;
    font-family: "PingFang SC", "SF Pro Display", "Hiragino Sans GB", "Noto Sans CJK SC", "Microsoft YaHei", -apple-system, sans-serif;
    background: {t['bg']};
    color: {t['ink']};
  }}
  .canvas {{
    width: 100%;
    height: 100%;
    padding: 76px 72px 64px;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    background-image: radial-gradient({t['grid_dot']} 2px, transparent 2px);
    background-size: 36px 36px;
  }}
  .top {{ display: flex; justify-content: space-between; align-items: center; }}
  .badge {{
    display: inline-flex;
    align-items: center;
    padding: 12px 26px;
    border-radius: 999px;
    background: {t['accent_soft']};
    color: {t['accent']};
    font-size: 28px;
    font-weight: 700;
    letter-spacing: 0.04em;
  }}
  .main {{
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 36px;
    margin: 32px 0;
  }}
  .title {{
    font-size: {title_size};
    line-height: 1.24;
    font-weight: 800;
    letter-spacing: -0.02em;
    word-break: break-word;
    text-wrap: balance;
  }}
  .accent-bar {{
    width: 112px;
    height: 10px;
    border-radius: 6px;
    background: {t['accent']};
  }}
  .subtitle {{
    font-size: 36px;
    line-height: 1.55;
    color: {t['muted']};
    font-weight: 500;
  }}
  .bullets {{ display: flex; flex-direction: column; gap: 24px; }}
  .bullet {{
    display: flex;
    align-items: flex-start;
    gap: 24px;
    background: {t['card_bg']};
    border: 2px solid {t['border']};
    border-radius: 24px;
    padding: 28px 32px;
    box-shadow: 0 10px 28px rgba(15, 23, 42, 0.06);
  }}
  .num {{
    flex-shrink: 0;
    width: 58px;
    height: 58px;
    border-radius: 16px;
    background: {t['accent']};
    color: #FFFFFF;
    font-size: 28px;
    font-weight: 800;
    display: flex;
    align-items: center;
    justify-content: center;
  }}
  .btext {{
    font-size: 33px;
    line-height: 1.5;
    font-weight: 500;
    color: {t['ink']};
  }}
  .callout {{
    background: {t['accent_soft']};
    border-left: 8px solid {t['accent']};
    border-radius: 16px;
    padding: 24px 30px;
    font-size: 30px;
    line-height: 1.5;
    font-weight: 600;
    color: {t['ink']};
  }}
  .footer {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding-top: 24px;
    border-top: 2px solid {t['border']};
    font-size: 26px;
    color: {t['muted']};
    font-weight: 600;
  }}
</style>
</head>
<body>
  <div class="canvas">
    <div class="top">
      <div class="badge">{esc(badge)}</div>
    </div>
    <div class="main">
      <div class="title">{esc(title)}</div>
      <div class="accent-bar"></div>
      {subtitle_html}
      {bullets_html}
      {callout_html}
    </div>
    <div class="footer">
      <div>{esc(footer_left)}</div>
      <div>{esc(footer_right)}</div>
    </div>
  </div>
</body>
</html>
"""


def _default_brand() -> str:
    cfg = load_config(allow_missing=True)
    return str(cfg.get("brand") or "Creator Studio")
