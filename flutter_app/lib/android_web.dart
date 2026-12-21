// The engine's web pages on Android: Market Lab (dashboard, Smart Money, Sector Map, Swing Lab, live prices and
// broker setup) and the stock chart window (every timeframe, drawing tools, indicators, Pine Script, the AI intraday
// suggestion, notes and Export PDF). On Windows the same pages show in Microsoft Edge WebView2 (market_lab.dart and
// stock_window.dart); here Android's own WebView shows them.
//
// The pages were made for a computer screen. "Desktop layout" draws them at computer width (1024 px), zoomed out, and lets you pinch to
// zoom; off, they fit the phone's width.
import 'dart:async';
import 'dart:convert';

import 'package:material_ui/material_ui.dart';
import 'package:webview_flutter/webview_flutter.dart';
import 'package:webview_flutter_android/webview_flutter_android.dart';

import 'api.dart';
import 'appearance.dart';
import 'host.dart';
import 'theme.dart';
import 'ui_state.dart';
import 'widgets.dart';

/// An address on the engine (this phone), as opposed to a broker's log-in page or any other site.
bool isEngineUrl(String url) {
  final u = Uri.tryParse(url);
  return u != null && (u.scheme == 'http' || u.scheme == 'about' || u.scheme == 'data' || u.scheme == 'blob') &&
      (u.host == '127.0.0.1' || u.host == 'localhost' || u.scheme != 'http');
}

/// One engine page in Android's WebView, with the settings both screens share.
class EnginePage {
  EnginePage({required this.onMessage, required this.desktop});

  /// Messages the page sends (the stock window's close, theme and saved-file messages).
  final void Function(Map<String, dynamic> m) onMessage;
  bool desktop;

  final controller = WebViewController();
  final loading = ValueNotifier<bool>(true);
  final error = ValueNotifier<String?>(null);
  final url = ValueNotifier<String>('');

  Future<void> setUp() async {
    final c = controller;
    await c.setJavaScriptMode(JavaScriptMode.unrestricted);
    await c.setBackgroundColor(Colors.transparent);
    await c.enableZoom(true);
    final p = c.platform;
    if (p is AndroidWebViewController) {
      await p.setUseWideViewPort(true);
      await p.setMediaPlaybackRequiresUserGesture(true);
    }
    await c.addJavaScriptChannel('PanchasutraHost', onMessageReceived: (m) {
      try {
        final j = jsonDecodeMap(m.message);
        if (j != null) onMessage(j);
      } catch (_) {}
    });
    await c.setNavigationDelegate(NavigationDelegate(
      onPageStarted: (_) {
        loading.value = true;
        error.value = null;
      },
      onPageFinished: (_) {
        loading.value = false;
        _applyLayout();
      },
      onUrlChange: (ch) => url.value = ch.url ?? url.value,
      onWebResourceError: (e) {
        if (e.isForMainFrame ?? true) error.value = 'The page did not load (${e.description}).';
      },
      // Pages of the engine open here. Anything else (a broker's log-in page, a news story, help) opens in your
      // browser, which sends broker log-ins back to the engine on this phone at 127.0.0.1:8810 as on a computer.
      onNavigationRequest: (r) {
        if (isEngineUrl(r.url)) return NavigationDecision.navigate;
        openLink(r.url);
        return NavigationDecision.prevent;
      },
    ));
  }

  /// Computer width (pinch to zoom) or the phone's own width.
  Future<void> _applyLayout() async {
    // Desktop: 1024 px wide, zoomed out to fit the screen at first (pinch to zoom in). Phone: the screen's width.
    final w = desktop ? "'width=1024, initial-scale='+s+', minimum-scale='+s" : "'width=device-width, initial-scale=1'";
    try {
      await controller.runJavaScript(
          "(function(){var s=Math.min(1,(screen.width||400)/1024).toFixed(3);var m=document.querySelector('meta[name=viewport]');"
          "if(!m){m=document.createElement('meta');m.name='viewport';document.head.appendChild(m);}m.setAttribute('content',$w);})()");
    } catch (_) {}
  }

  /// Switch the layout: Android's WebView takes a new page width only when the page loads, so it reloads.
  Future<void> setDesktop(bool on) async {
    desktop = on;
    await controller.reload();
  }

  Future<void> load(String address) => controller.loadRequest(Uri.parse(address));

  void dispose() {
    loading.dispose();
    error.dispose();
    url.dispose();
  }
}

Map<String, dynamic>? jsonDecodeMap(String text) {
  final j = jsonDecode(text);
  return j is Map ? Map<String, dynamic>.from(j) : null;
}

/// Market Lab as a section of the app on Android.
class AndroidLab extends StatefulWidget {
  const AndroidLab({super.key, required this.engine, this.path = '/'});
  final Engine engine;
  final String path;
  @override
  State<AndroidLab> createState() => _AndroidLabState();
}

class _AndroidLabState extends State<AndroidLab> {
  EnginePage? page;
  bool canBack = false;
  bool _shown = false;
  bool desktop = UiState.get<bool>('lab_desktop') ?? false;

  @override
  void initState() {
    super.initState();
    Appearance.dark.addListener(_restyle);
  }

  // The page loads the first time Market Lab is opened, not at start-up, so the scanner gets the phone first.
  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final shown = TickerMode.valuesOf(context).enabled;
    if (shown && !_shown && page == null) WidgetsBinding.instance.addPostFrameCallback((_) => _start());
    _shown = shown;
  }

  Future<void> _start() async {
    if (page != null || !mounted) return;
    final p = EnginePage(onMessage: (_) {}, desktop: desktop);
    setState(() => page = p);
    await p.setUp();
    p.url.addListener(() async {
      final uri = Uri.tryParse(p.url.value);
      if (uri != null && (uri.host == '127.0.0.1' || uri.host == 'localhost') && uri.path.endsWith('.html') && !uri.queryParameters.containsKey('code')) {
        UiState.set('lab_path', uri.hasQuery ? '${uri.path}?${uri.query}' : uri.path);
      }
      final b = await p.controller.canGoBack();
      if (mounted && b != canBack) setState(() => canBack = b);
    });
    final last = UiState.get<String>('lab_path');
    await p.load(await widget.engine.signedUrl(last != null && last.startsWith('/') && !last.startsWith('//') ? last : widget.path));
  }

  Future<void> _restyle() async {
    final c = page?.controller;
    if (c == null) return;
    await c.runJavaScript("localStorage.setItem('ml-theme', '${Appearance.dark.value ? 'dark' : 'light'}')");
    await c.reload();
  }

  Future<void> _home() async => page?.load(await widget.engine.signedUrl(widget.path));

  @override
  void dispose() {
    Appearance.dark.removeListener(_restyle);
    page?.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final p = page;
    final bar = Material(
      color: t.colorScheme.surfaceContainerLow,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 4),
        child: Row(children: [
          IconButton(tooltip: 'Back', onPressed: p != null && canBack ? p.controller.goBack : null, icon: const Icon(Icons.arrow_back)),
          IconButton(tooltip: 'Market Lab home', onPressed: p == null ? null : _home, icon: const Icon(Icons.home_outlined)),
          IconButton(tooltip: 'Reload', onPressed: p?.controller.reload, icon: const Icon(Icons.refresh)),
          const Spacer(),
          IconButton(
            tooltip: desktop ? 'Fit the phone\'s width' : 'Desktop layout (pinch to zoom)',
            isSelected: desktop,
            onPressed: () {
              setState(() => desktop = !desktop);
              UiState.set('lab_desktop', desktop);
              p?.setDesktop(desktop);
            },
            icon: const Icon(Icons.desktop_windows_outlined),
          ),
          IconButton(
            tooltip: 'Open in your browser',
            onPressed: () async => openLink(await widget.engine.signedUrl(widget.path)),
            icon: const Icon(Icons.open_in_new),
          ),
        ]),
      ),
    );
    return PopScope(
      canPop: !canBack,
      onPopInvokedWithResult: (popped, _) {
        if (!popped && canBack) p?.controller.goBack();
      },
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        bar,
        if (p != null) ...[
          SizedBox(
            height: 3,
            child: ValueListenableBuilder<bool>(valueListenable: p.loading, builder: (_, l, _) => l ? const LinearProgressIndicator() : const SizedBox()),
          ),
          Expanded(
            child: ValueListenableBuilder<String?>(
              valueListenable: p.error,
              builder: (_, e, _) => e != null
                  ? Message(e, error: true, onRetry: () => p.controller.reload())
                  : WebViewWidget(controller: p.controller),
            ),
          ),
        ] else
          const Expanded(child: Center(child: SizedBox(width: 220, child: LinearProgressIndicator()))),
      ]),
    );
  }
}

/// The stock chart window on Android: the whole screen, with a bar to reload, switch layout, open it in the browser
/// and close. Exported PDFs can be opened or shared from here.
class AndroidStockPage extends StatefulWidget {
  const AndroidStockPage({super.key, required this.engine, required this.symbol, required this.path, this.sub});
  final Engine engine;
  final String symbol, path;
  final String? sub;
  @override
  State<AndroidStockPage> createState() => _AndroidStockPageState();
}

class _AndroidStockPageState extends State<AndroidStockPage> {
  late final EnginePage page = EnginePage(onMessage: _message, desktop: UiState.get<bool>('stock_desktop') ?? false);
  bool ready = false;

  @override
  void initState() {
    super.initState();
    _start();
  }

  Future<void> _start() async {
    await page.setUp();
    if (mounted) setState(() => ready = true);
    await page.load(await widget.engine.signedUrl(widget.path));
  }

  void _message(Map<String, dynamic> m) {
    switch (m['type']) {
      case 'close':
        if (mounted) Navigator.of(context).maybePop();
      case 'theme':
        Appearance.chart = '${m['value']}';
      case 'file':
        final path = '${m['path'] ?? ''}';
        if (path.isEmpty || !mounted) return;
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Saved ${path.split('/').last}'),
          duration: const Duration(seconds: 10),
          action: SnackBarAction(label: 'Open', onPressed: () => Host.openFile(path)),
        ));
        unawaited(Future<void>.delayed(const Duration(milliseconds: 300), () {
          if (mounted) _offerShare(path);
        }));
    }
  }

  Future<void> _offerShare(String path) async {
    final share = await showModalBottomSheet<bool>(
      context: context,
      showDragHandle: true,
      builder: (c) => SafeArea(
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          ListTile(leading: const Icon(Icons.picture_as_pdf_outlined), title: Text(path.split('/').last), subtitle: const Text('Your trade note PDF is ready')),
          ListTile(leading: const Icon(Icons.open_in_new), title: const Text('Open'), onTap: () => Navigator.pop(c, false)),
          ListTile(leading: const Icon(Icons.share_outlined), title: const Text('Share or save'), onTap: () => Navigator.pop(c, true)),
        ]),
      ),
    );
    if (share == null) return;
    final ok = await Host.openFile(path, share: share);
    if (!ok && mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('No app on this phone can open a PDF. Share it to save it instead.')));
    }
  }

  @override
  void dispose() {
    page.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        titleSpacing: 0,
        title: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('${widget.symbol} chart', style: Theme.of(context).textTheme.titleMedium),
          if (widget.sub != null) Text(widget.sub!, maxLines: 1, overflow: TextOverflow.ellipsis, style: Theme.of(context).textTheme.bodySmall),
        ]),
        actions: [
          IconButton(
            tooltip: page.desktop ? 'Fit the phone\'s width' : 'Desktop layout (pinch to zoom)',
            isSelected: page.desktop,
            onPressed: () {
              setState(() => page.desktop = !page.desktop);
              UiState.set('stock_desktop', page.desktop);
              page.setDesktop(page.desktop);
            },
            icon: const Icon(Icons.desktop_windows_outlined),
          ),
          IconButton(tooltip: 'Reload', onPressed: () => page.controller.reload(), icon: const Icon(Icons.refresh)),
          IconButton(tooltip: 'Open in your browser', onPressed: () async => openLink(await widget.engine.signedUrl(widget.path)), icon: const Icon(Icons.open_in_new)),
        ],
      ),
      body: !ready
          ? const Center(child: SizedBox(width: 220, child: LinearProgressIndicator()))
          : Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              SizedBox(
                height: 3,
                child: ValueListenableBuilder<bool>(valueListenable: page.loading, builder: (_, l, _) => l ? const LinearProgressIndicator() : const SizedBox()),
              ),
              Expanded(
                child: ValueListenableBuilder<String?>(
                  valueListenable: page.error,
                  builder: (_, e, _) => e != null
                      ? Message(e, error: true, onRetry: () => page.controller.reload())
                      : ColoredBox(color: Palette.card, child: WebViewWidget(controller: page.controller)),
                ),
              ),
            ]),
    );
  }
}
