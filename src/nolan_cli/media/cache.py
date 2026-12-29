"""工作区内按输入内容索引的渲染缓存。"""

import hashlib
import json
import os
import shutil
from pathlib import Path

from ..core.workspace import (
    directory_commit_lock,
    ensure_inside_workspace,
    get_workspace_root,
    temporary_dir,
)


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with ensure_inside_workspace(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class CacheEntry:
    def __init__(self, kind: str, *inputs: object):
        key = hashlib.sha256(json.dumps(inputs, separators=(",", ":")).encode()).hexdigest()
        directory = get_workspace_root() / "state" / "cache" / kind
        self.path = directory / f"{key}.{kind}"
        self.checksum = directory / f"{key}.sha256"
        if any(ensure_inside_workspace(p) != p for p in (self.path, self.checksum)):
            raise ValueError("缓存目录和条目不能是符号链接")

    def restore(self, dest: Path) -> bool:
        # 先复制到本批独占目录再校验，避免与并发写入或用户编辑共享 inode。
        try:
            expected = self.checksum.read_text(encoding="ascii")
            shutil.copyfile(self.path, ensure_inside_workspace(dest))
        except (FileNotFoundError, UnicodeError):
            return False
        if dest.stat().st_size and digest(dest) == expected:
            return True
        dest.unlink()
        return False

    def store(self, source: Path) -> None:
        source = ensure_inside_workspace(source)
        if not source.stat().st_size:
            raise RuntimeError("渲染结果为空")
        with temporary_dir(self.path.parent, ".cache_") as stage:
            shutil.copyfile(source, stage / "data")
            (stage / "checksum").write_text(digest(source), encoding="ascii")
            with directory_commit_lock(self.path.parent):
                os.replace(stage / "data", self.path)
                os.replace(stage / "checksum", self.checksum)
