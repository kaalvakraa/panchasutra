// Top 10 score: stocks ranked by how many filters they match, each with the conditions behind it and its SHAP
// explanation.
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../widgets.dart';

class ScoreScreen extends StatefulWidget {
  const ScoreScreen({super.key});
  @override
  State<ScoreScreen> createState() => _ScoreScreenState();
}

class _ScoreScreenState extends State<ScoreScreen> {
  String kind = 'eod';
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
    listFocus.dispose();
    live.dispose();
    super.dispose();
  }

  Future<void> trade(Map<String, dynamic> e) async {
    final tr = await showPaperTrade(context,
        symbol: '${e['symbol']}',
        plan: e['plan'] is Map ? Map<String, dynamic>.from(e['plan'] as Map) : null,
        kind: kind == 'eod' ? 'eod' : 'intraday',
        origin: 'Top 10 #${e['rank']}');
    if (mounted) tradePlaced(context, tr);
  }

  Future<void> load() async {
    if (!mounted) return;
    setState(() => loading = true);
    try {
      final d = await app.engine.get('/api/ps/score', {'kind': kind});
      if (mounted) {
        setState(() {
          data = d;
          error = null;
        });
        live.symbols = [for (final e in (d['top'] as List?) ?? const []) '${(e as Map)['symbol']}'];
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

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
        : 'From ${scans.map((s) => '${s['kind'] == 'eod' ? 'EOD' : 'intraday'} scan of ${fmtWhen(s['as_of'])}').join(' and ')} · '
            '${data?['ranked'] ?? 0} stocks matched at least one filter';
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(title: 'Top 10 score', info: info, icon: Icons.emoji_events, actions: [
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
            load();
          },
        ),
        IconButton(tooltip: 'Reload', onPressed: loading ? null : load, icon: const Icon(Icons.refresh)),
      ]),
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
                                        child: _Detail(entries[i], compact: true, quote: live.quotes['${entries[i]['symbol']}'], onTrade: () => trade(entries[i])))),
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
                                    child: _Detail(sel, quote: live.quotes['${sel['symbol']}'], onTrade: () => trade(sel)),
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
  const _RankRow(this.e, {required this.selected, required this.onTap, this.quote});
  final Map<String, dynamic>? quote;
  final Map<String, dynamic> e;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final matched = (e['matched'] as num?) ?? 0, of = (e['of'] as num?) ?? 0;
    final rank = e['rank'] as int? ?? 0;
    return Semantics(
      selected: selected,
      button: true,
      label: 'Rank $rank, ${e['symbol']}, $matched of $of filters',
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
                    if (quote != null) ...[SourceDot('${quote!['src']}'), const SizedBox(width: 5)],
                    TickingPrice((quote?['ltp'] as num?) ?? (e['close'] as num?), prefix: '₹', style: t.textTheme.bodySmall),
                  ]),
                  const SizedBox(height: 5),
                  _Meter(matched.toDouble(), of.toDouble(), bull: (e['bull'] as num?) ?? 0, bear: (e['bear'] as num?) ?? 0),
                  if (e['plan'] is Map) ...[
                    const SizedBox(height: 4),
                    Text(
                        '${sideWord('${(e['plan'] as Map)['side']}')} ${(e['plan'] as Map)['side'] == 'sell' ? 'below' : 'above'} ₹${fmtNum((e['plan'] as Map)['entry'])}'
                        ' · stop ₹${fmtNum((e['plan'] as Map)['stop'])}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: t.textTheme.bodySmall?.copyWith(fontSize: 11.5, color: (e['plan'] as Map)['side'] == 'sell' ? Palette.bear : Palette.bull)),
                  ],
                ]),
              ),
              const SizedBox(width: Gap.md),
              SizedBox(
                width: 52,
                child: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.end, children: [
                  Text('$matched', style: t.textTheme.titleMedium?.copyWith(fontFeatures: tabular)),
                  Text('of $of', style: t.textTheme.bodySmall?.copyWith(fontFeatures: tabular)),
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
          if (b > 0) Expanded(flex: (b * 1000).round(), child: const ColoredBox(color: Palette.bull)),
          if (r > 0) Expanded(flex: (r * 1000).round(), child: const ColoredBox(color: Palette.bear)),
          if (rest > 0) Expanded(flex: (rest * 1000).round(), child: const ColoredBox(color: Palette.text2)),
          if (1 - b - r - rest > 0.001) Expanded(flex: ((1 - b - r - rest) * 1000).round(), child: const ColoredBox(color: Palette.card2)),
        ]),
      ),
    );
  }
}

/// Everything about one stock, the part to act on first: the price now, the trade plan with a Paper trade button,
/// then why it ranks here (each matched filter with its two main conditions, all of them on a click), and the
/// model's view (SHAP), folded.
class _Detail extends StatelessWidget {
  const _Detail(this.e, {this.compact = false, this.quote, this.onTrade});
  final Map<String, dynamic> e;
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
              Text('${e['symbol']}', style: compact ? t.textTheme.titleMedium : t.textTheme.headlineSmall),
              TickingPrice(ltp, prefix: '₹', style: (compact ? t.textTheme.titleSmall : t.textTheme.titleLarge)?.copyWith(fontWeight: FontWeight.w600)),
              if (chg != null) Text('${chg >= 0 ? '+' : ''}${chg.toStringAsFixed(2)}% today', style: TextStyle(color: chg >= 0 ? Palette.bull : Palette.bear, fontFeatures: tabular)),
              if (quote != null) SourceDot('${quote!['src']}', label: true) else SourcePill('${e['symbol']}'),
            ]),
            const SizedBox(height: Gap.sm),
            Wrap(children: [
              Pill('${e['lean'] ?? ''}', color: '${e['lean']}'.contains('bull') ? bullColor : ('${e['lean']}'.contains('bear') ? bearColor : null)),
              if ((e['bull'] ?? 0) > 0) Pill('${e['bull']} bullish', color: bullColor),
              if ((e['bear'] ?? 0) > 0) Pill('${e['bear']} bearish', color: bearColor),
              if (e['rvol'] != null) Pill('volume ${fmtNum(e['rvol'], 1)}x normal', color: ((e['rvol'] as num) >= 1.5) ? Palette.live : null),
              if (filters.any((f) => f['is_new'] == true)) const Pill('new signal today', color: liveColor),
            ]),
          ]),
        ),
        const SizedBox(width: Gap.md),
        Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
          Text('${e['matched']}', style: t.textTheme.headlineMedium?.copyWith(fontWeight: FontWeight.w600, fontFeatures: tabular)),
          Text('of ${e['of']} filters', style: t.textTheme.bodySmall),
          if (e['closeness'] != null) Text('${e['closeness']}% of conditions', style: t.textTheme.bodySmall),
        ]),
      ]),
      const SizedBox(height: Gap.lg),
      if (plan != null)
        PlanCard(plan, ltp: ltp, onTrade: onTrade)
      else
        Row(children: [
          Expanded(child: Text('No trade plan: no stored bars for this stock yet.', style: t.textTheme.bodySmall)),
          if (onTrade != null) FilledButton.tonalIcon(onPressed: onTrade, icon: const Icon(Icons.science_outlined, size: 18), label: const Text('Paper trade')),
        ]),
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
          tilePadding: EdgeInsets.zero,
          childrenPadding: const EdgeInsets.only(bottom: Gap.sm),
          expandedCrossAxisAlignment: CrossAxisAlignment.start,
          title: Text("The model's view (SHAP)", style: t.textTheme.titleSmall),
          subtitle: Text(why == null ? (e['why_error'] != null ? 'Not available: ${e['why_error']}' : 'Not available: the model is not trained yet') : '${why['text'] ?? ''}', maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
          children: [WhyPanel(why, error: e['why_error'] as String?)],
        ),
      ),
    ]);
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
              if (f['is_new'] == true) const Pill('new today', color: liveColor),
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
              ? 'SHAP explanation not available: $error'
              : 'SHAP explanation: the model is not trained yet. It trains on your price history after the first download (see Settings).',
          style: t.textTheme.bodySmall);
    }
    final items = (why!['items'] as List?) ?? const [];
    final maxPts = items.fold<double>(0.5, (m, i) => ((i['points'] as num).abs().toDouble() > m ? (i['points'] as num).abs().toDouble() : m));
    final model = (why!['model'] as Map?) ?? const {};
    return Container(
      padding: const EdgeInsets.all(Gap.lg),
      decoration: BoxDecoration(
        color: Palette.card2,
        border: const Border(left: BorderSide(color: Palette.accent, width: 3)),
        borderRadius: BorderRadius.circular(Radii.sm),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Why, by SHAP', style: t.textTheme.titleSmall),
        const SizedBox(height: 4),
        Text('${why!['text']}', style: t.textTheme.bodyMedium),
        const SizedBox(height: 8),
        for (final i in items) _ShapBar(i as Map, maxPts),
        const SizedBox(height: 6),
        Text(
            'Model trained on ${model['rows']} past bars of ${model['stocks']} stocks; test AUC ${model['auc'] ?? 'n/a'} (0.5 is a coin toss). '
            'It explains; the ranking is the filter count.',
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
