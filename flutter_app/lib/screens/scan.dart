// The intraday and end-of-day scans: what each filter found, with Run now and the earlier scans.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../stock_window.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../ui_state.dart';
import '../widgets.dart';
import 'score.dart' show TradeTag;

class ScanScreen extends StatefulWidget {
  const ScanScreen({super.key, required this.kind});
  final String kind;
  @override
  State<ScanScreen> createState() => _ScanScreenState();
}

class _ScanScreenState extends State<ScanScreen> {
  Map<String, dynamic>? data;
  String? error;
  int? scanId;
  bool loading = false;
  late final AppState app = AppScope.read(context);
  late final LiveQuotes live = LiveQuotes(app.engine);

  String get title => widget.kind == 'eod' ? 'End-of-day scan' : 'Intraday scan (every 5 minutes)';
  String get about =>
      widget.kind == 'eod' ? 'Daily filters, after the close' : '15-minute and 1-hour filters, every 5 minutes from 09:20 to 15:30';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      app.scansDone.addListener(_latest);
      load();
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // prices every second while this section is on show
    live.active = TickerMode.valuesOf(context).enabled;
  }

  @override
  void dispose() {
    app.scansDone.removeListener(_latest);
    live.dispose();
    super.dispose();
  }

  Future<void> trade(Map<String, dynamic> hit, Map<String, dynamic> group) async {
    final tr = await showPaperTrade(
      context,
      symbol: '${hit['symbol']}',
      plan: hit['plan'] is Map ? Map<String, dynamic>.from(hit['plan'] as Map) : null,
      kind: widget.kind,
      origin: '${widget.kind == 'eod' ? 'EOD' : 'Intraday'} #${group['id']} ${group['title']}',
    );
    if (mounted) tradePlaced(context, tr);
  }

  void _latest() {
    scanId = null;
    load();
  }

  Future<void> load() async {
    if (!mounted) return;
    setState(() => loading = true);
    try {
      final d = await app.engine.get('/api/ps/scan', {'kind': widget.kind, if (scanId != null) 'id': '$scanId'});
      if (mounted) {
        setState(() {
          data = d;
          error = null;
        });
        live.symbols = {
          for (final g in (d['filters'] as List?) ?? const [])
            for (final h in ((g as Map)['hits'] as List?) ?? const []) '${(h as Map)['symbol']}',
        };
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  Future<void> runNow() async {
    try {
      await app.engine.post('/api/ps/run', {'kind': widget.kind});
      await app.refresh();
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  // what the list shows: which filters are folded, which stocks are opened, and the search
  late final Set<int> folded = {...?UiState.get<List>('folded_${widget.kind}')?.whereType<int>()};
  final Set<String> opened = {};
  bool hideEmpty = false;
  String query = '';

  /// Quick filters: all, long only, short only; and how stocks are ordered inside each filter.
  String side = 'all';
  String sortBy = UiState.get<String>('scan_sort') ?? 'rank';

  static bool _isShort(Map h, Map g) {
    final p = h['plan'];
    if (p is Map && p['side'] != null) return p['side'] == 'sell';
    return g['bias'] == 'bear';
  }

  num? _toEntry(Map h) {
    final p = h['plan'], q = live.quotes['${h['symbol']}'];
    if (p is! Map || q == null || p['entry'] is! num || q['ltp'] is! num) return null;
    return ((q['ltp'] as num) - (p['entry'] as num)).abs() / (p['entry'] as num);
  }

  /// A phone: search and a summary on one line; the figures, the side, the order and the empty-filter switch in a
  /// sheet that the tune button opens.
  Widget _phoneControls(BuildContext context, Map<String, dynamic> s, {required int withHits, required int filters, required int fresh}) {
    final t = Theme.of(context);
    final changed = hideEmpty || side != 'all' || sortBy != 'rank';
    return Padding(
      padding: EdgeInsets.fromLTRB(sideGap(context), 0, sideGap(context), Gap.sm),
      child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        Row(children: [
          Expanded(
            child: TextField(
              decoration: const InputDecoration(isDense: true, prefixIcon: Icon(Icons.search, size: 18), hintText: 'Find a stock'),
              onChanged: (v) => setState(() => query = v),
            ),
          ),
          const SizedBox(width: Gap.xs),
          IconButton(
            tooltip: 'Long or short, order, and empty filters',
            isSelected: changed,
            onPressed: () => _phoneSheet(context),
            icon: Badge(isLabelVisible: changed, smallSize: 8, child: const Icon(Icons.tune)),
          ),
        ]),
        const SizedBox(height: Gap.xs),
        Text(
          '${s['n_hits'] ?? 0} hits in ${s['n_symbols'] ?? 0} stocks · $withHits of $filters filters${fresh > 0 ? ' · $fresh new' : ''}'
          '${side != 'all' ? ' · ${side == 'long' ? '▲ long' : '▼ short'} only' : ''}',
          style: t.textTheme.bodySmall,
        ),
        if ('${s['note'] ?? ''}'.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: Gap.xs),
            child: Text('This scan: ${s['note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
          ),
      ]),
    );
  }

  Future<void> _phoneSheet(BuildContext context) => showModalBottomSheet<void>(
        context: context,
        showDragHandle: true,
        builder: (c) => StatefulBuilder(
          builder: (c, set) {
            void both(VoidCallback f) {
              setState(f);
              set(() {});
            }

            return SafeArea(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(Gap.lg, 0, Gap.lg, Gap.lg),
                child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                  Text('Show', style: Theme.of(c).textTheme.titleSmall),
                  const SizedBox(height: Gap.sm),
                  SegmentedButton<String>(
                    showSelectedIcon: false,
                    segments: const [
                      ButtonSegment(value: 'all', label: Text('All')),
                      ButtonSegment(value: 'long', label: Text('▲ Long')),
                      ButtonSegment(value: 'short', label: Text('▼ Short')),
                    ],
                    selected: {side},
                    onSelectionChanged: (v) => both(() => side = v.first),
                  ),
                  SwitchListTile(
                    contentPadding: EdgeInsets.zero,
                    title: const Text('Hide filters with no hits'),
                    value: hideEmpty,
                    onChanged: (v) => both(() => hideEmpty = v),
                  ),
                  Text('Order', style: Theme.of(c).textTheme.titleSmall),
                  for (final (v, l) in const [('rank', "The filter's rank"), ('symbol', 'A to Z'), ('entry', 'Nearest the entry')])
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      dense: true,
                      leading: Icon(sortBy == v ? Icons.radio_button_checked : Icons.radio_button_unchecked, size: 20),
                      title: Text(l),
                      onTap: () {
                        both(() => sortBy = v);
                        UiState.set('scan_sort', v);
                      },
                    ),
                ]),
              ),
            );
          },
        ),
      );

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = data?['scan'] as Map?;
    final groups = [for (final g in (data?['filters'] as List?) ?? const []) Map<String, dynamic>.from(g as Map)];
    final history = (data?['history'] as List?) ?? const [];
    final took = s?['took'] is num ? ' · took ${(s!['took'] as num).toStringAsFixed(1)} s' : '';
    final candle = (s?['candle'] ?? '') != '' ? ' · newest candle ${fmtWhen(s!['candle'])}' : '';
    final info = s == null ? about : '$about · as of ${fmtWhen(s['as_of'])}$took$candle${(s['source'] ?? '') != '' ? ' · ${s['source']}' : ''}';
    final q = query.trim().toUpperCase();
    // One flat list of rows (filter headings and stocks), built only as they scroll into view.
    final rows = <_Row>[];
    var withHits = 0, fresh = 0;
    for (final g in groups) {
      final hits = [
        for (final h in (g['hits'] as List?) ?? const [])
          if ((q.isEmpty || '${(h as Map)['symbol']}'.contains(q)) && (side == 'all' || (side == 'short') == _isShort(h, g)))
            Map<String, dynamic>.from(h),
      ];
      if (sortBy == 'symbol') hits.sort((a, b) => '${a['symbol']}'.compareTo('${b['symbol']}'));
      if (sortBy == 'entry') hits.sort((a, b) => (_toEntry(a) ?? 1e9).compareTo(_toEntry(b) ?? 1e9));
      if (((g['hits'] as List?) ?? const []).isNotEmpty) withHits++;
      fresh += hits.where((h) => h['is_new'] == true).length;
      if ((hideEmpty || q.isNotEmpty || side != 'all') && hits.isEmpty) continue;
      final id = g['id'] as int? ?? 0;
      rows.add(_Row(group: g, count: hits.length));
      if (!folded.contains(id)) {
        for (final h in hits) {
          rows.add(_Row(group: g, hit: h));
        }
        if (hits.isEmpty) rows.add(_Row(group: g, empty: true));
      }
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ScreenHeader(
          title: title,
          info: info,
          icon: widget.kind == 'eod' ? Icons.nights_stay : Icons.bolt,
          actions: [
            if (history.length > 1)
              DropdownButtonHideUnderline(
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
                  decoration: BoxDecoration(
                    color: Palette.card2,
                    border: Border.all(color: Palette.border),
                    borderRadius: BorderRadius.circular(Radii.sm),
                  ),
                  constraints: isPhone(context) ? const BoxConstraints(maxWidth: 230) : null,
                  child: DropdownButton<int>(
                    value: scanId ?? (s?['id'] as int?),
                    hint: const Text('Earlier scans'),
                    isDense: true,
                    isExpanded: isPhone(context),
                    style: t.textTheme.bodyMedium,
                    borderRadius: BorderRadius.circular(Radii.sm),
                    items: [
                      for (final h in history)
                        DropdownMenuItem(value: h['id'] as int, child: Text('${fmtWhen(h['as_of'])} · ${h['n_hits']} hits')),
                    ],
                    onChanged: (v) {
                      scanId = v;
                      load();
                    },
                  ),
                ),
              ),
            _RunButton(kind: widget.kind, onRun: runNow),
          ],
        ),
        const MarketLine(),
        if (s != null && isPhone(context))
          _phoneControls(context, Map<String, dynamic>.from(s), withHits: withHits, filters: groups.length, fresh: fresh)
        else if (s != null)
          Padding(
            padding: EdgeInsets.fromLTRB(sideGap(context), 0, sideGap(context), Gap.md),
            // one flowing row: the figures, then search and the filter switch; on a narrow window they wrap
            child: Wrap(
              spacing: Gap.sm,
              runSpacing: Gap.sm,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                Stat('Stocks checked', '${s['n_symbols'] ?? 0}'),
                Stat('Hits', '${s['n_hits'] ?? 0}', color: Palette.accent),
                Stat('Filters with hits', '$withHits of ${groups.length}'),
                Tooltip(
                  message: 'Stocks that were not on this filter\'s list in the previous scan. Filters on 15-minute candles change '
                      'mostly on the quarter-hour scans (09:30, 09:45, ...), when a new 15-minute candle has closed.',
                  child: Stat('New this scan', '$fresh', color: fresh > 0 ? Palette.live : null),
                ),
                ListenableBuilder(
                  listenable: live,
                  builder: (_, _) {
                    var past = 0;
                    for (final g in groups) {
                      for (final h in (g['hits'] as List?) ?? const []) {
                        final p = (h as Map)['plan'] as Map?, q = live.quotes['${h['symbol']}'];
                        if (p == null || q == null) continue;
                        final ltp = q['ltp'] as num, e = p['entry'] as num;
                        if (p['side'] == 'sell' ? ltp <= e : ltp >= e) past++;
                      }
                    }
                    return Tooltip(
                      message: 'Stocks whose price is now past the suggested entry',
                      child: Stat('Past the entry now', '$past', color: past > 0 ? Palette.bull : null),
                    );
                  },
                ),
                const SizedBox(width: Gap.lg),
                SizedBox(
                  width: 220,
                  child: TextField(
                    decoration: const InputDecoration(prefixIcon: Icon(Icons.search, size: 18), hintText: 'Find a stock'),
                    onChanged: (v) => setState(() => query = v),
                  ),
                ),
                FilterChip(
                  label: const Text('Hide filters with no hits'),
                  selected: hideEmpty,
                  onSelected: (v) => setState(() => hideEmpty = v),
                ),
                SegmentedButton<String>(
                  showSelectedIcon: false,
                  segments: const [
                    ButtonSegment(value: 'all', label: Text('All')),
                    ButtonSegment(value: 'long', label: Text('▲ Long')),
                    ButtonSegment(value: 'short', label: Text('▼ Short')),
                  ],
                  selected: {side},
                  onSelectionChanged: (v) => setState(() => side = v.first),
                ),
                DropdownButtonHideUnderline(
                  child: DropdownButton<String>(
                    value: sortBy,
                    isDense: true,
                    style: t.textTheme.bodyMedium,
                    items: const [
                      DropdownMenuItem(value: 'rank', child: Text('Order: filter\'s rank')),
                      DropdownMenuItem(value: 'symbol', child: Text('Order: A to Z')),
                      DropdownMenuItem(value: 'entry', child: Text('Order: nearest the entry')),
                    ],
                    onChanged: (v) {
                      if (v == null) return;
                      setState(() => sortBy = v);
                      UiState.set('scan_sort', v);
                    },
                  ),
                ),
                if ('${s['note'] ?? ''}'.isNotEmpty)
                  SizedBox(
                    width: double.infinity,
                    child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Padding(padding: EdgeInsets.only(top: 1), child: Icon(Icons.info_outline, size: 15, color: Palette.warn)),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text('This scan: ${s['note']}',
                            style: Theme.of(context).textTheme.bodySmall?.copyWith(color: Palette.warn)),
                      ),
                    ]),
                  ),
              ],
            ),
          ),
        if (loading) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
        Expanded(
          child: error != null
              ? Message(error!, error: true, onRetry: load)
              : data == null
              ? const SizedBox.shrink()
              : s == null
              ? Message('No ${widget.kind == 'eod' ? 'end-of-day' : 'intraday'} scan yet. Press Run now to start one.')
              : Padding(
                  padding: EdgeInsets.fromLTRB(sideGap(context), Gap.sm, sideGap(context), 0),
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      color: Palette.card,
                      border: Border.all(color: Palette.border),
                      borderRadius: BorderRadius.circular(Radii.md),
                    ),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(Radii.md),
                      child: Column(
                        children: [
                          const _ColumnLabels(),
                          Expanded(
                            child: rows.isEmpty
                                ? Message(q.isNotEmpty
                                    ? 'No stock called "$query" in this scan.'
                                    : side != 'all'
                                    ? 'No ${side == 'long' ? 'long' : 'short'} signals in this scan.'
                                    : 'No stock matched${_next(context)}.')
                                : ScrollArea(
                                    builder: (_, sc) => ListenableBuilder(
                                      listenable: live,
                                      builder: (_, _) => ListView.builder(
                                        controller: sc,
                                        padding: const EdgeInsets.only(bottom: Gap.xl),
                                        itemCount: rows.length,
                                        itemBuilder: (_, i) => _buildRow(t, rows[i]),
                                      ),
                                    ),
                                  ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
        ),
      ],
    );
  }

  /// " · next scan 10:25" for intraday while the market is open.
  String _next(BuildContext context) {
    final n = AppScope.of(context).status['next_intraday'];
    return widget.kind == 'intraday' && n != null ? ' · next scan $n' : '';
  }

  Widget _buildRow(ThemeData t, _Row r) {
    final g = r.group;
    final id = g['id'] as int? ?? 0;
    if (r.hit == null && !r.empty) {
      return _GroupHeading(
        g,
        count: r.count,
        folded: folded.contains(id),
        onTap: () {
          setState(() => folded.contains(id) ? folded.remove(id) : folded.add(id));
          UiState.set('folded_${widget.kind}', folded.toList());
        },
      );
    }
    if (r.empty) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg, Gap.md),
        child: Text(g['waiting'] != null ? '${g['waiting']}' : 'No stock matched${_next(context)}.', style: t.textTheme.bodySmall),
      );
    }
    final key = '$id/${r.hit!['symbol']}';
    return _HitRow(
      r.hit!,
      rankBy: g['rank_by'] as String?,
      quote: live.quotes['${r.hit!['symbol']}'],
      open: opened.contains(key),
      onTap: () => setState(() => opened.contains(key) ? opened.remove(key) : opened.add(key)),
      onTrade: () => trade(r.hit!, g),
      infoOnly: widget.kind == 'intraday' ? (data?['info_only'] as String?) : null,
      sub: '${widget.kind == 'eod' ? 'End of day' : 'Intraday'} · #${g['id']} ${g['title']}',
      tf: (g['tf'] as String?) ?? (widget.kind == 'eod' ? '1d' : '5m'),
    );
  }
}

/// One line of the scan list: a filter heading, one stock under it, or "no stock matched".
class _Row {
  _Row({required this.group, this.hit, this.count = 0, this.empty = false});
  final Map<String, dynamic> group;
  final Map<String, dynamic>? hit;
  final int count;
  final bool empty;
}

const _wPrice = 130.0, _wLevel = 96.0, _wStatus = 120.0, _wNarrowEnd = 56.0;

/// Below this row width the status column goes and the paper trade button keeps only its icon.
bool _narrow(double rowWidth) => rowWidth < 1000;

class _ColumnLabels extends StatelessWidget {
  const _ColumnLabels();

  @override
  Widget build(BuildContext context) {
    final st = Theme.of(context).textTheme.labelSmall;
    if (isPhone(context)) return const SizedBox.shrink();   // a phone's rows name their own figures
    return Container(
      color: Palette.card2,
      padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg + 28, Gap.sm),
      child: LayoutBuilder(
        builder: (context, box) => Row(
          children: [
            Expanded(flex: 3, child: Text('STOCK', style: st)),
            SizedBox(
              width: _wPrice,
              child: Text('PRICE NOW', textAlign: TextAlign.right, style: st),
            ),
            SizedBox(
              width: _wLevel,
              child: Text('ENTRY', textAlign: TextAlign.right, style: st),
            ),
            SizedBox(
              width: _wLevel,
              child: Text('STOP', textAlign: TextAlign.right, style: st),
            ),
            SizedBox(
              width: _wLevel,
              child: Text('TARGET', textAlign: TextAlign.right, style: st),
            ),
            if (!_narrow(box.maxWidth + 28)) ...[
              SizedBox(
                width: _wStatus,
                child: Text('STATUS', textAlign: TextAlign.right, style: st),
              ),
              Expanded(
                flex: 2,
                child: Text('PAPER TRADE · DETAILS', textAlign: TextAlign.right, maxLines: 1, overflow: TextOverflow.ellipsis, style: st),
              ),
            ] else
              const SizedBox(width: _wNarrowEnd - 28),
          ],
        ),
      ),
    );
  }
}

class _RunButton extends StatelessWidget {
  const _RunButton({required this.kind, required this.onRun});
  final String kind;
  final VoidCallback onRun;

  @override
  Widget build(BuildContext context) {
    final running = AppScope.of(context).running(kind);
    return FilledButton.icon(
      onPressed: running ? null : onRun,
      icon: running
          ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
          : const Icon(Icons.play_arrow),
      label: Text(running ? 'Running…' : 'Run now'),
    );
  }
}

class _GroupHeading extends StatelessWidget {
  const _GroupHeading(this.f, {required this.count, required this.folded, required this.onTap});
  final Map<String, dynamic> f;
  final int count;
  final bool folded;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Material(
      color: Palette.bg.withValues(alpha: 0.35),
      child: InkWell(
        onTap: onTap,
        child: Container(
          decoration: BoxDecoration(
            border: Border(top: BorderSide(color: Palette.border)),
          ),
          padding: const EdgeInsets.fromLTRB(Gap.lg, Gap.sm + 2, Gap.lg, Gap.sm + 2),
          child: Row(
            children: [
              AnimatedRotation(
                turns: folded ? -0.25 : 0,
                duration: const Duration(milliseconds: 150),
                child: Icon(Icons.expand_more, size: 18, color: Palette.text2),
              ),
              const SizedBox(width: Gap.sm),
              Expanded(
                child: Wrap(
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: Gap.sm,
                  children: [
                    Text('#${f['id']} ${f['title']}', style: t.textTheme.titleSmall),
                    BiasPill(f['bias']),
                    Text('${f['timeframe'] ?? ''}${f['enabled'] == false ? ' · turned off' : ''}', style: t.textTheme.bodySmall),
                  ],
                ),
              ),
              Container(
                constraints: const BoxConstraints(minWidth: 28),
                padding: const EdgeInsets.symmetric(horizontal: Gap.sm, vertical: 2),
                decoration: BoxDecoration(
                  color: count == 0 ? Palette.card2 : Palette.tint(Palette.accent, 0.22),
                  borderRadius: BorderRadius.circular(Radii.pill),
                ),
                child: Text(
                  '$count',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: count == 0 ? Palette.muted : Palette.text,
                    fontFeatures: tabular,
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _HitRow extends StatelessWidget {
  const _HitRow(this.h, {this.rankBy, this.quote, required this.open, required this.onTap, required this.onTrade, this.sub, this.infoOnly, this.tf});
  final Map<String, dynamic> h;

  /// After the intraday cutoff (15:15): why this signal is information only (no paper ticket opens).
  final String? infoOnly;
  final String? rankBy, sub;

  /// The filter's timeframe: the chart opens on it.
  final String? tf;
  final Map<String, dynamic>? quote;
  final bool open;
  final VoidCallback onTap, onTrade;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final conds = (h['conditions'] as List?) ?? const [];
    final plan = h['plan'] is Map ? Map<String, dynamic>.from(h['plan'] as Map) : null;
    final sell = plan?['side'] == 'sell';
    final ltp = (quote?['ltp'] as num?) ?? (h['close'] as num?);
    const figs = TextStyle(fontFeatures: tabular);
    String status = '';
    Color statusColor = Palette.text2;
    if (plan != null && ltp != null) {
      final e = plan['entry'] as num;
      final past = sell ? ltp <= e : ltp >= e;
      if (past) {
        status = sell ? 'below entry' : 'above entry';
        statusColor = Palette.bull;
        final s = plan['stop'] as num;
        if (sell ? ltp >= s : ltp <= s) {
          status = 'past the stop';
          statusColor = Palette.bear;
        }
      } else {
        status = '${((e - ltp).abs() / ltp * 100).toStringAsFixed(2)}% to entry';
      }
    }
    final tip = infoOnly ?? 'Paper trade ${h['symbol']} with the suggested prices or your own';
    // A phone: the stock, its pills and the price on the first line, the trade plan on the second.
    Widget phoneRow() => Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Row(children: [
            Expanded(
              child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 2, runSpacing: 2, children: [
                Padding(
                  padding: const EdgeInsets.only(right: Gap.xs),
                  child: StockLink('${h['symbol']}', sub: sub, tf: tf, style: const TextStyle(fontWeight: FontWeight.w600)),
                ),
                if (plan != null) Pill(sell ? '▼ sell' : '▲ buy', color: sell ? Palette.bear : Palette.bull),
                if (quote == null) SourcePill('${h['symbol']}'),
                if (h['is_new'] == true) Pill('new', color: liveColor),
                if (h['forming'] == true) Pill('forming', color: Palette.warn),
                if (h['verified'] != null) _VerifiedPill('${h['verified']}'),
                if (h['trade'] is Map) TradeTag(h['trade'] as Map, warnings: false),
                if (h['suspect'] != null) Pill('suspect prices', color: Palette.bear),
              ]),
            ),
            if (quote != null) ...[SourceDot.of(quote), const SizedBox(width: 4)],
            TickingPrice(ltp, style: const TextStyle(fontWeight: FontWeight.w600)),
            IconButton(
              tooltip: tip,
              onPressed: infoOnly == null ? onTrade : null,
              visualDensity: VisualDensity.compact,
              iconSize: 18,
              icon: const Icon(Icons.science_outlined),
            ),
          ]),
          if (plan != null)
            Text.rich(
              TextSpan(style: t.textTheme.bodySmall?.copyWith(fontFeatures: tabular), children: [
                const TextSpan(text: 'Entry '),
                TextSpan(text: fmtNum(plan['entry']), style: TextStyle(color: sell ? Palette.bear : Palette.bull, fontWeight: FontWeight.w600)),
                TextSpan(text: '  ·  Stop ${fmtNum(plan['stop'])}  ·  Target ${fmtNum(plan['target1'])}'),
                if (status.isNotEmpty) TextSpan(text: '  ·  $status', style: TextStyle(color: statusColor)),
              ]),
            ),
        ]);
    return InkWell(
      onTap: onTap,
      hoverColor: Palette.card2,
      child: Container(
        decoration: BoxDecoration(
          color: open ? Palette.card2 : null,
          border: Border(top: BorderSide(color: Palette.line)),
        ),
        padding: isPhone(context) ? const EdgeInsets.fromLTRB(Gap.md, Gap.xs, Gap.xs, Gap.sm) : const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg, Gap.sm),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            LayoutBuilder(
              builder: (context, row) => row.maxWidth < 560 ? phoneRow() : Row(
                children: [
                  Expanded(
                    flex: 3,
                    child: Wrap(
                      crossAxisAlignment: WrapCrossAlignment.center,
                      spacing: 2,
                      children: [
                        Padding(
                          padding: const EdgeInsets.only(right: Gap.sm),
                          child: StockLink('${h['symbol']}', sub: sub, tf: tf, style: const TextStyle(fontWeight: FontWeight.w600)),
                        ),
                        if (plan != null) Pill(sell ? '▼ sell' : '▲ buy', color: sell ? Palette.bear : Palette.bull),
                        if (quote == null) SourcePill('${h['symbol']}'),
                        if (h['is_new'] == true) Pill('new', color: liveColor),
                        if (h['forming'] == true)
                          Tooltip(
                            message: 'Found on a candle that has not closed yet${h['bar_close'] != null ? ' (it closes at ${fmtWhen(h['bar_close'])})' : ''}. It can still disappear.',
                            child: Pill('forming', color: Palette.warn),
                          ),
                        if (h['verified'] != null) _VerifiedPill('${h['verified']}'),
                        if (h['trade'] is Map) TradeTag(h['trade'] as Map, warnings: false),
                        if (h['suspect'] != null)
                          Tooltip(
                            message: 'Prices in doubt: ${h['suspect']}',
                            child: Pill('suspect prices', color: Palette.bear),
                          ),
                      ],
                    ),
                  ),
                  SizedBox(
                    width: _wPrice,
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.end,
                      children: [
                        if (quote != null) ...[SourceDot.of(quote), const SizedBox(width: 6)],
                        TickingPrice(ltp, style: const TextStyle(fontWeight: FontWeight.w600)),
                      ],
                    ),
                  ),
                  SizedBox(
                    width: _wLevel,
                    child: Text(
                      fmtNum(plan?['entry']),
                      textAlign: TextAlign.right,
                      style: figs.copyWith(color: sell ? Palette.bear : Palette.bull),
                    ),
                  ),
                  SizedBox(
                    width: _wLevel,
                    child: Text(
                      fmtNum(plan?['stop']),
                      textAlign: TextAlign.right,
                      style: figs.copyWith(color: Palette.text2),
                    ),
                  ),
                  SizedBox(
                    width: _wLevel,
                    child: Text(
                      fmtNum(plan?['target1']),
                      textAlign: TextAlign.right,
                      style: figs.copyWith(color: Palette.text2),
                    ),
                  ),
                  if (!_narrow(row.maxWidth))
                    SizedBox(
                      width: _wStatus,
                      child: Text(
                        status,
                        textAlign: TextAlign.right,
                        style: t.textTheme.bodySmall?.copyWith(color: statusColor),
                      ),
                    ),
                  if (_narrow(row.maxWidth))
                    SizedBox(
                      width: _wNarrowEnd,
                      child: Align(
                        alignment: Alignment.centerRight,
                        child: IconButton.outlined(
                          tooltip: infoOnly ?? 'Paper trade ${h['symbol']} with the suggested prices or your own',
                          onPressed: infoOnly == null ? onTrade : null,
                          visualDensity: VisualDensity.compact,
                          iconSize: 16,
                          icon: const Icon(Icons.science_outlined),
                        ),
                      ),
                    )
                  else
                    Expanded(
                      flex: 2,
                      child: LayoutBuilder(
                        builder: (context, box) {
                          // a narrow window keeps the button and drops the words around it
                          final roomy = box.maxWidth >= 200;
                          final tip = infoOnly ?? 'Paper trade ${h['symbol']} with the suggested prices or your own';
                          final go = infoOnly == null ? onTrade : null;
                          return Row(
                            mainAxisAlignment: MainAxisAlignment.end,
                            children: [
                              const SizedBox(width: Gap.sm),
                              if (box.maxWidth >= 260)
                                Flexible(
                                  child: Text(
                                    conds.length == 1 ? '1 condition' : '${conds.length} conditions',
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: t.textTheme.bodySmall,
                                  ),
                                ),
                              Icon(open ? Icons.expand_less : Icons.expand_more, size: 18, color: Palette.text2),
                              const SizedBox(width: Gap.sm),
                              roomy
                                  ? Tooltip(
                                      message: tip,
                                      child: OutlinedButton.icon(
                                        onPressed: go,
                                        style: OutlinedButton.styleFrom(
                                          visualDensity: VisualDensity.compact,
                                          padding: const EdgeInsets.symmetric(horizontal: Gap.sm),
                                        ),
                                        icon: Icon(go == null ? Icons.info_outline : Icons.science_outlined, size: 16),
                                        label: Text(go == null ? 'Info only' : 'Paper trade'),
                                      ),
                                    )
                                  : IconButton.outlined(
                                      tooltip: tip,
                                      onPressed: go,
                                      visualDensity: VisualDensity.compact,
                                      iconSize: 16,
                                      icon: const Icon(Icons.science_outlined),
                                    ),
                            ],
                          );
                        },
                      ),
                    ),
                ],
              ),
            ),
            if (open) ...[
              if (h['trade'] is Map) ...[
                if (((h['trade'] as Map)['warnings'] as List? ?? const []).isNotEmpty)
                  Padding(padding: const EdgeInsets.only(top: Gap.sm), child: TradeTag(h['trade'] as Map)),
                if ((h['trade'] as Map)['tradable'] != true)
                  Padding(
                    padding: const EdgeInsets.only(top: Gap.xs),
                    child: Text('${(h['trade'] as Map)['why'] ?? ''}', style: t.textTheme.bodySmall),
                  ),
              ],
              if (h['first_seen'] != null || h['bar_close'] != null)
                Padding(
                  padding: const EdgeInsets.only(top: Gap.xs),
                  child: Text(
                    [
                      if (h['first_seen'] != null) 'First seen ${fmtWhen(h['first_seen'])}',
                      if (h['bar_close'] != null) 'candle ${h['forming'] == true ? 'closes' : 'closed'} ${fmtWhen(h['bar_close'])}',
                    ].join(', '),
                    style: t.textTheme.bodySmall,
                  ),
                ),
              if (h['suspect'] != null)
                Padding(
                  padding: const EdgeInsets.only(top: Gap.sm),
                  child: Text(
                    'Self-healing marked this signal: ${h['suspect']}.',
                    style: TextStyle(color: Palette.bear, fontSize: 12),
                  ),
                ),
              if (plan != null)
                Padding(
                  padding: const EdgeInsets.only(top: Gap.sm),
                  child: PlanCard(plan, ltp: ltp, onTrade: onTrade),
                ),
              Padding(
                padding: const EdgeInsets.only(top: Gap.md),
                child: Text(
                  'Why it matched${rankBy != null && h['rank_value'] != null ? ' (ranked by $rankBy ${fmtNum(h['rank_value'])})' : ''}'
                  '${h['bar_time'] != null ? ', on the bar of ${fmtWhen(h['bar_time'])}' : ''}',
                  style: t.textTheme.labelMedium,
                ),
              ),
              Padding(
                padding: const EdgeInsets.only(top: Gap.xs, bottom: Gap.xs),
                child: Conditions(conds),
              ),
            ],
          ],
        ),
      ),
    );
  }
}


/// Where the candles behind an intraday hit came from, so a sampled signal is not taken as firm.
class _VerifiedPill extends StatelessWidget {
  const _VerifiedPill(this.how);
  final String how;

  @override
  Widget build(BuildContext context) {
    final (label, color, tip) = switch (how) {
      'streamed' => ('streamed', Palette.bull, "Candles built from every trade on the broker's stream."),
      'official' => ('checked', Palette.bull, "Checked against the broker's own 5-minute candles."),
      'delayed' => ('delayed', Palette.text2, "Yahoo's candles, about 15 minutes late. Connect a broker for live ones."),
      'sampled' => ('sampled', Palette.warn, 'Built from sampled prices and not checked; highs, lows and volume may be off.'),
      _ => (how, Palette.muted, how),
    };
    return Tooltip(message: tip, child: Pill(label, color: color));
  }
}
