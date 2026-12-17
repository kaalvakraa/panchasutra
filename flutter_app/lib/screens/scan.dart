// The intraday and end-of-day scans: what each filter found, with Run now and the earlier scans.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../theme.dart';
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

  // what the list shows: which filters are folded, which stocks are opened, and the search
  final Set<int> folded = {};
  final Set<String> opened = {};
  bool hideEmpty = false;
  String query = '';

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = data?['scan'] as Map?;
    final groups = [for (final g in (data?['filters'] as List?) ?? const []) Map<String, dynamic>.from(g as Map)];
    final history = (data?['history'] as List?) ?? const [];
    final info = s == null
        ? about
        : '$about · as of ${fmtWhen(s['as_of'])}${(s['source'] ?? '') != '' ? ' · ${s['source']}' : ''}';
    final q = query.trim().toUpperCase();
    // One flat list of rows (filter headings and stocks), built only as they scroll into view.
    final rows = <_Row>[];
    var withHits = 0, fresh = 0;
    for (final g in groups) {
      final hits = [
        for (final h in (g['hits'] as List?) ?? const [])
          if (q.isEmpty || '${(h as Map)['symbol']}'.contains(q)) Map<String, dynamic>.from(h as Map)
      ];
      if (((g['hits'] as List?) ?? const []).isNotEmpty) withHits++;
      fresh += hits.where((h) => h['is_new'] == true).length;
      if ((hideEmpty || q.isNotEmpty) && hits.isEmpty) continue;
      final id = g['id'] as int? ?? 0;
      rows.add(_Row(group: g, count: hits.length));
      if (!folded.contains(id)) {
        for (final h in hits) {
          rows.add(_Row(group: g, hit: h));
        }
        if (hits.isEmpty) rows.add(_Row(group: g, empty: true));
      }
    }
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(title: title, info: info, icon: widget.kind == 'eod' ? Icons.nights_stay : Icons.bolt, actions: [
        if (history.length > 1)
          DropdownButtonHideUnderline(
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
              decoration: BoxDecoration(color: Palette.card2, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.sm)),
              child: DropdownButton<int>(
                value: scanId ?? (s?['id'] as int?),
                hint: const Text('Earlier scans'),
                isDense: true,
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
      ]),
      if (s != null)
        Padding(
          padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.md),
          // one flowing row: the figures, then search and the filter switch; on a narrow window they wrap
          child: Wrap(spacing: Gap.sm, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Stat('Stocks checked', '${s['n_symbols'] ?? 0}'),
            Stat('Hits', '${s['n_hits'] ?? 0}', color: Palette.accent),
            Stat('Filters with hits', '$withHits of ${groups.length}'),
            Stat('New this scan', '$fresh', color: fresh > 0 ? Palette.live : null),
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
          ]),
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
                        padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.sm, Gap.xl, 0),
                        child: DecoratedBox(
                          decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
                          child: ClipRRect(
                            borderRadius: BorderRadius.circular(Radii.md),
                            child: Column(children: [
                              const _ColumnLabels(),
                              Expanded(
                                child: rows.isEmpty
                                    ? Message(q.isEmpty ? 'No stock matched.' : 'No stock called "$query" in this scan.')
                                    : Scrollbar(
                                        child: ListView.builder(
                                          padding: const EdgeInsets.only(bottom: Gap.xl),
                                          itemCount: rows.length,
                                          itemBuilder: (_, i) => _buildRow(t, rows[i]),
                                        ),
                                      ),
                              ),
                            ]),
                          ),
                        ),
                      ),
      ),
    ]);
  }

  Widget _buildRow(ThemeData t, _Row r) {
    final g = r.group;
    final id = g['id'] as int? ?? 0;
    if (r.hit == null && !r.empty) {
      return _GroupHeading(
        g,
        count: r.count,
        folded: folded.contains(id),
        onTap: () => setState(() => folded.contains(id) ? folded.remove(id) : folded.add(id)),
      );
    }
    if (r.empty) {
      return Padding(
        padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg, Gap.md),
        child: Text('No stock matched.', style: t.textTheme.bodySmall),
      );
    }
    final key = '$id/${r.hit!['symbol']}';
    return _HitRow(
      r.hit!,
      rankBy: g['rank_by'] as String?,
      open: opened.contains(key),
      onTap: () => setState(() => opened.contains(key) ? opened.remove(key) : opened.add(key)),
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

const _wStock = 260.0, _wPrice = 120.0, _wRank = 150.0;

class _ColumnLabels extends StatelessWidget {
  const _ColumnLabels();

  @override
  Widget build(BuildContext context) {
    final st = Theme.of(context).textTheme.labelSmall;
    return Container(
      color: Palette.card2,
      padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg + 28, Gap.sm),
      child: Row(children: [
        SizedBox(width: _wStock, child: Text('STOCK', style: st)),
        SizedBox(width: _wPrice, child: Text('PRICE', textAlign: TextAlign.right, style: st)),
        SizedBox(width: _wRank, child: Text('RANKED BY', textAlign: TextAlign.right, style: st)),
        const Spacer(),
        Text('CONDITIONS', style: st),
      ]),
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
          decoration: const BoxDecoration(border: Border(top: BorderSide(color: Palette.border))),
          padding: const EdgeInsets.fromLTRB(Gap.lg, Gap.sm + 2, Gap.lg, Gap.sm + 2),
          child: Row(children: [
            AnimatedRotation(
              turns: folded ? -0.25 : 0,
              duration: const Duration(milliseconds: 150),
              child: const Icon(Icons.expand_more, size: 18, color: Palette.text2),
            ),
            const SizedBox(width: Gap.sm),
            Expanded(
              child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: Gap.sm, children: [
                Text('#${f['id']} ${f['title']}', style: t.textTheme.titleSmall),
                BiasPill(f['bias']),
                Text('${f['timeframe'] ?? ''}${f['enabled'] == false ? ' · turned off' : ''}', style: t.textTheme.bodySmall),
              ]),
            ),
            Container(
              constraints: const BoxConstraints(minWidth: 28),
              padding: const EdgeInsets.symmetric(horizontal: Gap.sm, vertical: 2),
              decoration: BoxDecoration(
                color: count == 0 ? Palette.card2 : Palette.tint(Palette.accent, 0.22),
                borderRadius: BorderRadius.circular(Radii.pill),
              ),
              child: Text('$count',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: count == 0 ? Palette.muted : Palette.text, fontFeatures: tabular)),
            ),
          ]),
        ),
      ),
    );
  }
}

class _HitRow extends StatelessWidget {
  const _HitRow(this.h, {this.rankBy, required this.open, required this.onTap});
  final Map<String, dynamic> h;
  final String? rankBy;
  final bool open;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final conds = (h['conditions'] as List?) ?? const [];
    const figs = TextStyle(fontFeatures: tabular);
    return InkWell(
      onTap: onTap,
      hoverColor: Palette.card2,
      child: Container(
        decoration: BoxDecoration(
          color: open ? Palette.card2 : null,
          border: const Border(top: BorderSide(color: Color(0xFF1A2236))),
        ),
        padding: const EdgeInsets.fromLTRB(Gap.xl + Gap.sm, Gap.sm, Gap.lg, Gap.sm),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            SizedBox(
              width: _wStock,
              child: Wrap(crossAxisAlignment: WrapCrossAlignment.center, spacing: 2, children: [
                Padding(
                  padding: const EdgeInsets.only(right: Gap.sm),
                  child: Text('${h['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                ),
                SourcePill('${h['symbol']}'),
                if (h['is_new'] == true) const Pill('new', color: liveColor),
                if (h['suspect'] != null)
                  Tooltip(message: 'Prices in doubt: ${h['suspect']}', child: const Pill('suspect prices', color: Palette.bear)),
              ]),
            ),
            SizedBox(width: _wPrice, child: Text(fmtNum(h['close']), textAlign: TextAlign.right, style: figs)),
            SizedBox(
                width: _wRank,
                child: Text('${rankBy ?? 'rank'} ${fmtNum(h['rank_value'])}', textAlign: TextAlign.right, style: t.textTheme.bodySmall?.merge(figs))),
            const Spacer(),
            Text(conds.length == 1 ? '1 condition' : '${conds.length} conditions', style: t.textTheme.bodySmall),
            const SizedBox(width: Gap.xs),
            Icon(open ? Icons.expand_less : Icons.expand_more, size: 18, color: Palette.text2),
          ]),
          if (open) ...[
            if (h['suspect'] != null)
              Padding(
                padding: const EdgeInsets.only(top: Gap.sm),
                child: Text('Self-healing marked this signal: ${h['suspect']}.', style: const TextStyle(color: Palette.bear, fontSize: 12)),
              ),
            Padding(padding: const EdgeInsets.only(top: Gap.xs, bottom: Gap.xs), child: Conditions(conds)),
          ],
        ]),
      ),
    );
  }
}
