// One visibility state for the whole app (docs/perf/cpu-architecture.md, design D11): visible, unfocused,
// minimised, locked (or the display off) and in the tray. The screens, the two web views and the engine all follow
// it: hidden screens stop their timers and live prices, the web views are suspended, the engine is told (it then
// drops Market Lab's lease and lets Windows run it efficiently), and this process asks for efficiency mode.
//
// Inputs: the window's own events (window_manager), the tray (tray.dart), the runner's notices on the
// "panchasutra/system" channel (session lock, display off, battery saver, sleep; windows/runner/flutter_window.cpp)
// and Flutter's lifecycle as a backstop.
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';
import 'package:window_manager/window_manager.dart';

import 'api.dart';

enum Presence { visible, unfocused, minimized, locked, tray }

class AppPresence with WindowListener {
  AppPresence._();
  static final AppPresence instance = AppPresence._();

  /// What the app is now.
  static final ValueNotifier<Presence> value = ValueNotifier(Presence.visible);

  /// Stock windows open over the app (Market Lab is suspended while one covers it).
  static final ValueNotifier<int> stockWindowsOpen = ValueNotifier(0);

  /// Battery saver is on (the runner says so); the performance setting then runs as Light.
  static final ValueNotifier<bool> batterySaver = ValueNotifier(false);

  /// Something the user can see: the window is on screen (focused or not).
  static bool get shown => value.value == Presence.visible || value.value == Presence.unfocused;

  static const _channel = MethodChannel('panchasutra/system');
  static bool get supported => Platform.isWindows && !Platform.environment.containsKey('FLUTTER_TEST');

  Engine? _engine;
  bool _tray = false, _min = false, _locked = false, _displayOff = false, _focused = true, _lab = false;
  Timer? _beat;
  AppLifecycleListener? _life;

  void start(Engine engine) {
    _engine = engine;
    if (!supported) return;
    windowManager.addListener(this);
    _channel.setMethodCallHandler(_onSystem);
    _life = AppLifecycleListener(onHide: () => _set(min: true), onShow: () => _set(min: false));
    _report();
  }

  void stop() {
    _beat?.cancel();
    _life?.dispose();
    if (supported) windowManager.removeListener(this);
  }

  Future<dynamic> _onSystem(MethodCall call) async {
    if (call.method != 'event') return null;
    final m = Map<String, dynamic>.from(call.arguments as Map);
    switch (m['kind']) {
      case 'session':
        _set(locked: m['value'] == 'locked');
      case 'display':
        _set(displayOff: m['value'] == 'off');
      case 'saver':
        batterySaver.value = m['value'] == 'on';
        _engine?.post('/api/ps/client', {'saver': batterySaver.value}).catchError((_) => <String, dynamic>{});
      case 'power':
        if (m['value'] == 'resume') _report();
    }
    return null;
  }

  /// The tray hid the window (true) or brought it back (false).
  set tray(bool on) => _set(tray: on);

  /// The Market Lab section is the one on screen: the engine keeps Market Lab's analytics running meanwhile.
  set lab(bool on) {
    if (on == _lab) return;
    _lab = on;
    _report();
  }

  @override
  void onWindowMinimize() => _set(min: true);

  @override
  void onWindowRestore() => _set(min: false);

  @override
  void onWindowFocus() => _set(min: false, focused: true);

  @override
  void onWindowBlur() => _set(focused: false);

  void _set({bool? tray, bool? min, bool? locked, bool? displayOff, bool? focused}) {
    _tray = tray ?? _tray;
    _min = min ?? _min;
    _locked = locked ?? _locked;
    _displayOff = displayOff ?? _displayOff;
    _focused = focused ?? _focused;
    final p = decide(tray: _tray, minimized: _min, locked: _locked || _displayOff, focused: _focused);
    if (p == value.value) return;
    value.value = p;
    _report();
    if (supported) _channel.invokeMethod('setEfficiency', !shown).catchError((Object _) => null);
  }

  /// The strongest state wins: tray, then locked, then minimised, then unfocused, else visible.
  static Presence decide({required bool tray, required bool minimized, required bool locked, required bool focused}) {
    if (tray) return Presence.tray;
    if (locked) return Presence.locked;
    if (minimized) return Presence.minimized;
    return focused ? Presence.visible : Presence.unfocused;
  }

  /// Tell the engine (and, while Market Lab is on screen, keep its lease alive every 30 s).
  void _report() {
    final e = _engine;
    if (e == null) return;
    final lab = _lab && shown;
    e.post('/api/ps/client', {'ui': value.value.name, 'lab': lab}).catchError((_) => <String, dynamic>{});
    _beat?.cancel();
    _beat = lab ? Timer.periodic(const Duration(seconds: 30), (_) => _report()) : null;
  }
}
