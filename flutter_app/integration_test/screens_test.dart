// Clicks through every section of the real app against a real engine (CI starts engine.py first and passes its
// address in PANCHASUTRA_ENGINE, or the app starts its own). Each section must open without an error, and the
// start-up progress must reach the main window.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart' as app;
import 'package:panchasutra/stock_window.dart';

const sections = ['Market Lab', 'Top 10', 'Intraday', 'End of day', 'Paper trading', 'The Check Post', 'Connectors', 'Health', 'Settings'];

Future<void> pumpFor(WidgetTester tester, Duration d) async {
  final end = DateTime.now().add(d);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 200));
  }
}

/// A picture of what [f] shows, saved in ../shots (CI keeps that folder as an artifact).
Future<void> saveShot(WidgetTester tester, Finder f, String name) async {
  RenderObject? r = tester.renderObject(f);
  while (r != null && r is! RenderRepaintBoundary) {
    r = r.parent;
  }
  if (r is! RenderRepaintBoundary) return;
  final boundary = r;
  await tester.runAsync(() async {
    final ui.Image img = await boundary.toImage(pixelRatio: 1);
    final png = await img.toByteData(format: ui.ImageByteFormat.png);
    final dir = Directory('../shots')..createSync(recursive: true);
    File('${dir.path}/$name').writeAsBytesSync(png!.buffer.asUint8List());
  });
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('every section opens against the real engine', (tester) async {
    // a tap that lands on something else fails here: it used to be only a warning, and with the first-run setup
    // covering the window every section "opened" without being opened
    WidgetController.hitTestWarningShouldBeFatal = true;
    app.main();
    // start-up: the progress bar runs until the engine answers, then the main window shows its sections
    final end = DateTime.now().add(const Duration(minutes: 4));
    while (find.text('Top 10').evaluate().isEmpty && DateTime.now().isBefore(end)) {
      await tester.pump(const Duration(milliseconds: 500));
    }
    expect(find.text('Top 10'), findsWidgets, reason: 'the main window never appeared');
    expect(find.byKey(const Key('brand-mark')), findsOneWidget, reason: 'the sidebar does not show the logo');
    await saveShot(tester, find.byType(NavigationRail), 'sidebar.png');
    await pumpFor(tester, const Duration(seconds: 1));
    for (var i = 0; i < 20 && find.text('I understand').evaluate().isEmpty && find.text('Skip setup').evaluate().isEmpty; i++) {
      await pumpFor(tester, const Duration(milliseconds: 500));
    }
    if (find.text('I understand').evaluate().isNotEmpty) {        // what the app is not: read before anything else
      await tester.tap(find.text('I understand'));
      await pumpFor(tester, const Duration(seconds: 3));
    }
    if (find.text('Skip setup').evaluate().isNotEmpty) {          // the first run's setup covers the window
      await tester.tap(find.text('Skip setup'));
      await pumpFor(tester, const Duration(seconds: 1));
    }
    expect(find.text('Skip setup'), findsNothing, reason: 'the first-run setup did not close');
    for (final s in sections) {
      await tester.ensureVisible(find.text(s).first);              // the sidebar scrolls on a short window
      await tester.pump(const Duration(milliseconds: 300));
      await tester.tap(find.text(s).first);
      await pumpFor(tester, const Duration(seconds: 4));
      expect(tester.takeException(), isNull, reason: 'opening $s raised an error');
      expect(find.byType(NavigationRail), findsOneWidget, reason: '$s replaced the main window');
      // ignore: avoid_print
      print('opened: $s');
    }
    // and back to the first section, which keeps its page
    await tester.tap(find.text('Top 10').first);
    await pumpFor(tester, const Duration(seconds: 2));
    expect(tester.takeException(), isNull);

    // the stock window inside the app (WebView2): every timeframe, a Pine indicator saved and drawn, Export PDF
    openStockWindow(tester.element(find.byType(NavigationRail)), 'RELIANCE', sub: 'Check');
    var waited = 0;
    while (StockWindow.testController == null && waited < 120) {
      await pumpFor(tester, const Duration(milliseconds: 500));
      waited++;
    }
    final web = StockWindow.testController;
    expect(web, isNotNull, reason: 'the stock window never opened its WebView');
    Future<dynamic> js(String expr) => web!.executeScript(expr);
    Future<void> until(String cond, {int seconds = 30}) async {
      final end = DateTime.now().add(Duration(seconds: seconds));
      while (DateTime.now().isBefore(end)) {
        if (await js('!!($cond)') == true) return;
        await pumpFor(tester, const Duration(milliseconds: 300));
      }
      fail('the stock window did not get to: $cond');
    }
    await until("document.readyState === 'complete' && document.querySelector('#mtfs button') && typeof MD !== 'undefined' && MD && MD.candles.length", seconds: 60);
    final counts = <String>[];
    const keys = {'1m': '1m', '3m': '3m', '15m': '15m', '30m': '30m', '1H': '60m', '2H': '2h', '4H': '4h', 'W': '1wk', 'M': '1mo', 'D': '1d'};
    for (final label in keys.keys) {
      await js("[...document.querySelectorAll('#mtfs button')].find(b => b.textContent.trim() === '$label').click()");
      await until("MD && MD.tf === '${keys[label]}' && MD.candles && MD.candles.length > 0", seconds: 30);
      await pumpFor(tester, const Duration(milliseconds: 800));
      counts.add('$label:${await js('MD.candles.length')}');
    }
    await js("document.querySelector('#mlay button[data-pinemenu]').click(); document.querySelector('#pmenu button[data-pineedit]').click()");
    await until("document.querySelector('#pined') && getComputedStyle(document.querySelector('#pined')).display !== 'none'");
    await js("document.querySelector('#pex').click(); document.querySelector('#prun').click()");
    await until("document.querySelector('#pmsg').textContent.startsWith('It runs')");
    await js("document.querySelector('#psave').click()");
    await until("document.querySelector('#pmsg').textContent.startsWith('Saved')");
    await js("document.querySelector('#pclose').click()");
    await until("PINE.drawn >= 2 && KC.studies('pine_').length >= 1");
    await js("for (const [id, v] of [['pbuy', '100'], ['ptgt', '120'], ['pstop', '95'], ['pnote', 'In-app check: breakout, out below 95.']]) "
        "{ const e = document.getElementById(id); e.value = v; e.dispatchEvent(new Event('input', {bubbles: true})); }");
    await pumpFor(tester, const Duration(seconds: 2));
    await js("document.querySelector('#ppdf').click()");
    await until("document.querySelector('#ppdfmsg').textContent.startsWith('Saved to') || document.querySelector('#ppdfmsg').textContent.startsWith('The PDF was not made')", seconds: 60);
    final pdf = await js("document.querySelector('#ppdfmsg').textContent");
    expect('$pdf', startsWith('Saved to'));
    // ignore: avoid_print
    print('stock window in the app: ${counts.join(' ')} | $pdf');
    await tester.tap(find.byTooltip('Close the chart'));
    await pumpFor(tester, const Duration(seconds: 2));
    expect(tester.takeException(), isNull);

    // v0.3 part 7: the IIFL Capital card opens in Settings, still marked untested on a real account
    await tester.tap(find.text('Settings').first);
    await pumpFor(tester, const Duration(seconds: 3));
    final brokerPick = find.byType(DropdownButton<String>).first;
    await tester.ensureVisible(brokerPick);
    await tester.tap(brokerPick);
    await pumpFor(tester, const Duration(seconds: 1));
    await tester.ensureVisible(find.text('IIFL Capital').last);        // the list of brokers is longer than the window
    await pumpFor(tester, const Duration(seconds: 1));
    await tester.tap(find.text('IIFL Capital').last);
    await pumpFor(tester, const Duration(seconds: 2));
    expect(tester.takeException(), isNull, reason: 'the IIFL card raised an error');
    expect(find.textContaining('IIFL accepts calls only from one fixed'), findsWidgets, reason: 'the IIFL card did not open');
    expect(find.text('untested on a real account'), findsWidgets, reason: 'the IIFL card lost its untested mark');
    await saveShot(tester, find.byType(NavigationRail), 'iifl-card.png');

    // v0.3 part 7: Add screener, paste a Chartink clause, try it, save it: it is in the next scan's results
    await tester.tap(find.text('The Check Post').first);
    await pumpFor(tester, const Duration(seconds: 3));
    await tester.tap(find.text('Add screener'));
    await pumpFor(tester, const Duration(seconds: 2));
    await tester.tap(find.text('Paste from Chartink'));
    await pumpFor(tester, const Duration(seconds: 1));
    // a long clause from Chartink (ten conditions, Ichimoku, three time frames) is read in full, and it asks for all NSE stocks
    await tester.enterText(find.byType(TextField).last,
        '( {cash} (  [0] 1 hour close >  [0] 1 hour ichimoku cloud top ( 9 , 26 , 52 ) and  [0] 1 hour close >  [0] 1 hour open and  [0] 1 hour close >  [0] 1 hour high -  (  [0] 1 hour high -  [0] 1 hour low ) *  0.25 and  [-1] 1 hour close <=  [-1] 1 hour ichimoku cloud top ( 9 , 26 , 52 ) and  [0] 1 hour rsi ( 14 ) >  60 and  [-1] 1 hour rsi ( 14 ) <  60 and  [0] 1 hour ichimoku span a ( 9 , 26 , 52 ) >  [0] 1 hour ichimoku span b ( 9 , 26 , 52 ) and  [0] 1 hour volume >  [-1] 1 hour sma (  [0] 1 hour volume , 5 ) and  [0] 1 hour adx di positive ( 14 ) >  [0] 1 hour adx di negative ( 14 ) and  [0] 1 hour adx di positive ( 14 ) >  [-1] 1 hour adx di positive ( 14 ) ) )');
    await tester.tap(find.text('Read it'));
    await pumpFor(tester, const Duration(seconds: 3));
    expect(find.textContaining('Read 10 conditions'), findsWidgets, reason: 'the long Chartink clause was not read in full');
    expect(find.textContaining('All NSE stocks'), findsWidgets, reason: "{cash} did not become all NSE stocks");
    expect(tester.takeException(), isNull);
    await saveShot(tester, find.textContaining('Read 10 conditions').first, 'chartink-long-clause.png');
    await tester.tap(find.text('Paste from Chartink'));
    await pumpFor(tester, const Duration(seconds: 1));
    await tester.enterText(find.byType(TextField).last, '( {fno} ( latest close > 0 ) )');
    await tester.tap(find.text('Read it'));
    await pumpFor(tester, const Duration(seconds: 3));
    expect(find.textContaining('Read 1 condition'), findsWidgets, reason: 'the pasted clause was not read');
    await tester.enterText(find.widgetWithText(TextField, 'Name of the screener'), 'Click-through check');
    await tester.tap(find.text('Try it now'));
    await pumpFor(tester, const Duration(seconds: 8));
    expect(tester.takeException(), isNull);
    await tester.tap(find.text('Save screener'));
    await pumpFor(tester, const Duration(seconds: 3));
    // your own screeners come after the 28 built-in ones, below the window: look for it with the list's search
    await tester.enterText(find.byType(TextField).first, 'Click-through');
    await pumpFor(tester, const Duration(seconds: 2));
    expect(find.textContaining('Click-through check'), findsWidgets, reason: 'the saved screener is not in the list');
    final engine = await Engine.connect();                // the running engine, with this launch's key
    final saved = ((await engine.get('/api/ps/filters'))['filters'] as List).cast<Map>().firstWhere((f) => f['title'] == 'Click-through check');
    Future<Map<String, dynamic>> scanNow() => engine.get('/api/ps/scan', {'kind': 'eod'}).catchError((_) => <String, dynamic>{});
    final before = ((await scanNow())['scan'] as Map?)?['id'];
    var asked = false;
    Map<String, dynamic> after = const {};
    for (var i = 0; i < 150; i++) {
      if (!asked) asked = (await engine.post('/api/ps/run', {'kind': 'eod', 'refresh': false}))['busy'] != true;
      await pumpFor(tester, const Duration(seconds: 2));
      after = await scanNow();
      final id = (after['scan'] as Map?)?['id'];
      if (asked && id != null && id != before) break;
    }
    final scan = after['scan'] as Map?;
    expect(scan != null && scan['id'] != before, isTrue, reason: 'no new end-of-day scan was filed');
    // the scan's answer lists each filter with its own hits
    final mine = ((after['filters'] as List?) ?? const []).cast<Map>().where((f) => f['id'] == saved['id']).toList();
    expect(mine, hasLength(1), reason: 'the saved screener is not part of the next scan');
    final stocks = (scan!['n_symbols'] as num?) ?? 0;
    if (stocks > 0) {                                     // a fresh computer may have no stored prices to scan yet
      expect((mine.first['hits'] as List?) ?? const [], isNotEmpty, reason: 'every stock closes above 0, yet the saved screener has no hits');
    }
    // ignore: avoid_print
    print('own screener in the next scan: ${(mine.first['hits'] as List?)?.length ?? 0} hits of $stocks stocks');
  });
}
