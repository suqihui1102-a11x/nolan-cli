"""Nolan 终端场记板。仅使用标准库，输出流由调用方决定。"""

import os
from typing import TextIO

from .. import __version__

# 每行按 N O L A N 排列，字形宽度固定，着色后无需再计算列宽。
_WORDMARK = (
    ("██▙    ██", "▟███████▙", "██      ", "  ▟███▙  ", "██▙    ██"),
    ("███▙   ██", "██     ██", "██      ", " ▟██ ██▙ ", "███▙   ██"),
    ("██▜██▙ ██", "██     ██", "██      ", " ██   ██ ", "██▜██▙ ██"),
    ("██ ▜██▙██", "██     ██", "██      ", "▟███████▙", "██ ▜██▙██"),
    ("██   ▜███", "██     ██", "██      ", "██     ██", "██   ▜███"),
    ("██    ▜██", "▜███████▛", "████████", "██     ██", "██    ▜██"),
)
_AMBER, _CORAL, _ICE, _CYAN, _STEEL = 214, 209, 159, 45, 67


def supports_color(stream: TextIO) -> bool:
    if "NO_COLOR" in os.environ:
        return False
    if "FORCE_COLOR" in os.environ:
        return os.environ["FORCE_COLOR"] != "0"
    return os.environ.get("TERM") != "dumb" and stream.isatty()


def render_banner(mode: str = "full", color: bool = True, subtitle: str | None = None) -> str:
    def ink(text: str, shade: int) -> str:
        return f"\033[38;5;{shade}m{text}\033[0m" if color else text

    version = f"v{__version__}"
    eyes = ink("██", _AMBER) + "    " + ink("██", _CYAN)
    if mode == "compact":
        return "\n".join((
            ink("    ▄▄█ ▀▀▀", _AMBER),
            ink(" ▟█▀ ▄█▀ ▄█▀", _CORAL) + "   " + ink(f"nolan {version}", _CYAN),
            ink("▐▌", _ICE) + eyes + ink("▐▌", _ICE) + "   " + (subtitle or "Lights. Camera. Draft!"),
            ink(" ▙▄▄ ▄▄ ▄▄▟", _ICE),
            ink("   ▀ ██ ▀", _STEEL),
        ))
    if mode != "full":
        raise ValueError("仅支持 full 或 compact")

    mascot = (
        ink("  ▟█▀ ▄█▀ ▄█▀ ▄█      ", _CORAL),
        ink("  ▛▀▀▀▀▀▀▀▀▀▀▀▀▜      ", _ICE),
        ink("▐█▌  ", _ICE) + eyes + ink("  ▐█▌    ", _ICE),
        ink("▐█▌  ", _ICE) + ink("▀▀", _AMBER) + " ▄▄ " + ink("▀▀", _CYAN) + ink("  ▐█▌    ", _ICE),
        ink("  ▙▄▄▄▄▄▄▄▄▄▄▄▄▟      ", _ICE),
        ink("     ▟▀ ██ ▀▙         ", _STEEL),
    )
    shades = (_AMBER, _CORAL, 210, 116, _CYAN)
    film = "  ".join(["[]"] * 19)
    rail = ink(film, _STEEL)
    label = "NOLAN  /  70 MM".ljust(len(film) - 22 - len(version))
    lines = [
        rail,
        ink("         ▄▄ ▄██▀", _AMBER),
        ink("  ▄██▀ ▀▀▀".ljust(22), _AMBER) + ink(label, _STEEL) + ink(version, _CYAN),
    ]
    for face, glyphs in zip(mascot, _WORDMARK, strict=True):
        letters = "  ".join(ink(glyph, shade) for glyph, shade in zip(glyphs, shades, strict=True))
        lines.append(face + letters)
    lines.extend((
        ink("    ▀   ▀▀   ▀", _STEEL),
        "",
        ink("SCENE 01 / TAKE 01", _AMBER) + "   //  " + (subtitle or "Isolated Research  /  Local Render  /  Draft-Only"),
        rail,
    ))
    return "\n".join(lines)
