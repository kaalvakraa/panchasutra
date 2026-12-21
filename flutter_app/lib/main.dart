// Panchasutra: the 28 Panchasutra screeners as a native app. The scans run in a separate background program
// (the engine); this app only shows the results, so it stays smooth while a scan runs.
import 'dart:ui';

import 'package:flutter/semantics.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'appearance.dart';
import 'first_run.dart';
import 'host.dart';
import 'screens/connectors.dart';
import 'screens/filters.dart';
import 'screens/market_lab.dart';
import 'screens/paper.dart';
import 'screens/scan.dart';
import 'screens/score.dart';
import 'screens/health.dart';
import 'screens/settings.dart';
import 'scroll.dart';
import 'shortcuts.dart';
import 'state.dart';
import 'theme.dart';
import 'tray.dart';
import 'ui_state.dart';
import 'widgets.dart';

/// Kept for the whole run when the walk-through asked for the accessibility tree.
SemanticsHandle? semanticsHandle;

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  await Host.init();          // Android: where the engine keeps its data (nothing to do on Windows)
  // the walk-through on an emulator finds buttons by their labels, from the accessibility tree
  if (Host.semantics) semanticsHandle = SemanticsBinding.instance.ensureSemantics();
  runApp(const PanchasutraApp());
}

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
    Appearance.dark.addListener(_restyle);
  }

  @override
  void dispose() {
    Appearance.dark.removeListener(_restyle);
    super.dispose();
  }

  /// Light to dark or back: draw everything again in the new colours. Nothing is thrown away, so the engine stays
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
      themeMode: Appearance.dark.value ? ThemeMode.dark : ThemeMode.light,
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
        app?.engine.stop();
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
  // a phone opens on Top 10 the first time; a computer on Market Lab
  int tab = (UiState.get<int>('tab') ?? (Host.isAndroid ? 1 : 0)).clamp(0, 8);
  final _phoneKey = GlobalKey<ScaffoldState>();
  final _stackKey = GlobalKey();   // keeps every section's state when a tablet turns between the two layouts

  /// Narrower than this (a phone, or a narrow window) the sections move from the side bar to a bottom bar and a menu.
  static const phoneWidth = 720.0;

  static const _labels = ['Market Lab', 'Top 10', 'Intraday', 'End of day', 'Paper trading', '28 filters', 'Connectors', 'Health', 'Settings'];
  static const _icons = [
    (Icons.dashboard_outlined, Icons.dashboard),
    (Icons.emoji_events_outlined, Icons.emoji_events),
    (Icons.bolt_outlined, Icons.bolt),
    (Icons.nights_stay_outlined, Icons.nights_stay),
    (Icons.science_outlined, Icons.science),
    (Icons.filter_alt_outlined, Icons.filter_alt),
    (Icons.hub_outlined, Icons.hub),
    (Icons.health_and_safety_outlined, Icons.health_and_safety),
    (Icons.settings_outlined, Icons.settings),
  ];

  /// The phone's bottom bar: the four sections used most, then More (the menu with every section).
  static const _bottom = [1, 2, 3, 4];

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
  ];

  @override
  void initState() {
    super.initState();
    // the first time the app opens: four short setup steps (tests keep no ui_state file, so they skip it)
    if (UiState.file != null && UiState.get<bool>('setup_done') != true) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) showFirstRun(context, openBroker: () => _go(8));
      });
    }
  }

  void _go(int i) {
    if (i != tab && i >= 0 && i < _dests.length) {
      setState(() => tab = i);
      UiState.set('tab', i);
    }
  }

  /// Every section, each built once and kept, so switching between them is instant.
  Widget _sections() => IndexedStack(
        key: _stackKey,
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
          ].indexed)
            // a hidden section neither paints nor ticks its animations
            TickerMode(
              enabled: i == tab,
              child: RepaintBoundary(child: w),
            ),
        ],
      );

  /// A phone: the section's name and stock search at the top, the main sections at the bottom, every section in
  /// the menu.
  Widget _phone(BuildContext context) {
    final t = Theme.of(context);
    final at = _bottom.indexOf(tab);
    // Back on a section other than Top 10 goes to Top 10 first (Market Lab's own pages handle Back themselves)
    return PopScope(
      canPop: tab == 0 || tab == 1,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && tab != 0 && tab != 1) _go(1);
      },
      child: Scaffold(
      key: _phoneKey,
      appBar: AppBar(
        toolbarHeight: 52,
        titleSpacing: 4,
        title: Text(_labels[tab]),
        actions: [
          IconButton(tooltip: 'Find a stock', onPressed: () => showStockSearch(context), icon: const Icon(Icons.search)),
        ],
      ),
      drawer: NavigationDrawer(
        selectedIndex: tab,
        onDestinationSelected: (i) {
          Navigator.of(context).pop();
          _go(i);
        },
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.lg, Gap.lg, Gap.md),
            child: Row(children: [
              const _Brand(),
              const SizedBox(width: Gap.md),
              Flexible(child: Text('Panchasutra', overflow: TextOverflow.ellipsis, style: t.textTheme.titleLarge)),
            ]),
          ),
          for (final (i, l) in _labels.indexed)
            NavigationDrawerDestination(icon: Icon(_icons[i].$1), selectedIcon: Icon(_icons[i].$2), label: Text(l)),
        ],
      ),
      body: SafeArea(
        top: false,
        child: Column(
          children: [
            BrokerBanner(onOpenSettings: () => _go(8)),
            Expanded(child: _sections()),
            StatusBar(onTap: () => _go(7)),
          ],
        ),
      ),
      bottomNavigationBar: NavigationBar(
        height: 64,
        labelBehavior: NavigationDestinationLabelBehavior.alwaysShow,
        selectedIndex: at < 0 ? _bottom.length : at,
        onDestinationSelected: (i) {
          if (i == _bottom.length) {
            _phoneKey.currentState?.openDrawer();
          } else {
            _go(_bottom[i]);
          }
        },
        destinations: [
          for (final i in _bottom)
            NavigationDestination(
              icon: Icon(_icons[i].$1),
              selectedIcon: Icon(_icons[i].$2),
              label: const {4: 'Paper', 3: 'EOD'}[i] ?? _labels[i],
            ),
          NavigationDestination(icon: const Icon(Icons.menu), label: at < 0 ? _labels[tab] : 'More', tooltip: 'Every section'),
        ],
      ),
    ));
  }

  @override
  Widget build(BuildContext context) {
    if (MediaQuery.sizeOf(context).width < phoneWidth) return _phone(context);
    // Each section is built once and kept, so switching between them is instant. Ctrl+1 to Ctrl+9 jump to a section.
    // Page Up, Page Down, Home, End and the arrows scroll the list under the mouse (or the section's main list)
    // when nothing that takes keys (a text box, the Top 10 list) has them.
    return CallbackShortcuts(
      bindings: {
        for (var i = 0; i < _dests.length && i < 9; i++) SingleActivator(LogicalKeyboardKey(LogicalKeyboardKey.digit1.keyId + i), control: true): () => _go(i),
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
                              selectedIndex: tab,
                              labelType: NavigationRailLabelType.all,
                              minWidth: 84,
                              groupAlignment: -1,
                              leading: const Padding(
                                padding: EdgeInsets.only(top: Gap.sm, bottom: Gap.md),
                                child: _Brand(),
                              ),
                              onDestinationSelected: _go,
                              destinations: _dests,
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
                          Expanded(child: _sections()),
                        ],
                      ),
                    ),
                  ],
                ),
              ),
              StatusBar(onTap: () => _go(7)),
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
    child: Container(
      width: 40,
      height: 40,
      alignment: Alignment.center,
      decoration: BoxDecoration(
        gradient: const LinearGradient(colors: [Color(0xFF2856D8), Color(0xFF7AA2FF)], begin: Alignment.topLeft, end: Alignment.bottomRight),
        borderRadius: BorderRadius.circular(Radii.md),
      ),
      child: const Text(
        'P5',
        style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15, color: Colors.white, letterSpacing: -0.5),
      ),
    ),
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
  const StatusBar({super.key, this.onTap});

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
    final narrow = MediaQuery.sizeOf(context).width < _ShellState.phoneWidth;   // a phone: one job at a time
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
            for (final j in jobs.take(narrow ? 1 : 2))
              Flexible(
                flex: narrow ? 2 : 1,
                child: Padding(
                  padding: EdgeInsets.only(left: narrow ? 8 : 16),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxWidth: 440),
                    child: PercentBar(dense: true, fraction: (j['percent'] as num? ?? 0) / 100, label: '${j['label']} (${j['done']} of ${j['total']})'),
                  ),
                ),
              ),
            if (jobs.length > (narrow ? 1 : 2))
              Padding(
                padding: const EdgeInsets.only(left: 8),
                child: Text('+${jobs.length - (narrow ? 1 : 2)}${narrow ? '' : ' more'}', style: t.textTheme.bodySmall),
              ),
          ],
        ),
      ),
        ),
      ),
    );
  }
}
