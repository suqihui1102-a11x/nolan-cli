import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from studio_cli import stagers
from studio_cli.core import browser
from studio_cli.core.browser import BrowserIsolationError, extract_browser_page_id, parse_orca_eval_result
from studio_cli.core.config import save_config


class BrowserTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "studio"
        self.root.mkdir()
        env = mock.patch.dict(os.environ, {"CREATOR_STUDIO_HOME": str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def test_orca_browser_response_parsing(self):
        self.assertEqual(
            extract_browser_page_id({"browserPageId": "00000000-0000-0000-0000-000000000001"}),
            "00000000-0000-0000-0000-000000000001",
        )
        parsed = parse_orca_eval_result(
            {"result": '{"ready": true, "title": "demo"}', "origin": "https://example.com"}
        )
        self.assertIsInstance(parsed, dict)
        self.assertTrue(parsed["ready"])
        self.assertEqual(parsed["title"], "demo")

    def test_profile_cache_separates_workspaces_and_profiles(self):
        save_config({"profile_id": "a"})
        profiles = [{"id": "a", "scope": "isolated", "source": None}, {"id": "b", "scope": "default"}]
        with mock.patch.object(browser, "_run_orca", return_value={"profiles": profiles}) as run:
            browser.verify_isolated_profile()
            browser.verify_isolated_profile()
            self.assertEqual(run.call_count, 1)
            save_config({"profile_id": "b"})
            with self.assertRaises(BrowserIsolationError):
                browser.verify_isolated_profile()
            with mock.patch.dict(os.environ, {"CREATOR_STUDIO_HOME": str(self.root / "other")}):
                save_config({"profile_id": "a"})
                browser.verify_isolated_profile()
            self.assertEqual(run.call_count, 3)

    @mock.patch.object(browser, "verify_isolated_profile", return_value={"id": "iso"})
    def test_only_new_tab_in_verified_profile(self, profile):
        old = {"browserPageId": "old", "profileId": "iso"}
        new = {"browserPageId": "new", "profileId": "iso"}
        foreign = {"browserPageId": "foreign", "profileId": "default"}
        before = {"tabs": [old]}
        with mock.patch.object(browser, "_run_orca", side_effect=[before, {}, {"tabs": [new, old, foreign]}]):
            self.assertEqual(browser.open_isolated_tab("url"), "new")
        for replies in ([before, old], [before, foreign], [before, {}, {"tabs": [old, foreign]}],
                        [before, {}, {"tabs": [new, dict(new, browserPageId="other")]}],
                        [before, {}, {"tabs": [{"browserPageId": "unknown"}]}], [{}]):
            with mock.patch.object(browser, "_run_orca", side_effect=replies), self.assertRaises(BrowserIsolationError):
                browser.open_isolated_tab("url")

    def test_monotonic_budget_and_isolation_propagation(self):
        now = [0.0]

        def advance(delay):
            now[0] += delay

        with mock.patch.object(browser.time, "monotonic", side_effect=lambda: now[0]), \
             mock.patch.object(browser.time, "sleep", side_effect=advance) as sleep, \
             mock.patch.object(browser, "eval_on_tab", return_value=False) as evaluate:
            browser.wait_for_eval("id", "expr", bool, timeout_sec=3)
            self.assertEqual([c.args[0] for c in sleep.call_args_list[:4]], [0.3, 0.5, 0.8, 1.2])
            self.assertAlmostEqual(now[0], 3)
            self.assertAlmostEqual(evaluate.call_args.kwargs["timeout"], 0.2)
            evaluate.side_effect = BrowserIsolationError
            with self.assertRaises(BrowserIsolationError):
                browser.wait_for_eval("id", "expr", bool)

    def test_orca_upload_rejects_external_file(self):
        with mock.patch.object(browser, "_run_orca") as run, self.assertRaises(ValueError):
            browser.upload("id", "selector", [self.root.parent / "file"])
        run.assert_not_called()

    def test_snapshot_exact_button_only(self):
        unsafe = '\n'.join(['- button "发布" [ref=e1]', '- button "暂存离开并发布" [ref=e2]',
                            '- link "存草稿" [ref=e3]', '- button "发 布" [ref=e4]',
                            '- button "确定" [ref=e5]', '- button "暂存离开" [ref=e6] [disabled]'])
        with mock.patch.object(stagers, "snapshot", return_value=unsafe) as snapshot, \
             mock.patch.object(stagers, "click_ref") as click, \
             mock.patch.object(stagers, "eval_on_tab", return_value={"clicked": False}):
            self.assertFalse(stagers._click_exact_draft_button("page")["clicked"])
            click.assert_not_called()
            snapshot.return_value += '\n- button "暂存离开" [ref=e7]'
            self.assertTrue(stagers._click_exact_draft_button("page")["clicked"])
            click.assert_called_once_with("page", "e7")

    @unittest.skipUnless(shutil.which("node"), "需要 Node.js 离线执行 DOM 夹具")
    def test_actual_dom_guard_with_fake_dialogs(self):
        script = r"""
const cases = [
  ["确定", "", "", false], ["暂存离开", "", "发布", false],
  ["暂存离开发 布", "", "", false], ["存草稿", "", "", true],
  ["确定", "确认操作", "", false], ["确定", "确认发布草稿", "", false],
  ["确定", "放弃保存并离开", "", false], ["确定", "暂存草稿并离开", "", true],
  ["发布", "暂存草稿", "", false], ["确认", "离开编辑器", "发布", false]
];
const getComputedStyle = () => ({visibility:"visible",opacity:"1"});
for (const [text,context,aria,want] of cases) {
  let clicked = false;
  const button = {innerText:text,getClientRects:()=>[1],matches:()=>false,
      getAttribute:()=>aria,click:()=>{clicked=true}};
  const querySelectorAll = selector => {
    if (selector === 'button, [role="button"]') return [button];
    if (selector.includes('dialog')) return context ? [{innerText:context,getClientRects:()=>[1],querySelectorAll}] : [];
    throw Error(selector);
  };
  const document = {querySelectorAll};
  const result = context ? MODAL_JS : NORMAL_JS;
  if (clicked !== want || result.clicked !== want) throw Error(text + context);
}
"""
        with mock.patch.object(stagers, "snapshot", return_value=""), mock.patch.object(stagers, "eval_on_tab") as evaluate:
            stagers._click_exact_draft_button("page")
            script = script.replace("NORMAL_JS", evaluate.call_args.args[1])
            stagers._click_exact_draft_button("page", modal=True)
            script = script.replace("MODAL_JS", evaluate.call_args.args[1])
        subprocess.run(["node", "-e", script], check=True, timeout=10)


class DraftTests(unittest.TestCase):
    def setUp(self):
        for name, value in {
            "open_isolated_tab": "page", "upload": {"uploaded": 1}, "fill": None, "_fill_contenteditable": True,
            "wait_for_eval": True, "eval_on_tab": None, "close_tab": None,
            "_click_exact_draft_button": {"clicked": True, "label": "暂存离开"},
        }.items():
            patch = mock.patch.object(stagers, name, return_value=value)
            setattr(self, name, patch.start())
            self.addCleanup(patch.stop)

    def stage(self, xhs=False, save=True, keep=False):
        origin = "https://creator.xiaohongshu.com" if xhs else "https://creator.douyin.com"
        self.eval_on_tab.return_value = {"url": origin + "/editor", "modal": False, "saved": False}
        if xhs:
            return stagers.stage_xiaohongshu([Path("img")], "标题", "正文", save, keep)
        return stagers.stage_douyin(Path("video"), "标题", "正文", save, keep)

    def test_body_and_upload_failure_never_click(self):
        for xhs in (False, True):
            for waits, body in (([False], True), ([True, False], True),
                                ([True, True], False), ([True, True, False], True)):
                self.wait_for_eval.side_effect = waits
                self._fill_contenteditable.return_value = body
                result = self.stage(xhs)
                self.assertEqual((result["ok"], result["page_id"]), (False, "page"))
        self.close_tab.assert_not_called()
        self._click_exact_draft_button.assert_not_called()

    def test_exception_keeps_tab_and_sanitizes(self):
        self.fill.side_effect = subprocess.TimeoutExpired(["orca", "正文"], 2)
        result = self.stage()
        self.assertFalse(result["ok"])
        self.assertEqual(result["page_id"], "page")
        self.assertNotIn("正文", json.dumps(result, ensure_ascii=False))
        self.close_tab.assert_not_called()

    def test_click_without_confirmation_is_failure(self):
        for state in (None, {"url": "https://creator.douyin.com/editor", "modal": False},
                      {"url": "https://creator.douyin.com/manage", "modal": False, "failed": True},
                      {"url": "https://creator.douyin.com/login", "modal": False},
                      {"url": "https://example.com/draft", "modal": False}):
            self.wait_for_eval.side_effect = [True, True, True, state]
            result = self.stage()
            self.assertFalse(result["ok"])
            self.assertTrue(result["draft_click"]["clicked"])
            self.assertNotEqual(result["mode"], "draft_saved")
            self.assertEqual(result["page_id"], "page")
        self.close_tab.assert_not_called()

    def test_preview_and_confirmed_draft(self):
        preview = self.stage(save=False)
        self.assertTrue(preview["ok"])
        self.assertEqual(preview["mode"], "preview_ready")
        self._click_exact_draft_button.assert_not_called()
        self.close_tab.assert_not_called()
        self.wait_for_eval.side_effect = [True, True, True, {"url": "https://creator.douyin.com/content/manage", "modal": False}]
        result = self.stage()
        self.assertEqual((result["ok"], result["mode"], result["page_id"]), (True, "draft_saved", None))
        self.close_tab.assert_called_once_with("page")

    def test_xhs_modal_requires_second_confirmation(self):
        state = dict(url="https://creator.xiaohongshu.com/editor", modal=False, saved=True)
        self.wait_for_eval.side_effect = [True, True, True, dict(state, modal=True, saved=False), state]
        result = self.stage(xhs=True, keep=True)
        self.assertEqual((result["ok"], result["mode"], result["page_id"]), (True, "draft_saved", "page"))
        self._click_exact_draft_button.assert_called_with("page", modal=True)
        self.close_tab.assert_not_called()

    @mock.patch("shutil.which", return_value="bili")
    @mock.patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, '{"ok":true,"data":{}}'))
    def test_bili_draft_or_dry_run_only(self, run, which):
        stagers.stage_bilibili_article("title", "body")
        self.assertEqual(run.call_args.args[0][:3], ["bili", "article", "draft"])
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"CREATOR_STUDIO_HOME": tmp}):
            stagers.stage_bilibili_video_dry_run(Path(tmp) / "demo.mp4", "title", [])
            self.assertEqual(run.call_args.args[0][:4], ["bili", "--dry-run", "upload", "video"])
            run.return_value.returncode = 1
            self.assertFalse(stagers.stage_bilibili_article("title", "body")["ok"])

    def test_bili_structured_error_redacts_content(self):
        error = {"code": "INVALID", "message": "正文", "hint": "--content 正文"}
        proc = subprocess.CompletedProcess([], 1, json.dumps({"ok": False, "error": error}))
        with mock.patch("shutil.which", return_value="bili"), mock.patch("subprocess.run", return_value=proc):
            result = stagers.stage_bilibili_article("title", "正文")
        self.assertEqual(result["error"]["code"], "INVALID")
        self.assertNotIn("正文", json.dumps(result, ensure_ascii=False))

    @unittest.skipUnless(shutil.which("node"), "需要 Node.js 离线执行 DOM 夹具")
    def test_actual_upload_check_rejects_unfinished_and_stale_editor(self):
        for xhs in (False, True):
            self.stage(xhs, save=False)
            expression = self.wait_for_eval.call_args.args[1]
            script = r"""
const editor = {innerText:'正文'};
const title = {value:'标题'};
const signal = {innerText:'上传中',getClientRects:()=>[1],closest:()=>null,contains:()=>false};
const preview = {complete:true,naturalWidth:500,getClientRects:()=>[1]};
const document = {
  querySelector: sel => sel.startsWith('input') ? title : editor,
  querySelectorAll: sel => sel.includes('preview') ? [preview] : [signal]
};
const ready = () => EXPR;
if (ready()) throw Error('busy');
signal.innerText = '上传完成';
if (!ready()) throw Error('ready');
editor.innerText = '';
if (ready()) throw Error('lost content');
editor.innerText = '正文';
signal.innerText = '上传失败';
if (ready()) throw Error('failed');
"""
            subprocess.run(["node", "-e", script.replace("EXPR", expression)], check=True, timeout=10)
