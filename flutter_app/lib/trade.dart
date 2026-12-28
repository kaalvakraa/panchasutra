// Live prices, trade plans and the paper-trade ticket, shared by the scan, Top 10 and Paper trading screens.
// Paper trades are pretend trades kept on this computer; nothing here ever places a real order.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/scheduler.dart';
import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'levels.dart';
import 'presence.dart';
import 'state.dart';
import 'theme.dart';
import 'widgets.dart';

/// Prices for a set of stocks while the screen is on show. The engine pushes them (Server-Sent Events, at most one
/// update per stock per second); if that channel drops, the app asks every second instead and tries the push
/// channel again every 30 seconds. Each price carries its freshness tag (live, polled, delayed, last close, stale).
class LiveQuotes extends ChangeNotifier {
  LiveQuotes(this.engine) {
    AppPresence.value.addListener(_apply);
  }
  final Engine engine;
  bool _want = false;
  Timer? _timer, _retry, _report, _debounce;
  StreamSubscription<Map<String, dynamic>>? _sub;
  bool _busy = false, _on = false;
  List<String> _symbols = const [];
  Map<String, Map<String, dynamic>> quotes = {};
  Map<String, dynamic> feed = const {};
  String market = '';
  String live = '';

  /// 'push' while the engine pushes prices, 'polling' after the push channel dropped.
  String mode = 'push';
  final List<double> _lat = [];

  set symbols(Iterable<String> s) {
    final next = s.toSet().toList()..sort();
    if (next.join(',') == _symbols.join(',')) return;
    _symbols = next;
    if (!_on) return;
    _debounce?.cancel();
    _debounce = Timer(const Duration(milliseconds: 300), () {
      _focus();
      if (mode == 'push') {
        _openPush();
      } else {
        _tick();
      }
    });
  }

  /// Receive prices while [on] (the screen is in front) and the window can be seen; stop while either is not.
  set active(bool want) {
    _want = want;
    _apply();
  }

  void _apply() {
    final on = _want && AppPresence.shown;
    if (on == _on) return;
    _on = on;
    _stop();
    if (on) {
      _focus();
      _openPush();
      _report = Timer.periodic(const Duration(seconds: 10), (_) => _sendLatency());
    }
  }

  void _stop() {
    _timer?.cancel();
    _retry?.cancel();
    _report?.cancel();
    _debounce?.cancel();
    _sub?.cancel();
    _timer = _retry = _report = _debounce = null;
    _sub = null;
  }

  void _focus() {
    if (_symbols.isEmpty) return;
    engine.post('/api/ps/live/focus', {'visible': _symbols.take(200).toList()}).catchError((_) => <String, dynamic>{});
  }

  void _openPush() {
    _sub?.cancel();
    if (_symbols.isEmpty) return;
    _sub = engine.events('/api/ps/live/stream', {'symbols': _symbols.take(600).join(',')}).listen((m) {
      if (mode != 'push') {
        mode = 'push';
        _timer?.cancel();
        _timer = null;
      }
      final q = {for (final e in ((m['quotes'] as Map?) ?? const {}).entries) '${e.key}': Map<String, dynamic>.from(e.value as Map)};
      final fresh = justIn(quotes, q);
      if (m['_event'] == 'snapshot') {
        quotes = q;
      } else {
        quotes = {...quotes, ...q};
      }
      live = '${m['live'] ?? live}';
      _measure(fresh);
      notifyListeners();
    }, onError: (_) => _fallback(), onDone: _fallback, cancelOnError: true);
  }

  /// The push channel dropped: ask every second, and try the push channel again every 30 seconds.
  void _fallback() {
    if (!_on) return;
    _sub = null;
    if (mode != 'polling') {
      mode = 'polling';
      notifyListeners();
    }
    _timer ??= Timer.periodic(const Duration(seconds: 1), (_) => _tick());
    _tick();
    _retry?.cancel();
    _retry = Timer(const Duration(seconds: 30), () {
      if (_on && mode == 'polling') _openPush();
    });
  }

  /// The prices in [now] that came in since [before]: only these say anything about the delay to the screen. A price
  /// seen for the first time may be minutes old, and one that came again is no new price.
  static Iterable<Map<String, dynamic>> justIn(Map<String, Map<String, dynamic>> before, Map<String, Map<String, dynamic>> now) => [
        for (final e in now.entries)
          if (before[e.key] != null && e.value['recv'] is num && e.value['recv'] != before[e.key]!['recv'] && e.value['ltp'] != before[e.key]!['ltp']) e.value,
      ];

  /// Tick received by the engine -> value drawn on screen, measured after the next frame.
  void _measure(Iterable<Map<String, dynamic>> qs) {
    final recvs = [for (final q in qs) if (q['recv'] is num) (q['recv'] as num).toDouble()];
    if (recvs.isEmpty) return;
    SchedulerBinding.instance.addPostFrameCallback((_) {
      final now = DateTime.now().millisecondsSinceEpoch / 1000.0;
      for (final r in recvs.take(50)) {
        final d = now - r;
        if (d >= 0 && d < 120) _lat.add(d);
      }
      if (_lat.length > 400) _lat.removeRange(0, _lat.length - 400);
    });
  }

  void _sendLatency() {
    final s = List<double>.from(_lat);
    _lat.clear();
    engine.post('/api/ps/live/latency', {'samples': s, 'mode': mode}).catchError((_) => <String, dynamic>{});
  }

  Future<void> _tick() async {
    if (_busy || _symbols.isEmpty) return;
    _busy = true;
    try {
      final d = await engine.get('/api/ps/quotes', {'symbols': _symbols.take(600).join(',')});
      final q = {for (final e in ((d['quotes'] as Map?) ?? const {}).entries) '${e.key}': Map<String, dynamic>.from(e.value as Map)};
      final f = Map<String, dynamic>.from((d['feed'] as Map?) ?? const {});
      if (!_same(q, quotes) || '${f['text']}' != '${feed['text']}' || d['market'] != market) {
        final fresh = justIn(quotes, q);
        quotes = q;
        feed = f;
        market = '${d['market'] ?? ''}';
        live = '${d['live'] ?? live}';
        _measure(fresh);
        notifyListeners();
      }
    } catch (_) {
      // the status bar shows engine problems; keep the last prices
    } finally {
      _busy = false;
    }
  }

  static bool _same(Map<String, Map<String, dynamic>> a, Map<String, Map<String, dynamic>> b) {
    if (a.length != b.length) return false;
    for (final e in a.entries) {
      final o = b[e.key];
      if (o == null || o['ltp'] != e.value['ltp'] || o['src'] != e.value['src'] || o['tag'] != e.value['tag']) return false;
    }
    return true;
  }

  @override
  void dispose() {
    AppPresence.value.removeListener(_apply);
    _stop();
    super.dispose();
  }
}

/// The freshness tags, the same everywhere: an icon and a colour (never colour alone) and a word.
/// live: on a broker stream whose connection is healthy; polled: a REST snapshot, with its age; delayed: Yahoo,
/// about 15 minutes late; last close: market closed or no data today; stale: the stream is unhealthy or silent.
(Color, String, String, String) freshness(String? tag) => switch (tag) {
      'live' => (Palette.bull, '●', 'live', 'On a live broker stream with a healthy connection. The age is when the stock last traded.'),
      'polled' => (Palette.live, '◷', 'polled', 'A price asked from your broker (a snapshot), with its age. Your plan streams a limited number of stocks.'),
      'delayed' => (Palette.warn, '◔', 'delayed', "Yahoo Finance's price, about 15 minutes late."),
      'stale' => (Palette.bear, '⚠', 'stale', 'Subscribed, but the stream is unhealthy or this stock has not ticked for a minute while most others did.'),
      _ => (Palette.muted, '■', 'last close', 'Outside market hours, or no price for today yet.'),
    };

/// Old source words (live, polled, delayed, last close) -> a tag.
String tagOf(Map? q) {
  if (q == null) return 'last_close';
  final t = q['tag'];
  if (t is String && t.isNotEmpty) return t == 'last_close' ? 'last close' : t;
  return '${q['src'] ?? 'last close'}';
}

(Color, String, String) priceSource(String? src) {
  final (c, _, w, why) = freshness(src);
  return (c, w, why);
}

/// A price's freshness tag: icon, colour and (with [label]) the words, e.g. "polled · 42 s".
class SourceDot extends StatelessWidget {
  const SourceDot(this.src, {super.key, this.label = false, this.text});

  /// From a quote map from the engine (tag and label).
  factory SourceDot.of(Map? q, {Key? key, bool label = false}) =>
      SourceDot(tagOf(q), key: key, label: label, text: q?['label'] is String ? q!['label'] as String : null);
  final String? src;
  final bool label;
  final String? text;

  @override
  Widget build(BuildContext context) {
    final (c, icon, word, why) = freshness(src);
    return Tooltip(
      message: text == null ? why : '$text. $why',
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        SizedBox(width: 8, child: Text(icon, textAlign: TextAlign.center, maxLines: 1, overflow: TextOverflow.clip, softWrap: false, style: TextStyle(fontSize: 9, color: c, height: 1))),
        if (label) ...[const SizedBox(width: 4), Flexible(child: Text(text?.toLowerCase() ?? word, overflow: TextOverflow.ellipsis, style: TextStyle(fontSize: 12, color: c, fontWeight: FontWeight.w500)))],
      ]),
    );
  }
}

/// A price that flashes green or red for a moment when it moves.
class TickingPrice extends StatefulWidget {
  const TickingPrice(this.value, {super.key, this.style, this.digits = 2, this.prefix = ''});
  final num? value;
  final TextStyle? style;
  final int digits;
  final String prefix;

  @override
  State<TickingPrice> createState() => _TickingPriceState();
}

class _TickingPriceState extends State<TickingPrice> {
  Color? flash;
  Timer? _off;

  @override
  void didUpdateWidget(TickingPrice old) {
    super.didUpdateWidget(old);
    final a = old.value, b = widget.value;
    if (a != null && b != null && a != b) {
      flash = b > a ? Palette.bull : Palette.bear;
      _off?.cancel();
      _off = Timer(const Duration(milliseconds: 600), () {
        if (mounted) setState(() => flash = null);
      });
    }
  }

  @override
  void dispose() {
    _off?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    // a plain colour change and one rebuild 600 ms later (no implicit animation: dozens of ticking rows would keep
    // Flutter drawing every frame)
    final st = (widget.style ?? const TextStyle()).copyWith(fontFeatures: tabular, color: flash ?? widget.style?.color);
    return Text(widget.value == null ? '–' : '${widget.prefix}${fmtNum(widget.value, widget.digits)}', style: st);
  }
}

/// Profit or loss in rupees, with ▲ or ▼, a sign and the long or short colour.
class Pnl extends StatelessWidget {
  const Pnl(this.value, {super.key, this.pct, this.style});
  final num? value;
  final num? pct;
  final TextStyle? style;

  @override
  Widget build(BuildContext context) {
    final v = value ?? 0;
    final c = v > 0 ? Palette.bull : (v < 0 ? Palette.bear : Palette.text2);
    final sign = v > 0 ? '+' : (v < 0 ? '−' : '');
    final arrow = v > 0 ? '▲ ' : (v < 0 ? '▼ ' : '');
    final txt = '$arrow$sign₹${fmtNum(v.abs())}${pct != null ? '  ($sign${fmtNum(pct!.abs())}%)' : ''}';
    return Text(txt, style: (style ?? const TextStyle()).copyWith(color: c, fontFeatures: tabular, fontWeight: FontWeight.w600));
  }
}

/// "Buy above 1,234.50" style words for a plan's side.
String sideWord(String? side) => side == 'sell' ? 'Sell' : 'Buy';

/// Opens the paper-trade ticket. Returns the trade the engine made, or null if closed without a trade.
Future<Map<String, dynamic>?> showPaperTrade(
  BuildContext context, {
  required String symbol,
  Map<String, dynamic>? plan,
  String kind = 'intraday',
  String origin = '',
}) {
  return showDialog<Map<String, dynamic>>(
    context: context,
    builder: (_) => AppScope(state: AppScope.read(context), child: PaperTicket(symbol: symbol, plan: plan, kind: kind, origin: origin)),
  );
}

/// The paper-trade ticket: use the engine's suggested entry, stop, target and quantity, or type your own.
class PaperTicket extends StatefulWidget {
  const PaperTicket({super.key, required this.symbol, this.plan, this.kind = 'intraday', this.origin = ''});
  final String symbol;
  final Map<String, dynamic>? plan;
  final String kind;
  final String origin;

  @override
  State<PaperTicket> createState() => _PaperTicketState();
}

class _PaperTicketState extends State<PaperTicket> {
  late Map<String, dynamic>? plan = widget.plan;
  late bool suggested = widget.plan != null;
  late String side = '${widget.plan?['side'] ?? 'buy'}';
  late String product = widget.kind == 'intraday' || side == 'sell' ? 'intraday' : 'delivery';      // shorts are intraday only
  bool atMarket = false;

  final price = TextEditingController(), qty = TextEditingController(), stop = TextEditingController();

  /// The targets, what the stop does after target 1 and the trailing stop: what Paper trading's settings say, until touched.
  late final Levels levels = Levels(kind: _kind);
  Map _trails = const {};
  String _targetsWere = '';
  String get _kind => product == 'intraday' ? 'intraday' : 'eod';
  Map<String, dynamic>? quote, preview;
  String? feedText, error;
  String _previewKey = '';
  bool busy = false;

  /// Something was typed or chosen: a first answer that comes late does not write over it. And one price question at a time.
  bool _touched = false, _asking = false;
  Timer? _timer;
  late final AppState app = AppScope.read(context);

  @override
  void initState() {
    super.initState();
    _setTargets(const []);
    _usePlan();
    levels.addListener(_levelsChanged);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _quote(first: true);
      _timer = Timer.periodic(const Duration(seconds: 1), (_) => _quote());
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    for (final c in [price, qty, stop, levels]) {
      c.dispose();
    }
    super.dispose();
  }

  /// Fills the targets' boxes (not typed by you), with an empty one when there is none.
  void _setTargets(List prices) {
    _loading = true;
    levels.load(targets: prices);
    if (levels.rows.isEmpty) levels.addTarget();
    _targetsWere = _targetsNow();
    _loading = false;
  }

  bool _loading = false;

  String _targetsNow() => [for (final r in levels.rows) '${r.price.text}/${r.percent.text}'].join(' ');

  void _levelsChanged() {
    if (!mounted || _loading) return;
    setState(() {
      if (_targetsNow() != _targetsWere) {
        _targetsWere = _targetsNow();
        _touched = true;
        suggested = false;
      }
    });
    _charges();
  }

  /// Sets the product, and the trailing stop usual for it unless one was chosen here.
  void _product(String p) {
    product = p;
    levels.kind = _kind;                         // the candles a trail reads: 15 minutes or days
    if (levels.trailTouched) return;
    final d = _trails[p];
    if (d != null) levels.load(trail: d);
  }

  String _f(Object? v) => v is num ? v.toStringAsFixed(2) : '';

  void _usePlan() {
    final p = plan;
    if (p == null) return;
    side = '${p['side'] ?? side}';
    if (side == 'sell') product = 'intraday';
    price.text = _f(p['entry']);
    stop.text = _f(p['stop']);
    _setTargets([for (final k in ['target1', 'target2']) if (p[k] is num) p[k]]);
    if (p['qty'] != null || qty.text.isEmpty) qty.text = '${p['qty'] ?? ''}';          // no capital set: what is there stays
    atMarket = false;
  }

  Future<void> _quote({bool first = false}) async {
    if (_asking) return;
    _asking = true;
    try {
      final d = await app.engine.get('/api/ps/paper/quote', {'symbol': widget.symbol, 'kind': widget.kind == 'eod' ? 'eod' : 'intraday', 'side': side});
      if (!mounted) return;
      setState(() {
        quote = Map<String, dynamic>.from(d['quote'] as Map);
        feedText = (d['feed'] as Map?)?['text'] as String?;
        if (_trails.isEmpty) {
          _trails = d['trails'] is Map ? d['trails'] as Map : {'intraday': d['trail'] != false, 'delivery': d['trail'] != false};
          if (d['after_t1'] is String && levels.afterT1 == 'entry') levels.load(afterT1: '${d['after_t1']}');
          _product(product);
        }
        free = d['free'] as num?;
        if (_planFor != side && d['plan'] is Map && '${(d['plan'] as Map)['side']}' == side) {
          plan = Map<String, dynamic>.from(d['plan'] as Map);       // the other side was chosen: its own levels
          _planFor = side;
          if (suggested) _usePlan();
        }
        if (first && plan == null && d['plan'] != null) {
          plan = Map<String, dynamic>.from(d['plan'] as Map);
          if (suggested || !_touched) {
            suggested = true;
            _usePlan();
          }
        }
        if (first && qty.text.isEmpty) qty.text = '1';
      });
      _charges();
    } on ApiError catch (e) {
      if (mounted && first) setState(() => error = e.message);
    } catch (_) {
    } finally {
      _asking = false;
    }
  }

  num? free;                       // pretend money not in open trades
  late String? _planFor = '${widget.plan?['side'] ?? 'buy'}';      // the side the plan in the boxes is for

  int? get _qty => int.tryParse(qty.text.replaceAll(',', '').trim());

  double? _n(TextEditingController c) => double.tryParse(c.text.replaceAll(',', '').trim());

  /// Charges at the target and at the stop, asked again only when the ticket's numbers change.
  Future<void> _charges() async {
    final ltp = quote?['ltp'] as num?;
    final entry = atMarket ? ltp?.toDouble() : _n(price);
    final q = _qty ?? 0;
    if (entry == null || q <= 0) return;
    final args = {'side': side, 'product': product, 'qty': '$q', 'entry': entry.toStringAsFixed(2),
                  if (_n(stop) != null) 'stop': '${_n(stop)}', 'symbol': widget.symbol,
                  if (levels.targets().isNotEmpty) 'targets': jsonEncode(levels.targets()), 'trail': jsonEncode(levels.trail())};
    if (_problem(entry, _n(stop), q) != null) return;
    final key = args.toString();
    if (key == _previewKey) return;
    _previewKey = key;
    try {
      final d = await app.engine.get('/api/ps/paper/charges', args);
      if (mounted) setState(() => preview = d);
    } catch (_) {}
  }

  /// What is wrong with the ticket as typed, in plain words; null when it can be placed.
  String? _problem(double? entry, double? s, int q) {
    for (final (c, what) in [if (!atMarket) (price, 'entry price'), (stop, 'stop loss')]) {
      if (c.text.trim().isNotEmpty && _n(c) == null) return 'The $what "${c.text.trim()}" is not a number.';       // never dropped silently
      if ((_n(c) ?? 1) <= 0) return 'The $what must be more than 0.';           // the engine reads 0 as an empty box: a market order
    }
    if (q <= 0) return 'Enter a quantity of at least 1 share.';
    if (q > 10000000) return 'The largest quantity is 1,00,00,000 shares.';
    if (entry == null) return atMarket ? 'Waiting for a price.' : 'Enter an entry price.';
    final buy = side == 'buy';
    if (s != null && (buy ? s >= entry : s <= entry)) return 'The stop loss must be ${buy ? 'below' : 'above'} the entry for a ${buy ? 'buy' : 'sell'}.';
    return levels.problem(buy: buy, entry: entry, stop: s);
  }

  Future<void> _place() async {
    setState(() {
      busy = true;
      error = null;
    });
    try {
      final q = _qty;
      final body = <String, dynamic>{
        'symbol': widget.symbol,
        'side': side,
        'qty': q ?? qty.text,
        'product': product,
        'price': atMarket ? null : _n(price),
        'stop': _n(stop),
        'targets': levels.targets(),
        'trail': levels.trail(),
        'after_t1': levels.afterT1,
        'source': suggested ? 'suggested' : 'manual',
        'origin': widget.origin,
      };
      final r = await app.engine.post('/api/ps/paper/order', body);
      if (!mounted) return;
      Navigator.of(context).pop(Map<String, dynamic>.from(r['trade'] as Map));
    } on ApiError catch (e) {
      if (mounted) setState(() => error = e.message);
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ltp = quote?['ltp'] as num?;
    final p = _n(price), s = _n(stop), q = _qty ?? 0;
    final entry = atMarket ? ltp?.toDouble() : p;
    final risk = (entry != null && s != null) ? (entry - s).abs() * q : null;
    final prices = [for (final x in levels.open) Levels.number(x.price.text)], shares = levels.shares(q);
    final reward = (entry != null && prices.any((x) => x != null))
        ? [for (var i = 0; i < prices.length; i++) prices[i] == null ? 0.0 : (prices[i]! - entry) * shares[i] * (side == 'buy' ? 1 : -1)].fold(0.0, (a, b) => a + b)
        : null;
    final cost = entry != null ? entry * q : null;
    final num pct = (ltp != null && p != null && !atMarket && ltp != 0) ? (p - ltp) / ltp * 100 : 0;
    final problem = _problem(entry, s, q);
    final pv = preview;
    final legs = [for (final x in (pv?['targets'] as List? ?? const [])) x as Map];
    final notes = [for (final w in ((pv?['trail'] as Map?)?['warnings'] as List? ?? const [])) if ('$w'.contains('charges')) '$w'];     // the editor says the rest
    Widget after(String label, Map? leg) => leg == null
        ? const SizedBox.shrink()
        : Tooltip(
            message: [for (final e in (Map<String, dynamic>.from(leg['charges'] as Map)).entries) if (e.key != 'total' && (e.value as num) > 0) '${e.key}: ${fmtInr(e.value)}'].join('\n'),
            child: Stat(label, '${fmtInr(leg['net'], digits: 0)} after ${fmtInr((leg['charges'] as Map)['total'])} charges',
                color: (leg['net'] as num) >= 0 ? Palette.bull : Palette.bear),
          );
    Widget field(TextEditingController c, String label, {bool enabled = true, String? helper}) => Expanded(
          child: TextField(
            controller: c,
            enabled: enabled,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            inputFormatters: [FilteringTextInputFormatter.allow(RegExp(r'[0-9.,]'))],
            decoration: InputDecoration(labelText: label, helperText: helper, prefixText: c == qty ? null : '₹ '),
            onChanged: (_) {
              _touched = true;
              setState(() => suggested = false);
              _charges();
            },
          ),
        );
    return AlertDialog(
      titlePadding: const EdgeInsets.fromLTRB(Gap.xl, Gap.xl, Gap.xl, 0),
      title: Row(children: [
        Expanded(child: Text('Paper trade ${widget.symbol}')),
        if (quote != null) ...[
          SourceDot.of(quote, label: true),
          const SizedBox(width: Gap.sm),
          TickingPrice(ltp, prefix: '₹', style: t.textTheme.titleMedium),
        ],
      ]),
      content: SizedBox(
        width: 520,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
            Text('A pretend trade at real prices, kept on this computer. No order goes to your broker.', style: t.textTheme.bodySmall),
            const SizedBox(height: Gap.md),
            SegmentedButton<bool>(
              segments: [
                ButtonSegment(value: true, enabled: plan != null, label: const Text("Engine's suggested prices"), icon: const Icon(Icons.auto_awesome, size: 16)),
                const ButtonSegment(value: false, label: Text('My own prices'), icon: Icon(Icons.edit, size: 16)),
              ],
              selected: {suggested},
              showSelectedIcon: false,
              onSelectionChanged: (v) => setState(() {
                suggested = v.first;
                if (suggested) _usePlan();
              }),
            ),
            if (plan?['bar_note'] != null)
              Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('${plan!['bar_note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn))),
            if (cost != null && free != null && cost > free!)
              Padding(
                padding: const EdgeInsets.only(top: Gap.sm),
                child: Text('This costs ₹${fmtNum(cost, 0)}, more than the ₹${fmtNum(free, 0)} of pretend money you have free.', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
              ),
            if (plan != null && suggested)
              Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text([plan!['basis'] ?? '', if (plan!['market_note'] != null) '${plan!['market_note']}.'].join(' '), style: t.textTheme.bodySmall)),
            const SizedBox(height: Gap.md),
            Row(children: [
              Expanded(
                child: SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'buy', label: Text('Buy')),
                    ButtonSegment(value: 'sell', label: Text('Sell')),
                  ],
                  selected: {side},
                  showSelectedIcon: false,
                  onSelectionChanged: (v) => setState(() {
                    side = v.first;
                    if (side == 'sell') _product('intraday');
                    if (suggested && plan != null && '${plan!['side']}' != side) {
                      price.clear();                     // the other side's levels are wrong here; the engine's own follow at once
                      stop.clear();
                      _setTargets(const []);
                      _planFor = null;
                      _quote();
                    } else {
                      _touched = true;
                      suggested = false;
                    }
                  }),
                ),
              ),
              const SizedBox(width: Gap.md),
              Expanded(
                child: SegmentedButton<String>(
                  segments: [
                    const ButtonSegment(value: 'intraday', label: Text('Intraday')),
                    ButtonSegment(value: 'delivery', label: const Text('Delivery'), enabled: side == 'buy'),
                  ],
                  selected: {product},
                  showSelectedIcon: false,
                  onSelectionChanged: (v) => setState(() => _product(v.first)),
                ),
              ),
            ]),
            const SizedBox(height: Gap.md),
            CheckboxListTile(
              value: atMarket,
              dense: true,
              contentPadding: EdgeInsets.zero,
              controlAffinity: ListTileControlAffinity.leading,
              title: const Text('Fill now at the market price'),
              subtitle: const Text('Otherwise the order waits until the price reaches your entry'),
              onChanged: (v) => setState(() {
                atMarket = v ?? false;
                _touched = true;
                suggested = false;
              }),
            ),
            Row(children: [
              field(price, 'Entry price', enabled: !atMarket, helper: atMarket || p == null || ltp == null ? null : '${pct >= 0 ? '+' : ''}${pct.toStringAsFixed(2)}% from now'),
              const SizedBox(width: Gap.md),
              field(qty, 'Quantity'),
            ]),
            const SizedBox(height: Gap.sm),
            Row(children: [
              field(stop, 'Stop loss (exit if wrong)'),
              const SizedBox(width: Gap.md),
              Expanded(child: Text('At each target its share of the position is sold; the stop ends what is left.', style: t.textTheme.bodySmall)),
            ]),
            const SizedBox(height: Gap.md),
            LevelsEditor(levels: levels, buy: side == 'buy', entry: entry, stop: s, qty: q, atr: ((pv?['trail'] as Map?)?['atr'] as num?)?.toDouble()),
            for (final w in notes) Text(w, style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
            const SizedBox(height: Gap.md),
            Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
              if (cost != null) Stat('Costs', '₹${fmtNum(cost, 0)}'),
              if (risk != null) Stat('At risk', '₹${fmtNum(risk, 0)}', color: Palette.bear),
              if (reward != null) Stat(prices.length > 1 ? 'Gain at all targets' : 'Target gain', '₹${fmtNum(reward, 0)}', color: Palette.bull),
              if (risk != null && reward != null && risk > 0) Stat('Reward to risk', '${(reward / risk).toStringAsFixed(1)} : 1'),
            ]),
            if (pv != null && problem == null && (pv['all'] != null || pv['stop'] != null)) ...[
              const SizedBox(height: Gap.sm),
              Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
                after(legs.length > 1 ? 'At all targets' : 'At the target', pv['all'] as Map?),
                after('At the stop loss', pv['stop'] as Map?),
              ]),
              if (legs.length > 1)
                Padding(
                  padding: const EdgeInsets.only(top: Gap.xs),
                  child: Text([for (final (i, x) in legs.indexed) 'Target ${i + 1}: ${x['qty']} share${x['qty'] == 1 ? '' : 's'}, ${fmtInr(x['net'], digits: 0)}'].join(' · '),
                      key: const Key('target-legs'), style: t.textTheme.bodySmall),
                ),
              Padding(
                padding: const EdgeInsets.only(top: Gap.xs),
                child: Text(pv['costs_on'] == false ? 'Charges are turned off in paper settings.' : 'Charges: brokerage, STT, exchange, SEBI, stamp duty and GST (hover for the parts). Slippage is added at the fill.',
                    style: t.textTheme.bodySmall),
              ),
            ],
            if (problem != null) Padding(padding: const EdgeInsets.only(top: Gap.md), child: Text(problem, key: const Key('ticket-problem'), style: TextStyle(color: Palette.warn))),
            if (feedText != null) Padding(padding: const EdgeInsets.only(top: Gap.md), child: Text(feedText!, style: t.textTheme.bodySmall)),
            if (error != null) Padding(padding: const EdgeInsets.only(top: Gap.md), child: Text(error!, style: TextStyle(color: t.colorScheme.error))),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Cancel')),
        FilledButton.icon(
          onPressed: busy || problem != null ? null : _place,
          style: FilledButton.styleFrom(backgroundColor: side == 'sell' ? Palette.bear : Palette.bull, foregroundColor: Palette.onSolid),
          icon: busy ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.check, size: 18),
          label: Text('Place paper ${side == 'sell' ? 'sell' : 'buy'}'),
        ),
      ],
    );
  }
}

/// After a paper trade is placed: a short note at the bottom of the window.
void tradePlaced(BuildContext context, Map<String, dynamic>? tr) {
  if (tr == null) return;
  final what = '${sideWord('${tr['side']}')} ${tr['qty']} ${tr['symbol']}';
  final msg = tr['status'] == 'cancelled'
      ? 'No paper trade: $what. ${tr['note'] ?? 'It was cancelled.'}'
      : tr['status'] == 'open'
      ? 'Paper trade placed: $what at ₹${fmtNum(tr['fill_price'])}. See it in Paper trading.'
      : 'Paper order waiting: $what when ${tr['price'] == null ? 'a live price arrives' : 'the price reaches ₹${fmtNum(tr['price'])}'}. See it in Paper trading.';
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
}

/// Where the price stands against a plan: still before the entry, past it, or no longer a setup at all.
enum PlanStage { waiting, entered, late, off }

/// [short] is for a list's row, [long] for the plan's own card.
({PlanStage stage, String short, String long})? planStage(Map<String, dynamic>? plan, num? ltp) {
  final e = plan?['entry'], s = plan?['stop'], t1 = plan?['target1'];
  if (e is! num || s is! num || ltp == null || ltp <= 0) return null;
  final sell = plan!['side'] == 'sell';
  if (sell ? ltp >= s : ltp <= s) {
    return (stage: PlanStage.off, short: 'past the stop', long: 'Setup off: the price is already ${sell ? 'at or above' : 'at or below'} the stop');
  }
  if (sell ? ltp > e : ltp < e) {
    final away = ((e - ltp).abs() / ltp * 100).toStringAsFixed(2);
    return (stage: PlanStage.waiting, short: '$away% to entry', long: '$away% to go');
  }
  if (t1 is num && (sell ? ltp <= t1 : ltp >= t1)) {
    return (stage: PlanStage.late, short: 'target 1 reached', long: 'Too late: the price has already reached target 1');
  }
  final left = t1 is num && ltp != s ? ' · from here target 1 is ${((t1 - ltp).abs() / (ltp - s).abs()).toStringAsFixed(1)} : 1' : '';
  return (stage: PlanStage.entered, short: sell ? 'below entry' : 'above entry', long: 'Price is past the entry$left');
}

/// Entry, stop and two targets in one compact block, for Top 10 and the scan rows' details.
class PlanCard extends StatelessWidget {
  const PlanCard(this.plan, {super.key, this.ltp, this.onTrade});
  final Map<String, dynamic> plan;
  final num? ltp;
  final VoidCallback? onTrade;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final sell = plan['side'] == 'sell';
    final c = sell ? Palette.bear : Palette.bull;
    final at = planStage(plan, ltp);
    final gone = at?.stage == PlanStage.off || at?.stage == PlanStage.late;
    // what a target pays for each rupee at risk, before and after a round trip's charges and slippage
    String pays(String gross, Object? net) => net is num ? '$gross · ${net.toStringAsFixed(1)} after costs' : gross;
    final net = plan['rr_net'];
    Widget cell(String label, Object? v, {Color? color, String? sub, bool rupees = true}) => Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(label, style: t.textTheme.labelSmall),
            const SizedBox(height: 2),
            Text(v is num ? (rupees ? '₹${fmtNum(v)}' : fmtNum(v, 0)) : '–',
                style: t.textTheme.titleMedium?.copyWith(color: color, fontFeatures: tabular)),
            if (sub != null) Text(sub, style: t.textTheme.bodySmall),
          ]),
        );
    return Container(
      padding: const EdgeInsets.all(Gap.lg),
      decoration: BoxDecoration(
        color: Palette.card2,
        borderRadius: BorderRadius.circular(Radii.md),
        border: Border.all(color: c.withValues(alpha: 0.45)),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Expanded(
            child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: Gap.sm, runSpacing: Gap.xs, children: [
              Pill(sell ? 'Sell setup' : 'Buy setup', color: c),
              Text('Trade plan on ${plan['timeframe'] == '15m' ? '15-minute' : 'daily'} bars', style: t.textTheme.titleSmall),
              if (plan['bar'] != null) Text('candle of ${fmtWhen(plan['timeframe'] == '15m' ? plan['bar'] : '${plan['bar']}'.split(' ').first)}', style: t.textTheme.bodySmall),
              if (at != null) Text(at.long, style: t.textTheme.bodySmall?.copyWith(color: gone ? Palette.warn : null, fontWeight: gone ? FontWeight.w600 : null)),
            ]),
          ),
          if (onTrade != null) ...[
            const SizedBox(width: Gap.md),
            FilledButton.tonalIcon(onPressed: onTrade, icon: const Icon(Icons.science_outlined, size: 18), label: const Text('Paper trade')),
          ],
        ]),
        const SizedBox(height: Gap.md),
        Row(children: [
          cell(sell ? 'Sell below' : 'Buy above', plan['entry'], color: c),
          cell('Stop loss', plan['stop'], color: Palette.bear, sub: plan['risk_pct'] != null ? '${plan['risk_pct']}% risk' : null),
          cell('Target 1', plan['target1'], color: Palette.bull, sub: pays('1.5 : 1', net)),
          cell('Target 2', plan['target2'], color: Palette.bull, sub: pays('3 : 1', plan['rr2_net'])),
          if (plan['qty'] == null && plan['qty_note'] != null)
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Quantity', style: t.textTheme.labelSmall),
                const SizedBox(height: 2),
                Text('${plan['qty_note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
              ]),
            )
          else
            cell('Quantity', plan['qty'], rupees: false,
                sub: plan['risk_budget'] is num
                    ? 'Risk ₹${fmtNum(plan['risk_rupees'], 0)} (${fmtNum(plan['risk_of_capital_pct'], 2)}% of ₹${fmtNum(plan['capital'], 0)})'
                    : '₹${fmtNum(plan['risk_rupees'], 0)} at risk'),
        ]),
        const SizedBox(height: Gap.sm),
        if (plan['bar_note'] != null) Text('${plan['bar_note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
        if (net is num && net < 1)
          Text('Costs are large next to this narrow stop: after charges and slippage, target 1 pays ₹${net.toStringAsFixed(2)} for each ₹1 at risk.',
              style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
        if (plan['market_note'] != null) Text('${plan['market_note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
        Text('${plan['basis'] ?? ''} Not advice; for paper trading.', style: t.textTheme.bodySmall),
      ]),
    );
  }
}
