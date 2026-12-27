// The search bar on Market Lab.
import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/appearance.dart';
import 'package:panchasutra/search_bar.dart';
import 'package:panchasutra/state.dart';
import 'package:panchasutra/stock_window.dart';
import 'package:panchasutra/theme.dart';
import 'package:panchasutra/ui_state.dart';

void main() {
  setUpAll(() {
    Appearance.theme.value;                    // chosen once per start, which saves it a moment later: not inside a test
    UiState.flush();
  });

  const all = [
    ('NIFTY', 'Nifty 50 index', 25280.4, -.96), ('SENSEX', 'BSE Sensex index', 82000.0, .2), ('SBIN', 'State Bank of India', 812.5, 1.2), ('SBICARD', 'SBI Cards', 700.0, -.4),
  ];
  final asked = <String>[];
  Completer<void>? hold;
  var down = false;

  Future<void> show(WidgetTester t, {Size size = const Size(1200, 700), double width = 460}) async {
    asked.clear();
    hold = null;
    down = false;
    t.view.physicalSize = size;
    t.view.devicePixelRatio = 1;
    addTearDown(t.view.reset);
    final engine = Engine.forTest('http://x', MockClient((r) async {
      if (r.url.path != '/api/ps/paper/search') return http.Response('{}', 200);
      final q = r.url.queryParameters['q']!;
      asked.add('$q ${r.url.queryParameters['index']}');
      if (hold != null) await hold!.future;
      if (down) return http.Response('{"error": "busy"}', 500);
      return http.Response(jsonEncode({
        'results': [
          for (final (s, n, p, c) in all)
            if ('$s $n'.toUpperCase().contains(q.toUpperCase())) {'symbol': s, 'name': n, 'quote': {'ltp': p, 'chg_pct': c, 'src': 'last close'}},
        ],
      }), 200);
    }));
    await t.pumpWidget(MaterialApp(
      theme: buildTheme(),
      home: AppScope(
        state: AppState(engine),
        child: Scaffold(
          body: Column(children: [
            Row(children: [SizedBox(width: width, child: const StockSearchBar())]),
            const Expanded(child: Center(child: Text('the page'))),
          ]),
        ),
      ),
    ));
  }

  Future<void> type(WidgetTester t, String s) async {
    await t.enterText(find.byKey(const Key('market-search')), s);
    await t.pump(const Duration(milliseconds: 200));
    await t.pump();
  }

  Finder window(String sym) => find.byWidgetPredicate((w) => w is StockWindow && w.symbol == sym);

  testWidgets('typing lists stocks and indices with their price; a click opens the chart and empties the bar', (t) async {
    await show(t);
    await type(t, 'sbi');
    expect(asked, ['sbi 1']);
    expect(find.text('State Bank of India'), findsOneWidget);
    expect(find.text('+1.20%'), findsOneWidget);
    await t.tap(find.byKey(const Key('found-SBICARD')));
    await t.pump();
    await t.pump(const Duration(milliseconds: 300));
    expect(window('SBICARD'), findsOneWidget);
    expect(find.text('State Bank of India'), findsNothing);
    expect(t.widget<TextField>(find.byKey(const Key('market-search'))).controller!.text, isEmpty);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));

  testWidgets('arrows choose, Enter opens; Sensex is there too', (t) async {
    await show(t);
    await type(t, 's');
    await t.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await t.pump();
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump();
    await t.pump(const Duration(milliseconds: 300));
    expect(window('SBIN'), findsOneWidget);
    await show(t);
    await type(t, 'sensex');
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump(const Duration(milliseconds: 300));
    await t.pump(const Duration(milliseconds: 300));
    expect(window('SENSEX'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));

  testWidgets('Enter before the list caught up opens what was typed, not the stock of the old list', (t) async {
    await show(t);
    await type(t, 'sbi');
    await t.enterText(find.byKey(const Key('market-search')), 'nifty');
    await t.testTextInput.receiveAction(TextInputAction.done);
    await t.pump(const Duration(milliseconds: 200));
    await t.pump(const Duration(milliseconds: 300));
    expect(window('NIFTY'), findsOneWidget);
    expect(window('SBIN'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));

  testWidgets('Escape, a click beside it and the x close the list', (t) async {
    await show(t);
    await type(t, 'sbi');
    await t.sendKeyEvent(LogicalKeyboardKey.escape);
    await t.pumpAndSettle();
    expect(find.text('State Bank of India'), findsNothing);
    await type(t, 'sbi');
    expect(find.text('State Bank of India'), findsOneWidget);
    await t.tapAt(const Offset(900, 600));
    await t.pumpAndSettle();
    expect(find.text('State Bank of India'), findsNothing);
    await t.tap(find.byTooltip('Clear'));
    await t.pumpAndSettle();
    expect(find.byTooltip('Clear'), findsNothing);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));

  testWidgets('nothing found, still looking, and an engine that does not answer are said', (t) async {
    await show(t);
    await type(t, 'zzzz');
    expect(find.textContaining('No stock matches "zzzz"'), findsOneWidget);
    hold = Completer();
    await type(t, 'sbin');
    expect(find.text('Searching…'), findsOneWidget);
    down = true;
    hold!.complete();
    await t.pumpAndSettle();
    expect(find.textContaining('The search did not answer'), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));

  testWidgets('it fits a narrow bar in a low window', (t) async {
    await show(t, size: const Size(880, 480), width: 260);
    await type(t, 's');
    expect(t.takeException(), isNull);
    expect(find.byKey(const Key('found-SBIN')).hitTestable(), findsOneWidget);
  }, variant: TargetPlatformVariant.only(TargetPlatform.windows));
}
