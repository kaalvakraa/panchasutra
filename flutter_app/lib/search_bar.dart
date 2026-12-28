// The search bar on Market Lab: type part of a name or symbol, pick a stock (or Nifty, Sensex), its chart opens.
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'state.dart';
import 'stock_window.dart';
import 'theme.dart';
import 'widgets.dart';

class StockSearchBar extends StatefulWidget {
  const StockSearchBar({super.key});
  @override
  State<StockSearchBar> createState() => _StockSearchBarState();
}

class _StockSearchBarState extends State<StockSearchBar> {
  final box = TextEditingController(), focus = FocusNode(), _link = LayerLink(), _list = OverlayPortalController(), _scroll = ScrollController();
  static const _row = 52.0;
  List<Map<String, dynamic>> results = const [];
  int sel = 0, _run = 0;
  String _found = '';                    // the text the results belong to
  String? error;
  double _width = 360;

  @override
  void initState() {
    super.initState();
    focus.addListener(_shown);
  }

  @override
  void dispose() {
    _run++;
    focus.dispose();
    box.dispose();
    _scroll.dispose();
    super.dispose();
  }

  String get _typed => box.text.trim();

  /// The list is open while the box has the keyboard and something is typed.
  void _shown() {
    if (!mounted) return;
    final open = focus.hasFocus && _typed.isNotEmpty;
    if (open != _list.isShowing) open ? _list.show() : _list.hide();
    setState(() {});
  }

  Future<void> _search(String text) async {
    final run = ++_run, q = text.trim();
    _shown();
    if (q.isEmpty) {
      setState(() => (results = const [], error = null, _found = ''));
      return;
    }
    await Future<void>.delayed(const Duration(milliseconds: 150));
    if (run != _run || !mounted) return;
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/paper/search', {'q': q, 'index': '1'});
      if (run != _run || !mounted) return;
      setState(() {
        results = [for (final r in (d['results'] as List? ?? const [])) Map<String, dynamic>.from(r as Map)];
        sel = 0;
        _found = q;
        error = null;
      });
      if (_scroll.hasClients) _scroll.jumpTo(0);
    } catch (e) {
      if (run == _run && mounted) setState(() => (results = const [], _found = '', error = 'The search did not answer. Try again in a moment.'));
    }
  }

  void _open(Map<String, dynamic> r) {
    _clear();
    openStockWindow(context, '${r['symbol']}', sub: 'Search');
  }

  void _clear() {
    _run++;
    box.clear();
    focus.unfocus();
    setState(() => (results = const [], error = null, _found = '', sel = 0));
  }

  void _move(int by) {
    if (results.isEmpty) return;
    setState(() => sel = (sel + by).clamp(0, results.length - 1));
    if (!_scroll.hasClients) return;
    final top = sel * _row, view = _scroll.position.viewportDimension;
    if (top < _scroll.offset) _scroll.jumpTo(top);
    if (top + _row > _scroll.offset + view) _scroll.jumpTo((top + _row - view).clamp(0, _scroll.position.maxScrollExtent));
  }

  KeyEventResult _keys(FocusNode _, KeyEvent ev) {
    if (ev is KeyUpEvent) return KeyEventResult.ignored;
    if (ev.logicalKey == LogicalKeyboardKey.arrowDown) {
      _move(1);
    } else if (ev.logicalKey == LogicalKeyboardKey.arrowUp) {
      _move(-1);
    } else if (ev.logicalKey == LogicalKeyboardKey.escape) {
      _clear();
    } else {
      return KeyEventResult.ignored;
    }
    return KeyEventResult.handled;
  }

  Future<void> _enter(String text) async {
    if (text.trim().isEmpty) return;
    focus.requestFocus();                                               // Enter takes the keyboard away: the list must stay for a wrong name
    if (_found != text.trim()) await _search(text);                     // before the list caught up: never the old list's stock
    if (mounted && results.isNotEmpty && _found == text.trim()) _open(results[sel]);
  }

  @override
  Widget build(BuildContext context) => Focus(
        onKeyEvent: _keys,
        canRequestFocus: false,
        skipTraversal: true,
        child: LayoutBuilder(builder: (context, size) {
          _width = size.maxWidth;
          return CompositedTransformTarget(
            link: _link,
            child: OverlayPortal(
              controller: _list,
              overlayChildBuilder: _results,
              child: TextField(
                key: const Key('market-search'),
                controller: box,
                focusNode: focus,
                decoration: InputDecoration(
                  isDense: true,
                  prefixIcon: const Icon(Icons.search, size: 20),
                  prefixIconConstraints: const BoxConstraints(minWidth: 38, minHeight: 34),
                  suffixIcon: box.text.isEmpty ? null : IconButton(tooltip: 'Clear', iconSize: 18, onPressed: _clear, icon: const Icon(Icons.close)),
                  suffixIconConstraints: const BoxConstraints(maxHeight: 34),
                  contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                  hintText: 'Search any stock, Nifty or Sensex',
                  border: const OutlineInputBorder(),
                ),
                onChanged: _search,
                onSubmitted: _enter,
              ),
            ),
          );
        }),
      );

  Widget _results(BuildContext context) {
    final t = Theme.of(this.context), w = _width < 320 ? 320.0 : _width;
    final room = (MediaQuery.sizeOf(this.context).height * 0.55).clamp(_row * 2, _row * 8);
    final Widget inside;
    if (error != null) {
      inside = _say(error!, t, Palette.bear);
    } else if (results.isEmpty) {
      inside = _say(_found == _typed ? 'No stock matches "$_typed". Try a shorter part of its name.' : 'Searching…', t, Palette.text2);
    } else {
      inside = ConstrainedBox(
        constraints: BoxConstraints(maxHeight: room),
        child: ListView.builder(
          controller: _scroll,
          padding: EdgeInsets.zero,
          shrinkWrap: true,
          itemExtent: _row,
          itemCount: results.length,
          itemBuilder: (_, i) => _line(results[i], i == sel, t),
        ),
      );
    }
    return Align(
      alignment: Alignment.topLeft,
      child: CompositedTransformFollower(
        link: _link,
        showWhenUnlinked: false,
        targetAnchor: Alignment.bottomLeft,
        offset: const Offset(0, 4),
        child: TextFieldTapRegion(                                       // a click on the list is not a click beside the box
          child: SizedBox(
            width: w,
            child: Material(
              elevation: 8,
              color: t.colorScheme.surface,
              shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(8), side: BorderSide(color: t.dividerColor)),
              clipBehavior: Clip.antiAlias,
              child: inside,
            ),
          ),
        ),
      ),
    );
  }

  Widget _say(String text, ThemeData t, Color c) => Padding(padding: const EdgeInsets.all(Gap.md), child: Text(text, style: t.textTheme.bodySmall?.copyWith(color: c)));

  Widget _line(Map<String, dynamic> r, bool on, ThemeData t) {
    final q = r['quote'] is Map ? r['quote'] as Map : null, chg = q?['chg_pct'];
    return InkWell(
      key: Key('found-${r['symbol']}'),
      onTap: () => _open(r),
      child: ColoredBox(
        color: on ? Palette.raised : Colors.transparent,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: Gap.md),
          child: Row(children: [
            Expanded(
              child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${r['symbol']}', maxLines: 1, overflow: TextOverflow.ellipsis, style: const TextStyle(fontWeight: FontWeight.w600)),
                if ('${r['name'] ?? ''}'.isNotEmpty) Text('${r['name']}', maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
              ]),
            ),
            if (q != null && q['ltp'] is num)
              Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.end, children: [
                Text(fmtInr(q['ltp']), style: const TextStyle(fontFeatures: tabular)),
                if (chg is num)
                  Text('${chg > 0 ? '+' : ''}${chg.toStringAsFixed(2)}%',
                      style: t.textTheme.bodySmall?.copyWith(color: chg >= 0 ? Palette.bull : Palette.bear, fontFeatures: tabular)),
              ]),
          ]),
        ),
      ),
    );
  }
}
