// Market Lab: every page of the original Market Lab (dashboard, Smart Money, Sector Map, Swing Lab, live prices
// and broker setup), shown unchanged inside the app through Microsoft Edge WebView2. The pages come from the
// engine at http://127.0.0.1:8810/, exactly as they did in the browser version.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:material_ui/material_ui.dart';
import 'package:webview_windows/webview_windows.dart';

import '../api.dart';
import '../appearance.dart';
import '../presence.dart';
import '../search_bar.dart';
import '../state.dart';
import '../ui_state.dart';
import '../widgets.dart';

/// WebView2, shared by Market Lab and the stock window.
/// Suspend or resume a page viewer, and tell the page (inside the app's WebView2 `document.hidden` never changes,
/// so web/polish.js listens for __psHidden to stop its timers, streams and drawing loops). Failures are logged:
/// WebView2 refuses to suspend a viewer it still thinks is visible.
Future<void> webShow(WebviewController c, bool on, String what) async {
  try {
    if (on) await c.resume();
    await c.executeScript('window.__psHidden && window.__psHidden(${on ? 'false' : 'true'})');
    if (!on) await c.suspend();
  } catch (e) {
    debugPrint('$what: could not ${on ? 'resume' : 'suspend'} the page viewer: $e');
  }
}

/// The engine was started again: its pages' old key is refused, and what they show would stand still. Sign an open page in
/// again: in place when the address is the same (nothing typed in it is lost), else by loading [path] from the new one.
Future<void> webSignAgain(Engine engine, String was, String path, {required Future<void> Function(String) script, required Future<void> Function(String) load}) async {
  if (engine.base == was) {
    await script('fetch(${jsonEncode(await engine.signedUrl('/favicon.ico'))}).catch(() => {})');
  } else {
    await load(await engine.signedUrl(path));
  }
}

class WebSetup {
  /// The page viewer is a Windows-only native view; widget tests have no such view, so they skip it.
  static bool get available => Platform.isWindows && !Platform.environment.containsKey('FLUTTER_TEST');
  static bool _ready = false;

  /// Set up once per app run, with its data next to the engine's.
  static Future<void> ensure() async {
    if (_ready) return;
    _ready = true;
    final dir = Directory('${Engine.dataDir().path}${Platform.pathSeparator}webview')..createSync(recursive: true);
    await WebviewController.initializeEnvironment(userDataPath: dir.path);
  }
}

/// The Market Lab page to open next time, from an address the viewer went to; null for one that is not to be remembered
/// (a sign-in link, a chart, another site). The dashboard itself is "/".
String? labPage(Uri uri) {
  if (uri.host != '127.0.0.1' && uri.host != 'localhost') return null;
  if (uri.queryParameters.containsKey('code') || uri.path == '/stock.html') return null;
  if (uri.path != '/' && !uri.path.endsWith('.html')) return null;
  return uri.hasQuery ? '${uri.path}?${uri.query}' : uri.path;
}

class MarketLabScreen extends StatefulWidget {
  const MarketLabScreen({super.key, this.path = '/'});
  final String path;
  @override
  State<MarketLabScreen> createState() => _MarketLabScreenState();
}

class _MarketLabScreenState extends State<MarketLabScreen> {
  late final AppState app = AppScope.read(context);
  WebviewController? web;
  final List<StreamSubscription<Object?>> subs = [];
  bool loading = false, canBack = false, canForward = false;
  String? error;

  static bool get useWebView => WebSetup.available;

  /// Settings changed light or dark: Market Lab's pages keep their own copy of the choice, so tell them and reload.
  Future<void> _restyle() async {
    final c = web;
    if (c == null) return;
    await c.executeScript("localStorage.setItem('ml-theme', '${Appearance.dark.value ? 'dark' : 'light'}')");
    await c.executeScript(Appearance.script());       // the app's theme, kept by the page for its next loads too
    await c.reload();
  }

  String get home => '${app.engine.base}${widget.path}';


  @override
  void initState() {
    super.initState();
    Appearance.theme.addListener(_restyle);
    AppPresence.value.addListener(_update);
    AppPresence.stockWindowsOpen.addListener(_update);
    app.engine.replaced.addListener(_signAgain);
    if (useWebView) WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  /// The page in use, or the one of last time.
  String get _page {
    final last = UiState.get<String>('lab_path');
    return last != null && last.startsWith('/') && !last.startsWith('//') ? last : widget.path;
  }

  int _signed = 0;                                       // the engine (its count) and the address the page is signed in to
  String _base = '';

  void _signAgain() {
    final c = web, e = app.engine;
    if (c == null || !_shown || _signed == e.replaced.value) return;           // hidden: done when it is seen again
    _signed = e.replaced.value;
    final was = error == null ? _base : '';
    _base = e.base;
    if (error != null && mounted) setState(() => error = null);
    webSignAgain(e, was, _page, script: c.executeScript, load: c.loadUrl).catchError((Object x) => debugPrint('Market Lab: could not sign in again: $x'));
  }

  Future<void> _start() async {
    try {
      await WebSetup.ensure();
      final c = WebviewController();
      await c.initialize();
      subs.add(c.loadingState.listen((s) {
        if (mounted) setState(() => loading = s == LoadingState.loading);
      }));
      subs.add(c.historyChanged.listen((h) {
        if (mounted) setState(() => (canBack = h.canGoBack, canForward = h.canGoForward));
      }));
      subs.add(c.onLoadError.listen((e) {
        if (e == WebErrorStatus.WebErrorStatusOperationCanceled) return;        // another load took its place (a new theme, Reload)
        if (mounted) setState(() => error = 'The page did not load ($e).');
      }));
      // broker log-in pages open in their own window, as they did in the browser
      await c.setPopupWindowPolicy(WebviewPopupWindowPolicy.allow);
      await c.setBackgroundColor(Colors.transparent);
      // remember the Market Lab page in use, and open on it next time (pages of this app only, never a sign-in link)
      subs.add(c.url.listen((u) {
        final uri = Uri.tryParse(u);
        final page = uri == null ? null : labPage(uri);
        if (page != null) UiState.set('lab_path', page);
      }));
      final signed = await app.engine.signedUrl(_page);
      _signed = app.engine.replaced.value;
      _base = app.engine.base;
      await c.loadUrl(signed);
      subs.add(c.loadingState.listen((s) {
        if (s == LoadingState.navigationCompleted) c.executeScript(Appearance.script()).catchError((Object _) => null);
      }));
      if (mounted) setState(() => web = c);
      if (!_shown) await webShow(c, false, 'Market Lab');
    } catch (e) {
      if (mounted) {
        setState(() => error = 'Market Lab needs Microsoft Edge WebView2. Windows 11 has it; some Windows 10 PCs do not. '
            'Install "WebView2 Runtime" from Microsoft, then restart Panchasutra. ($e)');
      }
    }
  }

  /// Market Lab sits in a stack with the other sections. While another section is in front, the window is
  /// minimised, locked or in the tray, or a stock window covers it, the page viewer is suspended (its timers and
  /// polls stop, and it uses no processor time); it resumes when Market Lab can be seen again.
  bool _shown = true, _front = true, _paused = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _front = TickerMode.valuesOf(context).enabled;
    // the watchdog's last step (the app kept using too much processor even in Light): Market Lab waits, with a Resume
    _paused = (AppScope.of(context).status['perf'] as Map?)?['step'] == 'light+cap';
    _update();
  }

  void _update() {
    final shown = _front && !_paused && AppPresence.shown && AppPresence.stockWindowsOpen.value == 0;
    AppPresence.instance.lab = _front && AppPresence.shown;     // the engine keeps Market Lab's analytics running meanwhile
    if (shown == _shown) return;
    _shown = shown;
    final c = web;
    if (c != null) webShow(c, shown, 'Market Lab').then((_) => _signAgain());
  }

  @override
  void dispose() {
    Appearance.theme.removeListener(_restyle);
    AppPresence.value.removeListener(_update);
    AppPresence.stockWindowsOpen.removeListener(_update);
    app.engine.replaced.removeListener(_signAgain);
    for (final s in subs) {
      s.cancel();
    }
    web?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final c = web;
    final bar = Material(
      color: t.colorScheme.surfaceContainerLow,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        child: Row(children: [
          IconButton(tooltip: 'Back', onPressed: c != null && canBack ? c.goBack : null, icon: const Icon(Icons.arrow_back)),
          IconButton(tooltip: 'Forward', onPressed: c != null && canForward ? c.goForward : null, icon: const Icon(Icons.arrow_forward)),
          IconButton(tooltip: 'Market Lab home', onPressed: c == null ? null : () async => c.loadUrl(await app.engine.signedUrl(widget.path)), icon: const Icon(Icons.home_outlined)),
          IconButton(tooltip: 'Reload', onPressed: c?.reload, icon: const Icon(Icons.refresh)),
          const SizedBox(width: 8),
          Text('Market Lab', style: t.textTheme.titleSmall),
          const SizedBox(width: 16),
          Expanded(
            child: Align(
              alignment: Alignment.centerLeft,
              child: ConstrainedBox(constraints: const BoxConstraints(maxWidth: 460), child: const StockSearchBar()),
            ),
          ),
          const SizedBox(width: 8),
          TextButton.icon(onPressed: () async => openLink(await app.engine.signedUrl(widget.path)), icon: const Icon(Icons.open_in_new, size: 16), label: const Text('Open in browser')),
        ]),
      ),
    );
    Widget body;
    if (!useWebView) {
      body = Message('Market Lab opens inside the app on Windows. Here, open it in your browser.', onRetry: () async => openLink(await app.engine.signedUrl(widget.path)));
    } else if (error != null) {
      body = Message(error!, error: true, onRetry: () {
        setState(() => error = null);
        if (web == null) {
          _start();
        } else {
          app.engine.signedUrl(widget.path).then(web!.loadUrl);
        }
      });
    } else if (c == null) {
      body = const Center(child: SizedBox(width: 260, child: LinearProgressIndicator()));
    } else {
      body = Webview(c, glide: true);
    }
    if (_paused) {
      body = Stack(children: [
        Positioned.fill(child: body),
        Positioned.fill(
          child: ColoredBox(
            color: t.colorScheme.surface.withValues(alpha: 0.85),
            child: Center(
              child: Card(
                child: Padding(
                  padding: const EdgeInsets.all(20),
                  child: Column(mainAxisSize: MainAxisSize.min, children: [
                    Text('Paused to save processor', style: t.textTheme.titleMedium),
                    const SizedBox(height: 6),
                    Text('The app kept using too much of the computer, so Market Lab waits for now.', style: t.textTheme.bodySmall),
                    const SizedBox(height: 12),
                    FilledButton(
                      onPressed: () async {
                        final a = AppScope.read(context);
                        await a.engine.post('/api/ps/perf/undo', {}).catchError((_) => <String, dynamic>{});
                        await a.refresh();
                      },
                      child: const Text('Resume'),
                    ),
                  ]),
                ),
              ),
            ),
          ),
        ),
      ]);
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      bar,
      SizedBox(height: 3, child: loading && error == null && c != null ? const LinearProgressIndicator() : null),
      Expanded(child: body),
    ]);
  }
}
