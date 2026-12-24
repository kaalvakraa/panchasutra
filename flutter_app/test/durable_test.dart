// The app stays usable when the scanner restarts, times read right, and the mouse wheel glides.
import 'dart:convert';
import 'dart:io';

import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/scroll.dart';
import 'package:panchasutra/widgets.dart';

Engine _good(List<String> log) => Engine.forTest('http://new', MockClient((r) async {
      log.add('${r.url}');
      return http.Response(jsonEncode({'ok': true, 'n': 7}), 200);
    }));

void main() {
  test('a scanner that went away is found again and the request is answered', () async {
    final asked = <String>[];
    var tries = 0;
    final e = Engine.forTest('http://old', MockClient((r) async {
      asked.add(r.url.host);
      if (r.url.host == 'old') throw const SocketException('refused');
      return http.Response('{"n": 7}', 200);
    }), reconnect: () async {
      tries++;
      return _good([]);
    });
    final all = await Future.wait([e.get('/a'), e.get('/b'), e.get('/c')]);
    expect(all.map((m) => m['n']), [7, 7, 7]);
    expect(tries, 1);                                       // three requests at once start one search
    expect(e.base, 'http://new');
  });

  test('a change is not sent twice by itself, and errors are in plain words', () async {
    var posts = 0;
    final e = Engine.forTest('http://old', MockClient((r) async {
      posts++;
      throw const SocketException('refused');
    }), reconnect: () async => _good([]));
    await expectLater(e.post('/x', {}), throwsA(isA<ApiError>().having((x) => x.message, 'message', contains('do that once more'))));
    expect(posts, 1);
    final gone = Engine.forTest('http://old', MockClient((r) async => throw const SocketException('refused')),
        reconnect: () async => throw ApiError('no'));
    await expectLater(gone.get('/x'), throwsA(isA<ApiError>().having((x) => x.message, 'message', isNot(contains('Exception')))));
  });

  test('a stopped connection says so without a stack of details', () async {
    final e = _good([])..stop();
    await expectLater(e.get('/x'), throwsA(isA<ApiError>().having((x) => x.message, 'message', 'Panchasutra is closing.')));
  });

  test('a date without a time never shows midnight', () {
    expect(fmtWhen('2026-12-23'), '23 Dec');
    expect(fmtWhen('2026-12-23T15:25:00+05:30'), '23 Dec, 3:25 PM');
    final ran = DateTime.utc(2026, 12, 23, 10, 54).millisecondsSinceEpoch / 1000;        // 4:24 PM in India
    expect(fmtScan({'as_of': '2026-12-23', 'finished': ran}), '23 Dec close, scanned 4:24 PM');
    expect(fmtScan({'as_of': '2026-12-22', 'finished': ran}), '22 Dec close, scanned 23 Dec, 4:24 PM');
    expect(fmtScan({'as_of': '2026-12-23T14:05:00+05:30', 'finished': ran}), '23 Dec, 2:05 PM');
  });

  testWidgets('quick wheel notches add up to one glide that never goes back, and rows stay clickable', (t) async {
    var taps = 0;
    await t.pumpWidget(MaterialApp(home: Scaffold(body: ScrollArea(builder: (_, c) => ListView.builder(
      controller: c, itemExtent: 50, itemCount: 200,
      itemBuilder: (_, i) => InkWell(onTap: () => taps++, child: Text('row $i')))))));
    final pos = t.state<ScrollableState>(find.byType(Scrollable).first).position;
    final mouse = TestPointer(1, PointerDeviceKind.mouse)..hover(const Offset(200, 200));
    var last = 0.0;
    for (var i = 0; i < 4; i++) {
      await t.sendEventToBinding(mouse.scroll(const Offset(0, 100)));
      for (var f = 0; f < 3; f++) {
        await t.pump(const Duration(milliseconds: 16));
        expect(pos.pixels, greaterThan(last));
        last = pos.pixels;
      }
    }
    await t.pumpAndSettle();
    expect(pos.pixels, 400);
    await t.sendEventToBinding(mouse.scroll(const Offset(0, 300)));
    await t.pump(const Duration(milliseconds: 16));
    await t.tapAt(const Offset(200, 225));                  // while it is still moving
    await t.pumpAndSettle();
    expect(taps, 1);
  });
}
