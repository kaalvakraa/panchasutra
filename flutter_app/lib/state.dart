// The engine's status, read every few seconds and shared by every screen.
import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';

import 'api.dart';

class AppState extends ChangeNotifier {
  AppState(this.engine);
  final Engine engine;

  Map<String, dynamic> status = const {};
  String? error;
  Timer? _timer, _fast;
  bool _busy = false, _fastBusy = false;
  String _seen = '';
  bool _disposed = false;

  /// Tells the screens only when something they show changed, so a quiet poll rebuilds nothing.
  void _changed() {
    if (_disposed) return;          // a status answer that arrives after the app closed changes nothing
    final now = '${error ?? ''}|${jsonEncode(status)}';
    if (now == _seen) return;
    _seen = now;
    notifyListeners();
  }

  /// Bumped when a scan finishes, so the open screen reloads its results.
  final ValueNotifier<int> scansDone = ValueNotifier(0);
  Map<String, bool> _wasRunning = const {};

  void start() {
    refresh();
    _timer = Timer.periodic(const Duration(seconds: 3), (_) => refresh());
    // while something is in progress, move its progress bar every second (a small request)
    _fast = Timer.periodic(const Duration(seconds: 1), (_) => _progress());
  }

  List get jobs => status['jobs'] as List? ?? const [];

  Future<void> _progress() async {
    if (_busy || _fastBusy || jobs.isEmpty) return;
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
    try {
      final s = await engine.get('/api/ps/status');
      if (_disposed) return;
      final running = Map<String, bool>.from((s['running'] as Map?)?.map((k, v) => MapEntry('$k', v == true)) ?? {});
      if (_wasRunning.entries.any((e) => e.value && running[e.key] == false)) scansDone.value++;
      _wasRunning = running;
      status = s;
      error = null;
    } catch (e) {
      error = e.toString();
    } finally {
      _busy = false;
      _changed();
    }
  }

  bool running(String kind) => (status['running'] as Map?)?[kind] == true;
  Map<String, dynamic> get settings => Map<String, dynamic>.from(status['settings'] as Map? ?? {});

  /// "stream" or "poll": where the stock's latest price came from (empty without a broker).
  String? source(String symbol) => (status['sources'] as Map?)?[symbol] as String?;

  @override
  void dispose() {
    _disposed = true;
    _timer?.cancel();
    _fast?.cancel();
    scansDone.dispose();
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
