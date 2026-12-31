// Pictures of every section at 1500 x 1000 with real fonts, for design reviews. Runs only with SHOTS=1:
//   SHOTS=1 flutter test test/shots/shots_test.dart --update-goldens
// and writes test/shots/out/<section>.png.
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:material_ui/material_ui.dart';

import '../app_test.dart' as t;

Future<void> _fonts() async {
  final root = Platform.environment['FLUTTER_ROOT'] ?? '';
  final dir = Directory('$root/bin/cache/artifacts/material_fonts');
  final roboto = FontLoader('Roboto');
  for (final w in ['Regular', 'Medium', 'Bold', 'Light']) {
    final f = File('${dir.path}/Roboto-$w.ttf');
    if (f.existsSync()) roboto.addFont(Future.value(ByteData.view(f.readAsBytesSync().buffer)));
  }
  await roboto.load();
  final icons = FontLoader('MaterialIcons');
  icons.addFont(Future.value(ByteData.view(File('${dir.path}/MaterialIcons-Regular.otf').readAsBytesSync().buffer)));
  await icons.load();
  for (final extra in (Platform.environment['SHOTS_FONTS'] ?? '').split(':').where((s) => s.isNotEmpty)) {
    final parts = extra.split('=');
    final l = FontLoader(parts[0]);
    for (final p in parts[1].split(',')) {
      l.addFont(Future.value(ByteData.view(File(p).readAsBytesSync().buffer)));
    }
    await l.load();
  }
}

void main() {
  final on = Platform.environment['SHOTS'] == '1';
  for (final (label, file) in [
    ('Top 10', 'top10'),
    ('Intraday', 'intraday'),
    ('End of day', 'eod'),
    ('AI models', 'models'),
    ('Paper trading', 'paper'),
    ('The Check Post', 'filters'),
    ('Connectors', 'connectors'),
    ('Health', 'health'),
    ('Settings', 'settings'),
    ('Market Lab', 'marketlab'),
  ]) {
    testWidgets('picture of $label', (w) async {
      await w.runAsync(_fonts);
      await t.pumpApp(w);
      await w.tap(find.text(label).first);
      await w.pumpAndSettle();
      await expectLater(find.byType(MaterialApp), matchesGoldenFile('out/${Platform.environment['SHOTS_TAG'] ?? ''}$file.png'));
    }, skip: !on);
  }
}
