// Intraday notifications (v0.3 part 5): the engine decides what is new (ps/alerts.py) and sends one 'new_hits' event
// per scan on its events channel; this shows it as a Windows toast, or as a banner inside the app when the window
// is in front on the Intraday screen. Toasts still come while the window is hidden in the tray.
//
// Unpackaged apps need an AppUserModelID or Windows drops their toasts: the Start menu shortcut carries
// "Kaalvakra.Panchasutra" (packaging/panchasutra.iss) and the runner sets the same one for the process (main.cpp).
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart' show rootBundle;
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:material_ui/material_ui.dart';
import 'package:window_manager/window_manager.dart';

import 'api.dart';
import 'presence.dart';
import 'state.dart';

/// The toast's text: the title, up to four lines and "+N more" (the engine has grouped them already).
({String title, String body}) toastText(Map<String, dynamic> m) {
  final lines = [for (final l in (m['lines'] as List? ?? const [])) '$l'];
  if ('${m['more'] ?? ''}'.isNotEmpty) lines.add('${m['more']}');
  return (title: '${m['title'] ?? 'Intraday'}', body: lines.join('\n'));
}

class Alerts {
  Alerts(this.app, {required this.openIntraday, required this.openStock, required this.banner, required this.onIntraday});
  final AppState app;

  /// Bring the app forward on the Intraday screen with that scan selected.
  final void Function(int? scanId) openIntraday;

  /// Open one stock's window.
  final void Function(String symbol) openStock;

  /// An in-app banner instead of a toast.
  final void Function(Map<String, dynamic> toast) banner;

  /// The Intraday screen is the one on show.
  final bool Function() onIntraday;

  static const aumid = 'Kaalvakra.Panchasutra';
  static const guid = '5e3f8a2c-6d1b-4c7e-9a40-2b8f1c6d7e95';
  static bool get supported => Platform.isWindows && !Platform.environment.containsKey('FLUTTER_TEST');

  final _plugin = FlutterLocalNotificationsPlugin();
  bool _ready = false;
  int _id = 0;

  Future<void> start() async {
    app.lastEvent.addListener(_event);
    if (!supported) return;
    try {
      _ready = await _plugin.initialize(
            settings: InitializationSettings(
              windows: WindowsInitializationSettings(appName: 'Panchasutra', appUserModelId: aumid, guid: guid, iconPath: await _icon()),
            ),
            onDidReceiveNotificationResponse: _tapped,
          ) ??
          false;
    } catch (e) {
      debugPrint('notifications: Windows did not accept them ($e)');
    }
  }

  void stop() => app.lastEvent.removeListener(_event);

  /// The mark as a file on disk (toasts of unpackaged apps cannot use images from the app's bundle).
  Future<String?> _icon() async {
    try {
      final f = File('${Engine.dataDir().path}${Platform.pathSeparator}notify_mark_256.png');
      if (!f.existsSync()) {
        final b = await rootBundle.load('assets/branding/mark_256.png');
        f.parent.createSync(recursive: true);
        f.writeAsBytesSync(b.buffer.asUint8List());
      }
      return f.path;
    } catch (_) {
      return null;
    }
  }

  void _event() {
    final m = app.lastEvent.value;
    if (m == null || m['_event'] != 'new_hits') return;
    if (AppPresence.value.value == Presence.visible && onIntraday()) {
      banner(m);                                     // you are looking at the Intraday screen: no toast over it
      return;
    }
    show(m);
  }

  Future<void> show(Map<String, dynamic> m) async {
    if (!_ready) return;
    final t = toastText(m);
    final symbols = [for (final s in (m['symbols'] as List? ?? const [])) '$s'];
    final payload = jsonEncode({'scan': m['scan_id'], 'symbols': symbols});
    await _plugin.show(
      id: ++_id,
      title: t.title,
      body: t.body,
      payload: payload,
      notificationDetails: NotificationDetails(
        windows: WindowsNotificationDetails(
          actions: [
            WindowsAction(content: 'Open', arguments: 'open'),
            WindowsAction(content: 'Mute for today', arguments: 'mute'),
          ],
          audio: m['sound'] == false ? WindowsNotificationAudio.silent() : null,
        ),
      ),
    ).catchError((Object e) => debugPrint('notifications: $e'));
  }

  Future<void> _tapped(NotificationResponse r) async {
    if (r.actionId == 'mute') {
      await app.engine.post('/api/ps/alerts/mute', {}).catchError((_) => <String, dynamic>{});
      return;
    }
    Map p = const {};
    try {
      p = jsonDecode(r.payload ?? '{}') as Map;
    } catch (_) {}
    try {
      await windowManager.show();
      await windowManager.focus();
    } catch (_) {}
    AppPresence.instance.tray = false;
    final symbols = (p['symbols'] as List? ?? const []);
    openIntraday(p['scan'] as int?);
    if (symbols.length == 1) openStock('${symbols.first}');
  }
}

/// Today's alerts, behind the bell in the status bar (toasts missed while away are here).
Future<void> showTodaysAlerts(BuildContext context, AppState app, void Function(String) openStock) async {
  List alerts = const [];
  String? failed;
  try {
    alerts = (await app.engine.get('/api/ps/alerts'))['alerts'] as List? ?? const [];
  } catch (e) {
    failed = "Today's alerts could not be read: $e";
  }
  if (!context.mounted) return;
  await showDialog<void>(
    context: context,
    builder: (c) => AlertDialog(
      title: const Text("Today's alerts"),
      content: SizedBox(
        width: 520,
        child: alerts.isEmpty
            ? Text(failed ?? 'No intraday alerts today.')
            : ListView(shrinkWrap: true, children: [
                for (final a in alerts.cast<Map>())
                  ListTile(
                    dense: true,
                    title: Text('${a['line']}'),
                    subtitle: Text(DateTime.fromMillisecondsSinceEpoch(((a['t'] as num) * 1000).round()).toLocal().toString().substring(11, 16)),
                    onTap: () {
                      Navigator.pop(c);
                      openStock('${a['symbol']}');
                    },
                  ),
              ]),
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close'))],
    ),
  );
}
