// The app's theme, for the whole app: six themes (theme.dart), and by default a new one each time the app opens
// (Settings > Appearance chooses which are in the rotation, or one to always use). Remembered between runs in
// ui_state.json. The web views (Market Lab, the stock window and its chart) follow it through tokens() and
// web/polish.js's __psTheme.
import 'dart:convert';
import 'dart:ui' show Color;

import 'package:flutter/foundation.dart';

import 'theme.dart';
import 'ui_state.dart';

abstract final class Appearance {
  /// The theme in use (its name: light, dark, lavender, lightPurple, emeraldGold, midnightPurple).
  static final ValueNotifier<String> theme = ValueNotifier(_start());

  /// Whether the theme in use is a dark one (for what only cares about light or dark).
  static final ValueNotifier<bool> dark = ValueNotifier(Palette.isDark);

  /// True once in the run where a rotation first changed the theme: the app says how to change this.
  static bool showRotationNote = false;

  static List<String> get names => [for (final s in Shades.all) s.name];

  /// A new theme each time the app opens (the default), or always the one chosen.
  static bool get rotate {
    final m = UiState.get<String>('theme_mode');
    if (m != null) return m != 'fixed';
    return UiState.get<String>('theme') == null;      // an earlier version's explicit light or dark choice is kept
  }

  /// The themes in the rotation (all six unless some were unticked).
  static List<String> get pool {
    final p = (UiState.get<List>('theme_pool') ?? const []).whereType<String>().where(names.contains).toList();
    return p.isEmpty ? names : [for (final n in names) if (p.contains(n)) n];
  }

  /// The next ticked theme after [last], in the order of [Shades.all]; never [last] again unless it is the only one.
  static String nextAfter(String? last, List<String> pool) {
    if (pool.isEmpty) return 'light';
    if (pool.length == 1) return pool.first;
    final all = names;
    final i = last == null ? -1 : all.indexOf(last);
    for (var k = 1; k <= all.length; k++) {
      final n = all[(i + k) % all.length];
      if (pool.contains(n) && n != last) return n;
    }
    return pool.first;
  }

  static String _start() {
    String name;
    if (rotate) {
      final last = UiState.get<String>('theme_last');
      name = nextAfter(last, pool);
      showRotationNote = last != null && name != last && UiState.get<bool>('theme_note_seen') != true;
      UiState.set('theme_last', name);
    } else {
      name = Shades.byName(UiState.get<String>('theme')).name;
    }
    Palette.useTheme(Shades.byName(name));
    return name;
  }

  static void _use(String name) {
    final s = Shades.byName(name);
    Palette.useTheme(s);
    dark.value = s.isDark;
    theme.value = s.name;
  }

  /// Always use [name] (Settings > Appearance, "Always use").
  static void choose(String name) {
    UiState.set('theme_mode', 'fixed');
    UiState.set('theme', name);
    UiState.set('chart_theme', null);
    _use(name);
  }

  /// The older light-or-dark switch, kept for what still calls it.
  static void set({required bool dark}) => choose(dark ? 'dark' : 'light');

  /// Turn the rotation on or off (off keeps the theme in use as the one to always use).
  static void setRotate(bool on) {
    UiState.set('theme_mode', on ? 'rotate' : 'fixed');
    if (!on) UiState.set('theme', theme.value);
    if (on) UiState.set('theme_last', theme.value);
  }

  /// Tick or untick a theme for the rotation (at least one stays ticked).
  static void setPool(List<String> ticked) {
    final p = [for (final n in names) if (ticked.contains(n)) n];
    UiState.set('theme_pool', p.isEmpty ? [theme.value] : p);
  }

  /// "Next theme": show the next one in the rotation now (and count it as the one used last).
  static void next() {
    final n = nextAfter(theme.value, rotate ? pool : names);
    UiState.set('theme_last', n);
    if (!rotate) UiState.set('theme', n);
    UiState.set('chart_theme', null);
    _use(n);
  }

  static void noteSeen() {
    showRotationNote = false;
    UiState.set('theme_note_seen', true);
  }

  /// The chart window's own light or dark: what was last picked in one, else it follows the app.
  static String get chart => UiState.get<String>('chart_theme') ?? (dark.value ? 'dark' : 'light');
  static set chart(String v) => UiState.set('chart_theme', v == 'dark' ? 'dark' : v == 'light' ? 'light' : null);

  /// Whether the chart window follows the app's theme (the default) rather than its own light or dark.
  static bool get chartFollows => UiState.get<String>('chart_theme') == null;

  /// The theme's colours for the web pages (web/polish.js maps them to each page's own variable names).
  static Map<String, Object> tokens() {
    final s = Palette.now;
    String h(Color c) => '#${(c.toARGB32() & 0xFFFFFF).toRadixString(16).padLeft(6, '0')}';
    String r(Color c) => [(c.r * 255).round(), (c.g * 255).round(), (c.b * 255).round()].join(',');
    return {
      'name': s.name, 'dark': s.isDark, 'bg': h(s.bg), 'card': h(s.card), 'card2': h(s.card2), 'text': h(s.text), 'text2': h(s.text2),
      'muted': h(s.muted), 'line': h(s.line), 'border': h(s.border), 'bull': h(s.bull), 'bear': h(s.bear), 'accent': h(s.accent),
      'live': h(s.live), 'warn': h(s.warn), 'bullR': r(s.bull), 'bearR': r(s.bear),
    };
  }

  /// A script for a web view: apply the app's theme (or, for a chart with its own choice, go back to the page's own).
  static String script({bool follow = true}) =>
      follow ? 'window.__psTheme && window.__psTheme(${jsonEncode(tokens())})' : 'window.__psTheme && window.__psTheme(null)';

  /// For tests: read the saved choice again (as a new launch would).
  @visibleForTesting
  static void reload() => _use(_start());
}
