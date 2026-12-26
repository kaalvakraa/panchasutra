// Paper trading: search any stock, place pretend trades at real prices, and watch the profit or loss move every
// second. Nothing here ever sends an order to a broker; the trades are kept on this computer.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../levels.dart';
import '../presence.dart';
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
  String _found = '';                 // the text the results belong to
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
        _timer = Timer.periodic(const Duration(seconds: 1), (_) {
          if (AppPresence.shown) load();                     // nothing while the window is hidden
        });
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
      setState(() {
        results = [for (final r in (d['results'] as List? ?? const [])) Map<String, dynamic>.from(r as Map)];
        _found = q.trim();
      });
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

  void details(Map<String, dynamic> tr) => showDialog<void>(
        context: context,
        builder: (_) => _Details(tr, app.engine.get('/api/ps/paper/journal', {'trade': '${tr['id']}'}).then(
            (d) => [for (final e in (d['journal'] as List? ?? const [])) Map<String, dynamic>.from(e as Map)])),
      );

  Future<void> editLevels(Map<String, dynamic> tr) async {
    final open = tr['status'] == 'open', buy = tr['side'] != 'sell';
    final stop = TextEditingController(text: tr['stop'] is num ? (tr['stop'] as num).toStringAsFixed(2) : '');
    final levels = Levels(
      targets: tr['targets'] as List? ?? [if (tr['target'] is num) {'price': tr['target'], 'percent': 100}],
      trail: tr['trail'] ?? false,
      afterT1: tr['after_t1'] as String?,
      kind: _kindOf(tr),
    );
    final stopWas = stop.text, targetsWas = jsonEncode(levels.targets()), trailWas = jsonEncode(levels.trail()), afterWas = levels.afterT1;
    final from = ((open ? tr['ltp'] ?? tr['fill_price'] : tr['price'] ?? tr['ltp']) as num?)?.toDouble();
    final entry = ((open ? tr['fill_price'] : tr['price'] ?? tr['ltp']) as num?)?.toDouble();
    String? problem;
    String n(TextEditingController c) => c.text.replaceAll(',', '').trim();
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => Owns([stop, levels], child: AlertDialog(
        title: Text('Stop and targets for ${tr['symbol']}'),
        content: SizedBox(
          width: 520,
          child: StatefulBuilder(builder: (ctx, setDialog) => SingleChildScrollView(child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            if (tr['trail_note'] is String) Padding(padding: const EdgeInsets.only(bottom: Gap.md), child: Text('Trailing stop now: ${tr['trail_note']}', style: Theme.of(ctx).textTheme.bodySmall)),
            TextField(
              controller: stop,
              decoration: const InputDecoration(labelText: 'Stop (empty for none)', prefixText: '₹ ', helperText: 'A stop you loosen stays there until the trade makes a new best price'),
              onChanged: (_) => setDialog(() {}),
            ),
            const SizedBox(height: Gap.md),
            LevelsEditor(
              levels: levels,
              buy: buy,
              entry: entry,
              stop: Levels.number(stop.text),
              risk: (tr['first_risk'] as num?)?.toDouble(),
              qty: (tr['qty'] as num?)?.toInt() ?? 0,
              left: (tr['left'] as num?)?.toInt(),
            ),
          ]))),
        ),
        actions: [
          StatefulBuilder(builder: (ctx, setActions) => Row(children: [
            Expanded(child: problem == null ? const SizedBox.shrink() : Text(problem!, key: const Key('levels-problem'), style: TextStyle(color: Palette.warn))),
            const SizedBox(width: Gap.sm),
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            const SizedBox(width: Gap.sm),
            FilledButton(
              onPressed: () async {
                final targets = jsonEncode(levels.targets()) != targetsWas;
                final s = Levels.number(stop.text);
                // targets that were not touched are not checked again: the price may stand anywhere by now
                final wrong = levels.problem(buy: buy, entry: targets ? from : null, stop: stop.text.trim().isEmpty ? null : s ?? 0, from: open ? 'the price now' : 'the entry');
                if (wrong != null) return setActions(() => problem = wrong);
                try {
                  // only what was changed: the box shows the levels of when it was opened, and the stop may have trailed since
                  await app.engine.post('/api/ps/paper/modify', {
                    'id': tr['id'],
                    if (stop.text != stopWas) 'stop': n(stop),
                    if (targets) ...{'targets': levels.targets(), 'filled': levels.filled},
                    if (jsonEncode(levels.trail()) != trailWas) 'trail': levels.trail(),
                    if (levels.afterT1 != afterWas) 'after_t1': levels.afterT1,
                  });
                  if (ctx.mounted) Navigator.pop(ctx, true);
                } on ApiError catch (e) {
                  if (ctx.mounted) setActions(() => problem = e.message);
                }
              },
              child: const Text('Save'),
            ),
          ])),
        ],
      )),
    );
    if (ok != true || !mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Saved the stop and targets for ${tr['symbol']}.')));
    load();
  }

  Future<void> editSettings() async {
    final body = await paperMoneyDialog(context, app.engine, (data?['settings'] as Map?) ?? const {}, '${data?['costs_as_of'] ?? ''}');
    if (body == null || !mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Saved. Suggested quantities now use these numbers.')));
    load();
  }

  Future<void> exportCsv() async {
    try {
      final r = await app.engine.post('/api/ps/paper/export', const {});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text('Saved every paper trade to ${r['path']}'),
          duration: const Duration(seconds: 8),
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
        info: 'Pretend trades at real prices; nothing is sent to your broker. Stops, targets and trailing stops are watched only while the app is open '
            'and gets live prices; for days it was closed, a delivery trade is checked later on that day\'s candle. ${feed['text'] ?? ''}',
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
                builder: (_, sc) => _lazyList(sc, [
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
                    onEnter: () async {
                      if (_found != search.text.trim()) await find(search.text);         // the list may still be that of an earlier text
                      if (mounted && results.isNotEmpty && _found == search.text.trim()) trade('${results.first['symbol']}');
                    },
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
                      onTap: (i) => details(open[i]),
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
                      onTap: (i) => details(history[i]),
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

  /// The next target, and which one it is when there are several.
  Widget _nextTarget(ThemeData t, Map<String, dynamic> tr) {
    final n = tr['next_target'] as Map?;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
      Text(fmtNum(tr['target']), style: TextStyle(color: Palette.bull, fontFeatures: tabular)),
      if (n != null && (n['of'] as num) > 1) Text('T${n['n']} of ${n['of']}', style: t.textTheme.bodySmall),
    ]);
  }

  Widget _stop(ThemeData t, Map<String, dynamic> tr) {
    final on = trailShort(tr['trail']) != 'off';
    return Tooltip(
      message: on ? [tr['trail_words'] ?? trailWords(tr['trail'], kind: _kindOf(tr)), if (tr['trail_note'] != null) '${tr['trail_note']}'].join('\n') : 'Fixed stop',
      child: FittedBox(fit: BoxFit.scaleDown, alignment: Alignment.centerLeft, child: Row(mainAxisSize: MainAxisSize.min, children: [
        if (on) ...[Icon(Icons.trending_up, size: 14, color: Palette.text2), const SizedBox(width: 4)],
        Text(fmtNum(tr['stop']), style: TextStyle(color: Palette.bear, fontFeatures: tabular)),
      ])),
    );
  }

  static bool _partly(Map<String, dynamic> tr) => tr['left'] is num && tr['left'] != tr['qty'];

  List<Widget> _openRow(ThemeData t, Map<String, dynamic> tr) => [
        _stock(t, tr),
        Text(_partly(tr) ? '${tr['left']} of ${tr['qty']}' : '${tr['qty']}', style: const TextStyle(fontFeatures: tabular)),
        Text(fmtNum(tr['fill_price']), style: const TextStyle(fontFeatures: tabular)),
        _live(t, tr),
        Tooltip(
          message: 'If you closed now: ₹${fmtNum(tr['gross_pnl'])} on the price, less about ₹${fmtNum(tr['costs_est'] ?? 0)} in charges and slippage',
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Pnl(tr['pnl'] as num?, pct: tr['pnl_pct'] as num?),
            if (_partly(tr)) Text('booked ${fmtInr(tr['booked'])}', style: t.textTheme.bodySmall, maxLines: 1, overflow: TextOverflow.ellipsis),
          ]),
        ),
        _stop(t, tr),
        _nextTarget(t, tr),
        Wrap(alignment: WrapAlignment.end, crossAxisAlignment: WrapCrossAlignment.center, children: [
          IconButton(tooltip: 'Change stop, targets or trailing', onPressed: () => editLevels(tr), icon: const Icon(Icons.edit_outlined, size: 18)),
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
        _stop(t, tr),
        _nextTarget(t, tr),
        Wrap(alignment: WrapAlignment.end, crossAxisAlignment: WrapCrossAlignment.center, children: [
          IconButton(tooltip: 'Change stop, targets or trailing', onPressed: () => editLevels(tr), icon: const Icon(Icons.edit_outlined, size: 18)),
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
        Text([
          if ((tr['parts'] as List? ?? const []).length > 1)
            [for (final p in tr['parts'] as List) '${(p as Map)['why']}'].join(', then ')
          else if ('${tr['exit_reason'] ?? tr['note'] ?? ''}'.isNotEmpty) '${tr['exit_reason'] ?? tr['note']}',
          if (tr['r'] is num) _r(tr['r'] as num),
          if (tr['exit_time'] != null) fmtWhen('${tr['exit_time']}'.substring(0, 16)),
        ].join(' · '),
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

String _r(num r) => '${r > 0 ? '+' : (r < 0 ? '−' : '')}${r.abs().toStringAsFixed(1)}R';

String _kindOf(Map tr) => tr['product'] == 'intraday' ? 'intraday' : 'eod';

/// Everything about one trade: its targets, the parts sold, where the stop stands, and its journal.
class _Details extends StatelessWidget {
  const _Details(this.tr, this.journal);
  final Map<String, dynamic> tr;
  final Future<List<Map<String, dynamic>>> journal;

  static String _line(Map<String, dynamic> e) {
    final px = e['price'] is num ? ' at ₹${fmtNum(e['price'])}' : '';
    final was = e['was'] is num ? ' (it was ₹${fmtNum(e['was'])})' : '';
    return switch ('${e['kind']}') {
      'order' => 'Order placed',
      'filled' => 'Filled$px',
      'part closed' => '${e['qty']} shares out$px, ${e['reason']}; ${e['left']} left',
      'closed' => 'Closed$px, ${e['reason']}',
      'trailed' => 'The trailing stop moved to ₹${fmtNum(e['stop'])}$was',
      'stop moved' => 'The stop moved to ₹${fmtNum(e['stop'])}$was, because ${e['why']}',
      'changed' => 'You changed ${[
          if (e.containsKey('stop')) 'the stop to ${e['stop'] == null ? 'none' : '₹${fmtNum(e['stop'])}'}',
          if (e.containsKey('targets') || e.containsKey('target')) 'the targets',
          if (e.containsKey('price')) 'the entry price',
          if (e.containsKey('trail')) 'the trailing stop',
          if (e.containsKey('after_t1')) 'what the stop does after target 1',
        ].join(', ')}',
      'missed days' => 'Checked for the time the app was closed, ${fmtWhen('${e['first']}')}${e['first'] == e['last'] ? '' : ' to ${fmtWhen('${e['last']}')}'}',
      'split' => 'Split or bonus: ${e['was']} shares became ${e['qty']}',
      'cancelled' => 'Cancelled',
      _ => '${e['kind']}',
    };
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final small = t.textTheme.bodySmall;
    final open = tr['status'] == 'open', buy = tr['side'] != 'sell';
    final parts = [for (final p in (tr['parts'] as List? ?? const [])) p as Map];
    final targets = [for (final g in (tr['targets'] as List? ?? const [])) g as Map];
    return AlertDialog(
      title: Text('${buy ? 'Buy' : 'Sell'} ${tr['qty']} ${tr['symbol']}'),
      content: SizedBox(
        width: 560,
        child: SingleChildScrollView(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
            Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
              Stat('Entry', '₹${fmtNum(tr['fill_price'])}'),
              if (open) Stat('Shares left', '${tr['left'] ?? tr['qty']} of ${tr['qty']}'),
              if (open && parts.isNotEmpty) Stat('Booked', fmtInr(tr['booked']), color: (tr['booked'] as num? ?? 0) >= 0 ? Palette.bull : Palette.bear),
              Stat(open ? 'Whole trade now' : 'Result', fmtInr(open ? tr['total_pnl'] ?? tr['pnl'] : tr['pnl']),
                  color: ((open ? tr['total_pnl'] ?? tr['pnl'] : tr['pnl']) as num? ?? 0) >= 0 ? Palette.bull : Palette.bear),
              if (tr['r'] is num) Stat('In R', _r(tr['r'] as num)),
            ]),
            const SizedBox(height: Gap.xs),
            Text('After charges.${tr['r'] is num ? ' 1R is the ₹${fmtNum(tr['first_risk'])} a share first at risk.' : ''}', style: small),
            if (targets.isNotEmpty) const SectionLabel('Targets'),
            for (final (i, g) in targets.indexed)
              Text('Target ${i + 1}: ₹${fmtNum(g['price'])}, ${g['qty']} share${g['qty'] == 1 ? '' : 's'}'
                  '${g['done'] == true ? (g['qty'] == 0 ? ', passed' : ', hit') : (g['qty'] == 0 ? ': too few shares to sell a part here' : '')}'),
            if (parts.isNotEmpty) const SectionLabel('Parts closed'),
            for (final p in parts) ...[
              Wrap(spacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.center, children: [
                Text('${p['qty']} at ₹${fmtNum(p['price'])}, ${p['why']}'),
                Pnl(p['pnl'] as num?),
                Text(fmtWhen('${p['time']}'.substring(0, 16)), style: small),
              ]),
              if (p['note'] != null) Text('${p['note']}', style: small),
            ],
            if (open) ...[
              const SectionLabel('Stop'),
              Text(tr['stop'] is num ? '₹${fmtNum(tr['stop'])}. ${tr['trail_words'] ?? trailWords(tr['trail'], kind: _kindOf(tr))}.' : 'No stop. ${tr['trail_words'] ?? ''}'),
              if (tr['trail_note'] != null) Text('Now: ${tr['trail_note']}', style: small),
              if (trailShort(tr['trail']) != 'off') Text('Trailing works only while the app is open and gets live prices.', style: small),
            ],
            const SectionLabel('What happened'),
            FutureBuilder(
              future: journal,
              builder: (_, s) => s.hasError
                  ? Text('The journal could not be read.', style: small)
                  : s.data == null
                      ? const LinearProgressIndicator(minHeight: 2)
                      : Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          for (final e in s.data!) ...[
                            Text('${fmtWhen('${e['time']}'.substring(0, 16))}: ${_line(e)}', style: small),
                            if (e['note'] != null) Text('   ${e['note']}', style: small),
                          ],
                        ]),
            ),
          ]),
        ),
      ),
      actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('Done'))],
    );
  }
}

/// A simple table in a card: a header line and rows of cells; widths are each column's share (0 means 200).
class _Table extends StatelessWidget {
  const _Table({required this.head, required this.widths, required this.rows, this.onTap});

  /// A click on a row (its number), outside its buttons.
  final ValueChanged<int>? onTap;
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

  @override
  Widget build(BuildContext context) {
    final st = Theme.of(context).textTheme.labelSmall;
    return Container(
      decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      clipBehavior: Clip.antiAlias,
      child: Column(children: [
        Container(color: Palette.card2, child: _line([for (final h in head) Text(h, style: st)])),
        for (final (i, r) in rows.indexed)
          DecoratedBox(
            decoration: BoxDecoration(border: Border(top: BorderSide(color: Palette.line))),
            child: Material(
              type: MaterialType.transparency,
              child: InkWell(
                onTap: onTap == null ? null : () => onTap!(i),
                child: ConstrainedBox(constraints: const BoxConstraints(minHeight: 52), child: _line(r)),
              ),
            ),
          ),
      ]),
    );
  }
}

/// Search any NSE stock by symbol or name; each result shows its price and a Trade button.
class _SearchBox extends StatelessWidget {
  const _SearchBox({required this.controller, required this.focus, required this.results, required this.onChanged, required this.onPick, required this.onEnter});
  final VoidCallback onEnter;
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
              onEnter();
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
/// Saves them itself, and stays open with what you typed when the engine refuses a value. Returns what was saved, or null
/// when cancelled.
Future<Map<String, dynamic>?> paperMoneyDialog(BuildContext context, Engine engine, Map s, String asOf) async {
  String? problem;
  final cap = TextEditingController(text: '${(s['capital'] as num? ?? 100000).round()}');
  final risk = TextEditingController(text: '${s['risk_pct'] ?? 1}');
  final maxPos = TextEditingController(text: '${s['max_position_pct'] ?? 20}');
  final cutoff = TextEditingController(text: '${s['intraday_cutoff'] ?? '15:15'}');
  var costs = s['costs'] != false;
  var slip = '${s['slippage'] ?? 'auto'}' != 'off';
  final day = Levels(trail: s['trail_intraday'] ?? s['trail'] ?? 'smart', afterT1: s['after_t1'] as String?, kind: 'intraday');
  final keep = Levels(trail: s['trail_delivery'] ?? s['trail'] ?? 'smart');
  Map<String, dynamic> body() => {
        'capital': cap.text.replaceAll(',', '').trim(),
        'risk_pct': risk.text.trim(),
        'max_position_pct': maxPos.text.trim(),
        'intraday_cutoff': cutoff.text.trim(),
        'costs': costs,
        'slippage': slip ? 'auto' : 'off',
        'trail_intraday': day.trail(),
        'trail_delivery': keep.trail(),
        'after_t1': day.afterT1,
      };
  return showDialog<Map<String, dynamic>>(
    context: context,
    builder: (ctx) => Owns([cap, risk, maxPos, cutoff, day, keep], child: StatefulBuilder(builder: (ctx, setDialog) => AlertDialog(
      title: const Text('Paper trading money'),
      content: SizedBox(
        width: 440,
        child: SingleChildScrollView(                  // a laptop at 125% or 150% has no room for all of it
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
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
            const SizedBox(height: Gap.sm),
            Text('What a new trade starts with. Each ticket can change it.', style: Theme.of(ctx).textTheme.bodySmall),
            const SizedBox(height: Gap.md),
            LevelsEditor(levels: day, buy: true, showTargets: false, showNote: false, trailLabel: 'Trailing stop, new intraday trades'),
            const SizedBox(height: Gap.md),
            LevelsEditor(levels: keep, buy: true, showTargets: false, showAfter: false, trailLabel: 'Trailing stop, new delivery trades'),
          ]),
        ),
      ),
      actions: [
        if (problem != null) SizedBox(width: 260, child: Text(problem!, style: TextStyle(color: Palette.warn))),
        TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
        FilledButton(
          onPressed: () async {
            final wrong = day.problem(buy: true, stop: 1) ?? keep.problem(buy: true, stop: 1);
            if (wrong != null) return setDialog(() => problem = wrong);
            final b = body();
            try {
              await engine.post('/api/ps/paper/settings', b);
              if (ctx.mounted) Navigator.pop(ctx, b);
            } on ApiError catch (e) {
              if (ctx.mounted) setDialog(() => problem = e.message);
            }
          },
          child: const Text('Save'),
        ),
      ],
    ))),
  );
}

/// A list that builds only the parts on screen (the Paper section refreshes every second while it is shown).
Widget _lazyList(ScrollController sc, List<Widget> items) => ListView.builder(
      controller: sc,
      padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.xl),
      itemCount: items.length,
      itemBuilder: (_, i) => items[i],
    );
