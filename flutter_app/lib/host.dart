// The phone around the app (Android): starts the engine, which runs inside the app there (the same Python program
// as on Windows, run by the app itself), and reaches the few things only Android does: background running, the
// notification permission, and opening or sharing a file the engine made. On Windows and in tests none of this is used.
import 'dart:io';

import 'package:flutter/services.dart';

class Host {
  Host._();

  static const _ch = MethodChannel('panchasutra/engine');

  /// The app runs on an Android phone or tablet (never in widget tests, which have no Android side).
  static bool get isAndroid => Platform.isAndroid && !Platform.environment.containsKey('FLUTTER_TEST');

  /// The engine's data folder on the phone (inside the app's private storage), known after [init].
  static String? dataDir;

  /// Started by the automated walk-through on an emulator (tools/android/emulator_walk.py).
  static bool semantics = false;

  /// Asks the Android side where the data folder is. Call once before the app starts, so every screen that reads
  /// or saves a file uses it.
  static Future<void> init() async {
    if (!isAndroid) return;
    try {
      final i = await _ch.invokeMapMethod<String, dynamic>('info');
      dataDir = i?['dataDir'] as String?;
      semantics = i?['semantics'] == true;
    } catch (_) {}
  }

  static Future<Map<String, dynamic>> _map(String method, [Map<String, Object?>? args]) async =>
      (await _ch.invokeMapMethod<String, dynamic>(method, args)) ?? const <String, dynamic>{};

  /// Starts the engine (once per app run; later calls only report) and the background service. Returns
  /// {dataDir, port, running, error, pid}.
  static Future<Map<String, dynamic>> start() => _map('start');

  /// {dataDir, port, running, error, pid} without starting anything.
  static Future<Map<String, dynamic>> status() => _map('status');

  /// Stop scanning in the background and close the app.
  static Future<void> quit() async {
    try {
      await _ch.invokeMethod<void>('quit');
    } catch (_) {}
  }

  static Future<bool> _bool(String method) async {
    try {
      return await _ch.invokeMethod<bool>(method) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Android leaves Panchasutra alone in the background (battery optimisation off for it).
  static Future<bool> batteryExempt() => _bool('batteryExempt');

  /// Opens Android's question that turns battery optimisation off for Panchasutra.
  static Future<bool> askBatteryExempt() => _bool('askBatteryExempt');

  static Future<bool> notificationsAllowed() => _bool('notificationsAllowed');

  /// Android 13 and later ask before an app may show a notification (the one that says the scanner is running).
  static Future<bool> askNotifications() => _bool('askNotifications');

  /// Opens a file the engine made (an exported PDF or CSV) in another app, or shares it. False when no app can.
  static Future<bool> openFile(String path, {bool share = false}) async {
    try {
      return await _ch.invokeMethod<bool>('openFile', {'path': path, 'share': share}) ?? false;
    } catch (_) {
      return false;
    }
  }
}
