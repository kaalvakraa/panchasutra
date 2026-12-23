// Health: what self-healing has noticed and done today, the state of each price source and the stocks whose
// prices are in doubt. Refreshes every 15 seconds.
import 'dart:async';
import 'dart:io';

import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../presence.dart';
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
  Map<String, dynamic> live = const {};
  String? error;
  Timer? timer;
  String logQuery = '';
  String logLevel = 'all';
  late final AppState app = AppScope.read(context);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
    timer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (_front && AppPresence.shown) load();               // nothing while the section or the window is hidden
    });
  }

  bool _front = true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final f = TickerMode.valuesOf(context).enabled;
    if (f && !_front) WidgetsBinding.instance.addPostFrameCallback((_) => load());
    _front = f;
  }

  @override
  void dispose() {
    timer?.cancel();
    super.dispose();
  }

  Future<void> load() async {
    try {
      final d = await app.engine.get('/api/ps/health');
      Map<String, dynamic> lv = const {};
      try {
        lv = await app.engine.get('/api/ps/live');
      } catch (_) {}
      if (!mounted) return;
      setState(() {
        data = d;
        live = lv;
        error = null;
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  /// The day's self-healing log as a CSV file in the data folder's exports.
  Future<void> _export(List<Map<String, dynamic>> events) async {
    String cell(Object? v) {
      final x = '${v ?? ''}';
      return x.contains(RegExp(r'[",\n]')) || x.startsWith(RegExp(r'[=+\-@]')) ? '"${x.replaceAll('"', '""')}"' : x;
    }
    try {
      final sep = Platform.pathSeparator;
      final dir = Directory('${Engine.dataDir().path}${sep}ps${sep}exports');
      await dir.create(recursive: true);
      final now = DateTime.now();
      final f = File('${dir.path}${sep}self_healing_${now.year}${now.month.toString().padLeft(2, '0')}${now.day.toString().padLeft(2, '0')}.csv');
      final lines = ['time,level,symbol,what,done', for (final e in events) [e['time'], e['level'], e['symbol'], e['what'], e['done']].map(cell).join(',')];
      await f.writeAsString('${lines.join('\n')}\n');
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Saved the log to ${f.path}'), duration: const Duration(seconds: 8)));
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('Could not save the log: $e')));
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
    final allEvents = [for (final e in (d['events'] as List? ?? const [])) Map<String, dynamic>.from(e as Map)];
    final lq = logQuery.trim().toLowerCase();
    final events = [
      for (final e in allEvents)
        if ((logLevel == 'all' || '${e['level']}' == logLevel) &&
            (lq.isEmpty || '${e['symbol'] ?? ''} ${e['what']} ${e['done']}'.toLowerCase().contains(lq)))
          e,
    ];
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
                    'signals on doubtful prices ${d['hold'] == true ? 'held back' : 'marked'}. ${allEvents.length} events today.'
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
                    if ((d['holidays'] as Map?)?['warn'] == true || (d['email'] as Map?)?['on'] == true)
                      Card(
                        child: Column(children: [
                          if ((d['holidays'] as Map?)?['warn'] == true)
                            ListTile(
                              dense: true,
                              leading: Icon(Icons.event_busy, color: Palette.warn, size: 20),
                              title: Text('${(d['holidays'] as Map)['text']}', key: const Key('holiday-reminder')),
                            ),
                          if ((d['email'] as Map?)?['on'] == true) const _EmailToday(),
                        ]),
                      ),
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
                    const SectionLabel('Live data'),
                    LiveDataCard(live),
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
                              leading: Icon(Icons.report_problem_outlined, color: Palette.warn),
                              title: Text('${s['symbol']}', style: const TextStyle(fontWeight: FontWeight.w600)),
                              subtitle: Text('${s['why']} (${s['kind'] == 'eod' ? 'end of day' : 'intraday'})'),
                            ),
                        ]),
                      ),
                    ],
                    const SectionLabel('Data checks'),
                    _DataChecks(d),
                    const SectionLabel('What self-healing did today'),
                    if (allEvents.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(bottom: Gap.sm),
                        child: Wrap(spacing: Gap.sm, runSpacing: Gap.sm, crossAxisAlignment: WrapCrossAlignment.center, children: [
                          SizedBox(
                            width: 240,
                            child: TextField(
                              decoration: const InputDecoration(prefixIcon: Icon(Icons.search, size: 18), hintText: 'Search the log'),
                              onChanged: (v) => setState(() => logQuery = v),
                            ),
                          ),
                          SegmentedButton<String>(
                            showSelectedIcon: false,
                            segments: const [
                              ButtonSegment(value: 'all', label: Text('All')),
                              ButtonSegment(value: 'repair', label: Text('Repairs')),
                              ButtonSegment(value: 'guard', label: Text('Held back')),
                              ButtonSegment(value: 'info', label: Text('Info')),
                            ],
                            selected: {logLevel},
                            onSelectionChanged: (v) => setState(() => logLevel = v.first),
                          ),
                          OutlinedButton.icon(
                            onPressed: () => _export(allEvents),
                            icon: const Icon(Icons.download, size: 16),
                            label: const Text('Export CSV'),
                          ),
                          Text('${events.length} of ${allEvents.length}', style: t.textTheme.bodySmall),
                        ]),
                      ),
                    if (events.isEmpty)
                      Padding(
                        padding: const EdgeInsets.all(Gap.md),
                        child: Text(allEvents.isEmpty ? 'Nothing yet: every price so far looked right.' : 'No event matches this search.',
                            style: t.textTheme.bodySmall),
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
          'unknown': 'checked in market hours',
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
      shape: Border(bottom: BorderSide(color: Palette.border)),
      leading: Icon(icon, color: color),
      title: Text(e['symbol'] != null ? '${e['symbol']}: ${e['what']}' : '${e['what']}'),
      subtitle: Text('${e['done']}'),
      trailing: Text('${e['time']}', style: t.textTheme.bodySmall),
    );
  }
}


/// The intraday signal check, renamed or missing symbols and recent splits and bonuses, as Health reports them.
class _DataChecks extends StatelessWidget {
  const _DataChecks(this.d);
  final Map d;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final v = (d['verify'] as Map?) ?? const {};
    final sym = (d['symbols'] as Map?) ?? const {};
    final unmapped = [for (final x in (sym['unmapped'] as List?) ?? const []) x as Map];
    final renamed = [for (final x in (sym['renamed'] as List?) ?? const []) x as Map];
    final adj = [for (final x in (d['adjustments'] as List?) ?? const []) x as Map];
    Widget line(IconData icon, Color c, String title, String sub) => ListTile(
          dense: true,
          leading: Icon(icon, color: c, size: 20),
          title: Text(title),
          subtitle: sub.isEmpty ? null : Text(sub, style: t.textTheme.bodySmall),
        );
    final dropped = (v['dropped'] as num?) ?? 0, sampled = (v['sampled'] as num?) ?? 0;
    return Card(
      child: Column(children: [
        line(
          Icons.fact_check_outlined,
          dropped > 0 ? Palette.warn : Palette.bull,
          "Intraday signals checked against the broker's own candles: ${v['checked'] ?? 0}",
          [
            '${v['kept'] ?? 0} held',
            if (dropped > 0) '$dropped dropped because they did not hold',
            if (sampled > 0) '$sampled shown as sampled (not checked)',
            if ('${v['error'] ?? ''}'.isNotEmpty) 'last problem: ${v['error']}',
          ].join(', '),
        ),
        line(
          Icons.badge_outlined,
          unmapped.isEmpty ? Palette.bull : Palette.warn,
          unmapped.isEmpty
              ? 'Every stock on the scan list is on NSE\'s instrument list${sym['total'] != null ? ' (${sym['total']})' : ''}'
              : '${unmapped.length} stock${unmapped.length == 1 ? '' : 's'} on the scan list not on NSE\'s instrument list',
          [
            if (unmapped.isNotEmpty)
              unmapped.take(10).map((x) => x['now'] != null ? '${x['symbol']} (now ${x['now']})' : '${x['symbol']}').join(', '),
            if (renamed.isNotEmpty) 'Renamed: ${renamed.reversed.take(5).map((r) => '${r['old']} to ${r['new']}').join(', ')}',
            if (sym['checked'] is num)
              'Last checked ${fmtWhen(DateTime.fromMillisecondsSinceEpoch(((sym['checked'] as num) * 1000).round()).toIso8601String())}',
          ].join('. '),
        ),
        line(
          Icons.call_split,
          adj.isEmpty ? Palette.text2 : Palette.live,
          adj.isEmpty ? 'No splits or bonuses in the last 30 days' : 'Splits and bonuses in the last 30 days: ${adj.length}',
          adj.isEmpty
              ? 'Past prices are adjusted when a stock splits or issues a bonus, so filters do not see a false crash.'
              : adj.take(8).map((a) => '${a['symbol']} on ${a['ex_date']} (prices before it ×${a['factor']})').join(', '),
        ),
      ]),
    );
  }
}


/// Stream coverage, each broker's request budget, the tick-to-screen delay and the push channel.
class LiveDataCard extends StatelessWidget {
  const LiveDataCard(this.d, {super.key});
  final Map<String, dynamic> d;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final lat = Map<String, dynamic>.from(((d['health'] as Map?)?['latency'] as Map?) ?? const {});
    final push = Map<String, dynamic>.from(d['push'] as Map? ?? const {});
    final budgets = [for (final b in (d['budgets'] as List? ?? const [])) Map<String, dynamic>.from(b as Map)];
    final conns = [for (final c in (((d['health'] as Map?)?['connections'] as List?) ?? const [])) Map<String, dynamic>.from(c as Map)];
    String sec(Object? v) => v is num ? '${v.toStringAsFixed(2)} s' : '–';
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(Gap.md),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('${d['text'] ?? 'No broker connected'}', style: t.textTheme.titleSmall),
          if (d['short_line'] != null) ...[const SizedBox(height: 4), Text('${d['short_line']}', style: t.textTheme.bodySmall)],
          const SizedBox(height: Gap.sm),
          Wrap(spacing: Gap.md, runSpacing: 4, children: [
            Text('Streamed ${d['streamed'] ?? 0} of ${d['universe'] ?? 0}', style: t.textTheme.bodySmall),
            Text('Polled ${d['polled'] ?? 0}${d['poll_every'] != null ? ' (every ${d['poll_every']} s)' : ''}', style: t.textTheme.bodySmall),
            Text('On two brokers ${d['doubled'] ?? 0}', style: t.textTheme.bodySmall),
            Tooltip(
              message: 'From a tick reaching the engine to its price drawn on screen. Target: p95 at most 1 s.',
              child: Text('Delay p50 ${sec(lat['p50'])} · p95 ${sec(lat['p95'])}', style: t.textTheme.bodySmall),
            ),
            Tooltip(
              message: 'push: the engine sends prices as they change. polling: the push channel dropped, so the app asks every second.',
              child: Text('Updates: ${push['mode'] ?? 'none'}', style: t.textTheme.bodySmall),
            ),
          ]),
          for (final c in conns)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text(
                '${c['id']}: ${c['healthy'] == true ? 'healthy' : (c['connected'] == true ? 'quiet' : 'not connected')} · '
                '${c['subscribed'] ?? 0} subscribed · ${c['reconnects'] ?? 0} reconnects',
                style: t.textTheme.bodySmall,
              ),
            ),
          for (final s in (d['second'] as List? ?? const []))
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('${(s as Map)['text']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
            ),
          for (final b in budgets) ...[const SizedBox(height: Gap.sm), BudgetMeter(b)],
        ]),
      ),
    );
  }
}

/// One broker's REST budget: used of the limit per second, minute and day, and the projected day.
class BudgetMeter extends StatelessWidget {
  const BudgetMeter(this.b, {super.key});
  final Map<String, dynamic> b;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    List<num> w(String k) => [for (final x in (b[k] as List? ?? const [0, 1])) x as num];
    final day = w('day');
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Text(
        '${b['broker']}${b['plan'] != null ? ' (${b['plan']})' : ''} requests: ${w('second')[0]}/${w('second')[1]} a second · '
        '${w('minute')[0]}/${w('minute')[1]} a minute · ${day[0]}/${day[1]} today, about ${b['projected_day'] ?? day[0]} by the close'
        '${b['slowed'] == true ? ' · slowed after a 429' : ''}${b['frozen'] == true ? ' · only the paper close runs today' : ''}',
        style: t.textTheme.bodySmall,
      ),
      const SizedBox(height: 3),
      PercentBar(dense: true, fraction: day[1] > 0 ? (day[0] / day[1]).clamp(0, 1).toDouble() : 0, label: 'today'),
    ]);
  }
}

/// "Today's summary: sent by your PC at 16:31 / by the cloud at 18:47 / not yet" (asks the relay once).
class _EmailToday extends StatefulWidget {
  const _EmailToday();
  @override
  State<_EmailToday> createState() => _EmailTodayState();
}

class _EmailTodayState extends State<_EmailToday> {
  String text = "Today's summary: asking the relay…";

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      try {
        final d = await AppScope.read(context).engine.get('/api/ps/email');
        if (mounted) setState(() => text = '${(d['today'] as Map?)?['text'] ?? text}');
      } catch (_) {}
    });
  }

  @override
  Widget build(BuildContext context) => ListTile(dense: true, leading: Icon(Icons.mail_outline, color: Palette.accent, size: 20), title: Text(text));
}
