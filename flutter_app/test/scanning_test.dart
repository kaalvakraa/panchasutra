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
    await go(t, '28 filters');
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
    await go(t, '28 filters');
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
    await go(t, '28 filters');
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
    await go(t, '28 filters');
    await t.tap(find.textContaining('#1 ').first);
    await t.pumpAndSettle();
    await t.tap(find.text('Remove this screener').first);
    await t.pumpAndSettle();
    await t.tap(find.widgetWithText(FilledButton, 'Remove'));
    await t.pumpAndSettle();
    expect(find.textContaining('The file is in use.'), findsOneWidget);
    expect(find.textContaining('28 of 28 switched on'), findsOneWidget);
  });
}
