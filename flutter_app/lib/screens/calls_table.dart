// "Enter my levels": the user's own buy price, stop, any number of targets, trailing stop and quantity for many stocks at
// once. The rows are a copy made when the table opens, so a scan that finishes meanwhile moves nothing under the user's
// hands. The engine (ps/calls.py) checks every row and works out its risk and R while you type; saving opens no trade.
import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../trade.dart';
import '../widgets.dart';

const maxTargets = 10;

const trailModes = {
  'off': 'Off: the stop stays',
  'smart': 'Smart: from +1.5R',
  'percent': 'Percent behind',
  'rupees': 'Rupees behind',
  'atr': 'ATR behind',
  'step': 'Steps up',
  'candle': 'Behind candles',
};
const _trailUnit = {'percent': 'Percent', 'rupees': 'Rupees', 'atr': 'Times ATR', 'step': 'Every (R)', 'candle': 'Candles'};
const afterT1 = {'entry': 'To the entry plus charges', 'step': 'Up with each target', 'leave': 'Stays where it is'};

String kindWord(Object? kind) => kind == 'intraday' ? 'Intraday' : 'End of day';

/// A number as a box shows it: 1310.5, 6 (not 6.0), or the text that was typed in a draft.
String boxText(Object? v) => v == null ? '' : v is num ? (v == v.roundToDouble() ? '${v.toInt()}' : '$v') : '$v';

/// The boxes of a trailing stop.
class TrailBoxes {
  TrailBoxes([Object? from]) {
    set(from);
  }
  String mode = 'off', start = 'r';
  final value = TextEditingController(), by = TextEditingController(), startR = TextEditingController();

  void set(Object? from) {
    final t = from is Map ? from : const {};
    mode = trailModes.containsKey(t['mode']) ? '${t['mode']}' : 'off';
    start = const ['now', 'r', 't1'].contains(t['start']) ? '${t['start']}' : 'r';
    value.text = boxText(t['value']);
    by.text = boxText(t['by']);
    startR.text = boxText(t['start_r']);
  }

  Map<String, dynamic> toJson() => !_trailUnit.containsKey(mode)
      ? {'mode': mode}
      : {'mode': mode, 'value': value.text.trim(), if (mode == 'step') 'by': by.text.trim(), 'start': start, if (start == 'r') 'start_r': startR.text.trim()};

  void dispose() {
    for (final c in [value, by, startR]) {
      c.dispose();
    }
  }
}

class TargetBoxes {
  TargetBoxes([Object? p, Object? share]) : price = TextEditingController(text: boxText(p)), percent = TextEditingController(text: boxText(share));
  final TextEditingController price, percent;
  void dispose() {
    price.dispose();
    percent.dispose();
  }
}

/// One stock's row: what is typed, the app's own plan (only a grey hint until "Use suggested"), and what the engine says of it.
class CallRow {
  CallRow({required this.symbol, required this.kind, this.plan, this.price, Map? saved}) {
    final c = saved ?? const {};
    had = saved != null;
    side = '${c['side'] ?? plan?['side'] ?? 'buy'}' == 'sell' ? 'sell' : 'buy';
    entry.text = boxText(c['entry']);
    stop.text = boxText(c['stop']);
    qty.text = boxText(c['qty']);
    note.text = boxText(c['note']);
    after = afterT1.containsKey(c['after_t1']) ? '${c['after_t1']}' : 'entry';
    trail.set(c['trail']);
    for (final t in (c['targets'] as List?) ?? const []) {
      targets.add(TargetBoxes((t as Map)['price'], c['own_shares'] == true ? t['percent'] : null));
    }
    if (targets.isEmpty) targets.add(TargetBoxes());
  }

  final String symbol, kind;
  final Map<String, dynamic>? plan;

  /// The price of the scan, until a newer one comes in.
  final num? price;
  late final bool had;
  late String side;
  String after = 'entry';
  final entry = TextEditingController(), stop = TextEditingController(), qty = TextEditingController(), note = TextEditingController();
  final List<TargetBoxes> targets = [];

  /// Boxes that were removed: their text fields may still be fading out, so they go with the row.
  final List<TargetBoxes> _gone = [];
  final trail = TrailBoxes();
  bool noteOpen = false;

  /// The engine's last answer about what is typed; and whether saving it was tried, after which what is wrong shows in red.
  Map<String, dynamic>? says;
  bool tried = false;

  bool get blank => [entry, stop, qty, note, for (final t in targets) ...[t.price, t.percent]].every((c) => c.text.trim().isEmpty);

  Map<String, dynamic> toJson() => {
        'symbol': symbol,
        'kind': kind,
        'side': side,
        'entry': entry.text.trim(),
        'stop': stop.text.trim(),
        'targets': [for (final t in targets) {'price': t.price.text.trim(), 'percent': t.percent.text.trim()}],
        'trail': trail.toJson(),
        'after_t1': after,
        'qty': qty.text.trim(),
        'note': note.text,
      };

  void setTargets(List<Object?> prices) {
    while (targets.length > prices.length) {
      _gone.add(targets.removeLast());
    }
    while (targets.length < prices.length) {
      targets.add(TargetBoxes());
    }
    for (var i = 0; i < prices.length; i++) {
      targets[i].price.text = boxText(prices[i]);
      targets[i].percent.text = '';
    }
  }

  void removeTarget(int i) => _gone.add(targets.removeAt(i));

  /// The app's plan into the boxes. The quantity is left alone: empty, it follows the risk setting.
  void useSuggested() {
    final p = plan;
    if (p == null) return;
    side = p['side'] == 'sell' ? 'sell' : 'buy';
    entry.text = boxText(p['entry']);
    stop.text = boxText(p['stop']);
    setTargets([p['target1'], if (p['target2'] != null) p['target2']]);
  }

  void clear() {
    for (final c in [entry, stop, qty, note]) {
      c.clear();
    }
    setTargets([null]);
    trail.set(null);
    after = 'entry';
    says = null;
    tried = false;
  }

  void dispose() {
    for (final c in [entry, stop, qty, note]) {
      c.dispose();
    }
    for (final t in [...targets, ..._gone]) {
      t.dispose();
    }
    trail.dispose();
  }
}

/// Opens the table. True when something was saved.
Future<bool> showCallsTable(BuildContext context, List<CallRow> rows, {String title = 'Enter my levels', Map? defaults}) async {
  final app = AppScope.read(context);
  final saved = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (_) => AppScope(state: app, child: CallsTable(rows: rows, title: title, defaults: defaults)),
  );
  return saved == true;
}

class CallsTable extends StatefulWidget {
  const CallsTable({super.key, required this.rows, this.title = 'Enter my levels', this.defaults});

  /// Owned by the table: it disposes them.
  final List<CallRow> rows;
  final String title;

  /// The usual trailing distances for each kind (ps/levels.py), shown as hints.
  final Map? defaults;
  @override
  State<CallsTable> createState() => _CallsTableState();
}

class _CallsTableState extends State<CallsTable> {
  late final AppState app = AppScope.read(context);
  late final LiveQuotes live = LiveQuotes(app.engine);
  final allTrail = TrailBoxes(), allR = TextEditingController(text: '1, 2, 3');
  String allAfter = 'entry';
  Map<String, dynamic> totals = const {};
  bool? barOpen;
  bool dirty = false, saving = false, savedAny = false;
  String? message;
  bool messageBad = false;
  Timer? _wait;
  int _run = 0;

  List<CallRow> get rows => widget.rows;

  @override
  void initState() {
    super.initState();
    live.symbols = [for (final r in rows) r.symbol];
    live.active = true;
    WidgetsBinding.instance.addPostFrameCallback((_) => _check());
  }

  @override
  void dispose() {
    _wait?.cancel();
    live.dispose();
    allTrail.dispose();
    allR.dispose();
    for (final r in rows) {
      r.dispose();
    }
    super.dispose();
  }

  void changed([VoidCallback? f]) {
    setState(() {
      f?.call();
      dirty = true;
      message = null;
    });
    _wait?.cancel();
    _wait = Timer(const Duration(milliseconds: 300), _check);
  }

  /// What the typed levels mean: the engine's rules and charges, so the table, the stock window and the PDF always agree.
  Future<void> _check() async {
    if (!mounted) return;
    final run = ++_run, asked = [for (final r in rows) if (!r.blank) r];
    if (asked.isEmpty) {
      setState(() {
        totals = const {};
        for (final r in rows) {
          r.says = null;
        }
      });
      return;
    }
    try {
      final d = await app.engine.post('/api/ps/calls/check', {'rows': [for (final r in asked) {...r.toJson(), 'note': ''}]});
      if (!mounted || run != _run) return;
      final out = d['rows'] as List? ?? const [];
      setState(() {
        for (final r in rows) {
          final i = asked.indexOf(r);
          r.says = i >= 0 && i < out.length ? Map<String, dynamic>.from(out[i] as Map) : null;
        }
        totals = Map<String, dynamic>.from(d['totals'] as Map? ?? const {});
      });
    } catch (_) {
      // the numbers come back with the next change; Save says what is wrong with the engine
    }
  }

  Future<void> _targetsFromR() async {
    final parts = allR.text.split(RegExp(r'[,;\s]+')).where((s) => s.isNotEmpty).toList();
    final with_ = [for (final r in rows) if (r.entry.text.trim().isNotEmpty && r.stop.text.trim().isNotEmpty) r];
    if (with_.isEmpty) return _say('Fill in the entry and the stop first: the targets are counted from them.', bad: true);
    try {
      final d = await app.engine.post('/api/ps/calls/from_r', {'r': parts, 'rows': [for (final r in with_) {'side': r.side, 'entry': r.entry.text, 'stop': r.stop.text}]});
      if (!mounted) return;
      final out = d['rows'] as List;
      var done = 0;
      changed(() {
        for (var i = 0; i < with_.length; i++) {
          if ((out[i] as Map)['ok'] != true) continue;
          with_[i].setTargets((out[i] as Map)['targets'] as List);
          done++;
        }
      });
      final left = rows.length - done;
      _say('Targets set for $done ${done == 1 ? 'stock' : 'stocks'}${left > 0 ? '; $left without a correct entry and stop ${left == 1 ? 'was' : 'were'} left as ${left == 1 ? 'it is' : 'they are'}' : ''}.');
    } catch (e) {
      _say('$e', bad: true);
    }
  }

  void _say(String text, {bool bad = false}) {
    if (mounted) {
      setState(() {
        message = text;
        messageBad = bad;
      });
    }
  }

  Future<void> _save() async {
    final full = [for (final r in rows) if (!r.blank) r];
    if (full.isEmpty) return _say('Nothing is filled in yet.', bad: true);
    _wait?.cancel();
    setState(() {
      saving = true;
      message = null;
    });
    try {
      final d = await app.engine.post('/api/ps/calls/save_all', {'rows': [for (final r in full) r.toJson()]});
      if (!mounted) return;
      final out = [for (final x in d['rows'] as List) Map<String, dynamic>.from(x as Map)];
      final bad = out.where((x) => x['ok'] != true).length, good = out.length - bad;
      savedAny = savedAny || good > 0;
      if (bad == 0) {
        dirty = false;
        ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(content: Text('$good ${good == 1 ? 'call' : 'calls'} saved. No paper trade was opened.')));
        Navigator.of(context).pop(true);
        return;
      }
      setState(() {
        for (var i = 0; i < full.length; i++) {
          full[i].tried = out[i]['ok'] != true;
          if (full[i].tried) full[i].says = {...?full[i].says, ...out[i]};
        }
      });
      _say('${good == 0 ? 'Nothing was saved' : '$good saved'}. $bad ${bad == 1 ? 'row needs' : 'rows need'} a change, marked in red below.', bad: true);
    } catch (e) {
      _say('Not saved: $e', bad: true);
    } finally {
      if (mounted) setState(() => saving = false);
    }
  }

  Future<void> _close() async {
    if (dirty) {
      final leave = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Leave without saving?'),
          content: const Text('What you typed since the last save will be lost.'),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Keep typing')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Leave')),
          ],
        ),
      );
      if (leave != true || !mounted) return;
    }
    dirty = false;
    Navigator.of(context).pop(savedAny);
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), low = lowWindow(context), narrow = MediaQuery.sizeOf(context).width < 1000;
    final many = rows.length > 1, bar = barOpen ?? (many && !low);
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (did, _) {
        if (!did && !saving) _close();
      },
      child: Dialog(
        insetPadding: EdgeInsets.all(low || narrow ? Gap.sm : Gap.xl),
        backgroundColor: Palette.bg,
        clipBehavior: Clip.antiAlias,
        child: SizedBox.expand(
          child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Material(
              color: Palette.card,
              child: Padding(
                padding: EdgeInsets.fromLTRB(Gap.lg, low ? 2 : Gap.sm, Gap.sm, low ? 2 : Gap.sm),
                child: Row(children: [
                  Expanded(
                    child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                      Text(widget.title, style: t.textTheme.titleMedium),
                      if (!low)
                        Text('Your own plan for each stock. R is the distance from the entry to the stop: a target at 2R earns twice what the stop risks. Saving opens no trade.',
                            maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
                    ]),
                  ),
                  if (many)
                    TextButton.icon(
                        onPressed: () => setState(() => barOpen = !bar), icon: Icon(bar ? Icons.expand_less : Icons.expand_more, size: 18), label: const Text('Apply to all')),
                  if (rows.any((r) => r.plan != null))
                    TextButton.icon(
                      onPressed: () => changed(() {
                        for (final r in rows) {
                          if (r.blank) r.useSuggested();
                        }
                      }),
                      icon: const Icon(Icons.auto_fix_high_outlined, size: 18),
                      label: Text(many ? 'Use suggested in empty rows' : 'Use suggested'),
                    ),
                  IconButton(tooltip: 'Close', onPressed: saving ? null : _close, icon: const Icon(Icons.close)),
                ]),
              ),
            ),
            if (many && bar) _allBar(t),
            Expanded(
              child: ListenableBuilder(
                listenable: live,
                builder: (_, _) => ScrollArea(
                  builder: (_, sc) => ListView.builder(
                    controller: sc,
                    padding: const EdgeInsets.all(Gap.md),
                    itemCount: rows.length,
                    itemBuilder: (_, i) => _RowCard(rows[i],
                        key: ValueKey('call-${rows[i].symbol}-${rows[i].kind}'), quote: live.quotes[rows[i].symbol], defaults: _defaults(rows[i].kind), changed: changed),
                  ),
                ),
              ),
            ),
            _foot(t, low),
          ]),
        ),
      ),
    );
  }

  Map _defaults(String kind) => (widget.defaults?[kind] as Map?) ?? const {};

  Widget _allBar(ThemeData t) => Material(
        color: Palette.card2,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(Gap.lg, Gap.sm, Gap.lg, Gap.sm),
          child: Wrap(spacing: Gap.lg, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.end, children: [
            Wrap(spacing: Gap.sm, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.end, children: [
              TrailEditor(allTrail, defaults: _defaults(rows.first.kind), onChanged: () => setState(() {}), id: 'all'),
              _Pick('After target 1 the stop', afterT1, allAfter, (v) => setState(() => allAfter = v), key: const Key('all-after'), width: 190),
              OutlinedButton(
                key: const Key('all-trail-apply'),
                onPressed: () => changed(() {
                  for (final r in rows) {
                    r.trail.set(allTrail.toJson());
                    r.after = allAfter;
                  }
                }),
                child: const Text('Set stop rules in all rows'),
              ),
            ]),
            Wrap(spacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.end, children: [
              _Box('Targets at R', allR, key: const Key('all-r'), width: 130, hint: '1, 2, 3', onChanged: (_) {}),
              OutlinedButton(key: const Key('all-r-apply'), onPressed: _targetsFromR, child: const Text('Set targets in all rows')),
            ]),
          ]),
        ),
      );

  Widget _foot(ThemeData t, bool low) {
    final n = (totals['calls'] as num?) ?? 0;
    final warn = [for (final w in (totals['warnings'] as List?) ?? const []) '$w'];
    return Material(
      color: Palette.card,
      child: Padding(
        padding: EdgeInsets.fromLTRB(Gap.lg, low ? Gap.xs : Gap.sm, Gap.lg, low ? Gap.xs : Gap.sm),
        child: Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
              if (message != null) Text(message!, key: const Key('calls-message'), style: TextStyle(color: messageBad ? Palette.bear : Palette.bull, fontWeight: FontWeight.w600)),
              Text(
                n == 0
                    ? 'The total risk and the money needed show here.'
                    : 'All $n together: ${fmtInr(totals['risk_rupees'], digits: 0)} at risk${totals['risk_pct'] is num ? ' (${totals['risk_pct']}% of your capital)' : ''}'
                        ' · ${fmtInr(totals['capital_needed'], digits: 0)} needed${totals['capital'] is num ? ' of ${fmtInr(totals['capital'], digits: 0)}' : ''}',
                key: const Key('calls-totals'),
                style: t.textTheme.bodyMedium?.copyWith(fontFeatures: tabular),
              ),
              for (final w in warn) Text(w, style: t.textTheme.bodySmall?.copyWith(color: Palette.warn, fontWeight: FontWeight.w600)),
            ]),
          ),
          const SizedBox(width: Gap.md),
          TextButton(onPressed: saving ? null : _close, child: const Text('Close')),
          const SizedBox(width: Gap.sm),
          FilledButton.icon(
            onPressed: saving ? null : _save,
            icon: saving ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.save_outlined, size: 18),
            label: Text(rows.length > 1 ? 'Save all' : 'Save'),
          ),
        ]),
      ),
    );
  }
}

/// A small box with its name above it.
class _Box extends StatelessWidget {
  const _Box(this.label, this.c, {super.key, required this.onChanged, this.width = 104, this.hint, this.bad = false, this.tip});
  final String label;
  final TextEditingController c;
  final ValueChanged<String> onChanged;
  final double width;
  final String? hint, tip;
  final bool bad;

  @override
  Widget build(BuildContext context) {
    final edge = OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: BorderSide(color: bad ? Palette.bear : Palette.border, width: bad ? 2 : 1));
    final box = SizedBox(
      width: width,
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
        Text(label, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: bad ? Palette.bear : Palette.text2)),
        const SizedBox(height: 2),
        TextField(
          controller: c,
          onChanged: onChanged,
          style: const TextStyle(fontSize: 14, fontFeatures: tabular),
          decoration: InputDecoration(
            isDense: true,
            contentPadding: const EdgeInsets.symmetric(horizontal: 8, vertical: 9),
            hintText: hint,
            hintStyle: TextStyle(color: Palette.muted, fontStyle: FontStyle.italic, fontSize: 13),
            enabledBorder: edge,
            border: edge,
          ),
        ),
      ]),
    );
    return tip == null ? box : Tooltip(message: tip!, waitDuration: const Duration(milliseconds: 600), child: box);
  }
}

/// A small list with its name above it.
class _Pick extends StatelessWidget {
  const _Pick(this.label, this.options, this.value, this.onChanged, {super.key, this.width = 130, this.bad = false});
  final String label;
  final Map<String, String> options;
  final String value;
  final ValueChanged<String> onChanged;
  final double width;
  final bool bad;

  @override
  Widget build(BuildContext context) => SizedBox(
        width: width,
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text(label, maxLines: 1, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: bad ? Palette.bear : Palette.text2)),
          const SizedBox(height: 2),
          Container(
            height: 37,
            padding: const EdgeInsets.only(left: 8, right: 2),
            decoration: BoxDecoration(borderRadius: BorderRadius.circular(Radii.sm), border: Border.all(color: bad ? Palette.bear : Palette.border, width: bad ? 2 : 1)),
            child: DropdownButtonHideUnderline(
              child: DropdownButton<String>(
                value: value,
                isExpanded: true,
                isDense: true,
                style: Theme.of(context).textTheme.bodyMedium?.copyWith(fontSize: 13, color: Palette.text),
                dropdownColor: Palette.card,
                items: [for (final e in options.entries) DropdownMenuItem(value: e.key, child: Text(e.value, maxLines: 1, overflow: TextOverflow.ellipsis))],
                onChanged: (v) => v == null ? null : onChanged(v),
              ),
            ),
          ),
        ]),
      );
}

/// The trailing stop's boxes: only those its mode uses.
class TrailEditor extends StatelessWidget {
  const TrailEditor(this.trail, {super.key, required this.onChanged, this.defaults = const {}, this.bad = false, this.id = ''});
  final TrailBoxes trail;
  final VoidCallback onChanged;
  final Map defaults;
  final bool bad;
  final String id;

  @override
  Widget build(BuildContext context) {
    final unit = _trailUnit[trail.mode];
    return Wrap(spacing: Gap.sm, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.end, children: [
      _Pick('Trailing stop', trailModes, trail.mode, (v) {
        trail.mode = v;
        trail.value.clear(); // 1.5 percent is not 1.5 candles
        onChanged();
      }, key: Key('trail-$id'), width: 156, bad: bad),
      if (unit != null) ...[
        _Box(unit, trail.value, key: Key('trail-value-$id'), width: 72, hint: boxText(defaults[trail.mode]), bad: bad, onChanged: (_) => onChanged()),
        if (trail.mode == 'step') _Box('Moves by (R)', trail.by, width: 82, hint: boxText(defaults['by']), bad: bad, onChanged: (_) => onChanged()),
        _Pick('Starts', const {'r': 'After a gain', 'now': 'At once', 't1': 'After target 1'}, trail.start, (v) {
          trail.start = v;
          onChanged();
        }, width: 124),
        if (trail.start == 'r') _Box('Gain (R)', trail.startR, width: 64, hint: boxText(defaults['start_r']), bad: bad, onChanged: (_) => onChanged()),
      ],
    ]);
  }
}

class _RowCard extends StatelessWidget {
  const _RowCard(this.r, {super.key, required this.changed, this.quote, this.defaults = const {}});
  final CallRow r;
  final Map<String, dynamic>? quote;
  final Map defaults;
  final void Function([VoidCallback? f]) changed;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), says = r.says, ok = says?['ok'] == true, wrong = r.tried && says != null && !ok;
    final box = wrong ? '${says['box'] ?? ''}' : '';
    final p = r.plan, buy = r.side == 'buy', tg = ok ? (says!['targets'] as List? ?? const []) : const [];
    final hint = p != null && p['side'] == r.side ? p : const {};
    return Container(
      margin: const EdgeInsets.only(bottom: Gap.sm),
      padding: const EdgeInsets.all(Gap.md),
      decoration: BoxDecoration(
        color: Palette.card,
        borderRadius: BorderRadius.circular(Radii.md),
        border: Border.all(color: wrong ? Palette.bear : Palette.border),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Wrap(spacing: Gap.sm, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.end, children: [
          SizedBox(
            width: 150,
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
              Text(r.symbol, maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.titleSmall),
              Row(children: [
                if (quote != null) ...[SourceDot.of(quote), const SizedBox(width: 4)],
                Flexible(child: TickingPrice((quote?['ltp'] as num?) ?? r.price, prefix: '₹', style: t.textTheme.bodyMedium)),
              ]),
              Text(kindWord(r.kind), style: t.textTheme.bodySmall),
            ]),
          ),
          _Pick('Side', const {'buy': 'Buy', 'sell': 'Sell short'}, r.side, (v) => changed(() => r.side = v), key: Key('side-${r.symbol}'), width: 104, bad: box == 'side'),
          _Box(buy ? 'Buy price' : 'Sell price', r.entry, key: Key('entry-${r.symbol}'), hint: boxText(hint['entry']), bad: box == 'entry', onChanged: (_) => changed()),
          _Box('Stop loss', r.stop, key: Key('stop-${r.symbol}'), hint: boxText(hint['stop']), bad: box == 'stop', onChanged: (_) => changed()),
          for (var i = 0; i < r.targets.length; i++)
            Row(key: ObjectKey(r.targets[i]), mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.end, children: [
              _Box(i < tg.length ? 'T${i + 1}  ${_r(tg[i])}' : 'Target ${i + 1}', r.targets[i].price,
                  key: Key('t${i + 1}-${r.symbol}'),
                  hint: i == 0 ? boxText(hint['target1']) : i == 1 ? boxText(hint['target2']) : null,
                  bad: box == 'target${i + 1}' || box == 'targets',
                  tip: i < tg.length ? '${(tg[i] as Map)['r']}R before charges${(tg[i] as Map)['qty'] is num ? ', ${(tg[i] as Map)['qty']} shares' : ''}' : null,
                  onChanged: (_) => changed()),
              const SizedBox(width: 3),
              _Box('Share %', r.targets[i].percent,
                  key: Key('p${i + 1}-${r.symbol}'),
                  width: 56,
                  hint: i < tg.length ? boxText((tg[i] as Map)['percent']) : 'auto',
                  bad: box == 'targets',
                  tip: 'How much of the shares is sold at this target. Leave all of them empty for the usual split.',
                  onChanged: (_) => changed()),
              if (r.targets.length > 1)
                IconButton(
                  tooltip: 'Remove target ${i + 1}',
                  visualDensity: VisualDensity.compact,
                  constraints: const BoxConstraints(minWidth: 26, minHeight: 36),
                  padding: EdgeInsets.zero,
                  onPressed: () => changed(() => r.removeTarget(i)),
                  icon: const Icon(Icons.close, size: 15),
                ),
            ]),
          if (r.targets.length < maxTargets)
            OutlinedButton.icon(
                key: Key('add-${r.symbol}'),
                onPressed: () => changed(() => r.targets.add(TargetBoxes())),
                icon: const Icon(Icons.add, size: 16),
                label: const Text('Target')),
          TrailEditor(r.trail, defaults: defaults, bad: box == 'trail', onChanged: changed, id: r.symbol),
          _Pick('After target 1 the stop', afterT1, r.after, (v) => changed(() => r.after = v), width: 190, bad: box == 'after_t1'),
          _Box('Shares', r.qty,
              key: Key('qty-${r.symbol}'),
              width: 76,
              hint: ok && says!['qty_used'] is num ? '${says['qty_used']}' : 'auto',
              bad: box == 'qty',
              tip: 'Leave it empty to follow the risk setting of Paper trading.',
              onChanged: (_) => changed()),
          if (p != null) TextButton(key: Key('suggest-${r.symbol}'), onPressed: () => changed(r.useSuggested), child: const Text('Use suggested')),
          IconButton(
              tooltip: r.note.text.trim().isEmpty ? 'Add a note' : 'Your note',
              onPressed: () => changed(() => r.noteOpen = !r.noteOpen),
              icon: Icon(r.note.text.trim().isEmpty ? Icons.note_add_outlined : Icons.sticky_note_2_outlined, size: 18)),
          IconButton(tooltip: 'Empty this row', onPressed: r.blank ? null : () => changed(r.clear), icon: const Icon(Icons.backspace_outlined, size: 17)),
        ]),
        if (r.noteOpen)
          Padding(
            padding: const EdgeInsets.only(top: Gap.sm),
            child: TextField(
              controller: r.note,
              minLines: 2,
              maxLines: 5,
              maxLength: 20000,
              onChanged: (_) => changed(),
              decoration: const InputDecoration(border: OutlineInputBorder(), isDense: true, counterText: '', hintText: 'Why you take this trade, and what would prove you wrong. It goes into the PDF.'),
            ),
          ),
        Padding(padding: const EdgeInsets.only(top: Gap.sm), child: _line(t, says, ok, wrong)),
      ]),
    );
  }

  static String _r(Object? t) {
    final v = t is Map ? t['r_net'] : null;
    return v is num ? '${v > 0 ? '+' : ''}${fmtNum(v)}R' : '';
  }

  Widget _line(ThemeData t, Map? says, bool ok, bool wrong) {
    final small = t.textTheme.bodySmall?.copyWith(fontFeatures: tabular);
    if (r.blank) return Text(r.had ? 'Emptied. Your saved call stays as it was; delete it in My calls.' : r.plan == null ? 'Empty: this row is not saved.' : 'Empty: this row is not saved. The grey numbers are the app\'s suggestion.', style: small);
    if (says == null) return Text('…', style: small);
    if (!ok) {
      return Text('${says['problem'] ?? ''}${says['risk_share'] is num ? '  ·  risk ₹${fmtNum(says['risk_share'])} a share' : ''}',
          key: Key('problem-${r.symbol}'), style: small?.copyWith(color: wrong ? Palette.bear : Palette.text2, fontWeight: wrong ? FontWeight.w600 : null));
    }
    final warn = [for (final w in (says['warnings'] as List?) ?? const []) '$w'];
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(
          'Risk ₹${fmtNum(says['risk_share'])} a share (${says['risk_pct']}%)'
          '${says['qty_used'] is num ? ' · ${says['qty_used']} shares${says['qty_from'] == 'risk' ? ' from your risk setting' : ''} · ${fmtInr(says['risk_rupees'], digits: 0)} at risk · needs ${fmtInr(says['capital_needed'], digits: 0)}' : ' · ${says['qty_note'] ?? 'no quantity'}'}'
          ' · R is ${says['costs_included'] == true ? 'after' : 'without'} charges · ${says['trail_words']}',
          key: Key('line-${r.symbol}'),
          style: small),
      for (final w in warn) Text(w, style: small?.copyWith(color: Palette.warn)),
    ]);
  }
}
