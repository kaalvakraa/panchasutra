// "My calls": every call the user saved, also of stocks that have left the Top 10, to edit, delete or export.
import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../presence.dart';
import '../scroll.dart';
import '../state.dart';
import '../stock_window.dart';
import '../theme.dart';
import '../trade.dart';
import '../widgets.dart';
import 'calls_export.dart';
import 'calls_table.dart';

/// Opens the list. [top] are the stocks of the Top 10 on screen, to say which calls are no longer in it.
Future<void> showMyCalls(BuildContext context, {String kind = 'combined', Set<String> top = const {}}) {
  final app = AppScope.read(context);
  return showDialog<void>(context: context, builder: (_) => AppScope(state: app, child: MyCalls(kind: kind, top: top)));
}

class MyCalls extends StatefulWidget {
  const MyCalls({super.key, this.kind = 'combined', this.top = const {}});
  final String kind;

  /// "TCS|eod" for every stock of the Top 10 list on screen.
  final Set<String> top;
  @override
  State<MyCalls> createState() => _MyCallsState();
}

class _MyCallsState extends State<MyCalls> {
  late final AppState app = AppScope.read(context);
  late final LiveQuotes live = LiveQuotes(app.engine);
  Map<String, dynamic>? data;
  String? error;

  @override
  void initState() {
    super.initState();
    live.active = true;
    AppPresence.stockWindowsOpen.addListener(_back);
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    AppPresence.stockWindowsOpen.removeListener(_back);
    live.dispose();
    super.dispose();
  }

  /// A chart was closed: its plan box may have changed a call.
  void _back() {
    if (AppPresence.stockWindowsOpen.value == 0) _load();
  }

  Future<void> _load() async {
    try {
      final d = await app.engine.get('/api/ps/calls', {'kind': 'all'});
      if (!mounted) return;
      setState(() {
        data = d;
        error = null;
      });
      live.symbols = [for (final c in d['calls'] as List? ?? const []) '${(c as Map)['symbol']}'];
    } catch (e) {
      if (mounted) setState(() => error = '$e');
    }
  }

  Future<void> _edit(List<Map<String, dynamic>> calls) async {
    await showCallsTable(context, [for (final c in calls) CallRow(symbol: '${c['symbol']}', kind: '${c['kind']}', saved: c)],
        title: calls.length == 1 ? '${calls.first['symbol']}: my levels' : 'Edit my calls', defaults: data?['defaults'] as Map?);
    await _load();
  }

  Future<void> _delete(Map<String, dynamic> c) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete your ${kindWord(c['kind']).toLowerCase()} call on ${c['symbol']}?'),
        content: Text('Its levels${'${c['note'] ?? ''}'.trim().isEmpty ? '' : ' and your note'} are removed for good. Paper trades are not touched.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Keep it')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Delete')),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await app.engine.post('/api/ps/calls/delete', {'symbol': c['symbol'], 'kind': c['kind']});
    } catch (e) {
      if (mounted) ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(content: Text('Not deleted: $e')));
    }
    await _load();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context), low = lowWindow(context);
    final calls = [for (final c in data?['calls'] as List? ?? const []) Map<String, dynamic>.from(c as Map)];
    final tot = (data?['totals'] as Map?) ?? const {};
    return Dialog(
      insetPadding: EdgeInsets.all(low ? Gap.sm : Gap.xl),
      backgroundColor: Palette.bg,
      clipBehavior: Clip.antiAlias,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 1100),
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
          Material(
            color: Palette.card,
            child: Padding(
              padding: EdgeInsets.fromLTRB(Gap.lg, low ? 2 : Gap.sm, Gap.sm, low ? 2 : Gap.sm),
              child: Row(children: [
                Expanded(child: Text('My calls', style: t.textTheme.titleMedium)),
                if (calls.length > 1 && calls.length <= 100) TextButton.icon(onPressed: () => _edit(calls), icon: const Icon(Icons.edit_outlined, size: 17), label: const Text('Edit all')),
                TextButton.icon(
                    onPressed: calls.any((c) => c['complete'] == true) ? () => showCallsExport(context) : null,
                    icon: const Icon(Icons.picture_as_pdf_outlined, size: 17),
                    label: const Text('Export all calls to PDF')),
                IconButton(tooltip: 'Close', onPressed: () => Navigator.pop(context), icon: const Icon(Icons.close)),
              ]),
            ),
          ),
          Expanded(
            child: error != null
                ? Message(error!, error: true, onRetry: _load)
                : data == null
                    ? const Center(child: SizedBox(width: 260, child: LinearProgressIndicator()))
                    : calls.isEmpty
                        ? const Message('No calls yet. Use "Enter my levels" above the Top 10, or the plan box under a stock\'s chart.')
                        : ListenableBuilder(
                            listenable: live,
                            builder: (_, _) => ScrollArea(
                              builder: (_, sc) => ListView.builder(
                                controller: sc,
                                padding: const EdgeInsets.all(Gap.md),
                                itemCount: calls.length,
                                itemBuilder: (_, i) => _card(t, calls[i]),
                              ),
                            ),
                          ),
          ),
          if ((tot['calls'] as num? ?? 0) > 0)
            Material(
              color: Palette.card,
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.sm),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('All ${tot['calls']} complete calls together: ${fmtInr(tot['risk_rupees'], digits: 0)} at risk · ${fmtInr(tot['capital_needed'], digits: 0)} needed', style: t.textTheme.bodySmall),
                  for (final w in (tot['warnings'] as List?) ?? const []) Text('$w', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn, fontWeight: FontWeight.w600)),
                ]),
              ),
            ),
        ]),
      ),
    );
  }

  Widget _card(ThemeData t, Map<String, dynamic> c) {
    final sym = '${c['symbol']}', q = live.quotes[sym], full = c['complete'] == true, key = '$sym|${c['kind']}';
    final shown = widget.kind == 'combined' || widget.kind == c['kind'];
    return Card(
      key: Key('mine-$key'),
      margin: const EdgeInsets.only(bottom: Gap.sm),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(Gap.md, Gap.sm, Gap.sm, Gap.sm),
        child: Row(children: [
          Expanded(
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Wrap(spacing: Gap.sm, runSpacing: 2, crossAxisAlignment: WrapCrossAlignment.center, children: [
                StockLink(sym, tf: c['kind'] == 'intraday' ? '15m' : '1d', sub: 'My call', style: t.textTheme.titleSmall),
                Pill(kindWord(c['kind'])),
                if (q != null) ...[TickingPrice(q['ltp'] as num?, prefix: '₹', style: t.textTheme.bodySmall), SourceDot.of(q, label: true)],
                if (!full) Pill('not complete', color: Palette.warn),
                if (shown && widget.top.isNotEmpty && !widget.top.contains(key)) const Pill('not in the Top 10 now'),
              ]),
              const SizedBox(height: 4),
              Text(callLine(c), style: t.textTheme.bodyMedium?.copyWith(fontFeatures: tabular)),
              Text(
                  full
                      ? [
                          if (c['qty_used'] is num) '${c['qty_used']} shares, ${fmtInr(c['risk_rupees'], digits: 0)} at risk' else '${c['qty_note'] ?? ''}',
                          '${c['trail_words']}',
                          'saved ${fmtWhen(c['updated'])}',
                        ].where((s) => s.isNotEmpty).join(' · ')
                      : '${c['problem']} It is left out of the PDF.',
                  style: t.textTheme.bodySmall?.copyWith(color: full ? null : Palette.warn)),
              for (final w in (c['warnings'] as List?) ?? const []) Text('$w', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
            ]),
          ),
          IconButton(tooltip: 'Edit $sym', onPressed: () => _edit([c]), icon: const Icon(Icons.edit_outlined, size: 18)),
          IconButton(tooltip: 'Delete $sym', onPressed: () => _delete(c), icon: const Icon(Icons.delete_outline, size: 18)),
        ]),
      ),
    );
  }
}
