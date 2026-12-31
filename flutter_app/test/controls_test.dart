// Controls that once did nothing, did the wrong thing or lost what was typed, each against the fake engine of
// app_test.dart with one answer changed (late, refused or different).
import 'dart:async';
import 'dart:convert';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart' hide Fake;
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/first_run.dart';
import 'package:panchasutra/main.dart';
import 'package:panchasutra/screens/market_lab.dart';
import 'package:panchasutra/screens/settings.dart';
import 'package:panchasutra/state.dart';
import 'package:panchasutra/trade.dart';
import 'package:panchasutra/ui_state.dart';

import 'app_test.dart' show Fake, fixture, plan, scan, score;

http.Response answer(Object body, [int code = 200]) => http.Response(jsonEncode(body), code, headers: {'content-type': 'application/json; charset=utf-8'});

/// The app with [change] asked first; null from it means the usual fake answer.
Future<(AppState, Fake)> pump(WidgetTester t, Future<http.Response?> Function(http.Request r) change, {bool status = true, Map<String, dynamic>? ui}) async {
  UiState.reset(ui);
  t.view.physicalSize = const Size(1500, 1000);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final fake = Fake();
  final client = MockClient((r) async =>
      await change(r) ??
      await http.Response.fromStream(await fake.client.send(http.Request(r.method, r.url)
        ..headers.addAll(r.headers)
        ..bodyBytes = r.bodyBytes)));
  final app = AppState(Engine.forTest('http://127.0.0.1:8810', client));
  if (status) await app.refresh();
  await t.pumpWidget(PanchasutraApp(home: AppScope(state: app, child: const Shell())));
  await t.pump();
  await t.pump(const Duration(milliseconds: 500));
  return (app, fake);
}

Future<void> go(WidgetTester t, String section) async {
  await t.tap(find.text(section).first);
  await t.pumpAndSettle();
}

Map<String, dynamic> statusWith(Map<String, dynamic> settings) => {...fixture('ps_status'), 'settings': {...fixture('ps_status')['settings'] as Map, ...settings}};

void main() {
  testWidgets('the scan settings show what is saved, also when the engine answers after the screen is built', (t) async {
    final gate = Completer<void>();
    final (app, fake) = await pump(t, (r) async {
      if (r.url.path != '/api/ps/status') return null;
      await gate.future;
      return answer(statusWith({'eod_time': '17:05', 'apply_fixes': true, 'free_intraday_universe': 'nse_cash', 'eod_fresh_pct': 90}));
    }, status: false);
    unawaited(app.refresh());
    await go(t, 'Settings');
    gate.complete();
    await t.pumpAndSettle();
    await t.scrollUntilVisible(find.text('Save scan settings'), 300, scrollable: find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first);
    await t.pumpAndSettle();
    await t.tap(find.text('Save scan settings'));
    await t.pumpAndSettle();
    final b = fake.posts['/api/ps/settings']!;
    expect(b['eod_time'], '17:05');
    expect(b['apply_fixes'], isTrue);
    expect(b['free_intraday_universe'], 'nse_cash');
    expect(b['eod_fresh_pct'], '90');
  });

  testWidgets("a filter's own timeframe shows as soon as it is chosen", (t) async {
    var ov = <String, dynamic>{};
    final (_, _) = await pump(t, (r) async {
      if (r.method == 'POST' && r.url.path == '/api/ps/settings') {
        ov = Map<String, dynamic>.from((jsonDecode(r.body) as Map)['tf_override'] as Map);
        return answer({'ok': true});
      }
      if (r.url.path == '/api/ps/status') return answer(statusWith({'tf_override': ov}));
      if (r.url.path == '/api/ps/filters') {
        final d = fixture('ps_filters');
        for (final f in d['filters'] as List) {
          f['custom_tf'] = ov.containsKey('${f['id']}');
        }
        return answer(d);
      }
      return null;
    });
    await go(t, 'The Check Post');
    final f = (fixture('ps_filters')['filters'] as List).firstWhere((f) => f['scan'] == 'intraday') as Map;
    await t.enterText(find.widgetWithText(TextField, 'Search filters'), '${f['title']}');
    await t.pumpAndSettle();
    await t.tap(find.textContaining('#${f['id']} ${f['title']}').last);
    await t.pumpAndSettle();
    await t.tap(find.byKey(Key('tf-${f['id']}')));
    await t.pumpAndSettle();
    await t.tap(find.text('10m').last);
    await t.pumpAndSettle();
    expect(ov, {'${f['id']}': '10m'});
    expect(t.widget<DropdownButton<String?>>(find.byKey(Key('tf-${f['id']}'))).value, '10m');
    expect(find.textContaining('custom timeframe'), findsOneWidget);
  });

  testWidgets('a slow answer for a Top 10 list you have left does not replace the one on show', (t) async {
    final slow = Completer<void>();
    await pump(t, (r) async {
      if (r.url.path != '/api/ps/score') return null;
      final k = r.url.queryParameters['kind']!;
      if (k == 'combined') await slow.future;
      final d = score(k);
      (d['top'] as List).first['symbol'] = k == 'combined' ? 'BOTHCO' : 'INTRACO';
      return answer(d);
    });
    await t.tap(find.text('Both'));
    await t.pump();
    await t.tap(find.text("Today's intraday"));
    await t.pump(const Duration(milliseconds: 100));
    slow.complete();
    await t.pumpAndSettle();
    expect(find.text('INTRACO'), findsWidgets);
    expect(find.text('BOTHCO'), findsNothing);
  });

  testWidgets('after the cutoff the details of a hit do not open a paper ticket either', (t) async {
    await pump(t, (r) async => r.url.path == '/api/ps/scan' ? answer({...scan('intraday'), 'info_only': 'After 15:15: information only.'}) : null);
    await go(t, 'Intraday');
    expect(find.text('Info only'), findsWidgets);
    await t.tap(find.textContaining('% to entry').first, warnIfMissed: false);
    await t.pumpAndSettle();
    expect(find.textContaining('Trade plan on'), findsOneWidget);
    expect(find.text('Paper trade'), findsNothing);
  });

  test('where the price stands against a plan (24 Dec 2026: setups past their stop read "0.06% to go")', () {
    Map<String, dynamic> sell(num e, num s, num t1) => {'side': 'sell', 'entry': e, 'stop': s, 'target1': t1};
    expect(planStage(sell(2466.45, 2469.6, 2461.7), 2470)!.stage, PlanStage.off);               // ASIANPAINT
    expect(planStage(sell(152.92, 153.25, 152.42), 153.25)!.stage, PlanStage.off);              // SAIL, at its stop
    expect(planStage(sell(419.65, 420.45, 418.45), 418.2)!.stage, PlanStage.late);              // VBL, below target 1
    expect(planStage(sell(974.05, 976, 971.1), 972)!.long, contains('from here target 1 is 0.2 : 1'));       // NAM-INDIA
    expect(planStage(sell(1870.95, 1874.1, 1866.2), 1873.3)!.short, '0.13% to entry');          // MAZDOCK
    final buy = {'side': 'buy', 'entry': 102.0, 'stop': 99.0, 'target1': 106.5};
    expect([98.5, 101, 103, 107].map((p) => planStage(buy, p)!.stage), [PlanStage.off, PlanStage.waiting, PlanStage.entered, PlanStage.late]);
    expect(planStage(null, 5), isNull);
    expect(planStage(buy, null), isNull);
  });

  testWidgets('the plan shows what is left after costs, and says when its candle is old', (t) async {
    final p = {...plan, 'rr_net': 0.62, 'rr2_net': 1.53, 'bar_note': 'Old levels: from the candle that closed at 09:30.'};
    await t.pumpWidget(MaterialApp(home: Scaffold(body: SizedBox(width: 1100, child: PlanCard(p, ltp: 4080)))));
    expect(find.text('1.5 : 1 · 0.6 after costs'), findsOneWidget);
    expect(find.text('3 : 1 · 1.5 after costs'), findsOneWidget);
    expect(find.textContaining('pays ₹0.62 for each ₹1 at risk'), findsOneWidget);
    expect(find.textContaining('Old levels'), findsOneWidget);
    expect(find.textContaining('Setup off'), findsNothing);
    await t.pumpWidget(MaterialApp(home: Scaffold(body: SizedBox(width: 1100, child: PlanCard(p, ltp: 4050)))));
    expect(find.textContaining('Setup off: the price is already at or below the stop'), findsOneWidget);
  });

  testWidgets('before anything else the app says what it is not, once', (t) async {
    UiState.reset({});
    late BuildContext c;
    await t.pumpWidget(MaterialApp(home: Builder(builder: (x) {
      c = x;
      return const Scaffold();
    })));
    var done = false;
    showBeforeYouStart(c).then((_) => done = true);
    await t.pumpAndSettle();
    expect(find.textContaining('not a SEBI-registered'), findsOneWidget);
    await t.tapAt(const Offset(5, 5));                          // no way past it but to say it was understood
    await t.binding.handlePopRoute();
    await t.pumpAndSettle();
    expect(find.text('Before you start'), findsOneWidget);
    await t.tap(find.text('I understand'));
    await t.pumpAndSettle();
    expect(done, isTrue);
    showBeforeYouStart(c);
    await t.pumpAndSettle();
    expect(find.text('Before you start'), findsNothing);
  });

  testWidgets('screens with setups say they are not advice, and About has privacy, updates and a way to report', (t) async {
    await pump(t, (r) async => r.url.path == '/api/ps/privacy' ? answer({'text': 'Panchasutra keeps your data on this computer'}) : null);
    for (final s in ['Top 10', 'Intraday', 'End of day', 'AI models']) {
      await go(t, s);
      expect(find.textContaining('Not advice; not shown to make money'), findsOneWidget, reason: s);
    }
    await go(t, 'Settings');
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Report a problem'), 400, scrollable: list);
    await t.pumpAndSettle();
    expect(find.text('Look for a new version'), findsOneWidget);
    await t.tap(find.text('Report a problem'));
    await t.pumpAndSettle();
    expect(find.textContaining('Never send settings.json, broker keys or login codes'), findsOneWidget);
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
    await t.tap(find.text('Privacy'));
    await t.pumpAndSettle();
    expect(find.textContaining('keeps your data on this computer'), findsOneWidget);
  });

  // ---- the QA round of 24 December 2026
  testWidgets('a pasted clause is read before it is tried or saved', (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'The Check Post');
    await t.tap(find.text('Add screener'));
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Name of the screener'), 'My volume scan');
    await t.tap(find.text('Paste from Chartink'));
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField).last, '( {cash} ( latest volume > 5000000 ) )');
    await t.tap(find.text('Save screener'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/screeners/parse']!['text'], contains('latest volume > 5000000'));
  });

  testWidgets('a mistyped stop is said, never dropped', (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'Intraday');
    await t.tap(find.text('Paper trade').first);
    await t.pump();
    await t.pump(const Duration(seconds: 1));
    await t.enterText(find.widgetWithText(TextField, 'Stop loss (exit if wrong)'), '4060..50');
    await t.pump();
    expect(find.textContaining('The stop loss "4060..50" is not a number'), findsOneWidget);
    await t.tap(find.text('Place paper buy'));
    await t.pump(const Duration(seconds: 1));
    expect(fake.posts['/api/ps/paper/order'], isNull);
  });

  testWidgets('the ticket says what the plan says of its candle, and Sell brings the sell levels', (t) async {
    final sell = {...plan, 'side': 'sell', 'entry': 4050.0, 'stop': 4100.0, 'target1': 3975.0, 'target2': 3900.0};
    await pump(t, (r) async {
      if (r.url.path == '/api/ps/scan') {
        final d = scan('intraday');
        ((d['filters'] as List).first['hits'] as List).first['plan'] = {...plan, 'bar_note': 'The session of 15 Dec is over: these levels are for study.'};
        return answer(d);
      }
      if (r.url.path == '/api/ps/paper/quote' && r.url.queryParameters['side'] == 'sell') {
        return answer({'symbol': 'TCS', 'quote': {'ltp': 4060.0, 'src': 'live'}, 'plan': sell, 'free': 100000, 'trail': true});
      }
      return null;
    });
    await go(t, 'Intraday');
    await t.tap(find.text('Paper trade').first);
    await t.pump();
    await t.pump(const Duration(seconds: 1));
    expect(find.textContaining('these levels are for study'), findsWidgets);
    await t.tap(find.text('Sell'));
    await t.pump(const Duration(seconds: 1));
    await t.pump(const Duration(seconds: 1));
    String box(String l) => (t.widget(find.widgetWithText(TextField, l)) as TextField).controller!.text;
    expect((box('Entry price'), box('Stop loss (exit if wrong)'), box('Target 1')), ('4050.00', '4100.00', '3975.00'));
    expect(find.byKey(const Key('ticket-problem')), findsNothing);
  });

  testWidgets('changing the target leaves a stop that has trailed since alone', (t) async {
    final base = fixture('ps_paper');
    final tr = {...((base['open'] as List).first as Map), 'id': 7, 'symbol': 'TCS', 'side': 'buy', 'fill_price': 102.0, 'ltp': 103.0, 'stop': 100.0, 'target': 120.0, 'trail': true};
    final (_, fake) = await pump(t, (r) async => r.url.path == '/api/ps/paper' ? answer({...base, 'open': [tr], 'pending': [], 'history': []}) : null);
    await go(t, 'Paper trading');
    await t.tap(find.byTooltip('Change stop, targets or trailing').first);
    await t.pump();
    await t.pump(const Duration(milliseconds: 500));
    await t.enterText(find.widgetWithText(TextField, 'Target 1'), '125');
    await t.tap(find.text('Save'));
    await t.pump(const Duration(seconds: 1));
    expect(fake.posts['/api/ps/paper/modify'], {'id': 7, 'targets': [{'price': 125.0, 'percent': 100.0}], 'filled': 0});
    await t.pump(const Duration(seconds: 6));
  });

  Map<String, dynamic> partly() => {
        'id': 7, 'symbol': 'TCS', 'side': 'buy', 'qty': 10, 'left': 6, 'product': 'delivery', 'status': 'open', 'source': 'manual', 'origin': '',
        'fill_price': 100.0, 'ltp': 112.0, 'src': 'live', 'stop': 100.3, 'target': 120.0, 'first_risk': 5.0, 'r': 2.2, 'booked': 38.0, 'pnl': 70.0, 'total_pnl': 108.0,
        'pnl_pct': 12.0, 'gross_pnl': 72.0, 'costs_est': 2.0, 'after_t1': 'entry', 'trail': {'mode': 'percent', 'value': 6.0, 'start': 'r', 'start_r': 1.5},
        'trail_words': 'Trails 6% behind the best price, after +1.5R', 'trail_note': 'waits for +1.5R (107.50) before it moves',
        'next_target': {'n': 2, 'of': 3, 'price': 120.0, 'qty': 3},
        'targets': [{'price': 110.0, 'percent': 40, 'qty': 4, 'done': true}, {'price': 120.0, 'percent': 30, 'qty': 3}, {'price': 130.0, 'percent': 30, 'qty': 3}],
        'parts': [{'qty': 4, 'price': 110.0, 'time': '2026-12-15 11:05:00', 'why': 'target 1 hit', 'target': 1, 'pnl': 38.0, 'costs': {'total': 2.0},
                   'note': 'The app was closed: worked out later from the candle of 2026-12-15, the stop first.'}],
      };

  testWidgets('a trade with parts sold: the next target, what is left, the details and its journal, also in a small window', (t) async {
    final (_, fake) = await pump(t, (r) async {
      if (r.url.path == '/api/ps/paper') return answer({...fixture('ps_paper'), 'open': [partly()], 'pending': [], 'history': []});
      if (r.url.path != '/api/ps/paper/journal') return null;
      expect(r.url.queryParameters['trade'], '7');
      return answer({'journal': [
        {'kind': 'stop moved', 'time': '2026-12-15 11:05:00', 'stop': 100.3, 'was': 95.0, 'why': 'target 1 was hit'},
        {'kind': 'missed days', 'time': '2026-12-15 11:05:00', 'first': '2026-12-14', 'last': '2026-12-14', 'note': 'Prices of these days are missing.'},
        {'kind': 'something new', 'time': '2026-12-15 11:05:00'},
      ]});
    });
    for (final size in [const Size(1500, 1000), const Size(880, 480)]) {
      t.view.physicalSize = size;
      await t.pumpAndSettle();
      await t.ensureVisible(find.text('Paper trading').first);
      await go(t, 'Paper trading');
      await t.scrollUntilVisible(find.text('T2 of 3'), 100, scrollable: find.descendant(of: find.byType(ListView).last, matching: find.byType(Scrollable)).first);
      expect(find.text('6 of 10'), findsOneWidget);
      expect(find.textContaining('booked ₹38'), findsOneWidget);
      await t.ensureVisible(find.text('T2 of 3'));
      await t.pumpAndSettle();
      await t.tap(find.text('T2 of 3'));
      await t.pumpAndSettle();
      expect(find.text('+2.2R'), findsOneWidget);
      expect(find.textContaining('4 at ₹110.00, target 1 hit'), findsOneWidget);
      expect(find.textContaining('worked out later'), findsOneWidget);
      expect(find.textContaining('The stop moved to ₹100.30 (it was ₹95.00), because target 1 was hit'), findsOneWidget);
      expect(find.textContaining('Prices of these days are missing'), findsOneWidget);
      expect(t.takeException(), isNull);
      await t.tap(find.text('Done'));
      await t.pumpAndSettle();
      await t.tap(find.byTooltip('Change stop, targets or trailing').first);
      await t.pumpAndSettle();
      expect(find.text('Target 1 was hit: ₹110.00, 4 shares sold'), findsOneWidget);
      expect(t.takeException(), isNull);
      await t.enterText(find.widgetWithText(TextField, 'Target 2'), '111');
      await t.tap(find.text('Save'));
      await t.pumpAndSettle();
      expect(find.text('Target 2 must be above the price now (112.00).'), findsOneWidget);
      expect(fake.posts['/api/ps/paper/modify'], isNull);
      await t.tap(find.text('Cancel').last);
      await t.pumpAndSettle();
    }
    await t.tap(find.byTooltip('Change stop, targets or trailing').first);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Target 3'), '135');
    await t.enterText(find.byKey(const Key('trail-value')), '4');
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/paper/modify'], {
      'id': 7,
      'targets': [{'price': 120.0, 'percent': 30.0}, {'price': 135.0, 'percent': 30.0}],
      'filled': 1,
      'trail': {'mode': 'percent', 'value': 4.0, 'start': 'r', 'start_r': 1.5},
    });
    await t.pump(const Duration(seconds: 6));
  });

  testWidgets('the ticket takes the plan\'s two targets, a third of your own, and the usual trail of the product', (t) async {
    final asked = <Map<String, String>>[];
    final (_, fake) = await pump(t, (r) async {
      if (r.url.path == '/api/ps/paper/quote') {
        return answer({'symbol': 'TCS', 'quote': {'ltp': 4100.0, 'src': 'live'}, 'plan': plan, 'free': 100000, 'trail': true, 'after_t1': 'step',
          'trails': {'intraday': {'mode': 'percent', 'value': 1.5, 'start': 'now'}, 'delivery': {'mode': 'off'}}});
      }
      if (r.url.path == '/api/ps/paper/charges') {
        asked.add(r.url.queryParameters);
        leg(num net) => {'charges': {'total': 30.0, 'stt': 5.0}, 'gross': net + 30, 'net': net, 'qty': 11};
        return answer({'costs_on': true, 'stop': leg(-1000), 'all': leg(2000), 'targets': [leg(700), leg(1300)],
          'trail': {'atr': 40.0, 'words': '', 'warnings': ['This trails closer than the trade\'s own charges.']}});
      }
      return null;
    });
    await go(t, 'Intraday');
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    expect(find.byKey(const Key('ticket-problem')), findsNothing);
    expect(find.textContaining('Trails 1.5% behind the best price, from the start'), findsOneWidget);
    expect(find.text('Target 1: 11 shares, ₹700 · Target 2: 11 shares, ₹1,300'), findsOneWidget);
    expect(find.textContaining('own charges'), findsOneWidget);
    expect(jsonDecode(asked.last['targets']!), hasLength(2));
    t.view.physicalSize = const Size(880, 480);
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    await t.ensureVisible(find.text('Add target'));
    await t.pumpAndSettle();
    await t.tap(find.text('Add target'));
    await t.pumpAndSettle();
    expect(find.text('Give target 3 a price, or remove it.'), findsOneWidget);
    await t.enterText(find.widgetWithText(TextField, 'Target 3'), '4400');
    await t.pumpAndSettle();
    expect(find.byKey(const Key('ticket-problem')), findsNothing);
    await t.tap(find.text('Place paper buy'));
    await t.pumpAndSettle();
    final o = fake.posts['/api/ps/paper/order']!;
    expect([for (final x in o['targets'] as List) (x as Map)['percent']], [40.0, 30.0, 30.0]);
    expect(o['source'], 'manual');
    expect(o['after_t1'], 'step');
    expect(o['trail'], {'mode': 'percent', 'value': 1.5, 'start': 'now'});
    await t.pump(const Duration(seconds: 6));
  });

  testWidgets('the usual trailing stops are saved apart, and a wrong one is said in the box', (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'Paper trading');
    await t.tap(find.text('Capital and risk'));
    await t.pumpAndSettle();
    final mode = find.byKey(const Key('trail-mode'));
    await t.ensureVisible(mode.last);
    await t.pumpAndSettle();
    await t.tap(mode.last);
    await t.pumpAndSettle();
    await t.tap(find.text('Rupees behind the best price').last);
    await t.pumpAndSettle();
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect(find.textContaining("distance as a number above 0"), findsOneWidget);
    expect(fake.posts['/api/ps/paper/settings'], isNull);
    await t.ensureVisible(find.byKey(const Key('trail-value')));
    await t.enterText(find.byKey(const Key('trail-value')), '12');
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    final b = fake.posts['/api/ps/paper/settings']!;
    expect(b['trail_intraday'], {'mode': 'smart'});
    expect(b['trail_delivery'], {'mode': 'rupees', 'value': 12.0, 'start': 'r', 'start_r': 1.5});
    expect(b['after_t1'], 'entry');
    await t.pump(const Duration(seconds: 6));
  });

  testWidgets('a refused money setting keeps the box and what was typed', (t) async {
    await pump(t, (r) async => r.url.path == '/api/ps/paper/settings' ? answer({'ok': false, 'error': 'Risk per trade must be from 0.05% to 10%.'}, 400) : null);
    await go(t, 'Paper trading');
    await t.tap(find.text('Capital and risk'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 500));
    await t.enterText(find.widgetWithText(TextField, 'Pretend capital'), '750000');
    await t.tap(find.text('Save'));
    await t.pump(const Duration(seconds: 1));
    expect(find.text('Risk per trade must be from 0.05% to 10%.'), findsOneWidget);
    expect((t.widget(find.widgetWithText(TextField, 'Pretend capital')) as TextField).controller!.text, '750000');
    await t.tap(find.text('Cancel').last);
    await t.pump(const Duration(seconds: 6));
  });

  testWidgets('switching the email on sends what is in the boxes', (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'Settings');
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Send a test email'), 300, scrollable: list);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Relay URL'), 'https://script.google.com/macros/s/x/exec');
    await t.enterText(find.widgetWithText(TextField, 'Relay token'), 'made-up-for-a-test');
    await t.ensureVisible(find.text('Send the daily summary from this PC'));
    await t.pumpAndSettle();
    await t.tap(find.text('Send the daily summary from this PC'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/email'], {'on': true, 'relay_url': 'https://script.google.com/macros/s/x/exec', 'relay_secret': 'made-up-for-a-test'});
  });

  testWidgets('Enter in a search opens what was typed, not what an earlier text found', (t) async {
    await pump(t, (r) async {
      if (r.url.path != '/api/ps/paper/search') return null;
      final q = r.url.queryParameters['q']!;
      return answer({'results': [{'symbol': q == 'REL' ? 'RELIANCE' : q, 'name': ''}]});
    });
    await go(t, 'Paper trading');
    final box = find.byWidgetPredicate((w) => w is TextField && (w.decoration?.hintText ?? '').startsWith('Search any NSE stock'));
    await t.enterText(box, 'REL');
    await t.pump(const Duration(milliseconds: 400));
    expect(find.text('RELIANCE'), findsWidgets);
    await t.enterText(box, 'TCS');
    await t.sendKeyEvent(LogicalKeyboardKey.enter);
    await t.pump(const Duration(milliseconds: 400));
    await t.pump(const Duration(seconds: 1));
    expect(find.text('Paper trade TCS'), findsOneWidget);
    expect(find.text('Paper trade RELIANCE'), findsNothing);
    await t.tap(find.text('Cancel').last);
    await t.pump(const Duration(seconds: 2));
  });

  testWidgets('Top 10 opens no intraday ticket after the cutoff, and a daily plan opens a daily one', (t) async {
    Map<String, dynamic> top(String k) {
      final d = Map<String, dynamic>.from(score('intraday'));
      d['info_only'] = 'Info only: no new intraday paper trades after 15:15.';
      ((d['top'] as List).first as Map)['plan_kind'] = k;
      ((d['top'] as List).first as Map)['plan'] = plan;
      return d;
    }
    for (final k in ['intraday', 'eod']) {
      await pump(t, (r) async => r.url.path == '/api/ps/score' ? answer(top(k)) : null);
      await go(t, 'Top 10');
      expect(find.textContaining('Info only: no new intraday'), k == 'intraday' ? findsOneWidget : findsNothing);
      expect(find.text('Paper trade'), k == 'intraday' ? findsNothing : findsWidgets);
      await t.pumpWidget(const SizedBox());
    }
  });

  testWidgets('choosing the newest scan, or running one, follows new scans again', (t) async {
    final asked = <String?>[];
    var newest = 5;
    final (app, _) = await pump(t, (r) async {
      if (r.url.path != '/api/ps/scan' || r.url.queryParameters['kind'] != 'intraday') return null;
      asked.add(r.url.queryParameters['id']);
      final d = scan('intraday');
      d['history'] = [for (var i = newest; i > newest - 3; i--) {'id': i, 'as_of': '2026-12-15 15:${10 + i}', 'n_hits': 3}];
      (d['scan'] as Map)['id'] = int.tryParse(r.url.queryParameters['id'] ?? '') ?? newest;
      return answer(d);
    });
    await go(t, 'Intraday');
    Future<void> choose(int id) async {
      await t.tap(find.byType(DropdownButton<int>).first);
      await t.pumpAndSettle();
      await t.tap(find.textContaining('3:${10 + id} PM').last);
      await t.pumpAndSettle();
    }
    await choose(4);
    app.scansDone.value++;
    await t.pumpAndSettle();
    expect(asked, contains('4'));
    expect(asked.last, '4', reason: '$asked');                                      // reading an earlier one: it stays
    await choose(5);
    newest = 6;
    app.scansDone.value++;
    await t.pumpAndSettle();
    expect(asked.last, isNull);                                   // the newest one: new scans follow
  });

  testWidgets('every section fits the smallest window, with room for its list', (t) async {
    await pump(t, (r) async => null);
    t.view.physicalSize = const Size(880, 480);
    await t.pumpAndSettle();
    for (final s in ['Top 10', 'Intraday', 'End of day', 'AI models', 'Paper trading', 'The Check Post', 'Connectors', 'Health', 'Settings']) {
      await t.ensureVisible(find.text(s).first);
      await go(t, s);
      expect(t.takeException(), isNull, reason: s);
    }
    await t.ensureVisible(find.text('Intraday').first);
    await go(t, 'Intraday');
    expect(t.getRect(find.byType(ListView).last).height, greaterThan(120));
    await t.ensureVisible(find.text('Paper trading').first);
    await go(t, 'Paper trading');
    await t.tap(find.text('Capital and risk'));
    await t.pump();
    await t.pump(const Duration(milliseconds: 500));
    await t.ensureVisible(find.text('Trailing stop, new delivery trades'));
    await t.pump(const Duration(milliseconds: 300));
    expect(find.text('Trailing stop, new delivery trades').hitTestable(), findsOneWidget);
    expect(find.text('Save').hitTestable(), findsOneWidget);
    await t.tap(find.text('Cancel').last);
    await t.pump(const Duration(seconds: 6));
  });

  testWidgets('a sell from the end-of-day list is intraday: shorts are not delivery', (t) async {
    final short = {...plan, 'side': 'sell', 'entry': 4050.0, 'stop': 4100.0, 'target1': 3975.0, 'target2': 3900.0};
    final (_, fake) = await pump(t, (r) async {
      if (r.url.path != '/api/ps/scan') return null;
      final d = scan('eod');
      ((d['filters'] as List).first['hits'] as List).first['plan'] = short;
      return answer(d);
    });
    await go(t, 'End of day');
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Place paper sell'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/paper/order']!['side'], 'sell');
    expect(fake.posts['/api/ps/paper/order']!['product'], 'intraday');
  });

  testWidgets('a quantity may be typed with a comma, and a market order waiting for a price says so', (t) async {
    final (_, fake) = await pump(t, (r) async => r.url.path == '/api/ps/paper/order'
        ? answer({'ok': true, 'trade': {'symbol': 'TCS', 'side': 'buy', 'qty': 1200, 'status': 'pending', 'price': null}})
        : null);
    await go(t, 'Intraday');
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Quantity'), '1,200');
    await t.pump();
    expect(find.byKey(const Key('ticket-problem')), findsNothing);
    await t.tap(find.text('Place paper buy'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/paper/order'], isNull);                  // answered above
    expect(find.textContaining('₹.'), findsNothing);
    expect(find.textContaining('Buy 1200 TCS when a live price arrives'), findsOneWidget);
  });

  testWidgets('a price of 0 is not a market order, and an order that ended at once is not called waiting', (t) async {
    await pump(t, (r) async => r.url.path == '/api/ps/paper/order'
        ? answer({'ok': true, 'trade': {'symbol': 'TCS', 'side': 'buy', 'qty': 5, 'status': 'cancelled', 'price': null, 'note': 'Not filled: at 1,000.50 the target was already passed.'}})
        : null);
    await go(t, 'Intraday');
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    final entry = find.widgetWithText(TextField, 'Entry price'), was = t.widget<TextField>(entry).controller!.text;
    await t.enterText(entry, '0');
    await t.pump();
    expect(find.text('The entry price must be more than 0.'), findsOneWidget);
    await t.enterText(entry, was);
    await t.pump();
    await t.tap(find.text('Place paper buy'));
    await t.pumpAndSettle();
    expect(find.textContaining('the target was already passed'), findsOneWidget);
    expect(find.textContaining('waiting'), findsNothing);
  });

  testWidgets('what you typed in the ticket stays when the first price answer is late', (t) async {
    final gate = Completer<void>();
    await pump(t, (r) async {
      if (r.url.path != '/api/ps/paper/quote') return null;
      await gate.future;
      return null;
    });
    await go(t, 'Paper trading');
    await t.enterText(find.byType(TextField).first, 'TATA');
    await t.pump(const Duration(milliseconds: 200));
    await t.pumpAndSettle();
    await t.tap(find.text('Trade').first);
    await t.pump(const Duration(milliseconds: 500));
    await t.enterText(find.widgetWithText(TextField, 'Entry price'), '700');
    await t.enterText(find.widgetWithText(TextField, 'Quantity'), '3');
    gate.complete();
    await t.pumpAndSettle();
    expect(find.text('700'), findsOneWidget);
    expect(find.text('3'), findsWidgets);
  });

  testWidgets('the stop and target box takes 4,060.50 and closes cleanly on Cancel', (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'Paper trading');
    await t.tap(find.byTooltip('Change stop, targets or trailing').first);
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(TextField, 'Stop (empty for none)'));
    await t.pump();
    await t.tap(find.descendant(of: find.byType(AlertDialog), matching: find.text('Cancel')));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    await t.tap(find.byTooltip('Change stop, targets or trailing').first);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Stop (empty for none)'), '4,060.50');
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/paper/modify']!['stop'], '4060.50');
    expect(t.takeException(), isNull);
  });

  testWidgets('a connector the engine refuses says why and keeps what you typed', (t) async {
    final (_, fake) = await pump(t, (r) async =>
        r.url.path == '/api/ps/connectors/add' ? answer({'ok': false, 'error': 'The address must start with https://'}, 400) : null);
    await go(t, 'Connectors');
    await t.enterText(find.widgetWithText(TextField, 'Name'), 'mine');
    await t.enterText(find.widgetWithText(TextField, 'Address'), 'ftp://x');
    await t.tap(find.text('Add'));
    await t.pumpAndSettle();
    expect(find.text('The address must start with https://'), findsOneWidget);
    expect(find.text('ftp://x'), findsOneWidget);
    expect(fake.posts['/api/ps/connectors/test'], isNull);
  });

  testWidgets('switching the AI list while the first one is still read loads the second at once', (t) async {
    final gate = Completer<void>();
    await pump(t, (r) async {
      if (r.url.path == '/api/ps/ai/picks') await gate.future;
      return null;
    });
    await t.tap(find.text('AI models').first);
    await t.pump(const Duration(milliseconds: 300));
    await t.tap(find.text('Next 5 days'));
    await t.pump(const Duration(milliseconds: 300));
    gate.complete();
    await t.pump(const Duration(seconds: 1));
    await t.pump(const Duration(seconds: 1));
    expect(find.text('Small tested edge'), findsOneWidget);
    await t.pumpWidget(const SizedBox());
  });

  testWidgets("a condition's number boxes show the numbers it uses", (t) async {
    final (_, fake) = await pump(t, (r) async => null);
    await go(t, 'The Check Post');
    await t.tap(find.text('Add screener'));
    await t.pumpAndSettle();
    expect(find.widgetWithText(TextField, '14'), findsOneWidget);                      // RSI(14)
    await t.tap(find.text('RSI').first);
    await t.pumpAndSettle();
    await t.tap(find.text('CCI').last, warnIfMissed: false);
    await t.pumpAndSettle();
    final cci = (fixture('ps_screener_catalog')['indicators'] as List).firstWhere((i) => i['key'] == 'cci') as Map;
    final n = ((cci['params'] as List).firstWhere((p) => p['type'] == 'int') as Map)['default'];
    expect(find.widgetWithText(TextField, '$n'), findsOneWidget);
    expect(find.widgetWithText(TextField, '14'), findsNothing);
    await t.enterText(find.widgetWithText(TextField, '60'), '1,250.5');
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Name of the screener'), 'x');
    await t.tap(find.text('Save screener'));
    await t.pumpAndSettle();
    expect(((fake.posts['/api/ps/screeners/save']!['definition'] as Map)['all'] as List).first['ref'], 1250.5);
  });

  testWidgets('settings show the latest scripts and paper money each time they are opened', (t) async {
    var made = 0;
    var capital = 100000.0;
    await pump(t, (r) async {
      if (r.url.path == '/api/ps/changes') {
        return answer({'on': false, 'total': made, 'changes': [for (var i = 0; i < made; i++) {'n': i, 'name': 'Script $i', 'version': 1, 'kind': 'indicator', 'action': 'saved', 'time': 1797400000}]});
      }
      if (r.url.path == '/api/ps/paper') {
        final d = fixture('ps_paper');
        (d['settings'] as Map)['capital'] = capital;
        return answer(d);
      }
      return null;
    });
    await go(t, 'Settings');
    await go(t, 'Top 10');
    made = 1;
    capital = 250000;
    await go(t, 'Settings');
    expect(find.text('₹2.50 L'), findsOneWidget);
    await t.scrollUntilVisible(find.text('Script 0, version 1'), 400, scrollable: find.descendant(of: find.byType(ListView).last, matching: find.byType(Scrollable)).first);
    expect(find.text('Script 0, version 1'), findsOneWidget);
  });

  testWidgets("today's alerts say when they could not be read", (t) async {
    await pump(t, (r) async => r.url.path == '/api/ps/alerts' ? answer({'error': 'the engine is busy'}, 500) : null);
    await t.tap(find.byKey(const Key('alerts-bell')));
    await t.pumpAndSettle();
    expect(find.text('No intraday alerts today.'), findsNothing);
    expect(find.textContaining('the engine is busy'), findsOneWidget);
  });

  testWidgets('a daily scan names its newest candle by the day, and a cancelled order shows just when', (t) async {
    await pump(t, (r) async {
      if (r.url.path == '/api/ps/scan') {
        final d = scan('eod');
        (d['scan'] as Map)['candle'] = '2026-12-15 00:00';
        return answer(d);
      }
      if (r.url.path == '/api/ps/paper') {
        final d = fixture('ps_paper');
        final h = Map<String, dynamic>.from((d['history'] as List).first as Map);
        d['history'] = [h];
        h.addAll({'status': 'cancelled', 'exit_reason': null, 'note': null, 'exit_time': '2026-12-15 11:05:00'});
        return answer(d);
      }
      return null;
    });
    await go(t, 'End of day');
    expect(find.textContaining('newest candle 15 Dec'), findsWidgets);
    expect(find.textContaining('12:00 AM'), findsNothing);
    await go(t, 'Paper trading');
    expect(find.text('15 Dec, 11:05 AM'), findsOneWidget);
  });

  testWidgets('the sharing notice stays until it is read, and only then the engine is told', (t) async {
    var asked = 0, told = 0;
    Future<http.Response?> engine(http.Request r) async {
      if (r.url.path == '/api/ps/changes/told') {
        told++;
        return answer({'ok': true});
      }
      if (r.url.path != '/api/ps/changes') return null;
      return asked++ == 0 ? answer({'error': 'starting'}, 500) : answer({'shared': true, 'shared_told': told > 0});
    }

    final (app, _) = await pump(t, engine);
    asked = 0;
    final where = t.element(find.byType(Shell));
    unawaited(tellAboutSharing(where, app.engine));
    await t.pump(const Duration(seconds: 3));                 // the first question failed: it is asked again
    await t.pumpAndSettle();
    expect(find.textContaining("developer's private repository"), findsOneWidget);
    await t.tapAt(const Offset(5, 5));
    await t.pumpAndSettle();
    expect(find.text('Got it'), findsOneWidget);
    expect(told, 0);
    await t.tap(find.text('Got it'));
    await t.pumpAndSettle();
    expect(find.text('Got it'), findsNothing);
    expect(told, 1);
    await tellAboutSharing(where, app.engine);                // the next launch: not shown again
    await t.pumpAndSettle();
    expect(find.text('Got it'), findsNothing);
  });

  testWidgets('unticking every alert filter means no alerts, and all of them again is the usual setting', (t) async {
    var saved = <int>[4, 1005];                               // 1005: a screener deleted since
    final (app, _) = await pump(t, (r) async {
      if (r.method == 'POST' && r.url.path == '/api/ps/settings') {
        saved = [for (final x in (jsonDecode(r.body) as Map)['notify_filters'] as List) x as int];
        return answer({'ok': true});
      }
      return r.url.path == '/api/ps/status' ? answer(statusWith({'notify_filters': saved})) : null;
    });
    await t.pumpWidget(PanchasutraApp(home: AppScope(state: app, child: const Scaffold(body: SingleChildScrollView(child: NotificationsCard())))));
    await t.pumpAndSettle();
    List<bool> on() => [for (final c in t.widgetList<FilterChip>(find.byType(FilterChip))) c.selected];
    Future<void> tap(int i) async {
      await t.tap(find.byType(FilterChip).at(i));
      await t.pumpAndSettle();
    }

    expect(on().where((x) => x), hasLength(1));
    await tap(on().indexOf(true));
    expect(saved, [0]);
    expect(on(), everyElement(isFalse));
    expect(find.textContaining('No filters ticked, so no alerts'), findsOneWidget);
    for (var i = 0; i < on().length; i++) {
      await tap(i);
    }
    expect(saved, isEmpty);                                   // all of them, screeners made later too
    expect(on(), everyElement(isTrue));
    expect(find.textContaining('Filters: all of them'), findsOneWidget);
  });

  testWidgets('the Top 10 shows at once and its reasons fill in when the engine has them', (t) async {
    var asked = 0;
    await pump(t, (r) async {
      if (r.url.path != '/api/ps/score') return null;
      asked++;
      final d = jsonDecode(jsonEncode(score('eod'))) as Map<String, dynamic>;
      if (asked > 1) return answer(d);
      for (final e in d['top'] as List) {
        (e as Map)
          ..['why'] = null
          ..['why_pending'] = true;
      }
      return answer({...d, 'why_pending': true});
    });
    await go(t, 'Top 10');
    final first = asked;
    expect(first, 1);
    expect(find.textContaining('Being worked out'), findsWidgets);
    await t.pump(const Duration(seconds: 4));
    await t.pumpAndSettle();
    expect(asked, 2);
    expect(find.textContaining('Being worked out'), findsNothing);
    await t.pump(const Duration(seconds: 10));
    expect(asked, 2);                                          // not asked for ever
  });

  test('Market Lab opens next time on the page it was left on, the dashboard included', () {
    String? of(String u) => labPage(Uri.parse('http://127.0.0.1:8810$u'));
    expect(of('/'), '/');
    expect(of('/panchasutra.html'), '/panchasutra.html');
    expect(of('/#/sector/Energy'), '/');
    expect(of('/auth?code=abc&next=/'), isNull);
    expect(of('/stock.html?sym=TCS'), isNull);
    expect(labPage(Uri.parse('https://kite.zerodha.com/connect/login.html')), isNull);
  });
}
