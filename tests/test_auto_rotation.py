"""Unit tests for Auto Rotation Global core (stdlib only; no device required)."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import autorotate_core as core
import autorotate_web as web


class TestParsing(unittest.TestCase):
    def test_parse_wm_and_cur_size(self):
        out = "Physical size: 900x1600\nOverride size: 1080x1920\n cur=1920x1080 app=1920x1080\n"
        self.assertEqual(core.parse_wm_size(out), ((900, 1600), (1080, 1920)))
        self.assertEqual(core.parse_cur_size(out), (1920, 1080))
        self.assertTrue(core.is_landscape_mode((1920, 1080), False))
        self.assertFalse(core.is_landscape_mode((900, 1600), False))

    def test_foreground_package(self):
        out = "  mCurrentFocus=Window{6d53e13 u0 com.example.game/com.unity3d.player.UnityPlayerGameActivity}\n"
        self.assertEqual(core.parse_foreground_package(out), "com.example.game")
        self.assertIsNone(core.parse_foreground_package(""))

    def test_user_app(self):
        self.assertTrue(core.is_user_app("com.poseidongame.uma.erolabs"))
        self.assertFalse(core.is_user_app("app.lawnchair"))
        self.assertFalse(core.is_user_app(None))


class TestCommands(unittest.TestCase):
    def test_landscape_1080p(self):
        cmds = core.build_landscape_commands("com.example.game")
        self.assertIn("wm size 1080x1920", cmds)
        self.assertIn("wm density 320", cmds)
        self.assertIn("wm user-rotation lock 1", cmds)
        self.assertIn("am force-stop com.example.game", cmds)

    def test_upscale_presets(self):
        self.assertEqual(core.RESOLUTION_PRESETS["1440p"]["landscape"], (2560, 1440))
        self.assertEqual(core.RESOLUTION_PRESETS["2160p"]["landscape"], (3840, 2160))
        cmds2k = core.build_landscape_commands("com.example.game", resolution="1440p")
        self.assertIn("wm size 1440x2560", cmds2k)
        self.assertIn("wm density 427", cmds2k)
        cmds4k = core.build_landscape_commands("com.example.game", resolution="2160p")
        self.assertIn("wm size 2160x3840", cmds4k)
        self.assertIn("wm density 640", cmds4k)

    def test_portrait_commands(self):
        reset = core.build_portrait_commands(["com.example.game"])
        self.assertIn("wm size reset", reset)
        self.assertIn("wm density reset", reset)
        self.assertIn("wm user-rotation lock 0", reset)
        self.assertIn("am compat reset FORCE_NON_RESIZE_APP com.example.game", reset)


class TestAssets(unittest.TestCase):
    def test_hook_script_is_main_thread_start_hook(self):
        js = (ROOT / "src" / "unity_widescreen.js").read_text(encoding="utf-8")
        self.assertIn("SafeAreaProvider", js)
        self.assertIn("widestResolution", js)
        self.assertIn("installStartHook", js)
        self.assertIn("mainThreadHook", js)

    def test_dashboard_ui_has_resolution_selector(self):
        html = (ROOT / "src" / "autorotate_ui.html").read_text(encoding="utf-8")
        self.assertIn("resSel", html)
        self.assertIn("/api/landscape", html)

    def test_browser_url_never_uses_bind_all_address(self):
        self.assertEqual(web.browser_url("0.0.0.0", 8765), "http://127.0.0.1:8765/")
        self.assertEqual(web.browser_url("::", 8765), "http://127.0.0.1:8765/")
        self.assertEqual(web.browser_url("127.0.0.1", 8765), "http://127.0.0.1:8765/")
        self.assertEqual(web.browser_url("192.168.1.10", 9000), "http://192.168.1.10:9000/")

    def test_mobile_sources_present(self):
        self.assertTrue((ROOT / "mobile" / "android" / "AndroidManifest.xml").exists())
        self.assertTrue((ROOT / "mobile" / "ios" / "objc" / "main.m").exists())


if __name__ == "__main__":
    unittest.main()