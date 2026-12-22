// Clicks through every section of the real app against a real engine (CI starts engine.py first and passes its
// address in PANCHASUTRA_ENGINE, or the app starts its own). Each section must open without an error, and the
// start-up progress must reach the main window.
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/main.dart' as app;
import 'package:panchasutra/stock_window.dart';

const sections = ['Market Lab', 'Top 10', 'Intraday', 'End of day', 'Paper trading', '28 filters', 'Connectors', 'Health', 'Settings'];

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
    app.main();
    // start-up: the progress bar runs until the engine answers, then the main window shows its sections
    final end = DateTime.now().add(const Duration(minutes: 4));
    while (find.text('Top 10').evaluate().isEmpty && DateTime.now().isBefore(end)) {
      await tester.pump(const Duration(milliseconds: 500));
    }
    expect(find.text('Top 10'), findsWidgets, reason: 'the main window never appeared');
    expect(find.byKey(const Key('brand-mark')), findsOneWidget, reason: 'the sidebar does not show the logo');
    await saveShot(tester, find.byType(NavigationRail), 'sidebar.png');
    for (final s in sections) {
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
  });
}
