// AutoRotation - Unity 16:9 viewport unlocker (Frida) for Unity IL2CPP games using
// the SafeAreaProvider(widestResolution, currentSize) layout pattern.
// Verified on com.poseidongame.uma.erolabs (Unity 6000.3.27f2, arm64 via libhoudini).
//
// How it works:
//   SafeAreaProvider clamps the usable canvas to aspect [narrowestResolution, widestResolution].
//   The shipped prefab uses widestResolution=(1440,1920) i.e. 3:4, so a 16:9 screen gets an
//   810x1080 content area with black pillarboxes. We set widestResolution to 16:9
//   (3413.333 x 1920 canvas units; CanvasScaler reference height is 1920). No resampling,
//   no hot-rotation: Unity keeps rendering at the native display resolution, the layout simply
//   uses the whole screen. Because CanvasScaler matches height, canvas units are independent of
//   the physical resolution, so the same target also works at 2K/4K (wm size override).
//
//   Every SafeAreaProvider instance created later (one per new screen/scene) is patched
//   by a main-thread Interceptor hook on SafeAreaProvider.Start - no periodic
//   FindObjectsOfTypeAll polling, which was observed to crash Unity during scene transitions.
//   A single initial pass patches instances that already exist when the script attaches.
//
// Requires: frida-server on the device; for arm64-under-houdini emulators attach with realm='emulated'.
'use strict';

(function () {
  var TARGET_ASPECT = 16 / 9;
  var CANVAS_HEIGHT = 1920;                       // CanvasScaler reference height of this game
  var TARGET_W = CANVAS_HEIGHT * TARGET_ASPECT;   // 3413.3333 canvas units
  var POLL_MS = 400;

  var libil2cpp = null, exp = {}, fnCache = {};
  var domain = null, klass = null, typeObj = null;
  var offWidest = -1, offCurrent = -1;
  var findMethod = null, paramsBuf = null;
  var patchedCount = 0, seenCount = 0, ready = false, mainThreadHook = false;
  var klassAssembly = '', attempts = 0, unsupportedSent = false, tick = 0;

  function log(msg) { send(msg); }

  function api(name, ret, args) {
    if (!exp[name]) throw new Error('missing export: ' + name);
    if (!fnCache[name]) fnCache[name] = new NativeFunction(exp[name], ret, args);
    return fnCache[name];
  }

  function initIl2cpp() {
    libil2cpp = Process.findModuleByName('libil2cpp.so');
    if (!libil2cpp) return false;
    exp = {}; libil2cpp.enumerateExports().forEach(function (e) { exp[e.name] = e.address; });
    if (!exp['il2cpp_domain_get']) return false;
    domain = api('il2cpp_domain_get', 'pointer', [])();
    api('il2cpp_thread_attach', 'pointer', ['pointer'])(domain);
    return true;
  }

  function imageByName(want) {
    var buf = Memory.alloc(16);
    var arr = api('il2cpp_domain_get_assemblies', 'pointer', ['pointer', 'pointer'])(domain, buf);
    var n = buf.readU32();
    for (var i = 0; i < n; i++) {
      var a = arr.add(i * 8).readPointer();
      var im = api('il2cpp_assembly_get_image', 'pointer', ['pointer'])(a);
      var nm = api('il2cpp_image_get_name', 'pointer', ['pointer'])(im).readCString();
      if (nm === want) return im;
    }
    return null;
  }

  // Generic discovery: any loaded assembly may define SafeAreaProvider (IceCone.UI.dll in
  // the original game, but we do not hardcode the assembly or namespace).
  function findSafeAreaProviderClass() {
    var buf = Memory.alloc(16);
    var arr = api('il2cpp_domain_get_assemblies', 'pointer', ['pointer', 'pointer'])(domain, buf);
    var n = buf.readU32();
    var getCount = api('il2cpp_image_get_class_count', 'uint32', ['pointer']);
    var getClass = api('il2cpp_image_get_class', 'pointer', ['pointer', 'uint32']);
    var kname = api('il2cpp_class_get_name', 'pointer', ['pointer']);
    var getField = api('il2cpp_class_get_field_from_name', 'pointer', ['pointer', 'pointer']);
    var fwName = Memory.allocUtf8String('widestResolution');
    var fcName = Memory.allocUtf8String('currentSize');
    for (var i = 0; i < n; i++) {
      var a = arr.add(i * 8).readPointer();
      var im = api('il2cpp_assembly_get_image', 'pointer', ['pointer'])(a);
      var asmName = api('il2cpp_image_get_name', 'pointer', ['pointer'])(im).readCString();
      var cc = getCount(im);
      for (var ci = 0; ci < cc; ci++) {
        var k = getClass(im, ci);
        if (k.isNull()) continue;
        if (kname(k).readCString() !== 'SafeAreaProvider') continue;
        var fw = getField(k, fwName);
        var fc = getField(k, fcName);
        if (fw.isNull() || fc.isNull()) continue;
        klass = k;
        klassAssembly = asmName;
        return true;
      }
    }
    return false;
  }

  function resolveGame() {
    if (!findSafeAreaProviderClass()) return false;
    var rawType = api('il2cpp_class_get_type', 'pointer', ['pointer'])(klass);
    typeObj = api('il2cpp_type_get_object', 'pointer', ['pointer'])(rawType);
    var fw = api('il2cpp_class_get_field_from_name', 'pointer', ['pointer', 'pointer'])(
      klass, Memory.allocUtf8String('widestResolution'));
    var fc = api('il2cpp_class_get_field_from_name', 'pointer', ['pointer', 'pointer'])(
      klass, Memory.allocUtf8String('currentSize'));
    offWidest = api('il2cpp_field_get_offset', 'int', ['pointer'])(fw);
    offCurrent = api('il2cpp_field_get_offset', 'int', ['pointer'])(fc);
    var imCore = imageByName('UnityEngine.CoreModule.dll');
    if (!imCore) return false;
    var res = api('il2cpp_class_from_name', 'pointer', ['pointer', 'pointer', 'pointer'])(
      imCore, Memory.allocUtf8String('UnityEngine'), Memory.allocUtf8String('Resources'));
    if (!res) return false;
    findMethod = api('il2cpp_class_get_method_from_name', 'pointer', ['pointer', 'pointer', 'int'])(
      res, Memory.allocUtf8String('FindObjectsOfTypeAll'), 1);
    if (!findMethod) return false;
    paramsBuf = Memory.alloc(16);
    paramsBuf.writePointer(typeObj);
    return true;
  }

  function invoke(mm, obj, args) {
    var exc = Memory.alloc(8);
    var r = api('il2cpp_runtime_invoke', 'pointer', ['pointer', 'pointer', 'pointer', 'pointer'])(
      mm, obj || ptr(0), args || ptr(0), exc);
    var e = exc.readPointer();
    if (!e.isNull()) {
      var msg = '';
      try { var mp = e.add(0x10).readPointer(); if (!mp.isNull()) msg = mp.readCString(); } catch (_) {}
      throw new Error('managed exception: ' + msg);
    }
    return r;
  }

  function patchInstance(o) {
    if (o.isNull()) return false;
    var w = o.add(offWidest).readFloat();
    if (Math.abs(w - TARGET_W) < 0.01) return false;
    o.add(offWidest).writeFloat(TARGET_W);
    o.add(offWidest + 4).writeFloat(CANVAS_HEIGHT);
    o.add(offCurrent).writeFloat(0);       // force HasViewportChanged() -> UpdateSafeArea()
    o.add(offCurrent + 4).writeFloat(0);
    patchedCount++;
    log({ event: 'patched', instance: o.toString(), oldWidestWidth: w, newWidest: [TARGET_W, CANVAS_HEIGHT], totalPatched: patchedCount });
    return true;
  }

  // One-off inventory of already active providers (called once, right after attaching).
  function applyExisting() {
    var arr = invoke(findMethod, ptr(0), paramsBuf);
    if (arr.isNull()) return;
    var n = arr.add(0x18).readU32();
    for (var i = 0; i < n; i++) {
      var o = arr.add(0x20 + i * 8).readPointer();
      if (o.isNull()) continue;
      var curX = o.add(offCurrent).readFloat();
      var curY = o.add(offCurrent + 4).readFloat();
      if (curX === 0 && curY === 0) continue;  // inactive / not yet initialised -> Start hook will handle it
      seenCount++;
      patchInstance(o);
    }
  }

  // Main-thread hook: runs on every future SafeAreaProvider.Start(), before the Start body.
  function installStartHook() {
    var mm = api('il2cpp_class_get_method_from_name', 'pointer', ['pointer', 'pointer', 'int'])(
      klass, Memory.allocUtf8String('Start'), 0);
    if (mm.isNull()) return false;
    var mp = mm.readPointer();
    if (mp.isNull()) return false;
    Interceptor.attach(mp, {
      onEnter: function (args) {
        try { patchInstance(args[0]); } catch (e) { log({ event: 'error', message: 'Start hook: ' + (e && e.message || e) }); }
      }
    });
    return true;
  }

  var timer = setInterval(function () {
    try {
      tick++;
      if (!ready) {
        if (unsupportedSent && (tick % 30) !== 0) return;
        if (!domain && !initIl2cpp()) return;
        attempts++;
        if (!resolveGame()) {
          if (attempts >= 40 && !unsupportedSent) {
            unsupportedSent = true;
            log({ event: 'unsupported', reason: 'SafeAreaProvider(widestResolution,currentSize) not found in loaded IL2CPP images' });
          }
          return;
        }
        ready = true;
        try { mainThreadHook = installStartHook(); } catch (eHook) { mainThreadHook = false; log({ event: 'error', message: 'Start hook: ' + (eHook && eHook.message || eHook) }); }
        log({ event: 'ready', assembly: klassAssembly, widestOffset: offWidest, currentSizeOffset: offCurrent, targetWidest: [TARGET_W, CANVAS_HEIGHT], mainThreadHook: mainThreadHook });
        try { applyExisting(); } catch (eInit) { log({ event: 'error', message: 'initial scan: ' + (eInit && eInit.message || eInit) }); }
        if (mainThreadHook) { clearInterval(timer); timer = null; }  // no polling needed anymore
        return;
      }
      // Fallback only (Start hook could not be installed): conservative polling.
      applyExisting();
    } catch (e) {
      log({ event: 'error', message: String(e && e.message || e) });
    }
  }, POLL_MS);

  // Heartbeat every 10s so the host UI can show it is alive.
  var beat = setInterval(function () {
    if (ready) log({ event: 'heartbeat', patchedCount: patchedCount, seen: seenCount, mainThreadHook: mainThreadHook });
  }, 10000);

  globalThis.__autoRotationStop = function () { if (timer) clearInterval(timer); clearInterval(beat); };
})();