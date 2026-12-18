// Clicks through every section of the real app against a real engine (CI starts engine.py first and passes its
// address in PANCHASUTRA_ENGINE, or the app starts its own). Each section must open without an error, and the
// start-up progress must reach the main window.
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/main.dart' as app;

const sections = ['Market Lab', 'Top 10', 'Intraday', 'End of day', 'Paper trading', '28 filters', 'Connectors', 'Health', 'Settings'];

Future<void> pumpFor(WidgetTester tester, Duration d) async {
  final end = DateTime.now().add(d);
  while (DateTime.now().isBefore(end)) {
    await tester.pump(const Duration(milliseconds: 200));
  }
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
  });
}
