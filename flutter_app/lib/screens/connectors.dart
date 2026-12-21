// Connectors: data servers (MCP) the app can use, added by name and address. NSE's two servers are suggested.
// Testing a connector lists what it offers; the end-of-day scan takes its daily prices from NSE when one fits.
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../widgets.dart';

class ConnectorsScreen extends StatefulWidget {
  const ConnectorsScreen({super.key});
  @override
  State<ConnectorsScreen> createState() => _ConnectorsScreenState();
}

class _ConnectorsScreenState extends State<ConnectorsScreen> {
  late final AppState app = AppScope.read(context);
  Map<String, dynamic> data = const {};
  final name = TextEditingController();
  final url = TextEditingController();
  String? msg, err;
  final Set<String> testing = {};
  bool loaded = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
  }

  @override
  void dispose() {
    name.dispose();
    url.dispose();
    super.dispose();
  }

  List<Map<String, dynamic>> _list(Object? v) => [for (final x in (v as List? ?? const [])) Map<String, dynamic>.from(x as Map)];

  Future<void> load() async {
    try {
      final d = await app.engine.get('/api/ps/connectors');
      if (mounted) setState(() => (data = d, loaded = true, err = null));
    } on ApiError catch (e) {
      if (mounted) setState(() => (err = e.message, loaded = true));
    }
  }

  Future<void> _post(String path, Map<String, dynamic> body, {String? done}) async {
    setState(() => (msg = null, err = null));
    try {
      final r = await app.engine.post(path, body);
      if (r.containsKey('connectors')) data = {...data, ...r};
      msg = done;
    } on ApiError catch (e) {
      err = e.message;
    }
    await load();
  }

  Future<void> add(String n, String u) async {
    await _post('/api/ps/connectors/add', {'name': n.trim(), 'url': u.trim()}, done: 'Added ${n.trim()}. Testing it now.');
    if (err == null) {
      name.clear();
      url.clear();
      await test(n.trim());
    }
  }

  Future<void> test(String n) async {
    setState(() => testing.add(n));
    try {
      await app.engine.post('/api/ps/connectors/test', {'name': n});
    } on ApiError catch (e) {
      err = e.message;
    }
    testing.remove(n);
    await load();
  }

  Future<void> remove(String n) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text('Remove $n?'),
        content: const Text('The app stops using this server. You can add it again later.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Remove')),
        ],
      ),
    );
    if (ok == true) await _post('/api/ps/connectors/remove', {'name': n}, done: 'Removed $n.');
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final conns = _list(data['connectors']);
    final suggested = _list(data['suggested']);
    final src = data['eod_source'] as Map?;
    final nse = (data['nse'] as Map?) ?? const {};
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      const ScreenHeader(icon: Icons.hub, title: 'Connectors', info: 'Data servers (MCP) the app can use. Add one by name and address, then test it to see what it offers.'),
      Expanded(
        child: ScrollArea(builder: (_, sc) => ListView(controller: sc, padding: const EdgeInsets.fromLTRB(24, 4, 24, 24), children: [
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Where prices come from', style: t.textTheme.titleMedium),
                const SizedBox(height: 6),
                Text(src == null
                    ? 'End of day: Yahoo daily bars (the default). An NSE connector is used only if you pick one of its tools with "Use for daily prices".'
                    : 'End of day: NSE, through ${src['connector']} (tool ${src['tool']}). Yahoo fills in any stock NSE misses.'),
                const SizedBox(height: 4),
                Tooltip(
                  message: "The NSE connector's tool names and answer format were guessed: it has not run against NSE's real server.",
                  child: Pill('NSE connector: experimental · untested', color: Palette.warn),
                ),
                const Text('5-minute intraday candles: your broker when connected, otherwise Yahoo.'),
                if (nse['error'] != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('${nse['error']}', style: TextStyle(color: t.colorScheme.error))),
                const SizedBox(height: 6),
                Text('NSE says its data is for information and learning, not for real-time trading or commercial products.', style: t.textTheme.bodySmall),
              ]),
            ),
          ),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(16),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('Add a connector', style: t.textTheme.titleMedium),
                const SizedBox(height: 8),
                if (isPhone(context)) ...[
                  // a phone: one field to a line
                  TextField(controller: name, decoration: const InputDecoration(labelText: 'Name', hintText: 'nse-bhavcopy')),
                  const SizedBox(height: 8),
                  TextField(controller: url, decoration: const InputDecoration(labelText: 'Address', hintText: 'https://…/mcp')),
                  const SizedBox(height: 8),
                  Align(alignment: Alignment.centerRight, child: FilledButton(onPressed: () => add(name.text, url.text), child: const Text('Add'))),
                ] else
                  Row(children: [
                    SizedBox(width: 200, child: TextField(controller: name, decoration: const InputDecoration(labelText: 'Name', hintText: 'nse-bhavcopy'))),
                    const SizedBox(width: 12),
                    Expanded(child: TextField(controller: url, decoration: const InputDecoration(labelText: 'Address', hintText: 'https://…/mcp'))),
                    const SizedBox(width: 12),
                    FilledButton(onPressed: () => add(name.text, url.text), child: const Text('Add')),
                  ]),
                if (suggested.isNotEmpty) ...[
                  const SizedBox(height: 14),
                  Text('Suggested', style: t.textTheme.labelLarge),
                  for (final s in suggested)
                    ListTile(
                      contentPadding: EdgeInsets.zero,
                      title: Text('${s['name']}'),
                      subtitle: Text('${s['url']}\n${s['about']}'),
                      isThreeLine: true,
                      trailing: OutlinedButton(onPressed: () => add('${s['name']}', '${s['url']}'), child: Text('Add ${s['name']}')),
                    ),
                ],
                if (msg != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(msg!)),
                if (err != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(err!, style: TextStyle(color: t.colorScheme.error))),
              ]),
            ),
          ),
          if (loaded && conns.isEmpty)
            const Padding(padding: EdgeInsets.all(16), child: Text('No connectors yet.')),
          for (final c in conns)
            _ConnectorCard(
              c: c,
              testing: testing.contains(c['name']),
              eodTool: data['eod_tool'] as Map?,
              onTest: () => test('${c['name']}'),
              onRemove: () => remove('${c['name']}'),
              onEnable: (v) => _post('/api/ps/connectors/enable', {'name': c['name'], 'enabled': v}),
              onUseForEod: (tool) => _post('/api/ps/connectors/eod-tool', tool == null ? {} : {'connector': c['name'], 'tool': tool},
                  done: tool == null ? 'The daily-price tool is picked automatically again.' : 'Daily prices will come from $tool.'),
            ),
        ])),
      ),
    ]);
  }
}

class _ConnectorCard extends StatelessWidget {
  const _ConnectorCard(
      {required this.c, required this.testing, required this.eodTool, required this.onTest, required this.onRemove, required this.onEnable, required this.onUseForEod});
  final Map<String, dynamic> c;
  final bool testing;
  final Map? eodTool;
  final VoidCallback onTest, onRemove;
  final ValueChanged<bool> onEnable;
  final ValueChanged<String?> onUseForEod;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final test = c['test'] as Map?;
    final ok = test?['ok'] == true;
    final tools = [for (final x in (test?['tools'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    final server = (test?['server'] as Map?) ?? const {};
    final chosen = eodTool != null && eodTool!['connector'] == c['name'] ? '${eodTool!['tool']}' : null;
    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 12, 16, 8),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${c['name']}', style: t.textTheme.titleMedium),
                SelectableText('${c['url']}', style: t.textTheme.bodySmall),
              ]),
            ),
            Tooltip(message: 'Use this connector', child: Switch(value: c['enabled'] != false, onChanged: onEnable)),
            const SizedBox(width: 8),
            testing
                ? const Padding(padding: EdgeInsets.all(8), child: SizedBox(width: 20, height: 20, child: CircularProgressIndicator(strokeWidth: 2)))
                : OutlinedButton(onPressed: onTest, child: const Text('Test')),
            const SizedBox(width: 8),
            TextButton(onPressed: onRemove, child: const Text('Remove')),
          ]),
          const SizedBox(height: 6),
          if (test == null)
            const Text('Not tested yet.')
          else if (!ok)
            Text('Test failed: ${test['error']}', style: TextStyle(color: t.colorScheme.error))
          else ...[
            Row(children: [
              Pill('connected', color: bullColor),
              Text('${server['name'] ?? 'server'} · ${tools.length} tools'),
              const Spacer(),
              TextButton.icon(
                onPressed: () => Clipboard.setData(ClipboardData(text: const JsonEncoder.withIndent(' ').convert(tools))),
                icon: const Icon(Icons.copy, size: 16),
                label: const Text('Copy tool list'),
              ),
            ]),
            if (chosen != null)
              Row(children: [
                Text('Daily prices come from $chosen.'),
                TextButton(onPressed: () => onUseForEod(null), child: const Text('Pick automatically')),
              ]),
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              title: const Text('What it offers'),
              children: [for (final tool in tools) _ToolRow(connector: '${c['name']}', tool: tool, chosen: chosen == tool['name'], onUseForEod: onUseForEod)],
            ),
          ],
        ]),
      ),
    );
  }
}

class _ToolRow extends StatelessWidget {
  const _ToolRow({required this.connector, required this.tool, required this.chosen, required this.onUseForEod});
  final String connector;
  final Map<String, dynamic> tool;
  final bool chosen;
  final ValueChanged<String?> onUseForEod;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final inputs = [for (final x in (tool['inputs'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text('${tool['name']}', style: const TextStyle(fontWeight: FontWeight.w600)),
            if ('${tool['description'] ?? ''}'.isNotEmpty) Text('${tool['description']}', style: t.textTheme.bodySmall),
            if (inputs.isNotEmpty)
              Text('Inputs: ${inputs.map((i) => '${i['name']}${i['required'] == true ? '*' : ''}').join(', ')}', style: t.textTheme.bodySmall),
          ]),
        ),
        TextButton(onPressed: () => showDialog<void>(context: context, builder: (_) => _TryDialog(engine: AppScope.read(context).engine, connector: connector, tool: tool)), child: const Text('Try')),
        if (!chosen) TextButton(onPressed: () => onUseForEod('${tool['name']}'), child: const Text('Use for daily prices')),
      ]),
    );
  }
}

/// Call one tool with inputs the person types, and show the answer.
class _TryDialog extends StatefulWidget {
  const _TryDialog({required this.engine, required this.connector, required this.tool});
  final Engine engine;
  final String connector;
  final Map<String, dynamic> tool;
  @override
  State<_TryDialog> createState() => _TryDialogState();
}

class _TryDialogState extends State<_TryDialog> {
  late final Map<String, TextEditingController> fields = {
    for (final i in (widget.tool['inputs'] as List? ?? const [])) '${(i as Map)['name']}': TextEditingController(),
  };
  String? out;
  bool busy = false;

  @override
  void dispose() {
    for (final c in fields.values) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> run() async {
    setState(() => (busy = true, out = null));
    final args = <String, dynamic>{};
    for (final e in fields.entries) {
      final v = e.value.text.trim();
      if (v.isEmpty) continue;
      args[e.key] = num.tryParse(v) ?? (v == 'true' ? true : (v == 'false' ? false : v));
    }
    try {
      final r = await widget.engine.post('/api/ps/connectors/call', {'name': widget.connector, 'tool': widget.tool['name'], 'arguments': args});
      out = r['ok'] == true ? '${r['text']}'.isNotEmpty ? '${r['text']}' : const JsonEncoder.withIndent(' ').convert(r['data']) : 'Error: ${r['error'] ?? r['text']}';
    } on ApiError catch (e) {
      out = 'Error: ${e.message}';
    }
    if (mounted) setState(() => busy = false);
  }

  @override
  Widget build(BuildContext context) {
    final inputs = [for (final x in (widget.tool['inputs'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    return AlertDialog(
      title: Text('Try ${widget.tool['name']}'),
      content: SizedBox(
        width: 640,
        child: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
            for (final i in inputs)
              TextField(
                controller: fields['${i['name']}'],
                decoration: InputDecoration(labelText: '${i['name']}${i['required'] == true ? ' (needed)' : ''}', helperText: '${i['description'] ?? ''}'.isEmpty ? null : '${i['description']}'),
              ),
            const SizedBox(height: 12),
            if (busy) const LinearProgressIndicator(),
            if (out != null) SelectableText(out!, style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
          ]),
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Close')),
        FilledButton(onPressed: busy ? null : run, child: const Text('Run')),
      ],
    );
  }
}
