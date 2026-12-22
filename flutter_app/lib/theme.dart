// The app's look in one place: colours, spacing, corner radii and type. Screens use these names instead of
// numbers and hex codes, so the whole app stays consistent and can be restyled here.

import 'package:material_ui/material_ui.dart';

/// One set of colours. Every text colour passes WCAG AA (4.5:1) on every background here and on the tinted pills.
class Shades {
  const Shades({
    required this.bg, required this.card, required this.card2, required this.raised, required this.border, required this.line, required this.rail,
    required this.text, required this.text2, required this.muted, required this.accent, required this.bull, required this.bear, required this.live,
    required this.warn, required this.onSolid, required this.box, required this.onBox, required this.errorBox, required this.onErrorBox, required this.inverse,
    this.name = 'light', this.label = 'Light', this.isDark = false, this.deepest,
  });
  /// The theme's key (saved in ui_state.json), its name on screen, and whether it is a dark one.
  final String name, label;
  final bool isDark;

  /// The deepest surface (below bg) for dark themes; the card colour otherwise.
  final Color? deepest;
  final Color bg, card, card2, raised, border, line, rail, text, text2, muted, accent, bull, bear, live, warn;

  /// Text on a solid accent, bull or bear button.
  final Color onSolid;
  final Color box, onBox, errorBox, onErrorBox, inverse;

  static const light = Shades(
    bg: Color(0xFFF3F5F9), card: Color(0xFFFFFFFF), card2: Color(0xFFF1F4F9), raised: Color(0xFFE3E9F4), border: Color(0xFFD3DAE6),
    line: Color(0xFFE4E9F1), rail: Color(0xFFEAEEF5), text: Color(0xFF141A26), text2: Color(0xFF465066), muted: Color(0xFF586379),
    accent: Color(0xFF2450C8), bull: Color(0xFF0B6B61), bear: Color(0xFF9C4207), live: Color(0xFF1D4ED8), warn: Color(0xFF7E5200),
    onSolid: Color(0xFFFFFFFF), box: Color(0xFFDCE5FF), onBox: Color(0xFF14275E), errorBox: Color(0xFFFFE3D3), onErrorBox: Color(0xFF5A2603),
    inverse: Color(0xFF9DB8FF),
  );
  static const dark = Shades(
    bg: Color(0xFF0B0E14), card: Color(0xFF121722), card2: Color(0xFF182030), raised: Color(0xFF1E2840), border: Color(0xFF2A3550),
    line: Color(0xFF1A2236), rail: Color(0xFF0F131C), text: Color(0xFFE6EAF2), text2: Color(0xFFA3ADC2), muted: Color(0xFF8C97AC),
    accent: Color(0xFF7AA2FF), bull: Color(0xFF2DD4BF), bear: Color(0xFFFB923C), live: Color(0xFF60A5FA), warn: Color(0xFFFBBF24),
    onSolid: Color(0xFF07110C), box: Color(0xFF1F3266), onBox: Color(0xFFDCE5FF), errorBox: Color(0xFF4A1C1C), onErrorBox: Color(0xFFFFDAD6),
    inverse: Color(0xFF2856D8), name: 'dark', label: 'Dark', isDark: true, deepest: Color(0xFF080A0F),
  );
  static const lavender = Shades(bg: Color(0xFFF4F2FB), card: Color(0xFFFFFFFF), card2: Color(0xFFF1EEFA), raised: Color(0xFFE6E0F6), border: Color(0xFFD6CEEE), line: Color(0xFFE7E2F5), rail: Color(0xFFECE8F8), text: Color(0xFF1C1530), text2: Color(0xFF4A4166), muted: Color(0xFF5A5176), accent: Color(0xFF5B3FC4), bull: Color(0xFF0B6B61), bear: Color(0xFF9C4207), live: Color(0xFF4338CA), warn: Color(0xFF7A4F00), onSolid: Color(0xFFFFFFFF), box: Color(0xFFE4DCFF), onBox: Color(0xFF2A1B66), errorBox: Color(0xFFFFE3D3), onErrorBox: Color(0xFF5A2603), inverse: Color(0xFFB9A8FF),
    name: 'lavender', label: 'Lavender', isDark: false,
  );
  static const lightPurple = Shades(bg: Color(0xFFF8F1F9), card: Color(0xFFFFFFFF), card2: Color(0xFFF6EEF8), raised: Color(0xFFEEDDF1), border: Color(0xFFE0CBE6), line: Color(0xFFF0E3F3), rail: Color(0xFFF3E8F5), text: Color(0xFF24132A), text2: Color(0xFF553E5E), muted: Color(0xFF634C6C), accent: Color(0xFF8A2BAE), bull: Color(0xFF0B6B61), bear: Color(0xFF9C4207), live: Color(0xFF6D28D9), warn: Color(0xFF7A4F00), onSolid: Color(0xFFFFFFFF), box: Color(0xFFF3DDFB), onBox: Color(0xFF4A1260), errorBox: Color(0xFFFFE3D3), onErrorBox: Color(0xFF5A2603), inverse: Color(0xFFE2B4F5),
    name: 'lightPurple', label: 'Light Purple', isDark: false,
  );
  static const emeraldGold = Shades(bg: Color(0xFF06140D), card: Color(0xFF0B2016), card2: Color(0xFF0F2A1D), raised: Color(0xFF153626), border: Color(0xFF2A5A41), line: Color(0xFF123022), rail: Color(0xFF081A11), text: Color(0xFFF3ECD6), text2: Color(0xFFD2C7A4), muted: Color(0xFFADA283), accent: Color(0xFFE2B547), bull: Color(0xFF5EEAD4), bear: Color(0xFFFF9470), live: Color(0xFF8CC8FF), warn: Color(0xFFFFE08A), onSolid: Color(0xFF120D02), box: Color(0xFF1C3A2A), onBox: Color(0xFFF3ECD6), errorBox: Color(0xFF4A1C1C), onErrorBox: Color(0xFFFFDAD6), inverse: Color(0xFF8A6A1E),
    name: 'emeraldGold', label: 'Emerald Gold', isDark: true,
  );
  static const midnightPurple = Shades(bg: Color(0xFF0E0A18), card: Color(0xFF161026), card2: Color(0xFF1D1532), raised: Color(0xFF261C42), border: Color(0xFF3B2E63), line: Color(0xFF1E1734), rail: Color(0xFF110C1E), text: Color(0xFFEDE8F7), text2: Color(0xFFB9AFD1), muted: Color(0xFF9C92B6), accent: Color(0xFFB79CFF), bull: Color(0xFF2DD4BF), bear: Color(0xFFFB923C), live: Color(0xFF93C5FD), warn: Color(0xFFFBBF24), onSolid: Color(0xFF120A22), box: Color(0xFF2E2160), onBox: Color(0xFFE4DCFF), errorBox: Color(0xFF4A1C1C), onErrorBox: Color(0xFFFFDAD6), inverse: Color(0xFF5B3FC4),
    name: 'midnightPurple', label: 'Midnight Purple', isDark: true,
  );

  /// The six themes, in the order of the rotation.
  static const all = [light, dark, lavender, lightPurple, emeraldGold, midnightPurple];
  static Shades byName(String? n) => all.firstWhere((x) => x.name == n, orElse: () => light);
}

/// The colours in use. They follow the light or dark choice (appearance.dart), so they are never constants.
abstract final class Palette {
  static Shades now = Shades.light;
  static void use({required bool dark}) => now = dark ? Shades.dark : Shades.light;
  static void useTheme(Shades s) => now = s;
  static bool get isDark => now.isDark;

  static Color get bg => now.bg;
  static Color get card => now.card;
  static Color get card2 => now.card2;
  static Color get raised => now.raised;
  static Color get border => now.border;

  /// The thin line between two rows of a list.
  static Color get line => now.line;
  static Color get text => now.text;
  static Color get text2 => now.text2;
  static Color get muted => now.muted;
  static Color get accent => now.accent;
  // Long and short: teal and orange rather than green and red, so the two stay apart with red-green colour
  // blindness (deuteranopia, protanopia). Always shown with ▲ or ▼ too, never colour alone.
  static Color get bull => now.bull;
  static Color get bear => now.bear;
  static Color get live => now.live;
  static Color get warn => now.warn;
  static Color get onSolid => now.onSolid;

  /// A colour laid at 14% over a card: the background of a pill or a highlighted row in that colour.
  static Color tint(Color c, [double a = 0.14]) => Color.alphaBlend(c.withValues(alpha: a), card);
}

/// Spacing scale (4-point grid).
abstract final class Gap {
  static const xs = 4.0, sm = 8.0, md = 12.0, lg = 16.0, xl = 24.0, xxl = 32.0;
}

abstract final class Radii {
  static const sm = 6.0, md = 10.0, pill = 999.0;
}

/// Prices and counts line up in columns when every digit is the same width.
const tabular = [FontFeature.tabularFigures()];

ThemeData buildTheme() {
  final p = Palette.now;
  final scheme = ColorScheme(
    brightness: Palette.isDark ? Brightness.dark : Brightness.light,
    primary: Palette.accent,
    onPrimary: p.onSolid,
    primaryContainer: p.box,
    onPrimaryContainer: p.onBox,
    secondary: Palette.live,
    onSecondary: p.onSolid,
    secondaryContainer: Palette.raised,
    onSecondaryContainer: Palette.text,
    tertiary: Palette.bull,
    onTertiary: p.onSolid,
    error: Palette.bear,
    onError: p.onSolid,
    errorContainer: p.errorBox,
    onErrorContainer: p.onErrorBox,
    surface: Palette.bg,
    onSurface: Palette.text,
    onSurfaceVariant: Palette.text2,
    surfaceContainerLowest: Palette.isDark ? (p.deepest ?? p.bg) : p.card,
    surfaceContainerLow: Palette.card,
    surfaceContainer: p.rail,
    surfaceContainerHigh: Palette.card2,
    surfaceContainerHighest: Palette.raised,
    outline: Palette.border,
    outlineVariant: p.line,
    inverseSurface: Palette.text,
    onInverseSurface: Palette.bg,
    inversePrimary: p.inverse,
  );
  final base = ThemeData(useMaterial3: true, colorScheme: scheme, visualDensity: VisualDensity.compact);
  final tt = base.textTheme.apply(bodyColor: Palette.text, displayColor: Palette.text);
  final text = tt.copyWith(
    headlineSmall: tt.headlineSmall?.copyWith(fontWeight: FontWeight.w600, letterSpacing: -0.2),
    titleLarge: tt.titleLarge?.copyWith(fontSize: 20, fontWeight: FontWeight.w600, letterSpacing: -0.2),
    titleMedium: tt.titleMedium?.copyWith(fontWeight: FontWeight.w600),
    titleSmall: tt.titleSmall?.copyWith(fontWeight: FontWeight.w600),
    bodySmall: tt.bodySmall?.copyWith(color: Palette.text2, height: 1.35),
    labelSmall: tt.labelSmall?.copyWith(fontSize: 12, color: Palette.muted, letterSpacing: 0.6, fontWeight: FontWeight.w600),
  );
  final shape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.md), side: BorderSide(color: Palette.border));
  return base.copyWith(
    scaffoldBackgroundColor: Palette.bg,
    textTheme: text,
    dividerColor: Palette.border,
    dividerTheme: DividerThemeData(color: Palette.border, space: 1, thickness: 1),
    cardTheme: CardThemeData(color: Palette.card, elevation: 0, margin: const EdgeInsets.only(bottom: Gap.md), shape: shape, clipBehavior: Clip.antiAlias),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: p.rail,
      indicatorColor: Palette.raised,
      selectedIconTheme: IconThemeData(color: Palette.accent),
      unselectedIconTheme: IconThemeData(color: Palette.text2),
      selectedLabelTextStyle: text.labelMedium?.copyWith(color: Palette.text, fontWeight: FontWeight.w600),
      unselectedLabelTextStyle: text.labelMedium?.copyWith(color: Palette.text2),
    ),
    expansionTileTheme: ExpansionTileThemeData(shape: Border(), collapsedShape: Border(), iconColor: Palette.text2, collapsedIconColor: Palette.text2),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Palette.card2,
      isDense: true,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: BorderSide(color: Palette.border)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: BorderSide(color: Palette.border)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: BorderSide(color: Palette.accent, width: 1.5)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.sm)), padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.md)),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
          side: BorderSide(color: Palette.border), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.sm))),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: SegmentedButton.styleFrom(
        side: BorderSide(color: Palette.border),
        selectedBackgroundColor: Palette.raised,
        selectedForegroundColor: Palette.text,
        foregroundColor: Palette.text2,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.sm)),
      ),
    ),
    tooltipTheme: TooltipThemeData(
      decoration: BoxDecoration(color: Palette.raised, borderRadius: BorderRadius.circular(Radii.sm), border: Border.all(color: Palette.border)),
      textStyle: text.bodySmall?.copyWith(color: Palette.text),
      waitDuration: const Duration(milliseconds: 400),
    ),
    scrollbarTheme: ScrollbarThemeData(
      thumbColor: WidgetStatePropertyAll(Palette.border.withValues(alpha: 0.9)),
      radius: const Radius.circular(Radii.pill),
      thickness: const WidgetStatePropertyAll(6),
    ),
    snackBarTheme: SnackBarThemeData(behavior: SnackBarBehavior.floating, backgroundColor: Palette.raised, contentTextStyle: TextStyle(color: Palette.text)),
    progressIndicatorTheme: ProgressIndicatorThemeData(color: Palette.accent, linearTrackColor: Palette.card2),
    pageTransitionsTheme: const PageTransitionsTheme(builders: {TargetPlatform.windows: FadeForwardsPageTransitionsBuilder()}),
  );
}
