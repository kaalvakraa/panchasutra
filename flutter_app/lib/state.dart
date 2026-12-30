// The engine's status, shared by every screen. It arrives as it changes on the engine's events channel
// (/api/ps/events); a poll is only the fallback: every 3 s while that channel is down and the window is on screen,
// every 30 s otherwise.
import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import 'api.dart';

class AppState extends ChangeNotifier {
  AppState(this.engine);
  final Engine engine;

  Map<String, dynamic> status = const {};
  String? error;
  Timer? _timer, _fast, _retryEvents;
  StreamSubscription<Map<String, dynamic>>? _events;
  bool _eventsUp = false, _hidden = false;
  bool _busy = false, _fastBusy = false;

  /// The last event from the engine (a scan finished, new hits, a paper trade filled), for whoever wants it.
  final ValueNotifier<Map<String, dynamic>?> lastEvent = ValueNotifier(null);

  /// True while the status arrives on the events channel (the poll is then only a slow fallback).
  bool get pushed => _eventsUp;
  String _seen = '';
  bool _disposed = false;

  /// Tells the screens only when something they show changed, so a quiet poll rebuilds nothing.
  void _changed() {
    if (_disposed) return;          // a status answer that arrives after the app closed changes nothing
    final src = status['sources'];
    if (src is Map && jsonEncode(src) != jsonEncode(sources.value)) sources.value = src;
    // what the screens show, without the parts that change on every poll and that no screen reads from here
    final quiet = Map<String, dynamic>.from(status)..remove('sources');
    final live = quiet['live'];
    if (live is Map) quiet['live'] = Map<String, dynamic>.from(live)..remove('p50');
    final now = '${error ?? ''}|${jsonEncode(quiet)}';
    if (now == _seen) return;
    _seen = now;
    notifyListeners();
  }

  /// Bumped when a scan finishes, so the open screen reloads its results.
  final ValueNotifier<int> scansDone = ValueNotifier(0);
  Map<String, bool> _wasRunning = const {};

  void start() {
    refresh();
    _poll();
    // while something is in progress, move its progress bar every second (a small request)
    _fast = Timer.periodic(const Duration(seconds: 1), (_) => _progress());
    _openEvents();
  }

  /// The window is minimised or in the tray (or shown again): poll less, and no progress bar to move.
  set hidden(bool on) {
    if (on == _hidden) return;
    _hidden = on;
    _poll();
    if (!on) refresh();
  }

  void _poll() {
    if (_disposed) return;
    _timer?.cancel();
    final secs = (_eventsUp || _hidden) ? 30 : 3;
    _timer = Timer.periodic(Duration(seconds: secs), (_) => refresh());
  }

  void _openEvents() {
    if (_disposed) return;
    _events?.cancel();
    _events = engine.events('/api/ps/events').listen((m) {
      if (!_eventsUp) {
        _eventsUp = true;
        _poll();
      }
      final kind = m['_event'];
      if (kind == 'status') {
        final s = Map<String, dynamic>.from(m)..remove('_event');
        final full = s.remove('full') == true;
        _apply(full ? s : {...status, ...s});
      } else {
        if (kind == 'scan_done' && m['carried'] != null) scansDone.value++;   // a carried scan sets no "running"
        lastEvent.value = m;
      }
    }, onError: (Object _) => _eventsDown(), onDone: _eventsDown, cancelOnError: true);
  }

  void _eventsDown() {
    _eventsUp = false;
    _events = null;
    if (_disposed) return;
    _poll();
    _retryEvents?.cancel();
    _retryEvents = Timer(const Duration(seconds: 30), _openEvents);
  }

  int _news = 0;                  // counts the statuses taken in, so a slow answer cannot put back an older one

  void _apply(Map<String, dynamic> s) {
    _news++;
    final running = Map<String, bool>.from((s['running'] as Map?)?.map((k, v) => MapEntry('$k', v == true)) ?? {});
    if (_wasRunning.entries.any((e) => e.value && running[e.key] == false)) scansDone.value++;
    _wasRunning = running;
    status = s;
    error = null;
    _changed();
  }

  List get jobs => status['jobs'] as List? ?? const [];

  Future<void> _progress() async {
    if (_busy || _fastBusy || _hidden || jobs.isEmpty) return;
    _fastBusy = true;
    try {
      final p = await engine.get('/api/ps/progress');
      status = {...status, 'jobs': p['jobs']};
      _changed();
    } catch (_) {
    } finally {
      _fastBusy = false;
    }
  }

  Future<void> refresh() async {
    if (_busy) return;
    _busy = true;
    final before = _news;
    try {
      final s = await engine.get('/api/ps/status');
      if (_disposed || _news != before) return;       // the events channel brought a newer one meanwhile
      _apply(s);
    } catch (e) {
      error = e.toString();
    } finally {
      _busy = false;
      _changed();
    }
  }

  /// The status as it is now, for a decision that cannot wait for the next one (closing the window). Gives up soon: the
  /// last known one is used then.
  Future<void> latest() async {
    try {
      final s = await engine.get('/api/ps/status').timeout(const Duration(milliseconds: 1500));
      if (!_disposed) _apply(s);
    } catch (_) {}
  }

  bool running(String kind) => (status['running'] as Map?)?[kind] == true;
  Map<String, dynamic> get settings => Map<String, dynamic>.from(status['settings'] as Map? ?? {});

  /// "stream" or "poll": where the stock's latest price came from (empty without a broker).
  String? source(String symbol) => (sources.value)[symbol] as String?;

  /// The sources on their own: they change every few seconds, and only the small source pills need them, so a
  /// change in them does not rebuild every screen (the status compared for that leaves them out).
  final ValueNotifier<Map> sources = ValueNotifier(const {});

  @override
  void dispose() {
    _disposed = true;
    _timer?.cancel();
    _fast?.cancel();
    _retryEvents?.cancel();
    _events?.cancel();
    scansDone.dispose();
    lastEvent.dispose();
    sources.dispose();
    super.dispose();
  }
}

/// Gives every screen the AppState without passing it down by hand.
class AppScope extends InheritedNotifier<AppState> {
  const AppScope({super.key, required AppState state, required super.child}) : super(notifier: state);

  static AppState of(BuildContext context) => context.dependOnInheritedWidgetOfExactType<AppScope>()!.notifier!;

  /// The state without rebuilding when the status changes.
  static AppState read(BuildContext context) => context.getInheritedWidgetOfExactType<AppScope>()!.notifier!;
}
