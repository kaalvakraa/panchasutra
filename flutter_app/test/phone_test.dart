// The app on a phone: 412 x 915 (a typical Android phone in portrait) and 360 x 740 (a small one). Every section
// through the bottom bar and the menu, with nothing running off the edges.
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import 'app_test.dart' as a;

const sections = ['Top 10', 'Intraday', 'End of day', 'Paper trading', '28 filters', 'Connectors', 'Health', 'Settings', 'Market Lab'];

Future<void> openSection(WidgetTester t, String s) async {
  await t.tap(find.descendant(of: find.byType(NavigationBar), matching: find.byIcon(Icons.menu)));
  await t.pumpAndSettle();
  await t.tap(find.descendant(of: find.byType(NavigationDrawer), matching: find.text(s)));
  await t.pumpAndSettle();
}

Future<void> _fonts() async {
  final dir = Directory('${Platform.environment['FLUTTER_ROOT'] ?? ''}/bin/cache/artifacts/material_fonts');
  final roboto = FontLoader('Roboto');
  for (final w in ['Regular', 'Medium', 'Bold', 'Light']) {
    final f = File('${dir.path}/Roboto-$w.ttf');
    if (f.existsSync()) roboto.addFont(Future.value(ByteData.view(f.readAsBytesSync().buffer)));
  }
  await roboto.load();
  final icons = FontLoader('MaterialIcons');
  icons.addFont(Future.value(ByteData.view(File('${dir.path}/MaterialIcons-Regular.otf').readAsBytesSync().buffer)));
  await icons.load();
}

void main() {
  final shots = Platform.environment['SHOTS'] == '1';
  for (final size in const [Size(412, 915), Size(360, 740)]) {
    for (final s in sections) {
      testWidgets('phone ${size.width.toInt()} wide: $s fits', (t) async {
        if (shots) await t.runAsync(_fonts);
        await a.pumpApp(t);
        // every layout problem, with the widget that caused it (the test fails with the list)
        final problems = <String>[];
        final before = FlutterError.onError;
        FlutterError.onError = (d) => problems.add(d.toString().split('\n').where((l) => l.contains('overflowed') || l.contains('file:///') && l.contains('/lib/')).join(' | '));
        addTearDown(() => FlutterError.onError = before);
        t.view.physicalSize = size;
        await t.pumpAndSettle();
        expect(find.byType(NavigationBar), findsOneWidget);
        await openSection(t, s);
        if (shots && size.width == 412) {
          await expectLater(find.byType(MaterialApp), matchesGoldenFile('shots/out/phone_${s.toLowerCase().replaceAll(' ', '_')}.png'));
        }
        // scroll the section's list to its end, so rows further down are laid out and checked too
        final lists = find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down).hitTestable();
        if (lists.evaluate().isNotEmpty) {
          for (var i = 0; i < 25; i++) {
            await t.drag(lists.first, const Offset(0, -600), warnIfMissed: false);
            await t.pump(const Duration(milliseconds: 50));
          }
          await t.pumpAndSettle();
        }
        FlutterError.onError = before;
        expect(problems, isEmpty, reason: s);
      });
    }
  }

  // the windows that open over a section: each must fit a small phone too
  for (final (name, section, open, expectText) in <(String, String, Future<void> Function(WidgetTester), String)>[
    ('paper ticket', 'Intraday', (t) => t.tap(find.byTooltip('Paper trade TCS with the suggested prices or your own').first), 'Paper trade TCS'),
    ('capital and risk', 'Paper trading', (t) => t.tap(find.text('Capital and risk')), 'Paper trading money'),
    ('stock search', 'Top 10', (t) => t.tap(find.byTooltip('Find a stock')), ''),
    ('add a screener', '28 filters', (t) => t.tap(find.text('Add screener')), 'Add a screener'),
    ('first-run setup', 'Settings', (t) async {
      final list = find.descendant(of: find.byType(Scaffold).first, matching: find.byType(Scrollable)).hitTestable().first;
      await t.scrollUntilVisible(find.text('Show the setup steps again'), 300, scrollable: list);
      await t.pumpAndSettle();
      await t.tap(find.text('Show the setup steps again'));
    }, 'Skip setup'),
  ]) {
    testWidgets('phone 360 wide: $name fits', (t) async {
      await a.pumpApp(t);
      final problems = <String>[];
      final before = FlutterError.onError;
      FlutterError.onError = (d) => problems.add(d.toString().split('\n').where((l) => l.contains('overflowed') || l.contains('file:///') && l.contains('/lib/')).join(' | '));
      addTearDown(() => FlutterError.onError = before);
      t.view.physicalSize = const Size(360, 740);
      await t.pumpAndSettle();
      await openSection(t, section);
      await open(t);
      for (var i = 0; i < 10; i++) {
        await t.pump(const Duration(milliseconds: 100));
      }
      if (expectText.isNotEmpty) expect(find.textContaining(expectText), findsWidgets);
      FlutterError.onError = before;
      expect(problems, isEmpty, reason: name);
    });
  }
}

