// AI models: the intraday model's reading of the F&O stocks and the 5-day model's ranking of all stocks, each with
// its record on days it never saw. Suggestions for paper trades only; nothing here places an order with a broker.
import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../scroll.dart';
import '../state.dart';
import '../stock_window.dart';
import '../theme.dart';
import '../trade.dart';
import '../ui_state.dart';
import '../widgets.dart';

class ModelsScreen extends StatefulWidget {
  const ModelsScreen({super.key});
  @override
  State<ModelsScreen> createState() => _ModelsScreenState();
}

class _ModelsScreenState extends State<ModelsScreen> {
  String view = UiState.get<String>('ai_view') ?? 'intraday';
  final Map<String, Map<String, dynamic>> data = {};
  String? error;
  bool loading = false, shown = false;
  Timer? timer;
  late final AppState app = AppScope.read(context);

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final now = TickerMode.valuesOf(context).enabled;
    if (now != shown) {
      shown = now;
      timer?.cancel();
      // read only while the section is on screen
      if (shown) WidgetsBinding.instance.addPostFrameCallback((_) => load());
    }
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  bool get busy {
    final d = data[view];
    final st = d?[view == 'intraday' ? 'status' : 'state'] as Map?;
    return st?['training'] == true || d?['reading'] == true;
  }

  Future<void> load() async {
    if (!mounted || loading) return;
    final want = view;
    setState(() => loading = true);
    try {
      final d = await app.engine.get(want == 'intraday' ? '/api/ps/ai/picks' : '/api/ps/forecast');
      if (mounted) {
        setState(() {
          data[want] = d;
          error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    } finally {
      if (mounted) {
        setState(() => loading = false);
        timer?.cancel();
        if (view != want) {
          load();                                   // the other list was chosen meanwhile
        } else if (shown) {
          timer = Timer(Duration(seconds: busy ? 3 : 60), load);
        }
      }
    }
  }

  Future<void> train() async {
    try {
      await app.engine.post(view == 'intraday' ? '/api/ps/ai/train' : '/api/ps/forecast/train', {});
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
    await load();
  }

  Future<void> paper(Map<String, dynamic> p, int rank) async {
    final day = view == 'intraday';
    final tr = await showPaperTrade(context,
        symbol: '${p['symbol']}',
        kind: day ? 'intraday' : 'eod',
        plan: p['plan'] is Map ? Map<String, dynamic>.from(p['plan'] as Map) : null,
        origin: day ? 'AI intraday #$rank' : '5-day model #$rank');
    if (mounted) tradePlaced(context, tr);
  }

  @override
  Widget build(BuildContext context) {
    final d = data[view];
    final day = view == 'intraday';
    final st = Map<String, dynamic>.from((d?[day ? 'status' : 'state'] as Map?) ?? const {});
    final training = st['training'] == true;
    final picks = [for (final p in (d?['picks'] as List?) ?? const []) Map<String, dynamic>.from(p as Map)];
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(
          title: 'AI models',
          signals: true,
          icon: Icons.psychology_outlined,
          info: day
              ? 'Reads the last closed 5-minute candle of the F&O stocks. Paper trades only.'
              : 'Ranks every stock for the next 5 trading days from daily candles. Paper trades only.',
          actions: [
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'intraday', label: Text('Intraday')),
                ButtonSegment(value: 'fiveday', label: Text('Next 5 days')),
              ],
              selected: {view},
              showSelectedIcon: false,
              onSelectionChanged: (s) {
                setState(() => view = s.first);
                UiState.set('ai_view', s.first);
                load();
              },
            ),
            OutlinedButton.icon(
                onPressed: training || d == null ? null : train,
                icon: const Icon(Icons.model_training, size: 18),
                label: Text(training ? 'Training' : 'Train now')),
          ]),
      if (training)
        LinearProgressIndicator(
            minHeight: 2, value: (st['total'] as num? ?? 0) > 0 ? ((st['done'] as num? ?? 0) / (st['total'] as num)).clamp(0.0, 1.0).toDouble() : null)
      else
        const SizedBox(height: 2),
      Expanded(
        child: error != null && d == null
            ? Message(error!, error: true, onRetry: load)
            : d == null
                ? const Center(child: CircularProgressIndicator())
                : ScrollArea(
                    builder: (_, sc) => ListView.builder(
                      controller: sc,
                      padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, Gap.xl),
                      itemCount: picks.length + 1,
                      itemBuilder: (_, i) => i == 0
                          ? _Record(d, day: day, state: st, empty: picks.isEmpty)
                          : _PickRow(picks[i - 1], rank: i, day: day, onTrade: () => paper(picks[i - 1], i)),
                    ),
                  ),
      ),
    ]);
  }
}

/// How the model did on days it never saw, before the list: the first thing to read.
class _Record extends StatelessWidget {
  const _Record(this.d, {required this.day, required this.state, required this.empty});
  final Map<String, dynamic> d, state;
  final bool day, empty;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final m = (day ? state['model'] : d['model']) as Map?;
    final rec = day ? null : (m?['record'] as Map?);
    final v = d['verdict'] as Map?;
    final good = day ? (v?['level'] == 'some') : ((rec?['t'] as num? ?? 0) >= 2 && (rec?['edge'] as num? ?? 0) > 0);
    final test = Map<String, dynamic>.from((m?['test'] as Map?) ?? const {});
    final String head;
    if (m == null) {
      head = 'Not trained yet';
    } else if (day) {
      head = good ? 'Small edge on unseen days' : 'Practice only';
    } else {
      head = good ? 'Small tested edge' : 'No reliable edge yet';
    }
    final body = m == null
        ? '${d['note'] ?? ''}'
        : day
            ? '${v?['text'] ?? ''}'
            : rec == null
                ? 'Not checked yet.'
                : 'On ${rec['days']} days it never saw, buying its 10 best stocks and holding 5 days made ${fmtPct(rec['top10'])} on average, '
                    '${fmtPct(rec['after_cost'])} after charges. The average stock made ${fmtPct(rec['average'])}.';
    final color = good ? Palette.bull : Palette.warn;
    final note = m == null ? null : d['note'];
    return Padding(
      padding: const EdgeInsets.only(bottom: Gap.md),
      child: Card(
        margin: EdgeInsets.zero,
        child: Padding(
          padding: const EdgeInsets.all(Gap.lg),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Wrap(spacing: Gap.sm, runSpacing: Gap.xs, crossAxisAlignment: WrapCrossAlignment.center, children: [
              Icon(Icons.science_outlined, size: 18, color: color),
              Text(head, style: t.textTheme.titleMedium?.copyWith(color: color)),
              if (m?['trained'] != null) Text('Trained ${fmtWhen(m!['trained'])}', style: t.textTheme.bodySmall),
            ]),
            const SizedBox(height: Gap.xs),
            Text(body, style: t.textTheme.bodyMedium),
            if (m != null) Text('Past test results do not predict future returns.', style: t.textTheme.bodySmall),
            if (day && m != null) ...[
              const SizedBox(height: Gap.md),
              Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
                for (final (k, label) in const [('long', 'Buys'), ('short', 'Sells')])
                  if (test[k] is Map) ...[
                    Stat('$label won', '${fmtNum((test[k] as Map)['win'], 0)}%'),
                    Stat('$label, average', '${fmtNum((test[k] as Map)['avg_r'])}R'),
                  ],
                Stat('Checked on', '${m['test_days']} days'),
                Stat('Learned from', '${m['stocks']} stocks'),
              ]),
            ],
            if (rec != null) ...[
              const SizedBox(height: Gap.md),
              Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
                Stat('Top 10 vs average', fmtPct(rec['edge']), color: (rec['edge'] as num) >= 0 ? Palette.bull : Palette.bear),
                Stat('Picks that gained', '${fmtNum(rec['win'], 0)}%'),
                Stat('Average, after charges', fmtPct(rec['after_cost'])),
                Stat('Certainty (t)', fmtNum(rec['t'], 1)),
                Stat('Stocks', '${m?['stocks']}'),
              ]),
              const SizedBox(height: Gap.sm),
              Text(
                  'Each period, top 10 against the average stock: ${[for (final b in rec['blocks'] as List) '${fmtWhen((b as Map)['from'])} ${fmtPct(b['edge'])}'].join(' · ')}',
                  style: t.textTheme.bodySmall),
            ],
            if (state['training'] == true) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('Training: ${state['progress']}', style: t.textTheme.bodySmall)),
            if (state['error'] != null) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('${state['error']}', style: TextStyle(color: Palette.bear))),
            if (note != null) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('$note', style: t.textTheme.bodySmall)),
            if (d['reading'] == true) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('Reading the latest candles.', style: t.textTheme.bodySmall)),
            if (!empty && !day && d['day'] != null)
              Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text('Ranking at the close of ${fmtWhen(d['day'])}, ${d['ranked']} stocks.', style: t.textTheme.bodySmall)),
          ]),
        ),
      ),
    );
  }
}

class _PickRow extends StatelessWidget {
  const _PickRow(this.p, {required this.rank, required this.day, required this.onTrade});
  final Map<String, dynamic> p;
  final int rank;
  final bool day;
  final VoidCallback onTrade;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final sell = p['side'] == 'sell';
    final why = [for (final w in (p['why'] as List?) ?? const []) w as Map];
    final words = [for (final w in why) '${w['label'] ?? w['feature']}: ${w['shown'] ?? fmtNum(w['value'])}'].join(' · ');
    void open() => openStockWindow(context, '${p['symbol']}', tf: day ? '5m' : '1d', strat: day ? 'ai_intraday' : null, sub: day ? 'AI intraday #$rank' : '5-day model #$rank');
    final left = <Widget>[
      SizedBox(width: 28, child: Text('$rank', style: t.textTheme.titleSmall?.copyWith(color: Palette.text2, fontFeatures: tabular))),
      Expanded(
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Wrap(spacing: Gap.sm, runSpacing: 2, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Text('${p['symbol']}', style: t.textTheme.titleSmall),
            if (day) Text(sideWord('${p['side']}'), style: TextStyle(fontWeight: FontWeight.w600, color: sell ? Palette.bear : Palette.bull)),
            if (p['signal'] == true) Pill('Signal', color: Palette.accent),
            Text('₹${fmtNum(day ? p['price'] : p['close'])}', style: const TextStyle(fontFeatures: tabular)),
            Text('stop ₹${fmtNum(p['stop'])}${p['target'] != null ? ' · target ₹${fmtNum(p['target'])}' : ''}', style: t.textTheme.bodySmall?.copyWith(fontFeatures: tabular)),
          ]),
          if (words.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 2), child: Text(words, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall)),
        ]),
      ),
      const SizedBox(width: Gap.md),
      Tooltip(
        message: day
            ? 'The chance the model gives this trade; it needs ${fmtNum(p['need'], 0)}% for a signal'
            : 'The chance the model gives it to be among the best fifth of stocks over 5 days (one in five by luck)',
        child: Text('${fmtNum(day ? p['chance'] : p['chance_top'], 0)}%', style: t.textTheme.titleMedium?.copyWith(fontFeatures: tabular)),
      ),
      const SizedBox(width: Gap.md),
      OutlinedButton(onPressed: onTrade, child: const Text('Paper trade')),
    ];
    return Padding(
      padding: const EdgeInsets.only(bottom: Gap.sm),
      child: Card(
        margin: EdgeInsets.zero,
        clipBehavior: Clip.antiAlias,
        child: InkWell(onTap: open, child: Padding(padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.md), child: Row(children: left))),
      ),
    );
  }
}
