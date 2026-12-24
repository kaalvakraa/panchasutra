// About: version, build fingerprints and licences (F18).
import 'dart:io' show Platform;

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../first_run.dart' show beforeYouStart;
import '../widgets.dart' show openLink;

const projectPage = 'https://github.com/kaalvakraa/panchasutra';

class AboutCard extends StatefulWidget {
  const AboutCard({super.key, required this.engine, required this.dataDir});
  final Engine engine;
  final String dataDir;

  @override
  State<AboutCard> createState() => _AboutCardState();
}

class _AboutCardState extends State<AboutCard> {
  Map<String, dynamic>? info;
  String? error;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final r = await widget.engine.get('/api/ps/about');
      if (mounted) setState(() => info = r);
    } catch (e) {
      if (mounted) setState(() => error = 'Could not read the version from the scanner: $e');
    }
  }

  String get _version {
    final i = info;
    if (i == null) return '…';
    final v = '${i['version'] ?? 'dev'}';
    final c = '${i['commit'] ?? ''}';
    return c.isEmpty ? v : '$v ($c)';
  }

  Future<void> _notices({bool privacy = false}) async {
    String text;
    try {
      text = '${(await widget.engine.get(privacy ? '/api/ps/privacy' : '/api/ps/notices'))['text']}';
    } catch (e) {
      text = 'Could not read it: $e';
    }
    if (!mounted) return;
    await _show(privacy ? 'Privacy' : 'Third-party notices', text);
  }

  Future<void> _report() async {
    final details = 'Panchasutra $_version\nWindows: ${Platform.operatingSystemVersion}';
    await showDialog<void>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Report a problem'),
        content: SizedBox(
          width: 520,
          child: SelectableText('Say what you did, what you expected and what happened; a picture helps.\n\n'
              'Reports are public. If you add engine.log (in ${widget.dataDir}), read it first: it can hold stock names and your Windows user name. '
              'Never send settings.json, broker keys or login codes.\n\n$details'),
        ),
        actions: [
          TextButton(onPressed: () => Clipboard.setData(ClipboardData(text: details)), child: const Text('Copy version details')),
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close')),
          FilledButton(onPressed: () => openLink('$projectPage/issues'), child: const Text('Open the report page')),
        ],
      ),
    );
  }

  Future<void> _show(String title, String text) async {
    await showDialog<void>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text(title),
        content: SizedBox(
          width: 640,
          height: 480,
          child: SingleChildScrollView(child: SelectableText(text, style: const TextStyle(fontFamily: 'Consolas', fontSize: 12))),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final fp = ((info?['fingerprints'] as List?) ?? const []).cast<Map>();
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('About', style: t.textTheme.titleMedium),
          const SizedBox(height: 8),
          Image.asset('assets/branding/logo_256.png', width: 128, height: 128, filterQuality: FilterQuality.medium),
          const SizedBox(height: 8),
          Text('Panchasutra $_version', key: const Key('about-version'), style: t.textTheme.bodyMedium),
          if (error != null) Text(error!, style: t.textTheme.bodySmall?.copyWith(color: t.colorScheme.error)),
          for (final f in fp)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Row(children: [
                Expanded(
                  child: SelectableText('${f['name']} SHA-256: ${f['sha256'] ?? 'could not be read'}',
                      style: t.textTheme.bodySmall?.copyWith(fontFamily: 'Consolas')),
                ),
                IconButton(
                  tooltip: 'Copy the SHA-256',
                  icon: const Icon(Icons.copy, size: 16),
                  onPressed: f['sha256'] == null ? null : () => Clipboard.setData(ClipboardData(text: '${f['sha256']}')),
                ),
              ]),
            ),
          if (info != null && fp.isEmpty)
            Text('Build fingerprints show in the installed app only.', style: t.textTheme.bodySmall),
          const SizedBox(height: 8),
          Text('Your data (price history, scans, broker settings) is kept in ${widget.dataDir}.', style: t.textTheme.bodySmall),
          Text('The scanner runs as a separate background program at ${widget.engine.base} and closes with this app.',
              style: t.textTheme.bodySmall),
          Text('Paper trading only: nothing in this app places, changes or cancels real orders. Not investment advice.',
              style: t.textTheme.bodySmall),
          Text('Panchasutra does not update itself. Install a newer version over this one: your data is kept.', style: t.textTheme.bodySmall),
          Text('Pine Script and TradingView are trademarks of TradingView, Inc. Chartink, NSE, Yahoo and the broker names belong to their owners. '
              'Panchasutra is independent: none of them approves it or is connected with it.',
              style: t.textTheme.bodySmall),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            OutlinedButton(
              onPressed: () => showLicensePage(
                context: context,
                applicationName: 'Panchasutra',
                applicationVersion: _version,
                applicationLegalese: 'MIT licence. Built on Market Lab (MIT).',
              ),
              child: const Text('App licences'),
            ),
            OutlinedButton(onPressed: _notices, child: const Text('Third-party notices')),
            OutlinedButton(onPressed: () => _notices(privacy: true), child: const Text('Privacy')),
            OutlinedButton(onPressed: () => _show('What Panchasutra is not', beforeYouStart), child: const Text('Not advice')),
            OutlinedButton(onPressed: () => openLink('$projectPage/releases'), child: const Text('Look for a new version')),
            OutlinedButton(onPressed: _report, child: const Text('Report a problem')),
          ]),
        ]),
      ),
    );
  }
}
