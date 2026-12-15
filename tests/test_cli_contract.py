import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

import eval_live
from studio_cli import main
from studio_cli.core.browser import BrowserIsolationError


class CliContractTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = mock.patch.dict(os.environ, {"CREATOR_STUDIO_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *argv, rc=0):
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["studio", *argv]), redirect_stdout(out), self.assertRaises(SystemExit) as exit:
            main.main()
        self.assertEqual(exit.exception.code, rc, out.getvalue())
        data = json.loads(out.getvalue())
        self.assertIs(data["ok"], rc == 0)
        return data

    def test_local_commands(self):
        init = self.cli("init", "--skip-orca")
        self.assertEqual(set(init), {"ok", "workspace_dir", "config_path", "orca_status", "profile_id", "repo_id", "next_steps"})
        self.assertEqual(init["workspace_dir"], str(self.root))
        with mock.patch("shutil.which", return_value=None):
            doctor = self.cli("doctor", "--json")
        self.assertEqual(set(doctor), {"ok", "checks", "version"})
        self.assertEqual(self.cli("inbox", "--json"), {"ok": True, "count": 0, "items": []})
        project = self.cli("project-init", "demo", "--title", "作品", "--json")
        self.assertEqual(set(project), {"ok", "dir", "brief", "script"})
        self.assertIn("作品", Path(project["brief"]).read_text())
        with mock.patch("studio_cli.core.browser.open_isolated_tab", return_value="page"):
            login = self.cli("browser", "login", "all", "--json")
        self.assertEqual(set(login), {"ok", "profile", "opened", "hint"})
        self.assertEqual(len(login["opened"]), 3)

    def test_external_commands_forward_flags_and_json(self):
        cases = [
            (["search", "bili", "词", "--order", "new", "--limit", "2"], "searchers.search_platform",
             ("bili", "词"), dict(limit=2, order="new")),
            (["fetch", "link", "--with-frames", "--keep-tab"], "fetchers.fetch_item",
             ("link",), dict(with_frames=True, keep_tab=True, whisper_model="base")),
            (["render", "cards", "spec"], "media.cards.render_cards", (Path("spec"),), dict(out_dir=None)),
            (["render", "video", "spec", "--out", "out"], "media.video.render_video",
             (Path("spec"),), dict(out_dir=Path("out"))),
            (["stage", "xiaohongshu", "--images", "a,b", "--title", "t", "--save-draft"], "stagers.stage_xiaohongshu",
             ([Path("a"), Path("b")], "t", ""), dict(save_draft=True, keep_tab=False)),
            (["stage", "douyin", "--video", "a", "--title", "t", "--keep-tab"], "stagers.stage_douyin",
             (Path("a"), "t", ""), dict(save_draft=False, keep_tab=True)),
            (["stage", "bilibili", "--title", "t"], "stagers.stage_bilibili_article",
             ("t", ""), dict(cover_image=None, category=34)),
            (["stage", "bilibili", "--title", "t", "--type", "video", "--video", "v"], "stagers.stage_bilibili_video_dry_run",
             (Path("v"), "t", ["AI", "效率工具"]), dict(cover_image=None, desc="")),
        ]
        for args, target, positional, kwargs in cases:
            payload = {"ok": True, "items": ["内容"], "page_id": None}
            with self.subTest(args=args), mock.patch("studio_cli." + target, return_value=payload) as run:
                self.assertEqual(self.cli(*args, "--json"), payload)
                run.assert_called_once_with(*positional, **kwargs)
        self.assertEqual(self.cli("stage", "bilibili", "--type", "video", "--title", "t", rc=1)["platform"], "bilibili")

    def test_defaults_aliases_and_help(self):
        parser = main.build_parser()
        for platform in ("bili", "bilibili", "youtube", "yt", "xiaohongshu", "xhs", "dy", "douyin"):
            args = parser.parse_args(["search", platform, "demo"])
            self.assertEqual((args.platform, args.limit, args.order, args.json), (platform, 8, "default", False))
        for platform in ("douyin", "xiaohongshu", "xhs", "bilibili", "all"):
            self.assertEqual(parser.parse_args(["browser", "login", platform]).platform, platform)
        self.assertEqual(parser.parse_args(["inbox"]).limit, 20)
        init = parser.parse_args(["init"])
        self.assertEqual((init.dir, init.profile_label, init.brand, init.bot_name, init.skip_orca),
                         ("", "creator-studio", "", None, False))
        args = parser.parse_args(["fetch", "demo"])
        self.assertFalse(args.keep_tab or args.with_frames)

    def test_light_commands_in_fresh_interpreter(self):
        script = """
import sys
from studio_cli.main import main
try:
    main()
except SystemExit as exit:
    assert exit.code == 0
assert not set(sys.modules).intersection({'httpx','bs4','edge_tts'})
"""
        for args in (["--version"], ["--help"], ["inbox"], ["project-init", "demo"]):
            result = subprocess.run([sys.executable, "-c", script, *args], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            if args[0].startswith("--"):
                self.assertIn("studio", result.stdout)
            else:
                self.assertTrue(json.loads(result.stdout)["ok"])

    def test_safe_exception_boundary(self):
        secret = "草稿内容不可回显"
        for exc in (subprocess.TimeoutExpired(["bili", "--content", secret], 2),
                    subprocess.CalledProcessError(1, ["bili", secret]), ValueError(secret), RuntimeError(secret)):
            with mock.patch("studio_cli.stagers.stage_bilibili_article", side_effect=exc):
                data = self.cli("stage", "bilibili", "--title", "t", "--body", secret, rc=1)
            self.assertEqual(set(data), {"ok", "platform", "error"})
            self.assertNotIn(secret, data["error"])
            self.assertNotIn("--content", data["error"])
        with mock.patch("studio_cli.fetchers.fetch_item", side_effect=BrowserIsolationError(secret)):
            self.assertEqual(self.cli("fetch", "x", rc=1)["status"], "isolation_error")
        self.assertEqual(self.cli("fetch", "bad", rc=1)["status"], "error")

    def test_doctor_survives_optional_bili_timeout(self):
        self.cli("init", "--skip-orca")
        with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/bili" if name == "bili" else None), \
             mock.patch("subprocess.run", side_effect=subprocess.TimeoutExpired(["bili", "auth", "status"], 15)):
            doctor = self.cli("doctor", "--json")
        self.assertTrue(doctor["ok"])
        bili_check = next(c for c in doctor["checks"] if c["check"] == "bili_auth")
        self.assertFalse(bili_check["ok"])
        self.assertFalse(bili_check["required"])

    def test_doctor_requires_orca_when_configured_and_redacts_third_party_errors(self):
        self.cli("init", "--skip-orca")
        cfg_path = self.root / "state" / "config.json"
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        cfg["profile_id"] = "iso-profile-1"
        cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
        secret_msg = "secret-cookie-token-leak"
        bili_fail = subprocess.CompletedProcess(
            ["bili", "auth", "status"], 0,
            json.dumps({"ok": False, "error": {"code": "AUTH_REQUIRED", "message": secret_msg}}),
        )
        with mock.patch("shutil.which", side_effect=lambda name: "/usr/bin/bili" if name == "bili" else None), \
             mock.patch("subprocess.run", return_value=bili_fail):
            doctor = self.cli("doctor", "--json", rc=1)
        orca_check = next(c for c in doctor["checks"] if c["check"] == "orca_cli")
        self.assertTrue(orca_check["required"])
        self.assertFalse(orca_check["ok"])
        self.assertNotIn(secret_msg, json.dumps(doctor, ensure_ascii=False))

    def test_live_check_fails_closed(self):
        for response in [(1, {}, 0), (0, {"ok": False}, 0), (0, {"ok": True}, 0)]:
            with mock.patch.object(eval_live, "run_json", return_value=response):
                self.assertIsNone(eval_live.get_tab_ids("worktree"))
        with mock.patch.object(eval_live, "run_json", return_value=(0, {"ok": True, "result": {"tabs": []}}, 0)):
            self.assertEqual(eval_live.get_tab_ids("worktree"), set())
