// App-wide keyboard help: Ctrl+K stock search and the ? shortcut sheet.
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'state.dart';
import 'stock_window.dart';
import 'theme.dart';
import 'trade.dart';
import 'widgets.dart';

/// The keys the app answers to, for the ? sheet (and the docs).
const shortcutList = <(String, String)>[
  ('Ctrl+K', 'Search for a stock from anywhere'),
  ('Ctrl+1 to Ctrl+9', 'Go to a section (Market Lab to Settings)'),
  ('Ctrl+0', 'Go to AI models'),
  ('↑ / ↓', 'Move the selection in the Top 10 and the search results'),
  ('Enter', 'Open the chart window of the selected stock'),
  ('P', 'Paper trade the selected stock'),
  ('Esc', 'Close the chart window or a dialog'),
  ('Page Up / Page Down, Home / End', 'Scroll the list under the mouse'),
  ('?', 'Show this list'),
];

/// True while a text box has the keyboard, so single-letter shortcuts stay out of the way of typing.
bool typing() {
  final ctx = FocusManager.instance.primaryFocus?.context;
  if (ctx == null) return false;
  return ctx.widget is EditableText || ctx.findAncestorWidgetOfExactType<EditableText>() != null;
}

Future<void> showShortcutSheet(BuildContext context) => showDialog<void>(
      context: context,
      builder: (c) {
        final t = Theme.of(c);
        return AlertDialog(
          title: const Text('Keyboard shortcuts'),
          content: SizedBox(
            width: 460,
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              for (final (k, what) in shortcutList)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 4),
                  child: Row(children: [
                    SizedBox(width: 170, child: Text(k, style: t.textTheme.bodyMedium?.copyWith(fontWeight: FontWeight.w600))),
                    Expanded(child: Text(what, style: t.textTheme.bodyMedium)),
                  ]),
                ),
            ]),
          ),
          actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close'))],
        );
      },
    );

/// Ctrl+K: type part of a name or symbol; ↑/↓ pick, Enter opens the chart, P (or the button) opens a paper ticket.
Future<void> showStockSearch(BuildContext context) {
  final app = AppScope.read(context);
  return showDialog<void>(
    context: context,
    builder: (_) => AppScope(state: app, child: const StockSearch()),
  );
}

class StockSearch extends StatefulWidget {
  const StockSearch({super.key});
  @override
  State<StockSearch> createState() => _StockSearchState();
}

class _StockSearchState extends State<StockSearch> {
  final box = TextEditingController();
  List<Map<String, dynamic>> results = const [];
  int sel = 0;
  int _run = 0;
  String _found = '';             // the text the results belong to
  String? error;

  Future<void> _search(String q) async {
    final run = ++_run;
    if (q.trim().isEmpty) {
      setState(() => (results = const [], error = null, _found = ''));
      return;
    }
    await Future<void>.delayed(const Duration(milliseconds: 150));
    if (run != _run || !mounted) return;
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/paper/search', {'q': q.trim()});
      if (!mounted || run != _run) return;
      setState(() {
        results = [for (final r in (d['results'] as List? ?? const [])) Map<String, dynamic>.from(r as Map)];
        sel = 0;
        _found = q.trim();
        error = null;
      });
    } catch (e) {
      if (mounted && run == _run) setState(() => (results = const [], _found = '', error = 'The search did not answer. Check that the scanner is running (Health), then try again.'));
    }
  }

  bool _opened = false;

  void _open(Map<String, dynamic> r) {
    if (_opened) return;                   // Enter twice while the search was slow: a second one would close the chart just opened
    _opened = true;
    Navigator.pop(context);
    openStockWindow(context, '${r['symbol']}', sub: 'Search');
  }

  Future<void> _trade(Map<String, dynamic> r) async {
    final nav = Navigator.of(context);
    final tr = await showPaperTrade(context, symbol: '${r['symbol']}', origin: 'Search (Ctrl+K)');
    if (tr != null && mounted) nav.pop();
  }

  KeyEventResult _keys(FocusNode _, KeyEvent ev) {
    if (ev is! KeyDownEvent && ev is! KeyRepeatEvent) return KeyEventResult.ignored;
    if (results.isEmpty) return KeyEventResult.ignored;
    if (ev.logicalKey == LogicalKeyboardKey.arrowDown) {
      setState(() => sel = (sel + 1).clamp(0, results.length - 1));
      return KeyEventResult.handled;
    }
    if (ev.logicalKey == LogicalKeyboardKey.arrowUp) {
      setState(() => sel = (sel - 1).clamp(0, results.length - 1));
      return KeyEventResult.handled;
    }
    return KeyEventResult.ignored;
  }

  @override
  void dispose() {
    box.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Dialog(
      alignment: const Alignment(0, -0.6),
      child: SizedBox(
        width: 560,
        child: Focus(
          onKeyEvent: _keys,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Padding(
              padding: const EdgeInsets.all(Gap.lg),
              child: TextField(
                controller: box,
                autofocus: true,
                decoration: const InputDecoration(
                  prefixIcon: Icon(Icons.search),
                  hintText: 'Search a stock by name or symbol',
                  helperText: '↑ ↓ to pick · Enter opens the chart · Esc closes',
                ),
                onChanged: _search,
                onSubmitted: (v) async {
                  if (_found != v.trim()) await _search(v);          // Enter before the list caught up: never the old list's stock
                  if (mounted && results.isNotEmpty && _found == v.trim()) _open(results[sel]);
                },
              ),
            ),
            if (error != null)
              Padding(padding: const EdgeInsets.fromLTRB(Gap.lg, 0, Gap.lg, Gap.lg), child: Message(error!, error: true)),
            if (results.isEmpty && box.text.trim().isNotEmpty && error == null)
              Padding(
                padding: const EdgeInsets.fromLTRB(Gap.lg, 0, Gap.lg, Gap.lg),
                child: Text('No stock matches "${box.text.trim()}" yet. Try a shorter part of the name.', style: t.textTheme.bodySmall),
              ),
            ConstrainedBox(
              constraints: const BoxConstraints(maxHeight: 360),
              child: ListView.builder(
                shrinkWrap: true,
                itemCount: results.length,
                itemBuilder: (_, i) {
                  final r = results[i];
                  final q = r['quote'] is Map ? Map<String, dynamic>.from(r['quote'] as Map) : null;
                  return ListTile(
                    selected: i == sel,
                    selectedTileColor: Palette.raised,
                    title: Text('${r['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                    subtitle: Text('${r['name'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis),
                    onTap: () => _open(r),
                    trailing: Row(mainAxisSize: MainAxisSize.min, children: [
                      if (q != null && q['ltp'] is num) Text(fmtInr(q['ltp']), style: const TextStyle(fontFeatures: tabular)),
                      if (q != null) Padding(padding: const EdgeInsets.only(left: Gap.sm), child: SourceDot.of(q)),
                      const SizedBox(width: Gap.sm),
                      TextButton(onPressed: () => _trade(r), child: const Text('Paper trade')),
                    ]),
                  );
                },
              ),
            ),
          ]),
        ),
      ),
    );
  }
}
