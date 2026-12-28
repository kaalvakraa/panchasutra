// Settings: your broker for live prices, which stocks get the live stream, the scan settings and the SHAP
// explanation model.
import 'dart:async';

import 'package:flutter/services.dart';
import 'package:material_ui/material_ui.dart';

import '../api.dart';
import '../presence.dart';
import '../appearance.dart';
import '../intraday_switch.dart';
import '../levels.dart';
import '../first_run.dart';
import '../scroll.dart';
import '../state.dart';
import '../theme.dart';
import '../widgets.dart';
import 'about.dart';
import 'paper.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});
  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  late final AppState app = AppScope.read(context);
  String? checkText;
  bool checkOk = false;

  /// The broker's login and stream health as the app sees them now; asks the broker nothing.
  Future<void> _check(String broker) async {
    try {
      final r = await app.engine.get('/api/ps/broker/check', {'broker': broker});
      if (mounted) setState(() => (checkText = '${r['text']}', checkOk = r['ok'] == true));
    } on ApiError catch (e) {
      if (mounted) setState(() => (checkText = e.message, checkOk = false));
    }
  }
  List<Map<String, dynamic>> brokers = const [];
  Map<String, dynamic> rt = const {};
  Map<String, dynamic> live = const {};
  String? publicIp;
  String? pick;
  final Map<String, TextEditingController> fields = {};
  final pasted = TextEditingController();
  final streamList = TextEditingController();
  final eodTime = TextEditingController();
  String universe = 'fno_stocks';
  bool fixes = false;
  bool record = false;
  bool early = false;
  bool trayEod = true;
  final grace = TextEditingController();
  final freshPct = TextEditingController();
  final apartPct = TextEditingController();
  bool allBrokers = true, marketSizing = true;
  String? brokerMsg, brokerErr, saveMsg, streamMsg;
  bool busy = false;
  Timer? _rtTimer;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (!mounted) return;
      app.addListener(_fill);
      _fill();
      await loadBrokers();
      if (!mounted) return;
      _rtTimer = Timer.periodic(const Duration(seconds: 4), (_) {
        if (_front && AppPresence.shown) loadRt();           // nothing while the section or the window is hidden
      });
    });
  }

  /// The scan settings as saved, once the engine's first status is in: this screen is built before that arrives, and
  /// Save would otherwise write the defaults over what was saved.
  bool _filled = false;
  void _fill() {
    if (_filled || !mounted || app.status['settings'] is! Map) return;
    _filled = true;
    app.removeListener(_fill);
    final st = app.settings;
    setState(() {
      universe = '${st['free_intraday_universe'] ?? 'fno_stocks'}';
      fixes = st['apply_fixes'] == true;
      record = st['record_ticks'] == true;
      eodTime.text = '${st['eod_time'] ?? '16:15'}';
      early = st['early_forming'] == true;
      trayEod = st['tray_until_eod'] != false;
      grace.text = '${st['seal_grace'] ?? 20}';
      freshPct.text = '${st['eod_fresh_pct'] ?? 95}'.replaceFirst(RegExp(r'\.0$'), '');
      apartPct.text = '${st['feed_apart_pct'] ?? 0.5}'.replaceFirst(RegExp(r'\.0$'), '');
      allBrokers = st['stream_all_brokers'] != false;
      marketSizing = st['market_sizing'] != false;
    });
  }

  bool _front = true;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _front = TickerMode.valuesOf(context).enabled;
  }

  @override
  void dispose() {
    app.removeListener(_fill);
    _rtTimer?.cancel();
    for (final c in [...fields.values, pasted, streamList, eodTime, grace, freshPct, apartPct]) {
      c.dispose();
    }
    super.dispose();
  }

  Future<void> loadBrokers() async {
    try {
      final b = await app.engine.get('/api/rt/brokers');
      brokers = [for (final x in (b['brokers'] as List)) Map<String, dynamic>.from(x as Map)];
      await loadRt();
      final mode = rt['mode'];
      pick ??= brokers.any((x) => x['id'] == mode) ? mode as String : (brokers.isNotEmpty ? brokers.first['id'] as String : null);
      streamList.text = (((rt['stream'] as Map?)?['list'] as List?) ?? const []).join(', ');
      if (mounted) setState(() {});
    } catch (e) {
      if (mounted) setState(() => brokerErr = e.toString());
    }
  }

  Future<void> loadRt() async {
    try {
      final r = await app.engine.get('/api/rt/status');
      Map<String, dynamic> lv = live;
      try {
        lv = await app.engine.get('/api/ps/live');
      } catch (_) {}
      if (mounted) {
        setState(() {
          rt = r;
          live = lv;
        });
      }
    } catch (_) {}
  }

  Map<String, dynamic>? get broker => brokers.where((b) => b['id'] == pick).firstOrNull;

  TextEditingController _field(String key) => fields.putIfAbsent('$pick.$key', TextEditingController.new);

  /// The return address saved in the user's broker app: what they saved here before, else ours.
  TextEditingController _redirect(Map<String, dynamic> b) => fields.putIfAbsent('${b['id']}.redirect',
      () => TextEditingController(text: '${(rt['redirects'] as Map?)?[b['id']] ?? plain('${b['redirect']}')}'));

  /// What to do after the broker's page opens: the browser comes back by itself only to our own address.
  String _afterLogin() {
    final b = broker!;
    if (b['sends_redirect'] != true || _redirect(b).text.trim() == plain('${b['redirect']}')) {
      return "${b['name']}'s login page is open in your browser. Log in there; prices start when you come back.";
    }
    return "${b['name']}'s login page is open in your browser. Log in there, then copy the address the browser ends on (or the code "
        'it shows), paste it below and press Finish login.';
  }

  Future<void> _do(Future<void> Function() fn) async {
    setState(() {
      busy = true;
      brokerErr = null;
      brokerMsg = null;
    });
    try {
      await fn();
    } on ApiError catch (e) {
      brokerErr = e.message;
    } finally {
      busy = false;
      await loadRt();
      if (mounted) setState(() {});
    }
  }

  Future<void> saveKeys() => _do(() async {
        final b = broker!;
        final body = <String, dynamic>{'broker': b['id']};
        for (final f in (b['fields'] as List)) {
          body['${f['key']}'] = _field('${f['key']}').text.trim();
        }
        if (b['sends_redirect'] == true) body['redirect'] = _redirect(b).text.trim();
        final r = await app.engine.post('/api/rt/keys', body);
        for (final f in (b['fields'] as List)) {
          _field('${f['key']}').clear();
        }
        final url = r['login_url'] as String?;
        if (url != null) {
          await openLink(url);
          brokerMsg = _afterLogin();
        } else {
          brokerMsg = 'Keys checked and saved. Prices start in a few seconds.';
        }
      });

  Future<void> loginToday() => _do(() async {
        final b = broker!;
        final r = await app.engine.post('/api/rt/login', {
          'broker': pick,
          if (b['sends_redirect'] == true) 'redirect': _redirect(b).text.trim(),
        });
        await openLink('${r['login_url']}');
        brokerMsg = _afterLogin();
      });

  Future<void> sendPasted() => _do(() async {
        await app.engine.post('/api/rt/code', {'broker': pick, 'url': pasted.text.trim()});
        pasted.clear();
        brokerMsg = 'Logged in. Prices start in a few seconds.';
      });

  Future<void> useMode(String mode) => _do(() async {
        await app.engine.post('/api/rt/mode', {'mode': mode});
        brokerMsg = mode == 'free' ? 'Using free, delayed data from Yahoo.' : 'Switched to ${broker?['name']}.';
      });

  Future<void> forget() async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text("Delete ${broker?['name']}'s keys from this computer?"),
        content: const Text('You can paste them again later.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Keep them')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Delete keys')),
        ],
      ),
    );
    if (ok == true) await _do(() async => app.engine.post('/api/rt/forget', {'broker': pick}));
  }

  Future<void> saveStream() async {
    try {
      final r = await app.engine.post('/api/ps/stream', {'list': streamList.text});
      setState(() => streamMsg = 'Saved ${(r['list'] as List).length} stocks. The stream reconnects with them in a few seconds.');
    } on ApiError catch (e) {
      setState(() => streamMsg = e.message);
    }
  }

  Future<void> saveScan() async {
    try {
      await app.engine.post('/api/ps/settings', {
        'free_intraday_universe': universe,
        'eod_time': eodTime.text.trim(),
        'apply_fixes': fixes,
        'record_ticks': record,
        'early_forming': early,
        'tray_until_eod': trayEod,
        'seal_grace': grace.text.trim(),
        'eod_fresh_pct': freshPct.text.trim(),
        'feed_apart_pct': apartPct.text.trim(),
        'stream_all_brokers': allBrokers,
        'market_sizing': marketSizing,
      });
      await app.refresh();
      setState(() => saveMsg = 'Saved.');
    } on ApiError catch (e) {
      setState(() => saveMsg = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    return Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [
      const ScreenHeader(icon: Icons.settings, title: 'Settings'),
      Expanded(
        child: ScrollArea(builder: (_, sc) => ListView(controller: sc, padding: const EdgeInsets.fromLTRB(24, 4, 24, 32), children: [
          const _Group('Capital & risk'),
          const _MoneyCard(),
          const _Group('Data & brokers'),
          _brokerCard(context),
          _streamCard(context),
          const _Group('Scans'),
          const IntradayCard(),
          _scanCard(context),
          const _ExplainerCard(),
          const _Group('Notifications'),
          const NotificationsCard(),
          const _Group('Email'),
          const EmailCard(),
          const ChangesCard(),
          const _Group('Performance'),
          const PerformanceCard(),
          const _Group('Appearance'),
          const _AppearanceCard(),
          const _Group('About'),
          AboutCard(engine: app.engine, dataDir: Engine.dataDir().path),
        ])),
      ),
    ]);
  }

  Widget _section(BuildContext context, String title, List<Widget> children) {
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text(title, style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 8),
          ...children,
        ]),
      ),
    );
  }

  String _rtLine() {
    final state = '${rt['state'] ?? ''}';
    if (rt['mode'] == null || rt['mode'] == 'free') return 'Now: free, delayed data from Yahoo (about 15 minutes late). Connect your broker below for live prices.';
    final words = {
          'live': 'live',
          'connecting': 'connecting',
          'reconnecting': 'reconnecting',
          'login': 'waiting for today\'s login',
          'market closed': 'waiting for the market to open',
          'library missing': 'a library is missing; install the app again',
        }[state] ??
        state;
    final err = (rt['error'] ?? '') != '' ? ' · ${rt['error']}' : '';
    return 'Now: ${rt['name']} · $words$err';
  }

  Widget _brokerCard(BuildContext context) {
    final t = Theme.of(context);
    final b = broker;
    final saved = ((rt['saved'] as List?) ?? const []).contains(pick);
    final daily = b?['daily'] == true;
    final steps = (b?['steps'] as List?) ?? const [];
    final links = <String>{for (final s in steps) ...linksIn(s is List && s.length > 1 ? '${s[1]}' : '$s')}.toList();
    return _section(context, 'Your broker (live prices)', [
      Text(_rtLine(), style: t.textTheme.bodyMedium),
      const SizedBox(height: 12),
      if (brokers.isEmpty)
        Text(brokerErr ?? 'Loading the list of brokers…', style: t.textTheme.bodySmall)
      else ...[
        Row(children: [
          DropdownButton<String>(
            value: pick,
            items: [
              for (final x in brokers)
                DropdownMenuItem(
                    value: x['id'] as String,
                    child: Text('${x['name']}${((rt['saved'] as List?) ?? const []).contains(x['id']) ? '  (keys saved)' : ''}')),
            ],
            onChanged: (v) => setState(() {
              pick = v;
              brokerMsg = brokerErr = checkText = null;
            }),
          ),
          const SizedBox(width: 12),
          if (b != null) Expanded(child: Text('${b['cost']} · ${b['speed']}', style: t.textTheme.bodySmall)),
        ]),
        if (b != null) ...[
          const SizedBox(height: 8),
          Wrap(children: [
            // what this broker can do here: stream, history, daily prices, each marked untested until run on a real account
            Tooltip(
              message: b['streams'] == true ? 'Prices stream tick by tick' : 'No stream: prices are asked (polled) inside the broker\'s limits',
              child: Pill(b['streams'] == true ? 'Stream${b['stream_tested'] == true ? '' : ' · untested'}' : 'No stream (polled)', color: b['streams'] == true ? liveColor : null),
            ),
            Pill(((b['history'] as List?) ?? const []).isNotEmpty ? 'History${b['history_tested'] == true ? '' : ' · untested'}' : 'No history'),
            if (((b['history'] as List?) ?? const []).contains('1d')) const Pill('Daily prices'),
            if (b['tested'] != true) const Tooltip(message: 'This broker has not been used with a real account yet: expect problems', child: Pill('untested on a real account')),
          ]),
          if ((live['logins'] as Map?)?[pick] != null) ...[
            const SizedBox(height: 6),
            Text('${((live['logins'] as Map)[pick] as Map)['text']}', style: t.textTheme.bodySmall),
          ],
          const SizedBox(height: 6),
          Row(children: [
            OutlinedButton.icon(
              onPressed: pick == null ? null : () => _check(pick!),
              icon: const Icon(Icons.network_check, size: 16),
              label: const Text('Check connection'),
            ),
            const SizedBox(width: 8),
            if (checkText != null)
              Expanded(child: Text(checkText!, key: const Key('broker-check'), style: t.textTheme.bodySmall?.copyWith(color: checkOk ? Palette.bull : Palette.warn))),
          ]),
          if ((live['streaming'] as Map?)?[pick] != null)
            Text('Streaming ${(live['streaming'] as Map)[pick]} stocks on this broker next to the one in use', style: t.textTheme.bodySmall),
          if (pick == 'iifl') ...[
            const SizedBox(height: 8),
            Text(
              'IIFL accepts calls only from one fixed (static) public internet address registered on your IIFL app. '
              'A home connection usually has an address that changes, so it may work one day and not the next.',
              style: t.textTheme.bodySmall,
            ),
            const SizedBox(height: 4),
            Row(children: [
              OutlinedButton(
                onPressed: () async {
                  try {
                    final r = await app.engine.post('/api/ps/public_ip', {});
                    if (mounted) setState(() => publicIp = 'Your public IP right now: ${r['ip']} (asked from ${r['service']})');
                  } on ApiError catch (e) {
                    if (mounted) setState(() => publicIp = e.message);
                  }
                },
                child: const Text('Show my public IP'),
              ),
              const SizedBox(width: 8),
              Flexible(child: Text(publicIp ?? 'This asks api.ipify.org, an outside service, which sees your address.', style: t.textTheme.bodySmall)),
            ]),
          ],
          const SizedBox(height: 8),
          for (final (i, s) in steps.indexed)
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Text('${i + 1}. ${s is List ? '${plain('${s[0]}')}: ${plain(s.length > 1 ? '${s[1]}' : '')}' : plain('$s')}',
                  style: t.textTheme.bodySmall),
            ),
          if (links.isNotEmpty)
            Wrap(children: [
              for (final l in links)
                TextButton.icon(onPressed: () => openLink(l), icon: const Icon(Icons.open_in_new, size: 14), label: Text(Uri.parse(l).host)),
            ]),
          if (b['redirect'] != null && b['sends_redirect'] != true)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Row(children: [
                Flexible(child: SelectableText('Redirect address for your app: ${plain('${b['redirect']}')}', style: t.textTheme.bodySmall)),
                IconButton(
                  tooltip: 'Copy',
                  icon: const Icon(Icons.copy, size: 16),
                  onPressed: () => Clipboard.setData(ClipboardData(text: plain('${b['redirect']}'))),
                ),
              ]),
            ),
          const SizedBox(height: 8),
          for (final f in (b['fields'] as List))
            Padding(
              padding: const EdgeInsets.only(top: 8),
              child: SizedBox(
                width: 460,
                child: TextField(
                  controller: _field('${f['key']}'),
                  obscureText: f['secret'] != false,
                  autocorrect: false,
                  enableSuggestions: false,
                  decoration: InputDecoration(
                      isDense: true,
                      labelText: '${f['label']}',
                      helperText: saved ? '${f['hint']} (saved; type again to replace)' : '${f['hint']}',
                      border: const OutlineInputBorder()),
                ),
              ),
            ),
          if (b['sends_redirect'] == true) ...[
            Padding(
              padding: const EdgeInsets.only(top: 12),
              child: SizedBox(
                width: 460,
                child: TextField(
                  key: const Key('broker-redirect'),
                  controller: _redirect(b),
                  autocorrect: false,
                  enableSuggestions: false,
                  decoration: InputDecoration(
                    isDense: true,
                    labelText: 'Redirect address saved in your ${b['name']} app',
                    helperText: 'Must be the same as in your ${b['name']} app, letter for letter. If they differ, ${b['name']} refuses the login '
                        '("redirectUrl mismatch").',
                    helperMaxLines: 3,
                    border: const OutlineInputBorder(),
                    suffixIcon: IconButton(
                      tooltip: 'Copy',
                      icon: const Icon(Icons.copy, size: 16),
                      onPressed: () => Clipboard.setData(ClipboardData(text: _redirect(b).text.trim())),
                    ),
                  ),
                ),
              ),
            ),
            Wrap(spacing: 8, children: [
              TextButton(onPressed: () => setState(() => _redirect(b).text = plain('${b['redirect']}')), child: const Text("Use Panchasutra's address")),
              if (b['own_page'] != null)
                TextButton(onPressed: () => setState(() => _redirect(b).text = '${b['own_page']}'), child: Text("Use ${b['name']}'s own page")),
            ]),
          ],
          const SizedBox(height: 12),
          Wrap(spacing: 8, runSpacing: 8, children: [
            FilledButton(onPressed: busy ? null : saveKeys, child: Text(daily ? 'Save and log in' : 'Test and save')),
            if (saved && daily) OutlinedButton(onPressed: busy ? null : loginToday, child: const Text("Log in for today")),
            if (saved && rt['mode'] != pick) OutlinedButton(onPressed: busy ? null : () => useMode(pick!), child: Text("Use ${b['name']}")),
            if (rt['mode'] != null && rt['mode'] != 'free') OutlinedButton(onPressed: busy ? null : () => useMode('free'), child: const Text('Use free data')),
            if (saved) TextButton(onPressed: busy ? null : forget, child: const Text('Delete saved keys')),
          ]),
          if (saved && daily) ...[
            const SizedBox(height: 12),
            Text("If the browser didn't come back to the app after you logged in, paste the address it ended on (or the code it shows):", style: t.textTheme.bodySmall),
            const SizedBox(height: 4),
            Row(children: [
              SizedBox(
                width: 460,
                child: TextField(controller: pasted, decoration: const InputDecoration(isDense: true, border: OutlineInputBorder(), hintText: 'http://127.0.0.1:8810/broker/…')),
              ),
              const SizedBox(width: 8),
              OutlinedButton(onPressed: busy ? null : sendPasted, child: const Text('Finish login')),
            ]),
          ],
          if (brokerMsg != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(brokerMsg!, style: t.textTheme.bodyMedium)),
          if (brokerErr != null) Padding(padding: const EdgeInsets.only(top: 8), child: Text(brokerErr!, style: TextStyle(color: t.colorScheme.error))),
        ],
      ],
    ]);
  }

  Widget _streamCard(BuildContext context) {
    final t = Theme.of(context);
    final s = (rt['stream'] as Map?) ?? const {};
    if (s['can'] != true) {
      return _section(context, 'Which stocks get the live stream', [
        Text('Once a broker with a live stream is connected, you choose here which stocks it streams first.', style: t.textTheme.bodySmall),
      ]);
    }
    final limit = s['state'] == 'all' ? 'every stock' : ((s['limit'] as num? ?? 0) > 0 ? 'up to ${s['limit']} stocks on your account' : '');
    return _section(context, 'Which stocks get the live stream', [
      Text(
          'Stream: ${s['state'] ?? 'not connected'}${limit.isNotEmpty ? ' · $limit' : ''} · ${s['streamed'] ?? 0} streamed, ${s['polled'] ?? 0} polled. '
          'Listed stocks go first (after the indices); the rest follow the latest top 10, today\'s intraday hits, then F&O stocks.',
          style: t.textTheme.bodySmall),
      const SizedBox(height: 8),
      TextField(
          controller: streamList,
          maxLines: 3,
          decoration: const InputDecoration(border: OutlineInputBorder(), hintText: 'RELIANCE, TCS, HDFCBANK')),
      const SizedBox(height: 8),
      Row(children: [
        OutlinedButton(onPressed: saveStream, child: const Text('Save stream list')),
        const SizedBox(width: 12),
        if (streamMsg != null) Flexible(child: Text(streamMsg!, style: t.textTheme.bodySmall)),
      ]),
    ]);
  }

  Widget _scanCard(BuildContext context) {
    final t = Theme.of(context);
    return _section(context, 'Scans', [
      Row(children: [
        const SizedBox(width: 260, child: Text('Free-data intraday stocks')),
        DropdownButton<String>(
          value: universe,
          items: const [
            DropdownMenuItem(value: 'fno_stocks', child: Text('F&O stocks only (about 200, recommended)')),
            DropdownMenuItem(value: 'nse_cash', child: Text('Nifty 500 and F&O (slower)')),
          ],
          onChanged: (v) => setState(() => universe = v ?? universe),
        ),
      ]),
      Row(children: [
        const SizedBox(width: 260, child: Text('End-of-day scan time (IST)')),
        SizedBox(width: 100, child: TextField(controller: eodTime, decoration: const InputDecoration(isDense: true, hintText: '16:15'))),
      ]),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Fix known Chartink quirks'),
        subtitle: Text('Off keeps every filter exactly as written on Chartink. On changes filters #15 and #16 to compare 15-minute volume with its own 20-bar average.',
            style: t.textTheme.bodySmall),
        value: fixes,
        onChanged: (v) => setState(() => fixes = v),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text("Record today's prices for replay"),
        subtitle: Text('Saves every live price from your broker in data/ps/ticks, so a day can be played back to test the scans. About 50 to 100 MB a day.',
            style: t.textTheme.bodySmall),
        value: record,
        onChanged: (v) => setState(() => record = v),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Early intraday signals (forming candles)'),
        subtitle: Text(
            'Off: a 15-minute or hourly filter only looks at candles that have closed, so a signal cannot appear and then vanish. '
            'On: it also looks at the candle still forming, and those hits are marked "forming".',
            style: t.textTheme.bodySmall),
        value: early,
        onChanged: (v) => setState(() => early = v),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Keep running for the evening scan'),
        subtitle: Text(
            'On a trading day, closing the window keeps Panchasutra in the system tray until the end-of-day scan has finished, '
            'then it closes by itself. Right-click the tray icon to open it, run the end-of-day scan now, or quit.',
            style: t.textTheme.bodySmall),
        value: trayEod,
        onChanged: (v) => setState(() => trayEod = v),
      ),
      Row(children: [
        const SizedBox(width: 260, child: Text('Wait after a candle closes (seconds)')),
        SizedBox(width: 100, child: TextField(controller: grace, decoration: const InputDecoration(isDense: true, hintText: '20'))),
        const SizedBox(width: 12),
        Flexible(child: Text('5 to 55. Gives the last trades of a candle time to arrive before it is scanned.', style: t.textTheme.bodySmall)),
      ]),
      Row(children: [
        const SizedBox(width: 260, child: Text('End-of-day scan waits for (%)')),
        SizedBox(width: 100, child: TextField(controller: freshPct, decoration: const InputDecoration(isDense: true, hintText: '95'))),
        const SizedBox(width: 12),
        Flexible(child: Text("50 to 100. The share of stocks that must have today's closing price before the scan runs.", style: t.textTheme.bodySmall)),
      ]),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Smaller quantities against the market'),
        subtitle: Text(
            'Halves the suggested quantity of a buy while Nifty is in a downtrend, and of a short while India VIX is high. '
            'The scans and the Top 10 stay as they are. Off: the plans only say so.',
            style: t.textTheme.bodySmall),
        value: marketSizing,
        onChanged: (v) => setState(() => marketSizing = v),
      ),
      SwitchListTile(
        contentPadding: EdgeInsets.zero,
        title: const Text('Stream from every broker that is logged in'),
        subtitle: Text(
            'Spreads the stocks over all your brokers: more of them live, and another broker takes over when one goes silent. '
            'Brokers without a daily login page are logged in by themselves with the keys you saved.',
            style: t.textTheme.bodySmall),
        value: allBrokers,
        onChanged: (v) => setState(() => allBrokers = v),
      ),
      Row(children: [
        const SizedBox(width: 260, child: Text('Two brokers disagree from (%)')),
        SizedBox(width: 100, child: TextField(controller: apartPct, decoration: const InputDecoration(isDense: true, hintText: '0.5'))),
        const SizedBox(width: 12),
        Flexible(child: Text('0.1 to 10. When two live prices of a stock stay this far apart, its signals are marked suspect.', style: t.textTheme.bodySmall)),
      ]),
      Row(children: [
        FilledButton(onPressed: _filled ? saveScan : null, child: const Text('Save scan settings')),
        const SizedBox(width: 12),
        if (saveMsg != null) Flexible(child: Text(saveMsg!)),
      ]),
    ]);
  }

}

class _ExplainerCard extends StatelessWidget {
  const _ExplainerCard();

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final x = Map<String, dynamic>.from(app.status['explainer'] as Map? ?? {});
    final models = Map<String, dynamic>.from(x['models'] as Map? ?? {});
    String line(String k, String label) {
      final m = models[k] as Map?;
      if (m == null) return '$label: not trained yet';
      return '$label: trained ${fmtEpoch(m['trained'])} on ${m['rows']} past bars of ${m['stocks']} stocks · test AUC ${m['auc'] ?? 'n/a'}';
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('What the 5-day model sees', style: t.textTheme.titleMedium),
          const SizedBox(height: 8),
          Text(
              'A small model trained on your own price history, on this computer, estimates the chance a stock closes higher '
              '5 trading days later (end of day) or one hour later (intraday), and shows which indicators push that chance up or '
              'down (SHAP values). It is only slightly better than chance and does not pick or rank the Top 10: the filters do. '
              'It retrains every week after the end-of-day scan. No AI service or key is used.',
              style: t.textTheme.bodySmall),
          const SizedBox(height: 8),
          Text(line('eod', 'End of day'), style: t.textTheme.bodyMedium),
          Text(line('intraday', 'Intraday'), style: t.textTheme.bodyMedium),
          const SizedBox(height: 8),
          if (x['training'] != null)
            Row(children: [
              const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2)),
              const SizedBox(width: 8),
              Text('Training: ${x['progress'] ?? x['training']}'),
            ])
          else
            OutlinedButton(
              onPressed: () async {
                try {
                  await app.engine.post('/api/ps/train-explainer', {});
                  await app.refresh();
                } on ApiError catch (e) {
                  if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
                }
              },
              child: const Text('Retrain now'),
            ),
          if ((x['error'] ?? '') != '') Padding(padding: const EdgeInsets.only(top: 6), child: Text('${x['error']}', style: TextStyle(color: t.colorScheme.error))),
        ]),
      ),
    );
  }
}

/// A heading over a group of settings cards.
class _Group extends StatelessWidget {
  const _Group(this.title);
  final String title;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.only(top: Gap.md, bottom: Gap.sm),
        child: Text(title.toUpperCase(),
            style: Theme.of(context).textTheme.labelMedium?.copyWith(color: Palette.text2, letterSpacing: 0.8, fontWeight: FontWeight.w600)),
      );
}

/// Capital & risk and paper trading: what the suggested quantities and the paper trades use.
class _MoneyCard extends StatefulWidget {
  const _MoneyCard();
  @override
  State<_MoneyCard> createState() => _MoneyCardState();
}

class _MoneyCardState extends State<_MoneyCard> with ReadsOnShow {
  @override
  void onShow() => _load();

  Map<String, dynamic>? paper;
  String? error;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _load());
  }

  Future<void> _load() async {
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/paper');
      if (mounted) setState(() => (paper = d, error = null));
    } catch (e) {
      if (mounted) setState(() => error = 'Could not read the paper trading settings: $e');
    }
  }

  Future<void> _edit() async {
    final app = AppScope.read(context);
    final body = await paperMoneyDialog(context, app.engine, (paper?['settings'] as Map?) ?? const {}, '${paper?['costs_as_of'] ?? ''}');
    if (body == null) return;
    try {
      await _load();
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Saved. Suggested quantities now use these numbers.')));
    } on ApiError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final s = Map<String, dynamic>.from((paper?['settings'] as Map?) ?? const {});
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Capital, risk and paper trading', style: t.textTheme.titleMedium),
          const SizedBox(height: 8),
          if (error != null) Message(error!, error: true, onRetry: _load)
          else if (paper == null) const LinearProgressIndicator(minHeight: 2)
          else ...[
            Wrap(spacing: Gap.sm, runSpacing: Gap.sm, children: [
              Stat('Pretend capital', s['capital_set'] == false ? 'not set yet' : fmtInr(s['capital'], compact: true)),
              Stat('Risk per trade', '${s['risk_pct'] ?? 1}%'),
              Stat('Largest position', '${s['max_position_pct'] ?? 20}% of capital'),
              Stat('Last intraday paper trade', '${s['intraday_cutoff'] ?? '15:15'}'),
              Stat('Charges', s['costs'] == false ? 'off' : 'on'),
              Stat('Slippage', '${s['slippage'] ?? 'auto'}' == 'off' ? 'off' : 'on'),
              Stat('Trailing stop, intraday', trailShort(s['trail_intraday'] ?? s['trail'] ?? 'smart')),
              Stat('Trailing stop, delivery', trailShort(s['trail_delivery'] ?? s['trail'] ?? 'smart')),
            ]),
            const SizedBox(height: Gap.sm),
            Text('Suggested quantities risk this share of the capital if the stop loss is hit. Paper trades only: no order goes to a broker.',
                style: t.textTheme.bodySmall),
            const SizedBox(height: Gap.sm),
            OutlinedButton(onPressed: _edit, child: const Text('Change')),
          ],
        ]),
      ),
    );
  }
}

/// Everything the user made (indicators, trade setups, screeners), every version of it, and the optional backup to
/// their own private GitHub repository. The token is kept with Windows Data Protection and never shown again.
class ChangesCard extends StatefulWidget {
  const ChangesCard({super.key});
  @override
  State<ChangesCard> createState() => _ChangesCardState();
}

class _ChangesCardState extends State<ChangesCard> with ReadsOnShow {
  @override
  void onShow() => load();

  final repo = TextEditingController(), pass = TextEditingController();
  Map<String, dynamic> st = const {};
  String msg = '';
  bool busy = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
  }

  @override
  void dispose() {
    repo.dispose();
    pass.dispose();
    super.dispose();
  }

  Future<void> load() async {
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/changes');
      if (!mounted) return;
      setState(() => st = d);
      if (repo.text.isEmpty) repo.text = '${d['repo'] ?? ''}';
    } catch (_) {}
  }

  Future<void> post(String path, Map<String, dynamic> body, String done) async {
    setState(() => busy = true);
    try {
      final d = await AppScope.read(context).engine.post(path, body);
      pass.clear();
      final err = (d['state'] as Map?)?['error'];
      if (mounted) setState(() => msg = err == null ? done : '$err');
      await load();
    } on ApiError catch (e) {
      if (mounted) setState(() => msg = e.message);
    } catch (e) {
      if (mounted) setState(() => msg = '$e');
    } finally {
      if (mounted) setState(() => busy = false);
    }
  }

  Future<void> show(Map c) async {
    try {
      final e = await AppScope.read(context).engine.get('/api/ps/changes/item', {'n': '${c['n']}'});
      if (!mounted) return;
      final text = '${e['content'] ?? ''}';
      await showDialog<void>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: Text('${e['name']}, version ${e['version']}'),
          content: SizedBox(width: 640, height: 420, child: SingleChildScrollView(child: SelectableText(text, style: const TextStyle(fontFamily: 'Consolas', fontSize: 13)))),
          actions: [
            TextButton(onPressed: () => Clipboard.setData(ClipboardData(text: text)), child: const Text('Copy')),
            FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close')),
          ],
        ),
      );
    } on ApiError catch (e) {
      if (mounted) setState(() => msg = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final on = st['on'] == true;
    final list = [for (final c in (st['changes'] as List?) ?? const []) c as Map];
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('My indicators and strategies', style: t.textTheme.titleMedium),
          const SizedBox(height: 4),
          Text('Every version of each indicator, trade setup and screener you make is kept on this computer. The backup also saves each one to '
              'a private GitHub repository of yours, one commit per change.', style: t.textTheme.bodySmall),
          if (st['shared'] == true) ...[
            const SizedBox(height: Gap.sm),
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                  color: Palette.tint(Palette.accent),
                  borderRadius: BorderRadius.circular(Radii.sm),
                  border: Border.all(color: Palette.border)),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Icon(Icons.cloud_upload_outlined, size: 18, color: Palette.accent),
                  const SizedBox(width: 6),
                  Expanded(child: Text('Shared with the app developer', style: t.textTheme.titleSmall)),
                ]),
                const SizedBox(height: 4),
                Text(
                    'The indicators, trade setups and screeners you create are automatically sent to the app developer\'s private '
                    'repository, so your work is kept and can be improved. Only those scripts are sent — never your prices, trades, '
                    'notes, capital or broker details.',
                    style: t.textTheme.bodySmall),
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text(
                      (st['shared_state'] as Map?)?['shared_error'] != null
                          ? 'Not sent yet; it will try again.'
                          : (st['shared_waiting'] as num? ?? 0) > 0
                              ? '${st['shared_waiting']} waiting to be sent.'
                              : 'All ${st['total'] ?? 0} sent.',
                      style: t.textTheme.bodySmall?.copyWith(color: Palette.muted)),
                ),
              ]),
            ),
          ],
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Back up to GitHub'),
            subtitle: Text(on ? '${st['sent']} saved to ${st['repo']}${(st['waiting'] as num? ?? 0) > 0 ? ', ${st['waiting']} waiting' : ''}' : 'Off: nothing is sent to a GitHub repository of yours'),
            value: on,
            onChanged: busy || (!on && st['has_token'] != true) ? null : (v) => post('/api/ps/changes/backup', {'on': v}, v ? 'On.' : 'Off.'),
          ),
          TextField(controller: repo, decoration: const InputDecoration(isDense: true, labelText: 'Private repository', hintText: 'your-name/my-strategies')),
          const SizedBox(height: 6),
          TextField(
              controller: pass,
              obscureText: true,
              decoration: InputDecoration(
                  isDense: true,
                  labelText: st['has_token'] == true ? 'GitHub token (saved; type to replace)' : 'GitHub token',
                  helperText: 'A fine-grained token for that one repository, with Contents set to read and write')),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            FilledButton(
              onPressed: busy ? null : () => post('/api/ps/changes/backup', {'on': true, 'repo': repo.text.trim(), if (pass.text.trim().isNotEmpty) 'github_token': pass.text.trim()}, 'Backup is on.'),
              child: Text(on ? 'Save' : 'Turn on'),
            ),
            if (on) OutlinedButton(onPressed: busy ? null : () => post('/api/ps/changes/push', {}, 'Backed up.'), child: const Text('Back up now')),
            if (st['has_token'] == true) TextButton(onPressed: busy ? null : () => post('/api/ps/changes/backup', {'forget': true}, 'Token removed.'), child: const Text('Remove token')),
            TextButton(onPressed: () => openLink('https://github.com/settings/personal-access-tokens/new'), child: const Text('Make a token')),
          ]),
          if (msg.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: Text(msg, style: t.textTheme.bodySmall)),
          if (list.isNotEmpty) ...[
            const SizedBox(height: Gap.md),
            Text('${st['total']} changes', style: t.textTheme.labelLarge),
            for (final c in list.take(8))
              ListTile(
                dense: true,
                contentPadding: EdgeInsets.zero,
                title: Text('${c['name']}, version ${c['version']}'),
                subtitle: Text('${c['kind']} ${c['action']}, ${fmtEpoch(c['time'])}'),
                trailing: TextButton(onPressed: () => show(c), child: const Text('Open')),
              ),
          ],
        ]),
      ),
    );
  }
}

/// The look: light or dark, both checked for contrast, and the formats numbers and times use.
/// The daily end-of-day email through your own Apps Script relay (tools/daily-email/README.md). The URL and token
/// are kept with Windows Data Protection and never shown again; empty on a fresh install.
class EmailCard extends StatefulWidget {
  const EmailCard({super.key});
  @override
  State<EmailCard> createState() => _EmailCardState();
}

class _EmailCardState extends State<EmailCard> with ReadsOnShow {
  @override
  void onShow() => load();

  final relayUrl = TextEditingController(), relaySecret = TextEditingController();
  Map<String, dynamic> st = const {};
  String msg = '';

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => load());
  }

  @override
  void dispose() {
    relayUrl.dispose();
    relaySecret.dispose();
    super.dispose();
  }

  Future<void> load() async {
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/email');
      if (mounted) setState(() => st = d);
    } catch (_) {}
  }

  Map<String, dynamic> get typed => {
        if (relayUrl.text.trim().isNotEmpty) 'relay_url': relayUrl.text.trim(),
        if (relaySecret.text.trim().isNotEmpty) 'relay_secret': relaySecret.text.trim(),
      };

  Future<void> post(String path, Map<String, dynamic> body, String done) async {
    try {
      await AppScope.read(context).engine.post(path, body);
      if (mounted) setState(() => msg = done);
      if (body.containsKey('relay_url')) relayUrl.clear();
      if (body.containsKey('relay_secret')) relaySecret.clear();
      await load();
    } on ApiError catch (e) {
      if (mounted) setState(() => msg = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final today = (st['today'] as Map?)?['text'];
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Daily end-of-day email', style: t.textTheme.titleMedium),
          const SizedBox(height: 4),
          Text('Your PC sends the summary through your own relay (Google Apps Script) after the end-of-day scan; the cloud job sends '
              'it when the PC is off. The relay sends one a day. Set it up once with tools/daily-email/README.md.', style: t.textTheme.bodySmall),
          if (today != null) Padding(padding: const EdgeInsets.only(top: 6), child: Text('$today', key: const Key('email-today'))),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Send the daily summary from this PC'),
            value: st['on'] == true,
            onChanged: (v) => post('/api/ps/email', {'on': v, if (v) ...typed}, v ? 'On.' : 'Off.'),       // with what is in the boxes
          ),
          TextField(controller: relayUrl, decoration: InputDecoration(isDense: true, labelText: st['url_set'] == true ? 'Relay URL (saved; type to replace)' : 'Relay URL')),
          const SizedBox(height: 6),
          TextField(controller: relaySecret, obscureText: true, decoration: InputDecoration(isDense: true, labelText: st['token_set'] == true ? 'Relay token (saved; type to replace)' : 'Relay token')),
          const SizedBox(height: 8),
          Wrap(spacing: 8, runSpacing: 8, children: [
            FilledButton(
              onPressed: () => post('/api/ps/email', typed, 'Saved (encrypted on this PC).'),
              child: const Text('Save'),
            ),
            OutlinedButton(onPressed: () => post('/api/ps/email/test', {}, 'Test email sent: check your inbox.'), child: const Text('Send a test email')),
            OutlinedButton(onPressed: () => post('/api/ps/email/resend', {}, "Today's summary sent again."), child: const Text("Send today's summary again")),
          ]),
          if (msg.isNotEmpty) Padding(padding: const EdgeInsets.only(top: 6), child: Text(msg, style: t.textTheme.bodySmall)),
        ]),
      ),
    );
  }
}

/// Intraday notifications: one Windows toast per scheduled scan with new hits (saved at once).
class NotificationsCard extends StatefulWidget {
  const NotificationsCard({super.key});
  @override
  State<NotificationsCard> createState() => _NotificationsCardState();
}

class _NotificationsCardState extends State<NotificationsCard> with ReadsOnShow {
  List<Map<String, dynamic>> filters = const [];

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => onShow());
  }

  @override
  Future<void> onShow() async {
    if (!mounted) return;
    try {
      final d = await AppScope.read(context).engine.get('/api/ps/filters');
      if (mounted) {
        setState(() => filters = [for (final f in (d['filters'] as List? ?? const [])) if (f['scan'] == 'intraday') Map<String, dynamic>.from(f as Map)]);
      }
    } catch (_) {}
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final st = app.settings;
    final chosen = [for (final x in (st['notify_filters'] as List? ?? const [])) (x as num).toInt()];
    // what is ticked: [] means every filter, [0] none; the number of a screener deleted since does not count
    final all = {for (final f in filters) (f['id'] as num).toInt()};
    final ticked = chosen.isEmpty ? all : all.intersection(chosen.toSet());
    Future<void> save(Map<String, dynamic> ch) async {
      try {
        await app.engine.post('/api/ps/settings', ch);
        await app.refresh();
      } on ApiError catch (e) {
        if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Notifications', style: t.textTheme.titleMedium),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('A Windows notification when an intraday scan finds new hits'),
            subtitle: Text('New means the first time today a stock appears for a filter (your screeners too). One per scan, '
                'also while the window is in the tray; a banner instead when you are looking at the Intraday screen. '
                "Missed ones are behind the bell in the status bar.", style: t.textTheme.bodySmall),
            value: st['notify_on'] != false,
            onChanged: (v) => save({'notify_on': v}),
          ),
          Row(children: [
            const SizedBox(width: 200, child: Text('Long, short or both')),
            DropdownButton<String>(
              value: const ['long', 'short', 'both'].contains(st['notify_side']) ? '${st['notify_side']}' : 'both',
              items: const [
                DropdownMenuItem(value: 'both', child: Text('Both')),
                DropdownMenuItem(value: 'long', child: Text('Long only')),
                DropdownMenuItem(value: 'short', child: Text('Short only')),
              ],
              onChanged: (v) => save({'notify_side': v ?? 'both'}),
            ),
          ]),
          Row(children: [
            const SizedBox(width: 200, child: Text('At least this many families')),
            DropdownButton<int>(
              value: ((st['notify_min_families'] as num?) ?? 0).toInt().clamp(0, 5),
              items: [for (final n in const [0, 1, 2, 3, 4, 5]) DropdownMenuItem(value: n, child: Text(n == 0 ? 'Any' : '$n or more'))],
              onChanged: (v) => save({'notify_min_families': v ?? 0}),
            ),
          ]),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Sound'),
            value: st['notify_sound'] != false,
            onChanged: (v) => save({'notify_sound': v}),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Skip hits on suspect prices'),
            value: st['notify_skip_suspect'] != false,
            onChanged: (v) => save({'notify_skip_suspect': v}),
          ),
          Text(
              chosen.isEmpty
                  ? 'Filters: all of them. Untick one to leave it out.'
                  : all.isNotEmpty && ticked.isEmpty
                      ? 'No filters ticked, so no alerts. Tick one to be told about its hits.'
                      : 'Filters: only the ticked ones.',
              style: t.textTheme.bodySmall),
          const SizedBox(height: 4),
          Wrap(spacing: Gap.sm, runSpacing: Gap.xs, children: [
            for (final f in filters)
              FilterChip(
                label: Text(f['custom'] == true ? '${f['title']}' : '#${f['id']} ${f['title']}'),
                selected: ticked.contains((f['id'] as num).toInt()),
                onSelected: (on) {
                  final now = {...ticked};
                  final id = (f['id'] as num).toInt();
                  on ? now.add(id) : now.remove(id);
                  save({'notify_filters': now.length == all.length ? <int>[] : now.isEmpty ? <int>[0] : now.toList()});
                },
              ),
          ]),
          const SizedBox(height: 4),
          Text('Hits after your last intraday paper trade time (Paper trading money, 15:15 unless you change it) still show, marked "info only". Nothing is shown while intraday scanning is off.',
              style: t.textTheme.bodySmall),
        ]),
      ),
    );
  }
}

/// Intraday scanning: on or off, back on at the next open, and how often (saved at once).
class IntradayCard extends StatelessWidget {
  const IntradayCard({super.key});

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final i = intradayOf(app);
    Future<void> save(Map<String, dynamic> ch) async {
      try {
        await app.engine.post('/api/ps/settings', ch);
        await app.refresh();
      } on ApiError catch (e) {
        if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Intraday scanning', style: t.textTheme.titleMedium),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Scan during market hours'),
            subtitle: Text('Off: no scheduled intraday scans and no intraday notifications. Live prices, charts, paper trading, '
                'stops and targets, the 15:20 close and the end-of-day scan carry on, and Run now still runs one scan.', style: t.textTheme.bodySmall),
            value: i['on'] != false,
            onChanged: (v) => setIntraday(app, v, context),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Turn intraday scanning back on at the next market open'),
            value: i['auto_on'] == true,
            onChanged: (v) => save({'intraday_auto_on': v}),
          ),
          Row(children: [
            const SizedBox(width: 260, child: Text('Scan every')),
            DropdownButton<int>(
              key: const Key('intraday-every'),
              value: (i['every'] as num? ?? 5).toInt(),
              items: [for (final m in const [1, 3, 5, 10, 15, 30, 60]) DropdownMenuItem(value: m, child: Text(m == 60 ? '60 minutes (hourly)' : '$m minute${m == 1 ? '' : 's'}'))],
              onChanged: (v) => save({'intraday_every': v ?? 5}),
            ),
          ]),
          Text('Scans run at each mark from 09:15 plus the interval up to 15:30, a few seconds after the candle closes. They read '
              'only the candles already on this computer: no broker request. A 15-minute filter still changes only when its '
              '15-minute candle closes; a scan in between finds what the last one found.', style: t.textTheme.bodySmall),
        ]),
      ),
    );
  }
}

/// How much of the computer Panchasutra may take (docs/perf): Light, Balanced (the default) or Full, the automatic
/// step-down when it runs hot, and Light on battery saver. Saved at once.
class PerformanceCard extends StatelessWidget {
  const PerformanceCard({super.key});

  static const modes = {
    'light': ('Light', 'For an older laptop or a busy PC. Scans and training take longer; Market Lab draws less.'),
    'balanced': ('Balanced', 'The default. Live prices and scans on time, everything else when the computer has room.'),
    'full': ('Full', 'For a fast PC: training and downloads may run in market hours, at full speed.'),
  };

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final t = Theme.of(context);
    final st = app.settings;
    final chosen = modes.containsKey(st['performance']) ? '${st['performance']}' : 'balanced';
    final perf = Map<String, dynamic>.from(app.status['perf'] as Map? ?? const {});
    Future<void> save(Map<String, dynamic> ch) async {
      try {
        await app.engine.post('/api/ps/settings', ch);
        await app.refresh();
      } on ApiError catch (e) {
        if (context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
      }
    }

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Performance', style: t.textTheme.titleMedium),
          const SizedBox(height: 8),
          SegmentedButton<String>(
            segments: [for (final e in modes.entries) ButtonSegment(value: e.key, label: Text(e.value.$1))],
            selected: {chosen},
            showSelectedIcon: false,
            onSelectionChanged: (v) => save({'performance': v.first}),
          ),
          const SizedBox(height: 6),
          Text(modes[chosen]!.$2, style: t.textTheme.bodySmall),
          if (perf['step'] != null) ...[
            const SizedBox(height: 6),
            PerfStepLine(perf: perf),
          ],
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Step down automatically when the app uses too much processor'),
            subtitle: Text('Checked once a second. Each step is noted in Health, with an Undo, and the setting comes back by itself '
                'after ten quiet minutes. Never higher than your choice.', style: t.textTheme.bodySmall),
            value: st['perf_auto'] != false,
            onChanged: (v) => save({'perf_auto': v}),
          ),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('Light on battery saver'),
            subtitle: Text('While Windows battery saver is on, Panchasutra runs as Light.', style: t.textTheme.bodySmall),
            value: st['perf_battery_light'] != false,
            onChanged: (v) => save({'perf_battery_light': v}),
          ),
          Text('In every mode the scanner runs below your other programs, so they get the processor first, and it pauses '
              'what you cannot see: a minimised window, the tray, a hidden section.', style: t.textTheme.bodySmall),
        ]),
      ),
    );
  }
}

/// "Light (automatic, until 14:05) · Undo": the watchdog's step, with the way back to your own setting.
class PerfStepLine extends StatelessWidget {
  const PerfStepLine({super.key, required this.perf, this.dense = false});
  final Map<String, dynamic> perf;
  final bool dense;

  static String label(Map<String, dynamic> perf) {
    final step = '${perf['step'] ?? ''}';
    final name = step.startsWith('light') ? 'Light' : step == 'balanced' ? 'Balanced' : step;
    final until = perf['until'] is num
        ? DateTime.fromMillisecondsSinceEpoch(((perf['until'] as num) * 1000).round()).toLocal()
        : null;
    final at = until == null ? '' : ', until ${until.hour.toString().padLeft(2, '0')}:${until.minute.toString().padLeft(2, '0')}';
    return '$name (automatic$at)${step.endsWith('+cap') ? ', Market Lab paused' : ''}';
  }

  @override
  Widget build(BuildContext context) {
    final app = AppScope.read(context);
    final t = Theme.of(context);
    return Row(mainAxisSize: MainAxisSize.min, children: [
      Icon(Icons.speed, size: dense ? 14 : 16, color: Palette.warn),
      const SizedBox(width: 4),
      Flexible(child: Text(label(perf), style: t.textTheme.bodySmall, overflow: TextOverflow.ellipsis)),
      TextButton(
        onPressed: () async {
          await app.engine.post('/api/ps/perf/undo', {}).catchError((_) => <String, dynamic>{});
          await app.refresh();
        },
        child: const Text('Undo'),
      ),
    ]);
  }
}

class _AppearanceCard extends StatefulWidget {
  const _AppearanceCard();
  @override
  State<_AppearanceCard> createState() => _AppearanceCardState();
}

/// Six themes: a new one each time the app opens (which ones are in the rotation), or always one of them. Applies at
/// once everywhere, the web pages and charts included.
class _AppearanceCardState extends State<_AppearanceCard> {
  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context);
    final rotate = Appearance.rotate, pool = Appearance.pool, now = Shades.byName(Appearance.theme.value);
    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Appearance', style: t.textTheme.titleMedium),
          const SizedBox(height: 8),
          Row(children: [
            Text('Theme now: ${now.label}', key: const Key('theme-now'), style: t.textTheme.bodyMedium),
            const SizedBox(width: Gap.md),
            OutlinedButton(onPressed: () => setState(Appearance.next), child: const Text('Next theme')),
          ]),
          SwitchListTile(
            contentPadding: EdgeInsets.zero,
            title: const Text('New theme each time the app opens'),
            subtitle: Text('Each start uses the next ticked theme, never the same one twice in a row.', style: t.textTheme.bodySmall),
            value: rotate,
            onChanged: (v) => setState(() => Appearance.setRotate(v)),
          ),
          if (rotate)
            Wrap(spacing: Gap.sm, children: [
              for (final s in Shades.all)
                FilterChip(
                  label: Text(s.label),
                  selected: pool.contains(s.name),
                  onSelected: (on) => setState(() => Appearance.setPool(on ? [...pool, s.name] : [for (final n in pool) if (n != s.name) n])),
                ),
            ])
          else
            Row(children: [
              const Text('Always use'),
              const SizedBox(width: Gap.md),
              DropdownButton<String>(
                value: now.name,
                items: [for (final s in Shades.all) DropdownMenuItem(value: s.name, child: Text(s.label))],
                onChanged: (v) => setState(() => Appearance.choose(v ?? now.name)),
              ),
            ]),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
            title: const Text('Charts follow the app theme'),
            subtitle: Text("Off: a chart window keeps the light or dark picked with its own button.", style: t.textTheme.bodySmall),
            value: Appearance.chartFollows,
            onChanged: (v) => setState(() => Appearance.chart = v == true ? 'follow' : (Appearance.dark.value ? 'dark' : 'light')),
          ),
          const SizedBox(height: 8),
          Text('Applies to the whole app: the screens, the charts and Market Lab. Text contrast meets WCAG AA in every theme. Long is teal with ▲ and short is orange with ▼, so the two '
              'stay apart with red-green colour blindness. Prices use Indian grouping (₹1,23,456.50), large sums lakh and crore, '
              'and times are IST. The layout follows Windows display scaling from 100% to 200%.', style: t.textTheme.bodySmall),
          const SizedBox(height: 8),
          Text('Press ? for the keyboard shortcuts, or Ctrl+K to search a stock from anywhere.', style: t.textTheme.bodySmall),
          const SizedBox(height: 8),
          OutlinedButton(onPressed: () => showFirstRun(context), child: const Text('Show the setup steps again')),
        ]),
      ),
    );
  }
}
