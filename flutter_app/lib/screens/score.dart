// Top 10 score: stocks ranked by how many filters they match, each with the conditions behind it and its SHAP
// explanation.
import 'package:material_ui/material_ui.dart';

import '../state.dart';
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

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      app.scansDone.addListener(load);
      load();
    });
  }

  @override
  void dispose() {
    app.scansDone.removeListener(load);
    super.dispose();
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
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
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
      ScreenHeader(title: 'Top 10 score', info: info, actions: [
        SegmentedButton<String>(
          segments: const [
            ButtonSegment(value: 'eod', label: Text('End of day')),
            ButtonSegment(value: 'intraday', label: Text("Today's intraday")),
            ButtonSegment(value: 'combined', label: Text('Both')),
          ],
          selected: {kind},
          onSelectionChanged: (s) {
            setState(() => kind = s.first);
            load();
          },
        ),
        const SizedBox(width: 8),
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
                    : ListView.builder(
                        padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
                        itemCount: top.length,
                        itemBuilder: (_, i) => _StockCard(Map<String, dynamic>.from(top[i] as Map)),
                      ),
      ),
    ]);
  }
}

class _StockCard extends StatelessWidget {
  const _StockCard(this.e);
  final Map<String, dynamic> e;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final filters = (e['filters'] as List?) ?? const [];
    final near = (e['near'] as List?) ?? const [];
    final why = e['why'] as Map?;
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
          SizedBox(width: 40, child: Text('${e['rank']}', style: t.textTheme.headlineSmall?.copyWith(color: t.colorScheme.primary))),
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
                Text('${e['symbol']}', style: t.textTheme.titleMedium),
                const SizedBox(width: 8),
                SourcePill('${e['symbol']}'),
                if (e['close'] != null) Text('₹${fmtNum(e['close'])}', style: t.textTheme.bodySmall),
              ]),
              const SizedBox(height: 4),
              Wrap(children: [
                if ((e['bull'] ?? 0) > 0) Pill('${e['bull']} bullish', color: bullColor),
                if ((e['bear'] ?? 0) > 0) Pill('${e['bear']} bearish', color: bearColor),
                Pill('${e['lean'] ?? ''}'),
                if (e['rvol'] != null) Pill('volume ${fmtNum(e['rvol'], 1)}x normal'),
              ]),
              const SizedBox(height: 6),
              Text('${e['explanation'] ?? ''}', style: t.textTheme.bodyMedium),
              const SizedBox(height: 8),
              WhyPanel(why, error: e['why_error'] as String?),
              Theme(
                data: t.copyWith(dividerColor: Colors.transparent),
                child: ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  childrenPadding: const EdgeInsets.only(bottom: 8),
                  title: Text('Matched filters and the conditions behind them', style: t.textTheme.bodyMedium),
                  expandedCrossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (final f in filters)
                      Padding(
                        padding: const EdgeInsets.only(top: 8),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
                            Text('#${f['id']} ${f['title']}  ', style: const TextStyle(fontWeight: FontWeight.w600)),
                            BiasPill(f['bias']),
                            if (f['is_new'] == true) const Pill('new today', color: liveColor),
                          ]),
                          Conditions((f['conditions'] as List?) ?? const []),
                        ]),
                      ),
                    if (near.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 8),
                        child: Text(
                            'One condition short: ${near.map((n) => '#${n['filter_id']} ${n['title']} (failed: ${n['missing']})').join('; ')}',
                            style: t.textTheme.bodySmall),
                      ),
                  ],
                ),
              ),
            ]),
          ),
          const SizedBox(width: 12),
          Column(crossAxisAlignment: CrossAxisAlignment.end, children: [
            Text('${e['matched']}', style: t.textTheme.headlineMedium),
            Text('of ${e['of']} filters', style: t.textTheme.bodySmall),
            if (e['closeness'] != null) Text('${e['closeness']}% of conditions', style: t.textTheme.bodySmall),
          ]),
        ]),
      ),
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
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: t.colorScheme.surfaceContainerHighest.withValues(alpha: 0.5),
        border: Border(left: BorderSide(color: t.colorScheme.primary, width: 3)),
        borderRadius: BorderRadius.circular(6),
      ),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Text('Why, by SHAP', style: t.textTheme.labelLarge),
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
                child: pts < 0 ? FractionallySizedBox(widthFactor: frac, child: Container(height: 10, color: c)) : null,
              ),
            ),
            Container(width: 1, height: 14, color: Theme.of(context).dividerColor),
            Expanded(
              child: Align(
                alignment: Alignment.centerLeft,
                child: pts >= 0 ? FractionallySizedBox(widthFactor: frac, child: Container(height: 10, color: c)) : null,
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
