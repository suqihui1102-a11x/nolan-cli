import asyncio
import json
import os
import shutil
import signal
import subprocess
import tempfile
import threading
import unittest
from itertools import pairwise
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
    def test_one_disposable_chrome_four_tabs_and_order(self, chrome):
        spec = self.root / "cards.json"
        spec.write_text(json.dumps({"cover": {"title": "主题"}, "slides": [{"heading": str(i)} for i in range(3)]}))
        profiles = []
        sync = threading.Barrier(4, timeout=5)
        process = mock.Mock()
        process.poll.return_value = None

        def launch(cmd, **kwargs):
            options = dict(arg.split("=", 1) for arg in cmd if "=" in arg)
            profile = Path(options["--user-data-dir"])
            self.assertTrue(profile.is_relative_to(self.root))
            self.assertEqual(options["--remote-debugging-port"], "0")
            self.assertEqual(options["--remote-debugging-address"], "127.0.0.1")
            profile.mkdir()
            (profile / "DevToolsActivePort").write_text("1234\n/devtools/browser/new")
            profiles.append(profile)
            return process

        def capture(html, width, height):
            sync.wait()
            return html.encode()

        with mock.patch("subprocess.Popen", side_effect=launch), mock.patch.object(cards, "connect") as connect, \
             mock.patch.object(cards, "_Tab") as tab:
            tab.return_value.capture.side_effect = capture
            result = cards.render_cards(spec)
            Path(result["images"][0]).write_text("edited")
            cards.render_cards(spec)
            self.assertEqual(tab.call_count, 4)
            self.assertEqual(connect.call_count, 4)
            self.assertTrue(all(c.kwargs["proxy"] is None for c in connect.call_args_list))
            process.wait.assert_called_once()
        self.assertEqual(len(profiles), 1)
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

        def partial_fail(html, dest, width, height):
            if "02 / 03" in html:
                raise RuntimeError("boom")
            dest.write_text("new-version")

        with mock.patch.object(cards.ChromeBatch, "render", side_effect=partial_fail), self.assertRaises(RuntimeError):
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
             mock.patch.object(cards.ChromeBatch, "render", side_effect=lambda html, p, w, h: p.write_text("png")), \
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
                self.assertEqual(cmd[cmd.index("-c:v") + 1], "copy")
                self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
                self.assertEqual((dest.parent / "narration.txt").read_text().splitlines(),
                                 ["file 'scene_01.mp3'", "file 'scene_02.mp3'"])
                self.assertIn("+faststart", cmd)
                manifest = Path(cmd[cmd.index("-i") + 1]).read_text().splitlines()
                self.assertEqual(manifest[::3], ["file 'seg_01.mp4'", "file 'seg_02.mp4'"])
                self.assertEqual(manifest[1::3], ["duration 2.000000"] * 2)
                if fail_merge:
                    return subprocess.CompletedProcess(cmd, 1)
            else:
                encode_sync.wait()
                self.assertIn("-an", cmd)
                self.assertEqual(cmd.count("-i"), 1)
                self.assertIn("tpad=stop_mode=clone", cmd[cmd.index("-vf") + 1])
                self.assertIn("cfr", cmd)
                self.assertNotIn("-loop", cmd)
                for flag, value in (("-framerate", "30"), ("-preset", "ultrafast"), ("-tune", "stillimage"),
                                    ("-r", "30"), ("-pix_fmt", "yuv420p")):
                    self.assertEqual(cmd[cmd.index(flag) + 1], value)
            dest.write_text("output")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(video, "_tts_generate", new=tts), \
             mock.patch.object(cards.ChromeBatch, "render", side_effect=slide), \
             mock.patch("subprocess.run", side_effect=ffmpeg):
            with self.assertRaises(RuntimeError):
                video.render_video(spec, self.root)
            for name in ("cover.png", "final.srt", "final.mp4"):
                self.assertEqual((self.root / name).read_text(), "original")
            started.clear()
            fail_merge = False
            result = video.render_video(spec, self.root)
        self.assertEqual(started, [])
        self.assertEqual(len(directories), 2)
        self.assertTrue(all(not d.exists() for d in directories))
        self.assertEqual(sentinel.read_text(), "keep")
        self.assertEqual(Path(result["cover_path"]).read_text(), "scene_01.png")
        self.assertEqual(Path(result["video_path"]).read_text(), "output")
        self.assertIn("00:00:02,000 --> 00:00:04,000\n二", Path(result["srt_path"]).read_text())

    def test_cache_escape_fails_before_launch(self):
        spec = self.root / "cards.json"
        spec.write_text(json.dumps({"cover": {"title": "a"}}))
        (self.root / "state").mkdir()
        (self.root / "state/cache").symlink_to(self.root.parent)
        with mock.patch("subprocess.Popen") as start, self.assertRaises(ValueError):
            cards.render_cards(spec)
        start.assert_not_called()

    @mock.patch("shutil.which", return_value="tool")
    @mock.patch.object(video, "_probe_duration", return_value=1.383)
    def test_independent_scene_and_incremental_cache(self, probe, which):
        image = self.root / "img.png"
        image.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(8) + bytes.fromhex("0000043800000780"))
        spec = self.root / "spec.json"
        other = self.root / "other.png"
        other.write_bytes(image.read_bytes() + b"other")
        scenes = [{"speech": "slow", "image": str(image)}, {"speech": "fast", "image": str(other)}]
        spec.write_text(json.dumps({"scenes": scenes}))
        ready = threading.Event()
        encoded = []
        narrated = []

        async def tts(text, path, voice, rate):
            narrated.append(text)
            if text == "slow":
                self.assertTrue(await asyncio.to_thread(ready.wait, 5))
            path.write_text(text + rate)

        def ffmpeg(cmd, **kwargs):
            dest = Path(cmd[-1])
            if "concat" in cmd:
                manifest = Path(cmd[cmd.index("-i") + 1]).read_text().splitlines()
                self.assertEqual(manifest[1::3], ["duration 1.366667", "duration 1.400000"])
                self.assertEqual(manifest[2::3], ["outpoint 1.366666", "outpoint 1.399999"])
            else:
                self.assertEqual(cmd[cmd.index("-t") + 1], "1.4")
                encoded.append(dest.name)
                self.assertNotIn("scale", cmd[cmd.index("-vf") + 1])
                ready.set()
            dest.write_text("movie")
            return subprocess.CompletedProcess(cmd, 0)

        with mock.patch.object(video, "_tts_generate", new=tts), mock.patch("subprocess.run", side_effect=ffmpeg):
            video.render_video(spec)
            self.assertEqual(encoded, ["seg_02.mp4", "seg_01.mp4"])
            encoded.clear()
            narrated.clear()
            video.render_video(spec)
            self.assertEqual((encoded, narrated), ([], []))
            scenes[1]["speech"] = "changed"
            spec.write_text(json.dumps({"scenes": scenes}))
            video.render_video(spec)
            self.assertEqual((encoded, narrated), ([], ["changed"]))
            image.write_bytes(image.read_bytes() + b"changed")
            video.render_video(spec)
            self.assertEqual(encoded, ["seg_01.mp4"])
            self.assertEqual(narrated, ["changed"])
            for segment in (self.root / "state/cache/mp4").glob("*.mp4"):
                segment.write_bytes(b"broken")
            video.render_video(spec)
            self.assertEqual(len(encoded), 3)

    def test_startup_failure_reaps_chrome(self):
        process = mock.Mock()
        process.poll.return_value = 1
        with mock.patch.object(cards, "find_chrome_binary", return_value="chrome"), \
             mock.patch("subprocess.Popen", return_value=process), self.assertRaises(RuntimeError), \
             cards.chrome_batch(self.root) as batch:
            batch.render("html", self.root / "out.png", 100, 100)
        process.wait.assert_called_once()

    @unittest.skipUnless(os.name == "posix", "需要 POSIX 进程组")
    def test_sigint_during_chrome_wait_kills_group_and_reaps(self):
        process = mock.Mock(pid=12345)
        process.wait.side_effect = [KeyboardInterrupt, -signal.SIGKILL]
        ws = mock.Mock()
        with mock.patch("os.killpg") as killpg, self.assertRaises(KeyboardInterrupt), \
             cards.temporary_dir(self.root, ".batch_") as stage, cards.chrome_batch(stage) as batch:
            batch.profile.mkdir()
            batch.process = process
            batch.connections.append(ws)
        killpg.assert_called_once_with(process.pid, signal.SIGKILL)
        self.assertEqual(process.wait.call_args_list, [mock.call(timeout=3), mock.call()])
        ws.close.assert_called_once()
        self.assertFalse(stage.exists())

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "需要 ffmpeg 和 ffprobe")
    def test_real_ffmpeg_continuous_audio_dts(self):
        image = self.root / "slide.ppm"
        image.write_bytes(b"P6\n16 16\n255\n" + bytes([40, 80, 120]) * 256)
        source = self.root / "tone.mp3"
        subprocess.run([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=sample_rate=24000:duration=0.383",
            "-b:a", "48k", str(source),
        ], check=True, timeout=15)
        spec = self.root / "video.json"
        spec.write_text(json.dumps({"scenes": [{"speech": str(i), "image": str(image)} for i in range(6)]}))

        async def synth(text, path, voice, rate):
            shutil.copyfile(source, path)

        run = subprocess.run
        warnings = []

        def record(cmd, **kwargs):
            result = run(cmd, **kwargs)
            if "concat" in cmd:
                warnings.extend(line for line in result.stderr.splitlines() if "non-monoton" in line.lower())
            return result

        with mock.patch.object(video, "_tts_generate", new=synth), mock.patch("subprocess.run", side_effect=record):
            result = video.render_video(spec)
        # 封装器可能已经改写回退的 DTS，同时核对原始警告和最终包时间戳。
        self.assertEqual(warnings, [])
        probe = subprocess.run([
            "ffprobe", "-v", "error", "-show_entries", "packet=stream_index,dts:stream=codec_type,duration,avg_frame_rate",
            "-of", "json", result["video_path"],
        ], capture_output=True, text=True, check=True, timeout=15)
        data = json.loads(probe.stdout)
        self.assertEqual([s["codec_type"] for s in data["streams"]], ["video", "audio"])
        self.assertEqual(data["streams"][0]["avg_frame_rate"], "30/1")
        for i, stream in enumerate(data["streams"]):
            self.assertAlmostEqual(float(stream["duration"]), 6 * 0.383, delta=1 / 30)
            dts = [p["dts"] for p in data["packets"] if p["stream_index"] == i]
            self.assertGreater(len(dts), 6)
            self.assertTrue(all(a < b for a, b in pairwise(dts)))
