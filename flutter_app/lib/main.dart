// Panchasutra: the 28 Panchasutra screeners as a native app. The scans run in a separate background program
// (the engine); this app only shows the results, so it stays smooth while a scan runs.
import 'dart:ui';

import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'screens/connectors.dart';
import 'screens/filters.dart';
import 'screens/scan.dart';
import 'screens/score.dart';
import 'screens/settings.dart';
import 'state.dart';
import 'widgets.dart';

void main() => runApp(const PanchasutraApp());

class PanchasutraApp extends StatelessWidget {
  const PanchasutraApp({super.key, this.home});

  /// For tests: a screen to show in place of the start-up screen.
  final Widget? home;

  @override
  Widget build(BuildContext context) {
    ThemeData theme(Brightness b) => ThemeData(
          useMaterial3: true,
          colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF2856D8), brightness: b),
          visualDensity: VisualDensity.compact,
        );
    return MaterialApp(
      title: 'Panchasutra',
      debugShowCheckedModeBanner: false,
      theme: theme(Brightness.light),
      darkTheme: theme(Brightness.dark),
      themeMode: ThemeMode.dark,
      home: home ?? const StartUp(),
    );
  }
}

/// Finds or starts the engine, then shows the app.
class StartUp extends StatefulWidget {
  const StartUp({super.key});
  @override
  State<StartUp> createState() => _StartUpState();
}

class _StartUpState extends State<StartUp> {
  AppState? app;
  String step = 'Connecting to the scanner…';
  String? error;
  late final AppLifecycleListener _life;

  @override
  void initState() {
    super.initState();
    _life = AppLifecycleListener(onExitRequested: () async {
      app?.engine.stop();
      return AppExitResponse.exit;
    });
    connect();
  }

  @override
  void dispose() {
    _life.dispose();
    app?.engine.stop();
    app?.dispose();
    super.dispose();
  }

  Future<void> connect() async {
    setState(() {
      error = null;
      step = 'Connecting to the scanner…';
    });
    try {
      final e = await Engine.connect(progress: (s) {
        if (mounted) setState(() => step = s);
      });
      final a = AppState(e)..start();
      if (mounted) setState(() => app = a);
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  @override
  Widget build(BuildContext context) {
    if (app != null) return AppScope(state: app!, child: const Shell());
    return Scaffold(
      body: Center(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text('Panchasutra', style: Theme.of(context).textTheme.headlineMedium),
          const SizedBox(height: 24),
          if (error == null) ...[
            const SizedBox(width: 220, child: LinearProgressIndicator()),
            const SizedBox(height: 12),
            Text(step),
          ] else ...[
            SizedBox(width: 520, child: Text(error!, textAlign: TextAlign.center, style: TextStyle(color: Theme.of(context).colorScheme.error))),
            const SizedBox(height: 12),
            FilledButton(onPressed: connect, child: const Text('Try again')),
          ],
        ]),
      ),
    );
  }
}

class Shell extends StatefulWidget {
  const Shell({super.key});
  @override
  State<Shell> createState() => _ShellState();
}

class _ShellState extends State<Shell> {
  int tab = 0;

  static const _dests = [
    NavigationRailDestination(icon: Icon(Icons.emoji_events_outlined), selectedIcon: Icon(Icons.emoji_events), label: Text('Top 10')),
    NavigationRailDestination(icon: Icon(Icons.bolt_outlined), selectedIcon: Icon(Icons.bolt), label: Text('Intraday')),
    NavigationRailDestination(icon: Icon(Icons.nights_stay_outlined), selectedIcon: Icon(Icons.nights_stay), label: Text('End of day')),
    NavigationRailDestination(icon: Icon(Icons.filter_alt_outlined), selectedIcon: Icon(Icons.filter_alt), label: Text('28 filters')),
    NavigationRailDestination(icon: Icon(Icons.hub_outlined), selectedIcon: Icon(Icons.hub), label: Text('Connectors')),
    NavigationRailDestination(icon: Icon(Icons.settings_outlined), selectedIcon: Icon(Icons.settings), label: Text('Settings')),
  ];

  @override
  Widget build(BuildContext context) {
    // Each section is built once and kept, so switching between them is instant.
    return Scaffold(
      body: Column(children: [
        Expanded(
          child: Row(children: [
            NavigationRail(
              selectedIndex: tab,
              labelType: NavigationRailLabelType.all,
              onDestinationSelected: (i) => setState(() => tab = i),
              destinations: _dests,
            ),
            const VerticalDivider(width: 1),
            Expanded(
              child: IndexedStack(index: tab, children: const [
                ScoreScreen(),
                ScanScreen(kind: 'intraday'),
                ScanScreen(kind: 'eod'),
                FiltersScreen(),
                ConnectorsScreen(),
                SettingsScreen(),
              ]),
            ),
          ]),
        ),
        const StatusBar(),
      ]),
    );
  }
}

/// One line at the bottom: where prices come from, the next intraday scan, downloads and problems.
class StatusBar extends StatelessWidget {
  const StatusBar({super.key});

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final s = app.status;
    final data = (s['data'] as Map?) ?? const {};
    final bh = (s['broker_history'] as Map?) ?? const {};
    final x = (s['explainer'] as Map?) ?? const {};
    final parts = <String>[
      if ((s['source'] ?? '') != '') 'Prices: ${s['source']}',
      if (s['next_intraday'] != null) 'Next intraday scan ${s['next_intraday']}',
      if (data['bootstrap'] == 'running') '${data['progress']} (${data['done']} of ${data['total']})',
      if (bh['running'] == true) 'Downloading candles from your broker (${bh['filled']} of ${bh['wanted']})',
      if (x['training'] != null) 'Training the SHAP model: ${x['progress']}',
    ];
    final err = app.error ?? (s['error'] as String?);
    return Material(
      color: t.colorScheme.surfaceContainer,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
        child: Row(children: [
          Icon(Icons.circle, size: 10, color: app.error != null ? bearColor : bullColor),
          const SizedBox(width: 8),
          Expanded(
            child: Text(err ?? parts.join('   ·   '),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: t.textTheme.bodySmall?.copyWith(color: err != null ? t.colorScheme.error : null)),
          ),
        ]),
      ),
    );
  }
}
