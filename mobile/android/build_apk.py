#!/usr/bin/env python3
"""Build the Auto Rotation Global Android APK without Gradle (aapt2 + javac + d8 + apksigner).

Usage:  python build_apk.py [--sdk PATH] [--out PATH]
Requires JDK 8+ and Android SDK build-tools 34.0.0 + platform android-34.
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]


def run(cmd, cwd=None):
    print('>', ' '.join(str(c) for c in cmd), flush=True)
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, capture_output=True, text=True, encoding='utf-8', errors='replace')
    if p.returncode != 0:
        sys.stderr.write(p.stdout[-3000:] + '\n' + p.stderr[-3000:] + '\n')
        raise SystemExit(f'command failed ({p.returncode}): {cmd[0]}')
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--sdk', default=os.environ.get('ANDROID_HOME') or str(REPO / 'work' / 'android-sdk'))
    ap.add_argument('--out', default=str(REPO / 'dist' / 'AutoRotation-Global-Android.apk'))
    args = ap.parse_args()
    sdk = Path(args.sdk).resolve()
    bt = sdk / 'build-tools' / '34.0.0'
    android_jar = sdk / 'platforms' / 'android-34' / 'android.jar'
    aapt2 = bt / 'aapt2.exe'
    zipalign = bt / 'zipalign.exe'
    d8_jar = bt / 'lib' / 'd8.jar'
    apksigner_jar = bt / 'lib' / 'apksigner.jar'
    java = shutil.which('java') or 'java'
    if not android_jar.exists():
        raise SystemExit(f'android.jar not found: {android_jar} (pass --sdk)')
    tmp = HERE / 'build_tmp'
    if tmp.exists():
        shutil.rmtree(tmp)
    (tmp / 'gen').mkdir(parents=True)
    (tmp / 'classes').mkdir()
    (tmp / 'dex').mkdir()
    (tmp / 'flat').mkdir()

    # 1. resources -> compiled flats
    compiled = tmp / 'compiled.zip'
    run([aapt2, 'compile', '--dir', HERE / 'res', '-o', compiled], cwd=HERE)
    with zipfile.ZipFile(compiled) as z:
        z.extractall(tmp / 'flat')
    flats = sorted(p for p in (tmp / 'flat').rglob('*.flat'))
    # 2. link resources + manifest -> base apk + R.java
    base_apk = tmp / 'base.apk'
    run([aapt2, 'link', '-o', base_apk, '-I', android_jar, '--manifest', HERE / 'AndroidManifest.xml', '--java', tmp / 'gen', '--min-sdk-version', '24', '--target-sdk-version', '34', '--auto-add-overlay', *flats], cwd=HERE)
    # 3. javac
    sources = [str(p) for p in (tmp / 'gen').rglob('*.java')] + [str(p) for p in (HERE / 'src').rglob('*.java')]
    javac = shutil.which('javac') or 'javac'
    run([javac, '--release', '8', '-classpath', android_jar, '-d', tmp / 'classes', *sources])
    class_files = [str(p) for p in (tmp / 'classes').rglob('*.class')]
    # 4. dex
    # D8/R8 breaks on paths containing spaces (e.g. 'Auto Rotation'): stage inputs in a space-free temp dir.
    stage = Path(tempfile.gettempdir()) / 'autorotation_apk_stage'
    if stage.exists():
        shutil.rmtree(stage)
    shutil.copytree(tmp / 'classes', stage / 'classes')
    (stage / 'dex').mkdir()
    shutil.copyfile(android_jar, stage / 'android.jar')
    shutil.copyfile(d8_jar, stage / 'd8.jar')
    rel_classes = [str(p.relative_to(stage)) for p in (stage / 'classes').rglob('*.class')]
    run([java, '-cp', 'd8.jar', 'com.android.tools.r8.D8', '--release', '--lib', 'android.jar', '--output', 'dex', *rel_classes], cwd=stage)
    shutil.copyfile(stage / 'dex' / 'classes.dex', tmp / 'dex' / 'classes.dex')
    # 5. add classes.dex to apk
    unaligned = tmp / 'unaligned.apk'
    shutil.copyfile(base_apk, unaligned)
    with zipfile.ZipFile(unaligned, 'a', zipfile.ZIP_DEFLATED) as z:
        z.write(tmp / 'dex' / 'classes.dex', 'classes.dex')
    aligned = tmp / 'aligned.apk'
    run([zipalign, '-f', '-p', '4', unaligned, aligned])
    # 6. sign (self-signed release keystore; password: android)
    ks = HERE / 'keystore' / 'ar-release.keystore'
    ks.parent.mkdir(parents=True, exist_ok=True)
    if not ks.exists():
        keytool = shutil.which('keytool') or 'keytool'
        run([keytool, '-genkeypair', '-keystore', ks, '-storepass', 'android', '-keypass', 'android', '-alias', 'ar', '-keyalg', 'RSA', '-keysize', '2048', '-validity', '10000', '-dname', 'CN=AutoRotation, O=AutoRotationGlobal, C=VN'])
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run([java, '-jar', apksigner_jar, 'sign', '--ks', ks, '--ks-pass', 'pass:android', '--key-pass', 'pass:android', '--out', out, aligned])
    p = run([java, '-jar', apksigner_jar, 'verify', '--print-certs', out])
    print(p.stdout.strip()[:400])
    print('APK OK:', out, out.stat().st_size, 'bytes')


if __name__ == '__main__':
    main()