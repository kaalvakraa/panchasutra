import 'package:flutter_test/flutter_test.dart';
import 'package:panchasutra/alerts.dart';

void main() {
  test('a toast: the title, up to four lines and +N more', () {
    final t = toastText({
      'title': 'Intraday 10:25 · 7 new',
      'lines': ['▲ RELIANCE · Bullish breakout · buy above ₹2,950.00', '▲ TCS · x', '▼ INFY · y', '▲ HDFCBANK · z'],
      'more': '+3 more',
    });
    expect(t.title, 'Intraday 10:25 · 7 new');
    expect(t.body.split('\n'), hasLength(5));
    expect(t.body.split('\n').last, '+3 more');
    expect(toastText({'title': 'Intraday 10:30 · 1 new', 'lines': ['▲ A · b'], 'more': ''}).body, '▲ A · b');
  });
}
