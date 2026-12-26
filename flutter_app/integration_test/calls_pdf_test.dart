// The PDF of the user's calls, made inside the real app: WebView2 draws the pages, the engine writes the file.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart' as app;

Future<bool> pumpUntil(WidgetTester tester, bool Function() ok, Duration most) async {
  final end = DateTime.now().add(most);
  while (!ok() && DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 300));
  }
  return ok();
}

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('all calls go into one PDF from Top 10', (tester) async {
    app.main();
    expect(await pumpUntil(tester, () => find.text('Top 10').evaluate().isNotEmpty, const Duration(minutes: 4)), isTrue, reason: 'the main window never appeared');
    for (final first in ['I understand', 'Skip setup']) {
      if (await pumpUntil(tester, () => find.text(first).evaluate().isNotEmpty, const Duration(seconds: 6))) {
        await tester.tap(find.text(first));
        await tester.pump(const Duration(seconds: 2));
      }
    }
    final engine = await Engine.connect();
    const names = ['RELIANCE', 'NIFTY', 'BANKNIFTY'];
    final r = await engine.post('/api/ps/calls/save_all', {
      'rows': [
        for (final s in names)
          {'symbol': s, 'kind': 'eod', 'side': 'buy', 'entry': 1300, 'stop': 1250, 'targets': [for (final p in [1350, 1400, 1500]) {'price': p}], 'trail': {'mode': 'atr'}, 'note': 'मेरी योजना'},
      ],
    });
    expect(r['saved'], names.length, reason: '$r');
    final docs = Directory('${Platform.environment['CALLS_PDF_HOME'] ?? Platform.environment['USERPROFILE']}\\Documents\\Panchasutra');
    Set<String> made() => docs.existsSync() ? docs.listSync().map((f) => f.path).where((p) => p.contains('Panchasutra_calls')).toSet() : {};
    final before = made();

    await tester.tap(find.text('Top 10').first);
    expect(await pumpUntil(tester, () => find.text('Export all calls to PDF').evaluate().isNotEmpty, const Duration(seconds: 30)), isTrue);
    await tester.tap(find.text('Export all calls to PDF').first);
    expect(await pumpUntil(tester, () => find.textContaining('Make the PDF (').evaluate().isNotEmpty, const Duration(seconds: 20)), isTrue);
    await tester.tap(find.textContaining('Make the PDF ('));
    expect(await pumpUntil(tester, () => made().difference(before).isNotEmpty, const Duration(minutes: 2)), isTrue, reason: 'no PDF was written');
    final f = File(made().difference(before).first);
    expect(f.lengthSync(), greaterThan(100000));
    final done = find.byType(AlertDialog);
    expect(await pumpUntil(tester, () => find.descendant(of: done, matching: find.text('Close')).evaluate().isNotEmpty, const Duration(seconds: 20)), isTrue,
        reason: 'the window did not hear that the PDF is ready');
    await tester.tap(find.text('Close'));
    await tester.pump(const Duration(seconds: 1));
    expect(done, findsNothing);
    // ignore: avoid_print
    print('PDF: ${f.path} ${f.lengthSync()} bytes');
  });
}
