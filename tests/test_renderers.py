import asyncio
import json
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from nolan_cli.media import cards, video
from nolan_cli.media.cards import find_chrome_binary, validate_xhs_copy


class RendererTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "nolan"
        self.root.mkdir()
        env = mock.patch.dict(os.environ, {"NOLAN_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_xhs_copy_validation(self):
        self.assertEqual(validate_xhs_copy("20字以内标题", "正常正文"), [])
        warns = validate_xhs_copy("这是一个明显超过了二十个汉字限制的小红书超长标题测试", "x" * 1005)
        self.assertEqual(len(warns), 2)

    def test_chrome_binary_env_override(self):
        with tempfile.TemporaryDirectory() as td:
            fake = Path(td) / "fake-chrome"
            fake.write_text("#!/bin/sh\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {"NOLAN_CHROME_BIN": str(fake)}):
                self.assertEqual(find_chrome_binary(), str(fake))


    def test_rounding_carries_across_minutes_and_hours(self):
        for sec, expected in [(1.9999, "00:00:02,000"), (59.9999, "00:01:00,000"), (3599.9999, "01:00:00,000")]:
            self.assertEqual(video._fmt_srt_ts(sec), expected)

    def test_workspace_checks_before_tts(self):
        spec = self.root / "spec.json"
        outside = self.root.parent / "external"
        outside.write_text("private")
        scenes = [{"speech": "one"}, {"speech": "two", "image": str(outside)}]
        spec.write_text(json.dumps({"scenes": scenes}))
        with mock.patch.object(video, "_tts_generate") as tts:
            with self.assertRaises(ValueError):
                video.render_video(spec)
            for render in (video.render_video, cards.render_cards):
                with self.assertRaises(ValueError):
                    render(spec, self.root.parent)
            spec.write_text(json.dumps({"scenes": scenes[:1], "output_name": "demo.mp4"}))
            for name in ("cover.png", "demo.srt", "demo.mp4"):
                link = self.root / name
                link.symlink_to(outside)
                with self.assertRaises(ValueError):
                    video.render_video(spec, self.root)
                link.unlink()
            tts.assert_not_called()
        self.assertEqual(outside.read_text(), "private")

    @mock.patch.object(cards, "find_chrome_binary", return_value="fake-chrome")
    def test_four_disposable_chrome_profiles_and_order(self, chrome):
        spec = self.root / "cards.json"
        spec.write_text(json.dumps({"cover": {"title": "主题"}, "slides": [{"heading": str(i)} for i in range(3)]}))
        profiles = []
        sync = threading.Barrier(4, timeout=5)

        def render(cmd, **kwargs):
            options = dict(arg.split("=", 1) for arg in cmd if "=" in arg)
            profile = Path(options["--user-data-dir"])
            self.assertTrue(profile.is_relative_to(self.root))
            profiles.append(profile)
            sync.wait()
            png = Path(options["--screenshot"])
            png.write_bytes((profile.parent / "card.html").read_bytes())
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch("subprocess.run", side_effect=render):
            result = cards.render_cards(spec)
        self.assertEqual(len(set(profiles)), 4)
        self.assertFalse(any(p.parent.exists() for p in profiles))
        self.assertEqual([Path(p).name for p in result["images"]],
                         ["card_01_cover.png", "card_02.png", "card_03.png", "card_04.png"])
        for i, path in enumerate(result["images"], 1):
            html = Path(path).read_text()
            self.assertIn(f"{i:02d} / 04", html)
            self.assertIn("Nolan Studio", html)

    @mock.patch.object(cards, "find_chrome_binary", return_value="fake-chrome")
    def test_cards_partial_failure_preserves_existing_files(self, chrome):
        spec = self.root / "cards.json"
        spec.write_text(json.dumps({"cover": {"title": "主题"}, "slides": [{"heading": "一"}, {"heading": "二"}]}))
        out_dir = self.root / "exports" / "xiaohongshu"
        out_dir.mkdir(parents=True)
        for name in ("card_01_cover.png", "card_02.png", "card_03.png"):
            (out_dir / name).write_text("old-version")

        def partial_fail(cmd, **kwargs):
            options = dict(arg.split("=", 1) for arg in cmd if "=" in arg)
            png = Path(options["--screenshot"])
            html = (png.parent / "card.html").read_text()
            if "02 / 03" in html:
                return subprocess.CompletedProcess(cmd, 1, stderr="boom")
            png.write_text("new-version")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch("subprocess.run", side_effect=partial_fail), self.assertRaises(RuntimeError):
            cards.render_cards(spec)
        for name in ("card_01_cover.png", "card_02.png", "card_03.png"):
            self.assertEqual((out_dir / name).read_text(), "old-version")

    @mock.patch("shutil.which", return_value="tool")
    @mock.patch.object(video, "_probe_duration", return_value=1.0)
    def test_tts_concurrency_bounded_to_four(self, probe, which):
        spec = self.root / "six.json"
        spec.write_text(json.dumps({"output_name": "six.mp4", "scenes": [{"speech": f"s{i}"} for i in range(6)]}))
        active = 0
        peak = 0

        async def tts(text, path, voice, rate):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.02)
            path.write_text(text)
            active -= 1

        def fake_ffmpeg(cmd, **kwargs):
            Path(cmd[-1]).write_text("mp4")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(video, "_tts_generate", new=tts), \
             mock.patch.object(video, "_render_html_to_png", side_effect=lambda html, p, w, h: p.write_text("png")), \
             mock.patch("subprocess.run", side_effect=fake_ffmpeg):
            res = video.render_video(spec, self.root)
        self.assertTrue(res["ok"])
        self.assertLessEqual(peak, 4)
        self.assertGreaterEqual(peak, 2)

    @mock.patch("shutil.which", return_value="tool")
    @mock.patch.object(video, "_probe_duration", return_value=1.9999)
    def test_parallel_synthesis_and_failure_preserves_existing_files(self, probe, which):
        spec = self.root / "spec.json"
        spec.write_text(json.dumps({"output_name": "final.mp4", "scenes": [{"speech": "一"}, {"speech": "二"}]}))
        fixed = self.root / "_build"
        fixed.mkdir()
        sentinel = fixed / "user"
        sentinel.write_text("keep")
        for name in ("cover.png", "final.srt", "final.mp4"):
            (self.root / name).write_text("original")
        directories = set()
        render_sync = threading.Barrier(2, timeout=5)
        encode_sync = threading.Barrier(2, timeout=5)
        started = []
        fail_merge = True

        async def tts(text, path, voice, rate):
            started.append(text)
            await asyncio.sleep(0)
            self.assertEqual(len(started), 2)
            path.write_text(text)

        def slide(html, path, width, height):
            render_sync.wait()
            path.write_text(path.name)

        def ffmpeg(cmd, **kwargs):
            dest = Path(cmd[-1])
            self.assertTrue(dest.parent.is_relative_to(self.root))
            directories.add(dest.parent)
            if "concat" in cmd:
                self.assertEqual(cmd[cmd.index("-c") + 1], "copy")
                self.assertIn("+faststart", cmd)
                self.assertEqual(Path(cmd[cmd.index("-i") + 1]).read_text(), "file 'seg_01.mp4'\nfile 'seg_02.mp4'\n")
                if fail_merge:
                    return subprocess.CompletedProcess(cmd, 1)
            else:
                encode_sync.wait()
                for flag, value in (("-framerate", "2"), ("-preset", "veryfast"), ("-tune", "stillimage"),
                                    ("-r", "30"), ("-pix_fmt", "yuv420p")):
                    self.assertEqual(cmd[cmd.index(flag) + 1], value)
            dest.write_text("output")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(video, "_tts_generate", new=tts), \
             mock.patch.object(video, "_render_html_to_png", side_effect=slide), \
             mock.patch("subprocess.run", side_effect=ffmpeg):
            with self.assertRaises(RuntimeError):
                video.render_video(spec, self.root)
            for name in ("cover.png", "final.srt", "final.mp4"):
                self.assertEqual((self.root / name).read_text(), "original")
            started.clear()
            fail_merge = False
            result = video.render_video(spec, self.root)
        self.assertEqual(len(directories), 2)
        self.assertTrue(all(not d.exists() for d in directories))
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(Path(result["cover_path"]).read_text(), "scene_01.png")
        self.assertEqual(Path(result["video_path"]).read_text(), "output")
        self.assertIn("00:00:02,000 --> 00:00:04,000\n二", Path(result["srt_path"]).read_text())
