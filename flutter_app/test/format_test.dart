import 'package:flutter_test/flutter_test.dart';
import 'package:panchasutra/stock_window.dart';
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

  test('the chart opens on the scan timeframe; hourly is 60m on the page', () {
    expect(stockWindowPath('TCS', tf: '1h'), contains('tf=60m'));
    expect(stockWindowPath('TCS', tf: '5m'), contains('tf=5m'));
    expect(stockWindowPath('TCS'), isNot(contains('tf=')));
  });
}
