// Collects the frame timings that perf/scroll_perf_test.dart reports and prints them as a table. With PERF_OUT
// set, it also writes them to that JSON file (CI compares the redesign with the app as it was before).
import 'dart:convert';
import 'dart:io';

import 'package:integration_test/integration_test_driver.dart';

Future<void> main() => integrationDriver(responseDataCallback: (data) async {
      if (data == null) return;
      const keys = {
        'average_frame_build_time_millis': 'build avg ms',
        '90th_percentile_frame_build_time_millis': 'build p90 ms',
        'worst_frame_build_time_millis': 'build worst ms',
        'average_frame_rasterizer_time_millis': 'raster avg ms',
        '90th_percentile_frame_rasterizer_time_millis': 'raster p90 ms',
        'missed_frame_build_budget_count': 'slow builds',
        'missed_frame_rasterizer_budget_count': 'slow rasters',
        'frame_count': 'frames',
      };
      final lines = <String>['| run | ${keys.values.join(' | ')} |', '|---|${'---|' * keys.length}'];
      data.forEach((run, v) {
        final m = (v as Map).cast<String, Object?>();
        String f(Object? x) => x is num ? (x is int ? '$x' : x.toStringAsFixed(2)) : '-';
        lines.add('| $run | ${keys.keys.map((k) => f(m[k])).join(' | ')} |');
      });
      final table = lines.join('\n');
      stdout.writeln(table);
      final out = Platform.environment['PERF_OUT'];
      if (out != null && out.isNotEmpty) File(out).writeAsStringSync(const JsonEncoder.withIndent('  ').convert(data));
      final summary = Platform.environment['GITHUB_STEP_SUMMARY'];
      if (summary != null && summary.isNotEmpty) {
        File(summary).writeAsStringSync('### Frame timings: ${Platform.environment['PERF_LABEL'] ?? ''}\n\n$table\n\n', mode: FileMode.append);
      }
    });
