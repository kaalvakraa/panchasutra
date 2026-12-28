// A window made as small as the app allows comes back at that size.
import 'package:flutter_test/flutter_test.dart';
import 'package:panchasutra/tray.dart';

void main() {
  test('every size the window can have is restored, a broken one is not', () {
    expect(sensibleSize(smallestWindow.width, smallestWindow.height), isTrue);
    expect(sensibleSize(879.2, 479.2), isTrue);
    expect(sensibleSize(1920, 1080), isTrue);
    expect(sensibleSize(160, 28), isFalse);                  // what Windows gives for a minimised one
  });
}
