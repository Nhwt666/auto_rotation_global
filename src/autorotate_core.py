"""Auto Rotation v2 - cross-platform core (PC emulators / Android via ADB + Frida, iOS via Frida).

Works on Windows / macOS / Linux.  Android devices (including MuMu, LDPlayer, BlueStacks,
Nox, physical phones on USB or wireless ADB) are driven through ADB.  iOS devices are driven
through a jailbroken Frida server (USB or network); see IosController.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _data_file(name):
    cands = [BASE_DIR / name]
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).resolve().parent / name)
    for c in cands:
        if c.exists():
            return c
    return cands[0]


HOOK_SCRIPT_PATH = _data_file("unity_widescreen.js")
IOS_ROTATE_SCRIPT_PATH = _data_file("ios_rotate.js")
FRIDA_SERVER_DEVICE_PATH = "/data/local/tmp/frida-server"

SYSTEM_PREFIXES = (
    "com.android.",
    "android",
    "com.google.android.",
    "com.mumu.",
    "app.lawnchair",
    "com.netease.",
)
COMPAT_CHANGES = ("FORCE_NON_RESIZE_APP", "OVERRIDE_MIN_ASPECT_RATIO", "OVERRIDE_MIN_ASPECT_RATIO_LARGE")

# Render resolution presets.  "landscape" is (width, height) of the virtual display in landscape.
# wm size is given in the *portrait* orientation (then rotated 90 deg by user-rotation lock 1),
# density is scaled with the height so dp/layout stays equivalent to the verified 1080p setup.
RESOLUTION_PRESETS = {
    "1080p": {"label": "FHD — 1920×1080", "landscape": (1920, 1080), "density": 320},
    "1440p": {"label": "2K QHD — 2560×1440", "landscape": (2560, 1440), "density": 427},
    "2160p": {"label": "4K UHD — 3840×2160", "landscape": (3840, 2160), "density": 640},
}


def resolution_landscape(name):
    return RESOLUTION_PRESETS.get(name or "1080p", RESOLUTION_PRESETS["1080p"])["landscape"]


# --------------------------------------------------------------------------- helpers

def run_cmd(args, timeout=10.0):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    try:
        p = subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            encoding="utf-8",
            errors="replace",
            creationflags=flags,
        )
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError) as exc:
        return -1, str(exc)


def find_adb():
    """Locate an adb binary (PATH, $ADB, Android SDK, common emulators)."""
    env = os.environ.get("ADB")
    candidates = []
    if env:
        candidates.append(env)
    which = shutil.which("adb") or shutil.which("adb.exe")
    if which:
        candidates.append(which)
    candidates += [
        r"C:\Program Files\Netease\MuMuPlayer\nx_main\adb.exe",
        r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"C:\Program Files\BlueStacks_nxt\HD-Adb.exe",
        r"C:\Program Files\Nox\bin\adb.exe",
        r"C:\Program Files (x86)\Nox\bin\adb.exe",
        r"C:\LDPlayer\LDPlayer9\adb.exe",
        r"C:\Program Files\LDPlayer\LDPlayer9\adb.exe",
        r"C:\Android\platform-tools\adb.exe",
        os.path.expanduser("~/Library/Android/sdk/platform-tools/adb"),
        os.path.expanduser("~/Android/Sdk/platform-tools/adb"),
    ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    return which


def mumu_manager_path():
    for p in (
        r"C:\Program Files\Netease\MuMuPlayer\nx_main\MuMuManager.exe",
        r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\MuMuManager.exe",
    ):
        if os.path.exists(p):
            return p
    return None


def parse_wm_size(output):
    phys = over = None
    for line in output.splitlines():
        m = re.search(r"Physical size:\s*(\d+)x(\d+)", line)
        if m:
            phys = (int(m.group(1)), int(m.group(2)))
        m = re.search(r"Override size:\s*(\d+)x(\d+)", line)
        if m:
            over = (int(m.group(1)), int(m.group(2)))
    return phys, over


def parse_cur_size(output):
    m = re.search(r"\bcur=(\d+)x(\d+)", output)
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse_foreground_package(output):
    for pattern in (
        r"mCurrentFocus=Window\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
        r"mFocusedApp=ActivityRecord\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
        r"topResumedActivity=ActivityRecord\{[^}]*\s+u\d+\s+([A-Za-z0-9_.]+)/",
    ):
        m = re.search(pattern, output)
        if m:
            return m.group(1)
    return None


def is_user_app(package):
    return bool(package) and not package.startswith(SYSTEM_PREFIXES)


def is_landscape_mode(cur_size, ignore_orient):
    if cur_size:
        return cur_size[0] > cur_size[1]
    return bool(ignore_orient)


def build_landscape_commands(package=None, cold_relaunch=True, resolution="1080p"):
    """OS-level rotation (no engine patch): force a crisp landscape at the selected render resolution."""
    res = RESOLUTION_PRESETS.get(resolution or "1080p", RESOLUTION_PRESETS["1080p"])
    lw, lh = res["landscape"]
    cmds = [
        "wm reset-letterbox-style",
        "wm set-ignore-orientation-request true",
        f"wm size {lh}x{lw}",
        f"wm density {res['density']}",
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


def build_portrait_commands(packages=None):
    cmds = [
        "wm size reset",
        "wm density reset",
        "wm reset-letterbox-style",
        "wm set-ignore-orientation-request false",
        "wm fixed-to-user-rotation default",
        "wm user-rotation lock 0",
        "wm user-rotation free",
    ]
    seen = set()
    for pkg in packages or []:
        if is_user_app(pkg) and pkg not in seen:
            seen.add(pkg)
            for change in COMPAT_CHANGES:
                cmds.append(f"am compat reset {change} {pkg}")
    return cmds


# --------------------------------------------------------------------------- ADB host

class AdbDevice:
    def __init__(self, adb_path, serial):
        self.adb_path = adb_path
        self.serial = serial
        self.android_version = ""
        self.model = ""

    def run(self, *args, timeout=10.0):
        return run_cmd([self.adb_path, "-s", self.serial, *args], timeout=timeout)

    def shell(self, cmd, timeout=8.0):
        return self.run("shell", cmd, timeout=timeout)

    def describe(self):
        rc, out = self.shell("getprop ro.build.version.release; getprop ro.product.model")
        lines = [l.strip() for l in out.splitlines() if l.strip()]
        if len(lines) >= 1:
            self.android_version = lines[0]
        if len(lines) >= 2:
            self.model = lines[1]
        return self


class AdbHost:
    """Discovers adb and its devices (PC emulators + USB / wireless Android phones)."""

    def __init__(self, adb_path=None):
        self.adb_path = adb_path or find_adb() or "adb"

    def devices(self, probe=True):
        rc, out = run_cmd([self.adb_path, "devices", "-l"], timeout=8)
        result = []
        if rc != 0:
            return result
        for line in out.splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2 or parts[1] != "device":
                continue
            serial = parts[0]
            model = ""
            for token in parts[2:]:
                if token.startswith("model:"):
                    model = token.split(":", 1)[1]
            item = {"serial": serial, "model": model, "state": "device", "android": ""}
            if probe:
                d = AdbDevice(self.adb_path, serial)
                d.describe()
                item["android"] = d.android_version
                item["model"] = d.model or model
            result.append(item)
        return result

    def try_connect_mumu(self):
        """MuMuManager can report the adb port of a running MuMu instance."""
        mgr = mumu_manager_path()
        if not mgr:
            return False
        rc, out = run_cmd([mgr, "info", "-v", "all"], timeout=8)
        if rc != 0:
            return False
        try:
            data = json.loads(out)
        except ValueError:
            return False
        items = list(data.values()) if isinstance(data, dict) else []
        connected = False
        for it in items:
            if it.get("adb_port"):
                serial = f"{it.get('adb_host_ip', '127.0.0.1')}:{it['adb_port']}"
                rc2, _ = run_cmd([self.adb_path, "connect", serial], timeout=6)
                connected = connected or rc2 == 0
        return connected


# --------------------------------------------------------------------------- Android controller

class AndroidController:
    def __init__(self, host, serial):
        self.host = host
        self.device = AdbDevice(host.adb_path, serial)
        self.device.describe()
        self.hook_session = None
        self.hook_script = None
        self.hook_pid = None
        self.hook_events = []
        self.hook_patched = 0
        self.hook_realm = ""

    # ---- basics
    def shell(self, cmd, timeout=8.0):
        return self.device.shell(cmd, timeout)

    def status(self):
        rc, out = self.shell(
            "wm size; wm density; wm get-ignore-orientation-request; "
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
            "serial": self.device.serial,
            "model": self.device.model,
            "android_version": self.device.android_version,
            "physical_size": phys,
            "override_size": over,
            "current_size": cur or over or phys,
            "package": parse_foreground_package(out),
            "landscape": is_landscape_mode(cur, ignore_orient),
        }

    def _root_ok(self):
        rc, out = self.shell("id -u")
        return rc == 0 and any(line.strip() == "0" for line in out.splitlines())

    def ensure_root(self):
        if self._root_ok():
            return True
        run_cmd([self.device.adb_path, "-s", self.device.serial, "root"], timeout=10)
        time.sleep(1.0)
        return self._root_ok()

    def frida_present(self):
        rc, out = self.shell(f"ls {FRIDA_SERVER_DEVICE_PATH} 2>/dev/null")
        return rc == 0 and "frida-server" in out

    def frida_running(self):
        rc, out = self.shell("pidof frida-server")
        return rc == 0 and bool(out.strip())

    def ensure_frida_server(self):
        if self.frida_running():
            return True
        if not self.frida_present():
            return False
        self.shell(f"chmod 755 {FRIDA_SERVER_DEVICE_PATH}; nohup {FRIDA_SERVER_DEVICE_PATH} >/dev/null 2>&1 &", timeout=8)
        for _ in range(24):
            time.sleep(0.5)
            if self.frida_running():
                break
        run_cmd([self.device.adb_path, "-s", self.device.serial, "forward", "tcp:27042", "tcp:27042"], timeout=5)
        return self.frida_running()

    def check_hook_ready(self):
        missing = []
        if not self.ensure_root():
            missing.append("root (adb root -> uid 0)")
        if not self.frida_present():
            missing.append(f"frida-server trong {FRIDA_SERVER_DEVICE_PATH}")
        if not importlib.util.find_spec("frida"):
            missing.append("gói Python frida")
        if missing:
            return False, "Hook chưa sẵn sàng. Thiếu: " + ", ".join(missing) + "."
        return True, "Hook sẵn sàng."

    def find_pid(self, package):
        if not package:
            return None
        rc, out = self.shell(f"pidof {package}")
        if rc != 0:
            return None
        for token in out.split():
            if token.isdigit():
                return int(token)
        return None

    def _frida_device(self):
        import frida

        dm = frida.get_device_manager()
        for dev in dm.enumerate_devices():
            if dev.id == self.device.serial:
                return dev
        return dm.get_device(self.device.serial)

    def _realm_for(self, package):
        """arm64 game on an x86_64 emulator with libhoudini runs in Frida's 'emulated' realm."""
        rc, out = self.shell(f"dumpsys package {package} | grep primaryCpuAbi")
        m = re.search(r"primaryCpuAbi=(\S+)", out)
        app_abi = m.group(1) if m else ""
        rc, out = self.shell("getprop ro.product.cpu.abilist")
        dev_abi = out.strip()
        if app_abi.startswith("arm") and "x86" in dev_abi:
            return "emulated"
        return "native"

    def detach_hook(self):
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
        self.hook_realm = ""

    def attach_hook(self, pid, realm=None, ready_timeout=60.0):
        if not HOOK_SCRIPT_PATH.exists():
            return False, f"Thiếu file hook: {HOOK_SCRIPT_PATH}"
        try:
            dev = self._frida_device()
        except Exception as exc:
            return False, f"Không mở được thiết bị Frida: {exc}"
        realm = realm or self.hook_realm or "native"
        self.hook_events = []
        self.hook_patched = 0
        ready = threading.Event()
        try:
            kwargs = {"realm": realm} if realm else {}
            sess = dev.attach(pid, **kwargs)
        except Exception as exc:
            return False, f"Không attach được Frida ({realm}): {exc}"
        script = sess.create_script(HOOK_SCRIPT_PATH.read_text(encoding="utf-8"))

        def on_message(message, data):
            if message.get("type") == "send":
                payload = message.get("payload") or {}
                self.hook_events.append(payload)
                if len(self.hook_events) > 200:
                    del self.hook_events[:-200]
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
            return False, "Hook chưa sẵn sàng: il2cpp chưa nạp xong hoặc game không dùng SafeAreaProvider."
        self.hook_session, self.hook_script, self.hook_pid, self.hook_realm = sess, script, pid, realm
        return True, "Đã gắn hook Unity 16:9."

    # ---- actions
    def _run_shell_list(self, cmds):
        errors = []
        for cmd in cmds:
            rc, out = self.shell(cmd)
            if rc != 0:
                errors.append(f"{cmd}: {out.strip()}")
        return errors

    def to_landscape_safe(self, package, cold_relaunch=True, resolution="1080p"):
        errors = []
        for cmd in build_landscape_commands(package, cold_relaunch=False, resolution=resolution):
            rc, out = self.shell(cmd)
            if rc != 0:
                errors.append(f"{cmd}: {out.strip()}")
        if is_user_app(package) and cold_relaunch:
            rc, out = self.shell(f"cmd package resolve-activity --brief {package}")
            comp = next((ln.strip() for ln in reversed(out.splitlines()) if "/" in ln), "")
            self.shell(f"am force-stop {package}")
            if comp:
                self.shell(f"am start -n {comp}")
            else:
                self.shell(f"monkey -p {package} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1")
            # MuMu resets user-rotation to free when an app restarts.
            self.shell("sleep 1.2; wm set-ignore-orientation-request true; wm fixed-to-user-rotation enabled; wm user-rotation lock 1")
        if errors:
            return False, errors[0]
        return True, "Đã chuyển ngang (OS-level, cold launch 1920x1080)."

    def to_landscape_hook(self, package, resolution="1080p"):
        ok, msg = self.check_hook_ready()
        if not ok:
            return False, msg
        if not is_user_app(package):
            return False, "Hãy mở game trước rồi thử lại."
        if not HOOK_SCRIPT_PATH.exists():
            return False, f"Thiếu file hook: {HOOK_SCRIPT_PATH.name}"
        self.detach_hook()
        ok, msg = self.to_landscape_safe(package, cold_relaunch=True, resolution=resolution)
        if not ok:
            return False, msg
        if not self.ensure_frida_server():
            return False, "Không khởi động được frida-server trên thiết bị."
        pid = None
        for _ in range(30):
            pid = self.find_pid(package)
            if pid:
                break
            time.sleep(0.5)
        if not pid:
            return False, "Game chưa chạy lại sau khi chuyển ngang."
        realm = self._realm_for(package)
        # The Unity player needs time to load il2cpp; injecting the emulated agent too early can kill it.
        time.sleep(20.0)
        self.hook_realm = realm
        ok, msg = self.attach_hook(pid, realm)
        if not ok:
            return False, msg
        lw, lh = resolution_landscape(resolution)
        return True, f"Đang bật: Unity vẽ full 16:9 ở {lw}×{lh} (hook SafeAreaProvider)."

    def to_portrait(self, package=None):
        self.detach_hook()
        errors = self._run_shell_list(build_portrait_commands([package] if package else []))
        if errors:
            return False, errors[0]
        return True, "Đã về màn hình dọc mặc định."


# --------------------------------------------------------------------------- iOS (Frida) controller

class IosController:
    """Best-effort iOS support through a jailbroken Frida server (USB or network)."""

    def __init__(self):
        self.session = None
        self.script = None
        self.rotate_script = None
        self.pid = None
        self.identifier = ""
        self.app_name = ""
        self.events = []

    @staticmethod
    def available():
        return importlib.util.find_spec("frida") is not None

    def _device(self):
        import frida
        dm = frida.get_device_manager()
        candidates = []
        try:
            candidates = dm.enumerate_devices()
        except Exception:
            candidates = []
        for d in candidates:
            try:
                params = d.query_system_parameters() or {}
                osid = str((params.get("os") or {}).get("id", "")).lower()
                name = str(params.get("name", ""))
                if osid == "ios" or "iphone" in name.lower() or "ipad" in name.lower():
                    return d
            except Exception:
                continue
        # Real iOS devices exposed through usbmuxd usually show up as type "usb" with os.id == "ios".
        # Android devices are also reported as type "usb" by Frida, so do not blindly pick get_usb_device().
        raise RuntimeError("Chưa thấy iPhone/iPad qua Frida USB")

    def list_apps(self):
        if not self.available():
            return False, "Chưa cài gói Python frida."
        try:
            dev = self._device()
        except Exception as exc:
            return False, f"Chưa thấy iPhone/iPad qua Frida USB ({exc})."
        try:
            apps = dev.enumerate_applications()
        except Exception as exc:
            return False, str(exc)
        out = []
        for a in apps:
            if getattr(a, "pid", 0):
                out.append({"identifier": a.identifier, "name": a.name, "pid": a.pid})
        return True, out

    def attach(self, pid, identifier="", name="", rotate_os=False):
        if not self.available():
            return False, "Chưa cài gói Python frida."
        if not HOOK_SCRIPT_PATH.exists():
            return False, f"Thiếu file hook: {HOOK_SCRIPT_PATH.name}"
        self.detach()
        try:
            dev = self._device()
            sess = dev.attach(int(pid))
        except Exception as exc:
            return False, f"Không attach được: {exc}"
        self.events = []
        script = sess.create_script(HOOK_SCRIPT_PATH.read_text(encoding="utf-8"))

        def on_message(message, data):
            if message.get("type") == "send":
                self.events.append(message.get("payload") or {})
            elif message.get("type") == "error":
                self.events.append({"event": "script-error", "description": message.get("description")})

        script.on("message", on_message)
        script.load()
        self.session, self.script = sess, script
        self.pid, self.identifier, self.app_name = int(pid), identifier, name
        if rotate_os and IOS_ROTATE_SCRIPT_PATH.exists():
            try:
                self.rotate_script = sess.create_script(IOS_ROTATE_SCRIPT_PATH.read_text(encoding="utf-8"))
                self.rotate_script.load()
            except Exception as exc:
                self.events.append({"event": "ios-rotate-error", "description": str(exc)})
        return True, "Đã gắn hook Unity cho app iOS."

    def detach(self):
        for s in (self.rotate_script, self.script):
            if s is not None:
                try:
                    s.unload()
                except Exception:
                    pass
        if self.session is not None:
            try:
                self.session.detach()
            except Exception:
                pass
        self.rotate_script = self.script = self.session = None
        self.pid = None
        self.identifier = ""
        self.app_name = ""