// Any number of targets, what the stop does after target 1, and the trailing stop: one editor for the paper ticket, an
// open trade, the Top 10 calls and a stock's own plan. The engine has the last word (ps/levels.py); the same rules are
// here so that a mistake is said while typing.
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'theme.dart';
import 'widgets.dart';

const maxTargets = 10;

/// What a new trailing stop starts with, by kind ("intraday" or "eod"), as DEFAULTS in ps/levels.py.
const _trailDefaults = {
  'intraday': {'percent': 1.0, 'atr': 2.0, 'step': 1.0, 'by': 0.5, 'candle': 2.0, 'start_r': 1.0},
  'eod': {'percent': 6.0, 'atr': 3.0, 'step': 1.0, 'by': 0.5, 'candle': 5.0, 'start_r': 1.5},
};

const trailModes = {
  'off': 'Stop stays where it is',
  'smart': 'Smart trailing stop',
  'percent': 'Percent behind the best price',
  'rupees': 'Rupees behind the best price',
  'atr': 'By the stock\'s usual move (ATR)',
  'step': 'In steps, as the trade gains',
  'candle': 'Behind the last candles',
};

const afterT1Choices = {
  'leave': 'Leave the stop',
  'entry': 'Move it to the entry plus costs',
  'step': 'Step it up behind each target',
};

/// The usual share of the position for each of [n] targets, in percent.
List<int> usualSplit(int n) {
  if (n < 1) return const [];
  if (n == 1) return const [100];
  if (n == 2) return const [50, 50];
  if (n == 3) return const [40, 30, 30];
  final each = 100 ~/ n;
  return [100 - each * (n - 1), for (var i = 1; i < n; i++) each];
}

/// Whole shares for each target, as the engine splits them: the largest remainders get the odd shares, and with fewer
/// shares than targets the nearest targets get one each.
List<int> targetShares(int qty, List<double> percents) {
  final n = percents.length;
  if (n == 0 || qty <= 0) return List.filled(n, 0);
  if (qty < n) return [for (var i = 0; i < n; i++) i < qty ? 1 : 0];
  final want = [for (final p in percents) qty * p / 100];
  final out = [for (final w in want) (w + 1e-9).floor()];
  final sum = percents.fold(0.0, (a, b) => a + b);
  final total = sum < 99.99 ? math.min(qty, (want.fold(0.0, (a, b) => a + b) + 1e-6).floor()) : qty;
  final order = [for (var i = 0; i < n; i++) i]
    ..sort((a, b) {
      final d = (want[b] - out[b]).compareTo(want[a] - out[a]);
      return d != 0 ? d : a.compareTo(b);
    });
  final left = math.max(0, total - out.fold<int>(0, (a, b) => a + b));
  for (final i in order.take(left)) {
    out[i]++;
  }
  return out;
}

String _g(num v) => v == v.roundToDouble() ? '${v.round()}' : '${double.parse(v.toStringAsFixed(4))}';

/// A saved trail ({"mode", ...}, or the true and false of older trades) in plain words, as words() in ps/levels.py.
String trailWords(Object? trail, {String kind = 'eod'}) {
  final d = trail is Map ? trail : {'mode': trail == true ? 'smart' : (trail is String ? trail : 'off')};
  final v = d['value'] is num ? _g(d['value'] as num) : '?';
  final what = switch ('${d['mode']}') {
    'smart' => null,
    'percent' => '$v% behind the best price',
    'rupees' => '₹$v behind the best price',
    'atr' => '$v ATR behind the best price',
    'step' => 'up ${d['by'] is num ? _g(d['by'] as num) : '?'}R for every ${v}R gained',
    'candle' => 'beyond the last $v finished ${kind == 'intraday' ? '15-minute' : 'daily'} candle${v == '1' ? '' : 's'}',
    _ => '',
  };
  if (what == null) return 'Smart trailing stop: from +1.5R, 4 to 2.5 ATR behind the best price';
  if (what.isEmpty) return trailModes['off']!;
  final when = switch ('${d['start'] ?? 'now'}') {
    'now' => 'from the start',
    't1' => 'once target 1 is hit',
    _ => 'after +${d['start_r'] is num ? _g(d['start_r'] as num) : '?'}R',
  };
  return 'Trails $what, $when';
}

/// The same in two or three words, for a table.
String trailShort(Object? trail) {
  final d = trail is Map ? trail : {'mode': trail == true ? 'smart' : (trail is String ? trail : 'off')};
  final v = d['value'] is num ? _g(d['value'] as num) : '?';
  return switch ('${d['mode']}') {
    'smart' => 'smart',
    'percent' => '$v% behind',
    'rupees' => '₹$v behind',
    'atr' => '$v ATR behind',
    'step' => 'steps of ${v}R',
    'candle' => 'last $v candle${v == '1' ? '' : 's'}',
    _ => 'off',
  };
}

/// One target as typed. A [done] one was reached already: it is shown and cannot change.
class TargetRow {
  TargetRow({String price = '', String percent = '', this.done = false, this.shares})
      : price = TextEditingController(text: price),
        percent = TextEditingController(text: percent);
  final TextEditingController price, percent;
  final bool done;

  /// The shares sold at it, for a done one.
  final int? shares;

  void dispose() {
    price.dispose();
    percent.dispose();
  }
}

/// What is typed in a [LevelsEditor]. Make one in the State, give it to the editor, read [targets], [trail] and [afterT1]
/// when saving, and dispose it. [problem] says in plain words what is wrong, or null.
class Levels extends ChangeNotifier {
  Levels({List? targets, Object? trail, String? afterT1, String kind = 'eod'}) {
    _kind = kind;
    load(targets: targets ?? const [], trail: trail ?? 'smart', afterT1: afterT1 ?? 'entry');
  }

  final List<TargetRow> rows = [];
  final value = TextEditingController(), by = TextEditingController(), startR = TextEditingController();
  String _mode = 'smart', _start = 'r', _afterT1 = 'entry', _kind = 'eod';

  /// The shares were typed by hand, so adding or removing a target leaves them alone.
  bool sharesTouched = false;
  bool _trailTouched = false;

  /// The trailing stop was changed by hand since it was loaded.
  bool get trailTouched => _trailTouched;
  String get mode => _mode;
  String get start => _start;
  String get afterT1 => _afterT1;
  String get kind => _kind;
  List<TargetRow> get open => [for (final r in rows) if (!r.done) r];
  int get filled => rows.where((r) => r.done).length;

  static double? number(String s) => double.tryParse(s.replaceAll(',', '').trim());
  static String _px(Object? v) => v is num ? v.toStringAsFixed(2) : '${v ?? ''}';

  /// Fills the boxes. Only what is given changes. Targets: prices, or {"price", "percent", "done", "qty"} as the engine
  /// gives them.
  void load({List? targets, Object? trail, String? afterT1}) {
    if (targets != null) {
      final old = [...rows];
      rows.clear();
      for (final t in targets) {
        final m = t is Map ? t : {'price': t};
        if (m['price'] == null || '${m['price']}'.isEmpty) continue;
        rows.add(TargetRow(price: _px(m['price']), percent: m['percent'] is num ? _g(m['percent'] as num) : '${m['percent'] ?? ''}',
            done: m['done'] == true, shares: m['done'] == true && m['qty'] is num ? (m['qty'] as num).toInt() : null));
      }
      sharesTouched = open.any((r) => r.percent.text.isNotEmpty) && !_isUsual();
      if (!sharesTouched) _split();
      if (old.isNotEmpty) WidgetsBinding.instance.addPostFrameCallback((_) { for (final r in old) { r.dispose(); } });     // still on screen in this frame
    }
    if (trail != null) {
      final d = trail is Map ? trail : {'mode': trail == true ? 'smart' : (trail == false ? 'off' : '$trail')};
      _mode = trailModes.containsKey(d['mode']) ? '${d['mode']}' : 'off';
      _start = const ['now', 'r', 't1'].contains(d['start']) ? '${d['start']}' : 'r';
      _defaults();
      if (d['value'] is num) value.text = _g(d['value'] as num);
      if (d['by'] is num) by.text = _g(d['by'] as num);
      if (d['start_r'] is num) startR.text = _g(d['start_r'] as num);
      _trailTouched = false;
    }
    if (afterT1 != null && afterT1Choices.containsKey(afterT1)) _afterT1 = afterT1;
    notifyListeners();
  }

  void _defaults() {
    final d = _trailDefaults[_kind == 'intraday' ? 'intraday' : 'eod']!;
    value.text = d[_mode] == null ? '' : _g(d[_mode]!);
    by.text = _g(d['by']!);
    startR.text = _g(d['start_r']!);
  }

  /// "intraday" or "eod": the candles the trail follows. Untouched distances change to the usual ones of that kind.
  set kind(String k) {
    if (k == _kind) return;
    _kind = k;
    if (!_trailTouched) _defaults();
    notifyListeners();
  }

  set mode(String m) {
    if (m == _mode) return;
    _mode = m;
    _defaults();
    _trailTouched = true;
    notifyListeners();
  }

  set start(String s) {
    _start = s;
    _trailTouched = true;
    notifyListeners();
  }

  set afterT1(String a) {
    _afterT1 = a;
    notifyListeners();
  }

  double get _donePercent => [for (final r in rows) if (r.done) number(r.percent.text) ?? 0].fold(0.0, (a, b) => a + b);

  List<double> _usual() {
    final n = open.length, left = 100 - _donePercent;
    final out = [for (final p in usualSplit(n)) (p * left).roundToDouble() / 100];
    if (out.isNotEmpty) out[0] = double.parse((left - out.skip(1).fold(0.0, (a, b) => a + b)).toStringAsFixed(2));
    return out;
  }

  bool _isUsual() {
    final u = _usual(), o = open;
    return [for (var i = 0; i < o.length; i++) ((number(o[i].percent.text) ?? -1) - u[i]).abs() < 0.02].every((x) => x);
  }

  void _split() {
    final u = _usual(), o = open;
    for (var i = 0; i < o.length; i++) {
      o[i].percent.text = _g(u[i]);
    }
  }

  void usualShares() {
    sharesTouched = false;
    _split();
    notifyListeners();
  }

  void addTarget() {
    if (rows.length >= maxTargets) return;
    rows.add(TargetRow());
    if (!sharesTouched) _split();
    notifyListeners();
  }

  void removeTarget(TargetRow r) {
    if (r.done || !rows.remove(r)) return;
    if (!sharesTouched) _split();
    notifyListeners();
    WidgetsBinding.instance.addPostFrameCallback((_) => r.dispose());
  }

  /// Something was typed in one of the boxes.
  void typed({bool share = false, bool trail = false}) {
    if (share) sharesTouched = true;
    if (trail) _trailTouched = true;
    notifyListeners();
  }

  /// The open targets with a price, for the engine: [{"price", "percent"}].
  List<Map<String, dynamic>> targets() => [
        for (final r in open)
          if (r.price.text.trim().isNotEmpty) {'price': number(r.price.text), 'percent': number(r.percent.text)},
      ];

  /// The trailing stop, for the engine.
  Map<String, dynamic> trail() => switch (_mode) {
        'off' || 'smart' => {'mode': _mode},
        _ => {
            'mode': _mode,
            'value': number(value.text),
            if (_mode == 'step') 'by': number(by.text),
            'start': _start,
            if (_start == 'r') 'start_r': number(startR.text),
          },
      };

  /// Shares for each open target, of [left] shares still held out of [qty].
  List<int> shares(int qty, {int? left}) {
    final o = open, n = left ?? qty;
    final p = [for (final r in o) number(r.percent.text) ?? 0.0];
    final sum = p.fold(0.0, (a, b) => a + b);
    if (n <= 0 || sum <= 0) return List.filled(o.length, 0);
    final f = sum + _donePercent >= 99.99 ? 100 / sum : qty / n;
    return targetShares(n, [for (final x in p) x * f]);
  }

  /// What is wrong with the targets and the trail, or null. [entry]: what the targets are measured from, called [from].
  String? problem({required bool buy, double? entry, double? stop, String from = 'the entry'}) {
    final sgn = buy ? 1 : -1;
    var last = entry;
    var total = _donePercent;
    final o = open;
    for (var i = 0; i < o.length; i++) {
      final n = filled + i + 1, s = o[i].price.text.trim();
      if (s.isEmpty && o.length == 1) return _trailProblem(stop);          // one empty box is no target: the stop ends the trade, or you do
      if (s.isEmpty) return 'Give target $n a price, or remove it.';
      final px = number(s);
      if (px == null) return 'Target $n "$s" is not a number.';
      if (px <= 0) return 'Target $n must be more than 0.';
      if (last != null && sgn * (px - last) <= 0) {
        return 'Target $n must be ${buy ? 'above' : 'below'} ${i == 0 ? from : 'target ${n - 1}'} (${fmtNum(last)}).';
      }
      last = px;
      final pc = number(o[i].percent.text);
      if (pc == null || pc <= 0) return 'Target $n needs a share of the position in percent.';
      total += pc;
    }
    if (total > 100.01) return 'The targets\' shares add up to ${_g(total)}%: at most 100%.';
    if (o.isNotEmpty && total < 99.99 && stop == null) return 'Shares under 100% leave a part without a target: give a stop loss for it.';
    return _trailProblem(stop);
  }

  String? _trailProblem(double? stop) {
    if (_mode == 'off' || _mode == 'smart') return null;
    if (stop == null) return 'Give a stop loss first: this trailing stop is measured from it.';
    final v = number(value.text);
    if (v == null || v <= 0) return 'Give the trailing stop\'s distance as a number above 0.';
    if ((_mode == 'percent' || _mode == 'atr') && v > 20) return _mode == 'atr' ? 'Give at most 20 ATR.' : 'A trailing stop of more than 20% protects nothing: give 20 or less.';
    if (_mode == 'candle' && (v != v.roundToDouble() || v > 50)) return 'Give a whole number of candles, 1 to 50.';
    if (_mode == 'step') {
      final b = number(by.text);
      if (b == null || b <= 0) return 'Give how far the stop moves at each step.';
      if (b > v) return 'The stop cannot move by more than the gain it follows.';
    }
    final r = number(startR.text);
    if (_start == 'r' && (r == null || r <= 0)) return 'Give the gain after which the trailing stop starts.';
    return null;
  }

  @override
  void dispose() {
    for (final r in rows) {
      r.dispose();
    }
    for (final c in [value, by, startR]) {
      c.dispose();
    }
    super.dispose();
  }
}

/// The boxes for targets, the stop after target 1 and the trailing stop. The entry and stop boxes stay with the caller,
/// which gives their numbers so each target can show its shares and its R (1R is the distance from the entry to the stop).
class LevelsEditor extends StatelessWidget {
  const LevelsEditor({super.key, required this.levels, required this.buy, this.entry, this.stop, this.qty = 0, this.left, this.atr, this.risk, this.showTargets = true, this.showAfter = true, this.showNote = true,
      this.trailLabel = 'Trailing stop'});
  final Levels levels;
  final bool buy;
  final double? entry, stop;

  /// The whole position, and what is left of it when a part is sold already.
  final int qty;
  final int? left;

  /// The stock's usual move in one candle, to warn of a trail that is too close.
  final double? atr;

  /// The trade's first risk per share (1R), when its stop has moved since; else the distance from entry to stop.
  final double? risk;
  final String trailLabel;

  /// Off for the settings' defaults, which have no prices.
  final bool showTargets, showAfter;

  /// The line that trailing works only while the app is open.
  final bool showNote;

  static final _digits = [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))];

  String? _close() {
    final v = Levels.number(levels.value.text), e = entry, a = atr;
    if (v == null || e == null || a == null || a <= 0) return null;
    final gap = levels.mode == 'percent' ? e * v / 100 : (levels.mode == 'rupees' ? v : (levels.mode == 'atr' ? v * a : null));
    return gap != null && gap < a / 2 ? 'This trails closer than half of a usual candle\'s move: expect it to end the trade early.' : null;
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(listenable: levels, builder: (context, _) => _body(Theme.of(context)));

  Widget _box(TextEditingController c, String label, {String? prefix, String? suffix, Key? key, required VoidCallback typed}) => TextField(
        key: key,
        controller: c,
        keyboardType: const TextInputType.numberWithOptions(decimal: true),
        inputFormatters: _digits,
        decoration: InputDecoration(labelText: label, prefixText: prefix, suffixText: suffix, isDense: true),
        onChanged: (_) => typed(),
      );

  Widget _pick(String label, Map<String, String> of, String now, ValueChanged<String> set, {Key? key}) => InputDecorator(
        decoration: InputDecoration(labelText: label, isDense: true),
        child: DropdownButtonHideUnderline(
          child: DropdownButton<String>(
            key: key,
            value: now,
            isExpanded: true,
            isDense: true,
            items: [for (final e in of.entries) DropdownMenuItem(value: e.key, child: Text(e.value, maxLines: 1, overflow: TextOverflow.ellipsis))],
            onChanged: (v) => v == null ? null : set(v),
          ),
        ),
      );

  Widget _body(ThemeData t) {
    final risk = this.risk ?? (entry != null && stop != null ? (entry! - stop!).abs() : null);
    final shares = levels.shares(qty, left: left);
    final open = levels.open;
    var i = -1;
    final given = [for (final r in open) if (r.price.text.trim().isNotEmpty) Levels.number(r.percent.text) ?? 0.0].fold(0.0, (a, b) => a + b);
    final total = given + [for (final r in levels.rows) if (r.done) Levels.number(r.percent.text) ?? 0.0].fold(0.0, (a, b) => a + b);
    final close = _close();
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, mainAxisSize: MainAxisSize.min, children: [
      if (showTargets) ...[
        for (final (k, r) in levels.rows.indexed)
          if (r.done)
            Padding(
              padding: const EdgeInsets.only(bottom: Gap.sm),
              child: Row(children: [
                Icon(Icons.check_circle_outline, size: 16, color: Palette.bull),
                const SizedBox(width: Gap.sm),
                Expanded(child: Text('Target ${k + 1} was hit: ₹${r.price.text}${r.shares == null ? '' : ', ${r.shares} share${r.shares == 1 ? '' : 's'} sold'}'.replaceFirst(' sold', buy ? ' sold' : ' bought back'), style: t.textTheme.bodySmall)),
              ]),
            )
          else
            Padding(padding: const EdgeInsets.only(bottom: Gap.sm), child: _target(t, k, ++i, r, shares, risk)),
        Wrap(spacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.center, children: [
          TextButton.icon(
              onPressed: levels.rows.length >= maxTargets ? null : levels.addTarget, icon: const Icon(Icons.add, size: 16), label: const Text('Add target')),
          if (levels.sharesTouched && open.isNotEmpty) TextButton(onPressed: levels.usualShares, child: const Text('Usual split')),
          if (given > 0 && total < 99.99) Text('${_g(100 - total)}% has no target: it stays until the stop', style: t.textTheme.bodySmall),
          if (given == 0 && open.length <= 1) Text('No target: the trade ends at the stop or when you close it', style: t.textTheme.bodySmall),
        ]),
        const SizedBox(height: Gap.sm),
      ],
      if (showAfter) ...[
        _pick('After target 1, the stop', afterT1Choices, levels.afterT1, (v) => levels.afterT1 = v, key: const Key('after-t1')),
        const SizedBox(height: Gap.md),
      ],
      _pick(trailLabel, trailModes, levels.mode, (v) => levels.mode = v, key: const Key('trail-mode')),
      if (levels.mode != 'off' && levels.mode != 'smart') ...[
        const SizedBox(height: Gap.md),
        Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Expanded(
            child: _box(levels.value, const {'percent': 'Distance', 'rupees': 'Distance', 'atr': 'Distance', 'step': 'For every gain of', 'candle': 'Candles'}[levels.mode]!,
                key: const Key('trail-value'),
                prefix: levels.mode == 'rupees' ? '₹ ' : null,
                suffix: const {'percent': '%', 'atr': 'ATR', 'step': 'R'}[levels.mode],
                typed: () => levels.typed(trail: true)),
          ),
          if (levels.mode == 'step') ...[
            const SizedBox(width: Gap.sm),
            Expanded(child: _box(levels.by, 'Stop moves by', key: const Key('trail-by'), suffix: 'R', typed: () => levels.typed(trail: true))),
          ],
          const SizedBox(width: Gap.sm),
          Expanded(
            flex: 2,
            child: _pick('Starts', const {'now': 'Right away', 'r': 'After a gain', 't1': 'After target 1'}, levels.start, (v) => levels.start = v, key: const Key('trail-start')),
          ),
          if (levels.start == 'r') ...[
            const SizedBox(width: Gap.sm),
            Expanded(child: _box(levels.startR, 'Gain', key: const Key('trail-start-r'), suffix: 'R', typed: () => levels.typed(trail: true))),
          ],
        ]),
      ],
      Padding(
        padding: const EdgeInsets.only(top: Gap.xs),
        child: Text([
          '${trailWords(levels.trail(), kind: levels.kind)}.',
          if (levels.mode != 'off') 'It never moves back.',
          if (levels.mode != 'off') '1R is the distance from the entry to the first stop${risk == null || risk == 0 ? '' : ' (₹${fmtNum(risk)})'}.',
          if (const ['atr', 'smart'].contains(levels.mode)) 'ATR is how far the stock usually moves in one candle${atr == null ? '' : ' (₹${fmtNum(atr)})'}.',
          if (showNote && levels.mode != 'off') 'Trailing works only while the app is open and gets live prices.',
        ].join(' '), key: const Key('trail-words'), style: t.textTheme.bodySmall),
      ),
      if (close != null) Text(close, style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
    ]);
  }

  Widget _target(ThemeData t, int k, int i, TargetRow r, List<int> shares, double? risk) {
    final px = Levels.number(r.price.text);
    final e = entry;
    final gain = px != null && e != null && risk != null && risk > 0 ? (buy ? px - e : e - px) / risk : null;
    return Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
      Expanded(flex: 5, child: _box(r.price, 'Target ${k + 1}', prefix: '₹ ', typed: levels.typed)),
      const SizedBox(width: Gap.sm),
      Expanded(flex: 3, child: _box(r.percent, 'Share', suffix: '%', key: Key('target-share-${k + 1}'), typed: () => levels.typed(share: true))),
      const SizedBox(width: Gap.sm),
      Expanded(
        flex: 4,
        child: Text([
          if (qty > 0 && px != null) '${shares[i]} share${shares[i] == 1 ? '' : 's'}',
          if (gain != null) '${gain.toStringAsFixed(1)}R',
        ].join(' · '), key: Key('target-info-${k + 1}'), style: t.textTheme.bodySmall?.copyWith(color: qty > 0 && px != null && shares[i] == 0 ? Palette.warn : null)),
      ),
      IconButton(tooltip: 'Remove target ${k + 1}', visualDensity: VisualDensity.compact, onPressed: () => levels.removeTarget(r), icon: const Icon(Icons.close, size: 16)),
    ]);
  }
}
