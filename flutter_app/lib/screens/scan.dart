// The intraday and end-of-day scans: what each filter found, with Run now and the earlier scans.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../stock_window.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../ui_state.dart';
import '../intraday_switch.dart';
import '../widgets.dart';
import 'nse2000.dart';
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

  /// NSE's indices and the one this section looks at ('' for all stocks).
  List<Map<String, dynamic>> indices = const [];
  String index = '';

  /// End of day only: the NSE cash 2000 list is on show instead of this one.
  late bool big = widget.kind == 'eod' && UniverseSwitch.saved;

  String get title => widget.kind == 'eod' ? 'End-of-day scan' : 'Intraday scan';
  String get about =>
      widget.kind == 'eod' ? 'Daily filters, after the close' : '15-minute and 1-hour filters, from 09:20 to 15:30';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      app.scansDone.addListener(_latest);
      loadIndices();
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
    load();                      // an earlier scan you are reading stays on screen; its list of scans gets the new one
  }

  int _run = 0;            // counts what was asked for: a late answer for a list you have left is dropped

  Future<void> load() async {
    if (!mounted) return;
    final run = ++_run;
    setState(() => loading = true);
    try {
      final d = await app.engine.get('/api/ps/scan', {'kind': widget.kind, if (scanId != null) 'id': '$scanId'});
      if (mounted && run == _run) {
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
      if (mounted && run == _run) setState(() => error = e.toString());
    } finally {
      if (mounted && run == _run) setState(() => loading = false);
    }
  }

  Future<void> loadIndices() async {
    try {
      final d = await app.engine.get('/api/ps/indices');
      if (mounted) {
        setState(() {
          indices = [for (final i in (d['indices'] as List?) ?? const []) Map<String, dynamic>.from(i as Map)];
          index = '${(d['chosen'] as Map?)?[widget.kind] ?? ''}';
        });
      }
    } catch (_) {}                                   // the list stays hidden
  }

  /// Look at another index: its own last scan shows at once, and a fresh one starts.
  Future<void> choose(String v) async {
    final was = index;
    setState(() {
      index = v;
      scanId = null;
      opened.clear();
    });
    try {
      await app.engine.post('/api/ps/settings', {'scan_index_${widget.kind}': v});
      await load();
      if (v.isNotEmpty) await runNow();
    } on ApiError catch (e) {
      if (!mounted) return;
      setState(() => index = was);
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> runNow() async {
    try {
      await app.engine.post('/api/ps/run', {'kind': widget.kind});
      scanId = null;                                  // its result is what you asked to see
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

  @override
  Widget build(BuildContext context) {
    if (big) return Nse2000Screen(onUniverse: (v) => setState(() => big = v));
    final t = Theme.of(context);
    final s = data?['scan'] as Map?;
    final groups = [for (final g in (data?['filters'] as List?) ?? const []) Map<String, dynamic>.from(g as Map)];
    final history = (data?['history'] as List?) ?? const [];
    final took = s?['took'] is num ? ' · took ${(s!['took'] as num).toStringAsFixed(1)} s' : '';
    final candle = (s?['candle'] ?? '') != '' ? ' · newest candle ${fmtWhen(widget.kind == 'eod' && '${s!['candle']}'.length > 10 ? '${s['candle']}'.substring(0, 10) : s!['candle'])}' : '';      // a daily candle has a day, no time
    final info = s == null ? about : '$about · as of ${fmtScan(s)}$took$candle${(s['source'] ?? '') != '' ? ' · ${s['source']}' : ''}';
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
          signals: true,
          info: info,
          icon: widget.kind == 'eod' ? Icons.nights_stay : Icons.bolt,
          actions: [
            if (indices.isNotEmpty) _IndexPicker(indices: indices, value: index, onChanged: choose),
            if (widget.kind == 'eod') UniverseSwitch(big: false, onChanged: (v) => setState(() => big = v)),
            if (history.length > 1)
              DropdownButtonHideUnderline(
                child: Container(
                  width: 250,                     // a long label is cut short instead of pushing past the header's edge
                  padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
                  decoration: BoxDecoration(
                    color: Palette.card2,
                    border: Border.all(color: Palette.border),
                    borderRadius: BorderRadius.circular(Radii.sm),
                  ),
                  child: DropdownButton<int>(
                    value: scanId ?? (s?['id'] as int?),
                    hint: const Text('Earlier scans'),
                    isDense: true,
                    isExpanded: true,
                    style: t.textTheme.bodyMedium,
                    borderRadius: BorderRadius.circular(Radii.sm),
                    items: [
                      for (final h in history)
                        DropdownMenuItem(value: h['id'] as int, child: Text('${fmtScan(h as Map)} · ${h['n_hits']} hits', maxLines: 1, overflow: TextOverflow.ellipsis)),
                    ],
                    onChanged: (v) {
                      scanId = v == history.first['id'] ? null : v;        // the newest one: follow the scans again
                      load();
                    },
                  ),
                ),
              ),
            if (widget.kind == 'intraday') const IntradaySwitch(dense: true, inHeader: true),
            _RunButton(kind: widget.kind, onRun: runNow),
          ],
        ),
        const MarketLine(),
        if (widget.kind == 'intraday' && !intradayOn(AppScope.of(context)))
          Padding(
            padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.sm),
            child: Text('Intraday scanning is off · last scan ${lastScanAt(s?['as_of'] ?? intradayOf(AppScope.of(context))['last'])}',
                key: const Key('intraday-off-line'), style: t.textTheme.bodyMedium?.copyWith(color: Palette.warn)),
          ),
        if (s != null)
          Padding(
            padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.md),
            // one flowing row: the figures, then search and the filter switch; on a narrow window they wrap
            child: Wrap(
              spacing: Gap.sm,
              runSpacing: Gap.sm,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                if (!lowWindow(context)) ...[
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
                ],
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
                            maxLines: lowWindow(context) ? 1 : null,
                            overflow: lowWindow(context) ? TextOverflow.ellipsis : null,
                            style: Theme.of(context).textTheme.bodySmall?.copyWith(color: Palette.warn)),
                      ),
                    ]),
                  ),
              ],
            ),
          ),
        if (loading) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
        Expanded(
          child: Opacity(                         // scanning switched off: the last results stay, greyed out
            opacity: widget.kind == 'intraday' && !intradayOn(AppScope.of(context)) ? 0.55 : 1,
            child: error != null
              ? Message(error!, error: true, onRetry: load)
              : data == null
              ? const SizedBox.shrink()
              : s == null
              ? Message(data?['none_left'] == true ? _noneLeft : 'No ${widget.kind == 'eod' ? 'end-of-day' : 'intraday'} scan${index.isEmpty ? '' : ' of $index'} yet. Press Run now to start one.')
              : Padding(
                  padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, 0),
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
                                ? Message(groups.isEmpty && data?['none_left'] == true
                                    ? _noneLeft
                                    : q.isNotEmpty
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
        ),
      ],
    );
  }

  String get _noneLeft => 'Every ${widget.kind == 'eod' ? 'end-of-day' : 'intraday'} screener was removed, so there is nothing to scan for. '
      'Bring one back in the 28 filters section, under "Removed screeners", or add your own.';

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

/// The list of NSE indices, grouped, with "All stocks" first.
class _IndexPicker extends StatelessWidget {
  const _IndexPicker({required this.indices, required this.value, required this.onChanged});
  final List<Map<String, dynamic>> indices;
  final String value;
  final ValueChanged<String> onChanged;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final items = <DropdownMenuItem<String>>[const DropdownMenuItem(value: '', child: Text('All stocks'))];
    String? group;
    for (final i in indices) {
      if (i['group'] != group) {
        group = '${i['group']}';
        items.add(DropdownMenuItem(
            enabled: false,
            value: '#$group',
            child: Text(group.toUpperCase(), style: t.textTheme.labelSmall?.copyWith(color: Palette.accent, fontWeight: FontWeight.w700))));
      }
      items.add(DropdownMenuItem(value: '${i['name']}', child: Text('${i['name']}', maxLines: 1, overflow: TextOverflow.ellipsis)));
    }
    return DropdownButtonHideUnderline(
      child: Container(
        width: 250,
        padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
        decoration: BoxDecoration(color: Palette.card2, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.sm)),
        child: DropdownButton<String>(
          key: const Key('scan-index'),
          value: items.any((e) => e.value == value) ? value : '',
          isDense: true,
          isExpanded: true,
          menuMaxHeight: 460,
          style: t.textTheme.bodyMedium,
          borderRadius: BorderRadius.circular(Radii.sm),
          items: items,
          onChanged: (v) {
            if (v != null && v != value) onChanged(v);
          },
        ),
      ),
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
                    Text('${f['timeframe'] ?? ''}${f['enabled'] == false ? ' · turned off' : ''}${f['removed'] == true ? ' · removed since' : ''}', style: t.textTheme.bodySmall),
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
    final at = planStage(plan, ltp);
    if (at != null) {
      status = at.short;
      statusColor = switch (at.stage) {
        PlanStage.waiting => Palette.text2,
        PlanStage.entered => Palette.bull,
        PlanStage.late => Palette.warn,
        PlanStage.off => Palette.bear,
      };
    }
    return InkWell(
      onTap: onTap,
      hoverColor: Palette.card2,
      child: Container(
        decoration: BoxDecoration(
          color: open ? Palette.card2 : null,
          border: Border(top: BorderSide(color: Palette.line)),
        ),
        padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg, Gap.sm),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            LayoutBuilder(
              builder: (context, row) => Row(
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
                  child: PlanCard(plan, ltp: ltp, onTrade: infoOnly == null ? onTrade : null),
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
