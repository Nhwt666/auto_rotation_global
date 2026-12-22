"""Auto Rotation v2 web dashboard: one local UI for PC emulators, Android and iOS.

Run:  python autorotate_web.py           (opens http://127.0.0.1:8765)
      python autorotate_web.py --port 9000 --no-browser
"""
from __future__ import annotations

import argparse
import json
import threading
import sys
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

import autorotate_core as core

def _ui_path():
    cands = [Path(__file__).resolve().parent / "autorotate_ui.html"]
    if getattr(sys, "frozen", False):
        cands.append(Path(sys.executable).resolve().parent / "autorotate_ui.html")
    for c in cands:
        if c.exists():
            return c
    return cands[0]


UI_PATH = _ui_path()


class Runtime:
    def __init__(self):
        self.lock = threading.RLock()
        self.host = core.AdbHost()
        self.ctrl = None
        self.devices = []
        self.logs = []
        self.job_running = False
        self.job_message = ""
        self.job_ok = None
        self.ios = core.IosController()
        self.ios_apps = []
        self.ios_error = ""
        self.ios_available = core.IosController.available()
        self.refresh_devices()

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            self.logs.append(f"[{stamp}] {msg}")
            del self.logs[:-200]
        try:
            print(f"[{stamp}] {msg}", flush=True)
        except Exception:
            pass

    def refresh_devices(self):
        devs = []
        try:
            devs = self.host.devices(probe=True)
            if not devs:
                self.host.try_connect_mumu()
                devs = self.host.devices(probe=True)
        except Exception as exc:
            self.log(f"Lỗi quét thiết bị ADB: {exc}")
        with self.lock:
            self.devices = devs
            if self.ctrl is None and devs:
                try:
                    self._select_locked(devs[0]["serial"])
                except Exception as exc:
                    self.log(f"Không chọn được thiết bị: {exc}")
        return devs

    def _select_locked(self, serial):
        if self.ctrl is not None and self.ctrl.device.serial == serial:
            return
        if self.ctrl is not None:
            try:
                self.ctrl.detach_hook()
            except Exception:
                pass
        self.ctrl = core.AndroidController(self.host, serial)
        self.log(f"Đã chọn thiết bị Android: {serial}")

    def select(self, serial):
        with self.lock:
            self._select_locked(serial)
        return True

    def start_job(self, label, fn):
        with self.lock:
            if self.job_running:
                return False
            self.job_running = True
            self.job_message = label
            self.job_ok = None

        def worker():
            ok, msg = False, ""
            try:
                ok, msg = fn()
            except Exception as exc:
                ok, msg = False, f"{type(exc).__name__}: {exc}"
            with self.lock:
                self.job_running = False
                self.job_message = msg or label
                self.job_ok = bool(ok)
            self.log(("OK  " if ok else "LỖI ") + (msg or label))

        threading.Thread(target=worker, daemon=True).start()
        return True

    def _pkg_for(self, ctrl):
        st = ctrl.status()
        pkg = st.get("package") if st.get("ok") else None
        return pkg, st

    def action_landscape(self, mode, serial=None, resolution="1080p"):
        if resolution not in core.RESOLUTION_PRESETS:
            resolution = "1080p"
        with self.lock:
            if serial:
                self._select_locked(serial)
            ctrl = self.ctrl
        if ctrl is None:
            return False, "Chưa chọn thiết bị Android."
        if self.job_running:
            return False, "Đang có tác vụ chạy."
        pkg, st = self._pkg_for(ctrl)
        if not core.is_user_app(pkg):
            return False, "Hãy mở game trên thiết bị trước rồi bấm lại (chưa thấy app người dùng ở foreground)."

        res_label = core.RESOLUTION_PRESETS[resolution]["label"]

        def work():
            if mode == "hook":
                return ctrl.to_landscape_hook(pkg, resolution)
            return ctrl.to_landscape_safe(pkg, resolution=resolution)

        started = self.start_job(f"Đang chuyển ngang {res_label}..." + (" (hook Unity, đợi ~30-70s)" if mode == "hook" else ""), work)
        return (True, "Đã bắt đầu.") if started else (False, "Đang có tác vụ chạy.")

    def action_portrait(self, serial=None):
        with self.lock:
            if serial:
                self._select_locked(serial)
            ctrl = self.ctrl
        if ctrl is None:
            return False, "Chưa chọn thiết bị Android."
        if self.job_running:
            return False, "Đang có tác vụ chạy."
        st = ctrl.status()
        pkg = st.get("package") if st.get("ok") else None

        def work():
            return ctrl.to_portrait(pkg)

        started = self.start_job("Đang quay về dọc...", work)
        return (True, "Đã bắt đầu.") if started else (False, "Đang có tác vụ chạy.")

    def ios_list(self):
        if not self.ios_available:
            self.ios_error = "Chưa cài gói Python frida."
            return
        ok, res = self.ios.list_apps()
        if ok:
            self.ios_apps = res
            self.ios_error = ""
        else:
            self.ios_apps = []
            self.ios_error = res

    def snapshot(self):
        with self.lock:
            ctrl = self.ctrl
            devices = list(self.devices)
        out = {
            "resolutions": [{"id": k, "label": v["label"]} for k, v in core.RESOLUTION_PRESETS.items()],
            "adb_path": self.host.adb_path,
            "devices": devices,
            "serial": ctrl.device.serial if ctrl else "",
            "android": None,
            "job": {"running": self.job_running, "message": self.job_message, "ok": self.job_ok},
            "logs": list(self.logs)[-80:],
            "ios": {
                "available": self.ios_available,
                "apps": list(self.ios_apps),
                "error": self.ios_error,
                "attached": None,
            },
        }
        if ctrl is not None:
            try:
                st = ctrl.status()
            except Exception as exc:
                st = {"ok": False, "error": str(exc)}
            ev = list(ctrl.hook_events)[-6:]
            out["android"] = {
                "ok": st.get("ok", False),
                "error": st.get("error", ""),
                "serial": ctrl.device.serial,
                "model": ctrl.device.model,
                "android_version": ctrl.device.android_version,
                "root": ctrl._root_ok(),
                "frida_server_present": ctrl.frida_present(),
                "frida_running": ctrl.frida_running(),
                "override_size": st.get("override_size"),
                "current_size": st.get("current_size"),
                "landscape": st.get("landscape"),
                "package": st.get("package"),
                "hook": {
                    "active": ctrl.hook_session is not None,
                    "pid": ctrl.hook_pid,
                    "realm": ctrl.hook_realm,
                    "patched": ctrl.hook_patched,
                    "events": ev,
                },
            }
        if self.ios.pid:
            out["ios"]["attached"] = {
                "pid": self.ios.pid,
                "name": self.ios.app_name,
                "identifier": self.ios.identifier,
                "events": self.ios.events[-6:],
            }
        return out


class Handler(BaseHTTPRequestHandler):
    runtime: Runtime = None

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, data, content_type):
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(data)
        except Exception:
            pass

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8") or "{}")
        except Exception:
            return {}

    def do_GET(self):
        path = urlparse(self.path).path
        rt = self.runtime
        if path in ("/", "/index.html"):
            try:
                html = UI_PATH.read_bytes()
            except Exception as exc:
                html = f"<h1>Auto Rotation</h1><pre>{exc}</pre>".encode("utf-8")
            self._send(200, html, "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(rt.snapshot())
        elif path == "/api/logs":
            with rt.lock:
                self._json({"logs": list(rt.logs)})
        elif path == "/api/ios/apps":
            rt.ios_list()
            self._json(rt.snapshot())
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        rt = self.runtime
        body = self._body()
        if path == "/api/refresh":
            rt.refresh_devices()
            self._json({"ok": True})
        elif path == "/api/select":
            rt.select(body.get("serial", ""))
            self._json({"ok": True})
        elif path == "/api/landscape":
            ok, msg = rt.action_landscape(body.get("mode", "hook"), body.get("serial"), body.get("resolution", "1080p"))
            self._json({"ok": ok, "message": msg})
        elif path == "/api/portrait":
            ok, msg = rt.action_portrait(body.get("serial"))
            self._json({"ok": ok, "message": msg})
        elif path == "/api/ios/attach":
            try:
                ok, msg = rt.ios.attach(body.get("pid"), body.get("identifier", ""), body.get("name", ""), bool(body.get("rotate_os")))
            except Exception as exc:
                ok, msg = False, f"{type(exc).__name__}: {exc}"
            rt.log(("OK  " if ok else "LỖI ") + msg)
            self._json({"ok": ok, "message": msg})
        elif path == "/api/ios/detach":
            rt.ios.detach()
            rt.log("Đã gỡ hook iOS.")
            self._json({"ok": True})
        elif path == "/api/quit":
            self._json({"ok": True})
            threading.Thread(target=self.server.shutdown, daemon=True).start()
        else:
            self._json({"error": "not found"}, 404)


def browser_url(host, port):
    """URL to open in a local browser.  0.0.0.0 / :: are bind addresses, not browsable on Windows."""
    if host in ("0.0.0.0", "::", "", "localhost"):
        return f"http://127.0.0.1:{port}/"
    return f"http://{host}:{port}/"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Auto Rotation v2 web dashboard")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no-browser", action="store_true")
    args = ap.parse_args(argv)
    Handler.runtime = Runtime()
    srv = ThreadingHTTPServer((args.host, args.port), Handler)
    url = browser_url(args.host, args.port)
    try:
        print("Auto Rotation v2 - " + url, flush=True)
        print("  Local: http://127.0.0.1:%d/" % args.port, flush=True)
        if args.host in ("0.0.0.0", "::"):
            import socket as _socket

            _s = _socket.socket(_socket.AF_INET, _socket.SOCK_DGRAM)
            try:
                _s.connect(("8.8.8.8", 80))
                _ip = _s.getsockname()[0]
            except Exception:
                _ip = ""
            finally:
                _s.close()
            if _ip and _ip != "127.0.0.1":
                print("  Mobile (PC in LAN): http://%s:%d/  — nhập vào app Android/iOS" % (_ip, args.port), flush=True)
    except Exception:
        pass
    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        rt = Handler.runtime
        try:
            if rt.ctrl is not None:
                rt.ctrl.detach_hook()
            rt.ios.detach()
        except Exception:
            pass
        srv.server_close()


if __name__ == "__main__":
    main()