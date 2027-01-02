// Smoothness timing: the real app in profile mode on Windows, against a fake engine with a big day
// (28 filters with 45 hits each, 1,260 rows), so the numbers show the app's own drawing and not the network.
// It flings through the intraday list, the 28 filters and the Top 10, and switches sections, and reports how long
// frames took. Run it with:
//   flutter drive --profile -d windows --driver test_driver/perf_driver.dart --target perf/scroll_perf_test.dart
// CI runs the same file on the app as it was before the redesign, on the same machine, for a before and after.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart';
import 'package:panchasutra/state.dart';

import 'fixtures.dart';

const filtersN = 28, hitsN = 45;

Map<String, dynamic> scan(String kind) => {
      'scan': {'id': 9, 'kind': kind, 'as_of': '2026-12-15 15:25', 'n_symbols': 480, 'n_hits': filtersN * hitsN, 'source': 'Yahoo'},
      'history': [
        {'id': 9, 'as_of': '2026-12-15 15:25', 'n_hits': filtersN * hitsN},
      ],
      'filters': [
        for (var f = 1; f <= filtersN; f++)
          {
            'id': f,
            'title': 'Filter number $f with a long enough name',
            'bias': f.isEven ? 'bull' : 'bear',
            'timeframe': kind == 'eod' ? '1d' : '5-minute',
            'enabled': true,
            'rank_by': 'rvol',
            'hits': [
              for (var h = 0; h < hitsN; h++)
                {
                  'symbol': 'SYM${f}_$h',
                  'close': 1000 + f * 10 + h * 0.5,
                  'rank_value': 3 - h / 20,
                  'is_new': h % 7 == 0,
                  'suspect': h % 31 == 0 ? 'broker and Yahoo prices 4.0% apart' : null,
                  'conditions': [
                    {'text': 'Close > 20 EMA', 'values': {'lhs': 1250.0 + h, 'rhs': 1200.0}},
                    {'text': 'Volume > 2 x 20-bar average', 'values': {'lhs': 3.1, 'rhs': 2.0}},
                  ]
                }
            ]
          }
      ],
    };

Map<String, dynamic> score(String kind) => {
      'kind': kind,
      'scans': [
        {'id': 9, 'kind': 'eod', 'as_of': '2026-12-15 15:30', 'n_symbols': 480, 'n_hits': 300}
      ],
      'ranked': 300,
      'top': [
        for (var i = 1; i <= 10; i++)
          {
            'rank': i,
            'symbol': 'STOCK$i',
            'matched': 15 - i,
            'of': 21,
            'bull': 9 - (i ~/ 2),
            'bear': i % 3,
            'lean': 'mostly bullish',
            'close': 1234.5 + i,
            'rvol': 1.8,
            'closeness': 80,
            'explanation': 'Matches several daily filters.',
            'filters': [
              for (var f = 1; f <= 6; f++)
                {
                  'id': f,
                  'title': 'Filter $f',
                  'bias': 'bull',
                  'timeframe': '1d',
                  'is_new': f == 1,
                  'conditions': [
                    {'text': 'Close > 20 EMA', 'values': {'lhs': 1250.0, 'rhs': 1200.0}}
                  ]
                }
            ],
            'near': [
              {'filter_id': 9, 'title': 'Volume burst', 'missing': 'Volume > 2 x 20-day average'}
            ],
            'why': {
              'method': 'SHAP',
              'chance': 0.61,
              'average': 0.52,
              'what': 'close higher 5 trading days later',
              'text': 'The model gives STOCK$i a 61% chance to close higher 5 trading days later.',
              'items': [
                {'feature': 'rsi14', 'label': 'RSI (14)', 'value': 63.2, 'shown': '63', 'shap': 0.21, 'points': 5.1},
                {'feature': 'rvol', 'label': 'Volume vs its 20-bar average', 'value': 2.4, 'shown': '2.4x', 'shap': 0.12, 'points': 2.9},
              ],
              'model': {'trained': 1797400000, 'rows': 380000, 'auc': 0.54, 'stocks': 480},
            },
          }
      ],
      'model': {'trained': 1797400000, 'rows': 380000, 'auc': 0.54, 'stocks': 480},
    };

final client = MockClient((r) async {
  final p = r.url.path;
  final Object body = switch (p) {
    '/api/ps/status' => jsonDecode(statusJson),
    '/api/ps/filters' => jsonDecode(filtersJson),
    '/api/ps/scan' => scan(r.url.queryParameters['kind'] ?? 'eod'),
    '/api/ps/score' => score(r.url.queryParameters['kind'] ?? 'eod'),
    '/api/ps/progress' => {'jobs': []},
    '/api/ps/connectors' => {'connectors': [], 'suggested': [], 'eod_tool': null, 'eod_source': null, 'nse': {'error': null}},
    '/api/ps/health' => {'on': true, 'hold': false, 'sources': {}, 'suspect': [], 'events': [], 'counts': {}},
    _ => {'ok': true},
  };
  return http.Response(jsonEncode(body), 200, headers: {'content-type': 'application/json; charset=utf-8'});
});

/// The scrollable list of the section in front: the biggest one on screen.
Finder mainList() {
  final all = find.byType(Scrollable).evaluate().toList();
  Element? best;
  double area = 0;
  for (final e in all) {
    final box = e.renderObject;
    if (box is RenderBox && box.hasSize && box.size.height > 200) {
      final a = box.size.width * box.size.height;
      if (a > area) (area, best) = (a, e);
    }
  }
  expect(best, isNotNull, reason: 'no list on screen');
  return find.byElementPredicate((e) => identical(e, best));
}

/// Lets the screen run for a while. (Not pumpAndSettle: a running scan's spinner never settles.)
Future<void> settle(WidgetTester t, [int ms = 900]) async {
  final end = DateTime.now().add(Duration(milliseconds: ms));
  while (DateTime.now().isBefore(end)) {
    await t.pump(const Duration(milliseconds: 16));
  }
}

Future<void> flingThrough(WidgetTester t, {int times = 6}) async {
  for (var i = 0; i < times; i++) {
    await t.fling(mainList(), const Offset(0, -500), 2500);
    await settle(t);
  }
  for (var i = 0; i < times; i++) {
    await t.fling(mainList(), const Offset(0, 500), 2500);
    await settle(t);
  }
}

Future<void> open(WidgetTester t, String section) async {
  // the app from before the redesign has fewer sections; skip the ones it does not have
  if (find.text(section).evaluate().isEmpty) return;
  await t.tap(find.text(section).first);
  await settle(t);
}

void main() {
  final binding = IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  binding.framePolicy = LiveTestWidgetsFlutterBindingFramePolicy.fullyLive;

  testWidgets('scrolling and switching sections', (t) async {
    final app = AppState(Engine.forTest('http://127.0.0.1:1', client));
    await app.refresh();
    await t.pumpWidget(PanchasutraApp(home: AppScope(state: app, child: const Shell())));
    await settle(t, 2000);

    await open(t, 'Intraday');
    await binding.watchPerformance(() => flingThrough(t), reportKey: 'intraday_list');

    await open(t, 'The Check Post');
    await binding.watchPerformance(() => flingThrough(t, times: 4), reportKey: 'filters_list');

    await open(t, 'Top 10');
    await binding.watchPerformance(() => flingThrough(t, times: 3), reportKey: 'top10');

    await binding.watchPerformance(() async {
      for (var round = 0; round < 3; round++) {
        for (final s in ['Top 10', 'Intraday', 'End of day', 'Paper trading', 'The Check Post', 'Health', 'Settings']) {
          await open(t, s);
        }
      }
    }, reportKey: 'switch_sections');
  });
}
