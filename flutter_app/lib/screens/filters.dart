// The 28 filters: each Chartink screener as the rules the app checks, with a switch to leave it out and a button to remove it.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../widgets.dart';
import 'screener_editor.dart';

class FiltersScreen extends StatefulWidget {
  const FiltersScreen({super.key});
  @override
  State<FiltersScreen> createState() => _FiltersScreenState();
}

class _FiltersScreenState extends State<FiltersScreen> {
  List<Map<String, dynamic>> filters = const [], removed = const [];
  Map<String, dynamic> record = const {};
  String? error;
  String query = '';
  String scan = 'all';
  bool loading = true;
  late final AppState app = AppScope.read(context);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      app.scansDone.addListener(load);          // a scan finished (last hits, records) or a filter's timeframe was changed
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
      final d = await app.engine.get('/api/ps/filters');
      if (mounted) {
        setState(() {
          filters = [for (final f in (d['filters'] as List)) Map<String, dynamic>.from(f as Map)];
          removed = [for (final f in (d['removed'] as List?) ?? const []) Map<String, dynamic>.from(f as Map)];
          error = null;
        });
      }
      // each filter's own record from the signal ledger; the list still shows without it
      try {
        final l = await app.engine.get('/api/ps/ledger');
        if (mounted) setState(() => record = Map<String, dynamic>.from(l['filters'] as Map? ?? const {}));
      } catch (_) {}
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  Future<void> toggle(Map<String, dynamic> f, bool on) async {
    setState(() => f['enabled'] = on);
    final off = [
      for (final x in filters)
        if (x['enabled'] != true) x['id'],
    ];
    try {
      await app.engine.post('/api/ps/settings', {'disabled': off});
      await app.refresh();
    } on ApiError catch (e) {
      setState(() => f['enabled'] = !on);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> edit({int? id}) async {
    final saved = await openScreenerEditor(context, id: id);
    if (saved == true) {
      await load();
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Screener saved. It runs with the next scan.')));
    }
  }

  /// Out of every list, scan, score and alert. A built-in one is only put away, one of your own is deleted; both can come back.
  Future<void> remove(Map<String, dynamic> f) async {
    final own = f['custom'] == true;
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('${own ? 'Delete' : 'Remove'} "${f['title']}"?'),
        content: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Text([
            'It goes out of the lists, the scans, the Top 10 score and the alerts. Scans you made before still show what it found.',
            if (f['last_of'] != null) 'It is the last screener of "${f['last_of']}": the Top 10 will not look at that any more.',
            'You can bring it back at any time under "Removed screeners".',
          ].join('\n\n')),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep it')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: Text(own ? 'Delete' : 'Remove')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    final d = await _post('remove', {'id': f['id']});
    if (d == null || !mounted) return;
    final bar = ScaffoldMessenger.of(context);
    bar.clearSnackBars();
    bar.showSnackBar(SnackBar(
      content: Text(['"${f['title']}" is ${own ? 'deleted' : 'removed'}.', if ('${d['text'] ?? ''}'.isNotEmpty) '${d['text']}'].join(' ')),
      duration: const Duration(seconds: 10),
      persist: false,
      action: SnackBarAction(label: 'Undo', onPressed: () => _post('bring_back', {'id': f['id']})),
    ));
  }

  /// One change to the list, then the list as it is now. Null when the engine refused it (said on screen).
  Future<Map<String, dynamic>?> _post(String what, Map<String, dynamic> body) async {
    try {
      final d = await app.engine.post('/api/ps/screeners/$what', body);
      app.scansDone.value++;                  // the scans and this list read again
      await app.refresh();
      return d;
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      return null;
    }
  }

  Future<void> showRemoved() => showDialog<void>(
        context: context,
        builder: (c) => StatefulBuilder(
          builder: (c, again) {
            Future<void> back(Map<String, dynamic> body) async {
              final d = await _post('bring_back', body);
              if (d == null) return;
              await load();
              if (!c.mounted) return;
              removed.isEmpty ? Navigator.pop(c) : again(() {});
            }

            return AlertDialog(
              title: const Text('Removed screeners'),
              content: SizedBox(
                width: 520,
                child: ListView(
                  shrinkWrap: true,
                  children: [
                    for (final f in removed)
                      ListTile(
                        contentPadding: EdgeInsets.zero,
                        title: Text(f['custom'] == true ? '${f['title']}' : '#${f['id']} ${f['title']}'),
                        subtitle: Text('${f['timeframe']} · ${f['scan'] == 'eod' ? 'end of day' : 'intraday'}${f['custom'] == true ? ' · yours, deleted' : ''}'),
                        trailing: OutlinedButton(key: Key('back-${f['id']}'), onPressed: () => back({'id': f['id']}), child: const Text('Bring back')),
                      ),
                  ],
                ),
              ),
              actions: [
                TextButton(onPressed: () => back({'all': true}), child: const Text('Bring all back')),
                FilledButton(onPressed: () => Navigator.pop(c), child: const Text('Close')),
              ],
            );
          },
        ),
      );

  @override
  Widget build(BuildContext context) {
    final q = query.toLowerCase();
    final shown = filters.where((f) {
      if (scan != 'all' && f['scan'] != scan) return false;
      if (q.isEmpty) return true;
      return '#${f['id']} ${f['title']} ${f['name']} ${(f['conditions'] as List).join(' ')}'.toLowerCase().contains(q);
    }).toList();
    final on = filters.where((f) => f['enabled'] == true).length;
    final mine = filters.where((f) => f['custom'] == true).length;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ScreenHeader(
          icon: Icons.filter_alt,
          title: 'The 28 filters',
          info: filters.isEmpty
              ? null
              : '$on of ${filters.length} switched on. The Panchasutra screeners from Chartink, as the rules this app checks'
                    '${mine > 0 ? ', and $mine of your own' : ''}. Switch a filter off to leave it out of the scans and the score, or remove it.',
          actions: [
            if (removed.isNotEmpty) ...[
              OutlinedButton.icon(onPressed: showRemoved, icon: const Icon(Icons.restore, size: 18), label: Text('Removed screeners (${removed.length})')),
              const SizedBox(width: 8),
            ],
            FilledButton.icon(onPressed: () => edit(), icon: const Icon(Icons.add, size: 18), label: const Text('Add screener')),
            const SizedBox(width: 8),
            SizedBox(
              width: 240,
              child: TextField(
                decoration: const InputDecoration(isDense: true, prefixIcon: Icon(Icons.search), hintText: 'Search filters', border: OutlineInputBorder()),
                onChanged: (v) => setState(() => query = v),
              ),
            ),
            const SizedBox(width: 8),
            SegmentedButton<String>(
              segments: const [
                ButtonSegment(value: 'all', label: Text('All')),
                ButtonSegment(value: 'intraday', label: Text('Intraday')),
                ButtonSegment(value: 'eod', label: Text('End of day')),
              ],
              selected: {scan},
              onSelectionChanged: (s) => setState(() => scan = s.first),
            ),
          ],
        ),
        if (loading) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
        Expanded(
          child: error != null
              ? Message(error!, error: true, onRetry: load)
              : filters.isEmpty && !loading
              ? Center(
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.all(24),
                    child: Column(mainAxisSize: MainAxisSize.min, children: [
                      const Text('No screeners are left: every one was removed. The scans have nothing to look for, and the Top 10 and the alerts stay empty.',
                          textAlign: TextAlign.center),
                      const SizedBox(height: 12),
                      if (removed.isNotEmpty) FilledButton(onPressed: showRemoved, child: const Text('Bring screeners back')),
                    ]),
                  ),
                )
              : shown.isEmpty && !loading
              ? const Message('No filter matches that search. Clear the box to see them all.')
              : ScrollArea(
                  builder: (_, c) => ListView.builder(
                    controller: c,
                    padding: const EdgeInsets.fromLTRB(24, 4, 24, 24),
                    itemCount: shown.length,
                    itemBuilder: (_, i) => _FilterCard(
                      shown[i],
                      record: record['${shown[i]['id']}'] as Map?,
                      onToggle: (v) => toggle(shown[i], v),
                      onEdit: shown[i]['custom'] == true ? () => edit(id: shown[i]['id'] as int) : null,
                      onDelete: () => remove(shown[i]),
                    ),
                  ),
                ),
        ),
      ],
    );
  }
}

int _every(BuildContext context) => ((AppScope.read(context).status['intraday'] as Map?)?['every'] as num? ?? 5).toInt();

const _tfMinutes = {'1m': 1, '3m': 3, '5m': 5, '10m': 10, '15m': 15, '30m': 30, '1h': 60};
const _tfLabels = {'1-minute': '1m', '3-minute': '3m', '5-minute': '5m', '10-minute': '10m', '15-minute': '15m', '30-minute': '30m', '1-hour': '1h'};

bool _slowerThanScans(BuildContext context, Map<String, dynamic> f) {
  if (f['scan'] != 'intraday') return false;
  final m = _tfMinutes[_tfLabels['${f['timeframe']}'] ?? '${f['timeframe']}'];
  return m != null && _every(context) < m;
}

/// "Run on timeframe" for a built-in intraday filter: Chartink's own (the default) or another one.
class _TimeframeChoice extends StatelessWidget {
  const _TimeframeChoice(this.f);
  final Map<String, dynamic> f;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.read(context);
    final ov = Map<String, dynamic>.from(app.settings['tf_override'] as Map? ?? const {});
    final cur = ov['${f['id']}'] as String?;
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(children: [
        const Text('Run on timeframe'),
        const SizedBox(width: 12),
        DropdownButton<String?>(
          key: Key('tf-${f['id']}'),
          value: cur,
          items: [
            const DropdownMenuItem<String?>(value: null, child: Text("Chartink's own")),
            for (final tf in _tfMinutes.keys) DropdownMenuItem<String?>(value: tf, child: Text(tf)),
          ],
          onChanged: (v) async {
            if (v == null) {
              ov.remove('${f['id']}');
            } else {
              ov['${f['id']}'] = v;
            }
            try {
              await app.engine.post('/api/ps/settings', {'tf_override': ov});
              await app.refresh();
              app.scansDone.value++;                    // the 28 Filters list reloads with the new label
            } on ApiError catch (e) {
              if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
            }
          },
        ),
      ]),
    );
  }
}

class _FilterCard extends StatelessWidget {
  const _FilterCard(this.f, {this.record, required this.onToggle, this.onEdit, required this.onDelete});
  final Map<String, dynamic> f;
  final Map? record;
  final ValueChanged<bool> onToggle;
  final VoidCallback? onEdit;
  final VoidCallback onDelete;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final problems = (f['problems'] as List?) ?? const [];
    final facts = [
      '${f['timeframe']}',
      f['scan'] == 'eod' ? 'end of day' : 'intraday',
      '${f['universe']}',
      if (f['in_score'] == false) 'not counted in the score',
      if (f['fixed'] == true) 'quirk fix on',
    ].join(' · ');
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ExpansionTile(
        shape: const Border(),
        leading: Switch(value: f['enabled'] == true, onChanged: onToggle),
        title: Wrap(
          crossAxisAlignment: WrapCrossAlignment.center,
          children: [
            Text(f['custom'] == true ? '${f['title']}  ' : '#${f['id']} ${f['title']}  ', style: t.textTheme.titleSmall),
            if (f['bias'] == 'bull' || f['bias'] == 'bear') BiasPill(f['bias']),
            if (f['custom'] == true) Pill('yours', color: Palette.accent),
            if (f['custom_tf'] == true)
              Tooltip(message: 'Runs on a timeframe of your choice, so its hits are not comparable with Chartink and it is left out of the match report.',
                  child: Pill('custom timeframe · not comparable with Chartink', color: Palette.warn)),
            if (_slowerThanScans(context, f))
              Tooltip(
                  message: 'Scans run every ${_every(context)} minutes, but this filter reads ${f['timeframe']} candles: its results change only '
                      'when such a candle closes, so a scan in between finds what the last one found.',
                  child: Icon(Icons.info_outline, size: 16, color: Palette.muted)),
          ],
        ),
        subtitle: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(facts, style: t.textTheme.bodySmall),
            _RecordLine(record),
            if (f['match'] is Map) MatchLine(Map<String, dynamic>.from(f['match'] as Map)),
            Text(f['last_hit'] != null ? 'Last hit: ${fmtWhen(f['last_hit'])}' : 'No hits yet', style: t.textTheme.bodySmall),
          ],
        ),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (f['scan'] == 'intraday' && f['custom'] != true) _TimeframeChoice(f),
          Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Wrap(
                spacing: 8,
                children: [
                  if (onEdit != null) OutlinedButton.icon(onPressed: onEdit, icon: const Icon(Icons.edit_outlined, size: 16), label: const Text('Edit')),
                  TextButton.icon(onPressed: onDelete, icon: const Icon(Icons.delete_outline, size: 16), label: Text(f['custom'] == true ? 'Delete' : 'Remove this screener')),
                ],
              ),
            ),
          Text('Conditions (all must hold)', style: t.textTheme.labelLarge),
          Conditions((f['conditions'] as List?) ?? const []),
          if ((f['note'] ?? '') != '')
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text('${f['note']}', style: t.textTheme.bodySmall),
            ),
          if (problems.isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: Text(problems.join('; '), style: TextStyle(color: t.colorScheme.error)),
            ),
          if ((f['source'] ?? '') != '')
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: TextButton.icon(
                onPressed: () => openLink('${f['source']}'),
                icon: const Icon(Icons.open_in_new, size: 16),
                label: const Text('Original screener on Chartink'),
              ),
            ),
        ],
      ),
    );
  }
}

/// The filter's real record from the signal ledger: how often its suggested plan worked, after charges.
class _RecordLine extends StatelessWidget {
  const _RecordLine(this.r);
  final Map? r;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final n = (r?['signals'] as num?) ?? 0, started = (r?['started'] as num?) ?? 0;
    final String text;
    Color? color;
    if (n == 0) {
      text = 'Record: no signals logged yet';
    } else if (started == 0) {
      text = 'Record: $n signal${n == 1 ? '' : 's'} logged, none played out yet';
    } else {
      final avg = (r!['avg_r'] as num).toDouble();
      text =
          'Record: $n signals, $started played out, ${r!['win_rate']}% won, average ${avg >= 0 ? '+' : ''}${avg.toStringAsFixed(2)}R after charges'
          '${started < 30 ? ' (too few to judge)' : ''}';
      color = started < 30 ? null : (avg > 0 ? Palette.bull : Palette.bear);
    }
    return Tooltip(
      message:
          'Every signal is logged whether or not you trade it. "Played out" means the suggested entry was reached and '
          'the plan ended at its stop, target or time limit. R is the result in units of the plan\'s risk.',
      child: Text(text, style: t.textTheme.bodySmall?.copyWith(color: color)),
    );
  }
}


/// How closely a filter's stocks match Chartink's own results for the same screener, both ways.
class MatchLine extends StatelessWidget {
  const MatchLine(this.m, {super.key});
  final Map<String, dynamic> m;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    String pct(Object? v) => v is num ? '${(v * 100).round()}%' : '–';
    final low = (m['recall'] is num && (m['recall'] as num) < 0.95) || (m['precision'] is num && (m['precision'] as num) < 0.95);
    return Tooltip(
      message: 'Recall: the share of the stocks Chartink listed that the app also lists. Precision: the share of the app\'s '
          'stocks that Chartink also lists. Over ${m['days'] ?? 0} trading days. Target: 95% or more each.'
          '${m['why'] != null ? '\n\nWhy they differ: ${m['why']}' : ''}'
          '${m['gap'] != null ? '\n\nGap check: ${m['gap']}' : ''}',
      child: Text(
        'Chartink match: recall ${pct(m['recall'])} · precision ${pct(m['precision'])}${m['why'] != null ? ' · why: hover' : ''}',
        style: t.textTheme.bodySmall?.copyWith(color: low ? Palette.warn : null),
      ),
    );
  }
}
