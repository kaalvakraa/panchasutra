// The intraday and end-of-day scans: what each filter found, with Run now and the earlier scans.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../widgets.dart';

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

  String get title => widget.kind == 'eod' ? 'End-of-day scan' : 'Intraday scan (every 5 minutes)';
  String get about => widget.kind == 'eod'
      ? 'Daily filters, after the close'
      : '15-minute and 1-hour filters, every 5 minutes from 09:20 to 15:30';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      app.scansDone.addListener(_latest);
      load();
    });
  }

  @override
  void dispose() {
    app.scansDone.removeListener(_latest);
    super.dispose();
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

  @override
  Widget build(BuildContext context) {
    final s = data?['scan'] as Map?;
    final groups = (data?['filters'] as List?) ?? const [];
    final history = (data?['history'] as List?) ?? const [];
    final info = s == null
        ? about
        : '$about · as of ${fmtWhen(s['as_of'])} · ${s['n_symbols']} stocks checked · ${s['n_hits']} hits${(s['source'] ?? '') != '' ? ' · ${s['source']}' : ''}';
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(title: title, info: info, actions: [
        if (history.length > 1)
          Padding(
            padding: const EdgeInsets.only(right: 8),
            child: DropdownButton<int>(
              value: scanId ?? (s?['id'] as int?),
              hint: const Text('Earlier scans'),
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
        _RunButton(kind: widget.kind, onRun: runNow),
      ]),
      if (loading) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
      Expanded(
        child: error != null
            ? Message(error!, error: true, onRetry: load)
            : data == null
                ? const SizedBox.shrink()
                : s == null
                    ? Message('No ${widget.kind == 'eod' ? 'end-of-day' : 'intraday'} scan yet. Press Run now to start one.')
                    : ListView.builder(
                        padding: const EdgeInsets.fromLTRB(16, 4, 16, 24),
                        itemCount: groups.length,
                        itemBuilder: (_, i) => _FilterGroup(Map<String, dynamic>.from(groups[i] as Map)),
                      ),
      ),
    ]);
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

class _FilterGroup extends StatelessWidget {
  const _FilterGroup(this.f);
  final Map<String, dynamic> f;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final hits = (f['hits'] as List?) ?? const [];
    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: ExpansionTile(
        initiallyExpanded: hits.isNotEmpty && hits.length <= 8,
        shape: const Border(),
        title: Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
          Text('#${f['id']} ${f['title']}  ', style: t.textTheme.titleSmall),
          BiasPill(f['bias']),
          Text('${f['timeframe'] ?? ''}${f['enabled'] == false ? ' · turned off' : ''}', style: t.textTheme.bodySmall),
        ]),
        trailing: CircleAvatar(
          radius: 14,
          backgroundColor: hits.isEmpty ? t.colorScheme.surfaceContainerHighest : t.colorScheme.primaryContainer,
          child: Text('${hits.length}', style: const TextStyle(fontSize: 12)),
        ),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        children: [
          if (hits.isEmpty)
            Align(alignment: Alignment.centerLeft, child: Text('No stock matched.', style: t.textTheme.bodySmall))
          else
            for (final h in hits) _HitRow(Map<String, dynamic>.from(h as Map), rankBy: f['rank_by'] as String?),
        ],
      ),
    );
  }
}

class _HitRow extends StatelessWidget {
  const _HitRow(this.h, {this.rankBy});
  final Map<String, dynamic> h;
  final String? rankBy;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final conds = (h['conditions'] as List?) ?? const [];
    return Theme(
      data: t.copyWith(dividerColor: Colors.transparent),
      child: ExpansionTile(
        tilePadding: EdgeInsets.zero,
        dense: true,
        title: Row(children: [
          SizedBox(
            width: 220,
            child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
              Text('${h['symbol']}  ', style: const TextStyle(fontWeight: FontWeight.w600)),
              SourcePill('${h['symbol']}'),
              if (h['is_new'] == true) const Pill('new', color: liveColor),
              if (h['suspect'] != null)
                Tooltip(message: 'Prices in doubt: ${h['suspect']}', child: Pill('suspect prices', color: t.colorScheme.error)),
            ]),
          ),
          SizedBox(width: 110, child: Text(fmtNum(h['close']), textAlign: TextAlign.right)),
          SizedBox(
              width: 150,
              child: Text('${rankBy ?? 'rank'} ${fmtNum(h['rank_value'])}', textAlign: TextAlign.right, style: t.textTheme.bodySmall)),
          const Spacer(),
          Text('${conds.length} conditions', style: t.textTheme.bodySmall),
        ]),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (h['suspect'] != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text('Self-healing marked this signal: ${h['suspect']}.', style: TextStyle(color: t.colorScheme.error, fontSize: 12)),
            ),
          Conditions(conds),
        ],
      ),
    );
  }
}
