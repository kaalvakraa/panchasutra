// Removing and bringing back screeners, and the NSE cash 2000 page, against the fake engine of app_test.dart.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart' hide Fake;
import 'package:http/http.dart' as http;
import 'package:material_ui/material_ui.dart';

import 'app_test.dart' show fixture;
import 'controls_test.dart' show answer, go, pump;

void main() {
  /// An engine that keeps which screeners are removed.
  Future<List<String>> screeners(WidgetTester t, Set<int> gone, {bool refuse = false}) async {
    final asked = <String>[];
    await pump(t, (http.Request r) async {
      final all = [for (final f in fixture('ps_filters')['filters'] as List) Map<String, dynamic>.from(f as Map)];
      if (r.url.path == '/api/ps/filters') {
        return answer({
          'filters': [
            for (final f in all)
              if (!gone.contains(f['id'])) {...f, 'last_of': f['id'] == 1 ? 'DMI trend' : null},
          ],
          'removed': [
            for (final f in all)
              if (gone.contains(f['id'])) f,
          ],
        });
      }
      if (r.url.path.startsWith('/api/ps/screeners/')) {
        asked.add('${r.url.path.split('/').last} ${r.body}');
        if (refuse) return answer({'error': 'The file is in use.'}, 400);
        final b = jsonDecode(r.body) as Map;
        if (r.url.path.endsWith('remove')) gone.add(b['id'] as int);
        if (r.url.path.endsWith('bring_back')) b['all'] == true ? gone.clear() : gone.remove(b['id']);
        return answer({'ok': true, 'text': 'The Top 10 no longer looks at DMI trend: that was its last screener.'});
      }
      if (r.url.path == '/api/ps/scan' && gone.length == all.length) return answer({'scan': null, 'filters': [], 'none_left': true});
      return null;
    });
    return asked;
  }

  testWidgets('a built-in screener is removed after a question, and Undo brings it back', (t) async {
    final gone = <int>{};
    final asked = await screeners(t, gone);
    await go(t, 'The Check Post');
    final title = (fixture('ps_filters')['filters'] as List).first['title'];
    await t.tap(find.textContaining('#1 $title'));
    await t.pumpAndSettle();
    await t.tap(find.text('Remove this screener').first);
    await t.pumpAndSettle();
    expect(find.textContaining('last screener of "DMI trend"'), findsOneWidget);
    await t.tap(find.text('Keep it'));
    await t.pumpAndSettle();
    expect(gone, isEmpty);
    await t.tap(find.text('Remove this screener').first);
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Remove'));
    await t.pumpAndSettle();
    expect(gone, {1});
    expect(find.textContaining('27 of 27 switched on'), findsOneWidget);
    expect(find.textContaining('no longer looks at DMI trend'), findsOneWidget);
    expect(find.text('Removed screeners (1)'), findsOneWidget);
    await t.tap(find.text('Undo'));
    await t.pumpAndSettle();
    expect(gone, isEmpty);
    expect(asked, ['remove {"id":1}', 'bring_back {"id":1}']);
    expect(find.textContaining('28 of 28 switched on'), findsOneWidget);
  });

  testWidgets('removed screeners come back one by one or all at once', (t) async {
    final gone = {1, 2, 3};
    await screeners(t, gone);
    await go(t, 'The Check Post');
    await t.tap(find.text('Removed screeners (3)'));
    await t.pumpAndSettle();
    await t.tap(find.byKey(const Key('back-2')));
    await t.pumpAndSettle();
    expect(gone, {1, 3});
    expect(find.byKey(const Key('back-2')), findsNothing);
    await t.tap(find.text('Bring all back'));
    await t.pumpAndSettle();
    expect(gone, isEmpty);
    expect(find.text('Removed screeners'), findsNothing);
    expect(find.textContaining('28 of 28 switched on'), findsOneWidget);
  });

  testWidgets('with every screener removed the lists say so and offer them back', (t) async {
    final gone = {for (final f in fixture('ps_filters')['filters'] as List) f['id'] as int};
    await screeners(t, gone);
    await go(t, 'The Check Post');
    expect(find.textContaining('No screeners are left'), findsOneWidget);
    await t.tap(find.text('Bring screeners back'));
    await t.pumpAndSettle();
    expect(find.text('Removed screeners'), findsOneWidget);
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
    await go(t, 'End of day');
    expect(find.textContaining('Every end-of-day screener was removed'), findsOneWidget);
  });

  testWidgets('a removal the engine refuses is said and nothing changes', (t) async {
    final gone = <int>{};
    await screeners(t, gone, refuse: true);
    await go(t, 'The Check Post');
    await t.tap(find.textContaining('#1 ').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Remove this screener').first);
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Remove'));
    await t.pumpAndSettle();
    expect(find.textContaining('The file is in use.'), findsOneWidget);
    expect(find.textContaining('28 of 28 switched on'), findsOneWidget);
  });

  // ---------------------------------------------------------------- NSE cash 2000
  Map<String, dynamic> nse({int days = 262, String? job, bool result = true, String? error, Map<String, dynamic>? today, String? note}) => {
        'on': days > 0,
        'state': {'job': job, 'done': 30, 'total': 260, 'error': error, 'text': job == 'download' ? '02 Nov 2026' : ''},
        'days': days,
        'want': 260,
        'first_day': days > 0 ? '2025-12-01' : null,
        'last_day': days > 0 ? '2026-12-24' : null,
        'to_fetch': days > 0 ? 0 : 260,
        'newer': 0,
        'minutes': 6,
        'surveillance': "NSE's surveillance lists (ASM, GSM, ESM) are not checked here.",
        'picks': ['f:1', 't:7'],
        'catalog': [
          {'key': 'f:1', 'id': 1, 'name': 'Bullish DMI crossover', 'kind': 'filter', 'bias': 'bull', 'na': null, 'on': true},
          {'key': 'f:4', 'id': 4, 'name': 'Intraday bullish breakout', 'kind': 'filter', 'bias': 'bull', 'na': 'It reads candles within the day.', 'on': false},
          {'key': 't:7', 'id': 7, 'name': 'My jump', 'kind': 'setup', 'bias': 'bull', 'na': null, 'on': true},
          {'key': 'w:Golden cross', 'id': 'Golden cross', 'name': 'Golden cross', 'kind': 'strategy', 'bias': 'bull', 'na': null, 'on': false},
        ],
        'result': !result
            ? null
            : {
                'day': '2026-12-24',
                'time': 1798100000,
                'seconds': 71.2,
                'stocks': 1987,
                'days': 262,
                'today': today,
                'note': note,
                'old': false,
                'left_out': [
                  {'why': 'on the SME board', 'n': 410},
                  {'why': 'price under ₹10', 'n': 120},
                ],
                'items': [
                  {'key': 'f:1', 'name': 'Bullish DMI crossover', 'kind': 'filter', 'bias': 'bull', 'count': 2, 'open': 0, 'short': 12, 'failed': 0, 'error': null},
                  {'key': 't:7', 'name': 'My jump', 'kind': 'setup', 'bias': 'bull', 'count': 0, 'open': 0, 'short': 0, 'failed': 6, 'error': 'ABC: line 3: a loop ran too long'},
                ],
              },
      };
  Map<String, dynamic> stock(String sym, [Map<String, dynamic> more = const {}]) => {
        'sym': sym, 'name': '$sym LIMITED', 'series': 'EQ', 'close': 123.45, 'chg': 2.5, 'high': 125, 'low': 120, 'atr': 3, 'value': 2.1e8, 'median': 1.5e8, 'band': 1, 'candles': 262,
        'side': 'long', 'agree': 2, 'long': ['DMI trend', 'My jump'], 'short': [], 'also': [], 'since': null, 'said': null, 'plan': null, 'no_plan': null,
        'trade': {'tag': 'cash long', 'tradable': true, 'why': '', 'warnings': []}, ...more,
      };

  Future<(List<String>, List<String>)> big(WidgetTester t, Map<String, dynamic> Function() page, {Size? size}) async {
    final asked = <String>[], sent = <String>[];
    await pump(t, (r) async {
      final p = r.url.path;
      if (p == '/api/ps/nse2000') return answer(page());
      if (p == '/api/ps/nse2000/list') {
        final q = r.url.queryParameters;
        asked.add('${q['item']} ${q['min']} ${q['side']} ${q['q']}');
        final all = q['min'] == '0';
        return answer({
          'day': '2026-12-24',
          'total': all ? 3 : 2,
          'hidden': all ? 0 : 1,
          'rows': [
            stock('ALPHA'),
            stock('LOCKED', {'circuit': true, 'delivery_only': true, 'series': 'BE', 'no_plan': 'Likely at its price limit (circuit): no plan is shown.', 'split': {'day': '2026-12-18', 'factor': 0.2}}),
            if (all) stock('SLIM', {'band': 0, 'median': 2e7}),
          ],
        });
      }
      if (p == '/api/ps/nse2000/why') return answer({'conditions': [{'text': 'daily +DI(14) 30.1 > daily -DI(14) 20.2', 'ok': true}]});
      if (p.startsWith('/api/ps/nse2000/')) {
        sent.add('${p.split('/').last} ${r.body}');
        return answer({'ok': true, 'started': true});
      }
      return null;
    });
    if (size != null) t.view.physicalSize = size;
    await t.pumpAndSettle();
    await t.ensureVisible(find.text('End of day').first);
    await go(t, 'End of day');
    await t.tap(find.text('NSE cash 2000'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 400));
    return (asked, sent);
  }

  testWidgets('NSE cash 2000 downloads nothing until the button that says what it brings is pressed', (t) async {
    final (_, sent) = await big(t, () => nse(days: 0, result: false));
    expect(find.textContaining('one small file a day'), findsOneWidget);
    expect(find.textContaining('roughly 6 minutes'), findsOneWidget);
    expect(sent, isEmpty);
    await t.tap(find.text('Download the daily files from NSE'));
    await t.pumpAndSettle();
    expect(sent, ['download {}']);
    await t.tap(find.text('Nifty 500'));
    await t.pumpAndSettle();
    expect(find.text('End-of-day scan'), findsOneWidget);
  });

  testWidgets('a download shows how far it is, what went wrong, and can be stopped', (t) async {
    final (_, sent) = await big(t, () => nse(days: 0, job: sentStop ? null : 'download', result: false, error: 'NSE could not be reached.'));
    expect(find.textContaining('30 of 260'), findsOneWidget);
    expect(find.textContaining('NSE could not be reached.'), findsOneWidget);
    sentStop = true;
    await t.tap(find.text('Stop'));
    await t.pumpAndSettle();
    expect(sent, ['cancel {}']);
    sentStop = false;
  });

  testWidgets('the results: everything ranked, one item, thin stocks only when asked for', (t) async {
    final (asked, _) = await big(t, nse);
    expect(asked, ['all 5 all ']);
    expect(find.textContaining('2 families agree: DMI trend, My jump'), findsNWidgets(2));
    expect(find.textContaining('530 left out: 410 on the SME board, 120 price under ₹10'), findsOneWidget);
    expect(find.textContaining('surveillance lists'), findsOneWidget);
    expect(find.text('likely at circuit'), findsOneWidget);
    expect(find.text('delivery only, no intraday'), findsOneWidget);
    expect(find.text('recent split or bonus'), findsOneWidget);
    expect(find.text('SLIM'), findsNothing);
    await t.tap(find.textContaining('1 more trade under ₹5 crore'));
    await t.pumpAndSettle();
    expect(asked.last, 'all 0 all ');
    expect(find.text('SLIM'), findsOneWidget);
    await t.tap(find.text('Bullish DMI crossover'));
    await t.pumpAndSettle();
    expect(asked.last, 'f:1 0 all ');
    expect(find.textContaining('12 stocks are listed too short'), findsOneWidget);
    await t.tap(find.text('ALPHA LIMITED').evaluate().isEmpty ? find.byIcon(Icons.expand_more).first : find.text('ALPHA LIMITED'));
    await t.pumpAndSettle();
    expect(find.textContaining('daily +DI(14) 30.1'), findsOneWidget);
    await t.tap(find.text('My jump').first);
    await t.pumpAndSettle();
    expect(find.textContaining('could not be run, so it is not known'), findsOneWidget);
  });

  testWidgets('a list says which prices it was made from', (t) async {
    await big(t, () => nse(today: {'from': 'FYERS', 'at': 1798092120, 'final': false, 'stocks': 1990}));
    expect(find.textContaining('TODAY, NOT FINAL: made from FYERS prices of 11:32'), findsOneWidget);
  });

  testWidgets('... and why today is not in it', (t) async {
    await big(t, () => nse(today: {'why': 'Log in to FYERS for today\'s prices.'}));
    expect(find.textContaining("Made from the finished candles of 24 Dec. Log in to FYERS for today's prices."), findsOneWidget);
  });

  testWidgets('the stock data that came with the app says it is loading', (t) async {
    await big(t, () => nse(days: 0, job: 'unpack', result: false));
    expect(find.textContaining('Loading the stock data that came with the app: 30 of 260 days'), findsOneWidget);
  });

  testWidgets('a run that started by itself shows up, also after a request that failed', (t) async {
    var done = false, down = false;
    final (asked, _) = await big(t, () => down ? throw Exception('no answer') : nse(result: done));
    expect(asked, isEmpty);
    down = true;
    await t.pump(const Duration(seconds: 16));
    await t.pumpAndSettle();
    down = false;
    done = true;
    await t.pump(const Duration(seconds: 40));
    await t.pumpAndSettle();
    expect(asked, isNotEmpty);
    expect(find.text('ALPHA'), findsOneWidget);
  });

  testWidgets('what to run is chosen, with the reason beside what cannot', (t) async {
    final (_, sent) = await big(t, nse);
    await t.tap(find.text('Choose what to run (2)'));
    await t.pumpAndSettle();
    expect(find.textContaining('Not available here. It reads candles within the day.'), findsOneWidget);
    await t.tap(find.text('#4 Intraday bullish breakout'));
    await t.tap(find.text('My jump').last);
    await t.tap(find.text('Golden cross'));
    await t.pumpAndSettle();
    await t.tap(find.text('Run 2 of them'));
    await t.pumpAndSettle();
    expect(sent, ['run {"picks":["f:1","w:Golden cross"]}']);
  });

  testWidgets('NSE cash 2000 fits the smallest window and a large one', (t) async {
    for (final size in const [Size(880, 480), Size(1920, 1080)]) {
      await big(t, () => nse(today: {'from': 'FYERS', 'at': 1798092120, 'final': false, 'stocks': 1990}), size: size);
      expect(t.takeException(), isNull, reason: '$size');
      expect(find.text('ALPHA').hitTestable(), findsOneWidget, reason: '$size');
      expect(t.getRect(find.byType(ListView).last).height, greaterThan(180), reason: '$size');
      await t.tap(find.text('Nifty 500'));
      await t.pumpAndSettle();
      expect(t.takeException(), isNull);
      await t.pumpWidget(const SizedBox());
    }
  });
}

bool sentStop = false;
