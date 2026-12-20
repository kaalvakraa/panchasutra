// The app's look in one place: colours, spacing, corner radii and type. Screens use these names instead of
// numbers and hex codes, so the whole app stays consistent and can be restyled here.

import 'package:material_ui/material_ui.dart';

/// Colours. Every text colour passes WCAG AA (4.5:1) on [Palette.card] and on the tinted pill backgrounds.
abstract final class Palette {
  static const bg = Color(0xFF0B0E14);
  static const card = Color(0xFF121722);
  static const card2 = Color(0xFF182030);
  static const raised = Color(0xFF1E2840);
  static const border = Color(0xFF2A3550);
  static const text = Color(0xFFE6EAF2);
  static const text2 = Color(0xFFA3ADC2);
  static const muted = Color(0xFF8691A6);
  static const accent = Color(0xFF7AA2FF);
  // Long and short: teal and orange rather than green and red, so the two stay apart with red-green colour
  // blindness (deuteranopia, protanopia). Always shown with ▲ or ▼ too, never colour alone.
  static const bull = Color(0xFF2DD4BF);
  static const bear = Color(0xFFFB923C);
  static const live = Color(0xFF60A5FA);
  static const warn = Color(0xFFFBBF24);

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
  const scheme = ColorScheme(
    brightness: Brightness.dark,
    primary: Palette.accent,
    onPrimary: Color(0xFF08142E),
    primaryContainer: Color(0xFF1F3266),
    onPrimaryContainer: Color(0xFFDCE5FF),
    secondary: Palette.live,
    onSecondary: Color(0xFF051A33),
    secondaryContainer: Palette.raised,
    onSecondaryContainer: Palette.text,
    tertiary: Palette.bull,
    onTertiary: Color(0xFF02281A),
    error: Palette.bear,
    onError: Color(0xFF3A0B0B),
    errorContainer: Color(0xFF4A1C1C),
    onErrorContainer: Color(0xFFFFDAD6),
    surface: Palette.bg,
    onSurface: Palette.text,
    onSurfaceVariant: Palette.text2,
    surfaceContainerLowest: Color(0xFF080A0F),
    surfaceContainerLow: Palette.card,
    surfaceContainer: Color(0xFF0F131C),
    surfaceContainerHigh: Palette.card2,
    surfaceContainerHighest: Palette.raised,
    outline: Palette.border,
    outlineVariant: Color(0xFF1F2940),
    inverseSurface: Palette.text,
    onInverseSurface: Palette.bg,
    inversePrimary: Color(0xFF2856D8),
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
  final shape = RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.md), side: const BorderSide(color: Palette.border));
  return base.copyWith(
    scaffoldBackgroundColor: Palette.bg,
    textTheme: text,
    dividerColor: Palette.border,
    dividerTheme: const DividerThemeData(color: Palette.border, space: 1, thickness: 1),
    cardTheme: CardThemeData(color: Palette.card, elevation: 0, margin: const EdgeInsets.only(bottom: Gap.md), shape: shape, clipBehavior: Clip.antiAlias),
    navigationRailTheme: NavigationRailThemeData(
      backgroundColor: const Color(0xFF0F131C),
      indicatorColor: Palette.raised,
      selectedIconTheme: const IconThemeData(color: Palette.accent),
      unselectedIconTheme: const IconThemeData(color: Palette.text2),
      selectedLabelTextStyle: text.labelMedium?.copyWith(color: Palette.text, fontWeight: FontWeight.w600),
      unselectedLabelTextStyle: text.labelMedium?.copyWith(color: Palette.text2),
    ),
    expansionTileTheme: const ExpansionTileThemeData(shape: Border(), collapsedShape: Border(), iconColor: Palette.text2, collapsedIconColor: Palette.text2),
    inputDecorationTheme: InputDecorationTheme(
      filled: true,
      fillColor: Palette.card2,
      isDense: true,
      border: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: const BorderSide(color: Palette.border)),
      enabledBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: const BorderSide(color: Palette.border)),
      focusedBorder: OutlineInputBorder(borderRadius: BorderRadius.circular(Radii.sm), borderSide: const BorderSide(color: Palette.accent, width: 1.5)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.sm)), padding: const EdgeInsets.symmetric(horizontal: Gap.lg, vertical: Gap.md)),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
          side: const BorderSide(color: Palette.border), shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(Radii.sm))),
    ),
    segmentedButtonTheme: SegmentedButtonThemeData(
      style: SegmentedButton.styleFrom(
        side: const BorderSide(color: Palette.border),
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
    snackBarTheme: const SnackBarThemeData(behavior: SnackBarBehavior.floating, backgroundColor: Palette.raised, contentTextStyle: TextStyle(color: Palette.text)),
    progressIndicatorTheme: const ProgressIndicatorThemeData(color: Palette.accent, linearTrackColor: Palette.card2),
    pageTransitionsTheme: const PageTransitionsTheme(builders: {TargetPlatform.windows: FadeForwardsPageTransitionsBuilder()}),
  );
}
