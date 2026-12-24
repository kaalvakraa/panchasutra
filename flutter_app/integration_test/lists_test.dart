// The chart window's lists, colour boxes and questions, used with the mouse as a person does. They were a browser's own
// pop-up windows, which a page inside the app does not have: nothing opened, and tests that set a list's value by script
// could not see it. Every click here goes through the app's own mouse handling into WebView2.
import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/api.dart';
import 'package:panchasutra/stock_window.dart';
import 'package:webview_windows/webview_windows.dart';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('lists, colours and questions open inside the app', (tester) async {
    final engine = await Engine.connect();
    await tester.pumpWidget(MaterialApp(home: StockWindow(engine: engine, symbol: 'RELIANCE', tf: '5m')));
    Future<void> pumpFor(int ms) async {
      final end = DateTime.now().add(Duration(milliseconds: ms));
      while (DateTime.now().isBefore(end)) {
        await tester.pump(const Duration(milliseconds: 50));
      }
    }

    for (var i = 0; i < 240 && StockWindow.testController == null; i++) {
      await pumpFor(250);
    }
    final web = StockWindow.testController;
    expect(web, isNotNull, reason: 'the stock window never opened its WebView');
    Future<dynamic> js(String x) => web!.executeScript(x);
    Future<void> until(String cond, String why, {int seconds = 10}) async {
      final end = DateTime.now().add(Duration(seconds: seconds));
      while (DateTime.now().isBefore(end)) {
        if (await js('!!($cond)') == true) return;
        await pumpFor(100);
      }
      fail(why);
    }

    // a mouse press and release in the middle of what [expr] finds on the page
    Future<void> click(String expr) async {
      final at = await js('(() => { const e = $expr; if (!e) return null; e.scrollIntoView({block: "nearest"}); const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()');
      expect(at, isNotNull, reason: 'not on the page: $expr');
      await pumpFor(200);
      final to = tester.getTopLeft(find.byType(Webview)) + Offset(((at as List)[0] as num).toDouble(), (at[1] as num).toDouble());
      final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
      await mouse.addPointer(location: to - const Offset(3, 3));
      await mouse.moveTo(to);
      await pumpFor(80);
      await mouse.down(to);
      await pumpFor(60);
      await mouse.up();
      await pumpFor(150);
      await mouse.removePointer();
    }

    Future<void> choose(String list, String value, String name) async {
      await click(list);
      await until("document.querySelector('.pslist')", 'the list "$name" did not open');
      await click("[...document.querySelectorAll('.pslist .psopt')].find(o => o.dataset.v === '$value')");
      await until("($list).value === '$value'", 'choosing in "$name" changed nothing');
      expect(await js("!!document.querySelector('.pslist')"), false, reason: '"$name" stayed open');
      // ignore: avoid_print
      print('list works: $name');
    }

    await until("document.readyState === 'complete' && typeof MD !== 'undefined' && MD && MD.candles.length && document.querySelector('#ctype')", 'the chart did not load', seconds: 90);
    // ignore: avoid_print
    print('feed at first: ${await js("document.querySelector('#psrc').textContent")}');
    await choose("document.querySelector('#ctype')", 'ohlc', 'Kind of candles');
    expect(await js('PREFS.type'), 'ohlc');
    await choose("document.querySelector('#ctype')", 'candle_solid', 'Kind of candles');

    await js("if (!LAY.trades) document.querySelector('#mlay [data-l=trades]').click()");
    await until("document.querySelector('#tstrat').options.length > 1 && document.querySelector('#texit').options.length > 1", 'the trading systems did not load', seconds: 60);
    final system = await js("document.querySelector('#tstrat').options[1].value");
    await choose("document.querySelector('#tstrat')", '$system', 'Trading system');
    expect(await js('TSTRAT'), system);
    final exit = await js("document.querySelector('#texit').options[1].value");
    await choose("document.querySelector('#texit')", '$exit', 'Exit');
    expect(await js('TEXIT'), exit);
    await choose("document.querySelector('#pside')", 'short', 'Side of the trade plan');

    await js("PREFS.studies = []; indAdd('SMA'); indMenu(false); studyDo('ind_s1', 'set')");
    await until("SET && document.querySelector('#setbox select')", 'the settings box did not open');
    await choose("document.querySelector('#setbox .sb select')", 'high', 'Source of a moving average');
    expect('${await js("JSON.stringify(PREFS.studies[0].inputs)")}', contains('"high"'));
    await click("document.querySelector('#setbox [data-tab=st]')");
    await click("document.querySelector('#setbox input[type=color]')");
    await until("document.querySelector('.pscol')", 'the colour box did not open');
    await click("document.querySelector('.pscol [data-c=\"#ff9800\"]')");
    await until("document.querySelector('#setbox input[type=color]').value === '#ff9800'", 'choosing a colour changed nothing');
    await click("document.querySelector('.pscol [data-done]')");
    await until("!document.querySelector('.pscol') && SET", 'the colour box did not close by itself');
    await click("document.querySelector('#setbox [data-do=ok]')");
    await until('!SET', 'OK did not close the settings');
    await js("PREFS.studies = []; saveStudies()");

    await js("window.__said = null; __psAsk('Delete all 3 drawings?', 'Delete all').then(v => { window.__said = v; }); 0");
    await click("document.querySelector('.psask .y')");
    await until('window.__said === true', 'the question did not take its answer');
    expect(tester.takeException(), isNull);
    // ignore: avoid_print
    print('feed: ${await js("document.querySelector('#psrc').textContent")}');
    await tester.pumpWidget(const SizedBox());
    await pumpFor(500);
  });
}
