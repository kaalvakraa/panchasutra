// The status the app decides by: a slow answer must not put back an older one, and closing the window asks for the newest.
import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/state.dart';

http.Response status(bool tray) => http.Response(jsonEncode({'settings': {'tray_until_eod': tray}}), 200);

void main() {
  test('an old answer that comes late does not replace a newer status', () async {
    final answers = <Completer<http.Response>>[];
    final a = AppState(Engine.forTest('http://e', MockClient((r) {
      answers.add(Completer());
      return answers.last.future;
    })));
    final slow = a.refresh();                                  // asked while the setting was still on
    final now = a.latest();                                    // the setting was turned off meanwhile
    await Future<void>.delayed(Duration.zero);
    expect(answers.length, 2);
    answers[1].complete(status(false));
    await now;
    expect(a.settings['tray_until_eod'], false);
    answers[0].complete(status(true));
    await slow;
    expect(a.settings['tray_until_eod'], false);
    a.dispose();
  });

  test('closing does not wait for an engine that does not answer', () async {
    final a = AppState(Engine.forTest('http://e', MockClient((r) => Completer<http.Response>().future)));
    final w = Stopwatch()..start();
    await a.latest();
    expect(w.elapsedMilliseconds, lessThan(3000));
    a.dispose();
  });
}
