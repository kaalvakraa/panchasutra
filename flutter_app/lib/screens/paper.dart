// Paper trading: search any stock, place pretend trades at real prices, and watch the profit or loss move every
// second. Nothing here ever sends an order to a broker; the trades are kept on this computer.
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../host.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../widgets.dart';

class PaperScreen extends StatefulWidget {
  const PaperScreen({super.key});
  @override
  State<PaperScreen> createState() => _PaperScreenState();
}

class _PaperScreenState extends State<PaperScreen> {
  late final AppState app = AppScope.read(context);
  Map<String, dynamic>? data;
  String? error;
  Timer? _timer;
  bool _busy = false, _shown = false;
  final search = TextEditingController();
  final searchFocus = FocusNode(debugLabel: 'paper search');
  List<Map<String, dynamic>> results = [];
  int _searchRun = 0;
  bool showAllHistory = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // ask every second while this section is on show, and not at all while it is hidden
    final on = TickerMode.valuesOf(context).enabled;
    if (on != _shown) {
      _shown = on;
      _timer?.cancel();
      _timer = null;
      if (on) {
        WidgetsBinding.instance.addPostFrameCallback((_) => load());
        _timer = Timer.periodic(const Duration(seconds: 1), (_) => load());
      }
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    search.dispose();
    searchFocus.dispose();
    super.dispose();
  }

  Future<void> load() async {
    if (_busy || !mounted) return;
    _busy = true;
    try {
      final d = await app.engine.get('/api/ps/paper');
      if (mounted) {
        setState(() {
          data = d;
          error = null;
        });
      }
    } catch (e) {
      if (mounted && data == null) setState(() => error = e.toString());
    } finally {
      _busy = false;
    }
  }

  Future<void> find(String q) async {
    final run = ++_searchRun;
    if (q.trim().isEmpty) {
      setState(() => results = []);
      return;
    }
    await Future<void>.delayed(const Duration(milliseconds: 150));
    if (run != _searchRun) return;
    try {
      final d = await app.engine.get('/api/ps/paper/search', {'q': q.trim()});
      if (!mounted || run != _searchRun) return;
      setState(() => results = [for (final r in (d['results'] as List? ?? const [])) Map<String, dynamic>.from(r as Map)]);
    } catch (_) {}
  }

  Future<void> trade(String symbol, {Map<String, dynamic>? plan, String origin = 'Paper trading search'}) async {
    final tr = await showPaperTrade(context, symbol: symbol, plan: plan, origin: origin);
    if (!mounted) return;
    tradePlaced(context, tr);
    if (tr != null) {
      search.clear();
      setState(() => results = []);
      load();
    }
  }

  Future<void> act(String path, Map<String, dynamic> body, String done) async {
    try {
      await app.engine.post(path, body);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(done)));
      load();
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> editLevels(Map<String, dynamic> tr) async {
    final stop = TextEditingController(text: tr['stop'] is num ? (tr['stop'] as num).toStringAsFixed(2) : '');
    final target = TextEditingController(text: tr['target'] is num ? (tr['target'] as num).toStringAsFixed(2) : '');
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Stop and target for ${tr['symbol']}'),
        content: SizedBox(
          width: 380,
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: stop, decoration: const InputDecoration(labelText: 'Stop (empty for none)', prefixText: '₹ ')),
            const SizedBox(height: Gap.md),
            TextField(controller: target, decoration: const InputDecoration(labelText: 'Target (empty for none)', prefixText: '₹ ')),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok == true) {
      await act('/api/ps/paper/modify', {'id': tr['id'], 'stop': stop.text.trim(), 'target': target.text.trim()}, 'Saved the stop and target for ${tr['symbol']}.');
    }
    stop.dispose();
    target.dispose();
  }

  Future<void> editSettings() async {
    final body = await paperMoneyDialog(context, (data?['settings'] as Map?) ?? const {}, '${data?['costs_as_of'] ?? ''}');
    if (body != null) await act('/api/ps/paper/settings', body, 'Saved. Suggested quantities now use these numbers.');
  }

  Future<void> exportCsv() async {
    try {
      final r = await app.engine.post('/api/ps/paper/export', const {});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Saved every paper trade to ${r['path']}'),
          duration: const Duration(seconds: 8),
          // on a phone the data folder is private to the app: share the file to keep it or open it in a spreadsheet
          action: Host.isAndroid ? SnackBarAction(label: 'Share', onPressed: () => Host.openFile('${r['path']}', share: true)) : null,
        ));
      }
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> resetAll() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Clear every paper trade?'),
        content: const Text('Open trades, waiting orders and the history are removed. Your capital and risk settings stay. This cannot be undone.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Keep them')),
          FilledButton(style: FilledButton.styleFrom(backgroundColor: Palette.bear), onPressed: () => Navigator.pop(ctx, true), child: const Text('Clear all')),
        ],
      ),
    );
    if (ok == true) await act('/api/ps/paper/reset', {'confirm': 'reset'}, 'Cleared every paper trade.');
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final d = data;
    final tot = (d?['totals'] as Map?) ?? const {};
    final feed = (d?['feed'] as Map?) ?? const {};
    final open = [for (final x in (d?['open'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    final pending = [for (final x in (d?['pending'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    final history = [for (final x in (d?['history'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    final market = '${d?['market'] ?? ''}';
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(
        title: 'Paper trading',
        icon: Icons.science,
        info: 'Pretend trades at real prices; nothing is sent to your broker. ${feed['text'] ?? ''}',
        actions: [
          if (market.isNotEmpty) Pill(market == 'open' ? 'market open' : 'market $market', color: market == 'open' ? Palette.bull : null),
          OutlinedButton.icon(onPressed: d == null ? null : editSettings, icon: const Icon(Icons.tune, size: 18), label: const Text('Capital and risk')),
          IconButton(tooltip: 'Save every paper trade as a spreadsheet (CSV)', onPressed: d == null ? null : exportCsv, icon: const Icon(Icons.download_outlined)),
          IconButton(tooltip: 'Clear every paper trade', onPressed: d == null ? null : resetAll, icon: const Icon(Icons.delete_sweep_outlined)),
        ],
      ),
      Expanded(
        child: error != null && d == null
            ? Message(error!, error: true, onRetry: load)
            : ScrollArea(
                builder: (_, sc) => ListView(controller: sc, padding: EdgeInsets.fromLTRB(sideGap(context), 0, sideGap(context), Gap.xl), children: [
                  Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
                    _Money('Today', tot['day'] as num?, big: true),
                    _Money('Open trades', tot['unrealized'] as num?),
                    _Money('Booked, all time', tot['realized'] as num?),
                    Stat('Invested now', '₹${fmtNum(tot['invested'] ?? 0, 0)}'),
                    Stat('Free capital', '₹${fmtNum(tot['free'] ?? 0, 0)}'),
                    Stat('Win rate', tot['win_rate'] == null ? '–' : '${tot['win_rate']}% of ${tot['closed']}'),
                    Tooltip(
                      message: (d?['settings'] as Map?)?['costs'] == false
                          ? 'Charges are switched off in Capital and risk'
                          : 'Brokerage, taxes and fees taken off finished trades. Profit and loss shown is after them.',
                      child: Stat('Charges paid', '₹${fmtNum(tot['costs'] ?? 0, 0)}'),
                    ),
                  ]),
                  if (d?['today'] is Map && ((d!['today'] as Map)['closed'] as num? ?? 0) > 0)
                    Padding(
                      padding: const EdgeInsets.only(top: Gap.sm),
                      child: Text(_daySummary(Map<String, dynamic>.from(d['today'] as Map)), key: const Key('day-summary'), style: t.textTheme.bodyMedium),
                    ),
                  const SizedBox(height: Gap.lg),
                  _SearchBox(
                    controller: search,
                    focus: searchFocus,
                    results: results,
                    onChanged: find,
                    onPick: (r) => trade('${r['symbol']}'),
                  ),
                  const SectionLabel('Open trades'),
                  if (open.isEmpty)
                    _Empty('No open paper trade. Search a stock above, or press Paper trade on a stock in Top 10, Intraday or End of day.')
                  else
                    _Table(
                      head: const ['STOCK', 'QTY', 'ENTRY', 'PRICE NOW', 'P/L AFTER CHARGES', 'STOP', 'TARGET', ''],
                      widths: const [210, 70, 100, 150, 170, 90, 90, 0],
                      rows: [for (final tr in open) _openRow(t, tr)],
                    ),
                  if (pending.isNotEmpty) ...[
                    const SectionLabel('Waiting orders'),
                    _Table(
                      head: const ['STOCK', 'QTY', 'AT PRICE', 'PRICE NOW', 'DISTANCE', 'STOP', 'TARGET', ''],
                      widths: const [210, 70, 100, 150, 170, 90, 90, 0],
                      rows: [for (final tr in pending) _pendingRow(t, tr)],
                    ),
                  ],
                  if (history.isNotEmpty) ...[
                    const SectionLabel('Finished'),
                    _Table(
                      head: const ['STOCK', 'QTY', 'ENTRY', 'EXIT', 'P/L AFTER CHARGES', 'WHY IT ENDED', '', ''],
                      widths: const [210, 70, 100, 150, 170, 380, 1, 1],
                      rows: [for (final tr in (showAllHistory ? history : history.take(15))) _doneRow(t, tr)],
                    ),
                    if (history.length > 15)
                      Align(
                        alignment: Alignment.centerLeft,
                        child: TextButton(
                          onPressed: () => setState(() => showAllHistory = !showAllHistory),
                          child: Text(showAllHistory ? 'Show fewer' : 'Show all ${history.length}'),
                        ),
                      ),
                  ],
                ]),
              ),
      ),
    ]);
  }

  /// "Today: 3 trades closed, 2 won, 1 lost · ▲ +₹1,240.00 after ₹96.20 charges · best TCS, worst INFY"
  String _daySummary(Map<String, dynamic> s) {
    final n = s['closed'] as num;
    final pnl = (s['pnl'] as num?) ?? 0;
    final best = s['best'] as Map?, worst = s['worst'] as Map?;
    return 'Today: $n trade${n == 1 ? '' : 's'} closed, ${s['won']} won, ${s['lost']} lost · '
        '${pnl >= 0 ? '▲ +' : '▼ -'}${fmtInr(pnl.abs())} after ${fmtInr(s['costs'])} charges'
        '${best != null ? ' · best ${best['symbol']}' : ''}${worst != null ? ', worst ${worst['symbol']}' : ''}';
  }

  Widget _stock(ThemeData t, Map<String, dynamic> tr) => Row(children: [
        Pill(tr['side'] == 'sell' ? '▼ SELL' : '▲ BUY', color: tr['side'] == 'sell' ? Palette.bear : Palette.bull),
        Flexible(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Text('${tr['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600), overflow: TextOverflow.ellipsis),
            Text('${tr['product']}${tr['source'] == 'suggested' ? ' · suggested' : ''}${'${tr['origin'] ?? ''}'.isNotEmpty ? ' · ${tr['origin']}' : ''}',
                style: t.textTheme.bodySmall, maxLines: 1, overflow: TextOverflow.ellipsis),
          ]),
        ),
      ]);

  Widget _live(ThemeData t, Map<String, dynamic> tr) => Row(children: [
        Flexible(child: FittedBox(fit: BoxFit.scaleDown, alignment: Alignment.centerLeft, child: TickingPrice(tr['ltp'] as num?, style: t.textTheme.bodyLarge))),
        const SizedBox(width: Gap.sm),
        Flexible(child: SourceDot.of(tr, label: true)),
      ]);

  List<Widget> _openRow(ThemeData t, Map<String, dynamic> tr) => [
        _stock(t, tr),
        Text('${tr['qty']}', style: const TextStyle(fontFeatures: tabular)),
        Text(fmtNum(tr['fill_price']), style: const TextStyle(fontFeatures: tabular)),
        _live(t, tr),
        Tooltip(
          message: 'If you closed now: ₹${fmtNum(tr['gross_pnl'])} on the price, less about ₹${fmtNum(tr['costs_est'] ?? 0)} in charges and slippage',
          child: Pnl(tr['pnl'] as num?, pct: tr['pnl_pct'] as num?),
        ),
        Text(fmtNum(tr['stop']), style: TextStyle(color: Palette.bear, fontFeatures: tabular)),
        Text(fmtNum(tr['target']), style: TextStyle(color: Palette.bull, fontFeatures: tabular)),
        Wrap(alignment: WrapAlignment.end, crossAxisAlignment: WrapCrossAlignment.center, children: [
          IconButton(tooltip: 'Change stop or target', onPressed: () => editLevels(tr), icon: const Icon(Icons.edit_outlined, size: 18)),
          OutlinedButton(
            onPressed: () => act('/api/ps/paper/close', {'id': tr['id']}, 'Closed ${tr['symbol']} at the current price.'),
            child: const Text('Close'),
          ),
        ]),
      ];

  List<Widget> _pendingRow(ThemeData t, Map<String, dynamic> tr) => [
        _stock(t, tr),
        Text('${tr['qty']}', style: const TextStyle(fontFeatures: tabular)),
        Text(tr['price'] == null ? 'market' : fmtNum(tr['price']), style: const TextStyle(fontFeatures: tabular)),
        _live(t, tr),
        tr['wait'] != null
            ? Tooltip(
                message: 'Orders fill only on a live price or a polled one at most a minute old, never on a delayed or last-close price.',
                child: Text('${tr['wait']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
              )
            : Text(tr['away_pct'] == null ? '' : '${fmtNum((tr['away_pct'] as num).abs())}% ${(tr['away_pct'] as num) >= 0 ? 'above' : 'below'}',
                style: t.textTheme.bodySmall),
        Text(fmtNum(tr['stop']), style: TextStyle(color: Palette.bear, fontFeatures: tabular)),
        Text(fmtNum(tr['target']), style: TextStyle(color: Palette.bull, fontFeatures: tabular)),
        Wrap(alignment: WrapAlignment.end, crossAxisAlignment: WrapCrossAlignment.center, children: [
          IconButton(tooltip: 'Change stop or target', onPressed: () => editLevels(tr), icon: const Icon(Icons.edit_outlined, size: 18)),
          OutlinedButton(onPressed: () => act('/api/ps/paper/cancel', {'id': tr['id']}, 'Cancelled the order for ${tr['symbol']}.'), child: const Text('Cancel')),
        ]),
      ];

  List<Widget> _doneRow(ThemeData t, Map<String, dynamic> tr) => [
        _stock(t, tr),
        Text('${tr['qty']}', style: const TextStyle(fontFeatures: tabular)),
        Text(fmtNum(tr['fill_price']), style: const TextStyle(fontFeatures: tabular)),
        Text(tr['status'] == 'cancelled' ? 'cancelled' : fmtNum(tr['exit_price']), style: const TextStyle(fontFeatures: tabular)),
        tr['status'] == 'closed'
            ? Tooltip(
                message: tr['gross_pnl'] == null
                    ? 'Profit or loss'
                    : '₹${fmtNum(tr['gross_pnl'])} on the price, less ₹${fmtNum(tr['costs'] ?? 0)} in charges',
                child: Pnl(tr['pnl'] as num?, pct: tr['pnl_pct'] as num?),
              )
            : const SizedBox.shrink(),
        Text('${tr['exit_reason'] ?? tr['note'] ?? ''}${tr['exit_time'] != null ? ' · ${fmtWhen('${tr['exit_time']}'.substring(0, 16))}' : ''}',
            style: t.textTheme.bodySmall, maxLines: 2),
        const SizedBox.shrink(),
        const SizedBox.shrink(),
      ];
}

class _Money extends StatelessWidget {
  const _Money(this.label, this.value, {this.big = false});
  final String label;
  final num? value;
  final bool big;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Container(
      constraints: const BoxConstraints(minWidth: 150),
      padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.md),
      decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text(label.toUpperCase(), style: t.textTheme.labelSmall),
        const SizedBox(height: 4),
        Pnl(value, style: big ? t.textTheme.titleLarge : t.textTheme.titleMedium),
      ]),
    );
  }
}

class _Empty extends StatelessWidget {
  const _Empty(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.all(Gap.lg),
        decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
        child: Text(text, style: Theme.of(context).textTheme.bodyMedium?.copyWith(color: Palette.text2)),
      );
}

/// A simple table in a card: a header line and rows of cells; widths are each column's share (0 means 200).
class _Table extends StatelessWidget {
  const _Table({required this.head, required this.widths, required this.rows});
  final List<String> head;
  final List<double> widths;
  final List<List<Widget>> rows;

  Widget _line(List<Widget> cells, {EdgeInsets padding = const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.sm)}) => Padding(
        padding: padding,
        child: Row(children: [
          // widths are shares of the line, so the table fits any window
          for (var i = 0; i < cells.length; i++)
            Expanded(
              flex: (widths[i] > 0 ? widths[i] : 200).round(),
              child: Padding(padding: const EdgeInsets.only(right: Gap.sm), child: Align(alignment: i == cells.length - 1 ? Alignment.centerRight : Alignment.centerLeft, child: cells[i])),
            ),
        ]),
      );

  /// A phone: each trade is a small block: the stock and its buttons on top, the figures under it with their names.
  Widget _phone(BuildContext context, TextStyle? st) {
    // the last column is the buttons when it has no heading and holds something
    final hasActions = head.isNotEmpty && head.last.isEmpty && rows.any((r) => r.isNotEmpty && r.last is! SizedBox);
    return LayoutBuilder(builder: (context, box) {
      final cell = (box.maxWidth - 2 * Gap.md - 2 * Gap.md) / 3;
      return Column(children: [
        for (final r in rows)
          Container(
            decoration: BoxDecoration(border: Border(top: BorderSide(color: Palette.line))),
            padding: const EdgeInsets.fromLTRB(Gap.md, Gap.sm, Gap.sm, Gap.sm),
            child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
              Row(children: [Expanded(child: r.first), if (hasActions) r.last]),
              const SizedBox(height: Gap.xs),
              Wrap(spacing: Gap.md, runSpacing: Gap.xs, children: [
                for (var i = 1; i < r.length - (hasActions ? 1 : 0); i++)
                  if (head[i].isNotEmpty)
                    SizedBox(
                      width: widths[i] > 300 ? box.maxWidth : cell,
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
                        Text(head[i], style: st, maxLines: 1, overflow: TextOverflow.ellipsis),
                        r[i],
                      ]),
                    ),
              ]),
            ]),
          ),
      ]);
    });
  }

  @override
  Widget build(BuildContext context) {
    final st = Theme.of(context).textTheme.labelSmall;
    if (isPhone(context)) {
      return Container(
        decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
        clipBehavior: Clip.antiAlias,
        child: _phone(context, st),
      );
    }
    return Container(
      decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      clipBehavior: Clip.antiAlias,
      child: Column(children: [
        Container(color: Palette.card2, child: _line([for (final h in head) Text(h, style: st)])),
        for (final r in rows)
          DecoratedBox(
            decoration: BoxDecoration(border: Border(top: BorderSide(color: Palette.line))),
            child: ConstrainedBox(constraints: const BoxConstraints(minHeight: 52), child: _line(r)),
          ),
      ]),
    );
  }
}

/// Search any NSE stock by symbol or name; each result shows its price and a Trade button.
class _SearchBox extends StatelessWidget {
  const _SearchBox({required this.controller, required this.focus, required this.results, required this.onChanged, required this.onPick});
  final TextEditingController controller;
  final FocusNode focus;
  final List<Map<String, dynamic>> results;
  final ValueChanged<String> onChanged;
  final ValueChanged<Map<String, dynamic>> onPick;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Container(
      decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      padding: const EdgeInsets.all(Gap.md),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        CallbackShortcuts(
          bindings: {
            const SingleActivator(LogicalKeyboardKey.enter): () {
              if (results.isNotEmpty) onPick(results.first);
            },
          },
          child: TextField(
            controller: controller,
            focusNode: focus,
            textCapitalization: TextCapitalization.characters,
            decoration: const InputDecoration(
              prefixIcon: Icon(Icons.search, size: 20),
              hintText: 'Search any NSE stock by symbol or name, like RELIANCE or Tata Motors, then press Trade',
            ),
            onChanged: onChanged,
          ),
        ),
        for (final r in results.take(8))
          InkWell(
            onTap: () => onPick(r),
            borderRadius: BorderRadius.circular(Radii.sm),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: Gap.sm, vertical: Gap.sm),
              child: Row(children: [
                SizedBox(width: 140, child: Text('${r['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600))),
                Expanded(child: Text('${r['name'] ?? ''}', style: t.textTheme.bodySmall, overflow: TextOverflow.ellipsis)),
                if (r['quote'] is Map) ...[
                  Text('₹${fmtNum((r['quote'] as Map)['ltp'])}', style: const TextStyle(fontFeatures: tabular)),
                  const SizedBox(width: Gap.sm),
                  SourceDot.of(r['quote'] as Map?),
                  const SizedBox(width: Gap.md),
                ],
                FilledButton.tonal(onPressed: () => onPick(r), child: const Text('Trade')),
              ]),
            ),
          ),
      ]),
    );
  }
}

/// The capital, risk, position size, intraday cutoff, charges and slippage dialog (Paper trading and Settings).
/// Returns what to save, or null when cancelled.
Future<Map<String, dynamic>?> paperMoneyDialog(BuildContext context, Map s, String asOf) async {
  final cap = TextEditingController(text: '${(s['capital'] as num? ?? 100000).round()}');
  final risk = TextEditingController(text: '${s['risk_pct'] ?? 1}');
  final maxPos = TextEditingController(text: '${s['max_position_pct'] ?? 20}');
  final cutoff = TextEditingController(text: '${s['intraday_cutoff'] ?? '15:15'}');
  var costs = s['costs'] != false;
  var slip = '${s['slippage'] ?? 'auto'}' != 'off';
  final ok = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: const Text('Paper trading money'),
      content: SizedBox(
        width: 440,
        child: StatefulBuilder(
          // scrolls on a short screen (a phone, or with the keyboard up)
          builder: (ctx, setDialog) => SingleChildScrollView(child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            TextField(controller: cap, decoration: const InputDecoration(labelText: 'Pretend capital', prefixText: '₹ ')),
            const SizedBox(height: Gap.md),
            TextField(
                controller: risk,
                decoration: const InputDecoration(
                    labelText: 'Risk per trade', suffixText: '%', helperText: "The suggested quantity loses this share of the capital if the stop is hit")),
            const SizedBox(height: Gap.md),
            TextField(
                controller: maxPos,
                decoration: const InputDecoration(
                    labelText: 'Largest position', suffixText: '% of capital', helperText: 'No suggested quantity costs more than this')),
            const SizedBox(height: Gap.md),
            TextField(
                controller: cutoff,
                decoration: const InputDecoration(
                    labelText: 'Last intraday paper trade', helperText: 'No new intraday paper trades after this time (they close at 15:20)')),
            const SizedBox(height: Gap.md),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              value: costs,
              onChanged: (v) => setDialog(() => costs = v),
              title: const Text('Take off charges'),
              subtitle: Text('Brokerage, STT, exchange, SEBI, stamp duty and GST from a discount broker\'s schedule${asOf.isNotEmpty ? ' (as of $asOf)' : ''}'),
            ),
            SwitchListTile(
              contentPadding: EdgeInsets.zero,
              value: slip,
              onChanged: (v) => setDialog(() => slip = v),
              title: const Text('Allow for slippage'),
              subtitle: const Text('Market orders and stops fill a little worse, more on thinly traded stocks'),
            ),
          ])),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
      ],
    ),
  );
  final out = ok == true
      ? <String, dynamic>{
          'capital': cap.text.replaceAll(',', '').trim(),
          'risk_pct': risk.text.trim(),
          'max_position_pct': maxPos.text.trim(),
          'intraday_cutoff': cutoff.text.trim(),
          'costs': costs,
          'slippage': slip ? 'auto' : 'off',
        }
      : null;
  cap.dispose();
  risk.dispose();
  maxPos.dispose();
  cutoff.dispose();
  return out;
}

