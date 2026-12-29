import json
import os
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

import httpx

from nolan_cli import fetchers, searchers
from nolan_cli.core.browser import BrowserIsolationError
from nolan_cli.core.workspace import load_fetched_index
from nolan_cli.fetchers import bilibili, douyin, extract_url_and_platform, xiaohongshu, youtube
from nolan_cli.fetchers.bilibili import _format_bili_comments, _format_bili_subtitles
from nolan_cli.media import video_pipeline as pipeline
from nolan_cli.media.video_pipeline import parse_srt_to_transcript


class FetcherTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "nolan"
        self.root.mkdir()
        env = mock.patch.dict(os.environ, {"NOLAN_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_extract_share_texts_and_urls(self):
        cases = [
            ("7.46 复制打开抖音，看看 https://v.douyin.com/demo123/ 11/30", "douyin", "https://v.douyin.com/demo123/"),
            ("https://www.douyin.com/video/123456", "douyin", "https://www.douyin.com/video/123456"),
            ("发现一篇AI工作流笔记 http://xhslink.com/a/abc123456 复制打开小红书", "xiaohongshu", "http://xhslink.com/a/abc123456"),
            ("BV1xx411c7mD", "bilibili", "https://www.bilibili.com/video/BV1xx411c7mD"),
            ("https://b23.tv/abcXYZ", "bilibili", "https://b23.tv/abcXYZ"),
            ("https://youtu.be/example0001", "youtube", "https://youtu.be/example0001"),
            ("https://mp.weixin.qq.com/s/abcdef123456", "wechat", "https://mp.weixin.qq.com/s/abcdef123456"),
            ("https://example.com/post/1", "web", "https://example.com/post/1"),
        ]
        for raw, expected_platform, expected_url in cases:
            url, platform = extract_url_and_platform(raw)
            self.assertEqual(platform, expected_platform, raw)
            self.assertEqual(url, expected_url, raw)

    def test_extract_invalid_inputs_raise_value_error(self):
        for bad in ["", "   ", "plain text with no url"]:
            with self.assertRaises(ValueError):
                extract_url_and_platform(bad)

    def test_bili_subtitle_and_comment_formatting(self):
        sub_txt = _format_bili_subtitles(
            {"data": {"items": [{"from": 0, "content": "开头"}, {"from": 65.4, "content": "正文"}]}}
        )
        self.assertEqual(sub_txt, "[00:00] 开头\n[01:05] 正文")

        cmts = _format_bili_comments(
            {
                "data": {
                    "pinned": [{"rpid": 1, "user": {"name": "Author"}, "like": 10, "content": "Pinned"}],
                    "items": [
                        {"rpid": 1, "user": {"name": "Author"}, "like": 10, "content": "Pinned"},
                        {"rpid": 2, "user": {"name": "Viewer"}, "like": 99, "content": "Insight"},
                    ],
                }
            }
        )
        self.assertEqual(len(cmts), 2)
        self.assertIn("**Author**（赞 10）：Pinned", cmts[0])

    def test_srt_cleaning_dedupes_consecutive_lines(self):
        with tempfile.TemporaryDirectory(dir=self.root) as td:
            p = Path(td) / "demo.srt"
            p.write_text(
                "1\n00:00:01,000 --> 00:00:03,000\n<b>Hello</b> world\n\n"
                "2\n00:00:03,000 --> 00:00:05,000\nHello world\n\n"
                "3\n00:01:02,000 --> 00:01:05,000\nNext line\n",
                encoding="utf-8",
            )
            self.assertEqual(parse_srt_to_transcript(p), "[00:01] Hello world\n[01:02] Next line")

    @mock.patch("shutil.which", return_value="yt-dlp")
    @mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, '{"entries":[]}'))
    def test_all_ytdlp_calls_ignore_config(self, run, which):
        searchers.search_youtube("test")
        youtube._try_fast_youtube_subs("url", self.root)
        pipeline._download_with_ytdlp("url", self.root)
        self.assertEqual(run.call_count, 3)
        for call in run.call_args_list:
            self.assertEqual(call.args[0][:2], ["yt-dlp", "--ignore-config"])

    @mock.patch("shutil.which", return_value="bili")
    def test_search_bili_list_and_dict(self, which):
        row = {"bvid": "BVdemo", "author": {"name": "作者"}}
        for payload in ([row], {"videos": [row]}, {"items": [row]}, {"results": [row]}):
            proc = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "data": payload}))
            with mock.patch("subprocess.run", return_value=proc):
                item = searchers.search_bilibili("demo")["items"][0]
                self.assertEqual(item["author"], "作者")
                self.assertEqual(item["url"], "https://www.bilibili.com/video/BVdemo")

    def test_public_bili_parallel_details_and_skip_subtitle(self):
        for frames in (True, False):
            sync = threading.Barrier(2 if frames else 3, timeout=5)

            def get(url, params=None, barrier=sync):
                if url.endswith("/view"):
                    data = {"title": "标题", "aid": 1, "cid": 2, "owner": {"mid": 3}}
                elif url.endswith(".json"):
                    return mock.Mock(json=lambda: {"body": [{"content": "台词"}]})
                else:
                    barrier.wait()
                    if url.endswith("/reply"):
                        self.assertEqual(params["sort"], 2)
                        row = {"rpid": 1, "member": {"uname": "某人"}, "content": {"message": "置顶"}}
                        data = {"upper": {"top": row}, "replies": [row]}
                    elif url.endswith("/get"):
                        self.assertEqual(params["up_mid"], 3)
                        data = {"model_result": {"summary": "总结"}}
                    else:
                        self.assertEqual(params["cid"], 2)
                        data = {"subtitle": {"subtitles": [{"subtitle_url": "//aisubtitle.hdslb.com/sub.json"}]}}
                return mock.Mock(json=lambda: {"code": 0, "data": data})

            with mock.patch("httpx.Client") as client, mock.patch.object(bilibili, "_run_bili_json") as cli:
                client.return_value.__enter__.return_value.get.side_effect = get
                result = bilibili.fetch_details("BV1xx411c7mD", frames)
                self.assertTrue(client.call_args.kwargs["http2"])
                cli.assert_not_called()
                self.assertEqual(result["transcript"], "" if frames else "[00:00] 台词")
                self.assertEqual(result["summary"]["summary"], "总结")
                self.assertEqual(result["comments"], ["- **某人**（赞 0）：置顶"])

    def test_bili_only_falls_back_for_missing_item(self):
        def public(client, kind, bvid, info):
            if kind == "subtitle":
                raise httpx.ReadTimeout("timeout")
            return {"title": "标题"} if kind == "info" else {}

        with mock.patch.object(bilibili, "_public_details", side_effect=public), \
             mock.patch.object(bilibili, "_run_bili_json", return_value={"data": {"items": [{"content": "字幕"}]}}) as cli:
            result = bilibili.fetch_details("BV1xx411c7mD", False)
        self.assertEqual(result["transcript"], "[00:00] 字幕")
        cli.assert_called_once_with(["video", "subtitle", "BV1xx411c7mD"])

    def test_bili_null_replies_only_fall_back_when_comments_exist(self):
        with mock.patch.object(bilibili, "_public_data") as api:
            api.return_value = {"page": {"count": 4}, "replies": None}
            self.assertIsNone(bilibili._public_details(mock.Mock(), "comments", "BV1xx411c7mD", {"aid": 1}))
            api.return_value = {"page": {"count": 0}, "replies": None}
            self.assertEqual(bilibili._public_details(mock.Mock(), "comments", "BV1xx411c7mD", {"aid": 1}), {"items": []})

    def test_short_links_only(self):
        with mock.patch.object(fetchers, "_resolve_redirect", side_effect=lambda url: url) as redirect, \
             mock.patch.object(bilibili, "fetch_details", return_value={"transcript": "字幕"}):
            fetchers.fetch_item("https://b23.tv/demo")
            fetchers.fetch_item("https://www.b23.tv/demo")
            fetchers.fetch_item("https://b23.tv.example.org/demo")
            fetchers.fetch_item("BV1xx411c7mD")
            self.assertEqual(redirect.call_args_list, [mock.call("https://b23.tv/demo"), mock.call("https://www.b23.tv/demo")])
        with mock.patch.object(xiaohongshu, "_resolve_redirect") as redirect, \
             mock.patch.object(xiaohongshu, "open_isolated_tab", side_effect=BrowserIsolationError), \
             self.assertRaises(BrowserIsolationError):
            fetchers.fetch_item("https://www.xiaohongshu.com/explore/demo")
        redirect.assert_not_called()

    @mock.patch.object(fetchers, "_resolve_redirect", side_effect=lambda url: url)
    def test_metadata_only_and_failure(self, redirect):
        with mock.patch.object(fetchers, "process_video_url", side_effect=RuntimeError("failed")), \
             mock.patch.object(bilibili, "fetch_details", side_effect=[{"info": {"title": "demo"}}, {}]):
            result = fetchers.fetch_item("BV1xx411c7mD")
            self.assertEqual(result["mode"], "bili_metadata_only")
            self.assertTrue(result["video_warning"])
            failed = fetchers.fetch_item("BV1xx411c7mD")
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["status"], "fetch_failed")
            self.assertEqual(len(load_fetched_index()), 1)

    def test_concurrent_fetch_moves_summary_and_never_reuses_artifacts(self):
        sync = threading.Barrier(2, timeout=5)

        def process(url, platform, out_dir, whisper_model):
            which = sync.wait()
            files = {}
            if which:
                for name in ("video.mp4", "transcript.txt", "frames/frame_001.jpg", "frames/grid_01.jpg", "images/img.jpg"):
                    path = out_dir / name
                    path.parent.mkdir(exist_ok=True)
                    path.write_text("旧内容")
                    files[name] = str(path)
                summary = dict(title="same", video_path=files["video.mp4"], transcript_path=files["transcript.txt"],
                               frames=[files["frames/frame_001.jpg"]], grids=[files["frames/grid_01.jpg"]])
                (out_dir / "summary.json").write_text(json.dumps(summary))
                return summary
            return {"title": "same"}

        with mock.patch.object(fetchers, "process_video_url", side_effect=process), ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: fetchers.fetch_item("https://youtu.be/demo", with_frames=True), range(2)))
        empty, full = sorted(results, key=lambda r: r["frames_count"])
        self.assertNotEqual(empty["dir"], full["dir"])
        self.assertFalse(empty["transcript_path"] or empty["images"] or empty["grids"])
        self.assertNotIn("旧内容", Path(empty["note_path"]).read_text())
        self.assertEqual(json.loads((Path(empty["dir"]) / "meta.json").read_text()), empty)
        summary = json.loads((Path(full["dir"]) / "summary.json").read_text())
        for name in [summary["video_path"], summary["transcript_path"], *summary["frames"], *summary["grids"]]:
            self.assertTrue(Path(name).is_file())
            self.assertTrue(Path(name).is_relative_to(full["dir"]))
        self.assertEqual(len(load_fetched_index()), 1)
        self.assertEqual(len(list((self.root / "inbox").iterdir())), 2)

    def test_shared_image_client_keeps_source_indices(self):
        sync = threading.Barrier(4, timeout=5)

        def get(url):
            sync.wait()
            return httpx.Response(404 if url == "2" else 200, content=url.encode(), headers={"content-type": "image/png"})

        with mock.patch("httpx.Client") as client:
            client.return_value.__enter__.return_value.get.side_effect = get
            paths = fetchers._download_images(["1", "2", "3", "4"], self.root, "ref")
            client.assert_called_once()
        self.assertEqual([Path(p).name for p in paths], ["img_01.png", "img_03.png", "img_04.png"])
        self.assertEqual([Path(p).read_text() for p in paths], ["1", "3", "4"])

    @mock.patch.object(fetchers, "_resolve_redirect", side_effect=lambda url: url)
    @mock.patch.object(fetchers, "process_video_url")
    def test_captcha_and_isolation_stop_douyin(self, process, redirect):
        with mock.patch.object(douyin, "open_isolated_tab", side_effect=BrowserIsolationError), self.assertRaises(BrowserIsolationError):
            fetchers.fetch_item("https://www.douyin.com/video/1")
        with mock.patch.object(douyin, "open_isolated_tab", return_value="new"), \
             mock.patch.object(douyin, "wait_for_eval", return_value={"ready": True, "blocked": True}), \
             mock.patch.object(douyin, "close_tab") as close:
            result = fetchers.fetch_item("https://www.douyin.com/video/1")
            self.assertEqual((result["status"], result["page_id"]), ("login_required", "new"))
            close.assert_not_called()
        process.assert_not_called()
        redirect.assert_not_called()
        self.assertEqual(list((self.root / "inbox").iterdir()), [])

    def test_xhs_404(self):
        with mock.patch.object(xiaohongshu, "_resolve_redirect", side_effect=lambda url: url), \
             mock.patch.object(xiaohongshu, "open_isolated_tab", return_value="new"), \
             mock.patch.object(xiaohongshu, "close_tab") as close, \
             mock.patch.object(xiaohongshu, "wait_for_eval", return_value={"blocked": True}):
            result = fetchers.fetch_item("https://xhslink.com/demo")
            self.assertEqual(result["status"], "blocked_or_not_found")
            close.assert_called_once_with("new")
        self.assertEqual(load_fetched_index(), [])

    def test_nested_wechat_and_web(self):
        for url in ("https://mp.weixin.qq.com/s/demo", "https://example.org/post"):
            with mock.patch("httpx.Client") as client:
                resp = client.return_value.__enter__.return_value.get.return_value
                resp.url = url
                resp.text = '<body><article id="js_content"><section>开头<section>一</section><p>二</p>结尾</section></article></body>'
                result = fetchers.fetch_item(url)
                self.assertEqual(result["paragraphs_count"], 4)
                self.assertIn("开头\n\n一\n\n二\n\n结尾", Path(result["note_path"]).read_text())

    def test_stream_and_single_pass_asr(self):
        with mock.patch("httpx.stream") as stream:
            response = stream.return_value.__enter__.return_value
            response.iter_bytes.return_value = iter([b"a", b"b"])
            path = pipeline._stream_video("url", self.root)
            self.assertEqual(path.read_bytes(), b"ab")
        def run(cmd, cwd, **kwargs):
            self.assertEqual(cmd.count("-i"), 1)
            self.assertIn("tile=3x2", cmd[cmd.index("-filter_complex") + 1])
            self.assertIn("split", cmd[cmd.index("-filter_complex") + 1])
            self.assertIn("32k", cmd)
            for name in ("frame_001.jpg", "grid_01.jpg", "audio.wav", "audio.mp3"):
                (cwd / name).write_bytes(bytes(2000))
            return subprocess.CompletedProcess(cmd, 0)

        streams = {"has_audio": True, "has_video": True, "duration": 1}
        with mock.patch.dict(os.environ, {"SILICONFLOW_API_KEY": "test"}), \
             mock.patch.object(pipeline, "_download_with_ytdlp", return_value=(path, None, "标题")), \
             mock.patch.object(pipeline, "probe_media_streams", return_value=streams), \
             mock.patch("shutil.which", return_value="ffmpeg"), mock.patch("subprocess.run", side_effect=run) as ffmpeg, \
             mock.patch.object(pipeline, "_transcribe_siliconflow", side_effect=httpx.ReadTimeout("timeout")) as cloud, \
             mock.patch.object(pipeline, "_transcribe_faster_whisper", return_value="口播") as offline:
            result = pipeline.process_video_url("url", "youtube", self.root)
        ffmpeg.assert_called_once()
        self.assertEqual(cloud.call_args.args[0].suffix, ".mp3")
        self.assertEqual(offline.call_args.args[0].suffix, ".wav")
        self.assertEqual(len(result["frames"]), 1)
        self.assertEqual(len(result["grids"]), 1)
        self.assertEqual(Path(result["transcript_path"]).read_text(), "口播\n")

    def test_existing_subtitles_skip_audio(self):
        media = self.root / "video.mp4"
        media.touch()
        sub = self.root / "video.srt"
        sub.write_text("1\n00:00:01,000 --> 00:00:05,000\n内容")
        streams = {"has_audio": True, "has_video": True, "duration": 5}
        with mock.patch.object(pipeline, "_download_with_ytdlp", return_value=(media, sub, "标题")), \
             mock.patch.object(pipeline, "probe_media_streams", return_value=streams), \
             mock.patch.object(pipeline, "_extract_media", return_value=([], [], None, None)) as extract:
            result = pipeline.process_video_url("url", "youtube", self.root)
        self.assertFalse(extract.call_args.kwargs["audio"])
        self.assertEqual(result["transcript_source"], "subtitle (video.srt)")
