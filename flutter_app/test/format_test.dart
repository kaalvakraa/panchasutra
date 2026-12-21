import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:panchasutra/stock_window.dart';
import 'package:panchasutra/trade.dart';
import 'package:panchasutra/tray.dart';
import 'package:panchasutra/widgets.dart';

void main() {
  test('numbers use Indian grouping', () {
    expect(fmtNum(4105.05), '4,105.05');
    expect(fmtNum(123456.5), '1,23,456.50');
    expect(fmtNum(12345678, 0), '1,23,45,678');
    expect(fmtNum(-98765.4), '-98,765.40');
    expect(fmtNum(999), '999.00');
  });

  test('rupees, lakh and crore', () {
    expect(fmtInr(123456.5), '₹1,23,456.50');
    expect(fmtInr(1234567, compact: true), '₹12.35 L');
    expect(fmtInr(42000000, compact: true), '₹4.20 Cr');
    expect(fmtInr(-2500, compact: true), '-₹2,500.00');
  });

  test('percent, age and IST clock', () {
    expect(fmtPct(1.234), '+1.23%');
    expect(fmtPct(-0.5), '-0.50%');
    expect(fmtAge(3), '3 s ago');
    expect(fmtAge(250), '4 min ago');
    expect(fmtClock(0), '05:30:00 IST');
  });

  test('abbreviations explain themselves', () {
    expect(glossaryFor('NR7'), startsWith('NR7: Narrow range 7'));
    expect(glossaryFor('test AUC 0.53'), startsWith('AUC:'));
    expect(glossaryFor('bullish'), isNull);
    expect(glossaryFor('NR21 squeeze'), startsWith('NR21'));   // not mistaken for NR2
  });

  test('only a price that just came in counts for the delay to the screen', () {
    final before = {'A': {'ltp': 10.0, 'recv': 1.0}, 'B': {'ltp': 20.0, 'recv': 1.0}};
    final now = {
      'A': {'ltp': 10.5, 'recv': 2.0},     // a new price
      'B': {'ltp': 20.0, 'recv': 1.0},     // the same one again
      'C': {'ltp': 30.0, 'recv': 0.5},     // seen for the first time: it may be minutes old
    };
    expect(LiveQuotes.justIn(before, now).map((q) => q['ltp']), [10.5]);
    expect(LiveQuotes.justIn(before, {'A': {'ltp': 10.5}}), isEmpty);     // no arrival time: a new label on an old price
  });

  test('the window opens only where a screen still is', () {
    const left = Rect.fromLTWH(-1920, 0, 1920, 1040), main = Rect.fromLTWH(0, 0, 1920, 1040);
    const onLeft = Rect.fromLTWH(-1500, 100, 1200, 800);
    expect(onSomeScreen(onLeft, const [main, left]), isTrue);             // a monitor to the left of the main one is fine
    expect(onSomeScreen(onLeft, const [main]), isFalse);                  // unplugged
    expect(onSomeScreen(const Rect.fromLTWH(1880, 100, 1200, 800), const [main]), isFalse);   // a sliver cannot be grabbed
    expect(onSomeScreen(const Rect.fromLTWH(200, -300, 1200, 800), const [main]), isFalse);   // its title bar is off the top
  });

  test('the chart opens on the scan timeframe; hourly is 60m on the page', () {
    expect(stockWindowPath('TCS', tf: '1h'), contains('tf=60m'));
    expect(stockWindowPath('TCS', tf: '5m'), contains('tf=5m'));
    expect(stockWindowPath('TCS'), isNot(contains('tf=')));
  });
}
