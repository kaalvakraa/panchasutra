// The mouse wheel over Market Lab, in the real app window: every part of the page must move, whatever Windows' own mouse
// setting for the wheel is (lines a notch, or a whole screen a notch).
import 'package:flutter/gestures.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:material_ui/material_ui.dart';
import 'package:panchasutra/main.dart' as app;
import 'package:panchasutra/stock_window.dart';
import 'package:webview_windows/webview_windows.dart';

import 'calls_pdf_test.dart' show pumpUntil;
import 'screens_test.dart' show pumpFor;

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('the mouse wheel moves Market Lab from anywhere on it', (tester) async {
    app.main();
    expect(await pumpUntil(tester, () => find.text('Market Lab').evaluate().isNotEmpty, const Duration(minutes: 4)), isTrue);
    await tester.tap(find.descendant(of: find.byType(NavigationRail), matching: find.text('Market Lab')).first);
    expect(await pumpUntil(tester, () => find.byType(Webview).evaluate().isNotEmpty, const Duration(seconds: 60)), isTrue);
    final web = tester.widget<Webview>(find.byType(Webview)).controller;
    Future<double> n(String js) async => ((await web.executeScript(js)) as num).toDouble();
    for (var i = 0; i < 100 && await n("document.documentElement.scrollHeight - innerHeight") < 1500; i++) {
      await pumpFor(tester, const Duration(milliseconds: 400));
    }
    await pumpFor(tester, const Duration(seconds: 3));
    final box = tester.getRect(find.byType(Webview));
    final bad = <String>[];
    for (var i = 0; i < 10 && find.byType(ModalBarrier).evaluate().length > 1; i++) {                  // a first-start notice lies over the page
      Navigator.of(tester.element(find.byType(ModalBarrier).last)).pop();
      await pumpFor(tester, const Duration(milliseconds: 600));
    }
    // what Flutter hands over for one notch: 100 / 3 pixels a line; "one screen at a time" comes as 4294967295 lines
    for (final (name, notch) in [('3 lines', 100.0), ('1 line', 100 / 3), ('10 lines', 1000 / 3), ('one screen', 4294967295 * 100 / 3)]) {
      for (final (where, x, start) in [('top', .5, 0), ('map', .4, 700), ('side list', .9, 700), ('lab', .5, 1500)]) {
        await web.executeScript('window.scrollTo({top: $start, behavior: "instant"})');
        await pumpFor(tester, const Duration(milliseconds: 400));
        final at = box.topLeft + Offset(box.width * x, box.height * .6);
        final before = await n('scrollY');
        final sideJs = "(() => { const h = document.getElementById('sector-host'); const s = h && h.shadowRoot && h.shadowRoot.getElementById('side'); return s ? s.scrollTop : 0; })()";
        final side = await n(sideJs);
        await tester.sendEventToBinding(PointerHoverEvent(position: at, kind: PointerDeviceKind.mouse));
        for (var i = 0; i < 3; i++) {
          await tester.sendEventToBinding(PointerScrollEvent(position: at, scrollDelta: Offset(0, notch)));
          await pumpFor(tester, const Duration(milliseconds: 60));
        }
        await pumpFor(tester, const Duration(milliseconds: 900));
        final moved = await n('scrollY') - before, sided = await n(sideJs) - side;
        debugPrint('WHEEL $name, $where: page ${moved.round()}, list ${sided.round()}');
        if (moved + sided < 60) bad.add('$name, $where');
      }
    }
    expect(bad, isEmpty);

    // the Sector Map's list of periods: opened by a click, and longer than the window, so the wheel moves it
    final at = await web.executeScript("(() => { const e = document.getElementById('sector-host').shadowRoot.getElementById('ranges'); e.scrollIntoView({block: 'center'}); const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()") as List;
    await pumpFor(tester, const Duration(milliseconds: 500));
    final to = box.topLeft + Offset((at[0] as num).toDouble(), (at[1] as num).toDouble());
    final mouse = await tester.createGesture(kind: PointerDeviceKind.mouse);
    await mouse.addPointer(location: to - const Offset(3, 3));
    await mouse.moveTo(to);
    await pumpFor(tester, const Duration(milliseconds: 80));
    await mouse.down(to);
    await pumpFor(tester, const Duration(milliseconds: 60));
    await mouse.up();
    await pumpFor(tester, const Duration(milliseconds: 500));
    expect(await n("document.querySelectorAll('.pslist .psopt').length"), 62, reason: 'the list of periods did not open');
    final list = await web.executeScript("(() => { const r = document.querySelector('.pslist').getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()") as List;
    final on = box.topLeft + Offset((list[0] as num).toDouble(), (list[1] as num).toDouble());
    for (var i = 0; i < 4; i++) {
      await tester.sendEventToBinding(PointerScrollEvent(position: on, scrollDelta: const Offset(0, 100)));
      await pumpFor(tester, const Duration(milliseconds: 60));
    }
    await pumpFor(tester, const Duration(milliseconds: 700));
    final moved = await n("Math.max(...[...document.querySelectorAll('.pslist, .pslist *')].map(e => e.scrollTop))");
    debugPrint('WHEEL list of periods: moved ${moved.round()}');
    expect(moved, greaterThan(200));
    await web.executeScript("document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape', bubbles: true}))");
    await mouse.removePointer();

    // a stock's chart zooms with the wheel, at the candle under the mouse
    openStockWindow(tester.element(find.byType(NavigationRail)), 'RELIANCE', sub: 'Check');
    expect(await pumpUntil(tester, () => StockWindow.testController != null, const Duration(seconds: 60)), isTrue);
    final chart = StockWindow.testController!;
    var ready = false;
    for (var i = 0; i < 150 && !ready; i++) {
      ready = await chart.executeScript("typeof MD !== 'undefined' && !!(MD && MD.candles.length)") == true;
      await pumpFor(tester, const Duration(milliseconds: 400));
    }
    expect(ready, isTrue, reason: 'the chart did not load');
    await chart.executeScript("window.__w = []; addEventListener('wheel', e => __w.push([e.deltaY, e.clientX, e.clientY]), {capture: true, passive: true})");
    final view = tester.getRect(find.byType(Webview).last);
    final spot = view.topLeft + const Offset(400, 350);
    await tester.sendEventToBinding(PointerScrollEvent(position: spot, scrollDelta: const Offset(0, -100)));
    await pumpFor(tester, const Duration(seconds: 1));
    expect(await chart.executeScript('__w.length === 1 && Math.abs(__w[0][0] + 100) < 1 && Math.abs(__w[0][1] - 400) < 2 && Math.abs(__w[0][2] - 350) < 2'), isTrue, reason: 'one notch did not come as one turn under the mouse');
    await tester.tap(find.byTooltip('Close the chart'));
    await pumpFor(tester, const Duration(seconds: 1));
  });
}
