// Ctrl+K search and the search bar with slow, late and failing answers.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/appearance.dart';
import 'package:panchasutra/search_bar.dart';
import 'package:panchasutra/shortcuts.dart';
import 'package:panchasutra/state.dart';
import 'package:panchasutra/stock_window.dart';
import 'package:panchasutra/theme.dart';
import 'package:panchasutra/ui_state.dart';

void main() {
  setUpAll(() {
    Appearance.theme.value;                    // chosen once per start, which saves it a moment later: not inside a test
    UiState.flush();
  });

  final waits = <String, List<Completer<http.Response>>>{};
  final asked = <String>[], opened = <String>[];
  var byHand = false, down = false;
  http.Response found(String q) => down
      ? http.Response('{"error": "busy"}', 500)
      : http.Response.bytes(utf8.encode(jsonEncode({
          'results': [
            for (final (s, n) in const [('M&M', 'Mahindra & Mahindra Limited'), ('BAJAJ-AUTO', 'Bajaj Auto Ltd.'), ('SBIN', 'State Bank of India')])
              if ('$s $n'.toUpperCase().contains(q.toUpperCase())) {'symbol': s, 'name': n},
          ],
        })), 200);

  Future<void> open(WidgetTester t, {bool bar = false}) async {
    waits.clear();
    asked.clear();
    opened.clear();
    byHand = down = false;
    final engine = Engine.forTest('http://x', MockClient((r) async {
      if (r.url.path == '/api/ps/live/focus') opened.add('${(jsonDecode(r.body) as Map)['window']}');
      if (r.url.path != '/api/ps/paper/search') return http.Response('{}', 200);
      final q = r.url.queryParameters['q']!;
      asked.add(q);
      if (!byHand) return found(q);
      final c = Completer<http.Response>();
      waits.putIfAbsent(q, () => []).add(c);
      return c.future;
    }));
    await t.pumpWidget(MaterialApp(
      theme: buildTheme(),
      home: AppScope(
        state: AppState(engine),
        child: Scaffold(body: bar ? const SizedBox(width: 400, child: StockSearchBar()) : Builder(builder: (c) => TextButton(onPressed: () => showStockSearch(c), child: const Text('go')))),
      ),
    ));
    if (bar) return;
    await t.tap(find.text('go'));
    await t.pumpAndSettle();
  }

  Future<void> settle(WidgetTester t) async {           // past the pause after typing, and the answer
    await t.pump(const Duration(milliseconds: 200));
    await t.pumpAndSettle();
  }

  Finder windows() => find.byType(StockWindow, skipOffstage: false);
  final only = TargetPlatformVariant.only(TargetPlatform.windows);

  testWidgets('Ctrl+K: Enter pressed twice while the search is slow opens one chart, whatever order the answers come in', (t) async {
    await open(t);
    byHand = true;
    await t.enterText(find.byType(TextField), 'm&m');
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump(const Duration(milliseconds: 200));
    await t.showKeyboard(find.byType(TextField));
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump(const Duration(milliseconds: 200));
    expect(waits['m&m']!.length, 2);
    waits['m&m']![1].complete(found('m&m'));            // the second one first
    await t.pump();
    await t.pump(const Duration(milliseconds: 20));
    waits['m&m']![0].complete(found('m&m'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    expect(windows(), findsOneWidget);
    expect(opened, ['M&M']);                             // not opened, closed and opened again
  }, variant: only);

  testWidgets('Ctrl+K: "no stock matches" is said only once the search has answered', (t) async {
    await open(t);
    byHand = true;
    await t.enterText(find.byType(TextField), 'sbin');
    await t.pump(const Duration(milliseconds: 200));
    expect(find.textContaining('No stock matches'), findsNothing);
    waits['sbin']!.single.complete(found('zzz'));
    await t.pumpAndSettle();
    expect(find.textContaining('No stock matches "sbin"'), findsOneWidget);
  }, variant: only);

  testWidgets('Ctrl+K: a failed search shows no stocks of an earlier one', (t) async {
    await open(t);
    await t.enterText(find.byType(TextField), 'baj');
    await settle(t);
    expect(find.text('BAJAJ-AUTO'), findsOneWidget);
    down = true;
    await t.enterText(find.byType(TextField), 'sbin');
    await settle(t);
    expect(find.textContaining('did not answer'), findsOneWidget);
    expect(find.text('BAJAJ-AUTO'), findsNothing);
  }, variant: only);

  testWidgets('both searches: odd symbols and Indian letters', (t) async {
    for (final bar in [false, true]) {
      await open(t, bar: bar);
      for (final q in ['m&m', 'bajaj-auto', 'महिंद्रा', 'a.b', '%', '"<b>']) {
        await t.enterText(find.byType(TextField), q);
        await t.pump(const Duration(milliseconds: 200));
        await t.pump();
        expect(asked.last, q);
        expect(t.takeException(), isNull);
      }
      expect(find.textContaining('No stock matches ""<b>"'), findsOneWidget);
      await t.pumpWidget(const SizedBox());
    }
  }, variant: only);

  testWidgets('the bar: after a failed search, the word searched before can be opened with Enter', (t) async {
    await open(t, bar: true);
    await t.enterText(find.byType(TextField), 'sbi');
    await settle(t);
    down = true;
    await t.enterText(find.byType(TextField), 'sbin');
    await settle(t);
    down = false;
    await t.enterText(find.byType(TextField), 'sbi');
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump(const Duration(milliseconds: 300));
    await t.pump(const Duration(milliseconds: 300));
    expect(windows(), findsOneWidget);
  }, variant: only);
}
