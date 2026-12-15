import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from nolan_cli.core.config import default_config, get_worktree_selector, load_config, save_config
from nolan_cli.core.workspace import append_fetched_index, ensure_inside_workspace, get_workspace_root, load_fetched_index


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "nolan"
        self.root.mkdir()
        env = mock.patch.dict(os.environ, {"NOLAN_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_inside_workspace_guard_allows_workspace_paths(self):
        root = get_workspace_root()
        self.assertEqual(ensure_inside_workspace(root / "inbox" / "demo"), self.root / "inbox" / "demo")

    def test_inside_workspace_guard_blocks_outside_and_traversal(self):
        for bad in (self.root.parent / "other-project", self.root / ".." / "other-project"):
            with self.assertRaises(ValueError):
                ensure_inside_workspace(bad)

    def test_default_config_and_save_inside_custom_home(self):
        path = save_config(default_config(workspace_dir=self.root, brand="My Studio"))
        self.assertEqual(path, self.root / "state" / "config.json")
        cfg = load_config()
        self.assertEqual(cfg["brand"], "My Studio")
        self.assertEqual(cfg["workspace_dir"], str(self.root))

    def test_selector_uses_active_home_even_after_move(self):
        save_config({"workspace_dir": str(self.root.parent / "old")})
        self.assertEqual(get_worktree_selector(), f"path:{self.root}")

    def test_symlink_escape_for_config_index_and_inbox(self):
        from nolan_cli.fetchers import fetch_item

        state = self.root / "state"
        state.mkdir()
        (state / "config.json").symlink_to(self.root.parent / "config.json")
        (state / "fetched-index.json").symlink_to(self.root.parent / "index.json")
        (self.root / "inbox").symlink_to(self.root.parent, target_is_directory=True)
        for action in (load_config, lambda: save_config({}), load_fetched_index,
                       lambda: append_fetched_index({}), lambda: fetch_item("https://example.com")):
            with self.assertRaises(ValueError):
                action()

    def test_index_sixteen_processes(self):
        script = (
            "import sys; from nolan_cli.core.workspace import append_fetched_index; "
            "sys.stdin.readline(); append_fetched_index({'url':sys.argv[1]})"
        )
        writers = [
            subprocess.Popen([sys.executable, "-c", script, str(i)], stdin=subprocess.PIPE)
            for i in range(16)
        ]
        for proc in writers:
            proc.stdin.close()
        self.assertEqual([proc.wait(timeout=20) for proc in writers], [0] * 16)
        self.assertCountEqual([e["url"] for e in load_fetched_index()], map(str, range(16)))
        append_fetched_index({"url": "2", "title": "最新"})
        entries = load_fetched_index()
        self.assertEqual(len(entries), 16)
        self.assertEqual(entries[0]["title"], "最新")

    def test_corrupt_backup_and_failed_replace_preserves_index(self):
        state = self.root / "state"
        state.mkdir()
        path = state / "fetched-index.json"
        path.write_bytes(b"broken")
        append_fetched_index({"url": "1"})
        self.assertEqual([f.read_bytes() for f in state.glob("fetched-index.json.corrupt.*")], [b"broken"])
        with mock.patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            append_fetched_index({"url": "2"})
        self.assertEqual([x["url"] for x in json.loads(path.read_text())], ["1"])
        self.assertEqual(len(list(state.iterdir())), 3)
