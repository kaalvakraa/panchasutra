// Small pieces the screens share.
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import 'state.dart';
import 'theme.dart';

Color get bullColor => Palette.bull;
Color get bearColor => Palette.bear;
Color get liveColor => Palette.live;

/// Indian digit grouping: 1,23,45,678.50 (the last three digits, then pairs).
String fmtNum(Object? v, [int digits = 2]) {
  if (v is! num) return '';
  final neg = v < 0;
  final s = v.abs().toStringAsFixed(digits);
  final parts = s.split('.');
  var whole = parts[0];
  if (whole.length > 3) {
    final head = whole.substring(0, whole.length - 3);
    final tail = whole.substring(whole.length - 3);
    whole = '${head.replaceAllMapped(RegExp(r'(\d)(?=(\d{2})+$)'), (m) => '${m[1]},')},$tail';
  }
  final out = parts.length > 1 ? '$whole.${parts[1]}' : whole;
  return neg ? '-$out' : out;
}

/// Rupees: "₹1,23,456.50"; with [compact], large values as lakh and crore ("₹12.35 L", "₹4.20 Cr").
String fmtInr(Object? v, {bool compact = false, int digits = 2}) {
  if (v is! num) return '';
  final sign = v < 0 ? '-' : '';
  final a = v.abs();
  if (compact && a >= 1e7) return '$sign₹${(a / 1e7).toStringAsFixed(2)} Cr';
  if (compact && a >= 1e5) return '$sign₹${(a / 1e5).toStringAsFixed(2)} L';
  return '$sign₹${fmtNum(a, digits)}';
}

/// A percentage to two decimals with its sign: "+1.25%".
String fmtPct(Object? v, {bool sign = true}) {
  if (v is! num) return '';
  return '${sign && v > 0 ? '+' : ''}${v.toStringAsFixed(2)}%';
}

/// How long ago, from seconds: "3 s ago", "4 min ago", "2 h ago".
String fmtAge(Object? seconds) {
  if (seconds is! num || seconds < 0) return '';
  final s = seconds.round();
  if (s < 60) return '$s s ago';
  if (s < 3600) return '${s ~/ 60} min ago';
  if (s < 86400) return '${s ~/ 3600} h ago';
  return '${s ~/ 86400} d ago';
}

/// An epoch time as Indian market time with seconds: "14:05:09 IST" (IST has no daylight saving, so +5:30 always).
String fmtClock(Object? epoch, {bool seconds = true}) {
  if (epoch is! num) return '';
  final d = DateTime.fromMillisecondsSinceEpoch((epoch * 1000).round(), isUtc: true).add(const Duration(hours: 5, minutes: 30));
  String two(int x) => x.toString().padLeft(2, '0');
  return '${two(d.hour)}:${two(d.minute)}${seconds ? ':${two(d.second)}' : ''} IST';
}

/// Plain-English meanings of the abbreviations the app shows, for tooltips.
const glossary = <String, String>{
  'ADX': 'Average Directional Index: how strong a trend is, whatever its direction (above 20 to 25 means a trend).',
  'DMI': 'Directional Movement Index: +DI above -DI means buyers lead; a crossover is a change in who leads.',
  'GFS': 'Grandfather-father-son: the same RSI check on three timeframes (month, week, day or hour).',
  'NR4': 'Narrow range 4: today\'s high-to-low range is the smallest of the last 4 days, often before a big move.',
  'NR7': 'Narrow range 7: the smallest daily range of the last 7 days.',
  'NR21': 'Narrow range 21: the smallest daily range of the last 21 days.',
  'PDH': 'Previous day high.',
  'PDL': 'Previous day low.',
  'BOS': 'Break of structure: price moved past the last swing high (or low).',
  'FVG': 'Fair value gap: a gap between three candles that price often comes back to fill.',
  'R multiple': 'Profit or loss measured in units of the risk taken: +2R means twice what you risked.',
  'AUC': 'Area under the curve: 0.5 is a coin toss, 1.0 is perfect. Even 0.55 is weak and may be luck; it does not mean profit.',
  'RSI': 'Relative Strength Index (14 days): above 70 is stretched up, below 30 stretched down.',
  'EMA': 'Exponential moving average: an average that weights recent prices more.',
  'VWAP': 'Volume-weighted average price for the day.',
  'SHAP': 'A way to show which inputs pushed a model\'s estimate up or down.',
  'F&O': 'Futures and options: the about 220 NSE stocks with derivatives.',
  'EOD': 'End of day: after the 15:30 close.',
  'T1': 'First target.',
  'T2': 'Second target.',
  'P&L': 'Profit and loss.',
};

/// The glossary entry for the first known abbreviation inside [text], if any.
String? glossaryFor(String text) {
  for (final e in glossary.entries) {
    if (RegExp('(^|[^A-Za-z])${RegExp.escape(e.key)}(\$|[^A-Za-z0-9])').hasMatch(text)) return '${e.key}: ${e.value}';
  }
  return null;
}

/// "2026-12-16 15:25" style times from the engine, shown as "16 Dec, 3:25 PM".
String fmtWhen(Object? iso) {
  if (iso is! String || iso.isEmpty) return '';
  // engine times are Indian market times; an offset (+05:30) would make DateTime turn them into UTC, so keep the
  // wall-clock time as written
  final d = DateTime.tryParse(iso.replaceFirst(' ', 'T').replaceFirst(RegExp(r'(Z|[+-]\d\d:?\d\d)$'), ''));
  if (d == null) return iso;
  final day = iso.trim().length <= 10;                 // a date only: a day's candle or an end-of-day scan
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  final h = d.hour % 12 == 0 ? 12 : d.hour % 12;
  final m = d.minute.toString().padLeft(2, '0');
  if (day) return '${d.day} ${months[d.month - 1]}';
  return '${d.day} ${months[d.month - 1]}, $h:$m ${d.hour < 12 ? 'AM' : 'PM'}';
}

/// The engine's clock seconds, in Indian market time: "23 Dec, 4:24 PM".
String fmtEpoch(Object? s) =>
    s is num ? fmtWhen(DateTime.fromMillisecondsSinceEpoch((s * 1000).round(), isUtc: true).add(const Duration(hours: 5, minutes: 30)).toIso8601String()) : '';

/// When a scan's prices are from and, for an end-of-day scan (which is about a whole day), when it ran:
/// "23 Dec, 3:25 PM" or "23 Dec close, scanned 4:24 PM".
String fmtScan(Map scan) {
  final asOf = '${scan['as_of'] ?? ''}';
  if (asOf.length > 10) return fmtWhen(asOf);
  final f = scan['finished'];
  if (f is! num) return '${fmtWhen(asOf)} close';
  // the engine's clock seconds, shown in Indian market time
  final ran = fmtEpoch(f);
  final sameDay = ran.startsWith('${fmtWhen(asOf)},');
  return '${fmtWhen(asOf)} close, scanned ${sameDay ? ran.substring(ran.indexOf(', ') + 2) : ran}';
}

/// Calls [onShow] each time the section it is on comes back to the front (the sections are kept, so nothing else tells
/// a card that what it read earlier may have changed on another section).
mixin ReadsOnShow<T extends StatefulWidget> on State<T> {
  bool? _wasOn;

  void onShow();

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final on = TickerMode.valuesOf(context).enabled;
    if (on && _wasOn == false) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) onShow();
      });
    }
    _wasOn = on;
  }
}

/// Keeps [things] (a dialog's text controllers) until the dialog has really gone: its boxes still use them while it fades out.
class Owns extends StatefulWidget {
  const Owns(this.things, {super.key, required this.child});
  final List<ChangeNotifier> things;
  final Widget child;
  @override
  State<Owns> createState() => _OwnsState();
}

class _OwnsState extends State<Owns> {
  @override
  void dispose() {
    for (final x in widget.things) {
      x.dispose();
    }
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}

Future<void> openLink(String url) async {
  final u = Uri.tryParse(url);
  if (u != null && (u.scheme == 'https' || u.scheme == 'http')) {
    await launchUrl(u, mode: LaunchMode.externalApplication);
  }
}

/// Text with the HTML tags the engine's broker steps carry taken out.
String plain(String? html) => (html ?? '')
    .replaceAll(RegExp(r'<br\s*/?>'), '\n')
    .replaceAll(RegExp(r'<[^>]+>'), '')
    .replaceAll('&amp;', '&')
    .replaceAll('&lt;', '<')
    .replaceAll('&gt;', '>')
    .replaceAll('&nbsp;', ' ')
    .trim();

/// The https links inside the engine's broker steps.
List<String> linksIn(String? html) =>
    RegExp(r'href="(https://[^"]+)"').allMatches(html ?? '').map((m) => m.group(1)!).toList();

class Pill extends StatelessWidget {
  const Pill(this.text, {super.key, this.color, this.tooltip});
  final String text;
  final Color? color;

  /// Shown on hover; when null, an abbreviation in the text (ADX, NR7, GFS...) explains itself.
  final String? tooltip;

  @override
  Widget build(BuildContext context) {
    final tip = tooltip ?? glossaryFor(text);
    final pill = _pill();
    return tip == null ? pill : Tooltip(message: tip, child: pill);
  }

  Widget _pill() {
    final c = color ?? Palette.text2;
    return Container(
      margin: const EdgeInsets.only(right: 6, top: 2, bottom: 2),
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(
        color: color == null ? Palette.card2 : Palette.tint(c),
        border: Border.all(color: color == null ? Palette.border : c.withValues(alpha: 0.35)),
        borderRadius: BorderRadius.circular(Radii.pill),
      ),
      child: Text(text, style: TextStyle(fontSize: 12, height: 1.3, color: c, fontWeight: FontWeight.w500)),
    );
  }
}

class BiasPill extends StatelessWidget {
  const BiasPill(this.bias, {super.key});
  final Object? bias;

  @override
  Widget build(BuildContext context) => switch (bias) {
        'bull' => Pill('▲ bullish', color: bullColor),
        'bear' => Pill('▼ bearish', color: bearColor),
        _ => const Pill('neutral'),
      };
}

/// "live stream" or "polled" next to a stock, from the engine's status (nothing without a broker).
class SourcePill extends StatelessWidget {
  const SourcePill(this.symbol, {super.key});
  final String symbol;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.read(context);                    // only its own notifier: a status change rebuilds no row
    return ValueListenableBuilder<Map>(valueListenable: app.sources, builder: (context, _, _) => _pill(app.source(symbol)));
  }

  Widget _pill(String? s) {
    if (s == 'stream') {
      return Tooltip(message: "Price from your broker's live stream, every second", child: Pill('live stream', color: liveColor));
    }
    if (s == 'poll') {
      return const Tooltip(message: 'Price asked from your broker every round (about once a minute on FYERS free plan)', child: Pill('polled'));
    }
    return const SizedBox.shrink();
  }
}

/// The conditions behind a hit, with the two numbers each one compared where the engine gives them.
class Conditions extends StatelessWidget {
  const Conditions(this.list, {super.key});
  final List<dynamic> list;

  @override
  Widget build(BuildContext context) {
    final mut = Theme.of(context).colorScheme.onSurfaceVariant;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final c in list)
          Padding(
            padding: const EdgeInsets.only(top: 3, left: 4),
            child: Text.rich(TextSpan(children: [
              const TextSpan(text: '•  '),
              TextSpan(text: c is Map ? '${c['text']}' : '$c'),
              if (c is Map && c['values'] is Map && (c['values'] as Map)['lhs'] != null)
                TextSpan(
                    text: '  (${fmtNum((c['values'] as Map)['lhs'])} vs ${fmtNum((c['values'] as Map)['rhs'])})',
                    style: TextStyle(color: mut)),
            ]), style: const TextStyle(fontSize: 13)),
          ),
      ],
    );
  }
}

class Message extends StatelessWidget {
  const Message(this.text, {super.key, this.error = false, this.onRetry});
  final String text;
  final bool error;
  final VoidCallback? onRetry;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(text, textAlign: TextAlign.center, style: TextStyle(color: error ? cs.error : cs.onSurfaceVariant)),
          if (onRetry != null) ...[const SizedBox(height: 12), OutlinedButton(onPressed: onRetry, child: const Text('Try again'))],
        ]),
      ),
    );
  }
}

/// The bar at the top of each screen: a title, a line of facts and optional buttons.
/// The market's condition at the last close, in one line: Nifty's trend and India VIX, and what that does to the
/// suggested quantities. Nothing is drawn until the engine knows it (or says why it does not).
class MarketLine extends StatelessWidget {
  const MarketLine({super.key});

  @override
  Widget build(BuildContext context) {
    final m = AppScope.of(context).status['market_check'];
    if (m is! Map || '${m['text'] ?? ''}'.isEmpty) return const SizedBox.shrink();
    final t = Theme.of(context);
    String? why(String side) => (m[side] as Map?)?['why'] as String?;
    final cut = m['sizing'] == true ? 'half quantity' : 'against the market';
    final notes = [
      if (why('long') != null) 'buys: $cut',
      if (why('short') != null) 'shorts: $cut',
    ];
    final (icon, color) = switch (m['trend']) {
      'up' => (Icons.trending_up, Palette.bull),
      'down' => (Icons.trending_down, Palette.bear),
      'mixed' => (Icons.trending_flat, Palette.text2),
      _ => (Icons.help_outline, Palette.muted),
    };
    return Padding(
      padding: const EdgeInsets.fromLTRB(Gap.xl, 0, Gap.xl, Gap.sm),
      child: Tooltip(
        message: "Nifty's trend and India VIX at the last close. Buys get half the quantity while Nifty is in a downtrend, and "
            'shorts while VIX is in the top fifth of its past year. The scans and their order do not change. Settings turns the smaller quantities off.',
        child: Row(children: [
          Icon(icon, size: 16, color: color),
          const SizedBox(width: Gap.sm),
          Flexible(
            child: Text.rich(
              TextSpan(children: [
                TextSpan(text: m['known'] == true ? 'Market: ${m['text']}' : '${m['text']}'),
                if (notes.isNotEmpty)
                  TextSpan(text: ' · ${notes.join(' · ')}', style: TextStyle(color: Palette.warn, fontWeight: FontWeight.w600)),
                if (m['as_of_text'] != null) TextSpan(text: ' · at the close of ${m['as_of_text']}'),
              ]),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: t.textTheme.bodySmall,
            ),
          ),
        ]),
      ),
    );
  }
}

/// A window with little height (a small laptop at 125% or 150%): the lists need it more than the figures above them.
bool lowWindow(BuildContext context) => MediaQuery.sizeOf(context).height < 600;

class ScreenHeader extends StatelessWidget {
  const ScreenHeader({super.key, required this.title, this.info, this.actions = const [], this.icon, this.signals = false});
  final String title;
  final String? info;
  final List<Widget> actions;
  final IconData? icon;

  /// The screen lists setups or picks: it says what they are not.
  final bool signals;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final low = lowWindow(context);
    return Padding(
      padding: EdgeInsets.fromLTRB(Gap.xl, low ? Gap.sm : Gap.lg + 2, Gap.xl, low ? Gap.xs : Gap.md),
      child: Row(crossAxisAlignment: CrossAxisAlignment.center, children: [
        if (icon != null) ...[
          Container(
            width: 36,
            height: 36,
            decoration: BoxDecoration(color: Palette.tint(Palette.accent, 0.18), borderRadius: BorderRadius.circular(Radii.md)),
            child: Icon(icon, size: 20, color: Palette.accent),
          ),
          const SizedBox(width: Gap.md),
        ],
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.titleLarge),
            if (info != null && info!.isNotEmpty && !(low && signals))
              Padding(
                padding: const EdgeInsets.only(top: 2),
                child: Tooltip(
                  message: info!,
                  child: Text(info!, maxLines: 2, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall),
                ),
              ),
            if (signals)
              Text('For study and paper trading only. Not advice; not shown to make money.',
                  maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall?.copyWith(color: Palette.warn)),
          ]),
        ),
        if (actions.isNotEmpty)
          Flexible(
            flex: 0,
            child: ConstrainedBox(
              // On a narrow window the actions wrap onto a second line rather than run off the edge.
              constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width * 0.55),
              child: Padding(
                padding: const EdgeInsets.only(left: Gap.sm),
                child: Wrap(
                  alignment: WrapAlignment.end,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  spacing: Gap.sm,
                  runSpacing: Gap.sm,
                  children: actions,
                ),
              ),
            ),
          ),
      ]),
    );
  }
}

/// A small figure with its label, for the summary row above a list ("Hits 12").
class Stat extends StatelessWidget {
  const Stat(this.label, this.value, {super.key, this.color});
  final String label;
  final String value;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: Gap.md, vertical: Gap.sm),
      decoration: BoxDecoration(color: Palette.card, border: Border.all(color: Palette.border), borderRadius: BorderRadius.circular(Radii.md)),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
        Text(label.toUpperCase(), style: t.textTheme.labelSmall),
        const SizedBox(height: 2),
        Text(value, style: t.textTheme.titleMedium?.copyWith(color: color, fontFeatures: tabular)),
      ]),
    );
  }
}

/// A heading above a group of things on a screen ("PRICE SOURCES").
class SectionLabel extends StatelessWidget {
  const SectionLabel(this.text, {super.key, this.trailing});
  final String text;
  final Widget? trailing;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: Gap.lg, bottom: Gap.sm),
        child: Row(children: [
          Expanded(child: Text(text.toUpperCase(), style: Theme.of(context).textTheme.labelSmall)),
          ?trailing,
        ]),
      );
}

/// A progress bar with its percentage, and what it is doing above it.
class PercentBar extends StatelessWidget {
  const PercentBar({super.key, required this.fraction, required this.label, this.dense = false});
  final double fraction;
  final String label;
  final bool dense;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final f = fraction.clamp(0.0, 1.0);
    final pct = '${(f * 100).round()}%';
    final bar = ClipRRect(
      borderRadius: BorderRadius.circular(4),
      child: LinearProgressIndicator(value: f, minHeight: dense ? 6 : 8),
    );
    if (dense) {
      return Row(children: [
        Flexible(child: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis, style: t.textTheme.bodySmall)),
        const SizedBox(width: 8),
        SizedBox(width: 120, child: bar),
        const SizedBox(width: 6),
        SizedBox(width: 36, child: Text(pct, style: t.textTheme.bodySmall)),
      ]);
    }
    return Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      Row(children: [Expanded(child: Text(label)), Text(pct, style: const TextStyle(fontWeight: FontWeight.w600))]),
      const SizedBox(height: 6),
      bar,
    ]);
  }
}
