// The engine is started again while Market Lab and a chart are open: both go on by themselves. The one who runs this test
// restarts the engine when the file restart.flag appears in the data folder; without PANCHASUTRA_RESTART=1 it is passed over.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart' as app;
import 'package:panchasutra/stock_window.dart';

import 'calls_pdf_test.dart' show pumpUntil;
import 'screens_test.dart' show pumpFor;

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('an open chart goes on after the engine was started again', (tester) async {
    app.main();
    expect(await pumpUntil(tester, () => find.text('Top 10').evaluate().isNotEmpty, const Duration(minutes: 4)), isTrue);
    await pumpFor(tester, const Duration(seconds: 3));
    openStockWindow(tester.element(find.byType(NavigationRail)), 'RELIANCE', sub: 'Check');
    expect(await pumpUntil(tester, () => StockWindow.testController != null, const Duration(seconds: 60)), isTrue);
    final web = StockWindow.testController!;
    Future<bool> until(String cond, int s) async {
      final end = DateTime.now().add(Duration(seconds: s));
      while (DateTime.now().isBefore(end)) {
        if (await web.executeScript('!!($cond)') == true) return true;
        await pumpFor(tester, const Duration(milliseconds: 400));
      }
      return false;
    }

    expect(await until("typeof MD !== 'undefined' && MD && MD.candles.length", 60), isTrue, reason: 'the chart did not load');
    await web.executeScript("document.getElementById('pnote').value = 'typed before the restart'; window.__ask = () => fetch('/api/ps/filters').then(r => { window.__got = r.status; }).catch(() => { window.__got = 0; }); __ask()");
    expect(await until('window.__got === 200', 15), isTrue);
    final flag = File('${Engine.dataDir().path}${Platform.pathSeparator}restart.flag')..writeAsStringSync('1');
    expect(await pumpUntil(tester, () => !flag.existsSync(), const Duration(seconds: 60)), isTrue, reason: 'nobody restarted the engine');
    var ok = false;
    for (var i = 0; i < 90 && !ok; i++) {
      await web.executeScript('window.__got = -1; __ask()');
      ok = await until('window.__got === 200', 1);
    }
    expect(ok, isTrue, reason: 'the page is still refused by the new engine');
    expect(await web.executeScript("document.getElementById('pnote').value"), 'typed before the restart');
  }, skip: Platform.environment['PANCHASUTRA_RESTART'] != '1');
}
