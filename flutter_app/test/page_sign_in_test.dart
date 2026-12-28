// Open pages sign in again when the engine is started again.
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/screens/market_lab.dart';

void main() {
  test('an engine started again is told to the open pages, once; a passing hiccup is not', () async {
    Future<Engine> next(String base) async => Engine.forTest(base, MockClient((r) async => http.Response('{}', 200)));
    MockClient gone() => MockClient((r) async => r.url.host == 'old' ? throw const SocketException('refused') : http.Response('{"n": 7}', 200));
    final e = Engine.forTest('http://old', gone(), reconnect: () => next('http://new'));
    var told = 0;
    e.replaced.addListener(() => told++);
    await Future.wait([e.get('/a'), e.get('/b')]);
    expect(told, 1);
    await e.get('/c');
    expect(told, 1);
    final same = Engine.forTest('http://old', gone(), reconnect: () => next('http://old'));
    await same.get('/a').then<void>((_) {}, onError: (Object _) {});
    expect(same.replaced.value, 0);
  });

  test('an open page signs in again in place on the same address, and is loaded from a new one', () async {
    final e = Engine.forTest('http://here', MockClient((r) async => http.Response('{"ok": true, "code": "abc"}', 200)));
    final did = <String>[];
    Future<void> again(String was) => webSignAgain(e, was, '/stock.html?sym=M%26M', script: (s) async => did.add('script $s'), load: (u) async => did.add('load $u'));
    await again('http://here');
    await again('http://old');
    expect(did, [
      'script fetch("http://here/auth?code=abc&next=%2Ffavicon.ico").catch(() => {})',
      'load http://here/auth?code=abc&next=%2Fstock.html%3Fsym%3DM%2526M',
    ]);
  });
}
