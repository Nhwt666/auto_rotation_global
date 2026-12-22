<p align="center">
  <img src="screenshots/mode_c_2k_victory.png" alt="Auto Rotation — 16:9 full screen" width="820">
</p>

<h1 align="center">Auto Rotation Global</h1>

<p align="center">Play portrait-only mobile games in crisp, full-bleed <b>16:9 landscape</b> — no stretching, no black side bars, with optional <b>2K / 4K</b> rendering.</p>

<p align="center">
  <img src="https://img.shields.io/badge/platform-Windows%20%7C%20Android%20%7C%20iOS-blue" alt="Platforms">
  <img src="https://img.shields.io/badge/emulators-MuMu%20%C2%B7%20LDPlayer%20%C2%B7%20BlueStacks%20%C2%B7%20Nox-informational" alt="Emulators">
  <img src="https://img.shields.io/badge/license-MIT-green" alt="License">
  <img src="https://img.shields.io/badge/version-2.0.0-blueviolet" alt="Version">
</p>

---

## Highlights

- **Portrait → landscape 16:9** on PC emulators, Android and iOS.
- **Deep Unity hook** (`SafeAreaProvider.widestResolution` → 16:9) so the game itself lays out across the whole screen — no hot-rotate stretching, no bitmap resampling.
- **Real 2K / 4K upscaling** through `wm size` + `wm density` (FHD 1920×1080 · 2K 2560×1440 · 4K 3840×2160).
- **One-click web dashboard** with device auto-discovery, foreground-game detection, live status and logs.
- **English-first dashboard with Vietnamese support** — switch between **EN** and **VI** in the header; the choice is remembered in the browser.
- **Main-thread Start hook** — new `SafeAreaProvider` instances are patched as each screen is created; no racy polling, stable through Title → Home → Characters → Battle.
- **Auto setup**: finds ADB/emulators, starts `frida-server`, auto-selects Frida realm (`emulated` for arm64-on-houdini, `native` otherwise).

## Screenshots

| Title — 2K (2560×1440) | Characters — 4K (3840×2160) |
|---|---|
| ![2K title](screenshots/mode_c_2k_title.png) | ![4K characters](screenshots/mode_c_4k_characters.png) |
| ![Home 16:9](screenshots/mode_c_home.png) | ![2K victory](screenshots/mode_c_2k_victory.png) |

## Download

Grab the latest files from the **[Releases](https://github.com/Nhwt666/auto_rotation_global/releases)** page:

| Asset | Platform | What it is |
|---|---|---|
| `AutoRotation-Global-Windows-x64.zip` | Windows 10/11 x64 | The complete tool: unzip and run **AutoRotationGlobal.exe**. Dashboard + engine bundled (ADB driver + Frida + Unity hooks). |
| `AutoRotation-Global-Android.apk` | Android 7.0+ | Companion WebView client for the PC dashboard (connect over Wi-Fi). |
| `AutoRotation-Global-iOS-unsigned.ipa` | iOS 15+ | Companion WebView client (unsigned — install with AltStore / Sideloadly / ESign, or re-sign with your own certificate). |

> **Note** — the engine (ADB + Frida) runs on the PC where the emulator / Android device is connected. The Android and iOS apps are lightweight remote controls for that dashboard; they do not run Frida locally. iOS deep hooking needs a jailbroken device with Frida.

## Quick start (Windows / PC emulator)

1. Start your emulator (MuMuPlayer 15 was used for verification) and launch the game **in portrait** first.
2. Unzip `AutoRotation-Global-Windows-x64.zip` and run `AutoRotationGlobal.exe`.
3. The dashboard opens at `http://127.0.0.1:8765/` (the console also prints a `Mobile (PC in LAN): http://<ip>:8765/` URL).
4. Pick the device, choose a render resolution (FHD / 2K / 4K) and mode, press **Switch to landscape** (switch to **VI** for **Chuyển sang ngang**).
   - *Unity hook* mode cold-restarts the game at the chosen resolution and attaches Frida (~30–70 s).
   - Keep the console window / tool open while playing — closing it removes the hook.
5. Press **Back to portrait** to restore the original display.

> For the deep hook: enable `adb root` (or a rooted device) and put `frida-server` (x86_64 / arm64, ≥ 17.2) at `/data/local/tmp/frida-server`. The tool starts it automatically if it is not running.

### Command line

```powershell
py src/autorotate_web.py                 # dashboard on 0.0.0.0:8765 (LAN accessible)
py src/autorotate_web.py --port 9000 --no-browser
# or: scripts\run_web.bat  /  ./scripts/run_web.sh
```

### Android / iOS app

1. Make sure the phone/tablet is on the **same Wi-Fi** as the PC running the dashboard (`--host 0.0.0.0`, the default).
2. Open **Auto Rotation** on the phone, enter `http://<PC-IP>:8765/` and tap **Connect**.
3. Use the same dashboard to rotate the game on the emulator / connected device.

## How it works

### 1. OS layer (engine-independent)
`wm set-ignore-orientation-request true`, `wm fixed-to-user-rotation enabled`, `wm user-rotation lock 1`, `wm size <portrait>`, `wm density <dpi>` and a cold relaunch of the real launcher activity. Many games only need this layer.

### 2. Unity IL2CPP layer (`unity_widescreen.js`)
The Unity UI layer `IceCone.UI.SafeAreaProvider` clamps the usable canvas to aspect `[narrowestResolution, widestResolution]`. The tested game ships `widestResolution=(1440,1920)` → 3:4, so a 16:9 display gets an 810×1080 content rect with 555 px black bars on each side. The hook:

- finds any class named `SafeAreaProvider` that has fields `widestResolution` + `currentSize` across **all loaded IL2CPP assemblies** (no hard-coded address, no Il2CppDumper needed);
- reads field offsets dynamically (`il2cpp_class_get_field_from_name` / `il2cpp_field_get_offset`);
- sets `widestResolution = (3413.333, 1920)` (16:9 in canvas units) and clears `currentSize` so `HasViewportChanged()` triggers `UpdateSafeArea()`;
- patches all existing instances once, then installs a **main-thread `Interceptor` hook on `SafeAreaProvider.Start`** — every new screen's provider is patched before its `Start` body runs;
- selects the Frida realm automatically (`emulated` for arm64 apps running under libhoudini, `native` otherwise).

Because CanvasScaler matches height, canvas units are resolution-independent: the same target works at 2K and 4K. **No pixel scaling, no hot-rotation distortion.**

### 3. Upscale 2K / 4K
| Preset | `wm size` (portrait base) | `wm density` | Landscape render |
|---|---|---|---|
| FHD | 1080×1920 | 320 | 1920×1080 |
| 2K QHD | 1440×2560 | 427 | 2560×1440 |
| 4K UHD | 2160×3840 | 640 | 3840×2160 |

The display override is real (verified with `screencap`: 2560×1440 / 3840×2160). Enlarge or full-screen the emulator window to see the extra sharpness; a tiny window downsamples the image again. 4K is heavier on the GPU.

### 4. iOS (experimental)
`IosController` lists apps on a jailbroken iPhone/iPad through Frida USB and attaches the same Unity hook (plus optional `ios_rotate.js`, a UIKit orientation experiment). Requires a jailbroken device running Frida.

## Verified

Tested on **MuMuPlayer 15 (Android 15, x86_64 + libhoudini)** with *UMA: Unknown Lust* (Unity 6000.3.27f2, IL2CPP arm64):

| Check | Result |
|---|---|
| 16:9 full-screen Title / Home / Characters / Battle | ✅ |
| 2K 2560×1440 hook + scene transitions | ✅ |
| 4K 3840×2160 hook + Title → Home → Characters | ✅ |
| ↺ Về Dọc restores 900×1600 and detaches the hook | ✅ |
| Web API (`/api/state`, `/api/landscape`, `/api/portrait`) | ✅ |
| Android APK WebView loads the dashboard (MuMu, 10.0.2.2) | ✅ |
| Real Android phone / other emulators / iPhone hardware | ⚠️ same ADB/Frida code path, not tested on hardware here |
| Games using other viewport locks (`Camera.rect`, `Screen.SetResolution`, CanvasScaler variants) | ⏳ roadmap (`unity_generic.js`) |

## Repository layout

```
src/
  autorotate_core.py        Cross-platform core: AdbHost/AdbDevice, AndroidController, IosController, resolution presets
  autorotate_web.py         Local dashboard server + JSON API (Python stdlib)
  autorotate_ui.html        Responsive dashboard (desktop + mobile browsers)
  unity_widescreen.js       Frida Unity hook (SafeAreaProvider → 16:9; main-thread Start hook)
  ios_rotate.js             Experimental UIKit rotation helper for iOS
tests/
  test_auto_rotation.py     Unit tests (stdlib only, no device required)
scripts/
  run_web.bat / run_web.sh  Launchers for the dashboard
mobile/
  android/                  Android companion app source, build_apk.py (no Gradle) + release signing keystore
  ios/                      iOS companion app sources: SwiftUI/WebView (XcodeGen project.yml) + Objective-C cross-compile variant (objc/main.m)
.github/workflows/          ci.yml (unit tests on Ubuntu), build-ios-linux.yml (cross-compiles the unsigned iOS IPA), build-ios.yml (optional SwiftUI/XcodeGen macOS build)
screenshots/                Proof screenshots (FHD / 2K / 4K)
```

## Build from source

**PC (Windows):**
```powershell
pip install -r requirements.txt pyinstaller
py -m PyInstaller --noconfirm --onedir --console --name AutoRotationGlobal --paths src --add-data "src/unity_widescreen.js;." --add-data "src/autorotate_ui.html;." --add-data "src/ios_rotate.js;." --collect-all frida --hidden-import frida src/autorotate_web.py
```

**Tests:** `python -m unittest discover -s tests -v`

**Android APK:**
```powershell
# needs JDK 17+ and Android SDK build-tools 34.0.0 + platform android-34
py mobile/android/build_apk.py --sdk <ANDROID_SDK> --out dist/AutoRotation-Global-Android.apk
```

**iOS IPA:** the released IPA is produced by `.github/workflows/build-ios-linux.yml` on an Ubuntu runner — clang + lld cross-compile `mobile/ios/objc/main.m` (UIKit + WKWebView) against the theos iPhoneOS SDK into an unsigned arm64 bundle (`Payload/AutoRotation.app`, Mach-O magic `cffaedfe`). `.github/workflows/build-ios.yml` is an optional SwiftUI + XcodeGen build for a macOS runner. Re-sign the IPA with your own certificate / AltStore / Sideloadly / ESign to install.

## Limitations / roadmap

- Deep hook currently recognises Unity IL2CPP games using the `SafeAreaProvider(widestResolution, currentSize)` layout pattern.
- Games that lock their viewport with `Camera.rect`, `Screen.SetResolution` or custom CanvasScaler logic need a generic Unity engine hook (`unity_generic.js` — planned).
- iOS: unsigned IPA; deep hook needs jailbreak + Frida, UIKit rotation is experimental.
- Frida can be detected by anti-cheat — use a secondary account if unsure.
- `frida-server` and `wm size/density` overrides remain active until you press **Back to portrait** (or kill frida-server).

## License

[MIT](LICENSE) © 2026 Nhwt666
