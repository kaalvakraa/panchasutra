// The shared editor of targets and trailing stop (lib/levels.dart): what is typed is what the engine gets, and a mistake
// is said in words.
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/levels.dart';

Future<void> show(WidgetTester t, Levels l, {double? entry = 100, double? stop = 95, int qty = 10, int? left, double? atr, double width = 520}) async {
  await t.pumpWidget(MaterialApp(
    home: Scaffold(
      body: SingleChildScrollView(child: SizedBox(width: width, child: LevelsEditor(levels: l, buy: true, entry: entry, stop: stop, qty: qty, left: left, atr: atr))),
    ),
  ));
}

void main() {
  test('whole shares, split as the engine splits them', () {
    expect(usualSplit(3), [40, 30, 30]);
    expect(targetShares(10, [40, 30, 30]), [4, 3, 3]);
    expect(targetShares(2, [40, 30, 30]), [1, 1, 0]);
    expect(targetShares(11, [50]), [5]);
    for (var q = 1; q < 200; q++) {
      expect(targetShares(q, [40, 30, 30]).fold<int>(0, (a, b) => a + b), q);
    }
    expect([for (var n = 1; n <= 10; n++) usualSplit(n).fold<int>(0, (a, b) => a + b)], everyElement(100));
  });

  test('old and new trails in words', () {
    expect(trailWords(true), startsWith('Smart trailing stop'));
    expect(trailWords(false), trailWords(null));
    expect(trailWords({'mode': 'percent', 'value': 2.0, 'start': 'r', 'start_r': 1.5}), 'Trails 2% behind the best price, after +1.5R');
    expect(trailWords({'mode': 'candle', 'value': 1, 'start': 'now'}, kind: 'intraday'), 'Trails beyond the last 1 finished 15-minute candle, from the start');
    expect(trailWords({'mode': 'step', 'value': 1, 'by': 0.5, 'start': 't1'}), 'Trails up 0.5R for every 1R gained, once target 1 is hit');
  });

  testWidgets('targets are added, split and removed, and the split typed by hand stays', (t) async {
    final l = Levels(targets: [110, 120], trail: 'smart');
    await show(t, l);
    expect(l.targets(), [{'price': 110.0, 'percent': 50.0}, {'price': 120.0, 'percent': 50.0}]);
    expect(find.text('5 shares · 2.0R'), findsOneWidget);
    await t.tap(find.text('Add target'));
    await t.pump();
    expect(l.problem(buy: true, entry: 100, stop: 95), 'Give target 3 a price, or remove it.');
    await t.enterText(find.widgetWithText(TextField, 'Target 3'), '1,130.50');
    await t.pump();
    expect(l.targets().last, {'price': 1130.5, 'percent': 30.0});
    expect(l.problem(buy: true, entry: 100, stop: 95), isNull);
    await t.enterText(find.byKey(const Key('target-share-1')), '20');
    await t.tap(find.byTooltip('Remove target 2'));
    await t.pump();
    expect([for (final x in l.targets()) x['percent']], [20.0, 30.0]);
    expect(find.textContaining('50% has no target'), findsOneWidget);
    expect(l.problem(buy: true, entry: 100), contains('give a stop loss'));
    await t.tap(find.text('Usual split'));
    await t.pump();
    expect([for (final x in l.targets()) x['percent']], [50.0, 50.0]);
    await t.pumpWidget(const SizedBox());
    l.dispose();
  });

  test('mistakes are named', () {
    String? say(List targets, {bool buy = true, double? stop = 95, Object? trail}) {
      final l = Levels(targets: targets, trail: trail ?? 'off');
      final p = l.problem(buy: buy, entry: 100, stop: stop);
      l.dispose();
      return p;
    }

    expect(say([99]), 'Target 1 must be above the entry (100.00).');
    expect(say([110, 105]), 'Target 2 must be above target 1 (110.00).');
    expect(say([101], buy: false, stop: 105), 'Target 1 must be below the entry (100.00).');
    expect(say([{'price': 110, 'percent': 80}, {'price': 120, 'percent': 30}]), contains('at most 100%'));
    expect(say([]), isNull);
    expect(say([], stop: null, trail: {'mode': 'atr'}), contains('Give a stop loss first'));
    expect(say([], trail: {'mode': 'percent', 'value': 25}), contains('20 or less'));
    expect(say([], trail: {'mode': 'rupees'}), contains('distance'));
    expect(say([], trail: {'mode': 'candle', 'value': 1.5}), contains('whole number'));
    expect(say([], trail: {'mode': 'step', 'value': 1, 'by': 2}), contains('cannot move by more'));
    final l = Levels(targets: [110], trail: 'off');
    l.rows.first.price.text = '11..0';
    expect(l.problem(buy: true, entry: 100, stop: 95), 'Target 1 "11..0" is not a number.');
    l.dispose();
  });

  testWidgets('every trailing stop can be chosen, with its usual distance and its words', (t) async {
    final l = Levels(targets: [110], trail: 'smart', kind: 'intraday');
    await show(t, l, atr: 8);
    for (final m in trailModes.keys.toList().reversed) {
      l.mode = m;
      await t.pump();
      expect(t.takeException(), isNull);
      expect(find.textContaining(trailWords(l.trail(), kind: 'intraday')), findsWidgets);
      expect(l.trail()['mode'], m);
    }
    await t.tap(find.byKey(const Key('trail-mode')));
    await t.pumpAndSettle();
    await t.tap(find.text('Percent behind the best price').last);
    await t.pumpAndSettle();
    expect(l.trail(), {'mode': 'percent', 'value': 1.0, 'start': 'r', 'start_r': 1.0});
    expect(find.textContaining('closer than half'), findsOneWidget);
    l.kind = 'eod';                                        // chosen by hand: the kind changes nothing of it
    expect(l.trail()['value'], 1.0);
    await t.enterText(find.byKey(const Key('trail-value')), '4.5');
    await t.pump();
    expect(l.trail()['value'], 4.5);
    expect(find.textContaining('closer than half'), findsNothing);
    await t.pumpWidget(const SizedBox());
    l.dispose();
  });

  testWidgets('a target that was hit is shown and stays; the rest is split over what is left', (t) async {
    final l = Levels(targets: [{'price': 110, 'percent': 40, 'done': true, 'qty': 4}, {'price': 120, 'percent': 30}, {'price': 130, 'percent': 30}], trail: 'off');
    await show(t, l, left: 6);
    expect(find.text('Target 1 was hit: ₹110.00, 4 shares sold'), findsOneWidget);
    expect(l.targets(), [{'price': 120.0, 'percent': 30.0}, {'price': 130.0, 'percent': 30.0}]);
    expect(l.shares(10, left: 6), [3, 3]);
    await t.tap(find.byTooltip('Remove target 3'));
    await t.pump();
    expect(l.targets(), [{'price': 120.0, 'percent': 60.0}]);
    expect(l.problem(buy: true, entry: 105, stop: 95), isNull);
    await t.pumpWidget(const SizedBox());
    l.dispose();
  });

  testWidgets('it fits a narrow box', (t) async {
    final l = Levels(targets: [for (var i = 1; i <= 10; i++) 100.0 + i], trail: {'mode': 'step', 'value': 1, 'by': 0.5, 'start': 'r', 'start_r': 1});
    await show(t, l, width: 380);
    expect(t.takeException(), isNull);
    expect(t.widget<TextButton>(find.ancestor(of: find.text('Add target'), matching: find.byWidgetPredicate((w) => w is TextButton))).onPressed, isNull);
    await t.pumpWidget(const SizedBox());
    l.dispose();
  });
}
