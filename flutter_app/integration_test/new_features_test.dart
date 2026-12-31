// The features of the 0.3 updates, used in the real window against a real engine: the Top 10 table of own levels, NSE cash
// 2000, removing a screener. What needs data the engine does not have (a scan, NSE's daily files) is passed over.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart' as app;
import 'package:panchasutra/screens/filters.dart';

import 'calls_pdf_test.dart' show pumpUntil;
import 'screens_test.dart' show pumpFor, saveShot;

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('own levels, NSE cash 2000 and removed screeners', (tester) async {
    app.main();
    expect(await pumpUntil(tester, () => find.text('Top 10').evaluate().isNotEmpty, const Duration(minutes: 4)), isTrue, reason: 'the main window never appeared');
    for (final first in ['I understand', 'Skip setup']) {
      if (await pumpUntil(tester, () => find.text(first).evaluate().isNotEmpty, const Duration(seconds: 6))) {
        await tester.tap(find.text(first));
        await pumpFor(tester, const Duration(seconds: 2));
      }
    }
    Future<bool> shows(Finder f, [int s = 20]) => pumpUntil(tester, () => f.evaluate().isNotEmpty, Duration(seconds: s));
    final engine = await Engine.connect();
    final deep = Platform.environment['PANCHASUTRA_DEEP'] == '1';           // the engine is known to have the data

    // ---- the search bar on Market Lab
    await tester.tap(find.text('Market Lab').first);
    expect(await shows(find.byKey(const Key('market-search'))), isTrue, reason: 'Market Lab has no search bar');
    await pumpFor(tester, const Duration(seconds: 3));
    await tester.tap(find.byKey(const Key('market-search')));
    await tester.enterText(find.byKey(const Key('market-search')), 'nifty');
    expect(await shows(find.byKey(const Key('found-NIFTY'))), isTrue, reason: 'the search found nothing');
    await pumpFor(tester, const Duration(seconds: 1));
    await saveShot(tester, find.byType(Scaffold).first, 'search.png');
    await tester.tap(find.byKey(const Key('found-NIFTY')));
    expect(await shows(find.byTooltip('Close the chart')), isTrue, reason: 'the chart did not open');
    await pumpFor(tester, const Duration(seconds: 3));
    await tester.tap(find.byTooltip('Close the chart'));
    await pumpFor(tester, const Duration(seconds: 1));

    // ---- a screener is removed and brought back
    await tester.tap(find.text('The Check Post').first);
    final arrows = find.descendant(of: find.byType(FiltersScreen), matching: find.byIcon(Icons.expand_more));
    expect(await shows(arrows), isTrue, reason: 'the filters did not open');
    await tester.tap(arrows.first);      // the first filter opens
    expect(await shows(find.textContaining('Remove this scr')), isTrue, reason: 'the filter did not open');
    final before = ((await engine.get('/api/ps/filters'))['filters'] as List).length;
    await tester.ensureVisible(find.textContaining('Remove this scr').first);
    await pumpFor(tester, const Duration(seconds: 1));
    await tester.tap(find.textContaining('Remove this scr').first);
    expect(await shows(find.widgetWithText(FilledButton, 'Remove')), isTrue);
    await tester.tap(find.widgetWithText(FilledButton, 'Remove'));
    expect(await shows(find.text('Removed screeners (1)')), isTrue, reason: 'the screener was not removed');
    expect(((await engine.get('/api/ps/filters'))['filters'] as List).length, before - 1);
    await saveShot(tester, find.byType(Scaffold).first, 'removed.png');
    await tester.tap(find.text('Removed screeners (1)'));
    expect(await shows(find.text('Bring back')), isTrue);
    await tester.tap(find.text('Bring back').first);
    await pumpFor(tester, const Duration(seconds: 2));
    expect(((await engine.get('/api/ps/filters'))['filters'] as List).length, before);
    if (find.widgetWithText(TextButton, 'Close').evaluate().isNotEmpty) await tester.tap(find.widgetWithText(TextButton, 'Close').first);
    await pumpFor(tester, const Duration(seconds: 1));

    // ---- NSE cash 2000
    await tester.tap(find.text('End of day').first);
    expect(await shows(find.text('NSE cash 2000')), isTrue);
    await tester.tap(find.text('NSE cash 2000').first);
    await pumpFor(tester, const Duration(seconds: 3));
    await saveShot(tester, find.byType(Scaffold).first, 'nse2000.png');
    if (deep) {
      expect(await shows(find.textContaining('Choose what to run')), isTrue, reason: 'the daily files are not seen');
      await engine.post('/api/ps/nse2000/run', {'picks': ['f:1', 'f:7', 'f:12', 'w:20-day breakout']});
      expect(await shows(find.textContaining('stocks checked in'), 300), isTrue, reason: 'the run did not finish');
      await pumpFor(tester, const Duration(seconds: 2));
      await saveShot(tester, find.byType(Scaffold).first, 'nse2000_result.png');
      await tester.tap(find.byKey(const Key('nse2000-all')));
      await pumpFor(tester, const Duration(seconds: 2));
      await saveShot(tester, find.byType(Scaffold).first, 'nse2000_all.png');
    }
    await tester.tap(find.text('Nifty 500').first);
    await pumpFor(tester, const Duration(seconds: 1));

    // ---- own levels for the Top 10
    await tester.tap(find.text('Top 10').first);
    await pumpFor(tester, const Duration(seconds: 2));
    await saveShot(tester, find.byType(Scaffold).first, 'top10.png');
    if (deep) {
      expect(await shows(find.text('Enter my levels')), isTrue);
      await tester.tap(find.text('Enter my levels').first);
      expect(await shows(find.byKey(const Key('calls-totals'))), isTrue, reason: 'the table did not open');
      await saveShot(tester, find.byKey(const Key('calls-totals')), 'calls_empty.png');
      await tester.tap(find.textContaining('Use suggested').first);
      await pumpFor(tester, const Duration(seconds: 2));
      await tester.tap(find.textContaining('Save all').first);
      expect(await shows(find.textContaining('saved. No paper trade was opened.')), isTrue, reason: 'the levels were not saved');
      await saveShot(tester, find.byType(Scaffold).first, 'calls_saved.png');
      final kept = (await engine.get('/api/ps/calls', {'kind': 'all'}))['calls'] as List;
      // ignore: avoid_print
      print('CALLS kept: ${kept.length}, complete ${kept.where((c) => c['complete'] == true).length}');
      expect(kept.where((c) => c['complete'] == true), isNotEmpty);
    }
    expect(tester.takeException(), isNull);
  });
}
