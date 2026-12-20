// What the app remembers between runs on this computer: the last section, the window's size and place, the Top 10's
// scan and which filter groups are folded. Kept in ui_state.json in the data folder; nothing here is sent anywhere.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'api.dart';

class UiState {
  UiState._();
  static Map<String, dynamic>? _data;
  static Timer? _save;

  /// Tests point this somewhere else (or set it to null to keep everything in memory).
  static File? file = Platform.environment.containsKey('FLUTTER_TEST') ? null : File('${Engine.dataDir().path}${Platform.pathSeparator}ui_state.json');

  static Map<String, dynamic> get data {
    if (_data != null) return _data!;
    try {
      final f = file;
      _data = f != null && f.existsSync() ? Map<String, dynamic>.from(jsonDecode(f.readAsStringSync()) as Map) : <String, dynamic>{};
    } catch (_) {
      _data = <String, dynamic>{};
    }
    return _data!;
  }

  static T? get<T>(String key) {
    final v = data[key];
    return v is T ? v : null;
  }

  static void set(String key, Object? value) {
    data[key] = value;
    _save?.cancel();
    _save = Timer(const Duration(milliseconds: 400), flush);
  }

  static void flush() {
    final f = file;
    if (f == null) return;
    try {
      f.parent.createSync(recursive: true);
      f.writeAsStringSync(jsonEncode(data));
    } catch (_) {}
  }

  /// For tests.
  static void reset([Map<String, dynamic>? to]) {
    _data = to ?? <String, dynamic>{};
  }
}
