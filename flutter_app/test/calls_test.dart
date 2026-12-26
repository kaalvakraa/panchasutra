// The user's own levels: the table for all ten stocks, My calls, and choosing what goes into the PDF.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart' hide Fake;
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart';
import 'package:panchasutra/screens/calls.dart';
import 'package:panchasutra/screens/calls_export.dart';
import 'package:panchasutra/screens/calls_table.dart';
import 'package:panchasutra/state.dart';
import 'package:panchasutra/theme.dart';
import 'package:panchasutra/ui_state.dart';

import 'app_test.dart' show Fake, score;

http.Response answer(Object body, [int code = 200]) => http.Response(jsonEncode(body), code, headers: {'content-type': 'application/json; charset=utf-8'});

Map<String, dynamic> call(String sym, {String kind = 'eod', bool complete = true, List<double> targets = const [110, 120], String note = ''}) => {
      'symbol': sym, 'kind': kind, 'side': 'buy', 'entry': 100.0, 'stop': 95.0, 'own_shares': false, 'after_t1': 'step', 'qty': null, 'note': note,
      'trail': {'mode': 'percent', 'value': 6.0, 'start': 'r', 'start_r': 1.5}, 'updated': '2026-12-26T20:15:00+05:30', 'complete': complete, 'problem': complete ? null : 'Give the stop loss.',
      'targets': [for (final p in targets) {'price': p, 'percent': 100 / targets.length, 'r': (p - 100) / 5, 'r_net': (p - 100) / 5 - .1, 'qty': 50}],
      if (complete) ...{'qty_used': 200, 'qty_from': 'risk', 'risk_share': 5.0, 'risk_pct': 5.0, 'risk_rupees': 1000.0, 'capital_needed': 20000.0, 'costs_included': true,
        'trail_words': 'Trails 6% behind the best price, after +1.5R', 'warnings': <String>[]},
    };

/// An engine with calls: it refuses a row whose stop is not under its entry, as the real one does.
class Calls {
  Calls([List<Map<String, dynamic>>? saved]) : saved = saved ?? [];
  final List<Map<String, dynamic>> saved;
  final asked = <(String, Map<String, dynamic>)>[];
  final fake = Fake();
  Map<String, dynamic> Function(String kind)? top;

  Map<String, dynamic> _row(Map r) {
    final e = double.tryParse('${r['entry']}'), s = double.tryParse('${r['stop']}');
    if (e == null) return {'ok': false, 'problem': 'Give the buy price.', 'box': 'entry'};
    if (s == null) return {'ok': false, 'problem': 'Give the stop loss.', 'box': 'stop'};
    if (s >= e) return {'ok': false, 'problem': 'The stop loss must be below the entry ($e).', 'box': 'stop'};
    final tg = [for (final t in r['targets'] as List) if ('${t['price']}'.isNotEmpty) double.parse('${t['price']}')];
    return {'ok': true, ...call('${r['symbol']}', targets: tg), 'entry': e, 'stop': s};
  }

  late final client = MockClient((r) async {
    final p = r.url.path;
    if (r.method == 'POST' && p.startsWith('/api/ps/calls/')) {
      final b = jsonDecode(r.body) as Map<String, dynamic>;
      asked.add((p.substring('/api/ps/calls/'.length), b));
      switch (p) {
        case '/api/ps/calls/check':
          final rows = [for (final x in b['rows'] as List) _row(x as Map)], n = rows.where((x) => x['ok'] == true).length;
          return answer({'ok': true, 'rows': rows, 'totals': {'calls': n, 'risk_rupees': 1000.0 * n, 'capital_needed': 60000.0 * n, 'capital': 100000.0, 'risk_pct': 1.0 * n,
            'warnings': n > 1 ? ['Together these need more than your capital: you cannot take them all.'] : <String>[]}});
        case '/api/ps/calls/save_all':
          final rows = [for (final x in b['rows'] as List) _row(x as Map)];
          return answer({'ok': true, 'saved': rows.where((x) => x['ok'] == true).length, 'rows': rows});
        case '/api/ps/calls/from_r':
          return answer({'ok': true, 'rows': [for (final x in b['rows'] as List) {'ok': true, 'targets': [for (final k in b['r'] as List) double.parse('${x['entry']}') + double.parse('$k') * 5]}]});
        case '/api/ps/calls/delete':
          saved.removeWhere((c) => c['symbol'] == b['symbol'] && c['kind'] == b['kind']);
          return answer({'ok': true});
        case '/api/ps/calls/pdf/start':
          return answer({'ok': true, 'job': 'abc', 'calls': []});
      }
    }
    if (p == '/api/ps/calls') {
      return answer({'calls': saved, 'totals': {'calls': saved.where((c) => c['complete'] == true).length, 'risk_rupees': 1000.0, 'capital_needed': 20000.0, 'warnings': []},
        'defaults': {'eod': {'percent': 6.0, 'atr': 3.0, 'step': 1.0, 'by': .5, 'candle': 5, 'start_r': 1.5}, 'intraday': {'percent': 1.0, 'start_r': 1.0}}});
    }
    if (p == '/api/ps/score') {
      final d = (top ?? score)(r.url.queryParameters['kind'] ?? 'eod');
      for (final (i, e) in (d['top'] as List).indexed) {
        e['plan'] ??= {'side': i == 1 ? 'sell' : 'buy', 'entry': 1300.0 + i, 'stop': 1250.5, 'target1': 1375.0, 'target2': 1450.0, 'qty': 20, 'timeframe': '1d'};
      }
      return answer(d);
    }
    return http.Response.fromStream(await fake.client.send(http.Request(r.method, r.url)..headers.addAll(r.headers)..body = r.body));
  });
  List<Map<String, dynamic>> of(String path) => [for (final (p, b) in asked) if (p == path) b];
}

Future<Calls> open(WidgetTester t, {Calls? engine, Size size = const Size(1500, 1000)}) async {
  UiState.reset();
  t.view.physicalSize = size;
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final e = engine ?? Calls(), app = AppState(Engine.forTest('http://127.0.0.1:8810', e.client));
  await app.refresh();
  await t.pumpWidget(PanchasutraApp(home: AppScope(state: app, child: const Shell())));
  await t.pumpAndSettle();
  return e;
}

Finder inKey(String k) => find.descendant(of: find.byKey(Key(k), skipOffstage: false), matching: find.byType(TextField, skipOffstage: false), skipOffstage: false);
String textIn(WidgetTester t, String k) => t.widget<TextField>(inKey(k)).controller!.text;
Future<void> type(WidgetTester t, String k, String v) async {
  await t.ensureVisible(inKey(k));
  await t.enterText(inKey(k), v);
  await t.pumpAndSettle(const Duration(milliseconds: 400));
}

Future<void> table(WidgetTester t) async {
  await t.tap(find.text('Enter my levels'));
  await t.pumpAndSettle();
  expect(find.byType(CallsTable), findsOneWidget);
}

Future<void> _fonts() async {
  final dir = '${Platform.environment['FLUTTER_ROOT'] ?? ''}/bin/cache/artifacts/material_fonts';
  final roboto = FontLoader('Roboto'), icons = FontLoader('MaterialIcons');
  for (final w in ['Regular', 'Medium', 'Bold']) {
    roboto.addFont(Future.value(ByteData.view(File('$dir/Roboto-$w.ttf').readAsBytesSync().buffer)));
  }
  icons.addFont(Future.value(ByteData.view(File('$dir/MaterialIcons-Regular.otf').readAsBytesSync().buffer)));
  await roboto.load();
  await icons.load();
}

void main() {
  testWidgets('suggestions are only hints until they are used, and an untouched row is not saved', (t) async {
    final e = await open(t);
    await table(t);
    expect(textIn(t, 'entry-RELIANCE'), '');
    expect(t.widget<TextField>(inKey('entry-RELIANCE')).decoration!.hintText, '1300');
    await t.tap(find.byKey(const Key('suggest-RELIANCE')));
    await t.pumpAndSettle(const Duration(milliseconds: 400));
    expect(textIn(t, 'entry-RELIANCE'), '1300');
    expect(textIn(t, 't2-RELIANCE'), '1450');
    expect(textIn(t, 'entry-STOCK2'), '');
    await t.tap(find.text('Save all'));
    await t.pumpAndSettle();
    final sent = e.of('save_all').single['rows'] as List;
    expect(sent.length, 1);
    expect(sent.first, containsPair('symbol', 'RELIANCE'));
    expect(sent.first['kind'], 'eod');
    expect(find.byType(CallsTable), findsNothing);                                   // all good: the table closes
    expect(e.fake.posts.keys, isNot(contains('/api/ps/paper/order')));               // and no trade was opened
  });

  testWidgets('a wrong row is marked in its place with the reason, and nothing typed is lost', (t) async {
    final e = await open(t);
    await table(t);
    await type(t, 'entry-RELIANCE', '1310');
    await type(t, 'stop-RELIANCE', '1280');
    await type(t, 't1-RELIANCE', '1350');
    await type(t, 'entry-STOCK2', '500');
    await type(t, 'stop-STOCK2', '510');
    await t.tap(find.text('Save all'));
    await t.pumpAndSettle();
    expect(find.byType(CallsTable), findsOneWidget);
    expect(find.textContaining('1 saved. 1 row needs a change'), findsOneWidget);
    expect(t.widget<Text>(find.byKey(const Key('problem-STOCK2'))).data, contains('must be below the entry'));
    final edge = t.widget<TextField>(inKey('stop-STOCK2')).decoration!.enabledBorder! as OutlineInputBorder;
    expect(edge.borderSide.color, Palette.bear);
    expect(textIn(t, 'stop-STOCK2'), '510');
    await type(t, 'stop-STOCK2', '490');
    await t.tap(find.text('Save all'));
    await t.pumpAndSettle();
    expect(find.byType(CallsTable), findsNothing);
    expect((e.of('save_all').last['rows'] as List).length, 2);
  });

  testWidgets('any number of targets up to ten, and one taken out of the middle', (t) async {
    final e = await open(t);
    await table(t);
    await type(t, 'entry-RELIANCE', '100');
    await type(t, 'stop-RELIANCE', '95');
    for (var i = 1; i <= 10; i++) {
      await type(t, 't$i-RELIANCE', '${100 + 5 * i}');
      if (i < 10) {
        await t.ensureVisible(find.byKey(const Key('add-RELIANCE')));
        await t.tap(find.byKey(const Key('add-RELIANCE')));
        await t.pumpAndSettle(const Duration(milliseconds: 400));
      }
    }
    expect(find.byKey(const Key('add-RELIANCE')), findsNothing);                      // ten is the most
    await t.ensureVisible(find.byTooltip('Remove target 2').first);
    await t.tap(find.byTooltip('Remove target 2').first);
    await t.pumpAndSettle(const Duration(milliseconds: 400));
    final got = [for (final x in (e.of('check').last['rows'] as List).first['targets'] as List) x['price']];
    expect(got, ['105', '115', '120', '125', '130', '135', '140', '145', '150']);
  });

  testWidgets('stop rules and targets in R go to every row, prices never', (t) async {
    final e = await open(t);
    await table(t);
    await type(t, 'entry-RELIANCE', '100');
    await type(t, 'stop-RELIANCE', '95');
    await type(t, 'entry-STOCK2', '200');
    await type(t, 'stop-STOCK2', '195');
    await t.tap(find.byKey(const Key('all-r-apply')));
    await t.pumpAndSettle(const Duration(milliseconds: 400));
    expect(textIn(t, 't3-RELIANCE'), '115');
    expect(textIn(t, 't3-STOCK2'), '215');
    expect(find.textContaining('Targets set for 2 stocks; 8 without'), findsOneWidget);
    await t.tap(find.byKey(const Key('trail-all')));
    await t.pumpAndSettle();
    await t.tap(find.text('Percent behind').last);
    await t.pumpAndSettle();
    await t.enterText(inKey('trail-value-all'), '4');
    await t.tap(find.byKey(const Key('all-trail-apply')));
    await t.pumpAndSettle(const Duration(milliseconds: 400));
    final rows = e.of('check').last['rows'] as List;
    expect([for (final r in rows) r['trail']['value']], ['4', '4']);
    expect([for (final r in rows) r['entry']], ['100', '200']);
    expect(find.byKey(const Key('calls-totals')), findsOneWidget);
    expect(find.textContaining('you cannot take them all'), findsOneWidget);
  });

  testWidgets('a scan that reorders the Top 10 moves nothing in the open table', (t) async {
    final e = Calls();
    await open(t, engine: e);
    await table(t);
    await type(t, 'entry-RELIANCE', '1234.5');
    e.top = (k) {
      final d = score(k);
      d['top'] = [...(d['top'] as List).reversed];
      return d;
    };
    final app = AppScope.read(t.element(find.byType(CallsTable)));
    app.scansDone.value++;
    await t.pumpAndSettle();
    final cards = t.widgetList(find.byWidgetPredicate((w) => w.key is ValueKey<String> && '${(w.key! as ValueKey<String>).value}'.startsWith('call-')));
    expect((cards.first.key! as ValueKey<String>).value, 'call-RELIANCE-eod');
    expect(textIn(t, 'entry-RELIANCE'), '1234.5');
  });

  testWidgets('leaving with something typed asks first', (t) async {
    await open(t);
    await table(t);
    await type(t, 'entry-RELIANCE', '100');
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
    expect(find.text('Leave without saving?'), findsOneWidget);
    await t.tap(find.text('Keep typing'));
    await t.pumpAndSettle();
    expect(textIn(t, 'entry-RELIANCE'), '100');
    await t.tap(find.byTooltip('Close'));
    await t.pumpAndSettle();
    await t.tap(find.text('Leave'));
    await t.pumpAndSettle();
    expect(find.byType(CallsTable), findsNothing);
  });

  testWidgets('a saved call shows on its row and fills its boxes; My calls keeps those that left the list', (t) async {
    final e = await open(t, engine: Calls([call('RELIANCE'), call('OLDCO', note: 'why'), call('TCS', kind: 'intraday', complete: false)]));
    expect(find.text('my call'), findsOneWidget);
    expect(find.text('My calls (3)'), findsOneWidget);
    await table(t);
    expect(textIn(t, 'entry-RELIANCE'), '100');
    expect(textIn(t, 'p1-RELIANCE'), '');                                             // the split was the usual one: still free to change
    expect(textIn(t, 'trail-value-RELIANCE'), '6');
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
    await t.tap(find.text('My calls (3)'));
    await t.pumpAndSettle();
    expect(find.byType(MyCalls), findsOneWidget);
    expect(find.descendant(of: find.byKey(const Key('mine-OLDCO|eod')), matching: find.text('not in the Top 10 now')), findsOneWidget);
    expect(find.descendant(of: find.byKey(const Key('mine-RELIANCE|eod')), matching: find.text('not in the Top 10 now')), findsNothing);
    expect(find.textContaining('Give the stop loss. It is left out'), findsOneWidget);
    await t.tap(find.byTooltip('Delete OLDCO'));
    await t.pumpAndSettle();
    expect(find.textContaining('and your note are removed'), findsOneWidget);
    await t.tap(find.text('Keep it'));
    await t.pumpAndSettle();
    expect(e.of('delete'), isEmpty);
    await t.tap(find.byTooltip('Delete OLDCO'));
    await t.pumpAndSettle();
    await t.tap(find.text('Delete'));
    await t.pumpAndSettle();
    expect(e.of('delete').single, {'symbol': 'OLDCO', 'kind': 'eod'});
    expect(find.byKey(const Key('mine-OLDCO|eod')), findsNothing);
  });

  testWidgets('the PDF takes the chosen complete calls of this list, or of both', (t) async {
    final e = await open(t, engine: Calls([call('RELIANCE'), call('INFY'), call('TCS', kind: 'intraday'), call('BAD', complete: false)]));
    await t.tap(find.text('Export all calls to PDF'));
    await t.pumpAndSettle();
    expect(find.byType(CallsExport), findsOneWidget);
    expect(find.text('Make the PDF (2 calls)'), findsOneWidget);
    expect(find.text('1 not complete and left out.'), findsOneWidget);
    await t.tap(find.text('End of day and intraday'));
    await t.pumpAndSettle();
    await t.tap(find.byKey(const Key('pick-INFY|eod')));
    await t.pumpAndSettle();
    await t.tap(find.text('Make the PDF (2 calls)'));
    await t.pumpAndSettle();
    expect(e.of('pdf/start').single['keys'], [['RELIANCE', 'eod'], ['TCS', 'intraday']]);
    expect(find.text('Open the page'), findsOneWidget);                              // no page viewer in a test
  });

  for (final size in const [Size(880, 480), Size(1920, 1080)]) {
    testWidgets('everything fits at ${size.width.toInt()} x ${size.height.toInt()} in all themes', (t) async {
      if (Platform.environment['SHOTS'] == '1') await t.runAsync(_fonts);
      addTearDown(() => Palette.useTheme(Shades.light));
      for (final s in Shades.all) {
        Palette.useTheme(s);
        await open(t, size: size, engine: Calls([call('RELIANCE', targets: [for (var i = 1; i <= 10; i++) 100.0 + 5 * i]), call('OLDCO')]));
        Future<void> shot(String n) async {
          if (Platform.environment['SHOTS'] == '1' && (s == Shades.light || s == Shades.dark)) await expectLater(find.byType(MaterialApp), matchesGoldenFile('shots/out/calls_${n}_${size.width.toInt()}_${s.name}.png'));
        }

        await shot('top');
        await table(t);
        await t.pumpAndSettle(const Duration(milliseconds: 400));
        await shot('table');
        await t.tap(find.byTooltip('Close').last);
        await t.pumpAndSettle();
        await t.tap(find.text('My calls (2)'));
        await t.pumpAndSettle();
        await shot('mine');
        await t.tap(find.text('Export all calls to PDF').last);
        await t.pumpAndSettle();
        await shot('export');
        await t.pumpWidget(const SizedBox());
        expect(t.takeException(), isNull);
      }
    });
  }
}
