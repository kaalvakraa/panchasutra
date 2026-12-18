// Health: what self-healing has noticed and done today, the state of each price source and the stocks whose
// prices are in doubt. Refreshes every 15 seconds.
import 'dart:async';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../widgets.dart';

class HealthScreen extends StatefulWidget {
  const HealthScreen({super.key});
  @override
  State<HealthScreen> createState() => _HealthScreenState();
}

class _HealthScreenState extends State<HealthScreen> {
  Map<String, dynamic>? data;
  String? error;
  Timer? timer;
  late final AppState app = AppScope.read(context);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
    timer = Timer.periodic(const Duration(seconds: 15), (_) => load());
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> load() async {
    try {
      final d = await app.engine.get('/api/ps/health');
      if (!mounted) return;
      setState(() {
        data = d;
        error = null;
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  Future<void> setOpt(String key, bool v) async {
    setState(() => data?[key == 'heal' ? 'on' : 'hold'] = v);
    try {
      await app.engine.post('/api/ps/settings', {key: v});
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
    await load();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final d = data;
    if (d == null) {
      return error != null
          ? Message(error!, error: true, onRetry: load)
          : const Center(child: CircularProgressIndicator());
    }
    final events = [for (final e in (d['events'] as List? ?? const [])) Map<String, dynamic>.from(e as Map)];
    final suspect = [for (final e in (d['suspect'] as List? ?? const [])) Map<String, dynamic>.from(e as Map)];
    final sources = Map<String, dynamic>.from(d['sources'] as Map? ?? const {});
    final on = d['on'] == true;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        ScreenHeader(
          title: 'Health',
          icon: Icons.health_and_safety,
          info: on
              ? 'Self-healing is on: bad prices are dropped, gaps filled from Yahoo, a silent broker stream restarted, and '
                    'signals on doubtful prices ${d['hold'] == true ? 'held back' : 'marked'}. ${events.length} events today.'
              : 'Self-healing is off: prices are used as they arrive.',
          actions: [IconButton(tooltip: 'Refresh', onPressed: load, icon: const Icon(Icons.refresh))],
        ),
        Expanded(
          // a CustomScrollView builds the day's events only as they scroll into view (there can be hundreds)
          child: ScrollArea(builder: (_, sc) => CustomScrollView(
            controller: sc,
            slivers: [
              SliverPadding(
                padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.xs, Gap.xl, 0),
                sliver: SliverList.list(
                  children: [
                    Card(
                      child: Column(
                        children: [
                          SwitchListTile(
                            title: const Text('Self-healing'),
                            subtitle: const Text(
                              'Check and repair prices, switch sources when one fails, retrain the model when the market drifts',
                            ),
                            value: on,
                            onChanged: (v) => setOpt('heal', v),
                          ),
                          const Divider(indent: Gap.lg, endIndent: Gap.lg),
                          SwitchListTile(
                            title: const Text('Hold back signals on doubtful prices'),
                            subtitle: const Text(
                              'Off: such signals are shown with a "suspect prices" mark. On: they are left out of the scan.',
                            ),
                            value: d['hold'] == true,
                            onChanged: on ? (v) => setOpt('heal_hold', v) : null,
                          ),
                        ],
                      ),
                    ),
                    const SectionLabel('Price sources'),
                    Wrap(
                      children: [
                        for (final e in sources.entries) _SourceChip(e.key, Map<String, dynamic>.from(e.value as Map)),
                      ],
                    ),
                    if (suspect.isNotEmpty) ...[
                      SectionLabel('Stocks with prices in doubt (${suspect.length})'),
                      Card(
                        child: Column(children: [
                          for (final s in suspect)
                            ListTile(
                              dense: true,
                              leading: const Icon(Icons.report_problem_outlined, color: Palette.warn),
                              title: Text('${s['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                              subtitle: Text('${s['why']} (${s['kind'] == 'eod' ? 'end of day' : 'intraday'})'),
                            ),
                        ]),
                      ),
                    ],
                    const SectionLabel('What self-healing did today'),
                    if (events.isEmpty)
                      Padding(
                        padding: const EdgeInsets.all(Gap.md),
                        child: Text('Nothing yet: every price so far looked right.', style: t.textTheme.bodySmall),
                      ),
                  ],
                ),
              ),
              SliverPadding(
                padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.xl),
                sliver: SliverList.builder(itemCount: events.length, itemBuilder: (_, i) => _EventRow(events[i])),
              ),
            ],
          )),
        ),
      ],
    );
  }
}

class _SourceChip extends StatelessWidget {
  const _SourceChip(this.name, this.s);
  final String name;
  final Map<String, dynamic> s;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final state = '${s['state']}';
    final label = {'broker': 'Broker', 'yahoo': 'Yahoo', 'nse': 'NSE'}[name] ?? name;
    final words =
        {
          'ok': 'working',
          'down': 'down',
          'recovering': 'coming back',
          'off': 'not in use',
          'unknown': 'not checked yet',
        }[state] ??
        state;
    final color = state == 'ok'
        ? Palette.bull
        : (state == 'down' ? cs.error : (state == 'recovering' ? Palette.warn : cs.onSurfaceVariant));
    return Tooltip(
      message: '${s['why'] ?? ''}',
      child: Pill('$label: $words', color: color),
    );
  }
}

class _EventRow extends StatelessWidget {
  const _EventRow(this.e);
  final Map<String, dynamic> e;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final level = '${e['level']}';
    final icon = level == 'info'
        ? Icons.check_circle_outline
        : (level == 'guard' ? Icons.shield_outlined : Icons.build_circle_outlined);
    final color = level == 'info' ? Palette.bull : (level == 'guard' ? Palette.warn : Palette.accent);
    return ListTile(
      dense: true,
      shape: const Border(bottom: BorderSide(color: Palette.border)),
      leading: Icon(icon, color: color),
      title: Text(e['symbol'] != null ? '${e['symbol']}: ${e['what']}' : '${e['what']}'),
      subtitle: Text('${e['done']}'),
      trailing: Text('${e['time']}', style: t.textTheme.bodySmall),
    );
  }
}
