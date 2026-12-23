// Panchasutra: the 28 Panchasutra screeners as a native app. The scans run in a separate background program
// (the engine); this app only shows the results, so it stays smooth while a scan runs.
import 'dart:ui';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'appearance.dart';
import 'first_run.dart';
import 'screens/connectors.dart';
import 'screens/filters.dart';
import 'screens/market_lab.dart';
import 'screens/models.dart';
import 'screens/paper.dart';
import 'screens/scan.dart';
import 'screens/score.dart';
import 'screens/health.dart';
import 'screens/settings.dart';
import 'scroll.dart';
import 'shortcuts.dart';
import 'stock_window.dart';
import 'alerts.dart';
import 'intraday_switch.dart';
import 'presence.dart';
import 'state.dart';
import 'theme.dart';
import 'tray.dart';
import 'ui_state.dart';
import 'widgets.dart';

void main() => runApp(const PanchasutraApp());

/// The app's navigator, so the tray can show its one-time notice over whatever screen is open.
final navigatorKey = GlobalKey<NavigatorState>();

class PanchasutraApp extends StatefulWidget {
  const PanchasutraApp({super.key, this.home});

  /// For tests: a screen to show in place of the start-up screen.
  final Widget? home;
  @override
  State<PanchasutraApp> createState() => _PanchasutraAppState();
}

class _PanchasutraAppState extends State<PanchasutraApp> {
  @override
  void initState() {
    super.initState();
    Appearance.theme.addListener(_restyle);
  }

  @override
  void dispose() {
    Appearance.theme.removeListener(_restyle);
    super.dispose();
  }

  /// Another theme: draw everything again in the new colours. Nothing is thrown away, so the engine stays
  /// connected and every screen keeps its place.
  void _restyle() {
    void visit(Element e) {
      e.markNeedsBuild();
      e.visitChildren(visit);
    }

    context.visitChildElements(visit);
    setState(() {});
  }

  @override
  Widget build(BuildContext context) {
    final theme = buildTheme();
    return MaterialApp(
      title: 'Panchasutra',
      navigatorKey: navigatorKey,
      debugShowCheckedModeBanner: false,
      theme: theme,
      darkTheme: theme,
      themeMode: Palette.isDark ? ThemeMode.dark : ThemeMode.light,
      home: widget.home ?? const StartUp(),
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
  AppTray? tray;
  String step = 'Connecting to the scanner';
  double fraction = 0;
  String? error;
  late final AppLifecycleListener _life;

  @override
  void initState() {
    super.initState();
    _life = AppLifecycleListener(
      onExitRequested: () async {
        // Windows asks this before the window closes, also when it only goes to the tray (tray.dart decides that, and
        // stops the scanner itself when the app really quits)
        if (!(tray?.decides ?? false)) app?.engine.stop();
        return AppExitResponse.exit;
      },
    );
    connect();
  }

  @override
  void dispose() {
    _life.dispose();
    tray?.dispose();
    app?.engine.stop();
    app?.dispose();
    super.dispose();
  }

  Future<void> connect() async {
    setState(() {
      error = null;
      step = 'Connecting to the scanner';
      fraction = 0;
    });
    try {
      final e = await Engine.connect(
        progress: (s, f) {
          if (mounted) setState(() => (step = s, fraction = f > fraction ? f : fraction));
        },
      );
      final a = AppState(e)..start();
      tray = AppTray(a, navigatorKey)..start();
      AppPresence.instance.start(e);                       // one visibility state for the screens, web views and engine
      AppPresence.value.addListener(() => a.hidden = !AppPresence.shown);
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
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Image.asset('assets/branding/logo_256.png', width: 160, height: 160, filterQuality: FilterQuality.medium),
            const SizedBox(height: 12),
            Text('Panchasutra', style: Theme.of(context).textTheme.headlineMedium),
            const SizedBox(height: 24),
            if (error == null) ...[
              SizedBox(
                width: 320,
                child: PercentBar(fraction: fraction, label: step),
              ),
            ] else ...[
              SizedBox(
                width: 520,
                child: Text(
                  error!,
                  textAlign: TextAlign.center,
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
              const SizedBox(height: 12),
              FilledButton(onPressed: connect, child: const Text('Try again')),
            ],
          ],
        ),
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
  // New installs open on Top 10 (Market Lab, the heaviest screen, is one click away); an existing install keeps the
  // section it was on, which was Market Lab when it never changed it.
  int tab = (UiState.get<int>('tab') ?? (UiState.get<bool>('setup_done') == true ? 0 : 1)).clamp(0, 9);

  /// The side bar's order. Sections keep their numbers (saved state, Ctrl+number); AI models, added later, is 9.
  static const _order = [0, 1, 2, 3, 9, 4, 5, 6, 7, 8];

  static const _dests = [
    NavigationRailDestination(icon: Icon(Icons.dashboard_outlined), selectedIcon: Icon(Icons.dashboard), label: Text('Market Lab')),
    NavigationRailDestination(icon: Icon(Icons.emoji_events_outlined), selectedIcon: Icon(Icons.emoji_events), label: Text('Top 10')),
    NavigationRailDestination(icon: Icon(Icons.bolt_outlined), selectedIcon: Icon(Icons.bolt), label: Text('Intraday')),
    NavigationRailDestination(icon: Icon(Icons.nights_stay_outlined), selectedIcon: Icon(Icons.nights_stay), label: Text('End of day')),
    NavigationRailDestination(icon: Icon(Icons.science_outlined), selectedIcon: Icon(Icons.science), label: Text('Paper trading')),
    NavigationRailDestination(icon: Icon(Icons.filter_alt_outlined), selectedIcon: Icon(Icons.filter_alt), label: Text('28 filters')),
    NavigationRailDestination(icon: Icon(Icons.hub_outlined), selectedIcon: Icon(Icons.hub), label: Text('Connectors')),
    NavigationRailDestination(icon: Icon(Icons.health_and_safety_outlined), selectedIcon: Icon(Icons.health_and_safety), label: Text('Health')),
    NavigationRailDestination(icon: Icon(Icons.settings_outlined), selectedIcon: Icon(Icons.settings), label: Text('Settings')),
    NavigationRailDestination(icon: Icon(Icons.psychology_outlined), selectedIcon: Icon(Icons.psychology), label: Text('AI models')),
  ];

  @override
  void initState() {
    super.initState();
    // the first time a rotation changed the theme: one line on how to change that
    if (Appearance.showRotationNote) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        Appearance.noteSeen();
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('A new theme each time you open Panchasutra. Change this in Settings → Appearance.'),
          duration: Duration(seconds: 8),
        ));
      });
    }
    // the first time the app opens: a one-time note if this build backs scripts up to the developer, then four short
    // setup steps (tests keep no ui_state file, so they skip both)
    if (UiState.file != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) async {
        if (!mounted) return;
        if (UiState.get<bool>('sharing_ack') != true) {
          try {
            final d = await AppScope.read(context).engine.get('/api/ps/changes');
            if (mounted && d['shared'] == true) await showSharingNotice(context);
          } catch (_) {}
        }
        if (mounted && UiState.get<bool>('setup_done') != true) {
          showFirstRun(context, openBroker: () => _go(8));
        }
      });
    }
  }

  Alerts? _alerts;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_alerts != null) return;
    final app = AppScope.read(context);
    _alerts = Alerts(
      app,
      openIntraday: (_) => _go(2),
      openStock: (s) => openStockWindow(context, s, sub: 'From an intraday alert'),
      onIntraday: () => tab == 2,
      banner: (m) {
        if (!mounted) return;
        final t = toastText(m);
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('${t.title}\n${t.body}'),
          duration: const Duration(seconds: 10),
          action: (m['symbols'] as List? ?? const []).length == 1
              ? SnackBarAction(label: 'Open', onPressed: () => openStockWindow(context, '${(m['symbols'] as List).first}'))
              : null,
        ));
      },
    )..start();
  }

  @override
  void dispose() {
    _alerts?.stop();
    super.dispose();
  }

  void _go(int i) {
    if (i != tab && i >= 0 && i < _dests.length) {
      setState(() => tab = i);
      UiState.set('tab', i);
    }
  }

  @override
  Widget build(BuildContext context) {
    // Each section is built once and kept, so switching between them is instant. Ctrl+1 to Ctrl+9 (and Ctrl+0) jump to a section.
    // Page Up, Page Down, Home, End and the arrows scroll the list under the mouse (or the section's main list)
    // when nothing that takes keys (a text box, the Top 10 list) has them.
    return CallbackShortcuts(
      bindings: {
        for (var i = 0; i < _dests.length && i < 9; i++) SingleActivator(LogicalKeyboardKey(LogicalKeyboardKey.digit1.keyId + i), control: true): () => _go(i),
        const SingleActivator(LogicalKeyboardKey.digit0, control: true): () => _go(9),
        const SingleActivator(LogicalKeyboardKey.keyK, control: true): () => showStockSearch(context),
      },
      child: Focus(
        autofocus: true,
        onKeyEvent: (_, ev) {
          if (ev is KeyDownEvent && ev.character == '?' && !typing()) {
            showShortcutSheet(context);
            return KeyEventResult.handled;
          }
          if ((ev is KeyDownEvent || ev is KeyRepeatEvent) && scrollKeys.contains(ev.logicalKey) && !HardwareKeyboard.instance.isControlPressed) {
            return ScrollAreaState.handleKey(ev.logicalKey) ? KeyEventResult.handled : KeyEventResult.ignored;
          }
          return KeyEventResult.ignored;
        },
        child: Scaffold(
          body: Column(
            children: [
              Expanded(
                child: Row(
                  children: [
                    // on a short window the sections scroll instead of running off the bottom
                    LayoutBuilder(
                      builder: (context, box) => SingleChildScrollView(
                        child: ConstrainedBox(
                          constraints: BoxConstraints(minHeight: box.maxHeight),
                          child: IntrinsicHeight(
                            child: NavigationRail(
                              selectedIndex: _order.indexOf(tab),
                              labelType: NavigationRailLabelType.all,
                              minWidth: 84,
                              groupAlignment: -1,
                              leading: const Padding(
                                padding: EdgeInsets.only(top: Gap.sm, bottom: Gap.md),
                                child: _Brand(),
                              ),
                              onDestinationSelected: (i) => _go(_order[i]),
                              destinations: [for (final i in _order) _dests[i]],
                            ),
                          ),
                        ),
                      ),
                    ),
                    const VerticalDivider(width: 1),
                    Expanded(
                      child: Column(
                        children: [
                          BrokerBanner(onOpenSettings: () => _go(8)),
                          Expanded(
                            child: IndexedStack(
                              index: tab,
                              children: [
                                for (final (i, w) in const <Widget>[
                                  MarketLabScreen(),
                                  ScoreScreen(),
                                  ScanScreen(kind: 'intraday'),
                                  ScanScreen(kind: 'eod'),
                                  PaperScreen(),
                                  FiltersScreen(),
                                  ConnectorsScreen(),
                                  HealthScreen(),
                                  SettingsScreen(),
                                  ModelsScreen(),
                                ].indexed)
                                  // a hidden section neither paints nor ticks its animations
                                  TickerMode(
                                    enabled: i == tab,
                                    child: RepaintBoundary(child: w),
                                  ),
                              ],
                            ),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              StatusBar(onTap: () => _go(7), onBell: () => showTodaysAlerts(context, AppScope.read(context), (s) => openStockWindow(context, s))),
            ],
          ),
        ),
      ),
    );
  }
}

/// The mark at the top of the side bar.
class _Brand extends StatelessWidget {
  const _Brand();

  @override
  Widget build(BuildContext context) => Tooltip(
    message: 'Panchasutra',
    // the logo's mark (the bull's head in its gold ring): at this size the full logo's text cannot be read
    child: Image.asset('assets/branding/mark_128.png', key: const Key('brand-mark'), width: 40, height: 40, filterQuality: FilterQuality.medium),
  );
}

/// Shown over every section when the chosen broker needs today's login, refused the keys, or its saved keys could
/// not be read on this computer. Until then prices come from Yahoo, about 15 minutes late.
class BrokerBanner extends StatelessWidget {
  const BrokerBanner({super.key, required this.onOpenSettings});
  final VoidCallback onOpenSettings;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final b = (app.status['broker'] as Map?) ?? const {};
    final name = '${b['name'] ?? 'Your broker'}';
    final state = '${b['state'] ?? ''}';
    final unreadable = (b['keys_unreadable'] as num? ?? 0) > 0;
    final second = [for (final x in (b['second'] as List? ?? const [])) '$x'].join(' and ');
    final String? text;
    if (b['mode'] == null || b['mode'] == 'free') {
      text = null;
    } else if (unreadable) {
      text = "$name's saved keys could not be read on this computer. Enter them again in Settings to get live prices.";
    } else if (state == 'login') {
      text = "$name needs today's login. Until then prices come from Yahoo, about 15 minutes late.";
    } else if (state == 'error') {
      text = "$name did not accept the connection${'${b['error'] ?? ''}'.isNotEmpty ? ': ${b['error']}' : ''}. Prices come from Yahoo for now.";
    } else if (second.isNotEmpty) {
      text = "$second can stream more stocks next to $name after today's login. Choose it in Settings and log in.";
    } else {
      text = null;
    }
    if (text == null) return const SizedBox.shrink();
    final t = Theme.of(context);
    return Material(
      color: Palette.warn.withValues(alpha: 0.12),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.sm),
        child: Row(
          children: [
            Icon(Icons.link_off, size: 18, color: Palette.warn),
            const SizedBox(width: Gap.sm),
            Expanded(child: Text(text, style: t.textTheme.bodyMedium)),
            const SizedBox(width: Gap.sm),
            TextButton(onPressed: onOpenSettings, child: Text((state == 'login' || second.isNotEmpty) && !unreadable ? 'Log in' : 'Open Settings')),
          ],
        ),
      ),
    );
  }
}

/// One line at the bottom: where prices come from, the next intraday scan, downloads and problems.
class StatusBar extends StatelessWidget {
  const StatusBar({super.key, this.onTap, this.onBell});

  /// Opens today's alerts.
  final VoidCallback? onBell;

  /// Opens Health.
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final s = app.status;
    final jobs = [for (final j in (s['jobs'] as List? ?? const [])) Map<String, dynamic>.from(j as Map)];
    final live = Map<String, dynamic>.from(s['live'] as Map? ?? const {});
    final lt = '${live['text'] ?? ''}';
    final p50 = live['p50'] is num ? ' · ${(live['p50'] as num).toStringAsFixed(1)} s' : '';
    final parts = <String>[
      if (lt.isNotEmpty) '$lt$p50' else if ((s['source'] ?? '') != '') 'Prices: ${s['source']}',
      if (s['next_intraday'] != null) 'next scan ${s['next_intraday']}',
    ];
    final err = app.error ?? (s['error'] as String?);
    return Material(
      color: t.colorScheme.surfaceContainer,
      shape: Border(top: BorderSide(color: Palette.border)),
      child: InkWell(
        onTap: onTap,
        child: Tooltip(
          message: 'Open Health: streams, request budgets and delays',
          child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: 6),
        child: Row(
          children: [
            Icon(Icons.circle, size: 10, color: app.error != null ? bearColor : bullColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                err ?? parts.join(' · '),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: t.textTheme.bodySmall?.copyWith(color: err != null ? t.colorScheme.error : null),
              ),
            ),
            const Padding(padding: EdgeInsets.only(left: 16), child: IntradaySwitch(dense: true)),
            IconButton(
              key: const Key('alerts-bell'),
              tooltip: "Today's alerts",
              iconSize: 16,
              visualDensity: VisualDensity.compact,
              constraints: const BoxConstraints(maxHeight: 24, maxWidth: 32),
              padding: EdgeInsets.zero,
              onPressed: onBell,
              icon: const Icon(Icons.notifications_none),
            ),
            if ((s['perf'] as Map?)?['step'] != null)
              Padding(
                padding: const EdgeInsets.only(left: 16),
                child: PerfStepLine(perf: Map<String, dynamic>.from(s['perf'] as Map), dense: true),
              ),
            for (final j in jobs.take(2))
              Flexible(
                child: Padding(
                  padding: const EdgeInsets.only(left: 16),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 440),
                    child: PercentBar(dense: true, fraction: (j['percent'] as num? ?? 0) / 100, label: '${j['label']} (${j['done']} of ${j['total']})'),
                  ),
                ),
              ),
            if (jobs.length > 2)
              Padding(
                padding: const EdgeInsets.only(left: 8),
                child: Text('+${jobs.length - 2} more', style: t.textTheme.bodySmall),
              ),
          ],
        ),
      ),
        ),
      ),
    );
  }
}
