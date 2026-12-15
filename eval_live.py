#!/usr/bin/env python3
"""nolan-cli 只读端到端冒烟检查，不公开写入，并校验标签页无泄漏。"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

# 从任意目录运行时都使用本仓库的源码。
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from nolan_cli.core.browser import extract_browser_page_id
from nolan_cli.core.config import get_worktree_selector


def run_json(cmd: list[str], cwd: str | None = None, timeout: int = 60) -> tuple[int, Any, float]:
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=cwd or tempfile.gettempdir(), capture_output=True, text=True, timeout=timeout)
    dt = round(time.monotonic() - t0, 2)
    raw = (p.stdout or "").strip()
    try:
        data = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        data = {"raw": raw[:300], "stderr": (p.stderr or "").strip()[:300]}
    return p.returncode, data, dt


def get_tab_ids(wt: str) -> set[str] | None:
    try:
        rc, data, _ = run_json(["orca", "tab", "list", "--worktree", wt, "--json"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if rc != 0 or not isinstance(data, dict) or data.get("ok") is not True:
        return None
    result = data.get("result")
    tabs = result.get("tabs") if isinstance(result, dict) else None
    if not isinstance(tabs, list):
        return None
    ids = set()
    for tab in tabs:
        if not isinstance(tab, dict) or not (page_id := extract_browser_page_id(tab)):
            return None
        ids.add(page_id)
    return ids


def main() -> int:
    results: list[dict[str, Any]] = []
    wt = get_worktree_selector()
    tabs_before = get_tab_ids(wt)

    def record(case_id: str, name: str, ok: bool, sec: float, detail: str) -> None:
        results.append({"id": case_id, "name": name, "ok": ok, "sec": sec, "detail": detail})
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {case_id} {name} ({sec}s) — {detail}")

    rc, d, dt = run_json(["nolan", "doctor", "--json"])
    checks = d.get("checks") or []
    failed_req = [c["check"] for c in checks if c.get("required") and not c.get("ok")]
    record("A1", "nolan doctor isolation check", rc == 0 and not failed_req, dt, f"checks={len(checks)}, failed_req={failed_req}")

    rc, d, dt = run_json(["nolan", "search", "youtube", "AI Agent", "--limit", "2", "--json"])
    items = d.get("items") or []
    record("B1", "YouTube search", rc == 0 and len(items) > 0, dt, f"{len(items)} items")

    rc, d, dt = run_json(["nolan", "search", "bilibili", "AI Agent", "--limit", "2", "--json"])
    items = d.get("items") or []
    ok_b2 = rc == 0 and len(items) > 0 and isinstance(items[0].get("author"), str)
    record("B2", "Bilibili search", ok_b2, dt, f"{len(items)} items")

    rc, d, dt = run_json(["nolan", "search", "xiaohongshu", "AI Agent", "--limit", "3", "--json"])
    items = d.get("items") or []
    has_token = bool(items and all("xsec_token=" in (x.get("url") or "") for x in items))
    record("B3", "Xiaohongshu search (with xsec_token)", rc == 0 and has_token, dt, f"{len(items)} items")

    rc, d, dt = run_json(["nolan", "fetch", "invalid input with no link", "--json"])
    ok_d1 = rc != 0 and isinstance(d, dict) and d.get("ok") is False and "Traceback" not in json.dumps(d)
    record("D1", "Invalid input rejected cleanly", ok_d1, dt, str(d.get("error", ""))[:60])

    tabs_after = get_tab_ids(wt)
    deadline = time.monotonic() + 2.0
    while tabs_before is not None and tabs_after is not None and tabs_after != tabs_before and time.monotonic() < deadline:
        time.sleep(0.25)
        tabs_after = get_tab_ids(wt)
    if tabs_before is None or tabs_after is None:
        record("D2", "Isolated browser tab zero leakage", False, 0.1, "orca tab list failed")
    else:
        leaked = tabs_after - tabs_before
        closed_orig = tabs_before - tabs_after
        record("D2", "Isolated browser tab zero leakage", not leaked and not closed_orig, 0.1,
               f"leaked={len(leaked)}, closed_orig={len(closed_orig)}")

    passed = sum(1 for r in results if r["ok"])
    print(f"\nTotal: {passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
