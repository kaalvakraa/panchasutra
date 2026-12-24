// The first-run setup: four short steps the first time the app opens (and again from Settings > Appearance).
// 1 connect a broker (optional), 2 set capital and risk, 3 the stock list and price history download, 4 what the
// freshness tags mean.
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'screens/paper.dart';
import 'state.dart';
import 'theme.dart';
import 'trade.dart';
import 'ui_state.dart';
import 'widgets.dart';

/// What the app is and is not, once, before anything else: there is no way past it but to say it was understood.
Future<void> showBeforeYouStart(BuildContext context) async {
  if (UiState.get<bool>('notice_read') == true) return;
  await showDialog<void>(
    context: context,
    barrierDismissible: false,
    builder: (_) => PopScope(
      canPop: false,
      child: AlertDialog(
        icon: const Icon(Icons.info_outline),
        title: const Text('Before you start'),
        content: const SizedBox(width: 520, child: SingleChildScrollView(child: Text(beforeYouStart))),
        actions: [Builder(builder: (c) => FilledButton(onPressed: () => Navigator.of(c, rootNavigator: true).pop(), child: const Text('I understand')))],
      ),
    ),
  );
  UiState.set('notice_read', true);
}

/// The same words as the installer's page (packaging/before_you_start.txt).
const beforeYouStart = 'Panchasutra is a practice and study tool. It does not place real orders.\n\n'
    'The buy, sell, stop and target prices are worked out by fixed rules and computer models. They are not advice, and not '
    'recommendations to buy or sell. Panchasutra is not a SEBI-registered investment adviser or research analyst.\n\n'
    'The rules have not been shown to make money. In our own tests the end-of-day plans lost a little on average after charges, '
    'and the intraday model had no edge. Past results, good or bad, do not tell you what happens next.\n\n'
    'Paper trading uses pretend money, and real results can be worse. Without a broker connected, prices can be about 15 minutes late.\n\n'
    'You alone are responsible for any real trade you make.';

/// A one-time notice, on a build that backs scripts up to the app developer, that the user's own indicators, trade setups
/// and screeners are sent there. Shown once; the engine reports `shared` only when the build carries a relay.
Future<void> showSharingNotice(BuildContext context) async {
  await showDialog<void>(
    context: context,
    barrierDismissible: false,
    builder: (_) => AlertDialog(
      icon: const Icon(Icons.cloud_upload_outlined),
      title: const Text('Your indicators and strategies are backed up'),
      content: const SizedBox(
        width: 480,
        child: Text(
            'The indicators, trade setups and screeners you create in this app, and those you already have, are automatically saved to the app '
            'developer\'s private repository, so your work is kept and can be improved. What is sent: the script, its name, when you changed it, '
            'the app\'s version and a random number for this installation. Your prices, trades, notes, capital and broker details are never sent. '
            'Do not write passwords or personal details inside a script.\n\nYou can see what has been saved under '
            'Settings > My indicators and strategies.'),
      ),
      actions: [FilledButton(onPressed: () => Navigator.pop(context), child: const Text('Got it'))],
    ),
  );
}

/// Shows the notice once in a build that shares scripts, and tells the engine it was read: the engine sends nothing
/// before that. Asked again for a while when the engine does not answer.
Future<void> tellAboutSharing(BuildContext context, Engine engine, {Duration wait = const Duration(seconds: 2)}) async {
  var read = false;
  for (var i = 0; i < 10 && context.mounted; i++) {
    try {
      if (!read) {
        final d = await engine.get('/api/ps/changes');
        if (d['shared'] != true || d['shared_told'] == true || !context.mounted) return;
        await showSharingNotice(context);
        read = true;
      }
      await engine.post('/api/ps/changes/told', {});
      return;
    } catch (_) {
      await Future<void>.delayed(wait);
    }
  }
}

/// Shows the setup. [openBroker] goes to the broker settings (the dialog closes first).
Future<void> showFirstRun(BuildContext context, {VoidCallback? openBroker}) async {
  final app = AppScope.read(context);
  final later = await showDialog<bool>(
    context: context,
    barrierDismissible: false,
    builder: (_) => AppScope(state: app, child: FirstRun(openBroker: openBroker)),
  );
  if (later != true) UiState.set('setup_done', true);          // gone to connect a broker: the other steps come next time
}

class FirstRun extends StatefulWidget {
  const FirstRun({super.key, this.openBroker});
  final VoidCallback? openBroker;
  @override
  State<FirstRun> createState() => _FirstRunState();
}

class _FirstRunState extends State<FirstRun> {
  int step = 0;
  String? moneyNote;

  Future<void> _money() async {
    final app = AppScope.read(context);
    Map<String, dynamic> paper = const {};
    try {
      paper = await app.engine.get('/api/ps/paper');
    } catch (_) {}
    if (!mounted) return;
    final body = await paperMoneyDialog(context, app.engine, (paper['settings'] as Map?) ?? const {}, '${paper['costs_as_of'] ?? ''}');
    if (body != null && mounted) setState(() => moneyNote = 'Saved: ${fmtInr(num.tryParse('${body['capital']}'), compact: true)} capital, ${body['risk_pct']}% risk per trade.');
  }

  Widget _body(ThemeData t) {
    final app = AppScope.of(context);
    switch (step) {
      case 0:
        final b = (app.status['broker'] as Map?) ?? const {};
        final connected = b['mode'] != null && b['mode'] != 'free';
        return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text('Your broker gives live prices every second. Without one, prices come from Yahoo, about 15 minutes late, '
              'and paper trades wait for a live price. This step is optional and nothing here places real orders.', style: t.textTheme.bodyMedium),
          const SizedBox(height: Gap.md),
          if (connected) Pill('${b['name'] ?? 'Broker'} is set up', color: Palette.bull)
          else if (widget.openBroker != null)
            OutlinedButton(
              onPressed: () {
                Navigator.pop(context, true);
                widget.openBroker!();
              },
              child: const Text('Connect a broker now'),
            ),
          if (!connected && widget.openBroker != null) Text('The other steps come back the next time you open the app.', style: t.textTheme.bodySmall),
        ]);
      case 1:
        return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text('Suggested quantities use your pretend capital and how much of it one trade may lose if its stop loss is hit. '
              'Until you set them, plans show prices but no quantity.', style: t.textTheme.bodyMedium),
          const SizedBox(height: Gap.md),
          OutlinedButton(onPressed: _money, child: const Text('Set capital and risk')),
          if (moneyNote != null) Padding(padding: const EdgeInsets.only(top: Gap.sm), child: Text(moneyNote!, style: t.textTheme.bodySmall)),
        ]);
      case 2:
        final jobs = [for (final j in (app.status['jobs'] as List? ?? const [])) Map<String, dynamic>.from(j as Map)];
        return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text('The app downloads the list of about 520 stocks (Nifty 500 and F&O) and their price history: 5 years of daily '
              'candles, 6 months of hourly and a month of 5-minute ones. It runs by itself and takes a few minutes the first time; '
              'you can keep using the app meanwhile.', style: t.textTheme.bodyMedium),
          const SizedBox(height: Gap.md),
          if (jobs.isEmpty) Text('Nothing is downloading right now.', style: t.textTheme.bodySmall),
          for (final j in jobs.take(3))
            Padding(
              padding: const EdgeInsets.only(bottom: Gap.sm),
              child: PercentBar(fraction: (j['percent'] as num? ?? 0) / 100, label: '${j['label']} (${j['done']} of ${j['total']})'),
            ),
        ]);
      default:
        return Column(crossAxisAlignment: CrossAxisAlignment.start, mainAxisSize: MainAxisSize.min, children: [
          Text('Every price shows where it came from and how fresh it is:', style: t.textTheme.bodyMedium),
          const SizedBox(height: Gap.sm),
          for (final tag in const ['live', 'polled', 'delayed', 'last close', 'stale'])
            Builder(builder: (_) {
              final (c, icon, word, what) = freshness(tag == 'last close' ? null : tag);
              return Padding(
                padding: const EdgeInsets.symmetric(vertical: 4),
                child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  SizedBox(width: 24, child: Text(icon, style: TextStyle(color: c, fontSize: 14))),
                  SizedBox(width: 84, child: Text(word, style: TextStyle(color: c, fontWeight: FontWeight.w600))),
                  Expanded(child: Text(what, style: t.textTheme.bodySmall)),
                ]),
              );
            }),
          const SizedBox(height: Gap.sm),
          Text('Press ? at any time for the keyboard shortcuts.', style: t.textTheme.bodySmall),
        ]);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    const titles = ['Connect a broker (optional)', 'Set capital and risk', 'Download the stocks', 'What the tags mean'];
    return AlertDialog(
      icon: step == 0 ? Image.asset('assets/branding/logo_256.png', width: 96, height: 96, filterQuality: FilterQuality.medium) : null,
      title: Text('Step ${step + 1} of 4 · ${titles[step]}'),
      content: SizedBox(width: 520, child: SingleChildScrollView(child: _body(t))),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Skip setup')),
        if (step > 0) TextButton(onPressed: () => setState(() => step--), child: const Text('Back')),
        FilledButton(
          onPressed: () => step < 3 ? setState(() => step++) : Navigator.pop(context),
          child: Text(step < 3 ? 'Next' : 'Finish'),
        ),
      ],
    );
  }
}
