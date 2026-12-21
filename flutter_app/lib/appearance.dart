// Light or dark, for the whole app. Light unless the user chose dark (Settings, Appearance); remembered between runs.
import 'package:flutter/foundation.dart';

import 'theme.dart';
import 'ui_state.dart';

abstract final class Appearance {
  static final ValueNotifier<bool> dark = ValueNotifier(_saved());

  static bool _saved() {
    final d = UiState.get<String>('theme') == 'dark';
    Palette.use(dark: d);
    return d;
  }

  /// Change the whole app. The chart windows follow it again, whatever was picked inside one before.
  static void set({required bool dark}) {
    UiState.set('theme', dark ? 'dark' : 'light');
    UiState.set('chart_theme', null);
    Palette.use(dark: dark);
    Appearance.dark.value = dark;
  }

  /// The chart window's own light or dark: what was last picked in one, else the app's.
  static String get chart => UiState.get<String>('chart_theme') ?? (dark.value ? 'dark' : 'light');
  static set chart(String v) => UiState.set('chart_theme', v == 'dark' ? 'dark' : 'light');

  /// For tests: read the saved choice again.
  @visibleForTesting
  static void reload() => dark.value = _saved();
}
