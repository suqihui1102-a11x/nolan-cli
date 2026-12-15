"""工作区边界、独占临时目录与跨进程索引。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

DEFAULT_STUDIO_ROOT = Path.home() / "creator-studio"


def get_studio_root() -> Path:
    env = os.environ.get("CREATOR_STUDIO_HOME", "").strip()
    return Path(env).expanduser().resolve() if env else DEFAULT_STUDIO_ROOT.resolve()


def ensure_inside_studio(target: Path) -> Path:
    """Hard guard: block any read/write artifact path outside the isolated studio workspace."""
    root = get_studio_root()
    resolved = target.expanduser().resolve()
    if resolved != root and root not in resolved.parents:
        raise ValueError(f"隔离违规：路径 {resolved} 不在工作区 {root} 之内")
    return resolved


@contextmanager
def temporary_dir(parent: Path, prefix: str) -> Iterator[Path]:
    parent = ensure_inside_studio(parent)
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=parent, prefix=prefix) as tmp:
        yield ensure_inside_studio(Path(tmp))


@contextmanager
def _exclusive_lock(lock_path: Path) -> Iterator[None]:
    lock = ensure_inside_studio(lock_path)
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+b") as handle:
        if os.name == "nt":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        # 关闭文件描述符时自动释放跨进程锁。
        yield


@contextmanager
def directory_commit_lock(target_dir: Path) -> Iterator[None]:
    """Cross-process commit lock scoped to a workspace target directory (stored under state/locks)."""
    resolved = ensure_inside_studio(target_dir)
    key = hashlib.sha256(str(resolved).encode("utf-8")).hexdigest()[:16]
    lock_path = get_studio_root() / "state" / "locks" / f"commit-{key}.lock"
    with _exclusive_lock(lock_path):
        yield


@contextmanager
def _locked_index() -> Iterator[Path]:
    state = ensure_inside_studio(get_studio_root() / "state")
    with _exclusive_lock(state / "fetched-index.lock"):
        # 锁文件独立于被替换的索引，避免 os.replace 破坏锁语义。
        yield ensure_inside_studio(state / "fetched-index.json")


def _read_index(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    try:
        items = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(items, list):
            raise ValueError("索引必须是列表")
    except ValueError:
        backup = ensure_inside_studio(path.with_name(f"{path.name}.corrupt.{time.time_ns()}"))
        os.replace(path, backup)
        return []
    return [
        item for item in items
        if isinstance(item, dict) and (not item.get("dir") or ensure_inside_studio(Path(item["dir"])).exists())
    ]


def load_fetched_index() -> list[dict[str, Any]]:
    with _locked_index() as path:
        return _read_index(path)


def append_fetched_index(entry: dict[str, Any]) -> None:
    with _locked_index() as path:
        items = _read_index(path)
        url = entry.get("url")
        if url:
            items = [x for x in items if x.get("url") != url]
        entry.setdefault("fetched_at", datetime.now().isoformat(timespec="seconds"))
        items.insert(0, entry)
        tmp = tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
        temp_path = ensure_inside_studio(Path(tmp.name))
        try:
            with tmp:
                json.dump(items, tmp, ensure_ascii=False, indent=2)
                tmp.write("\n")
            os.replace(temp_path, path)
        finally:
            temp_path.unlink(missing_ok=True)
