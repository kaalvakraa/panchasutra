// The stock window: Market Lab's chart for one stock (every timeframe, the smart-money layers, the trade systems and
// the AI intraday suggestion, your Pine Script indicators, your trade plan and notes with Export PDF, and the research
// note), opened from any stock the screeners found. It is the engine's /stock.html page in a WebView2 window over the
// app, as Market Lab's own pop-up is over its pages.
import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:webview_windows/webview_windows.dart';

import 'api.dart';
import 'presence.dart';
import 'appearance.dart';
import 'screens/market_lab.dart';
import 'state.dart';
import 'theme.dart';
import 'ui_state.dart';
import 'widgets.dart';

/// Opens the chart window for [symbol]. [sub] is the line under the name (which screener found it, for instance).
/// [tf] opens the chart on a timeframe: the scan's own ('5m', '15m', '1h', '1d'); the page's default otherwise.
Future<void> openStockWindow(BuildContext context, String symbol, {String? sub, String? strat, String? tf}) {
  final engine = AppScope.read(context).engine;   // dialogs sit above the app's scope, so the engine is handed over
  engine.post('/api/ps/live/focus', {'window': symbol}).catchError((_) => <String, dynamic>{});   // stream it first
  AppPresence.stockWindowsOpen.value++;                    // Market Lab underneath is suspended meanwhile
  return showDialog<void>(
    context: context,
    barrierColor: Colors.black.withValues(alpha: 0.55),
    builder: (_) => StockWindow(engine: engine, symbol: symbol, sub: sub, strat: strat, tf: tf),
  ).whenComplete(() {
    AppPresence.stockWindowsOpen.value = (AppPresence.stockWindowsOpen.value - 1).clamp(0, 99);
    engine.post('/api/ps/live/focus', {'window': null}).catchError((_) => <String, dynamic>{});
  });
}

/// The stock window's page on the engine (path and query; opened through a one-time sign-in code).
String stockWindowPath(String symbol, {String? sub, String? strat, String? tf}) {
  final t = tf == null ? null : (const {'1h': '60m', '60m': '60m'}[tf] ?? tf);   // the page calls the hourly chart 60m
  final q = <String, String>{'sym': symbol, 'theme': Appearance.chart, 'sub': ?sub, 'strat': ?strat, 'tf': ?t};
  return Uri(path: '/stock.html', queryParameters: q).toString();
}

class StockWindow extends StatefulWidget {
  const StockWindow({super.key, required this.engine, required this.symbol, this.sub, this.strat, this.tf});
  final Engine engine;
  final String symbol;

  /// The open window's WebView, for the automated click-through (integration test) only.
  @visibleForTesting
  static WebviewController? testController;
  final String? sub, strat, tf;
  @override
  State<StockWindow> createState() => _StockWindowState();
}

class _StockWindowState extends State<StockWindow> {
  WebviewController? web;
  final subs = <StreamSubscription<Object?>>[];
  bool loading = true;
  String? error;

  /// The window fills the app, or sits in a frame; remembered for next time.
  bool full = UiState.get<bool>('stockwin_full') ?? false;

  String get path => stockWindowPath(widget.symbol, sub: widget.sub, strat: widget.strat, tf: widget.tf);
  Future<String> signed() => widget.engine.signedUrl(path);

  @override
  void initState() {
    super.initState();
    AppPresence.value.addListener(_presence);
    Appearance.theme.addListener(_retheme);
    widget.engine.replaced.addListener(_signAgain);
    if (WebSetup.available) WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  void _retheme() => web?.executeScript(Appearance.script(follow: Appearance.chartFollows)).catchError((Object _) => null);

  /// Minimised, locked or in the tray: the page is suspended (its timers, its live candle and its drawing stop);
  /// back on screen it resumes and catches up.
  bool _awake = true;
  void _presence() {
    final c = web;
    final on = AppPresence.shown;
    if (c == null || on == _awake) return;
    _awake = on;
    webShow(c, on, 'stock window').then((_) => _signAgain());
  }

  int _signed = 0;                                       // the engine (its count) and the address the page is signed in to
  String _base = '';

  void _signAgain() {
    final c = web, e = widget.engine;
    if (c == null || !_awake || _signed == e.replaced.value) return;           // hidden: done when it is seen again
    _signed = e.replaced.value;
    final was = error == null ? _base : '';
    _base = e.base;
    if (error != null && mounted) setState(() => error = null);
    webSignAgain(e, was, path, script: c.executeScript, load: c.loadUrl).catchError((Object x) => debugPrint('stock window: could not sign in again: $x'));
  }

  Future<void> _start() async {
    final c = WebviewController();
    var up = false;
    try {
      await WebSetup.ensure();
      await c.initialize();
      up = true;
      subs.add(
        c.loadingState.listen((s) {
          if (mounted) setState(() => loading = s == LoadingState.loading);
        }),
      );
      subs.add(
        c.onLoadError.listen((e) {
          if (e == WebErrorStatus.WebErrorStatusOperationCanceled) return;      // another load took its place (Reload pressed twice)
          if (mounted) setState(() => error = 'The chart did not load ($e).');
        }),
      );
      subs.add(
        c.webMessage.listen((m) {
          // the page's ✕ button and the Escape key close the window
          final kind = m is Map ? m['type'] : (m is String ? m : null);
          if (kind == 'close' && mounted) Navigator.of(context).maybePop();
          if (kind == 'theme' && m is Map) {                // the page's own light or dark button: the chart stops following the app
            Appearance.chart = '${m['value']}';
            c.executeScript(Appearance.script(follow: false)).catchError((Object _) => null);
          }
        }),
      );
      await c.setBackgroundColor(Colors.transparent);
      await c.setPopupWindowPolicy(WebviewPopupWindowPolicy.deny);
      subs.add(c.loadingState.listen((s) {        // the app's theme once the page is in (unless the chart has its own)
        if (s == LoadingState.navigationCompleted) c.executeScript(Appearance.script(follow: Appearance.chartFollows)).catchError((Object _) => null);
      }));
      if (mounted) {
        final url = await signed();
        _signed = widget.engine.replaced.value;
        _base = widget.engine.base;
        await c.loadUrl(url);
      }
      if (!mounted) return _drop(c);              // closed before it was ready: nothing else would stop the page
      StockWindow.testController = c;
      setState(() => web = c);
      _presence();                                // minimised while it was loading: it rests like any other
    } catch (e) {
      if (up) _drop(c);
      if (mounted) {
        setState(() => error = 'Charts need Microsoft Edge WebView2. Windows 11 has it; some Windows 10 PCs do not. Install "WebView2 Runtime" from Microsoft, then restart Panchasutra. ($e)');
      }
    }
  }

  void _drop(WebviewController c) {
    for (final s in subs) {
      s.cancel();
    }
    subs.clear();
    c.dispose();
  }

  @override
  void dispose() {
    for (final s in subs) {
      s.cancel();
    }
    AppPresence.value.removeListener(_presence);
    Appearance.theme.removeListener(_retheme);
    widget.engine.replaced.removeListener(_signAgain);
    if (StockWindow.testController == web) StockWindow.testController = null;
    web?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final c = web;
    Widget body;
    if (!WebSetup.available) {
      body = Message('The chart window for ${widget.symbol} opens inside the app on Windows. Here, open it in your browser.', onRetry: () async => openLink(await signed()));
    } else if (error != null) {
      body = Message(
        error!,
        error: true,
        onRetry: () {
          setState(() => error = null);
          if (web == null) {
            _start();
          } else {
            signed().then(web!.loadUrl);
          }
        },
      );
    } else if (c == null) {
      body = const Center(child: SizedBox(width: 260, child: LinearProgressIndicator()));
    } else {
      body = Webview(c);
    }
    return Dialog(
      insetPadding: EdgeInsets.all(full ? 0 : Gap.xl),
      clipBehavior: Clip.antiAlias,
      backgroundColor: Palette.card,
      child: SizedBox.expand(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Material(
              color: t.colorScheme.surfaceContainerLow,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: 2),
                child: Row(
                  children: [
                    const Icon(Icons.candlestick_chart_outlined, size: 18),
                    const SizedBox(width: Gap.sm),
                    Text('${widget.symbol} chart', style: t.textTheme.titleSmall),
                    if (widget.sub != null) ...[
                      const SizedBox(width: Gap.sm),
                      Flexible(
                        child: Text(widget.sub!, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
                      ),
                    ],
                    const Spacer(),
                    IconButton(
                      tooltip: full ? 'Show in a frame' : 'Fill the window',
                      onPressed: () {
                        setState(() => full = !full);
                        UiState.set('stockwin_full', full);
                      },
                      icon: Icon(full ? Icons.fullscreen_exit : Icons.fullscreen, size: 18),
                    ),
                    IconButton(tooltip: 'Reload', onPressed: c?.reload, icon: const Icon(Icons.refresh, size: 18)),
                    TextButton.icon(onPressed: () async => openLink(await signed()), icon: const Icon(Icons.open_in_new, size: 16), label: const Text('Open in browser')),
                    IconButton(tooltip: 'Close the chart', onPressed: () => Navigator.of(context).maybePop(), icon: const Icon(Icons.close)),
                  ],
                ),
              ),
            ),
            SizedBox(height: 3, child: loading && error == null && c != null ? const LinearProgressIndicator() : null),
            Expanded(child: body),
          ],
        ),
      ),
    );
  }
}

/// A stock's name that opens its chart window when clicked.
class StockLink extends StatelessWidget {
  const StockLink(this.symbol, {super.key, this.sub, this.style, this.strat, this.tf});
  final String symbol;
  final String? sub, strat, tf;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) {
    return Tooltip(
      message: 'Open the chart of $symbol',
      child: InkWell(
        borderRadius: BorderRadius.circular(Radii.sm),
        onTap: () => openStockWindow(context, symbol, sub: sub, strat: strat, tf: tf),
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 2, vertical: 1),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(symbol, style: style),
              const SizedBox(width: 4),
              Icon(Icons.candlestick_chart_outlined, size: 14, color: Palette.accent),
            ],
          ),
        ),
      ),
    );
  }
}
