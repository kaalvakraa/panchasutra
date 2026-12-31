// NSE cash 2000, inside End of day: the most traded NSE shares on finished daily candles from NSE's own daily files.
// Download once (a button), choose what to run, see what each thing found and everything together, ranked.
import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../presence.dart';
import '../scroll.dart';
import '../state.dart';
import '../stock_window.dart';
import '../theme.dart';
import '../trade.dart';
import '../ui_state.dart';
import '../widgets.dart';

/// "Nifty 500 | NSE cash 2000": the two lists of the End of day section.
class UniverseSwitch extends StatelessWidget {
  const UniverseSwitch({super.key, required this.big, required this.onChanged});
  final bool big;
  final ValueChanged<bool> onChanged;

  static bool get saved => UiState.get<bool>('eod_2000') == true;

  @override
  Widget build(BuildContext context) => SegmentedButton<bool>(
        key: const Key('eod-universe'),
        showSelectedIcon: false,
        segments: const [
          ButtonSegment(value: false, label: Text('Nifty 500')),
          ButtonSegment(value: true, label: Text('NSE cash 2000')),
        ],
        selected: {big},
        onSelectionChanged: (v) {
          UiState.set('eod_2000', v.first);
          onChanged(v.first);
        },
      );
}

const _groups = [
  ('filter', 'The Check Post'),
  ('screener', 'My screeners'),
  ('setup', 'My trade setups'),
  ('indicator', 'My indicators'),
  ('strategy', "The app's swing strategies"),
];

String crore(Object? v) {
  if (v is! num) return '–';
  final c = v / 1e7;
  if (c < 1) return '₹${(v / 1e5).toStringAsFixed(v < 1e6 ? 1 : 0)} lakh';
  return '₹${c >= 100 ? c.toStringAsFixed(0) : c.toStringAsFixed(1)} crore';
}

class Nse2000Screen extends StatefulWidget {
  const Nse2000Screen({super.key, required this.onUniverse});
  final ValueChanged<bool> onUniverse;
  @override
  State<Nse2000Screen> createState() => _Nse2000ScreenState();
}

class _Nse2000ScreenState extends State<Nse2000Screen> with ReadsOnShow {
  Map<String, dynamic>? data;
  List<Map<String, dynamic>> rows = const [];
  int total = 0, hidden = 0, limit = 200, _asked = 0;
  String? error, listError;
  String item = 'all', side = 'all', query = '';
  bool everything = false; // false: 5 crore a day and more
  Set<String>? picks; // what was ticked since; null: what the engine remembers
  final Set<String> opened = {};
  Timer? _poll, _typing;
  Object? _seen; // the run the list on show belongs to
  late final AppState app = AppScope.read(context);

  Map<String, dynamic> get state => Map<String, dynamic>.from(data?['state'] as Map? ?? const {});
  Map<String, dynamic>? get result => data?['result'] is Map ? Map<String, dynamic>.from(data!['result'] as Map) : null;
  bool get busy => state['job'] != null;
  List<Map<String, dynamic>> get catalog => [for (final x in (data?['catalog'] as List?) ?? const []) Map<String, dynamic>.from(x as Map)];
  Set<String> get chosen => picks ?? {for (final x in (data?['picks'] as List?) ?? const []) '$x'};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
  }

  @override
  void onShow() => load();

  @override
  void dispose() {
    _poll?.cancel();
    _typing?.cancel();
    super.dispose();
  }

  Future<void> load() async {
    if (!mounted) return;
    _poll?.cancel();
    try {
      final d = await app.engine.get('/api/ps/nse2000');
      if (!mounted) return;
      setState(() {
        data = d;
        error = null;
      });
      final r = result;
      if (r != null && item != 'all' && !((r['items'] as List).any((x) => (x as Map)['key'] == item))) item = 'all';
      final now = r == null ? null : '${r['time']}';
      if (now != _seen) {
        _seen = now;
        opened.clear();
        await list();
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
    _again();
  }

  /// Looks again: soon while something runs, else now and then. The evening's run starts by itself, and a request may fail once.
  void _again() {
    if (!mounted || !TickerMode.valuesOf(context).enabled) return;
    _poll?.cancel();
    _poll = Timer(busy && error == null ? const Duration(milliseconds: 1500) : const Duration(seconds: 15), () => AppPresence.shown ? load() : _again());
  }

  Future<void> list() async {
    if (result == null) return;
    final asked = ++_asked;
    try {
      final d = await app.engine.get('/api/ps/nse2000/list', {'item': item, 'min': everything ? '0' : '5', 'side': side, 'q': query, 'limit': '$limit'});
      if (!mounted || asked != _asked) return;
      setState(() {
        rows = [for (final x in (d['rows'] as List?) ?? const []) Map<String, dynamic>.from(x as Map)];
        total = (d['total'] as num?)?.toInt() ?? rows.length;
        hidden = (d['hidden'] as num?)?.toInt() ?? 0;
        listError = null;
      });
    } catch (e) {
      if (mounted && asked == _asked) setState(() => listError = e.toString());
    }
  }

  void show(VoidCallback change) {
    setState(() {
      change();
      limit = 200;
    });
    list();
  }

  Future<void> _post(String what, [Map<String, dynamic> body = const {}]) async {
    try {
      final d = await app.engine.post('/api/ps/nse2000/$what', body);
      if (d['started'] == false && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Something is running already. Wait for it, or press Stop.')));
      }
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
    await load();
  }

  Future<void> choose() async {
    final got = await showDialog<Set<String>>(context: context, builder: (_) => _Choose(catalog, chosen));
    if (got == null || !mounted) return;
    setState(() => picks = got);
    await _post('run', {'picks': got.toList()});
  }

  Future<void> trade(Map<String, dynamic> r) async {
    final tr = await showPaperTrade(
      context,
      symbol: '${r['sym']}',
      plan: r['plan'] is Map ? Map<String, dynamic>.from(r['plan'] as Map) : null,
      kind: 'eod',
      origin: 'NSE cash 2000${item == 'all' ? '' : ' · ${_name(item)}'}',
    );
    if (mounted) tradePlaced(context, tr);
  }

  String _name(String key) {
    for (final x in (result?['items'] as List?) ?? const []) {
      if ((x as Map)['key'] == key) return '${x['name']}';
    }
    return '';
  }

  @override
  Widget build(BuildContext context) {
    final days = (data?['days'] as num?)?.toInt() ?? 0, r = result;
    final can = chosen.where((k) => catalog.any((x) => x['key'] == k && x['na'] == null)).length;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(
        title: 'NSE cash 2000',
        signals: true,
        icon: Icons.nights_stay,
        info: days == 0
            ? 'The about 2000 most traded NSE shares, on daily candles'
            : 'Daily candles from NSE, $days days up to ${fmtWhen(data!['last_day'])}'
                '${r == null ? '' : ' · ${r['stocks']} stocks checked on the candle of ${fmtWhen(r['day'])}'}',
        actions: [
          UniverseSwitch(big: true, onChanged: widget.onUniverse),
          if (days > 0) ...[
            OutlinedButton.icon(onPressed: busy ? null : choose, icon: const Icon(Icons.checklist, size: 18), label: Text('Choose what to run ($can)')),
            if (busy)
              FilledButton.icon(onPressed: () => _post('cancel'), icon: const Icon(Icons.stop, size: 18), label: const Text('Stop'))
            else
              FilledButton.icon(
                  onPressed: can == 0 ? null : () => _post('run', {'picks': chosen.toList()}), icon: const Icon(Icons.play_arrow, size: 18), label: const Text('Run now')),
          ],
        ],
      ),
      if (busy || state['error'] != null) _Progress(state, onStop: days == 0 && busy ? () => _post('cancel') : null),
      Expanded(
        child: error != null
            ? Message(error!, error: true, onRetry: load)
            : data == null
                ? const SizedBox.shrink()
                : r == null
                    ? _start(days)
                    : _results(r),
      ),
    ]);
  }

  /// Before the first result: what will be downloaded, and the button; or, with the files there, what to do next.
  Widget _start(int days) {
    final t = Theme.of(context);
    final left = (data!['to_fetch'] as num?)?.toInt() ?? 0, minutes = (data!['minutes'] as num?)?.toInt() ?? 5;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, Gap.xl),
      child: Align(
        alignment: Alignment.topLeft,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 760),
          child: Card(
            child: Padding(
              padding: const EdgeInsets.all(Gap.lg),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(days == 0 ? 'First, the prices' : 'The prices are here. Now choose what to run.', style: t.textTheme.titleMedium),
                const SizedBox(height: Gap.sm),
                Text(
                  days == 0 || left > 0
                      ? 'NSE publishes one small file a day with the prices of every share. The button downloads the ${left > 0 ? left : data!['want']} files that are missing, '
                          'about one trading year in all, one a second: roughly $minutes minute${minutes == 1 ? '' : 's'}. You can stop it and go on later. '
                          'After that, one file is added each evening while the app is open.'
                      : 'Run your screeners, setups and indicators and the app\'s own filters on about 2000 stocks at once. It works in the background.',
                ),
                const SizedBox(height: Gap.sm),
                Text('Each run uses the newest prices: finished daily candles, and today\'s prices from your broker while the market is open. Funds, SME shares, shares under ₹10 and shares that hardly trade are left out.',
                    style: t.textTheme.bodySmall),
                const SizedBox(height: Gap.md),
                Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
                  if (left > 0)
                    FilledButton.icon(
                      onPressed: busy ? null : () => _post('download'),
                      icon: const Icon(Icons.download, size: 18),
                      label: Text(days == 0 ? 'Download the daily files from NSE' : 'Download the $left missing files'),
                    ),
                  if (days > 0) OutlinedButton(onPressed: busy ? null : choose, child: const Text('Choose what to run')),
                ]),
              ]),
            ),
          ),
        ),
      ),
    );
  }

  Widget _results(Map<String, dynamic> r) {
    final items = [for (final x in (r['items'] as List?) ?? const []) Map<String, dynamic>.from(x as Map)];
    final low = lowWindow(context);
    return LayoutBuilder(builder: (context, box) {
      final wide = box.maxWidth >= 1050;
      final head = Padding(
        padding: const EdgeInsets.only(bottom: Gap.sm),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [_controls(items, wide), const SizedBox(height: Gap.sm), _facts(r, items)]),
      );
      final list = Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
        if (!low) head,
        Expanded(
          child: DecoratedBox(
            decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(Radii.md),
              child: ScrollArea(
                builder: (_, sc) => ListView.builder(
                  controller: sc,
                  padding: const EdgeInsets.only(bottom: Gap.lg),
                  itemCount: rows.length + 2,
                  itemBuilder: (_, i) {
                    if (i == 0) return low ? Padding(padding: const EdgeInsets.all(Gap.sm), child: head) : const SizedBox.shrink();
                    if (i == rows.length + 1) return _foot(items);
                    final x = rows[i - 1], sym = '${x['sym']}';
                    return _StockRow(
                      x,
                      ranked: item == 'all',
                      item: item,
                      open: opened.contains(sym),
                      onTap: () => setState(() => opened.contains(sym) ? opened.remove(sym) : opened.add(sym)),
                      onTrade: () => trade(x),
                    );
                  },
                ),
              ),
            ),
          ),
        ),
      ]);
      return Padding(
        padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.sm),
        child: wide
            ? Row(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
                SizedBox(width: 270, child: _Items(items, item, total: item == 'all' ? total + hidden : null, onPick: (k) => show(() => item = k))),
                const SizedBox(width: Gap.md),
                Expanded(child: list),
              ])
            : list,
      );
    });
  }

  Widget _controls(List<Map<String, dynamic>> items, bool wide) => Wrap(
        spacing: Gap.sm,
        runSpacing: Gap.sm,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          if (!wide)
            SizedBox(
              width: 260,
              child: DropdownButtonHideUnderline(
                child: DropdownButton<String>(
                  key: const Key('nse2000-item'),
                  value: item,
                  isExpanded: true,
                  isDense: true,
                  items: [
                    const DropdownMenuItem(value: 'all', child: Text('Everything together')),
                    for (final x in items) DropdownMenuItem(value: '${x['key']}', child: Text('${x['name']} · ${_count(x)}', maxLines: 1, overflow: TextOverflow.ellipsis)),
                  ],
                  onChanged: (v) => show(() => item = v ?? 'all'),
                ),
              ),
            ),
          SizedBox(
            width: 200,
            child: TextField(
              decoration: const InputDecoration(prefixIcon: Icon(Icons.search, size: 18), hintText: 'Find a stock'),
              onChanged: (v) {
                query = v;
                _typing?.cancel();
                _typing = Timer(const Duration(milliseconds: 250), () => show(() {}));
              },
            ),
          ),
          SegmentedButton<String>(
            showSelectedIcon: false,
            segments: const [
              ButtonSegment(value: 'all', label: Text('All')),
              ButtonSegment(value: 'long', label: Text('▲ Long')),
              ButtonSegment(value: 'short', label: Text('▼ Short')),
            ],
            selected: {side},
            onSelectionChanged: (v) => show(() => side = v.first),
          ),
          Tooltip(
            message: 'How much of the stock is traded on a usual day (the middle of the last 20). Under ₹5 crore it can be hard to buy or sell at the price you see.',
            child: FilterChip(
              key: const Key('nse2000-all'),
              label: const Text('Also under ₹5 crore a day'),
              selected: everything,
              onSelected: (v) => show(() => everything = v),
            ),
          ),
        ],
      );

  bool get _low => MediaQuery.sizeOf(context).height < 600;           // a low window keeps its room for the stocks

  /// Which prices the list was made from: today's from the broker (finished or not), or the last finished day and why.
  Widget _madeFrom(Map<String, dynamic> r) {
    final today = r['today'] is Map ? Map<String, dynamic>.from(r['today'] as Map) : const <String, dynamic>{};
    final t = Theme.of(context).textTheme.bodySmall;
    final day = fmtWhen(r['day']);
    if (today['from'] == null) {
      final why = [today['why'], r['note']].whereType<String>().join(' ');
      if (why.isEmpty) return const SizedBox.shrink();                    // the header says the day
      return Text('Made from the finished candles of $day. $why', key: const Key('nse2000-from'), maxLines: _low ? 1 : 2, overflow: TextOverflow.ellipsis,
          style: t?.copyWith(color: Palette.warn));
    }
    final at = DateTime.fromMillisecondsSinceEpoch(((today['at'] as num) * 1000).round(), isUtc: true).add(const Duration(hours: 5, minutes: 30));
    final clock = '${at.hour.toString().padLeft(2, '0')}:${at.minute.toString().padLeft(2, '0')}';
    final done = today['final'] == true;
    return Text(
        done
            ? 'Made from today\'s closing prices from ${today['from']} at $clock. NSE\'s own file comes in the evening.'
            : 'TODAY, NOT FINAL: made from ${today['from']} prices of $clock. A stock can leave this list before the market closes. Press Run now for newer prices.',
        key: const Key('nse2000-from'),
        maxLines: _low ? 1 : 2,
        overflow: TextOverflow.ellipsis,
        style: t?.copyWith(color: done ? null : Palette.warn, fontWeight: done ? null : FontWeight.w700));
  }

  /// How many stocks were looked at and why the others were not, and what is not checked.
  Widget _facts(Map<String, dynamic> r, List<Map<String, dynamic>> items) {
    final t = Theme.of(context).textTheme.bodySmall;
    final out = [for (final x in (r['left_out'] as List?) ?? const []) '${(x as Map)['n']} ${x['why']}'];
    final left = out.fold<int>(0, (a, s) => a + (int.tryParse(s.split(' ').first) ?? 0));
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      _madeFrom(r),
      if (r['old'] == true) Text('Newer prices are here than the ones this list was made from. Press Run now.', style: t?.copyWith(color: Palette.warn)),
      Tooltip(
        message: out.join('\n'),
        child: Text('${r['stocks']} stocks checked in ${r['seconds']} s${out.isEmpty ? '' : ' · $left left out: ${out.join(', ')}'}',
            maxLines: _low && r['today'] != null ? 1 : 2, overflow: TextOverflow.ellipsis, style: t),
      ),
      Text('${data!['surveillance']}', maxLines: _low ? 1 : 2, overflow: TextOverflow.ellipsis, style: t?.copyWith(color: Palette.warn)),
    ]);
  }

  Widget _foot(List<Map<String, dynamic>> items) {
    final t = Theme.of(context).textTheme.bodySmall;
    final now = items.where((x) => x['key'] == item).firstOrNull;
    return Padding(
      padding: const EdgeInsets.all(Gap.lg),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        if (listError != null) Text(listError!, style: t?.copyWith(color: Palette.bear)),
        if (now?['error'] != null)
          Text('This one could not be run, so it is not known what it finds: ${now!['error']}', style: t?.copyWith(color: Palette.bear))
        else if (rows.isEmpty && listError == null)
          Text(query.trim().isNotEmpty ? 'No stock like "${query.trim()}" in this list.' : 'No stock in this list.'),
        if (now != null && now['error'] == null && ((now['failed'] as num?) ?? 0) > 0) Text('Could not be run on ${now['failed']} stocks (first: ${now['why']}).', style: t?.copyWith(color: Palette.warn)),
        if (((now?['short'] as num?) ?? 0) > 0) Text('${now!['short']} stocks are listed too short a time for this one.', style: t),
        if (hidden > 0)
          TextButton(onPressed: () => show(() => everything = true), child: Text('$hidden more trade under ₹5 crore on a usual day: show them')),
        if (total > rows.length)
          TextButton(
            onPressed: () {
              setState(() => limit = 2000);
              list();
            },
            child: Text('Show all $total'),
          ),
      ]),
    );
  }
}

String _count(Map x) => x['error'] != null ? 'could not run' : '${x['count']}${((x['open'] as num?) ?? 0) > 0 ? ' new, ${x['open']} in a trade' : ''}';

class _Progress extends StatelessWidget {
  const _Progress(this.s, {this.onStop});
  final Map<String, dynamic> s;
  final VoidCallback? onStop;

  @override
  Widget build(BuildContext context) {
    final done = (s['done'] as num?) ?? 0, total = (s['total'] as num?) ?? 0, t = Theme.of(context).textTheme.bodySmall;
    return Padding(
      padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.sm),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            if (s['job'] != null) ...[
              Text(
                  s['job'] == 'unpack'
                      ? 'Loading the stock data that came with the app: $done of $total days'
                      : s['job'] == 'download'
                      ? 'Downloading NSE\'s daily files: $done of $total${'${s['text'] ?? ''}'.isEmpty ? '' : ' · ${s['text']}'}'
                      : 'Checking the stocks: ${'${s['text'] ?? ''}'.isNotEmpty ? s['text'] : '$done of $total'}',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: t),
              const SizedBox(height: Gap.xs),
              LinearProgressIndicator(value: total > 0 ? done / total : null, minHeight: 4),
            ],
            if (s['error'] != null) Text('${s['error']}', maxLines: 2, overflow: TextOverflow.ellipsis, style: t?.copyWith(color: Palette.bear)),
          ]),
        ),
        if (onStop != null) ...[const SizedBox(width: Gap.md), OutlinedButton(onPressed: onStop, child: const Text('Stop'))],
      ]),
    );
  }
}

/// Wide windows: everything that ran, with how many stocks each found.
class _Items extends StatelessWidget {
  const _Items(this.items, this.item, {this.total, required this.onPick});
  final List<Map<String, dynamic>> items;
  final String item;
  final int? total;
  final ValueChanged<String> onPick;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    Widget row(String key, String name, String count, {bool bad = false}) => InkWell(
          onTap: () => onPick(key),
          child: Container(
            color: key == item ? Palette.tint(Palette.accent, 0.18) : null,
            padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
            child: Row(children: [
              Expanded(child: Text(name, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.textTheme.bodyMedium)),
              const SizedBox(width: Gap.sm),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 110),
                child: Text(count, textAlign: TextAlign.right, style: t.textTheme.bodySmall?.copyWith(color: bad ? Palette.bear : null, fontFeatures: tabular)),
              ),
            ]),
          ),
        );
    return Material(
      color: Palette.card,
      shape: RoundedRectangleBorder(side: BorderSide(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      clipBehavior: Clip.antiAlias,
      child: ScrollArea(
        builder: (_, c) => ListView(controller: c, children: [
          row('all', 'Everything together', total == null ? '' : '$total'),
          for (final (kind, label) in _groups)
            if (items.any((x) => x['kind'] == kind)) ...[
              Padding(padding: const EdgeInsets.fromLTRB(Gap.md, Gap.md, Gap.md, Gap.xs), child: Text(label.toUpperCase(), style: t.textTheme.labelSmall)),
              for (final x in items)
                if (x['kind'] == kind) row('${x['key']}', '${x['name']}', _count(x), bad: x['error'] != null),
            ],
        ]),
      ),
    );
  }
}

class _StockRow extends StatefulWidget {
  const _StockRow(this.x, {required this.ranked, required this.item, required this.open, required this.onTap, required this.onTrade});
  final Map<String, dynamic> x;
  final bool ranked, open;
  final String item;
  final VoidCallback onTap, onTrade;
  @override
  State<_StockRow> createState() => _StockRowState();
}

class _StockRowState extends State<_StockRow> {
  List? conditions;
  String? asked;

  /// Why it matched: the screener's conditions with this stock's numbers, asked for when the row is opened.
  Future<void> _why() async {
    final key = '${widget.item}/${widget.x['sym']}';
    if (asked == key || !(widget.item.startsWith('f:') || widget.item.startsWith('s:'))) return;
    asked = key;
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/nse2000/why', {'sym': '${widget.x['sym']}', 'item': widget.item});
      if (mounted && asked == key) setState(() => conditions = d['conditions'] as List?);
    } catch (_) {
      asked = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final x = widget.x, t = Theme.of(context), small = t.textTheme.bodySmall;
    if (widget.open) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _why();
      });
    }
    final plan = x['plan'] is Map ? Map<String, dynamic>.from(x['plan'] as Map) : null;
    final chg = x['chg'] as num?, n = (x['agree'] as num?) ?? 0;
    final said = [for (final s in (x['said'] as List?) ?? const []) '${(s as List)[0]}${s[1] == 1 ? ' (new)' : ' (on for ${s[1]} candles)'}'];
    final strat = widget.item.startsWith('t:')
        ? 'custom:${widget.item.substring(2)}'
        : widget.item.startsWith('i:')
            ? 'pine:${widget.item.substring(2)}'
            : widget.item.startsWith('w:')
                ? widget.item.substring(2)
                : null;
    final what = widget.ranked
        ? (n > 0 ? '$n ${n == 1 ? 'family' : 'families'} agree${n == 1 ? 's' : ''}: ${[...(x[x['side'] == 'short' ? 'short' : 'long'] as List? ?? const [])].join(', ')}' : [...(x['also'] as List? ?? const [])].join(', '))
        : x['since'] != null
            ? 'In a trade since ${fmtWhen(DateTime.fromMillisecondsSinceEpoch(((x['since'] as num) * 1000).toInt()).toIso8601String().substring(0, 10))}'
            : said.join(' · ');
    return InkWell(
      onTap: widget.onTap,
      hoverColor: Palette.card2,
      child: Container(
        decoration: BoxDecoration(color: widget.open ? Palette.card2 : null, border: Border(top: BorderSide(color: Palette.line))),
        padding: const EdgeInsets.fromLTRB(Gap.md, Gap.sm, Gap.md, Gap.sm),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 4, runSpacing: 2, children: [
                  StockLink('${x['sym']}', sub: 'NSE cash 2000', tf: '1d', strat: strat, style: const TextStyle(fontWeight: FontWeight.w600)),
                  if (x['side'] == 'long') Pill('▲ long', color: Palette.bull),
                  if (x['side'] == 'short') Pill('▼ short', color: Palette.bear),
                  if (x['side'] == 'conflict') Pill('both ways', color: Palette.warn),
                  if (x['circuit'] == true) Tooltip(message: 'It closed at a likely price limit, or traded at one price all day', child: Pill('likely at circuit', color: Palette.bear)),
                  if (x['delivery_only'] == true)
                    Tooltip(message: 'Series ${x['series']}: every buy is settled by delivery, it cannot be sold the same day', child: Pill('delivery only, no intraday', color: Palette.warn)),
                  if (x['band'] == 0) Pill('very thin', color: Palette.bear),
                  if (x['band'] == 1) Pill('thin', color: Palette.warn),
                  if (x['split'] is Map)
                    Tooltip(
                        message: 'Split or bonus on ${fmtWhen((x['split'] as Map)['day'])}: earlier prices were put on the new scale (x${(x['split'] as Map)['factor']})',
                        child: Pill('recent split or bonus', color: Palette.warn)),
                ]),
                if (what.isNotEmpty) Text(what, maxLines: widget.open ? null : 1, overflow: widget.open ? null : TextOverflow.ellipsis, style: small),
              ]),
            ),
            const SizedBox(width: Gap.sm),
            SizedBox(
              width: 116,
              child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                Text('₹${fmtNum(x['close'])}', maxLines: 1, style: const TextStyle(fontWeight: FontWeight.w600, fontFeatures: tabular)),
                if (chg != null) Text('${chg > 0 ? '+' : ''}${chg.toStringAsFixed(2)}%', style: small?.copyWith(color: chg >= 0 ? Palette.bull : Palette.bear, fontFeatures: tabular)),
              ]),
            ),
            SizedBox(
              width: 116,
              child: Tooltip(
                message: 'Traded on a usual day (the middle of the last 20 days). On this day: ${crore(x['value'])}',
                child: Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
                  Text(crore(x['median']), maxLines: 1, style: const TextStyle(fontFeatures: tabular)),
                  Text('traded a day', style: small),
                ]),
              ),
            ),
            const SizedBox(width: Gap.xs),
            Icon(widget.open ? Icons.expand_less : Icons.expand_more, size: 18, color: Palette.text2),
          ]),
          if (widget.open) ...[
            const SizedBox(height: Gap.sm),
            Text('${x['name'] ?? ''}${x['was'] != null ? ' · earlier called ${x['was']}' : ''}', style: small),
            for (final (k, label) in const [('long', 'Bullish'), ('short', 'Bearish'), ('also', 'Also')])
              if ((x[k] as List? ?? const []).isNotEmpty) Text('$label: ${(x[k] as List).join(', ')}', style: small),
            if (x['trade'] is Map && (x['trade'] as Map)['tradable'] != true) Text('${(x['trade'] as Map)['why'] ?? ''}', style: small),
            if (x['no_plan'] != null) Padding(padding: const EdgeInsets.only(top: Gap.xs), child: Text('${x['no_plan']}', style: small?.copyWith(color: Palette.warn))),
            if (plan != null) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: PlanCard(plan, ltp: x['close'] as num?, onTrade: widget.onTrade)),
            if (conditions != null) ...[
              Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('Why it matched, on the last daily candle', style: t.textTheme.labelMedium)),
              Conditions(conditions!),
            ],
          ],
        ]),
      ),
    );
  }
}

/// What to run: every filter, screener, setup, indicator and strategy, with the reason beside those that cannot run here.
class _Choose extends StatefulWidget {
  const _Choose(this.catalog, this.chosen);
  final List<Map<String, dynamic>> catalog;
  final Set<String> chosen;
  @override
  State<_Choose> createState() => _ChooseState();
}

class _ChooseState extends State<_Choose> {
  late final Set<String> on = {
    for (final x in widget.catalog)
      if (x['na'] == null && widget.chosen.contains(x['key'])) '${x['key']}',
  };

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return AlertDialog(
      title: const Text('What to run on the 2000 stocks'),
      contentPadding: const EdgeInsets.fromLTRB(Gap.lg, Gap.sm, Gap.lg, 0),
      content: SizedBox(
        width: 620,
        child: ListView(shrinkWrap: true, children: [
          for (final (kind, label) in _groups)
            if (widget.catalog.any((x) => x['kind'] == kind)) ...[
              Builder(builder: (_) {
                final can = {for (final x in widget.catalog) if (x['kind'] == kind && x['na'] == null) '${x['key']}'};
                final all = can.isNotEmpty && on.containsAll(can);
                return Padding(
                  padding: const EdgeInsets.only(top: Gap.md),
                  child: Row(children: [
                    Expanded(child: Text(label, style: t.textTheme.titleSmall)),
                    if (can.isNotEmpty) TextButton(onPressed: () => setState(() => all ? on.removeAll(can) : on.addAll(can)), child: Text(all ? 'None' : 'All')),
                  ]),
                );
              }),
              if (kind == 'setup' || kind == 'indicator') Text('Scripts take longer: a few minutes each.', style: t.textTheme.bodySmall),
              for (final x in widget.catalog)
                if (x['kind'] == kind)
                  CheckboxListTile(
                    dense: true,
                    contentPadding: EdgeInsets.zero,
                    controlAffinity: ListTileControlAffinity.leading,
                    value: on.contains(x['key']),
                    onChanged: x['na'] != null ? null : (v) => setState(() => v == true ? on.add('${x['key']}') : on.remove(x['key'])),
                    title: Text(kind == 'filter' ? '#${x['id']} ${x['name']}' : '${x['name']}'),
                    subtitle: x['na'] != null ? Text('Not available here. ${x['na']}') : x['note'] != null ? Text('${x['note']}') : null,
                  ),
            ],
        ]),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(onPressed: on.isEmpty ? null : () => Navigator.pop(context, on), child: Text('Run ${on.length} of them')),
      ],
    );
  }
}
