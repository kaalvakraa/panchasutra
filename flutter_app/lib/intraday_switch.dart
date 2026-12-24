// Intraday scanning on or off, and how often: the same switch on the Intraday screen, in the status bar, in the tray
// menu and in Settings > Scans, all reading the engine's status ('intraday': on, every, auto_on, last).
import 'package:material_ui/material_ui.dart';

import 'api.dart';
import 'state.dart';
import 'theme.dart';

Map<String, dynamic> intradayOf(AppState app) => Map<String, dynamic>.from(app.status['intraday'] as Map? ?? const {'on': true, 'every': 5});

bool intradayOn(AppState app) => intradayOf(app)['on'] != false;

Future<void> setIntraday(AppState app, bool on, [BuildContext? context]) async {
  try {
    await app.engine.post('/api/ps/intraday', {'on': on});
    await app.refresh();
  } on ApiError catch (e) {
    if (context != null && context.mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
  }
}

/// "Last scan 11:05" from an ISO time.
String lastScanAt(Object? asOf) {
  final s = '${asOf ?? ''}';
  return s.length >= 16 ? s.substring(11, 16) : '–';
}

/// The switch with its label: "Intraday scanning · every 5 min".
class IntradaySwitch extends StatelessWidget {
  const IntradaySwitch({super.key, this.dense = false, this.inHeader = false});
  final bool dense, inHeader;

  @override
  Widget build(BuildContext context) {
    final app = AppScope.of(context);
    final i = intradayOf(app), on = i['on'] != false;
    final t = Theme.of(context);
    final label = Text(inHeader ? 'Every ${i['every'] ?? 5} min' : dense ? 'Intraday scanning: ${on ? 'On' : 'Off'}' : 'Scanning · every ${i['every'] ?? 5} min',
        style: dense ? t.textTheme.bodySmall : t.textTheme.bodyMedium);
    return Tooltip(
      message: on
          ? 'Scans every ${i['every'] ?? 5} minutes from 09:15 (change it in Settings > Scans). Switch off to stop the scheduled scans '
              'and their notifications; prices, charts, paper trading and the end-of-day scan carry on.'
          : 'Intraday scanning is off. Run now still runs one scan.',
      child: Row(mainAxisSize: MainAxisSize.min, children: [
        if (dense) Icon(Icons.bolt, size: 14, color: on ? Palette.live : Palette.muted),
        if (dense) const SizedBox(width: 4),
        label,
        SizedBox(                                 // compact: the status bar and the header keep their height
          height: dense ? 20 : 32,
          child: FittedBox(
            child: Switch(
              key: Key(inHeader ? 'intraday-switch' : dense ? 'intraday-switch-bar' : 'intraday-switch-settings'),
              value: on,
              materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
              onChanged: (v) => setIntraday(app, v, context),
            ),
          ),
        ),
      ]),
    );
  }
}
