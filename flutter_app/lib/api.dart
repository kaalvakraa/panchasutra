// Talks to the Panchasutra engine (engine.py, or panchasutra-engine.exe in the installed app): finds it or starts
// it, then sends the /api/... requests the screens need.
import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:flutter/foundation.dart' show ValueNotifier;
import 'package:http/http.dart' as http;

class ApiError implements Exception {
  ApiError(this.message);
  final String message;
  @override
  String toString() => message;
}

class Engine {
  Engine._(this.base, this.process, [http.Client? client, this.token]) : _client = client ?? http.Client();

  /// For tests: an engine answered by `client` (for example http/testing's MockClient).
  /// `reconnect` stands in for finding or starting the engine again.
  factory Engine.forTest(String base, http.Client client, {Future<Engine> Function()? reconnect}) =>
      Engine._(base, null, client).._reconnect = reconnect;

  /// The engine's address, like http://127.0.0.1:8810
  String base;

  /// The engine program this app started, or null when it found one already running.
  Process? process;

  /// This launch's key, from engine.json (the engine makes a new one each time it starts and refuses requests
  /// without it, so other programs and websites cannot use it).
  String? token;

  /// Counts the times the engine was started again (a new key, perhaps another address): the open pages sign in again.
  final ValueNotifier<int> replaced = ValueNotifier(0);

  static const defaultPort = 8810;
  final http.Client _client;
  bool _stopped = false;
  Future<bool>? _recovering;
  DateTime? _lastTry;
  Future<Engine> Function()? _reconnect;

  /// The engine went away (it stopped, or was started again on another port): find it or start it again, once at a
  /// time and at most every 20 seconds. Returns whether it answers now.
  Future<bool> _recover() {
    if (_stopped) return Future.value(false);
    final running = _recovering;
    if (running != null) return running;
    final last = _lastTry;
    if (last != null && DateTime.now().difference(last) < const Duration(seconds: 20)) return Future.value(false);
    return _recovering = () async {
      try {
        if (_reconnect == null && await _answers(base)) return true;   // a passing hiccup
        final e = await (_reconnect ?? connect)();
        if (_stopped) {
          e.process?.kill();
          return false;
        }
        final other = base != e.base || token != e.token;
        base = e.base;
        token = e.token;
        process = e.process ?? process;
        if (other) replaced.value++;
        return true;
      } catch (_) {
        return false;
      } finally {
        _lastTry = DateTime.now();
        _recovering = null;
      }
    }();
  }

  /// Send a request; when the scanner cannot be reached, bring it back and ask once more.
  Future<http.Response> _send(Future<http.Response> Function() request, {bool again = true}) async {
    if (_stopped) throw ApiError('Panchasutra is closing.');
    try {
      final r = await request();
      if (r.statusCode == 403 && process == null && _reconnect == null) {
        final i = _info();                                // the scanner was started again: it has a new key
        final key = i?['token'], port = i?['port'];
        if (key is String && port is num && key != token && token != null) {
          base = 'http://127.0.0.1:${port.toInt()}';
          token = key;
          replaced.value++;
          return await request();
        }
      }
      return r;
    } on TimeoutException {
      throw ApiError('The scanner is busy and did not answer in time. Try again in a moment.');
    } catch (_) {
      if (_stopped) throw ApiError('Panchasutra is closing.');
      if (await _recover()) {
        if (!again) throw ApiError('The scanner was started again. Please do that once more.');
        try {
          return await request();
        } catch (_) {}
      }
      throw ApiError('The scanner is not answering. Panchasutra is starting it again; this can take a minute.');
    }
  }

  /// Where the engine keeps its data and writes engine.json (the same folder engine.py uses).
  static Directory dataDir() {
    final env = Platform.environment;
    if ((env['PANCHASUTRA_DATA'] ?? '').isNotEmpty) return Directory(env['PANCHASUTRA_DATA']!);
    if (Platform.isWindows && (env['LOCALAPPDATA'] ?? '').isNotEmpty) {
      return Directory('${env['LOCALAPPDATA']}\\Panchasutra\\data');
    }
    return Directory('${env['HOME'] ?? '.'}/.panchasutra/data');
  }

  /// engine.json, which the running engine keeps up to date (port, key, start-up progress), or null.
  static Map<String, dynamic>? _info() {
    try {
      final f = File('${dataDir().path}${Platform.pathSeparator}engine.json');
      return Map<String, dynamic>.from(jsonDecode(f.readAsStringSync()) as Map);
    } catch (_) {
      return null;
    }
  }

  static String? _token() {
    final env = Platform.environment['PANCHASUTRA_TOKEN'];
    if (env != null && env.isNotEmpty) return env;
    final t = _info()?['token'];
    return t is String && t.isNotEmpty ? t : null;
  }

  static Future<bool> _answers(String base) async {
    try {
      final r = await http.get(Uri.parse('$base/api/ps/status')).timeout(const Duration(seconds: 2));
      return r.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// The engine program to start: next to this app in the installed build, or `python engine.py` from the
  /// repository when PANCHASUTRA_REPO is set (for development).
  static (String, List<String>)? _command() {
    final env = Platform.environment;
    final dir = File(Platform.resolvedExecutable).parent.path;
    final sep = Platform.pathSeparator;
    for (final name in ['panchasutra-engine.exe', 'panchasutra-engine']) {
      final f = File('$dir${sep}engine$sep$name');
      if (f.existsSync()) return (f.path, <String>[]);
    }
    final repo = env['PANCHASUTRA_REPO'];
    if (repo != null && File('$repo${sep}engine.py').existsSync()) {
      return (env['PANCHASUTRA_PYTHON'] ?? (Platform.isWindows ? 'python' : 'python3'), ['$repo${sep}engine.py']);
    }
    return null;
  }

  /// Use PANCHASUTRA_ENGINE (an address) if set, else an engine already answering on port 8810, else start one.
  static Future<Engine> connect({void Function(String step, double fraction)? progress}) async {
    final given = Platform.environment['PANCHASUTRA_ENGINE'];
    if (given != null && given.isNotEmpty) {
      final b = given.endsWith('/') ? given.substring(0, given.length - 1) : given;
      if (await _answers(b)) return Engine._(b, null, null, _token());
      throw ApiError('No Panchasutra engine answers at $b.');
    }
    progress?.call('Looking for a running scanner', 0.05);
    final running = _info();
    if (running != null && running['port'] is num && running['token'] is String) {
      final b = 'http://127.0.0.1:${(running['port'] as num).toInt()}';
      if (await _answers(b)) return Engine._(b, null, null, running['token'] as String);
    }
    const local = 'http://127.0.0.1:$defaultPort';
    if (await _answers(local)) return Engine._(local, null, null, _token());

    final cmd = _command();
    if (cmd == null) {
      throw ApiError('The scanner program (engine\\panchasutra-engine.exe) is missing next to the app. '
          'Install Panchasutra again with the setup .exe.');
    }
    progress?.call('Starting the scanner', 0.1);
    final p = await Process.start(cmd.$1, [...cmd.$2, '--port', '$defaultPort', '--parent-pid', '$pid'],
        mode: ProcessStartMode.normal, runInShell: false);
    p.stdout.drain<void>();
    p.stderr.drain<void>();
    var exited = false;
    unawaited(p.exitCode.then((_) => exited = true));
    final info = File('${dataDir().path}${Platform.pathSeparator}engine.json');
    // The scanner loads its data before it answers: allow up to two minutes on a slow first start.
    for (var i = 0; i < 240 && !exited; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 500));
      var port = defaultPort;
      String? key;
      try {
        final j = jsonDecode(info.readAsStringSync()) as Map<String, dynamic>;
        if (j['pid'] == p.pid) {
          if (j['port'] is num) port = (j['port'] as num).toInt();
          if (j['token'] is String) key = j['token'] as String;
          if (j['percent'] is num) progress?.call('${j['stage'] ?? 'Starting the scanner'}', ((j['percent'] as num) / 100).clamp(0.1, 0.99).toDouble());
        }
      } catch (_) {}
      final b = 'http://127.0.0.1:$port';
      if (key != null && await _answers(b)) return Engine._(b, p, null, key);
    }
    // Another engine for the same data folder may already be running (only one runs at a time): use it.
    final other = _info();
    if (other != null && other['port'] is num && other['token'] is String) {
      final b = 'http://127.0.0.1:${(other['port'] as num).toInt()}';
      if (await _answers(b)) return Engine._(b, null, null, other['token'] as String);
    }
    p.kill();
    throw ApiError('The scanner did not start. Its log is engine.log in ${dataDir().path}.');
  }

  Map<String, String> get _headers => {
        'Content-Type': 'application/json',
        'X-Requested-With': 'marketlab',
        'X-Panchasutra-Token': ?token,
      };

  Map<String, String> get _getHeaders => {'X-Panchasutra-Token': ?token};

  /// Answers bigger than this are decoded on a background thread, so a long scan list never stalls a frame.
  static const bigAnswer = 64 * 1024;

  static Object? _parse(List<int> bytes) => jsonDecode(utf8.decode(bytes));

  Future<dynamic> _decode(http.Response r) async {
    Object? j;
    try {
      final bytes = r.bodyBytes;
      j = bytes.length > bigAnswer ? await Isolate.run(() => _parse(bytes)) : _parse(bytes);
    } catch (_) {
      throw ApiError('The scanner sent an answer the app does not understand (${r.statusCode}).');
    }
    if (r.statusCode >= 400 || (j is Map && j['error'] != null && j['ok'] != true)) {
      final msg = j is Map ? (j['error'] ?? 'error ${r.statusCode}') : 'error ${r.statusCode}';
      throw ApiError(msg.toString());
    }
    return j;
  }

  Future<Map<String, dynamic>> get(String path, [Map<String, String>? query]) async {
    final r = await _send(() => _client
        .get(Uri.parse('$base$path').replace(queryParameters: query), headers: _getHeaders)
        .timeout(const Duration(seconds: 30)));
    return _map(await _decode(r));
  }

  /// The address that opens one of the engine's pages signed in: a one-time code (good for 30 seconds, used once)
  /// that the engine swaps for its HttpOnly cookie. The access token itself never goes in an address.
  Future<String> signedUrl(String pathAndQuery) async {
    try {
      final r = await post('/api/auth/code', const {});
      final code = r['code'];
      if (code is String && code.isNotEmpty) {
        return Uri.parse('$base/auth').replace(queryParameters: {'code': code, 'next': pathAndQuery}).toString();
      }
    } catch (_) {}
    return '$base$pathAndQuery';
  }

  /// A Server-Sent Events stream from the engine (the push channel): each `data:` message decoded, with its
  /// `event:` name under '_event'. Ends (or throws) when the connection drops; the caller falls back to polling.
  Stream<Map<String, dynamic>> events(String path, [Map<String, String>? query]) async* {
    final req = http.Request('GET', Uri.parse('$base$path').replace(queryParameters: query))
      ..headers.addAll(_getHeaders)
      ..headers['Accept'] = 'text/event-stream';
    final r = await _client.send(req).timeout(const Duration(seconds: 10));
    if (r.statusCode != 200) {
      throw ApiError('push channel answered ${r.statusCode}');
    }
    final buf = StringBuffer();
    String? event;
    await for (final line in r.stream.transform(utf8.decoder).transform(const LineSplitter()).timeout(const Duration(seconds: 25))) {
      if (line.isEmpty) {
        if (buf.isNotEmpty) {
          final j = jsonDecode(buf.toString());
          buf.clear();
          if (j is Map) yield {...Map<String, dynamic>.from(j), '_event': event};
        }
        event = null;
      } else if (line.startsWith(':')) {
        continue; // a heartbeat
      } else if (line.startsWith('event:')) {
        event = line.substring(6).trim();
      } else if (line.startsWith('data:')) {
        buf.write(line.substring(5).trim());
      }
    }
  }

  Future<Map<String, dynamic>> post(String path, Map<String, dynamic> body) async {
    // not sent twice by itself: the scanner may have done it before the connection broke
    final r = await _send(() => _client
        .post(Uri.parse('$base$path'), headers: _headers, body: jsonEncode(body))
        .timeout(const Duration(seconds: 60)), again: path == '/api/auth/code');
    return _map(await _decode(r));
  }

  static Map<String, dynamic> _map(Object? j) =>
      j is Map ? Map<String, dynamic>.from(j) : throw ApiError('The scanner sent an answer the app does not understand.');

  /// Stop the engine this app started (an engine that was already running is left alone).
  void stop() {
    _stopped = true;
    _client.close();
    process?.kill();
  }
}
