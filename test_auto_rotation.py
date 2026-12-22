import unittest

import numpy as np

import auto_rotation as ar


class TestAutoRotation(unittest.TestCase):
    def test_parse_wm_and_cur_size(self):
        out = "Physical size: 900x1600\n cur=1920x1080 app=1920x1080\n"
        self.assertEqual(ar.parse_wm_size(out), ((900, 1600), None))
        self.assertEqual(ar.parse_cur_size(out), (1920, 1080))
        self.assertTrue(ar.is_landscape_mode((1920, 1080), False))
        self.assertFalse(ar.is_landscape_mode((900, 1600), False))

    def test_parse_foreground_package(self):
        out = "  mCurrentFocus=Window{6d53e13 u0 com.example.game/com.unity3d.player.UnityPlayerGameActivity}\n"
        self.assertEqual(ar.parse_foreground_package(out), "com.example.game")
        self.assertIsNone(ar.parse_foreground_package(""))

    def test_detect_black_bars(self):
        frame = np.zeros((200, 400, 3), dtype=np.uint8)
        frame[:, 100:300, :] = 180
        lb, rb = ar.detect_black_bars(frame)
        self.assertEqual(lb, 100)
        self.assertEqual(rb, 100)

        full = np.full((200, 400, 3), 120, dtype=np.uint8)
        self.assertEqual(ar.detect_black_bars(full), (0, 0))

    def test_make_side_blur_shape(self):
        edge = np.full((180, 60, 3), 150, dtype=np.uint8)
        out = ar.make_side_blur(edge, 120, 360)
        self.assertEqual(out.shape, (360, 120, 3))

    def test_mode_b_and_portrait_commands(self):
        cmds = ar.build_safe_landscape_commands("com.example.game")
        self.assertIn("wm size 1080x1920", cmds)
        self.assertIn("wm density 320", cmds)
        self.assertIn("wm user-rotation lock 1", cmds)
        self.assertIn("am force-stop com.example.game", cmds)

        reset = ar.build_portrait_commands(["com.example.game"])
        self.assertIn("wm size reset", reset)
        self.assertIn("wm density reset", reset)
        self.assertIn("wm user-rotation lock 0", reset)
        self.assertIn("am compat reset FORCE_NON_RESIZE_APP com.example.game", reset)

    def test_mode_c_ready_uses_adb_uid_zero_not_su(self):
        rotator = ar.AndroidRotator()
        rotator.serial = "fake-serial"
        calls = []

        def fake_shell(cmd, timeout=8.0):
            calls.append(cmd)
            if cmd.strip() == "id -u":
                return 0, "0\n"
            if cmd.startswith("ls /data/local/tmp/frida-server"):
                return 0, "/data/local/tmp/frida-server\n"
            if cmd.strip() == "pidof frida-server":
                return 0, "123\n"
            return 1, ""

        rotator.shell = fake_shell
        ok, msg = rotator.check_mode_c_ready()
        self.assertTrue(ok, msg)
        self.assertIn("id -u", calls)
        self.assertNotIn("which su", calls)


if __name__ == "__main__":
    unittest.main()
