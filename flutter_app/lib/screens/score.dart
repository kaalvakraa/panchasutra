// Top 10 score: stocks ranked by how many filter families agree (long and short counted apart, conflicts shown, not
// netted), each with how it can be traded, warnings, the conditions behind it and its SHAP explanation.
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../presence.dart';
import '../scroll.dart';
import '../stock_window.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../ui_state.dart';
import '../widgets.dart';
import 'calls.dart';
import 'calls_export.dart';
import 'calls_table.dart';

class ScoreScreen extends StatefulWidget {
  const ScoreScreen({super.key});
  @override
  State<ScoreScreen> createState() => _ScoreScreenState();
}

class _ScoreScreenState extends State<ScoreScreen> {
  String kind = UiState.get<String>('top10_kind') ?? 'eod';
  Map<String, dynamic>? data;
  String? error;
  bool loading = false;
  late final AppState app = AppScope.read(context);
  late final LiveQuotes live = LiveQuotes(app.engine);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      app.scansDone.addListener(load);
      AppPresence.stockWindowsOpen.addListener(_chartClosed);
      load();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    live.active = TickerMode.valuesOf(context).enabled;
  }

  @override
  void dispose() {
    app.scansDone.removeListener(load);
    AppPresence.stockWindowsOpen.removeListener(_chartClosed);
    _again?.cancel();
    listFocus.dispose();
    live.dispose();
    super.dispose();
  }

  Future<void> trade(Map<String, dynamic> e) async {
    final tr = await showPaperTrade(context,
        symbol: '${e['symbol']}',
        plan: e['plan'] is Map ? Map<String, dynamic>.from(e['plan'] as Map) : null,
        kind: '${e['plan_kind'] ?? (kind == 'eod' ? 'eod' : 'intraday')}',
        origin: 'Top 10 #${e['rank']}');
    if (mounted) tradePlaced(context, tr);
  }

  String? _only(Map e) => e['plan_kind'] == 'intraday' ? (data?['info_only'] as String?) : null;

  /// The user's own calls, by stock and kind ("TCS|eod"), and the trailing stops' usual numbers.
  Map<String, Map<String, dynamic>> calls = const {};
  Map? trailDefaults;

  /// The kind of plan a stock of this list has: in "Both", the one it came from.
  String _kindOf(Map e) => kind == 'combined' ? (e['plan_kind'] == 'intraday' ? 'intraday' : 'eod') : kind;
  String _callKey(Map e) => '${e['symbol']}|${_kindOf(e)}';

  Future<void> loadCalls() async {
    if (!mounted) return;
    try {
      final d = await app.engine.get('/api/ps/calls', {'kind': 'all'});
      if (!mounted) return;
      setState(() {
        calls = {for (final c in d['calls'] as List? ?? const []) '${(c as Map)['symbol']}|${c['kind']}': Map<String, dynamic>.from(c)};
        trailDefaults = d['defaults'] as Map?;
      });
    } catch (_) {
      // the list stands without them; the buttons say what is wrong when they are used
    }
  }

  void _chartClosed() {
    if (AppPresence.stockWindowsOpen.value == 0) loadCalls();
  }

  /// The table for these stocks. The rows are made here, once: a scan that finishes while it is open does not touch them.
  Future<void> enterLevels(List stocks) async {
    await loadCalls();
    if (!mounted || stocks.isEmpty) return;
    final rows = [
      for (final e in stocks)
        CallRow(
            symbol: '${(e as Map)['symbol']}',
            kind: _kindOf(e),
            plan: e['plan'] is Map ? Map<String, dynamic>.from(e['plan'] as Map) : null,
            price: (live.quotes['${e['symbol']}']?['ltp'] as num?) ?? (e['close'] as num?),
            saved: calls[_callKey(e)])
    ];
    await showCallsTable(context, rows, title: rows.length == 1 ? '${rows.first.symbol}: my levels' : 'Enter my levels: Top 10', defaults: trailDefaults);
    await loadCalls();
  }

  int _run = 0;            // counts what was asked for: a late answer for a list you have left is dropped

  /// Asks again while the engine still works out why each stock is here (the list itself does not wait for that).
  Timer? _again;

  Future<void> load() async {
    if (!mounted) return;
    _again?.cancel();
    final run = ++_run;
    setState(() => loading = true);
    unawaited(loadCalls());
    try {
      final d = await app.engine.get('/api/ps/score', {'kind': kind});
      if (mounted && run == _run) {
        setState(() {
          data = d;
          error = null;
        });
        live.symbols = [for (final e in (d['top'] as List?) ?? const []) '${(e as Map)['symbol']}'];
        if (d['why_pending'] == true) _again = Timer(const Duration(seconds: 3), load);
      }
    } catch (e) {
      if (mounted && run == _run) setState(() => error = e.toString());
    } finally {
      if (mounted && run == _run) setState(() => loading = false);
    }
  }

  static const _tight = ButtonStyle(visualDensity: VisualDensity.compact);

  /// The stock shown on the right (wide windows), by symbol so it survives a reload.
  String? picked;
  final listFocus = FocusNode(debugLabel: 'top 10 list');

  void _move(List top, int by) {
    if (top.isEmpty) return;
    final i = top.indexWhere((e) => e['symbol'] == picked);
    final j = ((i < 0 ? 0 : i) + by).clamp(0, top.length - 1);
    setState(() => picked = '${top[j]['symbol']}');
  }

  @override
  Widget build(BuildContext context) {
    final top = (data?['top'] as List?) ?? const [];
    final scans = (data?['scans'] as List?) ?? const [];
    final info = scans.isEmpty
        ? null
        : '${scans.map((s) => '${s['kind'] == 'eod' ? 'End of day' : 'Intraday'} · ${fmtScan(s as Map)} · '
            '${s['n_symbols'] ?? 0}${s['universe'] is num ? '/${s['universe']}' : ''} stocks').join(' and ')} · '
            '${data?['ranked'] ?? 0} matched at least one filter';
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(title: 'Top 10 score', signals: true, info: info, icon: Icons.emoji_events, actions: [
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(value: 'eod', label: Text('End of day')),
            ButtonSegment(value: 'intraday', label: Text("Today's intraday")),
            ButtonSegment(value: 'combined', label: Text('Both')),
          ],
          selected: {kind},
          showSelectedIcon: false,
          onSelectionChanged: (s) {
            setState(() => kind = s.first);
            UiState.set('top10_kind', s.first);
            load();
          },
        ),
        IconButton(tooltip: 'Reload', onPressed: loading ? null : load, icon: const Icon(Icons.refresh)),
      ]),
      const MarketLine(),
      Padding(
        padding: EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, lowWindow(context) ? 2 : Gap.sm),
        child: Wrap(spacing: Gap.sm, runSpacing: Gap.xs, children: [
          FilledButton.tonalIcon(
              style: _tight, onPressed: top.isEmpty ? null : () => enterLevels(top), icon: const Icon(Icons.edit_note, size: 18), label: const Text('Enter my levels')),
          OutlinedButton.icon(
              style: _tight,
              onPressed: () => showCallsExport(context, kind: kind),
              icon: const Icon(Icons.picture_as_pdf_outlined, size: 17),
              label: const Text('Export all calls to PDF')),
          TextButton.icon(
              style: _tight,
              onPressed: () async {
                await showMyCalls(context, kind: kind, top: {for (final e in top) _callKey(e as Map)});
                await loadCalls();
              },
              icon: const Icon(Icons.list_alt, size: 17),
              label: Text(calls.isEmpty ? 'My calls' : 'My calls (${calls.length})')),
        ]),
      ),
      if (loading) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
      Expanded(
        child: error != null
            ? Message(error!, error: true, onRetry: load)
            : data == null
                ? const SizedBox.shrink()
                : top.isEmpty
                    ? Message(scans.isEmpty
                        ? 'No scan yet. The first one runs once the price history has downloaded, or run one from the End of day or Intraday section.'
                        : 'No stock matched any filter in this scan.')
                    : ListenableBuilder(listenable: live, builder: (context, _) => LayoutBuilder(builder: (context, box) {
                        final entries = [for (final e in top) Map<String, dynamic>.from(e as Map)];
                        if (box.maxWidth < 1000) {
                          // narrow window: one card per stock, the SHAP panel folded
                          return ScrollArea(
                            builder: (_, sc) => ListView.builder(
                              controller: sc,
                              padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, Gap.xl),
                              itemCount: entries.length,
                              itemBuilder: (_, i) => Padding(
                                padding: const EdgeInsets.only(bottom: Gap.md),
                                child: Card(
                                    margin: EdgeInsets.zero,
                                    child: Padding(
                                        padding: const EdgeInsets.all(Gap.lg),
                                        child: _Detail(entries[i], compact: true, kindTf: kind == 'eod' ? '1d' : '5m', quote: live.quotes['${entries[i]['symbol']}'], infoOnly: _only(entries[i]), onTrade: () => trade(entries[i]), call: calls[_callKey(entries[i])], onCall: () => enterLevels([entries[i]])))),
                              ),
                            ),
                          );
                        }
                        final sel = entries.firstWhere((e) => e['symbol'] == picked, orElse: () => entries.first);
                        return Padding(
                          padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, Gap.lg),
                          child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                            SizedBox(
                              width: 400,
                              child: Card(
                                margin: EdgeInsets.zero,
                                child: Focus(
                                  focusNode: listFocus,
                                  onKeyEvent: (_, ev) {
                                    if (ev is! KeyDownEvent && ev is! KeyRepeatEvent) return KeyEventResult.ignored;
                                    if (ev.logicalKey == LogicalKeyboardKey.arrowDown) {
                                      _move(entries, 1);
                                      return KeyEventResult.handled;
                                    }
                                    if (ev.logicalKey == LogicalKeyboardKey.arrowUp) {
                                      _move(entries, -1);
                                      return KeyEventResult.handled;
                                    }
                                    // Enter opens the chart, P the paper ticket, for the selected stock
                                    final cur = sel;
                                    if (ev is KeyDownEvent) {
                                      if (ev.logicalKey == LogicalKeyboardKey.enter || ev.logicalKey == LogicalKeyboardKey.numpadEnter) {
                                        openStockWindow(context, '${cur['symbol']}', tf: kind == 'eod' ? '1d' : '5m',
                                            sub: 'Top 10 #${cur['rank']} · ${directionWord(cur['direction'] as String?)}');
                                        return KeyEventResult.handled;
                                      }
                                      if (ev.logicalKey == LogicalKeyboardKey.keyP) {
                                        trade(cur);
                                        return KeyEventResult.handled;
                                      }
                                    }
                                    return KeyEventResult.ignored;
                                  },
                                  child: ScrollArea(
                                    thumbAlways: false,
                                    builder: (_, sc) => ListView.builder(
                                      controller: sc,
                                      padding: const EdgeInsets.symmetric(vertical: Gap.xs),
                                      itemCount: entries.length,
                                      itemExtent: 72,
                                      itemBuilder: (_, i) => _RankRow(
                                        entries[i],
                                        quote: live.quotes['${entries[i]['symbol']}'],
                                        call: calls[_callKey(entries[i])],
                                        selected: identical(entries[i], sel),
                                        onTap: () {
                                          listFocus.requestFocus();
                                          setState(() => picked = '${entries[i]['symbol']}');
                                        },
                                      ),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                            const SizedBox(width: Gap.lg),
                            Expanded(
                              child: Card(
                                margin: EdgeInsets.zero,
                                child: ScrollArea(
                                  builder: (_, sc) => SingleChildScrollView(
                                    key: PageStorageKey('detail-${sel['symbol']}'),
                                    controller: sc,
                                    padding: const EdgeInsets.all(Gap.xl),
                                    child: _Detail(sel, kindTf: kind == 'eod' ? '1d' : '5m', quote: live.quotes['${sel['symbol']}'], infoOnly: _only(sel), onTrade: () => trade(sel), call: calls[_callKey(sel)], onCall: () => enterLevels([sel])),
                                  ),
                                ),
                              ),
                            ),
                          ]),
                        );
                      })),
      ),
    ]);
  }
}

/// One stock in the ranked list: rank, name, price, the bullish and bearish count, and how many filters it matched.
class _RankRow extends StatelessWidget {
  const _RankRow(this.e, {required this.selected, required this.onTap, this.quote, this.call});

  /// The user's own call on this stock, when there is one.
  final Map<String, dynamic>? call;
  final Map<String, dynamic>? quote;
  final Map<String, dynamic> e;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final matched = (e['matched'] as num?) ?? 0, of = (e['of'] as num?) ?? 0;
    final rank = e['rank'] as int? ?? 0;
    final dir = e['direction'] as String?;
    final fams = (e['families_of'] as num?) ?? 0;
    return Semantics(
      selected: selected,
      button: true,
      label: 'Rank $rank, ${e['symbol']}, ${directionWord(dir)}, score ${fmtScore(e['score'])} of $fams families',
      child: Material(
        color: selected ? Palette.raised : Colors.transparent,
        child: InkWell(
          onTap: onTap,
          child: Container(
            decoration: BoxDecoration(
              border: Border(left: BorderSide(color: selected ? Palette.accent : Colors.transparent, width: 3)),
            ),
            padding: const EdgeInsets.symmetric(horizontal: Gap.md),
            child: Row(children: [
              Container(
                width: 30,
                height: 30,
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: rank <= 3 ? Palette.tint(Palette.accent, 0.25) : Palette.card2,
                  borderRadius: BorderRadius.circular(Radii.sm),
                ),
                child: Text('$rank',
                    style: TextStyle(fontWeight: FontWeight.w700, color: rank <= 3 ? Palette.accent : Palette.text2, fontFeatures: tabular)),
              ),
              const SizedBox(width: Gap.md),
              Expanded(
                child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Row(children: [
                    Flexible(child: Text('${e['symbol']}', overflow: TextOverflow.ellipsis, style: t.textTheme.titleSmall)),
                    const SizedBox(width: Gap.sm),
                    if (quote != null) ...[SourceDot.of(quote), const SizedBox(width: 5)],
                    TickingPrice((quote?['ltp'] as num?) ?? (e['close'] as num?), prefix: '₹', style: t.textTheme.bodySmall),
                    if (call != null) ...[
                      const SizedBox(width: Gap.sm),
                      Tooltip(
                        message: call!['complete'] == true ? 'My call: ${callLine(call!)}' : 'My call is not complete: ${call!['problem']}',
                        child: Text('my call', style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: call!['complete'] == true ? Palette.accent : Palette.warn)),
                      ),
                    ],
                  ]),
                  const SizedBox(height: 5),
                  _Meter(matched.toDouble(), of.toDouble(), bull: (e['bull'] as num?) ?? 0, bear: (e['bear'] as num?) ?? 0),
                  if (e['plan'] is Map) ...[
                    const SizedBox(height: 4),
                    Builder(builder: (_) {
                      final p = Map<String, dynamic>.from(e['plan'] as Map);
                      final at = planStage(p, (quote?['ltp'] as num?) ?? (e['close'] as num?));
                      final gone = at?.stage == PlanStage.off || at?.stage == PlanStage.late;
                      return Text(
                          gone
                              ? 'Setup over: ${at!.short}'
                              : '${sideWord('${p['side']}')} ${p['side'] == 'sell' ? 'below' : 'above'} ₹${fmtNum(p['entry'])} · stop ₹${fmtNum(p['stop'])}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: t.textTheme.bodySmall?.copyWith(fontSize: 12, color: gone ? Palette.text2 : p['side'] == 'sell' ? Palette.bear : Palette.bull));
                    }),
                  ],
                ]),
              ),
              const SizedBox(width: Gap.md),
              SizedBox(
                width: 70,
                child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.end, children: [
                  Text(fmtScore(e['score']), style: t.textTheme.titleMedium?.copyWith(fontFeatures: tabular, color: directionColor(dir))),
                  Text(dir == 'conflict' ? 'conflict' : 'of $fams fam.', style: t.textTheme.bodySmall?.copyWith(fontFeatures: tabular, color: dir == 'conflict' ? Palette.warn : null)),
                ]),
              ),
            ]),
          ),
        ),
      ),
    );
  }
}

/// How many of a stock's filters it matched, split into bullish (green) and bearish (red) parts.
class _Meter extends StatelessWidget {
  const _Meter(this.matched, this.of, {required this.bull, required this.bear});
  final double matched, of;
  final num bull, bear;

  @override
  Widget build(BuildContext context) {
    final total = of <= 0 ? 1.0 : of;
    final b = (bull / total).clamp(0.0, 1.0).toDouble(), r = (bear / total).clamp(0.0, 1.0 - b).toDouble();
    final rest = ((matched - bull - bear) / total).clamp(0.0, 1.0 - b - r).toDouble();
    return ClipRRect(
      borderRadius: BorderRadius.circular(Radii.pill),
      child: SizedBox(
        height: 6,
        width: double.infinity,
        child: Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          if (b > 0) Expanded(flex: (b * 1000).round(), child: ColoredBox(color: Palette.bull)),
          if (r > 0) Expanded(flex: (r * 1000).round(), child: ColoredBox(color: Palette.bear)),
          if (rest > 0) Expanded(flex: (rest * 1000).round(), child: ColoredBox(color: Palette.text2)),
          if (1 - b - r - rest > 0.001) Expanded(flex: ((1 - b - r - rest) * 1000).round(), child: ColoredBox(color: Palette.card2)),
        ]),
      ),
    );
  }
}

/// Everything about one stock, the part to act on first: the price now, the trade plan with a Paper trade button,
/// then why it ranks here (each matched filter with its two main conditions, all of them on a click), and the
/// model's view (SHAP), folded.
class _Detail extends StatelessWidget {
  const _Detail(this.e, {this.compact = false, this.quote, this.onTrade, this.kindTf = '1d', this.infoOnly, this.call, this.onCall});

  /// The user's own levels for this stock, and what opens their boxes.
  final Map<String, dynamic>? call;
  final VoidCallback? onCall;

  /// Why no paper trade can be opened now (after the intraday cutoff), as in the Intraday list; null when one can.
  final String? infoOnly;
  final Map<String, dynamic> e;

  /// The chart opens on the scan's timeframe: daily for end of day, 5 minutes for intraday.
  final String kindTf;
  final bool compact;
  final Map<String, dynamic>? quote;
  final VoidCallback? onTrade;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final filters = [for (final f in (e['filters'] as List?) ?? const []) Map<String, dynamic>.from(f as Map)];
    final near = (e['near'] as List?) ?? const [];
    final why = e['why'] as Map?;
    final plan = e['plan'] is Map ? Map<String, dynamic>.from(e['plan'] as Map) : null;
    final ltp = (quote?['ltp'] as num?) ?? (e['close'] as num?);
    final chg = quote?['chg_pct'] as num?;
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (compact) SizedBox(width: 40, child: Text('${e['rank']}', style: t.textTheme.headlineSmall?.copyWith(color: Palette.accent))),
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: Gap.md, runSpacing: Gap.xs, children: [
              StockLink('${e['symbol']}', tf: kindTf,
                  sub: 'Top 10 #${e['rank']} · ${directionWord(e['direction'] as String?)}', style: compact ? t.textTheme.titleMedium : t.textTheme.headlineSmall),
              TickingPrice(ltp, prefix: '₹', style: (compact ? t.textTheme.titleSmall : t.textTheme.titleLarge)?.copyWith(fontWeight: FontWeight.w600)),
              if (chg != null) Text('${chg >= 0 ? '▲ ' : '▼ '}${fmtPct(chg)} today', style: TextStyle(color: chg >= 0 ? Palette.bull : Palette.bear, fontFeatures: tabular)),
              if (quote != null) SourceDot.of(quote, label: true) else SourcePill('${e['symbol']}'),
              OutlinedButton.icon(
                onPressed: () => openStockWindow(context, '${e['symbol']}', tf: kindTf, sub: 'Top 10 #${e['rank']} · ${directionWord(e['direction'] as String?)}'),
                style: OutlinedButton.styleFrom(visualDensity: VisualDensity.compact),
                icon: const Icon(Icons.candlestick_chart_outlined, size: 16),
                label: const Text('Chart'),
              ),
            ]),
            const SizedBox(height: Gap.sm),
            Wrap(children: [
              Pill(directionWord(e['direction'] as String?), color: directionColor(e['direction'] as String?)),
              if (e['trade'] is Map) TradeTag(e['trade'] as Map, warnings: false),
              if ((e['bull'] ?? 0) > 0) Pill('${e['bull']} bullish', color: bullColor),
              if ((e['bear'] ?? 0) > 0) Pill('${e['bear']} bearish', color: bearColor),
              if (e['rvol'] != null) Pill('volume ${fmtNum(e['rvol'], 1)}x normal', color: ((e['rvol'] as num) >= 1.5) ? Palette.live : null),
              if (filters.any((f) => f['is_new'] == true)) Pill('new signal today', color: liveColor),
              if (((e['tags'] as List?) ?? const []).contains('range squeeze'))
                const Tooltip(
                  message: 'A narrow-range day (NR4, NR7 or NR21): the range is tightening. It has no direction, so it adds to neither score.',
                  child: Pill('range squeeze'),
                ),
            ]),
          ]),
        ),
        const SizedBox(width: Gap.md),
        Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Text(fmtScore(e['score']),
              style: t.textTheme.headlineMedium?.copyWith(fontWeight: FontWeight.w600, fontFeatures: tabular, color: directionColor(e['direction'] as String?))),
          Text('of ${e['families_of'] ?? 0} families', style: t.textTheme.bodySmall),
          Text('long ${fmtScore(e['long_score'])} · short ${fmtScore(e['short_score'])}', style: t.textTheme.bodySmall?.copyWith(fontFeatures: tabular)),
          Tooltip(
            message: 'Filters of one family (for example the DMI crossovers) count once per direction, so the score is the number of families.',
            child: Text(e['counts'] != null ? '${e['counts']}' : '${e['matched']} of ${e['of']} filters', style: t.textTheme.bodySmall),
          ),
        ]),
      ]),
      if (e['family_names'] is Map) _Families(e['family_names'] as Map, conflict: e['direction'] == 'conflict'),
      if (e['tie_break'] != null)
        Padding(
          padding: const EdgeInsets.only(top: Gap.xs),
          child: Text('Tie-break: ${e['tie_break']}', style: t.textTheme.bodySmall),
        ),
      if (e['trade'] is Map && ((e['trade'] as Map)['warnings'] as List? ?? const []).isNotEmpty)
        Padding(padding: const EdgeInsets.only(top: Gap.sm), child: TradeTag(e['trade'] as Map)),
      if (e['trade'] is Map && (e['trade'] as Map)['tradable'] != true)
        Padding(padding: const EdgeInsets.only(top: Gap.xs), child: Text('${(e['trade'] as Map)['why'] ?? ''}', style: t.textTheme.bodySmall)),
      const SizedBox(height: Gap.lg),
      if (plan != null)
        Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          if (infoOnly != null) Padding(padding: const EdgeInsets.only(bottom: Gap.sm), child: Text(infoOnly!, style: TextStyle(color: Palette.warn, fontSize: 12))),
          PlanCard(plan, ltp: ltp, onTrade: infoOnly == null ? onTrade : null),
        ])
      else
        Row(children: [
          Expanded(child: Text('No trade plan: no stored bars for this stock yet.', style: t.textTheme.bodySmall)),
          if (onTrade != null) FilledButton.tonalIcon(onPressed: onTrade, icon: const Icon(Icons.science_outlined, size: 18), label: const Text('Paper trade')),
        ]),
      if (onCall != null) Padding(padding: const EdgeInsets.only(top: Gap.md), child: _MyCall(call, onEdit: onCall!)),
      const SectionLabel('Why it ranks here'),
      for (final f in filters) _FilterReason(f),
      if (near.isNotEmpty)
        Padding(
          padding: const EdgeInsets.only(top: Gap.sm),
          child: Text('One condition short of ${near.length == 1 ? 'one more filter' : '${near.length} more filters'}: '
              '${near.take(3).map((n) => '#${n['filter_id']} ${n['title']} (needs ${n['missing']})').join('; ')}',
              style: t.textTheme.bodySmall),
        ),
      const SizedBox(height: Gap.md),
      Theme(
        data: t.copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          // folded while the model's test AUC is below 0.55 (a setting); it never picks or ranks the Top 10
          initiallyExpanded: why?['expand'] == true,
          tilePadding: EdgeInsets.zero,
          childrenPadding: const EdgeInsets.only(bottom: Gap.sm),
          expandedCrossAxisAlignment: CrossAxisAlignment.start,
          title: Wrap(spacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Text('What the 5-day model sees', style: t.textTheme.titleSmall),
            if ((why?['model'] as Map?)?['auc'] is num)
              Tooltip(
                message: 'AUC on days the model never trained on: 0.5 is a coin toss, 1.0 is perfect.',
                child: Pill('test AUC ${((why!['model'] as Map)['auc'] as num).toStringAsFixed(2)}', color: Palette.muted),
              ),
          ]),
          subtitle: Text(
              why == null
                  ? e['why_pending'] == true
                      ? 'Being worked out; it shows here in a few seconds'
                      : (e['why_error'] != null ? 'Not available: ${e['why_error']}' : 'Not available: the model is not trained yet')
                  : '${why['note'] ?? 'This model is only slightly better than chance; it does not decide the Top 10.'}',
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: t.textTheme.bodySmall),
          children: [if (e['why_pending'] != true) WhyPanel(why, error: e['why_error'] as String?)],
        ),
      ),
    ]);
  }
}

/// The user's own call under the app's plan, or the way to make one.
class _MyCall extends StatelessWidget {
  const _MyCall(this.c, {required this.onEdit});
  final Map<String, dynamic>? c;
  final VoidCallback onEdit;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), call = c;
    if (call == null) {
      return Align(alignment: Alignment.centerLeft, child: TextButton.icon(onPressed: onEdit, icon: const Icon(Icons.edit_note, size: 18), label: const Text('Enter my own levels for this stock')));
    }
    final full = call['complete'] == true;
    final rs = [for (final x in (call['targets'] as List?) ?? const []) if ((x as Map)['r_net'] is num) '${(x['r_net'] as num) > 0 ? '+' : ''}${fmtNum(x['r_net'])}R'];
    return Container(
      padding: const EdgeInsets.fromLTRB(Gap.lg, Gap.sm, Gap.sm, Gap.sm),
      decoration: BoxDecoration(color: Palette.card2, borderRadius: BorderRadius.circular(Radii.md), border: Border.all(color: full ? Palette.accent : Palette.warn)),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('My call: ${callLine(call)}', style: t.textTheme.titleSmall?.copyWith(fontFeatures: tabular)),
            Text(
                full
                    ? '${rs.isEmpty ? '' : 'Targets at ${rs.join(', ')} · '}${call['qty_used'] is num ? '${call['qty_used']} shares, ${fmtInr(call['risk_rupees'], digits: 0)} at risk' : call['qty_note'] ?? ''} · ${call['trail_words']}'
                    : 'Not complete: ${call['problem']}',
                style: t.textTheme.bodySmall?.copyWith(color: full ? null : Palette.warn)),
          ]),
        ),
        TextButton(onPressed: onEdit, child: const Text('Edit')),
      ]),
    );
  }
}

/// Which filter families agree, on each side. A family counts once however many of its filters hit.
class _Families extends StatelessWidget {
  const _Families(this.names, {required this.conflict});
  final Map names;
  final bool conflict;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    List<String> of(String k) => [for (final x in (names[k] as List?) ?? const []) '$x'];
    final parts = <InlineSpan>[];
    void add(String label, List<String> xs, Color c) {
      if (xs.isEmpty) return;
      if (parts.isNotEmpty) parts.add(const TextSpan(text: '   '));
      parts.add(TextSpan(text: '$label: ', style: TextStyle(color: c, fontWeight: FontWeight.w600)));
      parts.add(TextSpan(text: xs.join(', ')));
    }
    add('Long', of('long'), Palette.bull);
    add('Short', of('short'), Palette.bear);
    add('Setup', of('setup'), Palette.text2);
    if (parts.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.only(top: Gap.sm),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text.rich(TextSpan(children: parts), style: t.textTheme.bodySmall),
        if (conflict)
          Padding(
            padding: const EdgeInsets.only(top: 2),
            child: Text('Bullish and bearish families at once: shown side by side, not netted.', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
          ),
      ]),
    );
  }
}

/// One matched filter: its name and bias, its two main conditions, and the rest on a click.
class _FilterReason extends StatefulWidget {
  const _FilterReason(this.f);
  final Map<String, dynamic> f;
  @override
  State<_FilterReason> createState() => _FilterReasonState();
}

class _FilterReasonState extends State<_FilterReason> {
  bool all = false;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final f = widget.f;
    final conds = (f['conditions'] as List?) ?? const [];
    final shown = all ? conds : conds.take(2).toList();
    return Container(
      margin: const EdgeInsets.only(top: Gap.sm),
      padding: const EdgeInsets.fromLTRB(Gap.md, Gap.sm, Gap.md, Gap.sm),
      decoration: BoxDecoration(color: Palette.card2, borderRadius: BorderRadius.circular(Radii.sm), border: Border.all(color: Palette.border)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: Gap.sm, children: [
              Text('#${f['id']} ${f['title']}', style: const TextStyle(fontWeight: FontWeight.w600)),
              BiasPill(f['bias']),
              if (f['is_new'] == true) Pill('new today', color: liveColor),
            ]),
          ),
          if (conds.length > 2)
            TextButton(
              onPressed: () => setState(() => all = !all),
              child: Text(all ? 'Fewer' : 'All ${conds.length} conditions'),
            ),
        ]),
        Conditions(shown),
        if (!all && conds.length > 2) Padding(padding: const EdgeInsets.only(left: 4, top: 2), child: Text('and ${conds.length - 2} more', style: t.textTheme.bodySmall)),
      ]),
    );
  }
}

/// The SHAP explanation: the model's chance, then each indicator's push up or down as a bar.
class WhyPanel extends StatelessWidget {
  const WhyPanel(this.why, {super.key, this.error});
  final Map? why;
  final String? error;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    if (why == null) {
      return Text(
          error != null
              ? 'The 5-day model is not available: $error'
              : 'The 5-day model is not trained yet. It trains on your price history after the first download (see Settings).',
          style: t.textTheme.bodySmall);
    }
    final items = (why!['items'] as List?) ?? const [];
    final maxPts = items.fold<double>(0.5, (m, i) => ((i['points'] as num).abs().toDouble() > m ? (i['points'] as num).abs().toDouble() : m));
    final model = (why!['model'] as Map?) ?? const {};
    return Container(
      padding: const EdgeInsets.all(Gap.lg),
      decoration: BoxDecoration(
        color: Palette.card2,
        border: Border(left: BorderSide(color: Palette.accent, width: 3)),
        borderRadius: BorderRadius.circular(Radii.sm),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Wrap(spacing: Gap.sm, runSpacing: Gap.xs, crossAxisAlignment: WrapCrossAlignment.center, children: [
          Text('What the 5-day model sees', style: t.textTheme.titleSmall),
          if (why!['edge'] is Map) EdgeBadge(why!['edge'] as Map),
        ]),
        const SizedBox(height: 4),
        Text('${why!['text']}', style: t.textTheme.bodyMedium),
        const SizedBox(height: 8),
        for (final i in items) _ShapBar(i as Map, maxPts),
        const SizedBox(height: 6),
        Text(
            'Model trained on ${model['rows']} past bars of ${model['stocks']} stocks${model['auc'] is num ? '; test AUC ${model['auc']} (0.5 is a coin toss)' : ''}. '
            'It explains what the model looked at; it is not a forecast. The ranking is the family score.',
            style: t.textTheme.bodySmall),
      ]),
    );
  }
}

class _ShapBar extends StatelessWidget {
  const _ShapBar(this.i, this.maxPts);
  final Map i;
  final double maxPts;

  @override
  Widget build(BuildContext context) {
    final pts = (i['points'] as num).toDouble();
    final c = pts >= 0 ? bullColor : bearColor;
    final frac = (pts.abs() / maxPts).clamp(0.02, 1.0);
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 2),
      child: Row(children: [
        SizedBox(width: 260, child: Text('${i['label']}', style: const TextStyle(fontSize: 13), overflow: TextOverflow.ellipsis)),
        SizedBox(width: 70, child: Text('${i['shown']}', textAlign: TextAlign.right, style: const TextStyle(fontSize: 13))),
        const SizedBox(width: 10),
        Expanded(
          child: Row(children: [
            Expanded(
              child: Align(
                alignment: Alignment.centerRight,
                child: pts < 0 ? FractionallySizedBox(widthFactor: frac, child: Container(height: 10, decoration: BoxDecoration(color: c, borderRadius: BorderRadius.circular(2)))) : null,
              ),
            ),
            Container(width: 1, height: 14, color: Theme.of(context).dividerColor),
            Expanded(
              child: Align(
                alignment: Alignment.centerLeft,
                child: pts >= 0 ? FractionallySizedBox(widthFactor: frac, child: Container(height: 10, decoration: BoxDecoration(color: c, borderRadius: BorderRadius.circular(2)))) : null,
              ),
            ),
          ]),
        ),
        SizedBox(
            width: 72,
            child: Text('${pts >= 0 ? '+' : ''}${pts.toStringAsFixed(1)} pts',
                textAlign: TextAlign.right, style: TextStyle(fontSize: 13, color: c))),
      ]),
    );
  }
}


/// Long, short, conflict or setup, as the engine decided from the agreeing families.
Color directionColor(String? d) => switch (d) {
      'long' => Palette.bull,
      'short' => Palette.bear,
      'conflict' => Palette.warn,
      _ => Palette.text2,
    };

String directionWord(String? d) => switch (d) {
      'long' => 'Long',
      'short' => 'Short',
      'conflict' => 'Conflict',
      'setup' => 'Setup, no direction',
      _ => 'No direction',
    };

String fmtScore(Object? v) {
  final n = v is num ? v : 0;
  return n == n.roundToDouble() ? '${n.toInt()}' : n.toStringAsFixed(1);
}

/// How the idea can be traded (cash long, intraday short, futures short, watch only) and its warnings.
class TradeTag extends StatelessWidget {
  const TradeTag(this.trade, {super.key, this.warnings = true});
  final Map? trade;
  final bool warnings;

  @override
  Widget build(BuildContext context) {
    if (trade == null) return const SizedBox.shrink();
    final t = Theme.of(context);
    final ok = trade!['tradable'] == true;
    final warn = [for (final w in (trade!['warnings'] as List?) ?? const []) '$w'];
    return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
      Tooltip(message: '${trade!['why'] ?? ''}', child: Pill('${trade!['tag']}', color: ok ? Palette.accent : Palette.muted)),
      if (warnings)
        for (final w in warn)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Padding(padding: EdgeInsets.only(top: 1), child: Icon(Icons.warning_amber_rounded, size: 15, color: Palette.warn)),
              const SizedBox(width: 6),
              Flexible(child: Text(w, style: t.textTheme.bodySmall?.copyWith(color: Palette.warn))),
            ]),
          ),
    ]);
  }
}

/// The SHAP model's edge on held-out data, as a badge.
class EdgeBadge extends StatelessWidget {
  const EdgeBadge(this.edge, {super.key});
  final Map? edge;

  @override
  Widget build(BuildContext context) {
    if (edge == null) return const SizedBox.shrink();
    final c = switch ('${edge!['level']}') {
      'none' => Palette.bear,
      'weak' => Palette.warn,
      'some' || 'strong' => Palette.bull,
      _ => Palette.muted,
    };
    return Tooltip(
      message: 'How well the model told winners from losers on bars it did not learn from (AUC; 0.5 is a coin toss).',
      child: Pill('${edge!['label']}', color: c),
    );
  }
}
