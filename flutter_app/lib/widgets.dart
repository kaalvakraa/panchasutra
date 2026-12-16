// Small pieces the screens share.
import 'package:material_ui/material_ui.dart';
import 'package:url_launcher/url_launcher.dart';

import 'state.dart';

const bullColor = Color(0xFF3CCF7C);
const bearColor = Color(0xFFFF6B6B);
const liveColor = Color(0xFF5AB0FF);

String fmtNum(Object? v, [int digits = 2]) {
  if (v is! num) return '';
  final s = v.toStringAsFixed(digits);
  final parts = s.split('.');
  final whole = parts[0].replaceAllMapped(RegExp(r'(\d)(?=(\d{3})+$)'), (m) => '${m[1]},');
  return parts.length > 1 ? '$whole.${parts[1]}' : whole;
}

/// "2026-12-16 15:25" style times from the engine, shown as "16 Dec, 3:25 PM".
String fmtWhen(Object? iso) {
  if (iso is! String || iso.isEmpty) return '';
  final d = DateTime.tryParse(iso.replaceFirst(' ', 'T'));
  if (d == null) return iso;
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  final h = d.hour % 12 == 0 ? 12 : d.hour % 12;
  final m = d.minute.toString().padLeft(2, '0');
  return '${d.day} ${months[d.month - 1]}, $h:$m ${d.hour < 12 ? 'AM' : 'PM'}';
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
  const Pill(this.text, {super.key, this.color});
  final String text;
  final Color? color;

  @override
  Widget build(BuildContext context) {
    final c = color ?? Theme.of(context).colorScheme.onSurfaceVariant;
    return Container(
      margin: const EdgeInsets.only(right: 6, top: 2, bottom: 2),
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
      decoration: BoxDecoration(border: Border.all(color: c.withValues(alpha: 0.6)), borderRadius: BorderRadius.circular(20)),
      child: Text(text, style: TextStyle(fontSize: 12, color: c)),
    );
  }
}

class BiasPill extends StatelessWidget {
  const BiasPill(this.bias, {super.key});
  final Object? bias;

  @override
  Widget build(BuildContext context) => switch (bias) {
        'bull' => const Pill('bullish', color: bullColor),
        'bear' => const Pill('bearish', color: bearColor),
        _ => const Pill('neutral'),
      };
}

/// "live stream" or "polled" next to a stock, from the engine's status (nothing without a broker).
class SourcePill extends StatelessWidget {
  const SourcePill(this.symbol, {super.key});
  final String symbol;

  @override
  Widget build(BuildContext context) {
    final s = AppScope.of(context).source(symbol);
    if (s == 'stream') {
      return const Tooltip(message: "Price from your broker's live stream, every second", child: Pill('live stream', color: liveColor));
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
class ScreenHeader extends StatelessWidget {
  const ScreenHeader({super.key, required this.title, this.info, this.actions = const []});
  final String title;
  final String? info;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 16, 16, 8),
      child: Row(children: [
        Expanded(
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Text(title, style: t.textTheme.titleLarge),
            if (info != null && info!.isNotEmpty)
              Padding(padding: const EdgeInsets.only(top: 2), child: Text(info!, style: t.textTheme.bodySmall)),
          ]),
        ),
        ...actions,
      ]),
    );
  }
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
