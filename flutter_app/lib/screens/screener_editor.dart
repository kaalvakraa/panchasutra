// Build your own screener, the Chartink way: rows of "timeframe, indicator with its own settings, comparison, a number
// or another indicator", or a Chartink scan clause pasted and read into the same rows. "Try it now" runs it on the
// latest prices before you save it, and every stock it finds opens its chart.
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../state.dart';
import '../stock_window.dart';
import '../theme.dart';
import '../widgets.dart';

/// Opens the editor. [id] edits one of your screeners; null makes a new one. Returns true when it was saved.
Future<bool?> openScreenerEditor(BuildContext context, {int? id}) {
  final app = AppScope.read(context); // dialogs sit above the app's scope, so it is handed over
  return showDialog<bool>(context: context, builder: (_) => ScreenerEditor(app: app, id: id), barrierDismissible: false);
}

class Operand {
  Operand({this.tf = 'd', this.offset = 0, this.kind = 'close', this.source, List<num>? nums}) : nums = nums ?? [];
  String tf;
  int offset;
  String kind;
  String? source;
  List<num> nums;

  Operand copy() => Operand(tf: tf, offset: offset, kind: kind, source: source, nums: [...nums]);

  factory Operand.fromView(Map v) => Operand(
    tf: '${v['tf']}',
    offset: (v['offset'] as num?)?.toInt() ?? 0,
    kind: '${v['kind']}',
    source: v['source'] as String?,
    nums: [for (final n in (v['numbers'] as List?) ?? const []) n as num],
  );
}

class CondRow {
  CondRow({Operand? left, this.op = '>', this.rightIsNumber = true, this.number = 0, Operand? right, this.mult, this.any = false, this.expr})
    : left = left ?? Operand(),
      right = right ?? Operand();
  Operand left, right;
  String op;
  bool rightIsNumber;
  double number;
  double? mult;
  bool any;

  /// A condition the rows cannot hold, kept as written in Chartink's words.
  final String? expr;
}

class ScreenerEditor extends StatefulWidget {
  const ScreenerEditor({super.key, required this.app, this.id});
  final AppState app;
  final int? id;
  @override
  State<ScreenerEditor> createState() => _ScreenerEditorState();
}

class _ScreenerEditorState extends State<ScreenerEditor> {
  AppState get app => widget.app;
  Map<String, dynamic>? cat;
  final name = TextEditingController();
  final paste = TextEditingController();
  String bias = 'bull', universe = 'fno_stocks';
  bool inScore = false, busy = false, pasteMode = false;
  String? chartink, error, info;
  final rows = <CondRow>[];
  Map<String, dynamic>? result;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  @override
  void dispose() {
    name.dispose();
    paste.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    try {
      final c = await app.engine.get('/api/ps/screeners/catalog');
      Map<String, dynamic>? mine;
      if (widget.id != null) {
        final l = await app.engine.get('/api/ps/screeners');
        mine = [for (final s in (l['screeners'] as List)) Map<String, dynamic>.from(s as Map)].firstWhere((s) => s['id'] == widget.id);
      }
      if (!mounted) return;
      setState(() {
        cat = c;
        if (mine != null) {
          _fromView(mine);
        } else {
          rows.add(
            CondRow(
              left: Operand(kind: 'rsi', nums: [14]),
              op: 'crosses_above',
              number: 60,
            ),
          );
        }
      });
    } catch (e) {
      if (mounted) setState(() => error = e.toString());
    }
  }

  void _fromView(Map<String, dynamic> v) {
    name.text = '${v['title'] ?? ''}';
    bias = '${v['bias'] ?? 'neutral'}' == 'neutral' ? 'neutral' : '${v['bias']}';
    universe = '${v['universe'] ?? 'fno_stocks'}';
    inScore = v['in_score'] == true;
    chartink = v['chartink'] as String?;
    rows.clear();
    for (final r in (v['rows'] as List? ?? const [])) {
      final m = Map<String, dynamic>.from(r as Map);
      final raw = m['raw'] as Map;
      if (raw['expr'] != null) {
        rows.add(CondRow(expr: '${raw['expr']}', any: m['any'] == true));
        continue;
      }
      if (m['left'] == null) continue;
      final ref = raw['ref'];
      rows.add(
        CondRow(
          left: Operand.fromView(m['left'] as Map),
          op: '${m['op']}',
          rightIsNumber: m['right'] == null,
          number: ref is num ? ref.toDouble() : 0,
          right: m['right'] is Map ? Operand.fromView(m['right'] as Map) : Operand(),
          mult: (m['mult'] as num?)?.toDouble(),
          any: m['any'] == true,
        ),
      );
    }
  }

  List<Map<String, dynamic>> get indicators => [for (final i in (cat?['indicators'] as List? ?? const [])) Map<String, dynamic>.from(i as Map)];
  List<Map<String, dynamic>> get plain => [for (final i in (cat?['plain'] as List? ?? const [])) Map<String, dynamic>.from(i as Map)];
  Map<String, dynamic>? indicator(String kind) => indicators.where((i) => i['key'] == kind).firstOrNull;

  /// The engine's name for an operand: "d.sma_close_50[-1]" (see ps/indicators.param_name).
  String ref(Operand o) {
    final ind = indicator(o.kind);
    var field = o.kind;
    if (ind != null) {
      final parts = <String>[o.kind];
      var k = 0;
      for (final p in (ind['params'] as List)) {
        final pm = p as Map;
        if (pm['type'] == 'source') {
          parts.add(o.source ?? '${pm['default']}');
        } else {
          final v = k < o.nums.length ? o.nums[k] : pm['default'] as num;
          parts.add(v == v.roundToDouble() ? '${v.toInt()}' : '$v'.replaceAll('.', 'p'));
          k++;
        }
      }
      field = parts.join('_');
    }
    return '${o.tf}.$field${o.offset != 0 ? '[${o.offset}]' : ''}';
  }

  static String _plain(num v) => v == v.roundToDouble() ? '${v.toInt()}' : '$v';       // Supertrend(10, 2.5), not (10, 3)

  String label(Operand o) {
    final tf = (cat?['timeframes'] as List? ?? const []).cast<Map>().where((t) => t['key'] == o.tf).firstOrNull?['label'] ?? o.tf;
    final ind = indicator(o.kind);
    String what;
    if (ind == null) {
      what = '${plain.where((p) => p['key'] == o.kind).firstOrNull?['label'] ?? o.kind}'.toLowerCase();
    } else {
      final ps = (ind['params'] as List).cast<Map>();
      var k = 0;
      final args = [
        for (final p in ps)
          if (p['type'] == 'source') o.source ?? '${p['default']}' else _plain((k < o.nums.length ? o.nums[k++] : p['default']) as num),
      ];
      what = '${ind['label']}${args.isEmpty ? '' : '(${args.join(', ')})'}';
    }
    final ago = o.offset == 0 ? '' : ', ${-o.offset} candle${o.offset == -1 ? '' : 's'} ago';
    return '$tf $what$ago';
  }

  String rowText(CondRow r) {
    final op = (cat?['ops'] as List? ?? const []).cast<Map>().where((o) => o['key'] == r.op).firstOrNull?['label'] ?? r.op;
    final rhs = r.rightIsNumber ? fmtNum(r.number, r.number == r.number.roundToDouble() ? 0 : 2) : label(r.right);
    final m = r.mult != null && r.mult != 1 && !r.rightIsNumber ? '${fmtNum(r.mult!, 2)} x ' : '';
    return '${r.any ? 'one of: ' : ''}${label(r.left)} $op $m$rhs';
  }

  Map<String, dynamic> definition() {
    Map<String, dynamic> cond(CondRow r) => r.expr != null ? {'expr': r.expr} : {
      'field': ref(r.left),
      'op': r.op,
      'ref': r.rightIsNumber ? r.number : ref(r.right),
      if (!r.rightIsNumber && r.mult != null && r.mult != 1) 'mult': r.mult,
    };
    return {
      if (widget.id != null) 'id': widget.id,
      'title': name.text.trim(),
      'bias': bias,
      'universe': universe,
      'in_score': inScore,
      'all': [
        for (final r in rows)
          if (!r.any) cond(r),
      ],
      'any': [
        for (final r in rows)
          if (r.any) cond(r),
      ],
      'chartink': ?chartink,
    };
  }

  Future<void> readChartink() async {
    setState(() => (busy = true, error = null, info = null));
    try {
      final r = await app.engine.post('/api/ps/screeners/parse', {'text': paste.text, 'title': name.text.trim().isEmpty ? null : name.text.trim()});
      if (r['ok'] != true) {
        setState(() => error = '${r['error']}');
        return;
      }
      final keepName = name.text.trim();
      final v = Map<String, dynamic>.from(r['view'] as Map);
      setState(() {
        _fromView(v);
        if (keepName.isNotEmpty) name.text = keepName;
        chartink = paste.text;
        pasteMode = false;
        info = 'Read ${rows.length} condition${rows.length == 1 ? '' : 's'} from the Chartink scan. Check them below, then try it or save it.';
      });
    } on ApiError catch (e) {
      setState(() => error = e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  /// A pasted clause that has not been read yet is read first: "Try it" and "Save" are about what you see. True to go on.
  Future<bool> _readFirst() async {
    if (!pasteMode || (paste.text == chartink && paste.text.trim().isNotEmpty)) return true;
    if (paste.text.trim().isEmpty) {
      setState(() => error = 'Paste a Chartink clause first, or choose "Build with rows".');
      return false;
    }
    await readChartink();
    return mounted && error == null && !pasteMode;
  }

  Future<void> tryIt() async {
    if (!await _readFirst()) return;
    setState(() => (busy = true, error = null, result = null));
    try {
      final r = await app.engine.post('/api/ps/screeners/test', {'definition': definition()..['title'] = name.text.trim().isEmpty ? 'Test' : name.text.trim()});
      setState(() => r['ok'] == true ? result = r : error = '${r['error']}');
    } on ApiError catch (e) {
      setState(() => error = e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> save() async {
    if (!await _readFirst()) return;
    setState(() => (busy = true, error = null));
    try {
      final r = await app.engine.post('/api/ps/screeners/save', {'definition': definition()});
      if (r['ok'] != true) {
        setState(() => error = '${r['error']}');
        return;
      }
      if (mounted) Navigator.of(context).pop(true);
    } on ApiError catch (e) {
      setState(() => error = e.message);
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final c = cat;
    return Dialog(
      insetPadding: const EdgeInsets.all(Gap.xl),
      child: SizedBox(
        width: 1040,
        child: c == null
            ? SizedBox(
                height: 240,
                child: error != null ? Message(error!, error: true, onRetry: _load) : const Center(child: CircularProgressIndicator()),
              )
            : Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Padding(
                    padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.lg, Gap.md, Gap.sm),
                    child: Row(
                      children: [
                        Text(widget.id == null ? 'Add a screener' : 'Edit your screener', style: t.textTheme.titleLarge),
                        const Spacer(),
                        IconButton(tooltip: 'Close without saving', onPressed: () => Navigator.of(context).pop(false), icon: const Icon(Icons.close)),
                      ],
                    ),
                  ),
                  if (busy) const LinearProgressIndicator(minHeight: 2) else const SizedBox(height: 2),
                  Flexible(
                    child: SingleChildScrollView(
                      padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.md, Gap.xl, Gap.md),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Wrap(
                            spacing: Gap.md,
                            runSpacing: Gap.md,
                            crossAxisAlignment: WrapCrossAlignment.center,
                            children: [
                              SizedBox(
                                width: 320,
                                child: TextField(
                                  controller: name,
                                  decoration: const InputDecoration(labelText: 'Name of the screener', border: OutlineInputBorder(), isDense: true),
                                ),
                              ),
                              SegmentedButton<String>(
                                segments: const [
                                  ButtonSegment(value: 'bull', label: Text('Bullish')),
                                  ButtonSegment(value: 'bear', label: Text('Bearish')),
                                  ButtonSegment(value: 'neutral', label: Text('Neither')),
                                ],
                                selected: {bias},
                                onSelectionChanged: (s) => setState(() => bias = s.first),
                              ),
                              DropdownButton<String>(
                                value: universe,
                                items: [
                                  for (final u in (c['universes'] as List).cast<Map>()) DropdownMenuItem(value: '${u['key']}', child: Text('${u['label']}')),
                                ],
                                onChanged: (v) => setState(() => universe = v ?? universe),
                              ),
                              Row(
                                mainAxisSize: MainAxisSize.min,
                                children: [
                                  Switch(value: inScore, onChanged: (v) => setState(() => inScore = v)),
                                  const Text('Count it in the Top 10 score'),
                                ],
                              ),
                            ],
                          ),
                          const SizedBox(height: Gap.lg),
                          SegmentedButton<bool>(
                            segments: const [
                              ButtonSegment(value: false, label: Text('Build with rows'), icon: Icon(Icons.tune, size: 16)),
                              ButtonSegment(value: true, label: Text('Paste from Chartink'), icon: Icon(Icons.content_paste, size: 16)),
                            ],
                            selected: {pasteMode},
                            onSelectionChanged: (s) => setState(() => pasteMode = s.first),
                          ),
                          const SizedBox(height: Gap.md),
                          if (pasteMode) ..._pastePart(t) else ..._rowsPart(t),
                          if (info != null)
                            Padding(
                              padding: const EdgeInsets.only(top: Gap.md),
                              child: Text(info!, style: TextStyle(color: Palette.bull)),
                            ),
                          if (error != null)
                            Padding(
                              padding: const EdgeInsets.only(top: Gap.md),
                              child: Text(error!, style: TextStyle(color: t.colorScheme.error)),
                            ),
                          if (result != null) _Result(result!, title: name.text.trim()),
                        ],
                      ),
                    ),
                  ),
                  const Divider(height: 1),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(Gap.xl, Gap.md, Gap.xl, Gap.md),
                    child: Row(
                      children: [
                        Expanded(
                          child: Text(
                            'A screener with a 5, 15 or 30-minute or 1-hour condition runs in every intraday scan; '
                            'one with only daily, weekly or monthly conditions runs after the close.',
                            style: t.textTheme.bodySmall,
                          ),
                        ),
                        const SizedBox(width: Gap.md),
                        OutlinedButton.icon(
                          onPressed: busy || rows.isEmpty ? null : tryIt,
                          icon: const Icon(Icons.play_arrow, size: 18),
                          label: const Text('Try it now'),
                        ),
                        const SizedBox(width: Gap.sm),
                        FilledButton.icon(
                          onPressed: busy || rows.isEmpty ? null : save,
                          icon: const Icon(Icons.save_outlined, size: 18),
                          label: const Text('Save screener'),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
      ),
    );
  }

  List<Widget> _pastePart(ThemeData t) => [
    Text('Paste a Chartink scan clause (or conditions written like it). Simple ones become rows you can change; the rest are kept as written.', style: t.textTheme.bodySmall),
    const SizedBox(height: Gap.sm),
    TextField(
      controller: paste,
      minLines: 4,
      maxLines: 10,
      style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
      decoration: const InputDecoration(
        border: OutlineInputBorder(),
        hintText: '( {cash} ( latest close > latest sma( latest close , 200 ) and latest rsi( 14 ) crossed above 60 ) )',
      ),
    ),
    const SizedBox(height: Gap.sm),
    FilledButton.tonalIcon(onPressed: busy ? null : readChartink, icon: const Icon(Icons.auto_fix_high, size: 18), label: const Text('Read it')),
  ];

  List<Widget> _rowsPart(ThemeData t) => [
    Text('Conditions (all must hold; rows marked "one of" need only one of them to hold)', style: t.textTheme.labelLarge),
    const SizedBox(height: Gap.sm),
    for (var i = 0; i < rows.length; i++)
      _RowEditor(
        key: ObjectKey(rows[i]),
        row: rows[i],
        editor: this,
        onChanged: () => setState(() => result = null),
        onRemove: () => setState(() => (rows.removeAt(i), result = null)),
      ),
    const SizedBox(height: Gap.sm),
    TextButton.icon(
      onPressed: rows.length >= ((cat?['limits'] as Map?)?['conditions'] as num? ?? 25)
          ? null
          : () => setState(
              () => rows.add(
                CondRow(
                  left: Operand(kind: 'close'),
                  op: '>',
                  rightIsNumber: false,
                  right: Operand(kind: 'ema', source: 'close', nums: [20]),
                ),
              ),
            ),
      icon: const Icon(Icons.add),
      label: const Text('Add a condition'),
    ),
  ];
}

class _RowEditor extends StatelessWidget {
  const _RowEditor({super.key, required this.row, required this.editor, required this.onChanged, required this.onRemove});
  final CondRow row;
  final _ScreenerEditorState editor;
  final VoidCallback onChanged, onRemove;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final ops = (editor.cat!['ops'] as List).cast<Map>();
    if (row.expr != null) {
      return Card(
        margin: const EdgeInsets.only(bottom: Gap.sm),
        child: Padding(
          padding: const EdgeInsets.all(Gap.md),
          child: Row(children: [
            Expanded(child: SelectableText('${row.any ? 'one of: ' : ''}${row.expr}', style: const TextStyle(fontFamily: 'monospace', fontSize: 13))),
            IconButton(tooltip: 'Remove this condition', onPressed: onRemove, icon: const Icon(Icons.delete_outline)),
          ]),
        ),
      );
    }
    return Card(
      margin: const EdgeInsets.only(bottom: Gap.sm),
      child: Padding(
        padding: const EdgeInsets.all(Gap.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Wrap(
              spacing: Gap.sm,
              runSpacing: Gap.sm,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                _OperandEditor(row.left, editor: editor, onChanged: onChanged),
                DropdownButton<String>(
                  value: row.op,
                  items: [for (final o in ops) DropdownMenuItem(value: '${o['key']}', child: Text('${o['label']}'))],
                  onChanged: (v) {
                    row.op = v ?? row.op;
                    onChanged();
                  },
                ),
                SegmentedButton<bool>(
                  showSelectedIcon: false,
                  segments: const [
                    ButtonSegment(value: true, label: Text('number')),
                    ButtonSegment(value: false, label: Text('indicator')),
                  ],
                  selected: {row.rightIsNumber},
                  onSelectionChanged: (s) {
                    row.rightIsNumber = s.first;
                    onChanged();
                  },
                ),
                if (row.rightIsNumber)
                  _NumField(
                    row.number,
                    width: 110,
                    onChanged: (v) {
                      row.number = v;
                      onChanged();
                    },
                  )
                else ...[
                  _NumField(
                    row.mult ?? 1,
                    width: 70,
                    label: 'times',
                    onChanged: (v) {
                      row.mult = v == 1 ? null : v;
                      onChanged();
                    },
                  ),
                  _OperandEditor(row.right, editor: editor, onChanged: onChanged),
                ],
                FilterChip(
                  label: const Text('one of'),
                  tooltip: 'At least one of the rows marked "one of" must hold (Chartink\'s "or")',
                  selected: row.any,
                  onSelected: (v) {
                    row.any = v;
                    onChanged();
                  },
                ),
                IconButton(tooltip: 'Remove this condition', onPressed: onRemove, icon: const Icon(Icons.delete_outline)),
              ],
            ),
            const SizedBox(height: Gap.xs),
            Text(editor.rowText(row), style: t.textTheme.bodySmall?.copyWith(color: Palette.accent)),
          ],
        ),
      ),
    );
  }
}

class _OperandEditor extends StatelessWidget {
  const _OperandEditor(this.o, {required this.editor, required this.onChanged});
  final Operand o;
  final _ScreenerEditorState editor;
  final VoidCallback onChanged;

  @override
  Widget build(BuildContext context) {
    final c = editor.cat!;
    final ind = editor.indicator(o.kind);
    final params = ind == null ? const <Map>[] : (ind['params'] as List).cast<Map>();
    var k = 0;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: Gap.sm, vertical: 2),
      decoration: BoxDecoration(
        border: Border.all(color: Palette.border),
        borderRadius: BorderRadius.circular(Radii.sm),
      ),
      child: Wrap(
        spacing: Gap.xs,
        crossAxisAlignment: WrapCrossAlignment.center,
        children: [
          DropdownButton<String>(
            value: o.tf,
            underline: const SizedBox(),
            items: [for (final tf in (c['timeframes'] as List).cast<Map>()) DropdownMenuItem(value: '${tf['key']}', child: Text('${tf['label']}'))],
            onChanged: (v) {
              o.tf = v ?? o.tf;
              onChanged();
            },
          ),
          DropdownButton<int>(
            value: o.offset,
            underline: const SizedBox(),
            items: [for (var n = 0; n >= -10; n--) DropdownMenuItem(value: n, child: Text(n == 0 ? 'latest' : '${-n} ago'))],
            onChanged: (v) {
              o.offset = v ?? 0;
              onChanged();
            },
          ),
          DropdownButton<String>(
            value: o.kind,
            underline: const SizedBox(),
            items: [
              for (final p in editor.plain) DropdownMenuItem(value: '${p['key']}', child: Text('${p['label']}')),
              for (final i in editor.indicators) DropdownMenuItem(value: '${i['key']}', child: Text('${i['label']}')),
            ],
            onChanged: (v) {
              if (v == null || v == o.kind) return;
              o.kind = v;
              final ni = editor.indicator(v);
              o.source = null;
              o.nums = [
                for (final p in ni == null ? const <Map>[] : (ni['params'] as List).cast<Map>())
                  if (p['type'] != 'source') p['default'] as num,
              ];
              onChanged();
            },
          ),
          for (final p in params)
            if (p['type'] == 'source')
              DropdownButton<String>(
                value: o.source ?? '${p['default']}',
                underline: const SizedBox(),
                items: [for (final s in (p['options'] as List)) DropdownMenuItem(value: '$s', child: Text('$s'))],
                onChanged: (v) {
                  o.source = v;
                  onChanged();
                },
              )
            else
              Builder(
                builder: (_) {
                  final i = k++;
                  while (o.nums.length <= i) {
                    o.nums.add(p['default'] as num);
                  }
                  return Tooltip(
                    message: '${p['name']}',
                    child: _NumField(
                      key: ValueKey('${o.kind}/${p['name']}'),          // another indicator: its own numbers, not the last one's
                      o.nums[i].toDouble(),
                      width: 64,
                      label: '${p['name']}',
                      integer: p['type'] == 'int',
                      onChanged: (v) {
                        final lo = (p['min'] as num).toDouble(), hi = (p['max'] as num).toDouble();
                        o.nums[i] = p['type'] == 'int' ? v.round().clamp(lo.toInt(), hi.toInt()) : v.clamp(lo, hi);
                        onChanged();
                      },
                    ),
                  );
                },
              ),
        ],
      ),
    );
  }
}

class _NumField extends StatefulWidget {
  const _NumField(this.value, {super.key, required this.onChanged, this.width = 90, this.label, this.integer = false});
  final double value;
  final double width;
  final String? label;
  final bool integer;
  final ValueChanged<double> onChanged;
  @override
  State<_NumField> createState() => _NumFieldState();
}

class _NumFieldState extends State<_NumField> {
  late final c = TextEditingController(text: _fmt(widget.value));

  String _fmt(double v) => v == v.roundToDouble() ? v.toInt().toString() : v.toString();

  @override
  void dispose() {
    c.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => SizedBox(
    width: widget.width,
    child: TextField(
      controller: c,
      keyboardType: const TextInputType.numberWithOptions(decimal: true, signed: true),
      decoration: InputDecoration(isDense: true, labelText: widget.label, border: const OutlineInputBorder()),
      onChanged: (s) {
        final v = double.tryParse(s.replaceAll(',', '').trim());
        if (v != null) widget.onChanged(v);
      },
    ),
  );
}

class _Result extends StatelessWidget {
  const _Result(this.r, {required this.title});
  final Map<String, dynamic> r;
  final String title;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final m = [for (final x in (r['matches'] as List? ?? const [])) Map<String, dynamic>.from(x as Map)];
    final n = (r['count'] as num?) ?? 0;
    return Card(
      margin: const EdgeInsets.only(top: Gap.lg),
      color: Palette.card2,
      child: Padding(
        padding: const EdgeInsets.all(Gap.md),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              n == 0
                  ? 'No stock matches right now (${r['checked']} checked).'
                  : '$n stock${n == 1 ? '' : 's'} match${n == 1 ? 'es' : ''} right now (${r['checked']} checked, ${r['timeframe']} candles, ${r['scan'] == 'eod' ? 'end-of-day' : 'intraday'} scan).',
              style: t.textTheme.titleSmall,
            ),
            if (r['note'] != null) Text('${r['note']}', style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
            if ((r['missing'] as num? ?? 0) > 0) Text('${r['missing']} stocks had too few candles for one of the conditions.', style: t.textTheme.bodySmall),
            const SizedBox(height: Gap.sm),
            Wrap(
              spacing: Gap.sm,
              runSpacing: Gap.xs,
              children: [
                for (final x in m)
                  StockLink(
                    '${x['symbol']}',
                    sub: title.isEmpty ? 'Your screener' : title,
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
