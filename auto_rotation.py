"""Auto Rotation: 1-click portrait <-> landscape with Mode B (Safe Ambient Fill) & Mode C (Unity Hook check)."""

from __future__ import annotations

import argparse
import ctypes
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import ttk

try:
    import cv2
    import numpy as np
    from PIL import Image, ImageGrab, ImageTk
except ImportError:
    cv2 = None
    np = None
    Image = None
    ImageGrab = None
    ImageTk = None

try:
    import win32con
    import win32gui
except ImportError:
    win32con = None
    win32gui = None

DEFAULT_ADB = r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe"
DEFAULT_MUMU_MANAGER = r"C:\Program Files\Netease\MuMuPlayer\nx_main\MuMuManager.exe"
BASE_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
HOOK_SCRIPT_PATH = BASE_DIR / "unity_widescreen.js"

SYSTEM_PREFIXES = ("com.android.", "android", "com.google.android.", "com.mumu.", "app.lawnchair", "com.netease.")
COMPAT_CHANGES = ("FORCE_NON_RESIZE_APP", "OVERRIDE_MIN_ASPECT_RATIO", "OVERRIDE_MIN_ASPECT_RATIO_LARGE")
FRIDA_SERVER_DEVICE_PATH = "/data/local/tmp/frida-server"

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass


def parse_wm_size(output: str) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
    phys = over = None
    for line in output.splitlines():
        m_phys = re.search(r"Physical size:\s*(\d+)x(\d+)", line)
        if m_phys:
            phys = (int(m_phys.group(1)), int(m_phys.group(2)))
        m_over = re.search(r"Override size:\s*(\d+)x(\d+)", line)
        if m_over:
            over = (int(m_over.group(1)), int(m_over.group(2)))
    return phys, over


def parse_cur_size(output: str) -> tuple[int, int] | None:
    m = re.search(r"\bcur=(\d+)x(\d+)", output)
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse_foreground_package(output: str) -> str | None:
    for pattern in (
        r"mCurrentFocus=Window\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
        r"mFocusedApp=ActivityRecord\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
        r"topResumedActivity=ActivityRecord\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
    ):
        m = re.search(pattern, output)
        if m:
            return m.group(1)
    return None


def is_user_app(package: str | None) -> bool:
    return bool(package) and not package.startswith(SYSTEM_PREFIXES)


def is_landscape_mode(cur_size: tuple[int, int] | None, ignore_orient: bool) -> bool:
    if cur_size:
        return cur_size[0] > cur_size[1]
    return ignore_orient


def detect_black_bars(frame_rgb: "np.ndarray", threshold: int = 16, min_bar_px: int = 24) -> tuple[int, int]:
    """Detect (left_bar_width, right_bar_width) of near-black pillarboxes in an RGB frame."""
    if frame_rgb is None or frame_rgb.size == 0 or frame_rgb.ndim != 3:
        return (0, 0)
    h, w = frame_rgb.shape[:2]
    if w < 100 or h < 60:
        return (0, 0)
    # Sample inner vertical band to ignore MuMu's top window tab bar.
    y0 = int(h * 0.14)
    y1 = int(h * 0.94)
    col_means = frame_rgb[y0:y1, :, :].mean(axis=(0, 2))
    active = np.where(col_means > threshold)[0]
    if active.size == 0:
        return (0, 0)
    left = int(active[0])
    right = int(w - 1 - active[-1])
    if left < min_bar_px and right < min_bar_px:
        return (0, 0)
    return (left if left >= min_bar_px else 0, right if right >= min_bar_px else 0)


def make_side_blur(edge_rgb: "np.ndarray", out_w: int, out_h: int, blur: int = 41, dim: float = 0.25) -> "np.ndarray":
    out_w = max(8, int(out_w))
    out_h = max(8, int(out_h))
    if edge_rgb is None or edge_rgb.size == 0:
        return np.full((out_h, out_w, 3), 24, dtype=np.uint8)
    small = cv2.resize(edge_rgb, (64, 180), interpolation=cv2.INTER_AREA)
    k = max(3, int(blur) | 1)
    blurred = cv2.GaussianBlur(small, (k, k), 0)
    dimmed = cv2.convertScaleAbs(blurred, alpha=max(0.1, min(1.0, 1.0 - dim)), beta=0)
    return cv2.resize(dimmed, (out_w, out_h), interpolation=cv2.INTER_LINEAR)


def build_safe_landscape_commands(package: str | None = None, cold_relaunch: bool = True) -> list[str]:
    """Mode B: Crisp 1920x1080 @ 320dpi landscape cold launch (no forced stretch, no Android letterbox)."""
    cmds = [
        "wm reset-letterbox-style",
        "wm set-ignore-orientation-request true",
        "wm size 1080x1920",
        "wm density 320",
        "wm user-rotation lock 1",
        "wm fixed-to-user-rotation enabled",
    ]
    if is_user_app(package):
        for change in COMPAT_CHANGES:
            cmds.append(f"am compat reset {change} {package}")
        if cold_relaunch:
            cmds.append(f"am force-stop {package}")
            cmds.append(f"monkey -p {package} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1")
    return cmds


def build_portrait_commands(packages: list[str] | None = None) -> list[str]:
    cmds = [
        "wm size reset",
        "wm density reset",
        "wm reset-letterbox-style",
        "wm set-ignore-orientation-request false",
        "wm fixed-to-user-rotation default",
        "wm user-rotation lock 0",
        "wm user-rotation free",
    ]
    seen: set[str] = set()
    for pkg in packages or []:
        if is_user_app(pkg) and pkg not in seen:
            seen.add(pkg)
            for change in COMPAT_CHANGES:
                cmds.append(f"am compat reset {change} {pkg}")
    return cmds


def _run_cmd(args: list[str], timeout: float = 8.0) -> tuple[int, str]:
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        proc = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return -1, str(exc)


class AndroidRotator:
    def __init__(self, adb_path: str = DEFAULT_ADB, mumu_manager_path: str = DEFAULT_MUMU_MANAGER):
        self.adb_path = adb_path if os.path.exists(adb_path) else (shutil.which("adb") or adb_path)
        self.mumu_manager_path = mumu_manager_path
        self.serial: str | None = None
        self.android_version: str = ""
        self.render_hwnd: int | None = None
        self.main_hwnd: int | None = None
        # Mode C (Frida) state: the session must stay alive while the game runs,
        # because new SafeAreaProvider instances are created for every new screen.
        self.hook_session = None
        self.hook_script = None
        self.hook_pid: int | None = None
        self.hook_events: list[dict] = []
        self.hook_patched: int = 0

    def connect(self) -> bool:
        if os.path.exists(self.mumu_manager_path):
            rc, out = _run_cmd([self.mumu_manager_path, "info", "-v", "all"])
            if rc == 0:
                try:
                    data = json.loads(out)
                    items = list(data.values()) if isinstance(data, dict) else []
                    chosen = next((i for i in items if i.get("is_android_started")), items[0] if items else None)
                    if chosen and chosen.get("adb_port"):
                        self.serial = f"{chosen.get('adb_host_ip', '127.0.0.1')}:{chosen['adb_port']}"
                        self.android_version = str(chosen.get("android_version", ""))
                        if chosen.get("render_wnd"):
                            self.render_hwnd = int(chosen["render_wnd"], 16)
                        if chosen.get("main_wnd"):
                            self.main_hwnd = int(chosen["main_wnd"], 16)
                except (ValueError, TypeError):
                    pass

        if self.serial and os.path.exists(self.adb_path):
            _run_cmd([self.adb_path, "connect", self.serial])
            return True

        rc, out = _run_cmd([self.adb_path, "devices"])
        if rc == 0:
            for line in out.splitlines()[1:]:
                parts = line.split()
                if len(parts) >= 2 and parts[1] == "device":
                    self.serial = parts[0]
                    return True
        return False

    def shell(self, cmd: str, timeout: float = 8.0) -> tuple[int, str]:
        if not self.serial:
            return -1, "No device connected"
        return _run_cmd([self.adb_path, "-s", self.serial, "shell", cmd], timeout=timeout)

    def status(self) -> dict:
        if not self.serial and not self.connect():
            return {"ok": False, "error": "Chưa tìm thấy MuMuPlayer / Android ADB"}
        rc, out = self.shell(
            "wm size; wm get-ignore-orientation-request; "
            "dumpsys window displays | grep -m1 'cur='; "
            "dumpsys window | grep -E 'mCurrentFocus|mFocusedApp|topResumedActivity'"
        )
        if rc != 0:
            return {"ok": False, "error": out.strip() or "ADB offline"}
        phys, over = parse_wm_size(out)
        cur = parse_cur_size(out)
        ignore_orient = (
            "true" in out.lower().split("ignoreorientationrequest")[-1][:20]
            if "ignoreorientationrequest" in out.lower()
            else False
        )
        return {
            "ok": True,
            "serial": self.serial,
            "android_version": self.android_version,
            "physical_size": phys,
            "override_size": over,
            "current_size": cur or over or phys,
            "package": parse_foreground_package(out),
            "landscape": is_landscape_mode(cur, ignore_orient),
        }

    def check_mode_c_ready(self) -> tuple[bool, str]:
        """Honest readiness check for Mode C (Unity runtime hook via Frida)."""
        missing = []
        if not self.serial and not self.connect():
            return False, "Chưa kết nối ADB."
        if not self.ensure_root():
            missing.append("root (adb root -> uid 0)")
        if not self.frida_server_present():
            missing.append(f"frida-server trong {FRIDA_SERVER_DEVICE_PATH}")
        if not importlib.util.find_spec("frida"):
            missing.append("gói Python `frida`")
        if missing:
            return False, "Hướng C chưa sẵn sàng. Thiếu: " + ", ".join(missing) + "."
        return True, "Hướng C sẵn sàng."

    # ---------- Mode C: Frida / Unity 16:9 widescreen hook ----------

    def _root_ok(self) -> bool:
        rc, out = self.shell("id -u")
        return rc == 0 and any(line.strip() == "0" for line in out.splitlines())

    def ensure_root(self) -> bool:
        """MuMuPlayer usually has no `su` binary, but `adb root` yields uid 0 directly."""
        if self._root_ok():
            return True
        if not self.serial:
            return False
        _run_cmd([self.adb_path, "-s", self.serial, "root"], timeout=10)
        time.sleep(1.0)
        return self._root_ok()

    def frida_server_running(self) -> bool:
        rc, out = self.shell("pidof frida-server")
        return rc == 0 and bool(out.strip())

    def frida_server_present(self) -> bool:
        rc, out = self.shell(f"ls {FRIDA_SERVER_DEVICE_PATH} 2>/dev/null")
        return rc == 0 and "frida-server" in out

    def ensure_frida_server(self) -> bool:
        """Start frida-server on the device when it is not running yet."""
        if self.frida_server_running():
            return True
        if not self.frida_server_present():
            return False
        self.shell(
            f"chmod 755 {FRIDA_SERVER_DEVICE_PATH}; nohup {FRIDA_SERVER_DEVICE_PATH} >/dev/null 2>&1 &",
            timeout=8,
        )
        for _ in range(24):
            time.sleep(0.5)
            if self.frida_server_running():
                break
        _run_cmd([self.adb_path, "-s", self.serial, "forward", "tcp:27042", "tcp:27042"], timeout=5)
        return self.frida_server_running()

    def _frida_device(self):
        """Return the Frida device matching the connected MuMu adb serial."""
        import frida

        dm = frida.get_device_manager()
        for dev in dm.enumerate_devices():
            if dev.id == self.serial:
                return dev
        return dm.get_device(self.serial)

    def find_package_pid(self, package: str | None) -> int | None:
        if not package:
            return None
        rc, out = self.shell(f"pidof {package}")
        if rc != 0:
            return None
        for token in out.split():
            if token.isdigit():
                return int(token)
        return None

    def attach_widescreen(self, pid: int, ready_timeout: float = 60.0) -> tuple[bool, str]:
        """Attach to the arm64-under-houdini Unity process and start the 16:9 watcher."""
        if not HOOK_SCRIPT_PATH.exists():
            return False, f"Thiếu file hook: {HOOK_SCRIPT_PATH}"
        try:
            dev = self._frida_device()
        except Exception as exc:
            return False, f"Không mở được thiết bị Frida: {exc}"
        self.hook_events = []
        self.hook_patched = 0
        ready = threading.Event()
        last_err = ""
        try:
            sess = dev.attach(pid, realm="emulated")
        except Exception as exc:
            return False, f"Không attach được Frida (realm emulated): {exc}"
        script = sess.create_script(HOOK_SCRIPT_PATH.read_text(encoding="utf-8"))

        def on_message(message, data):
            if message.get("type") == "send":
                payload = message.get("payload") or {}
                self.hook_events.append(payload)
                if payload.get("event") == "ready":
                    ready.set()
                elif payload.get("event") == "patched":
                    self.hook_patched += 1
            elif message.get("type") == "error":
                self.hook_events.append({"event": "script-error", "description": message.get("description")})

        script.on("message", on_message)
        try:
            script.load()
        except Exception as exc:
            try:
                sess.detach()
            except Exception:
                pass
            return False, f"Không nạp được script hook: {exc}"
        if not ready.wait(ready_timeout):
            try:
                script.unload()
                sess.detach()
            except Exception:
                pass
            return False, "Hook chưa sẵn sàng: il2cpp/IceCone.UI chưa nạp xong hoặc script lỗi."
        self.hook_session, self.hook_script, self.hook_pid = sess, script, pid
        return True, "Đã gắn hook Unity 16:9 (SafeAreaProvider)."

    def detach_widescreen(self) -> None:
        if self.hook_script is not None:
            try:
                self.hook_script.unload()
            except Exception:
                pass
        if self.hook_session is not None:
            try:
                self.hook_session.detach()
            except Exception:
                pass
        self.hook_script = None
        self.hook_session = None
        self.hook_pid = None

    def to_landscape_mode_b(self, package: str | None = None) -> tuple[bool, str]:
        errors = []
        for cmd in build_safe_landscape_commands(package, cold_relaunch=False):
            rc, out = self.shell(cmd)
            if rc != 0:
                errors.append(f"{cmd}: {out.strip()}")
        if is_user_app(package):
            # Resolve real launcher activity so we don't rely on `monkey` leaving the user on Home.
            rc, out = self.shell(f"cmd package resolve-activity --brief {package}")
            comp = next((ln.strip() for ln in reversed(out.splitlines()) if "/" in ln), "")
            self.shell(f"am force-stop {package}")
            if comp:
                self.shell(f"am start -n {comp}")
            else:
                self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1")
            # Re-lock rotation after app launch because MuMu resets `user-rotation` to `free` on restart.
            self.shell("sleep 1.2; wm set-ignore-orientation-request true; wm fixed-to-user-rotation enabled; wm user-rotation lock 1")
        if errors:
            return False, errors[0]
        return True, "Hướng B đang bật: 1920x1080 sắc nét + nền mờ che 2 viền đen."

    def to_landscape_mode_c(self, package: str | None = None) -> tuple[bool, str]:
        ready, msg = self.check_mode_c_ready()
        if not ready:
            return False, msg
        if not is_user_app(package):
            return False, "Hãy mở game trước rồi bấm lại."
        if not HOOK_SCRIPT_PATH.exists():
            return False, f"Thiếu file hook: {HOOK_SCRIPT_PATH.name}"
        # Restart the game at a native 1920x1080 landscape surface (no hot-rotate stretching).
        self.detach_widescreen()
        ok, lmsg = self.to_landscape_mode_b(package)
        if not ok:
            return False, lmsg
        if not self.ensure_frida_server():
            return False, "Không khởi động được frida-server trên giả lập."
        pid = None
        for _ in range(30):
            pid = self.find_package_pid(package)
            if pid:
                break
            time.sleep(0.5)
        if not pid:
            return False, "Game chưa chạy lại sau khi chuyển ngang."
        # Unity (arm64 via libhoudini) needs time to load il2cpp before the emulated-realm agent is injected.
        time.sleep(20.0)
        ok, amsg = self.attach_widescreen(pid)
        if not ok:
            return False, amsg
        return True, "Hướng C đang bật: Unity vẽ full 16:9 sắc nét (đã hook SafeAreaProvider)."

    def to_portrait(self, package: str | None = None) -> tuple[bool, str]:
        self.detach_widescreen()
        errors = []
        for cmd in build_portrait_commands([package] if package else []):
            rc, out = self.shell(cmd)
            if rc != 0:
                errors.append(f"{cmd}: {out.strip()}")
        if errors:
            return False, errors[0]
        return True, "Đã quay về màn hình dọc mặc định."


class SideBarOverlay:
    """Click-through ambient blur strips covering ONLY left/right black pillarboxes."""

    def __init__(self, root: tk.Tk, rotator: AndroidRotator):
        self.root = root
        self.rotator = rotator
        self.running = False
        self.left_win: tk.Toplevel | None = None
        self.right_win: tk.Toplevel | None = None
        self.left_lbl: tk.Label | None = None
        self.right_lbl: tk.Label | None = None
        self._left_photo = None
        self._right_photo = None
        self._after_id: str | None = None

    @property
    def available(self) -> bool:
        return all(x is not None for x in (cv2, np, Image, ImageGrab, ImageTk, win32gui, win32con))

    def _make_strip(self) -> tuple[tk.Toplevel, tk.Label]:
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.configure(bg="#111116")
        lbl = tk.Label(win, bd=0, bg="#111116")
        lbl.pack(fill="both", expand=True)
        win.update_idletasks()
        if win32gui and win32con:
            hwnd = win32gui.GetParent(int(win.winfo_id())) or int(win.winfo_id())
            ex = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            win32gui.SetWindowLong(
                hwnd,
                win32con.GWL_EXSTYLE,
                ex | win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOOLWINDOW,
            )
        win.withdraw()
        return win, lbl

    def start(self) -> None:
        if self.running or not self.available:
            return
        self.left_win, self.left_lbl = self._make_strip()
        self.right_win, self.right_lbl = self._make_strip()
        self.running = True
        self._tick()

    def stop(self) -> None:
        self.running = False
        if self._after_id and self.root:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
        self._after_id = None
        for w in (self.left_win, self.right_win):
            if w is not None:
                try:
                    w.destroy()
                except Exception:
                    pass
        self.left_win = self.right_win = None
        self.left_lbl = self.right_lbl = None
        self._left_photo = self._right_photo = None

    def _tick(self) -> None:
        if not self.running or not self.left_win or not self.right_win:
            return
        hwnd = self.rotator.render_hwnd or self.rotator.main_hwnd
        fg = win32gui.GetForegroundWindow() if win32gui else 0
        mumu_focused = fg in (self.rotator.main_hwnd, self.rotator.render_hwnd)
        if hwnd and mumu_focused and win32gui.IsWindow(hwnd) and win32gui.IsWindowVisible(hwnd):
            try:
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                w, h = r - l, b - t
                if w > 120 and h > 80:
                    rgb = np.asarray(ImageGrab.grab(bbox=(l, t, r, b), all_screens=True).convert("RGB"))
                    lb, rb = detect_black_bars(rgb)
                    if lb > 0 and rb > 0:
                        left_edge = rgb[:, lb : min(w, lb + 80), :]
                        right_edge = rgb[:, max(0, w - rb - 80) : w - rb, :]
                        lf = make_side_blur(left_edge, lb, h)
                        rf = make_side_blur(right_edge, rb, h)
                        self._left_photo = ImageTk.PhotoImage(Image.fromarray(lf))
                        self._right_photo = ImageTk.PhotoImage(Image.fromarray(rf))
                        self.left_lbl.configure(image=self._left_photo)
                        self.right_lbl.configure(image=self._right_photo)
                        self.left_win.geometry(f"{lb}x{h}+{l}+{t}")
                        self.right_win.geometry(f"{rb}x{h}+{r - rb}+{t}")
                        self.left_win.deiconify()
                        self.right_win.deiconify()
                    else:
                        self.left_win.withdraw()
                        self.right_win.withdraw()
            except Exception:
                pass
        else:
            self.left_win.withdraw()
            self.right_win.withdraw()
        self._after_id = self.root.after(140, self._tick)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.rotator = AndroidRotator()
        self.overlay = SideBarOverlay(root, self.rotator)
        self.current_pkg: str | None = None
        self.last_game_pkg: str | None = None

        root.title("Auto Rotation")
        root.geometry("450x300")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        frame = ttk.Frame(root, padding=16)
        frame.pack(fill="both", expand=True)

        self.conn_var = tk.StringVar(value="Đang kết nối MuMuPlayer...")
        self.game_var = tk.StringVar(value="Game: -")
        self.mode_var = tk.StringVar(value="C")
        self.accept_risk_var = tk.BooleanVar(value=True)
        self.msg_var = tk.StringVar(value="")

        ttk.Label(frame, textvariable=self.conn_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")
        ttk.Label(frame, textvariable=self.game_var, foreground="#555555").pack(anchor="w", pady=(2, 10))

        mode_box = ttk.LabelFrame(frame, text="Chọn chế độ khi chuyển màn hình", padding=8)
        mode_box.pack(fill="x", pady=(0, 8))

        ttk.Radiobutton(
            mode_box,
            text="Hướng B — An toàn (1920x1080 nét + nền mờ che 2 viền đen)",
            variable=self.mode_var,
            value="B",
            command=self._sync_button_state,
        ).pack(anchor="w")
        ttk.Radiobutton(
            mode_box,
            text="Hướng C — Toàn màn hình 16:9 (hook Unity, đã kiểm chứng)",
            variable=self.mode_var,
            value="C",
            command=self._sync_button_state,
        ).pack(anchor="w", pady=(4, 0))

        self.risk_chk = ttk.Checkbutton(
            mode_box,
            text="Tôi chấp nhận rủi ro (cần root + frida-server; có thể ảnh hưởng acc)",
            variable=self.accept_risk_var,
            command=self._sync_button_state,
        )
        self.risk_chk.pack(anchor="w", padx=(20, 0), pady=(4, 0))

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")
        self.btn = tk.Button(
            btn_row,
            text="↻   Chuyển Sang Ngang",
            font=("Segoe UI", 11, "bold"),
            bg="#2563eb",
            fg="white",
            activebackground="#1d4ed8",
            activeforeground="white",
            relief="flat",
            cursor="hand2",
            pady=10,
            command=self.to_landscape,
        )
        self.btn.pack(side="left", fill="x", expand=True, padx=(0, 6))
        self.reset_btn = tk.Button(
            btn_row,
            text="↺  Về Dọc",
            font=("Segoe UI", 10, "bold"),
            bg="#0f766e",
            fg="white",
            activebackground="#115e59",
            activeforeground="white",
            relief="flat",
            cursor="hand2",
            pady=10,
            padx=12,
            command=self.to_portrait,
        )
        self.reset_btn.pack(side="right")

        ttk.Label(frame, textvariable=self.msg_var, foreground="#444444", font=("Segoe UI", 9), wraplength=415).pack(
            anchor="w", pady=(8, 0)
        )

        self.refresh()
        self._sync_button_state()

    def _sync_button_state(self) -> None:
        if self.mode_var.get() == "C":
            self.risk_chk.state(["!disabled"])
            allowed = self.accept_risk_var.get()
        else:
            self.risk_chk.state(["disabled"])
            allowed = True
        self.btn.configure(state="normal" if allowed else "disabled")
        if self.mode_var.get() == "C" and not self.accept_risk_var.get():
            self.msg_var.set("Tick 'Tôi chấp nhận rủi ro' để bật Hướng C.")

    def refresh(self) -> None:
        st = self.rotator.status()
        if not st["ok"]:
            self.conn_var.set("Chưa kết nối giả lập")
            self.game_var.set("Mở MuMuPlayer rồi bấm lại nút bên dưới")
            self.msg_var.set(st["error"])
            return

        ver = f"Android {st['android_version']}" if st["android_version"] else "Android"
        active_size = st["current_size"]
        size_txt = f"{active_size[0]}x{active_size[1]}" if active_size else "?"
        self.current_pkg = st["package"]
        if is_user_app(self.current_pkg):
            self.last_game_pkg = self.current_pkg
        mode_txt = "NGANG" if st["landscape"] else "DỌC"

        self.conn_var.set(f"{ver}  •  {mode_txt} ({size_txt})")
        shown_pkg = self.current_pkg if is_user_app(self.current_pkg) else (self.last_game_pkg or self.current_pkg or "-")
        self.game_var.set(f"Game: {shown_pkg}")
        self._sync_button_state()

    def _target_package(self) -> str | None:
        if not self.rotator.serial:
            self.rotator.connect()
        st = self.rotator.status()
        pkg = st.get("package") if st.get("ok") else self.current_pkg
        if is_user_app(pkg):
            self.last_game_pkg = pkg
            return pkg
        return self.last_game_pkg or pkg

    def to_landscape(self) -> None:
        pkg = self._target_package()
        if self.mode_var.get() == "C":
            if not self.accept_risk_var.get():
                self.msg_var.set("Cần tick chấp nhận rủi ro trước khi dùng Hướng C.")
                return
            self.overlay.stop()
            self.msg_var.set("Đang khởi động lại game và gắn hook Unity... (đợi ~30-60 giây)")
            self.root.update_idletasks()
            ok, msg = self.rotator.to_landscape_mode_c(pkg)
        else:
            ok, msg = self.rotator.to_landscape_mode_b(pkg)
            if ok:
                self.overlay.start()
        self.msg_var.set(msg)
        self.root.after(700 if ok else 100, self.refresh)

    def to_portrait(self) -> None:
        self.overlay.stop()
        pkg = self._target_package()
        ok, msg = self.rotator.to_portrait(pkg)
        self.msg_var.set(msg)
        self.root.after(700 if ok else 100, self.refresh)

    def _on_close(self) -> None:
        self.overlay.stop()
        self.rotator.detach_widescreen()
        self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Portrait <-> Landscape tool for MuMuPlayer / Android 12+")
    parser.add_argument("--landscape", action="store_true", help="Switch to Mode B landscape and exit")
    parser.add_argument("--landscape-c", action="store_true", help="Mode C: landscape + Unity 16:9 hook; keeps hook alive until game exits (Ctrl+C)")
    parser.add_argument("--portrait", action="store_true", help="Restore portrait and exit")
    parser.add_argument("--check", action="store_true", help="Print status and Mode C readiness")
    args = parser.parse_args(argv)

    if args.landscape or args.portrait or args.check or args.landscape_c:
        r = AndroidRotator()
        st = r.status()
        if args.check:
            ok_c, msg_c = r.check_mode_c_ready()
            print(json.dumps({"status": st, "mode_c_ready": ok_c, "mode_c_message": msg_c}, ensure_ascii=False, indent=2))
            return 0 if st["ok"] else 1
        pkg = st.get("package")
        if args.landscape_c:
            ok, msg = r.to_landscape_mode_c(pkg)
            print(msg, flush=True)
            if ok:
                print("Hook đang chạy. Giữ cửa sổ này mở (Ctrl+C để tắt).", flush=True)
                try:
                    while r.find_package_pid(pkg):
                        time.sleep(2.0)
                except KeyboardInterrupt:
                    pass
                finally:
                    r.detach_widescreen()
            return 0 if ok else 1
        ok, msg = r.to_landscape_mode_b(pkg) if args.landscape else r.to_portrait(pkg)
        print(msg)
        return 0 if ok else 1

    root = tk.Tk()
    App(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
