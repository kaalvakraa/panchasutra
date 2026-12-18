// The 28 filters: each Chartink screener as the rules the app checks, with a switch to leave it out.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../state.dart';
import '../widgets.dart';

class FiltersScreen extends StatefulWidget {
  const FiltersScreen({super.key});
  @override
  State<FiltersScreen> createState() => _FiltersScreenState();
}

class _FiltersScreenState extends State<FiltersScreen> {
  List<Map<String, dynamic>> filters = const [];
  String? error;
  String query = '';
  String scan = 'all';
  bool loading = true;
  late final AppState app = AppScope.read(context);

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
  }

  Future<void> load() async {
    setState(() => loading = true);
    try {
      final d = await app.engine.get('/api/ps/filters');
      if (mounted) {
        setState(() {
          filters = [for (final f in (d['filters'] as List)) Map<String, dynamic>.from(f as Map)];
          error = null;
        });
      }
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    } finally {
      if (mounted) setState(() => loading = false);
    }
  }

  Future<void> toggle(Map<String, dynamic> f, bool on) async {
    setState(() => f['enabled'] = on);
    final off = [for (final x in filters) if (x['enabled'] != true) x['id']];
    try {
      await app.engine.post('/api/ps/settings', {'disabled': off});
      await app.refresh();
    } on ApiError catch (e) {
      setState(() => f['enabled'] = !on);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final q = query.toLowerCase();
    final shown = filters.where((f) {
      if (scan != 'all' && f['scan'] != scan) return false;
      if (q.isEmpty) return true;
      return '#${f['id']} ${f['title']} ${f['name']} ${(f['conditions'] as List).join(' ')}'.toLowerCase().contains(q);
    }).toList();
    final on = filters.where((f) => f['enabled'] == true).length;
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      ScreenHeader(
        icon: Icons.filter_alt,
        title: 'The 28 filters',
        info: filters.isEmpty
            ? null
            : '$on of ${filters.length} switched on. The Panchasutra screeners from Chartink, as the rules this app checks. '
                'Switch a filter off to leave it out of the scans and the score.',
        actions: [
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
            : ScrollArea(
                builder: (_, c) => ListView.builder(
                  controller: c,
                  padding: const EdgeInsets.fromLTRB(24, 4, 24, 24),
                  itemCount: shown.length,
                  itemBuilder: (_, i) => _FilterCard(shown[i], onToggle: (v) => toggle(shown[i], v)),
                ),
              ),
      ),
    ]);
  }
}

class _FilterCard extends StatelessWidget {
  const _FilterCard(this.f, {required this.onToggle});
  final Map<String, dynamic> f;
  final ValueChanged<bool> onToggle;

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
        title: Wrap(crossAxisAlignment: WrapCrossAlignment.center, children: [
          Text('#${f['id']} ${f['title']}  ', style: t.textTheme.titleSmall),
          BiasPill(f['bias']),
        ]),
        subtitle: Text(facts, style: t.textTheme.bodySmall),
        childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        expandedCrossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text('Conditions (all must hold)', style: t.textTheme.labelLarge),
          Conditions((f['conditions'] as List?) ?? const []),
          if ((f['note'] ?? '') != '') Padding(padding: const EdgeInsets.only(top: 8), child: Text('${f['note']}', style: t.textTheme.bodySmall)),
          if (problems.isNotEmpty)
            Padding(padding: const EdgeInsets.only(top: 8), child: Text(problems.join('; '), style: TextStyle(color: t.colorScheme.error))),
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
