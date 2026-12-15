import io
import os
import re
import unittest
from unittest import mock

from nolan_cli.core.branding import render_banner, supports_color


class BrandingTests(unittest.TestCase):
    def test_color_keeps_art_columns(self):
        for mode in ("compact", "full"):
            plain = render_banner(mode, color=False)
            colored = render_banner(mode, color=True)
            self.assertIn("\033[38;5;", colored)
            self.assertEqual(re.sub(r"\033\[[0-9;]+m", "", colored), plain)
            self.assertRegex(plain, r"\A[ -~█▀▄▛▜▙▟▐▌\n]+\Z")
            self.assertIn("v0.2.0", plain)
            self.assertIn("Custom slate", render_banner(mode, subtitle="Custom slate"))
            rows = plain.splitlines()
            if mode == "compact":
                self.assertIn(len(rows), (4, 5))
                self.assertEqual(rows[1].index("nolan"), rows[2].index("Lights"))
            else:
                self.assertEqual(rows[0], rows[-1])
                self.assertLessEqual(max(map(len, rows)), 80)
                for row in rows[3:9]:
                    self.assertEqual(len(row), len(rows[0]))
                    self.assertEqual(row.index("██", 18), rows[2].index("NOLAN"))

    def test_color_detection(self):
        stream = io.StringIO()
        for tty, env, expected in (
            (True, {}, True), (False, {}, False),
            (True, {"TERM": "dumb"}, False),
            (False, {"FORCE_COLOR": "1"}, True),
            (True, {"FORCE_COLOR": "0"}, False),
            (True, {"NO_COLOR": "1", "FORCE_COLOR": "1"}, False),
        ):
            with self.subTest(env=env, tty=tty), mock.patch.dict(os.environ, env, clear=True):
                with mock.patch.object(stream, "isatty", return_value=tty):
                    self.assertIs(supports_color(stream), expected)
