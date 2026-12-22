// AutoRotation - iOS experimental: ask UIKit to rotate the app to landscape.
// Needs a jailbroken device with Frida and ObjC bridge (native realm).
// NOTE: experimental / untested on hardware; Unity may also need its own Screen.orientation override.
'use strict';
(function () {
  if (typeof ObjC === 'undefined' || !ObjC.available) { send({ event: 'ios-rotate-error', reason: 'ObjC bridge unavailable' }); return; }
  var LANDSCAPE_MASK = 24; // UIInterfaceOrientationMaskLandscape (LandscapeLeft | LandscapeRight)
  var hooked = 0;
  function hookSelector(cls, sel, retvalInt) {
    try {
      var m = cls[sel];
      if (!m) return;
      var impl = m.implementation;
      if (hookedImpls.indexOf(impl.toString()) >= 0) return;
      hookedImpls.push(impl.toString());
      Interceptor.attach(impl, {
        onLeave: function (retval) { try { retval.replace(ptr(retvalInt)); } catch (e) {} }
      });
      hooked++;
    } catch (e) {}
  }
  var hookedImpls = [];
  try {
    var names = Object.keys(ObjC.classes);
    for (var i = 0; i < names.length; i++) {
      var cls = ObjC.classes[names[i]];
      if (cls['- supportedInterfaceOrientations']) hookSelector(cls, '- supportedInterfaceOrientations', LANDSCAPE_MASK);
      if (cls['- shouldAutorotate']) hookSelector(cls, '- shouldAutorotate', 1);
    }
  } catch (e) { send({ event: 'ios-rotate-error', reason: String(e) }); }
  try {
    var UIDevice = ObjC.classes.UIDevice;
    var dev = UIDevice.currentDevice();
    dev.setValue_forKey_(ObjC.classes.NSNumber.numberWithInt_(3), 'orientation'); // LandscapeLeft
    ObjC.classes.UIViewController.attemptRotationToDeviceOrientation();
  } catch (e) { send({ event: 'ios-rotate-error', reason: String(e) }); }
  send({ event: 'ios-rotate-applied', hookedSelectors: hooked });
})();