// The PDF of the user's calls: choose which, then one of the engine's pages (web/callspdf.html) draws them in a small
// WebView2, one page at a time, while the rest of the app goes on.
import 'dart:async';

import 'package:material_ui/material_ui.dart';
import 'package:webview_windows/webview_windows.dart';

import '../appearance.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../widgets.dart';
import 'calls_table.dart';
import 'market_lab.dart';

/// Asks which calls go into the PDF and makes it. [kind] is the list on screen: "eod", "intraday" or "combined" (both).
Future<void> showCallsExport(BuildContext context, {String kind = 'combined'}) {
  final app = AppScope.read(context);
  return showDialog<void>(context: context, barrierDismissible: false, builder: (_) => AppScope(state: app, child: CallsExport(kind: kind)));
}

class CallsExport extends StatefulWidget {
  const CallsExport({super.key, this.kind = 'combined'});
  final String kind;
  @override
  State<CallsExport> createState() => _CallsExportState();
}

class _CallsExportState extends State<CallsExport> {
  late final AppState app = AppScope.read(context);
  late bool both = widget.kind == 'combined';
  List<Map<String, dynamic>>? calls;
  final off = <String>{};
  String? error, job;
  bool starting = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    setState(() => error = null);
    try {
      final d = await app.engine.get('/api/ps/calls', {'kind': 'all'});
      if (mounted) setState(() => calls = [for (final c in d['calls'] as List? ?? const []) Map<String, dynamic>.from(c as Map)]);
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    }
  }

  static String _key(Map c) => '${c['symbol']}|${c['kind']}';
  List<Map<String, dynamic>> get _here => [for (final c in calls ?? const <Map<String, dynamic>>[]) if (both || c['kind'] == widget.kind) c];
  List<Map<String, dynamic>> get _full => [for (final c in _here) if (c['complete'] == true) c];
  List<Map<String, dynamic>> get _chosen => [for (final c in _full) if (!off.contains(_key(c))) c];

  Future<void> _start() async {
    setState(() {
      starting = true;
      error = null;
    });
    try {
      final d = await app.engine.post('/api/ps/calls/pdf/start', {'keys': [for (final c in _chosen) [c['symbol'], c['kind']]]});
      if (mounted) setState(() => job = '${d['job']}');
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => starting = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    if (job != null) return _Making(job!);
    final t = Theme.of(context), full = _full, drafts = _here.length - full.length, n = _chosen.length;
    return AlertDialog(
      title: const Text('Export my calls to PDF'),
      content: SizedBox(
        width: 520,
        child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          if (widget.kind != 'combined')
            Padding(
              padding: const EdgeInsets.only(bottom: Gap.sm),
              child: SegmentedButton<bool>(
                segments: [ButtonSegment(value: false, label: Text('${kindWord(widget.kind)} only')), const ButtonSegment(value: true, label: Text('End of day and intraday'))],
                selected: {both},
                showSelectedIcon: false,
                onSelectionChanged: (s) => setState(() => both = s.first),
              ),
            ),
          if (error != null) Text(error!, style: TextStyle(color: Palette.bear)),
          if (calls == null && error == null) const LinearProgressIndicator(),
          if (calls != null && full.isEmpty)
            Padding(padding: const EdgeInsets.symmetric(vertical: Gap.md), child: Text('There are no complete calls here yet. Use "Enter my levels", or the plan box under a stock\'s chart.', style: t.textTheme.bodyMedium)),
          if (full.isNotEmpty) ...[
            CheckboxListTile(
              dense: true,
              controlAffinity: ListTileControlAffinity.leading,
              tristate: true,
              value: n == full.length ? true : n == 0 ? false : null,
              onChanged: (_) => setState(() => n == full.length ? off.addAll(full.map(_key)) : off.removeAll(full.map(_key))),
              title: Text('All ${full.length} calls'),
            ),
            Flexible(
              child: ScrollArea(
                builder: (_, sc) => ListView(controller: sc, shrinkWrap: true, children: [
                  for (final c in full)
                    CheckboxListTile(
                      key: Key('pick-${_key(c)}'),
                      dense: true,
                      visualDensity: VisualDensity.compact,
                      controlAffinity: ListTileControlAffinity.leading,
                      value: !off.contains(_key(c)),
                      onChanged: (v) => setState(() => v == true ? off.remove(_key(c)) : off.add(_key(c))),
                      title: Text('${c['symbol']}  ·  ${kindWord(c['kind'])}'),
                      subtitle: Text(callLine(c), maxLines: 1, overflow: TextOverflow.ellipsis),
                    ),
                ]),
              ),
            ),
          ],
          if (drafts > 0) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('$drafts not complete and left out.', style: t.textTheme.bodySmall)),
        ]),
      ),
      actions: [
        if (error != null && calls == null) TextButton(onPressed: _load, child: const Text('Try again')),
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Close')),
        FilledButton.icon(
            onPressed: n == 0 || starting ? null : _start, icon: const Icon(Icons.picture_as_pdf_outlined, size: 18), label: Text(n == 0 ? 'Make the PDF' : 'Make the PDF ($n ${n == 1 ? 'call' : 'calls'})')),
      ],
    );
  }
}

/// "Buy ₹1,310.04 · stop ₹1,258.16 · targets 1,337.28, 1,364.52"
String callLine(Map c) {
  String p(Object? v) => v is num ? fmtNum(v) : v == null ? '–' : '$v';
  final tg = [for (final t in (c['targets'] as List?) ?? const []) p((t as Map)['price'])];
  return '${c['side'] == 'sell' ? 'Sell' : 'Buy'} ₹${p(c['entry'])} · stop ₹${p(c['stop'])} · ${tg.length == 1 ? 'target' : 'targets'} ${tg.isEmpty ? '–' : tg.join(', ')}';
}

/// The page that draws the PDF, and how far it is. Closing it stops the work.
class _Making extends StatefulWidget {
  const _Making(this.job);
  final String job;
  @override
  State<_Making> createState() => _MakingState();
}

class _MakingState extends State<_Making> {
  late final AppState app = AppScope.read(context);
  final subs = <StreamSubscription<Object?>>[];
  WebviewController? web;
  String? error;
  bool done = false;

  Future<String> _url() => app.engine.signedUrl('/callspdf.html?job=${widget.job}');

  @override
  void initState() {
    super.initState();
    if (WebSetup.available) WidgetsBinding.instance.addPostFrameCallback((_) => _open());
  }

  Future<void> _open() async {
    final c = WebviewController();
    var up = false;
    try {
      await WebSetup.ensure();
      await c.initialize();
      up = true;
      subs.add(c.webMessage.listen((m) {
        if (m is Map && m['type'] == 'calls-pdf' && m['state'] != 'page' && mounted) setState(() => done = true);
      }));
      subs.add(c.onLoadError.listen((e) {
        if (e != WebErrorStatus.WebErrorStatusOperationCanceled && mounted) setState(() => error = 'The page that draws the PDF did not load ($e).');
      }));
      subs.add(c.loadingState.listen((s) {
        if (s == LoadingState.navigationCompleted) c.executeScript(Appearance.script()).catchError((Object _) => null);
      }));
      await c.setBackgroundColor(Colors.transparent);
      await c.setPopupWindowPolicy(WebviewPopupWindowPolicy.deny);
      if (mounted) await c.loadUrl(await _url());
      if (!mounted) {
        await c.dispose();
        return;
      }
      setState(() => web = c);
    } catch (e) {
      if (up) c.dispose();
      if (mounted) setState(() => error = 'The PDF is drawn with Microsoft Edge WebView2, which did not start. Install "WebView2 Runtime" from Microsoft, then restart Panchasutra. ($e)');
    }
  }

  @override
  void dispose() {
    for (final s in subs) {
      s.cancel();
    }
    web?.dispose();                                            // the drawing stops with its page
    super.dispose();
  }

  void _close() {
    if (!done && WebSetup.available) app.engine.post('/api/ps/calls/pdf/cancel', {'job': widget.job}).catchError((_) => <String, dynamic>{});
    Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final c = web;
    final Widget body;
    if (!WebSetup.available) {
      body = Column(mainAxisAlignment: MainAxisAlignment.center, children: [
        const Text('Your browser draws the PDF here. The page shows how far it is.', textAlign: TextAlign.center),
        const SizedBox(height: Gap.md),
        FilledButton(onPressed: () async => openLink(await _url()), child: const Text('Open the page')),
      ]);
    } else if (error != null) {
      body = Message(error!, error: true);
    } else {
      body = c == null ? const Center(child: SizedBox(width: 260, child: LinearProgressIndicator())) : Webview(c);
    }
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (did, _) {
        if (!did) _close();
      },
      child: AlertDialog(
        content: SizedBox(width: 580, height: 240, child: body),
        actions: [TextButton(onPressed: _close, child: Text(done || error != null || !WebSetup.available ? 'Close' : 'Stop and close'))],
      ),
    );
  }
}
