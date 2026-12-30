// The system tray icon (Windows): on a trading day, closing the window keeps the app running in the tray until the
// end-of-day scan has finished, so the evening scan still runs. A setting turns this off. Tray menu: Open, Run
// end-of-day now, Quit. The first time it happens, a one-line notice says why the app stays running.
import 'dart:async';
import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:screen_retriever/screen_retriever.dart' show screenRetriever;
import 'package:tray_manager/tray_manager.dart';
import 'package:window_manager/window_manager.dart';

import 'intraday_switch.dart';
import 'presence.dart';
import 'state.dart';
import 'ui_state.dart';

/// Can the user reach this window? At least a hand's width of its title bar must be on one of the screens (a second
/// monitor may have been unplugged since the place was saved).
bool onSomeScreen(Rect window, List<Rect> screens) => screens.any((s) {
      final bar = Rect.fromLTWH(window.left, window.top, window.width, 32).intersect(s);
      return bar.width >= 120 && bar.height >= 16;
    });

/// The smallest window (smaller than this the lists have no room), and whether a saved size is one to go back to. A little
/// under it counts too: sizes are rounded on a scaled display.
const smallestWindow = Size(880, 480);
bool sensibleSize(double w, double h) => w >= smallestWindow.width - 8 && h >= smallestWindow.height - 8;

class AppTray with WindowListener, TrayListener {
  AppTray(this.app, this.navigator);
  final AppState app;
  final GlobalKey<NavigatorState> navigator;
  Timer? _watch;
  bool _hidden = false, _quitting = false;

  /// The tray is running, so [onWindowClose] decides whether closing the window quits the app (and stops the scanner).
  bool decides = false;
  static bool get supported => Platform.isWindows && !Platform.environment.containsKey('FLUTTER_TEST');

  Future<void> start() async {
    if (!supported) return;
    try {
      await windowManager.ensureInitialized();
      await windowManager.setPreventClose(true);
      await windowManager.setMinimumSize(smallestWindow);
      decides = true;
      await _restoreBounds();
      windowManager.addListener(this);
      trayManager.addListener(this);
      await trayManager.setIcon('assets/tray_icon.ico');
      await trayManager.setToolTip('Panchasutra');
      await _menu();
      app.addListener(_menuIfChanged);
    } catch (_) {
      // no tray on this system: closing the window simply quits
      decides = false;
      try {
        await windowManager.setPreventClose(false);
      } catch (_) {}
    }
  }

  bool? _menuOn;

  /// The tray menu, with the intraday scanning switch as it is now.
  Future<void> _menu() async {
    _menuOn = intradayOn(app);
    await trayManager.setContextMenu(Menu(items: [
      MenuItem(key: 'open', label: 'Open'),
      MenuItem.checkbox(key: 'intraday', label: 'Intraday scanning', checked: _menuOn),
      MenuItem(key: 'eod', label: 'Run end-of-day now'),
      MenuItem.separator(),
      MenuItem(key: 'quit', label: 'Quit'),
    ]));
  }

  void _menuIfChanged() {
    if (intradayOn(app) != _menuOn) _menu().catchError((Object _) {});
  }

  /// Put the window back where it was last time, if that place is still on a screen of a sensible size.
  Future<void> _restoreBounds() async {
    final b = UiState.get<Map>('window');
    if (b == null) return;
    final w = (b['w'] as num?)?.toDouble(), h = (b['h'] as num?)?.toDouble();
    final x = (b['x'] as num?)?.toDouble(), y = (b['y'] as num?)?.toDouble();
    if (w == null || h == null || !sensibleSize(w, h)) return;
    await windowManager.setSize(Size(w, h));
    if (x != null && y != null) {
      final screens = [
        for (final d in await screenRetriever.getAllDisplays()) (d.visiblePosition ?? Offset.zero) & (d.visibleSize ?? d.size),
      ];
      if (onSomeScreen(Rect.fromLTWH(x, y, w, h), screens)) {
        await windowManager.setPosition(Offset(x, y));
      } else {
        await windowManager.center();
      }
    }
    if (b['max'] == true) await windowManager.maximize();
  }

  Future<void> _saveBounds() async {
    try {
      final r = await windowManager.getBounds();
      UiState.set('window', {'x': r.left, 'y': r.top, 'w': r.width, 'h': r.height, 'max': await windowManager.isMaximized()});
    } catch (_) {}
  }

  @override
  void onWindowResized() => _saveBounds();

  @override
  void onWindowMoved() => _saveBounds();

  @override
  void onWindowMaximize() => _saveBounds();

  @override
  void onWindowUnmaximize() => _saveBounds();

  Map<String, dynamic> get _today => Map<String, dynamic>.from(app.status['today'] as Map? ?? const {});

  /// Stay in the tray: on a trading day, before today's end-of-day scan is saved, when the setting is on.
  bool get _stay => app.settings['tray_until_eod'] != false && _today['trading_day'] == true && _today['eod_done'] != true;

  @override
  Future<void> onWindowClose() async {
    if (_asking) return;                       // the notice is on screen already
    _asking = true;
    try {
      await app.latest();                      // the setting may have been changed a moment ago
      if (!_stay) return await _quit();
      await _toTray();
    } finally {
      _asking = false;
    }
  }

  bool _asking = false;

  Future<void> _toTray() async {
    if (app.settings['tray_notice_seen'] != true) {
      final ctx = navigator.currentContext;
      if (ctx != null) {
        await showDialog<void>(
          context: ctx,
          builder: (c) => AlertDialog(
            content: const Text('Panchasutra keeps running in the tray until today\'s end-of-day scan finishes, then closes by itself. '
                'Right-click the tray icon to open it again or quit now.'),
            actions: [FilledButton(onPressed: () => Navigator.pop(c), child: const Text('OK'))],
          ),
        );
      }
      app.engine.post('/api/ps/settings', {'tray_notice_seen': true}).catchError((_) => <String, dynamic>{});
    }
    await windowManager.hide();
    _hidden = true;
    AppPresence.instance.tray = true;
    _watch ??= Timer.periodic(const Duration(seconds: 30), (_) {
      if (_hidden && !_stay) _quit();
    });
  }

  @override
  void onTrayIconMouseDown() => _open();

  @override
  void onTrayIconRightMouseDown() => trayManager.popUpContextMenu();

  @override
  void onTrayMenuItemClick(MenuItem menuItem) {
    switch (menuItem.key) {
      case 'open':
        _open();
      case 'intraday':
        setIntraday(app, !intradayOn(app));
      case 'eod':
        app.engine.post('/api/ps/run', {'kind': 'eod'}).catchError((_) => <String, dynamic>{});
      case 'quit':
        _quit();
    }
  }

  Future<void> _open() async {
    _hidden = false;
    AppPresence.instance.tray = false;
    await windowManager.show();
    await windowManager.focus();
  }

  Future<void> _quit() async {
    if (_quitting) return;
    _quitting = true;
    _watch?.cancel();
    Timer(const Duration(seconds: 4), () => exit(0));       // whatever is not put away by then is left: the app must be gone
    try {
      await windowManager.hide();          // gone at once; what is left to put away is done out of sight
    } catch (_) {}
    UiState.flush();
    app.engine.stop();
    try {
      await trayManager.destroy();
    } catch (_) {}
    try {
      await windowManager.setPreventClose(false);
    } catch (_) {}
    try {
      await windowManager.destroy();
    } catch (_) {
      exit(0);                                   // hidden and with nothing left to do: never stay behind
    }
  }

  void dispose() {
    _watch?.cancel();
    if (!supported) return;
    windowManager.removeListener(this);
    trayManager.removeListener(this);
  }
}
