import 'dart:io';
import 'dart:math';
import 'dart:ui';

import 'package:flutter_test/flutter_test.dart';
import 'package:panchasutra/appearance.dart';
import 'package:panchasutra/stock_window.dart';
import 'package:panchasutra/theme.dart';
import 'package:panchasutra/trade.dart';
import 'package:panchasutra/tray.dart';
import 'package:panchasutra/ui_state.dart';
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

  test('every text colour is readable (WCAG AA) in light and in dark', () {
    double lum(Color c) {
      double f(double v) => v <= 0.03928 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4).toDouble();
      return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
    }

    double contrast(Color a, Color b) {
      final x = lum(a), y = lum(b);
      return (max(x, y) + 0.05) / (min(x, y) + 0.05);
    }

    for (final th in Shades.all) {                                   // all six themes (v0.3)
      Palette.useTheme(th);
      final p = Palette.now;
      final texts = {'text': p.text, 'text2': p.text2, 'muted': p.muted, 'accent': p.accent, 'bull': p.bull, 'bear': p.bear, 'live': p.live, 'warn': p.warn};
      final grounds = {'bg': p.bg, 'card': p.card, 'card2': p.card2, 'raised': p.raised};
      for (final e in texts.entries) {
        for (final g in {...grounds, 'own pill': Palette.tint(e.value)}.entries) {
          expect(contrast(e.value, g.value), greaterThanOrEqualTo(4.5), reason: '${e.key} on ${g.key} in ${th.label}');
        }
        for (final pill in ['accent', 'bull', 'bear', 'live', 'warn']) {   // and on each tinted pill
          expect(contrast(e.value, Palette.tint(texts[pill]!)), greaterThanOrEqualTo(4.5), reason: '${e.key} on the $pill pill in ${th.label}');
        }
      }
      for (final solid in {'accent': p.accent, 'bull': p.bull, 'bear': p.bear}.entries) {
        expect(contrast(p.onSolid, solid.value), greaterThanOrEqualTo(4.5), reason: 'onSolid on ${solid.key} in ${th.label}');
      }
      expect(contrast(p.onBox, p.box), greaterThanOrEqualTo(4.5), reason: 'onBox in ${th.label}');
      expect(contrast(p.onErrorBox, p.errorBox), greaterThanOrEqualTo(4.5), reason: 'onErrorBox in ${th.label}');
    }
    Palette.useTheme(Shades.light);
  });

  test('light is the default; a chart keeps the look picked in it until the app is changed', () {
    UiState.reset();
    Appearance.reload();
    expect(Appearance.dark.value, isFalse);
    expect(stockWindowPath('TCS'), contains('theme=light'));
    Appearance.chart = 'dark';                                     // the button inside the chart
    expect(stockWindowPath('INFY'), contains('theme=dark'));
    expect(Appearance.dark.value, isFalse);
    Appearance.set(dark: true);
    expect(stockWindowPath('TCS'), contains('theme=dark'));
    Appearance.set(dark: false);
    expect(stockWindowPath('TCS'), contains('theme=light'));
    expect(UiState.get<String>('theme'), 'light');
    UiState.reset({'theme': 'dark'});
    Appearance.reload();
    expect(Appearance.dark.value && Palette.isDark, isTrue);       // remembered the next time the app starts
    UiState.reset();
    Appearance.reload();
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

  test('a new theme each launch: six in order with all ticked, two alternate, never the same twice', () {
    UiState.reset();
    final seen = <String>[];
    for (var i = 0; i < 6; i++) {
      Appearance.reload();                                         // a launch
      seen.add(Appearance.theme.value);
    }
    expect(seen, ['light', 'dark', 'lavender', 'lightPurple', 'emeraldGold', 'midnightPurple']);
    Appearance.setPool(['lavender', 'emeraldGold']);
    final two = <String>[];
    for (var i = 0; i < 4; i++) {
      Appearance.reload();
      two.add(Appearance.theme.value);
    }
    expect(two, ['lavender', 'emeraldGold', 'lavender', 'emeraldGold']);
    Appearance.setRotate(false);                                   // always use the one in use
    Appearance.reload();
    expect(Appearance.theme.value, 'emeraldGold');
    Appearance.choose('midnightPurple');
    Appearance.reload();
    expect(Appearance.theme.value, 'midnightPurple');
    expect(Appearance.tokens()['bull'], '#2dd4bf');
    UiState.reset();
    Appearance.reload();
  });

  test('colours come only from the theme: no Color(0x…) outside theme.dart', () {
    final bad = <String>[];
    for (final f in Directory('lib').listSync(recursive: true).whereType<File>().where((f) => f.path.endsWith('.dart'))) {
      if (f.path.replaceAll('\\', '/').endsWith('lib/theme.dart')) continue;
      final lines = f.readAsLinesSync();
      for (var i = 0; i < lines.length; i++) {
        if (lines[i].contains('Color(0x')) bad.add('${f.path}:${i + 1}');
      }
    }
    expect(bad, isEmpty);
  });
}
