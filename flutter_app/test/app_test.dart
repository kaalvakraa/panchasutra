// Every section of the app, against a fake engine that answers like the real one (fixtures/ holds real answers
// from engine.py for the filters, brokers and status).
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/main.dart';
import 'package:panchasutra/screens/health.dart';
import 'package:panchasutra/screens/settings.dart';
import 'package:panchasutra/scroll.dart';
import 'package:panchasutra/state.dart';
import 'package:panchasutra/theme.dart';
import 'package:panchasutra/ui_state.dart';
import 'package:panchasutra/widgets.dart';

Map<String, dynamic> fixture(String name) => jsonDecode(File('test/fixtures/$name.json').readAsStringSync()) as Map<String, dynamic>;

final why = {
  'method': 'SHAP',
  'chance': 0.61,
  'average': 0.52,
  'what': 'close higher 5 trading days later',
  'text': 'The model gives RELIANCE a 61% chance to close higher 5 trading days later, against 52% for the average stock.',
  'items': [
    {'feature': 'rsi14', 'label': 'RSI (14)', 'value': 63.2, 'shown': '63', 'shap': 0.21, 'points': 5.1},
    {'feature': 'rvol', 'label': 'Volume vs its 20-bar average', 'value': 2.4, 'shown': '2.4x', 'shap': 0.12, 'points': 2.9},
    {'feature': 'ret5', 'label': 'Change over the last 5 bars', 'value': 6.0, 'shown': '+6.0%', 'shap': -0.04, 'points': -1.0},
  ],
  'model': {'trained': 1797400000, 'rows': 380000, 'auc': 0.54, 'stocks': 480},
};

Map<String, dynamic> score(String kind) => {
      'kind': kind,
      'scans': [
        {'id': 3, 'kind': 'eod', 'as_of': '2026-12-15 15:30', 'n_symbols': 480, 'n_hits': 41}
      ],
      'ranked': 37,
      'top': [
        for (var i = 1; i <= 10; i++)
          {
            'rank': i,
            'symbol': i == 1 ? 'RELIANCE' : 'STOCK$i',
            'matched': 12 - i,
            'of': 21,
            'score': i == 3 ? 2 : 6 - i / 2,
            'long_score': i == 3 ? 2 : 6 - i / 2,
            'short_score': i == 3 ? 2 : 0,
            'families_of': 9,
            'direction': i == 3 ? 'conflict' : 'long',
            'family_names': {
              'long': ['Breakouts', 'Momentum'],
              'short': i == 3 ? ['Breakdowns'] : <String>[],
              'setup': <String>[],
            },
            'trade': {
              'tag': i == 1 ? 'Cash long' : 'Watch only',
              'tradable': i == 1,
              'why': i == 1 ? 'Can be bought in cash' : 'Two sides agree at once',
              'warnings': i == 1 ? ['Results on 18 Dec'] : <String>[],
            },
            'bull': 9 - (i ~/ 2),
            'bear': i % 3,
            'lean': 'mostly bullish',
            'close': 1234.5 + i,
            'rvol': 1.8,
            'closeness': 80,
            'explanation': 'Matches several daily filters.',
            'filters': [
              {
                'id': 4,
                'title': 'Daily breakout',
                'bias': 'bull',
                'timeframe': '1d',
                'is_new': i == 1,
                'conditions': [
                  {'text': 'Close > 20 EMA', 'values': {'lhs': 1250.0, 'rhs': 1200.0}}
                ]
              }
            ],
            'near': [
              {'filter_id': 9, 'title': 'Volume burst', 'missing': 'Volume > 2 x 20-day average'}
            ],
            'why': i == 2 ? null : why,
          }
      ],
      'model': why['model'],
    };

const plan = {
  'side': 'buy', 'entry': 4105.05, 'stop': 4060.0, 'target1': 4172.6, 'target2': 4240.2, 'risk': 45.05, 'risk_pct': 1.0,
  'rr': 1.5, 'rr2': 3.0, 'qty': 22, 'atr': 38.2, 'risk_rupees': 991.1, 'capital_needed': 90311.1, 'timeframe': '15m',
  'bar': '2026-12-15 15:15', 'basis': 'From the 15-minute bar of 15:15: one tick over its high, stop under its low.',
};

Map<String, dynamic> scan(String kind) => {
      'scan': {'id': 5, 'kind': kind, 'as_of': '2026-12-15 15:25', 'n_symbols': 210, 'n_hits': 3, 'source': 'Yahoo', 'note': '1 dropped after checking the broker\'s candles'},
      'history': [
        {'id': 5, 'as_of': '2026-12-15 15:25', 'n_hits': 3},
        {'id': 4, 'as_of': '2026-12-15 15:20', 'n_hits': 2},
      ],
      'filters': [
        {
          'id': 1,
          'title': 'Opening range breakout',
          'bias': 'bull',
          'timeframe': '15-minute',
          'enabled': true,
          'rank_by': 'rvol',
          'hits': [
            {
              'symbol': 'TCS',
              'close': 4100.2,
              'rank_value': 2.5,
              'is_new': true,
              'suspect': 'broker and Yahoo prices 4.0% apart',
              'forming': true,
              'bar_close': '2026-12-15 15:30:00+05:30',
              'first_seen': '2026-12-15T15:20:04+05:30',
              'verified': 'sampled',
              'trade': {'tag': 'Cash long', 'tradable': true, 'why': 'Can be bought in cash', 'warnings': ['Ex-dividend tomorrow']},
              'plan': plan,
              'conditions': [
                {'text': 'Close > first 15-minute high', 'values': {'lhs': 4100.2, 'rhs': 4090.0}}
              ]
            }
          ]
        },
        {'id': 2, 'title': 'Hourly squeeze', 'bias': 'bear', 'timeframe': '1-hour', 'enabled': false, 'hits': []},
      ],
    };

class Fake {
  final posts = <String, Map<String, dynamic>>{};
  bool liveQuotes = false;
  double tcs = 4110.0;
  final connectors = <Map<String, dynamic>>[];
  Map<String, dynamic> conn() => {
        'connectors': connectors,
        'suggested': [
          for (final s in [
            {'name': 'nse-bhavcopy', 'url': 'https://mcp.nseindia.in/bhavcopy/cm/mcp', 'about': 'NSE end-of-day prices'},
            {'name': 'cm-market', 'url': 'https://mcp.nseindia.in/cmmkt/mcp', 'about': 'NSE cash market'},
          ])
            if (!connectors.any((c) => c['url'] == s['url'])) s
        ],
        'eod_tool': null,
        'eod_source': connectors.any((c) => c['test'] != null) ? {'connector': 'nse-bhavcopy', 'tool': 'get_equity_history'} : null,
        'nse': {'error': null},
      };
  Map<String, dynamic>? broker;

  /// The market's condition in /api/ps/status (null: an engine that does not send it).
  Map<String, dynamic>? market;
  late final client = MockClient((r) async {
    final p = r.url.path;
    Map<String, dynamic> body;
    if (r.method == 'POST') {
      posts[p] = jsonDecode(r.body) as Map<String, dynamic>;
      expect(r.headers['X-Requested-With'], 'marketlab');
      final b = posts[p]!;
      if (p == '/api/ps/connectors/add') {
        connectors.add({'name': b['name'], 'url': b['url'], 'enabled': true, 'test': null});
      } else if (p == '/api/ps/connectors/test') {
        connectors.firstWhere((c) => c['name'] == b['name'])['test'] = {
          'ok': true,
          'server': {'name': 'nse'},
          'tools': [
            {'name': 'get_equity_history', 'description': 'Daily prices', 'inputs': [{'name': 'symbol', 'required': true}]},
            {'name': 'get_quote', 'description': 'Delayed quote', 'inputs': []},
          ],
        };
      } else if (p == '/api/ps/screeners/parse') {
        return http.Response(jsonEncode(fixture('ps_screener_parse')), 200, headers: {'content-type': 'application/json; charset=utf-8'});
      } else if (p == '/api/ps/screeners/test') {
        body = {
          'ok': true,
          'matches': [
            {'symbol': 'TCS', 'close': 4110.0, 'conditions': []}
          ],
          'count': 1,
          'checked': 180,
          'missing': 0,
          'scan': 'eod',
          'timeframe': '1d',
        };
        return http.Response(jsonEncode(body), 200, headers: {'content-type': 'application/json; charset=utf-8'});
      } else if (p == '/api/ps/connectors/call') {
        body = {'ok': true, 'text': 'RELIANCE close 1,512.40', 'data': null};
        return http.Response(jsonEncode(body), 200, headers: {'content-type': 'application/json; charset=utf-8'});
      }
      body = p == '/api/ps/paper/order'
          ? {
              'trade': {...b, 'id': 9, 'status': b['price'] == null ? 'open' : 'pending', 'fill_price': b['price'] == null ? tcs : null}
            }
          : {
              'ok': true,
              if (p == '/api/ps/stream') 'list': ['RELIANCE', 'TCS'],
              if (p == '/api/ps/paper/export') 'path': r'C:\Users\me\Panchasutra\data\ps\exports\paper_trades.csv',
              'started': 'eod'
            };
    } else {
      body = switch (p) {
        '/api/ps/status' => {
            ...fixture('ps_status'),
            'sources': {'RELIANCE': 'stream', 'TCS': 'poll'},
            'broker': ?broker,
            'market_check': ?market,
            'jobs': [
              {'id': 'download', 'label': 'Downloading price history (first run)', 'done': 50, 'total': 200, 'percent': 25}
            ],
            'explainer': {
              'training': null,
              'progress': '',
              'error': null,
              'models': {'eod': why['model'], 'intraday': null}
            },
          },
        '/api/ps/filters' => fixture('ps_filters'),
        '/api/ps/screeners/catalog' => fixture('ps_screener_catalog'),
        '/api/ps/screeners' => {'screeners': [], 'limit': 50},
        '/api/ps/ledger' => {
            'filters': {
              '1': {'signals': 42, 'resolved': 40, 'started': 31, 'win_rate': 55, 'avg_r': 0.21, 'expectancy': 0.21},
              '2': {'signals': 3, 'resolved': 0, 'started': 0, 'win_rate': null, 'avg_r': null},
            },
            'families': {},
            'total': 45,
          },
        '/api/rt/brokers' => fixture('rt_brokers'),
        '/api/rt/status' => fixture('rt_status'),
        '/api/ps/ai/picks' => fixture('ps_ai'),
        '/api/ps/forecast' => fixture('ps_forecast'),
        '/api/ps/changes' => fixture('ps_changes'),
        '/api/ps/score' => score(r.url.queryParameters['kind'] ?? 'eod'),
        '/api/ps/scan' => scan(r.url.queryParameters['kind'] ?? 'eod'),
        '/api/ps/connectors' => conn(),
        '/api/ps/paper' => fixture('ps_paper'),
        '/api/ps/about' => {
            'version': '0.2.0.41',
            'commit': 'abc1234',
            'fingerprints': [
              {'name': 'Panchasutra.exe', 'sha256': 'ab' * 32}
            ],
          },
        '/api/ps/notices' => {'text': 'Market Lab\n  Licence: MIT'},
        '/api/ps/broker/check' => {'ok': true, 'text': 'Connected: 1 stream healthy, 95 stocks, last message 0.8 s ago.'},
        '/api/ps/paper/search' => {
            'results': [
              if ('TATA MOTORS TATAMOTORS'.contains(r.url.queryParameters['q'] ?? '-'))
                {'symbol': 'TATAMOTORS', 'name': 'Tata Motors Ltd', 'quote': {'ltp': 742.3, 'src': 'polled', 't': 1797400000, 'chg_pct': 1.2}}
            ]
          },
        '/api/ps/paper/quote' => {
            'symbol': r.url.queryParameters['symbol'],
            'quote': {'ltp': tcs, 'src': 'live', 't': 1797400000, 'chg_pct': 0.4},
            'feed': {'text': 'FYERS streams 100 stocks live.'},
            'plan': plan,
          },
        '/api/ps/quotes' => {
            'quotes': liveQuotes ? {'TCS': {'ltp': tcs, 'src': 'live', 't': 1797400000, 'chg_pct': 0.4}} : {},
            'feed': {'text': 'FYERS streams 100 stocks live.'},
            'market': 'open',
          },
        '/api/ps/health' => {
            'on': true,
            'hold': false,
            'sources': {
              'broker': {'state': 'recovering', 'since': 1797400000, 'why': 'no prices for 90 seconds'},
              'yahoo': {'state': 'ok', 'since': null, 'why': null},
              'nse': {'state': 'down', 'since': 1797400000, 'why': 'NSE gave nothing back'},
            },
            'verify': {'checked': 12, 'kept': 10, 'dropped': 2, 'sampled': 3, 'error': null},
            'symbols': {
              'unmapped': [
                {'symbol': 'OLDCO', 'now': 'NEWCO'}
              ],
              'renamed': [
                {'isin': 'INE000X01011', 'old': 'OLDCO', 'new': 'NEWCO', 'found': '2026-12-14'}
              ],
              'checked': 1797400000,
              'total': 210,
            },
            'adjustments': [
              {'symbol': 'TCS', 'ex_date': '2026-12-10', 'factor': 0.5, 'source': 'nse'}
            ],
            'suspect': [
              {'symbol': 'INFY', 'why': 'broker and Yahoo prices 4.0% apart', 'since': 1797400000, 'kind': 'intraday', 'until': 1797403600}
            ],
            'events': [
              {'t': 1797400100, 'time': '13:45:10', 'kind': 'stream_back', 'level': 'info', 'symbol': null, 'source': 'broker', 'what': 'Broker prices are flowing again', 'done': 'Live prices back in use'},
              {'t': 1797400000, 'time': '13:31:02', 'kind': 'bad_price', 'level': 'repair', 'symbol': 'TCS', 'source': 'broker', 'what': 'A price 15% away from the last one', 'done': 'Dropped it'},
            ],
            'counts': {'bad_price': 1, 'stream_back': 1},
          },
        '/api/ps/progress' => {
            'jobs': [
              {'id': 'download', 'label': 'Downloading price history (first run)', 'done': 100, 'total': 200, 'percent': 50}
            ]
          },
        _ => {'error': 'not found'},
      };
    }
    return http.Response(jsonEncode(body), body['error'] != null ? 404 : 200, headers: {'content-type': 'application/json; charset=utf-8'});
  });
}

Future<(AppState, Fake)> pumpApp(WidgetTester t) async {
  UiState.reset();   // each test starts as a first run: Top 10, nothing folded
  t.view.physicalSize = const Size(1500, 1000);
  t.view.devicePixelRatio = 1;
  addTearDown(t.view.reset);
  final fake = Fake();
  final app = AppState(Engine.forTest('http://127.0.0.1:8810', fake.client));
  await app.refresh();
  await t.pumpWidget(PanchasutraApp(home: AppScope(state: app, child: const Shell())));
  await t.pumpAndSettle();
  return (app, fake);
}

void main() {
  testWidgets('top 10 shows the ranking, the source tag and the SHAP explanation', (t) async {
    await pumpApp(t);
    expect(find.text('Market Lab'), findsWidgets);
    await t.tap(find.text('Top 10'));
    await t.pumpAndSettle();
    expect(find.text('Top 10 score'), findsOneWidget);
    // all ten in the ranked list, the first one's details beside it
    for (final s in ['RELIANCE', 'STOCK2', 'STOCK10']) {
      expect(find.text(s), findsWidgets);
    }
    expect(find.text('live stream'), findsOneWidget);
    expect(find.text('What the 5-day model sees'), findsOneWidget);
    expect(find.text('test AUC 0.54'), findsOneWidget);
    expect(find.textContaining('does not decide the Top 10'), findsOneWidget);
    // the family score, how it can be traded and its warning
    expect(find.text('Cash long'), findsWidgets);
    expect(find.text('Results on 18 Dec'), findsOneWidget);
    expect(find.textContaining('Breakouts, Momentum'), findsOneWidget);
    expect(find.text('of 9 families'), findsOneWidget);
    expect(find.text('conflict'), findsOneWidget);
    await t.tap(find.text('What the 5-day model sees'));
    await t.pumpAndSettle();
    expect(find.textContaining('61% chance'), findsWidgets);
    expect(find.text('+5.1 pts'), findsOneWidget);
    expect(find.text('-1.0 pts'), findsOneWidget);
    expect(find.text('#4 Daily breakout'), findsOneWidget);
    expect(find.textContaining('One condition short'), findsOneWidget);
    await t.tap(find.text('STOCK2'));
    await t.pumpAndSettle();
    expect(find.textContaining('model is not trained yet'), findsWidgets);
    // the arrow keys move through the list
    await t.sendKeyEvent(LogicalKeyboardKey.arrowDown);
    await t.pumpAndSettle();
    expect(find.textContaining('does not decide the Top 10'), findsWidgets);
    expect(find.text('STOCK3'), findsNWidgets(2));
    await t.tap(find.text('Both'));
    await t.pumpAndSettle();
    expect(find.text('RELIANCE'), findsWidgets);
  });

  testWidgets('top 10 on a narrow window shows one card per stock', (t) async {
    await pumpApp(t);
    t.view.physicalSize = const Size(1050, 1000);
    await t.tap(find.text('Top 10'));
    await t.pumpAndSettle();
    expect(find.text('RELIANCE'), findsOneWidget);
    expect(find.text('What the 5-day model sees'), findsWidgets);
    await t.tap(find.text('What the 5-day model sees').first);
    await t.pumpAndSettle();
    expect(find.textContaining('61% chance'), findsWidgets);
  });

  testWidgets('intraday and end of day scans list the hits and run on demand', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    expect(find.text('Intraday scan (every 5 minutes)'), findsOneWidget);
    expect(find.textContaining('#1 Opening range breakout'), findsOneWidget);
    expect(find.text('TCS'), findsOneWidget);
    expect(find.text('polled'), findsOneWidget);
    expect(find.text('STOCK'), findsOneWidget);                       // column labels
    expect(find.text('1 condition'), findsOneWidget);
    // the stock's name opens its chart window; the rest of the row opens the details
    await t.tap(find.text('TCS'));
    await t.pumpAndSettle();
    expect(find.text('TCS chart'), findsOneWidget);
    expect(find.textContaining('#1 Opening range breakout', findRichText: true), findsWidgets);
    expect(find.textContaining('opens inside the app on Windows'), findsOneWidget);
    await t.tap(find.byTooltip('Close the chart'));
    await t.pumpAndSettle();
    expect(find.text('TCS chart'), findsNothing);
    await t.tapAt(t.getCenter(find.text('TCS')) + const Offset(260, 0));
    await t.pumpAndSettle();
    expect(find.text('Self-healing marked this signal: broker and Yahoo prices 4.0% apart.'), findsOneWidget);
    expect(find.textContaining('Close > first 15-minute high'), findsOneWidget);
    // search and hiding empty filters
    await t.enterText(find.widgetWithText(TextField, 'Find a stock'), 'INFY');
    await t.pumpAndSettle();
    expect(find.text('TCS'), findsNothing);
    await t.enterText(find.widgetWithText(TextField, 'Find a stock'), '');
    await t.tap(find.text('Hide filters with no hits'));
    await t.pumpAndSettle();
    expect(find.textContaining('#2 Hourly squeeze'), findsNothing);
    expect(find.text('TCS'), findsOneWidget);
    // folding a filter
    await t.tap(find.textContaining('#1 Opening range breakout'));
    await t.pumpAndSettle();
    expect(find.text('TCS'), findsNothing);
    await t.tap(find.text('Run now').hitTestable());
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/run'], {'kind': 'intraday'});
    await t.tap(find.text('End of day').first);
    await t.pumpAndSettle();
    expect(find.text('End-of-day scan'), findsOneWidget);
  });

  testWidgets('the 28 filters section lists every filter and switches one off', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('28 filters'));
    await t.pumpAndSettle();
    expect(find.text('The 28 filters'), findsOneWidget);
    expect(find.textContaining('28 of 28 switched on'), findsOneWidget);
    expect(find.text('Record: 42 signals, 31 played out, 55% won, average +0.21R after charges'), findsOneWidget);
    expect(find.text('Record: 3 signals logged, none played out yet'), findsOneWidget);
    expect(find.text('Record: no signals logged yet'), findsWidgets);
    await t.tap(find.byType(Switch).first);
    await t.pumpAndSettle();
    expect((fake.posts['/api/ps/settings']!['disabled'] as List).length, 1);
    await t.enterText(find.byType(TextField).first, 'zzzz-no-such-filter');
    await t.pumpAndSettle();
    // no filter's switch is left (the status bar's intraday scanning switch stays)
    expect(find.byWidgetPredicate((w) => w is Switch && !'${w.key}'.contains('intraday-switch')), findsNothing);
  });

  testWidgets('settings has the broker, stream, scan and SHAP sections and no AI key', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Settings'));
    await t.pumpAndSettle();
    expect(find.text('Your broker (live prices)'), findsOneWidget);
    expect(find.textContaining('Anthropic', skipOffstage: false), findsNothing);
    expect(find.textContaining('API key for', skipOffstage: false), findsNothing);
    final list = find.ancestor(of: find.text('Your broker (live prices)'), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Save scan settings'), 200, scrollable: list);
    await t.ensureVisible(find.text('Save scan settings'));
    await t.pumpAndSettle();
    expect(find.text('Scans'), findsOneWidget);
    await t.tap(find.text('Save scan settings'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/settings']!.keys.toSet(),
        {'free_intraday_universe', 'eod_time', 'apply_fixes', 'record_ticks', 'early_forming', 'tray_until_eod', 'seal_grace', 'eod_fresh_pct',
         'feed_apart_pct', 'stream_all_brokers', 'market_sizing'});
    expect(fake.posts['/api/ps/settings']!['seal_grace'], '20');
    expect(fake.posts['/api/ps/settings']!['tray_until_eod'], true);
    expect(find.text("Record today's prices for replay", skipOffstage: false), findsOneWidget);
    // the broker card has scrolled out of the lazily built list, so find the list from what is on screen now
    final list2 = find.ancestor(of: find.text('Save scan settings'), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Retrain now'), 200, scrollable: list2);
    await t.ensureVisible(find.text('Retrain now'));
    await t.pumpAndSettle();
    expect(find.text('What the 5-day model sees'), findsOneWidget);
    await t.tap(find.text('Retrain now'));
    await t.pumpAndSettle();
    expect(fake.posts.containsKey('/api/ps/train-explainer'), isTrue);
  });

  testWidgets('health shows sources, doubtful stocks and what self-healing did, and switches post', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Health'));
    await t.pumpAndSettle();
    expect(find.textContaining('Self-healing is on'), findsOneWidget);
    expect(find.text('Broker: coming back'), findsOneWidget);
    expect(find.text('NSE: down'), findsOneWidget);
    expect(find.text('INFY'), findsOneWidget);
    expect(find.text('TCS: A price 15% away from the last one'), findsOneWidget);
    expect(find.text('Dropped it'), findsOneWidget);
    await t.tap(find.text('Hold back signals on doubtful prices'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/settings'], {'heal_hold': true});
    expect(find.textContaining('checked against the broker', skipOffstage: false), findsOneWidget);
    expect(find.textContaining('2 dropped because they did not hold', skipOffstage: false), findsOneWidget);
    expect(find.textContaining('OLDCO (now NEWCO)', skipOffstage: false), findsOneWidget);
    expect(find.textContaining('TCS on 2026-12-10', skipOffstage: false), findsOneWidget);
  });

  testWidgets("a broker that needs today's login shows a banner that opens Settings", (t) async {
    final (app, fake) = await pumpApp(t);
    expect(find.textContaining("needs today's login"), findsNothing);
    fake.broker = {'state': 'login', 'name': 'FYERS', 'mode': 'fyers', 'error': null, 'keys_unreadable': 0};
    await app.refresh();
    await t.pumpAndSettle();
    expect(find.textContaining("FYERS needs today's login"), findsOneWidget);
    await t.tap(find.text('Log in'));
    await t.pumpAndSettle();
    expect(find.text('Your broker (live prices)'), findsOneWidget);
    fake.broker = {'state': 'connecting', 'name': 'FYERS', 'mode': 'fyers', 'error': null, 'keys_unreadable': 1};
    await app.refresh();
    await t.pumpAndSettle();
    expect(find.textContaining('saved keys could not be read'), findsOneWidget);
  });

  testWidgets("a second broker that needs today's login is named, with the one in use", (t) async {
    final (app, fake) = await pumpApp(t);
    fake.broker = {'state': 'live', 'name': 'Angel One', 'mode': 'angel', 'error': null, 'keys_unreadable': 0, 'second': ['FYERS', 'Zerodha']};
    await app.refresh();
    await t.pumpAndSettle();
    expect(find.textContaining("FYERS and Zerodha can stream more stocks next to Angel One after today's login"), findsOneWidget);
    expect(find.text('Log in'), findsOneWidget);
  });

  testWidgets("the market's condition shows over the lists, with what it does to the quantities", (t) async {
    final (app, fake) = await pumpApp(t);
    await t.tap(find.text('End of day').first);
    await t.pumpAndSettle();
    expect(find.textContaining('Market:'), findsNothing);
    fake.market = {
      'known': true, 'text': 'Nifty falling, below its 200-day average · VIX 24.1 (high)', 'trend': 'down', 'as_of_text': '18 Dec', 'sizing': true,
      'long': {'factor': 0.5, 'why': 'Nifty is in a downtrend'}, 'short': {'factor': 0.5, 'why': 'VIX is high'},
    };
    await app.refresh();
    await t.pumpAndSettle();
    final line = find.textContaining('Market: Nifty falling, below its 200-day average · VIX 24.1 (high) · buys: half quantity · shorts: half quantity · at the close of 18 Dec');
    expect(line, findsOneWidget);
    expect(find.descendant(of: find.byType(MarketLine), matching: find.byIcon(Icons.trending_down)), findsOneWidget);
    fake.market = {'known': false, 'text': "Market condition not known: Nifty's prices are from 01 Dec 2026", 'long': {'why': null}, 'short': {'why': null}};
    await app.refresh();
    await t.pumpAndSettle();
    expect(find.textContaining('Market condition not known'), findsOneWidget);
  });

  testWidgets('light or dark changes the whole app at once and keeps your place', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Settings'));
    await t.pumpAndSettle();
    Color back() => Theme.of(t.element(find.text('Settings').first)).scaffoldBackgroundColor;
    expect(back(), Shades.light.bg);
    await t.scrollUntilVisible(find.text('Next theme'), 300, scrollable: find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first);
    await t.ensureVisible(find.text('Next theme'));
    await t.pumpAndSettle();
    await t.tap(find.text('Next theme'));                          // light -> dark, the next one in the rotation
    await t.pumpAndSettle();
    expect(back(), Shades.dark.bg);
    expect(find.text('Theme now: Dark'), findsOneWidget);          // still on the same screen, at the same place
    final brand = t.widget<Icon>(find.byIcon(Icons.settings).last);
    expect(brand.color ?? Palette.accent, isNot(Shades.light.accent));
    for (final s in Shades.all.skip(2)) {                          // and on through the other four
      await t.tap(find.text('Next theme'));
      await t.pumpAndSettle();
      expect(back(), s.bg, reason: s.label);
      expect(t.takeException(), isNull);
    }
    await t.tap(find.text('Next theme'));
    await t.pumpAndSettle();
    expect(back(), Shades.light.bg);
  });

  testWidgets('a signal on doubtful prices carries a mark', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    expect(find.text('suspect prices'), findsOneWidget);
    expect(find.text('forming'), findsOneWidget);
    expect(find.text('sampled'), findsOneWidget);
    expect(find.text('Cash long'), findsOneWidget);
    expect(find.textContaining('1 dropped after checking'), findsOneWidget);
    await t.tapAt(t.getCenter(find.text('TCS').first) + const Offset(260, 0));
    await t.pumpAndSettle();
    expect(find.text('Ex-dividend tomorrow'), findsOneWidget);
    expect(find.textContaining('First seen 15 Dec, 3:20 PM'), findsOneWidget);
  });

  testWidgets('connectors: add a suggested NSE server, test it, see its tools, try one', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Connectors'));
    await t.pumpAndSettle();
    expect(find.textContaining('End of day: Yahoo'), findsOneWidget);
    expect(find.text('No connectors yet.'), findsOneWidget);
    await t.tap(find.text('Add nse-bhavcopy'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/connectors/add'], {'name': 'nse-bhavcopy', 'url': 'https://mcp.nseindia.in/bhavcopy/cm/mcp'});
    expect(fake.posts['/api/ps/connectors/test'], {'name': 'nse-bhavcopy'});
    expect(find.text('Add nse-bhavcopy'), findsNothing);
    expect(find.text('nse · 2 tools'), findsOneWidget);
    expect(find.textContaining('End of day: NSE, through nse-bhavcopy'), findsOneWidget);
    await t.tap(find.text('What it offers'));
    await t.pumpAndSettle();
    expect(find.text('get_equity_history'), findsOneWidget);
    await t.tap(find.text('Try').first);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'symbol (needed)'), 'RELIANCE');
    await t.tap(find.text('Run'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/connectors/call'], {'name': 'nse-bhavcopy', 'tool': 'get_equity_history', 'arguments': {'symbol': 'RELIANCE'}});
    expect(find.text('RELIANCE close 1,512.40'), findsOneWidget);
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Address'), 'http://example.com');
  });

  testWidgets('progress shows as a bar with a percentage and moves every second', (t) async {
    final (app, _) = await pumpApp(t);
    expect(find.text('25%'), findsOneWidget);
    expect(find.textContaining('Downloading price history (first run) (50 of 200)'), findsOneWidget);
    app.start();
    await t.pump(const Duration(milliseconds: 1100));
    await t.pump();
    await t.pump(const Duration(milliseconds: 100));
    expect(find.text('50%'), findsOneWidget);
    app.dispose();
  });

  testWidgets('market lab tab is there and offers the browser off Windows', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Market Lab').first);
    await t.pumpAndSettle();
    expect(find.text('Open in browser'), findsOneWidget);
  });

  testWidgets('an intraday hit shows its entry, stop and targets, and a paper trade takes the engine prices', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    expect(find.text('ENTRY'), findsOneWidget);
    expect(find.text('4,105.05'), findsWidgets);
    expect(find.text('4,060.00'), findsWidgets);
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    expect(find.text('Paper trade TCS'), findsOneWidget);
    expect(find.text("Engine's suggested prices"), findsOneWidget);
    expect(find.widgetWithText(TextField, 'Quantity'), findsOneWidget);
    await t.tap(find.text('Place paper buy'));
    await t.pumpAndSettle();
    final o = fake.posts['/api/ps/paper/order']!;
    expect(o['symbol'], 'TCS');
    expect(o['side'], 'buy');
    expect(o['qty'], 22);
    expect(o['price'], 4105.05);
    expect(o['stop'], 4060.0);
    expect(o['source'], 'suggested');
    expect(find.textContaining('Paper order waiting: Buy 22 TCS'), findsOneWidget);
  });

  testWidgets('a paper trade with my own entry and quantity', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    await t.enterText(find.widgetWithText(TextField, 'Entry price'), '4100');
    await t.enterText(find.widgetWithText(TextField, 'Quantity'), '7');
    await t.pump();
    await t.tap(find.text('Place paper buy'));
    await t.pumpAndSettle();
    final o = fake.posts['/api/ps/paper/order']!;
    expect(o['qty'], 7);
    expect(o['price'], 4100.0);
    expect(o['source'], 'manual');
  });

  testWidgets('prices tick every second when the broker sends them', (t) async {
    final (_, fake) = await pumpApp(t);
    fake.liveQuotes = true;
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    await t.pump(const Duration(milliseconds: 1100));
    await t.pumpAndSettle();
    expect(find.text('4,110.00'), findsOneWidget);
    fake.tcs = 4121.5;
    await t.pump(const Duration(milliseconds: 1100));
    await t.pumpAndSettle();
    expect(find.text('4,121.50'), findsOneWidget);
    expect(find.text('PAST THE ENTRY NOW'), findsOneWidget);
  });

  testWidgets('paper trading lists open, waiting and finished trades, and finds any stock', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Paper trading'));
    await t.pumpAndSettle();
    expect(find.text('OPEN TRADES'), findsWidgets);
    expect(find.text('WAITING ORDERS'), findsOneWidget);
    expect(find.text('FINISHED'), findsOneWidget);
    expect(find.text('TCS'), findsOneWidget);
    expect(find.text('INFY'), findsOneWidget);
    expect(find.text('SBIN'), findsOneWidget);
    expect(find.textContaining('target hit'), findsOneWidget);
    expect(find.textContaining('+₹125.00'), findsWidgets);
    expect(find.textContaining('+₹545.00'), findsWidgets);
    await t.enterText(find.byType(TextField).first, 'TATA');
    await t.pump(const Duration(milliseconds: 200));
    await t.pumpAndSettle();
    expect(find.text('TATAMOTORS'), findsOneWidget);
    await t.tap(find.text('Trade').first);
    await t.pumpAndSettle();
    expect(find.text('Paper trade TATAMOTORS'), findsOneWidget);
    await t.tap(find.descendant(of: find.byType(AlertDialog), matching: find.text('Cancel')));
    await t.pumpAndSettle();
    expect(find.text('CHARGES PAID'), findsOneWidget);
    await t.tap(find.byTooltip('Save every paper trade as a spreadsheet (CSV)'));
    await t.pumpAndSettle();
    expect(find.textContaining('paper_trades.csv'), findsOneWidget);
    await t.tap(find.text('Capital and risk'));
    await t.pumpAndSettle();
    await t.tap(find.text('Take off charges'));
    await t.pumpAndSettle();
    await t.tap(find.text('Save'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/paper/settings']!['costs'], isFalse);
    expect(fake.posts['/api/ps/paper/settings']!['slippage'], 'auto');
  });

  testWidgets('add a screener: build it with rows or paste it from Chartink, try it, save it', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('28 filters'));
    await t.pumpAndSettle();
    await t.tap(find.text('Add screener'));
    await t.pumpAndSettle();
    expect(find.text('Add a screener'), findsOneWidget);
    expect(find.text('daily RSI(14) crossed above 60'), findsOneWidget);       // the first row, in words
    await t.enterText(find.widgetWithText(TextField, 'Name of the screener'), 'RSI pop');
    await t.tap(find.text('Try it now'));
    await t.pumpAndSettle();
    expect(find.textContaining('1 stock matches right now (180 checked'), findsOneWidget);
    expect(find.text('TCS'), findsOneWidget);
    await t.tap(find.text('Save screener'));
    await t.pumpAndSettle();
    final d = fake.posts['/api/ps/screeners/save']!['definition'] as Map;
    expect(d['title'], 'RSI pop');
    expect(d['all'], [
      {'field': 'd.rsi_14', 'op': 'crosses_above', 'ref': 60.0}
    ]);
    expect(d['bias'], 'bull');
    expect(find.text('Add a screener'), findsNothing);
    // a Chartink scan clause is read into the same rows
    await t.tap(find.text('Add screener'));
    await t.pumpAndSettle();
    await t.tap(find.text('Paste from Chartink'));
    await t.pumpAndSettle();
    await t.enterText(find.byType(TextField).last, '( {cash} ( latest close > latest sma( latest close , 200 ) and latest rsi( 14 ) crossed above 60 ) )');
    await t.tap(find.text('Read it'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/ps/screeners/parse']!['text'], contains('latest sma( latest close , 200 )'));
    expect(find.textContaining('Read 2 conditions'), findsOneWidget);
    expect(find.text('daily close greater than daily Simple moving average(close, 200)'), findsOneWidget);
    await t.tap(find.text('Save screener'));
    await t.pumpAndSettle();
    final d2 = fake.posts['/api/ps/screeners/save']!['definition'] as Map;
    expect(d2['universe'], 'nse_cash');
    expect((d2['all'] as List).first, {'field': 'd.close', 'op': '>', 'ref': 'd.sma_close_200'});
    expect(d2['chartink'], contains('{cash}'));
  });

  testWidgets('page down and the arrow keys scroll the list on screen', (t) async {
    await pumpApp(t);
    await t.tap(find.text('28 filters'));
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(ScrollArea), matching: find.byType(Scrollable)).evaluate().map((e) => (e as StatefulElement).state as ScrollableState).reduce((a, b) => a.position.viewportDimension >= b.position.viewportDimension ? a : b);
    expect(list.position.pixels, 0);
    await t.sendKeyEvent(LogicalKeyboardKey.pageDown);
    await t.pumpAndSettle();
    final down = list.position.pixels;
    expect(down, greaterThan(300));
    await t.sendKeyEvent(LogicalKeyboardKey.arrowUp);
    await t.pumpAndSettle();
    expect(list.position.pixels, lessThan(down));
    await t.sendKeyEvent(LogicalKeyboardKey.end);
    await t.pumpAndSettle();
    expect(list.position.pixels, list.position.maxScrollExtent);
    await t.sendKeyEvent(LogicalKeyboardKey.home);
    await t.pumpAndSettle();
    expect(list.position.pixels, 0);
  });

  testWidgets('AI models: the record comes before the list, and a pick opens a filled paper ticket', (t) async {
    await pumpApp(t);
    await t.tap(find.text('AI models').first);
    await t.pumpAndSettle();
    expect(find.text('Practice only'), findsOneWidget);                     // the intraday model lost on unseen days
    final p = (fixture('ps_ai')['picks'] as List).first as Map;
    await t.tap(find.text('Paper trade').first);
    await t.pumpAndSettle();
    expect(find.text((p['stop'] as num).toStringAsFixed(2)), findsOneWidget);
    expect(find.text('Smart trailing stop'), findsOneWidget);
    await t.sendKeyEvent(LogicalKeyboardKey.escape);
    await t.pumpAndSettle();
    await t.tap(find.text('Next 5 days'));
    await t.pumpAndSettle();
    expect(find.text('Small tested edge'), findsOneWidget);
    expect(find.textContaining('${(fixture('ps_forecast')['picks'] as List).first['symbol']}'), findsOneWidget);
    expect(t.takeException(), isNull);
    await t.pumpWidget(const SizedBox());
  });

  testWidgets('a small window keeps every screen inside its edges', (t) async {
    await pumpApp(t);
    t.view.physicalSize = const Size(900, 640);
    for (final s in ['Top 10', 'Intraday', 'End of day', 'AI models', 'Paper trading', '28 filters', 'Connectors', 'Health', 'Settings']) {
      await t.ensureVisible(find.text(s).first);       // the sections scroll on a short window
      await t.pumpAndSettle();
      await t.tap(find.text(s).first);
      await t.pumpAndSettle();
      expect(t.takeException(), isNull, reason: s);
    }
    await t.ensureVisible(find.text('Intraday').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Intraday').first);
    await t.pumpAndSettle();
    await t.tap(find.text('TCS'));
    await t.pumpAndSettle();
    expect(t.takeException(), isNull);
    expect(find.text('TCS chart'), findsOneWidget);                  // the chart window fits the small window too
    await t.tap(find.byTooltip('Close the chart'));
    await t.pumpAndSettle();
    await t.ensureVisible(find.byTooltip('Paper trade TCS with the suggested prices or your own').first);   // the list scrolls
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Paper trade TCS with the suggested prices or your own').first);
    await t.pumpAndSettle();
    expect(find.text('Paper trade TCS'), findsOneWidget);
  });

  testWidgets('About shows the version, the build fingerprint and the third-party notices', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Settings'));
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.byKey(const Key('about-version')), 300, scrollable: list);
    await t.pumpAndSettle();
    expect(find.text('Panchasutra 0.2.0.41 (abc1234)'), findsOneWidget);
    expect(find.textContaining('Panchasutra.exe SHA-256: abab'), findsOneWidget);
    await t.ensureVisible(find.text('Third-party notices'));
    await t.tap(find.text('Third-party notices'));
    await t.pumpAndSettle();
    expect(find.textContaining('Market Lab'), findsWidgets);
    await t.tap(find.text('Close'));
    await t.pumpAndSettle();
  });

  testWidgets('Ctrl+K searches a stock from anywhere and ? lists the shortcuts', (t) async {
    await pumpApp(t);
    await t.sendKeyDownEvent(LogicalKeyboardKey.controlLeft);
    await t.sendKeyEvent(LogicalKeyboardKey.keyK);
    await t.sendKeyUpEvent(LogicalKeyboardKey.controlLeft);
    await t.pumpAndSettle();
    expect(find.text('Search a stock by name or symbol'), findsOneWidget);
    await t.enterText(find.byType(TextField).last, 'TATA');
    await t.pump(const Duration(milliseconds: 300));
    await t.pumpAndSettle();
    expect(find.text('TATAMOTORS'), findsOneWidget);
    expect(find.text('Paper trade'), findsWidgets);                 // the search's, over Top 10 (the first section now)
    await t.sendKeyEvent(LogicalKeyboardKey.escape);
    await t.pumpAndSettle();
    expect(find.text('Search a stock by name or symbol'), findsNothing);
    await t.sendKeyEvent(LogicalKeyboardKey.slash, character: '?');
    await t.pumpAndSettle();
    expect(find.text('Keyboard shortcuts'), findsOneWidget);
    expect(find.text('Search for a stock from anywhere'), findsOneWidget);
  });

  testWidgets('the app opens on the section used last time', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Health'));
    await t.pumpAndSettle();
    expect(UiState.get<int>('tab'), 7);
  });

  testWidgets('the paper ticket refuses a stop loss on the wrong side and says why', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    await t.tap(find.byTooltip('Paper trade TCS with the suggested prices or your own').first);
    await t.pumpAndSettle();
    expect(find.byKey(const Key('ticket-problem')), findsNothing);
    final stopBox = find.ancestor(of: find.text('Stop loss (exit if wrong)'), matching: find.byType(TextField));
    await t.enterText(stopBox, '4200');
    await t.pumpAndSettle();
    expect(find.text('The stop loss must be below the entry for a buy.'), findsOneWidget);
    final place = t.widget<FilledButton>(find.ancestor(of: find.text('Place paper buy'), matching: find.byWidgetPredicate((w) => w is FilledButton)));
    expect(place.onPressed, isNull);
  });

  testWidgets('the scan list filters to long or short signals', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Intraday'));
    await t.pumpAndSettle();
    expect(find.text('TCS'), findsWidgets);
    await t.tap(find.text('▼ Short'));
    await t.pumpAndSettle();
    expect(find.text('TCS'), findsNothing);       // TCS is a buy
    await t.tap(find.text('▲ Long'));
    await t.pumpAndSettle();
    expect(find.text('TCS'), findsWidgets);
  });

  testWidgets('settings are grouped, with capital and risk first', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Settings').first);
    await t.pumpAndSettle();
    expect(find.text('CAPITAL & RISK'), findsOneWidget);
    expect(find.text('Capital, risk and paper trading'), findsOneWidget);
    expect(find.text('PRETEND CAPITAL'), findsOneWidget);
    expect(find.text('DATA & BROKERS', skipOffstage: false), findsOneWidget);
  });

  testWidgets('the self-healing log can be searched and filtered', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Health'));
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(HealthScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Search the log'), 200, scrollable: list);
    await t.pumpAndSettle();
    expect(find.text('2 of 2'), findsOneWidget);
    await t.enterText(find.ancestor(of: find.text('Search the log'), matching: find.byType(TextField)), 'tcs');
    await t.pumpAndSettle();
    expect(find.text('1 of 2'), findsOneWidget);
    await t.enterText(find.ancestor(of: find.text('Search the log'), matching: find.byType(TextField)), '');
    await t.tap(find.text('Info'));
    await t.pumpAndSettle();
    expect(find.text('1 of 2'), findsOneWidget);
    expect(find.text('Export CSV'), findsOneWidget);
  });

  testWidgets('the setup walks through four steps and explains the tags', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Settings').first);
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Show the setup steps again'), 300, scrollable: list);
    await t.pumpAndSettle();
    await t.tap(find.text('Show the setup steps again'));
    await t.pumpAndSettle();
    expect(find.text('Step 1 of 4 · Connect a broker (optional)'), findsOneWidget);
    for (var i = 0; i < 3; i++) {
      await t.tap(find.text('Next'));
      await t.pumpAndSettle();
    }
    expect(find.text('Step 4 of 4 · What the tags mean'), findsOneWidget);
    expect(find.text('delayed'), findsWidgets);
    await t.tap(find.text('Finish'));
    await t.pumpAndSettle();
    expect(UiState.get<bool>('setup_done'), isTrue);
  });

  testWidgets('paper trading shows a summary of the day', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Paper trading'));
    await t.pumpAndSettle();
    expect(find.text('Today: 2 trades closed, 1 won, 1 lost · ▲ +₹1,240.00 after ₹96.20 charges · best TCS, worst INFY'), findsOneWidget);
  });

  testWidgets('the broker card checks the connection without placing anything', (t) async {
    await pumpApp(t);
    await t.tap(find.text('Settings').first);
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Check connection'), 200, scrollable: list);
    await t.pumpAndSettle();
    await t.tap(find.text('Check connection'));
    await t.pumpAndSettle();
    expect(find.text('Connected: 1 stream healthy, 95 stocks, last message 0.8 s ago.'), findsOneWidget);
  });

  testWidgets('FYERS is sent the redirect address saved in the FYERS app, and other brokers get no box for one', (t) async {
    final (_, fake) = await pumpApp(t);
    await t.tap(find.text('Settings').first);
    await t.pumpAndSettle();
    final list = find.descendant(of: find.byType(SettingsScreen), matching: find.byType(Scrollable)).first;
    await t.scrollUntilVisible(find.text('Check connection'), 200, scrollable: list);
    await t.pumpAndSettle();
    expect(find.byKey(const Key('broker-redirect')), findsNothing);
    final menu = find.byWidgetPredicate((w) => w is DropdownButton<String> && w.items!.any((i) => i.value == 'fyers'));
    await t.ensureVisible(menu);
    await t.pumpAndSettle();
    await t.tap(menu);
    await t.pumpAndSettle();
    await t.ensureVisible(find.text('FYERS').last);
    await t.pumpAndSettle();
    await t.tap(find.text('FYERS').last);
    await t.pumpAndSettle();
    final box = find.byKey(const Key('broker-redirect'));
    await t.scrollUntilVisible(box, 200, scrollable: list);
    expect(t.widget<TextField>(box).controller!.text, 'http://127.0.0.1:8810/broker/fyers/callback');
    await t.ensureVisible(find.text("Use FYERS's own page"));
    await t.pumpAndSettle();
    await t.tap(find.text("Use FYERS's own page"));
    await t.pumpAndSettle();
    await t.ensureVisible(find.text('Save and log in'));
    await t.pumpAndSettle();
    await t.tap(find.text('Save and log in'));
    await t.pumpAndSettle();
    expect(fake.posts['/api/rt/keys']!['broker'], 'fyers');
    expect(fake.posts['/api/rt/keys']!['redirect'], 'https://trade.fyers.in/api-login/redirect-uri/index.html');
  });
}
